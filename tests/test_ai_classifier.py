from __future__ import annotations

import pandas as pd
import pytest

from conciliacao.ai.adapters.mock import MockProvider
from conciliacao.ai.agents.classifier import ClassifierAgent
from conciliacao.ai.base import extrair_json
from conciliacao.ai.factory import criar_provider
from conciliacao.ai.redaction import normalizar_texto, redigir_texto
from conciliacao.config import ConciliacaoConfig
from conciliacao.exporter import _estatisticas_ia_para_df
from conciliacao.pipeline import PipelineConciliacao


# ── Helpers ────────────────────────────────────────────────────────────────

def _config(tmp_path, **overrides) -> ConciliacaoConfig:
    base = dict(
        ia_modo="shadow",
        ia_provedor="mock",
        ia_cache_path=str(tmp_path / "cache_ia"),
        ia_batch_size=10,
        ia_confianca_min_classificacao=0.7,
        ia_redigir_dados=True,
        ia_classificar_apenas_outros=True,
        tolerancia=0.01,
        janela_dias=5,
        max_candidatos=10,
        n_threads=1,
        eliminar_anulados=False,
    )
    base.update(overrides)
    return ConciliacaoConfig(**base)


def _df_razao(textos) -> pd.DataFrame:
    return pd.DataFrame({
        "Data": pd.to_datetime(["2024-01-10"] * len(textos)),
        "Valor": [10.0] * len(textos),
        "Texto": textos,
        "Classificacao": ["OUTROS"] * len(textos),
    })


def _resposta(id_item: int, rotulo: str, confianca: float) -> dict:
    return {"itens": [{
        "id": id_item, "classificacao": rotulo, "confianca": confianca,
    }]}


# ── Redação e normalização ────────────────────────────────────────────────

def test_redigir_texto_mascara_identificadores():
    texto = (
        "PAGAMENTO CPF 123.456.789-09 CNPJ 12.345.678/0001-90 "
        "email joao@exemplo.com fone (11) 98765-4321"
    )
    redigido = redigir_texto(texto)

    assert "123.456.789-09" not in redigido
    assert "12.345.678/0001-90" not in redigido
    assert "joao@exemplo.com" not in redigido
    assert "98765-4321" not in redigido
    assert "[CPF]" in redigido
    assert "[CNPJ]" in redigido
    assert "[EMAIL]" in redigido


def test_redigir_texto_preserva_texto_sem_dados_sensiveis():
    texto = "PAGAMENTO FORNECEDOR NF 1234"
    assert redigir_texto(texto) == texto


def test_normalizar_texto_colapsa_espacos_e_caixa():
    assert normalizar_texto("  Pagamento   FORNECEDOR ") == "pagamento fornecedor"


# ── Classificador ─────────────────────────────────────────────────────────

def test_shadow_registra_sugestao_sem_alterar_classificacao(tmp_path):
    provider = MockProvider(respostas=[_resposta(1, "FORNECEDORES", 0.95)])
    config = _config(tmp_path, ia_modo="shadow")
    agente = ClassifierAgent(provider, config)

    df = agente.enriquecer(_df_razao(["PAGAMENTO XYZ"]), "RAZAO", "Texto")

    assert df.iloc[0]["Classificacao"] == "OUTROS"
    assert df.iloc[0]["Classificacao_IA"] == "FORNECEDORES"
    assert df.iloc[0]["Confianca_IA"] == pytest.approx(0.95)
    assert df.iloc[0]["Classificacao_Origem"] == "REGRA"
    assert agente.estatisticas["itens_avaliados"] == 1
    assert agente.estatisticas["itens_reclassificados"] == 0


def test_on_reclassifica_com_confianca_suficiente(tmp_path):
    provider = MockProvider(respostas=[_resposta(1, "FORNECEDORES", 0.95)])
    config = _config(tmp_path, ia_modo="on")
    agente = ClassifierAgent(provider, config)

    df = agente.enriquecer(_df_razao(["PAGAMENTO XYZ"]), "RAZAO", "Texto")

    assert df.iloc[0]["Classificacao"] == "FORNECEDORES"
    assert df.iloc[0]["Classificacao_Origem"] == "IA"
    assert agente.estatisticas["itens_reclassificados"] == 1


def test_on_nao_reclassifica_com_confianca_baixa(tmp_path):
    provider = MockProvider(respostas=[_resposta(1, "FORNECEDORES", 0.4)])
    config = _config(tmp_path, ia_modo="on", ia_confianca_min_classificacao=0.7)
    agente = ClassifierAgent(provider, config)

    df = agente.enriquecer(_df_razao(["PAGAMENTO XYZ"]), "RAZAO", "Texto")

    assert df.iloc[0]["Classificacao"] == "OUTROS"
    assert df.iloc[0]["Classificacao_IA"] == "FORNECEDORES"
    assert agente.estatisticas["itens_reclassificados"] == 0


