"""DOA v0 / trava de feixe (spec 2026-11-17-xvf3800-support). python3 -m unittest -q test_doa"""
import json
import math
import os
import unittest
from unittest import mock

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
        for t, g in ((9.4, 350), (9.5, 10), (9.6, 350), (9.7, 10)):
            d.alimentar(t, rad(g))
        theta = d.decidir(10.0)
        self.assertAlmostEqual(math.degrees(theta) % 360 if math.degrees(theta) % 360 < 180 else math.degrees(theta) % 360 - 360, 0, delta=0.5)

    def test_nan_counts_as_silence(self):
        d = doa.Direcao()
        for t in (9.4, 9.5, 9.6):
            d.alimentar(t, float("nan"))
        self.assertIsNone(d.decidir(10.0))


class TestJanelaDaPalavra(unittest.TestCase):
    def _d(self, leituras):  # [(t, deg or None, energy)]
        d = doa.Direcao()
        for t, g, e in leituras:
            d.alimentar(t, None if g is None or not e else rad(g), bruto=(None if g is None else rad(g), e))
        return d

    def _graus(self, theta):
        return None if theta is None else math.degrees(theta) % 360

    def test_two_readings_decide_and_one_does_not(self):
        self.assertIsNone(self._d([(9.6, 90, 1.0)]).decidir(10.0))
        self.assertAlmostEqual(self._graus(self._d([(9.6, 90, 1.0), (9.7, 94, 1.0)]).decidir(10.0)), 92, delta=0.5)

    def test_only_the_word_window_counts(self):
        antes, depois = [(9.0, 200, 9.0), (9.15, 200, 9.0)], [(10.15, 200, 9.0), (10.3, 200, 9.0)]
        palavra = [(9.5, 90, 1.0), (9.6, 90, 1.0)]
        self.assertAlmostEqual(self._graus(self._d(antes + palavra + depois).decidir(10.0)), 90, delta=0.5)
        self.assertIsNone(self._d(antes + depois).decidir(10.0))

    def test_the_energy_is_the_weight(self):
        d = self._d([(9.5, 90, 10.0), (9.6, 130, 1.0)])
        self.assertAlmostEqual(self._graus(d.decidir(10.0)), 93, delta=2)

    def test_opposite_readings_of_the_same_energy_give_nothing(self):
        self.assertIsNone(self._d([(9.5, 90, 1.0), (9.6, 270, 1.0)]).decidir(10.0))

    def test_the_mean_crosses_zero(self):
        g = self._graus(self._d([(9.5, 350, 1.0), (9.6, 10, 1.0)]).decidir(10.0))
        self.assertLess(min(g, 360 - g), 0.5)

    def test_leituras_lists_speech_inside_inclusive_limits(self):
        d = doa.Direcao()
        d.alimentar(9.3, rad(10), bruto=(rad(10), 2.0))  # at ini: in
        d.alimentar(9.5, None, bruto=(None, 1.0))  # silence: out
        d.alimentar(9.6, rad(20))  # no bruto: weight 1.0
        d.alimentar(10.0, rad(30), bruto=(rad(30), 0.5))  # at fim: in
        d.alimentar(10.1, rad(40), bruto=(rad(40), 3.0))  # after fim: out
        got = d.leituras(9.3, 10.0)
        self.assertEqual([(t, w) for t, _, w in got], [(9.3, 2.0), (9.6, 1.0), (10.0, 0.5)])
        self.assertAlmostEqual(got[0][1], rad(10))
        self.assertAlmostEqual(got[2][1], rad(30))

    def test_bad_values_are_silence(self):
        d = doa.Direcao()
        for az, e in ((float("nan"), 1.0), (rad(90), float("inf")), (rad(90), float("nan")), (None, 1.0), (rad(90), -1.0), (float("inf"), 1.0)):
            d.alimentar(9.6, az, bruto=(az, e))
        self.assertEqual(d.medir(9.0, 10.0), doa.Medida(None, 0.0, 0, 6))
        self.assertIsNone(d.decidir(10.0))

    def test_a_late_connection_gives_the_same_direction(self):
        d = self._d([(9.5, 90, 1.0), (9.6, 90, 1.0), (10.2, 200, 9.0), (10.3, 200, 9.0)])
        link, linhas = Link(), []
        regra = doa.Regra(d, doa.TravaFeixe(link, log=linhas.append, relogio=lambda: 10.35), ligada=lambda: True)
        self.assertAlmostEqual(regra.palavra(10.35, em=10.0), 90, delta=0.5)
        self.assertEqual(regra.ultima_direcao["word_ms"], -350)
        self.assertEqual((regra.ultima_direcao["n_free"], regra.ultima_direcao["n_polls"]), (2, 2))
        self.assertEqual(len(regra.ultima_direcao["poll_log"]), 4)

    def test_replay_of_the_logged_wakes(self):
        # 99 wakes of 18/12 to 22/12 at 6 polls/s, so one reading is what two are at 12.5 polls/s
        with open(os.path.join(os.path.dirname(__file__), "fixtures", "wake_polls.json")) as f:
            casos = json.load(f)
        decide = 0
        with mock.patch.object(doa, "MIN_LEITURAS", 1):
            for c in casos:
                d = self._d([(100 + ms / 1000, g, e) for ms, g, e in c["polls"]])
                decide += d.decidir(100 + c["word_ms"] / 1000) is not None
        self.assertEqual(len(casos), 99)
        self.assertGreaterEqual(decide, 85)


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


