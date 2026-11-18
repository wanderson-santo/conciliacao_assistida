"""
Configuração global do sistema de conciliação.
Centraliza todos os parâmetros em um único lugar tipado.
"""

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class ConciliacaoConfig:
    # ── Arquivos ───────────────────────────────────────────────────────────────
    arquivo_razao:   str = "Razão Oracle_Reserva Bradesco CAR_2019_2023 1.xlsx"
    arquivo_extrato: str = "Extrato Reserva Bradesco CAR_2018_2023 1.xlsx"
    arquivo_saida:   str = "Resultado_Conciliacao.xlsx"

    # ── Parâmetros de Matching ─────────────────────────────────────────────────
    tolerancia:      float = 0.01  # Tolerância em R$ para diferenças de centavo
    
    @property
    def tolerancia_centavos(self) -> int:
        return int(round(self.tolerancia * 100))

    janela_dias:     int   = 25     # Janela temporal para busca de candidatos
    max_candidatos:  int   = 35     # Limite de candidatos para solver combinatorial
    max_elementos_nm: int  = 4   # Cardinalidade máxima em matches N:M

    # ── Política de auto-aceite (Human-in-the-loop) ───────────────────────────
    # A partir desta versão o motor só aceita automaticamente matches com
    # "boa margem de certeza". O restante é preservado como candidato para
    # revisão humana (e, futuramente, para os agentes de IA sugerirem).
    executar_nm: bool = False             # Fase 5 (N:M) desligada por padrão
    auto_aceite_11: bool = True           # Aplicar gate de confiança em 1:1
    auto_aceite_1n: bool = True           # Aplicar gate de confiança em 1:N/N:1

    score_min_11: float = 80.0            # Score operacional mínimo para 1:1
    margem_min_11: float = 10.0           # Margem mínima sobre o 2º melhor 1:1
    score_min_1n: float = 85.0            # Score operacional mínimo para 1:N
    margem_min_1n: float = 12.0           # Margem mínima sobre a 2ª melhor solução 1:N

    max_itens_1n_auto: int = 3            # Cardinalidade máxima no auto-aceite 1:N
    max_dispersao_dias_1n: int = 15       # Dispersão máxima de datas dentro do grupo 1:N

    exigir_diferenca_zero_11: bool = False  # Exigir diferença exatamente 0.00 em 1:1
    exigir_diferenca_zero_1n: bool = True   # Exigir diferença exatamente 0.00 em 1:N
    calcular_margem_1n: bool = True         # Calcular 2ª melhor solução para medir margem

    # ── Agentes de IA ─────────────────────────────────────────────────────────
    # `off`: nenhuma chamada externa (comportamento 100% determinístico).
    # `shadow`: a IA classifica, mas o resultado só é registrado em colunas
    #           auxiliares (Classificacao_IA/Confianca_IA) — não altera o motor.
    # `on`: a IA pode substituir a classificação por regras quando a confiança
    #       for suficiente.
    ia_modo: str = "off"                    # off | shadow | on
    ia_provedor: str = "gemini"             # gemini | claude | cohere | mock
    ia_modelo: str = ""                     # vazio = modelo padrão do provedor
    ia_api_key_env: str = "GEMINI_API_KEY"  # nome da variável de ambiente
    ia_timeout_segundos: int = 60
    ia_max_tokens: int = 2048
    ia_temperatura: float = 0.0
    ia_batch_size: int = 20
    ia_cache_path: str = "~/.conciliador_financeiro/cache/ia"
    ia_confianca_min_classificacao: float = 0.7
    ia_redigir_dados: bool = True
    ia_classificar_apenas_outros: bool = True
    ia_max_tentativas: int = 3              # Tentativas com backoff exponencial
    ia_custo_max_por_execucao_usd: float = 0.0  # 0.0 = sem limite

    # Auditoria/diagnóstico de matches (Etapa 2)
    # `ia_auditar_matches` controla QUAIS matches são enviados ao modelo:
    #   "nenhum"       -> não chama IA (só diagnóstico determinístico)
    #   "apenas_risco" -> envia apenas matches com risco medio/alto
    #   "todos"        -> envia todos (maior custo)
    ia_auditar_matches: str = "apenas_risco"
    ia_auditoria_batch_size: int = 10
    ia_auditoria_max_matches: int = 200   # 0 = sem limite (cuidado com custo)
    ia_confianca_min_diagnostico: float = 0.6

    # Sugestões para o residual (Etapa 3)
    # O motor gera candidatos determinísticos para os pendentes finais e
    # para os rejeitados do gate. Nada disso é auto-aceito: a lista é a
    # fila de revisão do analista. O agente decisor só ranqueia/explica.
    sugerir_residual: bool = True
    sugerir_nm: bool = True
    max_sugestoes_por_item: int = 3
    max_sugestoes_por_execucao: int = 500   # 0 = sem limite
    max_grupos_nm: int = 100                # teto de sugestões N:M

    # Escopo do agente decisor:
    #   "nenhum"      -> não chama a IA (ranking determinístico permanece)
    #   "apenas_gate" -> só os candidatos que o gate recusou
    #   "todas"       -> todas as sugestões geradas
    ia_sugestoes_escopo: str = "apenas_gate"
    ia_sugestoes_max: int = 100             # 0 = sem limite
    ia_sugestoes_batch_size: int = 10
    ia_confianca_min_decisao: float = 0.6

    # ── Revisão humana (Etapa 4) ──────────────────────────────────────────
    # A fila de sugestões é persistida em SQLite por conjunto de arquivos
    # (hash do Razão + hash do Extrato): reexecutar os mesmos arquivos
    # preserva as decisões já tomadas pelo analista. Vazio = desligado.
    revisao_db: str = "revisoes.db"
    aplicar_decisoes_revisao: bool = False  # Injeta decisões 'aprovado'/'ajustado' como matches no motor

    # ── Pré-processamento ──────────────────────────────────────────────────────
    eliminar_anulados:   bool = True    # Executar etapa de eliminação de anulados
    periodo_anulacao:    str  = "M"     # "M"=mês, "Q"=trimestre, "Y"=ano

    # ── Solver ────────────────────────────────────────────────────────────────
    timeout_ilp_segundos: int = 30   # Timeout para o solver ILP (PuLP/CBC)
    n_threads: int = 4               # Número de threads para processamento paralelo

    # ── Logging ───────────────────────────────────────────────────────────────
    nivel_log:    str  = "INFO"
    arquivo_log:  str  = "conciliacao.log"

    # ── Checkpoint ────────────────────────────────────────────────────────────
    salvar_checkpoints: bool = True
    diretorio_checkpoints: str = ".checkpoints"

    # ── Colunas esperadas nos arquivos ────────────────────────────────────────
    colunas_obrigatorias: list = field(default_factory=lambda: ["Data", "Valor"])
    coluna_data_razao:    str = "Data"
    coluna_valor_razao:   str = "Valor"
    coluna_data_extrato:  str = "Data"
    coluna_valor_extrato: str = "Valor"
    coluna_texto_razao_orig:   str = "Texto"
    coluna_texto_extrato_orig: str = "lançamento"
    coluna_texto_razao:   str = "Classificacao"
    coluna_texto_extrato: str = "Classificacao"
    coluna_id_razao:      str = "Número Referência"
    coluna_id_extrato:    str = "CPF/CNPJ"

    # ── Pesos do Scoring Multicritério ────────────────────────────────────────
    peso_valor:        float = 100.0
    peso_data:         float = 10.0
    peso_texto:        float = 50.0
    peso_identificador: float = 80.0
    peso_cardinalidade: float = 20.0

    def __post_init__(self):
        """
        Validação defensiva independente da camada de UI. Qualquer chamador
        (Streamlit, Flet, script, notebook, testes) fica protegido contra
        parâmetros inválidos que produziriam comportamento silenciosamente
        incorreto dentro dos matchers (ex.: janela negativa, zero candidatos).
        """
        erros = []

        if self.tolerancia < 0:
            erros.append(f"tolerancia deve ser >= 0 (recebido: {self.tolerancia})")
        if self.janela_dias < 0:
            erros.append(f"janela_dias deve ser >= 0 (recebido: {self.janela_dias})")
        if self.max_candidatos < 1:
            erros.append(f"max_candidatos deve ser >= 1 (recebido: {self.max_candidatos})")
        if self.max_elementos_nm < 1:
            erros.append(f"max_elementos_nm deve ser >= 1 (recebido: {self.max_elementos_nm})")
        if self.timeout_ilp_segundos < 1:
            erros.append(f"timeout_ilp_segundos deve ser >= 1 (recebido: {self.timeout_ilp_segundos})")
        if self.periodo_anulacao not in ("M", "Q", "Y"):
            erros.append(f"periodo_anulacao deve ser 'M', 'Q' ou 'Y' (recebido: '{self.periodo_anulacao}')")
        if not self.colunas_obrigatorias:
            erros.append("colunas_obrigatorias não pode ser vazia")
            
        # Validação de pesos de scoring
        if any(p < 0 for p in [self.peso_valor, self.peso_data, self.peso_texto, self.peso_identificador, self.peso_cardinalidade]):
            erros.append("Os pesos de scoring devem ser >= 0")

        # Validação da política de auto-aceite
        for nome, valor in (
            ("score_min_11", self.score_min_11),
            ("score_min_1n", self.score_min_1n),
        ):
            if not 0 <= valor <= 100:
                erros.append(f"{nome} deve estar entre 0 e 100 (recebido: {valor})")

        for nome, valor in (
            ("margem_min_11", self.margem_min_11),
            ("margem_min_1n", self.margem_min_1n),
        ):
            if valor < 0:
                erros.append(f"{nome} deve ser >= 0 (recebido: {valor})")

        if self.max_itens_1n_auto < 2:
            erros.append(
                f"max_itens_1n_auto deve ser >= 2 (recebido: {self.max_itens_1n_auto})")
        if self.max_dispersao_dias_1n < 0:
            erros.append(
                f"max_dispersao_dias_1n deve ser >= 0 "
                f"(recebido: {self.max_dispersao_dias_1n})")

        # Validação da camada de IA
        if self.ia_modo not in ("off", "shadow", "on"):
            erros.append(
                f"ia_modo deve ser 'off', 'shadow' ou 'on' "
                f"(recebido: '{self.ia_modo}')")
        if self.ia_provedor not in ("gemini", "claude", "cohere", "mock"):
            erros.append(
                f"ia_provedor deve ser 'gemini', 'claude', 'cohere' ou 'mock' "
                f"(recebido: '{self.ia_provedor}')")
        if not 0 <= self.ia_temperatura <= 2:
            erros.append(
                f"ia_temperatura deve estar entre 0 e 2 "
                f"(recebido: {self.ia_temperatura})")
        if self.ia_timeout_segundos < 1:
            erros.append(
                f"ia_timeout_segundos deve ser >= 1 "
                f"(recebido: {self.ia_timeout_segundos})")
        if self.ia_max_tokens < 1:
            erros.append(
                f"ia_max_tokens deve ser >= 1 (recebido: {self.ia_max_tokens})")
        if self.ia_batch_size < 1:
            erros.append(
                f"ia_batch_size deve ser >= 1 (recebido: {self.ia_batch_size})")
        if not 0 <= self.ia_confianca_min_classificacao <= 1:
            erros.append(
                f"ia_confianca_min_classificacao deve estar entre 0 e 1 "
                f"(recebido: {self.ia_confianca_min_classificacao})")
        if not self.ia_api_key_env.strip():
            erros.append("ia_api_key_env não pode ser vazio")
        if not self.ia_cache_path.strip():
            erros.append("ia_cache_path não pode ser vazio")
        if self.ia_auditar_matches not in ("nenhum", "apenas_risco", "todos"):
            erros.append(
                f"ia_auditar_matches deve ser 'nenhum', 'apenas_risco' ou "
                f"'todos' (recebido: '{self.ia_auditar_matches}')")
        if self.ia_auditoria_batch_size < 1:
            erros.append(
                f"ia_auditoria_batch_size deve ser >= 1 "
                f"(recebido: {self.ia_auditoria_batch_size})")
        if self.ia_auditoria_max_matches < 0:
            erros.append(
                f"ia_auditoria_max_matches deve ser >= 0 "
                f"(recebido: {self.ia_auditoria_max_matches})")
        if not 0 <= self.ia_confianca_min_diagnostico <= 1:
            erros.append(
                f"ia_confianca_min_diagnostico deve estar entre 0 e 1 "
                f"(recebido: {self.ia_confianca_min_diagnostico})")

        # Sugestões para o residual
        if self.max_sugestoes_por_item < 1:
            erros.append(
                f"max_sugestoes_por_item deve ser >= 1 "
                f"(recebido: {self.max_sugestoes_por_item})")
        if self.max_sugestoes_por_execucao < 0:
            erros.append(
                f"max_sugestoes_por_execucao deve ser >= 0 "
                f"(recebido: {self.max_sugestoes_por_execucao})")
        if self.max_grupos_nm < 0:
            erros.append(
                f"max_grupos_nm deve ser >= 0 "
                f"(recebido: {self.max_grupos_nm})")
        if self.ia_sugestoes_escopo not in ("nenhum", "apenas_gate", "todas"):
            erros.append(
                f"ia_sugestoes_escopo deve ser 'nenhum', 'apenas_gate' ou "
                f"'todas' (recebido: '{self.ia_sugestoes_escopo}')")
        if self.ia_sugestoes_max < 0:
            erros.append(
                f"ia_sugestoes_max deve ser >= 0 "
                f"(recebido: {self.ia_sugestoes_max})")
        if self.ia_sugestoes_batch_size < 1:
            erros.append(
                f"ia_sugestoes_batch_size deve ser >= 1 "
                f"(recebido: {self.ia_sugestoes_batch_size})")
        if not 0 <= self.ia_confianca_min_decisao <= 1:
            erros.append(
                f"ia_confianca_min_decisao deve estar entre 0 e 1 "
                f"(recebido: {self.ia_confianca_min_decisao})")

        if erros:
            raise ValueError(
                "Configuração de conciliação inválida:\n- " + "\n- ".join(erros)
            )