"""Factory de provedores de IA."""

from __future__ import annotations

import os

from conciliacao.ai.base import LLMProvider
from conciliacao.ai.errors import IAError, IAProviderIndisponivel
from conciliacao.config import ConciliacaoConfig


def criar_provider(config: ConciliacaoConfig) -> LLMProvider | None:
    """
    Cria o provedor configurado. Retorna None quando `ia_modo == "off"`.

    Erros de credencial/SDK são levantados como `IAProviderIndisponivel`;
    o pipeline os captura e segue com a classificação determinística.
    """
    if config.ia_modo == "off":
        return None

    comuns = dict(
        modelo=config.ia_modelo,
        timeout=config.ia_timeout_segundos,
        max_tokens=config.ia_max_tokens,
        temperatura=config.ia_temperatura,
    )

    if config.ia_provedor == "mock":
        from conciliacao.ai.adapters.mock import MockProvider
        return MockProvider(**comuns)

    api_key = os.getenv(config.ia_api_key_env, "").strip()
    if not api_key:
        raise IAProviderIndisponivel(
            f"Variável de ambiente '{config.ia_api_key_env}' não definida "
            f"para o provedor '{config.ia_provedor}'.")

    if config.ia_provedor == "gemini":
        from conciliacao.ai.adapters.gemini import GeminiProvider
        return GeminiProvider(api_key=api_key, **comuns)

    if config.ia_provedor == "claude":
        from conciliacao.ai.adapters.claude import ClaudeProvider
        return ClaudeProvider(api_key=api_key, **comuns)

    if config.ia_provedor == "cohere":
        from conciliacao.ai.adapters.cohere import CohereProvider
        return CohereProvider(api_key=api_key, **comuns)

    raise IAError(f"Provedor de IA desconhecido: '{config.ia_provedor}'.")
