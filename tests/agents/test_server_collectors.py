import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agents" / "server"))

from friday_server_agent import collectors as c  # noqa: E402

MEMINFO = "MemTotal:       4000000 kB\nMemFree: 100 kB\nMemAvailable:   1000000 kB\n"


def test_vm_metrics_from_proc_samples():
    m = c.vm_metrics(MEMINFO, "2.00 1.0 0.5 1/100 42", (4096, 1000, 400, 400), "86400.5 100.0", 4, cpu_pct=12.5)
    assert m["vm_memory_pct"] == 75.0 and m["vm_memory_pct_attributes"] == {"available_mb": 976, "total_mb": 3906}
    assert m["vm_cpu_usage_pct"] == 12.5
    assert m["vm_cpu_usage_pct_attributes"] == {"load_1m": 2.0, "load_5m": 1.0, "load_15m": 0.5}
    assert "vm_cpu_load_pct" not in m
    # first sample after start: no CPU Usage yet, never a false 0
    assert c.vm_metrics(MEMINFO, "0 0 0", (1, 1, 1, 1), "1 1", 1)["vm_cpu_usage_pct"] is None
    assert m["vm_disk_pct"] == 60.0
    assert m["vm_uptime_since"].endswith("+00:00")


def test_status_metrics_maps_fields():
    s = {"ready": True, "last_dream": "2026-10-29T05:00:00Z", "restarted_in_process": False,
         "openclaw_version": "2026.9.9",
         "lucid": {"finished_at": "2026-10-29T03:31:00Z", "date": "2026-10-28", "status": "ok",
                   "cost_usd": 0.012, "facts_added": 2, "user_md_chars": 900},
         "memory_views": {"mode": "ab"}, "conversation_open": True,
         "memory_watcher": {"degraded": True, "since": "2026-11-17T20:31:32.857Z",
                            "reason": "memory watcher unavailable; x"}}
    m = c.status_metrics(s)
    assert m == {"brain_ready": True, "brain_last_dream": "2026-10-29T05:00:00Z",
                 "brain_restarted_in_process": False, "brain_version": "2026.9.9",
                 "lucid_last_run": "2026-10-29T03:31:00Z",
                 "lucid_last_run_attributes": {"date": "2026-10-28", "status": "ok", "cost_usd": 0.012,
                                               "facts_added": 2},
                 "brain_memory_watcher_degraded": True,
                 "brain_memory_watcher_degraded_attributes": {"since": "2026-11-17T20:31:32.857Z",
                                                              "reason": "memory watcher unavailable; x"},
                 "conversation_open": True, "conversation_open_attributes": None}
    assert c.status_metrics({})["lucid_last_run"] is None
    assert c.status_metrics({})["lucid_last_run_attributes"] is None


def test_memory_watcher_unknown_without_data():
    for status in ({}, {"memory_watcher": None}):
        m = c.status_metrics(status)
        assert m["brain_memory_watcher_degraded"] is None
        assert m["brain_memory_watcher_degraded_attributes"] is None


def test_conversation_open_logic():
    assert c.conversation_open("cliente conectado\n") is True
    assert c.conversation_open("cliente conectado\ncliente desconectado\n") is False


def test_proxmox_metrics_maps_fields():
    node = {"data": {"memory": {"total": 8589934592, "available": 2097152000}}}
    smart = {"data": {"text": "x\nTemperature:     47 Celsius\n"}}
    vz = {"data": [{"endtime": 1761700000, "status": "OK"}]}
    m = c.proxmox_metrics(node, smart, vz)
    assert m["host_memory_usage_pct"] == 75.6
    assert m["host_memory_usage_pct_attributes"] == {"available_mb": 2000, "total_mb": 8192}
    assert c.proxmox_metrics({"data": {"memory": {"available": 1}}}, {}, {})["host_memory_usage_pct"] is None
    assert c.proxmox_metrics({"data": {"memory": {"total": 8589934592}}}, {}, {})["host_memory_usage_pct"] is None
    assert m["nvme_temperature"] == 47
    assert m["last_backup"].startswith("2025-10-29")
    assert m["last_backup_attributes"] == {"status": "OK"}
    empty = c.proxmox_metrics({}, {}, {})
    assert empty == {"host_memory_usage_pct": None, "host_memory_usage_pct_attributes": None, "nvme_temperature": None, "last_backup": None,
                     "last_backup_attributes": None, "backup_oldest_guest": None,
                     "backup_oldest_guest_attributes": None, "backup_storage_used_pct": None,
                     "backup_storage_used_pct_attributes": None, "backup_space_short": None,
                     "backup_space_short_attributes": None}


