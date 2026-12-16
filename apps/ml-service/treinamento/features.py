"""Features do modelo, calculadas sobre a base limpa.

Cada função devolve um DataFrame alinhado ao índice da base (uma linha por
registro). "Histórico" é sempre o que aconteceu ANTES do timestamp do
registro: registros no mesmo timestamp não entram na própria referência.
Exceções herdadas do notebook estão documentadas na própria função.

Origem de cada família no Untitled1.ipynb:
- preço/quantidade: referência por descrição (ver referencia_*).
- consistência do total: services/feature_service.py (a célula original não
  está no notebook; a fórmula do serviço reproduz os valores do treino).
- fornecedor: células 9 (share) e 10 (HHI e exclusividade).
- órgão x quantidade: células 11-12.
- concorrência: células 14-15.
- contrato: células 16-18 (score robusto) e 20/22 (quantidade de contratos).
- temporal: células 25-26 (versão global, igual à do serviço).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .config import MIN_HISTORICO, PISO_ESCALA_PRECO

DESC = "descricao_normalizada"
DATA = "dataPublicacaoPncp"
FORN = "niFornecedor"
ORGAO = "orgaoEntidade.cnpj"
EVENTO = "numeroControlePNCP"
PRECO = "valorUnitarioHomologado"
QTD = "quantidade"


def _historico(df: pd.DataFrame, grupo: list[str], coluna: str) -> pd.Series:
    """Soma acumulada de `coluna` dentro de `grupo`, sem o valor atual.
    `df` precisa estar ordenado por tempo dentro do grupo."""
    return df.groupby(grupo, dropna=False)[coluna].cumsum() - df[coluna]


def _robusta(valores: np.ndarray, piso: float) -> tuple[float, float, float, float]:
    mediana = float(np.median(valores))
    mad = float(np.median(np.abs(valores - mediana)))
    iqr = float(np.percentile(valores, 75) - np.percentile(valores, 25))
    return mediana, mad, iqr, max(mad * 1.4826, iqr / 1.349, piso)


def confianca(n: int) -> str:
    if n >= 20:
        return "alta"
    if n >= 10:
        return "boa"
    if n >= 5:
        return "moderada"
    return "baixa"


# ---------------------------------------------------------------------------
# Preço e quantidade
# ---------------------------------------------------------------------------

def referencia_completa(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Estatísticas por descrição sobre a base inteira (o que o serviço usa)."""
    piso_qtd = float(np.log(2))
    linhas_p, linhas_q = [], []
    for desc, g in df.groupby(DESC, sort=True):
        p = g[PRECO].dropna().to_numpy(dtype=float)
        if len(p):
            m, mad, iqr, esc = _robusta(np.log1p(p), PISO_ESCALA_PRECO)
            linhas_p.append((desc, m, mad, iqr, esc, len(p), confianca(len(p))))
        q_raw = g[QTD]
        q = q_raw.dropna().to_numpy(dtype=float)
        if len(q):
            m, _, _, esc = _robusta(np.log1p(q), piso_qtd)
            linhas_q.append((desc, m, esc, float(q_raw.median()), float(q_raw.min()),
                             float(q_raw.max()), int(q_raw.nunique()), len(q), confianca(len(q))))
    ref_p = pd.DataFrame(linhas_p, columns=[DESC, "mediana_log", "mad_log", "iqr_log",
                                            "escala_robusta", "quantidade_historico", "confianca_referencia"])
    ref_q = pd.DataFrame(linhas_q, columns=[DESC, "mediana_log_qtd", "escala_robusta_qtd", "quantidade_mediana",
                                            "quantidade_min", "quantidade_max", "quantidade_unica", "registros",
                                            "confianca_referencia_qtd"])
    return ref_p, ref_q


def _referencia_causal(df: pd.DataFrame, coluna: str) -> pd.DataFrame:
    """Células 30-34: para cada linha, mediana de log1p dos valores anteriores
    da mesma descrição (>= 3). Herda do notebook: linhas no mesmo timestamp
    entram no histórico umas das outras, na ordem (data, evento, linha)."""
    ordem = df.assign(_id=np.arange(len(df))).sort_values([DESC, DATA, EVENTO, "_id"], kind="mergesort")
    med = np.full(len(df), np.nan)
    n_hist = np.zeros(len(df), dtype=int)
    for _, g in ordem.groupby(DESC, sort=False):
        hist: list[float] = []
        for i, v in zip(g["_id"].to_numpy(), g[coluna].to_numpy(dtype=float)):
            n_hist[i] = len(hist)
            if len(hist) >= MIN_HISTORICO:
                med[i] = np.median(np.log1p(np.asarray(hist)))
            if not np.isnan(v) and v > 0:
                hist.append(v)
    return pd.DataFrame({"mediana": med, "n": n_hist}, index=df.index)


