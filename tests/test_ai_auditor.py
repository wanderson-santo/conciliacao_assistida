from __future__ import annotations

import pandas as pd
import pytest

from conciliacao.ai.adapters.mock import MockProvider
from conciliacao.ai.agents.auditor import (
    AuditorAgent,
    diagnosticar_deterministico,
)
from conciliacao.ai.cost import estimar_custo
from conciliacao.config import ConciliacaoConfig
from conciliacao.core.models import ResultadoMatch, TipoMatch
from conciliacao.exporter import _matches_para_df, _estatisticas_ia_para_df
from conciliacao.pipeline import PipelineConciliacao


# ── Helpers ────────────────────────────────────────────────────────────────

def _config(tmp_path, **overrides) -> ConciliacaoConfig:
    base = dict(
        ia_modo="shadow",
        ia_provedor="mock",
        ia_cache_path=str(tmp_path / "cache_ia"),
        ia_auditar_matches="apenas_risco",
        ia_auditoria_batch_size=10,
        ia_auditoria_max_matches=200,
        ia_confianca_min_diagnostico=0.6,
        ia_redigir_dados=True,
        tolerancia=0.01,
        janela_dias=25,
        score_min_11=80.0,
        margem_min_11=10.0,
        max_dispersao_dias_1n=15,
        n_threads=1,
        eliminar_anulados=False,
    )
    base.update(overrides)
    return ConciliacaoConfig(**base)


def _match(**overrides) -> ResultadoMatch:
    base = dict(
        indices_origem=[0],
        indices_alvo=[0],
        valor_origem=100.0,
        valor_alvo=100.0,
        diferenca=0.0,
        tipo_match=TipoMatch.UM_PARA_UM,
        fase=2,
        score=98.0,
        confianca_operacional=98.0,
        margem_confianca=50.0,
        nivel_confianca="alto",
    )
    base.update(overrides)
    return ResultadoMatch(**base)


def _dfs():
    razao = pd.DataFrame({
        "Data": pd.to_datetime(["2024-01-10"]),
        "Valor": [100.0],
        "Texto": ["PAGAMENTO FORNECEDOR A"],
        "Classificacao": ["FORNECEDORES"],
    })
    extrato = pd.DataFrame({
        "Data": pd.to_datetime(["2024-01-11"]),
        "Valor": [100.0],
        "lançamento": ["PAGAMENTO FORNECEDOR A"],
        "Classificacao": ["FORNECEDORES"],
    })
    return razao, extrato


def _fatos(**overrides) -> dict:
    base = {
        "fase": 2,
        "tipo_match": "1:1",
        "qtd_origem": 1,
        "qtd_alvo": 1,
        "valor_origem": 100.0,
        "valor_alvo": 100.0,
        "diferenca": 0.0,
        "dentro_tolerancia": True,
        "diferenca_exata": True,
        "dias_distancia_max": 1.0,
        "dispersao_dias": 0.0,
        "score": 98.0,
        "confianca_operacional": 98.0,
        "margem_confianca": 50.0,
        "nivel_confianca": "alto",
        "classificacao_origem": "FORNECEDORES",
        "classificacao_alvo": "FORNECEDORES",
        "classificacoes_divergentes": False,
        "textos_disponiveis": True,
        "texto_origem": "PAGAMENTO A",
        "texto_alvo": "PAGAMENTO A",
    }
    base.update(overrides)
    return base


def _resposta(**overrides) -> dict:
    item = {
        "id": 1,
        "diagnostico": "Match confiável segundo a IA.",
        "nivel_risco": "baixo",
        "fatores": ["valores idênticos", "datas próximas"],
        "recomendacao": "aceitar",
        "justificativa": "Valores e datas compatíveis.",
        "confianca": 0.9,
    }
    item.update(overrides)
    return {"itens": [item]}


# ── Diagnóstico determinístico ────────────────────────────────────────────

def test_diagnostico_baixo_para_match_limpo(tmp_path):
    parecer = diagnosticar_deterministico(_fatos(), _config(tmp_path))
    assert parecer["nivel_risco"] == "baixo"
    assert parecer["recomendacao"] == "aceitar"
    assert parecer["fatores"] == []


