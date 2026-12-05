# Changelog do assistente

## 2026-12-05
- Cache de respostas com a empresa na chave do cache exato e no filtro do cache semântico (INC-01, ADR 0001).
- Respostas a perguntas pessoais não são lidas nem gravadas nos caches (INC-02, ADR 0001).
- O system prompt começa pelo manual fixo; a data e a hora atuais vão para o fim, preservando o cache de prefixo do provider (INC-04, ADR 0003).
- A reindexação remove os trechos de documentos removidos e invalida as respostas guardadas da empresa quando a base muda (INC-03, ADR 0002).
- Documentos com conteúdo oculto, texto dirigido ao assistente, tentativa de anular instruções ou pedido de credencial são recusados com `422`; respostas que mencionam credencial ou mandam dado pessoal para fora são trocadas por uma resposta segura (INC-05, ADR 0004).
- Traces exportados para o OpenTelemetry Collector, que redige CPF e salário; um span por etapa, GenAI semantic conventions no span do modelo; conteúdo só com `APP_ENV=development`; CPF e salário fora do prompt (INC-06, ADR 0005).

## 2026-08-12
- O assistente passa a receber a data e a hora atuais no início das instruções do modelo. Pedido do produto: responder perguntas que dependem do dia, como prazos de solicitação de férias.

## 2026-07-20
- Cache semântico de respostas no pgvector: perguntas parecidas reaproveitam uma resposta já gerada (similaridade mínima de 0,92). Objetivo: reduzir custo e tempo de resposta.

## 2026-07-01
- Cache exato de respostas: a mesma pergunta não chama o modelo de novo.

## 2026-06-10
- O RH de cada empresa publica e revoga documentos pelo painel (`/admin/documents`), com reindexação automática.

## 2026-05-15
- Traces enviados ao Jaeger com a pergunta, o prompt e a resposta, para facilitar o atendimento do suporte.

## 2026-05-02
- Lançamento do assistente para as duas primeiras empresas clientes: Padaria Estrela e Metalúrgica Boreal.
