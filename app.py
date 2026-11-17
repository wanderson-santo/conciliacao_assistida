import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import logging
import os
import shutil
import time
from pathlib import Path
from datetime import datetime

# Importações do seu motor de conciliação
from conciliacao.config import ConciliacaoConfig
from conciliacao.pipeline import PipelineConciliacao
from conciliacao.exporter import exportar_excel
from conciliacao.preprocessing.loader import listar_abas_excel, ler_colunas_aba

# --- CONFIGURAÇÃO DE DIRETÓRIOS E LOGS ---
APP_DIR = Path.home() / ".conciliador_financeiro"
TMP_DIR = APP_DIR / "resultados"
LOG_DIR = APP_DIR / "logs"

for d in [TMP_DIR, LOG_DIR]:
    d.mkdir(parents=True, exist_ok=True)

# Logging persistente
log_file = LOG_DIR / "conciliador_streamlit.log"
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler(log_file),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger("app_streamlit")

# Configuração da Página
st.set_page_config(page_title="Manus Conciliador", page_icon="📊", layout="wide")

st.title("📊 Motor de Conciliação Financeira")
st.markdown("Conciliação inteligente com Mapeamento Dinâmico de Colunas e Otimização Global.")

# ==========================================
# BARRA LATERAL (CONFIGURAÇÃO TÉCNICA)
# ==========================================
with st.sidebar:
    st.header("⚙️ Parâmetros do Motor")
    
    with st.expander("🛠️ Algoritmo", expanded=True):
        tolerancia = st.number_input("Tolerância (R$)", value=0.01, step=0.01, format="%.2f")
        janela = st.number_input("Janela Temporal (Dias)", value=25, step=1)
        max_candidatos = st.number_input("Máx Candidatos (1:N)", value=35, step=5)
        max_nm = st.number_input("Máx Elementos (N:M)", value=4, step=1)
        executar_nm = st.checkbox(
            "Permitir N:M automático",
            value=False,
            help="Recomendado manter desligado. Casos N:M devem ser "
                 "avaliados por um analista ou sugeridos por IA.",
        )
        n_threads = st.slider("Threads (Paralelismo)", 1, 16, 4)

    with st.expander("🎯 Política de Auto-Aceite (Human-in-the-loop)"):
        st.caption("O motor só concilia sozinho matches com evidência forte "
                   "e margem sobre a segunda melhor alternativa.")
        score_min_11 = st.number_input(
            "Score mínimo 1:1", value=80.0, min_value=0.0, max_value=100.0,
            step=1.0)
        margem_min_11 = st.number_input(
            "Margem mínima 1:1", value=10.0, min_value=0.0, max_value=100.0,
            step=1.0)
        score_min_1n = st.number_input(
            "Score mínimo 1:N", value=85.0, min_value=0.0, max_value=100.0,
            step=1.0)
        margem_min_1n = st.number_input(
            "Margem mínima 1:N", value=12.0, min_value=0.0, max_value=100.0,
            step=1.0)
        max_itens_1n_auto = st.number_input(
            "Máx. itens no auto-aceite 1:N", value=3, min_value=2, step=1)
        max_dispersao_dias_1n = st.number_input(
            "Dispersão máx. de datas no grupo 1:N (dias)",
            value=15, min_value=0, step=1)

    with st.expander("🤖 Agentes de IA (opcional)"):
        st.caption(
            "A IA não calcula matches nem somas. Ela apenas sugere/refina a "
            "classificação dos lançamentos. Em `shadow` nada muda no "
            "resultado; em `on` a classificação pode ser substituída quando "
            "a confiança for suficiente. Qualquer falha mantém as regras."
        )
        ia_modo = st.selectbox(
            "Modo de IA", ["off", "shadow", "on"], index=0,
            help="off = desligado; shadow = só registra sugestões; "
                 "on = pode substituir a classificação por regras.",
        )
        ia_provedor = st.selectbox(
            "Provedor", ["gemini", "claude", "cohere", "mock"], index=0)
        ia_modelo = st.text_input(
            "Modelo (vazio = padrão do provedor)", value="")
        ia_api_key_env = st.text_input(
            "Variável de ambiente da chave",
            value="GEMINI_API_KEY" if ia_provedor == "gemini"
            else ("ANTHROPIC_API_KEY" if ia_provedor == "claude"
                  else "COHERE_API_KEY"),
        )
        ia_confianca_min = st.slider(
            "Confiança mínima para reclassificar", 0.0, 1.0, 0.7, 0.05)
        ia_redigir = st.checkbox(
            "Redigir dados sensíveis antes de enviar", value=True)
        ia_apenas_outros = st.checkbox(
            "Chamar a IA apenas para lançamentos 'OUTROS'", value=True)
        ia_auditar_matches = st.selectbox(
            "Auditar matches com IA",
            ["apenas_risco", "todos", "nenhum"],
            index=0,
            help="apenas_risco = envia ao modelo só matches de risco "
                 "medio/alto (recomendado); nenhum = apenas diagnóstico "
                 "determinístico.",
        )
        ia_auditoria_max_matches = st.number_input(
            "Máx. matches auditados por IA", value=200, min_value=0, step=50,
            help="0 = sem limite. Use para controlar custo por execução.")
        ia_confianca_min_diagnostico = st.slider(
            "Confiança mínima do diagnóstico para substituir o parecer",
            0.0, 1.0, 0.6, 0.05)

    with st.expander("🧩 Sugestões para o Residual (Analista)"):
        st.caption(
            "Candidatos já calculados para os pendentes: 1:1, 1:N, N:1 e "
            "N:M limitado. Nada é auto-conciliado; a lista vira a aba "
            "Sugestoes_Analista para revisão humana."
        )
        sugerir_residual = st.checkbox(
            "Gerar sugestões 1:1 / 1:N / N:1", value=True)
        sugerir_nm = st.checkbox(
            "Gerar sugestões N:M (limitado)", value=True)
        max_sugestoes_por_item = st.number_input(
            "Máx. sugestões por item", value=3, min_value=1, step=1)
        max_sugestoes_por_execucao = st.number_input(
            "Máx. sugestões por execução (0 = sem limite)",
            value=500, min_value=0, step=50)
        max_grupos_nm = st.number_input(
            "Máx. grupos N:M sugeridos", value=100, min_value=0, step=10)
        ia_sugestoes_escopo = st.selectbox(
            "Escopo do agente decisor",
            ["apenas_gate", "todas", "nenhum"],
            index=0,
            help="apenas_gate = a IA ranqueia só os candidatos recusados "
                 "pelo gate (recomendado); nenhum = ranking determinístico.",
        )
        ia_sugestoes_max = st.number_input(
            "Máx. sugestões enviadas à IA", value=100, min_value=0, step=10,
            help="0 = sem limite. Use para controlar custo por execução.")
        ia_confianca_min_decisao = st.slider(
            "Confiança mínima do decisor para reordenar",
            0.0, 1.0, 0.6, 0.05)

    with st.expander("🧑‍⚖️ Revisão Humana (Fila de Decisões)"):
        st.caption(
            "As sugestões são persistidas em SQLite por conjunto de "
            "arquivos: reexecutar os mesmos planos preserva as decisões já "
            "tomadas. Decisões são registradas pela CLI "
            "`python -m conciliacao.review` e reaparecem na aba "
            "Sugestoes_Analista (status, analista, comentário e ajuste)."
        )
        revisao_db = st.text_input(
            "Banco da fila de revisão (SQLite)",
            value="revisoes.db",
            help="Deixe vazio para desligar a persistência da fila.",
        )

    with st.expander("🧠 Pesos do Scoring"):
        p_valor = st.slider("Peso Valor", 0, 200, 100)
        p_data = st.slider("Peso Data", 0, 200, 10)
        p_texto = st.slider("Peso Texto", 0, 200, 50)
        p_id = st.slider("Peso Identificador", 0, 200, 80)
        p_card = st.slider("Peso Cardinalidade", 0, 200, 20)

    st.markdown("---")
    eliminar_anulados = st.checkbox("Eliminar Anulados (Zero-Sum)", value=True)

