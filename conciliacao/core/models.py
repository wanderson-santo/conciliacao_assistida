from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum

class TipoMatch(str, Enum):
    UM_PARA_UM      = "1:1"
    UM_PARA_N       = "1:N"
    N_PARA_UM       = "N:1"
    N_PARA_M        = "N:M"
    ANULACAO        = "Anulação"

@dataclass
class ResultadoMatch:
    indices_origem: list[int]
    indices_alvo: list[int]
    valor_origem: float
    valor_alvo: float
    diferenca: float
    tipo_match: TipoMatch
    fase: int = 0
    score: float = 0.0
    detalhes_score: str = ""
    # Confiança operacional usada pelo gate de auto-aceite (não é o score
    # ponderado bruto: ignora componentes indisponíveis, como texto ou ID).
    confianca_operacional: float = 0.0
    margem_confianca: float | None = None
    nivel_confianca: str = ""

    # ── Diagnóstico (Etapa 2) ────────────────────────────────────────────
    # Sempre preenchido pelo diagnóstico determinístico. Em `ia_modo="on"`,
    # o auditor pode substituir os campos principais quando a confiança for
    # suficiente; as sugestões cruas da IA ficam em `*_ia`.
    diagnostico: str = ""
    nivel_risco: str = ""            # baixo | medio | alto
    recomendacao: str = ""           # aceitar | revisar | rejeitar
    justificativa: str = ""
    fatores_risco: list[str] = field(default_factory=list)
    diagnostico_origem: str = ""     # REGRA | IA
    diagnostico_ia: str = ""
    nivel_risco_ia: str = ""
    recomendacao_ia: str = ""
    justificativa_ia: str = ""
    confianca_diagnostico_ia: float = 0.0

@dataclass
class RelatorioPorFase:
    fase: int
    descricao: str
    total_origem: int
    total_alvo: int
    conciliados_origem: int
    conciliados_alvo: int
    matches_11: int
    matches_1n: int
    matches_nm: int
    tempo_segundos: float

    @property
    def taxa_conciliacao_origem(self) -> float:
        if self.total_origem == 0:
            return 0.0
        return (self.conciliados_origem / self.total_origem) * 100