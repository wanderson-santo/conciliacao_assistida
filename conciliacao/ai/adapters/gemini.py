"""Adaptador Gemini (SDK oficial `google-genai`)."""

from __future__ import annotations

import time

from conciliacao.ai.base import LLMProvider, RespostaEstruturada, extrair_json
from conciliacao.ai.errors import IAError, IAProviderIndisponivel


class GeminiProvider(LLMProvider):
    nome = "gemini"
    MODELO_PADRAO = "gemini-2.5-flash"

    def __init__(self, *, api_key: str, modelo: str = "", **kwargs):
        super().__init__(modelo=modelo or self.MODELO_PADRAO, **kwargs)
        if not api_key:
            raise IAProviderIndisponivel(
                "Chave da API Gemini ausente. Defina a variável de ambiente "
                "configurada em `ia_api_key_env` (ex.: GEMINI_API_KEY).")
        try:
            from google import genai
            from google.genai import types
        except ImportError as exc:
            raise IAProviderIndisponivel(
                "SDK `google-genai` não instalado. "
                "Instale com: pip install -r requirements-ai.txt") from exc

        self._genai = genai
        self._types = types
        self._client = genai.Client(api_key=api_key)

    def gerar_json(
        self,
        prompt: str,
        schema: dict,
        sistema: str = "",
    ) -> RespostaEstruturada:
        inicio = time.time()
        try:
            config = self._types.GenerateContentConfig(
                temperature=self.temperatura,
                max_output_tokens=self.max_tokens,
                response_mime_type="application/json",
                system_instruction=sistema or None,
            )
            resposta = self._client.models.generate_content(
                model=self.modelo,
                contents=prompt,
                config=config,
            )
        except Exception as exc:
            raise IAError(f"Falha na chamada ao Gemini: {exc}") from exc

        texto = getattr(resposta, "text", "") or ""
        if not texto:
            raise IAError("Gemini retornou resposta vazia.")

        dados = extrair_json(texto)
        uso = getattr(resposta, "usage_metadata", None)
        tokens_entrada = int(getattr(uso, "prompt_token_count", 0) or 0)
        tokens_saida = int(getattr(uso, "candidates_token_count", 0) or 0)

        return RespostaEstruturada(
            dados=dados,
            bruto=texto,
            modelo=self.modelo,
            tokens_entrada=tokens_entrada,
            tokens_saida=tokens_saida,
            latencia_segundos=time.time() - inicio,
        )
