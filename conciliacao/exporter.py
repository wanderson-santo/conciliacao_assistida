"""
Exportação dos resultados para Excel com múltiplas abas e formatação.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
import pandas as pd
from conciliacao.core.models import RelatorioPorFase, ResultadoMatch, TipoMatch

logger = logging.getLogger(__name__)


def _matches_para_df(
    matches: list[ResultadoMatch],
    df_razao: pd.DataFrame,
    df_extrato: pd.DataFrame,
    fase: int | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Converte lista de ResultadoMatch em DataFrames para exportação.
    Aprimorado para detalhar N origens e M alvos.
    """
    conciliados = []
    auditoria   = []

    filtrado = matches if fase is None else [m for m in matches if m.fase == fase]

    for match in filtrado:
        # --- ABA RESUMO ---
        # Pegamos a primeira origem e primeiro alvo para o resumo de linha única
        io_ref = match.indices_origem[0]
        data_orig_ref = df_razao.at[io_ref, "Data"]
        linha_orig_ref = df_razao.at[io_ref, "_linha_excel"] if "_linha_excel" in df_razao else io_ref + 2
        
        datas_alvo = [df_extrato.at[ia, "Data"] for ia in match.indices_alvo if ia < len(df_extrato)]
        
        conciliados.append({
            "Fase":              match.fase,
            "Tipo_Match":        match.tipo_match.value,
            "Linha_Razao_Ref":   linha_orig_ref,
            "Data_Razao_Ref":    data_orig_ref,
            "Qtd_Razao":         len(match.indices_origem),
            "Soma_Razao":        match.valor_origem,
            "Qtd_Extrato":       len(match.indices_alvo),
            "Soma_Extrato":      match.valor_alvo,
            "Data_Min_Extrato":  min(datas_alvo) if datas_alvo else None,
            "Data_Max_Extrato":  max(datas_alvo) if datas_alvo else None,
            "Diferenca":         match.diferenca,
            "Score_Confiança":   match.score,
            "Confianca_Operacional": match.confianca_operacional,
            "Margem_Confianca":  match.margem_confianca,
            "Nivel_Confianca":   match.nivel_confianca,
            "Detalhes_Score":    match.detalhes_score,
            "Diagnostico":       match.diagnostico,
            "Nivel_Risco":       match.nivel_risco,
            "Recomendacao":      match.recomendacao,
            "Justificativa":     match.justificativa,
            "Fatores_Risco":     " | ".join(match.fatores_risco),
            "Diagnostico_Origem": match.diagnostico_origem,
            "Nivel_Risco_IA":    match.nivel_risco_ia,
            "Recomendacao_IA":   match.recomendacao_ia,
            "Confianca_Diagnostico_IA": match.confianca_diagnostico_ia,
            "Status":            "Conciliado",
        })

        # --- ABA AUDITORIA DETALHADA ---
        # Registramos todas as origens
        for idx, io in enumerate(match.indices_origem):
            linha_o = df_razao.at[io, "_linha_excel"] if "_linha_excel" in df_razao else io + 2
            auditoria.append({
                "Match_ID":           id(match),
                "Lado":               "RAZÃO",
                "Fase":               match.fase,
                "Tipo_Match":         match.tipo_match.value,
                "Linha_Excel":        linha_o,
                "Data":               df_razao.at[io, "Data"],
                "Valor":              df_razao.at[io, "Valor"],
                "Texto":              df_razao.at[io, "Texto"] if "Texto" in df_razao.columns else "",
                "Classificacao":      df_razao.at[io, "Classificacao"] if "Classificacao" in df_razao.columns else "",
                "Classificacao_IA":   df_razao.at[io, "Classificacao_IA"] if "Classificacao_IA" in df_razao.columns else "",
                "Confianca_IA":       df_razao.at[io, "Confianca_IA"] if "Confianca_IA" in df_razao.columns else "",
                "Classificacao_Origem": df_razao.at[io, "Classificacao_Origem"] if "Classificacao_Origem" in df_razao.columns else "",
                "Soma_Grupo":         match.valor_origem,
                "Diferenca_Match":    match.diferenca,
                "Score":              match.score,
                "Confianca_Operacional": match.confianca_operacional,
                "Margem_Confianca":   match.margem_confianca,
                "Nivel_Confianca":    match.nivel_confianca,
                "Diagnostico":        match.diagnostico,
                "Nivel_Risco":        match.nivel_risco,
                "Recomendacao":       match.recomendacao,
                "Justificativa":      match.justificativa,
                "Diagnostico_Origem": match.diagnostico_origem,
                "Detalhes_Score":     match.detalhes_score
            })
            
        # Registramos todos os alvos
        for idx, ia in enumerate(match.indices_alvo):
            linha_a = df_extrato.at[ia, "_linha_excel"] if "_linha_excel" in df_extrato else ia + 2
            auditoria.append({
                "Match_ID":           id(match),
                "Lado":               "EXTRATO",
                "Fase":               match.fase,
                "Tipo_Match":         match.tipo_match.value,
                "Linha_Excel":        linha_a,
                "Data":               df_extrato.at[ia, "Data"],
                "Valor":              df_extrato.at[ia, "Valor"],
                "lançamento":          df_extrato.at[ia, "lançamento"] if "lançamento" in df_extrato.columns else "",
                "Classificacao":      df_extrato.at[ia, "Classificacao"] if "Classificacao" in df_extrato.columns else "",
                "Classificacao_IA":   df_extrato.at[ia, "Classificacao_IA"] if "Classificacao_IA" in df_extrato.columns else "",
                "Confianca_IA":       df_extrato.at[ia, "Confianca_IA"] if "Confianca_IA" in df_extrato.columns else "",
                "Classificacao_Origem": df_extrato.at[ia, "Classificacao_Origem"] if "Classificacao_Origem" in df_extrato.columns else "",
                "Soma_Grupo":         match.valor_alvo,
                "Diferenca_Match":    match.diferenca,
                "Score":              match.score,
                "Confianca_Operacional": match.confianca_operacional,
                "Margem_Confianca":   match.margem_confianca,
                "Nivel_Confianca":    match.nivel_confianca,
                "Diagnostico":        match.diagnostico,
                "Nivel_Risco":        match.nivel_risco,
                "Recomendacao":       match.recomendacao,
                "Justificativa":      match.justificativa,
                "Diagnostico_Origem": match.diagnostico_origem,
                "Detalhes_Score":     match.detalhes_score
            })

    return pd.DataFrame(conciliados), pd.DataFrame(auditoria)


