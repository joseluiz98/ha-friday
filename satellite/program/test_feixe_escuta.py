"""Ciclo de vida do feixe de escuta (spec tv-proof, Tarefa 9). python3 -m unittest -q test_feixe_escuta"""
import unittest

import feixe_escuta

T0 = 1000.0


def _aprendido(theta):
    return {"theta_deg": theta, "samples": 12, "by_beam": {"auto": 12, "listen": 0},
            "sectors": [0] * 12, "second_cluster_deg": None}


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
        self.assertEqual(ev, [{"aviso": "listen_beam_moved", "from_deg": 195.0, "to_deg": 220.0, "t": T0 + 2}])
        self.assertEqual(set(ev[0]), {"aviso", "from_deg", "to_deg", "t"})
        self.assertEqual(f.theta_deg, 220.0)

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
    def test_guard_trips_on_rate_and_retries_after_600s(self):
        f = _pronto()
        self.assertTrue(f.quer_ligado(T0))
        ev = f.saude(0.97, 0.1, True, T0 + 100)
        self.assertEqual(ev, [{"aviso": "listen_beam_guard", "state": "off",
                               "reason": "overload_rate", "retry_at": T0 + 700}])
        self.assertEqual(set(ev[0]), {"aviso", "state", "reason", "retry_at"})
        self.assertFalse(f.ligado)
        self.assertFalse(f.quer_ligado(T0 + 699))
        self.assertEqual(f.motivo_desligado, "overload_rate")
        self.assertTrue(f.quer_ligado(T0 + 700))
        self.assertTrue(f.ligado)
        on = f.drenar_avisos()
        self.assertEqual(on, [{"aviso": "listen_beam_guard", "state": "on"}])
        self.assertEqual(set(on[0]), {"aviso", "state"})
        self.assertEqual(f.drenar_avisos(), [])

    def test_rate_at_threshold_is_healthy(self):
        f = _pronto()
        self.assertEqual(f.saude(0.98, 0.0, True, T0 + 1), [])
        self.assertTrue(f.quer_ligado(T0 + 1))

    def test_none_rate_does_not_trip(self):
        f = _pronto()
        self.assertEqual(f.saude(None, 0.0, True, T0 + 1), [])
        self.assertTrue(f.quer_ligado(T0 + 1))

    def test_queue_lag_trips_with_overload_queue(self):
        f = _pronto()
        ev = f.saude(1.0, 1.5, True, T0 + 1)
        self.assertEqual(ev[0]["reason"], "overload_queue")
        self.assertEqual(f.motivo_desligado, "overload_queue")

    def test_dead_worker_trips_guard(self):
        f = _pronto()
        ev = f.saude(None, 0.0, False, T0 + 5)
        self.assertEqual(ev[0]["reason"], "worker_dead")
        self.assertEqual(f.motivo_desligado, "worker_dead")
        self.assertFalse(f.quer_ligado(T0 + 6))

    def test_guard_does_not_extend_while_active(self):
        f = _pronto()
        f.saude(0.5, 0.0, True, T0 + 100)
        self.assertEqual(f.saude(0.5, 0.0, True, T0 + 200), [])
        self.assertTrue(f.quer_ligado(T0 + 700))


class TestRelogio(unittest.TestCase):
    def test_default_clock_is_wall_time_and_retry_at_is_epoch(self):
        import time
        f = feixe_escuta.FeixeEscuta()
        agora = f.relogio()
        self.assertLess(abs(agora - time.time()), 5.0)
        f.aprendeu(_aprendido(178.0), agora)
        f.quer_ligado(agora)
        ev = f.saude(0.5, 0.0, True, agora)
        self.assertEqual(ev[0]["state"], "off")
        self.assertLess(abs(ev[0]["retry_at"] - (time.time() + 600)), 5.0)


class TestConversaEConfig(unittest.TestCase):
    def test_conversation_turns_it_off_without_notice(self):
        f = _pronto()
        f.conversa(True)
        self.assertFalse(f.quer_ligado(T0 + 1))
        self.assertEqual(f.motivo_desligado, "conversation")
        self.assertEqual(f.drenar_avisos(), [])
        f.conversa(False)
        self.assertTrue(f.quer_ligado(T0 + 2))
        self.assertEqual(f.drenar_avisos(), [])

    def test_config_off_wins(self):
        f = _pronto()
        f.configurar(False)
        self.assertFalse(f.quer_ligado(T0 + 1))
        self.assertEqual(f.motivo_desligado, "config_off")
        f.saude(0.5, 0.0, True, T0 + 2)
        self.assertFalse(f.quer_ligado(T0 + 10000))
        self.assertEqual(f.motivo_desligado, "config_off")
        f.configurar(True)
        self.assertTrue(f.quer_ligado(T0 + 10000))


if __name__ == "__main__":
    unittest.main()
