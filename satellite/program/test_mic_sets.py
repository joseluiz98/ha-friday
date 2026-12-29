"""cd satellite/program && python3 -m unittest test_mic_sets -v (spec 2026-12-29-since-boot-diagnostics §5)"""
import io, json, os, tarfile, tempfile, unittest
from unittest import mock

import configuracao as cfgmod
import mic_sets as ms


class Base(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory(); self.addCleanup(self._d.cleanup)
        self.home = self._d.name
        self.cfg = os.path.join(self.home, "config.json")
        self.t = 1000.0
        self.s = ms.MicSets(self.home, self.cfg, now=self._now)
        os.makedirs(self.s.models)
        self.teach("jose", b"jabra-voice", b"jabra-pkl", limiar_palavra=0.42, volume_pct=100)

    def _now(self):
        self.t += 1
        return self.t

    def teach(self, person, wav, pkl, **settings):
        d = os.path.join(self.s.voices, person, "atual"); os.makedirs(d, exist_ok=True)
        self.put(os.path.join(d, "sessao.wav"), wav)
        self.put(os.path.join(self.s.voices, person, "cadastro.json"), b'{"nome": "Jose"}')
        for w in ("friday", "sexta_feira"):
            self.put(os.path.join(self.s.models, f"{w}_verificador.pkl"), pkl)
        cfg = cfgmod.carregar(self.cfg)
        extras = [dict(e, limiar=0.33, verificador=os.path.join(self.s.models, "sexta_feira_verificador.pkl"))
                  for e in cfg["palavras_extras"]]
        cfgmod.gravar(self.cfg, cfgmod.validar_mudancas(cfg, dict(
            settings, palavras_extras=extras, verificador=os.path.join(self.s.models, "friday_verificador.pkl"))))

    @staticmethod
    def put(p, data):
        with open(p, "wb") as f:
            f.write(data)

    def read(self, *p):
        with open(os.path.join(self.home, *p), "rb") as f:
            return f.read()

    def now(self):
        """(voice, verifier, threshold, volume) in use."""
        c = cfgmod.carregar(self.cfg)
        return (self.read("vozes", "jose", "atual", "sessao.wav"), self.read("modelos", "friday_verificador.pkl"),
                c["limiar_palavra"], c["volume_pct"])


JABRA, XVF = (b"jabra-voice", b"jabra-pkl", 0.42, 100), (b"xvf-voice", b"xvf-pkl", 0.2, 60)


class TestSwap(Base):
    def xvf_learned(self):
        self.s.activate("jabra"); self.s.activate("xvf3800")
        self.teach("jose", b"xvf-voice", b"xvf-pkl", limiar_palavra=0.2, volume_pct=60)
        self.s.learned("xvf3800")

    def test_first_start_changes_nothing(self):
        self.assertEqual(self.s.activate("jabra"), {"mic_set": "first", "mic": "jabra"})
        self.assertIsNone(self.s.activate("jabra"))
        self.assertEqual(self.now(), JABRA)

    def test_a_microphone_with_no_set_borrows(self):
        self.s.activate("jabra")
        self.assertEqual(self.s.activate("xvf3800"), {"mic_set": "borrowed", "mic": "xvf3800", "from": "jabra"})
        self.assertEqual(self.now(), JABRA)
        self.assertEqual(self.s.export(), "jabra")   # the VM never files it as a voice of the XVF3800

    def test_each_microphone_gets_its_own_back(self):
        self.xvf_learned()
        for _ in range(2):
            self.assertEqual(self.s.activate("jabra")["mic_set"], "installed")
            self.assertEqual(self.now(), JABRA)
            self.assertEqual(self.s.activate("xvf3800")["mic_set"], "installed")
            self.assertEqual(self.now(), XVF)

    def test_what_changed_while_borrowed_does_not_reach_the_owner(self):
        self.s.activate("jabra"); self.s.activate("xvf3800")
        c = cfgmod.carregar(self.cfg); cfgmod.gravar(self.cfg, cfgmod.validar_mudancas(c, {"volume_pct": 20}))
        self.s.activate("jabra")
        self.assertEqual(self.now(), JABRA)

    def test_a_set_that_arrives_later_is_installed_at_the_next_start(self):
        self.xvf_learned(); self.s.activate("jabra")
        other = tempfile.TemporaryDirectory(); self.addCleanup(other.cleanup)   # another satellite, with only a Jabra set
        o = ms.MicSets(other.name, os.path.join(other.name, "config.json"), now=self._now)
        os.makedirs(o.models); o.activate("jabra"); o.activate("xvf3800")
        self.assertEqual(o.state()["borrowed"], "jabra")
        self.assertIsNone(o.activate("xvf3800"))
        with open(self.s.path("xvf3800"), "rb") as f:
            self.put(o.path("xvf3800"), f.read())
        self.assertEqual(o.activate("xvf3800"), {"mic_set": "installed", "mic": "xvf3800"})
        c = cfgmod.carregar(o.cfg_path)
        self.assertEqual((c["limiar_palavra"], c["volume_pct"]), (0.2, 60))
        self.assertEqual(c["verificador"], os.path.join(o.models, "friday_verificador.pkl"))   # its own folder
        self.assertEqual(c["palavras_extras"][0]["verificador"], os.path.join(o.models, "sexta_feira_verificador.pkl"))

    def test_people_and_words_of_the_other_set_do_not_stay(self):
        self.xvf_learned()
        os.makedirs(os.path.join(self.s.voices, "_cache"))
        self.teach("ana", b"k", b"xvf-pkl")
        self.s.activate("jabra")
        self.assertEqual(sorted(os.listdir(self.s.voices)), ["_cache", "jose"])

    def test_no_board_and_an_unknown_board(self):
        self.assertIsNone(self.s.activate("none")); self.assertEqual(self.s.state(), {})

    def test_a_hand_set_threshold_does_not_follow_to_the_other(self):
        self.xvf_learned()
        c = cfgmod.carregar(self.cfg); cfgmod.gravar(self.cfg, cfgmod.validar_mudancas(c, {"limiar_palavra_manual": True}))
        self.s.activate("jabra")
        self.assertFalse(cfgmod.carregar(self.cfg)["limiar_palavra_manual"])
        self.s.activate("xvf3800")
        self.assertTrue(cfgmod.carregar(self.cfg)["limiar_palavra_manual"])


    def test_only_the_files_of_the_set_change(self):
        self.xvf_learned()
        keep = {"rotulos.json": b"1", "jose/historico/ativacoes/a.wav": b"2", "jose/reprovado/x.wav": b"3",
                "_negativos/n.wav": b"4", "_cache/c.npz": b"5"}
        for n, data in keep.items():
            p = os.path.join(self.s.voices, n); os.makedirs(os.path.dirname(p), exist_ok=True); self.put(p, data)
        self.s.activate("jabra"); self.s.activate("xvf3800"); self.s.activate("jabra")
        self.assertEqual(self.now(), JABRA)
        for n, data in keep.items():
            self.assertEqual(self.read("vozes", n), data)

    def test_a_learning_after_a_failed_change_belongs_to_the_microphone_plugged_in(self):
        self.s.activate("jabra")
        with mock.patch.object(self.s, "save", side_effect=OSError("full")), self.assertRaises(OSError):
            self.s.activate("xvf3800")
        self.assertEqual(self.s.state()["mic"], "jabra")
        self.s.learned("xvf3800")
        self.assertEqual((self.s.state()["mic"], "borrowed" in self.s.state()), ("xvf3800", False))


class TestCuts(Base):
    def test_a_full_card_keeps_the_set_whole(self):
        self.s.activate("jabra"); self.s.activate("xvf3800")
        self.teach("jose", b"xvf-voice", b"xvf-pkl", limiar_palavra=0.2, volume_pct=60); self.s.learned("xvf3800")
        with mock.patch("shutil.copyfileobj", side_effect=OSError(28, "full")):
            with mock.patch.object(self.s, "save"):
                r = self.s.activate("jabra")
        self.assertEqual((r["mic_set"], r["from"]), ("borrowed", "xvf3800")); self.assertEqual(self.now(), XVF)

    def test_a_damaged_set_in_the_middle_does_not_block_every_start(self):
        self.s.activate("jabra")
        self.s._write_state(mic="xvf3800", since=1, installing=True)   # and there is no tar
        self.assertIsNone(self.s.activate("xvf3800"))
        self.assertNotIn("installing", self.s.state())

    def test_two_processes_do_not_work_at_the_same_time(self):
        self.s.activate("jabra")
        with self.s._locked(), mock.patch.object(ms, "LOCK_S", 0.0), self.assertRaises(BlockingIOError):
            ms.MicSets(self.home, self.cfg).activate("xvf3800")
        self.assertEqual(self.s.state()["mic"], "jabra")

    def test_a_power_cut_at_any_rename_ends_whole(self):
        self.s.activate("jabra"); self.s.activate("xvf3800")
        self.teach("jose", b"xvf-voice", b"xvf-pkl", limiar_palavra=0.2, volume_pct=60); self.s.learned("xvf3800")
        for fn in ("rename", "replace", "remove", "rmdir", "sync"):
            for n in range(1, 12):
                real, left = getattr(os, fn), [n]

                def cut(*a, **k):
                    left[0] -= 1
                    if left[0] == 0:
                        raise KeyboardInterrupt
                    return real(*a, **k)
                target = "jabra" if self.now() == XVF else "xvf3800"
                want = JABRA if target == "jabra" else XVF
                with mock.patch.object(os, fn, cut):
                    try:
                        self.s.activate(target)
                    except KeyboardInterrupt:
                        pass
                ms.MicSets(self.home, self.cfg, now=self._now).activate(target)
                self.assertEqual(self.now(), want, (fn, n))
                self.assertNotIn("installing", self.s.state())

    def test_a_cut_voice_learning_postpones(self):
        self.s.activate("jabra")
        os.makedirs(os.path.join(self.s.voices, "jose", "anterior"))
        self.assertEqual(self.s.activate("xvf3800")["mic_set"], "postponed")
        self.assertEqual(self.s.state()["mic"], "jabra")


class TestRefused(Base):
    def tar(self, members, link=None):
        os.makedirs(self.s.sets, exist_ok=True)
        with tarfile.open(self.s.path("xvf3800"), "w") as t:
            for name, data in members.items():
                i = tarfile.TarInfo(name); i.size = len(data); t.addfile(i, io.BytesIO(data))
            if link:
                i = tarfile.TarInfo(link); i.type = tarfile.SYMTYPE; i.linkname = "/etc/passwd"; t.addfile(i)

    def test_a_bad_set_is_put_aside_and_nothing_changes(self):
        good = json.dumps({"keys": {}, "words": {}}).encode()
        bad = [({"settings.json": good, "vozes/../x": b""}, None), ({"settings.json": good, "/etc/x": b""}, None),
               ({"settings.json": good}, "vozes/jose/atual/a.wav"), ({"vozes/jose/cadastro.json": b"{}"}, None),
               ({"settings.json": b"[]"}, None),
               ({"settings.json": json.dumps({"keys": {"limiar_palavra": 7}, "words": {}}).encode()}, None),
               ({"settings.json": json.dumps({"keys": {}, "words": {"sexta_feira": 1}}).encode()}, None),
               ({"settings.json": good, "modelos/friday.onnx": b"x"}, None)]
        for members, link in bad:
            self.s._write_state(mic="jabra", since=1)
            self.tar(members, link)
            r = self.s.activate("xvf3800")
            self.assertEqual((r["mic_set"], "refused" in r), ("borrowed", True), members)
            self.assertEqual(self.s.state()["borrowed"], "jabra")
            self.assertEqual(self.now(), JABRA)
            self.assertFalse(os.path.exists(self.s.path("xvf3800")))

    def test_a_path_in_the_set_is_never_used(self):
        self.s.activate("jabra")
        self.tar({"settings.json": json.dumps({"keys": {}, "verifier": True, "words": {
            "sexta_feira": {"limiar": 0.3, "verificador": "/tmp/evil.pkl"}}}).encode()})
        self.s.activate("xvf3800")
        self.assertNotIn("evil", json.dumps(cfgmod.carregar(self.cfg)))


class TestSave(Base):
    def test_unchanged_is_not_written_again(self):
        self.assertTrue(self.s.save("jabra")); self.assertFalse(self.s.save("jabra"))
        self.put(os.path.join(self.s.models, "friday_verificador.pkl"), b"longer than before")
        self.assertTrue(self.s.save("jabra"))

    def test_a_learning_during_the_save_never_makes_a_mix(self):
        real = tarfile.TarFile.add

        def add(tar, p, **k):
            real(tar, p, **k)
            if p.endswith("sessao.wav"):
                self.put(os.path.join(self.s.models, "friday_verificador.pkl"), b"newer verifier")
        with mock.patch.object(tarfile.TarFile, "add", add):
            self.assertFalse(self.s.save("jabra"))
        self.assertFalse(os.path.exists(self.s.path("jabra")))
        self.assertTrue(self.s.save("jabra"))

    def test_only_the_approved_files(self):
        for junk in ("jose/novo_1", "jose/reprovado", "_cache"):
            os.makedirs(os.path.join(self.s.voices, junk)); self.put(os.path.join(self.s.voices, junk, "x.wav"), b"x")
        self.s.save("jabra")
        with tarfile.open(self.s.path("jabra")) as t:
            self.assertEqual(sorted(t.getnames()), [
                "modelos/friday_verificador.pkl", "modelos/sexta_feira_verificador.pkl", "settings.json",
                "vozes/jose/atual/sessao.wav", "vozes/jose/cadastro.json"])
        self.assertEqual(os.stat(self.s.path("jabra")).st_mode & 0o777, 0o600)

    def test_a_failure_never_stops_the_program(self):
        with mock.patch.object(self.s, "activate", side_effect=RuntimeError("x")), mock.patch("builtins.print") as p:
            ms.at_start(self.s, "jabra")
        self.assertIn("failed", p.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
