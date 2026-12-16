import pytest


@pytest.fixture(autouse=True)
def _allow_sockets(socket_enabled):
    """Agent tests run a real local aiohttp server; the HA plugin blocks sockets."""
    yield


@pytest.fixture(autouse=True)
def _no_vm_satellite_names(tmp_path, monkeypatch):
    """A test never reads the VM's copy of satellites.json (it holds the port passwords)."""
    monkeypatch.setenv("FRIDAY_SATELLITES_CACHE", str(tmp_path / "no-satellites.cache.json"))
