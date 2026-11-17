# Resumo Executivo

Este relatório analisa técnicas avançadas de *reconciliação financeira* (1:1, 1:N, N:M) visando aumentar **precisão**, **desempenho**, **escalabilidade**, **auditabilidade** e **explicabilidade** de um motor de conciliação. Baseado em literatura acadêmica recente (p. ex. *Subset Sum Matching Problem*) e práticas industriais, propomos tarefas ordenadas por dependência para evolução do sistema. Entre os pontos-chave destacam-se: usar valores inteiros (centavos) para eliminar erros numéricos, implementar solvers eficientes (programação dinâmica, branch-and-bound, MILP) para resolver o problema de soma de subconjuntos, usar cache e poda para acelerar buscas, adotar *score* multicritério (valor, data, descrição, cardinalidade) para priorização de candidatos, paralelizar etapas e incorporar cancelamento/timeout para robustez, além de reforçar logs e auditoria para rastreabilidade. Fornecemos tabelas comparativas, pseudocódigos das soluções críticas e diagramas *mermaid* (fluxo de dados, arquitetura modular, cronograma). As tarefas incluem **descrição, motivação, critérios de aceitação, esforço, dependências, riscos** e referências prioritárias (papers, whitepapers, docs). O roadmap final está dividido em fases (Precisão, Performance, Escalabilidade, Auditoria) com marcos e métricas claras.

- [ ] **Converter valores financeiros para inteiros (centavos)**  
  **Descrição:** Alterar toda manipulação de montantes para representação em inteiros (por ex. centavos) em vez de `float`/`decimal`, evitando o uso de `round()`.  
  **Motivação:** Elimina erros de arredondamento binário e permite algoritmos *pseudo-polinomiais* de soma de subconjuntos (programação dinâmica). Por exemplo, o solver DP exige entradas discretizadas (Reengenharia para aceitar apenas inteiros).  
  **Critérios de aceitação:** Todos os valores monetários internamente são inteiros; nenhum `round()` permanece no código; testes de soma repetitivos não introduzem imprecisões acumuladas.  
  **Esforço:** Baixa (migração de tipos).  
  **Dependências:** Nenhuma (pronto para ser a base de demais tarefas).  
  **Riscos:** Modificação em cálculos que lidam com porcentagens ou juros; requer atualização nos testes de entradas/saídas.  
  **Referências:** Uso de formatos inteiros em DP de *subset sum*; considerações gerais de precisão numérica financeira.

- [ ] **Definir interface genérica para solvers de combinação**  
  **Descrição:** Projetar uma API unificada (`SolverResult solver.solve(vals[], target)`) que encapsule o solver de soma de subconjuntos (pode ser DP, meet-in-middle, branch-and-bound, ILP etc). A interface deve retornar a combinação (índices) e estatísticas (tempo, nós explorados).  
  **Motivação:** Permite alternar facilmente entre estratégias (DP, MILP, heurísticas) sem acoplar à lógica principal. Além disso, padroniza a coleta de métricas (número de combinações testadas, tempo de execução) para auditoria e tuning. A literatura sugere múltiplos algoritmos para este problema: um *MILP* exato e solvers vorazes (DP, busca). Uma interface comum facilita usar cada um conforme o cenário.  
  **Critérios de aceitação:** É possível substituir o solver sem alterar outras camadas; o resultado inclui: combinações encontradas, valor somado, diferença, além de estatísticas (tempo, combinações geradas). Testes plugam um solver trivial e confirmam que a interface lida corretamente (retorna resultado e métricas).  
  **Esforço:** Médio.  
  **Dependências:** Valores inteiros definidos (Task anterior).  
  **Riscos:** Definição insuficiente dos retornos pode exigir refatoração futura.  
  **Referências:** Paradigma *Branch-and-Bound* detalha retorno de solução ótima e bound. Padrões de *solver* em otimização (ex: OR-Tools) e recomendação de coleta de dados de execução.

