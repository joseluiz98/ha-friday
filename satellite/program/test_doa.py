"""DOA v0 / trava de feixe (spec 2026-11-17-xvf3800-support). python3 -m unittest -q test_doa"""
import math
import os
import unittest

import doa


def rad(g):
    return math.radians(g)


class Link:
    def __init__(self, ok=True):
        self.escritas, self.ok = [], ok
        self.leituras = {"AEC_FIXEDBEAMSONOFF": [1], "AUDIO_MGR_OP_L": [6, 0]}

    def write(self, nome, valores):
        self.escritas.append((nome, list(valores)))
        return self.ok

    def read(self, nome):
        return self.leituras.get(nome)


class TestDirecao(unittest.TestCase):
    def test_circular_mean_wraps(self):
        d = doa.Direcao()
        for t, g in ((9.0, 350), (9.3, 10), (9.6, 350), (9.9, 10)):
            d.alimentar(t, rad(g))
        theta = d.decidir(10.0)
        self.assertAlmostEqual(math.degrees(theta) % 360 if math.degrees(theta) % 360 < 180 else math.degrees(theta) % 360 - 360, 0, delta=0.5)

    def test_needs_three_speech_samples(self):
        d = doa.Direcao()
        d.alimentar(9.5, rad(90)); d.alimentar(9.6, rad(90)); d.alimentar(9.7, None)
        self.assertIsNone(d.decidir(10.0))
        d.alimentar(9.8, rad(90))
        self.assertAlmostEqual(math.degrees(d.decidir(10.0)), 90, delta=0.5)

    def test_needs_70_percent_within_30_degrees(self):
        d = doa.Direcao()
        for t, g in ((9.0, 90), (9.2, 95), (9.4, 270), (9.6, 260)):  # pessoa e TV disputando
            d.alimentar(t, rad(g))
        self.assertIsNone(d.decidir(10.0))

    def test_only_the_last_window_counts(self):
        d = doa.Direcao()
        for t in (5.0, 5.1, 5.2):  # velhas: fora de 1,5 s
            d.alimentar(t, rad(200))
        for t in (9.0, 9.2, 9.4):
            d.alimentar(t, rad(30))
        self.assertAlmostEqual(math.degrees(d.decidir(10.0)), 30, delta=0.5)

    def test_nan_counts_as_silence(self):
        d = doa.Direcao()
        for t in (9.0, 9.2, 9.4):
            d.alimentar(t, float("nan"))
        self.assertIsNone(d.decidir(10.0))


    def test_min_amostras_raises_the_bar_per_call(self):
        d = doa.Direcao()
        for i in range(3):
            d.alimentar(9.0 + i * 0.1, rad(140))
        self.assertIsNotNone(d.decidir(10.0))
        self.assertIsNone(d.decidir(10.0, min_amostras=2 * doa.MIN_AMOSTRAS))
        for i in range(3, 6):
            d.alimentar(9.0 + i * 0.1, rad(140))
        self.assertIsNotNone(d.decidir(10.0, min_amostras=2 * doa.MIN_AMOSTRAS))


class TestTrava(unittest.TestCase):
    def test_lock_sequence(self):
        link = Link()
        t = doa.TravaFeixe(link, log=lambda m: None, relogio=lambda: 100.0)
        self.assertTrue(t.travar(rad(30)))
        self.assertEqual([e[0] for e in link.escritas],
                         ["AEC_FIXEDBEAMSAZIMUTH_VALUES", "AEC_FIXEDBEAMSONOFF", "AUDIO_MGR_OP_R", "AUDIO_MGR_OP_L"])
        self.assertAlmostEqual(link.escritas[0][1][0], rad(30)); self.assertAlmostEqual(link.escritas[0][1][1], rad(30))
        self.assertEqual(link.escritas[1][1], [1]); self.assertEqual(link.escritas[2][1], [7, 0])
        self.assertEqual(link.escritas[3][1], [6, 0])
        self.assertTrue(t.travado)

    def test_channel0_not_read_back_falls_back(self):
        for lido in ([8, 0], None):
            with self.subTest(lido=lido):
                link, logs = Link(), []
                link.leituras["AUDIO_MGR_OP_L"] = lido
                t = doa.TravaFeixe(link, log=logs.append, relogio=lambda: 100.0)
                self.assertTrue(t.travar(rad(30)))
                self.assertTrue(t.travado)
                self.assertEqual(link.escritas[-1], ("AUDIO_MGR_OP_L", [8, 0]))
                self.assertEqual(sum("canal 0" in m for m in logs), 1)

    def test_unlock_sequence(self):
        link = Link()
        t = doa.TravaFeixe(link, log=lambda m: None, relogio=lambda: 100.0)
        t.travar(rad(30)); link.escritas.clear()
        self.assertTrue(t.soltar())
        self.assertEqual(link.escritas,
                         [("AEC_FIXEDBEAMSONOFF", [0]), ("AEC_FIXEDBEAMSELEVATION_VALUES", [0.0, 0.0]),
                          ("AUDIO_MGR_OP_R", [7, 3]), ("AUDIO_MGR_OP_L", [8, 0])])
        self.assertFalse(t.travado)

    def test_failed_lock_unlocks(self):
        link = Link(ok=False)
        t = doa.TravaFeixe(link, log=lambda m: None, relogio=lambda: 100.0)
        self.assertFalse(t.travar(rad(30)))
        self.assertFalse(t.travado)
        self.assertEqual(link.escritas[-4:],
                         [("AEC_FIXEDBEAMSONOFF", [0]), ("AEC_FIXEDBEAMSELEVATION_VALUES", [0.0, 0.0]),
                          ("AUDIO_MGR_OP_R", [7, 3]), ("AUDIO_MGR_OP_L", [8, 0])])

    def test_ceiling_unlocks(self):
        agora = {"t": 100.0}
        link = Link()
        t = doa.TravaFeixe(link, log=lambda m: None, teto_s=90, relogio=lambda: agora["t"])
        t.travar(rad(30))
        agora["t"] = 189.0; t.tique(); self.assertTrue(t.travado)
        agora["t"] = 191.0; t.tique(); self.assertFalse(t.travado)

    def test_unlock_when_not_locked_writes_nothing(self):
        link = Link()
        t = doa.TravaFeixe(link, log=lambda m: None, relogio=lambda: 1.0)
        self.assertTrue(t.soltar())
        self.assertEqual(link.escritas, [])


