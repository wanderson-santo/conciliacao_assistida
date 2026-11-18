"""
Agente classificador de lançamentos.

Estratégia econômica e auditável:
1. As regras determinísticas existentes classificam primeiro.
2. A IA só é chamada para o residual (`OUTROS`), por padrão.
3. Textos repetidos passam por cache em disco.
4. Em `shadow`, a sugestão fica em colunas auxiliares e NÃO altera o motor.
5. Em `on`, a IA só substitui a regra quando o rótulo é válido e a
   confiança supera o mínimo configurado.
"""

from __future__ import annotations

import json
import logging
import time

import pandas as pd

from conciliacao.ai.base import LLMProvider
from conciliacao.ai.cache import CacheIA
from conciliacao.ai.cost import estimar_custo
from conciliacao.ai.errors import IARespostaInvalida
from conciliacao.ai.redaction import normalizar_texto, redigir_texto
from conciliacao.ai.schemas import SCHEMA_CLASSIFICACAO, TAXONOMIA_CLASSIFICACAO
from conciliacao.config import ConciliacaoConfig

logger = logging.getLogger(__name__)

SISTEMA_CLASSIFICADOR = (
    "Você é um classificador de lançamentos financeiros. "
    "Responda exclusivamente com JSON válido, sem markdown. "
    "Use apenas as categorias da taxonomia fornecida. "
    "Se não houver evidência suficiente, use OUTROS com confiança baixa."
)

DESCRICAO_TAXONOMIA = """\
- RECEBIMENTOS: PIX/TED/transferências recebidas, créditos de clientes.
- EMPREENDIMENTOS IMOBIL: transferências ligadas a empreendimentos imobiliários.
- TARIFAS/CUSTAS: tarifas bancárias, custas, taxas.
- SALARIOS/BENEFICIOS: salários, benefícios, vales, folha de pagamento.
- FORNECEDORES: pagamentos a fornecedores, débitos operacionais.
- OUTROS: sem evidência suficiente para as categorias acima.
"""


def _em_lotes(itens: list, tamanho: int):
    for inicio in range(0, len(itens), tamanho):
        yield itens[inicio:inicio + tamanho]