# ==========================================
# ÁREA CENTRAL (UPLOADS E MAPEAMENTO)
# ==========================================
col1, col2 = st.columns(2)

# Dicionários para guardar o mapeamento
map_razao = {}
map_extrato = {}

with col1:
    st.subheader("📁 Arquivo Razão")
    razao_file = st.file_uploader("Upload Razão (Excel)", type=["xlsx", "xls"], key="razao")
    if razao_file:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        tmp_razao = TMP_DIR / f"tmp_{ts}_{razao_file.name}"
        with open(tmp_razao, "wb") as f:
            f.write(razao_file.getbuffer())
        
        abas = listar_abas_excel(str(tmp_razao))
        aba_r = st.selectbox("Aba do Razão", abas, key="aba_r")
        
        cols = ler_colunas_aba(str(tmp_razao), aba_r)
        st.info("Mapeie as colunas do Razão:")
        map_razao['data'] = st.selectbox("Coluna de Data", cols, index=cols.index("Data") if "Data" in cols else 0)
        map_razao['valor'] = st.selectbox("Coluna de Valor", cols, index=cols.index("Valor") if "Valor" in cols else (cols.index(" Valor ") if " Valor " in cols else 0))
        map_razao['texto'] = st.selectbox("Coluna de Descrição/Texto", cols, index=cols.index("Texto") if "Texto" in cols else 0)
        map_razao['id'] = st.selectbox("Coluna de Identificador (Opcional)", ["Nenhum"] + cols, index=cols.index("Número Referência") + 1 if "Número Referência" in cols else 0)
        
        st.session_state["path_razao"] = str(tmp_razao)
        st.session_state["aba_razao"] = aba_r

