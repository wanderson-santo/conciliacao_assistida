"""
Agente auditor de matches.

O motor determinístico calcula TODOS os fatos (valores, diferença, datas,
score, margem, cardinalidade, classificações). O auditor apenas interpreta
esses fatos e devolve um diagnóstico, um nível de risco e uma recomendação.

Duas camadas:

1. **Diagnóstico determinístico** — sempre executado, mesmo com IA desligada.
   Garante que `Diagnostico`, `Nivel_Risco` e `Recomendacao` nunca fiquem
   vazios no Excel.
2. **Parecer da IA** (opcional) — em `shadow` fica nas colunas `*_IA`; em
   `on` pode substituir o diagnóstico determinístico quando a confiança
   atingir o mínimo configurado.
"""

from __future__ import annotations

import json
import logging
import time

import numpy as np
import pandas as pd

from conciliacao.ai.base import LLMProvider
from conciliacao.ai.cache import CacheIA
from conciliacao.ai.cost import estimar_custo
from conciliacao.ai.errors import IARespostaInvalida
from conciliacao.ai.redaction import redigir_texto
from conciliacao.ai.schemas import (
    NIVEIS_RISCO,
    RECOMENDACOES,
    SCHEMA_DIAGNOSTICO_LOTE,
)
from conciliacao.config import ConciliacaoConfig
from conciliacao.core.models import ResultadoMatch

logger = logging.getLogger(__name__)

VERSAO_PROMPT_AUDITOR = "auditor-v1"

SISTEMA_AUDITOR = (
    "Você é um auditor de conciliação financeira. Recebe fatos já calculados "
    "pelo motor determinístico e NÃO deve refazer cálculos, somas ou escolher "
    "matches. Sua tarefa é interpretar os fatos, apontar riscos e recomendar "
    "aceitar, revisar ou rejeitar. Responda exclusivamente com JSON válido, "
    "sem markdown, usando apenas os valores permitidos no schema."
)

_LIMITE_TEXTO = 400


# ── Diagnóstico determinístico ────────────────────────────────────────────

def _valor_finito(valor) -> bool:
    try:
        return bool(np.isfinite(float(valor)))
    except (TypeError, ValueError):
        return False


def _texto(df: pd.DataFrame, indice, coluna: str | None) -> str:
    if not coluna or coluna not in df.columns or indice not in df.index:
        return ""
    valor = df.at[indice, coluna]
    if pd.isna(valor):
        return ""
    return str(valor)[: _LIMITE_TEXTO]


def _data(df: pd.DataFrame, indice) -> pd.Timestamp | None:
    if "Data" not in df.columns or indice not in df.index:
        return None
    valor = df.at[indice, "Data"]
    return None if pd.isna(valor) else pd.Timestamp(valor)


def _dias_entre(a, b) -> float:
    if a is None or b is None:
        return 0.0
    return abs((pd.Timestamp(a) - pd.Timestamp(b)).days)


