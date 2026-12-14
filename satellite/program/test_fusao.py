"""Fusão das duas fontes da palavra (spec tv-proof, Tarefa 12). Testes: python3 -m unittest -q test_fusao"""
import unittest

import fusao


class Relogio:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


class TestFusao(unittest.TestCase):
    def setUp(self):
        self.r = Relogio()
        self.f = fusao.Fusao(relogio=self.r)

    def test_fusion_takes_max_per_word_and_marks_leader(self):
        self.f.ouvir([(5, {"friday": 0.6, "sexta_feira": 0.5}, 0.9)])
        pred, voz, lider = self.f.fundir(5, {"friday": 0.2, "sexta_feira": 0.7}, 0.3)
        self.assertEqual(pred, {"friday": 0.6, "sexta_feira": 0.7})
        self.assertEqual(voz, 0.9)
        self.assertEqual(lider, {"friday": "listen", "sexta_feira": "auto"})

    def test_fusion_without_listen_result_is_auto_only(self):
        pred, voz, lider = self.f.fundir(5, {"friday": 0.2, "sexta_feira": 0.7}, 0.3)
        self.assertEqual(pred, {"friday": 0.2, "sexta_feira": 0.7})
        self.assertEqual(voz, 0.3)
        self.assertEqual(lider, {"friday": "auto", "sexta_feira": "auto"})

    def test_fusion_ignores_stale_seq(self):
        self.f.ouvir([(2, {"friday": 0.9}, 0.9)])  # seq 2 é velho para o quadro 5 (janela 3..5)
        pred, voz, lider = self.f.fundir(5, {"friday": 0.2}, 0.3)
        self.assertEqual(pred, {"friday": 0.2})
        self.assertEqual(lider, {"friday": "auto"})

    def test_fusion_uses_newest_listen_result_in_window(self):
        self.f.ouvir([(3, {"friday": 0.9}, 0.1), (5, {"friday": 0.4}, 0.1), (4, {"friday": 0.8}, 0.1)])
        pred, _, lider = self.f.fundir(5, {"friday": 0.2}, 0.3)
        self.assertEqual(pred, {"friday": 0.4})
        self.assertEqual(lider, {"friday": "listen"})

    def test_same_rules_for_every_word(self):
        # a mesma chamada funde todas as palavras, sem ramo por nome: uma palavra qualquer se comporta igual
        self.f.ouvir([(7, {"friday": 0.1, "sexta_feira": 0.8, "bia": 0.5}, 0.2)])
        pred, _, lider = self.f.fundir(7, {"friday": 0.4, "sexta_feira": 0.3, "bia": 0.5}, 0.2)
        self.assertEqual(pred, {"friday": 0.4, "sexta_feira": 0.8, "bia": 0.5})
        self.assertEqual(lider, {"friday": "auto", "sexta_feira": "listen", "bia": "auto"})

    def test_ouvir_ignores_erro_items(self):
        self.f.ouvir([("erro", "boom")])
        pred, _, lider = self.f.fundir(1, {"friday": 0.2}, 0.3)
        self.assertEqual(pred, {"friday": 0.2})
        self.assertEqual(lider, {"friday": "auto"})

    def test_erros_do_worker_sao_entregues_uma_vez(self):
        self.f.ouvir([("erro", "boom"), (1, {"friday": 0.1}, 0.1)])
        self.assertEqual(self.f.drenar_erros(), ["boom"])
        self.assertEqual(self.f.drenar_erros(), [])

    def test_picos_cover_the_last_second_per_beam(self):
        self.f.fundir(10, {"friday": 0.3}, 0.1)
        self.f.ouvir([(10, {"friday": 0.6}, 0.1)])
        self.r.t = 100.5
        self.f.fundir(11, {"friday": 0.9}, 0.1)
        p = self.f.picos(100.5)
        self.assertEqual(p["auto"], {"friday": 0.9})
        self.assertEqual(p["listen"], {"friday": 0.6})

    def test_picos_drop_samples_older_than_one_second(self):
        self.r.t = 100.0
        self.f.fundir(1, {"friday": 0.9}, 0.1)
        self.f.ouvir([(1, {"friday": 0.8}, 0.1)])
        p = self.f.picos(102.5)
        self.assertEqual(p, {"auto": {}, "listen": {}})

    def test_feixe_do_disparo(self):
        self.f.ouvir([(5, {"friday": 0.9, "sexta_feira": 0.1}, 0.1)])
        self.f.fundir(5, {"friday": 0.8, "sexta_feira": 0.6}, 0.1)
        self.assertEqual(self.f.feixe_do_disparo("friday", 0.5), "both")
        self.assertEqual(self.f.feixe_do_disparo("sexta_feira", 0.5), "auto")
        self.f.fundir(8, {"friday": 0.1}, 0.1)  # o resultado do feixe (seq 5) saiu da janela 6..8: só o automático
        self.assertEqual(self.f.feixe_do_disparo("friday", 0.05), "auto")

    def test_feixe_do_disparo_listen_only(self):
        self.f.ouvir([(5, {"friday": 0.9}, 0.1)])
        self.f.fundir(5, {"friday": 0.2}, 0.1)
        self.assertEqual(self.f.feixe_do_disparo("friday", 0.5), "listen")


if __name__ == "__main__":
    unittest.main()


class TestUltimo(unittest.TestCase):
    """Rev. 1: as notas cruas de cada feixe do último `fundir` (a fusão não as esconde)."""

    def test_ultimo_traz_o_cru_de_cada_feixe(self):
        f = fusao.Fusao()
        f.ouvir([(5, {"friday": 0.8}, 0.9)])
        f.fundir(5, {"friday": 0.3}, 0.2)
        self.assertEqual(f.ultimo(), {"friday": (0.3, 0.8)})
        f.fundir(9, {"friday": 0.1}, 0.1)  # sem feixe de escuta na janela
        self.assertEqual(f.ultimo(), {"friday": (0.1, None)})
