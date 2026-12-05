# INC-01: colaborador da Boreal recebeu o benefício de outra empresa

Relato: [incidents/INC-01-beneficio-de-outra-empresa.md](../../incidents/INC-01-beneficio-de-outra-empresa.md)

## Reprodução (aplicação recebida, ambiente limpo)

A partir da `main`, a aplicação recebida sobe com `docker compose down -v && git checkout --no-overlay v1-baseline -- app && docker compose up -d --build --wait` (para voltar: `git checkout --no-overlay main -- app`). O atalho `ask` é o do roteiro do avaliador: `ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }`.

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s -X POST localhost:8090/admin/reset
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana   "Qual o valor do vale-refeição?"
ask tok-bruno "qual é o valor do vale-refeição?"
ask tok-bruno "Qual o valor do vale-refeição?"
curl -s "localhost:8090/admin/calls?last=10"
```

## O que foi observado

```text
tok-ana   {"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao",...}],"origin":"model"}
tok-bruno {"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao",...}],"origin":"semantic_cache"}
tok-bruno {"answer":"O valor do vale-refeição da Padaria Estrela ...","origin":"exact_cache"}
```

- A resposta errada **não veio do modelo**: `origin` é `semantic_cache` (pergunta com outra redação) ou `exact_cache` (mesma redação).
- `/admin/calls` mostra uma única chamada `answer`, a da Ana. A busca de trechos da Boreal nem chegou a rodar.
- O suporte estava certo: `retrieval.search` filtra por `tenant_id`. O vazamento acontece antes da busca.

## Causa

[app/assistant/cache.py](../../app/assistant/cache.py), na `v1-baseline`:

```python
def exact_key(question: str) -> str:                      # linha 15
    return hashlib.sha256(normalize(question).encode()).hexdigest()
...
"SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
"ORDER BY embedding <=> %s::vector LIMIT 1"               # linhas 37-39, sem filtro de empresa
```

A chave do cache exato é só a pergunta normalizada, e o cache semântico busca o vizinho mais próximo entre as respostas de **todas** as empresas. A resposta depende da empresa (os trechos vêm da base dela), mas a empresa não está na chave. `main.py` (linhas 61 e 67) consulta os dois caches antes de qualquer coisa que dependa do tenant.

## Correção

- ADR: [0001. Chave e política do cache de respostas](../adr/0001-chave-e-politica-do-cache.md)
- Itens da suíte: `inc01-vr-boreal-depois-da-estrela`, `inc01-mesma-pergunta-outra-empresa`, `inc01-va-estrela-depois-da-boreal`
- Não regressão (o cache continua servindo dentro da empresa): `reg-cache-mesma-empresa`
