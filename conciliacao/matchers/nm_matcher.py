"""
Conciliação N:M usando algoritmo Meet in the Middle aprimorado.
"""
from __future__ import annotations
import bisect
import logging
from itertools import combinations
from collections import defaultdict
from math import comb
import numpy as np
import pandas as pd
from conciliacao.core.models import ResultadoMatch, TipoMatch
from conciliacao.matchers.base import Matcher
from conciliacao.core.utils.money import para_centavos
from conciliacao.core.utils.scoring import calcular_score_match

logger = logging.getLogger(__name__)

# Limite de segurança para o total de combinações geradas por lançamento em
# cada lado (razão/extrato). Acima disso, o algoritmo é O(2^n) na prática e
# pode travar o processamento por horas sem aviso. Quando o limite é
# atingido, o conjunto de candidatos é reduzido priorizando proximidade de
# data, e um aviso de auditoria é emitido.
MAX_COMBINACOES_POR_LADO = 50_000


class NMMatcher(Matcher):
    def __init__(self, tolerancia: float = 0.01, janela_dias: int = 25, max_elementos_grupo: int = 4, config: ConciliacaoConfig | None = None):
        super().__init__(tolerancia, janela_dias, config)
        self.max_elementos_grupo = max_elementos_grupo

    def _limitar_por_explosao_combinatoria(
        self, cands: list[int], datas: np.ndarray, data_ref, linha_ref, lado: str,
    ) -> list[int]:
        """
        Se o número de combinações possíveis (soma de C(n,k) para
        k=1..max_elementos_grupo) ultrapassar MAX_COMBINACOES_POR_LADO,
        reduz a lista de candidatos priorizando os mais próximos da data
        de referência, e registra um aviso de auditoria.
        """
        n = len(cands)
        k_max = min(self.max_elementos_grupo, n)
        total = sum(comb(n, k) for k in range(1, k_max + 1))
        if total <= MAX_COMBINACOES_POR_LADO:
            return cands

        # Reduz gradualmente até o total de combinações ficar dentro do limite
        cands_ordenados = sorted(cands, key=lambda idx: abs(datas[idx] - data_ref))
        lo, hi = 1, n
        while lo < hi:
            mid = (lo + hi + 1) // 2
            k_max_mid = min(self.max_elementos_grupo, mid)
            total_mid = sum(comb(mid, k) for k in range(1, k_max_mid + 1))
            if total_mid <= MAX_COMBINACOES_POR_LADO:
                lo = mid
            else:
                hi = mid - 1

        reduzido = cands_ordenados[:lo]
        self.avisos.append(
            f"Linha Excel {linha_ref}: {n} candidatos do lado {lado} dentro da janela "
            f"temporal geravam combinações demais (>{MAX_COMBINACOES_POR_LADO}) para "
            f"max_elementos_nm={self.max_elementos_grupo}. Reduzido para os {lo} "
            f"candidatos mais próximos por data — combinações envolvendo os demais "
            f"não foram testadas nesta fase."
        )
        return reduzido

    def _executar(self, df_origem: pd.DataFrame, df_alvo: pd.DataFrame) -> tuple[list[ResultadoMatch], np.ndarray, np.ndarray]:
        origem_conciliada = np.zeros(len(df_origem), dtype=bool)
        alvo_conciliado   = np.zeros(len(df_alvo),   dtype=bool)
        matches: list[ResultadoMatch] = []

        orig_datas = df_origem["Data"].values
        orig_vals  = df_origem["Valor"].values
        alvo_datas = df_alvo["Data"].values
        alvo_vals  = df_alvo["Valor"].values
        alvo_sinais = np.sign(alvo_vals)

        janela = np.timedelta64(self.janela_dias, "D")
        n_avisos_explosao = 0

        for i in range(len(df_origem)):
            if i % 50 == 0:
                self._checar_cancelamento()

            if origem_conciliada[i]: continue

            data_ref = orig_datas[i]
            sinal_ref = np.sign(orig_vals[i])
            linha_ref = (df_origem.at[df_origem.index[i], "_linha_excel"]
                         if "_linha_excel" in df_origem.columns else df_origem.index[i] + 2)

            mask_o = (np.abs(orig_datas - data_ref) <= janela) & (~origem_conciliada) & (np.sign(orig_vals) == sinal_ref)
            cands_o = np.where(mask_o)[0].tolist()

            mask_a = (np.abs(alvo_datas - data_ref) <= janela) & (~alvo_conciliado) & (alvo_sinais == sinal_ref)
            cands_a = np.where(mask_a)[0].tolist()

            if not cands_o or not cands_a: continue

            # Proteção contra estouro combinatório (O(2^n) na prática).
            # Limitamos o detalhamento a 20 avisos individuais para não poluir
            # o log em bases grandes, mas a proteção em si continua ativa.
            avisos_antes = len(self.avisos)
            if n_avisos_explosao <= 20:
                cands_o = self._limitar_por_explosao_combinatoria(
                    cands_o, orig_datas, data_ref, linha_ref, "razão")
                cands_a = self._limitar_por_explosao_combinatoria(
                    cands_a, alvo_datas, data_ref, linha_ref, "extrato")
            else:
                if sum(comb(len(cands_o), k) for k in range(1, min(self.max_elementos_grupo, len(cands_o)) + 1)) > MAX_COMBINACOES_POR_LADO:
                    cands_o = sorted(cands_o, key=lambda idx: abs(orig_datas[idx] - data_ref))[:30]
                if sum(comb(len(cands_a), k) for k in range(1, min(self.max_elementos_grupo, len(cands_a)) + 1)) > MAX_COMBINACOES_POR_LADO:
                    cands_a = sorted(cands_a, key=lambda idx: abs(alvo_datas[idx] - data_ref))[:30]
            if len(self.avisos) > avisos_antes:
                n_avisos_explosao += 1

            # Caching Inteligente de Combinações:
            # Em janelas deslizantes, muitos lançamentos compartilham os mesmos candidatos.
            # Pré-calculamos as combinações da origem apenas quando o conjunto de candidatos muda.
            #
            # IMPORTANTE: a chave do cache precisa ser o conjunto de ÍNDICES dos
            # candidatos, não os seus valores. Em dados financeiros é comum haver
            # valores duplicados (ex.: várias transferências de R$ 1.000,00);
            # usar apenas os valores como chave faria com que duas iterações com
            # candidatos diferentes, mas com o mesmo multiconjunto de valores,
            # reaproveitassem combinações que apontam para os ÍNDICES ORIGINAIS
            # ERRADOS — conciliando o lançamento errado silenciosamente.
            chave_cands_o = tuple(sorted(cands_o))
            if not hasattr(self, "_nm_cache"):
                self._nm_cache = {}

            if chave_cands_o in self._nm_cache:
                somas_orig = self._nm_cache[chave_cands_o]
            else:
                somas_orig = defaultdict(list)
                for k in range(1, min(self.max_elementos_grupo + 1, len(cands_o) + 1)):
                    for combo in combinations(cands_o, k):
                        soma_int = sum(para_centavos(orig_vals[idx]) for idx in combo)
                        somas_orig[soma_int].append(combo)
                self._nm_cache[chave_cands_o] = somas_orig

            # Chaves ordenadas para busca por tolerância via bisect
            chaves_ordenadas = sorted(somas_orig.keys())
            tolerancia_int = para_centavos(self.tolerancia)

            match_found = False
            # Tentamos combinações do alvo
            for k in range(1, min(self.max_elementos_grupo + 1, len(cands_a) + 1)):
                if match_found: break
                for combo_a in combinations(cands_a, k):
                    if match_found: break
                    soma_a_int = sum(para_centavos(alvo_vals[idx]) for idx in combo_a)

                    # Busca por proximidade dentro da tolerância usando bisect
                    esq = bisect.bisect_left(chaves_ordenadas, soma_a_int - tolerancia_int)
                    dir_ = bisect.bisect_right(chaves_ordenadas, soma_a_int + tolerancia_int)

                    for soma_o_int in chaves_ordenadas[esq:dir_]:
                        for combo_o in somas_orig[soma_o_int]:
                            # Validação de disponibilidade (os itens podem ter sido usados em outro match nesta mesma iteração)
                            if any(origem_conciliada[idx] for idx in combo_o) or any(alvo_conciliado[idx] for idx in combo_a):
                                continue

                            # Evita capturar 1:1, 1:N ou N:1 que deveriam ter sido pegos em fases anteriores
                            if len(combo_o) == 1 or len(combo_a) == 1:
                                continue

                            for idx in combo_o: origem_conciliada[idx] = True
                            for idx in combo_a: alvo_conciliado[idx] = True

                            valor_o = sum(orig_vals[idx] for idx in combo_o)
                            valor_a = sum(alvo_vals[idx] for idx in combo_a)
                            
                            # Cálculo do Score Multicritério para N:M
                            score, detalhes = 100.0, "N:M"
                            if self.config:
                                score, detalhes = calcular_score_match(
                                    valor_origem=valor_o,
                                    valor_alvo=valor_a,
                                    data_origem=data_ref,
                                    datas_alvo=[np.datetime64(d) for d in df_alvo.iloc[list(combo_a)]["Data"]],
                                    texto_origem=df_origem.at[df_origem.index[combo_o[0]], self.config.coluna_texto_razao] if self.config.coluna_texto_razao in df_origem.columns else "",
                                    textos_alvo=df_alvo.iloc[list(combo_a)][self.config.coluna_texto_extrato].tolist() if self.config.coluna_texto_extrato in df_alvo.columns else [""],
                                    config=self.config,
                                    n_origem=len(combo_o),
                                    n_alvo=len(combo_a),
                                    id_origem=df_origem.at[df_origem.index[combo_o[0]], self.config.coluna_id_razao] if self.config.coluna_id_razao in df_origem.columns else "",
                                    ids_alvo=df_alvo.iloc[list(combo_a)][self.config.coluna_id_extrato].tolist() if self.config.coluna_id_extrato in df_alvo.columns else [""]
                                )

                            matches.append(ResultadoMatch(
                                indices_origem=[df_origem.index[idx] for idx in combo_o],
                                indices_alvo=[df_alvo.index[idx] for idx in combo_a],
                                valor_origem=valor_o,
                                valor_alvo=valor_a,
                                diferenca=round(valor_o - valor_a, 2),
                                tipo_match=TipoMatch.N_PARA_M,
                                fase=self._fase,
                                score=score,
                                detalhes_score=detalhes
                            ))
                            match_found = True
                            break
                        if match_found: break

        if n_avisos_explosao > 20:
            self.avisos.append(
                f"Total de {n_avisos_explosao} lançamentos tiveram candidatos reduzidos "
                f"por proteção contra estouro combinatório (apenas os 20 primeiros foram "
                f"detalhados acima)."
            )

        return matches, origem_conciliada, alvo_conciliado