def _formatar_linhas(df: pd.DataFrame, indices: list) -> str:
    """Formata os números de linha Excel de um conjunto de índices."""
    partes = []
    for indice in indices:
        if indice in df.index:
            linha = (df.at[indice, "_linha_excel"]
                     if "_linha_excel" in df.columns else indice + 2)
            partes.append(str(linha))
    return ", ".join(partes)


def _formatar_textos(df: pd.DataFrame, indices: list, coluna: str | None) -> str:
    if not coluna or coluna not in df.columns:
        return ""
    textos = []
    for indice in indices:
        if indice in df.index:
            valor = df.at[indice, coluna]
            if pd.notna(valor):
                textos.append(str(valor))
    return " | ".join(textos)


def _rejeitados_para_df(
    rejeitados: list[dict],
    df_razao: pd.DataFrame,
    df_extrato: pd.DataFrame,
    config,
) -> pd.DataFrame:
    """
    Converte os candidatos que não passaram no gate de confiança em uma
    tabela legível para o analista. Esta é a semente da futura aba de
    sugestões enriquecida pelos agentes de IA.
    """
    linhas = []
    for r in rejeitados:
        idx_razao = r.get("indices_origem", [])
        idx_extrato = r.get("indices_alvo", [])
        linhas.append({
            "Fase": r.get("fase"),
            "Tipo_Sugerido": r.get("tipo_match"),
            "Linhas_Razao": _formatar_linhas(df_razao, idx_razao),
            "Linhas_Extrato": _formatar_linhas(df_extrato, idx_extrato),
            "Qtd_Razao": len(idx_razao),
            "Qtd_Extrato": len(idx_extrato),
            "Soma_Razao": r.get("valor_origem"),
            "Soma_Extrato": r.get("valor_alvo"),
            "Diferenca": r.get("diferenca"),
            "Score": r.get("score"),
            "Confianca_Operacional": r.get("confianca_operacional"),
            "Margem": r.get("margem"),
            "Nivel": r.get("nivel"),
            "Motivos_Nao_Aceite": " | ".join(r.get("motivos", [])),
            "Texto_Razao": _formatar_textos(
                df_razao, idx_razao,
                getattr(config, "coluna_texto_razao_orig", None)),
            "Texto_Extrato": _formatar_textos(
                df_extrato, idx_extrato,
                getattr(config, "coluna_texto_extrato_orig", None)),
            "Status": "Aguardando revisão",
        })
    return pd.DataFrame(linhas)


