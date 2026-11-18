# 📊 Motor de Conciliação Financeira - Documentação Oficial

## 1. Visão Geral

O **Motor de Conciliação Financeira** é uma aplicação em Python projetada para automatizar o cruzamento de lançamentos contábeis entre duas fontes de dados (tipicamente o **Razão Contábil** e o **Extrato Bancário**).

A aplicação lida com o clássico problema de *Subset Sum* (Soma de Subconjuntos) aplicável a finanças, resolvendo não apenas correspondências diretas (1 para 1), mas também composições complexas (1 para N, N para 1 e N para M), combinando heurísticas de alta performance com algoritmos de Programação Linear Inteira (ILP) usando o *solver* PuLP.

---

## 2. Arquitetura do Sistema

O sistema foi construído visando robustez, modularidade e escalabilidade, adotando padrões de projeto de engenharia de software:

### Padrão Pipeline

Orquestra a passagem de dados pelos diversos níveis de conciliação. Apenas os registros não conciliados em uma fase seguem para a próxima.

### Padrão Strategy

Os algoritmos de correspondência (*Matchers*) são intercambiáveis, todos herdando de uma classe base. Isso permite adicionar novas lógicas de conciliação sem alterar o motor principal.

### Padrão Factory

O `SolverFactory` decide em tempo de execução qual motor matemático utilizar:

- Força bruta para até 15 elementos.
- Programação Linear Inteira (PuLP) para conjuntos maiores.

Essa abordagem protege o sistema contra explosão combinatória.

---

## 3. Estrutura de Diretórios

A aplicação exige que a arquitetura de pastas siga o layout abaixo:

```text
meu_projeto/
│
├── conciliacao/
│   ├── __init__.py
│   ├── config.py
│   ├── exporter.py
│   ├── pipeline.py
│   │
│   ├── ai/
│   │   ├── agents/
│   │   │   ├── classifier.py
│   │   │   ├── auditor.py
│   │   │   └── decision.py
│   │   ├── adapters/
│   │   ├── base.py
│   │   ├── cache.py
│   │   ├── cost.py
│   │   ├── factory.py
│   │   ├── redaction.py
│   │   └── schemas.py
│   │
│   ├── core/
│   │   ├── __init__.py
│   │   ├── confidence.py
│   │   └── models.py
│   │
│   ├── matchers/
│   │   ├── __init__.py
│   │   ├── base.py
│   │   ├── composite.py
│   │   └── nm_matcher.py
│   │
│   ├── preprocessing/
│   │   ├── __init__.py
│   │   ├── annulment.py
│   │   └── loader.py
│   │
│   ├── suggestions/
│   │   ├── __init__.py
│   │   └── generator.py
│   │
│   ├── review/
│   │   ├── __init__.py
│   │   ├── store.py        # persistência SQLite da fila
│   │   ├── fila.py         # API de decisão (status/analista/histórico)
│   │   ├── excel.py        # reexportação de decisões no Excel
│   │   ├── cli.py          # python -m conciliacao.review
│   │   └── __main__.py
│   │
│   └── solvers/
│       ├── __init__.py
│       └── solver_factory.py
│
├── tmp/
├── main.py
└── app.py
```

### Descrição dos Componentes

| Arquivo | Responsabilidade |
|----------|------------------|
| `config.py` | Parâmetros e configurações padrão |
| `exporter.py` | Geração do Excel de saída |
| `pipeline.py` | Orquestração das fases de conciliação |
| `models.py` | Dataclasses, enums e tipagens |
| `confidence.py` | Gate de auto-aceite (score + margem) |
| `base.py` | Interface abstrata dos Matchers |
| `composite.py` | Conciliações 1:1, 1:N e N:1 |
| `nm_matcher.py` | Conciliações N:M |
| `annulment.py` | Limpeza de lançamentos anulados |
| `loader.py` | Leitura e validação dos arquivos |
| `solver_factory.py` | Seleção do solver adequado |
| `suggestions/generator.py` | Candidatos determinísticos para o residual |
| `review/store.py` | Persistência SQLite da fila de revisão |
| `review/fila.py` | Decisões do analista (status, comentário, histórico) |
| `review/excel.py` | Reexportação de decisões em Excel existente |
| `review/cli.py` | CLI `python -m conciliacao.review` |
| `ai/agents/` | Classificador, auditor e decisor (opcional) |

