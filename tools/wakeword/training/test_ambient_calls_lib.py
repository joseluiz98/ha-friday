import unittest

import ambient_calls_lib as lib


def c(ep, pessoa="dono", hora="2026-11-23T10:00:00"):
    return {"dia": hora[:10].replace("-", ""), "episodio": ep, "pessoa": pessoa, "hora_iso": hora}


class AmbientCallsTest(unittest.TestCase):
    def test_episodio_fica_de_um_lado_so_e_cada_estrato_tem_prova(self):
        itens = [c(e) for e in range(8)] + [c(0)] + [c(e, "visita") for e in (20, 21, 22)]
        lado = lib.lados(itens)
        self.assertEqual(len(lado), 11)
        for pessoa, eps, n in (("dono", range(8), 2), ("visita", (20, 21, 22), 1)):
            self.assertEqual(sum(lado[("20261123", e)] == "holdout" for e in eps), n)
        self.assertEqual(lado, lib.lados(list(reversed(itens))))

    def test_nomes_unicos_no_mesmo_segundo(self):
        self.assertEqual(lib.nomes([c(1), c(1)]), ["100000_1", "100000_2"])

    def test_rotulo_novo_e_antigo(self):
        self.assertEqual([lib.rotulo({"rotulo": "chamada"}), lib.rotulo({"n": 1, "rotulo_x": "nao_sei"})], ["chamada", "nao_sei"])
        self.assertIn("nao_sei", lib.NOTAS)


if __name__ == "__main__":
    unittest.main()