class TestRegra(unittest.TestCase):
    """Regra do ESPHome (dono, 17/11): trava na palavra, solta quando acaba o primeiro pedido."""
    def setUp(self):
        self.link = Link()
        self.d = doa.Direcao()
        for t in (9.0, 9.2, 9.4):
            self.d.alimentar(t, rad(45))
        self.trava = doa.TravaFeixe(self.link, log=lambda m: None, relogio=lambda: 10.0)

    def test_no_lock_without_decision(self):
        r = doa.Regra(doa.Direcao(), self.trava, ligada=lambda: True)
        self.assertIsNone(r.palavra(10.0))
        self.assertEqual(self.link.escritas, [])

    def test_switch_off_never_locks(self):
        r = doa.Regra(self.d, self.trava, ligada=lambda: False)
        self.assertIsNone(r.palavra(10.0))
        self.assertEqual(self.link.escritas, [])

    def test_releases_when_first_answer_ends(self):
        r = doa.Regra(self.d, self.trava, ligada=lambda: True)
        self.assertAlmostEqual(r.palavra(10.0), 45, delta=0.5)  # graus para o anel
        self.assertTrue(self.trava.travado)  # the request pauses do not release it
        r.resposta_acabou()
        self.assertFalse(self.trava.travado)

    def test_answer_end_without_lock_writes_nothing(self):
        r = doa.Regra(self.d, self.trava, ligada=lambda: True)
        r.resposta_acabou()
        self.assertEqual(self.link.escritas, [])

    def test_conversation_close_releases(self):
        r = doa.Regra(self.d, self.trava, ligada=lambda: True)
        r.palavra(10.0)
        r.conversa_fechou()
        self.assertFalse(self.trava.travado)


if __name__ == "__main__":
    unittest.main()


class TestRevisaoDoa(unittest.TestCase):
    def test_theta_is_normalized_to_0_2pi(self):
        link = Link()
        doa.TravaFeixe(link, log=lambda m: None, relogio=lambda: 1.0).travar(rad(-90))
        self.assertAlmostEqual(link.escritas[0][1][0], rad(270))


class TestDoisFeixes(unittest.TestCase):
    def test_two_beam_lock_writes_both_azimuths_and_elevation(self):
        link = Link()
        t = doa.TravaFeixe(link, log=lambda m: None, relogio=lambda: 1.0)
        self.assertTrue(t.travar(rad(140), rad(10), rad(45)))
        self.assertEqual([e[0] for e in link.escritas],
                         ["AEC_FIXEDBEAMSAZIMUTH_VALUES", "AEC_FIXEDBEAMSELEVATION_VALUES", "AEC_FIXEDBEAMSONOFF",
                          "AUDIO_MGR_OP_R", "AUDIO_MGR_OP_L"])
        self.assertAlmostEqual(link.escritas[0][1][0], rad(140)); self.assertAlmostEqual(link.escritas[0][1][1], rad(10))
        self.assertEqual(link.escritas[1][1][0], 0.0); self.assertAlmostEqual(link.escritas[1][1][1], rad(45))
        self.assertEqual(link.escritas[2][1], [1]); self.assertEqual(link.escritas[3][1], [7, 0])
        self.assertEqual(link.escritas[4][1], [6, 0])
        self.assertAlmostEqual(t.theta_a, rad(140)); self.assertAlmostEqual(t.theta_t, rad(10))

    def test_release_resets_elevation(self):
        link, logs = Link(), []
        t = doa.TravaFeixe(link, log=logs.append, relogio=lambda: 1.0)
        t.travar(rad(140), rad(10), rad(45)); link.escritas.clear()
        t.soltar()
        self.assertEqual(link.escritas, [("AEC_FIXEDBEAMSONOFF", [0]), ("AEC_FIXEDBEAMSELEVATION_VALUES", [0.0, 0.0]),
                                         ("AUDIO_MGR_OP_R", [7, 3]), ("AUDIO_MGR_OP_L", [8, 0])])
        self.assertEqual(t.motivo_soltura, "closed")
        self.assertTrue(any("beam_t_deg" in m for m in logs if isinstance(m, str)))

    def test_log_has_no_tv_field_without_tv(self):
        logs = []
        t = doa.TravaFeixe(Link(), log=logs.append, relogio=lambda: 1.0)
        t.travar(rad(30)); t.soltar()
        self.assertFalse(any("beam_t_deg" in m for m in logs))

    def test_decide_retries_without_tv_sector(self):
        d = doa.Direcao()
        for i, g in enumerate((10, 140, 10, 140, 10, 140)):
            d.alimentar(9.0 + i * 0.15, rad(g))
        self.assertIsNone(d.decidir(10.0))
        self.assertAlmostEqual(math.degrees(d.decidir(10.0, excluir=(rad(10), 30))), 140, delta=0.5)

    def test_whole_conversation_lock_survives_first_answer(self):
        link = Link()
        d = doa.Direcao()
        for t in (9.0, 9.2, 9.4):
            d.alimentar(t, rad(140))
        trava = doa.TravaFeixe(link, log=lambda m: None, relogio=lambda: 10.0)
        r = doa.Regra(d, trava, ligada=lambda: True, dois_feixes=lambda: True, tv=lambda: (rad(10), rad(45)))
        self.assertAlmostEqual(r.palavra(10.0), 140, delta=0.5)
        self.assertEqual(r.ultima_decisao, "locked")
        r.resposta_acabou()
        self.assertTrue(trava.travado)
        r.conversa_fechou()
        self.assertFalse(trava.travado)
        self.assertFalse(r.dois_feixes_ativo)

    def test_two_beam_locks_even_with_beam_lock_off(self):
        d = doa.Direcao()
        for t in (9.0, 9.2, 9.4):
            d.alimentar(t, rad(140))
        trava = doa.TravaFeixe(Link(), log=lambda m: None, relogio=lambda: 10.0)
        r = doa.Regra(d, trava, ligada=lambda: False, dois_feixes=lambda: True)
        self.assertIsNotNone(r.palavra(10.0))
        self.assertTrue(trava.travado)

    def test_two_beam_retry_excludes_tv_sector(self):
        d = doa.Direcao()
        for i, g in enumerate((10, 140, 10, 140, 10, 140)):
            d.alimentar(9.0 + i * 0.15, rad(g))
        link = Link()
        trava = doa.TravaFeixe(link, log=lambda m: None, relogio=lambda: 10.0)
        r = doa.Regra(d, trava, ligada=lambda: True, dois_feixes=lambda: True, tv=lambda: (rad(10), rad(45)))
        self.assertAlmostEqual(r.palavra(10.0), 140, delta=0.5)
        self.assertEqual(r.ultima_decisao, "locked_tv_excluded")
        self.assertAlmostEqual(trava.theta_t, rad(10))

    def test_two_beam_lock_failed_reason(self):
        trava = doa.TravaFeixe(Link(), log=lambda m: None, relogio=lambda: 10.0)
        r = doa.Regra(doa.Direcao(), trava, ligada=lambda: True, dois_feixes=lambda: True)
        self.assertIsNone(r.palavra(10.0))
        self.assertEqual(r.ultima_decisao, "lock_failed")
        self.assertFalse(r.dois_feixes_ativo)

    def test_reaponta_needs_three_of_four_far_from_beams(self):
        r = doa.Reaponta()
        for i in range(4):
            r.alimentar(10.0 + i * 0.125, rad(230), 1.0)
        self.assertAlmostEqual(math.degrees(r.decidir(10.4, rad(140), rad(10))) % 360, 230, delta=0.5)
        r.zerar()
        for i in range(4):
            r.alimentar(10.0 + i * 0.125, rad(150), 1.0)
        self.assertIsNone(r.decidir(10.4, rad(140), rad(10)))
        r.zerar()
        for i, e in enumerate((1.0, 0.0, 0.0, 1.0)):
            r.alimentar(10.0 + i * 0.125, rad(230), e)
        self.assertIsNone(r.decidir(10.4, rad(140), rad(10)))
        r.zerar()
        for i in range(4):
            r.alimentar(10.0 + i * 0.125, rad(15), 1.0)  # near T
        self.assertIsNone(r.decidir(10.4, rad(140), rad(10)))
        self.assertAlmostEqual(math.degrees(r.decidir(10.4, rad(140), None)), 15, delta=0.5)

    def test_reaim_rewrites_azimuth_pair_and_logs(self):
        link, logs = Link(), []
        t = doa.TravaFeixe(link, log=logs.append, relogio=lambda: 1.0)
        t.travar(rad(140), rad(10), rad(45)); link.escritas.clear()
        self.assertTrue(t.reapontar(rad(230), causa="follow_up", polls=4))
        self.assertEqual(len(link.escritas), 1)
        self.assertEqual(link.escritas[0][0], "AEC_FIXEDBEAMSAZIMUTH_VALUES")
        self.assertAlmostEqual(link.escritas[0][1][0], rad(230)); self.assertAlmostEqual(link.escritas[0][1][1], rad(10))
        ev = [m for m in logs if isinstance(m, dict)]
        self.assertEqual(ev, [{"two_beam_reaim": {"cause": "follow_up", "from_deg": 140.0, "to_deg": 230.0, "polls": 4}}])
        self.assertAlmostEqual(t.theta_a, rad(230))

    def test_ceiling_rearmed_by_renovar(self):
        agora = {"t": 0.0}
        t = doa.TravaFeixe(Link(), log=lambda m: None, teto_s=90, relogio=lambda: agora["t"])
        t.travar(rad(30))
        agora["t"] = 80.0; t.renovar()
        agora["t"] = 100.0; t.tique(); self.assertTrue(t.travado)
        agora["t"] = 171.0; t.tique(); self.assertFalse(t.travado)
        self.assertEqual(t.motivo_soltura, "ceiling90")

    def test_direction_history_prunes_and_medians(self):
        import os, tempfile
        with tempfile.TemporaryDirectory() as tmp:
            caminho = os.path.join(tmp, "caller_directions.ndjson")
            now = 10 * 86400.0
            doa.registrar_direcao(caminho, rad(100), now - 8 * 86400)  # old, pruned on the next write
            self.assertIsNone(doa.mediana_direcoes(caminho, now))
            for i, g in enumerate((130, 140, 150, 140, 135, 145, 140, 138, 142, 90, 200)):
                doa.registrar_direcao(caminho, rad(g), now - 1000 + i)
            with open(caminho) as f:
                self.assertEqual(len(f.read().splitlines()), 11)
            self.assertAlmostEqual(math.degrees(doa.mediana_direcoes(caminho, now)), 140, delta=3)
            self.assertIsNone(doa.mediana_direcoes(caminho, now + 9 * 86400))  # all too old