RELEASE = [("AEC_FIXEDBEAMSONOFF", [0]), ("AEC_FIXEDBEAMSELEVATION_VALUES", [0.0, 0.0]),
           ("AUDIO_MGR_OP_R", [7, 3]), ("AUDIO_MGR_OP_L", [8, 0])]


class FailingLink(Link):
    """Writes of the registers in `failing` fail."""
    failing = frozenset()

    def write(self, nome, valores):
        super().write(nome, valores)
        return nome not in self.failing


class TestFailedRelease(unittest.TestCase):
    def _locked(self):
        link, logs = FailingLink(), []
        t = doa.TravaFeixe(link, log=logs.append, relogio=lambda: 100.0)
        self.assertTrue(t.travar(rad(30)))
        return link, logs, t

    def _release_that_fails(self, failing):
        link, logs, t = self._locked()
        link.failing = frozenset(failing)
        self.assertFalse(t.soltar())
        link.escritas.clear()
        logs.clear()
        return link, logs, t

    def test_the_close_writes_the_four_registers_again(self):
        for failing in ({n for n, _ in RELEASE}, {"AUDIO_MGR_OP_L"}):
            with self.subTest(failing=failing):
                link, logs, t = self._release_that_fails(failing)
                self.assertFalse(t.soltar())  # still failing: kept for the next close
                self.assertEqual(link.escritas, RELEASE)
                self.assertEqual(len(logs), 1)
                link.failing = frozenset()
                link.escritas.clear()
                self.assertTrue(t.soltar())
                self.assertEqual(link.escritas, RELEASE)
                link.escritas.clear()
                self.assertTrue(t.soltar())
                self.assertEqual(link.escritas, [])

    def test_a_new_lock_forgets_the_failed_release(self):
        link, _, t = self._release_that_fails({"AUDIO_MGR_OP_L"})
        link.failing = frozenset()
        self.assertTrue(t.travar(rad(30)))
        self.assertFalse(t.soltura_pendente)
        self.assertTrue(t.soltar())
        link.escritas.clear()
        self.assertTrue(t.soltar())
        self.assertEqual(link.escritas, [])


class TestRegra(unittest.TestCase):
    """Regra do ESPHome (dono, 17/11): trava na palavra, solta quando acaba o primeiro pedido."""
    def setUp(self):
        self.link = Link()
        self.d = doa.Direcao()
        for t in (9.5, 9.6, 9.7):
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

    def test_disagreeing_readings_give_a_mean_but_no_direction(self):
        d = doa.Direcao()
        d.alimentar(9.5, rad(90), bruto=(rad(90), 1.0))
        d.alimentar(9.6, rad(200), bruto=(rad(200), 1.0))
        r = doa.Regra(d, doa.TravaFeixe(Link(), log=lambda m: None), ligada=lambda: True)
        self.assertIsNone(r.palavra(10.35, em=10.0))
        u = r.ultima_direcao
        self.assertIsNone(u["free_deg"])
        self.assertAlmostEqual(u["free_mean_deg"], 145.0, delta=0.1)
        self.assertLess(round(u["resultant"], 2), 0.8)
        self.assertEqual(u["window_ms"], [-1050, -350])  # the word window, relative to agora (10.35)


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
        for t in (9.5, 9.6, 9.7):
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
        for t in (9.5, 9.6, 9.7):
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

    def test_reaim_rewrites_azimuth_pair_and_logs(self):
        link, logs = Link(), []
        t = doa.TravaFeixe(link, log=logs.append, relogio=lambda: 1.0)
        t.travar(rad(140), rad(10), rad(45)); link.escritas.clear()
        self.assertTrue(t.reapontar(rad(230), polls=4))
        self.assertEqual(len(link.escritas), 1)
        self.assertEqual(link.escritas[0][0], "AEC_FIXEDBEAMSAZIMUTH_VALUES")
        self.assertAlmostEqual(link.escritas[0][1][0], rad(230)); self.assertAlmostEqual(link.escritas[0][1][1], rad(10))
        ev = [m for m in logs if isinstance(m, dict)]
        self.assertEqual(ev, [{"two_beam_reaim": {"cause": "wake_word", "from_deg": 140.0, "to_deg": 230.0, "polls": 4}}])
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


