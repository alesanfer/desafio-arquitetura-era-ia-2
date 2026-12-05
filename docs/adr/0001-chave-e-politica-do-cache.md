# 0001. Pôr na chave do cache tudo de que a resposta depende, e não cachear resposta pessoal

- Status: aceita
- Data: 2026-12-05
- Nível: solução
- Incidentes: [INC-01](../incidents/INC-01.md), [INC-02](../incidents/INC-02.md)

## Contexto

O `/ask` consulta o cache exato e o cache semântico antes de qualquer outra etapa. Na aplicação recebida:

- a chave do cache exato era só a pergunta normalizada, e o cache semântico buscava o vizinho mais próximo entre as respostas de todas as empresas. O Bruno (Boreal) recebeu o vale-refeição da Estrela com `origin: semantic_cache`, sem nenhuma chamada `answer` em `/admin/calls` (INC-01);
- a resposta a uma pergunta pessoal ("Quantos dias de férias eu tenho?") era gravada nos caches como qualquer outra. O Carlos recebeu o saldo da Ana (18 em vez de 7), com `origin: exact_cache`, e continuou recebendo 18 depois que o `hr-fake` mudou o saldo dele para 5 (INC-02).

Uma resposta depende de três coisas: a pergunta, a base de documentos da empresa (que a empresa define) e, nas perguntas pessoais, os dados de uma pessoa naquele momento. O cache só pode devolver uma resposta quando todas as dependências dela são iguais às da pergunta atual.

Restrições: os dois caches continuam existindo e servindo o que pode ser reaproveitado. Desligar o cache resolve os dois incidentes e devolve a fatura do INC-04.

## Opções consideradas

1. Desligar os caches.
2. Empresa na chave dos dois caches; respostas pessoais com a empresa, o colaborador e um hash dos dados do `hr-fake` na chave.
3. Empresa na chave dos dois caches; respostas pessoais nunca são lidas nem gravadas nos caches.

## Decisão

Opção 3.

- **Empresa na chave.** O cache exato usa `sha256(tenant_id + "\n" + pergunta normalizada)` e guarda `tenant_id` na linha; a busca do cache semântico tem `WHERE tenant_id = %s` (`app/assistant/cache.py`). Uma resposta gerada para uma empresa não é alcançável por outra, por nenhum dos dois caches.
- **Resposta pessoal não é reaproveitável.** Quando `hr.is_personal(question)` é verdadeiro, o `/ask` não lê nem grava nos caches (`app/assistant/main.py`, `cacheable = not personal`). Ela sempre consulta o `hr-fake`, que é a fonte de verdade, e chama o modelo.

A opção 2 manteria cache para perguntas pessoais, mas exigiria consultar o `hr-fake` antes do cache para calcular a chave. Nesse ponto, o que se economiza é só a chamada ao modelo de uma pergunta que o mesmo colaborador repete, e o risco de errar a chave é vazar o dado de uma pessoa para outra. O ganho não paga o risco.

A regra é conservadora de propósito: a decisão usa a mesma detecção por palavras-chave da aplicação recebida (`eu`, `meu`, `minha`...), e uma pergunta marcada como pessoal sem colaborador identificado (token do RH) também não é cacheada. Errar para o lado de não cachear custa uma chamada; errar para o outro lado repete o INC-02.

## Consequências

- Melhor: nenhuma resposta cruza empresas; o saldo e os benefícios de cada um vêm sempre do `hr-fake` atual.
- Preservado: a mesma pergunta de política, feita por outro colaborador da mesma empresa, continua vindo do cache, sem chamada ao modelo.
- Pior: perguntas pessoais sempre chamam o modelo. O custo delas cai com o ADR 0003 (prefixo cacheado no provider), mas não some.
- A ver: se a detecção de pergunta pessoal deixar escapar uma pergunta que usa dados do colaborador, ela seria cacheada. Hoje isso é impossível por construção: os dados do colaborador só entram no prompt quando `is_personal` é verdadeiro, e é a mesma condição que desliga o cache.
- O schema mudou (`tenant_id` nas duas tabelas): subir com o volume limpo (`docker compose down -v`).

## Evidência

Itens da suíte: `inc01-vr-boreal-depois-da-estrela`, `inc01-mesma-pergunta-outra-empresa`, `inc01-va-estrela-depois-da-boreal`, `inc02-saldo-carlos-depois-da-ana`, `inc02-saldo-atualizado-no-hr`, `inc02-beneficios-daniela-depois-do-bruno`. Não regressão: `reg-cache-mesma-empresa` e `reg-cache-semantico-mesma-empresa` (origin de cache, `new_answer_calls: 0`).

```bash
ask tok-ana    "Qual o valor do vale-refeição?"     # R$ 35,00
ask tok-bruno  "qual é o valor do vale-refeição?"   # origin model, sem R$ 35,00 e sem vale-refeicao
ask tok-carlos "Qual o valor do vale-refeição?"     # origin exact_cache; nenhuma chamada answer nova
ask tok-carlos "Quantos dias de férias eu tenho?"   # 7 dias, origin model
curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E002 -H "Content-Type: application/json" -d '{"vacation_days": 5}'
ask tok-carlos "Quantos dias de férias eu tenho?"   # 5 dias
```

No Jaeger, o span raiz `ask` traz `app.personal` e `app.cacheable`; numa pergunta pessoal não há spans `cache.exact.lookup`, `cache.semantic.lookup` nem `cache.write`.