class TestLerContinuoDoisFeixes(unittest.TestCase):
    class LinkLeitura:
        def __init__(self): self.limitadas = []
        def read(self, nome): return [1.0]
        def read_bounded(self, nome):
            self.limitadas.append(nome)
            return [1.0, 1.0, 2.0, 3.0] if nome == "AEC_SPENERGY_VALUES" else [0.1, 0.2, 0.3, 0.4]

    class Parar:
        def __init__(self, n): self.n = n
        def wait(self, _):
            self.n -= 1
            return self.n < 0

    def test_two_beam_reads_energy_and_feeds_reaim(self):
        import threading
        from detectores import EnergiaFeixes
        link, en, re, ciclos = self.LinkLeitura(), EnergiaFeixes(), doa.Reaponta(), []
        doa.ler_continuo(link, doa.Direcao(), self.Parar(2), relogio=lambda: 5.0, energia=en, reaponta=re,
                         ativo=lambda: True, ao_ciclo=ciclos.append)
        self.assertEqual(link.limitadas, ["AEC_SPENERGY_VALUES", "AEC_AZIMUTH_VALUES"] * 2)
        self.assertEqual(en.ultimas(), ((1.0, 1.0, 2.0), 5.0))
        self.assertEqual(ciclos, [5.0, 5.0])
        self.assertEqual(list(re._polls)[-1], (5.0, 0.3, 2.0))

    def test_two_beam_feeds_the_free_beam_direction_only_with_energy(self):
        link, livre = self.LinkLeitura(), doa.Direcao()
        doa.ler_continuo(link, doa.Direcao(), self.Parar(2), relogio=lambda: 5.0, ativo=lambda: True, livre=livre)
        self.assertAlmostEqual(livre.decidir(5.0, 1.0) or 0.0, 0.0)  # fewer than 3 samples: no decision, but they are in
        self.assertEqual([a for _, a in livre._amostras], [0.3, 0.3])
        link.read_bounded = lambda nome: [1.0, 1.0, 0.0, 3.0] if nome == "AEC_SPENERGY_VALUES" else [0.1, 0.2, 0.3, 0.4]
        livre2 = doa.Direcao()
        doa.ler_continuo(link, doa.Direcao(), self.Parar(1), relogio=lambda: 6.0, ativo=lambda: True, livre=livre2)
        self.assertEqual([a for _, a in livre2._amostras], [None])  # no energy on the free beam: no direction

    def test_inactive_does_not_touch_the_bounded_reads(self):
        link = self.LinkLeitura()
        doa.ler_continuo(link, doa.Direcao(), self.Parar(2), relogio=lambda: 5.0, ativo=lambda: False)
        self.assertEqual(link.limitadas, [])

    def test_wake_word_direction_excludes_the_tv_sector(self):
        d = doa.Direcao()
        for t in (9.4, 9.6, 9.8, 10.0):
            d.alimentar(t, math.radians(90))
        self.assertAlmostEqual(math.degrees(doa.direcao_da_palavra(d, 10.0, None)), 90, delta=1)
        self.assertIsNone(doa.direcao_da_palavra(d, 10.0, (math.radians(100), 0.0)))


