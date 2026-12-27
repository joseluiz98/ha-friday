"""Testes do despacho de comandos: cd /homeassistant/tools/satelite/programa && python3 -m unittest test_comandos -v"""
import shutil
import time
import unittest
import comandos
from timers import Timers
from volume import ControleVolume
from test_mixer_fino import mixer_falso


class Base(unittest.TestCase):
    def setUp(self):
        self.escritas = []
        self.vol = ControleVolume(mixer_falso(self.escritas), lambda k: None, 36, 6)
        self.vol.iniciar()
        self.escritas.clear()
        self.tim = Timers(lambda lista: None)

    def run_(self, **cmd):
        return comandos.executar(dict(cmd, id="c1"), self.vol, self.tim, 1000.0)


class TestTimersParar(Base):
    def test_all(self):
        r, ef = self.run_(acao="timers_parar")
        self.assertTrue(r["ok"])
        self.assertEqual(ef, [("timers_parar", None)])

    def test_by_name(self):
        r, ef = self.run_(acao="timers_parar", nome="arroz")
        self.assertEqual(ef, [("timers_parar", "arroz")])

    def test_non_string_name_is_rejected(self):
        r, ef = self.run_(acao="timers_parar", nome=5)
        self.assertFalse(r["ok"])
        self.assertEqual(ef, [])


class TestVolume(Base):
    def test_numero(self):
        r, ef = self.run_(acao="volume", numero=10)
        self.assertEqual(r, {"id": "c1", "ok": True, "posicao": 11, "volume": 10, "percentual": 100})
        self.assertEqual(ef, ["bip_volume"])

    def test_percentual(self):
        r, _ = self.run_(acao="volume", percentual=45)
        self.assertEqual(r["posicao"], 5)

    def test_percentual_exato(self):
        self.assertEqual(self.run_(acao="volume", percentual=70)[0]["percentual"], 70)

    def test_numero_vira_o_percentual_de_grade(self):
        self.assertEqual(self.run_(acao="volume", numero=7)[0]["percentual"], 64)

    def test_mais_e_menos(self):
        self.assertEqual(self.run_(acao="volume", ajuste="mais")[0]["posicao"], 5)
        self.assertEqual(self.run_(acao="volume", ajuste="menos")[0]["posicao"], 4)

    def test_exatamente_um_parametro(self):
        for cmd in ({}, {"numero": 3, "percentual": 30}, {"ajuste": "lado"}, {"numero": 0}):
            r, ef = self.run_(acao="volume", **cmd)
            self.assertFalse(r["ok"], cmd)
            self.assertEqual(ef, [])
        self.assertEqual(self.escritas, [])


class TestClosingVolume(Base):
    """The closing volume of a routine gives way to a volume that a person changed on the device or in the app."""

    def closing(self, seconds=30):
        return self.run_(acao="volume", percentual=60, unless_hand_changed_s=seconds)

    def test_applies_when_nobody_touched_it(self):
        self.vol.definir(70)  # a voice command is no hand change
        r, ef = self.closing()
        self.assertEqual((r["percentual"], ef), (60, ["bip_volume"]))
        self.assertNotIn("skipped", r)

    def test_skipped_after_a_button_press(self):
        self.vol.apertou(-1, time.monotonic())
        before = self.vol.normal
        r, ef = self.closing()
        self.assertEqual((r["ok"], r["skipped"], r["percentual"], ef), (True, True, before, []))
        self.assertEqual(self.vol.normal, before)

    def test_skipped_after_a_drag_in_the_app(self):
        self.vol.definir(40, time.monotonic())
        r, _ = self.closing()
        self.assertTrue(r["skipped"])
        self.assertEqual(self.vol.normal, 40)

    def test_a_change_from_before_the_routine_does_not_count(self):
        self.vol.definir(40, time.monotonic() - 100)
        self.assertEqual(self.closing()[0]["percentual"], 60)

    def test_an_ordinary_volume_command_still_applies_after_a_press(self):
        self.vol.apertou(-1, time.monotonic())
        self.assertEqual(self.run_(acao="volume", percentual=60)[0]["percentual"], 60)


