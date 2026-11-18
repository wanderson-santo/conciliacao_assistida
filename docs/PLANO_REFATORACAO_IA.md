# Plano de Refatoração — Human-in-the-loop + Agentes de IA

## Objetivo

Evoluir o motor de conciliação para:

1. auto-conciliar apenas **1:1 e 1:N** com boa margem de certeza;
2. **excluir N:M** do auto-aceite (N:M só como sugestão);
3. inserir o **analista no loop** (aprovar/rejeitar/ajustar);
4. usar **agentes de IA especialistas** para classificar, diagnosticar e
   priorizar sugestões;
5. suportar **Cohere, Gemini e Claude** por trás de uma interface comum.

Princípio central: **o motor determinístico é a fonte da verdade**. A IA
não calcula somas, não escolhe índices e não decide sozinha um match; ela
classifica, explica e ranqueia candidatos já calculados pelo código.

---

## Etapas

### Etapa 0 — Fundação determinística (concluída)

- [x] Configuração de política de auto-aceite (`score_min_*`, `margem_min_*`,
      cardinalidade, dispersão).
- [x] Gate de confiança para 1:1 (otimização global) e 1:N/N:1.
- [x] Cálculo de margem contra a segunda melhor alternativa.
- [x] `executar_nm=False` por padrão.
- [x] Coleta de candidatos não aceitos em `ResultadoFinal.candidatos_rejeitados`.
- [x] Aba `Sugestoes_Preliminares` no Excel.
- [x] Correção do cache do `CompositeMatcher` (chave por índices, não valores).
- [x] Cópia isolada da configuração no caminho paralelo.
- [x] Testes de regressão (`pytest`).

### Etapa 1 — Camada multi-provedor + classificador (concluída)

- [x] Interface `LLMProvider` com resposta estruturada (JSON schema).
- [x] Adaptadores: Gemini, Claude, Cohere e Mock (offline/testes).
- [x] Cache de respostas em disco (chave por modelo + taxonomia + texto).
- [x] Redação/pseudonimização de CPF, CNPJ, e-mail, telefone e cartões.
- [x] Agente classificador: regras atuais primeiro; IA só no residual.
- [x] Modo `off`/`shadow`/`on` para rollout seguro.
- [x] Telemetria de chamadas/tokens/cache na aba `Agentes_IA`.
- [x] Degradação graciosa: qualquer falha mantém as regras.
- [x] Controles de IA nas UIs Streamlit e Flet.
- [x] Retry com backoff exponencial e limite de custo por execução
      (`ia_max_tentativas`, `ia_custo_max_por_execucao_usd`).

### Etapa 2 — Auditor/diagnóstico de matches (concluída)

- [x] Diagnóstico determinístico sempre presente (funciona com IA `off`).
- [x] Agente auditor interpreta apenas fatos já calculados (sem refazer contas).
- [x] `Conciliados` e `Auditoria_Detalhada` com `Diagnostico`,
      `Nivel_Risco`, `Recomendacao`, `Justificativa` e `Fatores_Risco`.
- [x] Sugestões da IA em colunas `*_IA` em `shadow`; substituição em `on`
      somente acima da confiança mínima.
- [x] Seleção por risco (`nenhum`/`apenas_risco`/`todos`) e limite de
      matches auditados para controlar custo.
- [x] Log de modelo, versão de prompt, tokens, latência e custo estimado.
- [x] Cache em disco por fatos + versão de prompt.
- [ ] Calibração das regras de risco com casos reais rotulados.

### Etapa 3 — Sugestões para o residual (concluída)

- [x] Gerador determinístico de candidatos para pendentes (1:1, 1:N, N:1).
- [x] Gerador N:M limitado (pares/trincas, com teto de grupos e aviso de
      truncamento), sempre fora do auto-aceite.
- [x] Aproveitamento dos candidatos recusados pelo gate (`origem=GATE`),
      descartando índices que foram conciliados em fases posteriores.
- [x] Ranking determinístico global (1:1 → 1:N/N:1 → N:M; score, diferença
      e confiança como desempate) e limites por item/execução.
- [x] Agente decisor apenas ranqueia/explica candidatos prontos, com cache,
      validação de schema, telemetria e fallback para o ranking determinístico.
- [x] `ResultadoFinal.sugestoes`, `estatisticas_sugestoes` e
      `estatisticas_decisor`.
- [x] Aba `Sugestoes_Analista` com ranking, linhas, somas, diferença,
      motivos e colunas `*_IA`.
- [x] Controles de sugestões e escopo do decisor nas UIs Streamlit e Flet.
- [x] Testes do gerador, gate, N:M, ranking, decisor (shadow/on/cache/falha)
      e integração no pipeline.
- [ ] Calibração do ranking e dos limites com casos reais rotulados.

### Etapa 4 — Revisão humana (concluída)

