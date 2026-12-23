"""scripts/check_third_party.py and friday_agent_core.third_party: the inventory of third-party items (spec §10).

Each check runs on a small false repository built in a temporary folder; the last test runs it on the real one.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "agents" / "common"))
import check_third_party as ctp  # noqa: E402
from friday_agent_core import third_party as tp  # noqa: E402


def item(name, kind, target="satellite", mode="auto", source="upstream of the test", test="a test",
         way_back="the previous set", board=None, stage=1):
    return {"name": name, "target": target, "kind": kind, "source": source, "mode": mode, "test": test,
            "way_back": way_back, "board": board, "stage": stage}


class FalseRepo:
    """A temporary repository: `files` maps a path to its text; the inventory and the vault manifest are written too."""

    def __init__(self, files, items=(), vault=None):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        for rel, text in files.items():
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        (self.root / "third_party.json").write_text(
            json.dumps({"schema": 1, "items": list(items)}), encoding="utf-8")
        (self.root / "vault").mkdir(exist_ok=True)
        (self.root / "vault" / "manifest.json").write_text(json.dumps({"files": vault or {}}), encoding="utf-8")

    def check(self):
        return ctp.check(self.root)

    def close(self):
        self._tmp.cleanup()


class CheckTests(unittest.TestCase):
    def repo(self, files, items=(), vault=None):
        r = FalseRepo(files, items, vault)
        self.addCleanup(r.close)
        return r

    def test_declared_fake_repo_passes(self):
        r = self.repo({
            "satellite/image/customize-chroot.sh": "apt-get install -y -q --no-install-recommends curl\n",
            "satellite/program/app.py": "import directlib\n",
            "satellite/program/requirements.lock": "directlib==1.0\n",
            "satellite/image/build.sh": 'BASE=https://example.org/dl/image-2026.img.xz\ncurl -fL -o "$F" "$BASE"\n',
        }, items=[item("curl", "apt"), item("directlib", "pip"),
                  item("example base image", "image", source="https://example.org/dl/image-2026.img.xz")])
        self.assertEqual(r.check(), [])

    def test_new_apt_package_without_declaration_fails(self):
        r = self.repo({"satellite/image/customize-chroot.sh":
                       "apt-get install -y -q --no-install-recommends curl \\\n  newpkg\n"},
                      items=[item("curl", "apt")])
        problems = r.check()
        self.assertTrue(any("newpkg" in p for p in problems), problems)

    def test_new_pip_line_in_a_lock_fails_only_when_direct(self):
        files = {"satellite/program/requirements.lock": "directlib==1.0\nindirectlib==2.0\n",
                 "satellite/program/app.py": "import directlib\n"}
        problems = self.repo(files).check()
        self.assertTrue(any("directlib" in p for p in problems), problems)
        self.assertFalse(any("indirectlib" in p for p in problems), problems)
        self.assertEqual(self.repo(files, items=[item("directlib", "pip")]).check(), [])

    def test_curl_of_a_binary_fails(self):
        r = self.repo({"satellite/image/fetch.sh":
                       'curl -fL -o "$OUT" "https://example.org/files/thing-2026.img.xz"\n'})
        problems = r.check()
        self.assertTrue(any("thing-2026.img.xz" in p for p in problems), problems)

    def test_vault_file_with_a_public_source_fails(self):
        vault = {"satellite/program/vendor/v.onnx": {"sha256": "0", "size": 1,
                                                     "source": "https://example.org/v.onnx (MIT)"}}
        problems = self.repo({}, vault=vault).check()
        self.assertTrue(any("satellite/program/vendor/v.onnx" in p for p in problems), problems)
        declared = [item("satellite/program/vendor/v.onnx", "file", stage=2, mode="notice")]
        self.assertEqual(self.repo({}, items=declared, vault=vault).check(), [])

    def test_incomplete_item_fails(self):
        empty_source = item("curl", "apt", source="")
        no_way_back = item("curl", "apt")
        del no_way_back["way_back"]
        for bad, field in ((empty_source, "source"), (no_way_back, "way_back")):
            with self.subTest(field=field):
                problems = self.repo({}, items=[bad]).check()
                self.assertTrue(any(field in p and "curl" in p for p in problems), problems)

    def test_declared_item_that_nothing_uses_fails(self):
        problems = self.repo({}, items=[item("unused-pkg", "apt")]).check()
        self.assertTrue(any("unused-pkg" in p for p in problems), problems)

    def test_satellite_apt_items_count_as_installed_when_the_image_reads_the_list(self):
        script = 'apt-get install -y -q $(cat "$P/apt-packages.txt")\n'
        items = [item("curl", "apt")]
        self.assertEqual(self.repo({"satellite/image/customize-chroot.sh": script}, items=items).check(), [])
        self.assertTrue(any("curl" in p for p in self.repo({}, items=items).check()))

    def test_undeclared_base_image_of_a_dockerfile_fails(self):
        r = self.repo({"server/image/Dockerfile": "FROM python:3.13-slim\nRUN echo\n"})
        problems = r.check()
        self.assertTrue(any("python:3.13-slim" in p for p in problems), problems)

    def test_pip_name_in_a_dockerfile_needs_declaration(self):
        dockerfile = 'FROM python:3.13-slim\nRUN pip install --no-cache-dir "faster-whisper==1.2.1" numpy==2.5.4\n'
        problems = self.repo({"server/asr/Dockerfile": dockerfile}, items=[item("numpy", "pip", target="server")]).check()
        self.assertTrue(any("faster-whisper" in p for p in problems), problems)
        self.assertFalse(any("numpy" in p for p in problems), problems)

    def test_the_satellite_list_is_the_old_list_plus_the_two_new_packages(self):
        """The image installed these 15 packages by hand in customize-chroot.sh before the inventory; 2 are new (spec §8.1)."""
        before = ["python3", "python3-venv", "python3-pip", "alsa-utils", "libasound2-plugins", "libportaudio2",
                  "libusb-1.0-0", "rsync", "openssh-client", "libavahi-compat-libdnssd1", "libpipewire-0.3-0",
                  "ca-certificates", "curl", "xz-utils", "network-manager"]
        inventory = tp.load(ROOT / "third_party.json")
        self.assertEqual(tp.required_packages(inventory, None), sorted(before + ["dpkg-repack", "python3-usb"]))

    def test_the_real_repository_passes(self):
        self.assertEqual(ctp.check(ROOT), [])


class ThirdPartyModuleTests(unittest.TestCase):
    def test_required_packages_are_the_common_ones_plus_the_board(self):
        items = [item("a", "apt", board=None), item("b", "apt", board="jabra"), item("c", "apt", board="xvf3800"),
                 item("d", "apt", target="server"), item("e", "pip", board=None), item("a", "apt", board=None)]
        self.assertEqual(tp.required_packages(items, "jabra"), ["a", "b"])
        self.assertEqual(tp.required_packages(items, "xvf3800"), ["a", "c"])
        self.assertEqual(tp.required_packages(items, None), ["a"])

    def test_declared_files_are_the_file_items_of_the_satellite(self):
        items = [item("satellite/program/vendor/x.py", "file", stage=2, mode="notice"),
                 item("server/thing", "file", target="server", stage=2),
                 item("curl", "apt")]
        self.assertEqual(tp.declared_files(items), ["satellite/program/vendor/x.py"])

    def test_load_reads_schema_one_and_refuses_other_schemas(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "third_party.json"
            path.write_text(json.dumps({"schema": 1, "items": [item("curl", "apt")]}), encoding="utf-8")
            self.assertEqual(tp.load(path)[0]["name"], "curl")
            path.write_text(json.dumps({"schema": 2, "items": []}), encoding="utf-8")
            with self.assertRaises(ValueError):
                tp.load(path)


if __name__ == "__main__":
    unittest.main()
