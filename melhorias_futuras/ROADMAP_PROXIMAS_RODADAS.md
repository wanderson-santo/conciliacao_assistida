# 🗺️ Roadmap de Melhorias — Próximas Rodadas

Este documento detalha as evoluções sugeridas para o Motor de Conciliação Financeira, focando em elevar o sistema de um processamento heurístico para um motor de otimização global e inteligência de dados.

---

## 🔵 Fase 1: Inteligência e Acurácia (Scoring Multicritério)

Atualmente, o sistema prioriza matches baseando-se quase exclusivamente em **Valor** e **Data**. A próxima evolução deve introduzir um peso semântico.

- [ ] **Implementar Score Multicritério:**
    - Criar uma função de pontuação que considere:
        - **Texto (Fuzzy Match):** Similaridade entre descrições/históricos (ex: Levenshtein ou Jaro-Winkler).
        - **Identificadores:** Batimento de CNPJ, CPF ou IDs de transação.
        - **Cardinalidade:** Penalizar matches com excesso de registros (ex: preferir 1:2 a 1:10 se o valor for o mesmo).
- [ ] **Ordenação Dinâmica de Processamento:**
    - Iniciar a conciliação pelos lançamentos "mais fáceis" ou "mais restritivos" (ex: valores únicos ou janelas de data menores), reduzindo o consumo de candidatos para os casos complexos.

---

## 🟢 Fase 2: Otimização Global (Fim da Estratégia Gulosa)

O motor atual é **guloso** (greedy): ele aceita o primeiro match que encontra. Isso pode impedir que um lançamento seja usado em uma combinação melhor posteriormente.

- [ ] **Resolução Global de Conflitos:**
    - Em vez de conciliar um a um, o sistema deve gerar todos os candidatos possíveis para um bloco de dados e resolver como um **Problema de Atribuição Ponderada** (Weighted Bipartite Matching).
    - Utilizar algoritmos como o **Algoritmo Húngaro** ou modelagem **MILP Global** para maximizar o valor total conciliado ou o score de confiança agregado.

---

## 🟡 Fase 3: Performance e Escalabilidade

Para lidar com volumes de centenas de milhares de registros sem degradação linear de performance.

- [ ] **Caching de Combinações:**
    - Implementar cache para conjuntos de candidatos idênticos (muito comum em taxas bancárias ou PIX de mesmo valor).
- [ ] **Paralelização por Blocos:**
    - Dividir os dados em "ilhas" independentes (ex: por mês ou por conta bancária) e processar cada ilha em threads paralelas.
- [ ] **Solver DP (Programação Dinâmica):**
    - Agora que operamos com inteiros, implementar um solver de Subset Sum via Programação Dinâmica, que é extremamente rápido para alvos de valor moderado.

---

## 🔴 Fase 4: Auditoria Avançada e UX

- [ ] **Dashboard de Explicabilidade:**
    - Na interface, permitir que o usuário clique em um match e veja o "porquê" daquela escolha (ex: "Match escolhido por similaridade de 95% no texto e diferença de 0 dias").
- [ ] **Aprendizado de Máquina (Feedback Loop):**
    - Registrar quando um usuário desfaz um match manual e usar esse dado para ajustar os pesos (α, β, γ) do scoring multicritério automaticamente.

---

## 📊 Tabela de Priorização Sugerida

| Melhoria | Impacto | Esforço | Prioridade |
| :--- | :--- | :--- | :--- |
| **Scoring Textual (Fuzzy)** | Altíssimo | Médio | **P0 (Imediato)** |
| **Ordenação por Restrição** | Médio | Baixo | **P1** |
| **Solver DP (Inteiros)** | Alto | Médio | **P1** |
| **Matching Global** | Altíssimo | Alto | **P2** |
| **Paralelização** | Médio | Alto | **P3** |