class TestLeitor(unittest.TestCase):
    class Link:
        def __init__(self, relogio, custo=0.016, az=(0, 0, 1.0, 0), e=(0, 0, 2.0, 0)):
            self.relogio, self.custo, self.az, self.e, self.lidos = relogio, custo, az, e, []
        def read_bounded(self, nome):
            self.lidos.append(nome); self.relogio[0] += self.custo
            v = self.e if nome == "AEC_SPENERGY_VALUES" else self.az
            return None if v is None else list(v)

    class Parar:
        def __init__(self, relogio, voltas): self.relogio, self.voltas, self.esperas = relogio, voltas, []
        def wait(self, s):
            self.esperas.append(s); self.relogio[0] += s; self.voltas -= 1
            return self.voltas < 0

    def _rodar(self, voltas=10, **kw):
        relogio = [0.0]; link = self.Link(relogio, **kw); parar = self.Parar(relogio, voltas); d = doa.Direcao()
        doa.ler_continuo(link, d, parar, relogio=lambda: relogio[0])
        return link, parar, d, relogio[0]

    def test_two_registers_and_a_fixed_period(self):
        link, parar, d, fim = self._rodar()
        self.assertEqual(set(link.lidos), {"AEC_SPENERGY_VALUES", "AEC_AZIMUTH_VALUES"})
        self.assertEqual(len(link.lidos), 20)
        self.assertAlmostEqual(parar.esperas[1], 0.048, places=3)
        self.assertEqual(d.medir(0, fim).n, 10)

    def test_the_first_wait_is_the_period_and_the_first_sample_is_between_the_reads(self):
        _, parar, d, _ = self._rodar()
        self.assertAlmostEqual(parar.esperas[0], doa.PERIODO_LEITURA_S, places=9)
        primeira = min(t for t, _, _ in d.leituras(0, 1.0))
        self.assertAlmostEqual(primeira, doa.PERIODO_LEITURA_S + 0.016, places=6)  # after the energy read, before azimuth

    def test_a_slow_board_never_makes_a_busy_loop(self):
        _, parar, _, _ = self._rodar(custo=0.3)
        self.assertTrue(all(abs(s - doa.PAUSA_MINIMA_S) < 1e-9 for s in parar.esperas[1:]))

    def test_no_answer_or_a_short_list_is_silence(self):
        for kw in ({"az": None}, {"e": None}, {"az": (1.0,)}, {"e": (1.0,)}):
            with self.subTest(kw=kw):
                _, _, d, fim = self._rodar(**kw)
                m = d.medir(0, fim)
                self.assertEqual((m.n, m.n_polls), (0, 10))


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

    def test_two_beam_reads_energy(self):
        from detectores import EnergiaFeixes
        link, en = self.LinkLeitura(), EnergiaFeixes()
        doa.ler_continuo(link, doa.Direcao(), self.Parar(2), relogio=lambda: 5.0, energia=en, ativo=lambda: True)
        self.assertEqual(link.limitadas, ["AEC_SPENERGY_VALUES", "AEC_AZIMUTH_VALUES"] * 2)
        self.assertEqual(en.ultimas(), ((1.0, 1.0, 2.0), 5.0))

    def test_the_free_beam_direction_needs_energy(self):
        link, livre = self.LinkLeitura(), doa.Direcao()
        doa.ler_continuo(link, livre, self.Parar(2), relogio=lambda: 5.0)
        self.assertAlmostEqual(livre.decidir(5.0), 0.3, places=6)  # two readings decide
        self.assertEqual([a for _, a, _ in livre._amostras], [0.3, 0.3])
        link.read_bounded = lambda nome: [1.0, 1.0, 0.0, 3.0] if nome == "AEC_SPENERGY_VALUES" else [0.1, 0.2, 0.3, 0.4]
        livre2 = doa.Direcao()
        doa.ler_continuo(link, livre2, self.Parar(1), relogio=lambda: 6.0)
        self.assertEqual([a for _, a, _ in livre2._amostras], [None])  # no energy on the free beam: no direction

    def test_inactive_still_feeds_the_free_beam_but_not_the_energy_meter(self):
        from detectores import EnergiaFeixes
        link, livre, en = self.LinkLeitura(), doa.Direcao(), EnergiaFeixes()
        doa.ler_continuo(link, livre, self.Parar(2), relogio=lambda: 5.0, energia=en, ativo=lambda: False)
        self.assertEqual(link.limitadas, ["AEC_SPENERGY_VALUES", "AEC_AZIMUTH_VALUES"] * 2)
        self.assertEqual([a for _, a, _ in livre._amostras], [0.3, 0.3])
        self.assertEqual(en.ultimas(), (None, None))  # a fresh EnergiaFeixes: never fed

    def test_busy_or_short_free_beam_reads_become_silence(self):
        link, livre = self.LinkLeitura(), doa.Direcao()
        link.read_bounded = lambda nome: None
        doa.ler_continuo(link, livre, self.Parar(1), relogio=lambda: 5.0)
        link.read_bounded = lambda nome: [1.0, 1.0]  # fewer than 3 beams
        doa.ler_continuo(link, livre, self.Parar(1), relogio=lambda: 5.1)
        self.assertEqual([a for _, a, _ in livre._amostras], [None, None])

    def test_wake_word_direction_excludes_the_tv_sector(self):
        d = doa.Direcao()
        for t in (9.4, 9.6, 9.8, 10.0):
            d.alimentar(t, math.radians(90))
        self.assertAlmostEqual(math.degrees(doa.direcao_da_palavra(d, 10.0, None)), 90, delta=1)
        self.assertIsNone(doa.direcao_da_palavra(d, 10.0, (math.radians(100), 0.0)))


