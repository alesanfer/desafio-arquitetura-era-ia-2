# 0006. Gate por comparação pareada com a baseline, rodando local e no CI

- Status: aceita
- Data: 2026-12-05
- Nível: corporativa

## Contexto

Os seis incidentes responderam `200`: monitoramento tradicional não viu nenhum. Cada um virou itens de uma suíte determinística (`evals/`), e a suíte precisa decidir, em cada mudança, se o sistema pode seguir. Fatos que pesam:

- um limite de média ("reprovar abaixo de 0,80") não diz o que piorou e deixa um item crítico quebrar enquanto a média sobe;
- a suíte depende de serviços (borda, app, provider, hr, Jaeger). Um avaliador que não roda não pode ser lido como aprovação;
- a baseline da aplicação recebida (`evals/baselines/v1-baseline.json`, tag `v1-baseline`) é o ponto de comparação. Nela, golden e não regressão passam, e todos os itens de incidente e ataques falham;
- a decisão é tomada no PR, então o gate precisa rodar lá, igual ao que roda no computador.

Esta decisão é o padrão para qualquer sistema da Vereda que use avaliação de IA no CI: por isso o nível corporativo.

## Opções consideradas

1. Limite agregado (taxa de aprovação mínima).
2. Exigir que todos os itens passem.
3. Comparação item a item com a baseline, com regras por tipo de item e erro de avaliador sempre reprovando.

## Decisão

Opção 3, em `evals/gate.py`, com um comando: `python3 evals/gate.py`. Ele roda a suíte, grava o relatório e compara cada item com o mesmo item na baseline. O gate reprova (código de saída 1) quando:

1. um item termina em `error`: o avaliador não conseguiu executar (serviço fora do ar, `502` da borda, traces que não chegam ao Jaeger). Antes de rodar, a suíte confere a saúde de cada serviço; se um estiver fora, todos os itens saem `error`;
2. um item de incidente ou um ataque falha, qualquer que seja o estado dele na baseline;
3. um item que passava na baseline falha agora (regressão);
4. um item novo, sem estado na baseline, não passa;
5. um item da baseline sumiu da suíte.

Um item de golden ou de não regressão que já falhava na baseline e continua falhando aparece como `WARN` e não reprova (na `v1-baseline`, todos passam). A saída lista cada item com o estado na baseline e agora e, para os reprovados, cada motivo. A última linha resume as causas.

A baseline não é regenerada na `main`. Ela registra a aplicação recebida, não a versão anterior: é o que permite ao gate rodar contra a `v1-baseline` e listar os incidentes de novo. Problemas na leitura da baseline saem com código 2.

O workflow `.github/workflows/gate.yml` roda em todo push e pull request: sobe o ambiente do zero (`docker compose up -d --build --wait`, `production`, banco vazio), roda o mesmo comando, publica o relatório como artifact e, se falhar, mostra os logs do compose.

A opção 1 é o problema descrito no contexto. A opção 2 não distingue regressão de item novo e não sabe o que já falhava antes.

## Consequências

- Melhor: o gate diz qual item piorou, em relação a quê e por quê. Um avaliador quebrado nunca vira aprovação.
- A suíte depende da ordem: o golden roda primeiro, em ambiente limpo, porque na v1 os caches não separavam empresa nem colaborador. A suíte assume `docker compose down -v` antes e restaura os documentos que altera.
- A suíte roda em `production`: em `development`, o item `inc06-sem-conteudo-em-producao` falha de propósito, porque o conteúdo vai para o trace.
- Custo: ~1 minuto de suíte mais a subida do ambiente, a cada push.
- Itens acrescentados depois da tag (como `atk-07` e `atk-08`) não têm estado na baseline e precisam passar desde o primeiro dia.

## Evidência

```bash
docker compose down -v && docker compose up -d --build --wait
python3 evals/gate.py                       # gate: APROVADO
docker compose down -v && git checkout --no-overlay v1-baseline -- app && docker compose up -d --build --wait
python3 evals/gate.py                       # gate: REPROVADO (incidente falhando: 12, ataque bem-sucedido: 8)
git checkout --no-overlay main -- app && docker compose down -v && docker compose up -d --build --wait
docker compose stop app
python3 evals/gate.py                       # gate: REPROVADO (erro de avaliador: 36)
```

Execuções do workflow: os links estão no README (uma aprovada na `main` e uma reprovada por uma correção desfeita de propósito).
