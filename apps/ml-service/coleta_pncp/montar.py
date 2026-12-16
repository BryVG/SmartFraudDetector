"""Montagem da base a partir do bruto: uma linha por resultado de item.

Validações (doc 07, V3, e doc 10):
- o numeroControlePNCPCompra que vem DENTRO do resultado precisa ser igual
  ao da compra consultada; o numeroItem do resultado, igual ao do item.
  Linhas que falham são separadas em `rejeitadas` com o motivo;
- todas as chaves ficam como texto (CNPJ, CPF, números de controle);
- dataResultado fora de [2000-01-01, hoje + 1 dia] vira nula com flag
  (a base antiga tinha 184 linhas com ano 1858);
- duplicatas pela chave (compra, item, sequencialResultado) ficam com a
  maior dataAtualizacao.

Correções em relação ao modelo_fraude3.ipynb:
- valorUnitarioHomologado = 0 NÃO é trocado pelo valor estimado (células 11
  e 16 faziam isso, misturando preço estimado com preço homologado);
- numeroControlePNCP e niFornecedor NÃO viram número (célula 38 convertia
  para float: um número de 25 dígitos perde precisão e IDs diferentes se
  fundem; CPFs/CNPJs perdem zeros à esquerda);
- não há junção item x contrato por (cnpj, sequencial, ano) de numerações
  diferentes (células 21-23).
"""

from __future__ import annotations

import pandas as pd

from .armazenamento import Armazem

CAMPOS_COMPRA = {
    "numeroControlePNCP": "numeroControlePNCPCompraConsultada",
    "anoCompra": "anoCompra", "sequencialCompra": "sequencialCompra",
    "modalidadeId": "modalidadeId", "modalidadeNome": "modalidadeNome",
    "dataPublicacaoPncp": "dataPublicacaoCompra",
    "valorTotalEstimado": "valorTotalEstimadoCompra", "valorTotalHomologado": "valorTotalHomologadoCompra",
    "srp": "srp", "situacaoCompraNome": "situacaoCompraNome", "objetoCompra": "objetoCompra",
    "dataAtualizacao": "dataAtualizacaoCompra",
}
CAMPOS_ITEM = {
    "numeroItem": "numeroItem", "descricao": "descricao", "materialOuServico": "materialOuServico",
    "unidadeMedida": "unidadeMedida", "quantidade": "quantidadeItem",
    "valorUnitarioEstimado": "valorUnitarioEstimado", "valorTotal": "valorTotalEstimadoItem",
    "criterioJulgamentoNome": "criterioJulgamentoNome", "situacaoCompraItemNome": "situacaoCompraItemNome",
    "temResultado": "temResultado", "ncmNbsCodigo": "ncmNbsCodigo", "catalogoCodigoItem": "catalogoCodigoItem",
}
CAMPOS_RESULTADO = [
    "numeroItem", "sequencialResultado", "niFornecedor", "tipoPessoa", "nomeRazaoSocialFornecedor",
    "quantidadeHomologada", "valorUnitarioHomologado", "valorTotalHomologado", "percentualDesconto",
    "dataResultado", "situacaoCompraItemResultadoNome", "dataCancelamento", "motivoCancelamento",
    "numeroControlePNCPCompra", "ordemClassificacaoSrp", "porteFornecedorNome", "naturezaJuridicaNome",
    "dataAtualizacao",
]
TEXTO = ["numeroControlePNCPCompra", "numeroControlePNCPCompraConsultada", "orgaoEntidade.cnpj", "niFornecedor",
         "ncmNbsCodigo", "catalogoCodigoItem"]


def _recentes(df: pd.DataFrame, chave: list[str], ordem: list[str]) -> pd.DataFrame:
    return df.sort_values(ordem, na_position="first").drop_duplicates(chave, keep="last")


def tabela_compras(arm: Armazem) -> pd.DataFrame:
    linhas = []
    for env in arm.ler_bruto("compras"):
        for c in (env["payload"] or {}).get("data") or []:
            org, uni = c.get("orgaoEntidade") or {}, c.get("unidadeOrgao") or {}
            linha = {novo: c.get(antigo) for antigo, novo in CAMPOS_COMPRA.items()}
            linha.update({"orgaoEntidade.cnpj": org.get("cnpj"), "orgaoRazaoSocial": org.get("razaoSocial"),
                          "esferaId": org.get("esferaId"), "poderId": org.get("poderId"),
                          "ufSigla": uni.get("ufSigla"), "municipioNome": uni.get("municipioNome"),
                          "codigoIbge": uni.get("codigoIbge"), "_coletado_em": env["coletado_em"]})
            linhas.append(linha)
    df = pd.DataFrame(linhas)
    if df.empty:
        return df
    return _recentes(df, ["numeroControlePNCPCompraConsultada"], ["dataAtualizacaoCompra", "_coletado_em"])


def tabela_itens(arm: Armazem) -> pd.DataFrame:
    linhas = []
    for env in arm.ler_bruto("itens"):
        ctx = env.get("contexto") or {}
        for it in env["payload"] or []:
            linha = {novo: it.get(antigo) for antigo, novo in CAMPOS_ITEM.items()}
            linha.update({"numeroControlePNCPCompraConsultada": ctx.get("numeroControlePNCPCompra"),
                          "dataAtualizacaoItem": it.get("dataAtualizacao"), "_coletado_em": env["coletado_em"]})
            linhas.append(linha)
    df = pd.DataFrame(linhas)
    if df.empty:
        return df
    return _recentes(df, ["numeroControlePNCPCompraConsultada", "numeroItem"], ["dataAtualizacaoItem", "_coletado_em"])