- [ ] **Implementar solver DP para subproblema de soma de subconjuntos**  
  **Descrição:** Criar um solver baseado em programação dinâmica (tabela de bitsets ou Boolean) que encontra subconjuntos com soma dentro da tolerância. Por ser *pseudo-polinomial*, ele escala em função da soma alvo máxima (viável após converter valores em inteiros). Incluir reconstrução de subconjunto resultante e podas simples (como pular iterações óbvias).  
  **Motivação:** O algoritmo DP é eficaz para instâncias com valores inteiros e faixas de valor não muito grandes. Enquanto solvers exatos (MILP) são exponenciais, o DP pode resolver casos moderados rapidamente e encontrar combinações ótimas até certo limite. Implementar DP garante uma solução ótima para cada instância em tempo limitado (quando viável), e ainda permite examinar a complexidade de memória (O(n·T)).  
  **Critérios de aceitação:** Testes confirmam que, para conjuntos pequenos, o DP encontra todas combinações válidas (dentro de ϵ) e é consistente com um solver brute-force; tabelas não crescem além de `somamax+1` colunas. Sobre benchmarks, DP deve resolver instâncias que o algoritmo voraz original não resolve ou demora muito.  
  **Esforço:** Alto (códigos complexos de backtracking + recuperação de solução).  
  **Dependências:** Inteiros configurados (Task 1), interface de solver (Task 2).  
  **Riscos:** Consumo de memória elevado se os valores (ou tolerância) forem grandes. Pode não escalar em casos reais de alta volabilidade.  
  **Referências:** Abordagem DP para soma de subconjuntos é clássica em SSMP. Ver também artigo Wu2025 sobre implementação DP para SSMP.

- [ ] **Implementar solver *meet-in-the-middle* (busca por chave)**  
  **Descrição:** Implementar um solver que divide os candidatos em dois grupos, calcula todos os subconjuntos de cada lado (armazenando soma→combinação), ordena as somas e, para cada subconjunto do segundo grupo, busca a soma complementar via *binary search* no primeiro. Esse método é uma versão do *meet-in-middle*. Incluir poda por limites de valor parcial (ex: abandonar ramos quando a soma parcial ultrapassa `valor_alvo+ϵ`).  
  **Motivação:** Este método evita varredura completa de um lado para cada combinação do outro, graças ao armazenamento em tabela (cache) de somas pré-computadas. Ele é exponencial no pior caso, mas em prática pode superar DP em instâncias com muitos candidatos razoáveis (fazendo *cache* e busca binária em tempo logarítmico). É recomendado quando **n** (total de candidatos) é moderado (até ~40). A literatura indica uso de chaveamento e cache para SSMP.  
  **Critérios de aceitação:** Encontrar correspondências 1:N e N:M corretas em casos de teste pequenos (comparar com DP/bruto). Avaliar número de combinações geradas e tempo (deve ser menor que força bruta sem cache).  
  **Esforço:** Alto.  
  **Dependências:** Task 1, Task 2.  
  **Riscos:** Explosão combinatória se não houver poda forte. Exaustão de memória ao armazenar combinações (usar geradores *lazy* ou limites).  
  **Referências:** Descrição do algoritmo *meet-in-the-middle* de busca por chaves. Conceito geral de branch-and-bound com bounding (abandonar ramo).

