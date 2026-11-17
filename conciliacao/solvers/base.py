"""
Interface base para solvers de soma de subconjuntos.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Optional, Protocol

@dataclass
class SolverStats:
    tempo_segundos: float = 0.0
    combinacoes_testadas: int = 0
    metodo: str = ""

@dataclass
class SolverResult:
    indices: Optional[list[int]] = None
    valor_total: int = 0
    diferenca: int = 0
    stats: SolverStats = field(default_factory=SolverStats)

class SubsetSumSolver(Protocol):
    def resolver(self, valores: list[int], target: int, tolerancia: int) -> SolverResult:
        ...
