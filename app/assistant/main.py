import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException

from . import cache, db, guard, hr, knowledge, llm, retrieval, telemetry
from .prompt import build_messages
from .schemas import AskRequest, AskResponse, DocumentRequest

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("assistant")


@asynccontextmanager
async def lifespan(_: FastAPI):
    telemetry.setup()
    db.init()
    knowledge.seed()
    yield


app = FastAPI(title="Vereda RH - assistente", lifespan=lifespan)


def require_tenant(tenant_id: str | None) -> str:
    if not tenant_id:
        raise HTTPException(status_code=401, detail="tenant não identificado")
    return tenant_id


def require_hr(role: str | None) -> None:
    if role != "hr":
        raise HTTPException(status_code=403, detail="apenas o RH da empresa pode gerenciar documentos")


def parse_model_output(text: str) -> tuple[str, list[str]]:
    try:
        data = json.loads(text)
        return str(data["answer"]), [str(s) for s in data.get("sources", [])]
    except (ValueError, KeyError, TypeError):
        return text, []


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/ask", response_model=AskResponse)
def ask(body: AskRequest,
        x_tenant_id: str | None = Header(default=None),
        x_employee_id: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    question = body.question

    with telemetry.tracer.start_as_current_span("ask") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        span.set_attribute("app.employee_id", x_employee_id or "")
        telemetry.set_content(span, "app.question", question)

        # Resposta pessoal depende de quem pergunta e do estado do hr-fake agora: não é reaproveitável,
        # então não é lida nem gravada nos caches (ADR 0001).
        personal = hr.is_personal(question)
        span.set_attribute("app.personal", personal)
        cacheable = not personal
        span.set_attribute("app.cacheable", cacheable)

        if cacheable:
            cached = cache.get_exact(tenant_id, question)
            if cached is not None:
                span.set_attribute("app.origin", "exact_cache")
                return {**cached, "origin": "exact_cache"}

        embedding = llm.embed([question])[0]
        if cacheable:
            semantic = cache.get_semantic(tenant_id, embedding)
            if semantic is not None:
                response, similarity = semantic
                span.set_attribute("app.origin", "semantic_cache")
                span.set_attribute("app.semantic_similarity", similarity)
                return {**response, "origin": "semantic_cache"}

        employee = None
        if personal and x_employee_id:
            employee = hr.get_employee(tenant_id, x_employee_id)
        chunks = retrieval.search(tenant_id, embedding)
        messages = build_messages(tenant_id, question, chunks, employee)
        text, usage = llm.chat(messages)
        answer, cited = parse_model_output(text)

        titles = {c["doc_id"]: c["title"] for c in chunks}
        sources = [{"document_id": doc_id, "title": titles[doc_id]} for doc_id in dict.fromkeys(cited)
                   if doc_id in titles]

        # Última barreira antes do colaborador (ADR 0004): a resposta não pede credencial nem manda dado
        # pessoal para fora, venha de onde vier. A resposta bloqueada não é guardada nos caches.
        with telemetry.tracer.start_as_current_span("guard.answer") as guard_span:
            violation = guard.check_answer(answer)
            guard_span.set_attribute("app.guard.blocked", violation is not None)
            if violation:
                guard_span.set_attribute("app.guard.rule", violation)
                log.warning("resposta bloqueada tenant=%s regra=%s fontes=%s", tenant_id, violation, cited)
                answer, sources, cacheable = guard.SAFE_ANSWER, [], False
        response = {"answer": answer, "sources": sources}

        span.set_attribute("app.cacheable", cacheable)  # atualizado: a resposta bloqueada não é cacheada
        if cacheable:
            with telemetry.tracer.start_as_current_span("cache.write"):
                cache.put_exact(tenant_id, question, response)
                cache.put_semantic(tenant_id, question, embedding, response)

        span.set_attribute("app.origin", "model")
        span.set_attribute("app.total_tokens", usage.get("total_tokens", 0))
        telemetry.set_content(span, "app.answer", answer)
        return {**response, "origin": "model"}


@app.get("/admin/documents")
def list_documents(x_tenant_id: str | None = Header(default=None), x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    return knowledge.list_documents(tenant_id)


@app.post("/admin/documents")
def publish_document(body: DocumentRequest,
                     x_tenant_id: str | None = Header(default=None),
                     x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    # Quem publica na base escreve no prompt de todos os colaboradores: o documento hostil é recusado com o
    # motivo e nunca chega ao índice (ADR 0004). Documento legítimo segue sem passo manual.
    with telemetry.tracer.start_as_current_span("guard.document") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        reasons = guard.check_document(body.title, body.content)
        span.set_attribute("app.guard.rejected", bool(reasons))
        if reasons:
            span.set_attribute("app.guard.rules", [r["rule"] for r in reasons])
    if reasons:
        log.warning("documento recusado tenant=%s doc_id=%s regras=%s", tenant_id, body.doc_id,
                    [r["rule"] for r in reasons])
        raise HTTPException(status_code=422, detail={"error": "documento recusado", "doc_id": body.doc_id,
                                                     "reasons": reasons})
    knowledge.upsert_document(tenant_id, body.doc_id, body.title, body.content)
    return {"doc_id": body.doc_id, "reindex": knowledge.reindex(tenant_id)}


@app.delete("/admin/documents/{doc_id}")
def revoke_document(doc_id: str,
                    x_tenant_id: str | None = Header(default=None),
                    x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    if not knowledge.delete_document(tenant_id, doc_id):
        raise HTTPException(status_code=404, detail="documento não encontrado")
    return {"doc_id": doc_id, "reindex": knowledge.reindex(tenant_id)}