- [ ] **Implementar poda por limites (Branch-and-Bound)**  
  **Descrição:** Ao gerar subconjuntos (na recursão ou *DFS*), manter soma parcial acumulada. Se em algum ponto **soma_parcial > valor_alvo + tolerância** (ou se soma_parcial de um ramo mínimo possível não alcançar o alvo esperado), interromper aquela ramificação. Essa poda se aplica tanto no solver DP quanto no meet-in-middle.  
  **Motivação:** Essa abordagem segue o paradigma *branch-and-bound*: elimina ramos que não podem conter solução melhor, poupando tempo. No subset-sum, qualquer soma parcial que exceda o alvo não pode produzir uma diferença mínima, então deve ser descartada. Isso reduz exponencialmente as combinações testadas.  
  **Critérios de aceitação:** Em testes com valores variados, o número de subproblemas explorados deve ser significativamente menor (mensurar antes/depois da poda). Todos os matches ainda devem ser encontrados.  
  **Esforço:** Médio.  
  **Dependências:** Solvers base implementados (DP e meet-in-middle).  
  **Riscos:** Se a função de bound for mal calibrada, pode descartar soluções viáveis; testes extensivos são necessários.  
  **Pseudocódigo:**  
  ```python
  def search_subsets(candidatos, idx, soma_parcial):
      if soma_parcial > valor_alvo + tolerancia:
          return  # poda: soma já passou do limite
      if soma_parcial >= valor_alvo - tolerancia:
          registar_solucao_atual()
      for j in range(idx, len(candidatos)):
          search_subsets(candidatos, j+1, soma_parcial + candidatos[j])
  ```  
  **Referências:** Conceito básico de branch-and-bound. Técnicas de poda em subset-sum (e.g., Schroeppel–Shamir) são bem conhecidas na literatura de otimização.

- [ ] **Cache de combinações e resultados intermediários**  
  **Descrição:** Armazenar resultados de cálculos repetitivos em estruturas de dados (p. ex. dicionários) para evitar reexecuções. Exemplos: mapear somas já calculadas de subconjuntos a suas combinações, memoizar chamadas de DP (programação dinâmica com *memoization*).  
  **Motivação:** Caching reduz trabalho repetido. Por exemplo, se dois lançamentos têm a mesma data/sinal, possivelmente gerarão candidatos idênticos; armazená-los economiza CPU. Na literatura, arquiteturas distribuídas enfatizam “*smart caching tactics*” e otimização de consulta para desempenho. Em SSMP, técnicas similares (manter tabela de somas pré-computadas) aceleram buscas.  
  **Critérios de aceitação:** Estratégias de caching (ex: `cache[(frozenset(cands), valor_alvo)] = resultado`) devem reduzir tempo em casos repetidos. Testes de performance mostram aceleração com cache ativado. A memória usada permanece dentro de limites aceitáveis (monitorar uso).  
  **Esforço:** Médio.  
  **Dependências:** Solvers base concluídos.  
  **Riscos:** Consumo de memória pode aumentar; controlá-lo via limites ou purgas periódicas.  
  **Pseudocódigo:**  
  ```python
  cache = {}
  def solver_dp(candidatos, target):
      key = (tuple(candidatos), target)
      if key in cache:
          return cache[key]
      solucao = dp_resolve(candidatos, target)  # implementação DP
      cache[key] = solucao
      return solucao
  ```  
  **Referências:** Artigo JISEM salienta “smart caching tactics” para reduzir sobrecarga computacional em reconciliação. Também em SSMP, os solvers usam caching de somas para *lookup* eficiente.

- [ ] **Deduplicação de combinações equivalentes**  
  **Descrição:** Evitar gerar ou processar combinações equivalentes quando os valores são repetidos. Por exemplo, para valores iguais, usar combinação de índices ordenados e ignorar permutações.  
  **Motivação:** Em muitos casos reais há lançamentos com mesmo valor e data (PIX de mesmo valor, taxas iguais). O algoritmo atual pode testar várias permutações de subconjuntos iguais. Deduplicar reduz efetivamente o espaço de busca. Técnicas como “ignorar ramos repetidos” são usadas em algoritmos eficientes de *subset-sum*.  
  **Critérios de aceitação:** Combinações geradas não contêm permutações redundantes de índices. Em testes de casos com valores repetidos, o número total de combinações exploradas cai drasticamente.  
  **Esforço:** Médio.  
  **Dependências:** Solvers base.  
  **Riscos:** Implementação incorreta pode perder combinações válidas. Usar convenções sólidas (sempre avançar índices, usar ordenação) para evitar omissões.  
  **Referências:** Princípios de programação combinatorial sugerem eliminar ramos simétricos (ex: alfabeto ordenado) para evitar duplicação de trabalho.  

