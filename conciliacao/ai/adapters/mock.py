"""Provedor fictício para testes e execução offline."""

from __future__ import annotations

import json
import time
from typing import Callable

from conciliacao.ai.base import LLMProvider, RespostaEstruturada


class MockProvider(LLMProvider):
    """
    Provedor controlável para testes. Pode receber:
    - `respostas`: lista de dicts (consumida em ordem), ou
    - `responder`: callable(prompt, schema, sistema) -> dict.
    """

    nome = "mock"

    def __init__(
        self,
        *,
        respostas: list[dict | list] | None = None,
        responder: Callable[[str, dict, str], dict | list] | None = None,
        modelo: str = "mock-1",
        falhar: bool = False,
        **kwargs,
    ):
        super().__init__(modelo=modelo, **kwargs)
        self.respostas = list(respostas or [])
        self.responder = responder
        self.falhar = falhar
        self.chamadas = 0

    def gerar_json(
        self,
        prompt: str,
        schema: dict,
        sistema: str = "",
    ) -> RespostaEstruturada:
        inicio = time.time()
        self.chamadas += 1

        if self.falhar:
            raise RuntimeError("falha simulada do provedor mock")

        if self.responder is not None:
            dados = self.responder(prompt, schema, sistema)
        elif self.respostas:
            dados = self.respostas.pop(0)
        else:
            dados = {"itens": []}

        return RespostaEstruturada(
            dados=dados,
            bruto=json.dumps(dados, ensure_ascii=False),
            modelo=self.modelo,
            tokens_entrada=0,
            tokens_saida=0,
            latencia_segundos=time.time() - inicio,
        )