def diagnosticar_deterministico(
    fatos: dict,
    config: ConciliacaoConfig,
) -> dict:
    """
    Produz um parecer a partir dos fatos, sem IA.

    As regras são deliberadamente conservadoras e explicáveis: cada fator
    que aumenta o risco entra na lista `fatores`.
    """
    fatores_alto: list[str] = []
    fatores_medio: list[str] = []

    # Limiares coerentes com o tipo de match: 1:N/N:1 usam os limites
    # próprios do auto-aceite composto; 1:1 usa os limites simples.
    composto = fatos.get("qtd_origem", 1) > 1 or fatos.get("qtd_alvo", 1) > 1
    score_min = config.score_min_1n if composto else config.score_min_11
    margem_min = config.margem_min_1n if composto else config.margem_min_11

    if not fatos.get("dentro_tolerancia", True):
        fatores_alto.append(
            f"diferença de R$ {fatos.get('diferenca', 0.0):.2f} acima da "
            f"tolerância de R$ {config.tolerancia:.2f}")
    elif not fatos.get("diferenca_exata", True):
        fatores_medio.append(
            f"diferença residual de R$ {fatos.get('diferenca', 0.0):.2f}")

    if fatos.get("nivel_confianca") == "baixo":
        fatores_alto.append("confiança operacional classificada como baixa")
    elif fatos.get("nivel_confianca") == "medio":
        fatores_medio.append("confiança operacional apenas mediana")

    margem = fatos.get("margem_confianca")
    if _valor_finito(margem) and margem is not None:
        if margem < 0:
            fatores_alto.append(
                f"margem negativa ({margem:.1f}) frente a outra alternativa")
        elif margem < margem_min:
            fatores_medio.append(
                f"margem ({margem:.1f}) próxima do mínimo de aceite")

    score = fatos.get("confianca_operacional")
    if _valor_finito(score) and score < score_min:
        fatores_medio.append(
            f"score operacional ({float(score):.1f}) próximo do mínimo")

    if fatos.get("tipo_match") == "N:M":
        fatores_alto.append(
            "match N:M não é elegível a auto-aceite; exige revisão humana")

    if fatos.get("qtd_origem", 1) > 1 or fatos.get("qtd_alvo", 1) > 1:
        fatores_medio.append(
            f"cardinalidade {fatos.get('qtd_origem', 1)}:"
            f"{fatos.get('qtd_alvo', 1)} exige conferência do grupo")

    if fatos.get("classificacoes_divergentes"):
        fatores_medio.append(
            f"classificações divergentes "
            f"({fatos.get('classificacao_origem', '')} × "
            f"{fatos.get('classificacao_alvo', '')})")

    dias = fatos.get("dias_distancia_max", 0.0)
    if dias > config.janela_dias:
        fatores_alto.append(
            f"distância de {dias:.0f} dia(s) fora da janela de "
            f"{config.janela_dias}")
    elif dias > config.janela_dias / 2:
        fatores_medio.append(f"distância de {dias:.0f} dia(s) entre as datas")

    if fatos.get("dispersao_dias", 0.0) > config.max_dispersao_dias_1n:
        fatores_medio.append(
            f"dispersão de {fatos['dispersao_dias']:.0f} dia(s) dentro do grupo")

    if not fatos.get("textos_disponiveis", False):
        fatores_medio.append(
            "sem descrição textual para corroborar o pareamento")

    if fatores_alto:
        nivel = "alto"
    elif fatores_medio:
        nivel = "medio"
    else:
        nivel = "baixo"

    if nivel == "baixo":
        recomendacao = "aceitar"
        diagnostico = (
            "Pareamento consistente: valores compatíveis, datas próximas e "
            "margem de confiança adequada.")
    elif nivel == "medio":
        recomendacao = "revisar"
        diagnostico = (
            "Pareamento plausível, mas há fatores que recomendam conferência "
            "do analista antes do aceite definitivo.")
    else:
        recomendacao = "rejeitar"
        diagnostico = (
            "Pareamento com risco elevado de associação incorreta; não deve "
            "ser aceito sem análise humana.")

    fatores = fatores_alto + fatores_medio
    justificativa = (
        "; ".join(fatores) if fatores
        else "Nenhum fator de risco relevante identificado nos fatos."
    )

    return {
        "diagnostico": diagnostico,
        "nivel_risco": nivel,
        "recomendacao": recomendacao,
        "justificativa": justificativa,
        "fatores": fatores,
    }


# ── Agente ────────────────────────────────────────────────────────────────

