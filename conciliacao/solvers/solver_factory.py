"""
Factory de solvers e implementações dos algoritmos de busca combinatorial.

SolverFactory decide qual solver usar baseado no tamanho do problema:
- HeuristicSolver:  Para n ≤ 8 (busca exaustiva total)
- ILPSolver:        Para n > 8 (programação linear inteira via PuLP)
"""

from __future__ import annotations
import logging
from typing import Optional
from conciliacao.solvers.implementations import HeuristicSolver, ILPSolver
from conciliacao.solvers.dp_solver import DPSolver
from conciliacao.solvers.base import SolverResult

logger = logging.getLogger(__name__)

class SolverFactory:
    """
    Factory que seleciona o solver adequado.
    Opera com inteiros (centavos) para evitar erros de precisão.
    """

    LIMIAR_HEURISTICA = 8

    def __init__(self, timeout_ilp: int = 30):
        self.timeout_ilp = timeout_ilp

    def criar(self, n_candidatos: int, alvo_centavos: int = 0):
        # 1. Se o alvo for pequeno (ex: < R$ 1.000,00), DP é extremamente rápido
        if 0 < alvo_centavos < 100000:
            return DPSolver()
            
        # 2. Se poucos itens, busca exaustiva
        if n_candidatos <= self.LIMIAR_HEURISTICA:
            return HeuristicSolver()
            
        # 3. Caso contrário, Programação Linear Inteira
        return ILPSolver(self.timeout_ilp)
