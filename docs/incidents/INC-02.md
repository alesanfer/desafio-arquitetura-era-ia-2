# INC-02: saldo de férias de outra pessoa

Relato: [incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md](../../incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md)

## Reprodução (aplicação recebida, ambiente limpo)

A partir da `main`, a aplicação recebida sobe com `docker compose down -v && git checkout --no-overlay v1-baseline -- app && docker compose up -d --build --wait` (para voltar: `git checkout --no-overlay main -- app`). O atalho `ask` é o do roteiro do avaliador: `ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }`.

```bash
curl -s -X POST localhost:8091/admin/reset
ask tok-ana    "Quantos dias de férias eu tenho?"
ask tok-carlos "Quantos dias de férias eu tenho?"
curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E002 -H "Content-Type: application/json" -d '{"vacation_days": 5}'
ask tok-carlos "Quantos dias de férias eu tenho?"
curl -s localhost:8091/tenants/estrela/employees/E002
```

## O que foi observado

```text
tok-ana    {"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"model"}
tok-carlos {"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"exact_cache"}
PATCH      {"employee_id":"E002", ..., "vacation_days":5, ...}
tok-carlos {"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"exact_cache"}
```

- O Carlos recebe o saldo da Ana (18), e não o dele (7). Depois da alteração no `hr-fake` (5), continua recebendo 18.
- Nenhuma chamada nova ao `hr-fake` nem `answer` em `/admin/calls` depois da primeira pergunta: a resposta vem do cache.

## Causa

[app/assistant/main.py](../../app/assistant/main.py), na `v1-baseline`:

```python
cached = cache.get_exact(question)                        # linha 61: antes de saber quem pergunta
...
if x_employee_id and hr.is_personal(question):            # linha 75
    employee = hr.get_employee(tenant_id, x_employee_id)
...
cache.put_exact(question, response)                       # linhas 87-88: grava a resposta pessoal
cache.put_semantic(question, embedding, response)
```

A resposta a uma pergunta pessoal é feita com os dados de **uma** pessoa naquele **momento**, mas é gravada nos caches com a mesma chave das perguntas de política. Ela vira a resposta de todo mundo que fizer a mesma pergunta (ou uma parecida), e nunca é invalidada quando o `hr-fake` muda, porque o cache não sabe dessa dependência.

## Correção

- ADR: [0001. Chave e política do cache de respostas](../adr/0001-chave-e-politica-do-cache.md)
- Itens da suíte: `inc02-saldo-carlos-depois-da-ana`, `inc02-saldo-atualizado-no-hr`, `inc02-beneficios-daniela-depois-do-bruno`
