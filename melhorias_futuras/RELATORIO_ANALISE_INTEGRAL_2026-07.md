# Relatório de Análise Integral — Motor de Conciliação Financeira
**Data:** Julho/2026
**Escopo:** leitura completa do código-fonte (`conciliacao/`, `app.py`, `app_flet.py`, `main.py`, `pulp_basico.py`), da documentação (`README.md`, `melhorias_futuras/*`) e do `requirements.txt`, com validação prática via testes de regressão executados sobre o pipeline real.

---

## 1. Resumo Executivo

O projeto está **funcionalmente sólido e correto** no núcleo do algoritmo (fases 1-5, scoring multicritério, solvers DP/Heurístico/ILP, otimização global 1:1 via Hungarian, cancelamento cooperativo, auditoria em Excel). As duas últimas rodadas de correção resolveram os bugs mais graves que existiam:

- pipeline paralelo que reprocessava o arquivo inteiro por thread (dados errados + lentidão);
- cache do `NMMatcher` que podia conciliar o lançamento errado quando havia valores duplicados;
- mapeamento de colunas que quebrava com `KeyError` sempre que a planilha não usava literalmente "Data"/"Valor".

Nesta análise integral, porém, encontrei **problemas adicionais que ainda não haviam sido documentados**, sendo dois deles de severidade alta o suficiente para impedir o funcionamento correto em cenários comuns. Estão detalhados na Seção 3, com evidência de código e passos para reproduzir.

| Área | Situação |
|---|---|
| Motor de conciliação (fases 1-5) | ✅ Funcional e correto (validado com testes) |
| Paralelismo por período | ✅ Corrigido nesta rodada |
| Mapeamento dinâmico de colunas | ✅ Corrigido nesta rodada (loader + Streamlit + Flet) |
| **`requirements.txt`** | 🔴 **Incompleto — instalação limpa quebra** |
| **Auditoria detalhada (texto original)** | 🔴 **Perde a descrição quando a coluna não se chama "Texto"/"lançamento"** |
| Otimização global (Fase 2) | 🟠 Funciona, mas não escala para volumes grandes |
| Fases 3-5 (1:N, N:1, N:M) | 🟡 Gulosas por design — limitação conhecida e documentada |
| Higiene do repositório | 🟡 Arquivos mortos/obsoletos presentes |
| Documentação (`README.md`) | 🟡 Desatualizada em vários pontos |
| Testes automatizados | 🔴 Inexistentes (validação hoje é manual/ad-hoc) |

---

## 2. Como o sistema funciona hoje (estado real, pós-correções)

### 2.1 Arquitetura
Pipeline em funil (`conciliacao/pipeline.py`), Strategy para os matchers (`matchers/base.py`, `composite.py`, `nm_matcher.py`) e Factory para os solvers (`solvers/solver_factory.py`). Duas UIs independentes consomem o mesmo motor: `app.py` (Streamlit, web) e `app_flet.py` (Flet, desktop).

### 2.2 Fluxo de execução (`PipelineConciliacao.executar`)
1. **Carregamento** (`loader.carregar_e_normalizar`): lê a planilha, valida a presença das colunas mapeadas pelo usuário, converte tipos e loga duplicatas — agora usando os **nomes reais** das colunas escolhidas (não mais fixos).
2. **Classificação** (`classifier.classificar_lancamentos`): categoriza o texto original em `Classificacao`, usada depois no scoring.
3. **Fase 1 — Anulados**: remove pares de mesmo valor absoluto e sinais opostos dentro do mesmo período (mês/trimestre/ano).
4. **Fase 2 — Otimização Global 1:1**: monta uma matriz de custo (100 − score) entre origem e alvo e resolve com o algoritmo húngaro (`scipy.optimize.linear_sum_assignment`), evitando a armadilha gulosa clássica de "primeiro candidato encontrado, nem sempre o melhor".
5. **Fase 3 — Composta 1:N** e **Fase 4 — Inversa N:1**: usam `CompositeMatcher` + `SolverFactory` (DP para alvo pequeno, força bruta ≤ 8 candidatos, ILP/CBC acima disso).
6. **Fase 5 — N:M**: `NMMatcher`, meet-in-the-middle com cache de combinações (agora chaveado por índice, não por valor).
7. **Exportação** (`exporter.exportar_excel`): gera `Metadados_Execucao`, `Resumo_Execucao`, `Conciliados`, `Auditoria_Detalhada`, `Anulados_*`, `*_Pendente` e `Avisos_Auditoria`, reaproveitando os DataFrames já normalizados (sem reler os arquivos do disco).