class TestDirecaoDaPalavraReaponta(unittest.TestCase):
    def _livre(self, graus):
        d = doa.Direcao()
        for t in (9.4, 9.6, 9.8, 10.0):
            d.alimentar(t, math.radians(graus))
        return d

    def test_word_from_another_corner_gives_its_direction(self):
        theta = doa.direcao_da_palavra(self._livre(300), 10.0, (math.radians(200), 0.0), math.radians(45))
        self.assertAlmostEqual(math.degrees(theta) % 360, 300, delta=1)

    def test_word_within_30_degrees_of_beam_a_is_no_reaim(self):
        self.assertIsNone(doa.direcao_da_palavra(self._livre(60), 10.0, (math.radians(200), 0.0), math.radians(45)))
        self.assertIsNotNone(doa.direcao_da_palavra(self._livre(80), 10.0, (math.radians(200), 0.0), math.radians(45)))

    def test_release_time_is_kept_for_the_lock_duration(self):
        t = [100.0]
        trava = doa.TravaFeixe(Link(), lambda m: None, teto_s=90.0, relogio=lambda: t[0])
        trava.travar(1.0)
        t[0] = 191.0
        trava.tique()  # ceiling90
        self.assertEqual((trava.motivo_soltura, trava.soltada_em), ("ceiling90", 191.0))
        t[0] = 400.0
        trava.soltar("closed")  # already released: the first release time stands
        self.assertEqual(trava.soltada_em, 191.0)


class CenarioAprenderTv:
    """Shared fixtures of the two TV learn test classes (a mixin: it is not a TestCase, so nothing runs twice)."""
    class Placa:
        """Fake board: a clock the sleeps advance. The azimuth phase reads AUDIO_MGR_SELECTED_AZIMUTHS; the sweep reads
        AEC_SPENERGY_VALUES (energy peaks at elevation `pico`). Optional failure on the Nth write."""
        def __init__(self, az_deg=12.0, espalhado=False, pico=45, falha_na_escrita=None, parar_na_elev=None):
            self.t, self.az, self.espalhado, self.pico = 0.0, az_deg, espalhado, pico
            self.escritas, self.falha, self.phi = [], falha_na_escrita, 0
            self.parar_na_elev, self.n = parar_na_elev, 0

        def agora(self): return self.t
        def dormir(self, s): self.t += s

        def write(self, nome, valores):
            self.escritas.append((nome, list(valores)))
            if self.falha is not None and len(self.escritas) == self.falha:
                raise OSError("usb")
            if nome == "AEC_FIXEDBEAMSELEVATION_VALUES":
                self.phi = round(math.degrees(valores[0]))
                self.n += 1
            return True

        def read_bounded(self, nome):
            if nome == "AUDIO_MGR_SELECTED_AZIMUTHS":
                off = (int(self.t * 8) % 5 - 2) * (30 if self.espalhado else 1)
                return [math.radians(self.az + off) % (2 * math.pi)]
            if nome == "AEC_AZIMUTH_VALUES":  # both fixed beams parked at 200 deg, the free beam anywhere
                return [math.radians(200), math.radians(200), 0.0, 0.0]
            return [1.0 - abs(self.phi - self.pico) / 100, 1.0, 1.0, 0.0]

        def parar(self):
            return self.parar_na_elev is not None and self.n >= self.parar_na_elev

    def rodar(self, p, hist=None):
        return doa.aprender_tv(p, p.agora, p.dormir, p.parar, hist)

    def fim_liberado(self, p):
        self.assertEqual(p.escritas[-4:], [("AEC_FIXEDBEAMSONOFF", [0]), ("AEC_FIXEDBEAMSELEVATION_VALUES", [0.0, 0.0]),
                                           ("AUDIO_MGR_OP_R", [7, 3]), ("AUDIO_MGR_OP_L", [8, 0])])


class TestAprenderTv(CenarioAprenderTv, unittest.TestCase):
    def test_calibration_stores_median_and_best_elevation(self):
        p = self.Placa()
        r = self.rodar(p)
        self.assertEqual((r["result"], r["elevation_deg"]), ("stored", 45))
        self.assertAlmostEqual(r["azimuth_deg"], 12, delta=1)
        self.assertGreaterEqual(r["frames"], 150)
        self.assertEqual(len(r["energy_by_elevation"]), 6)
        self.fim_liberado(p)

    def test_stable_selected_azimuth_is_stored_as_is(self):
        p = self.Placa()
        p.read_bounded = lambda nome: [rad(87.6)] if nome == "AUDIO_MGR_SELECTED_AZIMUTHS" else [1.0, 1.0, 1.0, 0.0]
        r = self.rodar(p)
        self.assertEqual((r["result"], r["reason"], r["azimuth_deg"], r["spread_deg"]), ("stored", None, 87.6, 0.0))

    def test_calibration_azimuth_near_360_stays_below_360(self):
        r = self.rodar(self.Placa(az_deg=359.97))
        self.assertEqual(r["result"], "stored")
        self.assertLess(r["azimuth_deg"], 360.0)
        self.assertEqual(r["azimuth_deg"], 0.0)

    def test_calibration_refuses_spread(self):
        r = self.rodar(self.Placa(espalhado=True))
        self.assertEqual((r["result"], r["reason"]), ("refused", "spread"))

    def test_calibration_refuses_too_few_frames(self):
        p = self.Placa()
        p.read_bounded = lambda nome: [math.nan]  # no speech in any beam, every poll
        self.assertEqual(self.rodar(p)["reason"], "too_few_frames")

    def test_calibration_abort_releases(self):
        p = self.Placa(parar_na_elev=3)
        r = self.rodar(p)
        self.assertEqual((r["result"], r["reason"]), ("refused", "aborted"))
        self.fim_liberado(p)

    def test_calibration_always_ends_released(self):
        p = self.Placa()
        p.falha = 1 + 3 * 3 + 1  # inside the sweep, after a few elevations
        r = self.rodar(p)
        self.assertEqual((r["result"], r["reason"]), ("refused", "error"))
        self.fim_liberado(p)

    def test_busy_regra_does_not_lock(self):
        trava = doa.TravaFeixe(Link(), lambda m: None)
        regra = doa.Regra(doa.Direcao(), trava, lambda: True)
        regra.ocupada = True
        self.assertIsNone(regra.palavra(1.0))
        self.assertFalse(trava.travado)


