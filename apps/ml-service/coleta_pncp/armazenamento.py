"""Armazenamento bruto e controle de trabalho (doc 10, seções 5 e 6).

- bruto/: envelopes {url, parametros, http_status, coletado_em, tentativa,
  sha256_payload, payload} em arquivos .jsonl.gz. Cada execução escreve
  arquivos novos; nada é reescrito.
- controle.sqlite: tabela unidades_trabalho (uma linha por página, compra ou
  item). A unidade só é marcada "ok" depois que o payload foi gravado.
  (O doc 10 cita parquet para o controle; SQLite permite atualizar uma linha
  por vez sem regravar o arquivo. exportar_controle() gera o parquet.)
"""

from __future__ import annotations

import gzip
import hashlib
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

FINAIS = ("ok", "vazio", "nao_encontrado")


def agora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Armazem:
    def __init__(self, pasta: str | Path, execucao_id: str | None = None):
        self.pasta = Path(pasta)
        (self.pasta / "bruto").mkdir(parents=True, exist_ok=True)
        (self.pasta / "controle").mkdir(parents=True, exist_ok=True)
        self.execucao_id = execucao_id or datetime.now().strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6]
        self.db = sqlite3.connect(self.pasta / "controle" / "controle.sqlite")
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS unidades_trabalho (
                unidade_id TEXT PRIMARY KEY, etapa TEXT, chave TEXT, pagina INTEGER,
                status TEXT, tentativas INTEGER, http_status_ultimo INTEGER, n_registros INTEGER,
                total_registros INTEGER, total_paginas INTEGER, paginas_restantes INTEGER,
                arquivo_bruto TEXT, linha INTEGER, inicio TEXT, fim TEXT, execucao_id TEXT, erro TEXT)""")
        self.db.commit()
        self._arquivos: dict[str, tuple[Path, int]] = {}

    # -- bruto ---------------------------------------------------------------
    def gravar_bruto(self, etapa: str, resposta, contexto: dict | None = None) -> tuple[str, int]:
        corpo = json.dumps(resposta.payload, ensure_ascii=False, sort_keys=True)
        envelope = {
            "url": resposta.url, "parametros": resposta.parametros, "http_status": resposta.status,
            "coletado_em": agora(), "tentativa": resposta.tentativas,
            "sha256_payload": hashlib.sha256(corpo.encode("utf-8")).hexdigest(), "contexto": contexto or {},
            "execucao_id": self.execucao_id, "payload": resposta.payload,
        }
        caminho, linha = self._arquivos.get(etapa, (self.pasta / "bruto" / etapa / f"{self.execucao_id}.jsonl.gz", 0))
        caminho.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(caminho, "at", encoding="utf-8") as f:
            f.write(json.dumps(envelope, ensure_ascii=False) + "\n")
        self._arquivos[etapa] = (caminho, linha + 1)
        return str(caminho.relative_to(self.pasta)), linha

    def ler_bruto(self, etapa: str):
        """Itera os envelopes de uma etapa, de todas as execuções, na ordem de gravação."""
        for arq in sorted((self.pasta / "bruto" / etapa).glob("*.jsonl.gz")):
            with gzip.open(arq, "rt", encoding="utf-8") as f:
                for linha in f:
                    yield json.loads(linha)

    # -- controle ------------------------------------------------------------
    def status(self, unidade_id: str) -> str | None:
        r = self.db.execute("SELECT status FROM unidades_trabalho WHERE unidade_id = ?", (unidade_id,)).fetchone()
        return r[0] if r else None

    def concluida(self, unidade_id: str) -> bool:
        return self.status(unidade_id) in FINAIS

    def registrar(self, unidade_id: str, etapa: str, chave: str, pagina: int | None, status: str, resposta=None,
                  n_registros: int | None = None, envelope: dict | None = None, arquivo=None, linha=None,
                  inicio: str | None = None):
        anteriores = self.db.execute("SELECT tentativas FROM unidades_trabalho WHERE unidade_id = ?",
                                     (unidade_id,)).fetchone()
        tentativas = (anteriores[0] if anteriores else 0) + (resposta.tentativas if resposta else 0)
        env = envelope or {}
        self.db.execute("""INSERT OR REPLACE INTO unidades_trabalho VALUES
            (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
            unidade_id, etapa, chave, pagina, status, tentativas,
            resposta.status if resposta else None, n_registros,
            env.get("totalRegistros"), env.get("totalPaginas"), env.get("paginasRestantes"),
            arquivo, linha, inicio, agora(), self.execucao_id, resposta.erro if resposta else None))
        self.db.commit()

    def controle(self) -> pd.DataFrame:
        return pd.read_sql("SELECT * FROM unidades_trabalho", self.db)

    def exportar_controle(self) -> Path:
        destino = self.pasta / "controle" / "unidades_trabalho.parquet"
        self.controle().to_parquet(destino, index=False)
        return destino