def test_diagnostico_alto_para_nm(tmp_path):
    parecer = diagnosticar_deterministico(
        _fatos(tipo_match="N:M"), _config(tmp_path))
    assert parecer["nivel_risco"] == "alto"
    assert parecer["recomendacao"] == "rejeitar"
    assert any("N:M" in fator for fator in parecer["fatores"])


def test_diagnostico_alto_para_diferenca_acima_da_tolerancia(tmp_path):
    parecer = diagnosticar_deterministico(
        _fatos(diferenca=0.05, dentro_tolerancia=False),
        _config(tmp_path),
    )
    assert parecer["nivel_risco"] == "alto"
    assert parecer["recomendacao"] == "rejeitar"


def test_diagnostico_medio_para_cardinalidade(tmp_path):
    parecer = diagnosticar_deterministico(
        _fatos(qtd_alvo=3), _config(tmp_path))
    assert parecer["nivel_risco"] == "medio"
    assert parecer["recomendacao"] == "revisar"


def test_diagnostico_medio_para_classificacoes_divergentes(tmp_path):
    parecer = diagnosticar_deterministico(
        _fatos(
            classificacao_origem="FORNECEDORES",
            classificacao_alvo="TARIFAS/CUSTAS",
            classificacoes_divergentes=True,
        ),
        _config(tmp_path),
    )
    assert parecer["nivel_risco"] == "medio"
    assert any("divergentes" in fator for fator in parecer["fatores"])


def test_diagnostico_alto_para_margem_negativa(tmp_path):
    parecer = diagnosticar_deterministico(
        _fatos(margem_confianca=-5.0), _config(tmp_path))
    assert parecer["nivel_risco"] == "alto"


def test_config_rejeita_escopo_de_auditoria_invalido(tmp_path):
    with pytest.raises(ValueError):
        _config(tmp_path, ia_auditar_matches="alguns")
    with pytest.raises(ValueError):
        _config(tmp_path, ia_auditoria_batch_size=0)
    with pytest.raises(ValueError):
        _config(tmp_path, ia_auditoria_max_matches=-1)
    with pytest.raises(ValueError):
        _config(tmp_path, ia_confianca_min_diagnostico=1.5)


# ── Auditor sem IA (fallback determinístico) ──────────────────────────────

def test_auditor_sem_provider_preenche_diagnostico(tmp_path):
    razao, extrato = _dfs()
    match = _match()
    agente = AuditorAgent(None, _config(tmp_path, ia_modo="off"))

    agente.auditar([match], razao, extrato)

    assert match.diagnostico
    assert match.nivel_risco == "baixo"
    assert match.recomendacao == "aceitar"
    assert match.diagnostico_origem == "REGRA"
    assert match.diagnostico_ia == ""
    assert agente.estatisticas["status"] == "regras"


# ── Auditor com IA ────────────────────────────────────────────────────────

def test_shadow_guarda_parecer_ia_sem_alterar_principal(tmp_path):
    razao, extrato = _dfs()
    match = _match(nivel_confianca="medio")
    provider = MockProvider(respostas=[_resposta(nivel_risco="alto",
                                                recomendacao="rejeitar")])
    agente = AuditorAgent(provider, _config(tmp_path, ia_modo="shadow"))

    agente.auditar([match], razao, extrato)

    assert match.nivel_risco == "medio"          # determinístico
    assert match.diagnostico_origem == "REGRA"
    assert match.diagnostico_ia == "Match confiável segundo a IA."
    assert match.nivel_risco_ia == "alto"
    assert match.recomendacao_ia == "rejeitar"
    assert match.confianca_diagnostico_ia == pytest.approx(0.9)
    assert agente.estatisticas["chamadas"] == 1


