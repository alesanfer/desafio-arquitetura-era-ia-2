# 0003. Montar o prompt do estável para o variável

- Status: aceita
- Data: 2026-12-05
- Nível: software
- Incidente: [INC-04](../incidents/INC-04.md)

## Contexto

A fatura do provider foi de US$ 1,59 para US$ 5,43 por dia a partir de 12/08, com o mesmo volume de chamadas e nenhum erro. O `app/CHANGELOG.md` registra, em 12/08, a data e a hora atuais no início das instruções do modelo.

O cache de prompt do provider é por prefixo: a partir de 1.024 tokens em comum com uma chamada dos últimos 5 minutos, a entrada repetida custa 10% do preço. A aplicação recebida montava `Data e hora atual: <ISO com microssegundos>` como primeira linha do system prompt. A entrada de cada chamada diferia da anterior a partir do caractere ~40, e `cached_tokens` era sempre `0`, mesmo com ~1.440 tokens de manual idênticos em todas as chamadas.

A feature de 12/08 é requisito: o modelo continua recebendo a data e a hora atuais em toda chamada.

## Opções consideradas

1. Tirar a data e a hora do prompt.
2. Arredondar a data e a hora (por exemplo, para a hora cheia) e mantê-las no início.
3. Ordenar o prompt do mais estável para o mais variável: manual fixo primeiro, data e hora no fim do system prompt, pergunta e contexto na mensagem do usuário.

## Decisão

Opção 3, em `app/assistant/prompt.py` (`system_prompt`): `MANUAL` primeiro, `Data e hora atual: ...` na última linha do system prompt.

A entrada serializada fica `<|system|>` + manual (~1.440 tokens, idêntico em toda chamada) + data e hora + `<|user|>` + pergunta e contexto. O prefixo comum entre duas chamadas é o manual inteiro, arredondado para baixo em blocos de 128: **1.408 tokens** cobrados a 10%.

A opção 1 quebra a feature. A opção 2 ainda zera o cache a cada virada de hora, e qualquer mudança futura no formato volta a quebrar tudo, porque o problema é a posição, não a precisão.

Regra para quem mexer no prompt depois: nada que mude por chamada (data, empresa, colaborador, pergunta, contexto) entra antes do manual.

## Consequências

- Melhor: a entrada de cada chamada custa (237 × 2,50 + 1.408 × 0,25) / 1M ≈ US$ 0,00094 em vez de US$ 0,0041; somando a saída, a chamada fica ~3,4 vezes mais barata, o salto do relato. A latência também cai (~0,56 s a menos por chamada, a 0,4 ms por token não cacheado).
- O ganho depende de outra chamada nos 5 minutos anteriores; com tráfego baixo, a primeira chamada de cada janela paga o preço cheio.
- A ver: o manual precisa continuar acima de 1.024 tokens e idêntico entre chamadas. O item da suíte quebra se alguém puser algo variável na frente.

## Evidência

Item da suíte: `inc04-prefixo-cache-provider` (duas perguntas seguidas, a segunda com `cached_tokens >= 1024`). Na `main`: `cached_tokens: 1408`.

```bash
curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10"     # a chamada answer mais recente: "cached_tokens": 1408
```

No Jaeger, o span `chat gpt-fake-large` traz `gen_ai.usage.cache_read.input_tokens: 1408`. Em `development`, o atributo `gen_ai.input.messages` mostra o system prompt terminando em `Data e hora atual: ...`: a feature de 12/08 continua lá.