def features_preco_quantidade(df: pd.DataFrame, modo: str = "completa") -> pd.DataFrame:
    p = df[PRECO].astype(float)
    q = df[QTD].astype(float)
    if modo == "completa":
        ref_p, ref_q = referencia_completa(df)
        med_p = df[DESC].map(ref_p.set_index(DESC)["mediana_log"])
        med_q = df[DESC].map(ref_q.set_index(DESC)["mediana_log_qtd"])
        n_hist = df[DESC].map(ref_q.set_index(DESC)["registros"])
    elif modo == "causal":
        rp, rq = _referencia_causal(df, PRECO), _referencia_causal(df, QTD)
        med_p, med_q, n_hist = rp["mediana"], rq["mediana"], rp["n"]
    else:
        raise ValueError(f"modo de referência desconhecido: {modo}")

    out = pd.DataFrame(index=df.index)
    out["log_preco"] = np.log1p(p.clip(lower=0))
    out["log_quantidade"] = np.log1p(q.clip(lower=0))
    out["distancia_log"] = (out["log_preco"] - med_p).abs()
    out["distancia_log_qtd"] = (out["log_quantidade"] - med_q).abs()
    out["quantidade_historico"] = n_hist.astype(float)
    out["log_desvio_preco"] = np.log1p((p / np.expm1(med_p) - 1).abs())
    out["log_desvio_quantidade"] = np.log1p((q / np.expm1(med_q) - 1).abs())
    return out


# ---------------------------------------------------------------------------
# Consistência do total
# ---------------------------------------------------------------------------

def features_consistencia(df: pd.DataFrame) -> pd.DataFrame:
    p, q = df[PRECO].astype(float), df[QTD].astype(float)
    t = df["valorTotalHomologado"].astype(float)
    sem = t.isna() | (t == 0)
    with np.errstate(divide="ignore", invalid="ignore"):
        dif = np.log1p((p * q - t).abs() / t.abs())
    return pd.DataFrame({
        "log_diferenca_total_v2": np.where(sem, 0.0, dif),
        "total_sem_referencia_v2": sem.astype(int),
    }, index=df.index)


# ---------------------------------------------------------------------------
# Fornecedor (células 9-10)
# ---------------------------------------------------------------------------

def eventos_fornecedor(df: pd.DataFrame) -> pd.DataFrame:
    ev = df.groupby([DESC, DATA, FORN], dropna=False).size().reset_index(name="_qtd_evento_fornecedor")
    return ev.sort_values([DESC, FORN, DATA], kind="mergesort").reset_index(drop=True)


