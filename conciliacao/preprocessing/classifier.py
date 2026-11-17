"""
Classificador automático de lançamentos.
Cria uma coluna padronizada de classificação baseada em palavras-chave 
presentes no Razão (Texto) e no Extrato (Lançamento).
"""

import pandas as pd
import re

def classificar_lancamentos(df: pd.DataFrame, tipo: str, coluna_texto: str) -> pd.DataFrame:
    """
    Adiciona a coluna 'Classificacao' ao DataFrame baseada em regras semânticas.
    
    Args:
        df: DataFrame original
        tipo: 'RAZAO' ou 'EXTRATO'
        coluna_texto: Nome da coluna que contém a descrição/texto original
    """
    df = df.copy()
    
    def aplicar_regra(texto):
        if not isinstance(texto, str): return "OUTROS"
        t = texto.upper()
        
        if tipo == 'RAZAO':
            # Regras do Razão
            if any(x in t for x in ['TRANSF+', 'AV_CREDITO', 'PIX RECEBIDO', 'TED RECEBIDA']): return "RECEBIMENTOS"
            if 'TRANSF-' in t: return "EMPREENDIMENTOS IMOBIL"
            if any(x in t for x in ['TARIFA', 'TAR/', 'CUSTAS']): return "TARIFAS/CUSTAS"
            if any(x in t for x in ['15211', '341_0912_00000']): return "SALARIOS/BENEFICIOS"
            if 'AV_DEBITO' in t: return "FORNECEDORES"
        else:
            # Regras do Extrato
            if any(x in t for x in ['RECEBIMENTOS', 'RECEBIDAS', 'PIX RECEBIDO', 'TED RECEBIDA']): return "RECEBIMENTOS"
            if 'EMPREENDIMENTOS IMOBIL' in t: return "EMPREENDIMENTOS IMOBIL"
            if any(x in t for x in ['TARIFA', 'TAR/', 'CUSTAS']): return "TARIFAS/CUSTAS"
            if any(x in t for x in ['SALARIOS', 'BENEFICIOS', 'VALES']): return "SALARIOS/BENEFICIOS"
            if 'FORNECEDORES' in t: return "FORNECEDORES"
            
        return "OUTROS"

    if coluna_texto in df.columns:
        df["Classificacao"] = df[coluna_texto].apply(aplicar_regra)
    else:
        df["Classificacao"] = "OUTROS"
        
    return df
