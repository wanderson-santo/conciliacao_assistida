# Relatório Técnico de Avaliação
## Algoritmo de Conciliação N:M (`NMMatcher`)

**Versão analisada:** Meet in the Middle Aprimorado  
**Objetivo:** Identificar fragilidades arquiteturais, algorítmicas e de escalabilidade, propondo melhorias para aumentar a confiabilidade, desempenho, precisão e auditabilidade.

---

# Resumo Executivo

A implementação apresenta um nível de maturidade acima da média para mecanismos de conciliação financeira.

Entre os pontos positivos destacam-se:

- Proteção contra explosão combinatória.
- Controle de reutilização de lançamentos.
- Busca eficiente por tolerância utilizando `bisect`.
- Armazenamento de múltiplas combinações para a mesma soma.
- Estrutura relativamente simples e de fácil manutenção.
- Boa legibilidade do código.

Entretanto, ainda existem limitações importantes que podem comprometer:

- escalabilidade;
- determinismo dos resultados;
- qualidade das conciliações;
- auditabilidade;
- desempenho em grandes volumes.

---

# Avaliação Geral

| Critério | Nota |
|----------|------|
| Correção lógica | **9,5 / 10** |
| Robustez | **8,5 / 10** |
| Performance | **8,0 / 10** |
| Escalabilidade | **7,5 / 10** |
| Determinismo | **7,5 / 10** |
| Auditabilidade | **8,0 / 10** |
| Qualidade para Produção | **8,8 / 10** |

---

# Pontos Positivos

## 1. Proteção contra explosão combinatória

O algoritmo limita o número de combinações possíveis quando a quantidade de candidatos cresce excessivamente.

Isso impede travamentos completos do processo.

Além disso:

- registra aviso de auditoria;
- reduz os candidatos;
- mantém o processamento.

---

## 2. Busca eficiente utilizando `bisect`

Ao invés de percorrer todas as somas geradas, utiliza:

```python
bisect_left()
bisect_right()
```

reduzindo a busca de:

```
O(n)
```

para aproximadamente

```
O(log n)
```

---

## 3. Evita reutilização de lançamentos

Antes de criar um match verifica:

```python
origem_conciliada

alvo_conciliado
```

Isso elimina diversas inconsistências comuns.

---

## 4. Permite múltiplas combinações para uma mesma soma

Ao utilizar:

```python
defaultdict(list)
```

não perde soluções quando duas combinações diferentes possuem exatamente o mesmo valor.

---

## 5. Código organizado

A separação em métodos auxiliares facilita manutenção futura.

---

# Fragilidades Encontradas

---

# 1. Não é um Meet in the Middle verdadeiro

## Problema

O algoritmo é descrito como Meet in the Middle.

Na prática ele faz:

```
gera todas as combinações da origem

↓

para cada combinação do alvo

↓

procura uma soma semelhante
```

Ou seja:

```
Origem

C(n,1)

C(n,2)

C(n,3)

...

↓

Alvo

C(m,1)

C(m,2)

...
```

Isso continua sendo praticamente uma enumeração completa dos subconjuntos.

### Impacto

- custo computacional elevado;
- pouca escalabilidade.

### Recomendação

Implementar o Meet in the Middle clássico:

- dividir cada conjunto em duas metades;
- gerar subconjuntos independentes;
- combinar apenas os resultados.

---

# 2. Heurística baseada apenas na proximidade da data

## Problema

Quando há muitos candidatos:

```
mantém apenas os mais próximos da data.
```

O problema é que o lançamento correto pode possuir uma data um pouco mais distante.

Resultado:

```
match existente

↓

descartado
```

### Impacto

Falso negativo.

### Recomendação

Criar um score composto.

Exemplo:

```
Score

60%

valor

+

30%

data

+

10%

descrição
```

---

# 3. Primeiro match encontrado vence

## Problema

Assim que encontra uma solução:

```python
break
```

Todo o restante deixa de ser analisado.

### Impacto

Resultados dependentes da ordem das combinações.

Não necessariamente encontra a melhor solução.

### Recomendação

Gerar todos os candidatos válidos.

Aplicar uma função de ranking.

Selecionar apenas o melhor.

---

# 4. Algoritmo guloso (Greedy)

## Problema

Cada origem é conciliada imediatamente.

```
Origem

↓

primeiro match encontrado

↓

marca conciliado

↓

segue
```

Não existe visão global.

### Impacto

Pode impedir a melhor conciliação possível.

### Recomendação

Separar em duas etapas.

1. Gerar candidatos.

2. Resolver conflitos globalmente.

Possíveis técnicas:

- Maximum Weight Matching;
- Grafo Bipartido;
- Branch and Bound.

---

# 5. Não existe cache de combinações

## Problema

Candidatos semelhantes aparecem repetidamente.

Mesmo assim todas as combinações são recalculadas.

### Impacto

Grande desperdício de CPU.

### Recomendação

Criar cache.

Exemplo:

```python
cache[
frozenset(candidatos)
]
```

ou

```python
cache[
(data_ref,
tuple(candidatos))
]
```

---

# 6. Uso de float para dinheiro

## Problema

O algoritmo trabalha com:

```python
round(...,2)
```

