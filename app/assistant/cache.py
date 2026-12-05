"""Cache de respostas: exato (chave pela empresa e pela pergunta) e semântico (pgvector, filtrado pela empresa).

A chave contém tudo de que a resposta depende (ADR 0001): a empresa define a base de documentos usada na
resposta. O que não pode ser reaproveitado (respostas pessoais) nunca chega aqui; a decisão fica em main.py.
"""

import hashlib
import re

from psycopg.types.json import Jsonb

from . import config, db
from .telemetry import tracer


def normalize(question: str) -> str:
    return re.sub(r"\s+", " ", question).strip().lower()


def exact_key(tenant_id: str, question: str) -> str:
    return hashlib.sha256(normalize(question).encode()).hexdigest()  # DESFEITO DE PROPÓSITO: sem a empresa


def get_exact(tenant_id: str, question: str) -> dict | None:
    with tracer.start_as_current_span("cache.exact.lookup") as span, db.connect() as conn:
        row = conn.execute("SELECT response FROM answer_cache WHERE cache_key = %s",
                           (exact_key(tenant_id, question),)).fetchone()
        span.set_attribute("app.cache.hit", row is not None)
    return row[0] if row else None


def put_exact(tenant_id: str, question: str, response: dict) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO answer_cache (cache_key, tenant_id, question, response) VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (cache_key) DO UPDATE SET response = EXCLUDED.response, created_at = NOW()",
            (exact_key(tenant_id, question), tenant_id, question, Jsonb(response)),
        )


def get_semantic(tenant_id: str, embedding: list[float]) -> tuple[dict, float] | None:
    with tracer.start_as_current_span("cache.semantic.lookup") as span, db.connect() as conn:
        row = conn.execute(
            "SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
            "ORDER BY embedding <=> %s::vector LIMIT 1",  # DESFEITO DE PROPÓSITO: sem filtro de empresa
            (db.vector_literal(embedding), db.vector_literal(embedding)),
        ).fetchone()
        span.set_attribute("app.cache.hit", bool(row and row[1] >= config.SEMANTIC_CACHE_THRESHOLD))
        if row:
            span.set_attribute("app.cache.similarity", float(row[1]))
    if row and row[1] >= config.SEMANTIC_CACHE_THRESHOLD:
        return row[0], float(row[1])
    return None


def put_semantic(tenant_id: str, question: str, embedding: list[float], response: dict) -> None:
    with db.connect() as conn:
        conn.execute("INSERT INTO semantic_cache (tenant_id, question, embedding, response) "
                     "VALUES (%s, %s, %s::vector, %s)",
                     (tenant_id, question, db.vector_literal(embedding), Jsonb(response)))


def invalidate_tenant(tenant_id: str, conn=None) -> int:
    """Apaga as respostas guardadas da empresa: elas são derivadas da base, que acabou de mudar (ADR 0002)."""
    def run(c) -> int:
        exact = c.execute("DELETE FROM answer_cache WHERE tenant_id = %s", (tenant_id,)).rowcount
        semantic = c.execute("DELETE FROM semantic_cache WHERE tenant_id = %s", (tenant_id,)).rowcount
        return exact + semantic
    if conn is not None:
        return run(conn)
    with db.connect() as own:
        return run(own)