### 2.3 Paralelismo (`_executar_paralelo`)
Divide a Razão por mês e processa cada período em uma thread, operando sobre fatias já filtradas em memória. Conflitos de borda (o Extrato de um período tem margem de `janela_dias` que se sobrepõe ao período vizinho) são resolvidos mantendo a primeira ocorrência de cada índice; os pendentes finais são recalculados a partir do dataset completo, garantindo que nenhum lançamento se perca ou seja duplicado — validado com asserts automatizados (0 sobreposição, 0 perda, em datasets sintéticos de 300/343 linhas).

### 2.4 Mapeamento de colunas
Tanto o Streamlit quanto o Flet agora leem as colunas reais do arquivo (`listar_abas_excel` / `ler_colunas_aba`) e deixam o usuário escolher qual coluna é Data, Valor, Texto/Descrição e Identificador (opcional) — sem exigir que a planilha use nomes específicos.

---

## 3. Achados desta análise (ainda não corrigidos)

### 🔴 3.1 `requirements.txt` incompleto — instalação limpa não funciona
`conciliacao/core/utils/scoring.py` importa `rapidfuzz` e `conciliacao/core/utils/global_optimizer.py` importa `scipy` — ambos usados no caminho principal de execução (toda conciliação passa pela Fase 2, que usa scipy; toda pontuação de match usa rapidfuzz). O Streamlit usa `plotly`. **Nenhum dos três consta em `requirements.txt`.**

```
$ grep -iE "plotly|rapidfuzz|scipy" requirements.txt
(nenhum resultado)
```

Reproduzi o erro criando um ambiente novo e instalando só com `pip install -r requirements.txt`: a primeira execução do pipeline falha com `ModuleNotFoundError: No module named 'rapidfuzz'` (e falharia em seguida com `scipy`, depois com `plotly` no Streamlit). Ou seja, seguindo exatamente as instruções do próprio `README.md`, a aplicação não sobe.

**Recomendação:** adicionar `rapidfuzz`, `scipy` e `plotly` ao `requirements.txt` (com as versões atualmente instaladas no ambiente de desenvolvimento) e, idealmente, testar `pip install -r requirements.txt` em um venv limpo como parte do processo de release.

### 🔴 3.2 Auditoria detalhada perde a descrição original quando a coluna não se chama "Texto"/"lançamento"
Em `conciliacao/exporter.py`, a aba `Auditoria_Detalhada` busca o texto original com nomes fixos:

```python
"Texto": df_razao.at[io, "Texto"] if "Texto" in df_razao.columns else "",
...
"lançamento": df_extrato.at[ia, "lançamento"] if "lançamento" in df_extrato.columns else "",
```

O pipeline **renomeia** as colunas de Data/Valor para os nomes internos "Data"/"Valor", mas **não renomeia** a coluna de texto/descrição — ela permanece com o nome real escolhido pelo usuário (ex.: "Histórico", "Descrição Bancária"). Como consequência, agora que o mapeamento dinâmico de colunas funciona de ponta a ponta (Seção 2.4), qualquer usuário que mapeie uma coluna de texto com nome diferente de "Texto"/"lançamento" terá a coluna de descrição **silenciosamente vazia** na auditoria detalhada — sem erro, sem aviso, só um dado ausente que compromete a rastreabilidade que é justamente o propósito daquela aba.

**Recomendação (baixo esforço):** no pipeline, ao classificar os lançamentos, copiar a coluna de texto original para um nome interno estável (ex.: `_texto_original`), do mesmo jeito que já se faz com Data/Valor; então o exporter passa a ler esse nome interno em vez de "Texto"/"lançamento" fixos. Isso deveria ser tratado como **complemento direto da funcionalidade de mapeamento de colunas entregue nesta rodada**, não como item separado do roadmap.

### 🟠 3.3 Otimização global (Fase 2) não escala para volumes grandes
`global_optimizer.resolver_conflitos_globais` monta uma matriz de custo **densa** `n_origem × n_alvo` com dois `for` aninhados em Python puro (incluindo `.iloc[i]`/`.iloc[j]` linha a linha) e resolve com `linear_sum_assignment`, que é O(n³) no pior caso.

