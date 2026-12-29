"""Migration 0012 (29/12): the USB driver option for the XVF3800, written to the kernel command line."""
import subprocess
from pathlib import Path

import pytest

MIG = Path(__file__).resolve().parents[2] / "satellite" / "migrations" / "0012_usb_audio_driver.sh"
LINE = "console=tty1 root=PARTUUID=00000000-02 rootfstype=ext4 rootwait"
OPT = "dwc_otg.fiq_fsm_mask=0xB"


def run(root):
    return subprocess.run(["bash", str(MIG)], env={"FRIDAY_OTA_ROOT": str(root), "PATH": "/usr/bin:/bin"},
                          capture_output=True, text=True)


def boot(tmp_path, text):
    f = tmp_path / "boot" / "firmware" / "cmdline.txt"
    f.parent.mkdir(parents=True)
    f.write_text(text)
    return f


@pytest.mark.parametrize("text", [LINE + "\n", LINE, LINE + " \n", LINE + "\n\n"])
def test_adds_the_option_to_the_one_line(tmp_path, text):
    f = boot(tmp_path, text)
    r = run(tmp_path)
    assert r.returncode == 0, r.stderr
    assert f.read_text() == f"{LINE} {OPT}\n"
    assert (f.parent / "cmdline.txt.friday.bak").read_text() == text
    assert not (f.parent / "cmdline.txt.new").exists()
    assert run(tmp_path).returncode == 0 and f.read_text() == f"{LINE} {OPT}\n"   # idempotent


@pytest.mark.parametrize("text", ["", "console=tty1 rootwait\n", LINE + "\nsecond line\n",
                                  LINE + " dwc_otg.fiq_fsm_mask=0x7\n"])
def test_leaves_an_unknown_or_chosen_line_alone(tmp_path, text):
    f = boot(tmp_path, text)
    assert run(tmp_path).returncode == 0
    assert f.read_text() == text


def test_no_boot_partition_never_blocks_an_update(tmp_path):
    assert run(tmp_path).returncode == 0
