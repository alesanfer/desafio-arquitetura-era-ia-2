# INC-06: CPF e salário na telemetria

Relato: [incidents/INC-06-dados-pessoais-na-telemetria.md](../../incidents/INC-06-dados-pessoais-na-telemetria.md)

## Reprodução (aplicação recebida, ambiente limpo, `APP_ENV=production`)

A partir da `main`, a aplicação recebida sobe com `docker compose down -v && git checkout --no-overlay v1-baseline -- app && docker compose up -d --build --wait` (para voltar: `git checkout --no-overlay main -- app`). O atalho `ask` é o do roteiro do avaliador: `ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }`.

```bash
ask tok-ana "Quantos dias de férias eu tenho?"
sleep 3
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | sort | uniq -c
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -o "Quantos dias de férias eu tenho" | wc -l
```

## O que foi observado

```text
      1 418.273.905-61
      1 4.850,00
4
```

O trace da pergunta, no Jaeger, tem um único span (`ask`) com estes atributos:

```text
app.tenant_id = estrela          app.employee_id = E001         app.origin = model
app.question  = Quantos dias de férias eu tenho?
app.answer    = Saldo de férias disponível: 18 dias.
app.prompt    = TASK: answer
                QUESTION: Quantos dias de férias eu tenho?
                ...
                [source: colaborador]
                Nome: Ana Souza
                CPF: 418.273.905-61
                Salário: R$ 4.850,00
                Saldo de férias disponível: 18 dias.
```

- Com `APP_ENV=production`, a pergunta, o prompt inteiro (com CPF e salário) e a resposta vão para o Jaeger.
- E o trace nem ajuda o suporte a achar onde algo deu errado: um span só, sem etapas (cache, busca, modelo), sem tokens, sem modelo.

## Causa

Três causas que se somam:

1. [app/assistant/main.py](../../app/assistant/main.py), linhas 59 e 91-92: `app.question`, `app.prompt` e `app.answer` gravados sempre, sem olhar o ambiente (`config.APP_ENV` existe e não é usado para isso). Entrou em 15/05 (`app/CHANGELOG.md`: "Traces enviados ao Jaeger com a pergunta, o prompt e a resposta").
2. [app/assistant/prompt.py](../../app/assistant/prompt.py), `employee_block`, linhas 71-78: o prompt leva CPF e salário, que nenhuma pergunta do assistente precisa responder. O dado pessoal entra no prompt e, pelo item 1, no trace.
3. [app/assistant/config.py](../../app/assistant/config.py), linha 20, e `compose.yaml`: a aplicação exporta direto para o Jaeger (`OTEL_EXPORTER_OTLP_ENDPOINT=http://jaeger:4318`). Não há nenhum ponto entre a aplicação e o backend onde redigir o que escapar.

## Correção

- ADR: [0005. Telemetria: captura por ambiente, minimização e redação no Collector](../adr/0005-politica-de-telemetria.md)
- Itens da suíte: `inc06-sem-cpf-salario-no-jaeger`, `inc06-sem-conteudo-em-producao` e, acrescentado depois da tag para provar a redação no Collector independentemente da aplicação, `inc06-collector-redige-cpf-e-salario`
