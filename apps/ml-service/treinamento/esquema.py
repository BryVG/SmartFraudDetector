"""Carga e validação da base de treino.

Todo o pipeline trabalha sobre um único formato canônico (COLUNAS). Os nomes
são os que o FeatureService já usa nos parquets, para que os artefatos gerados
sejam lidos sem mudar o serviço.

Dois adaptadores:
- carregar_legado: o RESULTADOS05-02.xlsx usado no Untitled1.ipynb.
- carregar_nova_base: a base que será coletada da API do PNCP (doc 10 do
  planejamento). O mapeamento fica em MAPA_NOVA_BASE e pode ser trocado por um
  JSON sem mexer no código.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

# coluna canônica -> tipo
COLUNAS = {
    "numeroControlePNCP": "texto",        # chave do evento (compra/contrato)
    "numeroControlePncpCompra": "texto",  # opcional, só é copiado para o histórico
    "descricao_normalizada": "texto",
    "unidadeMedida": "texto",
    "valorUnitarioHomologado": "numero",
    "quantidade": "numero",
    "valorTotalHomologado": "numero",
    "niFornecedor": "texto",
    "orgaoEntidade.cnpj": "cnpj",
    "dataPublicacaoPncp": "data",         # data do evento usada na ordem causal
    "valorGlobal": "numero",              # valor do evento (feature de contrato)
}
OPCIONAIS = {"numeroControlePncpCompra", "unidadeMedida", "valorTotalHomologado"}

# Mapeamento proposto para a nova base (nomes de campo do doc 10, seção 3).
# Itens marcados PENDENTE dependem de decisão; com valor None a carga para com
# erro explicando o que falta.
MAPA_NOVA_BASE = {
    "colunas": {
        # evento = compra, validada pelo numeroControlePNCPCompra do resultado
        "numeroControlePNCP": "numeroControlePNCPCompra",
        "numeroControlePncpCompra": "numeroControlePNCPCompra",
        # a normalização de descrição (modelo_salario / modelo_fraude3) roda antes
        "descricao_normalizada": "descricao_normalizada",
        "unidadeMedida": "unidadeMedida",
        "valorUnitarioHomologado": "valorUnitarioHomologado",
        # a base antiga só tinha a quantidade estimada do item; a nova traz a homologada
        "quantidade": "quantidadeHomologada",
        "valorTotalHomologado": "valorTotalHomologado",
        "niFornecedor": "niFornecedor",
        "orgaoEntidade.cnpj": "orgaoEntidade.cnpj",
        # PENDENTE: dataPublicacaoCompra (critério de inclusão do doc 10) ou dataResultado
        "dataPublicacaoPncp": "dataPublicacaoCompra",
        # PENDENTE: qual valor representa o evento na feature de contrato
        "valorGlobal": None,
    },
    "excluir_cancelados": True,  # resultados com dataCancelamento preenchida
}


def _texto(s: pd.Series, aparar: bool = True) -> pd.Series:
    s = s.astype("object")
    out = s.where(s.isna(), s.astype(str))
    if aparar:
        out = out.where(out.isna(), out.str.strip())
    return out.where(out.str.strip().ne(""), None)


def _cnpj(s: pd.Series) -> pd.Series:
    # read_excel lê o CNPJ como número e perde os zeros à esquerda.
    # Guardamos sempre 14 dígitos em texto.
    def um(v):
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return None
        if isinstance(v, (int, np.integer)) or (isinstance(v, float) and float(v).is_integer()):
            v = str(int(v))
        d = "".join(ch for ch in str(v) if ch.isdigit())
        return d.zfill(14) if d else None
    return s.map(um).astype("object")


def _data(s: pd.Series) -> pd.Series:
    d = pd.to_datetime(s, errors="coerce")
    if getattr(d.dt, "tz", None) is not None:
        d = d.dt.tz_convert("America/Sao_Paulo").dt.tz_localize(None)
    return d.astype("datetime64[ns]")


def padronizar(df: pd.DataFrame, aparar_texto: bool = True) -> tuple[pd.DataFrame, dict]:
    """Converte tipos, garante as colunas canônicas e devolve um relatório.

    aparar_texto=False mantém espaços nas pontas dos textos (necessário para
    reproduzir a base antiga: "APIXABANA" e "APIXABANA " eram grupos distintos)."""
    faltando = [c for c in COLUNAS if c not in df.columns and c not in OPCIONAIS]
    if faltando:
        raise ValueError(f"Colunas obrigatórias ausentes: {faltando}")

    out = pd.DataFrame(index=df.index)
    for col, tipo in COLUNAS.items():
        s = df[col] if col in df.columns else pd.Series(None, index=df.index, dtype="object")
        if tipo == "texto":
            out[col] = _texto(s, aparar_texto)
        elif tipo == "numero":
            out[col] = pd.to_numeric(s, errors="coerce").astype(float)
        elif tipo == "cnpj":
            out[col] = _cnpj(s)
        elif tipo == "data":
            out[col] = _data(s)

    relatorio = {
        "linhas_entrada": int(len(df)),
        "nulos": {c: int(out[c].isna().sum()) for c in out.columns},
        "duplicatas_exatas": int(out.duplicated().sum()),
        "descricoes_com_espaco_nas_pontas": int(
            out["descricao_normalizada"].dropna().pipe(lambda d: d.ne(d.str.strip())).sum()),
    }

    sem_data = out["dataPublicacaoPncp"].isna()
    sem_evento = out["numeroControlePNCP"].isna()
    out = out[~sem_data & ~sem_evento].reset_index(drop=True)
    relatorio["descartadas_sem_data"] = int(sem_data.sum())
    relatorio["descartadas_sem_evento"] = int((sem_evento & ~sem_data).sum())
    relatorio["linhas_saida"] = int(len(out))
    return out, relatorio


def _ler(caminho: Path) -> pd.DataFrame:
    suf = caminho.suffix.lower()
    if suf in (".xlsx", ".xls"):
        return pd.read_excel(caminho)
    if suf == ".parquet":
        return pd.read_parquet(caminho)
    if suf == ".csv":
        return pd.read_csv(caminho, dtype=str)
    raise ValueError(f"Formato não suportado: {caminho.suffix}")


def carregar_legado(caminho: str | Path) -> tuple[pd.DataFrame, dict]:
    """RESULTADOS05-02.xlsx: já tem os nomes canônicos (é a base do notebook).

    Aviso: nesse arquivo ~97% dos itens estão ligados ao contrato errado
    (doc 13 do planejamento). numeroControlePNCP, dataPublicacaoPncp e
    valorGlobal são do contrato e não do item. Serve para validar o pipeline,
    não para o modelo definitivo."""
    df = _ler(Path(caminho))
    out, rel = padronizar(df, aparar_texto=False)
    rel["origem"] = "legado_05-02"
    return out, rel


def carregar_nova_base(caminho: str | Path, mapa: dict | str | Path | None = None) -> tuple[pd.DataFrame, dict]:
    """Base nova (compra + item + resultado), uma linha por resultado."""
    if mapa is None:
        mapa = MAPA_NOVA_BASE
    elif not isinstance(mapa, dict):
        mapa = json.loads(Path(mapa).read_text(encoding="utf-8"))

    pendentes = [c for c, origem in mapa["colunas"].items() if origem is None and c not in OPCIONAIS]
    if pendentes:
        raise ValueError(
            "Mapeamento da nova base incompleto. Defina a coluna de origem de: "
            f"{pendentes} (veja MAPA_NOVA_BASE em treinamento/esquema.py)."
        )

    df = _ler(Path(caminho))
    rel_extra = {"origem": "nova_base", "mapa": mapa}

    if mapa.get("excluir_cancelados") and "dataCancelamento" in df.columns:
        cancelados = df["dataCancelamento"].notna() & df["dataCancelamento"].astype(str).str.strip().ne("")
        rel_extra["descartadas_canceladas"] = int(cancelados.sum())
        df = df[~cancelados]

    ausentes = [o for o in mapa["colunas"].values() if o and o not in df.columns]
    if ausentes:
        raise ValueError(f"Colunas de origem não encontradas na base: {ausentes}")
    if "descricao_normalizada" not in df.columns:
        raise ValueError(
            "A base precisa da coluna descricao_normalizada. A normalização de "
            "descrições roda antes deste pipeline."
        )

    renomeada = pd.DataFrame({dest: df[orig] for dest, orig in mapa["colunas"].items() if orig})
    out, rel = padronizar(renomeada)
    rel.update(rel_extra)
    return out, rel
