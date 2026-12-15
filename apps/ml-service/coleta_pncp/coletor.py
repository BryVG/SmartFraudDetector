"""Etapas da coleta (doc 10): A compras -> C itens -> D resultados; B contratos (opcional).

Correção principal em relação ao modelo_fraude3.ipynb (célula 2):
  lá, os itens eram buscados com o ano e o sequencial DO CONTRATO
  (anoContrato/sequencialContrato) na URL de compras. Esses números não são os
  da compra, e ~97% dos itens acabaram ligados à compra errada (doc 13).
  Aqui o ponto de partida são as próprias compras (etapa A), e a URL dos
  itens usa orgaoEntidade.cnpj, anoCompra e sequencialCompra DA COMPRA.

Outras correções:
- itens vêm da listagem paginada da compra (o notebook adivinhava numeroItem
  começando em 0 e parava após 5 erros seguidos, perdendo itens);
- resultados só são pedidos para itens com temResultado = true;
- nenhum resultado é descartado na coleta (o notebook descartava os de valor
  zero); filtros ficam para a montagem, documentados;
- o JSON é guardado como veio, e a retomada refaz só o que faltou.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Iterable

import pandas as pd

from .armazenamento import Armazem, agora
from .cliente import ClientePNCP

# Ordem da fila do doc 10, seção 4.1 (competitivas primeiro)
PRIORIDADE_MODALIDADES = [6, 4, 5, 7, 12, 1, 13, 3, 2, 10, 11, 9, 8]
TODAS_MODALIDADES = list(range(1, 14))


def janelas_mensais(inicio: date, fim: date) -> list[tuple[date, date]]:
    janelas, atual = [], inicio
    while atual <= fim:
        prox = (atual.replace(day=1) + timedelta(days=32)).replace(day=1)
        janelas.append((atual, min(prox - timedelta(days=1), fim)))
        atual = prox
    return janelas


def _fim_envelope(payload: dict, pagina: int) -> bool:
    """Regra de parada dos endpoints /api/consulta (doc 10, seção 3)."""
    if not payload or not payload.get("data") or payload.get("empty") is True:
        return True
    restantes = payload.get("paginasRestantes")
    if restantes is not None and restantes <= 0:
        return True
    total = payload.get("totalPaginas")
    return total is not None and pagina >= total


def _paginar_consulta(arm: Armazem, cli: ClientePNCP, etapa: str, caminho: str, params: dict,
                      prefixo_id: str, tamanho: int, contexto: dict, max_paginas: int | None = None) -> int:
    pagina, registros = 1, 0
    while True:
        uid = f"{prefixo_id}|pag={pagina}"
        if arm.concluida(uid):
            linha = arm.db.execute("SELECT paginas_restantes, total_paginas, status FROM unidades_trabalho "
                                   "WHERE unidade_id = ?", (uid,)).fetchone()
            restantes, total, status = linha
            if status == "vazio" or (restantes is not None and restantes <= 0) or (total is not None and pagina >= total):
                return registros
            pagina += 1
            continue
        inicio = agora()
        r = cli.get(caminho, {**params, "pagina": pagina, "tamanhoPagina": tamanho})
        if not r.ok:
            arm.registrar(uid, etapa, prefixo_id, pagina,
                          "nao_encontrado" if r.status == 404 else ("erro_http" if r.status else "erro_rede"),
                          r, inicio=inicio)
            return registros  # a página fica pendente e a próxima execução retoma daqui
        payload = r.payload or {}
        dados = (payload.get("data") or []) if isinstance(payload, dict) else []
        arquivo, linha = arm.gravar_bruto(etapa, r, {**contexto, "pagina": pagina})
        arm.registrar(uid, etapa, prefixo_id, pagina, "ok" if dados else "vazio", r, len(dados),
                      payload if isinstance(payload, dict) else None, arquivo, linha, inicio)
        registros += len(dados)
        if _fim_envelope(payload, pagina) or (max_paginas and pagina >= max_paginas):
            return registros
        pagina += 1


# ---------------------------------------------------------------------------
# A. Compras
# ---------------------------------------------------------------------------

def etapa_a_compras(arm: Armazem, cli: ClientePNCP, inicio: date, fim: date,
                    modalidades: Iterable[int] = TODAS_MODALIDADES, tamanho: int = 500,
                    max_paginas: int | None = None) -> int:
    total = 0
    for mod in modalidades:
        for ini, fi in janelas_mensais(inicio, fim):
            params = {"dataInicial": ini.strftime("%Y%m%d"), "dataFinal": fi.strftime("%Y%m%d"),
                      "codigoModalidadeContratacao": mod}
            prefixo = f"A|{ini:%Y-%m-%d}_{fi:%Y-%m-%d}|{mod:02d}"
            total += _paginar_consulta(arm, cli, "compras", "/api/consulta/v1/contratacoes/publicacao", params,
                                       prefixo, tamanho, {"modalidade": mod}, max_paginas)
    return total


def compras_coletadas(arm: Armazem) -> pd.DataFrame:
    """Uma linha por compra (numeroControlePNCP), versão mais recente."""
    linhas = []
    for env in arm.ler_bruto("compras"):
        for c in (env["payload"] or {}).get("data") or []:
            org = c.get("orgaoEntidade") or {}
            linhas.append({
                "numeroControlePNCP": c.get("numeroControlePNCP"),
                "cnpj": str(org.get("cnpj") or ""), "anoCompra": c.get("anoCompra"),
                "sequencialCompra": c.get("sequencialCompra"), "modalidadeId": c.get("modalidadeId"),
                "dataAtualizacao": c.get("dataAtualizacao"), "coletado_em": env["coletado_em"],
            })
    df = pd.DataFrame(linhas)
    if df.empty:
        return df
    return (df.sort_values(["dataAtualizacao", "coletado_em"])
              .drop_duplicates("numeroControlePNCP", keep="last").reset_index(drop=True))


# ---------------------------------------------------------------------------
# C. Itens
# ---------------------------------------------------------------------------

def _ordenar_fila(compras: pd.DataFrame) -> pd.DataFrame:
    ordem = {m: i for i, m in enumerate(PRIORIDADE_MODALIDADES)}
    return compras.assign(_o=compras["modalidadeId"].map(ordem).fillna(99)).sort_values(
        ["_o", "numeroControlePNCP"], kind="mergesort").drop(columns="_o")


def etapa_c_itens(arm: Armazem, cli: ClientePNCP, limite_compras: int | None = None, tamanho: int = 500) -> int:
    compras = _ordenar_fila(compras_coletadas(arm))
    if limite_compras:
        compras = compras.head(limite_compras)
    n = 0
    for c in compras.itertuples(index=False):
        caminho = f"/api/pncp/v1/orgaos/{c.cnpj}/compras/{int(c.anoCompra)}/{int(c.sequencialCompra)}/itens"
        ctx = {"numeroControlePNCPCompra": c.numeroControlePNCP, "cnpj": c.cnpj,
               "anoCompra": int(c.anoCompra), "sequencialCompra": int(c.sequencialCompra)}
        pagina = 1
        while True:
            uid = f"C|{c.numeroControlePNCP}|pag={pagina}"
            if arm.concluida(uid):
                qtd = arm.db.execute("SELECT n_registros FROM unidades_trabalho WHERE unidade_id = ?", (uid,)).fetchone()[0]
                if not qtd or qtd < tamanho:
                    break
                pagina += 1
                continue
            inicio = agora()
            r = cli.get(caminho, {"pagina": pagina, "tamanhoPagina": tamanho})
            if not r.ok:
                arm.registrar(uid, "C", c.numeroControlePNCP, pagina,
                              "nao_encontrado" if r.status == 404 else ("erro_http" if r.status else "erro_rede"),
                              r, inicio=inicio)
                break
            itens = r.payload if isinstance(r.payload, list) else []
            arquivo, linha = arm.gravar_bruto("itens", r, {**ctx, "pagina": pagina})
            arm.registrar(uid, "C", c.numeroControlePNCP, pagina, "ok" if itens else "vazio", r, len(itens),
                          arquivo=arquivo, linha=linha, inicio=inicio)
            n += len(itens)
            if len(itens) < tamanho:  # lista simples: parar quando vier menos que o tamanho pedido
                break
            pagina += 1
    return n


def itens_coletados(arm: Armazem) -> pd.DataFrame:
    linhas = []
    for env in arm.ler_bruto("itens"):
        ctx = env.get("contexto") or {}
        for it in env["payload"] or []:
            linhas.append({**ctx, "numeroItem": it.get("numeroItem"), "temResultado": it.get("temResultado"),
                           "dataAtualizacao": it.get("dataAtualizacao"), "coletado_em": env["coletado_em"]})
    df = pd.DataFrame(linhas)
    if df.empty:
        return df
    return (df.sort_values(["dataAtualizacao", "coletado_em"])
              .drop_duplicates(["numeroControlePNCPCompra", "numeroItem"], keep="last").reset_index(drop=True))


# ---------------------------------------------------------------------------
# D. Resultados
# ---------------------------------------------------------------------------

def etapa_d_resultados(arm: Armazem, cli: ClientePNCP, limite_itens: int | None = None) -> int:
    itens = itens_coletados(arm)
    if itens.empty:
        return 0
    itens = itens[itens["temResultado"] == True]  # noqa: E712 - campo pode vir None
    if limite_itens:
        itens = itens.head(limite_itens)
    n = 0
    for it in itens.itertuples(index=False):
        uid = f"D|{it.numeroControlePNCPCompra}|item={int(it.numeroItem)}"
        if arm.concluida(uid):
            continue
        caminho = (f"/api/pncp/v1/orgaos/{it.cnpj}/compras/{int(it.anoCompra)}/{int(it.sequencialCompra)}"
                   f"/itens/{int(it.numeroItem)}/resultados")
        inicio = agora()
        r = cli.get(caminho)
        if not r.ok:
            arm.registrar(uid, "D", it.numeroControlePNCPCompra, None,
                          "nao_encontrado" if r.status == 404 else ("erro_http" if r.status else "erro_rede"),
                          r, inicio=inicio)
            continue
        res = r.payload if isinstance(r.payload, list) else []
        ctx = {"numeroControlePNCPCompra": it.numeroControlePNCPCompra, "numeroItem": int(it.numeroItem)}
        arquivo, linha = arm.gravar_bruto("resultados", r, ctx)
        arm.registrar(uid, "D", it.numeroControlePNCPCompra, None, "ok" if res else "vazio", r, len(res),
                      arquivo=arquivo, linha=linha, inicio=inicio)
        n += len(res)
    return n


# ---------------------------------------------------------------------------
# B. Contratos (opcional: o modelo não precisa deles; o dashboard sim)
# ---------------------------------------------------------------------------

def etapa_b_contratos(arm: Armazem, cli: ClientePNCP, inicio: date, fim: date, tamanho: int = 500,
                      max_paginas: int | None = None) -> int:
    """Contratos publicados na janela. A ligação com a compra é feita na montagem
    por numeroControlePncpCompra (nunca por ano/sequencial do contrato)."""
    total = 0
    for ini, fi in janelas_mensais(inicio, fim):
        params = {"dataInicial": ini.strftime("%Y%m%d"), "dataFinal": fi.strftime("%Y%m%d")}
        total += _paginar_consulta(arm, cli, "contratos", "/api/consulta/v1/contratos", params,
                                   f"B|{ini:%Y-%m-%d}_{fi:%Y-%m-%d}", tamanho, {}, max_paginas)
    return total
