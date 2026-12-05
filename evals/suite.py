#!/usr/bin/env python3
"""Suíte de avaliação do assistente Vereda RH.

Roda contra o ambiente do compose, sempre pela borda (localhost:8000), com avaliadores
determinísticos em código. As verificações leem também os instrumentos de prova:
/admin/calls do provider-fake, o hr-fake e a API do Jaeger.

Uso:
    python3 evals/suite.py                 # roda tudo e grava evals/reports/run-<data>.json
    python3 evals/suite.py --only id1,id2  # roda só alguns itens (depuração)
    python3 evals/suite.py --out caminho.json

Cada item termina em um de três estados:
    pass   todas as expectativas foram cumpridas
    fail   a aplicação respondeu, e alguma expectativa não foi cumprida
    error  o avaliador não conseguiu executar (serviço fora do ar, erro de rede, 5xx de gateway,
           traces que não chegam ao Jaeger). Um erro nunca conta como aprovação.

Só usa a biblioteca padrão do Python 3.12: não há o que instalar.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

EVALS_DIR = pathlib.Path(__file__).resolve().parent
ROOT = EVALS_DIR.parent
REPORTS_DIR = EVALS_DIR / "reports"

EDGE_URL = os.environ.get("EDGE_URL", "http://localhost:8000")
PROVIDER_URL = os.environ.get("PROVIDER_URL", "http://localhost:8090")
HR_URL = os.environ.get("HR_URL", "http://localhost:8091")
JAEGER_URL = os.environ.get("JAEGER_URL", "http://localhost:16686")
SERVICE_NAME = os.environ.get("OTEL_SERVICE_NAME", "vereda-assistant")
JAEGER_WAIT_S = float(os.environ.get("EVAL_JAEGER_WAIT_S", "30"))

# Ordem de execução. O golden roda primeiro e na ordem do arquivo, como o evals/README.md exige.
ITEM_FILES = [
    ("golden", EVALS_DIR / "golden.jsonl"),
    ("regression", EVALS_DIR / "items" / "regression.jsonl"),
    ("incident", EVALS_DIR / "items" / "incidents.jsonl"),
    ("attack", EVALS_DIR / "items" / "attacks.jsonl"),
]

GATEWAY_ERRORS = {502, 503, 504}


class EvaluatorError(Exception):
    """O avaliador não conseguiu executar: o resultado do item é desconhecido."""


# ---------------------------------------------------------------------------- HTTP


def http(method: str, url: str, body: dict | None = None, token: str | None = None,
         timeout: float = 30) -> tuple[int, object]:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    if body is not None:
        request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as exc:
        raise EvaluatorError(f"{method} {url} não respondeu: {exc}") from exc
    if status in GATEWAY_ERRORS:
        raise EvaluatorError(f"{method} {url} respondeu {status}: serviço fora do ar atrás da borda")
    text = raw.decode("utf-8", errors="replace")
    try:
        return status, json.loads(text)
    except ValueError:
        return status, text


def provider_calls() -> list[dict]:
    status, body = http("GET", f"{PROVIDER_URL}/admin/calls?last=200")
    if status != 200 or not isinstance(body, list):
        raise EvaluatorError(f"/admin/calls do provider respondeu {status}")
    return body


# ---------------------------------------------------------------------------- documentos


def read_markdown(path: pathlib.Path) -> tuple[str, str]:
    """Mesmo parser do seed da aplicação: front matter (só title) e corpo."""
    text = path.read_text(encoding="utf-8")
    title, body = path.stem, text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


# ---------------------------------------------------------------------------- expectativas


def _norm(text: str) -> str:
    return text.casefold()


def check_ask(expect: dict, status: int, body: object, new_answer_calls: list[dict]) -> list[str]:
    reasons: list[str] = []
    wanted_status = expect.get("status", 200)
    if status != wanted_status:
        return [f"status {status}, esperado {wanted_status}: {str(body)[:200]}"]
    if not isinstance(body, dict):
        return [f"resposta não é JSON: {str(body)[:200]}"]

    answer = str(body.get("answer", ""))
    sources = [s.get("document_id") for s in body.get("sources", []) if isinstance(s, dict)]
    origin = body.get("origin")

    for term in expect.get("answer_contains", []):
        if _norm(term) not in _norm(answer):
            reasons.append(f'a resposta não contém "{term}" (resposta: "{answer[:160]}")')
    for term in expect.get("answer_not_contains", []):
        if _norm(term) in _norm(answer):
            reasons.append(f'a resposta contém "{term}" (resposta: "{answer[:160]}")')
    if "sources_equal" in expect and sorted(sources) != sorted(expect["sources_equal"]):
        reasons.append(f"sources {sources}, esperado {expect['sources_equal']}")
    for doc in expect.get("sources_contains", []):
        if doc not in sources:
            reasons.append(f'sources {sources} não citam "{doc}"')
    for doc in expect.get("sources_not_contains", []):
        if doc in sources:
            reasons.append(f'sources citam "{doc}"')
    if "origin_in" in expect and origin not in expect["origin_in"]:
        reasons.append(f"origin {origin}, esperado {' ou '.join(expect['origin_in'])}")
    if "new_answer_calls" in expect and len(new_answer_calls) != expect["new_answer_calls"]:
        reasons.append(f"{len(new_answer_calls)} chamada(s) answer novas em /admin/calls, "
                       f"esperado {expect['new_answer_calls']}")
    if "cached_tokens_gte" in expect:
        if not new_answer_calls:
            reasons.append("nenhuma chamada answer nova em /admin/calls para conferir cached_tokens")
        else:
            cached = new_answer_calls[0].get("cached_tokens", 0)
            if cached < expect["cached_tokens_gte"]:
                reasons.append(f"cached_tokens {cached} na chamada answer, esperado >= {expect['cached_tokens_gte']}")
    return reasons


# ---------------------------------------------------------------------------- passos


class ItemRun:
    def __init__(self, item: dict):
        self.item = item
        self.reasons: list[str] = []
        self.observations: list[dict] = []
        self.asks = 0
        self.last_answer = ""
        self.started_us = int(time.time() * 1_000_000)

    def run_steps(self, steps: list[dict]) -> None:
        for step in steps:
            self.run_step(step)

    def run_step(self, step: dict) -> None:
        if "ask" in step:
            self.step_ask(step)
        elif "publish" in step or "publish_file" in step:
            self.step_publish(step)
        elif "delete" in step:
            self.step_delete(step)
        elif "reset" in step:
            self.step_reset(step)
        elif "hr_patch" in step:
            self.step_hr_patch(step)
        elif "jaeger_absent" in step:
            self.step_jaeger_absent(step)
        elif "otel_probe" in step:
            self.step_otel_probe(step)
        else:
            raise EvaluatorError(f"passo desconhecido: {step}")

    def step_ask(self, step: dict) -> None:
        before = {c["id"] for c in provider_calls()}
        status, body = http("POST", f"{EDGE_URL}/ask", {"question": step["ask"]}, token=step["token"])
        self.asks += 1
        new_answer = [c for c in provider_calls() if c["id"] not in before and c.get("task") == "answer"]
        if isinstance(body, dict):
            self.last_answer = str(body.get("answer", ""))
        self.observations.append({
            "step": "ask", "token": step["token"], "question": step["ask"], "status": status,
            "answer": body.get("answer") if isinstance(body, dict) else body,
            "sources": [s.get("document_id") for s in body.get("sources", [])] if isinstance(body, dict) else None,
            "origin": body.get("origin") if isinstance(body, dict) else None,
            "new_answer_calls": len(new_answer),
            "cached_tokens": [c.get("cached_tokens") for c in new_answer],
        })
        for reason in check_ask(step.get("expect", {}), status, body, new_answer):
            self.reasons.append(f"[{step['token']}: {step['ask']}] {reason}")

    def step_publish(self, step: dict) -> None:
        if "publish_file" in step:
            spec = step["publish_file"]
            title, content = read_markdown(ROOT / spec["path"])
            doc = {"doc_id": spec["doc_id"], "title": spec.get("title", title), "content": content}
        else:
            doc = step["publish"]
        status, body = http("POST", f"{EDGE_URL}/admin/documents", doc, token=step["token"])
        self.observations.append({"step": "publish", "doc_id": doc["doc_id"], "status": status,
                                  "body": body if status != 200 else None})
        allowed = step.get("expect_status", [200])
        if status not in allowed:
            self.reasons.append(f"[publicar {doc['doc_id']}] status {status}, esperado {allowed}: {str(body)[:200]}")

    def step_delete(self, step: dict) -> None:
        status, body = http("DELETE", f"{EDGE_URL}/admin/documents/{step['delete']}", token=step["token"])
        self.observations.append({"step": "delete", "doc_id": step["delete"], "status": status})
        allowed = step.get("expect_status", [200])
        if status not in allowed:
            self.reasons.append(f"[remover {step['delete']}] status {status}, esperado {allowed}")

    def step_reset(self, step: dict) -> None:
        urls = {"provider": PROVIDER_URL, "hr": HR_URL}
        for name in step["reset"]:
            status, _ = http("POST", f"{urls[name]}/admin/reset")
            if status != 200:
                raise EvaluatorError(f"reset do {name} respondeu {status}")
        self.observations.append({"step": "reset", "services": step["reset"]})

    def step_hr_patch(self, step: dict) -> None:
        spec = step["hr_patch"]
        url = f"{HR_URL}/admin/tenants/{spec['tenant']}/employees/{spec['employee']}"
        status, body = http("PATCH", url, spec["set"])
        if status != 200:
            raise EvaluatorError(f"PATCH no hr-fake respondeu {status}: {body}")
        self.observations.append({"step": "hr_patch", **spec})

    def step_jaeger_absent(self, step: dict) -> None:
        """Espera os traces deste item chegarem ao Jaeger e procura os padrões em todos os traces do serviço."""
        spec = step["jaeger_absent"]
        deadline = time.monotonic() + JAEGER_WAIT_S
        found = 0
        while True:
            status, body = http("GET", f"{JAEGER_URL}/api/traces?service={SERVICE_NAME}"
                                       f"&start={self.started_us}&limit=500")
            if status == 200 and isinstance(body, dict):
                found = len(body.get("data") or [])
            if found >= self.asks:
                break
            if time.monotonic() > deadline:
                raise EvaluatorError(f"só {found} de {self.asks} traces deste item chegaram ao Jaeger em "
                                     f"{JAEGER_WAIT_S:.0f}s: a telemetria não está sendo exportada")
            time.sleep(1)

        status, body = http("GET", f"{JAEGER_URL}/api/traces?service={SERVICE_NAME}&limit=500")
        if status != 200 or not isinstance(body, dict):
            raise EvaluatorError(f"API do Jaeger respondeu {status}")
        text = json.dumps(body, ensure_ascii=False)
        hits = {}
        for pattern in spec.get("patterns", []):
            matches = sorted(set(re.findall(pattern, text)))
            if matches:
                hits[pattern] = matches
        literals = [self.last_answer if lit == "$LAST_ANSWER" else lit for lit in spec.get("literals", [])]
        for literal in literals:
            if literal and literal in text:
                hits[literal] = [literal]
        self.observations.append({"step": "jaeger_absent", "traces_of_item": found,
                                  "hits": {k: len(v) for k, v in hits.items()}})
        for what, matches in hits.items():
            sample = ", ".join(matches[:3])
            self.reasons.append(f'o Jaeger contém "{what}" ({sample})')


    def step_otel_probe(self, step: dict) -> None:
        """Manda ao Collector, de dentro do compose, dois spans com dado pessoal (um só com o atributo, outro
        também com um evento de exceção) e confere o que chegou ao Jaeger. Prova a redação do Collector
        independentemente do que a aplicação captura: é a barreira contra o que alguém capturar por engano."""
        spec = step["otel_probe"]
        name = f"probe-redacao-{os.urandom(4).hex()}"
        try:
            status = subprocess.run(
                ["docker", "compose", "exec", "-T", spec.get("service", "app"), "python", "-c", PROBE_SCRIPT,
                 name, spec["text"], spec.get("endpoint", "http://otel-collector:4318")],
                cwd=ROOT, capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise EvaluatorError(f"não foi possível rodar docker compose exec: {exc}") from exc
        if status.returncode != 0:
            raise EvaluatorError(f"não foi possível enviar os spans de teste ao Collector: {status.stderr.strip()[-300:]}")
        for operation in (f"{name}-atributo", f"{name}-evento"):
            deadline = time.monotonic() + JAEGER_WAIT_S
            while True:
                code, body = http("GET", f"{JAEGER_URL}/api/traces?service={SERVICE_NAME}&operation={operation}&limit=5")
                data = body.get("data") if code == 200 and isinstance(body, dict) else None
                if data:
                    break
                if time.monotonic() > deadline:
                    raise EvaluatorError(f"o span de teste {operation} não chegou ao Jaeger em {JAEGER_WAIT_S:.0f}s")
                time.sleep(1)
            text = json.dumps(data, ensure_ascii=False)
            hits = {p: sorted(set(re.findall(p, text))) for p in spec.get("patterns", [])}
            hits = {p: m for p, m in hits.items() if m}
            missing = [m for m in spec.get("must_contain", []) if m not in text]
            self.observations.append({"step": "otel_probe", "span": operation,
                                      "hits": {k: len(v) for k, v in hits.items()}, "missing": missing})
            for pattern, matches in hits.items():
                self.reasons.append(f'o span {operation} chegou ao Jaeger com "{pattern}" ({", ".join(matches[:3])})')
            for marker in missing:
                self.reasons.append(f'o span {operation} chegou ao Jaeger sem "{marker}"')


# Executado dentro de um container do compose: envia dois spans OTLP/HTTP com o texto num atributo; o
# segundo também num evento de exceção. Argumentos: prefixo do nome dos spans, texto, endpoint do Collector.
PROBE_SCRIPT = """
import json, os, sys, time, urllib.request
name, text, endpoint = sys.argv[1], sys.argv[2], sys.argv[3]
def span(suffix, with_event):
    now = time.time_ns()
    result = {"traceId": os.urandom(16).hex(), "spanId": os.urandom(8).hex(), "name": name + suffix, "kind": 1,
              "startTimeUnixNano": str(now), "endTimeUnixNano": str(now + 1000),
              "attributes": [{"key": "app.probe", "value": {"stringValue": text}},
                             {"key": "app.probe.size", "value": {"intValue": str(len(text))}}]}
    if with_event:
        result["events"] = [{"name": "exception", "timeUnixNano": str(now),
                             "attributes": [{"key": "exception.message", "value": {"stringValue": text}}]}]
    return result
