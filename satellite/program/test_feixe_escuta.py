"""Ciclo de vida do feixe de escuta (spec tv-proof, Tarefa 9). python3 -m unittest -q test_feixe_escuta"""
import unittest

import feixe_escuta

T0 = 1000.0


def _aprendido(theta):
    return {"theta_deg": theta, "samples": 12, "by_beam": {"auto": 12, "listen": 0},
            "sectors": [0] * 12, "second_cluster_deg": None}


def _feed(f, taxa, atraso_s, start, seconds, vivo=True):
    """One health sample per second for `seconds` (both ends included), like the program does."""
    events = []
    for i in range(int(seconds) + 1):
        events += f.saude(taxa, atraso_s, vivo, start + i)
    return events


def _pronto(agora=T0):
    f = feixe_escuta.FeixeEscuta(relogio=lambda: agora)
    f.aprendeu(_aprendido(178.0), agora)
    f.quer_ligado(agora)  # o programa liga o feixe no tick seguinte ao aprendizado
    return f


class TestAprendizado(unittest.TestCase):
    def test_off_until_direction_learned(self):
        f = feixe_escuta.FeixeEscuta(relogio=lambda: T0)
        self.assertFalse(f.quer_ligado(T0))
        self.assertEqual(f.motivo_desligado, "no_direction")
        self.assertEqual(f.aprendeu(_aprendido(None), T0), [])
        self.assertFalse(f.quer_ligado(T0))
        f.aprendeu(_aprendido(178.0), T0)
        self.assertTrue(f.quer_ligado(T0))
        self.assertIsNone(f.motivo_desligado)

    def test_first_learn_emits_learned_once(self):
        f = feixe_escuta.FeixeEscuta(relogio=lambda: T0)
        ev = f.aprendeu(_aprendido(178.0), T0)
        self.assertEqual(ev, [{"aviso": "listen_beam_learned", "deg": 178.0, "t": T0}])
        self.assertEqual(set(ev[0]), {"aviso", "deg", "t"})
        self.assertEqual(f.aprendeu(_aprendido(178.5), T0 + 1), [])

    def test_move_over_20_emits_moved(self):
        f = _pronto()
        self.assertEqual(f.aprendeu(_aprendido(195.0), T0 + 1), [])
        ev = f.aprendeu(_aprendido(220.0), T0 + 2)
        self.assertEqual(ev, [{"aviso": "listen_beam_moved", "from_deg": 178.0, "to_deg": 220.0, "t": T0 + 2}])
        self.assertEqual(set(ev[0]), {"aviso", "from_deg", "to_deg", "t"})
        self.assertEqual(f.theta_deg, 220.0)

    def test_a_drift_in_small_steps_is_announced(self):
        f = _pronto()  # told: 178
        events = []
        for i, deg in enumerate((185.0, 195.0, 205.0), 1):
            events += f.aprendeu(_aprendido(deg), T0 + i)
        self.assertEqual(events, [{"aviso": "listen_beam_moved", "from_deg": 178.0, "to_deg": 205.0, "t": T0 + 3}])

    def test_losing_the_direction_keeps_the_announced_one(self):
        f = _pronto()
        f.aprendeu(_aprendido(None), T0 + 1)
        self.assertIsNone(f.theta_deg)
        self.assertEqual(f.announced_deg, 178.0)
        self.assertFalse(f.quer_ligado(T0 + 2))
        self.assertEqual(f.aprendeu(_aprendido(180.0), T0 + 3), [])
        self.assertEqual(f.theta_deg, 180.0)

    def test_new_direction_after_losing_it_is_moved_from_the_announced_one(self):
        f = _pronto()
        f.aprendeu(_aprendido(None), T0 + 1)
        ev = f.aprendeu(_aprendido(90.0), T0 + 2)
        self.assertEqual(ev, [{"aviso": "listen_beam_moved", "from_deg": 178.0, "to_deg": 90.0, "t": T0 + 2}])
        self.assertEqual(f.announced_deg, 90.0)

    def test_announced_before_restart_is_silent_for_the_same_direction(self):
        f = feixe_escuta.FeixeEscuta(relogio=lambda: T0, announced_deg=178.0)
        self.assertEqual(f.aprendeu(_aprendido(185.0), T0), [])
        self.assertEqual(f.theta_deg, 185.0)
        self.assertEqual(f.announced_deg, 178.0)

    def test_announced_before_restart_and_far_direction_is_moved(self):
        f = feixe_escuta.FeixeEscuta(relogio=lambda: T0, announced_deg=178.0)
        ev = f.aprendeu(_aprendido(220.0), T0)
        self.assertEqual(ev, [{"aviso": "listen_beam_moved", "from_deg": 178.0, "to_deg": 220.0, "t": T0}])
        self.assertEqual(f.announced_deg, 220.0)

    def test_nothing_announced_gives_learned_and_remembers_it(self):
        f = feixe_escuta.FeixeEscuta(relogio=lambda: T0)
        self.assertIsNone(f.announced_deg)
        f.aprendeu(_aprendido(None), T0)
        self.assertIsNone(f.announced_deg)
        f.aprendeu(_aprendido(178.0), T0)
        self.assertEqual(f.announced_deg, 178.0)


