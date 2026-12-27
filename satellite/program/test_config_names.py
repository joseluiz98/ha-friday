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
            if old in self.cfg:
                self.assertEqual(raw[old], self.cfg[old], old)
                self.assertIn(english, raw)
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
        self.write({k: v for k, v in self.raw().items() if k not in n.NAMES})
        self.assertEqual(self.load(), self.cfg)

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


class TestTable(unittest.TestCase):
    def test_no_two_settings_share_a_name(self):
        self.assertEqual(len(set(n.NAMES.values())), len(n.NAMES))
        self.assertFalse(set(n.NAMES.values()) & set(c.PADROES))

    def test_message(self):
        self.assertEqual(n.message("limiar_palavra: fora de 0.05..0.99"), "wake_threshold: fora de 0.05..0.99")
        self.assertEqual(n.message("volume: fora de 0..11"), "volume: fora de 0..11")


if __name__ == "__main__":
    unittest.main()
