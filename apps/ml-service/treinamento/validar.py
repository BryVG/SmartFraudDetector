"""Valida uma saída do pipeline.

1. Compara as 8 tabelas com os parquets de produção (artifacts/), linha a
   linha, depois de pôr ambos no mesmo formato (CNPJ como texto de 14 dígitos,
   ordem das linhas).
2. Aplica o modelo de produção à matriz gerada e compara com os scores
   históricos guardados no metadata de produção.
3. Paridade treino x API: carrega o FeatureService/ScoringService de verdade
   apontando para a saída e recalcula N linhas de treino. As features e o
   score da API devem ser iguais aos do treino.

Uso (a partir de apps/ml-service):
    python -m treinamento.validar --saida C:/caminho/saida [--amostra 200]
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from .config import ARQUIVOS, FEATURES

RAIZ = Path(__file__).resolve().parent.parent
PRODUCAO = RAIZ / "artifacts"


def _canonico(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for c in out.columns:
        if c in ("orgaoEntidade.cnpj", "orgao_cnpj"):
            out[c] = out[c].map(lambda v: None if pd.isna(v) else str(int(v)).zfill(14) if not isinstance(v, str) else v)
        if out[c].dtype.kind == "f":
            out[c] = out[c].round(9)
        out[c] = out[c].astype(str)
    return out.sort_values(list(out.columns)).reset_index(drop=True)


def comparar_tabelas(saida: Path) -> dict:
    res = {}
    for nome in ("historico_api", "referencias_preco", "referencias_quantidade", "historico_fornecedor",
                 "historico_orgao", "historico_concorrencia", "historico_temporal", "historico_contratos"):
        novo = pd.read_parquet(saida / "artifacts" / ARQUIVOS[nome])
        prod = pd.read_parquet(PRODUCAO / ARQUIVOS[nome])
        cols = [c for c in prod.columns if c in novo.columns]
        a, b = _canonico(novo[cols]), _canonico(prod[cols])
        iguais = len(a) == len(b) and a.equals(b)
        res[nome] = {"linhas_novo": len(novo), "linhas_producao": len(prod),
                     "colunas_faltando": [c for c in prod.columns if c not in novo.columns],
                     "identicas": bool(iguais)}
        if not iguais and len(a) == len(b):
            res[nome]["linhas_diferentes"] = int((a != b).any(axis=1).sum())
    return res


def comparar_modelo_producao(saida: Path) -> dict:
    sc = pd.read_parquet(saida / "relatorios" / "scores_treino.parquet")
    X = sc[FEATURES].astype(float)
    m = joblib.load(PRODUCAO / ARQUIVOS["modelo"])
    ref = np.sort(np.asarray(joblib.load(PRODUCAO / ARQUIVOS["metadata_auxiliar"])["score_iforest"]["scores_historicos_ordenados"]))
    s = np.sort(-m.decision_function(X))
    out = {"linhas": len(X), "linhas_producao": len(ref)}
    if len(s) == len(ref):
        out["max_dif_scores_ordenados"] = float(np.abs(s - ref).max())
    novo = joblib.load(saida / "artifacts" / ARQUIVOS["metadata_auxiliar"])["referencias_neutras"]
    prod = joblib.load(PRODUCAO / ARQUIVOS["metadata_auxiliar"])["referencias_neutras"]
    out["neutros_iguais"] = all(np.isclose(novo[k], prod[k]) for k in prod)
    return out


@contextlib.contextmanager
def _em(pasta: Path):
    anterior = os.getcwd()
    os.chdir(pasta)
    try:
        yield
    finally:
        os.chdir(anterior)


def paridade_servico(saida: Path, amostra: int, semente: int = 0) -> dict:
    """Recalcula linhas de treino pelo serviço real usando os artefatos novos."""
    sys.path.insert(0, str(RAIZ))
    from services.feature_service import FeatureService
    from services.scoring_service import ScoringService

    sc = pd.read_parquet(saida / "relatorios" / "scores_treino.parquet")
    linhas = sc.sample(min(amostra, len(sc)), random_state=semente)
    with _em(saida), contextlib.redirect_stdout(io.StringIO()):
        fs = FeatureService()
    ss = ScoringService(fs)

    difs = {f: 0 for f in FEATURES}
    exemplos: dict[str, list] = {f: [] for f in FEATURES}
    dif_score, dif_classe, erros = [], 0, []
    for _, r in linhas.iterrows():
        try:
            f = fs.calcular_features_completas(
                descricao=r["descricao_normalizada"], unidade=r["unidadeMedida"],
                preco=float(r["valorUnitarioHomologado"]), quantidade=float(r["quantidade"]),
                valor_total=r["valorTotalHomologado"], fornecedor=r["niFornecedor"],
                orgao=r["orgaoEntidade.cnpj"], data_compra=r["dataPublicacaoPncp"],
                numeroControlePNCP=r["numeroControlePNCP"])
        except Exception as e:  # noqa: BLE001 - queremos contar qualquer falha
            erros.append(f"{type(e).__name__}: {e}")
            continue
        for k in FEATURES:
            if not np.isclose(float(f[k]), float(r[k]), atol=1e-9, equal_nan=True):
                difs[k] += 1
                if len(exemplos[k]) < 3:
                    exemplos[k].append({"treino": float(r[k]), "api": float(f[k])})
        u = r["unidadeMedida"]
        conf = 1.0 if u is not None and not pd.isna(u) and str(u).strip() != "" else 0.30
        s = ss.calcular_score(f, conf)
        dif_score.append(abs(s["score_investigacao"] - r["score_investigacao"]))
        dif_classe += s["prioridade_investigacao"] != r["prioridade_investigacao"]
    return {
        "linhas": len(linhas), "erros": len(erros), "exemplos_erro": erros[:3],
        "features_com_diferenca": {k: v for k, v in difs.items() if v},
        "exemplos_diferenca": {k: v for k, v in exemplos.items() if v},
        "max_dif_score": float(max(dif_score)) if dif_score else None,
        "classes_diferentes": int(dif_classe),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--saida", required=True)
    ap.add_argument("--amostra", type=int, default=200)
    ap.add_argument("--sem-producao", action="store_true", help="pula as comparações com artifacts/ (base nova)")
    a = ap.parse_args()
    saida = Path(a.saida).resolve()
    rel = {}
    if not a.sem_producao:
        rel["tabelas"] = comparar_tabelas(saida)
        rel["modelo_producao"] = comparar_modelo_producao(saida)
    rel["paridade_servico"] = paridade_servico(saida, a.amostra)
    (saida / "relatorios" / "validacao.json").write_text(json.dumps(rel, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(rel, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
