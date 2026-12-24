"""Anel de LEDs: estados -> aparência, dois drivers (spec 2026-11-05 §11–§12).
cd /homeassistant/tools/satelite/programa && python3 -m unittest test_ring -v"""
import unittest
from unittest import mock

import ring


class Falso:
    """Transporte falso: grava (nome, valores)."""
    def __init__(self, falha=False):
        self.chamadas, self.falha = [], falha

    def write(self, nome, valores):
        if self.falha:
            raise OSError("usb")
        self.chamadas.append((nome, list(valores)))


class Jabra:
    def __init__(self):
        self.nomes, self.mudos = [], []

    def mostrar(self, nome, mudo=False):
        self.nomes.append(nome)
        self.mudos.append(mudo)


def W(nome, *v):
    return (nome, list(v))


class TimerFalso:
    def __init__(self, atraso, fn, lista):
        self.atraso, self.fn, self.cancelado, self.iniciado = atraso, fn, False, False
        lista.append(self)

    def start(self): self.iniciado = True
    def cancel(self): self.cancelado = True


class TestXvf(unittest.TestCase):
    def setUp(self):
        # 17/11: estes testes descrevem a composição com a geometria de fábrica (LED 0 = 0°, mudo só no LED 0);
        # a calibração da bancada tem teste próprio em test_xvf_link.TestRingCalibration
        for nome, valor in (("LED_OFFSET", 0), ("MUTE_LEDS", (0,))):
            p = mock.patch.object(ring, nome, valor); p.start(); self.addCleanup(p.stop)
        self.t = Falso()
        self.timers = []
        self.r = ring.Xvf3800Ring(self.t, timer_factory=lambda a, f: TimerFalso(a, f, self.timers))

    def mostrar(self, estado, direcao=None):
        self.t.chamadas.clear()
        self.r.show(estado, direcao)
        return self.t.chamadas

    def test_off(self):
        self.assertEqual(self.mostrar("off"), [W("LED_EFFECT", 0)])

    def test_listen_sem_direcao_usa_doa_do_firmware(self):
        self.assertEqual(self.mostrar("listen"), [W("LED_DOA_COLOR", 0x000010, 0x0000FF), W("LED_EFFECT", 4)])

    def test_speak(self):
        self.assertEqual(self.mostrar("speak"), [W("LED_COLOR", 0x0000FF), W("LED_EFFECT", 3)])

    def test_think_spins_like_the_echo(self):  # 18/11 (dono, visto no MK2): anel passando, 3/4 de volta por segundo
        base, cab = 0x0000B2, 0x008CB2
        meio, cauda = ring.escalar(0x00C8FF, 0.4), ring.escalar(0x00C8FF, 0.15)
        q0 = [cab] + [base] * 9 + [cauda, meio]
        self.assertEqual(self.mostrar("think"), [W("LED_RING_COLOR", *q0), W("LED_EFFECT", 5)])
        passo = self.timers[-1]
        self.assertAlmostEqual(passo.atraso, 1 / 9)
        self.t.chamadas.clear()
        passo.fn()
        self.assertEqual(self.t.chamadas, [W("LED_RING_COLOR", meio, cab, *[base] * 9, cauda)])  # só o quadro, sem efeito
        self.assertAlmostEqual(self.timers[-1].atraso, 1 / 9)
        proximo = self.timers[-1]
        self.mostrar("listen")
        self.assertTrue(proximo.cancelado)
        self.t.chamadas.clear()
        proximo.fn()  # um passo velho depois do cancelamento não desenha nada
        self.assertEqual(self.t.chamadas, [])

    def test_respirando(self):
        casos = {"alarm": (ring.COR_ALARME, ring.SPEED_FAST),
                 "setup": (ring.COR_SISTEMA, ring.SPEED_SLOW), "updating": (ring.COR_SISTEMA, ring.SPEED_UPDATING)}
        for estado, (cor, vel) in casos.items():
            with self.subTest(estado):
                self.assertEqual(self.mostrar(estado), [W("LED_COLOR", cor), W("LED_SPEED", vel),
                                                        W("LED_BRIGHTNESS", ring.BRIGHTNESS), W("LED_EFFECT", 1)])

    def test_system_orange_is_dimmed_and_distinct_from_alarm(self):
        # 23/11 (dono): update e setup em laranja fraco; instalando pulsa mais rápido, mas não como o alarme
        self.assertEqual(ring.COR_SISTEMA, ring.escalar(0xFF8000, ring.COR_SISTEMA_FATOR))
        self.assertLess(ring.COR_SISTEMA_FATOR, 1)
        self.assertTrue(ring.SPEED_SLOW < ring.SPEED_UPDATING < ring.SPEED_FAST)

    def test_xvf_pending_color(self):
        self.assertEqual(self.mostrar("update_pending"),
                         [W("LED_COLOR", ring.COR_SISTEMA), W("LED_SPEED", ring.SPEED_SLOW),
                          W("LED_BRIGHTNESS", ring.BRIGHTNESS), W("LED_EFFECT", 1)])

    def test_pending_replaces_off_only(self):
        self.r.set_pending(True)
        pendente = self.mostrar("update_pending")
        self.r.show("off")
        self.assertEqual(self.mostrar("listen"), [W("LED_DOA_COLOR", 0x000010, 0x0000FF), W("LED_EFFECT", 4)])
        self.assertEqual(self.mostrar("off"), pendente)

    def test_pending_does_not_hide_other_states(self):
        self.r.set_pending(True)
        self.assertEqual(self.mostrar("speak"), [W("LED_COLOR", 0x0000FF), W("LED_EFFECT", 3)])
        self.assertEqual(self.mostrar("alarm")[-1], W("LED_EFFECT", 1))
        self.assertEqual(self.mostrar("muted"), [W("LED_COLOR", 0xFF0000), W("LED_EFFECT", 3)])

    def test_set_pending_redraws_when_idle(self):
        self.r.show("off")
        self.t.chamadas.clear()
        self.r.set_pending(True)
        self.assertEqual(self.t.chamadas[-1], W("LED_EFFECT", 1))
        self.assertEqual(self.t.chamadas[0], W("LED_COLOR", ring.COR_SISTEMA))
        self.t.chamadas.clear()
        self.r.set_pending(False)
        self.assertEqual(self.t.chamadas, [W("LED_EFFECT", 0)])

    def test_set_pending_leaves_a_busy_ring_alone(self):
        self.r.show("speak")
        self.t.chamadas.clear()
        self.r.set_pending(True)
        self.assertEqual(self.t.chamadas, [])
        self.assertEqual(self.mostrar("off")[0], W("LED_COLOR", ring.COR_SISTEMA))

    def test_set_pending_before_any_show_draws_nothing(self):
        self.r.set_pending(True)
        self.assertEqual(self.t.chamadas, [])

    def test_muted_fica_ate_mudar(self):
        self.r.show("muted")
        self.assertEqual(self.timers, [])

    def test_muted(self):
        self.assertEqual(self.mostrar("muted"), [W("LED_COLOR", 0xFF0000), W("LED_EFFECT", 3)])

    def test_estado_invalido(self):
        with self.assertRaises(ValueError):
            self.r.show("xyz")

    def test_cache_mesmo_estado_uma_escrita(self):
        self.r.show("speak")
        self.t.chamadas.clear()
        self.r.show("speak")
        self.assertEqual(self.t.chamadas, [])
        self.r.show("off")
        self.assertEqual(len(self.t.chamadas), 1)

    def test_reapply_reenvia_o_ultimo(self):
        self.r.show("muted")
        self.t.chamadas.clear()
        self.r.reapply()
        self.assertEqual(self.t.chamadas, [W("LED_COLOR", 0xFF0000), W("LED_EFFECT", 3)])

    def test_reapply_sem_estado_nao_faz_nada(self):
        self.r.reapply()
        self.assertEqual(self.t.chamadas, [])

    def test_close_apaga(self):
        self.r.show("speak")
        self.t.chamadas.clear()
        self.r.close()
        self.assertEqual(self.t.chamadas, [W("LED_EFFECT", 0)])

    def test_listen_com_direcao_desenha_o_anel(self):
        c = self.mostrar("listen", 0)
        self.assertEqual([x[0] for x in c], ["LED_RING_COLOR", "LED_EFFECT"])
        quadro = c[0][1]
        self.assertEqual(len(quadro), 12)
        self.assertEqual(c[1], W("LED_EFFECT", 5))
        self.assertEqual(quadro[0], 0x0000FF)           # o ponteiro (offset 0, sentido +1)
        self.assertEqual(quadro[1], quadro[11])         # vizinhos mais fracos
        self.assertEqual(quadro[6], 0x000010)           # longe: cor de base
        self.assertEqual(self.mostrar("listen", 0), [])  # quadro igual: não reenvia
        quadro2 = self.mostrar("listen", 180)[0][1]
        self.assertEqual(quadro2[6], 0x0000FF)

    def test_falha_de_usb_nao_levanta_e_reaplica_depois(self):
        self.t.falha = True
        self.r.show("speak")  # não levanta
        self.t.falha = False
        self.t.chamadas.clear()
        self.r.show("speak")  # o cache não guardou a falha: escreve de novo
        self.assertEqual(len(self.t.chamadas), 2)

    PULSE = [W("LED_COLOR", 0xCC0000), W("LED_SPEED", ring.SPEED_SLOW), W("LED_BRIGHTNESS", ring.BRIGHTNESS),
             W("LED_EFFECT", 1)]
    LOW = [W("LED_COLOR", 0x400000), W("LED_EFFECT", 3)]

    def fire(self, timer):
        self.t.chamadas.clear()
        timer.fn()
        return self.t.chamadas

    def test_persistent_error_pulses_every_30s_at_20_percent(self):
        self.r.show_maestro("off")
        self.t.chamadas.clear()
        self.r.set_server_down(True)
        self.assertEqual(self.t.chamadas, self.PULSE)
        self.assertEqual(self.timers[-1].atraso, 2.0)
        self.assertEqual(self.fire(self.timers[-1]), self.LOW)
        self.assertEqual(self.timers[-1].atraso, 30.0)
        self.assertEqual(self.fire(self.timers[-1]), self.PULSE)

    def test_network_error_draws_like_the_server_fault(self):
        self.r.show_maestro("net_error")
        self.assertEqual(self.t.chamadas, self.PULSE)

    def test_transient_pulses_once_then_stays_low(self):
        self.r.show_maestro("off")
        self.t.chamadas.clear()
        self.r.flash_error()
        self.assertEqual(self.t.chamadas, self.PULSE)
        [pulse_end] = [t for t in self.timers if t.atraso == 2.0 and not t.cancelado]
        before = len(self.timers)
        self.assertEqual(self.fire(pulse_end), self.LOW)
        self.assertEqual(len(self.timers), before)

    def test_leaving_the_error_cancels_the_cycle(self):
        self.r.set_server_down(True)
        self.r.show_maestro("off")
        pulse_end = self.timers[-1]
        self.r.show_maestro("listen")
        self.assertTrue(pulse_end.cancelado)
        self.assertEqual(self.fire(pulse_end), [])

    def test_muted_error_is_static(self):
        self.r.set_muted(True)
        self.r.show_maestro("off")
        self.t.chamadas.clear()
        self.r.set_server_down(True)
        self.assertEqual(set(self.t.chamadas[0][1][1:]), {0x400000})
        self.assertEqual(self.timers, [])

    def test_preview_shows_the_full_cycle(self):
        for state in ("error", "net_error"):
            with self.subTest(state):
                self.t.chamadas.clear()
                self.r.preview(state)
                self.assertEqual(self.t.chamadas, self.PULSE)
                self.assertEqual(self.fire(self.timers[-1]), self.LOW)
                self.r.preview(None)

    def test_redrawing_the_same_error_keeps_the_timers(self):  # o maestro repete a luz: nada se reescreve
        self.r.set_server_down(True)
        self.r.show_maestro("off")
        pulso = self.timers[-1]
        self.t.chamadas.clear()
        self.r.show_maestro("off")
        self.assertEqual(self.t.chamadas, [])
        self.assertFalse(pulso.cancelado)
        self.assertEqual(self.fire(pulso), self.LOW)

    def test_dnd_pulse_is_80_percent_of_the_dnd_colour(self):
        self.assertEqual(ring.escalar(0x8000FF, ring.PULSE_PEAK), 0x6600CC)
        self.r.preview("dnd")
        self.assertEqual(self.t.chamadas[0], W("LED_COLOR", 0x6600CC))