---

## 4. Fases de Processamento (Pipeline)

A conciliação é executada em formato de funil. As regras mais rápidas e seguras são executadas primeiro.

### Nível 0: Limpeza de Anulados (Zero-Sum)

#### O que faz

Procura lançamentos no mesmo período com:

- Mesmo valor absoluto
- Sinais opostos

Exemplo:

```text
+500,00
-500,00
```

#### Objetivo

Eliminar estornos e lançamentos compensatórios antes da conciliação principal.

---

### Nível 1: Conciliação Exata (1:1)

#### O que faz

Localiza correspondências exatas entre Razão e Extrato.

#### Técnica

Utiliza índice invertido para reduzir a complexidade computacional.

---

### Nível 2: Composição (1:N)

#### O que faz

Busca múltiplos lançamentos no Extrato cuja soma corresponda a um único lançamento do Razão.

#### Técnica

**Até 15 candidatos**

- Força bruta (heurística)

**Entre 16 e 35 candidatos**

- Programação Linear Inteira (PuLP)

---

### Nível 3: Composição Inversa (N:1)

#### O que faz

Procura múltiplos lançamentos do Razão que componham um único lançamento do Extrato.

#### Técnica

Reutiliza a mesma lógica do nível anterior invertendo as bases.

---

### Nível 4: Meet in the Middle (N:M)

#### O que faz

Compara subconjuntos dos dois lados.

Exemplo:

```text
2 lançamentos do Razão
=
3 lançamentos do Extrato
```

#### Técnica

Meet-in-the-Middle com cardinalidade limitada.

Normalmente:

```text
Máximo de 4 elementos por grupo
```

> **Importante (versão atual):** a Fase 5 vem **desativada por padrão**
> (`executar_nm=False`). Casos N:M não são conciliados automaticamente;
> eles devem ser avaliados por um analista ou sugeridos por agentes de IA.
> Para reativar o comportamento antigo, use `executar_nm=True`.

---

### Nível de Confiança e Auto-Aceite (Human-in-the-loop)

O motor só concilia automaticamente o que tem evidência forte e baixa
ambiguidade. Um match é auto-aceito quando atende, simultaneamente:

- diferença de valor dentro da tolerância (e, para 1:N, idealmente zero);
- score operacional acima do mínimo configurado;
- margem suficiente sobre a segunda melhor alternativa;
- cardinalidade e dispersão de datas dentro dos limites (para 1:N).

O que não passa no gate **não é descartado**: fica pendente e é registrado
na aba `Sugestoes_Preliminares` do Excel, com o motivo da não aceitação.
A partir da Etapa 3, esses candidatos e o residual determinístico também
alimentam a aba `Sugestoes_Analista`, já ranqueada para a revisão humana.

Parâmetros principais em `ConciliacaoConfig`:

| Parâmetro | Padrão | Significado |
|---|---:|---|
| `score_min_11` | 80 | Score operacional mínimo para 1:1 |
| `margem_min_11` | 10 | Margem mínima sobre o 2º melhor 1:1 |
| `score_min_1n` | 85 | Score operacional mínimo para 1:N |
| `margem_min_1n` | 12 | Margem mínima sobre a 2ª melhor solução 1:N |
| `max_itens_1n_auto` | 3 | Cardinalidade máxima no auto-aceite 1:N |
| `max_dispersao_dias_1n` | 15 | Dispersão máxima de datas no grupo 1:N |
| `executar_nm` | `False` | Liga/desliga a Fase 5 (N:M) |

---

## 4.1 Agentes de IA (opcional)

