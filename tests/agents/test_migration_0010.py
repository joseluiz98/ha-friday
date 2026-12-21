"""Migration 0010 (21/12): fixes the Sendspin client id of a satellite in use and drops the old fixed name."""
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIG = ROOT / "satellite" / "migrations" / "0010_music_id.sh"
CABLE, WIFI = (":".join(["02", "00", "5e", "00", "00", last]) for last in ("01", "02"))  # a literal MAC fails the sweep
ETH = "2: eth0    inet 192.0.2.25/24 brd 192.0.2.255 scope global dynamic eth0"
WLAN = "3: wlan0    inet 192.0.2.34/24 brd 192.0.2.255 scope global dynamic wlan0"
OLD = "# comment\nname = Escritório\nbuffer-ms = 200\noutput = music_vol\n"


def setup(tmp_path, conf=OLD, ip_lines=(ETH, WLAN), macs=None):
    root = tmp_path / "root"
    (root / "etc").mkdir(parents=True)
    if conf is not None:
        (root / "etc/sendspin-cli.conf").write_text(conf, encoding="utf-8")
    for name, mac in (macs or {"eth0": CABLE, "wlan0": WIFI}).items():
        (root / "sys/class/net" / name).mkdir(parents=True)
        (root / "sys/class/net" / name / "address").write_text(mac + "\n")
    fake = tmp_path / "bin"
    fake.mkdir()
    (tmp_path / "ip.out").write_text("".join(line + "\n" for line in ip_lines))
    (fake / "ip").write_text(f"#!/bin/sh\ncat {tmp_path}/ip.out\n")
    (fake / "ip").chmod(0o755)
    return root, fake


def run(root, fake):
    env = {"FRIDAY_OTA_ROOT": str(root), "PATH": f"{fake}:/usr/bin:/bin"}
    return subprocess.run(["bash", str(MIG)], env=env, capture_output=True, text=True)


def conf_of(root):
    return (root / "etc/sendspin-cli.conf").read_text(encoding="utf-8")


def test_cable_and_wifi_uses_the_first_interface(tmp_path):
    root, fake = setup(tmp_path)
    r = run(root, fake)
    assert r.returncode == 0, r.stderr
    assert conf_of(root) == f"# comment\nbuffer-ms = 200\noutput = music_vol\nid = {CABLE}\n"
    assert oct((root / "etc/sendspin-cli.conf").stat().st_mode & 0o777) == "0o644"


def test_wifi_only(tmp_path):
    root, fake = setup(tmp_path, ip_lines=(WLAN,))
    assert run(root, fake).returncode == 0
    assert f"id = {WIFI}\n" in conf_of(root) and "name =" not in conf_of(root)


def test_an_existing_id_is_kept(tmp_path):
    root, fake = setup(tmp_path, conf=OLD + "id = custom\n", ip_lines=())
    assert run(root, fake).returncode == 0
    assert conf_of(root).count("id =") == 1 and "id = custom" in conf_of(root) and "name =" not in conf_of(root)


def test_running_twice_changes_nothing(tmp_path):
    root, fake = setup(tmp_path)
    assert run(root, fake).returncode == 0
    first = conf_of(root)
    assert run(root, fake).returncode == 0
    assert conf_of(root) == first


def test_a_name_given_by_a_person_is_kept(tmp_path):
    root, fake = setup(tmp_path, conf="name = Jukebox\noutput = music_vol\n")
    assert run(root, fake).returncode == 0
    assert "name = Jukebox" in conf_of(root)


def test_no_player_installed_is_ok(tmp_path):
    root, fake = setup(tmp_path, conf=None)
    r = run(root, fake)
    assert r.returncode == 0 and not (root / "etc/sendspin-cli.conf").exists()


def test_no_active_interface_fails_and_touches_nothing(tmp_path):
    root, fake = setup(tmp_path, ip_lines=())
    r = run(root, fake)
    assert r.returncode != 0 and conf_of(root) == OLD and not (root / "etc/sendspin-cli.conf.new").exists()


def test_uppercase_mac_is_written_in_lowercase(tmp_path):
    root, fake = setup(tmp_path, ip_lines=(ETH,), macs={"eth0": CABLE.upper()})
    assert run(root, fake).returncode == 0
    assert f"id = {CABLE}\n" in conf_of(root)


def test_a_zero_mac_is_refused(tmp_path):
    root, fake = setup(tmp_path, ip_lines=(ETH,), macs={"eth0": ":".join(["00"] * 6)})
    assert run(root, fake).returncode != 0 and conf_of(root) == OLD


def test_is_executable_and_never_restarts_under_a_test_root():
    assert os.access(MIG, os.X_OK)
    assert '[ -z "$R" ]' in MIG.read_text()