class TestJabra(unittest.TestCase):
    def test_nomes_de_hoje(self):
        j = Jabra()
        r = ring.JabraRing(j, timer_factory=lambda a, f: TimerFalso(a, f, []))  # `error` não arma um timer de verdade
        for estado in ("off", "listen", "speak", "think", "dnd", "alarm", "setup", "updating", "error", "muted"):
            r.show(estado, 90)
        # o `error` é momentâneo (não substitui o pedido de fora): o `updating` ainda pedido tem prioridade sobre ele
        self.assertEqual(j.nomes, ["parada", "ouvindo", "cerebro", "cerebro", "nao_perturbe", "alarme", "cerebro",
                                   "cerebro", "cerebro", "parada"])  # M4: speak (recado, mic fechado) = luz do cérebro

    def test_delivery_light_from_the_maestro(self):  # M4
        self.assertEqual(ring.ESTADO_DO_MAESTRO["falando"], "speak")
        j = Jabra()
        ring.JabraRing(j).show_maestro(ring.ESTADO_DO_MAESTRO["falando"])
        self.assertEqual(j.nomes, ["cerebro"])

    def test_responding_is_cyan_breathing_on_xvf_and_listening_on_jabra(self):  # 18/11: luz da Echo enquanto ela fala
        self.assertEqual(ring.ESTADO_DO_MAESTRO["respondendo"], "respond")
        t = Falso()
        ring.Xvf3800Ring(t).show_maestro("respond")
        self.assertEqual(t.chamadas, [W("LED_COLOR", 0x008CB2), W("LED_SPEED", ring.SPEED_RESPOND),
                                      W("LED_BRIGHTNESS", ring.BRIGHTNESS), W("LED_EFFECT", 1)])
        j = Jabra()
        ring.JabraRing(j).show_maestro("respond")
        self.assertEqual(j.nomes, ["ouvindo"])

    def test_update_pending_is_a_known_state(self):
        self.assertEqual(ring.ESTADOS[-1], "update_pending")
        self.assertFalse(ring.NullRing().pendente)

    def test_jabra_pending_uses_the_setup_light(self):
        # o Jabra não tem amarelo: update_pending desenha o mesmo que setup
        j = Jabra()
        r = ring.JabraRing(j)
        r.show("update_pending")
        r.show("setup")
        self.assertEqual(j.nomes, ["cerebro", "cerebro"])

    def test_jabra_pending_replaces_off_only(self):
        j = Jabra()
        r = ring.JabraRing(j)
        r.show("off")
        r.set_pending(True)
        r.show("off")
        r.show("listen")
        r.show("off")
        r.set_pending(False)
        self.assertEqual(j.nomes, ["parada", "cerebro", "cerebro", "ouvindo", "cerebro", "parada"])

    def test_net_error_on_jabra_uses_alarme(self):
        j = Jabra()
        ring.JabraRing(j).show("net_error")
        self.assertEqual(j.nomes, ["alarme"])

    def test_maestro_light_maps_to_net_error(self):
        self.assertEqual(ring.ESTADO_DO_MAESTRO["rede_esgotada"], "net_error")
        j = Jabra()
        ring.JabraRing(j).show(ring.ESTADO_DO_MAESTRO["rede_esgotada"])
        self.assertEqual(j.nomes, ["alarme"])

    def test_sem_cache_repete(self):
        j = Jabra()
        r = ring.JabraRing(j)
        r.show("listen")
        r.show("listen")
        self.assertEqual(j.nomes, ["ouvindo", "ouvindo"])

    def test_nomes_do_maestro_ida_e_volta(self):
        j = Jabra()
        r = ring.JabraRing(j)
        for nome in ("parada", "ouvindo", "cerebro", "nao_perturbe", "alarme"):
            r.show(ring.ESTADO_DO_MAESTRO[nome])
        self.assertEqual(j.nomes, ["parada", "ouvindo", "cerebro", "nao_perturbe", "alarme"])