def _sugestoes_para_df(
    sugestoes: list,
    df_razao: pd.DataFrame,
    df_extrato: pd.DataFrame,
    config,
    decisoes: dict | None = None,
) -> pd.DataFrame:
    """
    Converte as sugestões do residual em uma tabela pronta para o analista.

    A aba mistura o ranking determinístico, o parecer do agente decisor
    (colunas `*_IA`) e, quando existem decisões humanas persistidas
    (`decisoes`), o status da revisão com analista, comentário e ajuste.
    Nenhuma linha representa um match aceito pelo motor.
    """
    from conciliacao.review.store import (
        chave_sugestao,
        exibir_status,
        linhas_de,
    )

    linhas = []
    for sugestao in sugestoes or []:
        idx_razao = list(getattr(sugestao, "indices_origem", []) or [])
        idx_extrato = list(getattr(sugestao, "indices_alvo", []) or [])
        tipo = getattr(sugestao, "tipo", None)
        linhas_razao = linhas_de(df_razao, idx_razao)
        linhas_extrato = linhas_de(df_extrato, idx_extrato)

        # Identidade estável usada pela fila de revisão (Etapa 4).
        chave = chave_sugestao(tipo, linhas_razao, linhas_extrato)
        registro = (decisoes or {}).get(chave)
        if registro is None:
            status, analista, comentario = "Aguardando revisão", "", ""
            decidido_em, ajuste = "", ""
        else:
            status = exibir_status(registro.status)
            analista = registro.analista or ""
            comentario = registro.comentario or ""
            decidido_em = registro.decidido_em or ""
            ajuste = json.dumps(
                registro.ajuste, ensure_ascii=False, sort_keys=True,
                default=str) if registro.ajuste else ""

        linhas.append({
            "Ranking": getattr(sugestao, "ranking", 0),
            "Ranking_Origem": getattr(sugestao, "ranking_origem", "REGRA"),
            "Chave": chave,
            "Tipo_Sugerido": getattr(tipo, "value", tipo),
            "Origem_Sugestao": getattr(sugestao, "origem", ""),
            "Fase": getattr(sugestao, "fase", 0),
            "Linhas_Razao": _formatar_linhas(df_razao, idx_razao),
            "Linhas_Extrato": _formatar_linhas(df_extrato, idx_extrato),
            "Qtd_Razao": len(idx_razao),
            "Qtd_Extrato": len(idx_extrato),
            "Soma_Razao": getattr(sugestao, "valor_origem", None),
            "Soma_Extrato": getattr(sugestao, "valor_alvo", None),
            "Diferenca": getattr(sugestao, "diferenca", None),
            "Score": getattr(sugestao, "score", None),
            "Confianca_Operacional": getattr(
                sugestao, "confianca_operacional", None),
            "Margem": getattr(sugestao, "margem", None),
            "Nivel": getattr(sugestao, "nivel", ""),
            "Motivos": " | ".join(getattr(sugestao, "motivos", []) or []),
            "Texto_Razao": _formatar_textos(
                df_razao, idx_razao,
                getattr(config, "coluna_texto_razao_orig", None)),
            "Texto_Extrato": _formatar_textos(
                df_extrato, idx_extrato,
                getattr(config, "coluna_texto_extrato_orig", None)),
            "Prioridade_IA": getattr(sugestao, "prioridade_ia", None),
            "Recomendacao_IA": getattr(sugestao, "recomendacao_ia", ""),
            "Nivel_Risco_IA": getattr(sugestao, "nivel_risco_ia", ""),
            "Justificativa_IA": getattr(sugestao, "justificativa_ia", ""),
            "Confianca_IA": getattr(sugestao, "confianca_ia", 0.0),
            "Status": status,
            "Analista": analista,
            "Comentario": comentario,
            "Decidido_Em": decidido_em,
            "Ajuste": ajuste,
        })
    return pd.DataFrame(linhas)


