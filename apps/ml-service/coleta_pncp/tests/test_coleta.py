"""Testes offline do coletor, com respostas reais da API guardadas na
validação do doc 13 (pasta fixtures/). Nenhuma chamada sai para a internet.

Rodar a partir de apps/ml-service:
    python -m unittest discover -s coleta_pncp/tests -t .
"""

import json
import re
import tempfile
import unittest
from datetime import date
from pathlib import Path

from coleta_pncp import coletor, montar, normalizacao
from coleta_pncp.armazenamento import Armazem
from coleta_pncp.cliente import ClientePNCP

FIX = Path(__file__).parent / "fixtures"
COMPRAS = ["44616474000138_2025_000012", "76235761000194_2025_000003"]


class _Resp:
    def __init__(self, status, corpo=None, headers=None):
        self.status_code, self._corpo, self.headers = status, corpo, headers or {}

    def json(self):
        return self._corpo


class SessaoFalsa:
    """Responde como a API, a partir dos arquivos de fixture."""

    def __init__(self, roteiro=None):
        self.headers = {}
        self.chamadas = []
        self.roteiro = list(roteiro or [])
        compras = [json.loads((FIX / f"compra_{c}__cabecalho_consulta.json").read_text(encoding="utf-8")) for c in COMPRAS]
        self.envelope_compras = {"data": compras, "totalRegistros": 2, "totalPaginas": 1, "numeroPagina": 1,
                                 "paginasRestantes": 0, "empty": False}

    def get(self, url, params=None, timeout=None):
        self.chamadas.append((url, dict(params or {})))
        if self.roteiro:
            r = self.roteiro.pop(0)
            if isinstance(r, Exception):
                raise r
            return r
        if url.endswith("/contratacoes/publicacao"):
            return _Resp(200, self.envelope_compras) if params.get("codigoModalidadeContratacao") == 8 else _Resp(204)
        m = re.search(r"orgaos/(\d+)/compras/(\d+)/(\d+)/itens(?:/(\d+)/resultados)?$", url)
        if m:
            chave = f"{m[1]}_{m[2]}_{int(m[3]):06d}"
            nome = f"compra_{chave}__item{m[4]}_resultados.json" if m[4] else f"compra_{chave}__itens_p1.json"
            if (FIX / nome).exists():
                return _Resp(200, json.loads((FIX / nome).read_text(encoding="utf-8")))
        return _Resp(404)


def _cliente(sessao):
    return ClientePNCP(intervalo_minimo=0, sessao=sessao, dormir=lambda s: None)


class TestCliente(unittest.TestCase):
    def test_repete_429_e_respeita_retry_after(self):
        esperas = []
        s = SessaoFalsa([_Resp(429, headers={"Retry-After": "7"}), _Resp(503), _Resp(200, [1])])
        c = ClientePNCP(intervalo_minimo=0, sessao=s, dormir=esperas.append)
        r = c.get("/x")
        self.assertTrue(r.ok)
        self.assertEqual(r.tentativas, 3)
        self.assertEqual(esperas, [7, 4])

    def test_nao_repete_404(self):
        s = SessaoFalsa([_Resp(404)])
        r = _cliente(s).get("/x")
        self.assertEqual((r.status, r.tentativas, r.ok), (404, 1, False))

    def test_desiste_apos_5_repeticoes_de_erro_de_rede(self):
        s = SessaoFalsa([ConnectionError("caiu")] * 6)
        r = _cliente(s).get("/x")
        self.assertFalse(r.ok)
        self.assertEqual(r.tentativas, 6)
        self.assertIn("ConnectionError", r.erro)

    def test_204_vira_lista_vazia(self):
        r = _cliente(SessaoFalsa([_Resp(204)])).get("/x")
        self.assertTrue(r.ok)
        self.assertEqual(r.payload, [])


class TestRegrasPaginacao(unittest.TestCase):
    def test_parada_envelope(self):
        self.assertTrue(coletor._fim_envelope({"data": [1], "paginasRestantes": 0}, 1))
        self.assertTrue(coletor._fim_envelope({"data": [1], "totalPaginas": 3}, 3))
        self.assertTrue(coletor._fim_envelope({"data": [], "paginasRestantes": 5}, 1))
        self.assertFalse(coletor._fim_envelope({"data": [1], "paginasRestantes": 2, "totalPaginas": 3}, 1))

    def test_janelas_mensais(self):
        j = coletor.janelas_mensais(date(2025, 1, 15), date(2025, 3, 10))
        self.assertEqual(j, [(date(2025, 1, 15), date(2025, 1, 31)), (date(2025, 2, 1), date(2025, 2, 28)),
                             (date(2025, 3, 1), date(2025, 3, 10))])