with col2:
    st.subheader("📁 Arquivo Extrato")
    extrato_file = st.file_uploader("Upload Extrato (Excel)", type=["xlsx", "xls"], key="extrato")
    if extrato_file:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        tmp_extrato = TMP_DIR / f"tmp_{ts}_{extrato_file.name}"
        with open(tmp_extrato, "wb") as f:
            f.write(extrato_file.getbuffer())
            
        abas = listar_abas_excel(str(tmp_extrato))
        aba_e = st.selectbox("Aba do Extrato", abas, key="aba_e")
        
        cols = ler_colunas_aba(str(tmp_extrato), aba_e)
        st.info("Mapeie as colunas do Extrato:")
        map_extrato['data'] = st.selectbox("Coluna de Data ", cols, index=cols.index("Data") if "Data" in cols else 0)
        map_extrato['valor'] = st.selectbox("Coluna de Valor ", cols, index=cols.index("Valor") if "Valor" in cols else (cols.index(" Valor ") if " Valor " in cols else 0))
        map_extrato['texto'] = st.selectbox("Coluna de Descrição/Lançamento", cols, index=cols.index("lançamento") if "lançamento" in cols else 0)
        map_extrato['id'] = st.selectbox("Coluna de Identificador/CNPJ (Opcional)", ["Nenhum"] + cols, index=cols.index("CPF/CNPJ") + 1 if "CPF/CNPJ" in cols else 0)
        
        st.session_state["path_extrato"] = str(tmp_extrato)
        st.session_state["aba_extrato"] = aba_e

st.markdown("---")