class TestDeteccao(unittest.TestCase):
    def test_detect_ring(self):
        vistos = []

        def com(**kw):
            vistos.append(kw)
            return object()
        self.assertEqual(ring.detect_ring(com), "xvf3800")
        self.assertEqual(vistos, [{"idVendor": 0x2886, "idProduct": 0x001A}])
        self.assertEqual(ring.detect_ring(lambda **kw: None), "jabra")

    def test_detect_ring_erro_do_usb_vira_jabra(self):
        def quebra(**kw):
            raise RuntimeError("sem libusb")
        self.assertEqual(ring.detect_ring(quebra), "jabra")

    def test_make_ring_xvf(self):
        r = ring.make_ring(lambda: Jabra(), xvf_factory=lambda: Falso(), usb_find=lambda **kw: object(), log=lambda *a: None)
        self.assertIsInstance(r, ring.Xvf3800Ring)

    def test_make_ring_jabra(self):
        r = ring.make_ring(lambda: Jabra(), usb_find=lambda **kw: None, log=lambda *a: None)
        self.assertIsInstance(r, ring.JabraRing)

    def test_make_ring_xvf_quebra_cai_no_jabra(self):
        def ruim():
            raise PermissionError("sem permissão")
        logs = []
        r = ring.make_ring(lambda: Jabra(), xvf_factory=ruim, usb_find=lambda **kw: object(), log=logs.append)
        self.assertIsInstance(r, ring.JabraRing)
        self.assertTrue(logs)

    def test_make_ring_sem_nada_vira_nullring(self):
        def sem():
            raise RuntimeError("sem Jabra")

        def ruim():
            raise PermissionError("x")
        r = ring.make_ring(sem, xvf_factory=ruim, usb_find=lambda **kw: object(), log=lambda *a: None)
        self.assertIsInstance(r, ring.NullRing)
        r.show("speak")
        r.reapply()
        r.close()
        r2 = ring.make_ring(sem, usb_find=lambda **kw: None, log=lambda *a: None)
        self.assertIsInstance(r2, ring.NullRing)


