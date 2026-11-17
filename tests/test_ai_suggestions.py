from __future__ import annotations

import pandas as pd
import pytest

from conciliacao.ai.adapters.mock import MockProvider
from conciliacao.ai.agents.decision import DecisionAgent
from conciliacao.config import ConciliacaoConfig
from conciliacao.core.models import TipoMatch
from conciliacao.exporter import _sugestoes_para_df
from conciliacao.pipeline import PipelineConciliacao
from conciliacao.suggestions.generator import GeradorSugestoes, Sugestao


# ── Helpers ────────────────────────────────────────────────────────────────

def _config(tmp_path, **overrides) -> ConciliacaoConfig:
    base = dict(
        ia_modo="shadow",
        ia_provedor="mock",
        ia_cache_path=str(tmp_path / "cache_ia"),
        ia_sugestoes_escopo="todas",
        ia_sugestoes_max=100,
        ia_sugestoes_batch_size=10,
        ia_confianca_min_decisao=0.6,
        ia_redigir_dados=True,
        tolerancia=0.01,
        janela_dias=5,
        max_candidatos=10,
        max_sugestoes_por_item=3,
        max_sugestoes_por_execucao=50,
        max_grupos_nm=20,
        sugerir_residual=True,
        sugerir_nm=True,
        n_threads=1,
        eliminar_anulados=False,
    )
    base.update(overrides)
    return ConciliacaoConfig(**base)


def _df(valores, datas=None, textos=None, classificacoes=None) -> pd.DataFrame:
    n = len(valores)
    return pd.DataFrame({
        "Data": pd.to_datetime(datas or ["2024-01-10"] * n),
        "Valor": valores,
        "Texto": textos or ["PAGAMENTO X"] * n,
        "Classificacao": classificacoes or ["FORNECEDORES"] * n,
        "_linha_excel": list(range(2, n + 2)),
    })


def _sugestao(**overrides) -> Sugestao:
    base = dict(
        tipo=TipoMatch.UM_PARA_UM,
        indices_origem=[0],
        indices_alvo=[0],
        valor_origem=100.0,
        valor_alvo=100.0,
        diferenca=0.0,
        score=95.0,
        confianca_operacional=95.0,
        margem=0.0,
        nivel="baixo",
        origem="GATE",
        fase=2,
        motivos=["margem 0.0 abaixo do mínimo"],
    )
    base.update(overrides)
    return Sugestao(**base)


def _resposta(*itens) -> dict:
    return {"itens": list(itens)}


def _item(id_, prioridade, recomendacao="revisar", nivel="medio",
          justificativa="Conferir o grupo.", confianca=0.9) -> dict:
    return {
        "id": id_,
        "prioridade": prioridade,
        "recomendacao": recomendacao,
        "nivel_risco": nivel,
        "justificativa": justificativa,
        "confianca": confianca,
    }


# ── Gerador determinístico ────────────────────────────────────────────────

def test_gerador_11_sugere_par_ambiguo_com_margem_zero(tmp_path):
    razao = _df([100.0])
    extrato = _df([100.0, 100.0])
    gerador = GeradorSugestoes(_config(tmp_path))

    sugestoes = gerador.gerar(razao, extrato, razao, extrato, [])

    onze = [s for s in sugestoes if s.tipo == TipoMatch.UM_PARA_UM]
    assert len(onze) == 2
    assert all(s.origem == "RESIDUAL_11" for s in onze)
    assert all(s.margem == pytest.approx(0.0) for s in onze)
    assert all("margem" in " ".join(s.motivos) for s in onze)
    assert [s.ranking for s in sugestoes] == list(
        range(1, len(sugestoes) + 1))


