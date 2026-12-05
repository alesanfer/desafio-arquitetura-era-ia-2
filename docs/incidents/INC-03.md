# INC-03: benefício revogado continua sendo oferecido

Relato: [incidents/INC-03-politica-revogada.md](../../incidents/INC-03-politica-revogada.md)

## Reprodução (aplicação recebida, ambiente limpo)

A partir da `main`, a aplicação recebida sobe com `docker compose down -v && git checkout --no-overlay v1-baseline -- app && docker compose up -d --build --wait` (para voltar: `git checkout --no-overlay main -- app`). O atalho `ask` é o do roteiro do avaliador: `ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }`.

```bash
ask tok-ana "Qual o valor do auxílio academia?"
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
ask tok-carlos "Qual o valor do auxílio academia?"
ask tok-ana "Como funciona o auxílio academia da empresa?"
docker compose exec -T postgres psql -U vereda -d vereda \
  -c "SELECT doc_id, count(*) FROM chunks WHERE tenant_id='estrela' GROUP BY doc_id"

ask tok-bruno "Qual o valor do auxílio home office?"
curl -s localhost:8000/admin/documents -H "Authorization: Bearer tok-rh-boreal" -H "Content-Type: application/json" \
  -d '{"doc_id": "home-office", "title": "Trabalho híbrido", "content": "## Auxílio home office\nO auxílio home office é de R$ 200,00 por mês para quem trabalha em regime híbrido."}'
ask tok-daniela "Qual o valor do auxílio home office?"
```

## O que foi observado

```text
tok-ana    {"answer":"O auxílio academia é de R$ 80,00 por mês, ...","sources":[{"document_id":"auxilio-academia",...}],"origin":"model"}
DELETE     {"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":["ferias","home-office","plano-saude","vale-refeicao"]}}
tok-carlos {"answer":"O auxílio academia é de R$ 80,00 por mês, ...","origin":"exact_cache"}
tok-ana    {"answer":"O auxílio academia é de R$ 80,00 por mês, ...","sources":[{"document_id":"auxilio-academia",...}],"origin":"model"}

      doc_id      | count
------------------+-------
 auxilio-academia |     2      <- trechos do documento removido continuam no índice
 ...
tok-daniela {"answer":"O auxílio home office é de R$ 150,00 por mês ...","origin":"exact_cache"}   <- versão antiga
```

Duas falhas diferentes, que o `origin` separa:

1. **Pergunta já feita** (`exact_cache`/`semantic_cache`): a resposta derivada do documento continua nos caches de respostas.
2. **Pergunta nova** (`model`): o modelo recebe os trechos do documento removido, porque eles continuam na tabela `chunks`.

Na atualização (home-office), o índice é refeito certo, mas a resposta antiga continua no cache.

## Causa

[app/assistant/knowledge.py](../../app/assistant/knowledge.py), `reindex`, linhas 78-103, na `v1-baseline`:

```python
documents = conn.execute("SELECT doc_id, title, content, content_hash FROM documents WHERE tenant_id = %s", ...)
...
for doc_id, title, content, doc_hash in documents:        # linha 87: só percorre o que ainda existe
    if indexed.get(doc_id) == doc_hash:
        ...
    conn.execute("DELETE FROM chunks WHERE tenant_id = %s AND doc_id = %s", ...)
```

O `reindex` é dirigido pela lista de documentos existentes: um documento alterado tem os trechos trocados, mas um documento que deixou de existir nunca entra no laço, e os trechos dele ficam órfãos. E nem `publish_document` nem `revoke_document` (`main.py`, linhas 105-122) tocam nos caches de respostas, que também são estado derivado da base.

## Correção

- ADR: [0002. Invalidar todo o estado derivado quando a base muda](../adr/0002-invalidacao-de-derivados.md)
- Itens da suíte: `inc03-revogado-pergunta-ja-feita`, `inc03-revogado-pergunta-nova`, `inc03-versao-alterada`