def _run(end, *lines):
    return ({"endtime": end}, list(lines))


def test_backup_oldest_guest_ages_when_one_guest_fails():
    # 13/11/2026: the job ran today (LXC ok) but the VM's last good dump was two days before
    runs = [_run(1763017000, "INFO: Starting Backup of VM 101 (qemu)",
                 "ERROR: Backup of VM 101 failed - vma_queue_write: write error - Broken pipe",
                 "INFO: Finished Backup of VM 102 (00:00:13)"),
            _run(1762845000, "INFO: Finished Backup of VM 101 (00:04:35)", "INFO: Finished Backup of VM 102 (00:00:13)")]
    guests = {"data": [{"vmid": 101}, {"vmid": 102}, {"vmid": 900, "template": 1}]}
    m = c.backup_guest_metrics(runs, guests)
    assert m["backup_oldest_guest"] == "2025-11-11T07:10:00+00:00"
    assert m["backup_oldest_guest_attributes"] == {
        "guests": {"101": "2025-11-11T07:10:00+00:00", "102": "2025-11-13T06:56:40+00:00"}, "missing": []}


def test_backup_oldest_guest_unknown_when_a_guest_never_succeeded():
    runs = [_run(1763017000, "ERROR: Backup of VM 101 failed", "INFO: Finished Backup of VM 102 (00:00:13)")]
    m = c.backup_guest_metrics(runs, {"data": [{"vmid": 101}, {"vmid": 102}]})
    assert m["backup_oldest_guest"] is None
    assert m["backup_oldest_guest_attributes"]["missing"] == ["101"]


def test_backup_oldest_guest_falls_back_to_logged_ids_without_guest_list():
    m = c.backup_guest_metrics([_run(1763017000, "INFO: Finished Backup of VM 102 (00:00:13)")], {})
    assert m["backup_oldest_guest"] == "2025-11-13T06:56:40+00:00"
    assert c.backup_guest_metrics([], {}) == {"backup_oldest_guest": None, "backup_oldest_guest_attributes": None}


def test_backup_space_short_when_next_run_does_not_fit():
    # 11/12/2026: VM 101 grew 11 -> 20 GB, an aborted run left 19 GB behind, and the disk filled. The newest
    # archive of each guest (a failed run has none for that guest) is what the next run will write before pruning.
    runs = [_run(1765434000, "ERROR: Backup of VM 101 failed", "INFO: archive file size: 544MB",
                 "INFO: Finished Backup of VM 102 (00:00:13)"),
            _run(1765261000, "INFO: archive file size: 19.94GB", "INFO: Finished Backup of VM 101 (00:05:10)",
                 "INFO: archive file size: 546MB", "INFO: Finished Backup of VM 102 (00:00:14)")]
    m = c.backup_space_metrics(runs, {"data": {"total": 114e9, "used": 98e9, "avail": 16e9}})
    assert m == {"backup_space_short": True,
                 "backup_space_short_attributes": {"next_run_gb": 20.5, "available_gb": 16.0}}
    m = c.backup_space_metrics(runs, {"data": {"total": 114e9, "used": 80e9, "avail": 34e9}})
    assert m["backup_space_short"] is False
    # 10% margin: an archive grows a little each night
    assert c.backup_space_metrics(runs, {"data": {"avail": 21e9}})["backup_space_short"] is True


def test_backup_space_unknown_without_sizes_or_storage():
    none = {"backup_space_short": None, "backup_space_short_attributes": None}
    assert c.backup_space_metrics([], {"data": {"avail": 1e9}}) == none
    assert c.backup_space_metrics([_run(1, "INFO: archive file size: 1GB", "INFO: Finished Backup of VM 1 (0)")],
                                  {}) == none