A camada de IA é **opcional e não substitui o motor determinístico**. Ela
não calcula somas, não escolhe índices e não decide matches: apenas
classifica, explica e ranqueia candidatos já calculados pelo código.

### Modos

| Modo | Comportamento |
|---|---|
| `off` (padrão) | Nenhuma chamada externa. Motor 100% determinístico. |
| `shadow` | A IA classifica em paralelo e grava `Classificacao_IA`, `Confianca_IA` e `Classificacao_Origem`. **Não altera** o resultado. |
| `on` | A IA pode substituir a `Classificacao` (quando o rótulo é válido, não é `OUTROS` e a confiança atinge o mínimo), o diagnóstico do match e a ordem das sugestões do residual (quando a confiança atinge o mínimo). |

Qualquer falha (SDK ausente, chave inválida, timeout, resposta fora do
schema) mantém a classificação por regras e gera um aviso na aba
`Avisos_Auditoria`. A telemetria do agente (chamadas, cache hits, tokens,
erros) aparece na aba `Agentes_IA`.

### Provedores suportados

| Provedor | Variável de ambiente padrão | Modelo padrão |
|---|---|---|
| Gemini | `GEMINI_API_KEY` | `gemini-2.5-flash` |
| Claude | `ANTHROPIC_API_KEY` | `claude-sonnet-4-5` |
| Cohere | `COHERE_API_KEY` | `command-r-plus` |
| Mock | — | `mock-1` (offline/testes) |

### Instalação e exemplo

```bash
pip install -r requirements-ai.txt
export GEMINI_API_KEY="sua-chave"

python3 -c "
from conciliacao.config import ConciliacaoConfig
from conciliacao.pipeline import PipelineConciliacao
from conciliacao.exporter import exportar_excel

cfg = ConciliacaoConfig(
    arquivo_razao='razao.xlsx',
    arquivo_extrato='extrato.xlsx',
    ia_modo='shadow',          # comece sempre em shadow
    ia_provedor='gemini',
)
res = PipelineConciliacao(cfg).executar()
exportar_excel(res, caminho_saida=cfg.arquivo_saida)
"
```

> Comece em `shadow`, valide a taxa de acerto contra as regras e só então
> migre para `on`. Por padrão a IA só é chamada para lançamentos que as
> regras classificaram como `OUTROS` (`ia_classificar_apenas_outros=True`)
> e textos repetidos são resolvidos por cache em disco.

### Privacidade

Antes de enviar texto ao provedor, CPF, CNPJ, e-mail, telefone e cartões
são substituídos por marcadores (`[CPF]`, `[CNPJ]` etc.) quando
`ia_redigir_dados=True` (padrão). O classificador envia apenas descrições;
o auditor envia também valores, datas, scores e classificações — são
necessários para interpretar o match. A redação é uma camada de defesa,
não uma garantia absoluta; para produção, use endpoints enterprise sem
retenção e revise o contrato/DPA do provedor.

### Auditor / diagnóstico de matches

Todo match recebe um parecer **mesmo com a IA desligada**, gerado por
regras determinísticas a partir dos fatos que o motor já calculou:

| Coluna | Valores |
|---|---|
| `Diagnostico` | explicação curta do pareamento |
| `Nivel_Risco` | `baixo`, `medio`, `alto` |
| `Recomendacao` | `aceitar`, `revisar`, `rejeitar` |
| `Justificativa` | fatores objetivos que sustentam o parecer |
| `Fatores_Risco` | lista dos fatores separada por `\|` |
| `Diagnostico_Origem` | `REGRA` ou `IA` |
| `Nivel_Risco_IA`, `Recomendacao_IA`, `Confianca_Diagnostico_IA` | sugestão do modelo |

O auditor **não recalcula somas nem escolhe matches**: ele recebe um JSON
de fatos (valores, diferença, dias, score, margem, cardinalidade,
classificações, textos redigidos) e interpreta. Em `shadow`, o parecer da
IA fica só nas colunas `*_IA`; em `on`, ele substitui o parecer
determinístico quando a confiança atinge
`ia_confianca_min_diagnostico` (padrão 0.6).

