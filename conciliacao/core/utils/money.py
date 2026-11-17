"""
Utilitários para manipulação de valores monetários.
Evita problemas de precisão de ponto flutuante convertendo valores para centavos (inteiros).
"""

def para_centavos(valor: float) -> int:
    """Converte um valor float para centavos (inteiro)."""
    if valor is None:
        return 0
    return int(round(valor * 100))

def de_centavos(centavos: int) -> float:
    """Converte centavos (inteiro) de volta para float."""
    return float(centavos) / 100.0
