"""The smoke boot is the last gate before an image is compressed and published. build.sh runs `cleanup` (which needs
`set +e`) right before it: a failing smoke boot must still stop the build (found 21/12: v0.5.0 was published after
"smoke boot: FAILED" because errexit stayed off). build.sh needs root and loop devices, so this runs its real
close-and-smoke lines against a fake smoke_boot.sh. It also keeps the smoke checks from asking systemd inside the
container, which does not answer there (a false "ssh not active" with sshd listening)."""

import subprocess
import tempfile
import unittest
from pathlib import Path

IMAGE = Path(__file__).resolve().parents[1]
BUILD = (IMAGE / "build.sh").read_text()
SMOKE = (IMAGE / "smoke_boot.sh").read_text()


def _function(name: str) -> str:
    start = BUILD.index(f"{name}() ")
    ends = [i for i in (BUILD.find("\n}\n", start), BUILD.find("\n)\n", start)) if i != -1]
    return BUILD[start:min(ends) + 3]


def _close_and_smoke(exit_code: int) -> subprocess.CompletedProcess:
    block = BUILD[BUILD.index('echo "== close"'):BUILD.index('echo "== compress and manifest"')]
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "smoke_boot.sh").write_text(f"#!/bin/sh\nexit {exit_code}\n")
        (Path(d) / "e2fsck").write_text("#!/bin/sh\nexit 0\n")
        (Path(d) / "e2fsck").chmod(0o755)
        script = (f'set -euo pipefail\nSUDO=""; MNT={d}/mnt; LOOP=""; IMG={d}/x.img; HERE={d}\n'
                  f'export PATH="{d}:$PATH"\n{_function("cleanup")}\ntrap cleanup EXIT\n{block}\necho REACHED_COMPRESS\n')
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True)


class TestSmokeIsAGate(unittest.TestCase):
    def test_a_failing_smoke_boot_stops_the_build(self):
        r = _close_and_smoke(1)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("REACHED_COMPRESS", r.stdout)

    def test_a_passing_smoke_boot_goes_on_to_compress(self):
        r = _close_and_smoke(0)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("REACHED_COMPRESS", r.stdout)

    def test_the_build_still_fails_on_errors_after_the_close(self):
        # cleanup is for the traps and the close; it must not leave errexit off for the rest of the script
        r = subprocess.run(["bash", "-c", f'set -e\nSUDO=""; MNT=/nonexistent; LOOP=""\n{_function("cleanup")}\n'
                           'cleanup\nfalse\necho SURVIVED'], capture_output=True, text=True)
        self.assertNotIn("SURVIVED", r.stdout)


class TestSmokeChecks(unittest.TestCase):
    def test_nothing_asks_systemd_inside_the_container(self):
        self.assertNotIn("in_c systemctl", SMOKE, "systemctl through nsenter cannot reach the container's systemd")

    def test_ssh_is_judged_by_its_port(self):
        self.assertRegex(SMOKE, r"ss -ltn.*':22 '.*ssh not (listening|active)")


if __name__ == "__main__":
    unittest.main()