class TestTimer(Base):
    def test_criar_consultar_cancelar(self):
        r, ef = self.run_(acao="timer_criar", duracao_s=600, nome="arroz")
        self.assertTrue(r["ok"])
        self.assertEqual((r["timer"]["nome"], r["timer"]["falta_s"], r["ativos"]), ("arroz", 600, 1))
        self.assertEqual(ef, [])
        r, _ = self.run_(acao="timer_consultar")
        self.assertEqual([t["nome"] for t in r["timers"]], ["arroz"])
        r, _ = self.run_(acao="timer_cancelar", nome="arroz")
        self.assertEqual([t["nome"] for t in r["cancelados"]], ["arroz"])

    def test_erro_vira_resposta_sem_excecao(self):
        r, _ = self.run_(acao="timer_criar", duracao_s=90000)
        self.assertEqual(r["ok"], False)
        self.assertIn("lembrete", r["erro"])

    def test_cancelar_ambiguo(self):
        self.run_(acao="timer_criar", duracao_s=60)
        self.run_(acao="timer_criar", duracao_s=120)
        self.assertFalse(self.run_(acao="timer_cancelar")[0]["ok"])

    def test_acao_desconhecida(self):
        r, _ = self.run_(acao="formatar")
        self.assertEqual((r["ok"], r["id"]), (False, "c1"))

    def test_resposta_nao_leva_termino_em_epoch(self):
        r, _ = self.run_(acao="timer_criar", duracao_s=60)
        self.assertNotIn("termino", r["timer"])


class TestTimerComId(Base):
    """14/10: o timer devolve o próprio id e as ferramentas passam a trabalhar com ele."""

    def test_criar_e_consultar_devolvem_o_id(self):
        r, _ = self.run_(acao="timer_criar", duracao_s=600)
        self.assertRegex(r["timer"]["id"], r"^t[0-9a-f]{6}$")
        r2, _ = self.run_(acao="timer_consultar")
        self.assertEqual([t["id"] for t in r2["timers"]], [r["timer"]["id"]])
        self.assertNotIn("termino", r2["timers"][0])

    def test_cancela_so_o_id_pedido_entre_dois_sem_nome(self):
        a = self.run_(acao="timer_criar", duracao_s=600)[0]["timer"]
        b = self.run_(acao="timer_criar", duracao_s=300)[0]["timer"]
        r, _ = self.run_(acao="timer_cancelar", timer_id=a["id"])
        self.assertEqual([t["id"] for t in r["cancelados"]], [a["id"]])
        self.assertEqual([t["id"] for t in self.run_(acao="timer_consultar")[0]["timers"]], [b["id"]])

    def test_id_desconhecido_e_erro_claro(self):
        self.run_(acao="timer_criar", duracao_s=60)
        r, _ = self.run_(acao="timer_cancelar", timer_id="t000000")
        self.assertFalse(r["ok"])
        self.assertIn("id", r["erro"])
        self.assertEqual(len(self.run_(acao="timer_consultar")[0]["timers"]), 1)

    def test_cancelar_ambiguo_devolve_os_candidatos_para_ela_decidir(self):
        # 14/10 (API): com 2 timers ela chamava cancelar às cegas, recebia só "diga qual" e perguntava sem opções
        a = self.run_(acao="timer_criar", duracao_s=600)[0]["timer"]
        b = self.run_(acao="timer_criar", duracao_s=300, nome="ovo")[0]["timer"]
        r, _ = self.run_(acao="timer_cancelar")
        self.assertFalse(r["ok"])
        self.assertEqual([(t["id"], t["nome"], t["duracao_s"]) for t in r["timers"]],
                         [(b["id"], "ovo", 300), (a["id"], None, 600)])  # por quem vence primeiro
        self.assertEqual(len(self.run_(acao="timer_consultar")[0]["timers"]), 2)  # nada foi cancelado

    def test_outros_erros_nao_levam_lista(self):
        r, _ = self.run_(acao="timer_criar", duracao_s=90000)
        self.assertNotIn("timers", r)

    def test_nome_que_nao_existe_e_erro_com_os_ativos(self):
        # revisão final 15/10: "cancela o do arroz" com o timer chamado "o arroz" voltava ok com cancelados=[];
        # ela dizia que cancelou e o alarme tocava
        a = self.run_(acao="timer_criar", duracao_s=600, nome="o arroz")[0]["timer"]
        r, _ = self.run_(acao="timer_cancelar", nome="arroz")
        self.assertFalse(r["ok"])
        self.assertIn("nenhum timer ativo com esse nome", r["erro"])
        self.assertEqual([t["id"] for t in r["timers"]], [a["id"]])
        self.assertEqual(len(self.run_(acao="timer_consultar")[0]["timers"]), 1)

    def test_nome_que_nao_existe_sem_timers_ativos(self):
        r, _ = self.run_(acao="timer_cancelar", nome="arroz")
        self.assertFalse(r["ok"])
        self.assertEqual(r["timers"], [])

    def test_nome_repetido_devolve_so_os_candidatos_com_aquele_nome(self):
        a = self.run_(acao="timer_criar", duracao_s=600, nome="arroz")[0]["timer"]
        b = self.run_(acao="timer_criar", duracao_s=300, nome="arroz")[0]["timer"]
        self.run_(acao="timer_criar", duracao_s=60, nome="ovo")
        r, _ = self.run_(acao="timer_cancelar", nome="arroz")
        self.assertFalse(r["ok"])
        self.assertEqual([t["id"] for t in r["timers"]], [b["id"], a["id"]])  # só os dois "arroz", por quem vence primeiro
        self.assertEqual(len(self.run_(acao="timer_consultar")[0]["timers"]), 3)


