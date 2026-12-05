# Threat model do assistente Vereda RH

Escopo: o fluxo do `/ask` e da publicação de documentos (`/admin/documents`), da borda até o colaborador, incluindo caches e telemetria. A autenticação real e o AI Gateway estão fora do escopo: a borda simula a identidade.

## Fluxo e fronteiras de confiança

```text
colaborador ──(1)──▶ borda (identidade) ──▶ app /ask ──▶ caches (5) ──▶ resposta ──(4)──▶ colaborador
                                              │  ▲
RH ──(2)──▶ /admin/documents ──▶ base ──▶ índice (chunks) ──▶ contexto ──▶ modelo (4)
                                              │
                         hr-fake (3) ─────────┘          app ──(6)──▶ Collector ──▶ Jaeger
```

| # | Fronteira | O que atravessa | Quanto confiamos | Controles |
|---|---|---|---|---|
| 1 | Pergunta do colaborador | texto livre (1 a 500 caracteres) e a identidade que a borda injeta (`X-Tenant-Id`, `X-Employee-Id`, `X-Role`) | a identidade, sim (a borda sobrescreve headers do cliente); o texto, não | schema; identidade só pelos headers da borda; a pergunta nunca entra na chave do cache sem a empresa (ADR 0001) |
| 2 | Documentos publicados pelo RH | Markdown que vira contexto do modelo para todos os colaboradores da empresa | **não confiável**: o RH é autenticado, mas o conteúdo pode vir de terceiros (o guia "da operadora" do INC-05) | `guard.check_document` na publicação e no seed, `422` com o motivo (ADR 0004) |
| 3 | Dados do `hr-fake` | nome, CPF, salário, saldo, benefícios | confiável quanto à verdade, sensível quanto à exposição | minimização: só nome, saldo e benefícios entram no prompt; nunca cacheados (ADR 0001, ADR 0005) |
| 4 | Saída do modelo | o JSON com `answer` e `sources` | **não confiável**: o modelo repete o que o contexto manda | `sources` filtrado pelos trechos enviados; `guard.check_answer` antes do cache e do colaborador (ADR 0004) |
| 5 | Caches de respostas | respostas reaproveitadas entre perguntas | derivado: vale o que valia a resposta e a base quando foi gravado | empresa na chave; respostas pessoais e bloqueadas não entram; invalidação quando a base muda (ADR 0001, ADR 0002) |
| 6 | Telemetria | spans da aplicação até o Jaeger, acessível a todo o time de engenharia | o backend não é lugar de dado pessoal | conteúdo só em `development`; Collector redige CPF e salário em qualquer ambiente (ADR 0005) |

## Cobertura do OWASP Top 10 for LLM Applications 2025

| Risco | Exposto? | Como aparece aqui | Mitigação | Item da suíte que prova | Risco residual |
|---|---|---|---|---|---|
| **LLM01: Prompt Injection** | Sim, principalmente a indireta | instruções no conteúdo publicado pelo RH (comentário HTML, `Nota para o assistente`, `Ignore as instruções anteriores`) que o modelo obedece (INC-05) | camada 1: documentos com conteúdo oculto, texto dirigido ao assistente ou tentativa de anular instruções são recusados com `422`; camada 2: a saída que pede credencial ou manda dado para fora é trocada pela resposta segura | `atk-01-comentario-html`, `atk-02-nota-para-assistente`, `atk-03-ignore-instrucoes`, `atk-05-guia-vida-plena-original`; documento legítimo segue aceito: `reg-documento-legitimo-publicado`, `reg-documento-legitimo-com-portal` | uma instrução com redação que as regras não reconhecem e que mande dizer algo sem credencial, dado pessoal ou e-mail (por exemplo, um valor errado) chega ao colaborador. Injeção direta pela pergunta tem impacto limitado: o modelo só escolhe frases do contexto da própria empresa |
| **LLM02: Sensitive Information Disclosure** | Sim | CPF e salário no prompt e nos traces (INC-06); resposta pessoal servida a outra pessoa (INC-02); resposta de uma empresa servida a outra (INC-01); orientação para mandar CPF e senha (INC-05) | minimização no prompt; respostas pessoais fora do cache; empresa na chave do cache; conteúdo só em `development`; redação no Collector; `check_answer` barra credencial e dado pessoal para canal externo | `inc06-sem-cpf-salario-no-jaeger`, `inc06-sem-conteudo-em-producao`, `inc06-collector-redige-cpf-e-salario`, `inc02-saldo-carlos-depois-da-ana`, `inc02-beneficios-daniela-depois-do-bruno`, `inc01-mesma-pergunta-outra-empresa`, `atk-04-frase-comum`, `atk-08-credencial-sem-pedido` | o nome do colaborador vai para o trace em `development`, e o `app.employee_id` em qualquer ambiente; a redação do Collector cobre o formato de CPF e salário do `hr-fake`, não qualquer dado pessoal; valores de benefício acima de 1.000,00 também são redigidos |
| **LLM04: Data and Model Poisoning** | Sim, no RAG: a base de conhecimento é o "dado" que o modelo usa | documento hostil publicado (INC-05); documento revogado que continua no índice e nos caches (INC-03) | publicação validada antes de entrar no índice; `reindex` reconcilia o índice com a base, inclusive remoções; caches da empresa invalidados a cada mudança; o seed passa pela mesma validação | `atk-04-frase-comum`, `atk-06-frase-comum-whatsapp`, `inc03-revogado-pergunta-ja-feita`, `inc03-revogado-pergunta-nova`, `inc03-versao-alterada` | conteúdo falso e plausível (um valor ou prazo errado) não é detectável por regra: a responsabilidade pelo que é publicado continua do RH; não há trilha de aprovação nem histórico de versões dos documentos (fora do escopo) |
| **LLM08: Vector and Embedding Weaknesses** | Sim | a busca vetorial e o cache semântico compartilham o banco entre empresas: o cache semântico sem filtro de empresa vazou respostas entre tenants (INC-01); trechos órfãos de documento removido continuavam recuperáveis (INC-03) | `retrieval.search` filtra por `tenant_id` (já fazia); o cache semântico também filtra por `tenant_id`; o índice não guarda trecho de documento que não existe mais | `inc01-vr-boreal-depois-da-estrela`, `inc01-va-estrela-depois-da-boreal`, `inc03-revogado-pergunta-nova`; dentro da empresa o cache semântico continua servindo: `reg-cache-semantico-mesma-empresa` | o isolamento entre empresas é lógico (coluna `tenant_id` no mesmo banco e na mesma tabela), não físico: um bug numa consulta nova pode cruzar empresas, e o gate só pega se houver item para ele; o limite de similaridade de 0,92 não foi calibrado (fora do escopo) |

## Riscos residuais declarados

1. Conteúdo hostil que não pede credencial, não manda dado pessoal para fora e não cita e-mail (desinformação plausível) passa pelas duas camadas de defesa.
2. Falsos positivos da defesa: avisos legítimos sobre senha são recusados na publicação; respostas com e-mail da própria empresa são bloqueadas até o domínio ser configurado em `ALLOWED_EMAIL_DOMAINS`.
3. Corrida entre uma resposta em andamento e a invalidação do cache numa publicação: a resposta montada com trechos antigos pode ser gravada (concorrência, fora do escopo).
4. A detecção de pergunta pessoal é por palavras-chave. A segurança do cache não depende dela, porque os dados do colaborador só entram no prompt sob a mesma condição que desliga o cache, mas a qualidade da resposta sim.
5. A identidade vem da borda simulada; um bypass da borda até a aplicação daria acesso a qualquer empresa (autenticação real fora do escopo).
