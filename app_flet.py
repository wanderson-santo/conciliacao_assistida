"""
Conciliador Financeiro — UI Desktop (Flet).

Principais garantias desta versão em relação à anterior:
- Cancelamento é cooperativo e REAL: um threading.Event é propagado até
  dentro dos matchers, que checam o sinal periodicamente e interrompem a
  execução em vez de deixar uma thread "fantasma" rodando em segundo plano.
- Nenhum arquivo de entrada é lido duas vezes: os DataFrames normalizados
  pelo pipeline são reaproveitados na exportação.
- Parâmetros numéricos são validados antes de disparar o processamento,
  com mensagens específicas por campo.
- Campos de configuração ficam bloqueados durante o processamento, para
  que o resultado exportado sempre corresponda aos parâmetros exibidos
  na tela no momento do clique.
- Erros completos (com traceback) vão para um arquivo de log persistente;
  a tela mostra apenas um resumo amigável.
- Avisos de auditoria gerados pela engine (truncamento de candidatos,
  proteção contra estouro combinatório) ficam visíveis na tela e também
  são exportados na aba "Avisos_Auditoria" do Excel.
"""

import asyncio
import logging
import shutil
import threading
from datetime import datetime
from pathlib import Path

import flet as ft

from conciliacao.config import ConciliacaoConfig
from conciliacao.core.exceptions import ConciliacaoCancelada
from conciliacao.exporter import exportar_excel
from conciliacao.pipeline import PipelineConciliacao
from conciliacao.preprocessing.loader import listar_abas_excel, ler_colunas_aba

# ── Diretórios de trabalho ───────────────────────────────────────────────────
# Usamos uma pasta fixa no diretório do usuário em vez de um "tmp" relativo
# ao diretório de trabalho atual — que pode variar dependendo de como o
# executável empacotado é iniciado (atalho, duplo-clique, etc.).
APP_DIR = Path.home() / ".conciliador_financeiro"
TMP_DIR = APP_DIR / "resultados"
LOG_DIR = APP_DIR / "logs"
TMP_DIR.mkdir(parents=True, exist_ok=True)
LOG_DIR.mkdir(parents=True, exist_ok=True)

RETENCAO_DIAS_RESULTADOS = 30  # expurgo de resultados temporários antigos

# ── Logging persistente ───────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler(LOG_DIR / "conciliador.log", encoding="utf-8"),
    ],
)
logger = logging.getLogger("app_flet")


def _limpar_resultados_antigos() -> None:
    """Remove arquivos de resultado temporários com mais de RETENCAO_DIAS_RESULTADOS dias."""
    limite = datetime.now().timestamp() - RETENCAO_DIAS_RESULTADOS * 86400
    try:
        for arquivo in TMP_DIR.glob("Resultado_Conciliacao_*.xlsx"):
            if arquivo.stat().st_mtime < limite:
                arquivo.unlink(missing_ok=True)
    except Exception:
        logger.warning("Falha ao expurgar resultados antigos.", exc_info=True)


def _validar_numero(valor: str, nome_campo: str, tipo=float, minimo=None):
    """Valida e converte um campo numérico, levantando ValueError com mensagem clara em português."""
    valor = (valor or "").strip().replace(",", ".")
    try:
        convertido = tipo(valor)
    except (TypeError, ValueError):
        raise ValueError(f"'{nome_campo}' deve ser um número válido (recebido: '{valor}').")
    if minimo is not None and convertido < minimo:
        raise ValueError(f"'{nome_campo}' deve ser maior ou igual a {minimo}.")
    return convertido


def _adivinhar_coluna(colunas: list[str], candidatos: list[str]) -> str | None:
    """
    Tenta adivinhar qual coluna real corresponde a um papel esperado (data,
    valor, texto...), tentando alguns nomes comuns antes de cair no primeiro
    item da lista. Isso só define o valor INICIAL do dropdown — o usuário
    pode trocar livremente para qualquer coluna da planilha.
    """
    if not colunas:
        return None
    colunas_lower = {c.lower().strip(): c for c in colunas}
    for candidato in candidatos:
        if candidato.lower() in colunas_lower:
            return colunas_lower[candidato.lower()]
    return colunas[0]


