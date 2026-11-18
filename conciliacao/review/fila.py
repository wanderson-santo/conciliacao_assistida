"""
Fila de revisão humana (Etapa 4): ponte entre o `ResultadoFinal` do
pipeline e o SQLite de persistência.

Responsabilidades:

- transformar as `Sugestoes` do motor em registros com **identidade estável**
  (tipo + linhas originais do Excel) para que decisões sobrevivam a novas
  execuções dos mesmos arquivos;
- sincronizar a fila sem sobrescrever decisões já tomadas;
- expor a API de decisão (aprovar / rejeitar / ajustar / reverter) com
  analista, comentário, timestamp e histórico.

A fila **nunca altera o resultado da conciliação**: ela é apenas o livro
de registro do que o analista decidiu fazer com as sugestões.
"""

from __future__ import annotations

import logging
from pathlib import Path

from conciliacao.review.store import (
    STATUS_DECIDIDOS,
    STATUS_REVISAO,
    ArmazemRevisao,
    RevisaoRegistro,
    chave_sugestao,
    linhas_de,
)

logger = logging.getLogger(__name__)

# Campos de configuração guardados na execução para rastreabilidade.
_CONFIG_RASTREADA = (
    "tolerancia", "janela_dias", "max_candidatos", "executar_nm",
    "score_min_11", "margem_min_11", "score_min_1n", "margem_min_1n",
    "max_itens_1n_auto", "max_dispersao_dias_1n",
    "sugerir_residual", "sugerir_nm", "max_grupos_nm",
    "ia_modo", "ia_provedor", "ia_modelo", "ia_sugestoes_escopo",
    "aplicar_decisoes_revisao",
)


