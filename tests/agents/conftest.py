import pytest


@pytest.fixture(autouse=True)
def _allow_sockets(socket_enabled):
    """Agent tests run a real local aiohttp server; the HA plugin blocks sockets."""
    yield


@pytest.fixture(autouse=True)
def _no_vm_satellite_names(tmp_path, monkeypatch):
    """A test never reads the VM's copy of satellites.json (it holds the port passwords)."""
    monkeypatch.setenv("FRIDAY_SATELLITES_CACHE", str(tmp_path / "no-satellites.cache.json"))


@pytest.fixture(autouse=True)
def _no_household_label_folders(tmp_path, monkeypatch):
    """The labelling routes read household audio and append to the labels file: a test never points at the real folders."""
    for var, name in (("FRIDAY_WAKEWORD_INCOMING", "incoming"), ("FRIDAY_VOICE_GATE_AUDIO", "gate"), ("FRIDAY_LABEL_SESSIONS", "sessions"),
                      ("FRIDAY_LABELS_DIR", "labels")):
        monkeypatch.setenv(var, str(tmp_path / "no-household" / name))