def test_recordings_volume_missing():
    # 11/12/2026: after a host crash the VM came up before the HDD was mounted on the host and virtiofs exported the
    # empty folder underneath: every satellite upload failed for two nights. The sentinel lives only on the HDD.
    assert c.recordings_volume_metrics(True) == {"recordings_volume_missing": False}
    assert c.recordings_volume_metrics(False) == {"recordings_volume_missing": True}
    assert c.recordings_volume_metrics(None) == {"recordings_volume_missing": None}
    d = {x["key"]: x for x in c.capabilities(proxmox=False)}
    assert d["recordings_volume_missing"]["platform"] == "binary_sensor"
    assert d["recordings_volume_missing"]["device_class"] == "problem"
    b = {x["key"]: x for x in c.capabilities(proxmox=True)}["backup_space_short"]
    assert b["platform"] == "binary_sensor" and b["device_class"] == "problem" and b["available"] is True
    assert {x["key"]: x for x in c.capabilities(proxmox=False)}["backup_space_short"]["available"] is False


def test_backup_storage_used_pct():
    m = c.backup_storage_metrics({"data": {"total": 90_000_000_000, "used": 82_800_000_000,
                                           "avail": 2_700_000_000}})
    assert m == {"backup_storage_used_pct": 92.0, "backup_storage_used_pct_attributes": {"available_gb": 2.7}}
    assert c.backup_storage_metrics({"data": {"total": 0}})["backup_storage_used_pct"] is None


def test_wakeword_pipeline_stamps():
    sats = {"sat-0a1b2c": "2025-10-29T07:00:00+00:00", "sat-1d2e3f": "2025-10-28T07:00:00+00:00"}
    assert c.wakeword_pipeline_metrics(1761700000.7, sats) == {
        "wakeword_cache_last_ok": "2025-10-29T01:06:40+00:00",
        "wakeword_cache_last_ok_attributes": {"satellites": sats}}
    for bad in (None, [], "x", {"sat-0a1b2c": 3}, {"sat-0a1b2c": None}):
        m = c.wakeword_pipeline_metrics(None, bad)
        assert m == {"wakeword_cache_last_ok": None, "wakeword_cache_last_ok_attributes": {"satellites": {}}}, bad


def test_tts_failing_on_at_three_in_a_row():
    st = {"seguidas": 3, "desde": 1000.0, "ultimo_erro": "ClientError", "origem": "timer", "ultima_tentativa": 5000.0}
    m = c.tts_health_metrics(st, now=6000.0)
    assert m["tts_failing"] is True
    assert m["tts_failing_attributes"] == {"consecutive": 3, "since": "1970-01-01T00:16:40+00:00",
                                           "last_error": "ClientError", "origin": "timer"}
    assert c.tts_health_metrics(dict(st, seguidas=2), now=6000.0)["tts_failing"] is False


def test_tts_failing_off_when_expired():
    st = {"seguidas": 5, "desde": 1000.0, "ultimo_erro": "E", "origem": "anuncio", "ultima_tentativa": 5000.0}
    assert c.tts_health_metrics(st, now=5000.0 + 6.9 * 86400)["tts_failing"] is True
    assert c.tts_health_metrics(st, now=5000.0 + 7.1 * 86400)["tts_failing"] is False


def test_tts_failing_unknown_when_file_unreadable_and_off_when_absent():
    assert c.tts_health_metrics(None, now=1.0)["tts_failing"] is None  # corrupt/unreadable: never a false "ok"
    assert c.tts_health_metrics({}, now=1.0)["tts_failing"] is False  # no attempt ever recorded: nothing failing
    for bad in ([], "x", {"seguidas": "3", "ultima_tentativa": 1.0}):
        assert c.tts_health_metrics(bad, now=1.0)["tts_failing"] is None, bad


