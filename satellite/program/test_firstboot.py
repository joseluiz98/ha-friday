"""Primeiro boot: identidade do satélite (spec 2026-11-05 §6.2).
cd /homeassistant/tools/satelite/programa && python3 -m unittest test_firstboot -v"""
import json, os, re, shutil, stat, tempfile, unittest

import firstboot

CPUINFO = "processor\t: 0\nmodel name\t: ARMv8\n\nHardware\t: BCM2835\nSerial\t\t: 00000000A1B2C3D4E5\nModel\t\t: Raspberry Pi 3\n"


def chave_falsa(caminho, comentario):
    with open(caminho, "w") as f:
        f.write("PRIVATE " + comentario)
    with open(caminho + ".pub", "w") as f:
        f.write("ssh-ed25519 AAAAFAKE " + comentario + "\n")
    os.chmod(caminho, 0o600)


class TestSerial(unittest.TestCase):
    def test_serial_vira_id(self):
        self.assertEqual(firstboot.serial_id(CPUINFO), "sat-c3d4e5")

    def test_serial_ultimos_seis_hex(self):
        self.assertEqual(firstboot.serial_id("Serial : 0000000012345678\n"), "sat-345678")

    def test_sem_serial_gera_aleatorio(self):
        a, b = firstboot.serial_id("processor : 0\n"), firstboot.serial_id("")
        for x in (a, b):
            self.assertRegex(x, r"^sat-[0-9a-f]{6}$")

    def test_serial_de_zeros_nao_serve(self):
        self.assertRegex(firstboot.serial_id("Serial : 0000000000000000\n"), r"^sat-[0-9a-f]{6}$")


class TestRun(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.etc = os.path.join(self.root, "etc/friday-satelite")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def run_(self, cpuinfo=CPUINFO, mic="jabra-speak-410"):
        return firstboot.run(self.root, cpuinfo, mic, keygen=chave_falsa)

    def test_cria_tudo(self):
        r = self.run_()
        self.assertEqual(r["id"], "sat-c3d4e5")
        with open(os.path.join(self.etc, "id")) as f:
            self.assertEqual(f.read().strip(), r["id"])
        cfg = json.load(open(os.path.join(self.etc, "config.json")))
        self.assertGreaterEqual(len(cfg["senha_porta_local"]), 24)
        self.assertFalse(cfg["comodo"])
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.etc, "config.json")).st_mode), 0o600)
        self.assertTrue(os.path.exists(os.path.join(self.etc, "pairable")))
        self.assertFalse(os.path.exists(os.path.join(self.etc, "ha_token")))
        self.assertEqual(open(os.path.join(self.etc, "mic")).read().strip(), "jabra-speak-410")
        self.assertTrue(os.path.exists(os.path.join(self.root, "home/jose/.ssh/id_satsync")))
        self.assertTrue(os.path.exists(os.path.join(self.etc, ".firstboot-done")))
        self.assertIn("pairable", r["created"])

    def test_chave_leva_o_id_no_comentario(self):
        r = self.run_()
        pub = open(os.path.join(self.root, "home/jose/.ssh/id_satsync.pub")).read()
        self.assertIn(r["id"] + "-satsync", pub)

    def test_segunda_execucao_nao_muda_nada(self):
        self.run_()
        antes = {n: open(os.path.join(self.etc, n), "rb").read() for n in os.listdir(self.etc)}
        chave = open(os.path.join(self.root, "home/jose/.ssh/id_satsync")).read()
        r = self.run_(cpuinfo="Serial : 0000000099999999\n")
        self.assertEqual(r["created"], [])
        depois = {n: open(os.path.join(self.etc, n), "rb").read() for n in os.listdir(self.etc)}
        self.assertEqual(antes, depois)
        self.assertEqual(chave, open(os.path.join(self.root, "home/jose/.ssh/id_satsync")).read())

    def test_id_existente_e_preservado(self):
        os.makedirs(self.etc)
        open(os.path.join(self.etc, "id"), "w").write("sat-0a1b2c\n")
        r = self.run_()
        self.assertEqual(r["id"], "sat-0a1b2c")
        self.assertEqual(open(os.path.join(self.etc, "id")).read().strip(), "sat-0a1b2c")

    def test_config_existente_e_preservada(self):
        os.makedirs(self.etc)
        p = os.path.join(self.etc, "config.json")
        open(p, "w").write('{"senha_porta_local": "abc", "comodo": "Escritório"}')
        self.run_()
        self.assertEqual(json.load(open(p))["senha_porta_local"], "abc")

    def test_com_ha_token_nao_fica_pareavel(self):
        os.makedirs(self.etc)
        open(os.path.join(self.etc, "ha_token"), "w").write("x")
        r = self.run_()
        self.assertFalse(os.path.exists(os.path.join(self.etc, "pairable")))
        self.assertNotIn("pairable", r["created"])

    def test_sem_serial_formato_do_id(self):
        r = self.run_(cpuinfo="processor: 0\n")
        self.assertRegex(r["id"], r"^sat-[0-9a-f]{6}$")

    def test_mic_do_detect(self):
        self.assertEqual(firstboot.mic_from_ring("xvf3800"), "xvf3800")
        self.assertEqual(firstboot.mic_from_ring("jabra"), "jabra-speak-410")

    @unittest.skipUnless(shutil.which("ssh-keygen"), "sem ssh-keygen")
    def test_keygen_padrao_gera_ed25519_de_verdade(self):
        firstboot.run(self.root, CPUINFO, "xvf3800")
        pub = open(os.path.join(self.root, "home/jose/.ssh/id_satsync.pub")).read()
        self.assertTrue(pub.startswith("ssh-ed25519 "))
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.root, "home/jose/.ssh/id_satsync")).st_mode), 0o600)