Parâmetros de custo/escopo:

| Parâmetro | Padrão | Significado |
|---|---:|---|
| `ia_auditar_matches` | `apenas_risco` | `nenhum`, `apenas_risco` ou `todos` |
| `ia_auditoria_batch_size` | 10 | Matches por chamada |
| `ia_auditoria_max_matches` | 200 | Teto por execução (`0` = sem limite) |
| `ia_confianca_min_diagnostico` | 0.6 | Confiança para substituir o parecer em `on` |

A telemetria do auditor (versão do prompt, chamadas, tokens, latência,
cache hits e custo estimado) aparece na aba `Agentes_IA`. Os preços usados
em `conciliacao/ai/cost.py` são **referências** e devem ser ajustados ao
contrato do provedor.

### Sugestões para o residual

Depois de todas as fases, o pipeline olha para os **pendentes finais** e
para os candidatos que o gate recusou. O módulo
`conciliacao/suggestions/generator.py` monta, de forma determinística,
uma fila de revisão com quatro tipos de proposta:

| Origem | O que significa |
|---|---|
| `GATE` | O motor encontrou o pareamento, mas o gate não permitiu auto-aceitar |
| `RESIDUAL_11` | Par 1:1 entre pendentes que o motor não chegou a testar |
| `RESIDUAL_1N` | Grupo 1:N ou N:1 entre pendentes que soma o valor do outro lado |
| `RESIDUAL_NM` | Grupo N:M limitado (pares/trincas), **nunca** auto-aceito |

Cada sugestão traz linhas do Razão/Extrato, somas, diferença, score,
confiança operacional, margem, nível, motivos e um `Ranking` global. O
ranking determinístico prioriza 1:1, depois 1:N/N:1 e por último N:M,
usando score, diferença e confiança como desempate.

O N:M é **deliberadamente limitado**: para cada âncora o gerador considera
apenas os 8 lançamentos mais próximos por lado, cardinalidade de até
`min(max_elementos_nm, 3)` e um orçamento de combinações por âncora. A
âncora é sempre preservada no corte, mesmo quando muitos lançamentos
compartilham a mesma data. Quando o orçamento é atingido, a execução
registra um aviso em `Avisos_Auditoria` e a lista pode ficar incompleta —
o objetivo é sugerir, não esgotar o espaço combinatório do residual.

O **agente decisor** (`conciliacao/ai/agents/decision.py`) recebe essas
sugestões prontas e devolve apenas prioridade, risco, recomendação e
justificativa. Ele não recalcula somas nem propõe novos lançamentos:

- em `shadow`, o parecer fica em `Prioridade_IA`, `Recomendacao_IA`,
  `Nivel_Risco_IA`, `Justificativa_IA` e `Confianca_IA`;
- em `on`, e acima de `ia_confianca_min_decisao`, ele pode reordenar as
  sugestões (nunca os matches já aceitos).

Parâmetros:

| Parâmetro | Padrão | Significado |
|---|---:|---|
| `sugerir_residual` | `True` | Gera 1:1, 1:N e N:1 entre pendentes |
| `sugerir_nm` | `True` | Gera N:M limitado (só sugestão) |
| `max_sugestoes_por_item` | 3 | Teto de sugestões por lançamento de origem |
| `max_sugestoes_por_execucao` | 500 | Teto global (`0` = sem limite) |
| `max_grupos_nm` | 100 | Teto de sugestões N:M por execução |
| `ia_sugestoes_escopo` | `apenas_gate` | `nenhum`, `apenas_gate` ou `todas` |
| `ia_sugestoes_max` | 100 | Teto de sugestões enviadas à IA (`0` = sem limite) |
| `ia_sugestoes_batch_size` | 10 | Sugestões por chamada |
| `ia_confianca_min_decisao` | 0.6 | Confiança para reordenar em `on` |