- [ ] **Multi-critério de ranqueamento e seleção de candidatos**  
  **Descrição:** Definir uma função de pontuação que combine vários fatores: proximidade de data, proximidade de valor, correspondência de descrições/campos (CPF/CNPJ, histórico, documento) e cardinalidade (número de itens combinados). Ordenar candidatos por essa pontuação antes de chamar o solver. Por exemplo: `score = α·|valor_diff| + β·data_diff + γ·(campos/text similarity)`.  
  **Motivação:** Ajusta a prioridade dos casos. Por exemplo, dois PIX iguais mas de beneficiários diferentes não devem pontuar alto. A prática recomenda “pontuação de confiança” para matches: matches de alta confiança podem ser aprovados automaticamente. Um score bem calibrado reduz falsos positivos e destaca casos mais prováveis.  
  **Critérios de aceitação:** O sistema deve exibir um *score* para cada combinação candidata. Testes qualitativos (revisão manual) e quantitativos (taxa de acerto) mostram melhoria na seleção. Matches de baixa pontuação são revisados pelo usuário.  
  **Esforço:** Médio.  
  **Dependências:** Dados normalizados (fornecedor, CNPJ, descrições) já integrados.  
  **Riscos:** Escolha das ponderações (α, β, γ) é subjetiva; pode exigir iteração e feedback. Deve evitar viés injusto e documentação da fórmula para auditoria.  
  **Pseudocódigo:**  
  ```python
  def calcular_score(combo_origem, combo_extrato):
      diff_valor = abs(sum_valores_origem - sum_valores_extrato)
      diff_data  = abs(data_origem - data_extrato).days
      score = w1 * diff_valor + w2 * diff_data
      + w3 * text_similarity(descricao_origem, historico_extrato)
      + w4 * cardinalidade_penalty(len(combo_origem), len(combo_extrato))
      return score
  ```  
  **Referências:** As “sete patterns” de conciliação usam regras configuráveis e scores de confiança. Estudos de SSMP focam apenas valor e contagem, então incorporar metadados (texto, IDs) é uma extensão recomendada.  

- [ ] **Resolver conflitos globalmente (matching global)**  
  **Descrição:** Em vez de conciliar cada lançamento de origem sequencialmente, gerar um conjunto de candidatos de match e resolver de forma global para maximizar um objetivo (p. ex. número total de registros conciliados ou confiança agregada). Isso pode envolver modelar o problema como *bipartite matching ponderado* ou um MILP de cobertura máxima. O algoritmo atual é **guloso**: aceita o primeiro match disponível, o que pode impedir soluções ótimas. A solução ótima de SSMP envolve maximizar combinações conciliadas.  
  **Motivação:** Um match inicial “ruim” pode usar lançamentos que valiam um melhor ajuste N:M depois, reduzindo o resultado global. Estratégias de matching global (ex: Hungarian algorithm ou ILP) otimizam a atribuição total. Em SSMP propõe-se maximizar tanto *número de matches* quanto cobertura total.  
  **Critérios de aceitação:** Medir a quantidade ou porcentagem de registros conciliados no conjunto completo. Comparar o algoritmo atual (guloso) com o global: o global deve apresentar maior cobertura geral em instâncias de teste complexas.  
  **Esforço:** Alto (modelagem complexa).  
  **Dependências:** Geração de todos candidatos possíveis e scoring (tarefas anteriores).  
  **Riscos:** Alta complexidade (NP-hard); soluções exatas só viáveis para volumes pequenos ou usar heurísticas (ex: caminho mínimo em grafo). Pode exigir simplificações (limitar candidatos).  
  **Referências:** O SSMP define objetivo de maximizar matches e elementos conciliados. Métodos de atribuição máxima (weighted matching) são canônicos em reconciliação geral (ver teoremas de otimização combinatória).