class TestContagem(unittest.TestCase):
    def test_tempo(self):
        c = ring.Contagem()
        self.assertIsNone(c.tique(0))
        c.iniciar(100, 9, 10)
        self.assertIsNone(c.tique(105))  # ainda na frase
        self.assertEqual(c.tique(109), 1.0)
        self.assertAlmostEqual(c.tique(114), 0.5)
        self.assertEqual(c.tique(119), 0.0)
        self.assertIsNone(c.tique(120))
        c.iniciar(0, 0, 10)
        self.assertTrue(c.cancelar())
        self.assertFalse(c.cancelar())
        self.assertIsNone(c.tique(1))

    def test_jabra_desce_os_leds_de_volume_sem_repetir(self):
        pos = []
        r = ring.JabraRing(object(), pos.append)
        for f in (1.0, 0.99, 0.5, 0.0):
            r.countdown(f)
        self.assertEqual(pos, [11, 6, 0])
        r.reapply()
        r.countdown(0.0)
        self.assertEqual(pos, [11, 6, 0, 0])
        ring.JabraRing(object()).countdown(0.5)  # sem mixer: nada acontece

    def test_xvf_acende_um_arco_laranja_e_volta_ao_estado(self):
        escritas = []
        t = type("T", (), {"write": lambda self, n, v: escritas.append((n, v))})()
        r = ring.Xvf3800Ring(t)
        r.show("setup")
        escritas.clear()
        r.countdown(0.5); r.countdown(0.49)
        self.assertEqual(escritas, [("LED_RING_COLOR", [ring.COR_CONTAGEM] * 6 + [0] * 6), ("LED_EFFECT", [5])])
        escritas.clear()
        r.reapply()
        self.assertEqual(escritas[-1], ("LED_EFFECT", [1]))


if __name__ == "__main__":
    unittest.main()


# ---- v0.3.7: uma lista de prioridade + indicador de mudo (spec 2026-11-16-ring-state-priority)
BASES = [s for s in ring.PRIORIDADE if s != "off"]


class TestRingState(unittest.TestCase):
    def test_prioridade(self):
        self.assertEqual(ring.PRIORIDADE, ("alarm", "updating", "error", "setup", "speak", "respond", "listen", "think",
                                           "net_error", "dnd", "update_pending", "off"))

    def test_priority_table(self):
        for i, a in enumerate(BASES):
            for b in BASES:
                if a == "update_pending" or b == "update_pending" or "error" in (a, b):  # o erro momentâneo não é camada
                    continue
                with self.subTest(a=a, b=b):
                    s = ring.RingState()
                    s.set_layer("maestro", a)
                    s.set_layer("externo", b)
                    esperado = a if ring.PRIORIDADE.index(a) <= ring.PRIORIDADE.index(b) else b
                    self.assertEqual(s.resolve(), (esperado, False))

    def test_mute_shows_over_every_base(self):
        for base in ring.PRIORIDADE:
            with self.subTest(base):
                s = ring.RingState()
                if base == "update_pending":
                    s.set_pending(True)
                elif base == "error":
                    s.set_transient(True)
                else:
                    s.set_layer("maestro", base)
                s.set_muted(True)
                self.assertEqual(s.resolve(), (base, True))

    def test_pending_only_below_everything(self):
        s = ring.RingState()
        s.set_pending(True)
        s.set_layer("maestro", "dnd")
        self.assertEqual(s.resolve()[0], "dnd")
        s.set_layer("maestro", "off")
        self.assertEqual(s.resolve()[0], "update_pending")

    def test_off_clears_a_layer(self):
        s = ring.RingState()
        s.set_layer("externo", "updating")
        s.set_layer("externo", "off")
        self.assertEqual(s.resolve(), ("off", False))


class TestComposicaoJabra(unittest.TestCase):
    def test_order_does_not_matter(self):
        ultimos = []
        for ordem in (("dnd", "mudo"), ("mudo", "dnd")):
            j = Jabra()
            r = ring.JabraRing(j)
            for passo in ordem:
                r.show_maestro("dnd") if passo == "dnd" else r.set_muted(True)
            ultimos.append((j.nomes[-1], j.mudos[-1]))
        self.assertEqual(ultimos, [("nao_perturbe", True), ("nao_perturbe", True)])

    def test_jabra_report_carries_mute_bit_while_muted(self):
        j = Jabra()
        r = ring.JabraRing(j)
        r.set_muted(True)
        r.show_maestro("dnd")
        r.show_maestro("listen")  # uma luz nova nunca tira o mudo (Review Focus 2)
        self.assertEqual(j.mudos[-2:], [True, True])
        r.set_muted(False)
        self.assertEqual((j.nomes[-1], j.mudos[-1]), ("ouvindo", False))

    def test_external_and_maestro_layers_compose(self):
        j = Jabra()
        r = ring.JabraRing(j)
        r.show_maestro("listen")
        r.show("updating")
        self.assertEqual(j.nomes[-1], "cerebro")  # updating > listen
        r.show("off")
        self.assertEqual(j.nomes[-1], "ouvindo")