class ClassifierAgent:
    """Enriquece DataFrames com uma classificação sugerida por IA."""

    def __init__(
        self,
        provider: LLMProvider,
        config: ConciliacaoConfig,
        cache: CacheIA | None = None,
    ):
        self.provider = provider
        self.config = config
        self.cache = cache or CacheIA(
            config.ia_cache_path, modelo=getattr(provider, "modelo", ""))
        self.avisos: list[str] = []
        self.estatisticas: dict = {
            "agente": "classificador",
            "modo": config.ia_modo,
            "provedor": getattr(provider, "nome", ""),
            "modelo": getattr(provider, "modelo", ""),
            "chamadas": 0,
            "cache_hits": 0,
            "itens_avaliados": 0,
            "itens_reclassificados": 0,
            "tokens_entrada": 0,
            "tokens_saida": 0,
            "tempo_segundos": 0.0,
            "erros": 0,
            "custo_estimado_usd": 0.0,
        }

    def enriquecer(
        self,
        df: pd.DataFrame,
        tipo: str,
        coluna_texto: str,
    ) -> pd.DataFrame:
        """
        Adiciona `Classificacao_IA`, `Confianca_IA` e `Classificacao_Origem`.

        Em `ia_modo="off"` devolve o DataFrame intacto.
        """
        if self.config.ia_modo == "off":
            return df

        df = df.copy()
        if "Classificacao" not in df.columns:
            df["Classificacao"] = "OUTROS"

        df["Classificacao_IA"] = ""
        df["Confianca_IA"] = 0.0
        df["Classificacao_Origem"] = "REGRA"

        if coluna_texto not in df.columns:
            self.avisos.append(
                f"[IA] Coluna de texto '{coluna_texto}' não encontrada para "
                f"{tipo}; classificador IA não executado.")
            return df

        mascara = df[coluna_texto].notna()
        if self.config.ia_classificar_apenas_outros:
            mascara &= df["Classificacao"].eq("OUTROS")

        indices = df.index[mascara].tolist()
        if not indices:
            return df

        # Agrupa textos normalizados/redigidos idênticos para reduzir chamadas.
        textos_por_chave: dict[str, str] = {}
        indices_por_chave: dict[str, list] = {}
        for idx in indices:
            texto = str(df.at[idx, coluna_texto]).strip()
            if not texto:
                continue
            texto_enviado = (
                redigir_texto(texto)
                if self.config.ia_redigir_dados else texto
            )
            chave = normalizar_texto(texto_enviado)
            if not chave:
                continue
            textos_por_chave.setdefault(chave, texto_enviado)
            indices_por_chave.setdefault(chave, []).append(idx)

        if not textos_por_chave:
            return df

        # 1. Cache
        faltantes: list[str] = []
        for chave, chave_indices in indices_por_chave.items():
            registro = self.cache.obter(chave)
            if registro is None:
                faltantes.append(chave)
                continue
            self.estatisticas["cache_hits"] += 1
            self._aplicar(
                df, chave_indices,
                registro.get("classificacao", "OUTROS"),
                float(registro.get("confianca", 0.0)),
            )

        # 2. Chamadas em lote
        for lote in _em_lotes(faltantes, self.config.ia_batch_size):
            self._processar_lote(df, lote, textos_por_chave, indices_por_chave, tipo)

        self.cache.salvar()
        self.estatisticas["custo_estimado_usd"] = estimar_custo(
            getattr(self.provider, "nome", ""),
            getattr(self.provider, "modelo", ""),
            self.estatisticas["tokens_entrada"],
            self.estatisticas["tokens_saida"],
        )
        return df

    def _processar_lote(
        self,
        df: pd.DataFrame,
        lote: list[str],
        textos_por_chave: dict[str, str],
        indices_por_chave: dict[str, list],
        tipo: str,
    ) -> None:
        # IDs locais do lote (1..n) para não expor chaves de cache ao modelo.
        id_para_chave = {i + 1: chave for i, chave in enumerate(lote)}
        itens = [
            {"id": i + 1, "texto": textos_por_chave[chave]}
            for i, chave in enumerate(lote)
        ]
        prompt = self._montar_prompt(itens, tipo)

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
                f"[IA] Limite orçamentário de USD {limite_custo:.4f} atingido no classificador. "
                "Mantendo classificação por regras.")
            return

        max_tentativas = max(int(getattr(self.config, "ia_max_tentativas", 3) or 3), 1)
        resposta = None
        ultimo_erro: Exception | None = None
        for tentativa in range(max_tentativas):
            try:
                resposta = self.provider.gerar_json(
                    prompt, SCHEMA_CLASSIFICACAO, SISTEMA_CLASSIFICADOR)
                break
            except Exception as exc:  # credencial, rede, timeout, JSON inválido...
                ultimo_erro = exc
                if tentativa + 1 < max_tentativas:
                    time.sleep(0.5 * (2 ** tentativa))
                    continue

        if resposta is None:
            self.estatisticas["erros"] += 1
            self.avisos.append(
                f"[IA] Classificador: falha no lote de {len(lote)} texto(s) "
                f"para {tipo}: {ultimo_erro}. Mantendo classificação por regras.")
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
                f"[IA] Classificador: resposta inválida para {tipo}: {exc}. "
                f"Mantendo classificação por regras.")
            return

        for item in validos:
            chave = id_para_chave.get(item["id"])
            if chave is None:
                continue
            self.cache.registrar(chave, item["classificacao"], item["confianca"])
            self._aplicar(
                df, indices_por_chave[chave],
                item["classificacao"], item["confianca"])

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
            rotulo = item.get("classificacao")
            confianca = item.get("confianca")
            if not isinstance(id_item, int):
                continue
            if rotulo not in TAXONOMIA_CLASSIFICACAO:
                continue
            try:
                confianca = float(confianca)
            except (TypeError, ValueError):
                continue
            if not 0 <= confianca <= 1:
                continue
            validos.append({
                "id": id_item,
                "classificacao": rotulo,
                "confianca": confianca,
            })
        return validos

    def _aplicar(
        self,
        df: pd.DataFrame,
        indices: list,
        classificacao: str,
        confianca: float,
    ) -> None:
        for idx in indices:
            df.at[idx, "Classificacao_IA"] = classificacao
            df.at[idx, "Confianca_IA"] = round(confianca, 4)
            self.estatisticas["itens_avaliados"] += 1

            if (
                self.config.ia_modo == "on"
                and classificacao != "OUTROS"
                and confianca >= self.config.ia_confianca_min_classificacao
            ):
                df.at[idx, "Classificacao"] = classificacao
                df.at[idx, "Classificacao_Origem"] = "IA"
                self.estatisticas["itens_reclassificados"] += 1

    @staticmethod
    def _montar_prompt(itens: list[dict], tipo: str) -> str:
        return (
            f"Arquivo: {tipo}.\n"
            f"Taxonomia permitida:\n{DESCRICAO_TAXONOMIA}\n"
            f"Schema obrigatório da resposta:\n"
            f"{json.dumps(SCHEMA_CLASSIFICACAO, ensure_ascii=False)}\n"
            f"Classifique TODOS os itens abaixo. Preserve o campo 'id'.\n"
            f"Itens:\n{json.dumps(itens, ensure_ascii=False)}"
        )
