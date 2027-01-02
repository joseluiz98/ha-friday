"""The releases that are only told (spec 2026-12-23 §8.5): the music player. GitHub and the clock are false."""
import json
import re
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agents" / "server"))

from friday_agent_core import third_party  # noqa: E402
from friday_server_agent.system_ota import lanes as ln  # noqa: E402
from friday_server_agent.system_ota.watched import EVERY_S, PAGE_MAX, Watched  # noqa: E402
from tests.agents.test_system_ota_lanes import House  # noqa: E402

ITEM = {"name": "satellite/sendspin/sendspin-cli.tar.gz", "watch": "example/player", "version": "0.3.0",
        "mode": "notice"}


def release(tag, pre=False, draft=False):
    return {"tag_name": tag, "prerelease": pre, "draft": draft}


class GitHub:
    def __init__(self, tmp):
        self.now, self.releases, self.asked, self.down = 1_000_000.0, [], [], False
        self.path = str(tmp / "watched.json")

    def fetch(self, url, max_bytes):
        assert max_bytes == PAGE_MAX < 100 * 1024 * 1024
        self.asked.append(url)
        if self.down:
            raise OSError("down")
        return json.dumps(self.releases).encode()

    def watched(self):
        return Watched(self.fetch, self.path, clock=lambda: self.now)


def told(watched):
    return [(n["kind"], n["sat_id"], n["detail"], n["since"]) for n in watched.notices()]


def test_a_new_player_is_a_notice_and_never_an_offer(tmp_path):
    house, github = House(tmp_path), GitHub(tmp_path)
    github.releases = [release("v0.4.0"), release("v0.3.0")]
    house.ota = ln.Lanes(house.lanes, watched=github.watched())
    house.ota.watched.look([ITEM])
    sat = house.add("alpha")
    assert told(house.ota.watched) == [("new_version", None, "sendspin-cli 0.4.0", github.now)]
    assert [n["kind"] for n in house.ota.view()["notices"]].count("new_version") == 1
    assert house.ota.look() and sat.status()["action"] == "none" and house.ota.view()["sets"] == []


def test_the_look_of_the_lanes_reads_the_inventory(tmp_path):
    house, github = House(tmp_path), GitHub(tmp_path)
    github.releases = [release("v99.0")]
    house.ota = ln.Lanes(house.lanes, watched=github.watched())
    house.ota.look()
    assert [n["detail"] for n in house.ota.view()["notices"]] == ["sendspin-cli 99.0"]


def test_the_notice_ends_when_the_release_has_that_version(tmp_path):
    github = GitHub(tmp_path)
    github.releases = [release("v0.4.0")]
    watched = github.watched()
    watched.look([ITEM])
    again = github.watched()                       # the agent of the next release starts
    again.look([{**ITEM, "version": "0.4.0"}])
    assert told(again) == [] and len(github.asked) == 1


def test_a_pre_release_is_no_notice(tmp_path):
    github = GitHub(tmp_path)
    github.releases = [release("v0.5.0", pre=True), release("v0.6.0", draft=True), release("v0.7.0rc1"),
                       release("nightly"), release("v0.3.0")]
    watched = github.watched()
    watched.look([ITEM])
    assert told(watched) == []


def test_releases_are_read_once_a_day_and_a_silent_github_keeps_what_was_known(tmp_path):
    github = GitHub(tmp_path)
    github.releases = [release("v0.4.0")]
    watched = github.watched()
    watched.look([ITEM, {"name": "other"}])
    since = github.now
    github.now += EVERY_S - 1
    watched.look([ITEM])
    assert len(github.asked) == 1 and "example/player" in github.asked[0]
    github.now, github.down = github.now + 1, True
    watched.look([ITEM])
    assert len(github.asked) == 2 and told(watched) == [("new_version", None, "sendspin-cli 0.4.0", since)]
    github.now += EVERY_S - 1
    watched.look([ITEM])
    again = github.watched()
    again.look([ITEM])
    assert len(github.asked) == 2 and told(again) == [("new_version", None, "sendspin-cli 0.4.0", since)]


@pytest.mark.parametrize("kept", [1, {}, {"at": "x", "version": "0.4.0", "since": 1},
                                  {"at": 1, "version": "not one", "since": 1}, {"at": 1, "version": 4, "since": 1},
                                  {"at": 1, "version": "0.4.0"}])
def test_a_damaged_entry_is_dropped_and_read_again(tmp_path, kept):
    github = GitHub(tmp_path)
    github.releases = [release("v0.4.0")]
    Path(github.path).write_text(json.dumps({"example/player": kept}))
    watched = github.watched()
    watched._items = [ITEM]                        # the page is asked before the first look
    assert told(watched) == []
    watched.look([ITEM])
    assert told(watched) == [("new_version", None, "sendspin-cli 0.4.0", github.now)]


def test_two_looks_never_run_at_the_same_time_over_the_lanes(tmp_path):
    house = House(tmp_path)
    first = house.lanes["packages"]
    inside, release_first, ran = threading.Event(), threading.Event(), []

    def look(full=False):
        ran.append(full)
        inside.set()
        release_first.wait(5)
        return True
    first.look = look
    threads = [threading.Thread(target=house.ota.look, args=(full,)) for full in (False, True)]
    threads[0].start()
    assert inside.wait(5)
    threads[1].start()
    threads[1].join(0.3)
    assert ran == [False] and threads[1].is_alive()
    release_first.set()
    for thread in threads:
        thread.join(5)
    assert ran == [False, True]


def test_the_inventory_has_the_version_of_the_player_that_the_release_ships():
    item, = [i for i in third_party.load() if i.get("watch")]
    shipped = json.loads((ROOT / "vault" / "manifest.json").read_text())["files"][item["name"]]["source"]
    assert item["mode"] == "notice" and re.search(r" (\d+(\.\d+)+) ", shipped)[1] == item["version"]