def test_tts_thresholds_match_the_bot_module():
    """The agent cannot import voice_gateway: the two constants are copied, so a test keeps them equal."""
    src = (Path(__file__).resolve().parents[2] / "voice_gateway" / "tts_saude.py").read_text()
    assert f"LIMITE_SEGUIDAS = {c.TTS_LIMITE_SEGUIDAS}" in src
    assert f"EXPIRA_S = {c.TTS_EXPIRA_S // 86400} * 86400" in src


def test_sample_vm_wires_the_tts_sensor(monkeypatch, tmp_path):
    """sample_vm had no test: a missing import there would take the whole VM sampler down."""
    from friday_server_agent import __main__ as m
    arq = tmp_path / "tts-health.json"
    monkeypatch.setattr(m, "TTS_HEALTH_FILE", str(arq))
    assert m.sample_vm()["tts_failing"] is False  # no file yet: no TTS attempt ever
    arq.write_text("{not json")
    assert m.sample_vm()["tts_failing"] is None
    arq.write_text('{"seguidas": 3, "desde": 1.0, "ultimo_erro": "E", "origem": "timer", "ultima_tentativa": %s}' % __import__("time").time())
    assert m.sample_vm()["tts_failing"] is True


def test_memory_views_mode_is_gone():
    """The sensor showed the arm of a test that ended on 11/11; the value is always on."""
    assert "memory_views_mode" not in {d["key"] for d in c.capabilities(proxmox=True)}
    assert "memory_views_mode" not in c.status_metrics({"memory_views": {"mode": "ab"}})


def test_wakeword_sync_sensor_is_gone():
    """18/11: each satellite reports its own upload; the office-only sync stamp left the server."""
    assert "wakeword_sync_last_ok" not in {d["key"] for d in c.capabilities(proxmox=True)}
    assert "wakeword_sync_last_ok" not in c.wakeword_pipeline_metrics(None, None)


def test_capabilities_keys_match_metrics():
    keys = {d["key"] for d in c.capabilities(proxmox=True)}
    produced = set(c.status_metrics({})) | set(c.proxmox_metrics({}, {}, {})) | set(
        c.vm_metrics(MEMINFO, "0 0 0", (1, 1, 1, 1), "1 1", 1)) | set(
        c.wakeword_pipeline_metrics(None, None)) | set(c.tts_health_metrics({}, 0.0)) | set(
        c.recordings_volume_metrics(None))
    attrs = {k for k in produced if k.endswith("_attributes")}
    assert produced - attrs <= keys
    assert {k.removesuffix("_attributes") for k in attrs} <= keys


def test_tts_failing_is_a_problem_binary_sensor():
    d = {x["key"]: x for x in c.capabilities(proxmox=False)}["tts_failing"]
    assert d["platform"] == "binary_sensor" and d["device_class"] == "problem" and d["name"] == "TTS failing"


def test_proxmox_unavailable_without_token():
    caps = {d["key"]: d for d in c.capabilities(proxmox=False)}
    assert caps["host_memory_usage_pct"]["available"] is False
    assert caps["vm_memory_pct"]["available"] is True
    caps = {d["key"]: d for d in c.capabilities(proxmox=True)}
    assert caps["nvme_temperature"]["available"] is True


def test_capabilities_names_units_and_retired_keys():
    caps = {d["key"]: d for d in c.capabilities(proxmox=True)}
    assert caps["vm_cpu_usage_pct"]["name"] == "CPU Usage" and caps["vm_memory_pct"]["name"] == "Memory Usage"
    assert caps["vm_cpu_usage_pct"]["unit"] == "%" and caps["vm_cpu_usage_pct"]["state_class"] == "measurement"
    assert caps["host_memory_usage_pct"]["name"] == "Proxmox host memory usage"
    assert caps["host_memory_usage_pct"]["unit"] == "%" and caps["host_memory_usage_pct"]["available"] is True
    assert not {"vm_cpu_load_pct", "host_available_mb"} & set(caps)
    w = caps["brain_memory_watcher_degraded"]
    assert w["platform"] == "binary_sensor" and w["device_class"] == "problem"
    assert w["category"] == "diagnostic" and w["name"] == "Brain memory watcher degraded"
    assert "memory_index_last_success" not in caps
    for k in ("vm_memory_pct", "vm_cpu_usage_pct", "vm_disk_pct", "brain_ready", "brain_last_dream", "lucid_last_run",
              "conversation_open", "host_memory_usage_pct", "nvme_temperature", "last_backup",
              "backup_oldest_guest", "backup_storage_used_pct", "image_latest", "ota_server"):
        assert caps[k]["category"] == "diagnostic", k


