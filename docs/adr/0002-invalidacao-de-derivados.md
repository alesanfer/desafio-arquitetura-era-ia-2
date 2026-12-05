# 0002. Invalidar todo o estado derivado da base quando ela muda

- Status: aceita
- Data: 2026-12-05
- Nível: solução
- Incidente: [INC-03](../incidents/INC-03.md)

## Contexto

O RH removeu o `auxilio-academia`, a remoção respondeu com sucesso e o documento sumiu da lista, mas o assistente continuou respondendo `R$ 80,00` e citando o documento. Duas falhas, que o `origin` separa:

- pergunta já feita: `origin: exact_cache`. A resposta derivada do documento continuava nos caches;
- pergunta nova: `origin: model`. A tabela `chunks` ainda tinha 2 trechos do `auxilio-academia`. O `reindex` só percorria os documentos que existem, então um documento removido nunca entrava no laço e os trechos ficavam órfãos.

Na atualização de um documento (home-office de R$ 150,00 para R$ 200,00), o índice era refeito certo, mas a Daniela recebia R$ 150,00 do cache.

A base de documentos é a fonte; o índice (`chunks`) e as respostas guardadas (`answer_cache`, `semantic_cache`) são derivados dela, e todos precisam acompanhar cada mudança.

## Opções consideradas

1. Apagar os trechos do documento no `DELETE` e deixar os caches expirarem por tempo (TTL).
2. `reindex` reconcilia o índice com a base (inclusive remoções) e, quando o índice muda, apaga as respostas guardadas da empresa na mesma transação.
3. Uma versão da base por empresa, incrementada a cada mudança e incluída na chave dos caches; as entradas antigas ficam inalcançáveis.

## Decisão

Opção 2, em `app/assistant/knowledge.py` (`reindex`) e `app/assistant/cache.py` (`invalidate_tenant`):

- O `reindex` compara o índice com a base: documentos novos ou alterados têm **todos** os trechos trocados; trechos de `doc_id` que não existe mais em `documents` são apagados (`summary["removed"]`). Documentos sem mudança são pulados, como antes. A operação é idempotente: rodar de novo sem mudança não altera nada.
- Se algo foi indexado ou removido, as respostas da empresa nos dois caches são apagadas na mesma transação da troca dos trechos (`summary["answers_invalidated"]`). A invalidação é por empresa, porque uma resposta pode ter usado qualquer trecho da base dela.
- Publicar e remover documentos passam pelo mesmo `reindex`, então não existe caminho que mude a base sem invalidar os derivados.

A opção 1 deixa a resposta errada no ar durante todo o TTL, que é exatamente o incidente. A opção 3 também resolve, e ainda fecha a corrida entre uma resposta em andamento e a invalidação, mas exige uma tabela de versões e mais uma consulta por pergunta. A concorrência está fora do escopo deste desafio, e a opção 2 é mais simples de verificar no banco.

## Consequências

- Melhor: depois de uma remoção ou atualização, nenhuma resposta usa o conteúdo antigo, seja a pergunta nova ou repetida.
- Pior: qualquer publicação esvazia o cache da empresa inteira, e as perguntas seguintes vão ao modelo até o cache encher de novo. Publicações são raras perto do volume de perguntas, e o custo dessas chamadas é reduzido pelo ADR 0003.
- Risco residual: uma pergunta que já estava em andamento durante a publicação pode gravar no cache uma resposta montada com os trechos antigos. É concorrência, fora do escopo; a opção 3 é o caminho se isso virar problema.
- Publicar um documento idêntico ao atual não invalida nada (`indexed` e `removed` vazios).

## Evidência

Itens da suíte: `inc03-revogado-pergunta-ja-feita`, `inc03-revogado-pergunta-nova`, `inc03-versao-alterada` (inclui uma pergunta sobre a seção que deixou de existir na nova versão).

```bash
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
# {"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":[...],"removed":["auxilio-academia"],"answers_invalidated":N}}
docker compose exec -T postgres psql -U vereda -d vereda \
  -c "SELECT count(*) FROM chunks WHERE doc_id='auxilio-academia'"            # 0
ask tok-carlos "Qual o valor do auxílio academia?"                            # sem R$ 80,00, origin model
```

No Jaeger, o span `knowledge.reindex` traz `app.reindex.indexed`, `app.reindex.removed` e `app.reindex.answers_invalidated`.
