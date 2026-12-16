"""Cliente HTTP da API do PNCP, com as regras do doc 10 (seção 6).

- até 5 tentativas, esperando 2, 4, 8, 16, 32 s em 429, 5xx e erro de rede;
- respeita o cabeçalho Retry-After;
- 400 e 404 não são repetidos;
- intervalo mínimo entre chamadas (padrão 0,5 s);
- 204 vira lista vazia.

Correção em relação ao modelo_fraude3.ipynb: lá, exceções eram engolidas e o
laço seguia para o próximo item, gravando bases incompletas sem registro.
Aqui cada chamada devolve status e tentativas, e o coletor registra tudo.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

URL_BASE = "https://pncp.gov.br"
REPETIR = {429, 500, 502, 503, 504}
ESPERAS = (2, 4, 8, 16, 32)


@dataclass
class Resposta:
    url: str
    parametros: dict
    status: int | None
    payload: Any
    tentativas: int
    erro: str | None = None

    @property
    def ok(self) -> bool:
        return self.status in (200, 204) and self.erro is None


@dataclass
class ClientePNCP:
    intervalo_minimo: float = 0.5
    timeout: float = 60.0
    esperas: tuple = ESPERAS
    sessao: Any = None  # requests.Session; criada sob demanda (o pacote requests só é exigido na coleta real)
    dormir: Any = time.sleep  # trocado nos testes
    _ultima: float = 0.0

    def __post_init__(self):
        if self.sessao is None:
            import requests
            self.sessao = requests.Session()
        self.sessao.headers.update({"Accept": "application/json", "User-Agent": "coleta-pncp-pesquisa/1.0"})

    def _respeitar_intervalo(self):
        falta = self.intervalo_minimo - (time.monotonic() - self._ultima)
        if falta > 0:
            self.dormir(falta)
        self._ultima = time.monotonic()

    def get(self, caminho: str, parametros: dict | None = None) -> Resposta:
        url = caminho if caminho.startswith("http") else URL_BASE + caminho
        parametros = dict(parametros or {})
        ultimo_erro, status = None, None
        for tentativa in range(1, len(self.esperas) + 2):
            self._respeitar_intervalo()
            try:
                r = self.sessao.get(url, params=parametros, timeout=self.timeout)
                status = r.status_code
            except OSError as e:  # requests.RequestException herda de OSError
                ultimo_erro, status = f"{type(e).__name__}: {e}", None
            else:
                if status == 204:
                    return Resposta(url, parametros, status, [], tentativa)
                if status == 200:
                    try:
                        return Resposta(url, parametros, status, r.json(), tentativa)
                    except ValueError as e:
                        return Resposta(url, parametros, status, None, tentativa, f"erro_parse: {e}")
                if status not in REPETIR:
                    return Resposta(url, parametros, status, None, tentativa, f"http_{status}")
                ultimo_erro = f"http_{status}"
                espera_servidor = r.headers.get("Retry-After")
                if espera_servidor and espera_servidor.isdigit() and tentativa <= len(self.esperas):
                    self.dormir(max(int(espera_servidor), self.esperas[tentativa - 1]))
                    continue
            if tentativa <= len(self.esperas):
                self.dormir(self.esperas[tentativa - 1])
        return Resposta(url, parametros, status, None, len(self.esperas) + 1, ultimo_erro)