class TestComposicaoXvf(unittest.TestCase):
    def setUp(self):
        # 17/11: estes testes descrevem a composição com a geometria de fábrica (LED 0 = 0°, mudo só no LED 0);
        # a calibração da bancada tem teste próprio em test_xvf_link.TestRingCalibration
        for nome, valor in (("LED_OFFSET", 0), ("MUTE_LEDS", (0,))):
            p = mock.patch.object(ring, nome, valor); p.start(); self.addCleanup(p.stop)
        self.t = Falso()
        self.timers = []
        self.r = ring.Xvf3800Ring(self.t, timer_factory=lambda a, f: TimerFalso(a, f, self.timers))

    def test_xvf_mute_frame(self):
        self.r.show_maestro("think")
        self.t.chamadas.clear()
        self.r.set_muted(True)
        quadro = self.t.chamadas[0]
        self.assertEqual(quadro[0], "LED_RING_COLOR")
        self.assertEqual(quadro[1][0], 0xFF0000)
        self.assertEqual(set(quadro[1][1:]), {0x0000B2})  # 18/11: a base do anel do pensando, parada
        self.assertEqual(self.t.chamadas[-1], W("LED_EFFECT", 5))

    def test_xvf_mute_over_dnd_keeps_dnd_low(self):  # M9: mudo + não perturbe não fica mais forte que o DND sozinho
        self.r.show_maestro("dnd")
        self.t.chamadas.clear()
        self.r.set_muted(True)
        quadro = self.t.chamadas[0]
        self.assertEqual(set(quadro[1][1:]), {ring.escalar(0x8000FF, ring.DND_LOW)})

    def test_xvf_mute_over_off_lights_only_the_mute_leds(self):
        self.r.show_maestro("off")
        self.t.chamadas.clear()
        self.r.set_muted(True)
        self.assertEqual(self.t.chamadas[0][1], [0xFF0000] + [0] * 11)

    def test_xvf_dnd_low_then_pulse(self):
        self.r.show_maestro("dnd")
        baixa = ring.escalar(0x8000FF, ring.DND_LOW)
        self.assertEqual(self.t.chamadas, [W("LED_COLOR", baixa), W("LED_EFFECT", 3)])
        pulso = self.timers[-1]
        self.assertEqual(pulso.atraso, ring.DND_PULSE_EVERY_S)
        self.t.chamadas.clear()
        pulso.fn()
        self.assertEqual(self.t.chamadas, [W("LED_COLOR", 0x6600CC), W("LED_SPEED", ring.SPEED_SLOW),
                                           W("LED_BRIGHTNESS", ring.BRIGHTNESS), W("LED_EFFECT", 1)])
        volta = self.timers[-1]
        self.assertEqual(volta.atraso, ring.DND_PULSE_S)
        self.t.chamadas.clear()
        volta.fn()
        self.assertEqual(self.t.chamadas, [W("LED_COLOR", baixa), W("LED_EFFECT", 3)])
        proximo = self.timers[-1]
        self.r.show_maestro("listen")
        self.assertTrue(proximo.cancelado)

    def test_alarm_is_purple_at_40_percent_and_pulses_faster_than_dnd(self):  # 24/11 (dono): laranja é só do sistema
        self.assertEqual(ring.COR_ALARME, ring.escalar(0x8000FF, 0.4))
        self.assertEqual(ring._XVF["alarm"][1], ring.COR_ALARME)
        self.assertGreater(ring._XVF["alarm"][2], ring._XVF["dnd"][2])
        self.assertNotEqual(ring._XVF["alarm"][1], ring.COR_SISTEMA)
        self.assertEqual(ring._XVF["dnd"][1], 0x8000FF)  # o não perturbe segue como estava (25% fixo + respiro)

    def test_dnd_values(self):
        self.assertEqual((ring.DND_LOW, ring.DND_PULSE_EVERY_S, ring.DND_PULSE_S), (0.25, 30.0, 2.0))
        self.assertEqual(ring.escalar(0x8000FF, 0.15), 0x130026)  # a escala em si
        self.assertEqual(ring.PULSE_PEAK, 0.8)

    def test_preview_is_unitary_and_off_returns_to_the_composition(self):
        self.r.set_muted(True)
        self.r.show_maestro("dnd")
        self.t.chamadas.clear()
        self.r.preview("speak")
        self.assertEqual(self.t.chamadas, [W("LED_COLOR", 0x0000FF), W("LED_EFFECT", 3)])
        self.r.preview(None)
        self.assertEqual(self.t.chamadas[-1], W("LED_EFFECT", 5))  # de volta: dnd com o mudo por cima


class TestRevisaoFinalRing(unittest.TestCase):
    def setUp(self):
        self.t = Falso()
        self.timers = []
        self.r = ring.Xvf3800Ring(self.t, timer_factory=lambda a, f: TimerFalso(a, f, self.timers))

    def test_a_maestro_light_ends_an_interrupted_preview(self):  # I2
        self.r.preview("update_pending")
        self.r.show_maestro("listen")
        self.assertEqual(self.t.chamadas[-1], W("LED_EFFECT", 4))
        self.r.set_muted(True)
        self.assertEqual(self.t.chamadas[-1], W("LED_EFFECT", 5))

    def test_a_stale_dnd_timer_does_nothing(self):  # M1
        self.r.show_maestro("dnd")
        velho = self.timers[-1]
        self.r.show_maestro("listen")
        self.r.show_maestro("dnd")
        novo = self.timers[-1]
        self.t.chamadas.clear()
        velho.fn()  # callback atrasado do timer cancelado
        self.assertEqual(self.t.chamadas, [])
        novo.fn()
        self.assertEqual(self.t.chamadas[-1], W("LED_EFFECT", 1))

