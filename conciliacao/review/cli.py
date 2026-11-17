"""
CLI da fila de revisão humana.

Serve para registrar decisões sem depender da UI (a escolha da UI oficial
da revisão ainda é uma decisão pendente do plano):

    python -m conciliacao.review resumo
    python -m conciliacao.review listar
    python -m conciliacao.review listar --status aprovado
    python -m conciliacao.review decidir --ordem 3 --status aprovado \
        --analista "Maria" --comentario "Conferido no extrato"
    python -m conciliacao.review decidir --chave 1a2b3c --status ajustado \
        --analista "Maria" --ajuste '{"indices_alvo": [10, 11]}'
    python -m conciliacao.review reexportar Resultado_Conciliacao.xlsx
"""

from __future__ import annotations

import argparse
import json
import sys

from conciliacao.review.excel import reexportar_decisoes
from conciliacao.review.fila import FilaRevisao
from conciliacao.review.store import STATUS_REVISAO

DB_PADRAO = "revisoes.db"


# ── Helpers de saída ──────────────────────────────────────────────────────

def _tabela(registros) -> None:
    if not registros:
        print("(nenhuma sugestão)")
        return
    cabecalho = ("#", "chave", "tipo", "razao", "extrato", "score",
                 "status", "analista")
    linhas = [
        (
            str(pos),
            r.chave,
            r.tipo,
            r.linhas_razao or "-",
            r.linhas_extrato or "-",
            f"{r.score:.1f}",
            r.status,
            r.analista or "-",
        )
        for pos, r in enumerate(registros, start=1)
    ]
    larguras = [
        max(len(cabecalho[i]), *(len(l[i]) for l in linhas))
        for i in range(len(cabecalho))
    ]
    formato = "  ".join(f"{{:<{w}}}" for w in larguras)
    print(formato.format(*cabecalho))
    print(formato.format(*("-" * w for w in larguras)))
    for linha in linhas:
        print(formato.format(*linha))


def _abrir_fila(args) -> FilaRevisao:
    fila = FilaRevisao(args.db)
    if args.arquivo_razao or args.arquivo_extrato:
        if not (args.arquivo_razao and args.arquivo_extrato):
            raise ValueError(
                "informe --arquivo-razao E --arquivo-extrato juntos")
        from conciliacao.preprocessing.loader import calcular_hash_arquivo
        fila.definir_contexto(
            calcular_hash_arquivo(args.arquivo_razao),
            calcular_hash_arquivo(args.arquivo_extrato),
        )
    return fila


# ── Comandos ──────────────────────────────────────────────────────────────

def _cmd_resumo(args) -> int:
    with _abrir_fila(args) as fila:
        resumo = fila.resumo()
        datasets = fila.armazem.datasets()
    print(f"Banco: {args.db}")
    if len(datasets) != 1:
        print(f"Conjuntos de arquivos no banco: {len(datasets)}")
    for campo in ("total_fila", "pendentes", "aprovados", "rejeitados",
                  "ajustados", "decididas", "fora_da_fila",
                  "taxa_revisao_pct"):
        print(f"{campo:>18}: {resumo.get(campo)}")
    return 0


def _cmd_listar(args) -> int:
    with _abrir_fila(args) as fila:
        registros = fila.registros(
            status=args.status,
            limite=args.limite,
            presentes_apenas=not args.todas,
        )
    if args.status:
        registros = [r for r in registros if r.status == args.status]
    _tabela(registros)
    return 0


def _selecionar(fila: FilaRevisao, args):
    if args.chave:
        return args.chave
    if not args.ordem:
        raise ValueError("informe --chave ou --ordem")
    # `--ordem` é a posição na listagem com o filtro `--lista-status`
    # (pendente por padrão), igual a `python -m conciliacao.review listar`.
    registros = fila.registros(status=args.lista_status)
    if args.ordem < 1 or args.ordem > len(registros):
        raise ValueError(
            f"--ordem {args.ordem} fora do intervalo "
            f"(1..{len(registros)}) com filtro status={args.lista_status}")
    return registros[args.ordem - 1].chave


