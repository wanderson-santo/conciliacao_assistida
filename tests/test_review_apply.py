from __future__ import annotations

import pandas as pd
import pytest

from conciliacao.config import ConciliacaoConfig
from conciliacao.core.models import TipoMatch
from conciliacao.pipeline import PipelineConciliacao
from conciliacao.review import FilaRevisao


def _planilha_ambigua():
    razao = pd.DataFrame({
        "Data": pd.to_datetime(["2024-01-10", "2024-01-10"]),
        "Valor": [100.0, 100.0],
        "Texto": ["PIX RECEBIDO A", "PIX RECEBIDO B"],
    })
    extrato = pd.DataFrame({
        "Data": pd.to_datetime(["2024-01-10", "2024-01-10"]),
        "Valor": [100.0, 100.0],
        "lançamento": ["PIX RECEBIDO X", "PIX RECEBIDO Y"],
    })
    return razao, extrato


def _config_pipeline(
    tmp_path,
    monkeypatch,
    *,
    razao: pd.DataFrame,
    extrato: pd.DataFrame,
    **overrides,
) -> ConciliacaoConfig:
    caminho_razao = tmp_path / "razao.xlsx"
    caminho_extrato = tmp_path / "extrato.xlsx"
    caminho_razao.write_bytes(b"razao-simulado")
    caminho_extrato.write_bytes(b"extrato-simulado")

    def carregar_simulado(caminho, *args, **kwargs):
        df = razao.copy() if str(caminho) == str(caminho_razao) else extrato.copy()
        df["_linha_excel"] = df.index + 2
        return df

    monkeypatch.setattr(
        "conciliacao.pipeline.carregar_e_normalizar", carregar_simulado)

    base = dict(
        arquivo_razao=str(caminho_razao),
        arquivo_extrato=str(caminho_extrato),
        arquivo_saida=str(tmp_path / "saida.xlsx"),
        revisao_db=str(tmp_path / "revisoes.db"),
        tolerancia=0.01,
        janela_dias=5,
        max_candidatos=10,
        max_elementos_nm=4,
        n_threads=1,
        eliminar_anulados=False,
        sugerir_residual=True,
        ia_modo="off",
        aplicar_decisoes_revisao=True,
    )
    base.update(overrides)
    return ConciliacaoConfig(**base)


def test_aplicar_decisao_aprovada_cria_match_fase_0(tmp_path, monkeypatch):
    razao, extrato = _planilha_ambigua()
    cfg = _config_pipeline(tmp_path, monkeypatch, razao=razao, extrato=extrato)

    # 1ª execução: ambiguidade impede auto-aceite
    res1 = PipelineConciliacao(cfg).executar(aba_razao="Dados", aba_extrato="Dados")
    assert len(res1.matches) == 0
    assert len(res1.sugestoes) > 0

    # Analista aprova uma das sugestões
    with FilaRevisao(cfg.revisao_db) as fila:
        pend = fila.pendentes()
        alvo = pend[0]
        fila.decidir(alvo.chave, "aprovado", analista="Carlos", comentario="Validado no extrato bancário")

    # 2ª execução com aplicar_decisoes_revisao=True
    res2 = PipelineConciliacao(cfg).executar(aba_razao="Dados", aba_extrato="Dados")

    # O match de revisão deve estar na Fase 0
    fase_0_matches = [m for m in res2.matches if m.fase == 0]
    assert len(fase_0_matches) == 1
    m = fase_0_matches[0]
    assert m.fase == 0
    assert m.tipo_match == TipoMatch.UM_PARA_UM
    assert m.valor_origem == 100.0
    assert m.valor_alvo == 100.0
    assert m.diagnostico_origem == "REVISAO_HUMANA"
    assert "Carlos" in m.diagnostico
    assert "Validado no extrato" in m.justificativa
    assert m.nivel_risco == "baixo"
    assert m.recomendacao == "aceitar"

    # O par restante, agora desambiguado, foi conciliado na Fase 2
    fase_2_matches = [m for m in res2.matches if m.fase == 2]
    assert len(fase_2_matches) == 1
    assert len(res2.df_razao_pendente) == 0
    assert len(res2.df_extrato_pendente) == 0

    # Relatório por fase deve conter a Fase 0
    fase_0_rels = [r for r in res2.relatorios if r.fase == 0]
    assert len(fase_0_rels) == 1
    assert fase_0_rels[0].descricao == "Revisão Humana (Aprovados)"
    assert fase_0_rels[0].conciliados_origem == 1


