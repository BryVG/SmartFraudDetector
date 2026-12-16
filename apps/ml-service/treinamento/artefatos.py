"""Tabelas de histórico e gravação dos artefatos lidos pelo FeatureService."""

from __future__ import annotations

import hashlib
import json
import platform
from datetime import datetime
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn

from .config import ARQUIVOS, FEATURES, MODELO, SCORE
from .features import DATA, DESC, FORN, ORGAO, PRECO, QTD, referencia_completa

PASTA_PRODUCAO = (Path(__file__).resolve().parent.parent / "artifacts").resolve()

COLUNAS_HISTORICO_API = [
    "numeroControlePNCP", FORN, ORGAO, DATA, DESC, "unidadeMedida", PRECO, QTD,
    "valorTotalHomologado", "valorGlobal", "numeroControlePncpCompra",
]


def tabelas_historico(df: pd.DataFrame, extras: dict) -> dict[str, pd.DataFrame]:
    """As 8 tabelas que o FeatureService consulta (mesmas colunas de produção)."""
    ref_p, ref_q = referencia_completa(df)
    # Uma linha por par (descrição, unidade) observado; estatística da descrição.
    pares = df[[DESC, "unidadeMedida"]].drop_duplicates().sort_values([DESC, "unidadeMedida"]).reset_index(drop=True)
    temporal = df[[ORGAO, FORN, DATA]].copy()
    temporal["data"] = temporal[DATA].dt.date
    temporal["minuto"] = temporal[DATA].dt.floor("min")
    return {
        "historico_api": df[COLUNAS_HISTORICO_API].reset_index(drop=True),
        "referencias_preco": pares.merge(ref_p, on=DESC, how="left", validate="many_to_one"),
        "referencias_quantidade": pares.merge(ref_q, on=DESC, how="inner", validate="many_to_one"),
        "historico_fornecedor": extras["historico_fornecedor"].reset_index(drop=True),
        "historico_orgao": df[[ORGAO, DESC, DATA, QTD]].reset_index(drop=True),
        "historico_concorrencia": df[[DESC, "unidadeMedida", FORN, DATA, PRECO]].reset_index(drop=True),
        "historico_temporal": temporal.reset_index(drop=True),
        "historico_contratos": extras["historico_contratos"].reset_index(drop=True),
    }


def _sha256(caminho: Path) -> str:
    h = hashlib.sha256()
    with open(caminho, "rb") as f:
        for bloco in iter(lambda: f.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


def gravar(saida: str | Path, *, modelo, neutros: dict, scores_iforest: np.ndarray, resultado: pd.DataFrame,
           lim: dict, tabelas: dict[str, pd.DataFrame], manifesto: dict, versao: str) -> Path:
    saida = Path(saida).resolve()
    pasta = saida / "artifacts"
    if pasta == PASTA_PRODUCAO or PASTA_PRODUCAO in pasta.parents:
        raise ValueError("Este script não grava sobre os artefatos de produção. "
                         "Gere em outra pasta e copie depois de validar.")
    pasta.mkdir(parents=True, exist_ok=True)

    ordenados = np.sort(scores_iforest)
    joblib.dump(modelo, pasta / ARQUIVOS["modelo"])
    joblib.dump(list(FEATURES), pasta / ARQUIVOS["features"])

    for nome, tabela in tabelas.items():
        tabela.to_parquet(pasta / ARQUIVOS[nome], index=False)

    config = {
        "versao": versao,
        "pesos": SCORE["pesos"],
        "pesos_estatisticos": SCORE["pesos_estatisticos"],
        "fator_sem_unidade": SCORE["fator_sem_unidade"],
        "thresholds": lim,
        "classes": {
            "BAIXO": {"min": 0.0, "max_exclusivo": lim["p75"]},
            "MODERADO": {"min": lim["p75"], "max_exclusivo": lim["p90"]},
            "ALTO": {"min": lim["p90"], "max_exclusivo": lim["p95"]},
            "MUITO_ALTO": {"min": lim["p95"], "max": 1.0},
        },
        "modelo": {"tipo": "IsolationForest", **{k: MODELO[k] for k in ("n_estimators", "random_state", "contamination")}},
        "observacao": "As classes representam prioridade relativa de investigação e não probabilidade ou prevalência de fraude.",
    }
    (pasta / ARQUIVOS["config"]).write_text(json.dumps(config, indent=4, ensure_ascii=False), encoding="utf-8")

    p_if = {k: float(np.quantile(scores_iforest, q)) for k, q in SCORE["percentis"].items()}
    # Mesmas chaves do metadata 3.1. Os scores históricos agora são DESTE modelo
    # (em produção o percentil é calculado com os scores do modelo 3.1).
    auxiliar = {
        "versao": versao,
        "modelo": "IsolationForest",
        "random_state": MODELO["random_state"],
        "n_estimators": MODELO["n_estimators"],
        "contamination": MODELO["contamination"],
        "features": list(FEATURES),
        "score_iforest": {"transformacao": "score = -decision_function", **p_if,
                          "scores_historicos_ordenados": ordenados},
        "referencias_neutras": neutros,
        "regras_estatisticas": {
            "score_normal_max": 2.0, "score_atencao_max": 3.0,
            "evidencia_preco_formula": "1-exp(-score_preco/3)",
            "evidencia_quantidade_formula": "1-exp(-score_quantidade/3)",
            "evidencia_consistencia_formula": "1-exp(-diferenca_total_relativa/0.25)",
        },
        "regras_consistencia": {"consistente_max": 0.001, "pequena_diferenca_max": 0.05, "diferenca_moderada_max": 0.25},
        "pesos_investigacao": {"preco": 0.4, "quantidade": 0.3, "consistencia": 0.3},
        "classificacao_iforest": {"baixo_max": p_if["p75"], "moderado_max": p_if["p90"], "alto_max": p_if["p95"]},
    }
    joblib.dump(auxiliar, pasta / ARQUIVOS["metadata_auxiliar"])

    sc = resultado["score_investigacao"]
    metadata = {
        "versao_pipeline": "PNCP-FRAUD-DETECTION-v2.0",
        "versao_modelo": versao,
        "dataset": {"registros_treinamento": int(len(resultado)), "features": len(FEATURES)},
        "features_modelo": list(FEATURES),
        "score": {**lim, "media": float(sc.mean()), "desvio_padrao": float(sc.std()),
                  "min": float(sc.min()), "max": float(sc.max())},
        "distribuicao": resultado["prioridade_investigacao"].value_counts().to_dict(),
        "qualidade_dados": {
            "fator_sem_unidade": SCORE["fator_sem_unidade"],
            "duplicatas_identificadas": manifesto.get("carga", {}).get("duplicatas_exatas"),
        },
    }
    joblib.dump(metadata, pasta / ARQUIVOS["metadata"])

    (saida / "relatorios").mkdir(exist_ok=True)
    resultado.to_parquet(saida / "relatorios" / "scores_treino.parquet", index=False)

    manifesto = {
        **manifesto,
        "versao": versao,
        "gerado_em": datetime.now().isoformat(timespec="seconds"),
        "ambiente": {"python": platform.python_version(), "sklearn": sklearn.__version__,
                     "pandas": pd.__version__, "numpy": np.__version__},
        "parametros_modelo": MODELO,
        "limiares": lim,
        "referencias_neutras": neutros,
        "distribuicao": metadata["distribuicao"],
        "arquivos": {p.name: _sha256(p) for p in sorted(pasta.iterdir())},
    }
    (saida / "manifesto.json").write_text(json.dumps(manifesto, indent=2, ensure_ascii=False, default=str),
                                          encoding="utf-8")
    return saida
