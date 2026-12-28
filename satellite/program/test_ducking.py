"""cd /homeassistant/tools/satelite/programa && python3 -m unittest test_ducking -v"""
import unittest
from ducking import MusicDucker, should_duck


class Fake:
    def __init__(self):
        self.escritas = []

    def __call__(self, p):
        self.escritas.append(p)


def tiques(d, ativo, ini, fim, passo=0.1):
    t = ini
    while t <= fim + 1e-9:
        d.update(ativo, t)
        t += passo


class TestDucker(unittest.TestCase):
    def setUp(self):
        self.w = Fake()
        self.d = MusicDucker(self.w)

    def test_start_restores_full_volume(self):
        self.d.start(0)
        self.assertEqual(self.w.escritas[-1], 100)

    def test_ducks_down_with_ramp(self):
        self.d.start(0)
        n0 = len(self.w.escritas)
        for t in (1.0, 1.15, 1.3):
            self.d.update(True, t)
        novas = self.w.escritas[n0:]
        self.assertEqual(novas[-1], 15)
        self.assertEqual(novas, sorted(novas, reverse=True))
        self.assertTrue(all(p >= 15 for p in novas))
        self.assertGreater(len(novas), 1)  # rampa, não salto

    def test_stays_ducked_while_active(self):
        self.d.start(0)
        tiques(self.d, True, 1.0, 1.5)
        n = len(self.w.escritas)
        tiques(self.d, True, 1.6, 10.0)
        self.assertEqual(len(self.w.escritas), n)

    def test_restores_after_restore_s(self):
        self.d.start(0)
        tiques(self.d, True, 1.0, 5.0)
        self.d.update(False, 5.5)
        self.assertEqual(self.w.escritas[-1], 15)
        tiques(self.d, False, 5.6, 5.9)
        self.assertEqual(self.w.escritas[-1], 15)  # ainda dentro de restore_s (1,0 s)
        tiques(self.d, False, 6.0, 6.35, 0.05)
        self.assertEqual(self.w.escritas[-1], 100)

    def test_reactivation_cancels_restore(self):
        self.d.start(0)
        tiques(self.d, True, 1.0, 5.0)
        n = len(self.w.escritas)
        self.d.update(False, 5.0)
        tiques(self.d, False, 5.1, 5.5)
        self.d.update(True, 5.6)
        tiques(self.d, True, 5.7, 8.0)
        self.assertEqual(self.w.escritas[n:], [])

    def test_writes_only_on_change(self):
        self.d.start(0)
        tiques(self.d, False, 0.1, 5.0)
        self.assertEqual(len(self.w.escritas), 1)

    def test_writer_error_does_not_raise(self):
        logs = []

        def ruim(p):
            if p != 100:
                raise RuntimeError("amixer")
        d = MusicDucker(ruim, log=logs.append)
        d.start(0)
        d.update(True, 1.0)
        d.update(True, 1.3)
        self.assertTrue(any("music_duck_error" in str(l) for l in logs))

    def test_should_duck(self):
        self.assertTrue(should_duck("ouvindo", None, 10.0))
        self.assertTrue(should_duck("alarme", None, 10.0))
        self.assertTrue(should_duck("parada", 9.8, 10.0))
        self.assertFalse(should_duck("parada", None, 10.0))
        self.assertFalse(should_duck("parada", 9.0, 10.0))

    def test_the_music_comes_back_while_she_looks_for_a_long_answer(self):
        self.assertFalse(should_duck("aguardando", None, 10.0, quiet_wait=True))
        self.assertFalse(should_duck("aguardando", 9.0, 10.0, quiet_wait=True))
        self.assertTrue(should_duck("aguardando", 9.8, 10.0, quiet_wait=True))  # a sound of the satellite
        self.assertTrue(should_duck("aguardando", None, 10.0))

    def test_percent_hot_change(self):
        self.d.start(0)
        self.d.duck_percent = 5
        tiques(self.d, True, 1.0, 2.0)
        self.assertEqual(self.w.escritas[-1], 5)


class FakeFalha:
    """Escritor que falha enquanto `falhando` e guarda o que o mixer realmente ficou (o que se ouve)."""
    def __init__(self):
        self.falhando, self.mixer, self.tentativas = False, None, 0

    def __call__(self, p):
        self.tentativas += 1
        if self.falhando:
            raise RuntimeError("amixer")
        self.mixer = p


