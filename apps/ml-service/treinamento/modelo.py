"""Matriz de treino, IsolationForest e score de investigação.

O score é calculado com a mesma conta do services/scoring_service.py, para
que os limiares (p75/p90/p95) gravados na config valham para o que a API
calcula. As diferenças em relação ao notebook estão em PARIDADE abaixo.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

from .config import FEATURES, FEATURES_NEUTRAS, MODELO, SCORE

# Onde este módulo segue o serviço e não o notebook (o notebook tinha as duas
# versões em células diferentes; a da API é a que precisa bater):
PARIDADE = {
    "evidencia_isolation": "percentil por searchsorted(side='right') sobre os scores de treino "
                           "(notebook: rank(pct=True), diferença < 1/n)",
    "evidencia_estrutural": "componentes calculados sobre as features já preenchidas com os neutros "
                            "(notebook célula 42: NaN -> 0)",
}


def calcular_neutros(feats: pd.DataFrame) -> dict:
    """Mediana dos valores não nulos de cada feature neutra."""
    return {f: float(feats[f].dropna().median()) for f in FEATURES_NEUTRAS}


def montar_matriz(feats: pd.DataFrame, neutros: dict) -> pd.DataFrame:
    X = feats[FEATURES].copy()
    for f, v in neutros.items():
        X[f] = X[f].fillna(v)
    # Sem referência de preço/quantidade e exclusividade sem histórico ficam 0,
    # como no modelo de produção (o serviço também devolve 0 para exclusividade).
    return X.fillna(0.0).astype(float)


def treinar(X: pd.DataFrame, **params) -> IsolationForest:
    modelo = IsolationForest(**{**MODELO, **params})
    modelo.fit(X)
    return modelo


def _evid(x, divisor):
    return 1 - np.exp(-np.asarray(x, dtype=float) / divisor)


def score_investigacao(X: pd.DataFrame, score_iforest: np.ndarray, scores_ordenados: np.ndarray,
                       unidade_presente: np.ndarray) -> pd.DataFrame:
    s = SCORE
    out = pd.DataFrame(index=X.index)
    out["score_iforest"] = score_iforest
    out["evidencia_isolation"] = np.searchsorted(scores_ordenados, score_iforest, side="right") / len(scores_ordenados)

    out["evidencia_preco"] = _evid(X["log_desvio_preco"], s["divisor_preco"])
    out["evidencia_quantidade"] = _evid(X["log_desvio_quantidade"], s["divisor_quantidade"])
    consist = _evid(X["log_diferenca_total_v2"], s["divisor_consistencia"])
    confiab = np.where(unidade_presente, 1.0, s["fator_sem_unidade"])
    out["evidencia_inconsistencia_ajustada"] = consist * confiab
    pe = s["pesos_estatisticos"]
    out["evidencia_estatistica"] = (out["evidencia_preco"] * pe["preco"]
                                    + out["evidencia_quantidade"] * pe["quantidade"]
                                    + out["evidencia_inconsistencia_ajustada"] * pe["inconsistencia"])

    componentes = np.column_stack([
        _evid(X["log_desvio_concorrencia_v2"], s["divisor_concorrencia"]),
        _evid(X["log_score_contrato_orgao_v2"], s["divisor_contrato"]),
        _evid(X["log_qty_vs_orgao_hist_v2"], s["divisor_orgao_qtd"]),
        X["share_hist_pf_v2"].to_numpy() * 0.5 + X["produto_fornecedor_exclusivo_hist_v2"].to_numpy() * 0.5,
    ])
    out["evidencia_estrutural"] = componentes.mean(axis=1)

    p = s["pesos"]
    out["score_investigacao"] = (out["evidencia_estatistica"] * p["evidencia_estatistica"]
                                 + out["evidencia_isolation"] * p["evidencia_isolation"]
                                 + out["evidencia_estrutural"] * p["evidencia_estrutural"])
    return out


def limiares(score: pd.Series) -> dict:
    return {k: float(score.quantile(q)) for k, q in SCORE["percentis"].items()}


def classificar(score: pd.Series, lim: dict) -> pd.Series:
    """Mesma regra do ScoringService: < p75 BAIXO, < p90 MODERADO, < p95 ALTO."""
    return pd.Series(np.select(
        [score < lim["p75"], score < lim["p90"], score < lim["p95"]],
        ["BAIXO", "MODERADO", "ALTO"], default="MUITO_ALTO"), index=score.index)


def unidade_presente(df: pd.DataFrame) -> np.ndarray:
    """Mesma regra do AnalysisService: unidade não nula e não vazia."""
    u = df["unidadeMedida"]
    return (u.notna() & u.astype(str).str.strip().ne("")).to_numpy()
