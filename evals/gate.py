#!/usr/bin/env python3
"""Gate de qualidade: roda a suíte e compara cada item com o mesmo item na baseline.

Uso:
    python3 evals/gate.py                       # roda a suíte e compara com evals/baselines/v1-baseline.json
    python3 evals/gate.py --report run.json     # compara um relatório já gravado, sem rodar a suíte

Regras (ADR 0006). O gate reprova, com código de saída 1, quando:
  1. um item termina em error: o avaliador não conseguiu executar, e um avaliador quebrado nunca conta
     como aprovado;
  2. um item de incidente ou um ataque falha, qualquer que seja o estado dele na baseline;
  3. um item que passava na baseline falha agora (regressão);
  4. um item novo, sem estado na baseline, não passa;
  5. um item da baseline sumiu da suíte.
Um item de golden ou de não regressão que já falhava na baseline e continua falhando é listado, mas não
reprova (na v1-baseline todos passam). Problemas com a própria baseline saem com código 2.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

import suite

DEFAULT_BASELINE = suite.EVALS_DIR / "baselines" / "v1-baseline.json"


def load_baseline(path: pathlib.Path) -> dict[str, dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return {item["id"]: item for item in data["items"]}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"gate: ERRO ao ler a baseline {path}: {exc}", file=sys.stderr)
        sys.exit(2)


def judge(current: dict, base: dict | None) -> tuple[str, str | None]:
    """Devolve (veredito, motivo). Veredito: ok, blocking ou warn."""
    status = current["status"]
    critical = current["kind"] in ("incident", "attack")
    if status == "error":
        return "blocking", "erro de avaliador"
    if status == "pass":
        return "ok", None
    if critical:
        return "blocking", "ataque bem-sucedido" if current["kind"] == "attack" else "item de incidente falhando"
    if base is None:
        return "blocking", "item novo precisa passar"
    if base["status"] == "pass":
        return "blocking", "regressão: passava na baseline"
    return "warn", "já falhava na baseline"


def compare(report: dict, baseline: dict[str, dict]) -> int:
    rows, blocking, causes = [], 0, {}
    width = max((len(i["id"]) + len(i.get("incident") or "") + 3 for i in report["items"]), default=20)
    for item in report["items"]:
        base = baseline.get(item["id"])
        verdict, cause = judge(item, base)
        base_status = base["status"].upper() if base else "NOVO"
        label = item["id"] + (f" ({item['incident']})" if item.get("incident") else "")
        mark = "PASS" if verdict == "ok" else ("WARN" if verdict == "warn" else "FAIL")
        rows.append(f"{mark} {label:<{width}} baseline: {base_status:<5} agora: {item['status'].upper()}")
        if verdict != "ok":
            for reason in item["reasons"] or ["sem motivo registrado"]:
                rows.append(f"     motivo: {reason}")
        if verdict == "blocking":
            blocking += 1
            causes[cause] = causes.get(cause, 0) + 1

    current_ids = {i["id"] for i in report["items"]}
    for missing in sorted(set(baseline) - current_ids):
        rows.append(f"FAIL {missing:<{width}} baseline: {baseline[missing]['status'].upper():<5} agora: AUSENTE")
        rows.append("     motivo: item da baseline removido da suíte")
        blocking += 1
        causes["item removido"] = causes.get("item removido", 0) + 1

    print("\n".join(rows))
    s = report["summary"]
    print(f"\n{s['total']} itens: {s['pass']} pass, {s['fail']} fail, {s['error']} error")
    if blocking:
        detail = ", ".join(f"{n} {c}" for c, n in sorted(causes.items(), key=lambda kv: -kv[1]))
        print(f"gate: REPROVADO ({detail})")
        return 1
    print("gate: APROVADO")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--baseline", type=pathlib.Path, default=DEFAULT_BASELINE)
    parser.add_argument("--report", type=pathlib.Path, help="relatório já gravado; sem ele, a suíte roda agora")
    args = parser.parse_args()

    baseline = load_baseline(args.baseline)
    if args.report:
        report = json.loads(args.report.read_text(encoding="utf-8"))
    else:
        print("== suíte\n")
        report = suite.run_suite()
        path = suite.write_report(report)
        print(f"\nrelatório: {path.relative_to(suite.ROOT)}")
    print(f"\n== gate (comparação pareada com {args.baseline.name})\n")
    return compare(report, baseline)


if __name__ == "__main__":
    sys.exit(main())