def test_on_nao_reclassifica_para_outros(tmp_path):
    provider = MockProvider(respostas=[_resposta(1, "OUTROS", 0.99)])
    config = _config(tmp_path, ia_modo="on")
    agente = ClassifierAgent(provider, config)

    df = agente.enriquecer(_df_razao(["PAGAMENTO XYZ"]), "RAZAO", "Texto")

    assert df.iloc[0]["Classificacao"] == "OUTROS"
    assert agente.estatisticas["itens_reclassificados"] == 0


def test_apenas_outros_evita_chamadas_desnecessarias(tmp_path):
    provider = MockProvider()
    config = _config(tmp_path, ia_classificar_apenas_outros=True)
    agente = ClassifierAgent(provider, config)

    df = pd.DataFrame({
        "Data": pd.to_datetime(["2024-01-10"]),
        "Valor": [10.0],
        "Texto": ["PIX RECEBIDO"],
        "Classificacao": ["RECEBIMENTOS"],
    })
    resultado = agente.enriquecer(df, "RAZAO", "Texto")

    assert provider.chamadas == 0
    assert resultado.iloc[0]["Classificacao_IA"] == ""


def test_cache_evita_segunda_chamada_ao_provedor(tmp_path):
    config = _config(tmp_path)
    provider1 = MockProvider(respostas=[_resposta(1, "FORNECEDORES", 0.9)])
    ClassifierAgent(provider1, config).enriquecer(
        _df_razao(["PAGAMENTO XYZ"]), "RAZAO", "Texto")
    assert provider1.chamadas == 1

    provider2 = MockProvider()
    agente2 = ClassifierAgent(provider2, _config(tmp_path))
    df = agente2.enriquecer(_df_razao(["PAGAMENTO XYZ"]), "RAZAO", "Texto")

    assert provider2.chamadas == 0
    assert agente2.estatisticas["cache_hits"] == 1
    assert df.iloc[0]["Classificacao_IA"] == "FORNECEDORES"


def test_resposta_invalida_mantem_regra_e_registra_erro(tmp_path):
    provider = MockProvider(respostas=[{"resposta": "sem itens"}])
    agente = ClassifierAgent(provider, _config(tmp_path))

    df = agente.enriquecer(_df_razao(["PAGAMENTO XYZ"]), "RAZAO", "Texto")

    assert df.iloc[0]["Classificacao"] == "OUTROS"
    assert df.iloc[0]["Classificacao_IA"] == ""
    assert agente.estatisticas["erros"] == 1
    assert any("resposta inválida" in aviso for aviso in agente.avisos)


def test_taxonomia_fechada_ignora_rotulo_inventado(tmp_path):
    provider = MockProvider(respostas=[_resposta(1, "CATEGORIA_INVENTADA", 0.99)])
    agente = ClassifierAgent(provider, _config(tmp_path))

    df = agente.enriquecer(_df_razao(["PAGAMENTO XYZ"]), "RAZAO", "Texto")

    assert df.iloc[0]["Classificacao_IA"] == ""
    assert df.iloc[0]["Classificacao"] == "OUTROS"


def test_falha_do_provedor_registra_aviso(tmp_path):
    provider = MockProvider(falhar=True)
    agente = ClassifierAgent(provider, _config(tmp_path))

    df = agente.enriquecer(_df_razao(["PAGAMENTO XYZ"]), "RAZAO", "Texto")

    assert df.iloc[0]["Classificacao"] == "OUTROS"
    assert agente.estatisticas["erros"] == 1
    assert agente.avisos


def test_texto_enviado_ao_provedor_esta_redigido(tmp_path):
    prompts: list[str] = []

    def responder(prompt, schema, sistema):
        prompts.append(prompt)
        return _resposta(1, "OUTROS", 0.1)

    provider = MockProvider(responder=responder)
    agente = ClassifierAgent(provider, _config(tmp_path))
    agente.enriquecer(
        _df_razao(["PAGAMENTO CPF 123.456.789-09"]), "RAZAO", "Texto")

    assert prompts
    assert "123.456.789-09" not in prompts[0]
    assert "[CPF]" in prompts[0]


def test_redigir_desligado_envia_texto_original(tmp_path):
    prompts: list[str] = []

    def responder(prompt, schema, sistema):
        prompts.append(prompt)
        return _resposta(1, "OUTROS", 0.1)

    provider = MockProvider(responder=responder)
    agente = ClassifierAgent(
        provider, _config(tmp_path, ia_redigir_dados=False))
    agente.enriquecer(
        _df_razao(["PAGAMENTO CPF 123.456.789-09"]), "RAZAO", "Texto")

    assert "123.456.789-09" in prompts[0]


# ── Base e factory ────────────────────────────────────────────────────────

def test_extrair_json_tolera_cerca_markdown():
    dados = extrair_json('```json\n{"itens": []}\n```')
    assert dados == {"itens": []}


def test_factory_off_nao_cria_provider(tmp_path):
    assert criar_provider(_config(tmp_path, ia_modo="off")) is None


def test_factory_mock_cria_provider(tmp_path):
    provider = criar_provider(_config(tmp_path, ia_provedor="mock"))
    assert provider is not None
    assert provider.nome == "mock"