def test_on_substitui_quando_confianca_suficiente(tmp_path):
    razao, extrato = _dfs()
    match = _match(nivel_confianca="medio")
    provider = MockProvider(respostas=[_resposta(nivel_risco="alto",
                                                recomendacao="rejeitar")])
    agente = AuditorAgent(provider, _config(tmp_path, ia_modo="on"))

    agente.auditar([match], razao, extrato)

    assert match.nivel_risco == "alto"
    assert match.recomendacao == "rejeitar"
    assert match.diagnostico_origem == "IA"


def test_on_nao_substitui_com_confianca_baixa(tmp_path):
    razao, extrato = _dfs()
    match = _match(nivel_confianca="medio")
    provider = MockProvider(respostas=[_resposta(confianca=0.3)])
    agente = AuditorAgent(provider, _config(
        tmp_path, ia_modo="on", ia_confianca_min_diagnostico=0.6))

    agente.auditar([match], razao, extrato)

    assert match.nivel_risco == "medio"
    assert match.diagnostico_origem == "REGRA"
    assert match.confianca_diagnostico_ia == pytest.approx(0.3)


def test_cache_evita_segunda_chamada(tmp_path):
    razao, extrato = _dfs()
    config = _config(tmp_path)
    provider1 = MockProvider(respostas=[_resposta()])
    AuditorAgent(provider1, config).auditar(
        [_match(nivel_confianca="medio")], razao, extrato)
    assert provider1.chamadas == 1

    provider2 = MockProvider()
    agente2 = AuditorAgent(provider2, _config(tmp_path))
    match = _match(nivel_confianca="medio")
    agente2.auditar([match], razao, extrato)

    assert provider2.chamadas == 0
    assert agente2.estatisticas["cache_hits"] == 1
    assert match.diagnostico_ia == "Match confiável segundo a IA."


def test_resposta_invalida_mantem_diagnostico_deterministico(tmp_path):
    razao, extrato = _dfs()
    match = _match(nivel_confianca="medio")
    provider = MockProvider(respostas=[{"sem": "itens"}])
    agente = AuditorAgent(provider, _config(tmp_path))

    agente.auditar([match], razao, extrato)

    assert match.diagnostico_origem == "REGRA"
    assert match.diagnostico_ia == ""
    assert agente.estatisticas["erros"] == 1
    assert agente.avisos


def test_falha_do_provedor_mantem_diagnostico(tmp_path):
    razao, extrato = _dfs()
    match = _match(nivel_confianca="medio")
    agente = AuditorAgent(MockProvider(falhar=True), _config(tmp_path))

    agente.auditar([match], razao, extrato)

    assert match.diagnostico_origem == "REGRA"
    assert agente.estatisticas["erros"] == 1


def test_apenas_risco_ignora_matches_limpos(tmp_path):
    razao, extrato = _dfs()
    provider = MockProvider()
    agente = AuditorAgent(provider, _config(tmp_path))

    agente.auditar([_match()], razao, extrato)

    assert provider.chamadas == 0
    assert agente.estatisticas["selecionados"] == 0


def test_auditar_todos_envia_matches_limpos(tmp_path):
    razao, extrato = _dfs()
    provider = MockProvider(respostas=[_resposta()])
    agente = AuditorAgent(provider, _config(
        tmp_path, ia_auditar_matches="todos"))

    agente.auditar([_match()], razao, extrato)

    assert provider.chamadas == 1
    assert agente.estatisticas["selecionados"] == 1


def test_modo_nenhum_nao_chama_ia(tmp_path):
    razao, extrato = _dfs()
    provider = MockProvider()
    agente = AuditorAgent(provider, _config(
        tmp_path, ia_auditar_matches="nenhum", ia_modo="on"))

    agente.auditar([_match(nivel_confianca="medio")], razao, extrato)

    assert provider.chamadas == 0


def test_limite_de_matches_auditados(tmp_path):
    razao, extrato = _dfs()
    provider = MockProvider(respostas=[_resposta()])
    agente = AuditorAgent(provider, _config(
        tmp_path, ia_auditar_matches="todos", ia_auditoria_max_matches=1))

    agente.auditar(
        [_match(nivel_confianca="medio"), _match(nivel_confianca="medio")],
        razao, extrato)

    assert agente.estatisticas["selecionados"] == 1


