"""
Motor de Scoring Multicritério para Conciliação.
Calcula a confiança de um match baseado em valor, data, texto e cardinalidade.
"""

from __future__ import annotations
import numpy as np
import pandas as pd
from rapidfuzz import fuzz
from conciliacao.config import ConciliacaoConfig


def _componentes_score(
    valor_origem: float,
    valor_alvo: float,
    data_origem: np.datetime64,
    datas_alvo: list[np.datetime64],
    texto_origem: str,
    textos_alvo: list[str],
    config: ConciliacaoConfig,
    n_origem: int = 1,
    n_alvo: int = 1,
    id_origem: str = "",
    ids_alvo: list[str] | None = None,
) -> dict[str, float | bool]:
    """
    Calcula os componentes individuais do score (0-100 cada) e sinaliza
    quais evidências estavam realmente disponíveis. Isso permite distinguir
    "texto ausente" de "texto presente, mas dissimilar" — distinção que o
    score ponderado bruto não faz.
    """
    # 1. Score de Valor (Diferença relativa à tolerância)
    diff_valor = abs(valor_origem - valor_alvo)
    if config.tolerancia > 0:
        score_valor = max(0, 100 * (1 - diff_valor / config.tolerancia))
    else:
        score_valor = 100 if diff_valor == 0 else 0

    # 2. Score de Data (Diferença média em dias)
    if datas_alvo:
        diffs_data = [abs(np.timedelta64(d - data_origem, "D").astype(int))
                      for d in datas_alvo]
        avg_diff_data = sum(diffs_data) / len(diffs_data)
    else:
        avg_diff_data = 0.0
    if config.janela_dias > 0:
        score_data = max(0, 100 * (1 - avg_diff_data / config.janela_dias))
    else:
        score_data = 100 if avg_diff_data == 0 else 0

    # 3. Score de Texto (Fuzzy Match)
    texto_alvo_unido = " ".join(
        [str(t).strip() for t in textos_alvo if pd.notna(t) and str(t).strip()])
    texto_origem_str = str(texto_origem).strip() if pd.notna(texto_origem) else ""
    texto_disponivel = bool(texto_origem_str) and bool(texto_alvo_unido)

    if texto_disponivel:
        score_texto = float(fuzz.token_set_ratio(texto_origem_str, texto_alvo_unido))
    else:
        score_texto = 0.0

    # 4. Score de Identificador (CPF/CNPJ ou Número de Referência)
    ids_alvo = ids_alvo or []
    id_orig_str = str(id_origem).strip() if pd.notna(id_origem) else ""
    ids_alvo_limpos = [str(i).strip() for i in ids_alvo
                       if pd.notna(i) and str(i).strip()]
    id_disponivel = bool(id_orig_str) and bool(ids_alvo_limpos)

    if id_disponivel:
        # Se o ID da origem estiver presente em qualquer um dos IDs do alvo
        if any(id_orig_str in ia or ia in id_orig_str for ia in ids_alvo_limpos):
            score_id = 100.0
        else:
            score_id = 0.0
    else:
        score_id = 0.0

    # 5. Score de Cardinalidade (Penalidade por muitos itens)
    # Preferimos 1:1, depois 1:N/N:1, depois N:M
    total_itens = n_origem + n_alvo
    if total_itens <= 2:  # 1:1
        score_card = 100.0
    elif n_origem == 1 or n_alvo == 1:  # 1:N ou N:1
        score_card = max(0.0, 100 - (total_itens - 2) * 10)
    else:  # N:M
        score_card = max(0.0, 80 - (total_itens - 4) * 5)

    return {
        "valor": score_valor,
        "data": score_data,
        "texto": score_texto,
        "id": score_id,
        "cardinalidade": score_card,
        "texto_disponivel": texto_disponivel,
        "id_disponivel": id_disponivel,
    }


