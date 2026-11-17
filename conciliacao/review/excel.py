"""
Reexportação do Excel com as decisões humanas.

Quando o analista registra decisões **depois** de uma execução (fila
persistida em SQLite), é possível atualizar a aba `Sugestoes_Analista` de um
arquivo já gerado sem rodar a conciliação de novo: as colunas de decisão são
regravadas a partir da fila.

A identidade usada para casar linha do Excel × registro da fila é a mesma do
motor: **tipo + números de linha originais** (que é justamente o que já está
escrito nas colunas `Tipo_Sugerido`, `Linhas_Razao` e `Linhas_Extrato`).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

ABA_SUGESTOES = "Sugestoes_Analista"

# Colunas gravadas/atualizadas na reexportação.
COLUNAS_DECISAO = (
    "Chave",
    "Status",
    "Analista",
    "Comentario",
    "Decidido_Em",
    "Ajuste",
)

_STATUS_PADRAO = "Aguardando revisão"
_COLUNAS_IDENTIDADE = ("Tipo_Sugerido", "Linhas_Razao", "Linhas_Extrato")


def _ajuste_texto(ajuste) -> str:
    if not ajuste:
        return ""
    if isinstance(ajuste, str):
        return ajuste
    try:
        return json.dumps(ajuste, ensure_ascii=False, sort_keys=True,
                          default=str)
    except (TypeError, ValueError):
        return str(ajuste)


def reexportar_decisoes(
    caminho_excel: str | Path,
    fila,
    aba: str = ABA_SUGESTOES,
) -> dict:
    """
    Grava/atualiza as colunas de decisão humana em um Excel existente.

    Args:
        caminho_excel: arquivo já exportado pelo `exportar_excel`.
        fila: `FilaRevisao` conectada ao banco com as decisões.
        aba: aba com as sugestões do analista.

    Returns:
        Estatísticas da reexportação (linhas atualizadas, decididas etc.).

    Raises:
        FileNotFoundError: arquivo inexistente.
        ValueError: arquivo sem a aba de sugestões ou sem as colunas de
            identidade necessárias para casar com a fila.
    """
    try:
        from openpyxl import load_workbook
    except ImportError as exc:  # pragma: no cover - dependência declarada
        raise RuntimeError(
            "openpyxl é necessário para reexportar o Excel. Instale com "
            "`pip install openpyxl` (requirements.txt).") from exc

    caminho = Path(caminho_excel)
    if not caminho.exists():
        raise FileNotFoundError(f"arquivo não encontrado: {caminho}")

    wb = load_workbook(caminho)
    if aba not in wb.sheetnames:
        raise ValueError(
            f"aba '{aba}' não encontrada em {caminho.name}. Abas "
            f"disponíveis: {', '.join(wb.sheetnames)}")

    ws = wb[aba]
    if ws.max_row < 2:
        return {"linhas": 0, "decididas": 0, "atualizadas": 0,
                "arquivo": str(caminho)}

    cabecalho = [celula.value for celula in ws[1]]
    colunas = {
        str(nome).strip(): pos
        for pos, nome in enumerate(cabecalho, start=1)
        if nome is not None and str(nome).strip()
    }

    faltantes = [c for c in _COLUNAS_IDENTIDADE if c not in colunas]
    if faltantes:
        raise ValueError(
            f"aba '{aba}' sem as colunas {faltantes}; não é possível "
            f"identificar as sugestões. Exporte novamente pelo pipeline.")

    # Acrescenta as colunas de decisão que ainda não existirem.
    proxima = ws.max_column + 1
    for nome in COLUNAS_DECISAO:
        if nome not in colunas:
            ws.cell(row=1, column=proxima, value=nome)
            colunas[nome] = proxima
            proxima += 1

    from conciliacao.review.store import chave_sugestao, exibir_status

    decisoes = fila.decisoes()
    atualizadas = 0
    decididas = 0
    pendentes = 0

    for linha in range(2, ws.max_row + 1):
        def valor(coluna: str):
            pos = colunas.get(coluna)
            return ws.cell(row=linha, column=pos).value if pos else None

        chave = chave_sugestao(
            valor("Tipo_Sugerido"),
            valor("Linhas_Razao"),
            valor("Linhas_Extrato"),
        )
        registro = decisoes.get(chave)
        if registro is None:
            status, analista = _STATUS_PADRAO, ""
            comentario, decidido_em, ajuste = "", "", ""
            pendentes += 1
        else:
            status = exibir_status(registro.status)
            analista = registro.analista or ""
            comentario = registro.comentario or ""
            decidido_em = registro.decidido_em or ""
            ajuste = _ajuste_texto(registro.ajuste)
            decididas += 1
            atualizadas += 1

        ws.cell(row=linha, column=colunas["Chave"], value=chave)
        ws.cell(row=linha, column=colunas["Status"], value=status)
        ws.cell(row=linha, column=colunas["Analista"], value=analista)
        ws.cell(row=linha, column=colunas["Comentario"], value=comentario)
        ws.cell(row=linha, column=colunas["Decidido_Em"], value=decidido_em)
        ws.cell(row=linha, column=colunas["Ajuste"], value=ajuste)

    wb.save(caminho)
    estatisticas = {
        "arquivo": str(caminho),
        "aba": aba,
        "linhas": max(ws.max_row - 1, 0),
        "atualizadas": atualizadas,
        "decididas": decididas,
        "pendentes": pendentes,
    }
    logger.info(
        "Reexportação de decisões em %s: %s linha(s), %s decidida(s)",
        caminho, estatisticas["linhas"], decididas,
    )
    return estatisticas


__all__ = ["reexportar_decisoes", "COLUNAS_DECISAO", "ABA_SUGESTOES"]