class FilaRevisao:
    """API de alto nível da fila de revisão do analista."""

    def __init__(
        self,
        caminho_db: str | Path,
        hash_razao: str = "",
        hash_extrato: str = "",
    ):
        self.caminho_db = str(caminho_db)
        self.armazem = ArmazemRevisao(self.caminho_db)
        self._hash_razao = hash_razao or ""
        self._hash_extrato = hash_extrato or ""
        self._resolvido = bool(self._hash_razao and self._hash_extrato)

    # ── Contexto (conjunto de arquivos) ──────────────────────────────────

    @classmethod
    def de_resultado(cls, resultado, caminho_db: str | None = None) -> "FilaRevisao":
        cfg = getattr(resultado, "config", None)
        caminho = caminho_db or getattr(cfg, "revisao_db", "") or ""
        if not caminho:
            raise ValueError(
                "config.revisao_db está vazio: informe o caminho do banco "
                "SQLite da fila de revisão.")
        return cls(
            caminho,
            hash_razao=str(getattr(resultado, "hash_razao", "") or ""),
            hash_extrato=str(getattr(resultado, "hash_extrato", "") or ""),
        )

    def contexto(self) -> tuple[str, str]:
        """
        Devolve (hash_razao, hash_extrato) do banco.

        Se não foram informados (uso avulso, ex.: CLI), resolve
        automaticamente quando há exatamente um conjunto de arquivos no
        banco; com vários, pede a identificação explícita.
        """
        if self._resolvido:
            return self._hash_razao, self._hash_extrato

        datasets = self.armazem.datasets()
        if not datasets:
            # Banco novo/sem sugestões: contexto vazio é válido para leitura.
            self._resolvido = True
            return "", ""
        if len(datasets) > 1:
            detalhe = ", ".join(
                f"{d['sugestoes']} sugestões em {d['atualizado_em']}"
                for d in datasets[:5])
            raise RuntimeError(
                f"o banco '{self.caminho_db}' contém {len(datasets)} conjuntos "
                f"de arquivos ({detalhe}). Identifique o conjunto com "
                f"hash_razao/hash_extrato (ex.: via --arquivo-razao e "
                f"--arquivo-extrato na CLI).")
        self._hash_razao = datasets[0]["hash_razao"]
        self._hash_extrato = datasets[0]["hash_extrato"]
        self._resolvido = True
        return self._hash_razao, self._hash_extrato

    def definir_contexto(self, hash_razao: str, hash_extrato: str) -> None:
        self._hash_razao = hash_razao or ""
        self._hash_extrato = hash_extrato or ""
        self._resolvido = bool(self._hash_razao and self._hash_extrato)

    # ── Sincronização com o resultado ────────────────────────────────────

    @staticmethod
    def registros_de(resultado, df_razao=None, df_extrato=None) -> list[RevisaoRegistro]:
        """Converte `resultado.sugestoes` em registros da fila."""
        df_r = df_razao if df_razao is not None else getattr(
            resultado, "df_razao_normalizado", None)
        df_e = df_extrato if df_extrato is not None else getattr(
            resultado, "df_extrato_normalizado", None)

        registros: dict[str, RevisaoRegistro] = {}
        for sugestao in getattr(resultado, "sugestoes", None) or []:
            linhas_r = linhas_de(df_r, getattr(sugestao, "indices_origem", []))
            linhas_e = linhas_de(df_e, getattr(sugestao, "indices_alvo", []))
            tipo = getattr(sugestao, "tipo", "")
            chave = chave_sugestao(tipo, linhas_r, linhas_e)
            registro = RevisaoRegistro(
                chave=chave,
                tipo=str(getattr(tipo, "value", tipo) or ""),
                origem=str(getattr(sugestao, "origem", "") or ""),
                ranking=int(getattr(sugestao, "ranking", 0) or 0),
                linhas_razao=",".join(str(x) for x in linhas_r),
                linhas_extrato=",".join(str(x) for x in linhas_e),
                qtd_razao=len(getattr(sugestao, "indices_origem", []) or []),
                qtd_extrato=len(getattr(sugestao, "indices_alvo", []) or []),
                soma_razao=float(getattr(sugestao, "valor_origem", 0.0) or 0.0),
                soma_extrato=float(getattr(sugestao, "valor_alvo", 0.0) or 0.0),
                diferenca=float(getattr(sugestao, "diferenca", 0.0) or 0.0),
                score=float(getattr(sugestao, "score", 0.0) or 0.0),
                confianca=float(
                    getattr(sugestao, "confianca_operacional", 0.0) or 0.0),
                nivel=str(getattr(sugestao, "nivel", "") or ""),
                motivos=" | ".join(getattr(sugestao, "motivos", []) or []),
            )
            # Colisão de chave = mesmo pareamento; mantém o de melhor ranking.
            anterior = registros.get(chave)
            if anterior is None or registro.ranking < anterior.ranking:
                registros[chave] = registro
        return list(registros.values())

    @staticmethod
    def _resumo_config(config) -> dict:
        if config is None:
            return {}
        return {
            campo: getattr(config, campo)
            for campo in _CONFIG_RASTREADA
            if hasattr(config, campo)
        }

    def sincronizar(self, resultado, df_razao=None, df_extrato=None) -> dict:
        """
        Grava as sugestões desta execução e devolve o resumo da fila.

        Decisões anteriores sobre as mesmas chaves são preservadas; uma nova
        execução também é registrada em `execucoes` para auditoria.
        """
        hash_razao = str(getattr(resultado, "hash_razao", "") or "")
        hash_extrato = str(getattr(resultado, "hash_extrato", "") or "")
        self.definir_contexto(hash_razao, hash_extrato)

        registros = self.registros_de(resultado, df_razao, df_extrato)
        resumo = self.armazem.sincronizar(
            registros, hash_razao=hash_razao, hash_extrato=hash_extrato)

        cfg = getattr(resultado, "config", None)
        execucao_id = self.armazem.registrar_execucao(
            hash_razao=hash_razao,
            hash_extrato=hash_extrato,
            arquivo_razao=str(getattr(cfg, "arquivo_razao", "") or ""),
            arquivo_extrato=str(getattr(cfg, "arquivo_extrato", "") or ""),
            matches=len(getattr(resultado, "matches", []) or []),
            sugestoes=resumo.get("total_fila", 0),
            pendentes=resumo.get("pendentes", 0),
            config=self._resumo_config(cfg),
        )
        resumo = dict(resumo)
        resumo["execucao_id"] = execucao_id
        resumo["arquivo_db"] = self.caminho_db
        resumo["status"] = "ok"
        logger.info(
            "Fila de revisão: %s sugestões | %s pendentes | %s decididas "
            "(db=%s)",
            resumo.get("total_fila", 0), resumo.get("pendentes", 0),
            resumo.get("decididas", 0), self.caminho_db,
        )
        return resumo

    # ── Consultas ────────────────────────────────────────────────────────

    def registros(self, status: str | None = None,
                  limite: int | None = None,
                  presentes_apenas: bool = True) -> list[RevisaoRegistro]:
        hash_razao, hash_extrato = self.contexto()
        if not hash_razao and not hash_extrato:
            return []
        return self.armazem.listar(
            hash_razao=hash_razao, hash_extrato=hash_extrato,
            status=status, presentes_apenas=presentes_apenas,
            limite=limite,
        )

    def pendentes(self) -> list[RevisaoRegistro]:
        return self.registros(status="pendente")

    def decididas(self) -> list[RevisaoRegistro]:
        return [r for r in self.registros() if r.status in STATUS_DECIDIDOS]

    def decisoes(self) -> dict[str, RevisaoRegistro]:
        """
        Decisões já tomadas no conjunto, indexadas por chave.

        Só inclui status decididos (`aprovado`/`rejeitado`/`ajustado`):
        ausência da chave significa "aguardando revisão", que é como a
        exportação sinaliza as sugestões ainda não vistas pelo analista.
        """
        hash_razao, hash_extrato = self.contexto()
        if not hash_razao and not hash_extrato:
            return {}
        return {
            r.chave: r for r in self.armazem.listar(
                hash_razao=hash_razao, hash_extrato=hash_extrato,
                presentes_apenas=False,
            ) if r.status in STATUS_DECIDIDOS
        }

    def resumo(self) -> dict:
        hash_razao, hash_extrato = self.contexto()
        dados = self.armazem.resumo(
            hash_razao=hash_razao or None, hash_extrato=hash_extrato or None)
        dados["arquivo_db"] = self.caminho_db
        return dados

    def historico(self, chave: str) -> list[dict]:
        hash_razao, hash_extrato = self.contexto()
        return self.armazem.historico(
            hash_razao=hash_razao, hash_extrato=hash_extrato, chave=chave)

    # ── Decisões ─────────────────────────────────────────────────────────

    def decidir(
        self,
        chave: str,
        status: str,
        analista: str = "",
        comentario: str = "",
        ajuste: dict | None = None,
    ) -> RevisaoRegistro:
        """
        Registra a decisão do analista para uma sugestão.

        Args:
            chave: chave estável da sugestão (use `registros()` para listar).
            status: `aprovado`, `rejeitado`, `ajustado` ou `pendente`
                (para reverter uma decisão).
            analista: identificação obrigatória para estados decididos.
            comentario: justificativa/observação livre.
            ajuste: dict com o ajuste feito (exigido em `ajustado`).
        """
        hash_razao, hash_extrato = self.contexto()
        if not hash_razao and not hash_extrato:
            raise KeyError("a fila está vazia: não há sugestões para decidir")
        return self.armazem.decidir(
            hash_razao=hash_razao,
            hash_extrato=hash_extrato,
            chave=chave,
            status=status,
            analista=analista,
            comentario=comentario,
            ajuste=ajuste,
        )

    def decidir_por_linhas(
        self,
        tipo,
        linhas_razao,
        linhas_extrato,
        status: str,
        analista: str = "",
        comentario: str = "",
        ajuste: dict | None = None,
    ) -> RevisaoRegistro:
        """Convenience: decisão identificada como no Excel (linhas)."""
        chave = chave_sugestao(tipo, linhas_razao, linhas_extrato)
        return self.decidir(
            chave, status, analista=analista, comentario=comentario,
            ajuste=ajuste)

    # ── Ciclo de vida ────────────────────────────────────────────────────

    def fechar(self) -> None:
        self.armazem.fechar()

    def __enter__(self) -> "FilaRevisao":
        return self

    def __exit__(self, *exc) -> None:
        self.fechar()


__all__ = [
    "FilaRevisao",
    "RevisaoRegistro",
    "STATUS_REVISAO",
    "STATUS_DECIDIDOS",
    "chave_sugestao",
    "linhas_de",
]
