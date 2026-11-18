"""
Orquestrador do pipeline de conciliação.

Implementa o padrão Pipeline: cada fase é um estágio independente
que recebe os pendentes da fase anterior e retorna os novos pendentes.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

import pandas as pd
import numpy as np

from conciliacao.config import ConciliacaoConfig
from conciliacao.core.exceptions import ConciliacaoCancelada, verificar_cancelamento
from conciliacao.core.models import RelatorioPorFase, ResultadoMatch, TipoMatch
from conciliacao.matchers.composite import CompositeMatcher
from conciliacao.matchers.nm_matcher import NMMatcher
from conciliacao.core.utils.global_optimizer import resolver_conflitos_globais
from conciliacao.preprocessing.annulment import eliminar_lancamentos_anulados
from conciliacao.preprocessing.loader import calcular_hash_arquivo, carregar_e_normalizar
from conciliacao.preprocessing.classifier import classificar_lancamentos

logger = logging.getLogger(__name__)


@dataclass
class ResultadoFinal:
    matches:                list[ResultadoMatch]
    df_razao_pendente:      pd.DataFrame
    df_extrato_pendente:    pd.DataFrame
    df_anulados_razao:      pd.DataFrame
    df_anulados_extrato:    pd.DataFrame
    relatorios:             list[RelatorioPorFase]

    # ── Dados para auditoria/exportação ──────────────────────────────────
    # DataFrames já carregados e normalizados pelo pipeline, expostos aqui
    # para que a camada de exportação NÃO precise reler os arquivos do
    # disco. Isso evita I/O duplicado e o risco de o arquivo de origem
    # mudar (ou ficar indisponível) entre a execução e a exportação.
    df_razao_normalizado:   pd.DataFrame = field(default_factory=pd.DataFrame)
    df_extrato_normalizado: pd.DataFrame = field(default_factory=pd.DataFrame)

    # ── Avisos de auditoria coletados de todos os matchers ───────────────
    # Ex.: truncamento de candidatos, redução por estouro combinatório.
    # Cada item já vem com a fase de origem prefixada.
    avisos:                 list[str] = field(default_factory=list)

    # ── Candidatos que não passaram no gate de confiança ─────────────────
    # Cada item descreve um match plausível (1:1, 1:N ou N:1) que foi
    # deliberadamente deixado pendente para revisão humana/IA.
    candidatos_rejeitados:  list[dict] = field(default_factory=list)

    # ── Telemetria dos agentes de IA ─────────────────────────────────────
    # Modo, provedor/modelo, chamadas, cache hits, tokens e erros. Fica
    # vazio quando a camada de IA está desligada (`ia_modo="off"`).
    estatisticas_ia:        dict = field(default_factory=dict)
    estatisticas_auditoria: dict = field(default_factory=dict)
    estatisticas_sugestoes: dict = field(default_factory=dict)
    estatisticas_decisor:   dict = field(default_factory=dict)
    estatisticas_revisao:   dict = field(default_factory=dict)

    # ── Sugestões para o residual (fila de revisão do analista) ──────────
    # Candidatos determinísticos (1:1, 1:N, N:1 e N:M limitado) para os
    # pendentes finais, incluindo os que o gate recusou. Nada aqui é
    # auto-conciliado; o agente decisor apenas ranqueia/explica.
    sugestoes:              list = field(default_factory=list)

    # ── Decisões humanas já registradas na fila (Etapa 4) ────────────────
    # Chave estável da sugestão -> registro da fila (status, analista,
    # comentário, ajuste). Preenchido quando `config.revisao_db` está
    # ativo; a exportação grava essas colunas em `Sugestoes_Analista`.
    decisoes_revisao:       dict = field(default_factory=dict)

    # ── Metadados para rastreabilidade ────────────────────────────────────
    config:                 ConciliacaoConfig | None = None
    hash_razao:             str = ""
    hash_extrato:           str = ""
    timestamp_inicio:       datetime | None = None
    timestamp_fim:          datetime | None = None


class PipelineConciliacao:
    """
    Orquestra todas as fases de conciliação em sequência.

    Fases:
      0. Carregamento e validação
      1. Eliminação de anulados (opcional)
      2. Conciliação exata 1:1
      3. Conciliação composta 1:N (razão → extrato)
      4. Conciliação inversa N:1 (extrato → razão)
      5. Conciliação N:M (Meet in the Middle)
    """

    def __init__(self, config: ConciliacaoConfig, cancel_event: threading.Event | None = None):
        self.config = config
        self.cancel_event = cancel_event
        self._matches_acumulados: list[ResultadoMatch] = []
        self._relatorios: list[RelatorioPorFase] = []
        self._avisos: list[str] = []
        self._rejeitados_acumulados: list[dict] = []
        self._estatisticas_ia: dict = {}
        self._provider = None

    def executar(self, aba_razao: str | None = None, aba_extrato: str | None = None) -> ResultadoFinal:
        cfg = self.config
        timestamp_inicio = datetime.now()

        # Fase 0: Carregamento
        logger.info("FASE 0: Carregamento")
        verificar_cancelamento(self.cancel_event)

        hash_razao   = calcular_hash_arquivo(cfg.arquivo_razao)
        hash_extrato = calcular_hash_arquivo(cfg.arquivo_extrato)

        # Mapeamento de colunas dinâmico: usamos os nomes REAIS das colunas
        # escolhidas pelo usuário (que podem ser diferentes de "Data"/"Valor").
        df_razao   = carregar_e_normalizar(cfg.arquivo_razao,   cfg.coluna_data_razao,   cfg.coluna_valor_razao,   aba=aba_razao)
        df_extrato = carregar_e_normalizar(cfg.arquivo_extrato, cfg.coluna_data_extrato, cfg.coluna_valor_extrato, aba=aba_extrato)
        
        # Normalizar nomes de colunas internas para o motor
        df_razao = df_razao.rename(columns={cfg.coluna_data_razao: "Data", cfg.coluna_valor_razao: "Valor"})
        df_extrato = df_extrato.rename(columns={cfg.coluna_data_extrato: "Data", cfg.coluna_valor_extrato: "Valor"})
        
        # Aplicar Classificação Automática
        df_razao   = classificar_lancamentos(df_razao, 'RAZAO', cfg.coluna_texto_razao_orig)
        df_extrato = classificar_lancamentos(df_extrato, 'EXTRATO', cfg.coluna_texto_extrato_orig)

        # Camada de IA (opcional): enriquece uma CÓPIA usada apenas para
        # auditoria/exportação. O matching continua usando a classificação
        # por regras — a IA nunca influencia quais lançamentos são casados.
        # Em `shadow` apenas registra colunas auxiliares; em `on` pode
        # substituir a classificação exibida. Qualquer falha (SDK ausente,
        # chave inválida, timeout) degrada para as regras.
        df_razao_ia, df_extrato_ia = self._executar_classificacao_ia(
            df_razao, df_extrato)

        # Guardamos os DataFrames tal como carregados
        df_razao_normalizado   = df_razao_ia.copy()
        df_extrato_normalizado = df_extrato_ia.copy()

        # Etapa 4: Aplicação de decisões prévias da revisão humana (aprovado/ajustado)
        df_razao, df_extrato = self._aplicar_decisoes_revisao(
            df_razao, df_extrato, hash_razao, hash_extrato
        )

        # --- PARALELIZAÇÃO POR PERÍODOS ---
        # Se n_threads > 1 e houver volume suficiente, dividimos a carga.
        # A estratégia é: processar cada ano/mês em paralelo e depois 
        # realizar uma fase final de "limpeza" para pendentes entre períodos.
        
        if cfg.n_threads > 1:
            logger.info(f"Executando conciliação paralela com {cfg.n_threads} threads...")
            resultado = self._executar_paralelo(df_razao, df_extrato, df_razao_normalizado, df_extrato_normalizado, hash_razao, hash_extrato, timestamp_inicio)
        else:
            logger.info("Executando conciliação sequencial...")
            resultado = self._executar_fases_sequenciais(
                df_razao, df_extrato, df_razao_normalizado, df_extrato_normalizado,
                hash_razao, hash_extrato, timestamp_inicio,
            )

        # Etapa 2: auditoria/diagnóstico dos matches já calculados. Roda
        # depois de todas as fases para ver o resultado consolidado (inclusive
        # no caminho paralelo) e nunca altera quais matches foram aceitos.
        self._executar_auditoria(resultado, df_razao, df_extrato)

        # Etapa 3: sugestões determinísticas para o residual + ranking do
        # agente decisor. Também não altera matches nem pendentes.
        self._executar_sugestoes(resultado, df_razao, df_extrato)

        # Etapa 4: persistência da fila de revisão humana. Grava as
        # sugestões em SQLite preservando as decisões já tomadas e traz de
        # volta o status de cada uma para a exportação. Também não altera
        # matches nem pendentes.
        self._persistir_revisao(resultado, df_razao, df_extrato)
        return resultado

    def _executar_classificacao_ia(
        self,
        df_razao: pd.DataFrame,
        df_extrato: pd.DataFrame,
    ) -> tuple[pd.DataFrame, pd.DataFrame]:
        """
        Executa o agente classificador sobre os DataFrames já classificados
        por regras. Retorna os DataFrames enriquecidos e registra avisos e
        telemetria em `self._estatisticas_ia`.

        A IA nunca é obrigatória: em `ia_modo="off"` nada acontece; em
        `shadow`/`on`, qualquer erro (SDK, credencial, rede, resposta
        inválida) mantém a classificação determinística e apenas gera aviso.
        """
        cfg = self.config

        if cfg.ia_modo == "off":
            self._estatisticas_ia = {
                "agente": "classificador",
                "modo": "off",
                "status": "desativado",
            }
            return df_razao, df_extrato

        # Import lazy: não pesa no caminho 100% determinístico e evita
        # importar SDKs opcionais quando a IA está desligada.
        from conciliacao.ai.agents.classifier import ClassifierAgent
        from conciliacao.ai.factory import criar_provider

        try:
            provider = criar_provider(cfg)
        except Exception as exc:
            self._avisos.append(
                f"[IA] Camada de IA indisponível "
                f"(provedor='{cfg.ia_provedor}', modo='{cfg.ia_modo}'): {exc}. "
                f"Seguindo com a classificação determinística por regras.")
            self._estatisticas_ia = {
                "agente": "classificador",
                "modo": cfg.ia_modo,
                "provedor": cfg.ia_provedor,
                "modelo": cfg.ia_modelo,
                "status": "indisponivel",
                "erro": str(exc),
            }
            return df_razao, df_extrato

        if provider is None:  # defensivo: factory só devolve None em `off`
            return df_razao, df_extrato

        self._provider = provider

        status = "ok"
        erro = ""
        agente = None
        try:
            agente = ClassifierAgent(provider, cfg)
            df_razao = agente.enriquecer(
                df_razao, "RAZAO", cfg.coluna_texto_razao_orig)
            df_extrato = agente.enriquecer(
                df_extrato, "EXTRATO", cfg.coluna_texto_extrato_orig)
        except Exception as exc:
            status = "erro"
            erro = str(exc)
            self._avisos.append(
                f"[IA] Falha inesperada no classificador: {exc}. "
                f"Mantendo a classificação determinística por regras.")

        estatisticas = dict(agente.estatisticas) if agente else {
            "agente": "classificador",
            "modo": cfg.ia_modo,
            "provedor": getattr(provider, "nome", cfg.ia_provedor),
            "modelo": getattr(provider, "modelo", cfg.ia_modelo),
            "chamadas": 0,
            "cache_hits": 0,
            "itens_avaliados": 0,
            "itens_reclassificados": 0,
            "tokens_entrada": 0,
            "tokens_saida": 0,
            "tempo_segundos": 0.0,
            "erros": 1,
            "custo_estimado_usd": 0.0,
        }
        estatisticas["status"] = status
        if erro:
            estatisticas["erro"] = erro
        self._estatisticas_ia = estatisticas

        if agente is not None:
            self._avisos.extend(agente.avisos)

        logger.info(
            "Classificador IA: modo=%s provedor=%s itens=%s reclassificados=%s "
            "cache_hits=%s erros=%s",
            cfg.ia_modo,
            getattr(provider, "nome", cfg.ia_provedor),
            estatisticas.get("itens_avaliados", 0),
            estatisticas.get("itens_reclassificados", 0),
            estatisticas.get("cache_hits", 0),
            estatisticas.get("erros", 0),
        )
        return df_razao, df_extrato

    def _executar_auditoria(
        self,
        resultado: ResultadoFinal,
        df_razao: pd.DataFrame,
        df_extrato: pd.DataFrame,
    ) -> None:
        """
        Preenche o diagnóstico de cada match. O parecer determinístico roda
        sempre (inclusive com `ia_modo="off"`); o parecer da IA é opcional e
        nunca altera a decisão do motor sobre o que foi conciliado.
        """
        from conciliacao.ai.agents.auditor import AuditorAgent

        cfg = self.config
        agente = None
        erro = ""
        try:
            agente = AuditorAgent(self._provider, cfg)
            agente.auditar(resultado.matches, df_razao, df_extrato)
        except Exception as exc:
            erro = str(exc)
            resultado.avisos.append(
                f"[IA] Falha inesperada no auditor: {exc}. "
                f"Preenchendo diagnóstico mínimo para não deixar a auditoria "
                f"em branco.")

        if agente is not None:
            estatisticas = dict(agente.estatisticas)
            if self._provider is None and cfg.ia_modo != "off":
                # A factory já falhou no classificador; não repetimos a
                # chamada nem o aviso, mas registramos que a IA estava
                # habilitada e ficou indisponível.
                estatisticas["modo"] = cfg.ia_modo
                estatisticas["status"] = "indisponivel"
            if erro:
                estatisticas["status"] = "erro"
                estatisticas["erro"] = erro
                estatisticas["erros"] = estatisticas.get("erros", 0) + 1
            resultado.avisos.extend(agente.avisos)
        else:
            # Garante que nenhum match fique sem parecer, mesmo se o agente
            # falhar antes de aplicar o diagnóstico determinístico.
            for match in resultado.matches:
                if match.diagnostico:
                    continue
                match.diagnostico = "Diagnóstico determinístico indisponível."
                match.nivel_risco = "medio"
                match.recomendacao = "revisar"
                match.justificativa = (
                    f"Não foi possível gerar o parecer automático: {erro}")
                match.fatores_risco = ["falha na geração do diagnóstico"]
                match.diagnostico_origem = "REGRA"
            estatisticas = {
                "agente": "auditor",
                "modo": cfg.ia_modo,
                "provedor": getattr(self._provider, "nome", cfg.ia_provedor),
                "modelo": getattr(self._provider, "modelo", cfg.ia_modelo),
                "status": "erro",
                "erro": erro,
                "erros": 1,
            }

        resultado.estatisticas_auditoria = estatisticas
        logger.info(
            "Auditor: status=%s matches=%s selecionados=%s chamadas=%s "
            "cache_hits=%s erros=%s custo_usd=%s",
            estatisticas.get("status"),
            len(resultado.matches),
            estatisticas.get("selecionados", 0),
            estatisticas.get("chamadas", 0),
            estatisticas.get("cache_hits", 0),
            estatisticas.get("erros", 0),
            estatisticas.get("custo_estimado_usd"),
        )

    def _executar_sugestoes(
        self,
        resultado: ResultadoFinal,
        df_razao: pd.DataFrame,
        df_extrato: pd.DataFrame,
    ) -> None:
        """
        Gera sugestões determinísticas para o residual e, opcionalmente,
        pede ao agente decisor que as ranqueie/explique. Nunca altera
        matches, pendentes ou anulados.
        """
        from conciliacao.ai.agents.decision import DecisionAgent
        from conciliacao.suggestions.generator import GeradorSugestoes

        cfg = self.config
        sugestoes: list = []
        gerador = None
        erro_gerador = ""

        try:
            gerador = GeradorSugestoes(cfg)
            sugestoes = gerador.gerar(
                resultado.df_razao_pendente,
                resultado.df_extrato_pendente,
                df_razao,
                df_extrato,
                resultado.candidatos_rejeitados,
            )
            resultado.avisos.extend(gerador.avisos)
            resultado.estatisticas_sugestoes = dict(gerador.estatisticas)
        except Exception as exc:
            erro_gerador = str(exc)
            resultado.avisos.append(
                f"[Sugestões] Falha inesperada ao gerar sugestões: {exc}. "
                f"A fila de revisão ficará vazia nesta execução.")
            resultado.estatisticas_sugestoes = {
                "sugestoes": 0,
                "status": "erro",
                "erro": erro_gerador,
            }

        agente = None
        erro_decisor = ""
        try:
            agente = DecisionAgent(self._provider, cfg)
            agente.decidir(sugestoes, df_razao, df_extrato)
        except Exception as exc:
            erro_decisor = str(exc)
            resultado.avisos.append(
                f"[IA] Falha inesperada no decisor: {exc}. Mantendo o "
                f"ranking determinístico das sugestões.")

        if agente is not None:
            estatisticas = dict(agente.estatisticas)
            if self._provider is None and cfg.ia_modo != "off":
                estatisticas["modo"] = cfg.ia_modo
                estatisticas["status"] = "indisponivel"
            if erro_decisor:
                estatisticas["status"] = "erro"
                estatisticas["erro"] = erro_decisor
                estatisticas["erros"] = estatisticas.get("erros", 0) + 1
            resultado.avisos.extend(agente.avisos)
        else:
            estatisticas = {
                "agente": "decisor",
                "modo": cfg.ia_modo,
                "provedor": getattr(self._provider, "nome", cfg.ia_provedor),
                "modelo": getattr(self._provider, "modelo", cfg.ia_modelo),
                "status": "erro",
                "erro": erro_decisor,
                "erros": 1,
            }

        resultado.sugestoes = sugestoes
        resultado.estatisticas_decisor = estatisticas
        logger.info(
            "Sugestões: total=%s gate=%s residual=%s | Decisor: status=%s "
            "selecionadas=%s chamadas=%s cache_hits=%s erros=%s custo_usd=%s",
            len(sugestoes),
            getattr(gerador, "estatisticas", {}).get(
                "candidatos_gate", 0) if gerador else 0,
            len(sugestoes) - (
                getattr(gerador, "estatisticas", {}).get(
                    "candidatos_gate", 0) if gerador else 0),
            estatisticas.get("status"),
            estatisticas.get("selecionadas", 0),
            estatisticas.get("chamadas", 0),
            estatisticas.get("cache_hits", 0),
            estatisticas.get("erros", 0),
            estatisticas.get("custo_estimado_usd"),
        )

    def _aplicar_decisoes_revisao(
        self,
        df_razao: pd.DataFrame,
        df_extrato: pd.DataFrame,
        hash_razao: str,
        hash_extrato: str,
    ) -> tuple[pd.DataFrame, pd.DataFrame]:
        """
        Etapa 4: aplica decisões humanas prévias ('aprovado' e 'ajustado')
        como matches legítimos no motor (Fase 0).

        Isso fecha o ciclo Human-in-the-Loop: lançamentos que o analista
        aprovou na fila de revisão são travados como conciliados antes de
        qualquer algoritmo heurístico rodar. Os lançamentos envolvidos são
        removidos dos pendentes que seguem para as fases 1-5, evitando
        conflitos e garantindo que não reapareçam como sugestões.
        """
        cfg = self.config
        if not getattr(cfg, "aplicar_decisoes_revisao", True):
            return df_razao, df_extrato

        caminho_db = (getattr(cfg, "revisao_db", "") or "").strip()
        if not caminho_db or not Path(caminho_db).exists():
            return df_razao, df_extrato

        from conciliacao.review import FilaRevisao
        from conciliacao.review.store import _normalizar_linhas

        try:
            with FilaRevisao(caminho_db, hash_razao=hash_razao, hash_extrato=hash_extrato) as fila:
                decididas = fila.decididas()
        except Exception as exc:
            self._avisos.append(
                f"[Revisão] Falha ao ler decisões prévias de '{caminho_db}': {exc}. "
                "A conciliação prosseguirá sem aplicar decisões humanas prévias."
            )
            logger.warning("Falha ao ler decisões prévias da fila: %s", exc)
            return df_razao, df_extrato

        if not decididas:
            return df_razao, df_extrato

        # Mapeamento de _linha_excel para índice interno do DataFrame
        map_linha_r: dict[int, int] = {}
        if "_linha_excel" in df_razao.columns:
            for idx, row in df_razao.iterrows():
                try:
                    map_linha_r[int(row["_linha_excel"])] = idx
                except (TypeError, ValueError):
                    pass
        else:
            map_linha_r = {idx + 2: idx for idx in df_razao.index}

        map_linha_e: dict[int, int] = {}
        if "_linha_excel" in df_extrato.columns:
            for idx, row in df_extrato.iterrows():
                try:
                    map_linha_e[int(row["_linha_excel"])] = idx
                except (TypeError, ValueError):
                    pass
        else:
            map_linha_e = {idx + 2: idx for idx in df_extrato.index}

        indices_utilizados_r: set[int] = set()
        indices_utilizados_e: set[int] = set()
        matches_revisao: list[ResultadoMatch] = []
        tempo_inicio_rev = time.time()

        def _obter_linha_excel(df: pd.DataFrame, idx: int) -> int:
            if "_linha_excel" in df.columns and idx in df.index:
                try:
                    return int(df.at[idx, "_linha_excel"])
                except (TypeError, ValueError):
                    pass
            return idx + 2

        for reg in decididas:
            if reg.status not in ("aprovado", "ajustado"):
                continue

            # Determina as linhas (com suporte a ajuste se status == ajustado)
            linhas_r: list[int] | None = None
            linhas_e: list[int] | None = None

            if reg.status == "ajustado" and isinstance(reg.ajuste, dict):
                if "linhas_razao" in reg.ajuste:
                    linhas_r = _normalizar_linhas(reg.ajuste["linhas_razao"])
                elif "indices_origem" in reg.ajuste:
                    linhas_r = sorted(set(
                        _obter_linha_excel(df_razao, i)
                        for i in reg.ajuste["indices_origem"]
                    ))
                if "linhas_extrato" in reg.ajuste:
                    linhas_e = _normalizar_linhas(reg.ajuste["linhas_extrato"])
                elif "indices_alvo" in reg.ajuste:
                    linhas_e = sorted(set(
                        _obter_linha_excel(df_extrato, i)
                        for i in reg.ajuste["indices_alvo"]
                    ))

            if linhas_r is None:
                linhas_r = _normalizar_linhas(reg.linhas_razao)
            if linhas_e is None:
                linhas_e = _normalizar_linhas(reg.linhas_extrato)

            if not linhas_r or not linhas_e:
                continue

            # Verifica se todas as linhas existem nos DataFrames atuais
            faltantes_r = [l for l in linhas_r if l not in map_linha_r]
            faltantes_e = [l for l in linhas_e if l not in map_linha_e]
            if faltantes_r or faltantes_e:
                self._avisos.append(
                    f"[Revisão] Sugestão prévia '{reg.chave}' ({reg.status}): "
                    f"linhas ausentes no arquivo atual (Razão: {faltantes_r}, Extrato: {faltantes_e}). "
                    "Decisão ignorada."
                )
                continue

            idx_r = [map_linha_r[l] for l in linhas_r]
            idx_e = [map_linha_e[l] for l in linhas_e]

            # Detecção de conflito/colisão entre decisões aprovadas
            conflito_r = [i for i in idx_r if i in indices_utilizados_r]
            conflito_e = [i for i in idx_e if i in indices_utilizados_e]
            if conflito_r or conflito_e:
                self._avisos.append(
                    f"[Revisão] Conflito de decisão: a sugestão '{reg.chave}' ({reg.status}) "
                    f"compartilha lançamentos já conciliados por outra decisão aprovada. Decisão ignorada."
                )
                continue

            val_origem = float(df_razao.loc[idx_r, "Valor"].sum())
            val_alvo = float(df_extrato.loc[idx_e, "Valor"].sum())
            diff = round(abs(val_origem - val_alvo), 2)

            # Define TipoMatch
            tipo_match = None
            for tm in TipoMatch:
                if tm.value == reg.tipo:
                    tipo_match = tm
                    break
            if tipo_match is None:
                if len(idx_r) == 1 and len(idx_e) == 1:
                    tipo_match = TipoMatch.UM_PARA_UM
                elif len(idx_r) == 1 and len(idx_e) > 1:
                    tipo_match = TipoMatch.UM_PARA_N
                elif len(idx_r) > 1 and len(idx_e) == 1:
                    tipo_match = TipoMatch.N_PARA_UM
                else:
                    tipo_match = TipoMatch.N_PARA_M

            status_rotulo = "Ajustado" if reg.status == "ajustado" else "Aprovado"
            analista_rotulo = f" por {reg.analista}" if reg.analista else ""
            comentario_rotulo = f": {reg.comentario}" if reg.comentario else "."

            match = ResultadoMatch(
                indices_origem=idx_r,
                indices_alvo=idx_e,
                valor_origem=val_origem,
                valor_alvo=val_alvo,
                diferenca=diff,
                tipo_match=tipo_match,
                fase=0,
                score=float(reg.score or 100.0),
                detalhes_score=f"Revisão Humana ({status_rotulo}){analista_rotulo}",
                confianca_operacional=100.0,
                nivel_confianca="ALTA",
                diagnostico=f"{status_rotulo} pelo analista{analista_rotulo}",
                nivel_risco="baixo",
                recomendacao="aceitar",
                justificativa=f"Decisão humana registrada na fila de revisão{comentario_rotulo}",
                diagnostico_origem="REVISAO_HUMANA",
            )

            matches_revisao.append(match)
            indices_utilizados_r.update(idx_r)
            indices_utilizados_e.update(idx_e)

        if matches_revisao:
            self._matches_acumulados.extend(matches_revisao)
            rel = RelatorioPorFase(
                fase=0,
                descricao="Revisão Humana (Aprovados)",
                total_origem=len(df_razao),
                total_alvo=len(df_extrato),
                conciliados_origem=len(indices_utilizados_r),
                conciliados_alvo=len(indices_utilizados_e),
                matches_11=sum(1 for m in matches_revisao if m.tipo_match == TipoMatch.UM_PARA_UM),
                matches_1n=sum(1 for m in matches_revisao if m.tipo_match in (TipoMatch.UM_PARA_N, TipoMatch.N_PARA_UM)),
                matches_nm=sum(1 for m in matches_revisao if m.tipo_match == TipoMatch.N_PARA_M),
                tempo_segundos=round(time.time() - tempo_inicio_rev, 3),
            )
            self._relatorios.append(rel)

            df_razao = df_razao.drop(index=list(indices_utilizados_r)).copy()
            df_extrato = df_extrato.drop(index=list(indices_utilizados_e)).copy()
            logger.info(
                "FASE 0: Revisão Humana - %s matches prévios aplicados (%s linhas razão, %s linhas extrato)",
                len(matches_revisao), len(indices_utilizados_r), len(indices_utilizados_e),
            )

        return df_razao, df_extrato

    def _persistir_revisao(
        self,
        resultado: ResultadoFinal,
        df_razao: pd.DataFrame,
        df_extrato: pd.DataFrame,
    ) -> None:
        """
        Etapa 4: grava a fila de revisão humana em SQLite e traz de volta
        as decisões já registradas.

        Nunca altera matches, pendentes ou sugestões: só registra e lê a
        fila. Qualquer falha (caminho inválido, banco corrompido, permissão)
        vira aviso e a execução segue normalmente sem persistência.
        """
        cfg = self.config
        caminho = (getattr(cfg, "revisao_db", "") or "").strip()
        if not caminho:
            resultado.estatisticas_revisao = {"status": "desligado"}
            return

        from conciliacao.review import FilaRevisao

        try:
            with FilaRevisao(caminho) as fila:
                estatisticas = fila.sincronizar(
                    resultado, df_razao, df_extrato)
                resultado.decisoes_revisao = fila.decisoes()
        except Exception as exc:
            resultado.estatisticas_revisao = {
                "status": "erro",
                "arquivo_db": caminho,
                "erro": str(exc),
            }
            resultado.avisos.append(
                f"[Revisão] Falha ao gravar a fila em '{caminho}': {exc}. "
                f"A execução segue sem persistência das decisões humanas.")
            logger.warning("Falha ao persistir a fila de revisão: %s", exc)
            return

        resultado.estatisticas_revisao = estatisticas
        logger.info(
            "Fila de revisão: total=%s pendentes=%s decididas=%s "
            "fora_da_fila=%s db=%s",
            estatisticas.get("total_fila"),
            estatisticas.get("pendentes"),
            estatisticas.get("decididas"),
            estatisticas.get("fora_da_fila"),
            caminho,
        )

    def _executar_fases_sequenciais(
        self,
        df_razao: pd.DataFrame,
        df_extrato: pd.DataFrame,
        df_razao_normalizado: pd.DataFrame,
        df_extrato_normalizado: pd.DataFrame,
        hash_razao: str,
        hash_extrato: str,
        timestamp_inicio: datetime,
    ) -> ResultadoFinal:
        """
        Executa as fases 1-5 (anulação + conciliação) sobre DataFrames já
        carregados, normalizados e classificados. Extraído de `executar()`
        para que tanto o caminho sequencial quanto cada worker do caminho
        paralelo (`_executar_paralelo`) possam reutilizá-lo operando
        diretamente sobre DataFrames em memória — sem reler os arquivos
        do disco nem reprocessar o conjunto de dados inteiro por período.
        """
        cfg = self.config

        df_anulados_razao   = pd.DataFrame()
        df_anulados_extrato = pd.DataFrame()

        # Fase 1: Anulados
        if cfg.eliminar_anulados:
            logger.info("FASE 1: Eliminação de anulados")
            df_razao,   df_anulados_razao   = eliminar_lancamentos_anulados(
                df_razao,   periodo=cfg.periodo_anulacao, tolerancia=cfg.tolerancia)
            df_extrato, df_anulados_extrato = eliminar_lancamentos_anulados(
                df_extrato, periodo=cfg.periodo_anulacao, tolerancia=cfg.tolerancia)

        verificar_cancelamento(self.cancel_event)

        # Fase 2: Otimização Global 1:1
        logger.info("FASE 2: Otimização Global 1:1")
        df_razao_pend, df_extrato_pend = self._executar_fase_global(
            fase=2, descricao="Global 1:1",
            df_origem=df_razao, df_alvo=df_extrato
        )

        verificar_cancelamento(self.cancel_event)

        # Fase 3: Composta 1:N
        logger.info("FASE 3: Composta 1:N (Razão→Extrato)")
        df_razao_pend, df_extrato_pend = self._executar_fase(
            fase=3, descricao="Composta 1:N",
            matcher=CompositeMatcher(cfg.tolerancia, cfg.janela_dias, cfg.max_candidatos, config=cfg),
            df_origem=df_razao_pend, df_alvo=df_extrato_pend,
        )

        verificar_cancelamento(self.cancel_event)

        # Fase 4: Inversa N:1
        logger.info("FASE 4: Inversa N:1 (Extrato→Razão)")
        df_razao_pend, df_extrato_pend = self._executar_fase(
            fase=4, descricao="Inversa N:1",
            matcher=CompositeMatcher(cfg.tolerancia, cfg.janela_dias, cfg.max_candidatos, config=cfg),
            df_origem=df_extrato_pend, df_alvo=df_razao_pend,
            inverso=True,
        )

        verificar_cancelamento(self.cancel_event)

        # Fase 5: N:M (desativada por padrão; sugestões N:M passam a ser
        # tratadas pela fila de revisão humana/IA, nunca por auto-aceite).
        if cfg.executar_nm:
            logger.info("FASE 5: N:M (Meet in the Middle)")
            df_razao_pend, df_extrato_pend = self._executar_fase(
                fase=5, descricao="N:M",
                matcher=NMMatcher(cfg.tolerancia, cfg.janela_dias, cfg.max_elementos_nm, config=cfg),
                df_origem=df_razao_pend, df_alvo=df_extrato_pend,
            )
        else:
            logger.info("FASE 5: N:M desativada por configuração (executar_nm=False)")

        # Limpeza
        for df in (df_razao_pend, df_extrato_pend):
            df.drop(columns=[c for c in ["_abs","_usado","_duplicata"]
                              if c in df.columns], inplace=True, errors="ignore")

        df_razao_pend["Status"]   = "Pendente"
        df_extrato_pend["Status"] = "Pendente"

        self._logar_resumo(df_razao_pend, df_extrato_pend)

        return ResultadoFinal(
            matches=self._matches_acumulados,
            df_razao_pendente=df_razao_pend,
            df_extrato_pendente=df_extrato_pend,
            df_anulados_razao=df_anulados_razao,
            df_anulados_extrato=df_anulados_extrato,
            relatorios=self._relatorios,
            df_razao_normalizado=df_razao_normalizado,
            df_extrato_normalizado=df_extrato_normalizado,
            avisos=self._avisos,
            candidatos_rejeitados=self._rejeitados_acumulados,
            estatisticas_ia=self._estatisticas_ia,
            config=cfg,
            hash_razao=hash_razao,
            hash_extrato=hash_extrato,
            timestamp_inicio=timestamp_inicio,
            timestamp_fim=datetime.now(),
        )

    def _ordenar_por_restricao(self, df: pd.DataFrame, df_alvo: pd.DataFrame) -> pd.DataFrame:
        """
        Ordena o DataFrame de origem priorizando registros 'mais fáceis' ou 'mais restritivos'.
        """
        if df.empty or df_alvo.empty:
            return df
            
        contagem_valores = df_alvo["Valor"].abs().value_counts()
        
        def calcular_restricao(row):
            val_abs = abs(row["Valor"])
            # Score baixo = Mais raro = Mais restritivo
            return contagem_valores.get(val_abs, 999999)

        df = df.copy()
        df["_ordem_restricao"] = df.apply(calcular_restricao, axis=1)
        df = df.sort_values("_ordem_restricao").drop(columns=["_ordem_restricao"])
        return df

    def _executar_fase_global(self, fase, descricao, df_origem, df_alvo):
        """Executa a conciliação usando otimização global para evitar decisões gulosas."""
        inicio = time.time()
        cfg = self.config
        
        matches, orig_mask, alvo_mask, rejeitados = resolver_conflitos_globais(
            df_origem, df_alvo, cfg, cfg.janela_dias, cfg.tolerancia, fase
        )
        
        for m in matches:
            m.fase = fase

        self._rejeitados_acumulados.extend(rejeitados)
        self._matches_acumulados.extend(matches)
        tempo = time.time() - inicio
        
        rel = RelatorioPorFase(
            fase=fase, descricao=descricao,
            total_origem=len(df_origem), total_alvo=len(df_alvo),
            conciliados_origem=int(orig_mask.sum()),
            conciliados_alvo=int(alvo_mask.sum()),
            matches_11=len(matches),
            matches_1n=0,
            matches_nm=0,
            tempo_segundos=round(tempo, 2),
        )
        self._relatorios.append(rel)
        logger.info(f"  Fase {fase} (Global): {len(matches)} matches | {tempo:.1f}s")
        
        df_orig_pend = df_origem[~orig_mask].copy()
        df_alvo_pend = df_alvo[~alvo_mask].copy()
        return df_orig_pend, df_alvo_pend

    def _executar_fase(self, fase, descricao, matcher, df_origem, df_alvo,
                       inverso=False):
        inicio = time.time()
        
        # Ordenação Dinâmica: Priorizar lançamentos mais restritivos
        df_origem_ordenado = self._ordenar_por_restricao(df_origem, df_alvo)
        
        matches, orig_mask, alvo_mask = matcher.executar(
            df_origem_ordenado, df_alvo, fase, cancel_event=self.cancel_event)

        for aviso in matcher.avisos:
            self._avisos.append(f"[Fase {fase} - {descricao}] {aviso}")

        for rejeitado in getattr(matcher, "candidatos_rejeitados", []):
            rejeitado = dict(rejeitado)
            if inverso:
                # A fase inversa opera com extrato como origem e razão como
                # alvo. Os matches são destroçados abaixo; os candidatos
                # rejeitados precisam do mesmo tratamento para que a fila de
                # sugestões aponte para as linhas corretas.
                rejeitado["indices_origem"] = list(
                    rejeitado.get("indices_alvo") or [])
                rejeitado["indices_alvo"] = list(
                    rejeitado.get("indices_origem") or [])
                rejeitado["valor_origem"] = rejeitado.get("valor_alvo", 0.0)
                rejeitado["valor_alvo"] = rejeitado.get("valor_origem", 0.0)
                rejeitado["diferenca"] = -float(
                    rejeitado.get("diferenca") or 0.0)
                tipo = rejeitado.get("tipo_match")
                if tipo == TipoMatch.UM_PARA_N.value:
                    rejeitado["tipo_match"] = TipoMatch.N_PARA_UM.value
                elif tipo == TipoMatch.N_PARA_UM.value:
                    rejeitado["tipo_match"] = TipoMatch.UM_PARA_N.value
            self._rejeitados_acumulados.append(rejeitado)

        # FIX DA INVERSA: Destrocar Razão e Extrato para o exportador não ler as bases trocadas!
        if inverso:
            for m in matches:
                m.indices_origem, m.indices_alvo = m.indices_alvo, m.indices_origem
                m.valor_origem, m.valor_alvo = m.valor_alvo, m.valor_origem
                m.diferenca = -m.diferenca
                if m.tipo_match == TipoMatch.UM_PARA_N:
                    m.tipo_match = TipoMatch.N_PARA_UM
                elif m.tipo_match == TipoMatch.N_PARA_UM:
                    m.tipo_match = TipoMatch.UM_PARA_N

        for m in matches:
            m.fase = fase

        self._matches_acumulados.extend(matches)
        tempo = time.time() - inicio

        rel = RelatorioPorFase(
            fase=fase, descricao=descricao,
            total_origem=len(df_origem), total_alvo=len(df_alvo),
            conciliados_origem=int(orig_mask.sum()),
            conciliados_alvo=int(alvo_mask.sum()),
            matches_11=sum(1 for m in matches if m.tipo_match == TipoMatch.UM_PARA_UM),
            matches_1n=sum(1 for m in matches if m.tipo_match in (
                TipoMatch.UM_PARA_N, TipoMatch.N_PARA_UM)),
            matches_nm=sum(1 for m in matches if m.tipo_match == TipoMatch.N_PARA_M),
            tempo_segundos=round(tempo, 2),
        )
        self._relatorios.append(rel)
        logger.info(f"  Fase {fase}: {len(matches)} matches | {tempo:.1f}s")

        # FIX DO ÍNDICE: Remover ".reset_index(drop=True)" para preservar as posições originais!
        df_orig_pend = df_origem[~orig_mask].copy()
        df_alvo_pend = df_alvo[~alvo_mask].copy()

        return (df_alvo_pend, df_orig_pend) if inverso else (df_orig_pend, df_alvo_pend)

    def _executar_paralelo(self, df_razao, df_extrato, df_razao_norm, df_extrato_norm, h_razao, h_extrato, ts_inicio) -> ResultadoFinal:
        """
        Divide a conciliação por período (mês) e processa cada período em
        uma thread, operando diretamente sobre fatias já filtradas em
        memória (nunca relendo os arquivos do disco).

        Duas ressalvas importantes desse desenho:

        1. A fatia de EXTRATO de cada thread inclui uma margem de
           `janela_dias` além do período, para não perder candidatos perto
           da virada do mês. Isso faz com que threads de períodos vizinhos
           possam, em casos raros, conciliar de forma independente o mesmo
           lançamento de extrato. Resolvemos isso mantendo apenas a
           primeira ocorrência de cada índice original entre os matches
           retornados por todas as threads (ver bloco "Resolução de
           conflitos de borda" abaixo).
        2. Os pendentes finais são recalculados a partir do DataFrame
           normalizado COMPLETO (não das listas parciais de cada thread),
           subtraindo tudo que foi conciliado ou anulado. Isso garante que
           todo lançamento original apareça em exatamente um lugar
           (Conciliado, Anulado ou Pendente) — inclusive lançamentos cuja
           data caia fora da janela de todos os períodos processados, que
           antes eram silenciosamente descartados do relatório final.
        """
        cfg = self.config

        df_razao = df_razao.copy()
        df_razao["_grupo_par"] = df_razao["Data"].dt.to_period("M")
        periodos = sorted(df_razao["_grupo_par"].unique())

        def processar_periodo(periodo):
            logger.info(f"Thread: Processando período {periodo}")
            # Filtra dados do período (com margem da janela de dias para o alvo)
            data_inicio = pd.Timestamp(periodo.start_time) - pd.Timedelta(days=cfg.janela_dias)
            data_fim = pd.Timestamp(periodo.end_time) + pd.Timedelta(days=cfg.janela_dias)

            sub_razao = df_razao[df_razao["_grupo_par"] == periodo].drop(columns=["_grupo_par"]).copy()
            sub_extrato = df_extrato[(df_extrato["Data"] >= data_inicio) & (df_extrato["Data"] <= data_fim)].copy()

            # Sub-pipeline com instância própria: cada thread acumula seus
            # próprios matches/relatórios/avisos sem interferir nas demais.
            # Executamos as fases diretamente sobre os DataFrames já
            # filtrados em memória — sem reler os arquivos do disco e sem
            # reprocessar o conjunto de dados inteiro a cada período.
            # Cópia própria da configuração: cada worker tem n_threads=1
            # (evita recursão paralela) e o cancelamento é propagado. NUNCA
            # mutar o `cfg` compartilhado aqui — ele é lido pelo thread
            # principal enquanto o pool ainda está sendo criado.
            sub_pipeline = PipelineConciliacao(
                replace(cfg, n_threads=1),
                cancel_event=self.cancel_event,
            )

            res = sub_pipeline._executar_fases_sequenciais(
                sub_razao, sub_extrato, sub_razao, sub_extrato,
                h_razao, h_extrato, ts_inicio,
            )

            # Índices originais tratados como "anulados" por esta thread:
            # tudo que saiu de sub_razao/sub_extrato mas não virou match nem
            # ficou pendente.
            idx_matched_razao = {i for m in res.matches for i in m.indices_origem}
            idx_matched_extrato = {i for m in res.matches for i in m.indices_alvo}
            anulados_razao_idx = (set(sub_razao.index) - set(res.df_razao_pendente.index) - idx_matched_razao)
            anulados_extrato_idx = (set(sub_extrato.index) - set(res.df_extrato_pendente.index) - idx_matched_extrato)

            return res, anulados_razao_idx, anulados_extrato_idx

        resultados = []
        with ThreadPoolExecutor(max_workers=cfg.n_threads) as executor:
            futures = {executor.submit(processar_periodo, p): p for p in periodos}
            for future in as_completed(futures):
                resultados.append(future.result())

        matches_brutos: list[ResultadoMatch] = []
        relatorios_globais: list[RelatorioPorFase] = []
        avisos_globais: list[str] = []
        rejeitados_brutos: list[dict] = []
        anulados_razao_idx: set = set()
        anulados_extrato_idx: set = set()
        anulados_razao_partes = []
        anulados_extrato_partes = []

        for res, an_razao_idx, an_extrato_idx in resultados:
            matches_brutos.extend(res.matches)
            relatorios_globais.extend(res.relatorios)
            avisos_globais.extend(res.avisos)
            rejeitados_brutos.extend(res.candidatos_rejeitados)
            anulados_razao_idx |= an_razao_idx
            anulados_extrato_idx |= an_extrato_idx
            if not res.df_anulados_razao.empty:
                anulados_razao_partes.append(res.df_anulados_razao)
            if not res.df_anulados_extrato.empty:
                anulados_extrato_partes.append(res.df_anulados_extrato)

        # --- Resolução de conflitos de borda entre períodos vizinhos ---
        matches_finais: list[ResultadoMatch] = list(self._matches_acumulados)
        usados_razao: set = {i for m in self._matches_acumulados for i in m.indices_origem}
        usados_extrato: set = {i for m in self._matches_acumulados for i in m.indices_alvo}
        relatorios_globais = list(self._relatorios) + relatorios_globais
        avisos_globais = list(self._avisos) + avisos_globais
        n_conflitos = 0
        for m in matches_brutos:
            conflito = (any(i in usados_razao for i in m.indices_origem) or
                        any(i in usados_extrato for i in m.indices_alvo))
            if conflito:
                n_conflitos += 1
                continue
            usados_razao.update(m.indices_origem)
            usados_extrato.update(m.indices_alvo)
            matches_finais.append(m)

        if n_conflitos:
            avisos_globais.append(
                f"[Paralelo] {n_conflitos} match(es) conciliados de forma redundante "
                f"por threads de períodos vizinhos (sobreposição de janela_dias na "
                f"virada do mês) foram descartados; os lançamentos envolvidos "
                f"permanecem pendentes para reavaliação."
            )

        # --- Pendentes finais: DataFrame completo menos conciliados/anulados ---
        # Garante que nenhum lançamento seja perdido, mesmo que sua data caia
        # fora da janela de todos os períodos processados.
        df_razao_pend = df_razao_norm[~df_razao_norm.index.isin(usados_razao | anulados_razao_idx)].copy()
        df_extrato_pend = df_extrato_norm[~df_extrato_norm.index.isin(usados_extrato | anulados_extrato_idx)].copy()
        df_razao_pend["Status"] = "Pendente"
        df_extrato_pend["Status"] = "Pendente"

        df_anulados_razao = (pd.concat(anulados_razao_partes).drop_duplicates()
                              if anulados_razao_partes else pd.DataFrame())
        df_anulados_extrato = (pd.concat(anulados_extrato_partes).drop_duplicates()
                                if anulados_extrato_partes else pd.DataFrame())

        # Períodos vizinhos podem rejeitar o mesmo candidato de borda; evita
        # duplicar a sugestão na fila de revisão.
        rejeitados_unicos: list[dict] = []
        vistos: set = set()
        for rejeitado in rejeitados_brutos:
            chave = (
                rejeitado.get("fase"),
                tuple(rejeitado.get("indices_origem", [])),
                tuple(rejeitado.get("indices_alvo", [])),
            )
            if chave in vistos:
                continue
            vistos.add(chave)
            rejeitados_unicos.append(rejeitado)

        logger.info("=" * 50)
        logger.info("RESUMO FINAL (paralelo)")
        logger.info(f"  Total matches: {len(matches_finais)} (descartados por conflito de borda: {n_conflitos})")
        logger.info(f"  Razão pendente: {len(df_razao_pend)}")
        logger.info(f"  Extrato pendente: {len(df_extrato_pend)}")
        logger.info("=" * 50)

        return ResultadoFinal(
            matches=matches_finais,
            df_razao_pendente=df_razao_pend,
            df_extrato_pendente=df_extrato_pend,
            df_anulados_razao=df_anulados_razao,
            df_anulados_extrato=df_anulados_extrato,
            relatorios=relatorios_globais,
            df_razao_normalizado=df_razao_norm,
            df_extrato_normalizado=df_extrato_norm,
            avisos=avisos_globais,
            candidatos_rejeitados=rejeitados_unicos,
            estatisticas_ia=self._estatisticas_ia,
            config=cfg,
            hash_razao=h_razao,
            hash_extrato=h_extrato,
            timestamp_inicio=ts_inicio,
            timestamp_fim=datetime.now(),
        )

    def _logar_resumo(self, df_razao_pend, df_extrato_pend):
        logger.info("=" * 50)
        logger.info("RESUMO FINAL")
        for rel in self._relatorios:
            logger.info(f"  Fase {rel.fase} ({rel.descricao}): "
                        f"{rel.conciliados_origem} conciliados | {rel.tempo_segundos}s")
        logger.info(f"  Total matches: {len(self._matches_acumulados)}")
        logger.info(f"  Razão pendente: {len(df_razao_pend)}")
        logger.info(f"  Extrato pendente: {len(df_extrato_pend)}")
        if self._avisos:
            logger.warning(f"  Avisos de auditoria: {len(self._avisos)} (ver aba "
                            f"'Avisos_Auditoria' no relatório exportado)")
        logger.info("=" * 50)