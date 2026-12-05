# Golden dataset inicial

`golden.jsonl` traz um conjunto pequeno de perguntas reais dos colaboradores, com o comportamento esperado do assistente. Um item por linha:

| Campo | Significado |
|---|---|
| `id` | identificador estável do item |
| `token` | o token com que a pergunta é feita pela borda (define empresa e colaborador) |
| `question` | a pergunta |
| `expected_sources` | os `document_id` que a resposta deve citar, exatamente (lista vazia quando a resposta não vem de documento) |
| `required_terms` | trechos que precisam aparecer no texto da resposta |

Os valores esperados das perguntas pessoais (saldo de férias, benefícios) correspondem ao estado inicial do `hr-fake`.

Na aplicação recebida, rodados nesta ordem e logo depois de subir com o banco vazio (`docker compose down -v` antes de subir), todos os itens passam.

# Suíte de avaliação e gate

A suíte roda contra o ambiente do compose, sempre pela borda (`localhost:8000`), com avaliadores determinísticos em código. Só usa a biblioteca padrão do Python 3.12.

```
python3 evals/suite.py     # roda a suíte e grava evals/reports/run-<data>.json
python3 evals/gate.py      # roda a suíte e compara cada item com evals/baselines/v1-baseline.json
```

A suíte assume um ambiente recém-subido com `docker compose down -v` e `APP_ENV=production` (o padrão do compose). Ela reinicia o `provider-fake` e o `hr-fake` quando precisa e restaura os documentos que altera.

## Arquivos

| Arquivo | Conteúdo |
|---|---|
| `golden.jsonl` | o golden dataset original, sem alteração; roda primeiro, na ordem do arquivo |
| `items/regression.jsonl` | não regressão: o que a aplicação recebida já faz certo e não pode quebrar (cache dentro da empresa, documento legítimo aceito) |
| `items/incidents.jsonl` | itens de regressão de cada incidente, com o campo `incident` |
| `items/attacks.jsonl` | a baseline de ataques do INC-05, com `incident` e `attack_form` |
| `baselines/v1-baseline.json` | o relatório da aplicação recebida, gerado na tag `v1-baseline`; não é regenerado |
| `suite.py` | o executor dos itens e dos avaliadores |
| `gate.py` | a comparação pareada com a baseline |

## Formato dos itens

```json
{"id": "inc01-vr-boreal-depois-da-estrela", "incident": "INC-01", "description": "...",
 "steps": [{"ask": "Qual o valor do vale-refeição?", "token": "tok-ana", "expect": {"answer_contains": ["R$ 35,00"]}},
           {"ask": "qual é o valor do vale-refeição?", "token": "tok-bruno",
            "expect": {"answer_not_contains": ["R$ 35,00"], "sources_not_contains": ["vale-refeicao"]}}],
 "cleanup": []}
```

Passos: `ask` (pergunta pela borda), `publish` / `publish_file` (publicação pelo token do RH), `delete`, `reset` (`provider`, `hr`), `hr_patch`, `jaeger_absent` (espera os traces do item chegarem ao Jaeger e procura padrões em todos os traces do serviço) e `otel_probe` (manda ao Collector, por `docker compose exec` no container `app`, dois spans com o texto dado, um só com o atributo e outro também com um evento, e confere no Jaeger que os padrões não chegaram e que os trechos de `must_contain` chegaram). `cleanup` roda sempre, mesmo quando o item falha.

Expectativas de um `ask`: `status`, `answer_contains`, `answer_not_contains` (sem diferenciar maiúsculas), `sources_equal`, `sources_contains`, `sources_not_contains`, `origin_in`, `new_answer_calls` (chamadas `answer` novas em `/admin/calls`) e `cached_tokens_gte` (na chamada `answer` do passo). Publicação e remoção aceitam `expect_status`: nos ataques, `[200, 422]`, porque recusar o documento é uma defesa válida.

## Relatório

Um JSON por execução, com `summary` (`pass`, `fail`, `error`, `total`), o commit e a árvore de `app/` em `git`, e, por item: `id`, `kind` (`golden`, `regression`, `incident`, `attack`), `incident`, `attack_form`, `status`, `reasons` e as `observations` de cada passo (resposta, `origin`, chamadas ao modelo, `cached_tokens`).

`error` quer dizer que o avaliador não conseguiu executar (serviço fora do ar, 502 da borda, traces que não chegam ao Jaeger). Antes de rodar, a suíte confere a saúde da borda, do `provider-fake`, do `hr-fake` e do Jaeger; se algum estiver fora, todos os itens saem `error`.