class TestErrorClasses(unittest.TestCase):
    """The same timing on both boards (spec 2026-12-01): only the writes differ."""
    def make(self):
        timers = []
        factory = lambda a, f: TimerFalso(a, f, timers)
        j = Jabra()
        return (ring.Xvf3800Ring(Falso(), timer_factory=factory), ring.JabraRing(j, timer_factory=factory),
                ring.NullRing(timer_factory=factory)), j, timers

    def transient_timers(self, timers):
        return [t for t in timers if t.atraso == ring.ERROR_TRANSIENT_S and not t.cancelado]

    def test_values(self):
        self.assertEqual((ring.ERROR_TRANSIENT_S, ring.ERROR_LOW, ring.PULSE_PEAK, ring.ERROR_PULSE_S,
                          ring.ERROR_PULSE_EVERY_S, ring.COR_ERRO), (5.0, 0.25, 0.8, 2.0, 30.0, 0xFF0000))
        self.assertEqual(ring.ESTADOS_DE_FORA, ("off", "setup", "updating"))

    def test_transient_lasts_5s_on_every_board(self):
        for i in range(3):
            drivers, _, timers = self.make()
            r = drivers[i]
            r.show_maestro("dnd")
            r.flash_error()
            self.assertEqual(r._estado.resolve()[0], "error")
            [t] = self.transient_timers(timers)
            t.fn()
            self.assertEqual(r._estado.resolve()[0], "dnd")

    def test_a_transient_over_a_server_fault_falls_back_to_net_error(self):
        for i in range(3):
            drivers, _, timers = self.make()
            r = drivers[i]
            r.show_maestro("off")
            r.set_server_down(True)
            r.flash_error()
            self.assertEqual(r._estado.resolve()[0], "error")
            [t] = self.transient_timers(timers)
            t.fn()
            self.assertEqual(r._estado.resolve()[0], "net_error")
            r.set_server_down(False)
            self.assertEqual(r._estado.resolve()[0], "off")

    def test_two_causes_need_both_off(self):  # spec 2026-12-23 §12: server down and a System OTA that left it sick
        for i in range(3):
            for first, second in (("set_server_down", "set_system_error"), ("set_system_error", "set_server_down")):
                drivers, _, _ = self.make()
                r = drivers[i]
                r.show_maestro("off")
                getattr(r, first)(True)
                getattr(r, second)(True)
                getattr(r, first)(False)
                self.assertEqual(r._estado.resolve()[0], "net_error")
                getattr(r, second)(False)
                self.assertEqual(r._estado.resolve()[0], "off")

    def test_a_repeated_system_error_message_does_not_restart_the_light(self):
        for state in ("alarm", "update_pending", "dnd", "think"):
            t = Falso()
            r = ring.Xvf3800Ring(t, timer_factory=lambda a, f: TimerFalso(a, f, []))
            r.show_maestro(state)
            t.chamadas.clear()
            r.set_system_error(False)
            self.assertEqual(t.chamadas, [], state)

    def test_redraw_writes_the_frame_again(self):
        """friday-error-light wrote to the board behind our back: an equal frame must be sent again."""
        for state in ("alarm", "update_pending", "dnd"):
            t = Falso()
            r = ring.Xvf3800Ring(t, timer_factory=lambda a, f: TimerFalso(a, f, []))
            r.redraw()
            self.assertEqual(t.chamadas, [])  # nothing before the first light
            r.show_maestro(state)
            frame = list(t.chamadas)
            t.chamadas.clear()
            r.redraw()
            self.assertEqual(t.chamadas, frame, state)
        j = Jabra()
        r = ring.JabraRing(j, timer_factory=lambda a, f: TimerFalso(a, f, []))
        r.show_maestro("alarm")
        r.redraw()
        self.assertEqual(len(j.nomes), 2)
        self.assertEqual(j.nomes[0], j.nomes[1])

    def test_outside_off_keeps_the_light_of_the_conversation_and_of_the_alarm(self):
        for state in ("alarm", "listen", "speak"):
            drivers, _, _ = self.make()
            for r in drivers:
                r.show_maestro(state)
                r.show("updating")
                r.show("off")
                self.assertEqual(r._estado.resolve()[0], state)

    def test_xvf_pulses_again_when_net_error_comes_back_after_a_transient(self):
        timers, t = [], Falso()
        r = ring.Xvf3800Ring(t, timer_factory=lambda a, f: TimerFalso(a, f, timers))
        r.show_maestro("off")
        r.set_server_down(True)
        r.flash_error()
        [tr] = [x for x in timers if x.atraso == ring.ERROR_TRANSIENT_S and not x.cancelado]
        t.chamadas.clear()
        tr.fn()
        self.assertIn(W("LED_COLOR", 0xCC0000), t.chamadas)  # the pulse colour, as in TestXvf PULSE

    def test_server_fault_has_no_timer_and_survives_external_off(self):
        for i in range(3):
            drivers, _, timers = self.make()
            r = drivers[i]
            r.show("updating")
            r.set_server_down(True)
            self.assertEqual(r._estado.resolve()[0], "updating")
            r.show("off")
            self.assertEqual(r._estado.resolve()[0], "net_error")
            self.assertEqual(self.transient_timers(timers), [])
            r.show("updating")
            r.set_server_down(False)
            self.assertEqual(r._estado.resolve()[0], "updating")

    def test_server_fault_sits_below_conversation_and_above_dnd(self):
        r = self.make()[0][2]
        r.set_server_down(True)
        r.show_maestro("listen")
        self.assertEqual(r._estado.resolve()[0], "listen")
        r.show_maestro("dnd")
        self.assertEqual(r._estado.resolve()[0], "net_error")

    def test_jabra_writes(self):
        (_, r, _), j, timers = self.make()
        r.show_maestro("off")
        r.flash_error()
        self.assertEqual(j.nomes[-1], "alarme")
        self.transient_timers(timers)[0].fn()
        self.assertEqual(j.nomes[-1], "parada")
        r.set_server_down(True)
        self.assertEqual(j.nomes[-1], "alarme")
        r.set_server_down(False)
        self.assertEqual(j.nomes[-1], "parada")

    def test_legacy_show_error_is_transient(self):
        (_, r, _), _, timers = self.make()
        r.show("error")
        self.assertEqual(len(self.transient_timers(timers)), 1)

    def test_second_beep_restarts_and_the_old_timer_is_ignored(self):
        (_, r, _), _, timers = self.make()
        r.flash_error()
        old = self.transient_timers(timers)[0]
        r.flash_error()
        self.assertTrue(old.cancelado)
        old.fn()
        self.assertEqual(r._estado.resolve()[0], "error")

    def test_new_lights_do_not_end_the_transient(self):
        (_, r, _), _, timers = self.make()
        r.flash_error()
        r.show("setup")
        r.show_maestro("listen")
        self.assertEqual(r._estado.resolve()[0], "error")
        self.transient_timers(timers)[0].fn()
        self.assertEqual(r._estado.resolve()[0], "setup")

    def test_preview_and_close_end_the_transient_on_every_board(self):
        for i in range(3):
            for end in (lambda r: r.preview("think"), lambda r: r.close()):
                drivers, _, timers = self.make()
                r = drivers[i]
                r.flash_error()
                [t] = self.transient_timers(timers)
                end(r)
                self.assertTrue(t.cancelado)
                self.assertNotEqual(r._estado.resolve()[0], "error")

    def test_a_jabra_expiry_that_changes_nothing_writes_nothing(self):
        (_, r, _), j, timers = self.make()
        r.show_maestro("alarm")
        r.flash_error()
        n = len(j.nomes)
        self.transient_timers(timers)[0].fn()
        self.assertEqual(len(j.nomes), n)

    def test_a_new_beep_rewrites_the_xvf_error_light(self):
        t = Falso()
        r = ring.Xvf3800Ring(t, timer_factory=lambda a, f: TimerFalso(a, f, []))
        r.flash_error()
        t.chamadas.clear()
        r.flash_error()  # o segundo bipe recomeça o pulso
        self.assertEqual(t.chamadas, [W("LED_COLOR", 0xCC0000), W("LED_SPEED", ring.SPEED_SLOW),
                                      W("LED_BRIGHTNESS", ring.BRIGHTNESS), W("LED_EFFECT", 1)])