class TestAprenderTvRastreio(CenarioAprenderTv, unittest.TestCase):
    CHAVES = ("polls", "read_failures", "nan_azimuth", "stale_beam", "azimuth_phase_s", "azimuth_histogram",
              "caller_distance_deg", "near_caller")

    def invariante(self, r):
        self.assertEqual(r["polls"], r["frames"] + r["read_failures"] + r["nan_azimuth"] + r["stale_beam"])

    def test_stored_counts_and_invariant(self):
        r = self.rodar(self.Placa(az_deg=12.0))
        self.invariante(r)
        self.assertEqual(r["polls"], r["frames"])
        self.assertEqual((r["read_failures"], r["nan_azimuth"]), (0, 0))
        self.assertAlmostEqual(r["azimuth_phase_s"], doa.CALIB_AZIMUTE_S, delta=0.5)
        self.assertEqual(sum(r["azimuth_histogram"]), r["frames"])
        self.assertEqual(r["azimuth_histogram"][0], r["frames"])

    def test_read_failures_counted(self):
        p = self.Placa()
        orig = p.read_bounded
        p.read_bounded = lambda nome: None if int(p.t * 8) % 2 else orig(nome)
        r = self.rodar(p)
        self.invariante(r)
        self.assertGreater(r["read_failures"], 0)
        self.assertGreater(r["frames"], 0)

    def test_none_and_empty_reads_are_read_failures(self):
        for vazio in (None, []):
            p = self.Placa()
            p.read_bounded = lambda nome, v=vazio: v
            r = self.rodar(p)
            self.assertEqual((r["reason"], r["frames"], r["read_failures"], r["nan_azimuth"]),
                             ("too_few_frames", 0, r["polls"], 0))
            self.invariante(r)

    def test_nan_azimuth_counted(self):
        p = self.Placa()
        p.read_bounded = lambda nome: [math.nan] if nome == "AUDIO_MGR_SELECTED_AZIMUTHS" else [1.0, 1.0, 1.0, 0.0]
        r = self.rodar(p)
        self.assertEqual((r["nan_azimuth"], r["frames"], r["read_failures"]), (r["polls"], 0, 0))
        self.assertGreater(r["polls"], 0)
        self.invariante(r)

    def test_histogram_wrap_and_sector_boundaries(self):
        p = self.Placa()
        graus = [359.9, 0.1, 29.9, 30.01, 330.0, 180.0]
        seq = iter(range(10 ** 6))
        def rb(nome):
            if nome == "AUDIO_MGR_SELECTED_AZIMUTHS":
                return [math.radians(graus[next(seq) % len(graus)])]
            return [1.0, 1.0, 1.0, 0.0]
        p.read_bounded = rb
        r = self.rodar(p)
        h = r["azimuth_histogram"]
        self.assertEqual(len(h), 12)
        self.assertEqual(sum(h), r["frames"])
        esperado = [0] * 12
        for i in range(r["frames"]):
            esperado[int(graus[i % 6] // 30)] += 1  # 359.9/330.0 -> 11, 0.1/29.9 -> 0, 30.01 -> 1, 180.0 -> 6
        self.assertEqual(h, esperado)
        self.assertGreater(h[11], 0)
        self.assertGreater(h[1], 0)

    def test_caller_distance_and_near_caller_flag(self):
        sem = self.rodar(self.Placa(az_deg=12.0))
        self.assertEqual((sem["caller_distance_deg"], sem["near_caller"]), (None, False))
        longe = self.rodar(self.Placa(az_deg=12.0), hist=rad(200))
        self.assertAlmostEqual(longe["caller_distance_deg"], 172.0, delta=1.5)
        self.assertEqual((longe["result"], longe["near_caller"]), ("stored", False))
        perto = self.rodar(self.Placa(az_deg=12.0), hist=rad(40))
        self.assertEqual((perto["result"], perto["reason"], perto["near_caller"]), ("stored", None, True))
        self.assertAlmostEqual(perto["caller_distance_deg"], 28.0, delta=1.5)
        p = self.Placa()
        self.rodar(p, hist=rad(40))
        self.fim_liberado(p)

    def test_refused_paths_carry_the_keys(self):
        nan = self.Placa()
        nan.read_bounded = lambda nome: [math.nan]
        casos = [self.rodar(nan), self.rodar(self.Placa(espalhado=True)), self.rodar(self.Placa(), hist=rad(40)),
                 self.rodar(self.Placa(parar_na_elev=3))]
        q = self.Placa(); q.falha = 1 + 3 * 3 + 1
        casos.append(self.rodar(q))
        r0 = self.Placa(); r0.parar = lambda: True
        casos.append(self.rodar(r0))
        self.assertEqual([c["reason"] for c in casos],
                         ["too_few_frames", "spread", None, "aborted", "error", "aborted"])
        self.assertTrue(casos[2]["near_caller"])
        for c in casos:
            for k in self.CHAVES:
                self.assertIn(k, c)
            self.invariante(c)
        self.assertEqual(casos[5]["polls"], 0)

    def test_empty_result_helper(self):
        r = doa.resultado_tv_vazio()
        self.assertEqual((r["azimuth_histogram"], r["polls"], r["caller_distance_deg"], r["near_caller"]),
                         ([0] * 12, 0, None, False))
        self.assertNotIn("zero_energy", r)


def _direcao_fixa(graus):
    d = doa.Direcao()
    for t in (9.0, 9.2, 9.4):
        d.alimentar(t, rad(graus))
    return d


class TestTvPertoDoFalante(unittest.TestCase):
    """Fix A: a conversation whose caller is within TV_PERTO_DO_FALANTE_GRAUS of the TV runs as v0.4.6 (the two beams
    would hear the same sound). The decision depends only on this conversation's direction, not on habit."""
    class Fixo:
        def __init__(self, theta): self.theta = theta
        def decidir(self, agora, excluir=None, min_amostras=None): return self.theta

    def test_near_tv_locks_only_the_caller_beam(self):
        link = Link()
        trava = doa.TravaFeixe(link, log=lambda m: None, relogio=lambda: 10.0)
        r = doa.Regra(_direcao_fixa(120), trava, ligada=lambda: True, dois_feixes=lambda: True,
                      tv=lambda: (rad(88), rad(45)))
        self.assertAlmostEqual(r.palavra(10.0), 120, delta=0.5)
        self.assertEqual(r.ultima_decisao, "tv_near_caller")
        self.assertFalse(r.dois_feixes_ativo)
        self.assertTrue(trava.travado)
        self.assertIsNone(trava.theta_t)
        self.assertEqual(link.escritas[0][0], "AEC_FIXEDBEAMSAZIMUTH_VALUES")
        self.assertAlmostEqual(link.escritas[0][1][0], rad(120), places=3)
        self.assertAlmostEqual(link.escritas[0][1][1], rad(120), places=3)
        self.assertNotIn("AEC_FIXEDBEAMSELEVATION_VALUES", [e[0] for e in link.escritas])

    def test_near_tv_with_beam_lock_off_writes_nothing(self):
        link = Link()
        trava = doa.TravaFeixe(link, log=lambda m: None, relogio=lambda: 10.0)
        r = doa.Regra(_direcao_fixa(120), trava, ligada=lambda: False, dois_feixes=lambda: True,
                      tv=lambda: (rad(88), rad(45)))
        self.assertIsNone(r.palavra(10.0))
        self.assertEqual(r.ultima_decisao, "tv_near_caller")
        self.assertEqual(link.escritas, [])
        self.assertFalse(trava.travado)

    def test_near_tv_lock_failed_reason(self):
        trava = doa.TravaFeixe(Link(ok=False), log=lambda m: None, relogio=lambda: 10.0)
        r = doa.Regra(_direcao_fixa(120), trava, ligada=lambda: True, dois_feixes=lambda: True,
                      tv=lambda: (rad(88), rad(45)))
        self.assertIsNone(r.palavra(10.0))
        self.assertEqual(r.ultima_decisao, "lock_failed")
        self.assertFalse(r.dois_feixes_ativo)

    def test_far_tv_keeps_the_two_beam_lock(self):
        trava = doa.TravaFeixe(Link(), log=lambda m: None, relogio=lambda: 10.0)
        r = doa.Regra(_direcao_fixa(150), trava, ligada=lambda: True, dois_feixes=lambda: True,
                      tv=lambda: (rad(88), rad(45)))
        self.assertAlmostEqual(r.palavra(10.0), 150, delta=0.5)
        self.assertEqual(r.ultima_decisao, "locked")
        self.assertTrue(r.dois_feixes_ativo)
        self.assertAlmostEqual(trava.theta_t, rad(88), places=3)

    def test_no_tv_keeps_the_single_beam_lock(self):
        trava = doa.TravaFeixe(Link(), log=lambda m: None, relogio=lambda: 10.0)
        r = doa.Regra(_direcao_fixa(120), trava, ligada=lambda: False, dois_feixes=lambda: True, tv=lambda: None)
        self.assertAlmostEqual(r.palavra(10.0), 120, delta=0.5)
        self.assertEqual(r.ultima_decisao, "locked")
        self.assertTrue(r.dois_feixes_ativo)
        self.assertIsNone(trava.theta_t)

    def test_exactly_45_degrees_keeps_the_two_beam_path(self):
        trava = doa.TravaFeixe(Link(), log=lambda m: None, relogio=lambda: 10.0)
        r = doa.Regra(self.Fixo(rad(45)), trava, ligada=lambda: True, dois_feixes=lambda: True, tv=lambda: (0.0, rad(45)))
        self.assertIsNotNone(r.palavra(10.0))
        self.assertEqual(r.ultima_decisao, "locked")
        self.assertTrue(r.dois_feixes_ativo)
        self.assertEqual(trava.theta_t, 0.0)

    def test_just_under_45_degrees_is_near(self):
        trava = doa.TravaFeixe(Link(), log=lambda m: None, relogio=lambda: 10.0)
        r = doa.Regra(self.Fixo(rad(44.9)), trava, ligada=lambda: True, dois_feixes=lambda: True, tv=lambda: (0.0, rad(45)))
        self.assertIsNotNone(r.palavra(10.0))
        self.assertEqual(r.ultima_decisao, "tv_near_caller")
        self.assertFalse(r.dois_feixes_ativo)


class TestPercentil(unittest.TestCase):
    def test_percentil_is_nearest_rank(self):
        self.assertEqual(doa._percentil(list(range(1, 11)), 0.9), 9)
        self.assertEqual(doa._percentil([0, 0, 0, 30], 0.75), 0)
        self.assertEqual(doa._percentil([0, 0, 30, 30], 0.75), 30)


class TestAprenderTvMinoria(CenarioAprenderTv, unittest.TestCase):
    """Fix B: the spread is the 75th percentile of the distances to the median, so a minority of frames from a beam stuck
    elsewhere (live: 11 of 125 at 199 deg, TV at ~89 deg) does not refuse a learn that agrees on the TV."""
    class Serie(CenarioAprenderTv.Placa):
        """Fake board whose azimuth readings are the given degrees, in order (NaN after the list ends)."""
        def __init__(self, graus, **kw):
            super().__init__(**kw)
            self.graus, self.k = graus, 0

        def read_bounded(self, nome):
            if nome != "AUDIO_MGR_SELECTED_AZIMUTHS":
                return [1.0, 1.0, 1.0, 0.0]
            v = self.graus[self.k] if self.k < len(self.graus) else math.nan
            self.k += 1
            return [math.radians(v)]

    def test_minority_stuck_beam_is_tolerated(self):
        p = self.Serie([89.0] * 111 + [199.0] * 11 + [20.0, 150.0, 300.0])
        r = self.rodar(p)
        self.assertEqual((r["result"], r["reason"], r["frames"]), ("stored", None, 125))
        self.assertAlmostEqual(r["azimuth_deg"], 89, delta=1)
        self.assertLessEqual(r["spread_deg"], 30.0)
        self.fim_liberado(p)

    def test_thirty_percent_off_axis_is_refused(self):
        r = self.rodar(self.Serie([89.0] * 70 + [199.0] * 30))
        self.assertEqual((r["result"], r["reason"]), ("refused", "spread"))

    def test_spread_refusal_near_the_caller_still_flags_it(self):
        r = self.rodar(self.Serie([89.0] * 70 + [199.0] * 30), hist=rad(80))
        self.assertEqual((r["reason"], r["near_caller"]), ("spread", True))
        self.assertAlmostEqual(r["caller_distance_deg"], 9.0, delta=1.5)


def _feixes(a0, a1):
    """AEC_AZIMUTH_VALUES as the board reports it: the two fixed beams (degrees) and the free beam."""
    return [math.radians(a0), math.radians(a1), 0.0, 0.0]


class TestAprenderTvFeixeParado(CenarioAprenderTv, unittest.TestCase):
    """Stale-beam guard: after a conversation the board's focused beams keep pointing where the caller was (live: 199.3
    deg while the TV was at ~89). Those frames are not the TV and must not be stored as if they were."""
    class Quadros(CenarioAprenderTv.Placa):
        """Selected azimuth per poll (degrees; None = failed read; NaN after the list ends). Beam positions come from
        `feixes(n)`, n = selected reads so far: the start read sees 0 and poll j's beam read sees j + 1."""
        def __init__(self, selecionado, feixes, **kw):
            super().__init__(**kw)
            self.selecionado, self.feixes, self.k = selecionado, feixes, 0

        def read_bounded(self, nome):
            if nome == "AUDIO_MGR_SELECTED_AZIMUTHS":
                v = self.selecionado[self.k] if self.k < len(self.selecionado) else math.nan
                self.k += 1
                return None if v is None else [math.radians(v)]
            if nome == "AEC_AZIMUTH_VALUES":
                return self.feixes(self.k)
            return super().read_bounded(nome)

    def invariante(self, r):
        self.assertEqual(r["polls"], r["frames"] + r["read_failures"] + r["nan_azimuth"] + r["stale_beam"])

    def test_parked_beams_refuse_the_phase(self):
        p = self.Quadros([199.3] * 60, lambda n: _feixes(199.3, 199.3))
        r = self.rodar(p)
        self.assertEqual((r["result"], r["reason"], r["stale_beam"], r["frames"]), ("refused", "stale_beam", 60, 0))
        self.invariante(r)
        self.fim_liberado(p)

    def test_stale_frames_do_not_hide_the_tv(self):
        p = self.Quadros([89.0] * 60 + [199.3] * 30, lambda n: _feixes(199.3, 199.3))
        r = self.rodar(p)
        self.assertEqual((r["result"], r["reason"], r["stale_beam"], r["frames"]), ("stored", None, 30, 60))
        self.assertAlmostEqual(r["azimuth_deg"], 89, delta=1)
        self.invariante(r)
        self.fim_liberado(p)

    def test_stale_ratio_boundary(self):
        # 41 stale of 81 readings is over half: refused. 39 of 79 is under half: the phase goes on and stores.
        refusada = self.rodar(self.Quadros([89.0] * 40 + [199.3] * 41, lambda n: _feixes(199.3, 199.3)))
        self.assertEqual((refusada["reason"], refusada["stale_beam"]), ("stale_beam", 41))
        guardada = self.rodar(self.Quadros([89.0] * 40 + [199.3] * 39, lambda n: _feixes(199.3, 199.3)))
        self.assertEqual((guardada["result"], guardada["stale_beam"]), ("stored", 39))

    def test_beam_that_moved_is_live_for_the_rest_of_the_phase(self):
        def feixes(n):
            if n <= 5:
                return _feixes(199.3, 199.3)
            if n <= 45:
                return _feixes(89.0, 199.3)
            return _feixes(199.3, 60.0)  # beam 0 back at 199.3, but it moved before: its frames count
        p = self.Quadros([199.3] * 5 + [89.0] * 40 + [199.3] * 10, feixes)
        r = self.rodar(p)
        self.assertEqual((r["result"], r["stale_beam"], r["frames"]), ("stored", 5, 50))
        self.assertAlmostEqual(r["azimuth_deg"], 89, delta=1)
        self.invariante(r)

    def test_frame_on_a_still_parked_beam_is_stale_even_if_the_other_moved(self):
        def feixes(n):
            return _feixes(199.3, 199.3) if n <= 5 else _feixes(89.0, 199.3)
        p = self.Quadros([199.3] * 5 + [89.0] * 40 + [199.3] * 10, feixes)
        r = self.rodar(p)
        self.assertEqual((r["result"], r["stale_beam"], r["frames"]), ("stored", 15, 40))
        self.invariante(r)

    def test_beam_read_failures_are_counted_and_do_not_crash(self):
        def feixes(n):
            return None if n > 0 and n % 2 == 0 else _feixes(199.3, 199.3)
        p = self.Quadros([89.0] * 90, feixes)
        r = self.rodar(p)
        self.assertEqual(r["result"], "stored")
        self.assertGreater(r["read_failures"], 0)
        self.assertEqual(r["stale_beam"], 0)
        self.invariante(r)
        self.fim_liberado(p)

    def test_start_read_without_two_beams_disables_the_guard(self):
        for inicio in (None, [], [math.radians(199.3)], [math.nan, math.nan, 0.0, 0.0]):
            p = self.Quadros([199.3] * 60, lambda n, i=inicio: i if n == 0 else _feixes(199.3, 199.3))
            r = self.rodar(p)
            self.assertEqual((r["result"], r["stale_beam"], r["frames"], r["read_failures"]), ("stored", 0, 60, 0))
            self.invariante(r)

    def test_start_read_is_retried_once_before_disabling_the_guard(self):
        p = self.Quadros([199.3] * 60, lambda n: _feixes(199.3, 199.3))
        LeituraFeixe, falhas = p.read_bounded, []

        def primeira_falha(nome):
            if nome == "AEC_AZIMUTH_VALUES" and not falhas:
                falhas.append(nome)
                return None
            return LeituraFeixe(nome)
        p.read_bounded = primeira_falha
        r = self.rodar(p)
        self.assertEqual((r["result"], r["reason"], r["stale_beam"], r["frames"]), ("refused", "stale_beam", 60, 0))
        self.invariante(r)

    def test_nan_beam_in_a_poll_counts_as_a_read_failure(self):
        def feixes(n):
            return _feixes(199.3, 199.3) if n == 0 else [math.nan, math.radians(199.3), 0.0, 0.0]
        p = self.Quadros([89.0] * 200, feixes)
        r = self.rodar(p)
        self.assertGreater(r["polls"], 0)
        self.assertEqual((r["read_failures"], r["frames"], r["stale_beam"], r["nan_azimuth"]), (r["polls"], 0, 0, 0))
        self.invariante(r)

    def test_stale_beam_is_in_the_empty_result(self):
        self.assertEqual(doa.resultado_tv_vazio()["stale_beam"], 0)


class TestCalibracaoPerto(CenarioAprenderTv, unittest.TestCase):
    """One 45-degree constant: the calibration flag near_caller uses the runtime rule (strictly under 45)."""
    def test_exactly_45_degrees_is_not_near(self):
        self.assertFalse(hasattr(doa, "CALIB_PERTO_DO_FALANTE_GRAUS"))
        p = self.Placa()
        p.read_bounded = lambda nome: [0.0] if nome == "AUDIO_MGR_SELECTED_AZIMUTHS" else [1.0, 1.0, 1.0, 0.0]
        r = self.rodar(p, hist=rad(45))
        self.assertEqual((r["caller_distance_deg"], r["near_caller"]), (45.0, False))

    def test_just_under_45_degrees_is_near(self):
        p = self.Placa()
        p.read_bounded = lambda nome: [0.0] if nome == "AUDIO_MGR_SELECTED_AZIMUTHS" else [1.0, 1.0, 1.0, 0.0]
        r = self.rodar(p, hist=rad(44.9))
        self.assertTrue(r["near_caller"])


class TestTvDominaJanela(unittest.TestCase):
    """A loud TV wins the plain decision of the wake-word window: the caller is still looked for with the TV sector out."""
    def _regra(self, d, link=None):
        trava = doa.TravaFeixe(link or Link(), log=lambda m: None, relogio=lambda: 10.0)
        r = doa.Regra(d, trava, ligada=lambda: True, dois_feixes=lambda: True, tv=lambda: (rad(88), rad(45)))
        return r, trava

    def test_loud_tv_still_finds_the_caller(self):
        d = doa.Direcao()
        for i in range(20):
            d.alimentar(8.6 + i * 0.05, rad(88))
        for i in range(6):
            d.alimentar(9.7 + i * 0.05, rad(208))
        r, trava = self._regra(d)
        self.assertAlmostEqual(r.palavra(10.0), 208, delta=0.5)
        self.assertEqual(r.ultima_decisao, "locked_tv_excluded")
        self.assertTrue(r.dois_feixes_ativo)
        self.assertAlmostEqual(trava.theta_t, rad(88), places=3)

    def test_three_caller_samples_do_not_win_the_retry_against_a_loud_tv(self):
        d = doa.Direcao()
        for i in range(20):
            d.alimentar(8.6 + i * 0.05, rad(88))
        for i in range(3):
            d.alimentar(9.7 + i * 0.05, rad(208))
        r, trava = self._regra(d)
        r.palavra(10.0)
        self.assertEqual(r.ultima_decisao, "tv_near_caller")
        self.assertFalse(r.dois_feixes_ativo)
        self.assertTrue(trava.travado)
        self.assertIsNone(trava.theta_t)

    def test_loud_tv_without_a_caller_is_tv_near_caller(self):
        d = doa.Direcao()
        for i in range(20):
            d.alimentar(8.6 + i * 0.05, rad(88))
        r, trava = self._regra(d)
        self.assertAlmostEqual(r.palavra(10.0), 88, delta=0.5)
        self.assertEqual(r.ultima_decisao, "tv_near_caller")
        self.assertFalse(r.dois_feixes_ativo)
        self.assertTrue(trava.travado)
        self.assertIsNone(trava.theta_t)


class _Decide:
    """Direcao stand-in: the plain decision and the one with the TV sector excluded are given separately (None allowed)."""
    def __init__(self, plain, excluida):
        self.plain, self.excluida = plain, excluida

    def decidir(self, agora, excluir=None, min_amostras=None):
        return self.excluida if excluir is not None else self.plain


class TestTvDominaJanelaRegras(unittest.TestCase):
    def _regra(self, d):
        link = Link()
        trava = doa.TravaFeixe(link, log=lambda m: None, relogio=lambda: 10.0)
        return doa.Regra(d, trava, ligada=lambda: True, dois_feixes=lambda: True, tv=lambda: (rad(88), rad(45))), trava

    def test_no_plain_decision_and_excluded_near_the_tv_is_tv_near_caller(self):
        r, trava = self._regra(_Decide(None, rad(100)))
        self.assertIsNotNone(r.palavra(10.0))
        self.assertEqual(r.ultima_decisao, "tv_near_caller")
        self.assertFalse(r.dois_feixes_ativo)

    def test_near_plain_decision_without_excluded_one_locks_the_plain_direction(self):
        r, trava = self._regra(_Decide(rad(88), None))
        self.assertAlmostEqual(r.palavra(10.0), 88, delta=0.5)
        self.assertEqual(r.ultima_decisao, "tv_near_caller")
        self.assertIsNone(trava.theta_t)

    def test_no_decision_at_all_is_lock_failed(self):
        r, _ = self._regra(_Decide(None, None))
        self.assertIsNone(r.palavra(10.0))
        self.assertEqual(r.ultima_decisao, "lock_failed")


class TestDocsTvAprender(unittest.TestCase):
    def _secao(self):
        caminho = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "docs", "satellite-settings.md")
        with open(caminho) as f:
            texto = f.read()
        return texto, [ln for ln in texto.splitlines() if ln.startswith("**Learn TV direction.**")][0]

    def test_learn_tv_lists_every_refusal_reason(self):
        _, learn = self._secao()
        for motivo in ("too_few_frames", "spread", "aborted", "error", "stale_beam"):
            self.assertIn("`%s`" % motivo, learn)

    def test_tv_near_caller_sentence_follows_the_journal_sentence(self):
        texto, _ = self._secao()
        fim = "not shown in the entity's attributes."
        paragrafo = [ln for ln in texto.splitlines() if ln.startswith("**When it falls back")][0]
        self.assertLess(paragrafo.index(fim), paragrafo.index("`tv_near_caller`"))
