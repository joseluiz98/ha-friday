"""Copy and restore of the Music Assistant player settings (spec 2026-12-21-satellite-music-identity)."""

import pytest

from custom_components.friday import music_settings as ms
from custom_components.friday.const import DOMAIN

DEFAULTS = {"icon": "speaker", "volume_control": "native", "mute_control": "native", "min_volume": 0, "max_volume": 100}
ROOM = "Living Room"


class FakeMass:
    """The part of the Music Assistant client these functions use: `send_command` for config/players/get and /save."""

    def __init__(self):
        self.configs = {}
        self.saves = []
        self.refuse = set()
        self.ignore = set()
        self.down = False
        self.save_budget = None  # saves that work before the server goes away

    def add(self, player_id, name=None, **own):
        self.configs[player_id] = {"name": name, "values": dict(own)}

    def config(self, player_id):
        c = self.configs[player_id]
        return {"name": c["name"], "values": {k: {"value": c["values"].get(k, d), "default_value": d}
                                              for k, d in DEFAULTS.items()}}

    async def send_command(self, command, **kw):
        if self.down:
            raise ConnectionError("away")
        player_id = kw["player_id"]
        if command == "config/players/get":
            return self.config(player_id)
        assert command == "config/players/save"
        for key, value in kw["values"].items():
            if self.save_budget is not None:
                if self.save_budget <= 0:
                    raise ConnectionError("away")
                self.save_budget -= 1
            if key in self.refuse:
                raise ValueError(key)
            self.saves.append((player_id, key, value))
            if key in self.ignore:
                continue
            if key == "name":
                self.configs[player_id]["name"] = value
            else:
                self.configs[player_id]["values"][key] = value
        return self.config(player_id)


@pytest.fixture
def mass():
    return FakeMass()


async def sync(hass, mass, sat="sat-aaa", player="up1", room=ROOM, known=None, **kw):
    return await ms.async_sync(hass, mass, sat, player, room, known if known is not None else {sat}, **kw)


def stored(hass_storage):
    return hass_storage[ms.STORE_KEY]["data"]


async def test_first_sync_copies_only_own_values(hass, hass_storage, mass):
    mass.add("up1", name="Sofa", icon="homepod-mini")
    result = await sync(hass, mass)
    assert stored(hass_storage)["sat-aaa"] == {
        "player_id": "up1", "room": ROOM, "values": {"name": "Sofa", "icon": "homepod-mini"}, "pending": []}
    assert mass.saves == [] and result == ms.SyncResult()


async def test_same_player_is_never_written(hass, hass_storage, mass):
    mass.add("up1", icon="homepod-mini")
    await sync(hass, mass)
    mass.configs["up1"]["values"]["icon"] = "speaker-group"
    result = await sync(hass, mass)
    assert mass.saves == [] and result.restored == ()
    assert stored(hass_storage)["sat-aaa"]["values"] == {"icon": "speaker-group"}


async def test_new_player_gets_the_settings(hass, hass_storage, mass):
    mass.add("up1", name="Sofa", icon="homepod-mini", volume_control="number.x")
    await sync(hass, mass)
    mass.add("up2")
    result = await sync(hass, mass, player="up2")
    assert result.restored == ("name", "icon", "volume_control") and result.pending == ()
    assert result.has_volume_control
    assert [(p, k) for p, k, _ in mass.saves] == [("up2", "name"), ("up2", "icon"), ("up2", "volume_control")]
    assert mass.config("up2")["values"]["volume_control"]["value"] == "number.x"
    assert stored(hass_storage)["sat-aaa"]["player_id"] == "up2"


async def test_a_value_the_owner_set_on_the_new_player_wins(hass, hass_storage, mass):
    mass.add("up1", icon="homepod-mini", volume_control="number.x")
    await sync(hass, mass)
    mass.add("up2", icon="speaker-group")
    result = await sync(hass, mass, player="up2")
    assert result.restored == ("volume_control",)
    assert all(key != "icon" for _, key, _ in mass.saves)
    assert stored(hass_storage)["sat-aaa"]["values"]["icon"] == "speaker-group"


async def test_a_refused_value_stays_pending_and_the_others_go_on(hass, hass_storage, mass):
    mass.add("up1", name="Sofa", icon="homepod-mini", volume_control="number.x")
    await sync(hass, mass)
    mass.add("up2")
    mass.refuse = {"volume_control"}
    first = await sync(hass, mass, player="up2")
    assert first.restored == ("name", "icon") and first.pending == ("volume_control",)
    mass.refuse.clear()
    second = await sync(hass, mass, player="up2")
    assert second.restored == ("volume_control",) and second.pending == ()
    assert stored(hass_storage)["sat-aaa"]["pending"] == []


