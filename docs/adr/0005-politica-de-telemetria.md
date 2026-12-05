# 0005. Telemetria: captura por ambiente, minimização e redação no Collector

- Status: aceita
- Data: 2026-12-05
- Nível: corporativa
- Incidente: [INC-06](../incidents/INC-06.md)

## Contexto

O DPO encontrou CPF e salário nos traces do Jaeger de produção, que todo o time de engenharia acessa e que ficam guardados por semanas. A aplicação recebida gravava, em qualquer ambiente, a pergunta, o prompt inteiro e a resposta no span `ask`, e o prompt das perguntas pessoais levava nome, CPF e salário. Ela exportava direto para o Jaeger, sem nenhum ponto onde decidir o que sai. E o trace nem ajudava: um span só, sem etapas, sem modelo, sem tokens.

As duas coisas precisam ser verdade ao mesmo tempo: o suporte precisa ver o que o assistente recebeu, e CPF e salário não podem ficar espalhados.

Esta decisão vale para qualquer sistema da Vereda que chame modelos: por isso o nível corporativo.

## Opções consideradas

1. Desligar a captura de conteúdo em todos os ambientes.
2. Capturar conteúdo em todos os ambientes e redigir na aplicação.
3. Três controles em lugares diferentes: minimizar o que entra no prompt, decidir a captura de conteúdo pelo ambiente na aplicação, e redigir dado pessoal no Collector, em qualquer ambiente.

## Decisão

Opção 3.

1. **Minimização** (`app/assistant/prompt.py`, `employee_block`). CPF e salário não entram no prompt: nenhuma pergunta do assistente precisa deles. Entram nome, saldo de férias e benefícios ativos. O dado que não é enviado não vaza pelo modelo nem pelo trace.
2. **Captura de conteúdo por ambiente, numa configuração só** (`APP_ENV` → `config.CAPTURE_CONTENT` → `telemetry.set_content`). Em `production`, ou com qualquer valor desconhecido, nenhum conteúdo vai para o trace, só metadados. Em `development`, vão as mensagens enviadas ao modelo (system e user, em `gen_ai.input.messages`), a resposta do modelo (`gen_ai.output.messages`), a pergunta (`app.question`) e a resposta final (`app.answer`). O compose lê `APP_ENV` do ambiente, com `production` como padrão.
3. **Redação no Collector** (`otel/collector.yaml`, processor `transform/redact-pii`). A aplicação exporta só para o `otel-collector`, e só ele exporta para o Jaeger. Em qualquer ambiente, ele substitui em atributos de span e de evento: CPF (`000.000.000-00`) por `[CPF REDIGIDO]`; o valor depois de `Salário:` por `[SALÁRIO REDIGIDO]`; e qualquer valor monetário a partir de 1.000,00, com ou sem `R$`, por `[VALOR REDIGIDO]`.

Cada controle protege uma coisa diferente. A aplicação decide o que capturar, e a minimização garante que o dado pessoal nem chega lá. O Collector é a última barreira antes do backend e protege também do que alguém capturar por engano amanhã: um novo atributo, uma mensagem de exceção com um CPF.

**Spans por etapa** (todos filhos do `ask`): `cache.exact.lookup`, `embeddings text-embedding-fake`, `cache.semantic.lookup`, `hr.get_employee`, `retrieval.search`, `chat gpt-fake-large`, `guard.answer`, `cache.write`. O span do modelo segue as GenAI semantic conventions: `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`. O span raiz traz `app.tenant_id`, `app.employee_id`, `app.origin`, `app.personal` e `app.cacheable`.

A opção 1 deixa o suporte sem ver o que o assistente recebeu. A opção 2 depende de cada desenvolvedor lembrar de redigir cada atributo novo, que é exatamente como o INC-06 aconteceu.

## Consequências

- Melhor: em `production`, o Jaeger tem a cadeia de etapas, tokens, cache e origem, sem nenhum conteúdo. Em `development`, o suporte vê as mensagens, e o Collector garante que CPF e salário não chegam ao backend nem lá.
- O limite de 1.000,00 é uma heurística para a faixa de salários. Valores de benefícios abaixo disso (R$ 35,00, R$ 900,00) continuam legíveis para o suporte; um benefício acima de 1.000,00 aparece redigido nos traces de `development`.
- Risco residual: o nome do colaborador e o `app.employee_id` aparecem nos traces (o nome só em `development`). São necessários para o suporte achar a reclamação de uma pessoa, e o acesso ao Jaeger continua sendo um controle de acesso.
- Trocar o backend (por exemplo, para Langfuse) é uma mudança de exporter no Collector, sem tocar na aplicação.
- Operação: subir em `development` é `APP_ENV=development docker compose up -d app`; voltar é `docker compose up -d app`.

## Evidência

Itens da suíte: `inc06-sem-cpf-salario-no-jaeger` (perguntas pessoais respondidas pelo modelo, depois a busca de CPF e salários do `hr-fake` em todos os traces), `inc06-sem-conteudo-em-producao` (a pergunta, `TASK: answer`, o manual e a resposta não aparecem em nenhum trace) e `inc06-collector-redige-cpf-e-salario`, que prova a redação do Collector independentemente da aplicação: manda ao Collector, de dentro do compose, dois spans com CPF e salário (um só com o atributo, outro também com um evento de exceção) e confere que chegam redigidos ao Jaeger, com `R$ 35,00` intacto.

```bash
docker compose config | grep -A2 "otel-collector:"     # o serviço existe
docker compose exec -T app printenv OTEL_EXPORTER_OTLP_ENDPOINT   # http://otel-collector:4318
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | wc -l   # 0
```

Teste direto da redação, com um span enviado ao Collector de dentro do compose com `CPF: 418.273.905-61`, `Salário: R$ 4.850,00`, `Vale: R$ 900,00` e uma exceção com `702.115.638-40`: no Jaeger chegaram `CPF: [CPF REDIGIDO]`, `Salário: [SALÁRIO REDIGIDO]`, `Vale: R$ 900,00` e `falhou para [CPF REDIGIDO] ...`.

Lição registrada: a primeira versão da configuração tinha as instruções de span e de evento numa lista única. O `transform` infere um contexto por grupo, e com instruções de `spanevent` o grupo inteiro passou a rodar por evento: spans sem eventos (quase todos) chegavam ao Jaeger sem redação. Os itens que passam pela borda não pegaram o defeito porque, com a minimização, a aplicação nem manda mais CPF ao Collector; ele apareceu ao rodar a aplicação da `v1-baseline` com o Collector da `main`. A configuração agora tem um grupo por contexto, e o item `inc06-collector-redige-cpf-e-salario` reprova com a configuração antiga.
