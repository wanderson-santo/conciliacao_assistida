"""
Interface abstrata para todos os matchers.
Implementa o padrão Strategy — cada algoritmo de conciliação
é uma implementação independente e intercambiável.
"""

from __future__ import annotations

import logging
import threading
from abc import ABC, abstractmethod

import numpy as np
import pandas as pd

from conciliacao.core.models import ResultadoMatch
from conciliacao.core.exceptions import verificar_cancelamento
from conciliacao.config import ConciliacaoConfig

logger = logging.getLogger(__name__)


class Matcher(ABC):
    """
    Contrato para todo algoritmo de conciliação.

    Subclasses implementam `executar()` e retornam a lista de matches
    encontrados, além de arrays booleanos indicando quais registros
    foram conciliados em cada lado.
    """

    def __init__(self, tolerancia: float = 0.01, janela_dias: int = 25, config: ConciliacaoConfig | None = None):
        self.tolerancia  = tolerancia
        self.janela_dias = janela_dias
        self.config      = config
        self._fase       = 0
        # Avisos de auditoria coletados durante a execução (ex.: truncamento
        # de candidatos, limites combinatórios atingidos). O pipeline lê
        # este atributo após cada fase para agregar no relatório final.
        self.avisos: list[str] = []
        # Candidatos que o matcher encontrou, mas que o gate de confiança
        # não permitiu auto-aceitar. O pipeline os agrega para a futura
        # fila de sugestões/revisão humana.
        self.candidatos_rejeitados: list[dict] = []
        self._cancel_event: threading.Event | None = None

    @property
    def nome(self) -> str:
        return self.__class__.__name__

    def executar(
        self,
        df_origem: pd.DataFrame,
        df_alvo:   pd.DataFrame,
        fase:      int = 1,
        cancel_event: threading.Event | None = None,
    ) -> tuple[list[ResultadoMatch], np.ndarray, np.ndarray]:
        """
        Executa a conciliação de df_origem contra df_alvo.

        Args:
            cancel_event: se fornecido e setado, a execução é interrompida
                de forma cooperativa levantando ConciliacaoCancelada.

        Returns:
            matches:          Lista de ResultadoMatch encontrados
            origem_conciliada: Array bool (len == len(df_origem))
            alvo_conciliado:   Array bool (len == len(df_alvo))
        """
        self._fase = fase
        self.avisos = []
        self.candidatos_rejeitados = []
        self._cancel_event = cancel_event
        logger.info(f"[Fase {fase}] {self.nome} iniciado. "
                    f"Origem: {len(df_origem)} | Alvo: {len(df_alvo)}")

        matches, orig_mask, alvo_mask = self._executar(df_origem, df_alvo)

        logger.info(f"[Fase {fase}] {self.nome} concluído. "
                    f"Matches: {len(matches)} | "
                    f"Origem conciliada: {orig_mask.sum()} | "
                    f"Alvo conciliado: {alvo_mask.sum()}")
        for aviso in self.avisos:
            logger.warning(f"[Fase {fase}] {aviso}")

        return matches, orig_mask, alvo_mask

    @abstractmethod
    def _executar(
        self,
        df_origem: pd.DataFrame,
        df_alvo:   pd.DataFrame,
    ) -> tuple[list[ResultadoMatch], np.ndarray, np.ndarray]:
        """Implementação concreta de cada matcher."""
        ...

    def _checar_cancelamento(self) -> None:
        """Ponto de checagem cooperativa a ser chamado dentro dos loops longos."""
        verificar_cancelamento(self._cancel_event)

    # ── Utilitários compartilhados ─────────────────────────────────────────────

    @staticmethod
    def arredondar(valor: float) -> float:
        return round(float(valor), 2)

    def _filtrar_candidatos(
        self,
        df_alvo: pd.DataFrame,
        data_ref: np.datetime64,
        sinal:    float,
        mascara_livre: np.ndarray,
        alvo_datas:  np.ndarray,
        alvo_sinais: np.ndarray,
    ) -> np.ndarray:
        """Retorna máscara booleana de candidatos válidos por data/sinal/disponibilidade."""
        janela     = np.timedelta64(self.janela_dias, "D")
        mask_data  = np.abs(alvo_datas - data_ref) <= janela
        mask_sinal = alvo_sinais == sinal
        return mask_data & mask_sinal & mascara_livre