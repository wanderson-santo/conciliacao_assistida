"""
Agente decisor do residual.

Recebe uma lista de sugestões **já calculadas** pelo gerador determinístico
e devolve apenas:

- uma ordem de prioridade (o que o analista deve olhar primeiro);
- um nível de risco e uma recomendação (`aceitar`/`revisar`/`rejeitar`);
- uma justificativa curta.

O agente não calcula somas, não escolhe índices e não cria novos matches.
Em `shadow` o parecer fica nas colunas `*_IA`; em `on` ele pode reordenar
as sugestões — nunca os matches já conciliados.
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
    SCHEMA_SUGESTAO_RANKING,
)
from conciliacao.config import ConciliacaoConfig
from conciliacao.suggestions.generator import Sugestao

logger = logging.getLogger(__name__)

VERSAO_PROMPT_DECISOR = "decisor-v1"

SISTEMA_DECISOR = (
    "Você é um agente decisor de conciliação financeira. Recebe sugestões "
    "já calculadas pelo motor determinístico e NÃO deve refazer cálculos, "
    "somar valores, propor novos lançamentos ou alterar índices. Sua única "
    "tarefa é priorizar as sugestões existentes, apontar riscos e recomendar "
    "aceitar, revisar ou rejeitar. N:M nunca deve ser recomendado como "
    "aceite automático. Responda exclusivamente com JSON válido, sem "
    "markdown, usando apenas os valores permitidos no schema."
)

_LIMITE_TEXTO = 400


# ── Helpers de fatos ──────────────────────────────────────────────────────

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


def _dispersao(datas: list[pd.Timestamp | None]) -> float:
    validas = [d for d in datas if d is not None]
    if len(validas) < 2:
        return 0.0
    return float((max(validas) - min(validas)).days)


# ── Agente ────────────────────────────────────────────────────────────────

class DecisionAgent:
    """Ranqueia e explica sugestões já calculadas."""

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
            arquivo="decisor.json",
        )
        self.avisos: list[str] = []
        self.estatisticas: dict = {
            "agente": "decisor",
            "modo": config.ia_modo if provider else "off",
            "provedor": getattr(provider, "nome", ""),
            "modelo": getattr(provider, "modelo", ""),
            "versao_prompt": VERSAO_PROMPT_DECISOR,
            "status": "ok",
            "sugestoes": 0,
            "selecionadas": 0,
            "chamadas": 0,
            "cache_hits": 0,
            "ordenadas_ia": 0,
            "tokens_entrada": 0,
            "tokens_saida": 0,
            "tempo_segundos": 0.0,
            "erros": 0,
            "custo_estimado_usd": 0.0,
        }

    # -- API principal -----------------------------------------------------

    def decidir(
        self,
        sugestoes: list[Sugestao],
        df_razao: pd.DataFrame,
        df_extrato: pd.DataFrame,
    ) -> None:
        self.estatisticas["sugestoes"] = len(sugestoes)
        if not sugestoes:
            if self.provider is None or self.config.ia_modo == "off":
                self.estatisticas["status"] = "regras"
            return

        if self.provider is None or self.config.ia_modo == "off":
            self.estatisticas["status"] = "regras"
            return

        selecionadas = self._selecionar(sugestoes)
        self.estatisticas["selecionadas"] = len(selecionadas)
        if not selecionadas:
            self.estatisticas["status"] = "regras"
            return

        fatos_por_sugestao = {
            id(s): self._fatos(s, df_razao, df_extrato) for s in selecionadas
        }

        tamanho = max(int(self.config.ia_sugestoes_batch_size), 1)
        for inicio in range(0, len(selecionadas), tamanho):
            lote = selecionadas[inicio:inicio + tamanho]
            self._processar_lote(lote, fatos_por_sugestao)

        if self.config.ia_modo == "on":
            self._reordenar(sugestoes)

        self.cache.salvar()
        self.estatisticas["custo_estimado_usd"] = estimar_custo(
            getattr(self.provider, "nome", ""),
            getattr(self.provider, "modelo", ""),
            self.estatisticas["tokens_entrada"],
            self.estatisticas["tokens_saida"],
        )

    # -- Seleção e fatos ---------------------------------------------------

    def _selecionar(self, sugestoes: list[Sugestao]) -> list[Sugestao]:
        escopo = self.config.ia_sugestoes_escopo
        if escopo == "nenhum":
            return []
        if escopo == "apenas_gate":
            candidatas = [s for s in sugestoes if s.origem == "GATE"]
        else:  # "todas"
            candidatas = list(sugestoes)

        limite = int(self.config.ia_sugestoes_max)
        if limite > 0:
            candidatas = candidatas[:limite]
        return candidatas

    def _fatos(
        self,
        sugestao: Sugestao,
        df_razao: pd.DataFrame,
        df_extrato: pd.DataFrame,
    ) -> dict:
        cfg = self.config
        datas_razao = [_data(df_razao, i) for i in sugestao.indices_origem]
        datas_extrato = [_data(df_extrato, i) for i in sugestao.indices_alvo]

        distancia = 0.0
        for d_orig in datas_razao:
            for d_alvo in datas_extrato:
                distancia = max(distancia, _dias_entre(d_orig, d_alvo))

        classificacoes_razao = {
            _texto(df_razao, i, "Classificacao")
            for i in sugestao.indices_origem
        } - {""}
        classificacoes_extrato = {
            _texto(df_extrato, i, "Classificacao")
            for i in sugestao.indices_alvo
        } - {""}

        textos_razao = [
            _texto(df_razao, i, cfg.coluna_texto_razao_orig)
            for i in sugestao.indices_origem
        ]
        textos_extrato = [
            _texto(df_extrato, i, cfg.coluna_texto_extrato_orig)
            for i in sugestao.indices_alvo
        ]

        def _enviar(texto: str) -> str:
            return redigir_texto(texto) if cfg.ia_redigir_dados else texto

        return {
            "tipo": sugestao.tipo.value,
            "origem_sugestao": sugestao.origem,
            "fase": sugestao.fase,
            "qtd_origem": len(sugestao.indices_origem),
            "qtd_alvo": len(sugestao.indices_alvo),
            "valor_origem": round(float(sugestao.valor_origem), 2),
            "valor_alvo": round(float(sugestao.valor_alvo), 2),
            "diferenca": round(float(sugestao.diferenca), 2),
            "dentro_tolerancia": bool(
                abs(float(sugestao.diferenca)) <= cfg.tolerancia + 1e-9),
            "diferenca_exata": bool(abs(float(sugestao.diferenca)) <= 0.005),
            "score": round(float(sugestao.score), 1),
            "confianca_operacional": round(
                float(sugestao.confianca_operacional), 1),
            "margem": (
                None if sugestao.margem is None
                else round(float(sugestao.margem), 1)
            ),
            "nivel": sugestao.nivel,
            "dias_distancia_max": round(distancia, 1),
            "dispersao_origem_dias": round(_dispersao(datas_razao), 1),
            "dispersao_alvo_dias": round(_dispersao(datas_extrato), 1),
            "classificacao_origem": ",".join(sorted(classificacoes_razao)),
            "classificacao_alvo": ",".join(sorted(classificacoes_extrato)),
            "classificacoes_divergentes": bool(
                classificacoes_razao and classificacoes_extrato
                and classificacoes_razao != classificacoes_extrato
            ),
            "textos_disponiveis": any(textos_razao) and any(textos_extrato),
            "texto_origem": _enviar(" | ".join(t for t in textos_razao if t)),
            "texto_alvo": _enviar(" | ".join(t for t in textos_extrato if t)),
            "motivos_deterministicos": list(sugestao.motivos),
        }

    # -- Chamada à IA ------------------------------------------------------

    def _processar_lote(self, lote: list[Sugestao], fatos_por_sugestao: dict) -> None:
        chaves: dict[int, str] = {}
        faltantes: list[Sugestao] = []
        for sugestao in lote:
            chave = self.cache.chave_conteudo(
                json.dumps(fatos_por_sugestao[id(sugestao)],
                           sort_keys=True, ensure_ascii=False, default=str),
                versao=VERSAO_PROMPT_DECISOR,
            )
            chaves[id(sugestao)] = chave
            registro = self.cache.obter_por_chave(chave)
            if registro is None:
                faltantes.append(sugestao)
            else:
                self.estatisticas["cache_hits"] += 1
                self._aplicar_ia(sugestao, self._registro_para_item(registro))

        if not faltantes:
            return

        id_para_sugestao = {i + 1: s for i, s in enumerate(faltantes)}
        itens = [
            {"id": i + 1, **fatos_por_sugestao[id(s)]}
            for i, s in enumerate(faltantes)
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
                f"[IA] Limite orçamentário de USD {limite_custo:.4f} atingido no decisor. "
                "Mantendo o ranking determinístico.")
            return

        max_tentativas = max(int(getattr(self.config, "ia_max_tentativas", 3) or 3), 1)
        resposta = None
        ultimo_erro: Exception | None = None
        for tentativa in range(max_tentativas):
            try:
                resposta = self.provider.gerar_json(
                    prompt, SCHEMA_SUGESTAO_RANKING, SISTEMA_DECISOR)
                break
            except Exception as exc:
                ultimo_erro = exc
                if tentativa + 1 < max_tentativas:
                    time.sleep(0.5 * (2 ** tentativa))
                    continue

        if resposta is None:
            self.estatisticas["erros"] += 1
            self.avisos.append(
                f"[IA] Decisor: falha no lote de {len(faltantes)} sugestão(ões): "
                f"{ultimo_erro}. Mantendo o ranking determinístico.")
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
                f"[IA] Decisor: resposta inválida: {exc}. Mantendo o ranking "
                f"determinístico.")
            return

        for item in validos:
            sugestao = id_para_sugestao.get(item["id"])
            if sugestao is None:
                continue
            self.cache.registrar_por_chave(chaves[id(sugestao)], {
                "prioridade": item["prioridade"],
                "recomendacao": item["recomendacao"],
                "nivel_risco": item["nivel_risco"],
                "justificativa": item["justificativa"],
                "confianca": item["confianca"],
            })
            self._aplicar_ia(sugestao, item)

    def _validar_resposta(self, dados) -> list[dict]:
        if not isinstance(dados, dict):
            raise IARespostaInvalida("resposta não é um objeto JSON")
        itens = dados.get("itens")
        if not isinstance(itens, list):
            raise IARespostaInvalida("campo 'itens' ausente ou não é lista")

        validos: list[dict] = []
        vistos: set[int] = set()
        for item in itens:
            if not isinstance(item, dict):
                continue
            id_item = item.get("id")
            prioridade = item.get("prioridade")
            recomendacao = item.get("recomendacao")
            nivel = item.get("nivel_risco")
            justificativa = item.get("justificativa")
            confianca = item.get("confianca")

            if not isinstance(id_item, int) or id_item in vistos:
                continue
            if not isinstance(prioridade, int) or prioridade < 1:
                continue
            if recomendacao not in RECOMENDACOES or nivel not in NIVEIS_RISCO:
                continue
            if not isinstance(justificativa, str):
                continue
            try:
                confianca = float(confianca)
            except (TypeError, ValueError):
                continue
            if not 0 <= confianca <= 1:
                continue

            vistos.add(id_item)
            validos.append({
                "id": id_item,
                "prioridade": prioridade,
                "recomendacao": recomendacao,
                "nivel_risco": nivel,
                "justificativa": justificativa.strip()[:_LIMITE_TEXTO],
                "confianca": confianca,
            })

        # Se o modelo repetir prioridades, a ordem da lista define o
        # desempate; renumeramos para o ranking final ficar estável.
        validos.sort(key=lambda i: (i["prioridade"], i["id"]))
        for posicao, item in enumerate(validos, start=1):
            item["prioridade"] = posicao
        return validos

    @staticmethod
    def _registro_para_item(registro: dict) -> dict:
        return {
            "prioridade": registro.get("prioridade", 1),
            "recomendacao": registro.get("recomendacao", ""),
            "nivel_risco": registro.get("nivel_risco", ""),
            "justificativa": registro.get("justificativa", ""),
            "confianca": registro.get("confianca", 0.0),
        }

    # -- Aplicação ---------------------------------------------------------

    def _aplicar_ia(self, sugestao: Sugestao, item: dict) -> None:
        sugestao.prioridade_ia = int(item["prioridade"])
        sugestao.recomendacao_ia = item["recomendacao"]
        sugestao.nivel_risco_ia = item["nivel_risco"]
        sugestao.justificativa_ia = item["justificativa"]
        sugestao.confianca_ia = round(float(item["confianca"]), 4)

        if (
            self.config.ia_modo == "on"
            and sugestao.confianca_ia >= self.config.ia_confianca_min_decisao
        ):
            sugestao.ranking_origem = "IA"

    def _reordenar(self, sugestoes: list[Sugestao]) -> None:
        posicoes = [
            i for i, s in enumerate(sugestoes) if s.ranking_origem == "IA"
        ]
        if len(posicoes) < 2:
            if posicoes:
                self.estatisticas["ordenadas_ia"] = 1
            return

        # `prioridade_ia` é relativa ao lote enviado ao modelo; para ordenar
        # globalmente combinamos a recomendação (aceitar < revisar <
        # rejeitar), a confiança e, por último, a prioridade do lote.
        ordem_recomendacao = {"aceitar": 0, "revisar": 1, "rejeitar": 2}
        selecionadas = [sugestoes[i] for i in posicoes]
        selecionadas.sort(key=lambda s: (
            ordem_recomendacao.get(s.recomendacao_ia, 3),
            -s.confianca_ia,
            s.prioridade_ia if s.prioridade_ia is not None else 10**9,
            -s.score,
        ))
        for posicao, sugestao in zip(posicoes, selecionadas):
            sugestoes[posicao] = sugestao

        for posicao, sugestao in enumerate(sugestoes, start=1):
            sugestao.ranking = posicao
        self.estatisticas["ordenadas_ia"] = len(posicoes)

    # -- Prompt ------------------------------------------------------------

    @staticmethod
    def _montar_prompt(itens: list[dict]) -> str:
        return (
            "Abaixo estão SUGESTÕES de conciliação já calculadas pelo motor "
            "determinístico. Não refaça contas, não proponha novos lançamentos "
            "e não altere valores ou índices. Apenas priorize as sugestões "
            "existentes (1 = mais promissora), aponte riscos e recomende "
            "aceitar, revisar ou rejeitar para o analista.\n"
            "Critérios gerais: 1:1 com diferença exata e datas próximas é "
            "mais forte; 1:N/N:1 exigem conferência do grupo; N:M nunca é "
            "aceite automático; margem baixa, cardinalidade alta, "
            "classificações divergentes e ausência de texto aumentam o risco.\n"
            "Devolva um item por sugestão, preservando o campo 'id'.\n"
            f"Schema obrigatório:\n"
            f"{json.dumps(SCHEMA_SUGESTAO_RANKING, ensure_ascii=False)}\n"
            f"Sugestões:\n{json.dumps(itens, ensure_ascii=False, default=str)}"
        )
