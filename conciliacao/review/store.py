"""
Persistência da fila de revisão humana (Etapa 4 do plano).

Usa **SQLite da biblioteca padrão** (`sqlite3`) — nenhuma dependência nova.
O banco guarda, por conjunto de arquivos de entrada (hash do Razão + hash do
Extrato), cada sugestão gerada pelo motor e a decisão do analista sobre ela.

Duas garantias:

1. **A identidade da sugestão é estável entre execuções.** A chave é
   calculada a partir do TIPO e das LINHAS originais no Excel (não das
   posições do DataFrame), de modo que reexecutar os mesmos arquivos
   reaproveita as decisões já tomadas.
2. **Decisão humana não é sobrescrita.** Uma nova execução atualiza os
   dados do candidato (ranking, score, motivos) mas preserva status,
   analista, comentário e ajuste — a menos que o analista mude de ideia
   explicitamente. Sugestões que deixaram de existir saem da fila ativa
   mas permanecem no banco como histórico.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd

logger = logging.getLogger(__name__)

# ── Taxonomia de status ───────────────────────────────────────────────────

STATUS_REVISAO: tuple[str, ...] = (
    "pendente", "aprovado", "rejeitado", "ajustado",
)
STATUS_DECIDIDOS: tuple[str, ...] = ("aprovado", "rejeitado", "ajustado")

# Rótulo exibido ao analista no Excel. O valor armazenado no banco e na CLI
# continua sendo o status técnico (minúsculo), para filtragem e auditoria.
EXIBICAO_STATUS: dict[str, str] = {
    "pendente": "Aguardando revisão",
    "aprovado": "Aprovado",
    "rejeitado": "Rejeitado",
    "ajustado": "Ajustado",
}


def exibir_status(status: str | None) -> str:
    """Converte o status técnico no rótulo exibido ao analista."""
    return EXIBICAO_STATUS.get(status or "", "Aguardando revisão")

_STATUS_AJUSTE_EXIGE_CONTEUDO = "ajustado"


# ── Utilitários de identidade ─────────────────────────────────────────────

def _agora() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _normalizar_linhas(linhas) -> list[int]:
    """Aceita lista de inteiros ou string "2, 5" e devolve lista ordenada."""
    if linhas is None:
        return []
    if isinstance(linhas, str):
        linhas = [p.strip() for p in linhas.replace(";", ",").split(",")]
    valores: list[int] = []
    for item in linhas:
        try:
            valores.append(int(item))
        except (TypeError, ValueError):
            continue
    return sorted(set(valores))


def linhas_de(df: pd.DataFrame, indices) -> list[int]:
    """
    Converte índices internos nos **números de linha originais do Excel**.

    Os números de linha são a identidade que sobrevive a uma nova execução
    (o índice do DataFrame pode mudar com filtros/ordenações; a linha do
    arquivo não).
    """
    if df is None:
        return []
    linhas: list[int] = []
    for indice in indices or []:
        if indice not in df.index:
            continue
        if "_linha_excel" in df.columns:
            valor = df.at[indice, "_linha_excel"]
            try:
                linhas.append(int(valor))
                continue
            except (TypeError, ValueError):
                pass
        try:
            linhas.append(int(indice) + 2)
        except (TypeError, ValueError):
            continue
    return sorted(set(linhas))


def chave_sugestao(tipo, linhas_razao, linhas_extrato) -> str:
    """
    Chave estável de uma sugestão: hash curto de (tipo, linhas do Razão,
    linhas do Extrato). Idem para a mesma pareamento em qualquer execução
    dos mesmos arquivos, independentemente da ordem em que os índices
    apareceram na lista.
    """
    base = "|".join((
        str(getattr(tipo, "value", tipo) or ""),
        ",".join(str(x) for x in _normalizar_linhas(linhas_razao)),
        ",".join(str(x) for x in _normalizar_linhas(linhas_extrato)),
    ))
    return hashlib.sha1(base.encode("utf-8")).hexdigest()[:16]


# ── Registro ──────────────────────────────────────────────────────────────

@dataclass
class RevisaoRegistro:
    """Uma sugestão da fila, com o dado do motor e a decisão humana."""

    chave: str
    tipo: str = ""
    origem: str = ""
    ranking: int = 0
    linhas_razao: str = ""
    linhas_extrato: str = ""
    qtd_razao: int = 0
    qtd_extrato: int = 0
    soma_razao: float = 0.0
    soma_extrato: float = 0.0
    diferenca: float = 0.0
    score: float = 0.0
    confianca: float = 0.0
    nivel: str = ""
    motivos: str = ""

    # Decisão humana.
    status: str = "pendente"
    analista: str = ""
    comentario: str = ""
    ajuste: dict | None = None
    decidido_em: str = ""

    # Rastreabilidade.
    atualizado_em: str = ""
    presente: bool = True
    hash_razao: str = ""
    hash_extrato: str = ""

    @property
    def decidida(self) -> bool:
        return self.status in STATUS_DECIDIDOS

    @property
    def linhas_razao_lista(self) -> list[int]:
        return _normalizar_linhas(self.linhas_razao)

    @property
    def linhas_extrato_lista(self) -> list[int]:
        return _normalizar_linhas(self.linhas_extrato)


# ── Esquema ───────────────────────────────────────────────────────────────

_ESQUEMA = """
CREATE TABLE IF NOT EXISTS execucoes (
    execucao_id     TEXT PRIMARY KEY,
    hash_razao      TEXT NOT NULL,
    hash_extrato    TEXT NOT NULL,
    arquivo_razao   TEXT,
    arquivo_extrato TEXT,
    executado_em    TEXT NOT NULL,
    matches         INTEGER DEFAULT 0,
    sugestoes       INTEGER DEFAULT 0,
    pendentes       INTEGER DEFAULT 0,
    config_json     TEXT
);

