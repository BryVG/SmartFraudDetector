"""Limpeza de preços (células 3-4 do Untitled1.ipynb).

1. remove linhas sem descrição ou sem preço > 0;
2. em cada descrição com >= min_registros linhas, remove outliers de preço
   fora de [Q1 - fator_iqr*IQR, Q3 + fator_iqr*IQR];
3. mantém só descrições com >= min_registros linhas e coeficiente de
   variação <= max_cv.

A saída fica na mesma ordem do groupby.apply do notebook: descrições em ordem
alfabética e, dentro de cada uma, a ordem original das linhas.
"""

from __future__ import annotations

import pandas as pd

from .config import LIMPEZA


def limpar_precos(
    df: pd.DataFrame,
    col_desc: str = "descricao_normalizada",
    col_valor: str = "valorUnitarioHomologado",
    fator_iqr: float = LIMPEZA["fator_iqr"],
    max_cv: float = LIMPEZA["max_cv"],
    min_registros: int = LIMPEZA["min_registros"],
) -> tuple[pd.DataFrame, dict]:
    base = df.copy()
    base[col_valor] = pd.to_numeric(base[col_valor], errors="coerce")
    base = base.dropna(subset=[col_desc, col_valor])
    base = base[base[col_valor] > 0]

    g = base.groupby(col_desc)[col_valor]
    tamanho = g.transform("size")
    q1 = g.transform(lambda s: s.quantile(0.25))
    q3 = g.transform(lambda s: s.quantile(0.75))
    iqr = q3 - q1
    dentro = base[col_valor].between(q1 - fator_iqr * iqr, q3 + fator_iqr * iqr)
    filtrado = base[(tamanho < min_registros) | dentro]
    filtrado = filtrado.sort_values(col_desc, kind="mergesort").reset_index(drop=True)

    est = filtrado.groupby(col_desc)[col_valor].agg(qtd="count", media="mean", desvio="std")
    est["desvio"] = est["desvio"].fillna(0)
    est["cv"] = est["desvio"] / est["media"]
    validas = est[(est["qtd"] >= min_registros) & (est["cv"] <= max_cv)].index

    final = filtrado[filtrado[col_desc].isin(validas)].reset_index(drop=True)

    relatorio = {
        "linhas_entrada": int(len(df)),
        "linhas_saida": int(len(final)),
        "descricoes_entrada": int(df[col_desc].nunique()),
        "descricoes_saida": int(final[col_desc].nunique()),
        "parametros": {"fator_iqr": fator_iqr, "max_cv": max_cv, "min_registros": min_registros},
    }
    return final, relatorio
