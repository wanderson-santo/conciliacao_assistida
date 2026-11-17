"""
Gerador determinístico de sugestões para o residual da conciliação.

O motor só auto-concilia o que passa no gate de confiança. Todo o restante
fica pendente — e é justamente aí que o analista precisa de ajuda. Este
módulo produz candidatos **já calculados** para essa fila:

- 1:1 residual: pares que o motor não aceitou (ou não chegou a testar);
- 1:N / N:1 residual: grupos de um lado que somam o valor do outro;
- N:M limitado: grupos dos dois lados com somas compatíveis.

Nada aqui altera o resultado da conciliação. As sugestões são apenas
propostas ranqueadas; a decisão continua sendo humana. O agente de IA
(Etapa 3b) recebe esta lista pronta e só a ordena/explica.
"""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from dataclasses import dataclass, field
from itertools import combinations

import numpy as np
import pandas as pd

from conciliacao.config import ConciliacaoConfig
from conciliacao.core.confidence import avaliar_match_11, avaliar_match_1n
from conciliacao.core.models import TipoMatch
from conciliacao.core.utils.money import para_centavos
from conciliacao.core.utils.scoring import (
    calcular_score_match,
    calcular_score_operacional,
)
from conciliacao.solvers.solver_factory import SolverFactory

logger = logging.getLogger(__name__)


@dataclass
class Sugestao:
    """Candidato pronto para a fila de revisão do analista."""

    tipo: TipoMatch
    indices_origem: list[int]
    indices_alvo: list[int]
    valor_origem: float
    valor_alvo: float
    diferenca: float

    # Métricas calculadas pelo motor determinístico.
    score: float = 0.0
    confianca_operacional: float = 0.0
    margem: float | None = None
    nivel: str = ""

    # Procedência: GATE (rejeitado pelo auto-aceite), RESIDUAL_11,
    # RESIDUAL_1N ou RESIDUAL_NM.
    origem: str = ""
    fase: int = 0
    motivos: list[str] = field(default_factory=list)

    # Ranking determinístico global (1 = mais promissor).
    ranking: int = 0

    # Parecer do agente decisor. Em `shadow` fica apenas aqui; em `on`
    # pode reordenar as sugestões (nunca altera matches).
    prioridade_ia: int | None = None
    recomendacao_ia: str = ""
    nivel_risco_ia: str = ""
    justificativa_ia: str = ""
    confianca_ia: float = 0.0
    ranking_origem: str = "REGRA"


_LIMITE_TEXTO = 400


def _texto(df: pd.DataFrame, indice, coluna: str | None) -> str:
    if not coluna or coluna not in df.columns or indice not in df.index:
        return ""
    valor = df.at[indice, coluna]
    if pd.isna(valor):
        return ""
    return str(valor)[: _LIMITE_TEXTO]


def _soma_textos(df: pd.DataFrame, indices: list[int], coluna: str | None) -> str:
    textos = [_texto(df, i, coluna) for i in indices]
    return " | ".join(t for t in textos if t)


