import pandas as pd
import numpy as np

from collections import defaultdict
from itertools import combinations

from pulp import (
    LpProblem,
    LpVariable,
    lpSum,
    LpMinimize,
    LpBinary,
    PULP_CBC_CMD,
    LpStatusOptimal,
    value
)

# ==========================================================
# CONFIGURAÇÕES
# ==========================================================

TOL = 0.0        # tolerância mínima para lidar com float
JANELA_DIAS = 30
MAX_CANDIDATOS = 20

ARQUIVO_RAZAO = r"C:\Users\uandersoncelestino\Downloads\TESTE\BETRIAS_SP_06_26.xlsx"
ARQUIVO_EXTRATO = r"C:\Users\uandersoncelestino\Downloads\TESTE\RAZAO_ATUAL_10_07_1.xlsx"
ARQUIVO_SAIDA   = r"C:\Users\uandersoncelestino\Downloads\TESTE\resultado.xlsx"

# ==========================================================
# FUNÇÕES AUXILIARES
# ==========================================================

def arredondar(valor: float) -> float:
    return round(float(valor), 2)


# ==========================================================
# HEURÍSTICA RÁPIDA — evita o solver em ~70-80% dos casos
# ==========================================================

def tentativa_heuristica(valores, target, tol):
    """
    Tenta encontrar uma combinação de 1, 2 ou 3 itens
    cuja soma esteja dentro da tolerância do target.

    Retorna lista de índices ou None.
    """
    n = len(valores)

    # 1 item
    for i in range(n):
        if abs(valores[i] - target) <= tol:
            return [i]

    # 2 itens
    for i in range(n):
        for j in range(i + 1, n):
            if abs(valores[i] + valores[j] - target) <= tol:
                return [i, j]

    # 3 itens (limita a 15 candidatos para não explodir)
    limite = min(n, 15)
    for combo in combinations(range(limite), 3):
        i, j, k = combo
        if abs(valores[i] + valores[j] + valores[k] - target) <= tol:
            return [i, j, k]

    return None


# ==========================================================
# SOLVER PULP — subset sum via Programação Inteira
# ==========================================================

def encontrar_combinacao_pulp(valores, target, tolerancia=0.01):
    """
    Resolve o subset sum utilizando Programação Linear Inteira.
    Minimiza a quantidade de lançamentos cuja soma ≈ target.

    Retorna lista de índices selecionados ou None.
    """
    n = len(valores)
    if n == 0:
        return None

    # Heurística antes do solver
    resultado_heuristica = tentativa_heuristica(valores, target, tolerancia)
    if resultado_heuristica is not None:
        return resultado_heuristica

    # Solver PuLP
    modelo = LpProblem("Conciliacao", LpMinimize)

    x = [LpVariable(f"x_{i}", cat=LpBinary) for i in range(n)]

    soma = lpSum(valores[i] * x[i] for i in range(n))

    modelo += lpSum(x)                      # minimizar quantidade
    modelo += soma >= target - tolerancia
    modelo += soma <= target + tolerancia

    status = modelo.solve(PULP_CBC_CMD(msg=False))

    if status != LpStatusOptimal:
        return None

    selecionados = [i for i in range(n) if value(x[i]) > 0.5]

    return selecionados if selecionados else None


# ==========================================================
# CARREGAMENTO
# ==========================================================

print("Carregando planilhas...")

razao   = pd.read_excel(ARQUIVO_RAZAO)
extrato = pd.read_excel(ARQUIVO_EXTRATO)

# ==========================================================
# NORMALIZAÇÃO
# ==========================================================

print("Normalizando dados...")

for df in (razao, extrato):
    df["Data"]  = pd.to_datetime(df["Data"],  errors="coerce")
    df["Valor"] = pd.to_numeric(df["Valor"],  errors="coerce")

razao   = razao.dropna(subset=["Data", "Valor"]).reset_index(drop=True)
extrato = extrato.dropna(subset=["Data", "Valor"]).reset_index(drop=True)

# ==========================================================
# PRÉ-PROCESSAMENTO
# ==========================================================

extrato["abs_valor"] = extrato["Valor"].abs()
extrato["usado"]     = False

# Índice de valor → set (remoção O(1))
indice_valor: dict[float, set] = defaultdict(set)
for idx, row in extrato.iterrows():
    indice_valor[arredondar(row["abs_valor"])].add(idx)

ext_datas   = extrato["Data"].values
ext_valores = extrato["abs_valor"].values
ext_sinais  = np.sign(extrato["Valor"].values)   # ← sinal preservado

janela = np.timedelta64(JANELA_DIAS, "D")

# ==========================================================
# CONCILIAÇÃO
# ==========================================================

print("Iniciando conciliação...")