def test_prompt_do_auditor_redige_texto_sensivel(tmp_path):
    prompts: list[str] = []

    def responder(prompt, schema, sistema):
        prompts.append(prompt)
        return _resposta()

    razao, extrato = _dfs()
    razao.at[0, "Texto"] = "PAGAMENTO CPF 123.456.789-09"
    agente = AuditorAgent(
        MockProvider(responder=responder),
        _config(tmp_path, ia_auditar_matches="todos"),
    )

    agente.auditar([_match()], razao, extrato)

    assert prompts
    assert "123.456.789-09" not in prompts[0]
    assert "[CPF]" in prompts[0]


def test_auditor_nao_recalcula_fatos_no_prompt(tmp_path):
    prompts: list[str] = []

    def responder(prompt, schema, sistema):
        prompts.append(prompt)
        return _resposta()

    razao, extrato = _dfs()
    agente = AuditorAgent(
        MockProvider(responder=responder),
        _config(tmp_path, ia_auditar_matches="todos"),
    )
    agente.auditar([_match()], razao, extrato)

    assert "Não refaça contas" in prompts[0]
    assert "Fatos" in prompts[0]


# ── Custo ─────────────────────────────────────────────────────────────────

def test_custo_mock_e_zero():
    assert estimar_custo("mock", "mock-1", 10_000, 10_000) == 0.0


def test_custo_gemini_por_milhao_de_tokens():
    assert estimar_custo(
        "gemini", "gemini-2.5-flash", 1_000_000, 0) == pytest.approx(0.30)


def test_custo_modelo_desconhecido_retorna_none():
    assert estimar_custo("provedor-x", "modelo-y", 10, 10) is None


def test_custo_sufixo_de_versao_casa_por_prefixo():
    assert estimar_custo(
        "claude", "claude-sonnet-4-5-20250929", 1_000_000, 0
    ) == pytest.approx(3.00)


# ── Exportação ────────────────────────────────────────────────────────────

def test_estatisticas_ia_para_df_une_dois_agentes():
    df = _estatisticas_ia_para_df([
        {"agente": "classificador", "modo": "shadow", "chamadas": 2},
        {"agente": "auditor", "modo": "shadow", "chamadas": 1},
    ])
    assert set(df["Agente"]) == {"classificador", "auditor"}
    assert len(df) == 6


def test_matches_para_df_inclui_diagnostico():
    razao, extrato = _dfs()
    match = _match()
    match.diagnostico = "Parecer determinístico."
    match.nivel_risco = "baixo"
    match.recomendacao = "aceitar"
    match.justificativa = "Sem fatores de risco."
    match.fatores_risco = ["nenhum"]
    match.diagnostico_origem = "REGRA"

    conciliados, auditoria = _matches_para_df([match], razao, extrato)

    for df in (conciliados, auditoria):
        assert "Diagnostico" in df.columns
        assert "Nivel_Risco" in df.columns
        assert "Recomendacao" in df.columns
        assert df.iloc[0]["Nivel_Risco"] == "baixo"
        assert df.iloc[0]["Recomendacao"] == "aceitar"
    assert conciliados.iloc[0]["Fatores_Risco"] == "nenhum"


# ── Integração com o pipeline ─────────────────────────────────────────────

def _config_pipeline(tmp_path, monkeypatch, *, razao, extrato, **overrides):
    caminho_razao = tmp_path / "razao.xlsx"
    caminho_extrato = tmp_path / "extrato.xlsx"
    caminho_razao.write_bytes(b"razao-simulada")
    caminho_extrato.write_bytes(b"extrato-simulado")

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
        ia_cache_path=str(tmp_path / "cache_ia"),
        tolerancia=0.01,
        janela_dias=5,
        max_candidatos=10,
        n_threads=1,
        eliminar_anulados=False,
    )
    base.update(overrides)
    return ConciliacaoConfig(**base)