A geração funciona com a IA desligada: o ranking determinístico e os
motivos continuam disponíveis. A telemetria do decisor aparece na aba
`Agentes_IA`; os totais da geração aparecem em `Metadados_Execucao`.

---

## 4.2 Revisão Humana (fila de decisões)

O motor **não decide sozinho**. Tudo que não passou no gate (e todo o
residual gerado pelo módulo de sugestões) vai para uma fila persistida em
**SQLite** (`conciliacao/review/`), onde o analista registra a decisão com
**status, identificação, comentário, ajuste e histórico**.

A fila é indexada por **conjunto de arquivos** (hash do Razão + hash do
Extrato) e cada sugestão tem uma **chave estável** calculada a partir do
tipo e das **linhas originais do Excel**. Assim, reexecutar os mesmos
planos **preserva as decisões já tomadas** — nada se perde entre rodadas.

### Status

| Status | Significado |
|---|---|
| `pendente` | Aguardando revisão (estado inicial de toda sugestão) |
| `aprovado` | Analista validou o pareamento |
| `rejeitado` | Analista descartou o candidato |
| `ajustado` | Analista corrigiu o candidato (exige o JSON do ajuste) |
| `pendente` (de volta) | Reversão de uma decisão; limpa analista/comentário/ajuste |

Estados decididos **exigem** `analista`. Toda transição é gravada na tabela
`historico` com timestamp (`python -m conciliacao.review historico --chave ...`).

### Fluxo típico

```bash
# 1. Rodar a conciliação (UI ou pipeline) → gera o banco e o Excel
python app.py

# 2. Ver a fila
python -m conciliacao.review resumo
python -m conciliacao.review listar

# 3. Registrar decisões (posição da listagem ou chave)
python -m conciliacao.review decidir --ordem 1 --status aprovado \
    --analista "Maria" --comentario "Conferido no extrato"
python -m conciliacao.review decidir --ordem 4 --status ajustado \
    --analista "João" --ajuste '{"indices_alvo": [10, 11]}'

# 4. Atualizar um Excel já gerado sem rodar a conciliação de novo
python -m conciliacao.review reexportar Resultado_Conciliacao.xlsx
```

Na próxima execução, o pipeline recarrega as decisões e a aba
`Sugestoes_Analista` já sai com `Status`, `Analista`, `Comentario`,
`Decidido_Em` e `Ajuste` preenchidos (rótulos exibidos: `Aprovado`,
`Rejeitado`, `Ajustado`, `Aguardando revisão`).

### Aplicação das Decisões no Motor (Human-in-the-Loop)

Ao reexecutar com `aplicar_decisoes_revisao=True` (ou marcando a opção correspondente no Streamlit ou Flet):
1. O motor lê as decisões `aprovado` e `ajustado` registradas no banco para os mesmos arquivos;
2. Valida as linhas correspondentes e descarta conflitos com avisos de auditoria;
3. Injeta esses batimentos diretamente como conciliações da **Fase 0 (Revisão Humana)**;
4. Remove os lançamentos conciliados dos pendentes antes de rodar as fases heurísticas 1 a 5, desambiguando o residual restante.

### Parâmetros

| Parâmetro | Padrão | Significado |
|---|---|---|
| `revisao_db` | `revisoes.db` | Caminho do SQLite da fila. Vazio = desligado (nenhum arquivo é criado) |
| `aplicar_decisoes_revisao` | `False` | Injeta decisões 'aprovado'/'ajustado' como matches prévios na Fase 0 ao reexecutar |

Falhas ao gravar (caminho inválido, permissão) viram aviso em
`Avisos_Auditoria` e a execução segue normalmente: a persistência nunca
interrompe a conciliação.

### O que a decisão **não** faz hoje

Registrar `aprovado` **não** injeta automaticamente o match no resultado —
a conciliação segue exatamente igual, e a decisão é um registro de
auditoria que orienta o analista e alimenta a exportação. Aplicar
decisões aprovadas de volta no motor (com rastro de quem aprovou) é a
próxima evolução natural desta etapa.