def _estatisticas_ia_para_df(estatisticas) -> pd.DataFrame:
    """
    Converte a telemetria dos agentes de IA em uma tabela Campo/Valor.

    Aceita um dict (um agente) ou uma lista de dicts (vários agentes,
    previsto para as etapas seguintes). A tabela Campo/Valor foi escolhida
    em vez de uma linha por agente porque os agentes têm métricas
    diferentes e a aba precisa continuar legível quando a coluna muda.
    """
    if not estatisticas:
        return pd.DataFrame()

    registros = estatisticas if isinstance(estatisticas, list) else [estatisticas]
    linhas = []
    for agente in registros:
        if not isinstance(agente, dict):
            continue
        nome = agente.get("agente", "agente")
        for campo, valor in agente.items():
            linhas.append({
                "Agente": nome,
                "Campo": campo,
                "Valor": valor,
            })
    return pd.DataFrame(linhas)


def _metadados_para_df(resultado) -> pd.DataFrame:
    """
    Monta a aba de metadados de execução: parâmetros usados, hash dos
    arquivos de entrada e timestamps. Essencial para auditoria — sem isso,
    não há como saber com quais parâmetros um resultado antigo foi gerado,
    nem se os arquivos de entrada mudaram desde então.
    """
    cfg = resultado.config
    linhas = [
        {"Campo": "Timestamp Início",          "Valor": resultado.timestamp_inicio},
        {"Campo": "Timestamp Fim",              "Valor": resultado.timestamp_fim},
        {"Campo": "Arquivo Razão",              "Valor": getattr(cfg, "arquivo_razao", "")},
        {"Campo": "Hash MD5 Razão",             "Valor": resultado.hash_razao},
        {"Campo": "Arquivo Extrato",            "Valor": getattr(cfg, "arquivo_extrato", "")},
        {"Campo": "Hash MD5 Extrato",           "Valor": resultado.hash_extrato},
        {"Campo": "Tolerância (R$)",            "Valor": getattr(cfg, "tolerancia", "")},
        {"Campo": "Janela Temporal (dias)",     "Valor": getattr(cfg, "janela_dias", "")},
        {"Campo": "Máx. Candidatos (1:N)",      "Valor": getattr(cfg, "max_candidatos", "")},
        {"Campo": "Máx. Elementos (N:M)",       "Valor": getattr(cfg, "max_elementos_nm", "")},
        {"Campo": "Eliminar Anulados",          "Valor": getattr(cfg, "eliminar_anulados", "")},
        {"Campo": "Período de Anulação",        "Valor": getattr(cfg, "periodo_anulacao", "")},
        {"Campo": "Executar N:M",                "Valor": getattr(cfg, "executar_nm", "")},
        {"Campo": "Auto-aceite 1:1",             "Valor": getattr(cfg, "auto_aceite_11", "")},
        {"Campo": "Score mínimo 1:1",            "Valor": getattr(cfg, "score_min_11", "")},
        {"Campo": "Margem mínima 1:1",           "Valor": getattr(cfg, "margem_min_11", "")},
        {"Campo": "Auto-aceite 1:N",             "Valor": getattr(cfg, "auto_aceite_1n", "")},
        {"Campo": "Score mínimo 1:N",            "Valor": getattr(cfg, "score_min_1n", "")},
        {"Campo": "Margem mínima 1:N",           "Valor": getattr(cfg, "margem_min_1n", "")},
        {"Campo": "Máx. Itens no auto-aceite 1:N", "Valor": getattr(cfg, "max_itens_1n_auto", "")},
        {"Campo": "Modo de IA",                   "Valor": getattr(cfg, "ia_modo", "off")},
        {"Campo": "Provedor de IA",               "Valor": getattr(cfg, "ia_provedor", "")},
        {"Campo": "Modelo de IA",                 "Valor": getattr(cfg, "ia_modelo", "") or "(padrão do provedor)"},
        {"Campo": "Redigir Dados Sensíveis",      "Valor": getattr(cfg, "ia_redigir_dados", "")},
        {"Campo": "Confiança Mínima da IA",       "Valor": getattr(cfg, "ia_confianca_min_classificacao", "")},
        {"Campo": "Auditar Matches (IA)",         "Valor": getattr(cfg, "ia_auditar_matches", "")},
        {"Campo": "Máx. Matches Auditados por IA", "Valor": getattr(cfg, "ia_auditoria_max_matches", "")},
        {"Campo": "Confiança Mínima do Diagnóstico", "Valor": getattr(cfg, "ia_confianca_min_diagnostico", "")},
        {"Campo": "Sugerir Residual",             "Valor": getattr(cfg, "sugerir_residual", "")},
        {"Campo": "Sugerir N:M",                  "Valor": getattr(cfg, "sugerir_nm", "")},
        {"Campo": "Máx. Sugestões por Item",      "Valor": getattr(cfg, "max_sugestoes_por_item", "")},
        {"Campo": "Máx. Sugestões por Execução",  "Valor": getattr(cfg, "max_sugestoes_por_execucao", "")},
        {"Campo": "Máx. Grupos N:M Sugeridos",    "Valor": getattr(cfg, "max_grupos_nm", "")},
        {"Campo": "Escopo do Decisor (IA)",       "Valor": getattr(cfg, "ia_sugestoes_escopo", "")},
        {"Campo": "Máx. Sugestões Enviadas à IA", "Valor": getattr(cfg, "ia_sugestoes_max", "")},
        {"Campo": "Confiança Mínima do Decisor",  "Valor": getattr(cfg, "ia_confianca_min_decisao", "")},
        {"Campo": "Total de Avisos de Auditoria", "Valor": len(resultado.avisos)},
        {"Campo": "Total de Candidatos Não Aceitos", "Valor": len(resultado.candidatos_rejeitados)},
        {"Campo": "Total de Sugestões",           "Valor": len(getattr(resultado, "sugestoes", []) or [])},
        {"Campo": "Banco da Fila de Revisão",     "Valor": getattr(cfg, "revisao_db", "") or "(desligado)"},
        {"Campo": "Status da Fila",               "Valor": (getattr(resultado, "estatisticas_revisao", None) or {}).get("status", "")},
        {"Campo": "Sugestões na Fila",            "Valor": (getattr(resultado, "estatisticas_revisao", None) or {}).get("total_fila", "")},
        {"Campo": "Revisões Pendentes",           "Valor": (getattr(resultado, "estatisticas_revisao", None) or {}).get("pendentes", "")},
        {"Campo": "Revisões Decididas",           "Valor": (getattr(resultado, "estatisticas_revisao", None) or {}).get("decididas", "")},
    ]
    return pd.DataFrame(linhas)


