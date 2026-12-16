"""Treino completo: carga -> limpeza -> features -> modelo -> score -> artefatos.

Uso (a partir de apps/ml-service):
    python -m treinamento.treinar --entrada RESULTADOS05-02.xlsx --formato legado --saida C:/caminho/saida
    python -m treinamento.treinar --entrada base_nova.parquet --formato nova --mapa mapa.json --saida ...

A saída fica em <saida>/artifacts (mesmos nomes de produção), <saida>/relatorios
e <saida>/manifesto.json. Nunca grava em apps/ml-service/artifacts.
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import numpy as np
import pandas as pd

from . import artefatos, esquema, features, limpeza, modelo
from .config import FEATURES


def executar(entrada: str | Path, formato: str, saida: str | Path, *, mapa=None,
             modo_referencia: str = "completa", versao: str = "isolation-forest-causal-final") -> dict:
    entrada = Path(entrada)
    if formato == "legado":
        base, rel_carga = esquema.carregar_legado(entrada)
    elif formato == "nova":
        base, rel_carga = esquema.carregar_nova_base(entrada, mapa)
    else:
        raise ValueError("formato deve ser 'legado' ou 'nova'")

    limpa, rel_limpeza = limpeza.limpar_precos(base)
    feats, extras = features.calcular_features(limpa, modo_referencia)

    neutros = modelo.calcular_neutros(feats)
    X = modelo.montar_matriz(feats, neutros)
    m = modelo.treinar(X)
    score_if = -m.decision_function(X)
    ordenados = np.sort(score_if)

    resultado = modelo.score_investigacao(X, score_if, ordenados, modelo.unidade_presente(limpa))
    lim = modelo.limiares(resultado["score_investigacao"])
    resultado["prioridade_investigacao"] = modelo.classificar(resultado["score_investigacao"], lim)
    ids = limpa[["numeroControlePNCP", "numeroControlePncpCompra", "orgaoEntidade.cnpj", "niFornecedor",
                 "dataPublicacaoPncp", "descricao_normalizada", "unidadeMedida", "valorUnitarioHomologado",
                 "quantidade", "valorTotalHomologado"]]
    resultado = pd.concat([ids, X, resultado], axis=1)

    sha = hashlib.sha256(entrada.read_bytes()).hexdigest()
    manifesto = {
        "entrada": {"arquivo": entrada.name, "sha256": sha, "formato": formato},
        "carga": rel_carga,
        "limpeza": rel_limpeza,
        "modo_referencia_preco": modo_referencia,
        "paridade_servico": modelo.PARIDADE,
        "cobertura_features": {f: float(feats[f].notna().mean()) for f in FEATURES},
    }
    tabelas = artefatos.tabelas_historico(limpa, extras)
    pasta = artefatos.gravar(saida, modelo=m, neutros=neutros, scores_iforest=score_if, resultado=resultado,
                             lim=lim, tabelas=tabelas, manifesto=manifesto, versao=versao)
    return {"saida": str(pasta), "base": limpa, "features": feats, "X": X, "modelo": m,
            "resultado": resultado, "limiares": lim, "neutros": neutros, "tabelas": tabelas,
            "relatorio_carga": rel_carga, "relatorio_limpeza": rel_limpeza}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--entrada", required=True)
    ap.add_argument("--formato", choices=["legado", "nova"], required=True)
    ap.add_argument("--saida", required=True)
    ap.add_argument("--mapa", help="JSON com o mapeamento de colunas da nova base")
    ap.add_argument("--referencia", choices=["completa", "causal"], default="completa",
                    help="completa = igual ao serviço atual; causal = só histórico anterior")
    ap.add_argument("--versao", default="isolation-forest-causal-final")
    a = ap.parse_args()
    r = executar(a.entrada, a.formato, a.saida, mapa=a.mapa, modo_referencia=a.referencia, versao=a.versao)
    print(f"Linhas de treino: {len(r['X']):,}")
    print(f"Limiares: {r['limiares']}")
    print(r["resultado"]["prioridade_investigacao"].value_counts().to_string())
    print(f"Artefatos em: {r['saida']}")


if __name__ == "__main__":
    main()
