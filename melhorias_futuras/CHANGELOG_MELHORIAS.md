# Changelog — Melhorias de Confiabilidade, Acurácia e Auditoria

Todas as mudanças abaixo foram testadas com dados sintéticos (matches 1:1,
1:N, N:M, lançamentos anulados, pendências puras, cenário adversarial de
alta densidade e simulação de falha do binário CBC).

## 🔴 Confiabilidade

- **Cancelamento cooperativo real** (`conciliacao/core/exceptions.py`,
  `matchers/base.py`, `pipeline.py`, `app_flet.py`): um `threading.Event`
  agora é propagado da UI até dentro dos matchers, checado periodicamente
  (a cada 50–200 iterações) e entre fases do pipeline. Ao cancelar, a
  thread encerra em milissegundos e **nenhum arquivo de resultado é
  gerado** — testado: cancelamento a 50ms de execução finalizou a thread
  em ~190ms, sem gerar `.xlsx`.
- **Fallback do solver ILP** (`solvers/solver_factory.py`): falhas do
  binário CBC (não só ausência do pacote PuLP) agora caem para o
  `HeuristicSolver` em vez de derrubar a fase inteira — testado com CBC
  simulado quebrado.
- **Proteção contra estouro combinatório** (`matchers/nm_matcher.py`):
  limite de 50.000 combinações por lado antes de reduzir candidatos por
  proximidade de data. Testado com cenário adversarial (45 lançamentos no
  mesmo dia): processamento em ~6s em vez de travar.
- **Log persistente em arquivo** (`app_flet.py`): tracebacks completos
  vão para `~/.conciliador_financeiro/logs/conciliador.log`; a tela
  mostra apenas um resumo amigável.
- **`flet` incluído no `requirements.txt`** (estava ausente).

## 🟠 Acurácia / Auditoria

- **Sem releitura de arquivos**: `pipeline.executar()` agora expõe
  `df_razao_normalizado` / `df_extrato_normalizado` (já carregados e
  normalizados). `exportar_excel()` reaproveita esses DataFrames por
  padrão — os parâmetros antigos continuam aceitos para compatibilidade.
- **Avisos de auditoria coletados e exportados**: truncamento de
  candidatos (`max_candidatos`) e reduções por estouro combinatório
  (`max_elementos_nm`) agora geram avisos explícitos, agregados em
  `resultado.avisos` e exportados na aba `Avisos_Auditoria` do Excel —
  antes eram descartes silenciosos.
- **Aba `Metadados_Execucao`** no Excel: parâmetros usados, hash MD5 dos
  arquivos de entrada e timestamps de início/fim — permite provar
  exatamente com quais dados e parâmetros um resultado foi gerado.
- **Validação defensiva em `ConciliacaoConfig.__post_init__`**: parâmetros
  inválidos (negativos, fora de faixa) agora falham imediatamente com
  mensagem clara, independente da camada de UI usada.
- **`app_flet.py`**: validação de campos numéricos com mensagem por
  campo, trava de todos os inputs durante o processamento (garante que o
  resultado corresponda aos parâmetros exibidos no clique), checagem de
  existência dos arquivos antes de iniciar, `try/except` no download.
- **`TMP_DIR`** movido de um `tmp/` relativo ao cwd para
  `~/.conciliador_financeiro/resultados`, com expurgo automático de
  arquivos com mais de 30 dias.

## Arquivos alterados
`conciliacao/core/exceptions.py` (novo), `conciliacao/matchers/base.py`,
`conciliacao/matchers/composite.py`, `conciliacao/matchers/nm_matcher.py`,
`conciliacao/solvers/solver_factory.py`, `conciliacao/pipeline.py`,
`conciliacao/exporter.py`, `conciliacao/preprocessing/loader.py`,
`conciliacao/config.py`, `app.py`, `app_flet.py`, `requirements.txt`.

## Limitações conhecidas que permanecem (fora do escopo desta rodada)
- O `CompositeMatcher` ainda processa lançamentos de forma gulosa
  (primeiro a chegar, primeiro a reservar candidatos); não é um algoritmo
  globalmente ótimo. Registrar isso é intencional — corrigir exigiria
  redesenhar a estratégia de alocação (ex.: resolver como problema de
  atribuição global), o que é uma mudança maior de arquitetura.
- A heurística de truncamento por `max_candidatos` prioriza candidatos
  com valor individual próximo ao total buscado; isso favorece poucos
  itens grandes sobre muitos itens pequenos. Continua sendo uma
  heurística — agora pelo menos é auditável via `Avisos_Auditoria`.
