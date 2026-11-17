from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from conciliacao.config import ConciliacaoConfig
from conciliacao.core.confidence import avaliar_match_11, avaliar_match_1n
from conciliacao.core.utils.global_optimizer import resolver_conflitos_globais
from conciliacao.matchers.composite import CompositeMatcher


def _config(**overrides) -> ConciliacaoConfig:
    base = dict(
        tolerancia=0.01,
        janela_dias=5,
        max_candidatos=10,
        max_elementos_nm=4,
        executar_nm=False,
        n_threads=1,
        auto_aceite_11=True,
        auto_aceite_1n=True,
        score_min_11=80.0,
        margem_min_11=10.0,
        score_min_1n=85.0,
        margem_min_1n=12.0,
        max_itens_1n_auto=3,
        max_dispersao_dias_1n=15,
        exigir_diferenca_zero_1n=True,
        calcular_margem_1n=True,
    )
    base.update(overrides)
    return ConciliacaoConfig(**base)


def _df_razao(valores, data="2024-01-10") -> pd.DataFrame:
    return pd.DataFrame({
        "Data": pd.to_datetime([data] * len(valores)),
        "Valor": valores,
        "Texto": ["PAGAMENTO FORNECEDOR"] * len(valores),
    })


def _df_extrato(valores, data="2024-01-10") -> pd.DataFrame:
    return pd.DataFrame({
        "Data": pd.to_datetime([data] * len(valores)),
        "Valor": valores,
        "lançamento": ["PAGAMENTO FORNECEDOR"] * len(valores),
    })


def test_config_rejeita_limites_invalidos():
    with pytest.raises(ValueError):
        _config(score_min_11=120)
    with pytest.raises(ValueError):
        _config(max_itens_1n_auto=1)
    with pytest.raises(ValueError):
        _config(margem_min_1n=-1)


def test_gate_11_aceita_match_unico_com_evidencia_forte():
    avaliacao = avaliar_match_11(
        _config(),
        diferenca=0.0,
        dias_diferenca=0.0,
        score_operacional=100.0,
        margem=100.0,
        n_alternativas=0,
    )
    assert avaliacao.aceito
    assert avaliacao.nivel == "alto"


def test_gate_11_rejeita_ambiguidade_sem_margem():
    avaliacao = avaliar_match_11(
        _config(),
        diferenca=0.0,
        dias_diferenca=0.0,
        score_operacional=100.0,
        margem=0.0,
        n_alternativas=1,
    )
    assert not avaliacao.aceito
    assert any("margem" in motivo for motivo in avaliacao.motivos)


def test_gate_1n_rejeita_cardinalidade_acima_do_limite():
    avaliacao = avaliar_match_1n(
        _config(max_itens_1n_auto=2),
        diferenca=0.0,
        n_itens=3,
        dispersao_dias=1.0,
        score_operacional=100.0,
        margem=100.0,
        n_alternativas=0,
    )
    assert not avaliacao.aceito
    assert any("cardinalidade" in motivo for motivo in avaliacao.motivos)


def test_1n_sem_alternativa_e_aceito():
    matcher = CompositeMatcher(config=_config())
    matches, origem, alvo = matcher.executar(
        _df_razao([100.0]), _df_extrato([60.0, 40.0]), fase=3)

    assert len(matches) == 1
    assert matches[0].tipo_match.value == "1:N"
    assert origem.tolist() == [True]
    assert alvo.tolist() == [True, True]
    assert matches[0].nivel_confianca in ("alto", "medio")
    assert not matcher.candidatos_rejeitados


def test_1n_com_duas_solucoes_equivalentes_e_rejeitado():
    matcher = CompositeMatcher(config=_config())
    matches, origem, alvo = matcher.executar(
        _df_razao([100.0]), _df_extrato([60.0, 40.0, 50.0, 50.0]), fase=3)

    assert matches == []
    assert not origem.any()
    assert not alvo.any()
    assert len(matcher.candidatos_rejeitados) == 1
    assert any("margem" in motivo
               for motivo in matcher.candidatos_rejeitados[0]["motivos"])


def test_global_11_rejeita_dois_candidatos_identicos():
    matches, origem, alvo, rejeitados = resolver_conflitos_globais(
        _df_razao([100.0]),
        _df_extrato([100.0, 100.0]),
        _config(),
        janela_dias=5,
        tolerancia=0.01,
        fase=2,
    )

    assert matches == []
    assert not origem.any()
    assert not alvo.any()
    assert len(rejeitados) == 1
    assert rejeitados[0]["margem"] == 0.0


def test_global_11_aceita_candidato_unico():
    matches, origem, alvo, rejeitados = resolver_conflitos_globais(
        _df_razao([100.0]),
        _df_extrato([100.0]),
        _config(),
        janela_dias=5,
        tolerancia=0.01,
        fase=2,
    )

    assert len(matches) == 1
    assert origem.tolist() == [True]
    assert alvo.tolist() == [True]
    assert rejeitados == []
    assert matches[0].nivel_confianca == "alto"