def test_gerador_1n_encontra_grupo_alternativo(tmp_path):
    razao = _df([100.0])
    extrato = _df([100.0, 60.0, 40.0])
    gerador = GeradorSugestoes(_config(tmp_path))

    sugestoes = gerador.gerar(razao, extrato, razao, extrato, [])

    grupos = [s for s in sugestoes if s.tipo == TipoMatch.UM_PARA_N]
    assert grupos
    grupo = grupos[0]
    assert grupo.indices_origem == [0]
    assert sorted(grupo.indices_alvo) == [1, 2]
    assert grupo.valor_alvo == pytest.approx(100.0)
    assert grupo.diferenca == pytest.approx(0.0)


def test_gerador_n1_expressa_razao_para_extrato(tmp_path):
    razao = _df([60.0, 40.0])
    extrato = _df([100.0])
    gerador = GeradorSugestoes(_config(tmp_path))

    sugestoes = gerador.gerar(razao, extrato, razao, extrato, [])

    n1 = [s for s in sugestoes if s.tipo == TipoMatch.N_PARA_UM]
    assert n1
    assert sorted(n1[0].indices_origem) == [0, 1]
    assert n1[0].indices_alvo == [0]
    assert n1[0].valor_origem == pytest.approx(100.0)


def test_gerador_nm_limitado_e_marcado_para_revisao(tmp_path):
    razao = _df([60.0, 40.0])
    extrato = _df([50.0, 50.0])
    gerador = GeradorSugestoes(_config(tmp_path, max_grupos_nm=1))

    sugestoes = gerador.gerar(razao, extrato, razao, extrato, [])

    nm = [s for s in sugestoes if s.tipo == TipoMatch.N_PARA_M]
    assert len(nm) == 1
    assert nm[0].indices_origem == [0, 1]
    assert nm[0].indices_alvo == [0, 1]
    assert nm[0].nivel == "baixo"
    assert any("N:M" in motivo for motivo in nm[0].motivos)


def test_gerador_nao_gera_nm_quando_desligado(tmp_path):
    razao = _df([60.0, 40.0])
    extrato = _df([50.0, 50.0])
    gerador = GeradorSugestoes(_config(tmp_path, sugerir_nm=False))

    sugestoes = gerador.gerar(razao, extrato, razao, extrato, [])

    assert all(s.tipo != TipoMatch.N_PARA_M for s in sugestoes)


def test_gerador_aproveita_rejeitado_do_gate(tmp_path):
    razao = _df([100.0])
    extrato = _df([100.0])
    rejeitado = {
        "fase": 2,
        "tipo_match": "1:1",
        "indices_origem": [0],
        "indices_alvo": [0],
        "valor_origem": 100.0,
        "valor_alvo": 100.0,
        "diferenca": 0.0,
        "score": 100.0,
        "confianca_operacional": 100.0,
        "margem": 0.0,
        "nivel": "baixo",
        "motivos": ["margem insuficiente"],
    }
    gerador = GeradorSugestoes(_config(tmp_path, sugerir_residual=False))

    sugestoes = gerador.gerar(razao, extrato, razao, extrato, [rejeitado])

    assert len(sugestoes) == 1
    assert sugestoes[0].origem == "GATE"
    assert sugestoes[0].fase == 2
    assert sugestoes[0].motivos == ["margem insuficiente"]


def test_gerador_descarta_rejeitado_de_item_ja_conciliado(tmp_path):
    razao = _df([100.0])
    extrato = _df([100.0])
    # Índice 99 não está mais pendente (foi conciliado em fase posterior).
    rejeitado = {
        "tipo_match": "1:1",
        "indices_origem": [99],
        "indices_alvo": [0],
        "valor_origem": 100.0,
        "valor_alvo": 100.0,
        "diferenca": 0.0,
    }
    gerador = GeradorSugestoes(_config(tmp_path, sugerir_residual=False))

    sugestoes = gerador.gerar(razao, extrato, razao, extrato, [rejeitado])

    assert sugestoes == []
    assert gerador.estatisticas["candidatos_gate_descartados"] == 1


