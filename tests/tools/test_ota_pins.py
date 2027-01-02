"""The ota pins that a requirements file repeats must equal the lock and the image's pip install line.

Each row of OTA_PAIRS is (requirements file, lock file). Each pin that a Dockerfile still writes inline is compared to its file
(DOCKERFILE_OF); what it reads with `-r` has nothing to compare. A Dependabot PR that moves one of the copies therefore
fails until the others move too.
"""
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import check_third_party as ctp  # noqa: E402
import refresh_locks as rl  # noqa: E402

OTA_PAIRS = (("voice_gateway/requirements-ota.txt", "voice_gateway/requirements.lock"),
             ("agents/server/requirements-ota.txt", "agents/server/requirements.lock"))
# The image that tests the Python sets writes its pytest inline: with another one than CI, tests that are green here could
# fail there, and then no set passes.
TESTS_IMAGE = "agents/server/friday_server_agent/system_ota/image/Dockerfile"
TESTS_LOCK = "requirements_test.lock"
DOCKERFILE_OF = {"voice_gateway/requirements-ota.txt": "server/image/Dockerfile"}
PIN_IN_LINE = re.compile(r'"?([A-Za-z0-9][\w.-]*)(\[[^\]"\s]*\])?==([\w.+!-]+)"?')


def _dockerfile_pip_pins(text):
    """(normalized name, extras, version) of each pin on a logical line that runs pip install."""
    out = []
    for _, line in ctp._logical_lines(text):
        if "pip install" in line and not line.lstrip().startswith("#"):
            out.extend((ctp.norm(m[1]), m[2] or "", m[3]) for m in PIN_IN_LINE.finditer(line))
    return out


def ota_problems(root, requirements, lock, dockerfile=None):
    """Each difference between the requirements file, the lock and (when it pins inline) the Dockerfile."""
    problems = []
    req_text = (root / requirements).read_text(encoding="utf-8")
    lock_pins = {name: version for name, _, version in rl.pins((root / lock).read_text(encoding="utf-8").splitlines(True)).values()}
    req_pins = {}
    for name, extras, version in rl.pins(req_text.splitlines(keepends=True)).values():
        req_pins[name] = (extras, version)
        if lock_pins.get(name) != version:
            problems.append(f"{requirements}: {name}=={version} is not the version of {lock} "
                            f"({lock_pins.get(name, 'absent')})")
    if dockerfile is None:
        return problems
    text = (root / dockerfile).read_text(encoding="utf-8")
    for name, extras, version in _dockerfile_pip_pins(text):
        if req_pins.get(name) != (extras, version):
            problems.append(f"{dockerfile}: {name}{extras}=={version} is not the line of {requirements} "
                            f"({req_pins.get(name, 'absent')})")
    return problems


class OtaPinTests(unittest.TestCase):
    def tree(self, files):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for rel, text in files.items():
            path = Path(tmp.name, rel)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return Path(tmp.name)

    def test_the_real_copies_agree_with_their_lock_and_the_image(self):
        for requirements, lock in OTA_PAIRS:
            with self.subTest(requirements=requirements):
                self.assertEqual(ota_problems(ROOT, requirements, lock, DOCKERFILE_OF.get(requirements)), [])

    def test_every_ota_file_has_its_lock_here(self):
        found = {str(path.relative_to(ROOT)) for depth in ("*", "*/*") for path in ROOT.glob(f"{depth}/requirements-ota.txt")}
        self.assertEqual(found, {requirements for requirements, _ in OTA_PAIRS})

    def test_the_image_of_the_python_tests_has_the_pytest_of_ci(self):
        pins = _dockerfile_pip_pins((ROOT / TESTS_IMAGE).read_text(encoding="utf-8"))
        self.assertIn("pytest", {name for name, _, _ in pins})
        self.assertEqual(ota_problems(ROOT, TESTS_LOCK, TESTS_LOCK, TESTS_IMAGE), [])

    def test_a_pin_that_differs_from_the_lock_fails(self):
        root = self.tree({"req.txt": "pipecat-ai[google]==1.13.0\n", "lock.lock": "pipecat-ai==1.12.0\n"})
        problems = ota_problems(root, "req.txt", "lock.lock")
        self.assertTrue(any("pipecat-ai" in p for p in problems), problems)

    def test_an_inline_pin_of_the_image_that_differs_from_the_file_fails(self):
        files = {"req.txt": "pipecat-ai[google,webrtc]==1.12.0\n", "lock.lock": "pipecat-ai==1.12.0\n",
                 "Dockerfile": 'RUN /opt/pc/bin/pip install -c /x "pipecat-ai[google,webrtc,mcp]==1.12.0" \\\n'
                               '      "livekit==0.1"\n'}
        root = self.tree(files)
        problems = ota_problems(root, "req.txt", "lock.lock", "Dockerfile")
        self.assertTrue(any("Dockerfile" in p and "pipecat-ai" in p for p in problems), problems)

    def test_an_image_that_reads_the_file_with_dash_r_passes(self):
        files = {"req.txt": "pipecat-ai[google,webrtc]==1.12.0\n", "lock.lock": "pipecat-ai==1.12.0\n",
                 "Dockerfile": "RUN /opt/pc/bin/pip install -c /x -r requirements-ota.txt\n"}
        root = self.tree(files)
        self.assertEqual(ota_problems(root, "req.txt", "lock.lock", "Dockerfile"), [])

    def test_an_inline_pin_beside_dash_r_is_still_compared(self):
        files = {"req.txt": "pipecat-ai==1.12.0\n", "lock.lock": "pipecat-ai==1.12.0\n",
                 "Dockerfile": 'RUN /x/pip install -c /y -r requirements-ota.txt "pipecat-ai==1.11.0"\n'}
        root = self.tree(files)
        self.assertTrue(ota_problems(root, "req.txt", "lock.lock", "Dockerfile"))

    def test_a_commented_pip_line_is_ignored(self):
        files = {"req.txt": "pipecat-ai==1.12.0\n", "lock.lock": "pipecat-ai==1.12.0\n",
                 "Dockerfile": '# pip install "pipecat-ai==1.11.0"\nRUN /x/pip install -r requirements-ota.txt\n'}
        root = self.tree(files)
        self.assertEqual(ota_problems(root, "req.txt", "lock.lock", "Dockerfile"), [])

    def test_an_image_with_the_same_inline_pins_passes(self):
        files = {"req.txt": "pipecat-ai[google,webrtc]==1.12.0\n", "lock.lock": "pipecat-ai==1.12.0\n",
                 "Dockerfile": 'RUN /x/pip install -c /y "pipecat-ai[google,webrtc]==1.12.0"\n'}
        root = self.tree(files)
        self.assertEqual(ota_problems(root, "req.txt", "lock.lock", "Dockerfile"), [])


if __name__ == "__main__":
    unittest.main()
