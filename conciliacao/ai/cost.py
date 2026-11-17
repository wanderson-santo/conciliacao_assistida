"""
Estimativa de custo das chamadas de IA.

Os preços são **referências** em USD por 1 milhão de tokens e servem para
dar ordem de grandeza no relatório de auditoria — não substituem a fatura
do provedor. Ajuste a tabela conforme o contrato vigente da sua conta.
"""

from __future__ import annotations

# USD por 1.000.000 de tokens: (entrada, saída).
TABELA_PRECOS: dict[str, tuple[float, float]] = {
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-1.5-flash": (0.075, 0.30),
    "claude-sonnet-4-5": (3.00, 15.00),
    "claude-haiku-4-5": (1.00, 5.00),
    "command-r-plus": (2.50, 10.00),
    "command-r": (0.15, 0.60),
    "mock-1": (0.0, 0.0),
}

_PRECO_PADRAO: dict[str, tuple[float, float]] = {
    "gemini": (0.30, 2.50),
    "claude": (3.00, 15.00),
    "cohere": (2.50, 10.00),
    "mock": (0.0, 0.0),
}


def _preco(provedor: str, modelo: str) -> tuple[float, float] | None:
    modelo = (modelo or "").strip().lower()
    if modelo in TABELA_PRECOS:
        return TABELA_PRECOS[modelo]
    # Casamento por prefixo cobre sufixos de versão/data (ex.:
    # "claude-sonnet-4-5-20250929", "command-r-plus-08-2024").
    candidatos = [(chave, preco) for chave, preco in TABELA_PRECOS.items()
                  if modelo.startswith(chave)]
    if candidatos:
        # Maior prefixo primeiro, para não casar "command-r" antes de
        # "command-r-plus".
        candidatos.sort(key=lambda par: len(par[0]), reverse=True)
        return candidatos[0][1]
    return _PRECO_PADRAO.get((provedor or "").strip().lower())


def estimar_custo(
    provedor: str,
    modelo: str,
    tokens_entrada: int,
    tokens_saida: int,
) -> float | None:
    """
    Retorna o custo estimado em USD, ou None quando não há preço conhecido
    (melhor expor "desconhecido" do que inventar um valor).
    """
    preco = _preco(provedor, modelo)
    if preco is None:
        return None
    entrada, saida = preco
    return round(
        (max(tokens_entrada, 0) / 1_000_000) * entrada
        + (max(tokens_saida, 0) / 1_000_000) * saida,
        6,
    )
