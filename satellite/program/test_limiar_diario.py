"""cd satellite/program && python3 -m unittest -q test_limiar_diario"""
import os
import tempfile
import unittest
from datetime import datetime

import limiar_diario as ld
import palavras
import verificador

SHA = "a" * 64


def resposta(limiar=0.3, taxa=0.02, sha=SHA, **extra):
    r = {"ok": True, "hours": 40, "proposal": {"threshold": limiar, "rate": taxa}, "verifier_sha256": sha}
    r.update(extra)
    return r


class TestDecidir(unittest.TestCase):
    def test_manual_vence_tudo(self):
        cfg = {"limiar_palavra": 0.5, "limiar_palavra_manual": True}
        self.assertEqual(ld.decidir(cfg, "friday", SHA, resposta(0.3)), {"acao": "nada", "motivo": "manual"})

    def test_manual_vence_ate_sem_verificador(self):
        cfg = {"limiar_palavra": 0.5, "limiar_palavra_manual": True}
        self.assertEqual(ld.decidir(cfg, "friday", None, resposta(0.3))["motivo"], "manual")

    def test_sem_verificador_instalado(self):
        self.assertEqual(ld.decidir({"limiar_palavra": 0.5}, "friday", None, resposta(0.3)),
                         {"acao": "nada", "motivo": "sem verificador"})

    def test_vm_sem_verificador_envia(self):
        r = ld.decidir({"limiar_palavra": 0.5}, "friday", SHA, {"ok": False, "error": "none"})
        self.assertEqual(r, {"acao": "enviar", "motivo": "vm sem verificador"})

    def test_vm_fora(self):
        r = ld.decidir({"limiar_palavra": 0.5}, "friday", SHA, {"ok": False, "error": "timeout"})
        self.assertEqual(r, {"acao": "nada", "motivo": "vm fora: timeout"})

    def test_outro_verificador_envia(self):
        r = ld.decidir({"limiar_palavra": 0.5}, "friday", SHA, resposta(0.3, sha="b" * 64))
        self.assertEqual(r, {"acao": "enviar", "motivo": "outro verificador"})

    def test_sha_ausente_conta_como_diferente(self):
        resp = resposta(0.3)
        del resp["verifier_sha256"]
        r = ld.decidir({"limiar_palavra": 0.5}, "friday", SHA, resp)
        self.assertEqual(r, {"acao": "enviar", "motivo": "outro verificador"})

    def test_aplica_com_duas_casas(self):
        r = ld.decidir({"limiar_palavra": 0.5}, "friday", SHA, resposta(0.30000000000000004, taxa=0.02))
        self.assertEqual(r, {"acao": "aplicar", "anterior": 0.5, "novo": 0.3, "taxa": 0.02})

    def test_anterior_ausente_aplica(self):
        r = ld.decidir({}, "friday", SHA, resposta(0.3))
        self.assertEqual(r["acao"], "aplicar")
        self.assertIsNone(r["anterior"])
        self.assertEqual(r["novo"], 0.3)

    def test_mesmo_valor_nao_aplica(self):
        r = ld.decidir({"limiar_palavra": 0.5}, "friday", SHA, resposta(0.5))
        self.assertEqual(r, {"acao": "nada", "motivo": "mesmo valor"})

    def test_mesmo_valor_depois_de_arredondar(self):
        r = ld.decidir({"limiar_palavra": 0.3}, "friday", SHA, resposta(0.30000000000000004))
        self.assertEqual(r["acao"], "nada")

    def test_motivo_da_sala_passa(self):
        resp = resposta()
        resp["proposal"] = {"threshold": None, "reason": "room_audio"}
        r = ld.decidir({"limiar_palavra": 0.5}, "friday", SHA, resp)
        self.assertEqual(r, {"acao": "nada", "motivo": verificador.MOTIVOS_SALA["room_audio"]})

    def test_extra_usa_o_limiar_e_a_marca_da_extra(self):
        cfg = {"limiar_palavra": 0.9, "palavras_extras": [
            {"nome": "sexta_feira", "limiar": 0.5, "limiar_manual": False},
            {"nome": "outra", "limiar": 0.4, "limiar_manual": True}]}
        self.assertEqual(ld.decidir(cfg, "sexta_feira", SHA, resposta(0.3))["anterior"], 0.5)
        self.assertEqual(ld.decidir(cfg, "outra", SHA, resposta(0.3))["motivo"], "manual")


class TestMudancaDeLimiar(unittest.TestCase):
    def test_friday(self):
        self.assertEqual(palavras.mudanca_de_limiar({"limiar_palavra": 0.5}, "friday", 0.30000000000000004),
                         {"limiar_palavra": 0.3})

    def test_extra_so_mexe_no_limiar(self):
        cfg = {"palavras_extras": [
            {"nome": "sexta_feira", "limiar": 0.5, "verificador": "x", "limiar_manual": False},
            {"nome": "outra", "limiar": 0.4}]}
        mud = palavras.mudanca_de_limiar(cfg, "sexta_feira", 0.30000000000000004)
        self.assertEqual(mud, {"palavras_extras": [
            {"nome": "sexta_feira", "limiar": 0.3, "verificador": "x", "limiar_manual": False},
            {"nome": "outra", "limiar": 0.4}]})
        self.assertEqual(cfg["palavras_extras"][0]["limiar"], 0.5)  # não muda a entrada


class TestJanelaESha(unittest.TestCase):
    def test_janela(self):
        d = lambda h, m: datetime(2026, 12, 20, h, m)
        self.assertFalse(ld.na_janela(d(6, 14)))
        self.assertTrue(ld.na_janela(d(6, 15)))
        self.assertTrue(ld.na_janela(d(9, 30)))
        self.assertFalse(ld.na_janela(d(9, 31)))

    def test_constantes(self):
        self.assertEqual((ld.HORA_INICIO, ld.HORA_FIM, ld.REPETIR_S), ((6, 15), (9, 30), 1800))

    def test_sha256_de_arquivo_ausente(self):
        self.assertIsNone(ld.sha256_de("/nao/existe/x.pkl"))

    def test_sha256_de_arquivo(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "v.pkl")
            with open(p, "wb") as f:
                f.write(b"abc")
            self.assertEqual(ld.sha256_de(p),
                             "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")


if __name__ == "__main__":
    unittest.main()
