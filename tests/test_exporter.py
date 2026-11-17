from __future__ import annotations

import pandas as pd

from conciliacao.config import ConciliacaoConfig
from conciliacao.core.models import ResultadoMatch, TipoMatch
from conciliacao.exporter import _matches_para_df, _rejeitados_para_df


def _dfs():
    razao = pd.DataFrame({
        "Data": pd.to_datetime(["2024-01-10"]),
        "Valor": [100.0],
        "Texto": ["PAGAMENTO A"],
        "_linha_excel": [2],
    })
    extrato = pd.DataFrame({
        "Data": pd.to_datetime(["2024-01-10", "2024-01-10"]),
        "Valor": [60.0, 40.0],
        "lançamento": ["PAGAMENTO B", "PAGAMENTO C"],
        "_linha_excel": [2, 3],
    })
    return razao, extrato


def test_rejeitados_para_df_expoe_motivos_e_linhas():
    razao, extrato = _dfs()
    rejeitados = [{
        "fase": 3,
        "tipo_match": "1:N",
        "indices_origem": [0],
        "indices_alvo": [0, 1],
        "valor_origem": 100.0,
        "valor_alvo": 100.0,
        "diferenca": 0.0,
        "score": 98.5,
        "confianca_operacional": 98.5,
        "margem": 0.0,
        "nivel": "baixo",
        "motivos": ["margem 0.0 abaixo do mínimo 12.0 para 1:N"],
    }]
    df = _rejeitados_para_df(
        rejeitados, razao, extrato,
        ConciliacaoConfig(coluna_texto_razao_orig="Texto",
                          coluna_texto_extrato_orig="lançamento"))

    assert len(df) == 1
    linha = df.iloc[0]
    assert linha["Linhas_Razao"] == "2"
    assert linha["Linhas_Extrato"] == "2, 3"
    assert "margem" in linha["Motivos_Nao_Aceite"]
    assert linha["Status"] == "Aguardando revisão"


def test_matches_para_df_inclui_confianca_operacional():
    razao, extrato = _dfs()
    match = ResultadoMatch(
        indices_origem=[0],
        indices_alvo=[0, 1],
        valor_origem=100.0,
        valor_alvo=100.0,
        diferenca=0.0,
        tipo_match=TipoMatch.UM_PARA_N,
        fase=3,
        score=98.5,
        confianca_operacional=98.5,
        margem_confianca=100.0,
        nivel_confianca="alto",
        detalhes_score="V:100 | D:100 | T:0 | ID:0 | C:90",
    )
    conciliados, auditoria = _matches_para_df([match], razao, extrato)

    assert conciliados.iloc[0]["Nivel_Confianca"] == "alto"
    assert conciliados.iloc[0]["Margem_Confianca"] == 100.0
    assert set(auditoria["Lado"]) == {"RAZÃO", "EXTRATO"}
    assert auditoria.iloc[0]["Confianca_Operacional"] == 98.5