# ==========================================
# EXECUÇÃO
# ==========================================
if st.button("🚀 Iniciar Conciliação Dinâmica", type="primary", use_container_width=True):

    if not razao_file or not extrato_file:
        st.warning("⚠️ Por favor, faça o upload dos dois arquivos.")
    else:
        try:
            path_razao = st.session_state["path_razao"]
            path_extrato = st.session_state["path_extrato"]
            aba_r = st.session_state["aba_razao"]
            aba_e = st.session_state["aba_extrato"]
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            path_saida = TMP_DIR / f"Resultado_{ts}.xlsx"

            # Configurar o Motor com o mapeamento
            config = ConciliacaoConfig(
                arquivo_razao=path_razao,
                arquivo_extrato=path_extrato,
                arquivo_saida=str(path_saida),
                tolerancia=tolerancia,
                janela_dias=int(janela),
                max_candidatos=int(max_candidatos),
                max_elementos_nm=int(max_nm),
                executar_nm=bool(executar_nm),
                n_threads=int(n_threads),
                eliminar_anulados=eliminar_anulados,
                # Política de auto-aceite (Human-in-the-loop)
                score_min_11=float(score_min_11),
                margem_min_11=float(margem_min_11),
                score_min_1n=float(score_min_1n),
                margem_min_1n=float(margem_min_1n),
                max_itens_1n_auto=int(max_itens_1n_auto),
                max_dispersao_dias_1n=int(max_dispersao_dias_1n),
                # Agentes de IA (opcional)
                ia_modo=ia_modo,
                ia_provedor=ia_provedor,
                ia_modelo=ia_modelo.strip(),
                ia_api_key_env=ia_api_key_env.strip() or "GEMINI_API_KEY",
                ia_confianca_min_classificacao=float(ia_confianca_min),
                ia_redigir_dados=bool(ia_redigir),
                ia_classificar_apenas_outros=bool(ia_apenas_outros),
                ia_auditar_matches=ia_auditar_matches,
                ia_auditoria_max_matches=int(ia_auditoria_max_matches),
                ia_confianca_min_diagnostico=float(
                    ia_confianca_min_diagnostico),
                # Sugestões para o residual (Etapa 3)
                sugerir_residual=bool(sugerir_residual),
                sugerir_nm=bool(sugerir_nm),
                max_sugestoes_por_item=int(max_sugestoes_por_item),
                max_sugestoes_por_execucao=int(max_sugestoes_por_execucao),
                max_grupos_nm=int(max_grupos_nm),
                ia_sugestoes_escopo=ia_sugestoes_escopo,
                ia_sugestoes_max=int(ia_sugestoes_max),
                ia_confianca_min_decisao=float(
                    ia_confianca_min_decisao),
                # Revisão humana (Etapa 4)
                revisao_db=revisao_db.strip(),
                # Mapeamento de Colunas
                coluna_data_razao=map_razao['data'],
                coluna_valor_razao=map_razao['valor'],
                coluna_texto_razao_orig=map_razao['texto'],
                coluna_id_razao=map_razao['id'] if map_razao['id'] != "Nenhum" else None,
                
                coluna_data_extrato=map_extrato['data'],
                coluna_valor_extrato=map_extrato['valor'],
                coluna_texto_extrato_orig=map_extrato['texto'],
                coluna_id_extrato=map_extrato['id'] if map_extrato['id'] != "Nenhum" else None,
                
                # Pesos
                peso_valor=float(p_valor),
                peso_data=float(p_data),
                peso_texto=float(p_texto),
                peso_identificador=float(p_id),
                peso_cardinalidade=float(p_card)
            )

            with st.spinner(f"Processando conciliação..."):
                pipeline = PipelineConciliacao(config)
                resultado = pipeline.executar(aba_razao=aba_r, aba_extrato=aba_e)
                exportar_excel(resultado, caminho_saida=config.arquivo_saida)

            st.success("✅ Conciliação concluída!")
            st.session_state["resultado"] = resultado
            st.session_state["path_saida"] = str(path_saida)
            
        except Exception as e:
            logger.error(f"Erro: {str(e)}", exc_info=True)
            st.error(f"❌ Erro: {str(e)}")