---

## 5. Configuração do Ambiente

### Pré-Requisitos

- Python 3.9+
- pip

---

### Passo 1: Criar Ambiente Virtual

#### Windows

```bash
python -m venv .venv
.venv\Scripts\activate
```

#### Linux / macOS

```bash
python3 -m venv .venv
source .venv/bin/activate
```

---

### Passo 2: Instalar Dependências

```bash
pip install -r requirements.txt
```

Para usar os agentes de IA (opcional):

```bash
pip install -r requirements-ai.txt
```

Para desenvolvimento/testes:

```bash
pip install -r requirements-dev.txt
```

### Bibliotecas Utilizadas

| Biblioteca | Finalidade |
|------------|------------|
| pandas | Manipulação de dados |
| numpy | Operações numéricas |
| pulp | Solver de Programação Linear |
| scipy | Otimização global 1:1 (algoritmo húngaro) |
| rapidfuzz | Score de similaridade textual |
| openpyxl | Leitura e escrita de Excel |
| streamlit | Interface Web |
| plotly | Gráficos do dashboard Streamlit |
| flet | Interface Desktop |

---

## 6. Execução da Aplicação

Estando na raiz do projeto:

```bash
streamlit run app.py
```

A aplicação será disponibilizada em:

```text
http://localhost:8501
```

---

## 7. Guia de Uso

### Barra Lateral (Configurações)

#### Tolerância (R$)

Diferença máxima permitida.

Exemplo:

```text
100,00 ≈ 99,99
```

com tolerância de:

```text
0,01
```

---

#### Janela Temporal (Dias)

Define quantos dias antes ou depois da data original serão considerados.

Sugestões:

| Cenário | Janela |
|----------|----------|
| Conciliação diária | 3 a 5 dias |
| Cartões e boletos | até 25 dias |

---

#### Máx. Candidatos (1:N)

Limite de linhas avaliadas pelo Solver.

Recomendado:

```text
≤ 35
```

---

#### Máx. Elementos (N:M)

Tamanho dos agrupamentos complexos.

Recomendado:

```text
4
```

---

#### Eliminar Anulados

Quando habilitado:

```text
+500
-500
```

são removidos antes da conciliação.

---

### Área Central

1. Carregue o arquivo do Razão.
2. Carregue o arquivo do Extrato.
3. Clique em **Executar Conciliação**.
4. Aguarde o processamento.
5. Faça o download do relatório final.

### Estrutura Esperada dos Arquivos

As planilhas devem possuir pelo menos:

| Coluna | Obrigatória |
|----------|----------|
| Data | Sim |
| Valor | Sim |

---

## 8. Estrutura do Relatório de Saída

O arquivo:

```text
Resultado_Conciliacao.xlsx
```

contém as seguintes abas:

### 1. Resumo

Indicadores gerais:

- Quantidade de matches
- Tempo de execução
- Taxa de sucesso por fase

---

### 2. Conciliados

Visão consolidada das correspondências encontradas, incluindo confiança
operacional, margem, nível de confiança e **diagnóstico** (`Diagnostico`,
`Nivel_Risco`, `Recomendacao`, `Justificativa`, `Fatores_Risco`).

---

### 3. Auditoria_Detalhada

Detalhamento completo dos matches:

- 1:1
- 1:N
- N:1
- N:M

Ideal para auditorias e rastreabilidade. Cada linha traz também o
diagnóstico e a recomendação (`aceitar`/`revisar`/`rejeitar`) do match.

---

### 4. Anulados_Razao

Lançamentos anulados encontrados no Razão.

---

### 5. Anulados_Extrato

Lançamentos anulados encontrados no Extrato.

---

### 6. Sugestoes_Preliminares

Visão **bruta** dos candidatos que o motor encontrou, mas que **não
passaram no gate de confiança** (margem insuficiente, cardinalidade alta,
diferença acima do limite etc.). Cada linha traz o motivo da não aceitação
e as linhas originais do Razão/Extrato. Para a fila já ranqueada, use
`Sugestoes_Analista`.