def _formatar_detalhes(componentes: dict[str, float | bool]) -> str:
    return (
        f"V:{componentes['valor']:.0f} | D:{componentes['data']:.0f} | "
        f"T:{componentes['texto']:.0f} | ID:{componentes['id']:.0f} | "
        f"C:{componentes['cardinalidade']:.0f}"
    )


def calcular_score_match(
    valor_origem: float,
    valor_alvo: float,
    data_origem: np.datetime64,
    datas_alvo: list[np.datetime64],
    texto_origem: str,
    textos_alvo: list[str],
    config: ConciliacaoConfig,
    n_origem: int = 1,
    n_alvo: int = 1,
    id_origem: str = "",
    ids_alvo: list[str] | None = None,
) -> tuple[float, str]:
    """
    Calcula o score ponderado histórico (0 a 100), mantendo o comportamento
    anterior: componentes indisponíveis entram como zero no denominador.
    Usado para exibição/auditoria e para a matriz de custo da Fase 2.
    """
    componentes = _componentes_score(
        valor_origem=valor_origem,
        valor_alvo=valor_alvo,
        data_origem=data_origem,
        datas_alvo=datas_alvo,
        texto_origem=texto_origem,
        textos_alvo=textos_alvo,
        config=config,
        n_origem=n_origem,
        n_alvo=n_alvo,
        id_origem=id_origem,
        ids_alvo=ids_alvo,
    )

    pesos_total = (
        config.peso_valor + config.peso_data + config.peso_texto +
        config.peso_identificador + config.peso_cardinalidade
    )
    if pesos_total <= 0:
        return 0.0, _formatar_detalhes(componentes)

    final_score = (
        (componentes["valor"] * config.peso_valor) +
        (componentes["data"] * config.peso_data) +
        (componentes["texto"] * config.peso_texto) +
        (componentes["id"] * config.peso_identificador) +
        (componentes["cardinalidade"] * config.peso_cardinalidade)
    ) / pesos_total

    return round(final_score, 1), _formatar_detalhes(componentes)


def calcular_score_operacional(
    valor_origem: float,
    valor_alvo: float,
    data_origem: np.datetime64,
    datas_alvo: list[np.datetime64],
    texto_origem: str,
    textos_alvo: list[str],
    config: ConciliacaoConfig,
    n_origem: int = 1,
    n_alvo: int = 1,
    id_origem: str = "",
    ids_alvo: list[str] | None = None,
) -> tuple[float, str]:
    """
    Score de confiança operacional usado pelo gate de auto-aceite.

    Diferente do score ponderado histórico, só inclui no denominador os
    componentes que realmente existem nos dados. Um lançamento sem texto
    ou sem identificador não é penalizado por isso — caso contrário, um
    match 1:1 perfeito em valor e data poderia ser rejeitado apenas porque
    a planilha não possui coluna de descrição.
    """
    componentes = _componentes_score(
        valor_origem=valor_origem,
        valor_alvo=valor_alvo,
        data_origem=data_origem,
        datas_alvo=datas_alvo,
        texto_origem=texto_origem,
        textos_alvo=textos_alvo,
        config=config,
        n_origem=n_origem,
        n_alvo=n_alvo,
        id_origem=id_origem,
        ids_alvo=ids_alvo,
    )

    pesos: list[tuple[str, float]] = [
        ("valor", config.peso_valor),
        ("data", config.peso_data),
        ("cardinalidade", config.peso_cardinalidade),
    ]
    if componentes["texto_disponivel"]:
        pesos.append(("texto", config.peso_texto))
    if componentes["id_disponivel"]:
        pesos.append(("id", config.peso_identificador))

    pesos_total = sum(peso for _, peso in pesos)
    if pesos_total <= 0:
        return 0.0, _formatar_detalhes(componentes)

    final_score = sum(
        float(componentes[nome]) * peso for nome, peso in pesos
    ) / pesos_total

    return round(final_score, 1), _formatar_detalhes(componentes)