# ==========================================
# DASHBOARD DE RESULTADOS (PÓS-EXECUÇÃO)
# ==========================================
if "resultado" in st.session_state:
    res = st.session_state["resultado"]
    path_saida = st.session_state["path_saida"]
    
    st.markdown("---")
    st.header("📈 Dashboard de Auditoria")
    
    # Métricas Principais
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Matches", len(res.matches))
    m2.metric("Pendências Razão", len(res.df_razao_pendente))
    m3.metric("Pendências Extrato", len(res.df_extrato_pendente))
    avg_score = sum(m.score for m in res.matches) / len(res.matches) if res.matches else 0
    m4.metric("Score Médio", f"{avg_score:.1f}%")

    # Gráficos
    g1, g2 = st.columns(2)
    
    with g1:
        if res.matches:
            scores = [m.score for m in res.matches]
            fig_score = px.histogram(scores, nbins=20, title="Distribuição de Scores de Confiança",
                                    labels={'value': 'Score', 'count': 'Frequência'},
                                    color_discrete_sequence=['#636EFA'])
            st.plotly_chart(fig_score, use_container_width=True)
            
    with g2:
        # Volume por Categoria
        if res.matches:
            # Pegar categorias do lado origem de cada match
            cats = []
            for m in res.matches:
                # Pegar a primeira linha do grupo de origem para ver a categoria
                idx = m.indices_origem[0]
                cat = res.df_razao_normalizado.at[idx, "Classificacao"]
                cats.append(cat)
            
            df_cats = pd.Series(cats).value_counts().reset_index()
            df_cats.columns = ["Categoria", "Qtd"]
            fig_cat = px.pie(df_cats, values='Qtd', names='Categoria', title="Volume por Categoria (Matches)")
            st.plotly_chart(fig_cat, use_container_width=True)

    # Tabela Interativa de Matches
    st.subheader("🔍 Revisão de Batimentos")
    if res.matches:
        # Preparar DataFrame completo para exibição
        dados_display = []
        for m in res.matches:
            idx = m.indices_origem[0]
            cat = res.df_razao_normalizado.at[idx, "Classificacao"]
            dados_display.append({
                "Fase": m.fase,
                "Tipo": m.tipo_match.value,
                "Categoria": cat,
                "Valor": m.valor_origem,
                "Score_Num": m.score,
                "Score": f"{m.score:.1f}%",
                "Detalhes": m.detalhes_score
            })
        df_display = pd.DataFrame(dados_display)
        
        # Filtros Superiores
        f1, f2, f3 = st.columns(3)
        with f1:
            min_score = st.slider("Score Mínimo", 0, 100, 0)
        with f2:
            categorias_unicas = ["Todas"] + sorted(df_display["Categoria"].unique().tolist())
            cat_filter = st.selectbox("Filtrar Categoria", categorias_unicas)
        with f3:
            tipos_unicos = ["Todos"] + sorted(df_display["Tipo"].unique().tolist())
            tipo_filter = st.selectbox("Filtrar Tipo Match", tipos_unicos)
            
        # Aplicação dos Filtros
        mask = (df_display["Score_Num"] >= min_score)
        if cat_filter != "Todas":
            mask &= (df_display["Categoria"] == cat_filter)
        if tipo_filter != "Todos":
            mask &= (df_display["Tipo"] == tipo_filter)
            
        df_filtered = df_display[mask].drop(columns=["Score_Num"])
        
        st.dataframe(df_filtered, use_container_width=True, hide_index=True)
        st.caption(f"Exibindo {len(df_filtered)} de {len(df_display)} matches.")

    # Download
    st.markdown("---")
    with open(path_saida, "rb") as file:
        st.download_button(
            label="📥 Baixar Relatório Completo (Excel)",
            data=file,
            file_name=f"Resultado_Conciliacao_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True
        )