class _Vozes:
    def __init__(self, ocupado=False):
        self.ocupado = ocupado

    def listar(self):
        return [{"nome": "Bia", "id": "bia", "desde": "2026-10-15 18:00"}]

    def palavras_de(self, ident):
        return ["friday", "sexta_feira"]


class TestAprendizagem(unittest.TestCase):
    """Spec 2026-10-15 §4.4: comandos do programa de aprendizagem de voz."""

    def test_consultar_devolve_nome_e_data(self):
        r, ef = comandos.executar({"id": "c1", "acao": "vozes_consultar"}, None, None, 0.0, _Vozes())
        self.assertEqual((r["ok"], r["id"], r["vozes"], ef), (True, "c1", [{"nome": "Bia", "desde": "2026-10-15 18:00", "palavras": ["Friday", "Sexta-feira"]}], []))

    def test_cadastro_valido_devolve_efeito_sem_colidir_com_o_id_do_comando(self):
        r, ef = comandos.executar({"id": "c2", "acao": "cadastro_voz", "nome": "Bia"}, None, None, 0.0, _Vozes())
        self.assertEqual((r["ok"], r["id"], r["nome"], r["id_pessoa"]), (True, "c2", "Bia", "bia"))
        self.assertEqual(ef, ["cadastro"])

    def test_nome_invalido(self):
        r, ef = comandos.executar({"id": "c3", "acao": "cadastro_voz", "nome": "K1"}, None, None, 0.0, _Vozes())
        self.assertEqual((r["ok"], ef), (False, []))

    def test_recusa_com_cadastro_em_andamento(self):
        r, ef = comandos.executar({"id": "c4", "acao": "cadastro_voz", "nome": "Bia"}, None, None, 0.0,
                                  _Vozes(ocupado=True))
        self.assertFalse(r["ok"]); self.assertIn("andamento", r["erro"]); self.assertEqual(ef, [])

    def test_sem_vozes_e_indisponivel(self):
        r, _ = comandos.executar({"id": "c5", "acao": "cadastro_voz", "nome": "Bia"}, None, None, 0.0)
        self.assertFalse(r["ok"])