- [ ] **Incorporar timeout e cancelamento interno**  
  **Descrição:** Implementar mecanismos de interrupção em loops intensivos (por ex. checar tempo decorrido a cada *n* combinações geradas e abortar se ultrapassar limite configurado). Ferramentas de conciliação corporativa geralmente precisam de **SLAs** por transação.  
  **Motivação:** Evita travamentos silenciosos. O encadeamento atual checa cancelamento a cada 200 iterações, mas um único laço pode gerar milhões de combinações. O branch-and-bound também suporta parada quando a solução é “boa o suficiente”. Timeout garantem que cenários difíceis não bloqueiem o sistema.  
  **Critérios de aceitação:** Se a execução exceder um tempo pré-definido (por ex. 1 segundo por origem), o solver aborta graciosa- mente e registra *warning*. Testes simulam grandes lotes para confirmar que há resposta em tempo.  
  **Esforço:** Baixo.  
  **Dependências:** Solvers implementados.  
  **Riscos:** Interrupções podem deixar alguns lançamentos não conciliados; exigir política de fallback (ex: registrar como exceção).  
  **Referências:** Em branch-and-bound, é comum “parar quando a solução for boa o suficiente”. Projetos industriais sugerem limites de tempo para reconciliação em lotes de alto volume.

- [ ] **Paralelizar geração de candidatos e solvers**  
  **Descrição:** Identificar partes independentes do algoritmo para rodar em paralelo (threads ou processos). Possibilidades: processamento de origens diferentes simultaneamente, cálculos de combinações paralelas (p.ex. dividir lista de candidatos em segmentos e mesclar resultados), ou usar rotinas de BLAS para DP em larga escala.  
  **Motivação:** Em ambientes de alto volume, a recorrência de execução independente é alta. O framework FLSSS mostra como otimizar *subset sum* com multithreading. Espera-se ganhos lineares até o número de núcleos disponíveis.  
  **Critérios de aceitação:** Benchmark de concorrência (por ex. inserir 1000 lançamentos) mostra redução significativa do tempo total (idealmente ~divisão pelo nº de threads).  
  **Esforço:** Alto (sincronização, debug).  
  **Dependências:** Tarefas críticas concluídas, especialmente solvers recursivos.  
  **Riscos:** Condição de corrida, consumo de memória duplicado, overhead de comunicação. O aumento de throughput deve compensar a complexidade.  
  **Referências:** Algoritmos de soma de subconjuntos modernos (p.ex. FLSSS) são “*friendly to multithreading*”, extraindo o máximo de CPUs para busca.

- [ ] **Melhorar logs e auditoria (trace das decisões)**  
  **Descrição:** Registrar metadados detalhados para cada match: critérios usados, scores dos candidatos rejeitados/aceitos, tempo de execução de cada fase, número de combinações geradas/descarregadas, e eventos de timeout/poda.  
  **Motivação:** Em ambientes regulados, é obrigatório explicar como cada decisão foi tomada. Relatórios de auditoria devem mostrar, por lançamento, qual regra ou algoritmo foi aplicado, assim como estatísticas de performance. O texto do JISEM enfatiza “integridade transacional e auditoria” no fluxo de dados financeiro.  
  **Critérios de aceitação:** Cada correspondência armazenada no banco de dados vem acompanhada de um log estruturado. Exemplos de logs: *“Match Automático: 100+50=150 (tolerância±0.01) – Found by DP solver (time 5ms)”*. Testes de rastreabilidade confirmam que os logs permitem reconstruir qualquer decisão.  
  **Esforço:** Médio.  
  **Dependências:** Todas as funcionalidades acima (para logar seus resultados).  
  **Riscos:** Excesso de logs pode afetar o desempenho e levantar questões de privacidade. Deve-se definir nível de verbosidade configurável.  
  **Referências:** O guia de arquitetura (p. ex. [11]) salienta a importância de “audit trails” e de pontuar cada match com confiança. Práticas DevOps recomendam logs consistentes por camada.

