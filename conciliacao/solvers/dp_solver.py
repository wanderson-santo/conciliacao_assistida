"""
Solver de Programação Dinâmica para o problema de Subset Sum (Soma de Subconjuntos).
Otimizado para trabalhar com valores inteiros (centavos).
"""

from __future__ import annotations
import time
import numpy as np
from conciliacao.solvers.base import SolverResult, SolverStats

class DPSolver:
    """
    Implementa a solução de Subset Sum via Programação Dinâmica.
    Complexidade: O(n * alvo), onde 'alvo' é o valor em centavos.
    Extremamente eficiente para valores de alvo moderados.
    """
    
    def resolver(self, valores: list[int], alvo: int, tolerancia: int = 0) -> SolverResult:
        inicio = time.time()
        
        for t in range(-tolerancia, tolerancia + 1):
            alvo_ajustado = alvo + t
            if alvo_ajustado < 0: continue
            
            indices = self._subset_sum_dp(valores, alvo_ajustado)
            if indices is not None:
                res = SolverResult(
                    indices=indices,
                    valor_total=alvo_ajustado,
                    diferenca=t
                )
                res.stats = SolverStats(
                    tempo_segundos=time.time() - inicio,
                    metodo="DP"
                )
                return res
        
        res = SolverResult(indices=None)
        res.stats = SolverStats(tempo_segundos=time.time() - inicio, metodo="DP")
        return res

    def _subset_sum_dp(self, valores: list[int], alvo: int) -> list[int] | None:
        """
        Algoritmo DP com reconstrução de caminho.
        """
        n = len(valores)
        # dp[i] armazena o índice do valor que permitiu chegar à soma i
        dp = np.full(alvo + 1, -1, dtype=int)
        dp[0] = -2 # Marcador para a soma zero
        
        for idx, v in enumerate(valores):
            if v > alvo: continue
            # Percorremos de trás para frente para evitar usar o mesmo item múltiplas vezes
            for s in range(alvo, v - 1, -1):
                if dp[s] == -1 and dp[s - v] != -1:
                    dp[s] = idx
                    if dp[alvo] != -1:
                        # Reconstruir o caminho
                        resultado = []
                        curr = alvo
                        while curr > 0:
                            item_idx = dp[curr]
                            resultado.append(item_idx)
                            curr -= valores[item_idx]
                        return resultado
        return None
