import json, os, tempfile, unittest
import config_names as n
import configuracao as c


class TestFile(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory(); self.addCleanup(self.d.cleanup)
        self.p, self.house = os.path.join(self.d.name, "config.json"), os.path.join(self.d.name, "house.json")
        self.cfg = dict(c.carregar(self.p, casa=self.house), limiar_palavra=0.42, limiar_palavra_manual=True,
                        mudo=True, comodo="Oficina")
        c.gravar(self.p, self.cfg)

    def raw(self):
        with open(self.p) as f:
            return json.load(f)

    def write(self, data, path=None):
        with open(path or self.p, "w") as f:
            json.dump(data, f)

    def load(self):
        return c.carregar(self.p, casa=self.house)

    def test_the_file_has_both_names_and_a_rollback_finds_every_value(self):
        raw = self.raw()
        self.assertEqual((raw["wake_threshold"], raw["mute"], raw["room"]), (0.42, True, "Oficina"))
        for old, english in n.NAMES.items():
            if old in self.cfg and old != "senha_porta_local":  # the password has one name only (below)
                self.assertEqual(raw[old], self.cfg[old], old)
                self.assertIn(english, raw)
        self.assertEqual(raw["senha_porta_local"], self.cfg["senha_porta_local"])
        word = raw["extra_wake_words"][0]
        self.assertEqual((word["name"], word["mode"], word["patience"]), ("sexta_feira", "active", 2))
        self.assertEqual(raw["friday_mode"], "active")
        self.assertEqual(raw["sounds"]["start"], raw["sons"]["inicio"])

    def test_round_trip(self):
        self.assertEqual(self.load(), self.cfg)

    def test_a_change_made_by_an_older_program_wins(self):
        self.write(dict(self.raw(), mudo=False))
        self.assertIs(self.load()["mudo"], False)

    def test_a_file_with_only_english_names_gives_the_same_settings(self):
        data = {k: v for k, v in self.raw().items() if k not in n.NAMES}
        self.write(dict(data, local_port_password=self.cfg["senha_porta_local"]))  # the password, by hand
        self.assertEqual(self.load(), self.cfg)

    def test_the_password_has_no_english_name_in_the_file(self):
        # a rollback's older program shows every key of the file except its password: an English copy would leak
        raw = self.raw()
        self.assertEqual(raw["senha_porta_local"], self.cfg["senha_porta_local"])
        self.assertNotIn("local_port_password", raw)

    def test_a_file_with_only_the_english_password_loads_it(self):
        data = {k: v for k, v in self.raw().items() if k != "senha_porta_local"}
        self.write(dict(data, local_port_password="senha-ingles"))
        self.assertEqual(self.load()["senha_porta_local"], "senha-ingles")

    def test_a_file_from_this_branch_loses_the_english_password_at_the_next_write(self):
        self.write(dict(self.raw(), local_port_password="senha-de-uma-build"))
        c.gravar(self.p, self.load())
        self.assertNotIn("local_port_password", self.raw())
        self.assertEqual(self.raw()["senha_porta_local"], self.cfg["senha_porta_local"])

    def test_a_file_with_only_old_names_loads(self):  # every satellite on the day of the update
        self.write({k: v for k, v in self.raw().items() if k not in n.NAMES.values()})
        self.assertEqual(self.load(), self.cfg)

    def test_the_house_file_can_be_in_english(self):
        os.unlink(self.p)
        self.write({"gateway_address": "https://h"}, self.house)
        self.assertEqual(self.load()["endereco_friday"], "https://h")

    def test_a_retired_setting_leaves_the_file(self):
        self.write(dict(self.raw(), volume_sons=-12))
        c.gravar(self.p, self.load())
        self.assertNotIn("volume_sons", self.raw())


    def test_the_old_block_wins_inside_sons_and_extra_words(self):
        self.write(dict(self.raw(),
                        sons={"inicio": "antigo.wav"}, sounds={"start": "novo.wav"},
                        palavras_extras=[{"nome": "sexta_feira", "arquivo": "/m/sexta_feira.onnx", "limiar": 0.4,
                                          "modo": "sombra"}],
                        extra_wake_words=[{"name": "sexta_feira", "file": "/m/sexta_feira.onnx", "threshold": 0.9,
                                           "mode": "active"}]))
        cfg = self.load()
        self.assertEqual(cfg["sons"]["inicio"], "antigo.wav")
        self.assertEqual((cfg["palavras_extras"][0]["limiar"], cfg["palavras_extras"][0]["modo"]), (0.4, "sombra"))


class TestTwice(unittest.TestCase):
    def test_a_top_level_setting_under_both_names(self):
        self.assertEqual(n.twice({"mudo": True, "mute": False}), ["mute"])

    def test_a_setting_of_a_wake_word_under_both_names_in_either_list(self):
        self.assertEqual(n.twice({"extra_wake_words": [{"threshold": 0.4, "limiar": 0.5}]}),
                         ["extra_wake_words.threshold"])
        self.assertEqual(n.twice({"palavras_extras": [{"name": "x", "threshold": 0.4, "limiar": 0.5}]}),
                         ["extra_wake_words.threshold"])

    def test_each_name_once_and_sorted(self):
        changes = {"mudo": True, "mute": False, "extra_wake_words": [{"threshold": 1, "limiar": 1, "mode": 1, "modo": 1},
                                                                     {"threshold": 2, "limiar": 2}]}
        self.assertEqual(n.twice(changes),
                         ["extra_wake_words.mode", "extra_wake_words.threshold", "mute"])

    def test_odd_input_gives_nothing_and_does_not_raise(self):
        for changes in (None, [1], "mute", {"palavras_extras": "x"}, {"extra_wake_words": {"threshold": 1}},
                        {"palavras_extras": [1, {"limiar": 0.5}]}, {"mudo": True}):
            self.assertEqual(n.twice(changes), [], changes)


class TestTable(unittest.TestCase):
    def test_no_two_settings_share_a_name(self):
        self.assertEqual(len(set(n.NAMES.values())), len(n.NAMES))
        self.assertFalse(set(n.NAMES.values()) & set(c.PADROES))

    def test_message(self):
        self.assertEqual(n.message("limiar_palavra: fora de 0.05..0.99"), "wake_threshold: fora de 0.05..0.99")
        self.assertEqual(n.message("volume: fora de 0..11"), "volume: fora de 0..11")

    def test_a_refused_name_comes_out_in_english(self):
        self.assertEqual(n.message("chave não alterável: sons"), "chave não alterável: sounds")
        self.assertEqual(n.message("chave não alterável: senha_porta_local"),
                         "chave não alterável: local_port_password")
        self.assertEqual(n.message("chave não alterável: nao_existe"), "chave não alterável: nao_existe")


if __name__ == "__main__":
    unittest.main()