def main(page: ft.Page):
    page.title = "Conciliador Financeiro Desktop"
    page.theme_mode = ft.ThemeMode.LIGHT
    page.padding = 20
    page.window_width = 1000
    page.window_height = 850

    _limpar_resultados_antigos()

    # Estados da aplicação
    path_razao = ft.Ref[ft.Text]()
    path_extrato = ft.Ref[ft.Text]()

    file_razao_path: str | None = None
    file_extrato_path: str | None = None
    latest_output_path: Path | None = None
    tarefa_conciliacao = None          # Task assíncrona em andamento
    cancel_event: threading.Event | None = None   # sinal cooperativo real

    # ── Seleção de arquivos ──────────────────────────────────────────────
    async def on_razao_click(e):
        nonlocal file_razao_path
        files = await ft.FilePicker().pick_files(allow_multiple=False)
        if files and len(files) > 0:
            file_razao_path = files[0].path
            path_razao.current.value = files[0].name
            _popular_mapeamento_razao()
        else:
            file_razao_path = None
            path_razao.current.value = "Nenhum arquivo selecionado"
        page.update()

    async def on_extrato_click(e):
        nonlocal file_extrato_path
        files = await ft.FilePicker().pick_files(allow_multiple=False)
        if files and len(files) > 0:
            file_extrato_path = files[0].path
            path_extrato.current.value = files[0].name
            _popular_mapeamento_extrato()
        else:
            file_extrato_path = None
            path_extrato.current.value = "Nenhum arquivo selecionado"
        page.update()

    async def on_baixar_click(e):
        nonlocal latest_output_path
        if not latest_output_path or not latest_output_path.exists():
            exibir_snackbar("Nenhum resultado disponível para salvar.")
            return

        save_path = await ft.FilePicker().save_file(
            dialog_title="Salvar Resultado Como...",
            file_name=latest_output_path.name,
            allowed_extensions=["xlsx"]
        )
        if not save_path:
            return
        try:
            shutil.copy(latest_output_path, save_path)
            exibir_snackbar(f"Arquivo salvo com sucesso em: {save_path}")
        except Exception:
            logger.error("Falha ao salvar arquivo de resultado.", exc_info=True)
            exibir_snackbar(
                "Não foi possível salvar o arquivo no destino escolhido "
                "(verifique permissões ou espaço em disco)."
            )

    # ── Cancelamento cooperativo real ────────────────────────────────────
    async def on_cancelar_click(e):
        nonlocal cancel_event
        if cancel_event is not None:
            cancel_event.set()
            status_text.value = "Cancelando... aguardando o ponto de checagem mais próximo."
            status_text.color = ft.Colors.ORANGE_700
            btn_cancelar.disabled = True
            page.update()

    def on_resetar_click(e):
        nonlocal file_razao_path, file_extrato_path, latest_output_path
        file_razao_path = None
        file_extrato_path = None
        latest_output_path = None

        tolerancia_input.value = "0.01"
        janela_input.value = "25"
        max_cands_input.value = "35"
        max_nm_input.value = "4"
        executar_nm_cb.value = False
        eliminar_anulados_cb.value = True
        ia_modo_dd.value = "off"
        ia_provedor_dd.value = "gemini"
        ia_api_key_env_input.value = "GEMINI_API_KEY"
        ia_auditar_dd.value = "apenas_risco"
        ia_max_audit_input.value = "200"
        sugerir_residual_cb.value = True
        sugerir_nm_cb.value = True
        max_sug_input.value = "500"
        max_grupos_nm_input.value = "100"
        ia_sugestoes_escopo_dd.value = "apenas_gate"
        ia_sugestoes_max_input.value = "100"
        revisao_db_input.value = "revisoes.db"

        for dd in (aba_razao_dd, col_data_razao_dd, col_valor_razao_dd, col_texto_razao_dd, col_id_razao_dd,
                   aba_extrato_dd, col_data_extrato_dd, col_valor_extrato_dd, col_texto_extrato_dd, col_id_extrato_dd):
            dd.options = []
            dd.value = None
            dd.disabled = True

        path_razao.current.value = "Nenhum arquivo selecionado"
        path_extrato.current.value = "Nenhum arquivo selecionado"

        status_text.value = "Pronto para iniciar"
        status_text.color = ft.Colors.BLUE_700
        progress_bar.visible = False
        results_row.visible = False
        avisos_container.visible = False
        avisos_container.controls = []
        btn_baixar.visible = False
        btn_cancelar.visible = False
        btn_executar.disabled = False

        page.update()
        exibir_snackbar("Configurações limpas! Pronto para uma nova conciliação.")

    # ── Configurações ─────────────────────────────────────────────────────
    tolerancia_input = ft.TextField(label="Tolerância (R$)", value="0.01", width=200)
    janela_input = ft.TextField(label="Janela Temporal (Dias)", value="25", width=200)
    max_cands_input = ft.TextField(label="Máx Candidatos (1:N)", value="35", width=200)
    max_nm_input = ft.TextField(label="Máx Elementos (N:M)", value="4", width=200)
    executar_nm_cb = ft.Checkbox(
        label="Permitir N:M automático",
        value=False,
        tooltip="Recomendado manter desligado. Casos N:M devem ser "
                "avaliados por um analista ou sugeridos por IA.",
    )
    eliminar_anulados_cb = ft.Checkbox(label="Eliminar Anulados (Zero-Sum)", value=True)

    # ── Agentes de IA (opcional) ──────────────────────────────────────────
    # A IA não calcula matches: apenas sugere classificação. `off` mantém o
    # motor 100% determinístico; `shadow` não altera o resultado.
    ia_modo_dd = ft.Dropdown(
        label="Modo de IA",
        width=200,
        value="off",
        options=[
            ft.dropdown.Option("off"),
            ft.dropdown.Option("shadow"),
            ft.dropdown.Option("on"),
        ],
        tooltip="off = desligado; shadow = só registra sugestões; "
                "on = pode substituir a classificação por regras.",
    )
    ia_provedor_dd = ft.Dropdown(
        label="Provedor de IA",
        width=200,
        value="gemini",
        options=[
            ft.dropdown.Option("gemini"),
            ft.dropdown.Option("claude"),
            ft.dropdown.Option("cohere"),
            ft.dropdown.Option("mock"),
        ],
    )
    ia_api_key_env_input = ft.TextField(
        label="Variável de ambiente da chave",
        value="GEMINI_API_KEY",
        width=200,
    )
    ia_auditar_dd = ft.Dropdown(
        label="Auditar matches com IA",
        width=200,
        value="apenas_risco",
        options=[
            ft.dropdown.Option("apenas_risco"),
            ft.dropdown.Option("todos"),
            ft.dropdown.Option("nenhum"),
        ],
        tooltip="apenas_risco envia ao modelo somente matches de risco "
                "medio/alto (recomendado).",
    )
    ia_max_audit_input = ft.TextField(
        label="Máx. matches auditados (0 = sem limite)",
        value="200",
        width=200,
    )

    # ── Sugestões para o residual (analista) ──────────────────────────────
    sugerir_residual_cb = ft.Checkbox(
        label="Gerar sugestões 1:1 / 1:N / N:1",
        value=True,
    )
    sugerir_nm_cb = ft.Checkbox(
        label="Gerar sugestões N:M (limitado)",
        value=True,
        tooltip="N:M nunca é auto-conciliado; entra apenas na fila de revisão.",
    )
    max_sug_input = ft.TextField(
        label="Máx. sugestões por execução (0 = sem limite)",
        value="500",
        width=220,
    )
    max_grupos_nm_input = ft.TextField(
        label="Máx. grupos N:M sugeridos",
        value="100",
        width=220,
    )
    ia_sugestoes_escopo_dd = ft.Dropdown(
        label="Escopo do decisor (IA)",
        width=200,
        value="apenas_gate",
        options=[
            ft.dropdown.Option("apenas_gate"),
            ft.dropdown.Option("todas"),
            ft.dropdown.Option("nenhum"),
        ],
        tooltip="apenas_gate ranqueia só os candidatos recusados pelo gate.",
    )
    ia_sugestoes_max_input = ft.TextField(
        label="Máx. sugestões enviadas à IA (0 = sem limite)",
        value="100",
        width=220,
    )

    # ── Revisão humana (fila de decisões) ─────────────────────────────────
    # As decisões (status, analista, comentário, ajuste) ficam em SQLite e
    # são registradas pela CLI `python -m conciliacao.review`.
    revisao_db_input = ft.TextField(
        label="Banco da fila de revisão (SQLite)",
        value="revisoes.db",
        width=220,
        tooltip="Persiste as decisões do analista por conjunto de arquivos. "
                "Vazio = desligar a persistência.",
    )
    aplicar_decisoes_cb = ft.Checkbox(
        label="Aplicar decisões como matches no motor",
        value=False,
        tooltip="Injeta decisões 'aprovado' e 'ajustado' como conciliações da Fase 0 ao reexecutar.",
    )

    # ── Mapeamento dinâmico de colunas ──────────────────────────────────
    # A planilha do usuário pode ter qualquer nome de coluna para data,
    # valor, descrição e identificador — não precisa ser literalmente
    # "Data"/"Valor". Esses dropdowns são preenchidos com as colunas REAIS
    # lidas do arquivo assim que ele é selecionado (e recarregados se a
    # aba for trocada).
    aba_razao_dd = ft.Dropdown(label="Aba (planilha) do Razão", width=250, disabled=True)
    col_data_razao_dd = ft.Dropdown(label="Coluna de Data", width=250, disabled=True)
    col_valor_razao_dd = ft.Dropdown(label="Coluna de Valor", width=250, disabled=True)
    col_texto_razao_dd = ft.Dropdown(label="Coluna de Descrição/Texto", width=250, disabled=True)
    col_id_razao_dd = ft.Dropdown(label="Coluna de Identificador (opcional)", width=250, disabled=True)

    aba_extrato_dd = ft.Dropdown(label="Aba (planilha) do Extrato", width=250, disabled=True)
    col_data_extrato_dd = ft.Dropdown(label="Coluna de Data", width=250, disabled=True)
    col_valor_extrato_dd = ft.Dropdown(label="Coluna de Valor", width=250, disabled=True)
    col_texto_extrato_dd = ft.Dropdown(label="Coluna de Descrição/Lançamento", width=250, disabled=True)
    col_id_extrato_dd = ft.Dropdown(label="Coluna de Identificador (opcional)", width=250, disabled=True)

    NENHUM = "— Nenhum —"

    def _popular_colunas(caminho: str, aba: str, dd_data, dd_valor, dd_texto, dd_id,
                          candidatos_data, candidatos_valor, candidatos_texto):
        """Lê as colunas reais da aba escolhida e preenche os 4 dropdowns de mapeamento."""
        colunas = ler_colunas_aba(caminho, aba)
        opcoes = [ft.dropdown.Option(c) for c in colunas]
        opcoes_id = [ft.dropdown.Option(NENHUM)] + opcoes

        dd_data.options = opcoes
        dd_data.value = _adivinhar_coluna(colunas, candidatos_data)
        dd_data.disabled = not colunas

        dd_valor.options = opcoes
        dd_valor.value = _adivinhar_coluna(colunas, candidatos_valor)
        dd_valor.disabled = not colunas

        dd_texto.options = opcoes
        dd_texto.value = _adivinhar_coluna(colunas, candidatos_texto)
        dd_texto.disabled = not colunas

        dd_id.options = opcoes_id
        dd_id.value = NENHUM
        dd_id.disabled = not colunas

        if not colunas:
            exibir_snackbar(f"Não foi possível ler as colunas da aba '{aba}'. Verifique o arquivo.")

    def _popular_mapeamento_razao():
        if not file_razao_path:
            return
        abas = listar_abas_excel(file_razao_path)
        aba_razao_dd.options = [ft.dropdown.Option(a) for a in abas]
        aba_razao_dd.value = abas[0] if abas else None
        aba_razao_dd.disabled = not abas
        if abas:
            _popular_colunas(
                file_razao_path, aba_razao_dd.value,
                col_data_razao_dd, col_valor_razao_dd, col_texto_razao_dd, col_id_razao_dd,
                ["Data"], ["Valor"], ["Texto", "Histórico", "Descrição"],
            )

    def _popular_mapeamento_extrato():
        if not file_extrato_path:
            return
        abas = listar_abas_excel(file_extrato_path)
        aba_extrato_dd.options = [ft.dropdown.Option(a) for a in abas]
        aba_extrato_dd.value = abas[0] if abas else None
        aba_extrato_dd.disabled = not abas
        if abas:
            _popular_colunas(
                file_extrato_path, aba_extrato_dd.value,
                col_data_extrato_dd, col_valor_extrato_dd, col_texto_extrato_dd, col_id_extrato_dd,
                ["Data"], ["Valor"], ["lançamento", "Histórico", "Descrição"],
            )

    def on_aba_razao_change(e):
        if file_razao_path and aba_razao_dd.value:
            _popular_colunas(
                file_razao_path, aba_razao_dd.value,
                col_data_razao_dd, col_valor_razao_dd, col_texto_razao_dd, col_id_razao_dd,
                ["Data"], ["Valor"], ["Texto", "Histórico", "Descrição"],
            )
        page.update()

    def on_aba_extrato_change(e):
        if file_extrato_path and aba_extrato_dd.value:
            _popular_colunas(
                file_extrato_path, aba_extrato_dd.value,
                col_data_extrato_dd, col_valor_extrato_dd, col_texto_extrato_dd, col_id_extrato_dd,
                ["Data"], ["Valor"], ["lançamento", "Histórico", "Descrição"],
            )
        page.update()

    aba_razao_dd.on_change = on_aba_razao_change
    aba_extrato_dd.on_change = on_aba_extrato_change

    campos_configuracao = [
        tolerancia_input, janela_input, max_cands_input, max_nm_input,
        executar_nm_cb, eliminar_anulados_cb,
        ia_modo_dd, ia_provedor_dd, ia_api_key_env_input,
        ia_auditar_dd, ia_max_audit_input,
        aba_razao_dd, col_data_razao_dd, col_valor_razao_dd, col_texto_razao_dd, col_id_razao_dd,
        aba_extrato_dd, col_data_extrato_dd, col_valor_extrato_dd, col_texto_extrato_dd, col_id_extrato_dd,
    ]

    status_text = ft.Text(value="Pronto para iniciar", color=ft.Colors.BLUE_700)
    progress_bar = ft.ProgressBar(width=400, color=ft.Colors.BLUE, visible=False)
    results_row = ft.Row(visible=False, spacing=20)
    avisos_container = ft.Column(visible=False, spacing=4)

    btn_baixar = ft.ElevatedButton(
        "📥 Baixar Resultado",
        on_click=on_baixar_click,
        visible=False,
        style=ft.ButtonStyle(color=ft.Colors.WHITE, bgcolor=ft.Colors.GREEN_700)
    )

    def exibir_snackbar(mensagem: str):
        snack = ft.SnackBar(ft.Text(mensagem))
        page.snack_bar = snack
        snack.open = True
        page.update()

    def _travar_campos(travado: bool):
        for campo in campos_configuracao:
            campo.disabled = travado
        btn_executar.disabled = travado
        btn_resetar.disabled = travado

    # ── Execução ──────────────────────────────────────────────────────────
    async def executar_conciliacao(e):
        nonlocal file_razao_path, file_extrato_path, latest_output_path
        nonlocal tarefa_conciliacao, cancel_event

        if not file_razao_path or not file_extrato_path:
            exibir_snackbar("Selecione os dois arquivos primeiro!")
            return

        if not Path(file_razao_path).exists():
            exibir_snackbar("O arquivo de Razão selecionado não existe mais no disco.")
            return
        if not Path(file_extrato_path).exists():
            exibir_snackbar("O arquivo de Extrato selecionado não existe mais no disco.")
            return

        # Mapeamento de colunas: obrigatório escolher Data e Valor em cada
        # arquivo (o nome real na planilha pode ser qualquer um).
        if not aba_razao_dd.value or not col_data_razao_dd.value or not col_valor_razao_dd.value:
            exibir_snackbar("Selecione a aba e as colunas de Data/Valor do arquivo de Razão.")
            return
        if not aba_extrato_dd.value or not col_data_extrato_dd.value or not col_valor_extrato_dd.value:
            exibir_snackbar("Selecione a aba e as colunas de Data/Valor do arquivo de Extrato.")
            return

        # Validação dos parâmetros ANTES de travar a tela e disparar a thread,
        # com mensagem específica por campo em vez de um erro genérico vindo
        # de dentro do pipeline.
        try:
            tolerancia = _validar_numero(tolerancia_input.value, "Tolerância (R$)", float, minimo=0)
            janela = int(_validar_numero(janela_input.value, "Janela Temporal (Dias)", float, minimo=0))
            max_candidatos = int(_validar_numero(max_cands_input.value, "Máx Candidatos (1:N)", float, minimo=1))
            max_nm = int(_validar_numero(max_nm_input.value, "Máx Elementos (N:M)", float, minimo=1))
        except ValueError as ve:
            exibir_snackbar(str(ve))
            return

        try:
            status_text.value = "Processando conciliação... aguarde."
            status_text.color = ft.Colors.BLUE_700
            progress_bar.visible = True
            _travar_campos(True)
            btn_cancelar.visible = True
            btn_cancelar.disabled = False
            btn_baixar.visible = False
            results_row.visible = False
            avisos_container.visible = False
            avisos_container.controls = []
            page.update()

            # Snapshot dos parâmetros LIDOS AGORA (antes de a thread iniciar),
            # para garantir que o resultado corresponda exatamente ao que a
            # tela mostrava no momento do clique — mesmo que o usuário mexa
            # nos campos depois (eles já estão desabilitados, mas reforça a
            # garantia caso essa trava mude no futuro).
            aba_r = aba_razao_dd.value
            aba_e = aba_extrato_dd.value
            id_razao = None if col_id_razao_dd.value in (None, NENHUM) else col_id_razao_dd.value
            id_extrato = None if col_id_extrato_dd.value in (None, NENHUM) else col_id_extrato_dd.value

            output_path = TMP_DIR / f"Resultado_Conciliacao_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
            config = ConciliacaoConfig(
                arquivo_razao=file_razao_path,
                arquivo_extrato=file_extrato_path,
                arquivo_saida=str(output_path),
                tolerancia=tolerancia,
                janela_dias=janela,
                max_candidatos=max_candidatos,
                max_elementos_nm=max_nm,
                executar_nm=bool(executar_nm_cb.value),
                eliminar_anulados=eliminar_anulados_cb.value,
                # Agentes de IA (opcional)
                ia_modo=ia_modo_dd.value or "off",
                ia_provedor=ia_provedor_dd.value or "gemini",
                ia_api_key_env=(ia_api_key_env_input.value or "GEMINI_API_KEY").strip(),
                ia_auditar_matches=ia_auditar_dd.value or "apenas_risco",
                ia_auditoria_max_matches=int(
                    _validar_numero(ia_max_audit_input.value,
                                    "Máx. matches auditados", int, minimo=0)),
                sugerir_residual=bool(sugerir_residual_cb.value),
                sugerir_nm=bool(sugerir_nm_cb.value),
                max_sugestoes_por_execucao=int(
                    _validar_numero(max_sug_input.value,
                                    "Máx. sugestões por execução", int,
                                    minimo=0)),
                max_grupos_nm=int(
                    _validar_numero(max_grupos_nm_input.value,
                                    "Máx. grupos N:M", int, minimo=0)),
                ia_sugestoes_escopo=(
                    ia_sugestoes_escopo_dd.value or "apenas_gate"),
                ia_sugestoes_max=int(
                    _validar_numero(ia_sugestoes_max_input.value,
                                    "Máx. sugestões enviadas à IA", int,
                                    minimo=0)),
                # Revisão humana (Etapa 4)
                revisao_db=(revisao_db_input.value or "").strip(),
                aplicar_decisoes_revisao=bool(aplicar_decisoes_cb.value),
                # Mapeamento dinâmico de colunas (nomes reais escolhidos pelo usuário)
                coluna_data_razao=col_data_razao_dd.value,
                coluna_valor_razao=col_valor_razao_dd.value,
                coluna_texto_razao_orig=col_texto_razao_dd.value,
                coluna_id_razao=id_razao,
                coluna_data_extrato=col_data_extrato_dd.value,
                coluna_valor_extrato=col_valor_extrato_dd.value,
                coluna_texto_extrato_orig=col_texto_extrato_dd.value,
                coluna_id_extrato=id_extrato,
            )

            cancel_event = threading.Event()
            evento_local = cancel_event  # captura local estável para a thread

            def pipeline_worker():
                pipeline = PipelineConciliacao(config, cancel_event=evento_local)
                resultado = pipeline.executar(aba_razao=aba_r, aba_extrato=aba_e)
                # Reaproveita os DataFrames já normalizados pelo pipeline —
                # NÃO relê os arquivos do disco.
                exportar_excel(resultado, caminho_saida=config.arquivo_saida)
                return resultado

            tarefa_conciliacao = asyncio.create_task(asyncio.to_thread(pipeline_worker))
            resultado = await tarefa_conciliacao

            latest_output_path = output_path

            results_row.controls = [
                ft.Column([ft.Text("Total Matches", weight="bold"), ft.Text(str(len(resultado.matches)))]),
                ft.Column([ft.Text("Razão Pendente", weight="bold"), ft.Text(str(len(resultado.df_razao_pendente)))]),
                ft.Column([ft.Text("Extrato Pendente", weight="bold"), ft.Text(str(len(resultado.df_extrato_pendente)))]),
                ft.Column([ft.Text("Avisos", weight="bold"), ft.Text(str(len(resultado.avisos)))]),
            ]
            results_row.visible = True
            btn_baixar.visible = True

            if resultado.avisos:
                avisos_container.controls = [
                    ft.Text(
                        f"⚠️ {len(resultado.avisos)} aviso(s) de auditoria — alguns candidatos "
                        f"podem ter sido truncados por limites de desempenho. Detalhes na aba "
                        f"'Avisos_Auditoria' do Excel exportado.",
                        color=ft.Colors.ORANGE_900, size=13,
                    )
                ]
                avisos_container.visible = True

            status_text.value = "Sucesso! Processamento concluído."
            status_text.color = ft.Colors.GREEN_700
            exibir_snackbar("Conciliação concluída com sucesso!")

        except ConciliacaoCancelada:
            status_text.value = "Execução cancelada pelo usuário."
            status_text.color = ft.Colors.ORANGE_700
            exibir_snackbar("Ação interrompida — nenhum arquivo de resultado foi gerado.")
        except asyncio.CancelledError:
            status_text.value = "Execução cancelada pelo usuário."
            status_text.color = ft.Colors.ORANGE_700
        except Exception as ex:
            logger.error("Falha durante a execução da conciliação.", exc_info=True)
            status_text.value = f"Erro: {str(ex)}"
            status_text.color = ft.Colors.RED_700
            exibir_snackbar(
                "Ocorreu um erro durante o processamento. Detalhes completos "
                f"foram salvos em: {LOG_DIR / 'conciliador.log'}"
            )
        finally:
            progress_bar.visible = False
            _travar_campos(False)
            btn_cancelar.visible = False
            cancel_event = None
            page.update()

    # ── Botões de controle ────────────────────────────────────────────────
    btn_executar = ft.ElevatedButton(
        "🚀 Executar Conciliação",
        on_click=executar_conciliacao,
        style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=8)),
        height=50
    )

    btn_cancelar = ft.ElevatedButton(
        "Cancelar Execução",
        on_click=on_cancelar_click,
        visible=False,
        style=ft.ButtonStyle(color=ft.Colors.WHITE, bgcolor=ft.Colors.RED_700,
                             shape=ft.RoundedRectangleBorder(radius=8)),
        height=50
    )

    btn_resetar = ft.ElevatedButton(
        "🔄 Resetar Tudo",
        on_click=on_resetar_click,
        style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=8)),
        height=50
    )

    # ── Layout ────────────────────────────────────────────────────────────
    page.add(
        ft.Column([
            ft.Text("📊 Motor de Conciliação Financeira", size=32, weight="bold"),
            ft.Text("Versão Desktop", size=16, italic=True),
            ft.Divider(),

            ft.Row([
                ft.Column([
                    ft.Text("Configurações", size=20, weight="bold"),
                    tolerancia_input,
                    janela_input,
                    max_cands_input,
                    max_nm_input,
                    executar_nm_cb,
                    eliminar_anulados_cb,
                    ft.Divider(),
                    ft.Text("Agentes de IA (opcional)", size=16, weight="bold"),
                    ia_modo_dd,
                    ia_provedor_dd,
                    ia_api_key_env_input,
                    ia_auditar_dd,
                    ia_max_audit_input,
                    ft.Divider(),
                    ft.Text("Sugestões para o Residual", size=16, weight="bold"),
                    sugerir_residual_cb,
                    sugerir_nm_cb,
                    max_sug_input,
                    max_grupos_nm_input,
                    ia_sugestoes_escopo_dd,
                    ia_sugestoes_max_input,
                    ft.Divider(width=1),
                    ft.Text("Revisão Humana", size=16, weight="bold"),
                    revisao_db_input,
                    aplicar_decisoes_cb,
                ], width=300),

                ft.VerticalDivider(width=1),

                ft.Column([
                    ft.Text("Arquivos de Entrada", size=20, weight="bold"),
                    ft.Row([
                        ft.ElevatedButton("Selecionar Razão", icon=ft.Icons.UPLOAD_FILE, on_click=on_razao_click),
                        ft.Text(ref=path_razao, value="Nenhum arquivo selecionado")
                    ]),
                    ft.Row([
                        ft.ElevatedButton("Selecionar Extrato", icon=ft.Icons.UPLOAD_FILE, on_click=on_extrato_click),
                        ft.Text(ref=path_extrato, value="Nenhum arquivo selecionado")
                    ]),
                    ft.Container(height=10),

                    ft.Text("Mapeamento de Colunas", size=16, weight="bold"),
                    ft.Text(
                        "As colunas não precisam se chamar 'Data'/'Valor' — escolha "
                        "abaixo quais colunas de cada planilha correspondem a cada papel.",
                        size=12, italic=True, color=ft.Colors.GREY_700,
                    ),
                    ft.Row([
                        ft.Column([
                            ft.Text("Razão", weight="bold"),
                            aba_razao_dd,
                            col_data_razao_dd,
                            col_valor_razao_dd,
                            col_texto_razao_dd,
                            col_id_razao_dd,
                        ]),
                        ft.Column([
                            ft.Text("Extrato", weight="bold"),
                            aba_extrato_dd,
                            col_data_extrato_dd,
                            col_valor_extrato_dd,
                            col_texto_extrato_dd,
                            col_id_extrato_dd,
                        ]),
                    ], spacing=20),

                    ft.Container(height=20),

                    ft.Row([btn_executar, btn_cancelar, btn_resetar], spacing=10),

                    ft.Container(height=10),
                    status_text,
                    progress_bar,
                    ft.Divider(),
                    ft.Text("Resumo da Última Execução", size=18, weight="bold"),
                    results_row,
                    avisos_container,
                    ft.Container(height=10),
                    btn_baixar
                ], expand=True)
            ], expand=True)
        ])
    )


if __name__ == "__main__":
    try:
        ft.run(main)
    except AttributeError:
        ft.app(main)