class TestHeld(unittest.TestCase):
    def test_held_jabra_writes_nothing_and_redraws_on_release(self):
        timers, j = [], Jabra()
        r = ring.JabraRing(j, timer_factory=lambda a, f: TimerFalso(a, f, timers))
        r.show_maestro("off")
        r.set_held(True)
        n = len(j.nomes)
        r.set_server_down(True); r.flash_error(); r.show("setup"); r.set_pending(True); r.preview("think")
        r.preview(None)
        self.assertEqual(len(j.nomes), n)
        r.show("off")
        r.set_held(False)
        self.assertEqual(j.nomes[n:], ["alarme"])

    def test_held_jabra_stays_quiet_when_the_error_timer_expires(self):
        timers, j = [], Jabra()
        r = ring.JabraRing(j, timer_factory=lambda a, f: TimerFalso(a, f, timers))
        r.show_maestro("off")
        r.flash_error()
        r.set_held(True)
        n = len(j.nomes)
        timers[-1].fn()
        self.assertEqual(len(j.nomes), n)

    def test_only_a_release_redraws(self):  # the program calls it on every tick; a redraw would deafen the phone button
        for i in range(3):
            j, t = Jabra(), Falso()
            timer = lambda a, f: TimerFalso(a, f, [])
            r = (ring.JabraRing(j, timer_factory=timer), ring.Xvf3800Ring(t, timer_factory=timer),
                 ring.NullRing(timer_factory=timer))[i]
            r.show_maestro("listen")
            antes = (len(j.nomes), len(t.chamadas))
            r.set_held(False); r.set_held(False)
            self.assertEqual((len(j.nomes), len(t.chamadas)), antes)

    def test_release_before_the_first_show_draws_nothing(self):
        j = Jabra()
        r = ring.JabraRing(j)
        r.set_held(True)
        r.set_muted(True)
        r.set_held(False)
        self.assertEqual(j.nomes, [])


class TestPreviewRestartsTheDrawing(unittest.TestCase):
    def test_previewing_the_lit_error_shows_the_pulse_again(self):
        timers, t = [], Falso()
        r = ring.Xvf3800Ring(t, timer_factory=lambda a, f: TimerFalso(a, f, timers))
        r.show_maestro("off")
        r.set_server_down(True)
        timers[-1].fn()  # live net_error, low phase
        t.chamadas.clear()
        r.preview("net_error")
        self.assertEqual(t.chamadas, [W("LED_COLOR", 0xCC0000), W("LED_SPEED", ring.SPEED_SLOW),
                                      W("LED_BRIGHTNESS", ring.BRIGHTNESS), W("LED_EFFECT", 1)])


class TestPreviaJabraComMudo(unittest.TestCase):
    def test_preview_on_a_muted_jabra_keeps_the_bit(self):  # M3
        j = Jabra()
        r = ring.JabraRing(j)
        r.set_muted(True)
        r.show_maestro("off")
        r.preview("alarm")
        self.assertEqual((j.nomes[-1], j.mudos[-1]), ("alarme", True))


