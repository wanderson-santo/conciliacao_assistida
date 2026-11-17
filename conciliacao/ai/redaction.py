"""
Redação de dados sensíveis antes de enviar texto a provedores externos.

Cobre identificadores estruturados (CPF, CNPJ, e-mail, telefone e cartões).
Nomes próprios e endereços livres não são detectáveis com regex de forma
confiável; por isso a redação é uma camada de defesa, não uma garantia
absoluta. Para produção, combine com endpoints enterprise sem retenção e
com revisão de contrato/DPA do provedor.
"""

from __future__ import annotations

import re

_RE_CPF = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b")
_RE_CNPJ = re.compile(r"\b\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}\b")
_RE_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_RE_TELEFONE = re.compile(
    r"\b(?:\+?55\s*)?(?:\(?\d{2}\)?\s*)?(?:9?\d{4})[-\s]?\d{4}\b")
_RE_CARTAO = re.compile(r"\b(?:\d[ -]?){13,19}\b")


def redigir_texto(texto: str) -> str:
    """Substitui identificadores sensíveis por marcadores genéricos."""
    if not isinstance(texto, str) or not texto:
        return texto

    resultado = texto
    # CNPJ antes de CPF: um CNPJ contém sequências que também casam com CPF.
    resultado = _RE_CNPJ.sub("[CNPJ]", resultado)
    resultado = _RE_CPF.sub("[CPF]", resultado)
    resultado = _RE_EMAIL.sub("[EMAIL]", resultado)
    resultado = _RE_CARTAO.sub("[CARTAO]", resultado)
    resultado = _RE_TELEFONE.sub("[TELEFONE]", resultado)
    return resultado


def normalizar_texto(texto: str) -> str:
    """Normaliza para uso como chave de cache (sem alterar o texto enviado)."""
    if not isinstance(texto, str):
        return ""
    return re.sub(r"\s+", " ", texto).strip().lower()