---

### 7. Sugestoes_Analista

Fila de revisão humana com todos os candidatos do residual:
`GATE`, `RESIDUAL_11`, `RESIDUAL_1N` e `RESIDUAL_NM`. Colunas principais:

| Coluna | Significado |
|---|---|
| `Ranking` | Ordem sugerida (1 = olhar primeiro) |
| `Ranking_Origem` | `REGRA` ou `IA` |
| `Tipo_Sugerido` | `1:1`, `1:N`, `N:1` ou `N:M` |
| `Origem_Sugestao` | De onde veio a sugestão |
| `Linhas_Razao`, `Linhas_Extrato` | Linhas originais no Excel |
| `Soma_Razao`, `Soma_Extrato`, `Diferenca` | Valores já calculados pelo motor |
| `Score`, `Confianca_Operacional`, `Margem`, `Nivel` | Evidências do pareamento |
| `Motivos` | Por que não foi auto-aceito |
| `Prioridade_IA`, `Recomendacao_IA`, `Nivel_Risco_IA` | Parecer do decisor |
| `Justificativa_IA`, `Confianca_IA` | Explicação e confiança do decisor |
| `Chave` | Identidade estável da sugestão (tipo + linhas) |
| `Status` | `Aguardando revisão`, `Aprovado`, `Rejeitado` ou `Ajustado` |
| `Analista`, `Comentario`, `Decidido_Em` | Quem decidiu, quando e por quê |
| `Ajuste` | JSON com o ajuste feito pelo analista (se `Ajustado`) |

Nenhuma linha desta aba representa um match aceito. A decisão continua
sendo do analista — e é persistida na fila descrita em
[4.2 Revisão Humana](#42-revisão-humana-fila-de-decisões).

---

### 8. Razao_Pendente

Itens do Razão que não encontraram correspondência.

---

### 9. Extrato_Pendente

Itens do Extrato que não encontraram correspondência.

---

### 10. Agentes_IA

Telemetria dos agentes de IA (classificador, auditor e decisor): modo,
provedor/modelo, versão de prompt, chamadas, cache hits, tokens de
entrada/saída, tempo, erros e custo estimado. Presente apenas quando a
camada de IA está habilitada; o diagnóstico determinístico e as sugestões
continuam disponíveis mesmo com a IA desligada.

---

### 11. Avisos_Auditoria

Avisos coletados durante a execução (truncamento de candidatos, falhas de
IA, conflitos de borda no modo paralelo etc.).

Essas abas representam a chamada:

> Pendência de Conciliação Bancária (PCB)

e constituem o trabalho residual para análise manual do usuário.

---

## 9. Fluxo Resumido do Processo

```mermaid
flowchart TD

A[Carregar Razão e Extrato]
--> B[Limpeza Zero-Sum]

B --> C[Conciliação 1:1]

C --> D[Conciliação 1:N]

D --> E[Conciliação N:1]

E --> F[Conciliação N:M]

F --> G[Geração do Relatório Excel]

G --> H[Download pelo Usuário]
```

---

## 10. Tecnologias Utilizadas

- Python 3.9+
- Pandas
- NumPy
- PuLP
- OpenPyXL
- Streamlit

---

## 11. Objetivos do Projeto

- Automatizar a conciliação bancária.
- Reduzir intervenção manual.
- Melhorar rastreabilidade.
- Produzir evidências para auditoria.
- Suportar grandes volumes de dados.
- Permitir expansão com novos algoritmos de matching.

---

## 12. Considerações de Performance

| Cenário | Estratégia |
|----------|----------|
| Até 15 candidatos | Força Bruta |
| 16–35 candidatos | PuLP (ILP) |
| Acima de 35 candidatos | Filtragem por janela temporal |
| N:M | Meet in the Middle (desativado por padrão) |

Essa abordagem permite equilibrar:

- Precisão
- Velocidade
- Escalabilidade
- Consumo de memória