CREATE TABLE IF NOT EXISTS revisoes (
    hash_razao     TEXT NOT NULL,
    hash_extrato   TEXT NOT NULL,
    chave          TEXT NOT NULL,
    tipo           TEXT,
    origem         TEXT,
    ranking        INTEGER DEFAULT 0,
    linhas_razao   TEXT,
    linhas_extrato TEXT,
    qtd_razao      INTEGER DEFAULT 0,
    qtd_extrato    INTEGER DEFAULT 0,
    soma_razao     REAL,
    soma_extrato   REAL,
    diferenca      REAL,
    score          REAL,
    confianca      REAL,
    nivel          TEXT,
    motivos        TEXT,
    status         TEXT NOT NULL DEFAULT 'pendente',
    analista       TEXT,
    comentario     TEXT,
    ajuste_json    TEXT,
    decidido_em    TEXT,
    atualizado_em  TEXT,
    presente       INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (hash_razao, hash_extrato, chave)
);

CREATE TABLE IF NOT EXISTS historico (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    hash_razao  TEXT NOT NULL,
    hash_extrato TEXT NOT NULL,
    chave       TEXT NOT NULL,
    status_de   TEXT,
    status_para TEXT NOT NULL,
    analista    TEXT,
    comentario  TEXT,
    ajuste_json TEXT,
    em          TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_revisoes_status
    ON revisoes (hash_razao, hash_extrato, status, presente);
"""

_COLUNAS_DADOS = (
    "tipo", "origem", "ranking", "linhas_razao", "linhas_extrato",
    "qtd_razao", "qtd_extrato", "soma_razao", "soma_extrato", "diferenca",
    "score", "confianca", "nivel", "motivos",
)


# ── Armazenamento ─────────────────────────────────────────────────────────

class ArmazemRevisao:
    """Camada fina de SQLite: esquema, upsert e consultas."""

    def __init__(self, caminho: str | Path):
        self.caminho = str(caminho)
        if self.caminho != ":memory:":
            Path(self.caminho).expanduser().resolve().parent.mkdir(
                parents=True, exist_ok=True)
        caminho_real = Path(self.caminho).expanduser() if self.caminho != ":memory:" else self.caminho
        self._con = sqlite3.connect(str(caminho_real), check_same_thread=False)
        self._con.row_factory = sqlite3.Row
        self._con.executescript(_ESQUEMA)
        self._con.commit()

    def fechar(self) -> None:
        try:
            self._con.close()
        except Exception:  # pragma: no cover - defensivo
            pass

    def __enter__(self) -> "ArmazemRevisao":
        return self

    def __exit__(self, *exc) -> None:
        self.fechar()

    # ── Execuções ────────────────────────────────────────────────────────

    def registrar_execucao(
        self,
        *,
        hash_razao: str,
        hash_extrato: str,
        arquivo_razao: str = "",
        arquivo_extrato: str = "",
        matches: int = 0,
        sugestoes: int = 0,
        pendentes: int = 0,
        config: dict | None = None,
    ) -> str:
        """Registra uma execução (auditoria) e devolve o id gerado."""
        executado_em = _agora()
        # uuid: duas execuções no mesmo segundo (comum em testes e rodadas
        # rápidas) precisam de ids distintos.
        execucao_id = uuid.uuid4().hex[:16]
        config_json = ""
        if config:
            try:
                config_json = json.dumps(
                    config, ensure_ascii=False, sort_keys=True, default=str)
            except (TypeError, ValueError):
                config_json = ""
        self._con.execute(
            """
            INSERT INTO execucoes (
                execucao_id, hash_razao, hash_extrato, arquivo_razao,
                arquivo_extrato, executado_em, matches, sugestoes, pendentes,
                config_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (execucao_id, hash_razao, hash_extrato, arquivo_razao,
             arquivo_extrato, executado_em, matches, sugestoes, pendentes,
             config_json),
        )
        self._con.commit()
        return execucao_id

    def datasets(self) -> list[dict]:
        """Pares distintos de hashes presentes no banco."""
        linhas = self._con.execute(
            """
            SELECT hash_razao, hash_extrato,
                   COUNT(*)                       AS sugestoes,
                   SUM(CASE WHEN status = 'pendente' AND presente = 1
                            THEN 1 ELSE 0 END)    AS pendentes,
                   MAX(atualizado_em)             AS atualizado_em
            FROM revisoes
            GROUP BY hash_razao, hash_extrato
            ORDER BY atualizado_em DESC
            """
        ).fetchall()
        return [dict(l) for l in linhas]

    # ── Sincronização da fila ────────────────────────────────────────────

    def sincronizar(
        self,
        registros: list[RevisaoRegistro],
        *,
        hash_razao: str,
        hash_extrato: str,
    ) -> dict:
        """
        Grava as sugestões da execução atual preservando decisões existentes.

        Antes do upsert, todas as linhas do dataset são marcadas como
        `presente=0`; as que apareceram nesta execução voltam a `1`. Uma
        sugestão que sumiu sai da fila ativa mas continua no histórico.
        """
        agora = _agora()
        self._con.execute(
            "UPDATE revisoes SET presente = 0 "
            "WHERE hash_razao = ? AND hash_extrato = ?",
            (hash_razao, hash_extrato),
        )

        for reg in registros:
            colunas = ", ".join(_COLUNAS_DADOS)
            casas = ", ".join("?" for _ in _COLUNAS_DADOS)
            valores = [getattr(reg, c) for c in _COLUNAS_DADOS]
            # A decisão (status/analista/comentario/ajuste) NÃO entra no
            # UPDATE: o upsert só renova os dados do candidato.
            self._con.execute(
                f"""
                INSERT INTO revisoes (
                    hash_razao, hash_extrato, chave, {colunas},
                    status, analista, comentario, ajuste_json, decidido_em,
                    atualizado_em, presente
                ) VALUES (?, ?, ?, {casas}, 'pendente', '', '', NULL, '', ?, 1)
                ON CONFLICT(hash_razao, hash_extrato, chave) DO UPDATE SET
                    {", ".join(f"{c} = excluded.{c}" for c in _COLUNAS_DADOS)},
                    atualizado_em = excluded.atualizado_em,
                    presente = 1
                """,
                [hash_razao, hash_extrato, reg.chave, *valores, agora],
            )

        self._con.commit()
        return self.resumo(hash_razao=hash_razao, hash_extrato=hash_extrato)

    # ── Consultas ────────────────────────────────────────────────────────

    @staticmethod
    def _registro(linha: sqlite3.Row) -> RevisaoRegistro:
        dados = dict(linha)
        ajuste_json = dados.pop("ajuste_json", None)
        try:
            ajuste = json.loads(ajuste_json) if ajuste_json else None
        except (TypeError, ValueError):
            ajuste = None
        dados["ajuste"] = ajuste
        dados["presente"] = bool(dados.get("presente", 1))
        return RevisaoRegistro(**{
            k: v for k, v in dados.items()
            if k in RevisaoRegistro.__dataclass_fields__
        })

    def listar(
        self,
        *,
        hash_razao: str,
        hash_extrato: str,
        status: str | None = None,
        presentes_apenas: bool = True,
        limite: int | None = None,
        ordenar: str = "ranking",
    ) -> list[RevisaoRegistro]:
        if status is not None and status not in STATUS_REVISAO:
            raise ValueError(
                f"status inválido: '{status}'. Use um de {STATUS_REVISAO}")
        clausulas = ["hash_razao = ?", "hash_extrato = ?"]
        params: list = [hash_razao, hash_extrato]
        if presentes_apenas:
            clausulas.append("presente = 1")
        if status is not None:
            clausulas.append("status = ?")
            params.append(status)
        ordem = {
            "ranking": "ranking ASC, chave ASC",
            "status": "status ASC, ranking ASC",
            "tipo": "tipo ASC, ranking ASC",
        }.get(ordenar, "ranking ASC, chave ASC")
        sql = (f"SELECT * FROM revisoes WHERE {' AND '.join(clausulas)} "
               f"ORDER BY {ordem}")
        if limite and limite > 0:
            sql += " LIMIT ?"
            params.append(int(limite))
        linhas = self._con.execute(sql, params).fetchall()
        return [self._registro(l) for l in linhas]

    def obter(self, *, hash_razao: str, hash_extrato: str,
              chave: str) -> RevisaoRegistro | None:
        linha = self._con.execute(
            "SELECT * FROM revisoes WHERE hash_razao = ? AND hash_extrato = ? "
            "AND chave = ?",
            (hash_razao, hash_extrato, chave),
        ).fetchone()
        return self._registro(linha) if linha else None

    def resumo(self, *, hash_razao: str | None = None,
               hash_extrato: str | None = None) -> dict:
        """Contagem por status (e totais do dataset, quando informado)."""
        clausulas: list[str] = []
        params: list = []
        if hash_razao is not None and hash_extrato is not None:
            clausulas = ["hash_razao = ?", "hash_extrato = ?"]
            params = [hash_razao, hash_extrato]
        where = f"WHERE {' AND '.join(clausulas)}" if clausulas else ""
        linhas = self._con.execute(
            f"SELECT status, presente, COUNT(*) AS qtd FROM revisoes {where} "
            f"GROUP BY status, presente", params).fetchall()

        contagem = {s: 0 for s in STATUS_REVISAO}
        fora_da_fila = 0
        for linha in linhas:
            if not linha["presente"]:
                fora_da_fila += linha["qtd"]
                continue
            contagem[linha["status"]] += linha["qtd"]
        total_fila = sum(contagem.values())
        decididas = sum(contagem[s] for s in STATUS_DECIDIDOS)
        return {
            "total_fila": total_fila,
            "pendentes": contagem["pendente"],
            "aprovados": contagem["aprovado"],
            "rejeitados": contagem["rejeitado"],
            "ajustados": contagem["ajustado"],
            "decididas": decididas,
            "fora_da_fila": fora_da_fila,
            "taxa_revisao_pct": (
                round(100 * decididas / total_fila, 1) if total_fila else 0.0),
        }

    def historico(self, *, hash_razao: str, hash_extrato: str,
                  chave: str) -> list[dict]:
        linhas = self._con.execute(
            "SELECT status_de, status_para, analista, comentario, ajuste_json, em "
            "FROM historico WHERE hash_razao = ? AND hash_extrato = ? "
            "AND chave = ? ORDER BY id ASC",
            (hash_razao, hash_extrato, chave),
        ).fetchall()
        saida = []
        for linha in linhas:
            item = dict(linha)
            try:
                item["ajuste"] = (
                    json.loads(item.pop("ajuste_json")) if item.get("ajuste_json") else None)
            except (TypeError, ValueError):
                item["ajuste"] = None
                item.pop("ajuste_json", None)
            saida.append(item)
        return saida

    # ── Decisão ──────────────────────────────────────────────────────────

    def decidir(
        self,
        *,
        hash_razao: str,
        hash_extrato: str,
        chave: str,
        status: str,
        analista: str = "",
        comentario: str = "",
        ajuste: dict | None = None,
    ) -> RevisaoRegistro:
        """
        Registra a decisão do analista e o histórico da transição.

        - `pendente` reverte uma decisão anterior (o registro volta para a
          fila);
        - `ajustado` exige o conteúdo do ajuste (dict JSON-serializável);
        - estados decididos exigem analista identificado.
        """
        if status not in STATUS_REVISAO:
            raise ValueError(
                f"status inválido: '{status}'. Use um de {STATUS_REVISAO}")

        registro = self.obter(
            hash_razao=hash_razao, hash_extrato=hash_extrato, chave=chave)
        if registro is None:
            raise KeyError(
                f"sugestão '{chave}' não encontrada nesta execução")

        analista = (analista or "").strip()
        comentario = (comentario or "").strip()

        if status in STATUS_DECIDIDOS and not analista:
            raise ValueError(
                f"status '{status}' exige identificar o analista")

        ajuste_json = None
        if status == _STATUS_AJUSTE_EXIGE_CONTEUDO:
            if not isinstance(ajuste, dict) or not ajuste:
                raise ValueError(
                    "status 'ajustado' exige o campo 'ajuste' (dict) "
                    "descrevendo o ajuste feito pelo analista")
            try:
                ajuste_json = json.dumps(
                    ajuste, ensure_ascii=False, sort_keys=True, default=str)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"ajuste não é serializável em JSON: {exc}")
        elif status == "pendente":
            # Reverter limpa o ajuste: o candidato volta ao estado original.
            ajuste_json = None
        elif registro.ajuste is not None and status in STATUS_DECIDIDOS:
            # Mudou de 'ajustado' para outro estado: mantém o ajuste como
            # registro histórico apenas se continuar 'ajustado'; caso
            # contrário ele deixa de ser válido.
            ajuste_json = None

        agora = _agora()
        status_de = registro.status
        self._con.execute(
            """
            UPDATE revisoes
               SET status = ?, analista = ?, comentario = ?, ajuste_json = ?,
                   decidido_em = ?, atualizado_em = ?
             WHERE hash_razao = ? AND hash_extrato = ? AND chave = ?
            """,
            (status, analista if status != "pendente" else "",
             comentario if status != "pendente" else "",
             ajuste_json,
             agora if status != "pendente" else "",
             agora, hash_razao, hash_extrato, chave),
        )
        self._con.execute(
            """
            INSERT INTO historico (
                hash_razao, hash_extrato, chave, status_de, status_para,
                analista, comentario, ajuste_json, em
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (hash_razao, hash_extrato, chave, status_de, status,
             analista, comentario, ajuste_json, agora),
        )
        self._con.commit()

        novo = self.obter(
            hash_razao=hash_razao, hash_extrato=hash_extrato, chave=chave)
        logger.info(
            "Revisão: %s -> %s por %s (chave=%s, linhas razão=%s)",
            status_de, status, analista or "-", chave,
            novo.linhas_razao if novo else "?",
        )
        return novo  # type: ignore[return-value]
