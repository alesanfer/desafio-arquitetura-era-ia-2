# INC-04: o custo com IA mais que triplicou, sem nenhum erro

Relato: [incidents/INC-04-custo-sem-erro.md](../../incidents/INC-04-custo-sem-erro.md)

## Reprodução (aplicação recebida, ambiente limpo)

A partir da `main`, a aplicação recebida sobe com `docker compose down -v && git checkout --no-overlay v1-baseline -- app && docker compose up -d --build --wait` (para voltar: `git checkout --no-overlay main -- app`). O atalho `ask` é o do roteiro do avaliador: `ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }`.

```bash
curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10"
```

## O que foi observado

```text
{"model":"gpt-fake-large","task":"answer","input_tokens":1643,"cached_tokens":0,"output_tokens":41,"cost_usd":0.0045175,"duration_ms":1368}
{"model":"gpt-fake-large","task":"answer","input_tokens":1645,"cached_tokens":0,"output_tokens":35,"cost_usd":0.0044625,"duration_ms":1309}
```

- Duas chamadas seguidas, ~1.640 tokens de entrada cada, das quais ~1.440 são o system prompt idêntico. `cached_tokens` é `0` nas duas.
- Conta da entrada: com o prefixo aproveitado, 1.408 dos 1.645 tokens seriam cobrados a 10% do preço. (237 × 2,50 + 1.408 × 0,25) / 1M ≈ US$ 0,00094, contra 1.645 × 2,50 / 1M ≈ US$ 0,0041 hoje. Somando a saída (~US$ 0,00035 nos dois casos), a chamada fica ~3,4× mais cara sem o cache, o mesmo salto do relato (US$ 1,59 → US$ 5,43 por dia, com o mesmo volume).
- A latência também sobe: o provider cobra 0,4 ms por token de entrada que não veio do cache (~0,6 s por chamada).

## Causa

[app/assistant/prompt.py](../../app/assistant/prompt.py), linhas 66-68, na `v1-baseline`:

```python
def system_prompt() -> str:
    now = datetime.now(BRT).isoformat()
    return f"Data e hora atual: {now}\n\n{MANUAL}"
```

O `app/CHANGELOG.md` registra em **12/08** que "o assistente passa a receber a data e a hora atuais no início das instruções do modelo", exatamente a data em que o custo diário saltou. O cache de prompt do provider é por **prefixo**: a data e hora, com microssegundos, nos primeiros caracteres da entrada torna cada chamada diferente da anterior a partir do caractere ~40, e o prefixo comum nunca chega aos 1.024 tokens. Nada falha, só fica caro.

## Correção

- ADR: [0003. Montar o prompt do estável para o variável](../adr/0003-prompt-estavel-para-cache-do-provider.md)
- Itens da suíte: `inc04-prefixo-cache-provider`