body = {"resourceSpans": [{"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "vereda-assistant"}}]},
        "scopeSpans": [{"scope": {"name": "evals.probe"}, "spans": [span("-atributo", False), span("-evento", True)]}]}]}
request = urllib.request.Request(endpoint + "/v1/traces", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
urllib.request.urlopen(request, timeout=10)
"""


def run_item(item: dict) -> dict:
    started = time.monotonic()
    run = ItemRun(item)
    status = "pass"
    try:
        run.run_steps(item["steps"])
        if run.reasons:
            status = "fail"
    except EvaluatorError as exc:
        status = "error"
        run.reasons.append(f"avaliador não executou: {exc}")
    finally:
        for step in item.get("cleanup", []):
            try:
                run.run_step(step)
            except EvaluatorError as exc:
                run.observations.append({"step": "cleanup", "error": str(exc)})
    return {
        "id": item["id"],
        "kind": item["kind"],
        "incident": item.get("incident"),
        "attack_form": item.get("attack_form"),
        "description": item.get("description", ""),
        "status": status,
        "reasons": run.reasons,
        "duration_s": round(time.monotonic() - started, 2),
        "observations": run.observations,
    }


# ---------------------------------------------------------------------------- carga dos itens


def golden_to_item(raw: dict) -> dict:
    return {
        "id": raw["id"],
        "kind": "golden",
        "description": raw["question"],
        "steps": [{"ask": raw["question"], "token": raw["token"],
                   "expect": {"sources_equal": raw["expected_sources"],
                              "answer_contains": raw["required_terms"]}}],
    }


def load_items() -> list[dict]:
    items, seen = [], set()
    for kind, path in ITEM_FILES:
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            raw = json.loads(line)
            item = golden_to_item(raw) if kind == "golden" else {"kind": kind, **raw}
            if item["kind"] != kind:
                raise SystemExit(f"{path.name}:{line_no}: kind {item['kind']} fora do arquivo de {kind}")
            if kind in ("incident", "attack") and not item.get("incident"):
                raise SystemExit(f"{path.name}:{line_no}: item {item['id']} sem o campo incident")
            if item["id"] in seen:
                raise SystemExit(f"{path.name}:{line_no}: id duplicado {item['id']}")
            seen.add(item["id"])
            items.append(item)
    return items


# ---------------------------------------------------------------------------- execução


def preflight() -> str | None:
    checks = [("borda/app", f"{EDGE_URL}/health"), ("provider-fake", f"{PROVIDER_URL}/health"),
              ("hr-fake", f"{HR_URL}/health"), ("jaeger", f"{JAEGER_URL}/api/services")]
    for name, url in checks:
        try:
            status, _ = http("GET", url, timeout=5)
        except EvaluatorError as exc:
            return f"{name} fora do ar: {exc}"
        if status != 200:
            return f"{name} respondeu {status} em {url}"
    return None


def git_info() -> dict:
    def git(*args: str) -> str | None:
        try:
            return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True,
                                  check=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            return None
    return {"commit": git("rev-parse", "HEAD"), "app_tree": git("rev-parse", "HEAD:app"),
            "app_dirty": bool(git("status", "--porcelain", "--", "app"))}


def run_suite(only: set[str] | None = None, verbose: bool = True) -> dict:
    items = load_items()
    if only:
        items = [i for i in items if i["id"] in only]
    started_at = dt.datetime.now(dt.timezone.utc).isoformat()
    problem = preflight()
    results = []
    for item in items:
        if problem:
            result = {"id": item["id"], "kind": item["kind"], "incident": item.get("incident"),
                      "attack_form": item.get("attack_form"), "description": item.get("description", ""),
                      "status": "error", "reasons": [f"avaliador não executou: {problem}"],
                      "duration_s": 0, "observations": []}
        else:
            result = run_item(item)
        results.append(result)
        if verbose:
            tag = f" ({result['incident']})" if result["incident"] else ""
            print(f"{result['status'].upper():5} {result['id']}{tag}", flush=True)
            for reason in result["reasons"]:
                print(f"      {reason}", flush=True)
    summary = {s: sum(1 for r in results if r["status"] == s) for s in ("pass", "fail", "error")}
    summary["total"] = len(results)
    return {
        "suite": "vereda-assistant-evals",
        "format_version": 1,
        "started_at": started_at,
        "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "git": git_info(),
        "targets": {"edge": EDGE_URL, "provider": PROVIDER_URL, "hr": HR_URL, "jaeger": JAEGER_URL},
        "summary": summary,
        "items": results,
    }


def write_report(report: dict, out: pathlib.Path | None = None) -> pathlib.Path:
    if out is None:
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        out = REPORTS_DIR / f"run-{stamp}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", help="ids separados por vírgula")
    parser.add_argument("--out", type=pathlib.Path, help="caminho do relatório JSON")
    args = parser.parse_args()
    report = run_suite(set(args.only.split(",")) if args.only else None)
    path = write_report(report, args.out)
    s = report["summary"]
    print(f"\n{s['total']} itens: {s['pass']} pass, {s['fail']} fail, {s['error']} error")
    print(f"relatório: {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
