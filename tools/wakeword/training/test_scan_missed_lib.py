import unittest

import scan_missed_lib as lib


def w(texto, i, p=0.9):
    return {"w": texto, "i": i, "f": i + 0.4, "p": p}


class ScanMissedTest(unittest.TestCase):
    def test_janelas_se_fundem(self):
        self.assertEqual(lib.janelas([1000, 1100, 2000]), [[880, 1130], [1880, 2030]])

    def test_bloco_curto_estica_o_tempo(self):
        b = lib.blocos_com_tempo([("ambiente_20261201_100000.wav", 270 * 16000),
                                  ("ambiente_20261201_100500.wav", 300 * 16000)])
        self.assertTrue(b[0]["curto"])
        self.assertEqual(b[0]["fim"] - b[0]["ini"], 300)
        self.assertFalse(b[1]["curto"])

    def test_buraco_na_gravacao_nao_estica(self):
        b = lib.blocos_com_tempo([("ambiente_20261201_100000.wav", 60 * 16000),
                                  ("ambiente_20261201_120000.wav", 300 * 16000)])
        self.assertEqual(b[0]["fim"] - b[0]["ini"], 60)

    def test_pedacos_cobrem_sem_repetir(self):
        p = lib.pedacos(120)
        self.assertTrue(all(f - i <= 50 for i, f, _, _ in p))
        for a, b in zip(p, p[1:]):
            self.assertEqual(a[3], b[2])
        self.assertEqual(p[-1][1], 120)

    def test_ocorrencias_das_duas_palavras(self):
        o = lib.ocorrencias([w("Friday,", 1), w(" sexta", 3), w("-feira,", 3.5), w(" Sexta-feira.", 6), w("sexta", 9)])
        self.assertEqual([x["palavra"] for x in o], ["friday", "sexta_feira", "sexta_feira"])

    def test_candidatas(self):
        base = lib.ts("2026-12-06T12:10:00")
        achado = lambda s, nota: {"palavra": "friday", "t": base + s, "t_fim": base + s + 0.5, "p": 0.9, "nota": nota}
        c = lib.candidatas([achado(0, 0.1), achado(3, 0.0), achado(50, 0.9), achado(100, 0.2), achado(200, 0.0)],
                           [{"ts": "2026-12-06T12:11:41", "tipo": "ativou"}], [(base + 4, 6.0)])
        self.assertEqual([x["episodio"] for x in c], [1, 1, 2])
        self.assertEqual([x["estado"] for x in c], ["escutando", "escutando", "mic_fechado_ou_sem_fala"])

    def test_recusa_entra_mesmo_com_nota_alta(self):
        base = lib.ts("2026-12-15T12:00:00")
        achado = lambda s, nota: {"palavra": "friday", "t": base + s, "t_fim": base + s + 0.5, "p": 0.9, "nota": nota}
        ev = lambda s, tipo, **k: {"ts": f"2026-12-15T12:00:{s:02d}", "tipo": tipo, **k}
        c = lib.candidatas([achado(1, 0.9), achado(10, 0.9), achado(20, 0.9), achado(30, 0.1), achado(40, 0.9)],
                           [ev(2, "barrada_verificador"), ev(21, "paciencia", palavra="sexta_feira"), ev(31, "sem_voz"),
                            ev(41, "barrada_verificador"), ev(42, "ativou")], [])
        self.assertEqual([(x["t"] - base, x["recusa"]) for x in c], [(1, "barrada_verificador"), (30, "sem_voz")])
        self.assertTrue(set(lib.RECUSAS) <= set(lib.ANCORAS))

    def test_nome_livre(self):
        usados = set()
        self.assertEqual([lib.nome_livre("a", usados) for _ in range(3)], ["a.wav", "a_2.wav", "a_3.wav"])


if __name__ == "__main__":
    unittest.main()
