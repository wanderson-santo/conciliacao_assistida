"""
Testes da Etapa 4 — Revisão humana.

Cobre: identidade estável das sugestões, persistência em SQLite, fila com
status (`pendente/aprovado/rejeitado/ajustado`), registro de analista,
comentário e histórico, preservação das decisões entre execuções,
exportação/reexportação do Excel e a CLI.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pandas as pd
import pytest

from conciliacao.config import ConciliacaoConfig
from conciliacao.core.models import TipoMatch
from conciliacao.review import (
    FilaRevisao,
    RevisaoRegistro,
    STATUS_REVISAO,
    chave_sugestao,
    linhas_de,
)
from conciliacao.review.cli import main as cli_main
from conciliacao.review.excel import reexportar_decisoes
from conciliacao.suggestions.generator import Sugestao


# ── Helpers ────────────────────────────────────────────────────────────────

def _df(valores, datas=None) -> pd.DataFrame:
    n = len(valores)
    return pd.DataFrame({
        "Data": pd.to_datetime(datas or ["2024-01-10"] * n),
        "Valor": valores,
        "Texto": ["LANCAMENTO"] * n,
        "Classificacao": ["FORNECEDORES"] * n,
        "_linha_excel": list(range(2, n + 2)),
    })


def _sugestao(origem, indices_origem, indices_alvo, ranking, tipo=None,
              valor=100.0) -> Sugestao:
    return Sugestao(
        tipo=tipo or TipoMatch.UM_PARA_UM,
        indices_origem=list(indices_origem),
        indices_alvo=list(indices_alvo),
        valor_origem=valor,
        valor_alvo=valor,
        diferenca=0.0,
        score=90.0,
        confianca_operacional=90.0,
        margem=0.0,
        nivel="baixo",
        origem=origem,
        fase=2,
        motivos=["margem insuficiente"],
        ranking=ranking,
    )


def _resultado(sugestoes, df_r=None, df_e=None, **campos) -> SimpleNamespace:
    padrao = dict(
        sugestoes=sugestoes,
        df_razao_normalizado=df_r if df_r is not None else _df([100.0, 60.0]),
        df_extrato_normalizado=df_e if df_e is not None else _df([100.0, 60.0]),
        hash_razao="hash-razao-1",
        hash_extrato="hash-extrato-1",
        matches=[],
        config=ConciliacaoConfig(arquivo_razao="r.xlsx",
                                 arquivo_extrato="e.xlsx"),
    )
    padrao.update(campos)
    return SimpleNamespace(**padrao)


def _fila(tmp_path, **campos) -> FilaRevisao:
    return FilaRevisao(
        tmp_path / "revisoes.db",
        hash_razao=campos.get("hash_razao", "hash-razao-1"),
        hash_extrato=campos.get("hash_extrato", "hash-extrato-1"),
    )


# ── Identidade estável ────────────────────────────────────────────────────

def test_chave_estavel_para_mesmo_pareamento():
    a = chave_sugestao("1:1", [12, 15], [8])
    b = chave_sugestao("1:1", [15, 12], [8])   # mesma lista, outra ordem
    c = chave_sugestao("1:1", "12, 15", "8")    # forma de string (Excel)
    d = chave_sugestao("1:N", [12, 15], [8])    # cardinalidade diferente

    assert a == b == c
    assert a != d
    assert len(a) == 16


def test_chave_ignora_valores_fora_de_linha():
    assert chave_sugestao("1:1", [12, "x", None], [8]) == chave_sugestao(
        "1:1", [12], [8])


def test_linhas_de_usa_linha_excel_e_pula_indices_ausentes():
    df = _df([10.0, 20.0])
    assert linhas_de(df, [0, 1]) == [2, 3]
    assert linhas_de(df, [99]) == []
    assert linhas_de(None, [0]) == []


# ── Sincronização e persistência ──────────────────────────────────────────

def test_sincronizar_cria_fila_pendente(tmp_path):
    sugestoes = [
        _sugestao("GATE", [0], [0], ranking=1),
        _sugestao("RESIDUAL_11", [1], [1], ranking=2),
    ]
    with _fila(tmp_path) as fila:
        resumo = fila.sincronizar(_resultado(sugestoes))
        assert fila.armazem.datasets()[0]["sugestoes"] == 2

    assert resumo["status"] == "ok"
    assert resumo["total_fila"] == 2
    assert resumo["pendentes"] == 2
    assert resumo["decididas"] == 0
    assert resumo["execucao_id"]


def test_sincronizar_e_reabrir_persiste_sem_perder_nada(tmp_path):
    sugestoes = [_sugestao("GATE", [0], [0], ranking=1)]
    with _fila(tmp_path) as fila:
        fila.sincronizar(_resultado(sugestoes))

    with FilaRevisao(tmp_path / "revisoes.db") as outra:
        registros = outra.registros()
        assert len(registros) == 1
        assert registros[0].status == "pendente"
        assert registros[0].origem == "GATE"
        assert registros[0].linhas_razao == "2"
        assert registros[0].motivos == "margem insuficiente"
        assert registros[0].decidida is False


def test_decisao_e_preservada_na_segunda_execucao(tmp_path):
    sugestoes = [_sugestao("GATE", [0], [0], ranking=1)]
    with _fila(tmp_path) as fila:
        fila.sincronizar(_resultado(sugestoes))
        fila.decidir_por_linhas(
            "1:1", [2], [2], status="aprovado", analista="Maria",
            comentario="Conferido no extrato")

    # Nova execução dos mesmos arquivos: a decisão permanece.
    with FilaRevisao(tmp_path / "revisoes.db") as fila2:
        resumo = fila2.sincronizar(_resultado(sugestoes))
        registros = fila2.registros()

    assert resumo["aprovados"] == 1
    assert resumo["pendentes"] == 0
    assert registros[0].status == "aprovado"
    assert registros[0].analista == "Maria"
    assert registros[0].comentario == "Conferido no extrato"
    assert registros[0].decidido_em


def test_nova_execucao_renova_dados_do_candidato_sem_tocar_na_decisao(tmp_path):
    sugestao = _sugestao("GATE", [0], [0], ranking=5)
    with _fila(tmp_path) as fila:
        fila.sincronizar(_resultado([sugestao]))
        fila.decidir_por_linhas("1:1", [2], [2], status="rejeitado",
                                analista="João", comentario="Divergente")

    # Ranking/score mudam na nova execução; status/analista ficam.
    sugestao.ranking = 1
    sugestao.score = 55.0
    with FilaRevisao(tmp_path / "revisoes.db") as fila2:
        fila2.sincronizar(_resultado([sugestao]))
        registro = fila2.registros()[0]

    assert registro.status == "rejeitado"
    assert registro.analista == "João"
    assert registro.comentario == "Divergente"
    assert registro.ranking == 1
    assert registro.score == pytest.approx(55.0)


def test_sugestao_que_desaparece_sai_da_fila_mas_fica_no_historico(tmp_path):
    antiga = _sugestao("GATE", [0], [0], ranking=1)
    nova = _sugestao("GATE", [1], [1], ranking=1)

    with _fila(tmp_path) as fila:
        fila.sincronizar(_resultado([antiga, nova]))
        fila.decidir_por_linhas("1:1", [2], [2], status="aprovado",
                                analista="Maria")

    with FilaRevisao(tmp_path / "revisoes.db") as fila2:
        resumo = fila2.sincronizar(_resultado([nova]))
        ativas = fila2.registros()
        todas = fila2.registros(presentes_apenas=False)

    assert resumo["total_fila"] == 1
    assert resumo["fora_da_fila"] == 1
    assert [r.linhas_razao for r in ativas] == ["3"]
    assert len(todas) == 2
    antigo = next(r for r in todas if r.linhas_razao == "2")
    assert antigo.status == "aprovado"
    assert antigo.presente is False


def test_sugestoes_duplicadas_mantem_melhor_ranking(tmp_path):
    repetida = _sugestao("GATE", [0], [0], ranking=9)
    melhor = _sugestao("RESIDUAL_11", [0], [0], ranking=2)

    with _fila(tmp_path) as fila:
        resumo = fila.sincronizar(_resultado([repetida, melhor]))
        assert fila.registros()[0].origem == "RESIDUAL_11"

    assert resumo["total_fila"] == 1


# ── Decisões: validações, ajuste e histórico ───────────────────────────────

@pytest.fixture
def fila_com_sugestao(tmp_path):
    fila = _fila(tmp_path)
    fila.sincronizar(_resultado([_sugestao("GATE", [0], [0], ranking=1)]))
    yield fila
    fila.fechar()


def test_decidir_exige_analista_para_status_decidido(fila_com_sugestao):
    with pytest.raises(ValueError, match="analista"):
        fila_com_sugestao.decidir(
            fila_com_sugestao.pendentes()[0].chave, "aprovado")

    with pytest.raises(ValueError, match="analista"):
        fila_com_sugestao.decidir(
            fila_com_sugestao.pendentes()[0].chave, "rejeitado",
            analista="   ")


def test_decidir_rejeita_status_invalido_e_chave_desconhecida(
        fila_com_sugestao):
    with pytest.raises(ValueError, match="status inválido"):
        fila_com_sugestao.decidir(
            fila_com_sugestao.pendentes()[0].chave, "suspenso",
            analista="Maria")
    with pytest.raises(KeyError):
        fila_com_sugestao.decidir("nao-existe", "aprovado", analista="Maria")


def test_ajustado_exige_ajuste_serializavel(fila_com_sugestao):
    chave = fila_com_sugestao.pendentes()[0].chave

    with pytest.raises(ValueError, match="ajuste"):
        fila_com_sugestao.decidir(chave, "ajustado", analista="Maria")
    with pytest.raises(ValueError, match="ajuste"):
        fila_com_sugestao.decidir(chave, "ajustado", analista="Maria",
                                  ajuste={})

    # Valores não nativos de JSON (vindos da CLI/formulário) são convertidos
    # com `default=str` em vez de derrubar a gravação.
    registro = fila_com_sugestao.decidir(
        chave, "ajustado", analista="Maria",
        ajuste={"indices_alvo": [4, 5], "motivo": "rateio"})
    assert registro.status == "ajustado"
    assert registro.ajuste == {"indices_alvo": [4, 5], "motivo": "rateio"}


def test_reverter_para_pendente_limpa_decisao(fila_com_sugestao):
    chave = fila_com_sugestao.pendentes()[0].chave
    fila_com_sugestao.decidir(
        chave, "ajustado", analista="Maria", ajuste={"indices_alvo": [4]})

    registro = fila_com_sugestao.decidir(
        chave, "pendente", analista="Maria", comentario="rever depois")

    assert registro.status == "pendente"
    assert registro.analista == ""
    assert registro.comentario == ""
    assert registro.ajuste is None
    assert registro.decidido_em == ""


def test_historico_registra_transicoes_com_analista_e_timestamp(
        fila_com_sugestao):
    chave = fila_com_sugestao.pendentes()[0].chave
    fila_com_sugestao.decidir(chave, "rejeitado", analista="Ana",
                              comentario="valor divergente")
    fila_com_sugestao.decidir(chave, "aprovado", analista="Bruno",
                              comentario="conferido depois")

    historico = fila_com_sugestao.historico(chave)

    assert [(h["status_de"], h["status_para"]) for h in historico] == [
        ("pendente", "rejeitado"), ("rejeitado", "aprovado")]
    assert [h["analista"] for h in historico] == ["Ana", "Bruno"]
    assert all(h["em"] for h in historico)


def test_resumo_conta_por_status(fila_com_sugestao):
    fila_com_sugestao.decidir(
        fila_com_sugestao.pendentes()[0].chave, "aprovado", analista="Ana")

    resumo = fila_com_sugestao.resumo()

    assert resumo["total_fila"] == 1
    assert resumo["aprovados"] == 1
    assert resumo["pendentes"] == 0
    assert resumo["decididas"] == 1
    assert resumo["taxa_revisao_pct"] == 100.0
    assert set(STATUS_REVISAO) >= {"pendente", "aprovado", "rejeitado",
                                   "ajustado"}


def test_contexto_exige_identificacao_com_varios_conjuntos(tmp_path):
    for n, (hr, he) in enumerate((("h1", "e1"), ("h2", "e2")), start=1):
        with FilaRevisao(tmp_path / "revisoes.db", hr, he) as fila:
            fila.sincronizar(_resultado(
                [_sugestao("GATE", [0], [0], ranking=1)],
                hash_razao=hr, hash_extrato=he,
            ))

    with FilaRevisao(tmp_path / "revisoes.db") as fila:
        with pytest.raises(RuntimeError, match="conjuntos"):
            fila.contexto()
        fila.definir_contexto("h2", "e2")
        assert len(fila.registros()) == 1


# ── Configuração ──────────────────────────────────────────────────────────

def test_config_desliga_fila_com_caminho_vazio():
    assert ConciliacaoConfig(revisao_db="").revisao_db == ""
    assert ConciliacaoConfig().revisao_db == "revisoes.db"


# ── Integração com o pipeline e a exportação ──────────────────────────────

def _config_pipeline(tmp_path, monkeypatch, *, razao, extrato, **overrides):
    caminho_razao = tmp_path / "razao.xlsx"
    caminho_extrato = tmp_path / "extrato.xlsx"
    caminho_razao.write_bytes(b"razao-simulada")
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
        arquivo_saida=str(tmp_path / "resultado.xlsx"),
        revisao_db=str(tmp_path / "revisoes.db"),
        ia_modo="off",
        tolerancia=0.01,
        janela_dias=5,
        max_candidatos=10,
        n_threads=1,
        eliminar_anulados=False,
        sugerir_residual=True,
        sugerir_nm=True,
        max_grupos_nm=5,
        max_sugestoes_por_execucao=50,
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


def test_pipeline_persiste_fila_sem_quebrar_execucao(tmp_path, monkeypatch):
    from conciliacao.pipeline import PipelineConciliacao

    razao, extrato = _planilha_ambigua()
    resultado = PipelineConciliacao(_config_pipeline(
        tmp_path, monkeypatch, razao=razao, extrato=extrato,
    )).executar(aba_razao="Dados", aba_extrato="Dados")

    assert resultado.estatisticas_revisao["status"] == "ok"
    assert resultado.estatisticas_revisao["total_fila"] == len(
        resultado.sugestoes)
    assert resultado.estatisticas_revisao["pendentes"] == len(resultado.sugestoes)
    assert resultado.decisoes_revisao == {}
    assert (tmp_path / "revisoes.db").exists()


def test_pipeline_com_fila_desligada_nao_cria_banco(tmp_path, monkeypatch):
    from conciliacao.pipeline import PipelineConciliacao

    razao, extrato = _planilha_ambigua()
    config = _config_pipeline(
        tmp_path, monkeypatch, razao=razao, extrato=extrato, revisao_db="")
    resultado = PipelineConciliacao(config).executar(
        aba_razao="Dados", aba_extrato="Dados")

    assert resultado.estatisticas_revisao == {"status": "desligado"}
    assert not (tmp_path / "revisoes.db").exists()


def test_pipeline_com_banco_invalido_gera_aviso_e_continua(tmp_path,
                                                            monkeypatch):
    from conciliacao.pipeline import PipelineConciliacao

    razao, extrato = _planilha_ambigua()
    diretorio = tmp_path / "nao_e_arquivo"
    diretorio.mkdir()
    config = _config_pipeline(
        tmp_path, monkeypatch, razao=razao, extrato=extrato,
        revisao_db=str(diretorio))
    resultado = PipelineConciliacao(config).executar(
        aba_razao="Dados", aba_extrato="Dados")

    assert resultado.estatisticas_revisao["status"] == "erro"
    assert any("[Revisão]" in aviso for aviso in resultado.avisos)
    # A conciliação em si não foi afetada.
    assert resultado.sugestoes


def test_decisao_aparece_na_exportacao_e_sobrevive_a_nova_execucao(
        tmp_path, monkeypatch):
    pytest.importorskip("openpyxl")
    from conciliacao.exporter import exportar_excel
    from conciliacao.pipeline import PipelineConciliacao

    razao, extrato = _planilha_ambigua()
    config = _config_pipeline(
        tmp_path, monkeypatch, razao=razao, extrato=extrato)

    PipelineConciliacao(config).executar(
        aba_razao="Dados", aba_extrato="Dados")

    # Analista decide sobre a primeira sugestão de origem GATE.
    with FilaRevisao(config.revisao_db) as fila:
        alvo = next(
            r for r in fila.pendentes() if r.origem == "GATE")
        fila.decidir(alvo.chave, "aprovado", analista="Maria",
                     comentario="Conferido no extrato")

    # Nova execução dos mesmos arquivos: a decisão é recarregada e exportada.
    resultado = PipelineConciliacao(config).executar(
        aba_razao="Dados", aba_extrato="Dados")

    assert resultado.decisoes_revisao[alvo.chave].status == "aprovado"
    assert resultado.estatisticas_revisao["aprovados"] == 1

    saida = tmp_path / "saida.xlsx"
    exportar_excel(resultado, caminho_saida=saida)

    df = pd.read_excel(saida, sheet_name="Sugestoes_Analista")
    linha = df[df["Chave"] == alvo.chave].iloc[0]
    assert linha["Status"] == "Aprovado"
    assert linha["Analista"] == "Maria"
    assert linha["Comentario"] == "Conferido no extrato"
    assert linha["Decidido_Em"]

    # Sugestões ainda não decididas continuam sinalizadas como pendentes.
    restantes = df[df["Chave"] != alvo.chave]
    assert (restantes["Status"] == "Aguardando revisão").all()
    assert (restantes["Analista"].isna() | (restantes["Analista"] == "")).all()


def test_reexportar_decisoes_em_excel_existente(tmp_path, monkeypatch):
    pytest.importorskip("openpyxl")
    from conciliacao.exporter import exportar_excel
    from conciliacao.pipeline import PipelineConciliacao

    razao, extrato = _planilha_ambigua()
    config = _config_pipeline(
        tmp_path, monkeypatch, razao=razao, extrato=extrato)
    resultado = PipelineConciliacao(config).executar(
        aba_razao="Dados", aba_extrato="Dados")

    saida = tmp_path / "saida.xlsx"
    exportar_excel(resultado, caminho_saida=saida)

    # Planilha gerada antes da decisão: tudo pendente.
    df_antes = pd.read_excel(saida, sheet_name="Sugestoes_Analista")
    assert set(df_antes["Status"]) == {"Aguardando revisão"}

    with FilaRevisao(config.revisao_db) as fila:
        chave = fila.pendentes()[0].chave
        fila.decidir(chave, "ajustado", analista="Ana",
                     comentario="Rateio conferido",
                     ajuste={"indices_alvo": [1, 2]})
        estatisticas = reexportar_decisoes(saida, fila)

    assert estatisticas["decididas"] == 1
    assert estatisticas["atualizadas"] == 1

    df_depois = pd.read_excel(saida, sheet_name="Sugestoes_Analista")
    linha = df_depois[df_depois["Chave"] == chave].iloc[0]
    assert linha["Status"] == "Ajustado"
    assert linha["Analista"] == "Ana"
    assert linha["Comentario"] == "Rateio conferido"
    assert json.loads(linha["Ajuste"]) == {"indices_alvo": [1, 2]}


def test_reexportar_sem_aba_de_sugestoes_gera_erro(tmp_path):
    pytest.importorskip("openpyxl")
    from openpyxl import Workbook

    caminho = tmp_path / "sem_sugestoes.xlsx"
    wb = Workbook()
    wb.active.title = "Conciliados"
    wb.save(caminho)

    with _fila(tmp_path) as fila, pytest.raises(ValueError, match="aba"):
        reexportar_decisoes(caminho, fila)

    with pytest.raises(FileNotFoundError):
        reexportar_decisoes(tmp_path / "nao_existe.xlsx", fila)


# ── CLI ────────────────────────────────────────────────────────────────────

def _preparar_cli(tmp_path):
    fila = _fila(tmp_path)
    fila.sincronizar(_resultado([
        _sugestao("GATE", [0], [0], ranking=1),
        _sugestao("GATE", [1], [1], ranking=2, valor=60.0),
    ]))
    fila.fechar()
    return str(tmp_path / "revisoes.db")


def test_cli_resumo_e_listar(tmp_path, capsys):
    db = _preparar_cli(tmp_path)

    assert cli_main(["--db", db, "resumo"]) == 0
    resumo = capsys.readouterr().out
    assert "pendentes: 2" in resumo

    assert cli_main(["--db", db, "listar", "--status", "pendente"]) == 0
    listagem = capsys.readouterr().out
    assert "GATE" not in listagem  # a listagem não exibe origem interna
    assert "2" in listagem and "pendente" in listagem


def test_cli_decidir_por_ordem_e_historico(tmp_path, capsys):
    db = _preparar_cli(tmp_path)

    codigo = cli_main([
        "--db", db, "decidir", "--ordem", "2", "--status", "rejeitado",
        "--analista", "Paula", "--comentario", "Duplicado",
    ])
    assert codigo == 0
    assert "rejeitado por Paula" in capsys.readouterr().out

    with FilaRevisao(db) as fila:
        chave = fila.registros(status="rejeitado")[0].chave

    assert cli_main(["--db", db, "historico", "--chave", chave]) == 0
    historico = capsys.readouterr().out
    assert "pendente -> rejeitado" in historico
    assert "Paula" in historico


def test_cli_decidir_com_ajuste_json(tmp_path, capsys):
    db = _preparar_cli(tmp_path)

    codigo = cli_main([
        "--db", db, "decidir", "--ordem", "1", "--status", "ajustado",
        "--analista", "Paula", "--ajuste", '{"indices_alvo": [3, 4]}',
    ])
    assert codigo == 0

    with FilaRevisao(db) as fila:
        registro = fila.registros(status="ajustado")[0]
    assert registro.ajuste == {"indices_alvo": [3, 4]}


def test_cli_erros_retornam_codigo_um(tmp_path, capsys):
    db = _preparar_cli(tmp_path)

    assert cli_main(["--db", db, "decidir", "--status", "aprovado"]) == 1
    assert "erro:" in capsys.readouterr().err

    assert cli_main([
        "--db", db, "decidir", "--ordem", "99", "--status", "aprovado",
        "--analista", "Ana"]) == 1

    assert cli_main([
        "--db", db, "decidir", "--ordem", "1", "--status", "aprovado"]) == 1
    assert "erro:" in capsys.readouterr().err


def test_cli_reexportar(tmp_path, capsys):
    pytest.importorskip("openpyxl")
    from openpyxl import Workbook

    db = _preparar_cli(tmp_path)
    caminho = tmp_path / "saida.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "Sugestoes_Analista"
    ws.append(["Tipo_Sugerido", "Linhas_Razao", "Linhas_Extrato"])
    ws.append(["1:1", "2", "2"])
    ws.append(["1:1", "3", "3"])
    wb.save(caminho)

    assert cli_main(["--db", db, "reexportar", str(caminho)]) == 0
    assert "decididas" in capsys.readouterr().out

    df = pd.read_excel(caminho, sheet_name="Sugestoes_Analista")
    assert "Chave" in df.columns
    assert set(df["Status"]) == {"Aguardando revisão"}


def test_registro_dataclass_e_exportavel():
    registro = RevisaoRegistro(chave="abc", tipo="1:1")
    assert registro.decidida is False
    assert registro.linhas_razao_lista == []
    assert registro.status == "pendente"