class TestEscritaFalha(unittest.TestCase):
    def test_failed_restore_is_retried_while_idle(self):
        w = FakeFalha()
        d = MusicDucker(w, log=lambda *_: None)
        d.start(0)
        tiques(d, True, 1.0, 3.0)
        self.assertEqual(w.mixer, 15)
        w.falhando = True  # o amixer falha justo na restauração
        tiques(d, False, 3.05, 6.0, 0.05)
        self.assertEqual(w.mixer, 15)
        w.falhando = False  # volta a funcionar e ninguém fala: a música tem que voltar sozinha
        tiques(d, False, 6.05, 12.0, 0.05)
        self.assertEqual(w.mixer, 100)

    def test_failed_duck_is_retried_while_still_speaking(self):
        w = FakeFalha()
        d = MusicDucker(w, log=lambda *_: None)
        d.start(0)
        w.falhando = True
        tiques(d, True, 1.0, 3.0, 0.05)
        self.assertEqual(w.mixer, 100)
        w.falhando = False
        tiques(d, True, 3.05, 6.0, 0.05)
        self.assertEqual(w.mixer, 15)

    def test_failed_start_write_is_retried(self):
        w = FakeFalha()
        w.falhando = True
        d = MusicDucker(w, log=lambda *_: None)
        d.start(0)
        w.falhando = False
        tiques(d, False, 0.05, 5.0, 0.05)
        self.assertEqual(w.mixer, 100)

    def test_failed_ramp_end_is_retried(self):
        w = FakeFalha()
        d = MusicDucker(w, log=lambda *_: None)
        d.start(0)
        d.ramp_to(10, 2, 10.0)
        tiques(d, False, 10.0, 11.5, 0.05)
        w.falhando = True
        tiques(d, False, 11.55, 12.5, 0.05)
        w.falhando = False
        tiques(d, False, 12.55, 20.0, 0.05)
        self.assertEqual(w.mixer, 100)

    def test_persistent_failure_is_throttled_not_every_tick(self):
        w, logs = FakeFalha(), []
        d = MusicDucker(w, log=logs.append)
        d.start(0)
        w.falhando = True
        w.tentativas = 0
        tiques(d, True, 1.0, 11.0, 0.05)  # 10 s a 20 ticks/s
        self.assertLessEqual(w.tentativas, 15)
        self.assertGreaterEqual(w.tentativas, 3)  # insiste, mas devagar
        self.assertLessEqual(len(logs), 3)  # e não enche o log


class TestDuckingDesligado(unittest.TestCase):
    """Chave `ducking` desligada = `music_duck_percent` 0 = a música não é tocada (nunca vai a 0% = mudo)."""
    def test_zero_percent_never_touches_music(self):
        w = Fake()
        d = MusicDucker(w, duck_percent=0)
        d.start(0)
        n = len(w.escritas)
        tiques(d, True, 1.0, 5.0)
        tiques(d, False, 5.1, 8.0)
        self.assertEqual(w.escritas[n:], [])
        self.assertTrue(all(p == 100 for p in w.escritas))

    def test_switched_off_while_ducked_restores(self):
        w = Fake()
        d = MusicDucker(w)
        d.start(0)
        tiques(d, True, 1.0, 3.0)
        self.assertEqual(w.escritas[-1], 15)
        d.duck_percent = 0  # a chave foi desligada com ela falando
        tiques(d, True, 3.05, 6.0, 0.05)
        self.assertEqual(w.escritas[-1], 100)
        self.assertNotIn(0, w.escritas)

    def test_switched_off_the_music_does_not_wait_for_restore_s(self):
        w = Fake()
        d = MusicDucker(w, restore_s=10.0)
        d.start(0)
        tiques(d, True, 1.0, 3.0)
        d.duck_percent = 0
        tiques(d, True, 3.05, 3.5, 0.05)
        self.assertEqual(w.escritas[-1], 100)

    def test_a_stop_right_after_the_switch_off_restores_the_music(self):
        w = Fake()
        d = MusicDucker(w)
        d.start(0)
        tiques(d, True, 1.0, 3.0)
        d.duck_percent = 0
        d.shutdown()
        self.assertEqual(w.escritas[-1], 100)

    def test_switched_on_again_ducks(self):
        w = Fake()
        d = MusicDucker(w, duck_percent=0)
        d.start(0)
        tiques(d, True, 1.0, 3.0)
        d.duck_percent = 15
        tiques(d, True, 3.05, 5.0, 0.05)
        self.assertEqual(w.escritas[-1], 15)

    def test_speech_during_alarm_ramp_does_not_cancel_ramp_when_off(self):
        w = Fake()
        d = MusicDucker(w, duck_percent=0)
        d.start(0)
        d.ramp_to(10, 20, 100.0)
        tiques(d, False, 100.0, 105.0, 0.1)
        tiques(d, True, 105.1, 106.0, 0.1)
        self.assertGreaterEqual(w.escritas[-1], 10)
        tiques(d, False, 106.1, 121.0, 0.1)
        self.assertEqual(w.escritas[-1], 100)
        self.assertEqual(w.escritas[1:], sorted(w.escritas[1:]))