class TestGuarda(unittest.TestCase):
    def test_guard_trips_on_sustained_rate_and_retries_after_600s(self):
        f = _pronto()
        _feed(f, 0.97, 0.1, T0 + 100, 14)
        self.assertIsNone(f.retentar_em)
        f.saude(0.97, 0.1, True, T0 + 115)
        self.assertEqual(f.retentar_em, T0 + 715)
        self.assertFalse(f.ligado)
        self.assertFalse(f.quer_ligado(T0 + 714))
        self.assertEqual(f.motivo_desligado, "overload_rate")
        self.assertTrue(f.quer_ligado(T0 + 715))
        self.assertTrue(f.ligado)

    def test_queue_delay_trips_only_after_5s(self):
        f = _pronto()
        _feed(f, 1.0, 1.5, T0 + 1, 4)
        self.assertIsNone(f.retentar_em)
        f.saude(1.0, 1.5, True, T0 + 6)
        self.assertEqual(f.motivo_desligado, "overload_queue")
        self.assertEqual(f.retentar_em, T0 + 606)

    def test_rate_at_threshold_and_delay_at_limit_are_healthy(self):
        f = _pronto()
        _feed(f, 0.98, 1.0, T0 + 1, 60)
        self.assertIsNone(f.retentar_em)

    def test_good_sample_restarts_the_queue_count(self):
        f = _pronto()
        _feed(f, 1.0, 1.5, T0, 4)
        f.saude(1.0, 0.2, True, T0 + 5)
        _feed(f, 1.0, 1.5, T0 + 6, 4)
        self.assertIsNone(f.retentar_em)

    def test_good_or_missing_rate_restarts_the_rate_count(self):
        for interruption in (1.0, None):
            f = _pronto()
            _feed(f, 0.5, 0.0, T0, 14)
            f.saude(interruption, 0.0, True, T0 + 15)
            _feed(f, 0.5, 0.0, T0 + 16, 14)
            self.assertIsNone(f.retentar_em, interruption)

    def test_each_reason_counts_on_its_own(self):
        f = _pronto()
        _feed(f, 0.5, 1.5, T0, 5)  # both bad: the queue gets there first
        self.assertEqual(f.motivo_desligado, "overload_queue")

    def test_rate_wins_over_queue_when_both_are_due(self):
        f = _pronto()
        _feed(f, 0.5, 0.0, T0, 9)
        _feed(f, 0.5, 1.5, T0 + 10, 5)
        self.assertEqual(f.motivo_desligado, "overload_rate")

    def test_dead_worker_trips_at_once(self):
        f = _pronto()
        f.saude(None, 0.0, False, T0 + 5)
        self.assertEqual(f.motivo_desligado, "worker_dead")
        self.assertFalse(f.quer_ligado(T0 + 6))

    def test_guard_does_not_extend_while_active(self):
        f = _pronto()
        f.saude(None, 0.0, False, T0 + 100)
        _feed(f, 0.5, 1.5, T0 + 101, 100)
        f.saude(None, 0.0, False, T0 + 300)
        self.assertEqual(f.retentar_em, T0 + 700)
        self.assertTrue(f.quer_ligado(T0 + 700))

    def test_counts_start_again_after_a_pause(self):
        f = _pronto()
        _feed(f, 1.0, 1.5, T0, 5)
        _feed(f, 1.0, 1.5, T0 + 6, 598)  # still bad during the whole pause (retry_at = T0 + 605)
        self.assertEqual(f.retentar_em, T0 + 605)
        _feed(f, 1.0, 1.5, T0 + 605, 4)
        self.assertTrue(f.quer_ligado(T0 + 609))
        f.saude(1.0, 1.5, True, T0 + 610)
        self.assertEqual(f.retentar_em, T0 + 1210)

    def test_switching_the_beam_off_restarts_the_counts(self):
        f = _pronto()
        _feed(f, 1.0, 1.5, T0, 4)
        f.configurar(False)
        f.configurar(True)
        f.saude(1.0, 1.5, True, T0 + 500)
        self.assertIsNone(f.retentar_em)


