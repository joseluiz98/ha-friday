"""onnxruntime >= 1.29 starts a Microsoft telemetry uploader at import unless ORT_DISABLE_TELEMETRY=1 is already in the
environment. Every process tree of ours that can import it carries the variable."""
import re
from pathlib import Path

from friday_server_agent import wake_rates

ROOT = Path(__file__).resolve().parents[2]
VAR = "ORT_DISABLE_TELEMETRY=1"
NO_ONNXRUNTIME = {"server/aec/Dockerfile"}  # numpy, scipy and livekit only
# tools/ is offline analysis, except the image that the VM runs by itself at night
PRODUCTION_TOOLS = ["tools/wakeword/trainer/Dockerfile"]


def read(path):
    return (ROOT / path).read_text(encoding="utf-8")


def files(pattern):
    return sorted(str(p.relative_to(ROOT)) for d in ("agents", "satellite", "server", "tools", "voice_gateway", "brain")
                  for p in (ROOT / d).rglob(pattern))


def test_every_unit_that_runs_a_venv_python_has_the_variable():
    units = [u for u in files("*.service") if re.search(r"^Exec\w+=.*venv/bin/python", read(u), re.M)]
    assert len(units) >= 5, units
    assert [u for u in units if f"\nEnvironment={VAR}\n" not in read(u)] == []


def test_every_container_image_has_the_variable():
    images = [d for d in files("Dockerfile") if not d.startswith("tools/") and d not in NO_ONNXRUNTIME]
    images += PRODUCTION_TOOLS
    assert len(images) >= 3, images
    assert [d for d in images if not re.search(rf"^ENV {VAR}\b", read(d), re.M)] == []


def test_the_job_containers_get_it_from_the_run_too():
    # their images are built by hand, so an old image must not depend on its own ENV
    for cmd in (wake_rates.score_command("/j", "sat", 0.5), wake_rates.asr_command("/j", "sat")):
        assert cmd[cmd.index(VAR) - 1] == "-e"
    assert f"docker run --rm -e {VAR} " in read("tools/wakeword/wwt/featcache_nightly.sh")


def test_the_image_build_sets_it_before_it_imports_inside_the_image():
    build = read("satellite/image/customize-chroot.sh")
    assert build.index(f"export {VAR}") < build.index("import openwakeword")
    checks = [line for line in read("satellite/image/verify_image.sh").splitlines() if 'chroot "$MNT" $PY' in line]
    assert checks and all(VAR in line for line in checks)
