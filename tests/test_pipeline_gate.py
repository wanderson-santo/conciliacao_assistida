from __future__ import annotations

import pandas as pd

from conciliacao.config import ConciliacaoConfig
from conciliacao.pipeline import PipelineConciliacao


def _config(tmp_path, monkeypatch, *, razao=None, extrato=None, **overrides) -> ConciliacaoConfig:
    if razao is None:
        razao = pd.DataFrame({
            "Data": pd.to_datetime(["2024-01-10", "2024-01-10"]),
            "Valor": [10.0, 20.0],
            "Texto": ["LANCAMENTO A", "LANCAMENTO B"],
        })
    if extrato is None:
        extrato = pd.DataFrame({
            "Data": pd.to_datetime(["2024-01-10", "2024-01-10"]),
            "Valor": [15.0, 15.0],
            "lançamento": ["LANCAMENTO X", "LANCAMENTO Y"],
        })

    caminho_razao = tmp_path / "razao.xlsx"
    caminho_extrato = tmp_path / "extrato.xlsx"
    caminho_razao.write_bytes(b"arquivo-razao-simulado")
    caminho_extrato.write_bytes(b"arquivo-extrato-simulado")

    def carregar_simulado(caminho, coluna_data, coluna_valor, aba=None):
        df = razao.copy() if str(caminho) == str(caminho_razao) else extrato.copy()
        df["_linha_excel"] = df.index + 2
        return df

    monkeypatch.setattr(
        "conciliacao.pipeline.carregar_e_normalizar", carregar_simulado)

    base = dict(
        arquivo_razao=str(caminho_razao),
        arquivo_extrato=str(caminho_extrato),
        arquivo_saida=str(tmp_path / "resultado.xlsx"),
        revisao_db=str(tmp_path / "revisoes.db"),
        tolerancia=0.01,
        janela_dias=5,
        max_candidatos=10,
        max_elementos_nm=4,
        n_threads=1,
        eliminar_anulados=False,
    )
    base.update(overrides)
    return ConciliacaoConfig(**base)


def test_nm_desativado_nao_gera_match(tmp_path, monkeypatch):
    resultado = PipelineConciliacao(
        _config(tmp_path, monkeypatch, executar_nm=False)
    ).executar(aba_razao="Dados", aba_extrato="Dados")

    assert resultado.matches == []
    assert not any(rel.fase == 5 for rel in resultado.relatorios)
    assert len(resultado.df_razao_pendente) == 2
    assert len(resultado.df_extrato_pendente) == 2


def test_nm_habilitado_gera_match_nm(tmp_path, monkeypatch):
    resultado = PipelineConciliacao(
        _config(tmp_path, monkeypatch, executar_nm=True)
    ).executar(aba_razao="Dados", aba_extrato="Dados")

    assert len(resultado.matches) == 1
    assert resultado.matches[0].tipo_match.value == "N:M"
    assert any(rel.fase == 5 for rel in resultado.relatorios)
    assert len(resultado.df_razao_pendente) == 0
    assert len(resultado.df_extrato_pendente) == 0


def test_paralelo_mantem_matches_e_gate(tmp_path, monkeypatch):
    razao = pd.DataFrame({
        "Data": pd.to_datetime(["2024-01-10", "2024-02-10"]),
        "Valor": [100.0, 200.0],
        "Texto": ["PAGAMENTO JAN", "PAGAMENTO FEV"],
    })
    extrato = pd.DataFrame({
        "Data": pd.to_datetime(["2024-01-10", "2024-02-10"]),
        "Valor": [100.0, 200.0],
        "lançamento": ["PAGAMENTO JAN", "PAGAMENTO FEV"],
    })

    resultado = PipelineConciliacao(
        _config(tmp_path, monkeypatch, razao=razao, extrato=extrato,
                n_threads=2)
    ).executar(aba_razao="Dados", aba_extrato="Dados")

    assert len(resultado.matches) == 2
    assert all(m.confianca_operacional >= 80 for m in resultado.matches)
    assert resultado.candidatos_rejeitados == []
    assert len(resultado.df_razao_pendente) == 0
    assert len(resultado.df_extrato_pendente) == 0