class TestFluxoCompleto(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sessao = SessaoFalsa()
        self.arm = Armazem(self.tmp.name, "exec1")
        cli = _cliente(self.sessao)
        coletor.etapa_a_compras(self.arm, cli, date(2025, 1, 1), date(2025, 1, 31), modalidades=[6, 8])
        coletor.etapa_c_itens(self.arm, cli)
        coletor.etapa_d_resultados(self.arm, cli)

    def tearDown(self):
        self.arm.db.close()
        self.tmp.cleanup()

    def test_url_usa_ano_e_sequencial_da_compra(self):
        urls = [u for u, _ in self.sessao.chamadas if "/itens" in u]
        self.assertIn("https://pncp.gov.br/api/pncp/v1/orgaos/44616474000138/compras/2025/12/itens", urls)
        self.assertIn("https://pncp.gov.br/api/pncp/v1/orgaos/44616474000138/compras/2025/12/itens/3/resultados", urls)

    def test_base_montada_e_validada(self):
        base, rejeitadas, rel = montar.montar_base(self.arm, hoje=montar.pd.Timestamp("2026-12-14"))
        self.assertEqual(len(base), 5)          # 3 + 2 resultados
        self.assertEqual(len(rejeitadas), 0)
        self.assertEqual(rel["resultados_sem_item"], 0)
        self.assertEqual(rel["resultados_sem_compra"], 0)
        self.assertTrue(base["orgaoEntidade.cnpj"].str.len().eq(14).all())
        self.assertTrue(base["niFornecedor"].map(lambda v: isinstance(v, str)).all())
        self.assertTrue(base["dataPublicacaoCompra"].notna().all())

    def test_base_entra_no_pipeline_de_treino(self):
        from treinamento import esquema
        base, _, _ = montar.montar_base(self.arm)
        base = normalizacao.aplicar(base)
        arq = Path(self.tmp.name) / "base.parquet"
        base.to_parquet(arq, index=False)
        mapa = montar.mapa_treino("dataPublicacaoCompra", "valorTotalHomologadoCompra")
        canon, rel = esquema.carregar_nova_base(arq, mapa)
        self.assertEqual(len(canon), 5)
        self.assertTrue(canon["descricao_normalizada"].notna().all())
        self.assertEqual(rel["descartadas_sem_data"], 0)
        with self.assertRaises(ValueError):
            montar.mapa_treino("dataInclusao", "valorTotalHomologadoCompra")

    def test_retomada_nao_repete_chamadas(self):
        antes = len(self.sessao.chamadas)
        cli = _cliente(self.sessao)
        coletor.etapa_a_compras(self.arm, cli, date(2025, 1, 1), date(2025, 1, 31), modalidades=[6, 8])
        coletor.etapa_c_itens(self.arm, cli)
        coletor.etapa_d_resultados(self.arm, cli)
        self.assertEqual(len(self.sessao.chamadas), antes)

    def test_resultado_de_outra_compra_e_rejeitado(self):
        res = json.loads((FIX / "compra_44616474000138_2025_000012__item1_resultados.json").read_text(encoding="utf-8"))
        res[0]["numeroControlePNCPCompra"] = "00000000000000-1-000001/2025"
        resp = _Resp(200, res)
        arm2 = Armazem(self.tmp.name, "exec2")
        r = _cliente(SessaoFalsa([resp])).get("/api/pncp/v1/orgaos/44616474000138/compras/2025/12/itens/1/resultados")
        arm2.gravar_bruto("resultados", r, {"numeroControlePNCPCompra": "44616474000138-1-000012/2025", "numeroItem": 1})
        _, rejeitadas, _ = montar.montar_base(arm2)
        self.assertGreaterEqual(len(rejeitadas), 1)
        self.assertIn("compra_do_resultado_difere", rejeitadas["motivo_rejeicao"].iloc[0])
        arm2.db.close()


class TestNormalizacao(unittest.TestCase):
    def test_cadeia_do_modelo_fraude3(self):
        self.assertEqual(normalizacao.descricao_normalizada("Abacate Pérola 1KG"), "ABACATE")
        self.assertEqual(normalizacao.descricao_normalizada("CANETA ESFEROGRÁFICA AZUL"), "CANETA ESFEROGRAFICA")
        self.assertEqual(normalizacao.descricao_normalizada(12345), "")
        self.assertEqual(normalizacao.descricao_normalizada(None), "")


if __name__ == "__main__":
    unittest.main()