- [ ] **Diagrama de fluxo de dados, arquitetura e cronograma (Mermaid)**  
  **Descrição:** Criar diagramas *Mermaid* que ilustrem:  
    - **Fluxo de dados:** Origem dos registros (sistemas internos, bancos), ETL de ingestão, pipelines de validação, geração de candidatos e pipeline do matcher.  
    - **Arquitetura modular:** Componentes `CandidateGenerator`, `Ranker`, `Solver`, `ConflictResolver`, `Auditor` e suas conexões.  
    - **Cronograma de implementação:** Timeline com fases (Precisão, Performance, Escalabilidade, Auditoria) e marcos de entrega.  
  **Motivação:** Facilita a comunicação entre equipe técnica e negócios. Diagramas visuais ajudam no planejamento e na auditoria da própria solução (ver padrões de arquitetura recomendados).  
  **Critérios de aceitação:** Diagramas revisados e aprovados pela equipe. Usados em documentação oficial do projeto.  
  **Esforço:** Baixo (produzir mermaid markup).  
  **Dependências:** Independente (pode ser feito em paralelo como documentação).  
  **Riscos:** Manutenção dos diagramas (mantê-los sincronizados ao longo do projeto).  

```mermaid
flowchart LR
    Extrato[Extrato Bancário] -->|dados| Ingestão[ETL / Normalização]
    Lançamentos[Lançamentos Internos] -->|dados| Ingestão
    Ingestão --> CandidateGenerator[Gerador de Candidatos]
    CandidateGenerator --> Ranker[Ranker e Filtro]
    Ranker --> Solver[Solver (DP, B\&B, MILP ...)]
    Solver --> ConflictResolver[Resolução Global de Conflitos]
    ConflictResolver --> Auditor[Auditor/Logs]
    Auditor --> Relatórios[Relatórios de Conciliação]
```

```mermaid
flowchart LR
    subgraph Entrada
        A[Importação de Dados] 
    end
    subgraph Processamento
        B[CandidateGenerator] --> C[Ranker de Candidatos]
        C --> D[Solver de Combinações]
        D --> E[ConflictResolver]
    end
    subgraph Saída
        F[Resultados Consolidados]
    end
    A --> B
    E --> F
    F --> Auditoria[Auditoria/Logs]
    Auditoria --> F
```

```mermaid
timeline
    title Roadmap de Implementa\u00e7\u00e3o
    section Fase 1: Precis\u00e3o
      2026-08-01 : Valores convertidos p/ inteiros (centavos) : Crit\u00e9rio = sem erro num\u00e9rico
      2026-09-01 : Solver DP com poda implementado : Crit\u00e9rio = matches corretos em inst\u00e2ncias teste
      2026-10-01 : Pontua\u00e7\u00e3o multicrit\u00e9rio ativada : Crit\u00e9rio = match de alta confiabilidade auto-aprovado
    section Fase 2: Performance
      2026-11-01 : Cache de combina\u00e7\u00f5es implementado : Crit\u00e9rio = <50% do tempo original em casos testes
      2026-12-01 : Timeout e cancelamento internos : Crit\u00e9rio = interrupt em 1s se muito custoso
      2027-01-01 : Paraleliza\u00e7\u00e3o em multiplos threads : Crit\u00e9rio = ganho de ~N vezes com N cores
    section Fase 3: Escalabilidade
      2027-03-01 : Interface gen\u00e9rica de Solvers definida : Crit\u00e9rio = troca entre MILP/DP sem refatorar
      2027-05-01 : Resolver Global (matching \u00f3timo) implementado : Crit\u00e9rio = maior cobertura geral
    section Fase 4: Auditoria
      2027-06-01 : Logs de decis\u00f5es detalhados : Crit\u00e9rio = rastreamento completo de cada match
      2027-08-01 : Relat\u00f3rios e visualiza\u00e7\u00e3o pronto : Crit\u00e9rio = qualidade de dados audit\u00e1vel
```

