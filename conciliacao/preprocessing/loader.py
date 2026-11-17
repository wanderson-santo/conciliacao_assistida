"""
Carregamento, validação de schema e normalização dos arquivos de entrada.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)


def calcular_hash_arquivo(caminho: str | Path, algoritmo: str = "md5") -> str:
    """
    Calcula o hash de um arquivo em blocos (sem carregar tudo em memória).
    Usado para registrar, no relatório de auditoria, exatamente qual versão
    dos arquivos de entrada gerou um determinado resultado — importante
    porque o pipeline lê o arquivo de razão/extrato do disco e, se o
    arquivo for alterado entre execuções, o hash muda mesmo que o nome
    do arquivo permaneça o mesmo.
    """
    caminho = Path(caminho)
    h = hashlib.new(algoritmo)
    with open(caminho, "rb") as f:
        for bloco in iter(lambda: f.read(65536), b""):
            h.update(bloco)
    return h.hexdigest()


class SchemaError(ValueError):
    """Levantado quando o arquivo de entrada não possui o schema esperado."""


def validar_schema(df: pd.DataFrame, colunas: list[str], nome_arquivo: str) -> None:
    """
    Valida que o DataFrame possui as colunas obrigatórias.
    Levanta SchemaError com mensagem clara se estiver faltando.
    """
    ausentes = [c for c in colunas if c not in df.columns]
    if ausentes:
        raise SchemaError(
            f"Arquivo '{nome_arquivo}' não possui as colunas obrigatórias: {ausentes}.\n"
            f"Colunas encontradas: {list(df.columns)}"
        )


def detectar_duplicatas(
    df: pd.DataFrame,
    nome: str,
    coluna_data: str = "Data",
    coluna_valor: str = "Valor",
) -> pd.DataFrame:
    """
    Detecta e loga lançamentos duplicados por (coluna_data, coluna_valor).
    Retorna DataFrame com coluna '_duplicata' marcada.
    """
    chave = [coluna_data, coluna_valor]
    df = df.copy()
    df["_duplicata"] = df.duplicated(subset=chave, keep=False)
    n_duplicatas = df["_duplicata"].sum()

    if n_duplicatas > 0:
        logger.warning(
            f"[{nome}] {n_duplicatas} lançamentos potencialmente duplicados "
            f"(mesma Data e Valor). Verifique antes de prosseguir."
        )
        dupl = df[df["_duplicata"]][chave].value_counts().head(10)
        logger.debug(f"Top duplicatas:\n{dupl}")

    return df


def listar_abas_excel(caminho: str | Path) -> list[str]:
    """Retorna a lista de abas de um arquivo Excel."""
    try:
        xl = pd.ExcelFile(caminho)
        return xl.sheet_names
    except Exception as e:
        logger.error(f"Erro ao listar abas de {caminho}: {e}")
        return []

def ler_colunas_aba(caminho: str | Path, aba: str) -> list[str]:
    """Retorna a lista de colunas de uma aba específica."""
    try:
        df = pd.read_excel(caminho, sheet_name=aba, nrows=0)
        return df.columns.tolist()
    except Exception as e:
        logger.error(f"Erro ao ler colunas da aba {aba} em {caminho}: {e}")
        return []

def carregar_e_normalizar(
    caminho: str | Path,
    coluna_data: str,
    coluna_valor: str,
    aba: str | None = None,
) -> pd.DataFrame:
    """
    Carrega planilha Excel, valida schema, normaliza tipos e remove nulos.

    Args:
        caminho: Caminho para o arquivo .xlsx
        coluna_data: Nome REAL, na planilha do usuário, da coluna de data
            (pode ser diferente de "Data" — ex.: "Data Lançamento").
        coluna_valor: Nome REAL, na planilha do usuário, da coluna de valor
            (pode ser diferente de "Valor" — ex.: "Valor (R$)").
        aba: Nome da aba específica (opcional)

    Returns:
        DataFrame normalizado com índice sequencial e coluna _linha_excel
        preservando o número de linha original para auditoria. As colunas
        de data/valor mantêm o nome ORIGINAL da planilha (o pipeline as
        renomeia para os nomes internos "Data"/"Valor" em seguida).

    Raises:
        FileNotFoundError: Se o arquivo não existir.
        SchemaError: Se as colunas obrigatórias estiverem ausentes.
    """
    caminho = Path(caminho)
    nome = caminho.name

    if not caminho.exists():
        raise FileNotFoundError(f"Arquivo não encontrado: {caminho.resolve()}")

    logger.info(f"Carregando '{nome}' (aba: {aba})...")
    
    # Se aba for None, o pandas retorna um dict. 
    # Precisamos garantir que seja um DataFrame.
    try:
        df = pd.read_excel(caminho, sheet_name=aba)
        if isinstance(df, dict):
            # Se retornar um dict (acontece quando sheet_name=None), pegamos a primeira aba
            primeira_aba = list(df.keys())[0]
            logger.warning(f"  Nenhuma aba especificada. Usando a primeira encontrada: '{primeira_aba}'")
            df = df[primeira_aba]
    except Exception as e:
        raise SchemaError(f"Erro ao ler aba '{aba}' no arquivo '{nome}': {str(e)}")
        
    logger.info(f"  {len(df)} linhas brutas carregadas.")

    # Validar schema usando os nomes REAIS das colunas escolhidas pelo usuário
    # (podem ser diferentes de "Data"/"Valor" — esse é justamente o propósito
    # do mapeamento dinâmico de colunas).
    validar_schema(df, [coluna_data, coluna_valor], nome)

    # Preservar número de linha original (linha 1 = cabeçalho, linha 2 = primeiro dado)
    df["_linha_excel"] = df.index + 2

    # Normalizar tipos — usando as colunas mapeadas, não nomes fixos.
    df[coluna_data]  = pd.to_datetime(df[coluna_data],  errors="coerce")
    df[coluna_valor] = pd.to_numeric(df[coluna_valor], errors="coerce")

    # Remover nulos nas colunas críticas
    antes = len(df)
    df = df.dropna(subset=[coluna_data, coluna_valor])
    removidos = antes - len(df)
    if removidos > 0:
        logger.warning(f"  {removidos} linhas removidas por Data ou Valor nulos.")

    # Detectar duplicatas (apenas aviso, não remove)
    df = detectar_duplicatas(df, nome, coluna_data, coluna_valor)

    # Resetar índice mantendo rastreabilidade
    df = df.reset_index(drop=True)

    logger.info(f"  {len(df)} linhas válidas após normalização.")
    return df