class TestDirecaoDaPalavra(unittest.TestCase):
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


class TestMetricasDaTrava(unittest.TestCase):
    """17/12 (analysis 1.7): an unlocked conversation must not report the previous lock's duration and release."""
    def _regra(self, link, relogio):
        trava = doa.TravaFeixe(link, log=lambda m: None, relogio=relogio)
        livre = doa.Direcao()
        for t in (9.5, 9.6, 9.7):
            livre.alimentar(t, rad(45))
        return doa.Regra(livre, trava, ligada=lambda: True, dois_feixes=lambda: True), trava

    def test_unlocked_conversation_after_a_lock_has_no_lock_metrics(self):
        agora = {"t": 10.0}
        regra, trava = self._regra(Link(), lambda: agora["t"])
        self.assertIsNotNone(regra.palavra(10.0))
        agora["t"] = 25.0
        regra.conversa_fechou()
        self.assertEqual((trava.travada_desde, trava.motivo_soltura, trava.soltada_em), (10.0, "closed", 25.0))
        agora["t"] = 60.0
        self.assertIsNone(regra.palavra(60.0))  # next word: no readings in its window, so no lock
        self.assertEqual((trava.travada_desde, trava.motivo_soltura, trava.soltada_em), (None, None, None))
        regra.conversa_fechou()  # closing an unlocked conversation records nothing either
        self.assertEqual((trava.travada_desde, trava.motivo_soltura, trava.soltada_em), (None, None, None))

    def test_failed_lock_after_a_lock_has_no_lock_metrics(self):
        agora = {"t": 10.0}
        link = Link()
        regra, trava = self._regra(link, lambda: agora["t"])
        regra.palavra(10.0)
        regra.conversa_fechou()
        link.ok = False  # the next lock fails on USB
        agora["t"] = 60.0
        for t in (59.5, 59.6, 59.7):
            regra.direcao.alimentar(t, rad(45))
        self.assertIsNone(regra.palavra(60.0))
        self.assertIsNone(trava.travada_desde)
        self.assertFalse(trava.travado)

    def test_reset_never_touches_a_live_lock(self):
        trava = doa.TravaFeixe(Link(), log=lambda m: None, relogio=lambda: 10.0)
        trava.travar(rad(30))
        trava.nova_conversa()
        self.assertEqual((trava.travada_desde, trava.travado), (10.0, True))


