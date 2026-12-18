"""Order of names in a notice about a satellite: its room, else the name the owner gave it in Home Assistant, else its id."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agents" / "server"))
from friday_server_agent import satellite_names as sn  # noqa: E402

SAT = "sat-aaaaaa"


def cache(tmp_path, entry):
    path = tmp_path / "satellites.cache.json"
    path.write_text(json.dumps({SAT: {"senha": "s" * 40, "ip": "192.0.2.9", **entry}}))
    return str(path)


def test_the_room_comes_first(tmp_path):
    assert sn.naming(SAT, "Sala de teste", cache(tmp_path, {"name_by_user": "Teste 1"})) == "Sala de teste"


def test_without_a_room_the_name_the_owner_gave(tmp_path):
    p = cache(tmp_path, {"name_by_user": "Teste 1"})
    for room in (None, "", "   ", 7, "a\nb", "x" * 41):
        assert sn.naming(SAT, room, p) == "Teste 1", room


def test_without_room_and_name_the_satellite_id(tmp_path):
    assert sn.naming(SAT, None, cache(tmp_path, {"name_by_user": ""})) == SAT
    assert sn.naming(SAT, None, cache(tmp_path, {})) == SAT  # an old integration wrote no name
    assert sn.naming(SAT, None, cache(tmp_path, {"name_by_user": 5})) == SAT


def test_a_missing_or_broken_file_never_raises(tmp_path):
    assert sn.naming(SAT, None, str(tmp_path / "none.json")) == SAT
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    assert sn.naming(SAT, None, str(bad)) == SAT
    bad.write_text("[]")
    assert sn.naming(SAT, None, str(bad)) == SAT


def test_only_the_asked_satellite_is_read(tmp_path):
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"sat-bbbbbb": {"name_by_user": "Outro"}, SAT: {}}))
    assert sn.naming(SAT, None, str(path)) == SAT


def test_default_path_follows_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("FRIDAY_SATELLITES_CACHE", cache(tmp_path, {"name_by_user": "Teste 3"}))
    assert sn.naming(SAT) == "Teste 3"