async def test_a_value_accepted_but_not_kept_stays_pending(hass, hass_storage, mass):
    mass.add("up1", volume_control="number.x")
    await sync(hass, mass)
    mass.add("up2")
    mass.ignore = {"volume_control"}
    result = await sync(hass, mass, player="up2")
    assert result.restored == () and result.pending == ("volume_control",)


async def test_pending_survives_a_home_assistant_restart(hass, hass_storage, mass):
    mass.add("up1", volume_control="number.x")
    await sync(hass, mass)
    mass.add("up2")
    mass.refuse = {"volume_control"}
    await sync(hass, mass, player="up2")
    hass.data[DOMAIN].pop("music_settings_store", None)  # a new process reads the file again
    mass.refuse.clear()
    result = await sync(hass, mass, player="up2")
    assert result.restored == ("volume_control",)


async def test_ma_going_away_in_the_middle_loses_nothing(hass, hass_storage, mass):
    mass.add("up1", name="Sofa", icon="homepod-mini", volume_control="number.x")
    await sync(hass, mass)
    mass.add("up2")
    mass.save_budget = 1
    result = await sync(hass, mass, player="up2")
    assert result.restored == ("name",) and result.pending == ("icon", "volume_control")
    saved = stored(hass_storage)["sat-aaa"]
    assert saved["pending"] == ["icon", "volume_control"] and saved["values"]["volume_control"] == "number.x"
    mass.save_budget = None
    again = await sync(hass, mass, player="up2")
    assert again.restored == ("icon", "volume_control") and again.pending == ()


async def test_a_pass_never_drops_a_value_that_looks_unset(hass, hass_storage, mass):
    mass.add("up1", volume_control="number.x")
    await sync(hass, mass)
    del mass.configs["up1"]["values"]["volume_control"]  # Music Assistant starting: the control is not loaded yet
    await sync(hass, mass)
    assert stored(hass_storage)["sat-aaa"]["values"] == {"volume_control": "number.x"}


async def test_a_person_clearing_a_value_drops_it(hass, hass_storage, mass):
    mass.add("up1", volume_control="number.x", icon="homepod-mini")
    await sync(hass, mass)
    del mass.configs["up1"]["values"]["icon"]
    await sync(hass, mass, person_changed=True)
    assert stored(hass_storage)["sat-aaa"]["values"] == {"volume_control": "number.x"}


async def test_an_event_never_drops_a_control(hass, hass_storage, mass):
    """Music Assistant sends the same event when it resolves a volume or mute control again by itself."""
    mass.add("up1", volume_control="number.x", mute_control="switch.y", icon="homepod-mini")
    await sync(hass, mass)
    for key in ("volume_control", "mute_control"):
        del mass.configs["up1"]["values"][key]
    await sync(hass, mass, person_changed=True)
    assert stored(hass_storage)["sat-aaa"]["values"] == {
        "volume_control": "number.x", "mute_control": "switch.y", "icon": "homepod-mini"}


async def test_a_new_pi_in_the_same_room_takes_the_old_copy(hass, hass_storage, mass):
    mass.add("up1", name="Sofa", volume_control="number.friday_sat_aaa_volume")
    await sync(hass, mass)
    mass.add("up2")
    result = await sync(hass, mass, sat="sat-bbb", player="up2")
    assert result.restored == ("name", "volume_control")
    assert mass.config("up2")["values"]["volume_control"]["value"] == "number.friday_sat_bbb_volume"
    assert list(stored(hass_storage)) == ["sat-bbb"]


async def test_a_copy_of_a_known_satellite_is_never_taken(hass, hass_storage, mass):
    mass.add("up1", name="Sofa")
    await sync(hass, mass, known={"sat-aaa", "sat-bbb"})
    mass.add("up2")
    result = await sync(hass, mass, sat="sat-bbb", player="up2", known={"sat-aaa", "sat-bbb"})
    assert result == ms.SyncResult() and mass.saves == []
    assert set(stored(hass_storage)) == {"sat-aaa", "sat-bbb"}
    assert stored(hass_storage)["sat-aaa"]["values"] == {"name": "Sofa"}


async def test_get_failure_changes_nothing_and_returns_an_empty_result(hass, hass_storage, mass):
    mass.add("up1", name="Sofa")
    mass.down = True
    assert await sync(hass, mass) == ms.SyncResult()
    assert ms.STORE_KEY not in hass_storage


async def test_name_if_unnamed(mass):
    mass.add("up1")
    mass.add("up2", name="Mine")
    assert await ms.async_name_if_unnamed(mass, "up1", "F.R.I.D.A.Y. Living Room") is True
    assert await ms.async_name_if_unnamed(mass, "up2", "F.R.I.D.A.Y. Living Room") is False
    assert mass.configs["up1"]["name"] == "F.R.I.D.A.Y. Living Room" and mass.configs["up2"]["name"] == "Mine"
    mass.down = True
    assert await ms.async_name_if_unnamed(mass, "up1", "x") is False
