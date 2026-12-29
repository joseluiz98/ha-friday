"""Nightly upload (satellite/sync/sync_recordings.sh): the VM host key is pinned (plan 2026-11-18 Task 3).

`ssh`, `rsync`, `nice`, `ionice` and `sleep` are fakes on PATH; HOME and TMPDIR are the test's own folders."""
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "satellite" / "sync" / "sync_recordings.sh"

FAKES = {
    "rsync": '#!/bin/bash\nprintf "%s\\n" "$*" >> "$FAKE_LOG"\nexit "${FAKE_RC:-0}"\n',
    "ssh": '#!/bin/bash\necho "ssh $*" >> "$FAKE_LOG"\nexit 0\n',
    "nice": '#!/bin/bash\nshift 2\nexec "$@"\n',  # nice -n 19 <cmd...>
    "ionice": '#!/bin/bash\nshift 1\nexec "$@"\n',  # ionice -c3 <cmd...>
    "sleep": "#!/bin/bash\nexit 0\n",
}


def env_for(tmp_path, rc=0, known_hosts=True, legacy_known_hosts=False):
    home, bins, tmp = tmp_path / "home", tmp_path / "bin", tmp_path / "tmp"
    for d in (home / ".ssh", home / "gravacoes", home / "vozes", bins, tmp):
        d.mkdir(parents=True, exist_ok=True)
    for name, body in FAKES.items():
        p = bins / name
        p.write_text(body)
        p.chmod(p.stat().st_mode | stat.S_IXUSR)
    if known_hosts:
        (home / ".ssh" / "known_hosts_satsync").write_text("vm.test ssh-ed25519 AAAA\n")
    if legacy_known_hosts:
        (home / ".ssh" / "known_hosts").write_text("vm.test ssh-ed25519 BBBB\n")
    return home, {"HOME": str(home), "TMPDIR": str(tmp), "PATH": f"{bins}:/usr/bin:/bin",
                  "SATSYNC_VM": "@".join(("satsync", "vm.test")), "FAKE_LOG": str(tmp_path / "calls.log"), "FAKE_RC": str(rc)}


def run(env):
    return subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=60)


def calls(tmp_path):
    log = tmp_path / "calls.log"
    return log.read_text().splitlines() if log.exists() else []


def test_without_the_pinned_host_key_it_stops_with_rc_3_and_never_connects(tmp_path):
    home, env = env_for(tmp_path, known_hosts=False)
    r = run(env)
    assert r.returncode == 3
    assert "known_hosts_satsync" in r.stderr
    assert calls(tmp_path) == []
    assert not (home / ".friday_sync_ok").exists()


def test_upload_pins_the_host_key_and_stamps_only_when_everything_went_through(tmp_path):
    home, env = env_for(tmp_path)
    r = run(env)
    assert r.returncode == 0, r.stdout + r.stderr
    got = calls(tmp_path)
    assert len(got) == 3  # gravacoes, vozes and the `.sync_ok` marker
    for line in got:
        assert f"UserKnownHostsFile={home}/.ssh/known_hosts_satsync" in line
        assert "StrictHostKeyChecking=yes" in line
        assert "accept-new" not in line
    assert (home / ".friday_sync_ok").is_file()
    assert not (home / "gravacoes" / ".friday_sync_ok").exists()


def test_a_failed_upload_leaves_no_stamp(tmp_path):
    home, env = env_for(tmp_path, rc=23)
    stamp = home / ".friday_sync_ok"
    stamp.write_text("")
    os.utime(stamp, (1_000_000, 1_000_000))
    r = run(env)
    assert r.returncode == 23
    assert stamp.stat().st_mtime == 1_000_000
    assert not list((tmp_path / "tmp").iterdir())  # the marker folder was not even created


def test_a_satellite_that_already_trusts_the_vm_keeps_uploading_before_the_key_is_pinned(tmp_path):
    """The office satellite trusted the VM by hand (~/.ssh/known_hosts): until HA pins the key, that file is still a
    verified source (StrictHostKeyChecking=yes), so the update does not cost a night of uploads."""
    home, env = env_for(tmp_path, known_hosts=False, legacy_known_hosts=True)
    r = run(env)
    assert r.returncode == 0, r.stdout + r.stderr
    got = calls(tmp_path)
    assert len(got) == 3
    for line in got:
        assert f"GlobalKnownHostsFile={home}/.ssh/known_hosts" in line
        assert "StrictHostKeyChecking=yes" in line
        assert "accept-new" not in line


# --- Ambient audio leaves the satellite only after the VM copy is proven identical (06/12/2026) ---
# Real rsync; the fake `ssh` runs the remote side inside a local folder that stands for the VM.