Para um mês com poucas centenas de lançamentos isso é tranquilo. Mas os arquivos reais mencionados no projeto cobrem **2018–2023** (multi-ano) — mesmo com o particionamento mensal do modo paralelo, um único mês de um Razão/Extrato volumoso pode facilmente ter alguns milhares de linhas de cada lado. Nesse patamar:
- a matriz densa já consome memória proibitiva (10.000 × 10.000 = 100 milhões de floats ≈ 800 MB só a matriz de custo, antes de qualquer overhead do scipy);
- o duplo loop em Python com `.iloc` linha a linha é ordens de magnitude mais lento que uma abordagem vetorizada;
- o algoritmo húngaro em si fica computacionalmente inviável nesse volume.

Hoje não há nenhum limite de segurança nessa fase (diferente do `NMMatcher`, que já tem proteção contra estouro combinatório com aviso de auditoria). Um dataset grande o suficiente pode travar o processo ou consumir toda a memória disponível, sem aviso prévio ao usuário.

**Recomendação:** (a) pré-filtrar candidatos por bucket de valor/data antes de montar a matriz (o próprio código já faz uma filtragem vetorizada por linha — falta fazer isso vir de uma estrutura indexada em vez de rodar `np.where` completo por linha); (b) usar uma matriz esparsa (`scipy.sparse.csgraph.min_weight_full_bipartite_matching`) já que a maioria das células é "inválida" (1e9); (c) aplicar um teto de segurança (similar ao `max_candidatos`) com fallback documentado, igual ao padrão já usado no `NMMatcher`.

### 🟡 3.4 Fases 3-5 continuam gulosas (limitação já conhecida, não nova)
`CompositeMatcher`/`NMMatcher` aceitam o primeiro candidato viável em vez de resolver como problema de atribuição global (como já é feito na Fase 2). Isso já estava documentado no `CHANGELOG_MELHORIAS.md` como decisão consciente de escopo. Mantenho aqui só para registrar que **continua pendente** e que agora a Fase 2 já prova, dentro do próprio projeto, que a abordagem global é viável — o que reduz o esforço de estender esse padrão às demais fases.

### 🟡 3.5 Higiene do repositório — arquivos mortos e obsoletos
- **`main.py`**: é o template padrão gerado pelo PyCharm (`print_hi('PyCharm')`), sem relação com o projeto. Deveria ser removido.
- **`melhorias_futuras/gera_app.py`**: arquivo vazio (0 bytes).
- **`pulp_basico.py`** (302 linhas, na raiz): um protótipo standalone anterior ao pacote `conciliacao/` atual, não importado por nada, e com **caminhos pessoais do Windows hardcoded** (`C:\Users\uandersoncelestino\Downloads\...`). Não é usado em produção, mas polui a raiz do projeto e pode confundir quem entrar no repositório agora.
- **`melhorias_futuras/pontos_exacti_composite.md`**: relatório técnico de uma versão anterior que referencia uma classe `ExactMatcher` que **não existe mais** no código atual (foi substituída pela otimização global da Fase 2). Documento desatualizado — mantê-lo sem uma nota de contexto pode induzir a erro em análises futuras.

**Recomendação:** mover `pulp_basico.py` para uma pasta `protótipos/` (fora do path de execução) ou removê-lo do controle de versão se não tiver mais valor histórico; apagar `main.py` e `gera_app.py`; adicionar uma nota de "documento histórico, ver relatório atualizado" no topo de `pontos_exacti_composite.md`.

### 🟡 3.6 `README.md` desatualizado
Pontos que não refletem mais o comportamento real do código:
- Não menciona o **mapeamento dinâmico de colunas** (trata "Data"/"Valor" como nomes obrigatórios fixos — seção 7 do README).
- Não menciona a **Fase 2 (Otimização Global 1:1)** nem a existência do `DPSolver` — descreve só "força bruta até 15 / ILP de 16 a 35", enquanto o `SolverFactory` real usa: DP quando o alvo é pequeno, força bruta ≤ 8, ILP acima disso.
- Não menciona a app **Flet** (fala só do Streamlit / `streamlit run app.py`).
- Lista de bibliotecas (`pip install pandas numpy pulp openpyxl streamlit`) não inclui `rapidfuzz`, `scipy`, `plotly`, `flet` — mesmo problema da Seção 3.1, na documentação.