def _planilhas():
    razao = pd.DataFrame({
        "Data": pd.to_datetime(["2024-01-10"]),
        "Valor": [100.0],
        "Texto": ["PIX RECEBIDO"],
    })
    extrato = pd.DataFrame({
        "Data": pd.to_datetime(["2024-01-10"]),
        "Valor": [100.0],
        "lançamento": ["PIX RECEBIDO"],
    })
    return razao, extrato


def test_pipeline_preenche_diagnostico_mesmo_sem_ia(tmp_path, monkeypatch):
    razao, extrato = _planilhas()
    resultado = PipelineConciliacao(_config_pipeline(
        tmp_path, monkeypatch, razao=razao, extrato=extrato, ia_modo="off",
    )).executar(aba_razao="Dados", aba_extrato="Dados")

    assert len(resultado.matches) == 1
    match = resultado.matches[0]
    assert match.diagnostico
    assert match.nivel_risco in ("baixo", "medio", "alto")
    assert match.recomendacao in ("aceitar", "revisar", "rejeitar")
    assert match.diagnostico_origem == "REGRA"
    assert resultado.estatisticas_auditoria["status"] == "regras"


def test_pipeline_auditor_ia_em_on_substitui_parecer(tmp_path, monkeypatch):
    razao, extrato = _planilhas()
    provider = MockProvider(respostas=[_resposta(
        diagnostico="Parecer da IA.", nivel_risco="alto",
        recomendacao="rejeitar", confianca=0.95,
    )])
    monkeypatch.setattr(
        "conciliacao.ai.factory.criar_provider", lambda cfg: provider)

    resultado = PipelineConciliacao(_config_pipeline(
        tmp_path, monkeypatch, razao=razao, extrato=extrato,
        ia_modo="on", ia_auditar_matches="todos",
        ia_confianca_min_diagnostico=0.6,
    )).executar(aba_razao="Dados", aba_extrato="Dados")

    match = resultado.matches[0]
    assert match.diagnostico == "Parecer da IA."
    assert match.nivel_risco == "alto"
    assert match.recomendacao == "rejeitar"
    assert match.diagnostico_origem == "IA"
    assert resultado.estatisticas_auditoria["status"] == "ok"
    assert resultado.estatisticas_auditoria["chamadas"] == 1


def test_pipeline_paralelo_tambem_recebe_diagnostico(tmp_path, monkeypatch):
    razao = pd.DataFrame({
        "Data": pd.to_datetime(["2024-01-10", "2024-02-10"]),
        "Valor": [100.0, 200.0],
        "Texto": ["PIX RECEBIDO", "PIX RECEBIDO"],
    })
    extrato = pd.DataFrame({
        "Data": pd.to_datetime(["2024-01-10", "2024-02-10"]),
        "Valor": [100.0, 200.0],
        "lançamento": ["PIX RECEBIDO", "PIX RECEBIDO"],
    })

    resultado = PipelineConciliacao(_config_pipeline(
        tmp_path, monkeypatch, razao=razao, extrato=extrato,
        ia_modo="off", n_threads=2,
    )).executar(aba_razao="Dados", aba_extrato="Dados")

    assert len(resultado.matches) == 2
    assert all(m.diagnostico for m in resultado.matches)
    assert all(m.nivel_risco for m in resultado.matches)
    assert resultado.estatisticas_auditoria["status"] == "regras"


def test_pipeline_auditor_falha_nao_quebra(tmp_path, monkeypatch):
    razao, extrato = _planilhas()
    provider = MockProvider(falhar=True)
    monkeypatch.setattr(
        "conciliacao.ai.factory.criar_provider", lambda cfg: provider)

    resultado = PipelineConciliacao(_config_pipeline(
        tmp_path, monkeypatch, razao=razao, extrato=extrato,
        ia_modo="shadow", ia_auditar_matches="todos",
    )).executar(aba_razao="Dados", aba_extrato="Dados")

    assert len(resultado.matches) == 1
    match = resultado.matches[0]
    assert match.diagnostico_origem == "REGRA"
    assert match.diagnostico
    assert any("[IA] Auditor" in aviso for aviso in resultado.avisos)