def exportar_excel(
    resultado,
    df_razao_original:   pd.DataFrame | None = None,
    df_extrato_original: pd.DataFrame | None = None,
    caminho_saida: str | Path = "Resultado_Conciliacao.xlsx",
) -> None:
    """
    Exporta o resultado da conciliação para Excel com múltiplas abas.

    Args:
        df_razao_original / df_extrato_original: se omitidos, reaproveita
            os DataFrames já normalizados pelo próprio pipeline
            (`resultado.df_razao_normalizado` / `df_extrato_normalizado`),
            evitando reler os arquivos do disco. Mantido como parâmetro
            explícito por compatibilidade com chamadores existentes.
    """
    caminho_saida = Path(caminho_saida)
    logger.info(f"Exportando resultados para '{caminho_saida}'...")

    if df_razao_original is None:
        df_razao_original = getattr(resultado, "df_razao_normalizado", None)
    if df_extrato_original is None:
        df_extrato_original = getattr(resultado, "df_extrato_normalizado", None)
    if df_razao_original is None or df_extrato_original is None:
        raise ValueError(
            "df_razao_original/df_extrato_original não foram informados e o "
            "objeto 'resultado' não possui os DataFrames normalizados "
            "(execute o pipeline com a versão atual de PipelineConciliacao)."
        )

    df_conciliados, df_auditoria = _matches_para_df(
        resultado.matches, df_razao_original, df_extrato_original
    )

    df_resumo = pd.DataFrame([
        {
            "Fase":              rel.fase,
            "Descricao":         rel.descricao,
            "Total_Origem":      rel.total_origem,
            "Total_Alvo":        rel.total_alvo,
            "Conciliados":       rel.conciliados_origem,
            "Taxa_%":            round(rel.taxa_conciliacao_origem, 1),
            "Matches_1_1":       rel.matches_11,
            "Matches_1_N":       rel.matches_1n,
            "Matches_N_M":       rel.matches_nm,
            "Tempo_seg":         rel.tempo_segundos,
        }
        for rel in resultado.relatorios
    ])

    with pd.ExcelWriter(caminho_saida, engine="openpyxl") as writer:
        if getattr(resultado, "config", None) is not None:
            _metadados_para_df(resultado).to_excel(writer, sheet_name="Metadados_Execucao", index=False)

        if not df_resumo.empty:
            df_resumo.to_excel(writer, sheet_name="Resumo_Execucao", index=False)
        if not df_conciliados.empty:
            df_conciliados.to_excel(writer, sheet_name="Conciliados", index=False)
        if not df_auditoria.empty:
            df_auditoria.to_excel(writer, sheet_name="Auditoria_Detalhada", index=False)
        if not resultado.df_anulados_razao.empty:
            resultado.df_anulados_razao.to_excel(writer, sheet_name="Anulados_Razao", index=False)
        if not resultado.df_anulados_extrato.empty:
            resultado.df_anulados_extrato.to_excel(writer, sheet_name="Anulados_Extrato", index=False)

        resultado.df_razao_pendente.to_excel(writer, sheet_name="Razao_Pendente", index=False)
        resultado.df_extrato_pendente.to_excel(writer, sheet_name="Extrato_Pendente", index=False)

        rejeitados = getattr(resultado, "candidatos_rejeitados", None)
        if rejeitados:
            df_rejeitados = _rejeitados_para_df(
                rejeitados, df_razao_original, df_extrato_original,
                getattr(resultado, "config", None))
            df_rejeitados.to_excel(
                writer, sheet_name="Sugestoes_Preliminares", index=False)

        sugestoes = getattr(resultado, "sugestoes", None)
        if sugestoes:
            df_sugestoes = _sugestoes_para_df(
                sugestoes, df_razao_original, df_extrato_original,
                getattr(resultado, "config", None),
                decisoes=getattr(resultado, "decisoes_revisao", None),
            )
            df_sugestoes.to_excel(
                writer, sheet_name="Sugestoes_Analista", index=False)

        avisos = getattr(resultado, "avisos", None)
        if avisos:
            pd.DataFrame({"Aviso_Auditoria": avisos}).to_excel(
                writer, sheet_name="Avisos_Auditoria", index=False)

        estatisticas_agentes = [
            est for est in (
                getattr(resultado, "estatisticas_ia", None),
                getattr(resultado, "estatisticas_auditoria", None),
                getattr(resultado, "estatisticas_decisor", None),
            ) if est
        ]
        df_agentes = _estatisticas_ia_para_df(estatisticas_agentes)
        if not df_agentes.empty:
            df_agentes.to_excel(writer, sheet_name="Agentes_IA", index=False)

    logger.info(f"Arquivo gerado: {caminho_saida.resolve()}")
