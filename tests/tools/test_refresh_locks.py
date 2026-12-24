"""scripts/refresh_locks.py: the lock files move to the newest versions the resolver allows, and no library goes down.

The uv call is replaced by a fake that answers from a dict; no test uses the network. Each test builds a small false
repository in a temporary folder.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import refresh_locks as rl  # noqa: E402

SERVER = rl.Group(target="server", platform="x86_64-manylinux_2_40", locks=("voice_gateway/requirements.lock",))
SATELLITE = rl.Group(target="satellite", platform="aarch64-manylinux_2_40",
                     locks=("satellite/program/requirements.lock", "satellite/image/requirements.lock"))


def item(name, target="server", mode="auto"):
    return {"name": name, "kind": "pip", "target": target, "mode": mode}


class FalseRepo:
    def __init__(self, locks, items=()):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        inventory = self.root / rl.INVENTORY
        inventory.parent.mkdir(parents=True)
        inventory.write_text(json.dumps({"schema": 1, "items": list(items)}), encoding="utf-8")
        for rel, text in locks.items():
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def close(self):
        self._tmp.cleanup()

    def read(self, rel):
        return (self.root / rel).read_text(encoding="utf-8")


class FakeUv:
    """Answers each call with `answer` and keeps the requests it was given."""

    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def __call__(self, requirements, platform):
        self.calls.append((requirements, platform))
        return self.answer


class RefreshTests(unittest.TestCase):
    def repo(self, locks, items=()):
        r = FalseRepo(locks, items)
        self.addCleanup(r.close)
        return r

    def test_it_reads_only_public_sources(self):
        text = (ROOT / "scripts" / "refresh_locks.py").read_text(encoding="utf-8")
        for private in ("/config", "/opt/", "/srv/", "/share", "/root", "/homeassistant", "192.168.", "satellites.json"):
            with self.subTest(private=private):
                self.assertNotIn(private, text)

    def test_the_pins_of_the_ota_items_do_not_move(self):
        repo = self.repo({"voice_gateway/requirements.lock": "pipecat-ai==1.12.0\nnumpy==2.4.6\n"},
                         items=[item("pipecat-ai", mode="ota"), item("numpy")])
        fake = FakeUv("pipecat-ai==1.13.0\nnumpy==2.5.0\n")
        changes, texts = rl.plan_group(repo.root, SERVER, fake)
        request = fake.calls[0][0]
        self.assertIn("pipecat-ai==1.12.0\n", request)
        self.assertIn("numpy>=2.4.6\n", request)
        self.assertEqual(texts["voice_gateway/requirements.lock"], "pipecat-ai==1.12.0\nnumpy==2.5.0\n")
        self.assertEqual(changes, ["voice_gateway/requirements.lock: numpy 2.4.6 -> 2.5.0"])

    def test_a_library_never_goes_down(self):
        repo = self.repo({"voice_gateway/requirements.lock": "numpy==2.4.6\n"}, items=[item("numpy")])
        with self.assertRaises(rl.RefreshError):
            rl.plan_group(repo.root, SERVER, FakeUv("numpy==2.3.0\n"))

    def test_versions_are_compared_by_their_numbers(self):
        repo = self.repo({"voice_gateway/requirements.lock": "numpy==2.10.0\n"}, items=[item("numpy")])
        with self.assertRaises(rl.RefreshError):
            rl.plan_group(repo.root, SERVER, FakeUv("numpy==2.9.0\n"))

    def test_comments_order_and_extras_are_kept_and_a_library_without_a_new_version_stays(self):
        lock = "# header\nuvicorn[standard]==0.30.0  # via x\n\naiohttp==3.14.5\n"
        repo = self.repo({"voice_gateway/requirements.lock": lock})
        changes, texts = rl.plan_group(repo.root, SERVER, FakeUv("uvicorn==0.31.0\naiohttp==3.14.5\n"))
        self.assertEqual(texts["voice_gateway/requirements.lock"],
                         "# header\nuvicorn[standard]==0.31.0  # via x\n\naiohttp==3.14.5\n")
        self.assertEqual(len(changes), 1)

    def test_the_locks_of_one_satellite_environment_resolve_together_with_one_floor(self):
        repo = self.repo({"satellite/program/requirements.lock": "numpy==2.4.6\nav==17.1.0\n",
                          "satellite/image/requirements.lock": "numpy==2.4.5\nzeroconf==0.150.0\n"})
        fake = FakeUv("numpy==2.5.0\nav==17.1.0\nzeroconf==0.151.0\n")
        changes, texts = rl.plan_group(repo.root, SATELLITE, fake)
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(fake.calls[0][1], "aarch64-manylinux_2_40")
        self.assertEqual(fake.calls[0][0].count("numpy>="), 1)
        self.assertIn("numpy>=2.4.6\n", fake.calls[0][0])
        self.assertEqual(texts["satellite/program/requirements.lock"], "numpy==2.5.0\nav==17.1.0\n")
        self.assertEqual(texts["satellite/image/requirements.lock"], "numpy==2.5.0\nzeroconf==0.151.0\n")
        self.assertEqual(len(changes), 3)

    def test_a_group_with_nothing_new_plans_no_change(self):
        repo = self.repo({"voice_gateway/requirements.lock": "numpy==2.4.6\n"})
        changes, texts = rl.plan_group(repo.root, SERVER, FakeUv("numpy==2.4.6\n"))
        self.assertEqual(changes, [])
        self.assertEqual(texts, {})

    def test_uv_is_asked_for_final_versions_and_binary_wheels_except_the_source_only_names(self):
        done = mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(rl.subprocess, "run", return_value=done) as run:
            rl.uv_compile("numpy>=2.4.6\n", "x86_64-manylinux_2_40")
        argv = run.call_args[0][0]
        self.assertEqual(argv[argv.index("--prerelease") + 1], "explicit")
        self.assertEqual(argv[argv.index("--only-binary") + 1], ":all:")
        self.assertEqual(argv[argv.index("--no-binary") + 1], "docopt")
        self.assertEqual(argv[argv.index("--exclude-newer") + 1], "7 days")
        self.assertEqual(argv[argv.index("--python-platform") + 1], "x86_64-manylinux_2_40")

    def test_a_final_version_in_the_lock_never_becomes_a_pre_release(self):
        repo = self.repo({"voice_gateway/requirements.lock": "numpy==2.4.6\n"}, items=[item("numpy")])
        with self.assertRaises(rl.RefreshError):
            rl.plan_group(repo.root, SERVER, FakeUv("numpy==2.5.0rc1\n"))

    def test_a_pre_release_in_the_lock_may_stay_one(self):
        repo = self.repo({"voice_gateway/requirements.lock": "numpy==2.5.0rc1\n"}, items=[item("numpy")])
        changes, _ = rl.plan_group(repo.root, SERVER, FakeUv("numpy==2.5.0rc1\n"))
        self.assertEqual(changes, [])

    def test_uv_missing_is_a_clear_exit_two(self):
        with mock.patch.object(rl.shutil, "which", return_value=None), \
                mock.patch.object(rl.sys, "stderr"):
            self.assertEqual(rl.main([]), 2)
            self.assertEqual(rl.main(["--check"]), 2)


if __name__ == "__main__":
    unittest.main()