def _pause(f, agora):
    """One pause at `agora` (a dead worker pauses at once), then the program's next tick."""
    events = f.saude(None, 0.0, False, agora)
    f.quer_ligado(agora)
    return events


class TestPauseLogAndNotice(unittest.TestCase):
    def test_every_pause_and_return_is_a_journal_record(self):
        f = _pronto()
        self.assertEqual(_pause(f, T0), [])
        self.assertEqual(f.drain_journal(), [{"listen_beam_pause": "worker_dead", "retry_at": T0 + 600}])
        self.assertEqual(f.drain_journal(), [])
        f.quer_ligado(T0 + 600)
        self.assertEqual(f.drain_journal(), [{"listen_beam_resume": "worker_dead"}])
        f.quer_ligado(T0 + 601)
        self.assertEqual(f.drain_journal(), [])

    def test_return_is_logged_when_the_beam_can_actually_come_back(self):
        f = _pronto()
        _pause(f, T0)
        f.drain_journal()
        f.conversa(True)
        f.quer_ligado(T0 + 600)
        self.assertEqual(f.drain_journal(), [])
        f.conversa(False)
        f.quer_ligado(T0 + 650)
        self.assertEqual(f.drain_journal(), [{"listen_beam_resume": "worker_dead"}])

    def test_third_pause_in_an_hour_is_one_notice(self):
        f = _pronto()
        self.assertEqual(_pause(f, T0), [])
        self.assertEqual(_pause(f, T0 + 700), [])
        self.assertEqual(_pause(f, T0 + 1400), [{"aviso": "listen_beam_guard", "state": "off",
                                                 "reason": "worker_dead", "retry_at": T0 + 2000, "pauses": 3}])

    def test_quiet_for_an_hour_after_the_notice_then_counts_the_window(self):
        f = _pronto()
        for t in (0, 700, 1400):
            _pause(f, T0 + t)
        for t in (2100, 2800, 3500, 4200, 4900):
            self.assertEqual(_pause(f, T0 + t), [], t)
        [ev] = _pause(f, T0 + 5600)
        self.assertEqual(ev["pauses"], 6)  # 2100, 2800, 3500, 4200, 4900, 5600

    def test_pauses_older_than_an_hour_do_not_count(self):
        f = _pronto()
        for t in (0, 1900, 3800, 5700, 7600):
            self.assertEqual(_pause(f, T0 + t), [], t)

    def test_pause_without_the_beam_on_also_counts(self):
        f = _pronto()
        f.conversa(True)
        _pause(f, T0)
        _pause(f, T0 + 700)
        self.assertEqual(len(_pause(f, T0 + 1400)), 1)


class TestRelogio(unittest.TestCase):
    def test_default_clock_is_wall_time_and_retry_at_is_epoch(self):
        import time
        f = feixe_escuta.FeixeEscuta()
        agora = f.relogio()
        self.assertLess(abs(agora - time.time()), 5.0)
        f.aprendeu(_aprendido(178.0), agora)
        f.quer_ligado(agora)
        f.saude(None, 0.0, False, agora)
        [record] = f.drain_journal()
        self.assertLess(abs(record["retry_at"] - (time.time() + 600)), 5.0)


class TestConversaEConfig(unittest.TestCase):
    def test_a_conversation_during_a_pause_keeps_the_reason_of_the_pause(self):
        f = _pronto()
        f.saude(None, 0.0, False, T0)  # dead worker: paused
        f.conversa(True)
        self.assertFalse(f.quer_ligado(T0 + 1))
        f.conversa(False)
        self.assertFalse(f.quer_ligado(T0 + 2))
        self.assertEqual(f.motivo_desligado, "worker_dead")

    def test_conversation_turns_it_off_without_notice(self):
        f = _pronto()
        f.conversa(True)
        self.assertFalse(f.quer_ligado(T0 + 1))
        self.assertEqual(f.motivo_desligado, "conversation")
        self.assertEqual(f.drain_journal(), [])
        f.conversa(False)
        self.assertTrue(f.quer_ligado(T0 + 2))
        self.assertEqual(f.drain_journal(), [])

    def test_config_off_wins(self):
        f = _pronto()
        f.configurar(False)
        self.assertFalse(f.quer_ligado(T0 + 1))
        self.assertEqual(f.motivo_desligado, "config_off")
        f.saude(None, 0.0, False, T0 + 2)
        self.assertFalse(f.quer_ligado(T0 + 10000))
        self.assertEqual(f.motivo_desligado, "config_off")
        f.configurar(True)
        self.assertTrue(f.quer_ligado(T0 + 10000))


if __name__ == "__main__":
    unittest.main()
