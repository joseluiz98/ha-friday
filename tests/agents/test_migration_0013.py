"""Migration 0013 (26/12): removes the folder that the onnxruntime telemetry wrote, and nothing else."""
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIG = ROOT / "satellite" / "migrations" / "0013_onnxruntime_telemetry.sh"
LEFT = ".cache/Microsoft/DeveloperTools/.onnxruntime"


def run(root):
    env = {"FRIDAY_OTA_ROOT": str(root), "PATH": "/usr/bin:/bin"}
    return subprocess.run(["bash", str(MIG)], env=env, capture_output=True, text=True)


def test_removes_only_the_telemetry_folder_and_runs_twice(tmp_path):
    keep = []
    for home in ("home/jose", "root"):
        folder = tmp_path / home / LEFT
        folder.mkdir(parents=True)
        (folder / "deviceid").write_text("x")
        for other in (folder.parent / "other", tmp_path / home / ".cache" / "pip"):
            other.mkdir(parents=True)
            keep.append(other)
    for _ in range(2):
        r = run(tmp_path)
        assert r.returncode == 0, r.stderr
        assert not (tmp_path / "home/jose" / LEFT).exists() and not (tmp_path / "root" / LEFT).exists()
        assert all(p.is_dir() for p in keep)


def test_nothing_to_remove_is_ok(tmp_path):
    assert run(tmp_path).returncode == 0
    assert not list(tmp_path.iterdir())


def test_is_executable():
    assert os.access(MIG, os.X_OK)


def test_a_folder_that_cannot_be_removed_does_not_stop_the_update(tmp_path):
    fake = tmp_path / "rm"  # the tests run as root, so permissions would not stop the real rm
    fake.write_text("#!/bin/sh\nexit 1\n")
    fake.chmod(0o755)
    env = {"FRIDAY_OTA_ROOT": str(tmp_path), "PATH": f"{tmp_path}:/usr/bin:/bin"}
    r = subprocess.run(["bash", str(MIG)], env=env, capture_output=True, text=True)
    assert r.returncode == 0 and "could not remove" in r.stderr
