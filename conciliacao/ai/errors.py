"""Exceções da camada de agentes de IA."""

from __future__ import annotations


class IAError(Exception):
    """Erro genérico da camada de IA."""


class IAProviderIndisponivel(IAError):
    """Provedor/SDK/credencial ausente ou inválido."""


class IARespostaInvalida(IAError):
    """O provedor respondeu algo que não adere ao schema esperado."""