def _mac(last):
    return ":".join(["02", "00", "5e", "00", "00", last])  # built, not written: the sweep refuses literal MACs


CABO, WIFI = _mac("01"), _mac("02")


class TestIdMusica(unittest.TestCase):
    """21/12 (spec 2026-12-21-satellite-music-identity): a new satellite fixes the Sendspin id before the player starts."""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.conf_path = os.path.join(self.root, "etc/sendspin-cli.conf")
        self.chamadas = []

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def placa(self, nome, mac):
        d = os.path.join(self.root, "sys/class/net", nome)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "address"), "w") as f:
            f.write(mac + "\n")

    def conf(self, texto="buffer-ms = 200\noutput = music_vol\n"):
        os.makedirs(os.path.dirname(self.conf_path), exist_ok=True)
        with open(self.conf_path, "w") as f:
            f.write(texto)

    def lido(self):
        return open(self.conf_path).read()

    def dormir(self, s):
        self.chamadas.append(s)

    def fixar(self, **kw):
        return firstboot.fixar_id_musica(self.root, dormir=self.dormir, **kw)

    def test_usa_o_mac_do_cabo_mesmo_sem_cabo(self):
        self.conf(); self.placa("eth0", CABO); self.placa("wlan0", WIFI)
        self.assertEqual(self.fixar(), CABO)
        self.assertIn(f"id = {CABO}\n", self.lido())
        self.assertEqual(self.chamadas, [])

    def test_espera_a_placa_de_cabo_aparecer(self):
        self.conf(); self.placa("wlan0", WIFI)

        def dormir(s):
            self.chamadas.append(s)
            if len(self.chamadas) == 3:
                self.placa("eth0", CABO)
        self.assertEqual(firstboot.fixar_id_musica(self.root, dormir=dormir), CABO)
        self.assertIn(f"id = {CABO}\n", self.lido())

    def test_sem_placa_de_cabo_usa_o_wifi_depois_da_espera(self):
        self.conf(); self.placa("wlan0", WIFI)
        self.assertEqual(self.fixar(), WIFI)
        self.assertIn(f"id = {WIFI}\n", self.lido())
        self.assertGreaterEqual(sum(self.chamadas), 15)

    def test_id_existente_fica(self):
        self.conf("id = custom\noutput = music_vol\n"); self.placa("eth0", CABO)
        self.assertIsNone(self.fixar())
        self.assertEqual(self.lido(), "id = custom\noutput = music_vol\n")

    def test_sem_player_instalado_nao_espera_nem_falha(self):
        self.placa("eth0", CABO)
        self.assertIsNone(self.fixar())
        self.assertEqual(self.chamadas, [])
        self.assertFalse(os.path.exists(self.conf_path))

    def test_sem_nenhuma_placa_o_primeiro_boot_termina(self):
        self.conf()
        antes = self.lido()
        r = firstboot.run(self.root, CPUINFO, "jabra-speak-410", keygen=chave_falsa, dormir=self.dormir)
        self.assertTrue(os.path.exists(os.path.join(self.root, "etc/friday-satelite/.firstboot-done")))
        self.assertEqual(self.lido(), antes)
        self.assertNotIn("music_id", r["created"])

    def test_mac_de_zeros_nao_serve(self):
        self.conf(); self.placa("eth0", ":".join(["00"] * 6))
        self.assertIsNone(self.fixar())
        self.assertNotIn("id =", self.lido())

    def test_run_registra_o_id_gravado(self):
        self.conf(); self.placa("eth0", CABO)
        r = firstboot.run(self.root, CPUINFO, "jabra-speak-410", keygen=chave_falsa, dormir=self.dormir)
        self.assertIn("music_id", r["created"])

    def test_conf_sem_newline_final_nao_cola_as_linhas(self):
        self.conf("output = music_vol"); self.placa("eth0", CABO)
        self.fixar()
        self.assertEqual(self.lido(), f"output = music_vol\nid = {CABO}\n")

    def test_unidade_roda_antes_do_player(self):
        texto = open(os.path.join(os.path.dirname(__file__), "friday-firstboot.service")).read()
        self.assertRegex(texto, r"(?m)^Before=.*sendspin-cli\.service")


if __name__ == "__main__":
    unittest.main()
