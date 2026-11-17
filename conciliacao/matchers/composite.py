from __future__ import annotations
import logging
import numpy as np
import pandas as pd
from conciliacao.config import ConciliacaoConfig
from conciliacao.core.confidence import avaliar_match_11, avaliar_match_1n
from conciliacao.core.models import ResultadoMatch, TipoMatch
from conciliacao.matchers.base import Matcher
from conciliacao.solvers.solver_factory import SolverFactory
from conciliacao.core.utils.money import para_centavos
from conciliacao.core.utils.scoring import (
    calcular_score_match,
    calcular_score_operacional,
)

logger = logging.getLogger(__name__)

class CompositeMatcher(Matcher):
    def __init__(self, tolerancia: float = 0.01, janela_dias: int = 25, max_candidatos: int = 35, config: ConciliacaoConfig | None = None):
        super().__init__(tolerancia, janela_dias, config)
        self.max_candidatos = max_candidatos
        self._solver_factory = SolverFactory()
        self._margem_cache: dict = {}

    def _calcular_scores(
        self,
        df_origem: pd.DataFrame,
        i: int,
        df_alvo: pd.DataFrame,
        idxs_alvo: list[int],
    ) -> tuple[float, str, float, str]:
        """
        Calcula o score ponderado (auditoria) e o score operacional (gate)
        para um conjunto de alvos de um único lançamento de origem.
        """
        if not self.config:
            return 100.0, "1:N", 100.0, "1:N"

        idx_orig = df_origem.index[i]
        valor_orig = float(df_origem.at[idx_orig, "Valor"])
        valor_alvo = float(df_alvo.iloc[idxs_alvo]["Valor"].sum())
        data_orig = np.datetime64(df_origem.at[idx_orig, "Data"])
        datas_alvo = [np.datetime64(d) for d in df_alvo.iloc[idxs_alvo]["Data"]]

        texto_origem = (
            df_origem.at[idx_orig, self.config.coluna_texto_razao]
            if self.config.coluna_texto_razao in df_origem.columns else ""
        )
        textos_alvo = (
            df_alvo.iloc[idxs_alvo][self.config.coluna_texto_extrato].tolist()
            if self.config.coluna_texto_extrato in df_alvo.columns else [""]
        )
        id_origem = (
            df_origem.at[idx_orig, self.config.coluna_id_razao]
            if self.config.coluna_id_razao in df_origem.columns else ""
        )
        ids_alvo = (
            df_alvo.iloc[idxs_alvo][self.config.coluna_id_extrato].tolist()
            if self.config.coluna_id_extrato in df_alvo.columns else [""]
        )

        kwargs = dict(
            valor_origem=valor_orig,
            valor_alvo=valor_alvo,
            data_origem=data_orig,
            datas_alvo=datas_alvo,
            texto_origem=texto_origem,
            textos_alvo=textos_alvo,
            config=self.config,
            n_origem=1,
            n_alvo=len(idxs_alvo),
            id_origem=id_origem,
            ids_alvo=ids_alvo,
        )

        score, detalhes = calcular_score_match(**kwargs)
        score_op, detalhes_op = calcular_score_operacional(**kwargs)
        return score, detalhes, score_op, detalhes_op

    def _calcular_margem_1n(
        self,
        df_origem: pd.DataFrame,
        i: int,
        df_alvo: pd.DataFrame,
        candidatos: np.ndarray,
        valores_candidatos_int: list[int],
        alvo_int: int,
        tolerancia_int: int,
        res_indices: list[int],
        score_best: float,
    ) -> tuple[float | None, int]:
        """
        Mede a margem de confiança de uma solução 1:N comparando-a com a
        segunda melhor solução encontrada ao remover os itens já escolhidos.

        Retorna `(margem, n_alternativas)`. Se não existir alternativa, a
        margem é 100 (solução única) e `n_alternativas` é 0.
        """
        if not self.config or not self.config.calcular_margem_1n:
            return None, 0

        posicoes_restantes = [k for k in range(len(candidatos))
                              if k not in res_indices]
        if not posicoes_restantes:
            return 100.0, 0

        valores_restantes = [valores_candidatos_int[k]
                             for k in posicoes_restantes]
        # Chave sensível à ordem: os índices retornados pelo solver são
        # posições na lista passada, não valores. Ordenar a chave faria
        # duas listas com a mesma multiset de valores, mas ordem diferente,
        # compartilharem índices inválidos.
        chave = (tuple(valores_restantes), alvo_int)

        if chave in self._margem_cache:
            res_alt = self._margem_cache[chave]
        else:
            solver = self._solver_factory.criar(
                len(valores_restantes), alvo_centavos=alvo_int)
            res_alt = solver.resolver(
                valores_restantes, alvo_int, tolerancia_int)
            self._margem_cache[chave] = res_alt

        if res_alt.indices is None:
            return 100.0, 0

        alt_posicoes = [posicoes_restantes[k] for k in res_alt.indices]
        alt_idx_df = [int(candidatos[p]) for p in alt_posicoes]
        _, _, score_alt_op, _ = self._calcular_scores(
            df_origem, i, df_alvo, alt_idx_df)

        return score_best - score_alt_op, 1

    def _executar(self, df_origem: pd.DataFrame, df_alvo: pd.DataFrame) -> tuple[list[ResultadoMatch], np.ndarray, np.ndarray]:
        df_alvo = df_alvo.copy()
        df_alvo["_abs"]   = df_alvo["Valor"].abs()
        df_alvo["_usado"] = False
        self._solver_cache = {}
        self._margem_cache = {}

        alvo_datas   = df_alvo["Data"].values
        alvo_valores = df_alvo["_abs"].values
        alvo_sinais  = np.sign(df_alvo["Valor"].values)

        orig_valores = df_origem["Valor"].values
        orig_datas   = df_origem["Data"].values

        origem_conciliada = np.zeros(len(df_origem), dtype=bool)
        alvo_conciliado   = np.zeros(len(df_alvo),   dtype=bool)
        matches: list[ResultadoMatch] = []

        n_truncamentos = 0

        for i in range(len(df_origem)):
            if i % 200 == 0:
                self._checar_cancelamento()

            valor_orig = float(orig_valores[i])
            abs_orig   = abs(valor_orig)
            sinal_orig = float(np.sign(valor_orig))
            data_orig  = np.datetime64(orig_datas[i])

            mascara_livre = ~df_alvo["_usado"].values
            mask_base = self._filtrar_candidatos(df_alvo, data_orig, sinal_orig, mascara_livre, alvo_datas, alvo_sinais)

            mask_valor = alvo_valores <= abs_orig + self.tolerancia
            candidatos = np.where(mask_base & mask_valor)[0]

            if len(candidatos) == 0: continue

            if len(candidatos) > self.max_candidatos:
                # AVISO DE AUDITORIA: quando o número de candidatos excede
                # max_candidatos, cortamos a lista por proximidade de valor
                # ao total buscado. Essa heurística favorece poucos itens
                # grandes e pode descartar combinações válidas formadas por
                # muitos itens pequenos — registramos para não esconder isso
                # do usuário/auditor.
                n_truncamentos += 1
                linha_ref = (df_origem.at[df_origem.index[i], "_linha_excel"]
                             if "_linha_excel" in df_origem.columns else df_origem.index[i] + 2)
                if n_truncamentos <= 20:  # evita poluir o log em bases muito grandes
                    self.avisos.append(
                        f"Linha Excel {linha_ref}: {len(candidatos)} candidatos encontrados, "
                        f"truncado para max_candidatos={self.max_candidatos}. Combinações "
                        f"envolvendo itens excluídos não foram testadas."
                    )
                score = (np.abs(alvo_valores[candidatos] - abs_orig) * 1_000_000 +
                         np.abs(alvo_datas[candidatos] - data_orig) / np.timedelta64(1, "D"))
                candidatos = candidatos[np.argsort(score)[:self.max_candidatos]]

            # Conversão para centavos (inteiros)
            valor_alvo_int = para_centavos(abs_orig)
            tolerancia_int = para_centavos(self.tolerancia)
            valores_candidatos_int = [para_centavos(v) for v in alvo_valores[candidatos]]

            # Caching Inteligente de Solver:
            # A chave usa os ÍNDICES dos candidatos (não apenas os valores).
            # Em dados financeiros há muitos valores repetidos; duas origens
            # com o mesmo multiconjunto de valores, mas candidatos diferentes,
            # não podem reaproveitar índices de solução uns dos outros.
            cache_key = (tuple(int(c) for c in candidatos), valor_alvo_int)

            if cache_key in self._solver_cache:
                res = self._solver_cache[cache_key]
            else:
                solver = self._solver_factory.criar(len(candidatos), alvo_centavos=valor_alvo_int)
                res = solver.resolver(valores_candidatos_int, valor_alvo_int, tolerancia_int)
                # Cache apenas sucessos para economizar memória e evitar falsos negativos
                if res.indices is not None:
                    self._solver_cache[cache_key] = res

            if res.indices is None: continue

            match_idx  = [candidatos[k] for k in res.indices]
            
            # Verificar se algum candidato já foi usado (importante para o cache)
            if any(alvo_conciliado[ei] for ei in match_idx):
                continue

            valor_alvo_res = float(df_alvo.iloc[match_idx]["Valor"].sum())
            diferenca  = round(valor_orig - valor_alvo_res, 2)

            if abs(diferenca) > self.tolerancia: continue
            
            # Cálculo do Score Multicritério (ponderado, para auditoria) e
            # do score operacional (usado pelo gate de auto-aceite).
            score, detalhes, score_op, _ = self._calcular_scores(
                df_origem, i, df_alvo, match_idx
            )

            # Gate de confiança: só aceita 1:1 / 1:N com evidência forte e
            # margem suficiente sobre a segunda melhor alternativa. O que
            # não passa fica pendente e é registrado para a fila de revisão.
            avaliacao = None
            margem = None
            n_alternativas = 0
            if self.config:
                margem, n_alternativas = self._calcular_margem_1n(
                    df_origem=df_origem,
                    i=i,
                    df_alvo=df_alvo,
                    candidatos=candidatos,
                    valores_candidatos_int=valores_candidatos_int,
                    alvo_int=valor_alvo_int,
                    tolerancia_int=tolerancia_int,
                    res_indices=res.indices,
                    score_best=score_op,
                )

                datas_match = [
                    np.datetime64(d) for d in df_alvo.iloc[match_idx]["Data"]
                ]
                if len(match_idx) == 1:
                    dias_diferenca = abs(float(
                        (datas_match[0] - data_orig) / np.timedelta64(1, "D")))
                    avaliacao = avaliar_match_11(
                        self.config,
                        diferenca=diferenca,
                        dias_diferenca=dias_diferenca,
                        score_operacional=score_op,
                        margem=margem,
                        n_alternativas=n_alternativas,
                    )
                else:
                    dispersao = float(
                        (max(datas_match) - min(datas_match))
                        / np.timedelta64(1, "D"))
                    avaliacao = avaliar_match_1n(
                        self.config,
                        diferenca=diferenca,
                        n_itens=len(match_idx),
                        dispersao_dias=dispersao,
                        score_operacional=score_op,
                        margem=margem,
                        n_alternativas=n_alternativas,
                    )

                if not avaliacao.aceito:
                    self.candidatos_rejeitados.append({
                        "fase": self._fase,
                        "tipo_match": (
                            TipoMatch.UM_PARA_UM if len(match_idx) == 1
                            else TipoMatch.UM_PARA_N).value,
                        "indices_origem": [df_origem.index[i]],
                        "indices_alvo": [df_alvo.index[ei] for ei in match_idx],
                        "valor_origem": valor_orig,
                        "valor_alvo": valor_alvo_res,
                        "diferenca": diferenca,
                        "score": score,
                        "confianca_operacional": avaliacao.score_operacional,
                        "margem": avaliacao.margem,
                        "nivel": avaliacao.nivel,
                        "motivos": avaliacao.motivos,
                    })
                    continue

            df_alvo.iloc[match_idx, df_alvo.columns.get_loc("_usado")] = True
            for ei in match_idx: alvo_conciliado[ei] = True

            origem_conciliada[i] = True

            matches.append(ResultadoMatch(
                indices_origem=[df_origem.index[i]],
                indices_alvo=[df_alvo.index[ei] for ei in match_idx],
                valor_origem=valor_orig,
                valor_alvo=valor_alvo_res,
                diferenca=diferenca,
                tipo_match=TipoMatch.UM_PARA_UM if len(match_idx) == 1 else TipoMatch.UM_PARA_N,
                fase=self._fase,
                score=score,
                detalhes_score=detalhes,
                confianca_operacional=(
                    avaliacao.score_operacional if avaliacao else score_op),
                margem_confianca=(
                    avaliacao.margem if avaliacao else margem),
                nivel_confianca=(
                    avaliacao.nivel if avaliacao else ""),
            ))

        if n_truncamentos > 20:
            self.avisos.append(
                f"Total de {n_truncamentos} lançamentos tiveram candidatos truncados "
                f"por max_candidatos={self.max_candidatos} (apenas os 20 primeiros foram "
                f"detalhados acima). Considere aumentar max_candidatos se a taxa de "
                f"conciliação estiver abaixo do esperado."
            )

        return matches, origem_conciliada, alvo_conciliado