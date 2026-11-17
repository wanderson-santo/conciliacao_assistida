"""
Exceções e utilitários de controle de execução da engine.
"""

from __future__ import annotations

import threading


class ConciliacaoCancelada(Exception):
    """
    Levantada internamente quando um cancelamento cooperativo é solicitado
    via `cancel_event`. Deve ser capturada pela camada de UI para tratar
    a interrupção de forma limpa (sem deixar arquivos parciais no destino
    final, sem processos "fantasma" continuando em segundo plano).
    """


def verificar_cancelamento(cancel_event: threading.Event | None) -> None:
    """
    Ponto de checagem cooperativa. Deve ser chamado periodicamente dentro
    de loops potencialmente longos (matchers, solver). Barato o suficiente
    para ser chamado a cada iteração do laço externo de cada matcher.
    """
    if cancel_event is not None and cancel_event.is_set():
        raise ConciliacaoCancelada("Execução cancelada pelo usuário.")