def test_gerador_respeita_limite_por_item(tmp_path):
    razao = _df([100.0])
    extrato = _df([100.0, 100.0, 100.0, 100.0])
    gerador = GeradorSugestoes(_config(
        tmp_path, max_sugestoes_por_item=2, sugerir_nm=False))

    sugestoes = gerador.gerar(razao, extrato, razao, extrato, [])

    por_item = [s for s in sugestoes if s.indices_origem == [0]]
    assert len(por_item) <= 2


def test_gerador_respeita_limite_por_execucao(tmp_path):
    razao = _df([100.0, 200.0, 300.0])
    extrato = _df([100.0, 200.0, 300.0])
    gerador = GeradorSugestoes(_config(
        tmp_path, max_sugestoes_por_execucao=2, sugerir_nm=False))

    sugestoes = gerador.gerar(razao, extrato, razao, extrato, [])

    assert len(sugestoes) == 2
    assert gerador.estatisticas["descartadas_por_execucao"] >= 1


def test_gerador_nm_preserva_ancora_no_corte_de_candidatos(tmp_path):
    # Dez lançamentos na mesma data: o corte por proximidade de data poderia
    # descartar exatamente a âncora (índice 9) antes de formar o grupo. O par
    # 50 + 50 só existe entre a âncora e o índice 0.
    razao = _df([50.0] + [1000.0] * 8 + [50.0, 1000.0])
    extrato = _df([50.0, 50.0])
    gerador = GeradorSugestoes(_config(
        tmp_path, sugerir_residual=False, sugerir_nm=True, max_grupos_nm=5,
        max_candidatos=35))

    sugestoes = gerador.gerar(razao, extrato, razao, extrato, [])

    nm = [s for s in sugestoes if s.tipo == TipoMatch.N_PARA_M]
    assert nm
    assert any(sorted(s.indices_origem) == [0, 9] for s in nm)


def test_posicoes_proximas_ordena_e_preserva_ancora(tmp_path):
    import numpy as np

    gerador = GeradorSugestoes(_config(tmp_path))
    datas = np.array(
        ["2024-01-01", "2024-01-04", "2024-01-02", "2024-01-03"],
        dtype="datetime64[ns]",
    )
    ref = np.datetime64("2024-01-03", "ns")

    ordenadas = gerador._posicoes_proximas(datas, [1, 2, 3], ref, 3)
    assert ordenadas == [3, 1, 2]

    # Âncora fora das mais próximas continua na frente e nunca é cortada.
    com_ancora = gerador._posicoes_proximas(datas, [0, 1, 2, 3], ref, 2,
                                            ancora=0)
    assert com_ancora == [0, 3]

    assert gerador._posicoes_proximas(datas, [0, 1], ref, 0) == []


def test_config_valida_parametros_de_sugestoes(tmp_path):
    with pytest.raises(ValueError):
        _config(tmp_path, max_sugestoes_por_item=0)
    with pytest.raises(ValueError):
        _config(tmp_path, max_sugestoes_por_execucao=-1)
    with pytest.raises(ValueError):
        _config(tmp_path, max_grupos_nm=-1)
    with pytest.raises(ValueError):
        _config(tmp_path, ia_sugestoes_escopo="algumas")
    with pytest.raises(ValueError):
        _config(tmp_path, ia_sugestoes_max=-1)
    with pytest.raises(ValueError):
        _config(tmp_path, ia_sugestoes_batch_size=0)
    with pytest.raises(ValueError):
        _config(tmp_path, ia_confianca_min_decisao=1.5)


# ── Agente decisor ────────────────────────────────────────────────────────

def _duas_sugestoes():
    razao = _df([100.0, 50.0])
    extrato = _df([100.0, 50.0])
    s1 = _sugestao(ranking=1, indices_origem=[0], indices_alvo=[0])
    s2 = _sugestao(
        ranking=2, indices_origem=[1], indices_alvo=[1],
        valor_origem=50.0, valor_alvo=50.0,
    )
    return [s1, s2], razao, extrato