def test_desativar_aplicar_decisoes_revisao_nao_injeta_match(tmp_path, monkeypatch):
    razao, extrato = _planilha_ambigua()
    cfg = _config_pipeline(
        tmp_path, monkeypatch, razao=razao, extrato=extrato, aplicar_decisoes_revisao=False)

    res1 = PipelineConciliacao(cfg).executar(aba_razao="Dados", aba_extrato="Dados")
    with FilaRevisao(cfg.revisao_db) as fila:
        alvo = fila.pendentes()[0]
        fila.decidir(alvo.chave, "aprovado", analista="Carlos")

    # 2ª execução com aplicar_decisoes_revisao=False
    res2 = PipelineConciliacao(cfg).executar(aba_razao="Dados", aba_extrato="Dados")
    assert len(res2.matches) == 0
    assert not any(r.fase == 0 for r in res2.relatorios)


def test_decisao_rejeitada_ou_pendente_nao_cria_match(tmp_path, monkeypatch):
    razao, extrato = _planilha_ambigua()
    cfg = _config_pipeline(tmp_path, monkeypatch, razao=razao, extrato=extrato)

    res1 = PipelineConciliacao(cfg).executar(aba_razao="Dados", aba_extrato="Dados")
    with FilaRevisao(cfg.revisao_db) as fila:
        alvo = fila.pendentes()[0]
        fila.decidir(alvo.chave, "rejeitado", analista="Carlos", comentario="Não procede")

    res2 = PipelineConciliacao(cfg).executar(aba_razao="Dados", aba_extrato="Dados")
    assert len(res2.matches) == 0
    assert not any(r.fase == 0 for r in res2.relatorios)


def test_decisao_ajustada_com_linhas_costumizadas(tmp_path, monkeypatch):
    razao, extrato = _planilha_ambigua()
    cfg = _config_pipeline(tmp_path, monkeypatch, razao=razao, extrato=extrato)

    PipelineConciliacao(cfg).executar(aba_razao="Dados", aba_extrato="Dados")
    with FilaRevisao(cfg.revisao_db) as fila:
        alvo = fila.pendentes()[0]
        # Ajusta para casar a linha 2 do razão com linha 3 do extrato
        fila.decidir(
            alvo.chave,
            "ajustado",
            analista="Ana",
            comentario="Ajustado manualmente",
            ajuste={"linhas_razao": [2], "linhas_extrato": [3]},
        )

    res2 = PipelineConciliacao(cfg).executar(aba_razao="Dados", aba_extrato="Dados")
    fase_0_matches = [m for m in res2.matches if m.fase == 0]
    assert len(fase_0_matches) == 1
    m = fase_0_matches[0]
    assert m.valor_origem == 100.0
    assert m.valor_alvo == 100.0
    assert m.diferenca == 0.0
    assert "Ana" in m.diagnostico
    assert "Ajustado manualmente" in m.justificativa


def test_conflito_entre_decisoes_aprovadas_gera_aviso(tmp_path, monkeypatch):
    razao, extrato = _planilha_ambigua()
    cfg = _config_pipeline(tmp_path, monkeypatch, razao=razao, extrato=extrato)

    PipelineConciliacao(cfg).executar(aba_razao="Dados", aba_extrato="Dados")
    with FilaRevisao(cfg.revisao_db) as fila:
        pend = fila.pendentes()
        if len(pend) >= 2:
            fila.decidir(pend[0].chave, "aprovado", analista="Carlos")
            # Força conflito garantido ajustando a segunda decisão para usar a mesma linha da primeira
            fila.decidir(
                pend[1].chave,
                "ajustado",
                analista="Marcos",
                ajuste={"linhas_razao": [2], "linhas_extrato": [2]},
            )

    res2 = PipelineConciliacao(cfg).executar(aba_razao="Dados", aba_extrato="Dados")
    fase_0_matches = [m for m in res2.matches if m.fase == 0]
    assert len(fase_0_matches) == 1
    assert any("[Revisão] Conflito de decisão" in a for a in res2.avisos)