- [x] Persistência por execução (SQLite via `sqlite3` stdlib, sem dependência
      nova; tabela `execucoes` + `revisoes` + `historico`).
- [x] Fila de revisão com status `pendente/aprovado/rejeitado/ajustado`.
- [x] Registro de analista, timestamp e comentário (histórico de transições).
- [x] Reexportação do Excel com decisões humanas
      (`conciliacao/review/excel.py` grava colunas na aba
      `Sugestoes_Analista` de um Excel já gerado).
- [x] Aplicar decisões `aprovado`/`ajustado` de volta como matches no motor
      (`aplicar_decisoes_revisao=True` na Fase 0).
- [x] Interface web interativa de revisão no Streamlit (`app.py`), permitindo
      visualizar sugestões, filtrar, decidir (com analista/comentário/ajuste)
      e reexportar o Excel ou reexecutar aplicando as decisões.

### Etapa 5 — Qualidade e operação

- [ ] Conjunto dourado rotulado (100–300 casos).
- [ ] Métricas: precisão, recall, falso positivo, taxa de revisão.
- [ ] Painel de custos/latência dos agentes.
- [ ] Documentação e treinamento do analista.

---

## Interfaces previstas

```text
conciliacao/ai/
├── base.py              # LLMProvider, resposta estruturada, extração de JSON
├── schemas.py           # taxonomia e schemas de classificação/diagnóstico/ranking
├── adapters/
│   ├── gemini.py
│   ├── claude.py
│   ├── cohere.py
│   └── mock.py
├── agents/
│   ├── classifier.py
│   ├── auditor.py
│   └── decision.py
├── cache.py
├── cost.py
├── redaction.py
└── factory.py

conciliacao/suggestions/
├── __init__.py
└── generator.py         # candidatos determinísticos para o residual

conciliacao/review/
├── __init__.py
├── store.py              # persistência SQLite (execuções + decisões + histórico)
├── fila.py               # API de decisão (status, analista, ajuste, reversão)
├── excel.py              # reexportação de decisões em Excel existente
├── cli.py                # `python -m conciliacao.review`
└── __main__.py
```

## Decisões tomadas na Etapa 4

1. Persistência em **SQLite (stdlib)**, uma tabela por conceito (execuções,
   decisões, histórico) — evita dependência nova.
2. Identidade da sugestão: **tipo + linhas originais do Excel** (não posições
   de DataFrame). Decisões sobrevivem a reexecuções com os mesmos arquivos.
3. Decisão registrada **nunca** sobrescreve a anterior sem via explícita:
   a nova execução renova os dados do candidato e preserva o status humano.
4. Status decidir exigir analista identificado; `ajustado` exige o ajuste;
   `pendente` reverte.
5. Reexportação do Excel por **casamento chave (tipo + linhas)** — sem
   SQL, apenas lendo a aba já existente.
6. Aplicação no motor: decisões `aprovado` e `ajustado` são injetadas
   na Fase 0 quando `aplicar_decisoes_revisao=True`, travando os matches humanos
   antes de qualquer heurística e consumindo as linhas correspondentes.

## Decisões tomadas na Etapa 3

1. O gerador usa os mesmos solvers e o mesmo scoring do motor; a IA nunca
   calcula somas nem escolhe índices.
2. N:M entra apenas como sugestão, com cardinalidade limitada e teto de
   grupos para não explodir combinatorialmente.
3. O ranking é determinístico por padrão. O decisor só reordena em `on` e
   acima de `ia_confianca_min_decisao`; em `shadow` tudo fica nas colunas
   `*_IA`.
4. O escopo padrão do decisor é `apenas_gate`: os candidatos recusados
   pelo gate têm mais evidência e custam menos para explicar.
5. `Sugestoes_Preliminares` foi mantida como visão bruta; a fila principal
   do analista é `Sugestoes_Analista`.

## Decisões tomadas na Etapa 1

1. Provedor inicial: **Gemini Flash** (classificação em volume), com Claude
   reservado para o agente decisor e Cohere como alternativa.
2. **SDKs oficiais** (`google-genai`, `anthropic`, `cohere`), com import
   lazy e erro orientando a instalação via `requirements-ai.txt`.
3. **Redação de dados sensíveis desde o início** (`ia_redigir_dados=True`).
4. IA opera em `shadow` por padrão de rollout: só registra sugestões e não
   altera o resultado até validação do analista.

## Decisões pendentes

1. Restrições formais de LGPD/segredo financeiro (DPA, retenção, região).
2. UI oficial da revisão humana (Streamlit agora conta com painel interativo
   de revisão de sugestões, decisão e reexportação; CLI disponível como canal headless).
3. Conjunto dourado para medir precisão da classificação em `shadow` (Etapa 5).
4. Painel consolidado de métricas (precisão, recall, taxa de revisão humana).