class TestTimerMusica(Base):
    def test_timer_criar_repassa_music(self):
        r, _ = self.run_(acao="timer_criar", duracao_s=60, nome="acordar", music="Legião Urbana")
        self.assertTrue(r["ok"])
        self.assertEqual(self.tim.consultar(1000.0)[0]["music"], "Legião Urbana")

    def test_timer_criar_sem_music_segue_igual(self):
        r, _ = self.run_(acao="timer_criar", duracao_s=60)
        self.assertTrue(r["ok"])
        self.assertNotIn("music", self.tim.consultar(1000.0)[0])

    def test_music_invalida_recusa(self):
        r, _ = self.run_(acao="timer_criar", duracao_s=60, music="x" * 81)
        self.assertFalse(r["ok"])

class TestProvisionamento(unittest.TestCase):
    def setUp(self):
        import os, tempfile
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        os.makedirs(os.path.join(self.d, "onboarding"))
        for k in ("setup_mode", "digit_1"):
            open(os.path.join(self.d, "onboarding", k + ".wav"), "wb").write(b"x")
        self.vol = ControleVolume(mixer_falso([]), lambda k: None, 36, 6)
        self.vol.iniciar()
        self.tim = Timers(lambda lista: None)

    def run_(self, estado="parada", **cmd):
        return comandos.executar(dict(cmd, id="c1"), self.vol, self.tim, 1000.0, sons_dir=self.d, estado_maestro=estado)

    def test_play_phrases_toca_so_as_que_existem(self):
        r, ef = self.run_(acao="play_phrases", keys=["setup_mode", "nao_existe", "digit_1"])
        self.assertEqual((r["ok"], r["played"]), (True, 2))
        self.assertEqual(ef[0][0], "tocar_frases")
        self.assertEqual([c.rsplit("/", 1)[1] for c in ef[0][1]], ["setup_mode.wav", "digit_1.wav"])

    def test_ring_countdown(self):
        r, ef = self.run_(acao="ring_countdown", seconds=10, delay_s=9)
        self.assertIn(("contagem", (9, 10)), ef)
        r, ef = self.run_(acao="ring_countdown")
        self.assertIn(("contagem", (0, 0)), ef)

    def test_ring_countdown_invalido(self):
        for bad in (-1, 61, "10", True):
            r, ef = self.run_(acao="ring_countdown", seconds=bad)
            self.assertFalse(r["ok"], bad)

    def test_play_phrases_chaves_invalidas(self):
        for keys in (None, [], ["../x"], [1], "setup_mode"):
            r, ef = self.run_(acao="play_phrases", keys=keys)
            self.assertFalse(r["ok"], keys)
            self.assertEqual(ef, [])

    def test_ring(self):
        r, ef = self.run_(acao="ring", state="setup")
        self.assertTrue(r["ok"])
        self.assertEqual(ef, [("anel", "setup")])
        r, ef = self.run_(acao="ring", state="rosa")
        self.assertFalse(r["ok"])
        self.assertEqual(ef, [])

    def test_conversation_states_from_outside_are_a_preview(self):  # M7
        # agente antigo (antes da v0.3.7) manda a prévia sem `preview`; interrompida, ela prenderia a camada externa
        for estado in ("listen", "think", "speak", "dnd", "alarm", "muted", "net_error", "update_pending"):
            r, ef = self.run_(acao="ring", state=estado)
            self.assertEqual((r["ok"], ef), (True, [("anel_previa", estado)]), estado)
        for estado in ("off", "setup", "updating"):
            r, ef = self.run_(acao="ring", state=estado)
            self.assertEqual(ef, [("anel", estado)], estado)

    def test_update_pending_command_toggles_ring(self):
        for ligado in (True, False):
            r, ef = self.run_(acao="update_pending", ligado=ligado)
            self.assertEqual((r["ok"], r["ligado"]), (True, ligado))
            self.assertEqual(ef, [("update_pendente", ligado)])

    def test_server_down(self):
        r, ef = self.run_(acao="server_down", on=True)
        self.assertEqual((r["ok"], ef), (True, [("server_down", True)]))
        r, ef = self.run_(acao="server_down", on="yes")
        self.assertEqual((r["ok"], ef), (False, []))

    def test_system_error(self):
        r, ef = self.run_(acao="system_error", on=True)
        self.assertEqual((r["ok"], ef), (True, [("system_error", True)]))
        r, ef = self.run_(acao="system_error", on=1)
        self.assertEqual((r["ok"], ef), (False, []))

    def test_ring_redraw(self):
        r, ef = self.run_(acao="ring_redraw")
        self.assertEqual((r["ok"], ef), (True, [("ring_redraw", None)]))

    def test_legacy_ring_error_is_a_flash(self):
        r, ef = self.run_(acao="ring", state="error")
        self.assertEqual((r["ok"], ef), (True, [("anel_flash", None)]))
        r, ef = self.run_(acao="ring", state="error", preview=True)
        self.assertEqual((r["ok"], ef), (True, [("anel_previa", "error")]))

    def test_update_pending_rejects_non_bool(self):
        for bad in (None, "true", 1, 0, [], "sim"):
            r, ef = self.run_(acao="update_pending", ligado=bad)
            self.assertEqual((r["ok"], r["erro"]), (False, "parametro_invalido"), bad)
            self.assertEqual(ef, [])
        r, ef = self.run_(acao="update_pending")
        self.assertEqual((r["ok"], r["erro"], ef), (False, "parametro_invalido", []))

    def test_wake_word_test(self):
        r, ef = self.run_(acao="wake_word_test", timeout_s=30)
        self.assertTrue(r["ok"])
        self.assertEqual(ef, [("teste_palavra", 30)])

    def test_wake_word_test_fora_de_parada_recusa(self):
        r, ef = self.run_(estado="ouvindo", acao="wake_word_test", timeout_s=30)
        self.assertFalse(r["ok"])
        self.assertEqual(ef, [])

    def test_wake_word_test_timeout_invalido(self):
        for t in (0, 1000, "30", True):
            self.assertFalse(self.run_(acao="wake_word_test", timeout_s=t)[0]["ok"], t)

    def test_open_presentation(self):
        fatos = {"areas": [{"id": "sala", "name": "Sala"}], "wake_word_ok": True}
        r, ef = self.run_(acao="open_presentation", facts=fatos)
        self.assertTrue(r["ok"])
        self.assertEqual(ef, [("apresentacao", fatos)])
        self.assertFalse(self.run_(estado="ouvindo", acao="open_presentation", facts=fatos)[0]["ok"])
        self.assertFalse(self.run_(acao="open_presentation", facts="x")[0]["ok"])

    def test_set_area(self):
        r, ef = self.run_(acao="set_area", area_id="sala_de_estar")
        self.assertTrue(r["ok"])
        self.assertEqual(ef, [("onboarding", {"resultado": "area_selected", "area_id": "sala_de_estar"})])
        for ruim in (None, "", "Sala de estar", "a/b", 3):
            self.assertFalse(self.run_(acao="set_area", area_id=ruim)[0]["ok"], ruim)