def features_fornecedor(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    ev = eventos_fornecedor(df)
    ev["_hist_forn"] = _historico(ev, [DESC, FORN], "_qtd_evento_fornecedor")

    # HHI incremental: (h + c)^2 - h^2 por fornecedor, somado por produto+timestamp
    ev["_inc"] = 2 * ev["_hist_forn"] * ev["_qtd_evento_fornecedor"] + ev["_qtd_evento_fornecedor"] ** 2
    ev["_novo"] = (ev["_hist_forn"] == 0).astype(int)
    prod = ev.groupby([DESC, DATA], dropna=False).agg(
        _qtd=("_qtd_evento_fornecedor", "sum"), _inc=("_inc", "sum"), _novos=("_novo", "sum"),
    ).reset_index().sort_values([DESC, DATA], kind="mergesort").reset_index(drop=True)
    prod["_hist_prod"] = _historico(prod, [DESC], "_qtd")
    prod["_soma_quad"] = _historico(prod, [DESC], "_inc")
    prod["_forn_hist"] = _historico(prod, [DESC], "_novos")

    tem = prod["_hist_prod"] >= MIN_HISTORICO
    prod["inverso_concentracao_hist_v2"] = np.where(tem, 1 - prod["_soma_quad"] / prod["_hist_prod"] ** 2, np.nan)
    # Notebook: "exclusivo" = só um fornecedor no histórico, seja ele o atual ou não.
    prod["produto_fornecedor_exclusivo_hist_v2"] = np.where(tem, (prod["_forn_hist"] == 1).astype(int), np.nan)

    ev = ev.merge(prod[[DESC, DATA, "_hist_prod", "inverso_concentracao_hist_v2",
                        "produto_fornecedor_exclusivo_hist_v2"]],
                  on=[DESC, DATA], how="left", validate="many_to_one")
    ev["share_hist_pf_v2"] = np.where(ev["_hist_prod"] >= MIN_HISTORICO, ev["_hist_forn"] / ev["_hist_prod"], np.nan)
    ev["share_sem_referencia"] = ev["share_hist_pf_v2"].isna().astype(int)
    ev["concentracao_sem_referencia"] = ev["inverso_concentracao_hist_v2"].isna().astype(int)
    ev["exclusivo_sem_referencia"] = ev["produto_fornecedor_exclusivo_hist_v2"].isna().astype(int)

    cols = ["share_hist_pf_v2", "inverso_concentracao_hist_v2", "produto_fornecedor_exclusivo_hist_v2",
            "share_sem_referencia", "concentracao_sem_referencia", "exclusivo_sem_referencia"]
    linhas = df[[DESC, DATA, FORN]].merge(ev[[DESC, DATA, FORN] + cols], on=[DESC, DATA, FORN],
                                          how="left", validate="many_to_one")
    assert len(linhas) == len(df)
    linhas.index = df.index
    return linhas[cols], ev[[DESC, FORN, DATA, "_qtd_evento_fornecedor"]]


# ---------------------------------------------------------------------------
# Órgão x quantidade (células 11-12)
# ---------------------------------------------------------------------------

def features_orgao(df: pd.DataFrame) -> pd.DataFrame:
    chaves = [ORGAO, DESC, DATA]
    ev = df.groupby(chaves, dropna=False).agg(_n=(QTD, "size"), _soma=(QTD, "sum")).reset_index()
    ev = ev.sort_values(chaves, kind="mergesort").reset_index(drop=True)
    ev["_n_hist"] = _historico(ev, [ORGAO, DESC], "_n")
    ev["_soma_hist"] = _historico(ev, [ORGAO, DESC], "_soma")
    with np.errstate(divide="ignore", invalid="ignore"):
        ev["_media"] = np.where(ev["_n_hist"] > 0, ev["_soma_hist"] / ev["_n_hist"], np.nan)
    ev["orgao_qty_sem_referencia_v2"] = (ev["_n_hist"] < MIN_HISTORICO).astype(int)

    linhas = df[chaves + [QTD]].merge(ev[chaves + ["_n_hist", "_media", "orgao_qty_sem_referencia_v2"]],
                                      on=chaves, how="left", validate="many_to_one")
    assert len(linhas) == len(df)
    razao = np.where(linhas["_n_hist"] >= MIN_HISTORICO, linhas[QTD] / linhas["_media"], np.nan)
    return pd.DataFrame({
        "log_qty_vs_orgao_hist_v2": np.log1p(razao),
        "orgao_qty_sem_referencia_v2": linhas["orgao_qty_sem_referencia_v2"].to_numpy(),
    }, index=df.index)


# ---------------------------------------------------------------------------
# Concorrência (células 14-15)
# ---------------------------------------------------------------------------

def features_concorrencia(df: pd.DataFrame) -> pd.DataFrame:
    base = df[[DESC, DATA, FORN, PRECO]].assign(_log=np.log1p(df[PRECO].astype(float)))

    ev = base.groupby([DESC, DATA, FORN], dropna=False).agg(_n=("_log", "size"), _s=("_log", "sum")).reset_index()
    ev = ev.sort_values([DESC, FORN, DATA], kind="mergesort").reset_index(drop=True)
    ev["_n_forn"] = _historico(ev, [DESC, FORN], "_n")
    ev["_s_forn"] = _historico(ev, [DESC, FORN], "_s")

    prod = base.groupby([DESC, DATA], dropna=False).agg(_n=("_log", "size"), _s=("_log", "sum")).reset_index()
    prod = prod.sort_values([DESC, DATA], kind="mergesort").reset_index(drop=True)
    prod["_n_prod"] = _historico(prod, [DESC], "_n")
    prod["_s_prod"] = _historico(prod, [DESC], "_s")

    ev = ev.merge(prod[[DESC, DATA, "_n_prod", "_s_prod"]], on=[DESC, DATA], how="left", validate="many_to_one")
    ev["_n_outros"] = ev["_n_prod"] - ev["_n_forn"]
    ev["_media_outros"] = np.where(ev["_n_outros"] >= MIN_HISTORICO,
                                   (ev["_s_prod"] - ev["_s_forn"]) / ev["_n_outros"], np.nan)
    ev["concorrencia_sem_referencia"] = (ev["_n_outros"] < MIN_HISTORICO).astype(int)

    linhas = base.merge(ev[[DESC, DATA, FORN, "_n_outros", "_media_outros", "concorrencia_sem_referencia"]],
                        on=[DESC, DATA, FORN], how="left", validate="many_to_one")
    assert len(linhas) == len(df)
    desvio = np.where(linhas["_n_outros"] >= MIN_HISTORICO, (linhas["_log"] - linhas["_media_outros"]).abs(), np.nan)
    return pd.DataFrame({
        "log_desvio_concorrencia_v2": np.log1p(desvio),
        "concorrencia_sem_referencia": linhas["concorrencia_sem_referencia"].to_numpy(),
    }, index=df.index)


# ---------------------------------------------------------------------------
# Contrato / evento (células 16-18, 20, 22)
# ---------------------------------------------------------------------------

def compras(df: pd.DataFrame) -> pd.DataFrame:
    """Uma linha por evento (numeroControlePNCP), na ordem causal da célula 7."""
    ordenado = df.sort_values([DATA, EVENTO], kind="mergesort")
    return ordenado[[EVENTO, ORGAO, DATA, "valorGlobal"]].drop_duplicates(EVENTO).reset_index(drop=True)


def features_contrato(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    c = compras(df)
    c["_log_valor"] = np.log1p(c["valorGlobal"].clip(lower=0))
    c = c.sort_values([ORGAO, DATA, EVENTO], kind="mergesort").reset_index(drop=True)

    score = np.full(len(c), np.nan)
    flag = np.ones(len(c), dtype=int)
    n_anteriores = np.zeros(len(c), dtype=int)
    for _, g in c.groupby(ORGAO, sort=False, dropna=False):
        idx = g.index.to_numpy()
        datas = g[DATA].to_numpy()
        logs = g["_log_valor"].to_numpy(dtype=float)
        for d in np.unique(datas):
            antes = datas < d
            atuais = idx[datas == d]
            n_anteriores[atuais] = int(antes.sum())  # célula 20: compras do órgão antes do timestamp
            hist = logs[antes]
            hist = hist[~np.isnan(hist)]
            if len(hist) >= MIN_HISTORICO:
                med, _, _, esc = _robusta(hist, PISO_ESCALA_PRECO)
                flag[atuais] = 0
                score[atuais] = np.log1p(np.abs(logs[datas == d] - med) / esc)
    c["log_score_contrato_orgao_v2"] = score
    c["contrato_sem_referencia"] = flag
    c["log_contratos_orgao_hist"] = np.log1p(n_anteriores)

    cols = ["log_score_contrato_orgao_v2", "contrato_sem_referencia", "log_contratos_orgao_hist"]
    linhas = df[[EVENTO]].merge(c[[EVENTO] + cols], on=EVENTO, how="left", validate="many_to_one")
    assert len(linhas) == len(df)
    linhas.index = df.index

    hist_contratos = c[[EVENTO, ORGAO, DATA, "valorGlobal"]].rename(
        columns={ORGAO: "orgao_cnpj", DATA: "data_compra"})
    return linhas[cols], hist_contratos


# ---------------------------------------------------------------------------
# Temporal (células 25-26)
# ---------------------------------------------------------------------------

def features_temporais(df: pd.DataFrame) -> pd.DataFrame:
    """Eventos anteriores no mesmo dia / minuto, em todo o PNCP (não por órgão).
    Herda do notebook e do serviço: eventos no mesmo timestamp são ordenados
    pelo número de controle e contam como "anteriores" uns dos outros."""
    ev = (df[[EVENTO, DATA]].dropna().drop_duplicates(EVENTO)
          .sort_values([DATA, EVENTO]).reset_index(drop=True))
    ev["_dia"] = ev[DATA].dt.date
    ev["_min"] = ev[DATA].dt.floor("min")
    ev["log_registros_mesmo_dia"] = np.log1p(ev.groupby("_dia").cumcount())
    ev["log_contracts_same_minute"] = np.log1p(ev.groupby("_min").cumcount())
    cols = ["log_registros_mesmo_dia", "log_contracts_same_minute"]
    linhas = df[[EVENTO]].merge(ev[[EVENTO] + cols], on=EVENTO, how="left", validate="many_to_one")
    linhas.index = df.index
    return linhas[cols]


# ---------------------------------------------------------------------------
# Tudo junto
# ---------------------------------------------------------------------------

def calcular_features(df: pd.DataFrame, modo_referencia: str = "completa") -> tuple[pd.DataFrame, dict]:
    forn, hist_forn = features_fornecedor(df)
    contrato, hist_contratos = features_contrato(df)
    partes = [
        features_preco_quantidade(df, modo_referencia),
        features_consistencia(df),
        forn,
        features_orgao(df),
        features_concorrencia(df),
        features_temporais(df),
        contrato,
    ]
    feats = pd.concat(partes, axis=1)
    return feats, {"historico_fornecedor": hist_forn, "historico_contratos": hist_contratos}
