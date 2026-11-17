"""
Implementações de solvers para o problema de soma de subconjuntos usando inteiros.
"""

import time
import logging
from itertools import combinations
from typing import Optional
from conciliacao.solvers.base import SolverResult, SolverStats

logger = logging.getLogger(__name__)

class HeuristicSolver:
    """
    Busca exaustiva para pequenos conjuntos usando inteiros e poda.
    """
    def __init__(self):
        self._cache = {}

    def resolver(self, valores: list[int], target: int, tolerancia: int) -> SolverResult:
        inicio = time.time()
        n = len(valores)
        stats = SolverStats(metodo="Heuristic (Int)")
        
        # Poda básica: se a soma de todos os positivos for menor que target - tol, impossível
        # (Assumindo valores positivos para simplificar, conforme o domínio financeiro usual aqui)
        
        for k in range(1, n + 1):
            for combo in combinations(range(n), k):
                stats.combinacoes_testadas += 1
                soma = sum(valores[i] for i in combo)
                diff = soma - target
                if abs(diff) <= tolerancia:
                    stats.tempo_segundos = time.time() - inicio
                    return SolverResult(indices=list(combo), valor_total=soma, diferenca=diff, stats=stats)
        
        stats.tempo_segundos = time.time() - inicio
        return SolverResult(stats=stats)

class ILPSolver:
    """
    Solver ILP usando PuLP, agora operando com inteiros para maior precisão.
    """
    def __init__(self, timeout: int = 30):
        self.timeout = timeout

    def resolver(self, valores: list[int], target: int, tolerancia: int) -> SolverResult:
        inicio = time.time()
        stats = SolverStats(metodo="ILP (Int)")
        
        try:
            from pulp import (
                LpProblem, LpVariable, lpSum, LpMinimize,
                LpBinary, PULP_CBC_CMD, LpStatusOptimal, value
            )
        except ImportError:
            logger.error("PuLP não instalado. Fallback para Heuristic.")
            return HeuristicSolver().resolver(valores, target, tolerancia)

        n = len(valores)
        if n == 0:
            return SolverResult(stats=stats)

        modelo = LpProblem("Conciliacao_Int", LpMinimize)
        x = [LpVariable(f"x_{i}", cat=LpBinary) for i in range(n)]
        soma = lpSum(valores[i] * x[i] for i in range(n))

        # Objetivo: minimizar número de elementos
        modelo += lpSum(x)

        # Restrições com inteiros
        modelo += soma >= target - tolerancia
        modelo += soma <= target + tolerancia

        try:
            status = modelo.solve(PULP_CBC_CMD(msg=False, timeLimit=self.timeout))
        except Exception:
            logger.error("Falha no CBC. Fallback para Heuristic.")
            return HeuristicSolver().resolver(valores, target, tolerancia)

        if status == LpStatusOptimal or (value(modelo.objective) is not None):
            indices = [i for i in range(n) if value(x[i]) > 0.5]
            if indices:
                soma_res = sum(valores[i] for i in indices)
                stats.tempo_segundos = time.time() - inicio
                return SolverResult(indices=indices, valor_total=soma_res, diferenca=soma_res - target, stats=stats)

        stats.tempo_segundos = time.time() - inicio
        return SolverResult(stats=stats)