class TestBarraVolumePura(unittest.TestCase):
    def test_levels_are_ceil_of_percent_over_ten_and_never_zero(self):
        casos = {0: 1, 1: 1, 9: 1, 10: 1, 11: 2, 18: 2, 20: 2, 21: 3, 27: 3, 36: 4, 45: 5, 55: 6, 64: 7, 73: 8, 82: 9,
                 91: 10, 100: 10}
        for pct, n in casos.items():
            self.assertEqual(ring.niveis_de_pct(pct), n, pct)

    def test_spoken_scale_equals_the_bar(self):  # the grid percents of the spoken scale 1-10
        grade = [9, 18, 27, 36, 45, 55, 64, 73, 82, 100]
        self.assertEqual([ring.niveis_de_pct(p) for p in grade], list(range(1, 11)))

    def test_frame_lights_leds_one_to_n_and_leaves_the_bottom_gap(self):
        b = ring.COR_BARRA_VOLUME
        self.assertEqual(ring.quadro_volume(3), [0, b, b, b] + [0] * 8)
        self.assertEqual(ring.quadro_volume(10), [0] + [b] * 10 + [0])
        self.assertEqual(len(ring.quadro_volume(1)), 12)

    def test_frame_clamps_out_of_range_levels(self):
        self.assertEqual(ring.quadro_volume(0), ring.quadro_volume(1))
        self.assertEqual(ring.quadro_volume(99), ring.quadro_volume(10))


class TestBarraVolumeXvf(unittest.TestCase):
    def setUp(self):
        for nome, valor in (("LED_OFFSET", 0), ("MUTE_LEDS", (0,))):
            p = mock.patch.object(ring, nome, valor); p.start(); self.addCleanup(p.stop)
        self.t = Falso()
        self.timers = []
        self.r = ring.Xvf3800Ring(self.t, timer_factory=lambda a, f: TimerFalso(a, f, self.timers))

    def quadro(self, pct):
        return [W("LED_RING_COLOR", *ring.quadro_volume(ring.niveis_de_pct(pct))), W("LED_EFFECT", 5)]

    def test_bar_is_drawn_and_a_1_5_s_timer_is_armed(self):
        self.r.show("off")
        self.t.chamadas.clear()
        self.r.mostrar_volume(45)
        self.assertEqual(self.t.chamadas, self.quadro(45))
        self.assertEqual(self.timers[-1].atraso, ring.VOLUME_BAR_S)

    def test_bar_expiry_returns_to_the_base_light(self):
        self.r.show_maestro("listen")
        self.r.mostrar_volume(45)
        self.t.chamadas.clear()
        self.timers[-1].fn()
        self.assertEqual(self.t.chamadas, [W("LED_DOA_COLOR", 0x000010, 0x0000FF), W("LED_EFFECT", 4)])

    def test_a_new_change_renews_the_timer_and_redraws(self):
        self.r.show("off")
        self.r.mostrar_volume(45)
        primeiro = self.timers[-1]
        self.t.chamadas.clear()
        self.r.mostrar_volume(82)
        self.assertTrue(primeiro.cancelado)
        self.assertEqual(self.t.chamadas, self.quadro(82))
        self.t.chamadas.clear()
        primeiro.fn()  # a stale timer does nothing
        self.assertEqual(self.t.chamadas, [])

    def test_the_same_level_is_not_rewritten_but_the_timer_is_renewed(self):
        self.r.show("off")
        self.r.mostrar_volume(45)
        self.t.chamadas.clear()
        self.r.mostrar_volume(41)  # 41-50 -> 5 LEDs
        self.assertEqual(self.t.chamadas, [])
        self.assertTrue(self.timers[-2].cancelado)

    def test_blocked_bases_draw_no_bar(self):
        for estado in ("alarm", "updating", "error", "setup"):
            r = ring.Xvf3800Ring(Falso(), timer_factory=lambda a, f: TimerFalso(a, f, []))
            r.show(estado)
            r._t.chamadas.clear()
            r.mostrar_volume(45)
            self.assertEqual(r._t.chamadas, [], estado)

    def test_nothing_is_drawn_before_the_first_show(self):
        self.r.mostrar_volume(45)
        self.assertEqual(self.t.chamadas, [])
        self.assertEqual(self.timers, [])

    def test_think_spin_resumes_after_the_bar(self):
        self.r.show_maestro("think")
        giro = self.timers[-1]
        self.r.mostrar_volume(45)
        self.assertTrue(giro.cancelado)
        self.t.chamadas.clear()
        self.timers[-1].fn()  # the bar timer
        self.assertEqual(self.t.chamadas, [W("LED_RING_COLOR", *ring.quadro_giro(0)), W("LED_EFFECT", 5)])
        self.assertEqual(self.timers[-1].atraso, ring.GIRO_PASSO_S)

    def test_bar_over_mute_returns_to_mute(self):
        self.r.show("off")
        self.r.set_muted(True)
        self.t.chamadas.clear()
        self.r.mostrar_volume(45)
        self.assertEqual(self.t.chamadas, self.quadro(45))
        self.t.chamadas.clear()
        self.timers[-1].fn()
        self.assertEqual(self.t.chamadas[0], W("LED_RING_COLOR", 0xFF0000, *[0] * 11))

    def test_preview_wins_over_the_bar(self):
        self.r.show("off")
        self.r.preview("speak")
        self.t.chamadas.clear()
        self.r.mostrar_volume(45)
        self.assertEqual(self.t.chamadas, [])

    def test_a_base_change_during_the_bar_keeps_the_bar(self):
        self.r.show("off")
        self.r.mostrar_volume(45)
        self.t.chamadas.clear()
        self.r.show_maestro("listen")
        self.assertEqual(self.t.chamadas, [])  # same bar frame, not rewritten

    def test_close_cancels_the_bar_timer(self):
        self.r.show("off")
        self.r.mostrar_volume(45)
        barra = self.timers[-1]
        self.r.close()
        self.assertTrue(barra.cancelado)

    def test_jabra_and_null_ring_ignore_the_bar(self):
        j = Jabra()
        jr = ring.JabraRing(j)
        jr.show("off")
        antes = list(j.nomes)
        jr.mostrar_volume(45)
        self.assertEqual(j.nomes, antes)
        ring.NullRing().mostrar_volume(45)  # must not raise


if __name__ == "__main__":
    unittest.main()