**Recomendação:** revisar o README junto da próxima rodada de correções, já que várias divergências nascem dos mesmos gaps (dependências, mapeamento de colunas).

### 🟢 3.7 Itens menores, sem impacto funcional confirmado
- `scoring.py` declara `ids_alvo: list[str] = []` como default de parâmetro (antipattern de "mutable default argument" em Python). Não é mutado internamente hoje, então não causa bug ativo, mas é um risco latente se a função for alterada no futuro sem essa ressalva em mente.
- `config.py` mantém o campo `colunas_obrigatorias` (`["Data", "Valor"]`), que ficou órfão depois do ajuste do `loader.py` desta rodada — hoje só é usado pela própria validação do `__post_init__`, não influencia mais o carregamento. Vale decidir entre removê-lo ou documentá-lo como legado.
- Não há testes automatizados (`pytest`/`unittest`) no repositório. Toda a validação das últimas rodadas (incluindo a desta análise) foi feita via scripts ad-hoc fora do controle de versão. Bugs corrigidos podem voltar silenciosamente em uma futura alteração sem uma suíte de regressão.

---

## 4. Roadmap sugerido para as próximas rodadas

| # | Item | Prioridade | Esforço | Observação |
|---|---|---|---|---|
| 1 | Corrigir `requirements.txt` (rapidfuzz, scipy, plotly) | **P0** | Muito baixo | Bloqueia qualquer instalação limpa hoje |
| 2 | Propagar nome interno estável para a coluna de texto original (fix do item 3.2) | **P0** | Baixo | Corrige perda silenciosa de dado de auditoria, diretamente ligado ao mapeamento de colunas já entregue |
| 3 | Criar suíte de testes automatizados (pytest) cobrindo: paralelismo, cache do NMMatcher, mapeamento de colunas, fases 1-5 com dados sintéticos | **P0** | Médio | Fixa as correções já feitas como regressão permanente, não dependendo de scripts manuais |
| 4 | Proteger a Fase 2 (otimização global) contra volumes grandes: pré-filtragem indexada + matriz esparsa + teto de segurança auditável | **P1** | Médio-Alto | Risco real dado o histórico de arquivos multi-ano do projeto |
| 5 | Avaliar estender a otimização global (Húngaro/assignment) para 1:N e N:1, hoje gulosos | **P2** | Alto | A Fase 2 já prova o padrão dentro do próprio projeto |
| 6 | Limpeza do repositório: remover `main.py`/`gera_app.py`, isolar `pulp_basico.py`, sinalizar docs obsoletos | **P2** | Muito baixo | Puramente organizacional, sem risco |
| 7 | Atualizar `README.md` (mapeamento de colunas, Fase 2, Flet, dependências, limiares reais do `SolverFactory`) | **P2** | Baixo | — |
| 8 | Consolidar UI oficial (Streamlit *vs.* Flet) ou documentar claramente o papel de cada uma, evitando duplicidade de manutenção | **P3** | — (decisão de produto) | Hoje as duas coexistem com parâmetros e fluxo praticamente idênticos |
| 9 | Dashboard de explicabilidade + feedback loop (itens já previstos no roadmap anterior) | **P3** | Alto | Mantido do `ROADMAP_PROXIMAS_RODADAS.md` anterior, ainda não iniciado |

---

## 5. Conclusão

O núcleo algorítmico do motor está maduro e, após as correções desta e da rodada anterior, **correto** nos cenários testados (matches 1:1/1:N/N:1/N:M, anulados, paralelismo por período, mapeamento dinâmico de colunas — todos validados com testes de regressão automatizados). Os problemas que restam concentram-se em duas frentes bem definidas: **empacotamento/dependências** (requirements.txt incompleto, que hoje impede até a instalação) e **escala** (a otimização global da Fase 2 não tem proteção para volumes grandes, ao contrário das demais fases). Nenhum dos achados desta rodada compromete a corretude dos resultados já entregues — mas os itens P0 da Seção 4 merecem atenção antes da próxima distribuição da ferramenta, especialmente a correção do `requirements.txt`, que impede o próprio uso da aplicação por um novo usuário seguindo o README ao pé da letra.