def test_source_nulls_keys_after_three_failures_and_recovers():
    src = c.Source(["a", "b"])
    assert src.failed() == {} and src.failed() == {}
    assert src.failed() == {"a": None, "b": None}
    assert src.failed() == {}  # pushed once, not repeated
    assert src.ok({"a": 1}) == {"a": 1}
    assert src.failed() == {} and src.failed() == {}
    assert src.failed() == {"a": None, "b": None}


def test_success_resets_failure_count():
    src = c.Source(["a"])
    src.failed(); src.failed(); src.ok({"a": 1})
    assert src.failed() == {}


def test_conversation_open_not_overwritten_when_not_computed():
    s = {"ready": True}
    assert "conversation_open" not in c.status_changes(s)
    assert c.status_changes({**s, "conversation_open": False})["conversation_open"] is False


def test_reminders_only_home_enabled_future_sorted():
    import json
    from friday_server_agent import reminders as r
    home = {"completionDestination": {"to": "http://127.0.0.1:7860/reminder"}}
    rows = [
        (json.dumps({"name": "b", "enabled": True, "delivery": home}), json.dumps({"nextRunAtMs": 3_000_000})),
        (json.dumps({"name": "a", "enabled": True, "delivery": home}), json.dumps({"nextRunAtMs": 2_000_000})),
        (json.dumps({"name": "off", "enabled": False, "delivery": home}), json.dumps({"nextRunAtMs": 2_500_000})),
        (json.dumps({"name": "telegram", "enabled": True, "delivery": {"mode": "announce"}}),
         json.dumps({"nextRunAtMs": 2_500_000})),
        (json.dumps({"name": "past", "enabled": True, "delivery": home}), json.dumps({"nextRunAtMs": 500_000})),
        ("not json", None),
    ]
    out = r.pending(rows, 1_000_000)
    assert [x["name"] for x in out] == ["a", "b"]
    assert out[0]["at"] == "1970-01-01T00:33:20+00:00"
    assert r.DESCRIPTOR in c.capabilities(False)


def test_reminder_that_names_its_satellite_is_listed():
    import json
    from friday_server_agent import reminders as r
    home = {"completionDestination": {"to": "http://127.0.0.1:7860/reminder?satellite=sat-0a1b2c"}}
    rows = [(json.dumps({"name": "a", "enabled": True, "delivery": home}), json.dumps({"nextRunAtMs": 2_000_000}))]
    assert [x["name"] for x in r.pending(rows, 1_000_000)] == ["a"]


def test_activity_view_counts_sessions_and_brain_turns():
    a = {"updated_at": 1000.0, "sessions": ["voz-1", "voz-2"], "brain_turns": 1}
    assert c.activity_view(a, 1010.0) == {"conversation_open": True, "sessions": 2, "brain_turns": 1}
    assert c.activity_view({"updated_at": 1000.0, "sessions": [], "brain_turns": 0}, 1010.0)["conversation_open"] is False


def test_activity_stale_heartbeat_means_nothing_open():
    """Minor 13: a crash mid-session used to block restarts for up to 6 h (log rule)."""
    a = {"updated_at": 1000.0, "sessions": ["voz-1"], "brain_turns": 2}
    assert c.activity_view(a, 1000.0 + c.ACTIVITY_STALE_S + 1) == {
        "conversation_open": False, "sessions": 0, "brain_turns": 0}
    assert c.is_busy(a, 1000.0 + c.ACTIVITY_STALE_S + 1, lambda: "x cliente conectado\n") is False


def test_is_busy_with_brain_turn_and_no_session():
    a = {"updated_at": 1000.0, "sessions": [], "brain_turns": 1}
    assert c.is_busy(a, 1001.0, lambda: None) is True