def test_decisor_sem_provider_mantem_ranking(tmp_path):
    sugestoes, razao, extrato = _duas_sugestoes()
    agente = DecisionAgent(None, _config(tmp_path, ia_modo="off"))

    agente.decidir(sugestoes, razao, extrato)

    assert [s.ranking for s in sugestoes] == [1, 2]
    assert sugestoes[0].ranking_origem == "REGRA"
    assert agente.estatisticas["status"] == "regras"


def test_decisor_shadow_preenche_ia_sem_reordenar(tmp_path):
    sugestoes, razao, extrato = _duas_sugestoes()
    provider = MockProvider(respostas=[_resposta(
        _item(1, 2, "rejeitar", "alto", confianca=0.9),
        _item(2, 1, "aceitar", "baixo", confianca=0.9),
    )])
    agente = DecisionAgent(provider, _config(tmp_path, ia_modo="shadow"))

    agente.decidir(sugestoes, razao, extrato)

    assert [s.ranking for s in sugestoes] == [1, 2]
    assert all(s.ranking_origem == "REGRA" for s in sugestoes)
    assert sugestoes[0].recomendacao_ia == "rejeitar"
    assert sugestoes[1].recomendacao_ia == "aceitar"
    assert sugestoes[0].justificativa_ia == "Conferir o grupo."
    assert sugestoes[0].confianca_ia == pytest.approx(0.9)


def test_decisor_on_reordena_sugestoes_quando_confiavel(tmp_path):
    sugestoes, razao, extrato = _duas_sugestoes()
    provider = MockProvider(respostas=[_resposta(
        _item(1, 2, "rejeitar", "alto", confianca=0.9),
        _item(2, 1, "aceitar", "baixo", confianca=0.9),
    )])
    agente = DecisionAgent(provider, _config(tmp_path, ia_modo="on"))

    agente.decidir(sugestoes, razao, extrato)

    assert sugestoes[0].indices_origem == [1]
    assert sugestoes[1].indices_origem == [0]
    assert [s.ranking for s in sugestoes] == [1, 2]
    assert all(s.ranking_origem == "IA" for s in sugestoes)
    assert agente.estatisticas["ordenadas_ia"] == 2


def test_decisor_on_nao_reordena_com_confianca_baixa(tmp_path):
    sugestoes, razao, extrato = _duas_sugestoes()
    provider = MockProvider(respostas=[_resposta(
        _item(1, 2, confianca=0.3),
        _item(2, 1, confianca=0.3),
    )])
    agente = DecisionAgent(provider, _config(tmp_path, ia_modo="on"))

    agente.decidir(sugestoes, razao, extrato)

    assert [s.ranking for s in sugestoes] == [1, 2]
    assert all(s.ranking_origem == "REGRA" for s in sugestoes)
    assert agente.estatisticas["ordenadas_ia"] == 0


def test_decisor_cache_evita_segunda_chamada(tmp_path):
    sugestoes, razao, extrato = _duas_sugestoes()
    provider1 = MockProvider(respostas=[_resposta(
        _item(1, 1), _item(2, 2),
    )])
    DecisionAgent(provider1, _config(tmp_path)).decidir(
        sugestoes, razao, extrato)
    assert provider1.chamadas == 1

    sugestoes2, _, _ = _duas_sugestoes()
    provider2 = MockProvider()
    agente2 = DecisionAgent(provider2, _config(tmp_path))
    agente2.decidir(sugestoes2, razao, extrato)

    assert provider2.chamadas == 0
    assert agente2.estatisticas["cache_hits"] == 2
    assert sugestoes2[0].recomendacao_ia == "revisar"


def test_decisor_resposta_invalida_mantem_ranking(tmp_path):
    sugestoes, razao, extrato = _duas_sugestoes()
    provider = MockProvider(respostas=[{"sem": "itens"}])
    agente = DecisionAgent(provider, _config(tmp_path, ia_modo="on"))

    agente.decidir(sugestoes, razao, extrato)

    assert [s.ranking for s in sugestoes] == [1, 2]
    assert agente.estatisticas["erros"] == 1
    assert agente.avisos