def test_factory_gemini_sem_chave_falha(monkeypatch, tmp_path):
    from conciliacao.ai.errors import IAProviderIndisponivel

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(IAProviderIndisponivel):
        criar_provider(_config(
            tmp_path, ia_provedor="gemini", ia_api_key_env="GEMINI_API_KEY"))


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
        "Texto": ["PAGAMENTO XYZ"],
    })
    extrato = pd.DataFrame({
        "Data": pd.to_datetime(["2024-01-10"]),
        "Valor": [100.0],
        "lançamento": ["PAGAMENTO XYZ"],
    })
    return razao, extrato


def test_pipeline_off_nao_invoca_ia(tmp_path, monkeypatch):
    razao, extrato = _planilhas()
    resultado = PipelineConciliacao(_config_pipeline(
        tmp_path, monkeypatch, razao=razao, extrato=extrato, ia_modo="off",
    )).executar(aba_razao="Dados", aba_extrato="Dados")

    assert "Classificacao_IA" not in resultado.df_razao_normalizado.columns
    assert resultado.estatisticas_ia["modo"] == "off"
    assert resultado.estatisticas_ia["status"] == "desativado"


def test_pipeline_shadow_integra_classificador(tmp_path, monkeypatch):
    razao, extrato = _planilhas()
    provider = MockProvider(respostas=[_resposta(1, "FORNECEDORES", 0.9)])
    monkeypatch.setattr(
        "conciliacao.ai.factory.criar_provider", lambda cfg: provider)

    resultado = PipelineConciliacao(_config_pipeline(
        tmp_path, monkeypatch, razao=razao, extrato=extrato,
        ia_modo="shadow",
    )).executar(aba_razao="Dados", aba_extrato="Dados")

    normalizado = resultado.df_razao_normalizado
    assert normalizado.iloc[0]["Classificacao"] == "OUTROS"
    assert normalizado.iloc[0]["Classificacao_IA"] == "FORNECEDORES"
    assert resultado.estatisticas_ia["status"] == "ok"
    assert resultado.estatisticas_ia["itens_avaliados"] == 2
    assert resultado.estatisticas_ia["itens_reclassificados"] == 0


def test_pipeline_on_reclassifica_apenas_com_confianca(tmp_path, monkeypatch):
    razao = pd.DataFrame({
        "Data": pd.to_datetime(["2024-01-10", "2024-01-10"]),
        "Valor": [100.0, 100.0],
        "Texto": ["PAGAMENTO XYZ", "PAGAMENTO ABC"],
    })
    extrato = pd.DataFrame({
        "Data": pd.to_datetime(["2024-01-10"]),
        "Valor": [100.0],
        "lançamento": ["PIX RECEBIDO"],
    })
    provider = MockProvider(respostas=[
        {"itens": [
            {"id": 1, "classificacao": "FORNECEDORES", "confianca": 0.95},
            {"id": 2, "classificacao": "RECEBIMENTOS", "confianca": 0.4},
        ]},
    ])
    monkeypatch.setattr(
        "conciliacao.ai.factory.criar_provider", lambda cfg: provider)

    resultado = PipelineConciliacao(_config_pipeline(
        tmp_path, monkeypatch, razao=razao, extrato=extrato, ia_modo="on",
    )).executar(aba_razao="Dados", aba_extrato="Dados")

    normalizado = resultado.df_razao_normalizado
    assert normalizado.iloc[0]["Classificacao"] == "FORNECEDORES"
    assert normalizado.iloc[0]["Classificacao_Origem"] == "IA"
    assert normalizado.iloc[1]["Classificacao"] == "OUTROS"
    assert normalizado.iloc[1]["Classificacao_Origem"] == "REGRA"
    assert resultado.estatisticas_ia["itens_reclassificados"] == 1


def test_pipeline_ia_indisponivel_nao_quebra(tmp_path, monkeypatch):
    razao, extrato = _planilhas()

    def falhar(cfg):
        raise RuntimeError("sem credencial")

    monkeypatch.setattr(
        "conciliacao.ai.factory.criar_provider", falhar)

    resultado = PipelineConciliacao(_config_pipeline(
        tmp_path, monkeypatch, razao=razao, extrato=extrato, ia_modo="shadow",
    )).executar(aba_razao="Dados", aba_extrato="Dados")

    assert resultado.estatisticas_ia["status"] == "indisponivel"
    assert any("[IA]" in aviso for aviso in resultado.avisos)
    # O motor continua conciliando normalmente.
    assert len(resultado.matches) == 1


# ── Exportação da telemetria ──────────────────────────────────────────────

def test_estatisticas_ia_para_df_gera_tabela_campo_valor():
    df = _estatisticas_ia_para_df({
        "agente": "classificador",
        "modo": "shadow",
        "chamadas": 2,
    })
    assert set(df["Campo"]) == {"agente", "modo", "chamadas"}
    assert set(df["Agente"]) == {"classificador"}


def test_estatisticas_ia_para_df_vazio():
    assert _estatisticas_ia_para_df({}).empty
    assert _estatisticas_ia_para_df(None).empty