def test_is_busy_falls_back_to_log_and_fails_closed():
    assert c.is_busy(None, 0, lambda: "x cliente conectado\n") is True
    assert c.is_busy({"bad": 1}, 0, lambda: "x cliente conectado\nx cliente desconectado\n") is False
    import pytest
    with pytest.raises(OSError):
        c.is_busy(None, 0, lambda: None)


def test_alpha_promotion_descriptor():
    caps = {d["key"]: d for d in c.capabilities(proxmox=True)}
    d = caps["ota_alpha_promotion"]
    assert d["platform"] == "sensor" and d["device_class"] == "timestamp" and d["icon"] == "mdi:timer-sand"
    assert d["category"] == "diagnostic" and d["name"] == "Alpha promotion time"
    assert caps["ota_waiting_server"]["category"] == "diagnostic"  # same shape as its neighbour


def test_ota_state_carries_the_alpha_promotion():
    from friday_server_agent import __main__ as m

    class FakeOrch:
        def image_status(self):
            return {"tag": "v1.0.0", "built_at": 1, "status": "ok"}

        def server_entity(self):
            return {"installed": "v1.0.0"}

        def status(self):
            return {"server": {"integration_target": "v1.0.0"}}

        def waiting_server(self):
            return {}

        def alpha_promotion(self):
            return "2026-11-23T10:00:00+00:00", {"tag": "v1.1.0", "status": "soaking", "alphas": []}

        def promotion_allowed(self):
            return True

        def snapshot_readiness(self):
            return None

    out = m.ota_entities(FakeOrch())
    assert out["ota_alpha_promotion"] == "2026-11-23T10:00:00+00:00"
    assert out["ota_alpha_promotion_attributes"]["tag"] == "v1.1.0"
    assert out["ota_waiting_server"] == 0 and out["image_latest"] == "v1.0.0"


def test_descriptor_alpha_promotion_switch():
    caps = {d["key"]: d for d in c.capabilities(proxmox=True)}
    d = caps["ota_alpha_promotion_allowed"]
    assert d["name"] == "Allow alpha promotion" and d["platform"] == "switch" and d["category"] == "config"
    assert d["icon"] == "mdi:rocket-launch"
    assert caps["ota_alpha_promotion"]["platform"] == "sensor"  # the clock sensor keeps the same name, as a sensor


def test_server_names_do_not_say_gemini():
    # The server also talks to other model providers; its names say "model", not the provider.
    names = [d["name"] for d in c.capabilities(proxmox=True)]
    assert names and not [n for n in names if n.lower().startswith("gemini")]


def test_snapshot_available_descriptor():
    d = {x["key"]: x for x in c.capabilities(proxmox=True)}["snapshot_ready"]
    assert d["platform"] == "binary_sensor" and d["name"] == "Snapshot available"
    assert d["icon"] == "mdi:backup-restore" and d["category"] == "diagnostic"


def test_ota_state_carries_the_snapshot_readiness():
    from friday_server_agent import __main__ as m
    from friday_server_agent.ota import proxmox as prx

    class Orch:
        def __init__(self, ready):
            self.ready = ready

        def image_status(self):
            return {"tag": "v1.0.0"}

        def server_entity(self):
            return {"installed": "v1.0.0"}

        def status(self):
            return {"server": {"integration_target": "v1.0.0"}}

        def waiting_server(self):
            return {}

        def alpha_promotion(self):
            return None, {}

        def promotion_allowed(self):
            return True

        def snapshot_readiness(self):
            return self.ready

    out = m.ota_entities(Orch(prx.Readiness(False, "missing_privileges", ("VM.PowerMgmt",))))
    assert out["snapshot_ready"] is False
    assert out["snapshot_ready_attributes"] == {"reason": "missing_privileges", "missing_privileges": ["VM.PowerMgmt"]}
    assert m.ota_entities(Orch(prx.Readiness(True)))["snapshot_ready"] is True
    out = m.ota_entities(Orch(None))
    assert out["snapshot_ready"] is None and out["snapshot_ready_attributes"] == {"reason": "", "missing_privileges": []}