class GeradorSugestoes:
    """Gera sugestões determinísticas para os pendentes finais."""

    def __init__(self, config: ConciliacaoConfig):
        self.config = config
        self.avisos: list[str] = []
        self.estatisticas: dict = {}
        self._sugestoes: list[Sugestao] = []
        self._chaves: set[tuple] = set()
        self._por_origem: dict[tuple, int] = defaultdict(int)
        self._solver_factory = SolverFactory(timeout_ilp=config.timeout_ilp_segundos)
        # Bucket de soma para o N:M. Tamanho = tolerância em centavos evita
        # que duas somas dentro da tolerância caiam em buckets distantes.
        self._bucket_nm = max(1, para_centavos(config.tolerancia))
        self._descartadas_por_item = 0
        self._descartadas_por_execucao = 0

    # ── API principal ─────────────────────────────────────────────────────

    def gerar(
        self,
        df_razao_pendente: pd.DataFrame,
        df_extrato_pendente: pd.DataFrame,
        df_razao: pd.DataFrame,
        df_extrato: pd.DataFrame,
        candidatos_rejeitados: list[dict] | None = None,
    ) -> list[Sugestao]:
        inicio = time.time()
        cfg = self.config
        self._sugestoes = []
        self._chaves = set()
        self._por_origem = defaultdict(int)
        self._descartadas_por_item = 0
        self._descartadas_por_execucao = 0

        pend_r = set(df_razao_pendente.index.tolist())
        pend_e = set(df_extrato_pendente.index.tolist())

        # 1. Candidatos que o gate recusou. São a melhor evidência
        # disponível: o motor já os considerou plausíveis.
        n_gate = 0
        n_gate_descartados = 0
        for rejeitado in candidatos_rejeitados or []:
            if self._converter_rejeitado(
                rejeitado, pend_r, pend_e, df_razao, df_extrato
            ):
                n_gate += 1
            else:
                n_gate_descartados += 1

        # 2. Residual determinístico.
        if cfg.sugerir_residual:
            self._gerar_11(
                df_razao_pendente, df_extrato_pendente,
                df_razao, df_extrato,
            )
            self._gerar_1n(
                df_razao_pendente, df_extrato_pendente,
                df_razao, df_extrato,
            )
            self._gerar_1n(
                df_extrato_pendente, df_razao_pendente,
                df_razao, df_extrato, invertido=True,
            )

        # 3. N:M limitado (nunca auto-aceito, só sugestão).
        if cfg.sugerir_nm:
            self._gerar_nm(
                df_razao_pendente, df_extrato_pendente,
                df_razao, df_extrato,
            )

        final = self._ranquear_e_limitar()

        self.estatisticas = {
            "sugestoes": len(final),
            "sugestoes_antes_do_limite": len(self._sugestoes),
            "candidatos_gate": n_gate,
            "candidatos_gate_descartados": n_gate_descartados,
            "descartadas_por_item": self._descartadas_por_item,
            "descartadas_por_execucao": self._descartadas_por_execucao,
            "por_tipo": self._contar(final, lambda s: s.tipo.value),
            "por_origem": self._contar(final, lambda s: s.origem),
            "tempo_segundos": round(time.time() - inicio, 3),
        }
        logger.info(
            "Sugestões: %s geradas (gate=%s, residual=%s) em %.1fs",
            len(final), n_gate, len(final) - n_gate,
            self.estatisticas["tempo_segundos"],
        )
        return final

    # ── Utilitários internos ──────────────────────────────────────────────

    @staticmethod
    def _contar(sugestoes: list[Sugestao], chave) -> dict[str, int]:
        contagem: dict[str, int] = {}
        for sugestao in sugestoes:
            k = str(chave(sugestao))
            contagem[k] = contagem.get(k, 0) + 1
        return contagem

    @staticmethod
    def _chave_sugestao(sugestao: Sugestao) -> tuple:
        return (
            sugestao.tipo.value,
            tuple(sorted(sugestao.indices_origem)),
            tuple(sorted(sugestao.indices_alvo)),
        )

    def _adicionar(self, sugestao: Sugestao) -> bool:
        chave = self._chave_sugestao(sugestao)
        if chave in self._chaves:
            return False
        self._chaves.add(chave)
        self._sugestoes.append(sugestao)
        chave_origem = tuple(sorted(sugestao.indices_origem))
        self._por_origem[chave_origem] += 1
        return True

    def _converter_rejeitado(
        self,
        rejeitado: dict,
        pend_r: set,
        pend_e: set,
        df_razao: pd.DataFrame,
        df_extrato: pd.DataFrame,
    ) -> bool:
        idx_razao = list(rejeitado.get("indices_origem") or [])
        idx_extrato = list(rejeitado.get("indices_alvo") or [])
        if not idx_razao or not idx_extrato:
            return False
        # O candidato pode ter sido conciliado em uma fase posterior; nesse
        # caso ele não pertence mais à fila de pendentes.
        if not all(i in pend_r for i in idx_razao):
            return False
        if not all(i in pend_e for i in idx_extrato):
            return False

        tipo_valor = rejeitado.get("tipo_match", TipoMatch.UM_PARA_UM.value)
        try:
            tipo = TipoMatch(tipo_valor)
        except ValueError:
            tipo = TipoMatch.UM_PARA_UM

        motivo = rejeitado.get("motivos") or []
        if isinstance(motivo, str):
            motivo = [motivo]

        sugestao = Sugestao(
            tipo=tipo,
            indices_origem=idx_razao,
            indices_alvo=idx_extrato,
            valor_origem=float(rejeitado.get("valor_origem") or 0.0),
            valor_alvo=float(rejeitado.get("valor_alvo") or 0.0),
            diferenca=float(rejeitado.get("diferenca") or 0.0),
            score=float(rejeitado.get("score") or 0.0),
            confianca_operacional=float(
                rejeitado.get("confianca_operacional") or 0.0),
            margem=rejeitado.get("margem"),
            nivel=str(rejeitado.get("nivel") or ""),
            origem="GATE",
            fase=int(rejeitado.get("fase") or 0),
            motivos=[str(m) for m in motivo],
        )
        return self._adicionar(sugestao)

    @staticmethod
    def _motivos_sugestao(avaliacao) -> list[str]:
        """Explica por que um candidato forte ainda vai para revisão."""
        if avaliacao.aceito:
            return [
                "candidato atenderia ao gate, mas não foi auto-aceito pelo "
                "motor; revisar antes de conciliar"
            ]
        return list(avaliacao.motivos)

    def _score_para(
        self,
        df_o: pd.DataFrame,
        idx_o,
        df_a: pd.DataFrame,
        idxs_a: list,
        col_texto_o: str,
        col_texto_a: str,
        col_id_o: str,
        col_id_a: str,
    ) -> tuple[float, float]:
        cfg = self.config
        kwargs = dict(
            valor_origem=float(df_o.at[idx_o, "Valor"]),
            valor_alvo=float(df_a.loc[idxs_a, "Valor"].sum()),
            data_origem=np.datetime64(df_o.at[idx_o, "Data"]),
            datas_alvo=[np.datetime64(df_a.at[i, "Data"]) for i in idxs_a],
            texto_origem=_texto(df_o, idx_o, col_texto_o),
            textos_alvo=[_texto(df_a, i, col_texto_a) for i in idxs_a],
            config=cfg,
            n_origem=1,
            n_alvo=len(idxs_a),
            id_origem=_texto(df_o, idx_o, col_id_o),
            ids_alvo=[_texto(df_a, i, col_id_a) for i in idxs_a],
        )
        score, _ = calcular_score_match(**kwargs)
        score_op, _ = calcular_score_operacional(**kwargs)
        return score, score_op

    def _dispersao(self, df: pd.DataFrame, idxs: list) -> float:
        datas = [pd.Timestamp(df.at[i, "Data"]) for i in idxs
                 if i in df.index and pd.notna(df.at[i, "Data"])]
        if len(datas) < 2:
            return 0.0
        return float((max(datas) - min(datas)).days)

    # ── 1:1 residual ──────────────────────────────────────────────────────

    def _gerar_11(
        self,
        df_o: pd.DataFrame,
        df_a: pd.DataFrame,
        df_razao: pd.DataFrame,
        df_extrato: pd.DataFrame,
    ) -> None:
        cfg = self.config
        if df_o.empty or df_a.empty:
            return

        idx_o = df_o.index.to_numpy()
        vals_o = df_o["Valor"].to_numpy(dtype=float)
        datas_o = df_o["Data"].to_numpy()
        idx_a = df_a.index.to_numpy()
        vals_a = df_a["Valor"].to_numpy(dtype=float)
        datas_a = df_a["Data"].to_numpy()
        sinais_a = np.sign(vals_a)
        janela = np.timedelta64(cfg.janela_dias, "D")
        min_por_item = max(1, int(cfg.max_sugestoes_por_item))

        for pos in range(len(df_o)):
            val_o = float(vals_o[pos])
            data_o = datas_o[pos]
            sinal = float(np.sign(val_o))

            mask = (
                (sinais_a == sinal)
                & (np.abs(datas_a - data_o) <= janela)
                & (np.abs(vals_a - val_o) <= cfg.tolerancia + 1e-9)
            )
            cands = np.where(mask)[0]
            if len(cands) == 0:
                continue

            if len(cands) > cfg.max_candidatos:
                ordem = np.argsort(np.abs(datas_a[cands] - data_o))
                cands = cands[ordem[: cfg.max_candidatos]]

            avaliados: list[tuple[int, float, float, float]] = []
            for cand in cands:
                idx_alvo = idx_a[cand]
                score, score_op = self._score_para(
                    df_o, idx_o[pos], df_a, [idx_alvo],
                    cfg.coluna_texto_razao, cfg.coluna_texto_extrato,
                    cfg.coluna_id_razao, cfg.coluna_id_extrato,
                )
                dias = abs(float((datas_a[cand] - data_o)
                                 / np.timedelta64(1, "D")))
                avaliados.append((int(idx_alvo), score, score_op, dias))

            avaliados.sort(key=lambda item: (-item[2], item[3]))
            melhores = avaliados[:min_por_item]

            for idx_alvo, score, score_op, dias in melhores:
                concorrentes = [a[2] for a in avaliados if a[0] != idx_alvo]
                margem = (
                    score_op - max(concorrentes) if concorrentes else 100.0
                )
                avaliacao = avaliar_match_11(
                    cfg,
                    diferenca=round(val_o - float(df_a.at[idx_alvo, "Valor"]), 2),
                    dias_diferenca=dias,
                    score_operacional=score_op,
                    margem=margem,
                    n_alternativas=len(concorrentes),
                )
                sugestao = Sugestao(
                    tipo=TipoMatch.UM_PARA_UM,
                    indices_origem=[int(idx_o[pos])],
                    indices_alvo=[idx_alvo],
                    valor_origem=round(val_o, 2),
                    valor_alvo=round(float(df_a.at[idx_alvo, "Valor"]), 2),
                    diferenca=round(
                        val_o - float(df_a.at[idx_alvo, "Valor"]), 2),
                    score=score,
                    confianca_operacional=score_op,
                    margem=round(margem, 2),
                    nivel=avaliacao.nivel,
                    origem="RESIDUAL_11",
                    fase=0,
                    motivos=self._motivos_sugestao(avaliacao),
                )
                self._adicionar(sugestao)

    # ── 1:N / N:1 residual ────────────────────────────────────────────────

    def _gerar_1n(
        self,
        df_o: pd.DataFrame,
        df_a: pd.DataFrame,
        df_razao: pd.DataFrame,
        df_extrato: pd.DataFrame,
        invertido: bool = False,
    ) -> None:
        cfg = self.config
        if df_o.empty or df_a.empty:
            return

        idx_o = df_o.index.to_numpy()
        vals_o = df_o["Valor"].to_numpy(dtype=float)
        datas_o = df_o["Data"].to_numpy()
        idx_a = df_a.index.to_numpy()
        vals_a = df_a["Valor"].to_numpy(dtype=float)
        datas_a = df_a["Data"].to_numpy()
        vals_abs_a = np.abs(vals_a)
        sinais_a = np.sign(vals_a)
        janela = np.timedelta64(cfg.janela_dias, "D")
        tol_int = max(1, para_centavos(cfg.tolerancia))
        max_por_item = max(1, int(cfg.max_sugestoes_por_item))

        col_texto_o = (cfg.coluna_texto_extrato if invertido
                       else cfg.coluna_texto_razao)
        col_texto_a = (cfg.coluna_texto_razao if invertido
                       else cfg.coluna_texto_extrato)
        col_id_o = (cfg.coluna_id_extrato if invertido
                    else cfg.coluna_id_razao)
        col_id_a = (cfg.coluna_id_razao if invertido
                    else cfg.coluna_id_extrato)

        for pos in range(len(df_o)):
            val_o = float(vals_o[pos])
            data_o = datas_o[pos]
            sinal = float(np.sign(val_o))
            abs_o = abs(val_o)

            mask = (
                (sinais_a == sinal)
                & (np.abs(datas_a - data_o) <= janela)
                & (vals_abs_a <= abs_o + cfg.tolerancia + 1e-9)
            )
            cands = np.where(mask)[0]
            if len(cands) < 2:
                continue

            if len(cands) > cfg.max_candidatos:
                ordem = np.argsort(np.abs(datas_a[cands] - data_o))
                cands = cands[ordem[: cfg.max_candidatos]]

            alvo_int = para_centavos(abs_o)

            # Coleta até `max_por_item + 1` soluções distintas, removendo
            # os itens já escolhidos a cada rodada. Isso é importante porque
            # o solver devolve primeiro a solução com menos itens (muitas
            # vezes um 1:1); a segunda solução pode ser justamente o grupo
            # 1:N que o analista precisa ver.
            solucoes: list[list[int]] = []
            restantes = [int(c) for c in cands]
            for _ in range(max_por_item + 1):
                if not restantes:
                    break
                solver = self._solver_factory.criar(
                    len(restantes), alvo_centavos=alvo_int)
                res = solver.resolver(
                    [para_centavos(vals_abs_a[c]) for c in restantes],
                    alvo_int, tol_int,
                )
                if res.indices is None:
                    break
                match_pos = [restantes[k] for k in res.indices]
                solucoes.append(match_pos)
                escolhidos = set(match_pos)
                restantes = [c for c in restantes if c not in escolhidos]

            avaliadas: list[dict] = []
            for match_pos in solucoes:
                idx_alvo = [int(idx_a[p]) for p in match_pos]
                valor_alvo = round(
                    float(df_a.loc[idx_alvo, "Valor"].sum()), 2)
                diferenca = round(val_o - valor_alvo, 2)
                if abs(diferenca) > cfg.tolerancia + 1e-9:
                    continue
                score, score_op = self._score_para(
                    df_o, idx_o[pos], df_a, idx_alvo,
                    col_texto_o, col_texto_a, col_id_o, col_id_a,
                )
                avaliadas.append({
                    "match_pos": match_pos,
                    "idx_alvo": idx_alvo,
                    "valor_alvo": valor_alvo,
                    "diferenca": diferenca,
                    "score": score,
                    "score_op": score_op,
                    "dispersao": self._dispersao(df_a, idx_alvo),
                })

            grupos = [a for a in avaliadas if len(a["match_pos"]) >= 2]
            grupos.sort(key=lambda a: (-a["score_op"], len(a["match_pos"])))
            for item in grupos[:max_por_item]:
                concorrentes = [
                    a["score_op"] for a in avaliadas if a is not item
                ]
                margem = (
                    item["score_op"] - max(concorrentes)
                    if concorrentes else 100.0
                )
                avaliacao = avaliar_match_1n(
                    cfg,
                    diferenca=item["diferenca"],
                    n_itens=len(item["match_pos"]),
                    dispersao_dias=item["dispersao"],
                    score_operacional=item["score_op"],
                    margem=margem,
                    n_alternativas=len(concorrentes),
                )

                if invertido:
                    # df_o é o extrato e df_a é a razão; a sugestão é sempre
                    # expressa como razão -> extrato para o analista.
                    sugestao = Sugestao(
                        tipo=TipoMatch.N_PARA_UM,
                        indices_origem=item["idx_alvo"],
                        indices_alvo=[int(idx_o[pos])],
                        valor_origem=item["valor_alvo"],
                        valor_alvo=round(val_o, 2),
                        diferenca=round(item["valor_alvo"] - val_o, 2),
                        score=item["score"],
                        confianca_operacional=item["score_op"],
                        margem=round(margem, 2),
                        nivel=avaliacao.nivel,
                        origem="RESIDUAL_1N",
                        fase=0,
                        motivos=self._motivos_sugestao(avaliacao),
                    )
                else:
                    sugestao = Sugestao(
                        tipo=TipoMatch.UM_PARA_N,
                        indices_origem=[int(idx_o[pos])],
                        indices_alvo=item["idx_alvo"],
                        valor_origem=round(val_o, 2),
                        valor_alvo=item["valor_alvo"],
                        diferenca=item["diferenca"],
                        score=item["score"],
                        confianca_operacional=item["score_op"],
                        margem=round(margem, 2),
                        nivel=avaliacao.nivel,
                        origem="RESIDUAL_1N",
                        fase=0,
                        motivos=self._motivos_sugestao(avaliacao),
                    )
                self._adicionar(sugestao)

    # ── N:M limitado ──────────────────────────────────────────────────────

    @staticmethod
    def _posicoes_proximas(
        datas: np.ndarray,
        posicoes: list[int],
        data_ref,
        limite: int,
        ancora: int | None = None,
    ) -> list[int]:
        """
        Ordena posições pela proximidade de data em relação a `data_ref` e
        aplica o limite de candidatos.

        A âncora, quando informada e presente na lista, é sempre preservada
        na primeira posição — mesmo que o corte por data a deixaria de fora
        (caso comum quando muitos lançamentos têm a mesma data).
        """
        if limite <= 0 or not posicoes:
            return []
        distancias = np.abs(datas[posicoes] - data_ref)
        ordem = np.argsort(distancias, kind="stable")
        ordenadas = [posicoes[int(i)] for i in ordem]
        if ancora is not None and ancora in ordenadas:
            ordenadas.remove(ancora)
            ordenadas.insert(0, ancora)
        return ordenadas[:limite]

    def _grupos_por_soma(
        self,
        vals_abs: np.ndarray,
        posicoes: list[int],
        max_k: int,
        orcamento: int,
    ) -> tuple[dict[int, list[tuple[tuple[int, ...], int]]], int, bool]:
        grupos: dict[int, list[tuple[tuple[int, ...], int]]] = defaultdict(list)
        testadas = 0
        for k in range(2, max_k + 1):
            for combo in combinations(posicoes, k):
                testadas += 1
                if testadas > orcamento:
                    return grupos, testadas, True
                soma = sum(para_centavos(vals_abs[p]) for p in combo)
                grupos[soma // self._bucket_nm].append((combo, soma))
        return grupos, testadas, False

    def _gerar_nm(
        self,
        df_r: pd.DataFrame,
        df_e: pd.DataFrame,
        df_razao: pd.DataFrame,
        df_extrato: pd.DataFrame,
    ) -> None:
        cfg = self.config
        if df_r.empty or df_e.empty:
            return

        max_k = min(int(cfg.max_elementos_nm), 3)
        if max_k < 2:
            return
        max_grupos = max(0, int(cfg.max_grupos_nm))
        if max_grupos == 0:
            return
        max_por_item = max(1, int(cfg.max_sugestoes_por_item))

        idx_r = df_r.index.to_numpy()
        vals_r = df_r["Valor"].to_numpy(dtype=float)
        datas_r = df_r["Data"].to_numpy()
        abs_r = np.abs(vals_r)
        sinais_r = np.sign(vals_r)

        idx_e = df_e.index.to_numpy()
        vals_e = df_e["Valor"].to_numpy(dtype=float)
        datas_e = df_e["Data"].to_numpy()
        abs_e = np.abs(vals_e)
        sinais_e = np.sign(vals_e)

        janela = np.timedelta64(cfg.janela_dias, "D")
        tol_int = max(1, para_centavos(cfg.tolerancia))

        # Orçamento de combinações por âncora e global, para não repetir
        # o problema de explosão combinatória que a Fase 5 já controla.
        orcamento_ancora = max(2_000, max_grupos * 200)
        orcamento_global = max(20_000, max_grupos * 2_000)
        combinacoes_testadas = 0
        gerados = 0
        aviso_explosao = False

        for pos_r in range(len(df_r)):
            if gerados >= max_grupos:
                break
            if combinacoes_testadas >= orcamento_global:
                aviso_explosao = True
                break

            data_ref = datas_r[pos_r]
            sinal = float(np.sign(vals_r[pos_r]))
            if sinal == 0:
                continue

            cands_r = np.where(
                (sinais_r == sinal)
                & (np.abs(datas_r - data_ref) <= janela)
            )[0]
            cands_e = np.where(
                (sinais_e == sinal)
                & (np.abs(datas_e - data_ref) <= janela)
            )[0]
            if len(cands_r) < 2 or len(cands_e) < 2:
                continue

            # Ordena por proximidade de data antes de cortar. A âncora
            # (`pos_r`) é mantida sempre na frente: quando muitos lançamentos
            # compartilham a mesma data, um corte puramente por distância
            # poderia descartar justamente o item que gerou a busca.
            pos_r_list = self._posicoes_proximas(
                datas_r, [int(p) for p in cands_r], data_ref,
                cfg.max_candidatos, ancora=pos_r)
            pos_e_list = self._posicoes_proximas(
                datas_e, [int(p) for p in cands_e], data_ref,
                cfg.max_candidatos)
            if pos_r not in pos_r_list:
                continue

            # Gera grupos apenas dos 8 itens mais próximos por lado por
            # âncora. É uma limitação explícita: o objetivo é sugerir, não
            # esgotar o espaço combinatório do residual. Como a âncora fica
            # na primeira posição, ela nunca é cortada aqui.
            pos_r_list = pos_r_list[:8]
            pos_e_list = pos_e_list[:8]

            grupos_r, testadas_r, estourou_r = self._grupos_por_soma(
                abs_r, pos_r_list, max_k, orcamento_ancora)
            combinacoes_testadas += testadas_r
            grupos_e, testadas_e, estourou_e = self._grupos_por_soma(
                abs_e, pos_e_list, max_k, orcamento_ancora)
            combinacoes_testadas += testadas_e
            if estourou_r or estourou_e:
                aviso_explosao = True

            sugestoes_ancora = 0
            for bucket, lista_r in grupos_r.items():
                if gerados >= max_grupos or sugestoes_ancora >= max_por_item:
                    break
                for b in (bucket - 1, bucket, bucket + 1):
                    if gerados >= max_grupos or sugestoes_ancora >= max_por_item:
                        break
                    for combo_r, soma_r in lista_r:
                        if gerados >= max_grupos or sugestoes_ancora >= max_por_item:
                            break
                        if pos_r not in combo_r:
                            continue
                        for combo_e, soma_e in grupos_e.get(b, []):
                            if abs(soma_r - soma_e) > tol_int:
                                continue
                            datas_grupo = (
                                [datas_r[p] for p in combo_r]
                                + [datas_e[p] for p in combo_e]
                            )
                            spread = abs(float(
                                (max(datas_grupo) - min(datas_grupo))
                                / np.timedelta64(1, "D")))
                            if spread > cfg.janela_dias:
                                continue

                            idx_razao = [int(idx_r[p]) for p in combo_r]
                            idx_extrato = [int(idx_e[p]) for p in combo_e]
                            valor_r = round(
                                float(df_r.loc[idx_razao, "Valor"].sum()), 2)
                            valor_e = round(
                                float(df_e.loc[idx_extrato, "Valor"].sum()), 2)
                            diferenca = round(valor_r - valor_e, 2)

                            score, score_op = self._score_nm(
                                df_r, idx_razao, df_e, idx_extrato)

                            sugestao = Sugestao(
                                tipo=TipoMatch.N_PARA_M,
                                indices_origem=idx_razao,
                                indices_alvo=idx_extrato,
                                valor_origem=valor_r,
                                valor_alvo=valor_e,
                                diferenca=diferenca,
                                score=score,
                                confianca_operacional=score_op,
                                margem=None,
                                nivel="baixo",
                                origem="RESIDUAL_NM",
                                fase=0,
                                motivos=[
                                    "match N:M não é elegível a auto-aceite; "
                                    "exige revisão humana",
                                    f"cardinalidade {len(idx_razao)}:"
                                    f"{len(idx_extrato)}",
                                ],
                            )
                            if self._adicionar(sugestao):
                                gerados += 1
                                sugestoes_ancora += 1
                            if (gerados >= max_grupos
                                    or sugestoes_ancora >= max_por_item):
                                break

        if aviso_explosao:
            self.avisos.append(
                f"N:M: limite de combinações atingido "
                f"(max_grupos_nm={max_grupos}). A lista de sugestões N:M "
                f"pode estar incompleta; aumente max_grupos_nm se precisar "
                f"de cobertura maior.")

    def _score_nm(
        self,
        df_r: pd.DataFrame,
        idx_razao: list[int],
        df_e: pd.DataFrame,
        idx_extrato: list[int],
    ) -> tuple[float, float]:
        cfg = self.config
        kwargs = dict(
            valor_origem=float(df_r.loc[idx_razao, "Valor"].sum()),
            valor_alvo=float(df_e.loc[idx_extrato, "Valor"].sum()),
            data_origem=np.datetime64(df_r.at[idx_razao[0], "Data"]),
            datas_alvo=[np.datetime64(df_e.at[i, "Data"]) for i in idx_extrato],
            texto_origem=_soma_textos(
                df_r, idx_razao, cfg.coluna_texto_razao),
            textos_alvo=[_texto(df_e, i, cfg.coluna_texto_extrato)
                          for i in idx_extrato],
            config=cfg,
            n_origem=len(idx_razao),
            n_alvo=len(idx_extrato),
            id_origem=_soma_textos(df_r, idx_razao, cfg.coluna_id_razao),
            ids_alvo=[_texto(df_e, i, cfg.coluna_id_extrato)
                       for i in idx_extrato],
        )
        score, _ = calcular_score_match(**kwargs)
        score_op, _ = calcular_score_operacional(**kwargs)
        return score, score_op

    # ── Ranking e limites ─────────────────────────────────────────────────

    def _ranquear_e_limitar(self) -> list[Sugestao]:
        ordem_tipo = {
            TipoMatch.UM_PARA_UM.value: 0,
            TipoMatch.UM_PARA_N.value: 1,
            TipoMatch.N_PARA_UM.value: 1,
            TipoMatch.N_PARA_M.value: 2,
        }

        def chave(s: Sugestao):
            return (
                ordem_tipo.get(s.tipo.value, 3),
                -float(s.score),
                abs(float(s.diferenca)),
                -float(s.confianca_operacional),
            )

        self._sugestoes.sort(key=chave)

        max_por_item = max(1, int(self.config.max_sugestoes_por_item))
        limite_execucao = int(self.config.max_sugestoes_por_execucao)

        filtradas: list[Sugestao] = []
        contagem: dict[tuple, int] = defaultdict(int)
        for sugestao in self._sugestoes:
            chave_item = tuple(sorted(sugestao.indices_origem))
            if contagem[chave_item] >= max_por_item:
                self._descartadas_por_item += 1
                continue
            contagem[chave_item] += 1
            filtradas.append(sugestao)

        if limite_execucao > 0 and len(filtradas) > limite_execucao:
            self._descartadas_por_execucao = len(filtradas) - limite_execucao
            filtradas = filtradas[:limite_execucao]

        for posicao, sugestao in enumerate(filtradas, start=1):
            sugestao.ranking = posicao
        return filtradas