class AuditorAgent:
    """Interpreta matches já calculados e produz pareceres auditáveis."""

    def __init__(
        self,
        provider: LLMProvider | None,
        config: ConciliacaoConfig,
        cache: CacheIA | None = None,
    ):
        self.provider = provider
        self.config = config
        self.cache = cache or CacheIA(
            config.ia_cache_path,
            modelo=getattr(provider, "modelo", ""),
            arquivo="auditoria.json",
        )
        self.avisos: list[str] = []
        self.estatisticas: dict = {
            "agente": "auditor",
            "modo": config.ia_modo if provider else "off",
            "provedor": getattr(provider, "nome", ""),
            "modelo": getattr(provider, "modelo", ""),
            "versao_prompt": VERSAO_PROMPT_AUDITOR,
            "status": "ok",
            "selecionados": 0,
            "chamadas": 0,
            "cache_hits": 0,
            "tokens_entrada": 0,
            "tokens_saida": 0,
            "tempo_segundos": 0.0,
            "erros": 0,
            "custo_estimado_usd": 0.0,
        }

    # -- API principal -----------------------------------------------------

    def auditar(
        self,
        matches: list[ResultadoMatch],
        df_razao: pd.DataFrame,
        df_extrato: pd.DataFrame,
    ) -> None:
        if not matches:
            if self.provider is None or self.config.ia_modo == "off":
                self.estatisticas["status"] = "regras"
            return

        fatos_por_match = {
            id(m): self._fatos(m, df_razao, df_extrato) for m in matches
        }

        # 1. Diagnóstico determinístico em todos os matches (exceto já revisados por humanos).
        for match in matches:
            if match.diagnostico_origem == "REVISAO_HUMANA":
                continue
            parecer = diagnosticar_deterministico(
                fatos_por_match[id(match)], self.config)
            self._aplicar_regra(match, parecer)

        if self.provider is None or self.config.ia_modo == "off":
            self.estatisticas["status"] = "regras"
            return

        # 2. Parecer da IA apenas no subconjunto configurado.
        selecionados = self._selecionar(matches)
        self.estatisticas["selecionados"] = len(selecionados)
        if not selecionados:
            self.estatisticas["status"] = "ok"
            return

        tamanho = max(int(self.config.ia_auditoria_batch_size), 1)
        for inicio in range(0, len(selecionados), tamanho):
            lote = selecionados[inicio:inicio + tamanho]
            self._processar_lote(lote, fatos_por_match)

        self.cache.salvar()
        self.estatisticas["custo_estimado_usd"] = estimar_custo(
            getattr(self.provider, "nome", ""),
            getattr(self.provider, "modelo", ""),
            self.estatisticas["tokens_entrada"],
            self.estatisticas["tokens_saida"],
        )

    # -- Seleção e fatos ---------------------------------------------------

    def _selecionar(self, matches: list[ResultadoMatch]) -> list[ResultadoMatch]:
        modo = self.config.ia_auditar_matches
        if modo == "nenhum":
            return []

        if modo == "apenas_risco":
            candidatos = [m for m in matches if m.nivel_risco != "baixo" and m.diagnostico_origem != "REVISAO_HUMANA"]
        else:  # "todos"
            candidatos = [m for m in matches if m.diagnostico_origem != "REVISAO_HUMANA"]

        limite = int(self.config.ia_auditoria_max_matches)
        if limite > 0:
            candidatos = candidatos[:limite]
        return candidatos

    def _fatos(
        self,
        match: ResultadoMatch,
        df_razao: pd.DataFrame,
        df_extrato: pd.DataFrame,
    ) -> dict:
        cfg = self.config
        datas_razao = [_data(df_razao, i) for i in match.indices_origem]
        datas_extrato = [_data(df_extrato, i) for i in match.indices_alvo]

        distancia = 0.0
        for d_orig in datas_razao:
            for d_alvo in datas_extrato:
                distancia = max(distancia, _dias_entre(d_orig, d_alvo))

        datas_alvo_validas = [d for d in datas_extrato if d is not None]
        dispersao = (
            float((max(datas_alvo_validas) - min(datas_alvo_validas)).days)
            if len(datas_alvo_validas) > 1 else 0.0
        )

        classificacoes_razao = {
            _texto(df_razao, i, "Classificacao") for i in match.indices_origem
        } - {""}
        classificacoes_extrato = {
            _texto(df_extrato, i, "Classificacao") for i in match.indices_alvo
        } - {""}
        classificacao_origem = ",".join(sorted(classificacoes_razao))
        classificacao_alvo = ",".join(sorted(classificacoes_extrato))

        textos_razao = [
            _texto(df_razao, i, cfg.coluna_texto_razao_orig)
            for i in match.indices_origem
        ]
        textos_extrato = [
            _texto(df_extrato, i, cfg.coluna_texto_extrato_orig)
            for i in match.indices_alvo
        ]

        def _enviar(texto: str) -> str:
            return redigir_texto(texto) if cfg.ia_redigir_dados else texto

        return {
            "fase": match.fase,
            "tipo_match": match.tipo_match.value,
            "qtd_origem": len(match.indices_origem),
            "qtd_alvo": len(match.indices_alvo),
            "valor_origem": round(float(match.valor_origem), 2),
            "valor_alvo": round(float(match.valor_alvo), 2),
            "diferenca": round(float(match.diferenca), 2),
            "dentro_tolerancia": bool(
                abs(float(match.diferenca)) <= cfg.tolerancia + 1e-9),
            "diferenca_exata": bool(abs(float(match.diferenca)) <= 0.005),
            "dias_distancia_max": round(distancia, 1),
            "dispersao_dias": round(dispersao, 1),
            "score": round(float(match.score), 1),
            "confianca_operacional": round(
                float(match.confianca_operacional), 1),
            "margem_confianca": (
                None if match.margem_confianca is None
                else round(float(match.margem_confianca), 1)
            ),
            "nivel_confianca": match.nivel_confianca,
            "classificacao_origem": classificacao_origem,
            "classificacao_alvo": classificacao_alvo,
            "classificacoes_divergentes": bool(
                classificacoes_razao and classificacoes_extrato
                and classificacoes_razao != classificacoes_extrato
            ),
            "textos_disponiveis": any(textos_razao) and any(textos_extrato),
            "texto_origem": _enviar(" | ".join(t for t in textos_razao if t)),
            "texto_alvo": _enviar(" | ".join(t for t in textos_extrato if t)),
        }

    # -- Chamada à IA ------------------------------------------------------

    def _processar_lote(
        self,
        lote: list[ResultadoMatch],
        fatos_por_match: dict,
    ) -> None:
        chaves: dict[int, str] = {}
        faltantes: list[ResultadoMatch] = []
        for match in lote:
            chave = self.cache.chave_conteudo(
                json.dumps(fatos_por_match[id(match)], sort_keys=True,
                           ensure_ascii=False, default=str),
                versao=VERSAO_PROMPT_AUDITOR,
            )
            chaves[id(match)] = chave
            registro = self.cache.obter_por_chave(chave)
            if registro is None:
                faltantes.append(match)
            else:
                self.estatisticas["cache_hits"] += 1
                self._aplicar_ia(match, self._registro_para_item(registro))

        if not faltantes:
            return

        id_para_match = {i + 1: m for i, m in enumerate(faltantes)}
        itens = [
            {"id": i + 1, **fatos_por_match[id(m)]}
            for i, m in enumerate(faltantes)
        ]
        prompt = self._montar_prompt(itens)

        # Limite orçamentário de custo
        limite_custo = float(getattr(self.config, "ia_custo_max_por_execucao_usd", 0.0) or 0.0)
        custo_atual = estimar_custo(
            getattr(self.provider, "nome", ""),
            getattr(self.provider, "modelo", ""),
            self.estatisticas["tokens_entrada"],
            self.estatisticas["tokens_saida"],
        ) or 0.0
        if limite_custo > 0 and custo_atual >= limite_custo:
            self.avisos.append(
                f"[IA] Limite orçamentário de USD {limite_custo:.4f} atingido no auditor. "
                "Mantendo diagnóstico determinístico.")
            return

        max_tentativas = max(int(getattr(self.config, "ia_max_tentativas", 3) or 3), 1)
        resposta = None
        ultimo_erro: Exception | None = None
        for tentativa in range(max_tentativas):
            try:
                resposta = self.provider.gerar_json(
                    prompt, SCHEMA_DIAGNOSTICO_LOTE, SISTEMA_AUDITOR)
                break
            except Exception as exc:
                ultimo_erro = exc
                if tentativa + 1 < max_tentativas:
                    time.sleep(0.5 * (2 ** tentativa))
                    continue

        if resposta is None:
            self.estatisticas["erros"] += 1
            self.avisos.append(
                f"[IA] Auditor: falha no lote de {len(faltantes)} match(es): "
                f"{ultimo_erro}. Mantendo o diagnóstico determinístico.")
            return

        self.estatisticas["chamadas"] += 1
        self.estatisticas["tokens_entrada"] += int(resposta.tokens_entrada or 0)
        self.estatisticas["tokens_saida"] += int(resposta.tokens_saida or 0)
        self.estatisticas["tempo_segundos"] += float(
            resposta.latencia_segundos or 0.0)

        try:
            validos = self._validar_resposta(resposta.dados)
        except IARespostaInvalida as exc:
            self.estatisticas["erros"] += 1
            self.avisos.append(
                f"[IA] Auditor: resposta inválida: {exc}. Mantendo o "
                f"diagnóstico determinístico.")
            return

        for item in validos:
            match = id_para_match.get(item["id"])
            if match is None:
                continue
            self.cache.registrar_por_chave(chaves[id(match)], {
                "diagnostico": item["diagnostico"],
                "nivel_risco": item["nivel_risco"],
                "recomendacao": item["recomendacao"],
                "justificativa": item["justificativa"],
                "fatores": item["fatores"],
                "confianca": item["confianca"],
            })
            self._aplicar_ia(match, item)

    @staticmethod
    def _registro_para_item(registro: dict) -> dict:
        return {
            "diagnostico": registro.get("diagnostico", ""),
            "nivel_risco": registro.get("nivel_risco", ""),
            "recomendacao": registro.get("recomendacao", ""),
            "justificativa": registro.get("justificativa", ""),
            "fatores": registro.get("fatores", []),
            "confianca": registro.get("confianca", 0.0),
        }

    def _validar_resposta(self, dados) -> list[dict]:
        if not isinstance(dados, dict):
            raise IARespostaInvalida("resposta não é um objeto JSON")
        itens = dados.get("itens")
        if not isinstance(itens, list):
            raise IARespostaInvalida("campo 'itens' ausente ou não é lista")

        validos: list[dict] = []
        for item in itens:
            if not isinstance(item, dict):
                continue
            id_item = item.get("id")
            nivel = item.get("nivel_risco")
            recomendacao = item.get("recomendacao")
            diagnostico = item.get("diagnostico")
            justificativa = item.get("justificativa")
            fatores = item.get("fatores")
            confianca = item.get("confianca")

            if not isinstance(id_item, int):
                continue
            if nivel not in NIVEIS_RISCO or recomendacao not in RECOMENDACOES:
                continue
            if not isinstance(diagnostico, str) or not diagnostico.strip():
                continue
            if not isinstance(justificativa, str):
                continue
            if not isinstance(fatores, list):
                continue
            try:
                confianca = float(confianca)
            except (TypeError, ValueError):
                continue
            if not 0 <= confianca <= 1:
                continue

            validos.append({
                "id": id_item,
                "diagnostico": diagnostico.strip()[:_LIMITE_TEXTO],
                "nivel_risco": nivel,
                "recomendacao": recomendacao,
                "justificativa": justificativa.strip()[:_LIMITE_TEXTO],
                "fatores": [
                    str(f).strip()[:200] for f in fatores if str(f).strip()
                ][:6],
                "confianca": confianca,
            })
        return validos

    # -- Aplicação ---------------------------------------------------------

    @staticmethod
    def _aplicar_regra(match: ResultadoMatch, parecer: dict) -> None:
        match.diagnostico = parecer["diagnostico"]
        match.nivel_risco = parecer["nivel_risco"]
        match.recomendacao = parecer["recomendacao"]
        match.justificativa = parecer["justificativa"]
        match.fatores_risco = list(parecer["fatores"])
        match.diagnostico_origem = "REGRA"

    def _aplicar_ia(self, match: ResultadoMatch, item: dict) -> None:
        match.diagnostico_ia = item["diagnostico"]
        match.nivel_risco_ia = item["nivel_risco"]
        match.recomendacao_ia = item["recomendacao"]
        match.justificativa_ia = item["justificativa"]
        match.confianca_diagnostico_ia = round(float(item["confianca"]), 4)

        if (
            self.config.ia_modo == "on"
            and item["confianca"] >= self.config.ia_confianca_min_diagnostico
        ):
            match.diagnostico = item["diagnostico"]
            match.nivel_risco = item["nivel_risco"]
            match.recomendacao = item["recomendacao"]
            match.justificativa = item["justificativa"]
            match.fatores_risco = list(item["fatores"])
            match.diagnostico_origem = "IA"

    # -- Prompt ------------------------------------------------------------

    @staticmethod
    def _montar_prompt(itens: list[dict]) -> str:
        return (
            "Abaixo estão os FATOS já calculados pelo motor determinístico "
            "para cada match. Não refaça contas; interprete os fatos.\n"
            "Critérios gerais: valores exatos e datas próximas reduzem o "
            "risco; cardinalidade > 1, classificações divergentes, ausência "
            "de texto e margem baixa aumentam o risco. N:M nunca é elegível "
            "a auto-aceite.\n"
            "Devolva um item por match, preservando o campo 'id'.\n"
            f"Schema obrigatório:\n"
            f"{json.dumps(SCHEMA_DIAGNOSTICO_LOTE, ensure_ascii=False)}\n"
            f"Fatos:\n{json.dumps(itens, ensure_ascii=False, default=str)}"
        )