class TestRegraFeixeLivre(unittest.TestCase):
    class Trava:
        def __init__(self): self.travas = []
        def travar(self, theta, *a): self.travas.append(math.degrees(theta) % 360); return True
        def nova_conversa(self): pass

    def _livre(self, graus, n_livre=4):
        livre = doa.Direcao()
        for i in range(n_livre):
            livre.alimentar(10.0 - 0.2 * i, None if graus is None else math.radians(graus))
        return livre

    def test_word_locks_on_the_free_beam(self):
        livre = self._livre(178)
        tr = self.Trava()
        r = doa.Regra(livre, tr, ligada=lambda: True)
        self.assertAlmostEqual(r.palavra(10.0), 178, delta=0.5)
        self.assertAlmostEqual(tr.travas[0], 178, delta=0.5)
        self.assertEqual(r.ultima_direcao["n_free"], 4)
        self.assertEqual(r.ultima_direcao["n_polls"], 4)
        self.assertAlmostEqual(r.ultima_direcao["free_deg"], 178, delta=0.5)
        self.assertNotIn("processed_deg", r.ultima_direcao)

    def test_silent_polls_count_as_polls_but_not_as_speech(self):
        livre, tr = doa.Direcao(), self.Trava()
        for t in (9.9, 9.7, 9.5, 9.3):
            livre.alimentar(t, math.radians(178))
        for t in (9.35, 9.45, 9.55):
            livre.alimentar(t, None)  # silent polls inside the same word window
        r = doa.Regra(livre, tr, ligada=lambda: True)
        self.assertAlmostEqual(r.palavra(10.0), 178, delta=0.5)
        self.assertEqual(r.ultima_direcao["n_polls"], 7)
        self.assertEqual(r.ultima_direcao["n_free"], 4)

    def test_busy_board_clears_the_log_of_the_previous_word(self):
        r = doa.Regra(self._livre(178), self.Trava(), ligada=lambda: True)
        r.palavra(10.0)
        self.assertTrue(r.ultima_direcao)
        r.ocupada = True
        self.assertIsNone(r.palavra(10.0))
        self.assertEqual(r.ultima_direcao, {})

    def test_too_few_free_samples_means_no_lock(self):
        tr = self.Trava()
        r = doa.Regra(self._livre(178, n_livre=1), tr, ligada=lambda: True)
        self.assertIsNone(r.palavra(10.0))
        self.assertEqual(tr.travas, [])
        self.assertEqual(r.ultima_decisao, "lock_failed")
        self.assertEqual(r.ultima_direcao["n_free"], 1)
        self.assertIsNone(r.ultima_direcao["free_deg"])

    def test_two_beam_word_locks_on_the_free_beam(self):
        r = doa.Regra(self._livre(120), self.Trava(), ligada=lambda: True, dois_feixes=lambda: True)
        self.assertAlmostEqual(r.palavra(10.0), 120, delta=0.5)
        self.assertEqual(r.ultima_decisao, "locked")


class TestRegistroPorLeitura(unittest.TestCase):
    """17/12: the journal keeps each poll of the decision window: [ms from the decision, free azimuth deg, energy]."""
    class Parar:
        def __init__(self, n, relogio=None, passo=0.0): self.n, self.relogio, self.passo = n, relogio, passo
        def wait(self, _):
            self.n -= 1
            if self.relogio is not None:
                self.relogio[0] += self.passo  # the next poll's time
            return self.n < 0

    class LinkRoteiro:
        """Free beam polls: (azimuth rad, energy) per poll; AEC reads in the order the reader asks for them."""
        def __init__(self, polls): self.polls, self.i = list(polls), -1
        def read(self, nome): return [1.0]
        def read_bounded(self, nome):
            if nome == "AEC_SPENERGY_VALUES":
                self.i += 1
                return [0.0, 0.0, self.polls[self.i][1], 0.0]
            return [0.0, 0.0, self.polls[self.i][0], 0.0]

    def _ler(self, polls, t0=10.0, passo=0.2):
        relogio = [t0 - passo]
        livre = doa.Direcao()
        doa.ler_continuo(self.LinkRoteiro(polls), livre, self.Parar(len(polls), relogio, passo),
                         relogio=lambda: relogio[0])
        return livre

    def test_wake_direction_lists_every_poll_with_offset_azimuth_and_energy(self):
        livre = self._ler([(rad(100), 0.04321), (rad(101), 0.0), (rad(102), 0.5), (rad(103), 1.23456)])
        r = doa.Regra(livre, doa.TravaFeixe(Link(), log=lambda m: None), ligada=lambda: True)
        r.palavra(10.6)
        self.assertEqual(r.ultima_direcao["poll_log"],
                         [[-600, 100.0, 0.0432], [-400, 101.0, 0.0], [-200, 102.0, 0.5], [0, 103.0, 1.23]])
        self.assertEqual(r.ultima_direcao["n_free"], 3)  # the zero-energy poll is listed but is not a reading

    def test_polls_outside_the_window_are_not_listed_and_nan_azimuth_is_null(self):
        livre = self._ler([(rad(10), 1.0), (float("nan"), 1.0), (rad(20), 1.0)], t0=8.0, passo=1.0)
        log = livre.polls(10.0)  # window 1.5 s: only the polls at 9.0 and 10.0
        self.assertEqual(log, [[-1000, None, 1.0], [0, 20.0, 1.0]])
        import json
        json.dumps(log, allow_nan=False)

    def test_mean_of_the_readings_is_logged_with_fewer_than_two(self):
        livre = self._ler([(rad(100), 1.0), (rad(110), 0.0)])  # one reading, one silent poll
        r = doa.Regra(livre, doa.TravaFeixe(Link(), log=lambda m: None), ligada=lambda: True)
        self.assertIsNone(r.palavra(10.4))
        self.assertIsNone(r.ultima_direcao["free_deg"])
        self.assertAlmostEqual(r.ultima_direcao["free_mean_deg"], 100.0, delta=0.1)
        self.assertEqual(r.ultima_direcao["n_free"], 1)

    def test_mean_is_null_without_readings(self):
        livre = self._ler([(rad(100), 0.0), (rad(110), 0.0)])
        r = doa.Regra(livre, doa.TravaFeixe(Link(), log=lambda m: None), ligada=lambda: True)
        r.palavra(10.2)
        self.assertIsNone(r.ultima_direcao["free_mean_deg"])
        self.assertEqual(len(r.ultima_direcao["poll_log"]), 2)

    def test_plain_buffer_logs_polls_without_energy(self):
        d = doa.Direcao()
        d.alimentar(9.8, rad(45))
        d.alimentar(10.0, None)
        self.assertEqual(d.polls(10.0), [[-200, 45.0, None], [0, None, None]])

    def test_reaim_line_carries_the_polls_of_the_window(self):
        d = doa.Direcao()
        for i, e in enumerate((1.0, 2.0, 3.0, 4.0)):
            d.alimentar(10.0 + i * 0.125, rad(230), bruto=(rad(230), e))
        log = d.polls(10.375)
        self.assertEqual(log, [[-375, 230.0, 1.0], [-250, 230.0, 2.0], [-125, 230.0, 3.0], [0, 230.0, 4.0]])
        logs = []
        t = doa.TravaFeixe(Link(), log=logs.append, relogio=lambda: 1.0)
        t.travar(rad(140), rad(10), rad(45))
        t.reapontar(rad(230), polls=4, poll_log=log)
        ev = [m for m in logs if isinstance(m, dict)][0]["two_beam_reaim"]
        self.assertEqual(ev["poll_log"], log)
        self.assertEqual(ev["polls"], 4)