class TestShutdown(unittest.TestCase):
    """18/12 (owner): a clean exit while the music is lowered leaves the softvol `Music` at the lowered level until
    the next boot. `shutdown` restores it to full, best effort."""
    def test_restores_full_music_when_ducked(self):
        w = Fake()
        d = MusicDucker(w)
        d.start(0)
        tiques(d, True, 1.0, 3.0)
        self.assertEqual(w.escritas[-1], 15)
        d.shutdown()
        self.assertEqual(w.escritas[-1], 100)

    def test_restores_full_music_in_the_middle_of_the_alarm_ramp(self):
        w = Fake()
        d = MusicDucker(w)
        d.start(0)
        d.ramp_to(10, 20, 100.0)
        tiques(d, False, 100.0, 105.0, 0.1)
        self.assertLess(w.escritas[-1], 100)
        d.shutdown()
        self.assertEqual(w.escritas[-1], 100)

    def test_ducking_off_does_not_touch_the_music(self):
        w = Fake()
        d = MusicDucker(w, duck_percent=0)
        d.start(0)
        n = len(w.escritas)
        tiques(d, True, 1.0, 3.0)
        d.shutdown()
        self.assertEqual(w.escritas[n:], [])

    def test_a_negative_level_counts_as_off(self):
        w = Fake()
        d = MusicDucker(w, duck_percent=-5)
        d.start(0)
        n = len(w.escritas)
        d.shutdown()
        self.assertEqual(w.escritas[n:], [])

    def test_music_already_full_is_not_written_again(self):
        w = Fake()
        d = MusicDucker(w)
        d.start(0)
        n = len(w.escritas)
        d.shutdown()
        self.assertEqual(w.escritas[n:], [])

    def test_a_failed_restore_is_logged_once_and_never_raises(self):
        class Falha(Fake):
            falhar = False

            def __call__(self, p):
                if self.falhar:
                    raise OSError("amixer: busy")
                super().__call__(p)
        w, logs = Falha(), []
        d = MusicDucker(w, log=logs.append)
        d.start(0)
        tiques(d, True, 1.0, 3.0)
        w.falhar = True
        d.shutdown()  # must not raise, must not retry in a loop
        d.shutdown()
        erros = [l for l in logs if "music_restore_error" in l]
        self.assertEqual(len(erros), 1)
        self.assertEqual(w.escritas[-1], 15)

    def test_nothing_lowers_the_music_after_shutdown(self):
        w = Fake()
        d = MusicDucker(w)
        d.start(0)
        tiques(d, True, 1.0, 3.0)
        d.shutdown()
        n = len(w.escritas)
        tiques(d, True, 3.1, 6.0)  # the duck thread is still ticking while the program exits
        d.ramp_to(10, 5, 7.0)
        self.assertEqual(w.escritas[n:], [])
        self.assertEqual(w.escritas[-1], 100)


class TestRampaMusica(unittest.TestCase):
    """Alarme crescente com música: o `Music` sobe de 10% a 100% em alarm_ramp_s (spec §11)."""
    def test_ramp_to_rises_monotonically_to_full(self):
        w = Fake()
        d = MusicDucker(w)
        d.start(0)
        d.ramp_to(10, 30, 100.0)
        tiques(d, False, 100.0, 131.0, 0.5)
        sobe = w.escritas[1:]
        self.assertEqual(sobe, sorted(sobe))
        self.assertEqual(sobe[0], 10)
        self.assertEqual(sobe[-1], 100)

    def test_ramp_ignores_residual_output_ducking_at_start(self):
        w = Fake()
        d = MusicDucker(w)
        d.start(0)
        d.ramp_to(10, 20, 100.0)
        tiques(d, True, 100.0, 100.5, 0.05)  # o fim da campainha ainda conta como saída do programa
        tiques(d, False, 100.55, 110.0, 0.05)
        self.assertTrue(40 <= w.escritas[-1] <= 70, w.escritas[-1])  # meio da subida de 20 s, não restaurado em 1 s
        tiques(d, False, 110.05, 121.0, 0.05)
        depois = w.escritas[1:]
        self.assertEqual(depois, sorted(depois))
        self.assertEqual(w.escritas[-1], 100)

    def test_speech_during_ramp_ducks_normally(self):
        w = Fake()
        d = MusicDucker(w)
        d.start(0)
        d.ramp_to(10, 60, 100.0)
        tiques(d, False, 100.0, 110.0, 0.1)
        tiques(d, True, 110.1, 112.0, 0.1)  # alguém fala bem depois do início
        self.assertEqual(w.escritas[-1], 15)


if __name__ == "__main__":
    unittest.main()


class TestSendspinStatus(unittest.TestCase):
    def test_sendspin_playing(self):
        from ducking import sendspin_playing
        self.assertIs(sendspin_playing("name: X\nstate: playing\nstream: active\n"), True)
        self.assertIs(sendspin_playing("  state: playing  \n"), True)
        self.assertIs(sendspin_playing("state: paused"), False)
        self.assertIs(sendspin_playing(""), False)
        self.assertIs(sendspin_playing("state: playing-ish"), False)
