"""Schemas e taxonomia usados pelos agentes de IA."""

from __future__ import annotations


# Taxonomia fechada. O agente não pode inventar categorias: qualquer rótulo
# fora desta lista é tratado como resposta inválida e o fallback determinístico
# (classificação por regras) permanece.
TAXONOMIA_CLASSIFICACAO: tuple[str, ...] = (
    "RECEBIMENTOS",
    "EMPREENDIMENTOS IMOBIL",
    "TARIFAS/CUSTAS",
    "SALARIOS/BENEFICIOS",
    "FORNECEDORES",
    "OUTROS",
)

SCHEMA_CLASSIFICACAO: dict = {
    "type": "object",
    "properties": {
        "itens": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "classificacao": {
                        "type": "string",
                        "enum": list(TAXONOMIA_CLASSIFICACAO),
                    },
                    "confianca": {"type": "number", "minimum": 0, "maximum": 1},
                },
                "required": ["id", "classificacao", "confianca"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["itens"],
    "additionalProperties": False,
}

# Diagnóstico de um match isolado. Usado quando o auditor processa um
# único item (ou como referência de schema). O agente usa a versão em lote.
SCHEMA_DIAGNOSTICO: dict = {
    "type": "object",
    "properties": {
        "diagnostico": {"type": "string"},
        "nivel_risco": {"type": "string", "enum": ["baixo", "medio", "alto"]},
        "fatores": {"type": "array", "items": {"type": "string"}},
        "recomendacao": {
            "type": "string",
            "enum": ["aceitar", "revisar", "rejeitar"],
        },
        "justificativa": {"type": "string"},
        "confianca": {"type": "number", "minimum": 0, "maximum": 1},
    },
    "required": [
        "diagnostico", "nivel_risco", "fatores", "recomendacao",
        "justificativa", "confianca",
    ],
    "additionalProperties": False,
}

# Versão em lote: cada item traz o `id` local do match enviado. O agente
# recebe apenas fatos já calculados pelo motor determinístico.
SCHEMA_DIAGNOSTICO_LOTE: dict = {
    "type": "object",
    "properties": {
        "itens": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "diagnostico": {"type": "string"},
                    "nivel_risco": {
                        "type": "string", "enum": ["baixo", "medio", "alto"],
                    },
                    "fatores": {
                        "type": "array", "items": {"type": "string"},
                    },
                    "recomendacao": {
                        "type": "string",
                        "enum": ["aceitar", "revisar", "rejeitar"],
                    },
                    "justificativa": {"type": "string"},
                    "confianca": {
                        "type": "number", "minimum": 0, "maximum": 1,
                    },
                },
                "required": [
                    "id", "diagnostico", "nivel_risco", "fatores",
                    "recomendacao", "justificativa", "confianca",
                ],
                "additionalProperties": False,
            },
        },
    },
    "required": ["itens"],
    "additionalProperties": False,
}

NIVEIS_RISCO: tuple[str, ...] = ("baixo", "medio", "alto")
RECOMENDACOES: tuple[str, ...] = ("aceitar", "revisar", "rejeitar")

# Ranking de sugestões para o residual. O agente recebe candidatos já
# calculados e devolve apenas uma ordem de prioridade e uma explicação.
# Ele NÃO pode propor novos lançamentos nem alterar somas.
SCHEMA_SUGESTAO_RANKING: dict = {
    "type": "object",
    "properties": {
        "itens": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "prioridade": {"type": "integer", "minimum": 1},
                    "recomendacao": {
                        "type": "string",
                        "enum": ["aceitar", "revisar", "rejeitar"],
                    },
                    "nivel_risco": {
                        "type": "string", "enum": ["baixo", "medio", "alto"],
                    },
                    "justificativa": {"type": "string"},
                    "confianca": {
                        "type": "number", "minimum": 0, "maximum": 1,
                    },
                },
                "required": [
                    "id", "prioridade", "recomendacao", "nivel_risco",
                    "justificativa", "confianca",
                ],
                "additionalProperties": False,
            },
        },
    },
    "required": ["itens"],
    "additionalProperties": False,
}
