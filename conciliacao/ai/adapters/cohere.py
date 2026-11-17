"""Adaptador Cohere (SDK oficial `cohere`, API v2)."""

from __future__ import annotations

import time

from conciliacao.ai.base import LLMProvider, RespostaEstruturada, extrair_json
from conciliacao.ai.errors import IAError, IAProviderIndisponivel


class CohereProvider(LLMProvider):
    nome = "cohere"
    MODELO_PADRAO = "command-r-plus"

    def __init__(self, *, api_key: str, modelo: str = "", **kwargs):
        super().__init__(modelo=modelo or self.MODELO_PADRAO, **kwargs)
        if not api_key:
            raise IAProviderIndisponivel(
                "Chave da API Cohere ausente. Defina a variável de ambiente "
                "configurada em `ia_api_key_env` (ex.: COHERE_API_KEY).")
        try:
            import cohere
        except ImportError as exc:
            raise IAProviderIndisponivel(
                "SDK `cohere` não instalado. "
                "Instale com: pip install -r requirements-ai.txt") from exc

        self._client = cohere.ClientV2(api_key=api_key)

    def gerar_json(
        self,
        prompt: str,
        schema: dict,
        sistema: str = "",
    ) -> RespostaEstruturada:
        inicio = time.time()
        mensagens = []
        if sistema:
            mensagens.append({"role": "system", "content": sistema})
        mensagens.append({"role": "user", "content": prompt})

        try:
            resposta = self._client.chat(
                model=self.modelo,
                messages=mensagens,
                temperature=self.temperatura,
                max_tokens=self.max_tokens,
                response_format={"type": "json_object"},
            )
        except Exception as exc:
            raise IAError(f"Falha na chamada à Cohere: {exc}") from exc

        mensagem = getattr(resposta, "message", None)
        conteudo = getattr(mensagem, "content", None) or []
        texto = "".join(
            getattr(bloco, "text", "") for bloco in conteudo
        ).strip()
        if not texto:
            raise IAError("Cohere retornou resposta vazia.")

        dados = extrair_json(texto)
        uso = getattr(resposta, "usage", None)
        tokens = getattr(uso, "tokens", None) if uso else None
        tokens_entrada = int(getattr(tokens, "input_tokens", 0) or 0)
        tokens_saida = int(getattr(tokens, "output_tokens", 0) or 0)

        return RespostaEstruturada(
            dados=dados,
            bruto=texto,
            modelo=self.modelo,
            tokens_entrada=tokens_entrada,
            tokens_saida=tokens_saida,
            latencia_segundos=time.time() - inicio,
        )
