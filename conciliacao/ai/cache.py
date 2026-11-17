"""Cache em disco para respostas de IA, evitando chamadas repetidas."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import threading
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)


class CacheIA:
    """
    Cache simples em JSON, com uma finalidade por arquivo (classificação,
    auditoria etc.).

    A chave inclui modelo + versão da taxonomia + conteúdo. Isso evita
    reutilizar respostas de um modelo ou de uma versão de prompt diferentes.
    """

    VERSAO_TAXONOMIA = "v1"

    def __init__(
        self,
        diretorio: str | Path,
        modelo: str = "",
        arquivo: str = "classificacao.json",
    ):
        self.diretorio = Path(diretorio).expanduser()
        self.modelo = modelo
        self.caminho = self.diretorio / arquivo
        self._lock = threading.Lock()
        self._dados: dict[str, dict] = {}
        self._carregar()

    def _carregar(self) -> None:
        if not self.caminho.exists():
            return
        try:
            with open(self.caminho, "r", encoding="utf-8") as f:
                dados = json.load(f)
            if isinstance(dados, dict):
                self._dados = dados
        except Exception:
            logger.warning(
                "Cache de IA corrompido em %s; iniciando vazio.",
                self.caminho, exc_info=True)

    def chave(self, texto_normalizado: str) -> str:
        base = f"{self.modelo}|{self.VERSAO_TAXONOMIA}|{texto_normalizado}"
        return hashlib.sha256(base.encode("utf-8")).hexdigest()

    def obter(self, texto_normalizado: str) -> dict | None:
        with self._lock:
            return self._dados.get(self.chave(texto_normalizado))

    def registrar(
        self,
        texto_normalizado: str,
        classificacao: str,
        confianca: float,
    ) -> None:
        with self._lock:
            self._dados[self.chave(texto_normalizado)] = {
                "classificacao": classificacao,
                "confianca": round(float(confianca), 4),
                "modelo": self.modelo,
                "registrado_em": datetime.now().isoformat(timespec="seconds"),
            }

    # ── API genérica (auditoria e agentes futuros) ────────────────────────

    def chave_conteudo(self, conteudo: str, versao: str = "v1") -> str:
        base = f"{self.modelo}|{versao}|{conteudo}"
        return hashlib.sha256(base.encode("utf-8")).hexdigest()

    def obter_por_chave(self, chave: str) -> dict | None:
        with self._lock:
            return self._dados.get(chave)

    def registrar_por_chave(self, chave: str, payload: dict) -> None:
        registro = dict(payload)
        registro.setdefault("modelo", self.modelo)
        registro["registrado_em"] = datetime.now().isoformat(
            timespec="seconds")
        with self._lock:
            self._dados[chave] = registro

    def salvar(self) -> None:
        if not self._dados:
            return
        with self._lock:
            dados = dict(self._dados)
        try:
            self.diretorio.mkdir(parents=True, exist_ok=True)
            fd, caminho_tmp = tempfile.mkstemp(
                prefix="cache_ia_", suffix=".json", dir=self.diretorio)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(dados, f, ensure_ascii=False, indent=1)
            os.replace(caminho_tmp, self.caminho)
        except Exception:
            logger.warning("Falha ao salvar cache de IA.", exc_info=True)
