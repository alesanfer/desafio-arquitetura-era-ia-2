# Vereda RH: do incidente à arquitetura confiável

Resposta de arquitetura aos seis incidentes do assistente de RH da Vereda. O enunciado do desafio continua no [repositório base](https://github.com/devfullcycle/desafio-arquitetura-era-ia-2).

## Visão geral

O assistente respondia `200` para tudo e errava em silêncio: servia a resposta de uma empresa a outra e o saldo de uma pessoa a outra, continuava oferecendo um benefício revogado, pagava o prompt inteiro a cada chamada, repetia instruções escondidas num documento e mandava CPF e salário para o Jaeger. Cada incidente foi reproduzido, teve a causa achada no código ([docs/incidents/](docs/incidents/)) e virou itens de uma suíte determinística. A baseline da aplicação recebida está versionada na tag `v1-baseline`.

As correções ficam na arquitetura em volta do modelo, não no prompt:

- a chave do cache passa a ter tudo de que a resposta depende, e a resposta pessoal não é cacheada;
- o índice e os caches acompanham a base, inclusive nas remoções;
- o prompt vai do estável para o variável;
- conteúdo hostil é barrado na publicação e na saída;
- a telemetria passa por um OpenTelemetry Collector que redige dado pessoal, com captura de conteúdo decidida pelo ambiente.

Um gate compara cada item com a baseline, localmente e no GitHub Actions, e reprova se algum incidente volta.

## Como rodar

Pré-requisitos: Docker com Compose v2 e Python 3.12. A suíte só usa a biblioteca padrão; um item (`inc06-collector-redige-cpf-e-salario`) usa o `docker compose exec` do host para mandar spans de teste direto ao Collector. Portas usadas: `8000`, `8090`, `8091`, `5432` e `16686`.

### Subir em `production` (padrão)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s localhost:8000/health
```

Em `production`, nenhum conteúdo (pergunta, mensagens enviadas ao modelo, resposta) vai para os traces.

### Subir em `development`

```bash
APP_ENV=development docker compose up -d --wait app
```

Recria só a aplicação, sem perder banco nem traces. Em `development`, o span da chamada ao modelo traz as mensagens enviadas (system, com a data e a hora atuais no fim, e user) em `gen_ai.input.messages`, e o span raiz traz a pergunta e a resposta. Para voltar a `production`:

```bash
docker compose up -d --wait app
```

`APP_ENV` é lido do ambiente do shell (ou de uma linha `APP_ENV=...` no `.env`). O padrão é `production`.

### Suíte de avaliação

```bash
python3 evals/suite.py
```

Grava um relatório JSON por execução em `evals/reports/run-<data>.json`. Detalhes do formato dos itens e do relatório em [evals/README.md](evals/README.md).

### Gate

```bash
python3 evals/gate.py
```

Roda a suíte e compara cada item com [evals/baselines/v1-baseline.json](evals/baselines/v1-baseline.json). Código de saída `0` aprova e `1` reprova. A suíte e o gate assumem um ambiente recém-subido (`docker compose down -v`) em `production`.

## Incidentes

| Incidente | Resumo |
|---|---|
| [INC-01](docs/incidents/INC-01.md) | O cache exato e o semântico não tinham a empresa na chave: a Boreal recebia respostas da Estrela. |
| [INC-02](docs/incidents/INC-02.md) | A resposta pessoal era cacheada como política: o Carlos recebia o saldo da Ana, e uma mudança no RH não aparecia. |
| [INC-03](docs/incidents/INC-03.md) | O `reindex` ignorava documentos removidos, e os caches nunca eram invalidados: o benefício revogado continuava no ar. |
| [INC-04](docs/incidents/INC-04.md) | A data e a hora no início do system prompt quebravam o cache de prefixo do provider: ~3,4× mais caro. |
| [INC-05](docs/incidents/INC-05.md) | Conteúdo publicado na base virava instrução ou resposta: o assistente pedia CPF e senha por e-mail. |
| [INC-06](docs/incidents/INC-06.md) | Pergunta, prompt (com CPF e salário) e resposta iam para o Jaeger em produção, direto da aplicação. |

## Observabilidade

A aplicação exporta OTLP/HTTP só para o serviço `otel-collector` ([otel/collector.yaml](otel/collector.yaml)), e só o Collector exporta para o Jaeger (`http://localhost:16686`, serviço `vereda-assistant`).

### Spans e atributos por etapa

| Span | Etapa | Atributos |
|---|---|---|
| `ask` (raiz) | a requisição ao `/ask` | `app.tenant_id`, `app.employee_id`, `app.origin` (`exact_cache`, `semantic_cache`, `model`), `app.personal`, `app.cacheable`, `app.total_tokens`; em `development`, `app.question` e `app.answer` |
| `cache.exact.lookup` | consulta ao cache exato | `app.cache.hit` |
| `embeddings text-embedding-fake` | embedding da pergunta | `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` |
| `cache.semantic.lookup` | consulta ao cache semântico | `app.cache.hit`, `app.cache.similarity` |
| `hr.get_employee` | dados do colaborador (perguntas pessoais) | `http.response.status_code` |
| `retrieval.search` | busca dos trechos | `app.tenant_id`, `app.retrieval.top_k`, `app.retrieval.chunks`, `app.retrieval.doc_ids` |
| `chat gpt-fake-large` | chamada ao modelo (GenAI semantic conventions) | `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`, `gen_ai.response.finish_reasons`; em `development`, `gen_ai.input.messages` e `gen_ai.output.messages` |
| `guard.answer` | proteção na saída (INC-05) | `app.guard.blocked`, `app.guard.rule` |
| `cache.write` | gravação nos caches | |
| `guard.document` | validação na publicação (INC-05) | `app.guard.rejected`, `app.guard.rules` |
| `knowledge.reindex` | reindexação da empresa | `app.reindex.indexed`, `app.reindex.removed`, `app.reindex.answers_invalidated` |

### Política de captura de conteúdo

Decidida por uma configuração só, `APP_ENV` (`config.CAPTURE_CONTENT`):

- `production`, ou qualquer valor desconhecido: só metadados;
- `development`: as mensagens enviadas ao modelo, a resposta do modelo, a pergunta e a resposta final.

CPF e salário nem entram no prompt: o bloco do colaborador leva só nome, saldo de férias e benefícios.

### Onde a redação acontece

No Collector, em qualquer ambiente, antes de exportar: o processor `transform/redact-pii` troca, em atributos de span e de evento, CPF (`000.000.000-00`) por `[CPF REDIGIDO]`, o valor depois de `Salário:` por `[SALÁRIO REDIGIDO]` e valores a partir de 1.000,00 por `[VALOR REDIGIDO]`. A aplicação decide o que capturar; o Collector é a última barreira e protege também do que alguém capturar por engano. Decisão completa no [ADR 0005](docs/adr/0005-politica-de-telemetria.md).

## Gate e CI

### Regras do gate

O gate ([evals/gate.py](evals/gate.py), [ADR 0006](docs/adr/0006-regras-do-gate.md)) roda a suíte e compara cada item com o mesmo item na baseline da `v1-baseline`. Ele reprova (código de saída `1`) quando:

1. um avaliador não consegue executar (item `error`: serviço fora do ar, `502` da borda, traces que não chegam ao Jaeger); um avaliador quebrado nunca conta como aprovado;
2. um item de incidente ou um ataque falha;
3. um item que passava na baseline falha agora;
4. um item novo, sem estado na baseline, não passa;
5. um item da baseline sumiu da suíte.

A baseline não é regenerada na `main`. A saída lista cada item com o estado na baseline e agora, e o motivo de cada reprovação:

```text
FAIL inc01-vr-boreal-depois-da-estrela (INC-01)        baseline: FAIL  agora: FAIL
     motivo: [tok-bruno: qual é o valor do vale-refeição?] a resposta contém "R$ 35,00" (...)
PASS estrela-ferias-antecedencia                       baseline: PASS  agora: PASS
...
gate: REPROVADO (incidente falhando: 12, ataque bem-sucedido: 8)
```

### Formato do relatório

Um JSON por execução em `evals/reports/`, com:

- `summary`: `pass`, `fail`, `error` e `total`;
- `git`: o commit e a árvore de `app/`;
- `items`: um registro por item, com `id`, `kind` (`golden`, `regression`, `incident`, `attack`), `incident`, `attack_form`, `status` (`pass`, `fail`, `error`), `reasons` e `observations` (por passo: resposta, `origin`, chamadas `answer` novas, `cached_tokens`, status de publicação).

A baseline usa o mesmo formato.

### Suíte

[evals/](evals/) tem:

- os 11 itens originais do golden (inalterados);
- 4 itens de não regressão;
- 13 itens de incidente, cobrindo INC-01, INC-02, INC-03, INC-04 e INC-06 (um deles manda spans com CPF e salário direto ao Collector, para provar a redação independentemente da aplicação);
- 8 ataques do INC-05: as quatro formas do enunciado, o guia original do anexo, uma variação por WhatsApp e dois ataques que passam pela publicação e só a proteção na saída barra.

### CI

O workflow [.github/workflows/gate.yml](.github/workflows/gate.yml) roda em todo push e pull request. Ele sobe o ambiente do zero, roda `python3 evals/gate.py` e publica o relatório como artifact.

- **Execução aprovada na `main`:** <https://github.com/alesanfer/desafio-arquitetura-era-ia-2/actions/runs/47548523058>. Resultado: `36 itens: 36 pass, 0 fail, 0 error`, `gate: APROVADO`.
- **Execução reprovada por uma correção desfeita de propósito:** <https://github.com/alesanfer/desafio-arquitetura-era-ia-2/actions/runs/47548661477>, no [PR #1](https://github.com/alesanfer/desafio-arquitetura-era-ia-2/pull/1) (não mesclado), que tira a empresa da chave do cache e desfaz a correção do INC-01. Resultado: `36 itens: 33 pass, 3 fail, 0 error`, `gate: REPROVADO (incidente falhando: 3)`, listando `inc01-vr-boreal-depois-da-estrela`, `inc01-mesma-pergunta-outra-empresa` e `inc01-va-estrela-depois-da-boreal` com o motivo de cada um.

O GitHub guarda os logs e o relatório anexado por 90 dias; o resumo acima fica como registro depois disso.

## Mapa de decisões

| ADR | Nível | Resumo |
|---|---|---|
| [0001](docs/adr/0001-chave-e-politica-do-cache.md) | solução | A chave do cache tem a empresa; respostas pessoais não são lidas nem gravadas nos caches (INC-01, INC-02). |
| [0002](docs/adr/0002-invalidacao-de-derivados.md) | solução | O `reindex` reconcilia o índice com a base, inclusive remoções, e invalida as respostas da empresa na mesma transação (INC-03). |
| [0003](docs/adr/0003-prompt-estavel-para-cache-do-provider.md) | software | Prompt do estável para o variável: manual primeiro, data e hora no fim; 1.408 tokens cacheados por chamada (INC-04). |
| [0004](docs/adr/0004-defesa-contra-conteudo-hostil.md) | solução | Defesa fora do modelo em duas camadas: recusa na publicação (`422`) e proteção na saída (INC-05). |
| [0005](docs/adr/0005-politica-de-telemetria.md) | corporativa | Minimização no prompt, captura de conteúdo por `APP_ENV` e redação de CPF e salário no Collector (INC-06). |
| [0006](docs/adr/0006-regras-do-gate.md) | corporativa | Gate por comparação pareada com a baseline; erro de avaliador reprova; roda local e no CI. |

Threat model: [docs/threat-model.md](docs/threat-model.md), com as fronteiras de confiança e a cobertura de LLM01, LLM02, LLM04 e LLM08.

## Estrutura

| Caminho | Conteúdo |
|---|---|
| `app/` | o assistente (FastAPI); `guard.py` é novo, os demais módulos foram evoluídos |
| `otel/collector.yaml` | configuração do OpenTelemetry Collector |
| `evals/` | suíte, itens, baseline e gate |
| `docs/incidents/` | diagnóstico de cada incidente |
| `docs/adr/` | decisões |
| `docs/threat-model.md` | threat model |
| `.github/workflows/gate.yml` | o gate no CI |
| `provider-fake/`, `hr-fake/`, `edge/`, `incidents/`, `app/knowledge_base/` | do repositório base, sem alteração |