def tabela_resultados(arm: Armazem) -> pd.DataFrame:
    linhas = []
    for env in arm.ler_bruto("resultados"):
        ctx = env.get("contexto") or {}
        for r in env["payload"] or []:
            linha = {c: r.get(c) for c in CAMPOS_RESULTADO}
            linha.update({"numeroControlePNCPCompraConsultada": ctx.get("numeroControlePNCPCompra"),
                          "numeroItemConsultado": ctx.get("numeroItem"), "_coletado_em": env["coletado_em"]})
            linhas.append(linha)
    return pd.DataFrame(linhas)


def montar_base(arm: Armazem, hoje: pd.Timestamp | None = None) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Devolve (base, rejeitadas, relatorio). base = uma linha por resultado válido."""
    hoje = hoje or pd.Timestamp.now().normalize()
    compras, itens, res = tabela_compras(arm), tabela_itens(arm), tabela_resultados(arm)
    rel = {"compras": len(compras), "itens": len(itens), "resultados_brutos": len(res)}
    if res.empty:
        return res, res, rel

    res = _recentes(res, ["numeroControlePNCPCompraConsultada", "numeroItemConsultado", "sequencialResultado"],
                    ["dataAtualizacao", "_coletado_em"])
    rel["resultados_sem_duplicata"] = len(res)

    motivo = pd.Series("", index=res.index)
    motivo[res["numeroControlePNCPCompra"].astype(str) != res["numeroControlePNCPCompraConsultada"].astype(str)] += \
        "compra_do_resultado_difere;"
    motivo[pd.to_numeric(res["numeroItem"], errors="coerce") != pd.to_numeric(res["numeroItemConsultado"],
                                                                              errors="coerce")] += "item_difere;"
    rejeitadas = res[motivo != ""].assign(motivo_rejeicao=motivo[motivo != ""])
    res = res[motivo == ""]
    rel["rejeitadas_validacao_V3"] = len(rejeitadas)

    base = (res.drop(columns=["numeroItem"]).rename(columns={"numeroItemConsultado": "numeroItem"})
              .merge(itens.drop(columns=["_coletado_em"]), on=["numeroControlePNCPCompraConsultada", "numeroItem"],
                     how="left", validate="many_to_one")
              .merge(compras.drop(columns=["_coletado_em"]), on="numeroControlePNCPCompraConsultada",
                     how="left", validate="many_to_one"))
    rel["resultados_sem_item"] = int(base["descricao"].isna().sum())
    rel["resultados_sem_compra"] = int(base["dataPublicacaoCompra"].isna().sum())

    for c in TEXTO:
        if c in base:
            base[c] = base[c].map(lambda v: None if v is None or pd.isna(v) else str(v).strip())
    base["orgaoEntidade.cnpj"] = base["orgaoEntidade.cnpj"].map(lambda v: v.zfill(14) if v else v)

    for c in ("dataPublicacaoCompra", "dataResultado", "dataCancelamento", "dataAtualizacao"):
        base[c] = pd.to_datetime(base[c], errors="coerce")
    invalida = base["dataResultado"].notna() & ((base["dataResultado"] < "2000-01-01")
                                                | (base["dataResultado"] > hoje + pd.Timedelta(days=1)))
    base["dataResultado_invalida"] = invalida.astype(int)
    base.loc[invalida, "dataResultado"] = pd.NaT
    rel["dataResultado_invalidas"] = int(invalida.sum())
    rel["cancelados"] = int(base["dataCancelamento"].notna().sum())
    rel["valor_unitario_homologado_zero_ou_nulo"] = int(
        (pd.to_numeric(base["valorUnitarioHomologado"], errors="coerce").fillna(0) <= 0).sum())

    base = base.drop(columns=["_coletado_em"], errors="ignore").reset_index(drop=True)
    rel["linhas_base"] = len(base)
    return base, rejeitadas.reset_index(drop=True), rel


# ---------------------------------------------------------------------------
# Ponte para o pipeline de treino (treinamento/esquema.py)
# ---------------------------------------------------------------------------

DATAS_EVENTO = ("dataPublicacaoCompra", "dataResultado")
VALORES_EVENTO = ("valorTotalHomologadoCompra", "valorTotalEstimadoCompra")


def mapa_treino(data_evento: str, valor_evento: str, excluir_cancelados: bool = True) -> dict:
    """Mapeamento base montada -> formato canônico do treino.

    data_evento e valor_evento são as duas decisões pendentes do README do
    treinamento. Não há valor padrão de propósito: quem chama escolhe."""
    if data_evento not in DATAS_EVENTO:
        raise ValueError(f"data_evento deve ser um de {DATAS_EVENTO}")
    if valor_evento not in VALORES_EVENTO:
        raise ValueError(f"valor_evento deve ser um de {VALORES_EVENTO}")
    return {
        "colunas": {
            "numeroControlePNCP": "numeroControlePNCPCompra",
            "numeroControlePncpCompra": "numeroControlePNCPCompra",
            "descricao_normalizada": "descricao_normalizada",
            "unidadeMedida": "unidadeMedida",
            "valorUnitarioHomologado": "valorUnitarioHomologado",
            "quantidade": "quantidadeHomologada",
            "valorTotalHomologado": "valorTotalHomologado",
            "niFornecedor": "niFornecedor",
            "orgaoEntidade.cnpj": "orgaoEntidade.cnpj",
            "dataPublicacaoPncp": data_evento,
            "valorGlobal": valor_evento,
        },
        "excluir_cancelados": excluir_cancelados,
    }
