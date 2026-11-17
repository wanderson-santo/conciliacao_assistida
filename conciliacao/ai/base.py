"""Contrato comum para provedores de LLM."""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class RespostaEstruturada:
    """Resposta já parseada de um provedor de LLM."""

    dados: dict | list
    bruto: str = ""
    modelo: str = ""
    tokens_entrada: int = 0
    tokens_saida: int = 0
    latencia_segundos: float = 0.0
    metadados: dict = field(default_factory=dict)


class LLMProvider(ABC):
    """Interface que todo adaptador (Gemini/Claude/Cohere/Mock) implementa."""

    nome: str = "base"
    modelo: str = ""

    def __init__(
        self,
        *,
        modelo: str = "",
        timeout: int = 60,
        max_tokens: int = 2048,
        temperatura: float = 0.0,
    ):
        self.modelo = modelo
        self.timeout = timeout
        self.max_tokens = max_tokens
        self.temperatura = temperatura

    @abstractmethod
    def gerar_json(
        self,
        prompt: str,
        schema: dict,
        sistema: str = "",
    ) -> RespostaEstruturada:
        """
        Envia o prompt e devolve um JSON estruturado já parseado.

        O `schema` é enviado no prompt e usado para validação pelo chamador;
        adaptadores que suportam JSON mode nativo também podem aproveitá-lo.
        """
        raise NotImplementedError


_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def extrair_json(texto: str) -> dict | list:
    """
    Extrai o primeiro objeto/array JSON de uma resposta de LLM.

    Tolera cercas markdown (```json ... ```), texto explicativo antes/depois
    e whitespace. Levanta `json.JSONDecodeError` se não houver JSON válido.
    """
    if texto is None:
        raise json.JSONDecodeError("resposta vazia", "", 0)
    limpo = _FENCE_RE.sub("", texto.strip()).strip()

    try:
        return json.loads(limpo)
    except json.JSONDecodeError:
        pass

    # Fallback: recorta do primeiro `{`/`[` até o último `}`/`]`.
    inicios = [i for i in (limpo.find("{"), limpo.find("[")) if i >= 0]
    if not inicios:
        raise json.JSONDecodeError("nenhum JSON encontrado", limpo, 0)

    inicio = min(inicios)
    fecha = "}" if limpo[inicio] == "{" else "]"
    fim = limpo.rfind(fecha)
    if fim <= inicio:
        raise json.JSONDecodeError("JSON incompleto", limpo, inicio)

    return json.loads(limpo[inicio:fim + 1])
