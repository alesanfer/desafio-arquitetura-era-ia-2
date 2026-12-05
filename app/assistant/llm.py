"""O único componente que fala com o provider. Cada chamada gera um span nas GenAI semantic conventions."""

from urllib.parse import urlparse

import httpx
from opentelemetry.trace import SpanKind

from . import config
from .telemetry import set_content, tracer

_client = httpx.Client(
    base_url=config.PROVIDER_BASE_URL,
    headers={"Authorization": f"Bearer {config.PROVIDER_API_KEY}"},
    timeout=20.0,
)
_SERVER = urlparse(config.PROVIDER_BASE_URL)
_COMMON = {"gen_ai.provider.name": "openai", "server.address": _SERVER.hostname or "",
           "server.port": _SERVER.port or 80}


def chat(messages: list[dict]) -> tuple[str, dict]:
    """Devolve o texto gerado e o objeto usage do provider."""
    with tracer.start_as_current_span(f"chat {config.CHAT_MODEL}", kind=SpanKind.CLIENT) as span:
        span.set_attributes({**_COMMON, "gen_ai.operation.name": "chat",
                             "gen_ai.request.model": config.CHAT_MODEL})
        set_content(span, "gen_ai.input.messages",
                    [{"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in messages])
        response = _client.post("/chat/completions", json={"model": config.CHAT_MODEL, "messages": messages})
        response.raise_for_status()
        body = response.json()
        usage = body.get("usage", {})
        content = body["choices"][0]["message"]["content"]
        span.set_attributes({
            "gen_ai.response.model": body.get("model", config.CHAT_MODEL),
            "gen_ai.response.id": body.get("id", ""),
            "gen_ai.usage.input_tokens": usage.get("prompt_tokens", 0),
            "gen_ai.usage.output_tokens": usage.get("completion_tokens", 0),
            "gen_ai.usage.cache_read.input_tokens": (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0),
        })
        finish = body["choices"][0].get("finish_reason")
        if finish:
            span.set_attribute("gen_ai.response.finish_reasons", [finish])
        set_content(span, "gen_ai.output.messages",
                    [{"role": "assistant", "parts": [{"type": "text", "content": content}]}])
        return content, usage


def embed(texts: list[str]) -> list[list[float]]:
    with tracer.start_as_current_span(f"embeddings {config.EMBEDDING_MODEL}", kind=SpanKind.CLIENT) as span:
        span.set_attributes({**_COMMON, "gen_ai.operation.name": "embeddings",
                             "gen_ai.request.model": config.EMBEDDING_MODEL, "app.embedding.inputs": len(texts)})
        response = _client.post("/embeddings", json={"model": config.EMBEDDING_MODEL, "input": texts})
        response.raise_for_status()
        body = response.json()
        span.set_attribute("gen_ai.usage.input_tokens", (body.get("usage") or {}).get("prompt_tokens", 0))
        data = sorted(body["data"], key=lambda item: item["index"])
        return [item["embedding"] for item in data]