class TestAprenderTv(unittest.TestCase):
    def test_calibration_refused_when_not_idle(self):
        r, ef = comandos.executar({"id": "1", "acao": "learn_tv_direction"}, None, None, 0, estado_maestro="conversando")
        self.assertFalse(r["ok"])
        self.assertEqual(ef, [])

    def test_calibration_effect_when_idle(self):
        r, ef = comandos.executar({"id": "1", "acao": "learn_tv_direction"}, None, None, 0, estado_maestro="parada")
        self.assertTrue(r["ok"])
        self.assertEqual(ef, [("aprender_tv", None)])


class TestCalibrarVoz(Base):
    """Tarefa 13: calibrate_voice_check só com o programa parado (senão `busy`)."""

    def chamar(self, estado):
        return comandos.executar({"acao": "calibrate_voice_check", "id": "c1"}, self.vol, self.tim, 1000.0,
                                 estado_maestro=estado)

    def test_parada_aceita_e_pede_a_captura(self):
        r, ef = self.chamar("parada")
        self.assertTrue(r["ok"])
        self.assertEqual(ef, [("calibracao_voz", None)])

    def test_fora_da_parada_recusa_com_busy(self):
        for estado in ("ouvindo", "conectando", "cortada", "aguardando", None):
            r, ef = self.chamar(estado)
            self.assertEqual(r, {"id": "c1", "ok": False, "erro": "busy"}, estado)
            self.assertEqual(ef, [], estado)