class TestAprenderTv(unittest.TestCase):
    def test_aprender_tv_cleanup_uses_idle_routing_when_given(self):
        p = self.Placa()
        chamadas = []
        def ocioso():
            chamadas.append(True)
            p.write("AEC_FIXEDBEAMSONOFF", [0])
            return True
        doa.aprender_tv(p, p.agora, p.dormir, p.parar, None, ocioso=ocioso)
        self.assertEqual(chamadas, [True])
        self.assertEqual(p.escritas[-1], ("AEC_FIXEDBEAMSONOFF", [0]))
        self.assertNotIn(("AUDIO_MGR_OP_R", [7, 3]), p.escritas[-4:])

    def test_mid_conversation_release_keeps_conference_routing(self):
        link = Link()
        t = doa.TravaFeixe(link, log=lambda m: None, relogio=lambda: 100.0)
        t.travar(rad(30))
        link.escritas.clear()
        self.assertTrue(t.soltar("closed"))
        self.assertIn(("AUDIO_MGR_OP_L", [8, 0]), link.escritas)
        self.assertIn(("AEC_FIXEDBEAMSONOFF", [0]), link.escritas)

    class Placa:
        """Fake board: a clock the sleeps advance; azimuth/energy by phase; optional failure on the Nth write."""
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
            if nome == "AEC_AZIMUTH_VALUES":
                off = (int(self.t * 8) % 5 - 2) * (30 if self.espalhado else 1)
                return [0.0, 0.0, math.radians(self.az + off) % (2 * math.pi), 0.0]
            return [1.0 - abs(self.phi - self.pico) / 100, 1.0, 1.0, 0.0]

        def parar(self):
            return self.parar_na_elev is not None and self.n >= self.parar_na_elev

    def rodar(self, p, hist=None):
        return doa.aprender_tv(p, p.agora, p.dormir, p.parar, hist)

    def fim_liberado(self, p):
        self.assertEqual(p.escritas[-4:], [("AEC_FIXEDBEAMSONOFF", [0]), ("AEC_FIXEDBEAMSELEVATION_VALUES", [0.0, 0.0]),
                                           ("AUDIO_MGR_OP_R", [7, 3]), ("AUDIO_MGR_OP_L", [8, 0])])

    def test_calibration_stores_median_and_best_elevation(self):
        p = self.Placa()
        r = self.rodar(p)
        self.assertEqual((r["result"], r["elevation_deg"]), ("stored", 45))
        self.assertAlmostEqual(r["azimuth_deg"], 12, delta=1)
        self.assertGreaterEqual(r["frames"], 150)
        self.assertEqual(len(r["energy_by_elevation"]), 6)
        self.fim_liberado(p)

    def test_calibration_azimuth_near_360_stays_below_360(self):
        r = self.rodar(self.Placa(az_deg=359.97))
        self.assertEqual(r["result"], "stored")
        self.assertLess(r["azimuth_deg"], 360.0)
        self.assertEqual(r["azimuth_deg"], 0.0)

    def test_calibration_refuses_spread(self):
        r = self.rodar(self.Placa(espalhado=True))
        self.assertEqual((r["result"], r["reason"]), ("refused", "spread"))

    def test_calibration_refuses_near_caller(self):
        r = self.rodar(self.Placa(), hist=rad(40))
        self.assertEqual((r["result"], r["reason"]), ("refused", "near_caller"))
        self.assertEqual(self.rodar(self.Placa(), hist=rad(200))["result"], "stored")

    def test_calibration_refuses_too_few_frames(self):
        p = self.Placa()
        p.read_bounded = lambda nome: [0.0, 0.0, 0.0, 0.0]  # no energy on the free beam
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


