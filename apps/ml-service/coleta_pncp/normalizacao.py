"""Normalização da descrição do item: cópia fiel do modelo_fraude3.ipynb.

Cadeia: célula 6 (limpar_texto -> remover_unidades) e depois célula 8
(normalizar_descricao: maiúsculas, sem acento, sem número, sem palavras
proibidas e stopwords curtas, duas primeiras palavras).

Na base antiga (RESULTADOS05-02) essa cadeia reproduz ~73% das linhas da
coluna descricao_normalizada. O restante veio da etapa de similaridade por
embeddings do modelo_salario.ipynb (limiar 0,80), que não está aqui: rodar a
cadeia abaixo sozinha gera grupos mais fragmentados, mas determinísticos e
iguais na coleta e na API. Se a etapa de embeddings for reaproveitada, ela
precisa ser congelada (modelo + dicionário de chaves) e usada também na API.

A unidade de medida NÃO é apagada (o modelo_fraude3, célula 46, anulava a
unidade em vários casos, inclusive quando o preço era estável; por isso 80% da
base de treino ficou sem unidade). Aqui ela só é aparada e posta em maiúsculas.
"""

from __future__ import annotations

import re
import unicodedata

import pandas as pd

# --- célula 6 ---------------------------------------------------------------
PADRAO_UNIDADES = r'\b\d+(?:[\.,]\d+)?\s*[A-Z]{1,15}(?:/[A-Z]{1,15})?\b'


def limpar_texto(texto):
    if pd.isna(texto):
        return ""
    texto = str(texto).strip()  # original: texto.strip() quebrava com descrição numérica
    texto = re.sub(r'[\"\'\(\)]', '', texto)
    texto = re.sub(r'\s+', ' ', texto)
    return texto.upper()


def remover_unidades(texto):
    return re.sub(PADRAO_UNIDADES, '', texto).strip()


def extrair_unidades(texto):
    unidades = re.findall(PADRAO_UNIDADES, texto)
    return "; ".join(unidades) if unidades else ""


# --- célula 8 ---------------------------------------------------------------
STOPWORDS_CURTAS = {"DE", "DA", "DO", "DAS", "DOS", "COM", "PARA", "SEM", "POR", "E", "EM", "NO", "NA", "NOS", "NAS"}
PALAVRAS_REMOVER = {
    "PEROLA", "PRIMEIRA", "DEVE", "ESTAR", "PONTO", "FRUTA", "CARACTERISTICAS", "CARACTERISTICA", "FIRME",
    "DESCASCADA", "BARRA", "TIPO", "LIMPA", "VERDE", "SECA", "BRASILEIRA", "EXTRA", "CERTIFICADO", "CONVENCIONAL",
    "MENINA", "ORGANICO", "CASCA", "PRODUTOS", "PADRAO", "APRESENTACAO", "INGREDIENTE", "PRONTO", "OBTIDO", "LIQUIDO",
}


def remover_acentos(texto):
    return ''.join(c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn")


def normalizar_descricao(texto):
    if pd.isna(texto):
        return ""
    texto = remover_acentos(str(texto).upper())
    texto = re.sub(r'\d+', ' ', texto)
    texto = re.sub(r'[.\-_:]', ' ', texto)
    texto = re.sub(r'[^A-Z\s]', ' ', texto)
    texto = re.sub(r'\s+', ' ', texto).strip()
    palavras = [p for p in texto.split() if p not in PALAVRAS_REMOVER and not (len(p) <= 4 and p in STOPWORDS_CURTAS)]
    return " ".join(palavras[:2])


# --- aplicação --------------------------------------------------------------
def descricao_normalizada(descricao) -> str:
    return normalizar_descricao(remover_unidades(limpar_texto(descricao)))


def aplicar(base: pd.DataFrame, coluna: str = "descricao") -> pd.DataFrame:
    out = base.copy()
    limpa = out[coluna].map(limpar_texto)
    out["unidades_encontradas"] = limpa.map(extrair_unidades)
    out["descricao_normalizada"] = limpa.map(remover_unidades).map(normalizar_descricao).replace("", None)
    out["unidadeMedida"] = out["unidadeMedida"].map(
        lambda u: None if u is None or pd.isna(u) or not str(u).strip() else str(u).strip().upper())
    return out