def _cmd_decidir(args) -> int:
    ajuste = None
    if args.ajuste:
        try:
            ajuste = json.loads(args.ajuste)
        except json.JSONDecodeError as exc:
            raise ValueError(f"--ajuste não é JSON válido: {exc}")

    with _abrir_fila(args) as fila:
        chave = _selecionar(fila, args)
        registro = fila.decidir(
            chave,
            status=args.status,
            analista=args.analista or "",
            comentario=args.comentario or "",
            ajuste=ajuste,
        )
    print(f"{registro.chave}: {registro.status}"
          + (f" por {registro.analista}" if registro.analista else "")
          + (f" em {registro.decidido_em}" if registro.decidido_em else ""))
    return 0


def _cmd_historico(args) -> int:
    with _abrir_fila(args) as fila:
        chave = args.chave or ""
        if not chave:
            raise ValueError("informe --chave")
        eventos = fila.historico(chave)
    if not eventos:
        print("(sem histórico)")
        return 0
    for evento in eventos:
        print(f"{evento['em']}  {evento['status_de'] or '-'} -> "
              f"{evento['status_para']}  {evento['analista'] or '-'}  "
              f"{evento['comentario'] or ''}")
    return 0


def _cmd_reexportar(args) -> int:
    with _abrir_fila(args) as fila:
        estatisticas = reexportar_decisoes(args.arquivo, fila, aba=args.aba)
    for campo, valor in estatisticas.items():
        print(f"{campo:>14}: {valor}")
    return 0


# ── Parser ────────────────────────────────────────────────────────────────

def montar_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m conciliacao.review",
        description="Fila de revisão humana da conciliação (status, "
                    "analista, comentário e reexportação do Excel).",
    )
    parser.add_argument("--db", default=DB_PADRAO,
                        help=f"caminho do SQLite (padrão: {DB_PADRAO})")
    parser.add_argument("--arquivo-razao",
                        help="Razão original (para identificar o conjunto "
                             "quando o banco tem vários)")
    parser.add_argument("--arquivo-extrato",
                        help="Extrato original (idem)")

    sub = parser.add_subparsers(dest="comando", required=True)

    sub.add_parser("resumo", help="Contagem por status")

    p_listar = sub.add_parser("listar", help="Mostra a fila")
    p_listar.add_argument("--status", choices=STATUS_REVISAO)
    p_listar.add_argument("--limite", type=int, default=0)
    p_listar.add_argument("--todas", action="store_true",
                          help="inclui sugestões de execuções anteriores que "
                               "já não estão na fila atual")

    p_decidir = sub.add_parser("decidir", help="Registra uma decisão")
    p_decidir.add_argument("--chave", help="chave da sugestão")
    p_decidir.add_argument("--ordem", type=int,
                           help="posição na listagem (1-based)")
    p_decidir.add_argument("--status", required=True, choices=STATUS_REVISAO)
    p_decidir.add_argument(
        "--lista-status", choices=STATUS_REVISAO, default="pendente",
        help="filtro usado para interpretar --ordem (padrão: pendente)")
    p_decidir.add_argument("--analista", default="",
                           help="obrigatório para aprovado/rejeitado/ajustado")
    p_decidir.add_argument("--comentario", default="")
    p_decidir.add_argument("--ajuste", default="",
                           help="JSON com o ajuste (exigido em 'ajustado')")

    p_hist = sub.add_parser("historico", help="Histórico de uma sugestão")
    p_hist.add_argument("--chave", required=True)

    p_re = sub.add_parser("reexportar",
                          help="Regrava decisões em um Excel existente")
    p_re.add_argument("arquivo", help="arquivo .xlsx já exportado")
    p_re.add_argument("--aba", default="Sugestoes_Analista")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = montar_parser()
    args = parser.parse_args(argv)
    comandos = {
        "resumo": _cmd_resumo,
        "listar": _cmd_listar,
        "decidir": _cmd_decidir,
        "historico": _cmd_historico,
        "reexportar": _cmd_reexportar,
    }
    try:
        return comandos[args.comando](args)
    except (ValueError, KeyError, RuntimeError, FileNotFoundError) as exc:
        print(f"erro: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