def _serie(d, ini, fim, graus, energia=None, passo=0.1):
    """Polls every `passo` s from `ini` to `fim` (both inclusive) at `graus`; `energia` = the weight (None: 1.0)."""
    for k in range(round((fim - ini) / passo) + 1):
        t = round(ini + k * passo, 6)
        if energia is None:
            d.alimentar(t, rad(graus))
        else:
            d.alimentar(t, rad(graus), bruto=(rad(graus), energia))


class TestDirecaoDoTurno(unittest.TestCase):
    """Soltar (22/12): o satélite julga as leituras de uma fala contra o feixe (spec parte 4)."""

    def test_the_release_values_are_the_brief_values(self):
        self.assertEqual((doa.TURNO_JANELA_S, doa.SOLTA_MIN_LEITURAS, doa.SOLTA_SPAN_S, doa.SOLTA_GRAUS, doa.SOLTA_FRACAO),
                         (3.0, 5, 1.0, 45.0, 0.8))

    def test_two_seconds_at_270_with_the_beam_at_178_moved_by_92(self):
        d = doa.Direcao()
        _serie(d, 10.0, 12.0, 270)
        dt = doa.DirecaoDoTurno()
        dt.comecou(10.0, 1)
        dt.parou(12.0, 0.0)
        r = dt.conferir(d, 12.5, rad(178), 1, True)
        self.assertEqual(r["result"], "moved")
        self.assertAlmostEqual(r["off_deg"], 92.0, delta=0.1)
        self.assertAlmostEqual(r["to_deg"], 270.0, delta=0.1)

    def test_a_voice_32_degrees_from_the_beam_is_near(self):
        d = doa.Direcao()
        _serie(d, 10.0, 12.0, 210)
        dt = doa.DirecaoDoTurno()
        dt.comecou(10.0, 1)
        dt.parou(12.0, 0.0)
        self.assertEqual(dt.conferir(d, 12.5, rad(178), 1, True)["result"], "near")

    def test_four_readings_are_few(self):
        d = doa.Direcao()
        _serie(d, 10.0, 10.3, 270)
        dt = doa.DirecaoDoTurno()
        dt.comecou(10.0, 1)
        dt.parou(10.3, 0.0)
        self.assertEqual(dt.conferir(d, 10.5, rad(178), 1, True)["result"], "few_readings")

    def test_six_readings_in_half_a_second_are_few(self):
        d = doa.Direcao()
        _serie(d, 10.0, 10.5, 270)
        dt = doa.DirecaoDoTurno()
        dt.comecou(10.0, 1)
        dt.parou(10.5, 0.0)
        self.assertEqual(dt.conferir(d, 10.7, rad(178), 1, True)["result"], "few_readings")

    def test_half_at_270_and_half_at_178_with_the_same_energy_is_scattered(self):
        d = doa.Direcao()
        _serie(d, 10.0, 10.5, 270)  # 6 readings
        _serie(d, 10.6, 11.1, 178)  # 6 readings, the same energy
        dt = doa.DirecaoDoTurno()
        dt.comecou(10.0, 1)
        dt.parou(11.1, 0.0)
        self.assertEqual(dt.conferir(d, 11.2, rad(178), 1, True)["result"], "scattered")

    def test_seventy_percent_far_with_energy_and_thirty_percent_near_is_mixed(self):
        d = doa.Direcao()
        _serie(d, 10.0, 10.9, 270, energia=1.0)  # 10 readings, strong
        _serie(d, 11.0, 11.3, 178, energia=0.1)  # 4 readings, weak: 10 of 14 are far (71 %)
        dt = doa.DirecaoDoTurno()
        dt.comecou(10.0, 1)
        dt.parou(11.3, 0.0)
        r = dt.conferir(d, 11.4, rad(178), 1, True)
        self.assertEqual(r["result"], "mixed")
        self.assertEqual(r["far"], 0.71)

    def test_only_the_last_three_seconds_of_a_long_turn_count(self):
        d = doa.Direcao()
        _serie(d, 10.0, 12.9, 178)  # the first 3 s at the beam
        _serie(d, 13.0, 16.0, 270)  # the last 3 s at 270
        dt = doa.DirecaoDoTurno()
        dt.comecou(10.0, 1)
        dt.parou(16.0, 0.0)
        self.assertEqual(dt.conferir(d, 16.2, rad(178), 1, True)["result"], "moved")

    def test_across_zero_degrees_is_near(self):
        d = doa.Direcao()
        _serie(d, 10.0, 12.0, 20)
        dt = doa.DirecaoDoTurno()
        dt.comecou(10.0, 1)
        dt.parou(12.0, 0.0)
        self.assertEqual(dt.conferir(d, 12.5, rad(350), 1, True)["result"], "near")

    def test_the_turn_two_closed_is_judged_while_turn_three_is_open(self):
        d = doa.Direcao()
        _serie(d, 10.0, 12.0, 270)  # turn 2
        _serie(d, 12.5, 13.0, 100)  # turn 3, open
        dt = doa.DirecaoDoTurno()
        dt.comecou(10.0, 2)
        dt.parou(12.0, 0.0)
        dt.comecou(12.5, 3)
        r = dt.conferir(d, 13.0, rad(178), 2, False)
        self.assertEqual((r["turn_id"], r["result"]), (2, "moved"))
        self.assertAlmostEqual(r["to_deg"], 270.0, delta=0.1)

    def test_open_turn_that_already_ended_is_judged_when_it_closes(self):
        d = doa.Direcao()
        _serie(d, 10.0, 12.0, 270)
        dt = doa.DirecaoDoTurno()
        dt.comecou(10.0, 2)
        self.assertIsNone(dt.conferir(d, 12.0, rad(178), 2, True))
        self.assertEqual(dt.pendente, 2)
        dt.parou(12.0, 0.0)
        r = dt.conferir(d, 12.0, rad(178), 2, True)
        self.assertEqual(r["result"], "moved")
        self.assertIsNone(dt.pendente)

    def test_few_readings_on_an_open_turn_stay_pending_until_another_call(self):
        d = doa.Direcao()
        _serie(d, 10.0, 10.3, 270)
        dt = doa.DirecaoDoTurno()
        dt.comecou(10.0, 2)
        self.assertEqual(dt.conferir(d, 10.3, rad(178), 2, False)["result"], "few_readings")
        self.assertEqual(dt.pendente, 2)
        self.assertIsNone(dt.conferir(d, 10.3, rad(178), 9, False))  # another call clears it
        self.assertIsNone(dt.pendente)

    def test_an_unknown_turn_is_none(self):
        d = doa.Direcao()
        _serie(d, 10.0, 12.0, 270)
        dt = doa.DirecaoDoTurno()
        dt.comecou(10.0, 1)
        dt.parou(12.0, 0.0)
        self.assertIsNone(dt.conferir(d, 12.0, rad(178), 7, True))

    def test_a_pause_of_two_seconds_at_the_end_does_not_count(self):
        d = doa.Direcao()
        _serie(d, 10.0, 12.0, 178)  # her beam's voice
        _serie(d, 12.1, 14.0, 100)  # the TV, in the pause
        dt = doa.DirecaoDoTurno()
        dt.comecou(10.0, 1)
        dt.parou(14.0, 2.0)  # the turn ends at 12.0
        self.assertEqual(dt.conferir(d, 14.0, rad(178), 1, True)["result"], "near")

    def test_a_second_start_with_the_same_id_keeps_the_first(self):
        d = doa.Direcao()
        _serie(d, 10.0, 11.0, 270)  # from the first start; a reset start at 11.0 would keep one reading
        dt = doa.DirecaoDoTurno()
        dt.comecou(10.0, 1)
        dt.comecou(11.0, 1)
        dt.parou(12.0, 0.0)
        self.assertEqual(dt.conferir(d, 12.0, rad(178), 1, True)["result"], "moved")

    def test_zerar_forgets_every_turn(self):
        d = doa.Direcao()
        _serie(d, 10.0, 12.0, 270)
        dt = doa.DirecaoDoTurno()
        dt.comecou(10.0, 1)
        dt.parou(12.0, 0.0)
        dt.zerar()
        self.assertIsNone(dt.conferir(d, 12.0, rad(178), 1, True))
        self.assertIsNone(dt.pendente)

    def test_the_result_has_the_fields_of_the_journal(self):
        d = doa.Direcao()
        _serie(d, 10.0, 12.0, 270, passo=0.05)  # 41 polls in the window: the log keeps the last 40
        dt = doa.DirecaoDoTurno()
        dt.comecou(10.0, 1)
        dt.parou(12.0, 0.0)
        r = dt.conferir(d, 12.0, rad(178), 1, True)
        self.assertEqual(set(r), {"turn_id", "result", "to_deg", "off_deg", "resultant", "n", "span_ms", "far", "poll_log"})
        self.assertEqual(r["n"], 41)
        self.assertEqual(r["span_ms"], 2000)
        self.assertEqual(r["far"], 1.0)
        self.assertEqual(len(r["poll_log"]), 40)
        self.assertEqual(r["poll_log"][-1], [0, 270.0, None])