Float nunca representa dinheiro com precisão absoluta.

### Impacto

Pode ocorrer:

```
0.01

↓

0.00999999
```

ou

```
0.015

↓

0.01

ou

0.02
```

### Recomendação

Converter tudo para centavos.

```
R$ 15,37

↓

1537
```

Todo o algoritmo passa a utilizar inteiros.

---

# 7. Não considera informações semânticas

Hoje apenas compara:

- valor;
- data;
- sinal.

Ignora completamente:

- fornecedor;
- favorecido;
- CNPJ;
- banco;
- documento;
- histórico.

### Impacto

Maior probabilidade de falso positivo.

### Recomendação

Adicionar score textual.

---

# 8. Não prioriza menor cardinalidade

Hoje tanto faz:

```
1000

↓

200+300+500
```

ou

```
1000

↓

100+100+200+200+400
```

### Recomendação

Priorizar soluções com menos lançamentos.

Isso reduz risco operacional.

---

# 9. Crescimento elevado de memória

Todas as combinações são armazenadas.

```
dict

↓

lista

↓

tuple
```

Bases maiores podem consumir centenas de MB.

### Recomendação

- geração lazy;
- iteradores;
- poda antecipada.

---

# 10. Não existe poda por valor

Mesmo quando uma soma parcial já ultrapassa qualquer alvo possível, a geração continua.

### Exemplo

```
200

+

300

+

900

=

1400
```

Se o maior alvo é:

```
1000
```

essa combinação jamais deveria continuar.

### Recomendação

Implementar Branch and Bound.

---

# 11. Combinações equivalentes

Valores repetidos geram inúmeras combinações iguais.

Exemplo:

```
100

100

100

100
```

Gera:

```
1-2

1-3

1-4

2-3

2-4

3-4
```

Todas representam exatamente:

```
100 + 100
```

### Recomendação

Deduplicar combinações equivalentes.

---

# 12. Ausência de timeout

Uma única linha pode consumir minutos.

### Recomendação

Adicionar:

- limite de tempo;
- limite de combinações;
- cancelamento interno.

---

# 13. Auditoria limitada

Hoje registra apenas:

- match;
- aviso de explosão combinatória.

Seria interessante registrar:

- tempo gasto;
- combinações geradas;
- combinações descartadas;
- podas;
- score;
- heurísticas utilizadas;
- motivo da escolha.

---

# 14. Cancelamento pouco frequente

Hoje verifica cancelamento apenas:

```python
if i % 50 == 0
```

Durante uma geração enorme de combinações o usuário pode ficar aguardando vários minutos.

### Recomendação

Verificar cancelamento também dentro dos loops de combinação.

---

# 15. Ordem fixa de processamento

Hoje percorre:

```
linha 1

linha 2

linha 3
```

Independentemente da dificuldade.

### Recomendação

Ordenar por:

- menor quantidade de candidatos;
- valores raros;
- descrições únicas;
- maior restrição.

Isso normalmente aumenta bastante a taxa de acerto.

---

# Melhorias Prioritárias

## Prioridade Alta

- Implementar função global de custo.
- Eliminar uso de float.
- Criar cache de combinações.
- Implementar poda por valor.
- Adicionar score multicritério.
- Melhorar auditoria.

---

## Prioridade Média

- Timeout por lançamento.
- Deduplicação de combinações.
- Ordenação inteligente dos lançamentos.
- Cancelamento mais frequente.

---

## Prioridade Baixa

- Refatoração para Meet in the Middle clássico.
- Paralelização da geração de subconjuntos.
- Compressão de estruturas de memória.

---

# Roadmap Recomendado

## Fase 1 — Precisão

- Score multicritério.
- Inteiros para valores monetários.
- Melhor seleção de candidatos.

---

## Fase 2 — Performance

- Cache.
- Branch and Bound.
- Deduplicação.

---

## Fase 3 — Escalabilidade

- Meet in the Middle verdadeiro.
- Paralelização.
- Estruturas compactas.

---

## Fase 4 — Auditoria

- Score detalhado.
- Log das decisões.
- Métricas de execução.
- Estatísticas de busca.

---

# Conclusão

A implementação atual já representa uma base sólida para um mecanismo de conciliação N:M e demonstra boas práticas de engenharia, especialmente no tratamento de explosão combinatória, reutilização de lançamentos e organização do código.

Entretanto, sua estratégia de resolução ainda é predominantemente gulosa e local, o que limita sua capacidade de encontrar a melhor solução global em cenários complexos.

As melhorias propostas concentram-se em três pilares:

1. **Precisão**, incorporando critérios adicionais de decisão (valor, data, descrição, documentos, cardinalidade e score global);

2. **Escalabilidade**, reduzindo o custo computacional por meio de cache, poda de busca, deduplicação e algoritmos mais eficientes;

3. **Auditabilidade**, registrando de forma transparente todo o processo decisório para permitir rastreabilidade, explicabilidade e conformidade com requisitos de auditoria.

Com a implementação dessas evoluções, o componente poderá atingir um nível compatível com motores de conciliação financeira corporativos utilizados em ERPs e plataformas de gestão financeira de grande porte, oferecendo maior confiabilidade, desempenho e capacidade de processamento em bases de dados de grande volume.