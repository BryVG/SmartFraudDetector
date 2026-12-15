"""Parâmetros do treino, extraídos do notebook Untitled1.ipynb e dos artefatos
de produção (apps/ml-service/artifacts). Nenhum valor aqui foi inventado: a
origem de cada um está no comentário ao lado."""

# Limpeza (células 3-4 do notebook)
LIMPEZA = {
    "fator_iqr": 1.5,
    "max_cv": 0.4,
    "min_registros": 3,
}

# Mínimo de registros anteriores para uma referência histórica valer
# (células 8-18: ">= 3" em todas as famílias causais)
MIN_HISTORICO = 3

# Pisos da escala robusta (células 30-31 e referências de produção)
PISO_ESCALA_PRECO = 0.05
PISO_ESCALA_QTD_LOG2 = True  # piso = np.log(2)

# IsolationForest (célula 38 e config_score_investigacao_final.json)
MODELO = {
    "n_estimators": 300,
    "contamination": "auto",
    "random_state": 42,
    "n_jobs": -1,
}

# Ordem exata das 24 features (features_iforest_causal_final.joblib)
FEATURES = [
    "log_preco",
    "log_quantidade",
    "distancia_log",
    "distancia_log_qtd",
    "quantidade_historico",
    "log_desvio_preco",
    "log_desvio_quantidade",
    "log_diferenca_total_v2",
    "total_sem_referencia_v2",
    "share_hist_pf_v2",
    "inverso_concentracao_hist_v2",
    "produto_fornecedor_exclusivo_hist_v2",
    "share_sem_referencia",
    "concentracao_sem_referencia",
    "exclusivo_sem_referencia",
    "log_qty_vs_orgao_hist_v2",
    "orgao_qty_sem_referencia_v2",
    "log_desvio_concorrencia_v2",
    "concorrencia_sem_referencia",
    "log_registros_mesmo_dia",
    "log_contracts_same_minute",
    "log_score_contrato_orgao_v2",
    "log_contratos_orgao_hist",
    "contrato_sem_referencia",
]

# Features que recebem o valor neutro quando não há histórico. O neutro é a
# mediana dos valores não nulos na base de treino (conferido: os 6 valores de
# metadata_modelo_causal_31.joblib são exatamente essas medianas).
FEATURES_NEUTRAS = [
    "share_hist_pf_v2",
    "inverso_concentracao_hist_v2",
    "log_qty_vs_orgao_hist_v2",
    "log_desvio_concorrencia_v2",
    "log_score_contrato_orgao_v2",
    "log_diferenca_total_v2",
]

# Score de investigação (células 40-46 e services/scoring_service.py)
SCORE = {
    "pesos": {
        "evidencia_estatistica": 0.4,
        "evidencia_isolation": 0.3,
        "evidencia_estrutural": 0.3,
    },
    "pesos_estatisticos": {"preco": 0.4, "quantidade": 0.3, "inconsistencia": 0.3},
    "fator_sem_unidade": 0.3,
    "divisor_preco": 3.0,
    "divisor_quantidade": 3.0,
    "divisor_consistencia": 0.25,
    "divisor_concorrencia": 1.0,
    "divisor_contrato": 2.0,
    "divisor_orgao_qtd": 2.0,
    "percentis": {"p75": 0.75, "p90": 0.90, "p95": 0.95},
}

# Nomes dos arquivos que o FeatureService/ScoringService carregam
ARQUIVOS = {
    "modelo": "isolation_forest_causal_final.joblib",
    "features": "features_iforest_causal_final.joblib",
    "metadata": "metadata_modelo_investigacao_final.joblib",
    "metadata_auxiliar": "metadata_modelo_causal_31.joblib",
    "config": "config_score_investigacao_final.json",
    "historico_api": "historico_api_causal.parquet",
    "referencias_preco": "referencias_preco_causal.parquet",
    "referencias_quantidade": "referencias_quantidade_causal.parquet",
    "historico_fornecedor": "historico_fornecedor_causal.parquet",
    "historico_orgao": "historico_orgao_causal.parquet",
    "historico_concorrencia": "historico_concorrencia_causal.parquet",
    "historico_temporal": "historico_temporal_causal.parquet",
    "historico_contratos": "historico_contratos_causal.parquet",
}
