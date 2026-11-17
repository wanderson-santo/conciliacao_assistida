"""Adaptador Claude (SDK oficial `anthropic`)."""

from __future__ import annotations

import time

from conciliacao.ai.base import LLMProvider, RespostaEstruturada, extrair_json
from conciliacao.ai.errors import IAError, IAProviderIndisponivel


class ClaudeProvider(LLMProvider):
    nome = "claude"
    MODELO_PADRAO = "claude-sonnet-4-5"

    def __init__(self, *, api_key: str, modelo: str = "", **kwargs):
        super().__init__(modelo=modelo or self.MODELO_PADRAO, **kwargs)
        if not api_key:
            raise IAProviderIndisponivel(
                "Chave da API Claude ausente. Defina a variável de ambiente "
                "configurada em `ia_api_key_env` (ex.: ANTHROPIC_API_KEY).")
        try:
            import anthropic
        except ImportError as exc:
            raise IAProviderIndisponivel(
                "SDK `anthropic` não instalado. "
                "Instale com: pip install -r requirements-ai.txt") from exc

        self._client = anthropic.Anthropic(api_key=api_key)

    def gerar_json(
        self,
        prompt: str,
        schema: dict,
        sistema: str = "",
    ) -> RespostaEstruturada:
        inicio = time.time()
        try:
            resposta = self._client.messages.create(
                model=self.modelo,
                max_tokens=self.max_tokens,
                temperature=self.temperatura,
                system=sistema or "Responda somente com JSON válido.",
                messages=[{"role": "user", "content": prompt}],
            )
        except Exception as exc:
            raise IAError(f"Falha na chamada ao Claude: {exc}") from exc

        blocos = getattr(resposta, "content", []) or []
        texto = "".join(
            getattr(bloco, "text", "") for bloco in blocos
            if getattr(bloco, "type", "text") == "text"
        ).strip()
        if not texto:
            raise IAError("Claude retornou resposta vazia.")

        dados = extrair_json(texto)
        uso = getattr(resposta, "usage", None)
        tokens_entrada = int(getattr(uso, "input_tokens", 0) or 0)
        tokens_saida = int(getattr(uso, "output_tokens", 0) or 0)

        return RespostaEstruturada(
            dados=dados,
            bruto=texto,
            modelo=self.modelo,
            tokens_entrada=tokens_entrada,
            tokens_saida=tokens_saida,
            latencia_segundos=time.time() - inicio,
        )
