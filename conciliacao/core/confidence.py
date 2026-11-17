"""
Gate de confiança para auto-aceite de matches.

A política é deliberadamente conservadora: o motor só concilia sozinho o
que tem evidência forte e baixa ambiguidade. Tudo o que não passa no gate
permanece disponível para revisão humana e, futuramente, para sugestão dos
agentes de IA.

Duas métricas são combinadas:

- `score_operacional`: score multicritério que ignora componentes
  indisponíveis (texto/ID ausentes não penalizam o match).
- `margem`: diferença de score entre a melhor solução e a segunda melhor
  alternativa encontrada. Margem alta = o match não disputa com outro
  candidato plausível.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from conciliacao.config import ConciliacaoConfig


@dataclass
class AvaliacaoConfianca:
    aceito: bool
    nivel: str                 # "alto", "medio" ou "baixo"
    score_operacional: float
    margem: float | None
    motivos: list[str] = field(default_factory=list)


def _nivel_confianca(aceito: bool, score: float, margem: float | None) -> str:
    if not aceito:
        return "baixo"
    if score >= 90 and (margem is None or margem >= 20):
        return "alto"
    return "medio"


def avaliar_match_11(
    config: ConciliacaoConfig,
    *,
    diferenca: float,
    dias_diferenca: float,
    score_operacional: float,
    margem: float | None,
    n_alternativas: int,
) -> AvaliacaoConfianca:
    """Avalia se um match 1:1 pode ser aceito automaticamente."""
    if not config.auto_aceite_11:
        return AvaliacaoConfianca(
            aceito=True,
            nivel=_nivel_confianca(True, score_operacional, margem),
            score_operacional=score_operacional,
            margem=margem,
            motivos=["auto-aceite 1:1 desativado por configuração"],
        )

    motivos: list[str] = []
    diferenca_abs = abs(diferenca)

    if diferenca_abs > config.tolerancia + 1e-9:
        motivos.append(
            f"diferença de R$ {diferenca_abs:.2f} acima da tolerância "
            f"de R$ {config.tolerancia:.2f}")
    elif config.exigir_diferenca_zero_11 and diferenca_abs > 0.005:
        motivos.append(
            f"diferença de R$ {diferenca_abs:.2f} não é exatamente zero")

    if dias_diferenca > config.janela_dias:
        motivos.append(
            f"distância de {dias_diferenca:.0f} dia(s) fora da janela "
            f"de {config.janela_dias} dia(s)")

    if score_operacional < config.score_min_11:
        motivos.append(
            f"score operacional {score_operacional:.1f} abaixo do mínimo "
            f"{config.score_min_11:.1f} para 1:1")

    if n_alternativas > 0:
        if margem is None:
            motivos.append(
                f"existem {n_alternativas} alternativa(s), mas a margem "
                f"não pôde ser calculada")
        elif margem < config.margem_min_11:
            motivos.append(
                f"margem {margem:.1f} abaixo do mínimo "
                f"{config.margem_min_11:.1f} para 1:1")

    aceito = not motivos
    return AvaliacaoConfianca(
        aceito=aceito,
        nivel=_nivel_confianca(aceito, score_operacional, margem),
        score_operacional=score_operacional,
        margem=margem,
        motivos=motivos or ["aceito: evidência forte e sem ambiguidade relevante"],
    )


def avaliar_match_1n(
    config: ConciliacaoConfig,
    *,
    diferenca: float,
    n_itens: int,
    dispersao_dias: float,
    score_operacional: float,
    margem: float | None,
    n_alternativas: int,
) -> AvaliacaoConfianca:
    """Avalia se um match 1:N/N:1 pode ser aceito automaticamente."""
    if not config.auto_aceite_1n:
        return AvaliacaoConfianca(
            aceito=True,
            nivel=_nivel_confianca(True, score_operacional, margem),
            score_operacional=score_operacional,
            margem=margem,
            motivos=["auto-aceite 1:N desativado por configuração"],
        )

    motivos: list[str] = []
    diferenca_abs = abs(diferenca)

    if n_itens < 1:
        motivos.append("grupo de alvo vazio")
    elif n_itens > config.max_itens_1n_auto:
        motivos.append(
            f"cardinalidade {n_itens} acima do máximo "
            f"{config.max_itens_1n_auto} para auto-aceite 1:N")

    if diferenca_abs > config.tolerancia + 1e-9:
        motivos.append(
            f"diferença de R$ {diferenca_abs:.2f} acima da tolerância "
            f"de R$ {config.tolerancia:.2f}")
    elif config.exigir_diferenca_zero_1n and diferenca_abs > 0.005:
        motivos.append(
            f"diferença de R$ {diferenca_abs:.2f} não é exatamente zero")

    if dispersao_dias > config.max_dispersao_dias_1n:
        motivos.append(
            f"dispersão de {dispersao_dias:.0f} dia(s) entre as datas do "
            f"grupo acima do máximo {config.max_dispersao_dias_1n}")

    if score_operacional < config.score_min_1n:
        motivos.append(
            f"score operacional {score_operacional:.1f} abaixo do mínimo "
            f"{config.score_min_1n:.1f} para 1:N")

    if n_alternativas > 0:
        if margem is None:
            motivos.append(
                f"existem {n_alternativas} solução(ões) alternativa(s), mas "
                f"a margem não pôde ser calculada")
        elif margem < config.margem_min_1n:
            motivos.append(
                f"margem {margem:.1f} abaixo do mínimo "
                f"{config.margem_min_1n:.1f} para 1:N")

    aceito = not motivos
    return AvaliacaoConfianca(
        aceito=aceito,
        nivel=_nivel_confianca(aceito, score_operacional, margem),
        score_operacional=score_operacional,
        margem=margem,
        motivos=motivos or ["aceito: evidência forte e sem ambiguidade relevante"],
    )