REAL_SSH = """#!/bin/bash
while [ "$1" != "rsync" ]; do shift; done
cd "$FAKE_VM" && exec "$@"
"""
FLAKY_RSYNC = """#!/bin/bash
case "$*" in *--checksum*) [ -n "$FAIL_VERIFY" ] && exit 12 ;; esac
exec "$REAL_RSYNC" "$@"
"""
OLD = 1_700_000_000
RSYNC = shutil.which("rsync")


def real_env(tmp_path, **extra):
    if RSYNC is None:
        pytest.skip("needs the rsync binary")
    home, env = env_for(tmp_path)
    vm = tmp_path / "vm"
    vm.mkdir()
    for name, body in (("ssh", REAL_SSH), ("rsync", FLAKY_RSYNC)):
        (tmp_path / "bin" / name).write_text(body)
    env.update({"FAKE_VM": str(vm), "REAL_RSYNC": RSYNC, **extra})
    return home, vm, env


def wav(root, rel, data=b"audio", mtime=OLD):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    if mtime:
        os.utime(p, (mtime, mtime))
    return p


def test_a_copied_and_verified_ambient_file_is_removed_from_the_satellite(tmp_path):
    home, vm, env = real_env(tmp_path)
    amb = wav(home, "gravacoes/ambiente/ambiente_20261201_080000.wav")
    act = wav(home, "gravacoes/ativacoes/friday_20261201.wav")
    voice = wav(home, "vozes/someone/a.wav")
    r = run(env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not amb.exists()
    assert (vm / "gravacoes/ambiente" / amb.name).read_bytes() == b"audio"
    assert act.exists() and voice.exists()  # only the ambient audio is pruned


def test_a_vm_copy_with_the_same_size_and_date_but_other_content_keeps_the_original(tmp_path):
    home, vm, env = real_env(tmp_path)
    amb = wav(home, "gravacoes/ambiente/ambiente_20261201_080000.wav", b"audio")
    wav(vm, "gravacoes/ambiente/ambiente_20261201_080000.wav", b"AUDIO")  # rsync's quick check skips it
    r = run(env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert amb.read_bytes() == b"audio"


def test_a_file_still_being_written_is_not_removed(tmp_path):
    home, vm, env = real_env(tmp_path)
    live = wav(home, "gravacoes/ambiente/ambiente_20261201_215500.wav", mtime=None)
    r = run(env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert live.exists()


def test_when_the_verification_fails_nothing_is_removed_and_there_is_no_stamp(tmp_path):
    home, vm, env = real_env(tmp_path, FAIL_VERIFY="1")
    amb = wav(home, "gravacoes/ambiente/ambiente_20261201_080000.wav")
    r = run(env)
    assert r.returncode == 12, r.stdout + r.stderr
    assert amb.exists()
    assert not (home / ".friday_sync_ok").exists()
    assert not list((tmp_path / "tmp").iterdir())


def with_sets(home, env, board):
    """A program folder whose mic_sets.py answers `board` to `export`."""
    prog = home.parent / "program"
    prog.mkdir()
    (prog / "mic_sets.py").write_text(f"print({board!r})\n")
    (home / "mic_sets").mkdir()
    env["FRIDAY_PROGRAM_DIR"] = str(prog)
    (home.parent / "bin" / "python3").symlink_to(sys.executable)
    # keeps what the marker folders held, because the script removes them
    fake = Path(env["PATH"].split(":")[0]) / "rsync"
    fake.write_text('#!/bin/bash\nprintf "%s\\n" "$*" >> "$FAKE_LOG"\nfor a in "$@"; do [ -f "$a/mic" ] && '
                    'echo "mic=$(cat "$a/mic")" >> "$FAKE_LOG"; done\nexit "${FAKE_RC:-0}"\n')


def test_the_sets_and_the_microphone_go_with_the_voices(tmp_path):
    home, env = env_for(tmp_path)
    with_sets(home, env, "jabra")
    assert run(env).returncode == 0
    got = "\n".join(calls(tmp_path))
    assert "mic_sets/" in got and "gravacoes/" in got and "mic=jabra-speak-410" in got


def test_voices_only_sends_no_recordings_and_leaves_no_mark(tmp_path):
    home, env = env_for(tmp_path)
    with_sets(home, env, "xvf3800")
    r = subprocess.run(["bash", str(SCRIPT), "voices"], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    got = "\n".join(calls(tmp_path))
    assert "vozes/" in got and "mic=xvf3800" in got and "gravacoes/" not in got
    assert not (home / ".friday_sync_ok").exists()


def test_an_unknown_microphone_sends_no_label(tmp_path):
    home, env = env_for(tmp_path)
    with_sets(home, env, "")
    assert run(env).returncode == 0
    assert "mic=" not in "\n".join(calls(tmp_path))