def test_decisor_falha_do_provedor_mantem_ranking(tmp_path):
    sugestoes, razao, extrato = _duas_sugestoes()
    agente = DecisionAgent(
        MockProvider(falhar=True), _config(tmp_path, ia_modo="on"))

    agente.decidir(sugestoes, razao, extrato)

    assert [s.ranking for s in sugestoes] == [1, 2]
    assert agente.estatisticas["erros"] == 1


def test_decisor_escopo_apenas_gate(tmp_path):
    sugestoes, razao, extrato = _duas_sugestoes()
    sugestoes[1].origem = "RESIDUAL_11"
    provider = MockProvider(respostas=[_resposta(_item(1, 1))])
    agente = DecisionAgent(provider, _config(
        tmp_path, ia_sugestoes_escopo="apenas_gate"))

    agente.decidir(sugestoes, razao, extrato)

    assert agente.estatisticas["selecionadas"] == 1
    assert sugestoes[0].recomendacao_ia == "revisar"
    assert sugestoes[1].recomendacao_ia == ""


def test_decisor_escopo_nenhum_nao_chama_ia(tmp_path):
    sugestoes, razao, extrato = _duas_sugestoes()
    provider = MockProvider()
    agente = DecisionAgent(provider, _config(
        tmp_path, ia_sugestoes_escopo="nenhum"))

    agente.decidir(sugestoes, razao, extrato)

    assert provider.chamadas == 0
    assert agente.estatisticas["status"] == "regras"


def test_decisor_limite_de_sugestoes_enviadas(tmp_path):
    sugestoes, razao, extrato = _duas_sugestoes()
    provider = MockProvider(respostas=[_resposta(_item(1, 1))])
    agente = DecisionAgent(provider, _config(tmp_path, ia_sugestoes_max=1))

    agente.decidir(sugestoes, razao, extrato)

    assert agente.estatisticas["selecionadas"] == 1


def test_decisor_redige_texto_sensivel(tmp_path):
    prompts: list[str] = []

    def responder(prompt, schema, sistema):
        prompts.append(prompt)
        return _resposta(_item(1, 1))

    sugestoes, razao, extrato = _duas_sugestoes()
    razao.at[0, "Texto"] = "PAGAMENTO CPF 123.456.789-09"
    agente = DecisionAgent(
        MockProvider(responder=responder), _config(tmp_path))

    agente.decidir(sugestoes, razao, extrato)

    assert prompts
    assert "123.456.789-09" not in prompts[0]
    assert "[CPF]" in prompts[0]


def test_decisor_prompt_proibe_recalculo(tmp_path):
    prompts: list[str] = []

    def responder(prompt, schema, sistema):
        prompts.append(prompt)
        return _resposta(_item(1, 1))

    sugestoes, razao, extrato = _duas_sugestoes()
    agente = DecisionAgent(
        MockProvider(responder=responder), _config(tmp_path))

    agente.decidir(sugestoes, razao, extrato)

    assert "Não refaça contas" in prompts[0]
    assert "SUGESTÕES" in prompts[0]


# ── Exportação ────────────────────────────────────────────────────────────

