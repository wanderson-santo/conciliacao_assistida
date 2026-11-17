"""
Eliminação de lançamentos que se anulam mutuamente.

Identifica pares com mesmo valor absoluto, sinais opostos e
mesmo período contábil, removendo-os antes das etapas de conciliação.
"""

from __future__ import annotations

import logging
from collections import defaultdict

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)


def eliminar_lancamentos_anulados(
    df: pd.DataFrame,
    coluna_valor: str = "Valor",
    coluna_data:  str = "Data",
    periodo:      str = "M",
    tolerancia:   float = 0.0,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Identifica e remove pares de lançamentos que se anulam contabilmente.

    Critérios para anulação:
    - Mesmo período (mês/trimestre/ano conforme `periodo`)
    - Mesmo valor absoluto (dentro de `tolerancia`)
    - Sinais opostos (+X e -X)

    Args:
        df: DataFrame com os lançamentos
        coluna_valor: Nome da coluna de valores
        coluna_data: Nome da coluna de datas
        periodo: Frequência de agrupamento ("M", "Q", "Y")
        tolerancia: Tolerância em R$ para diferença entre valores absolutos

    Returns:
        Tupla (df_limpo, df_anulados):
        - df_limpo: DataFrame sem os pares anulados
        - df_anulados: DataFrame com os pares eliminados (para auditoria)
    """
    df = df.copy()
    df["_periodo"] = df[coluna_data].dt.to_period(periodo)
    df["_abs"]     = df[coluna_valor].abs().round(2)
    df["_sinal"]   = np.sign(df[coluna_valor])
    df["_anulado"] = False

    pares_anulados = []

    for periodo_val, grupo in df.groupby("_periodo"):
        positivos = grupo[grupo["_sinal"] > 0].copy()
        negativos = grupo[grupo["_sinal"] < 0].copy()

        if positivos.empty or negativos.empty:
            continue

        # Índice invertido: valor_abs → fila de índices do DataFrame
        idx_neg: dict[float, list[int]] = defaultdict(list)
        for i, row in negativos.iterrows():
            idx_neg[row["_abs"]].append(i)

        for i, row_pos in positivos.iterrows():
            if df.at[i, "_anulado"]:
                continue

            chave = row_pos["_abs"]

            # Busca exata primeiro
            if chave in idx_neg and idx_neg[chave]:
                j = idx_neg[chave].pop(0)
                if df.at[j, "_anulado"]:
                    continue
                _registrar_par(df, pares_anulados, i, j, periodo_val,
                               coluna_valor, coluna_data)
                continue

            # Busca com tolerância (se tolerancia > 0)
            if tolerancia > 0:
                for chave_neg in list(idx_neg.keys()):
                    if abs(chave - chave_neg) <= tolerancia and idx_neg[chave_neg]:
                        j = idx_neg[chave_neg].pop(0)
                        if df.at[j, "_anulado"]:
                            continue
                        _registrar_par(df, pares_anulados, i, j, periodo_val,
                                       coluna_valor, coluna_data)
                        break

    n_anulados = df["_anulado"].sum()
    logger.info(f"Eliminação de anulados: {n_anulados // 2} pares removidos "
                f"({n_anulados} lançamentos).")

    df_limpo = (
        df[~df["_anulado"]]
        .drop(columns=["_periodo", "_abs", "_sinal", "_anulado"])    )
    df_anulados = pd.DataFrame(pares_anulados)

    return df_limpo, df_anulados


def _registrar_par(
    df: pd.DataFrame,
    pares: list[dict],
    idx_pos: int,
    idx_neg: int,
    periodo_val,
    coluna_valor: str,
    coluna_data: str,
) -> None:
    """Marca o par como anulado e adiciona à lista de auditoria."""
    df.at[idx_pos, "_anulado"] = True
    df.at[idx_neg, "_anulado"] = True

    linha_pos = df.at[idx_pos, "_linha_excel"] if "_linha_excel" in df.columns else idx_pos + 2
    linha_neg = df.at[idx_neg, "_linha_excel"] if "_linha_excel" in df.columns else idx_neg + 2

    texto_col = "Texto" if "Texto" in df.columns else ("lançamento" if "lançamento" in df.columns else None)
    
    info_par = {
        "Periodo":       str(periodo_val),
        "Linha_Positivo": linha_pos,
        "Data_Positivo": df.at[idx_pos, coluna_data],
        "Valor_Positivo": df.at[idx_pos, coluna_valor],
        "Linha_Negativo": linha_neg,
        "Data_Negativo": df.at[idx_neg, coluna_data],
        "Valor_Negativo": df.at[idx_neg, coluna_valor],
        "Status":        "Anulado",
    }
    
    if texto_col:
        info_par[f"{texto_col}_Positivo"] = df.at[idx_pos, texto_col]
        info_par[f"{texto_col}_Negativo"] = df.at[idx_neg, texto_col]
        
    pares.append(info_par)