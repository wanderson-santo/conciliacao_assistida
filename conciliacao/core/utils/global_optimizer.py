"""
Otimizador Global de Conciliação.

Resolve conflitos de atribuição entre múltiplos candidatos usando o
algoritmo de atribuição linear (Munkres/Hungarian) para maximizar o score
total de confiança. Depois da atribuição global, cada par passa pelo gate
de confiança — matches ambíguos ou fracos não são aceitos automaticamente
e ficam disponíveis para a fila de revisão humana.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.optimize import linear_sum_assignment

from conciliacao.core.confidence import avaliar_match_11
from conciliacao.core.models import ResultadoMatch, TipoMatch
from conciliacao.core.utils.scoring import (
    calcular_score_match,
    calcular_score_operacional,
)
from conciliacao.config import ConciliacaoConfig


def resolver_conflitos_globais(
    df_origem: pd.DataFrame,
    df_alvo: pd.DataFrame,
    config: ConciliacaoConfig,
    janela_dias: int,
    tolerancia: float,
    fase: int,
) -> tuple[list[ResultadoMatch], np.ndarray, np.ndarray, list[dict]]:
    """
    Tenta encontrar a melhor atribuição 1:1 global para os registros pendentes.

    Returns:
        matches, origem_conciliada, alvo_conciliado, rejeitados
        onde `rejeitados` contém pares que a atribuição global sugeriu, mas
        que não passaram no gate de confiança.
    """
    if df_origem.empty or df_alvo.empty:
        return (
            [],
            np.zeros(len(df_origem), dtype=bool),
            np.zeros(len(df_alvo), dtype=bool),
            [],
        )

    # 1. Construir Matriz de Custo (Score Negativo)
    # Linhas = Origem, Colunas = Alvo
    n_orig = len(df_origem)
    n_alvo = len(df_alvo)

    # Matriz de custos inicializada com valor alto (impossível)
    matriz_custo = np.full((n_orig, n_alvo), 1e9)

    orig_datas = df_origem["Data"].values
    orig_vals = df_origem["Valor"].values
    alvo_datas = df_alvo["Data"].values
    alvo_vals = df_alvo["Valor"].values

    janela = np.timedelta64(janela_dias, "D")

    # Preencher matriz apenas para candidatos válidos (Valor e Data)
    for i in range(n_orig):
        data_o = orig_datas[i]
        val_o = orig_vals[i]

        # Filtro rápido por vetorização para encontrar candidatos no alvo
        mask_data = np.abs(alvo_datas - data_o) <= janela
        mask_valor = np.abs(alvo_vals - val_o) <= tolerancia
        candidatos_j = np.where(mask_data & mask_valor)[0]

        for j in candidatos_j:
            score, _ = calcular_score_match(
                valor_origem=val_o,
                valor_alvo=alvo_vals[j],
                data_origem=data_o,
                datas_alvo=[np.datetime64(alvo_datas[j])],
                texto_origem=df_origem.iloc[i].get(config.coluna_texto_razao, ""),
                textos_alvo=[df_alvo.iloc[j].get(config.coluna_texto_extrato, "")],
                config=config,
                id_origem=df_origem.iloc[i].get(config.coluna_id_razao, ""),
                ids_alvo=[df_alvo.iloc[j].get(config.coluna_id_extrato, "")],
            )
            # Minimizamos o custo -> Maximizar o score.
            # Incluímos TODOS os candidatos válidos por valor/data na matriz,
            # mesmo os de score baixo. Isso é essencial para a margem de
            # confiança: se um concorrente ruim fosse excluído da matriz, o
            # melhor candidato poderia parecer "único" e ser auto-aceito
            # indevidamente.
            matriz_custo[i, j] = 100 - score

    # 2. Resolver Atribuição Linear
    row_ind, col_ind = linear_sum_assignment(matriz_custo)

    matches = []
    rejeitados: list[dict] = []
    origem_conciliada = np.zeros(n_orig, dtype=bool)
    alvo_conciliado = np.zeros(n_alvo, dtype=bool)

    for i, j in zip(row_ind, col_ind):
        custo = matriz_custo[i, j]
        if custo >= 100:  # Se for um match válido
            continue

        score = 100 - custo
        val_o = orig_vals[i]
        val_a = alvo_vals[j]
        diferenca = round(val_o - val_a, 2)

        # Componentes completos para exibição e score operacional para o gate
        score_op, detalhes = calcular_score_operacional(
            valor_origem=val_o,
            valor_alvo=val_a,
            data_origem=orig_datas[i],
            datas_alvo=[np.datetime64(alvo_datas[j])],
            texto_origem=df_origem.iloc[i].get(config.coluna_texto_razao, ""),
            textos_alvo=[df_alvo.iloc[j].get(config.coluna_texto_extrato, "")],
            config=config,
            id_origem=df_origem.iloc[i].get(config.coluna_id_razao, ""),
            ids_alvo=[df_alvo.iloc[j].get(config.coluna_id_extrato, "")],
        )

        # Alternativas para a mesma origem: usadas para medir a margem de
        # confiança. Se o par atribuído não for o melhor da linha, a margem
        # fica negativa e o gate rejeita — o que é proposital.
        alternativas = [
            100 - matriz_custo[i, k]
            for k in range(n_alvo)
            if k != j and matriz_custo[i, k] < 100
        ]
        n_alternativas = len(alternativas)
        margem = (score - max(alternativas)) if alternativas else 100.0

        dias_diferenca = abs(
            float((np.datetime64(alvo_datas[j]) - np.datetime64(orig_datas[i]))
                  / np.timedelta64(1, "D"))
        )

        avaliacao = avaliar_match_11(
            config,
            diferenca=diferenca,
            dias_diferenca=dias_diferenca,
            score_operacional=score_op,
            margem=margem,
            n_alternativas=n_alternativas,
        )

        if not avaliacao.aceito:
            rejeitados.append({
                "fase": fase,
                "tipo_match": TipoMatch.UM_PARA_UM.value,
                "indices_origem": [df_origem.index[i]],
                "indices_alvo": [df_alvo.index[j]],
                "valor_origem": val_o,
                "valor_alvo": val_a,
                "diferenca": diferenca,
                "score": score,
                "confianca_operacional": avaliacao.score_operacional,
                "margem": avaliacao.margem,
                "nivel": avaliacao.nivel,
                "motivos": avaliacao.motivos,
            })
            continue

        matches.append(ResultadoMatch(
            indices_origem=[df_origem.index[i]],
            indices_alvo=[df_alvo.index[j]],
            valor_origem=val_o,
            valor_alvo=val_a,
            diferenca=diferenca,
            tipo_match=TipoMatch.UM_PARA_UM,
            fase=fase,
            score=score,
            detalhes_score=detalhes + " [Global Opt]",
            confianca_operacional=avaliacao.score_operacional,
            margem_confianca=avaliacao.margem,
            nivel_confianca=avaliacao.nivel,
        ))
        origem_conciliada[i] = True
        alvo_conciliado[j] = True

    return matches, origem_conciliada, alvo_conciliado, rejeitados