resultados        = []
razao_conciliada  = np.zeros(len(razao), dtype=bool)

for idx in range(len(razao)):

    registro    = razao.iloc[idx]
    valor_razao = abs(float(registro["Valor"]))
    sinal_razao = np.sign(float(registro["Valor"]))
    data_razao  = np.datetime64(registro["Data"])

    # ==================================================
    # FILTROS BASE: data + disponível + SINAL (CRÍTICO)
    # ==================================================

    mask_data  = np.abs(ext_datas - data_razao) <= janela
    mask_livre = ~extrato["usado"].values
    mask_sinal = ext_sinais == sinal_razao          # ← evita cruzar débito/crédito

    mask_base = mask_data & mask_livre & mask_sinal

    # ==================================================
    # MATCH 1:1
    # ==================================================

    chave     = arredondar(valor_razao)
    match_idx = None

    if chave in indice_valor:
        # Ordenar por proximidade de data dentro do índice
        candidatos_1x1 = sorted(
            indice_valor[chave],
            key=lambda i: abs(ext_datas[i] - data_razao)
        )
        for ei in candidatos_1x1:
            if mask_base[ei]:
                match_idx = [ei]
                break

    # ==================================================
    # MATCH N:N COM HEURÍSTICA + PULP
    # ==================================================

    if match_idx is None:

        mask_valor = ext_valores <= valor_razao + TOL

        candidatos = np.where(mask_base & mask_valor)[0]

        if len(candidatos) == 0:
            continue

        # Reduzir candidatos: ordenar por proximidade de VALOR,
        # depois por data como critério secundário
        if len(candidatos) > MAX_CANDIDATOS:
            score = (
                np.abs(ext_valores[candidatos] - valor_razao) * 1_000_000
                + np.abs(ext_datas[candidatos] - data_razao) / np.timedelta64(1, "D")
            )
            ordem      = np.argsort(score)
            candidatos = candidatos[ordem[:MAX_CANDIDATOS]]

        valores_candidatos = ext_valores[candidatos]

        combinacao = encontrar_combinacao_pulp(
            valores_candidatos,
            valor_razao,
            TOL
        )

        if combinacao is None:
            continue

        match_idx = [candidatos[i] for i in combinacao]

    # ==================================================
    # VALIDAÇÃO PÓS-CONCILIAÇÃO
    # ==================================================

    match     = extrato.loc[match_idx]
    diferenca = registro["Valor"] - match["Valor"].sum()

    if abs(diferenca) > TOL:
        continue   # descarta solução numericamente inválida

    # ==================================================
    # REGISTRAR CONCILIAÇÃO
    # ==================================================

    extrato.loc[match_idx, "usado"] = True

    for ei in match_idx:
        chave_ei = arredondar(ext_valores[ei])
        indice_valor[chave_ei].discard(ei)   # set.discard → sem KeyError

    razao_conciliada[idx] = True

    resultados.append({
        "Linha_Razao":      idx + 2,
        "Data_Razao":       registro["Data"],
        "Valor_Razao":      registro["Valor"],
        "Data_Min_Extrato": match["Data"].min(),
        "Data_Max_Extrato": match["Data"].max(),
        "Qtd_Lancamentos":  len(match),
        "Soma_Extrato":     match["Valor"].sum(),
        "Diferenca":        diferenca,
        "Status":           "Conciliado",
    })

# ==========================================================
# CONSOLIDAÇÃO DOS RESULTADOS
# ==========================================================

df_conciliados  = pd.DataFrame(resultados)

razao_pendente  = razao[~razao_conciliada].copy()
razao_pendente["Status"] = "Pendente"

extrato_pendente = extrato[~extrato["usado"]].copy()
extrato_pendente["Status"] = "Pendente"
extrato_pendente.drop(
    columns=["abs_valor", "usado"],
    inplace=True,
    errors="ignore"
)

# ==========================================================
# EXPORTAÇÃO
# ==========================================================

print("Exportando resultados...")

with pd.ExcelWriter(ARQUIVO_SAIDA, engine="openpyxl") as writer:
    df_conciliados.to_excel(writer,  sheet_name="Conciliados",       index=False)
    razao_pendente.to_excel(writer,  sheet_name="Razao_Pendentes",   index=False)
    extrato_pendente.to_excel(writer, sheet_name="Extrato_Pendentes", index=False)

# ==========================================================
# RESUMO
# ==========================================================

print("\n=== Conciliação Finalizada ===\n")
print(f"Conciliados:         {len(df_conciliados)}")
print(f"Razão Pendentes:     {len(razao_pendente)}")
print(f"Extrato Pendentes:   {len(extrato_pendente)}")
print(f"\nArquivo gerado:      {ARQUIVO_SAIDA}")