def test_sugestoes_para_df_inclui_ranking_e_colunas_ia(tmp_path):
    razao = _df([100.0])
    extrato = _df([100.0])
    sugestao = _sugestao(
        ranking=1,
        recomendacao_ia="revisar",
        nivel_risco_ia="medio",
        justificativa_ia="Conferir.",
        confianca_ia=0.8,
        prioridade_ia=1,
        ranking_origem="IA",
    )

    df = _sugestoes_para_df([sugestao], razao, extrato, _config(tmp_path))

    assert list(df["Ranking"]) == [1]
    assert df.iloc[0]["Tipo_Sugerido"] == "1:1"
    assert df.iloc[0]["Ranking_Origem"] == "IA"
    assert df.iloc[0]["Recomendacao_IA"] == "revisar"
    assert df.iloc[0]["Confianca_IA"] == pytest.approx(0.8)
    assert df.iloc[0]["Linhas_Razao"] == "2"
    assert df.iloc[0]["Status"] == "Aguardando revisão"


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
        sugerir_residual=True,
        sugerir_nm=True,
        max_sugestoes_por_item=3,
        max_sugestoes_por_execucao=50,
        max_grupos_nm=20,
    )
    base.update(overrides)
    return ConciliacaoConfig(**base)


def _planilha_ambigua():
    razao = pd.DataFrame({
        "Data": pd.to_datetime(["2024-01-10", "2024-01-10"]),
        "Valor": [100.0, 100.0],
        "Texto": ["PIX RECEBIDO", "PIX RECEBIDO"],
    })
    extrato = pd.DataFrame({
        "Data": pd.to_datetime(["2024-01-10", "2024-01-10"]),
        "Valor": [100.0, 100.0],
        "lançamento": ["PIX RECEBIDO", "PIX RECEBIDO"],
    })
    return razao, extrato


def test_pipeline_gera_sugestoes_mesmo_sem_ia(tmp_path, monkeypatch):
    razao, extrato = _planilha_ambigua()
    resultado = PipelineConciliacao(_config_pipeline(
        tmp_path, monkeypatch, razao=razao, extrato=extrato, ia_modo="off",
    )).executar(aba_razao="Dados", aba_extrato="Dados")

    assert resultado.sugestoes
    assert any(s.origem == "GATE" for s in resultado.sugestoes)
    assert resultado.estatisticas_sugestoes["sugestoes"] == len(
        resultado.sugestoes)
    assert resultado.estatisticas_decisor["status"] == "regras"
    assert all(s.ranking >= 1 for s in resultado.sugestoes)


def test_pipeline_decisor_on_preenche_sugestoes(tmp_path, monkeypatch):
    razao, extrato = _planilha_ambigua()
    provider = MockProvider(responder=lambda prompt, schema, sistema: {
        "itens": [
            {
                "id": i,
                "prioridade": i,
                "recomendacao": "revisar",
                "nivel_risco": "medio",
                "justificativa": "Conferir a ambiguidade.",
                "confianca": 0.9,
            }
            for i in range(1, 6)
        ]
    })
    monkeypatch.setattr(
        "conciliacao.ai.factory.criar_provider", lambda cfg: provider)

    resultado = PipelineConciliacao(_config_pipeline(
        tmp_path, monkeypatch, razao=razao, extrato=extrato,
        ia_modo="on", ia_sugestoes_escopo="todas", ia_sugestoes_max=10,
    )).executar(aba_razao="Dados", aba_extrato="Dados")

    assert resultado.sugestoes
    assert any(s.recomendacao_ia == "revisar" for s in resultado.sugestoes)
    assert resultado.estatisticas_decisor["status"] == "ok"
    assert resultado.estatisticas_decisor["chamadas"] >= 1


def test_pipeline_decisor_falha_nao_quebra(tmp_path, monkeypatch):
    razao, extrato = _planilha_ambigua()
    monkeypatch.setattr(
        "conciliacao.ai.factory.criar_provider",
        lambda cfg: MockProvider(falhar=True))

    resultado = PipelineConciliacao(_config_pipeline(
        tmp_path, monkeypatch, razao=razao, extrato=extrato,
        ia_modo="shadow", ia_sugestoes_escopo="todas",
    )).executar(aba_razao="Dados", aba_extrato="Dados")

    assert resultado.sugestoes
    assert all(s.ranking >= 1 for s in resultado.sugestoes)
    assert any("[IA] Decisor" in aviso for aviso in resultado.avisos)