### Tabelas Comparativas de Algoritmos

| Algoritmo          | Complexidade        | Memória               | Quando usar                       |
|--------------------|---------------------|-----------------------|-----------------------------------|
| **Bruto (2^n)**    | Exponencial (O(2^n))| O(n) (recursão)       | n muito pequeno (<20)             |
| **Branch-and-Bound**| Variável (depende do bound) | Menor que exaustivo (podas) | Prefira quando poda eficaz possível; quer ótimo garantido. |
| **Meet-in-Middle** | O(2^{n/2} · poly(n))| O(2^{n/2}) (tabelas)  | n ≈ 30–40; pré-computar ambas metades; usa cache e busca binária.|
| **DP (pseudopol.)**| O(n·S) onde S é soma| O(S)                  | Valores discretizados não muito grandes; garante solução exata se S manejável.|
| **MILP (CPLEX/GLPK)** | Exponencial (heurísticas) | Depende do solver      | n e cardinalidades pequenos; busca solução global ótima; bom para validar casos críticos.|
| **Heurísticas / Vorazes** | O(n^k) para k limit. | Baixa (uso local)    | Grandes volumes; busca rápida sem garantia ótima; utilizar como fallback ou prelúdio às abordagens exatas. |

### Roadmap em Fases

1. **Precisão (até out/2026):** *Conversão de floats para inteiros*; *Solver DP + Branch-and-Bound*; *Score multicritério*. **Sucesso:** Matches exatos ou dentro da tolerância, sem erros de arredondamento; métricas de precisão elevadas.  
2. **Performance (nov/2026 – fev/2027):** *Cache de combinações*; *Timeout interno*; *Paralelização de solvers*. **Sucesso:** Redução significativa de tempo em benchmarks (p.ex. >2x paralelismo); sem travamentos imprevistos.  
3. **Escalabilidade (mar/2027 – mai/2027):** *Interface unificada de solver*; *Resolução global de matching*. **Sucesso:** Conciliações otimizadas globalmente (comparadas com baseline guloso) e fácil integração de novos métodos (ex: troca rápida de solver DP por ILP).  
4. **Auditabilidade (jun/2027 – ago/2027):** *Logs extensivos*; *Relatórios e dashboards*. **Sucesso:** Todas as decisões conciliatórias registradas e explicáveis (verificada rastreabilidade), relatórios cumprindo requisitos de auditoria.

Cada fase terá _milestones_ claros (ex.: **acabamento de cada tarefa crítica** com critérios mensuráveis como tempo, taxa de acerto). O progresso será avaliado através de **testes automatizados** (unitários e de integração) e **métricas operacionais** (tempo por transação, consumo de CPU/ memória, taxa de conciliação bem-sucedida).

**Fontes Prioritárias:** Nos itens acima citamos referências como o trabalho de Wu et al. sobre SSMP, que detalha soluções ótimas e heurísticas, e artigos industriais (JISEM, Formance) sobre padrões de conciliação. Também são consideradas diretrizes conhecidas em otimização (Wikipedia sobre *branch-and-bound*) e literatura de algoritmos de soma de subconjuntos (ramificações, programação dinâmica, meet-in-middle). Cada tarefa mencionada inclui referências relevantes para pesquisa adicional. 

Este plano detalhado visa elevar o motor de conciliação para um nível corporativo de confiabilidade, eficiência e governança, equilibrando rigor matemático com necessidades práticas de engenharia de software.