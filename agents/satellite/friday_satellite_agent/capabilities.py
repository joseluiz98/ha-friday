"""Fixed mapping between the satellite program's settings and the F.R.I.D.A.Y. protocol.

Pure Python (no I/O). `Mapper` keeps the last non-zero ducking level; `Tracker` turns the
program's local events into protocol state, events and counters (idempotent).
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from datetime import date, datetime, timezone

from . import hardware as hw
from friday_agent_core import version as _version
from friday_agent_core.notices import KINDS

VERSION = _version.installed_version(_version.FILE)
WHISPER_DEFAULT_DB = 5.5
DUCK_DEFAULT = 15
DUCK_MAX = 50  # 17/12: the ducking level's maximum, the same on every board; the Pi clamp (MUSIC_DUCK_MAX) is the same
FOLLOW_UP_DEFAULT = 5
INT_KEYS = {"ducking_level", "alarm_volume", "follow_up_window", "continuous_speech_limit", "xvf_sys_delay",
            "turn_ceiling", "tv_azimuth", "tv_elevation"}
AUDIO_BOARD_FILE = "/etc/friday-satelite/audio_board"
XVF_DELAY_DEFAULT = 12  # AUDIO_MGR_SYS_DELAY de fábrica do XVF3800
AMBIENT_WINDOW = "08:00-22:00"  # the factory ambient recording window; a custom window is kept as it is
MODELS = {"xvf3800": "Raspberry Pi 3 + XVF3800", "jabra": "Raspberry Pi 3 + Jabra Speak 410", "none": "Raspberry Pi 3"}
MODES = {"ativa": "active", "sombra": "shadow", "desligada": "off"}
MODES_BACK = {v: k for k, v in MODES.items()}
STATES = {"parada": "idle", "alarme": "idle", "cadastro": "idle", "conectando": "listening",
          "ouvindo": "conversation", "aguardando": "conversation", "cortada": "conversation"}
ONBOARDING_RESULTS = ("wake_word_ok", "wake_word_failed", "area_selected")
ORIGINS = {"voz": "voice", "botao": "button", "porta": "agent"}
RESULTS = {"conversa": "conversation", "barrada": "rejected", "sombra": "shadow"}
_WW = re.compile(r"^wakeword_(.+)_(mode|threshold)$")


def read_board(path: str = AUDIO_BOARD_FILE) -> str | None:
    """`xvf3800` | `jabra` | `none` as the boot step wrote it; None = no (or an unknown) file."""
    try:
        with open(path, encoding="utf-8") as f:
            board = f.read().strip()
    except OSError:
        return None
    return board if board in MODELS else None


def model_for_board(board: str | None) -> str:
    """The device model HA shows. No file = a satellite older than the board detection: all of those had the Jabra."""
    return MODELS.get(board or "jabra", MODELS["jabra"])


def percent_from_position(pos) -> int:
    return round(int(pos) * 100 / 11)


def serialized(fn):
    """One run at a time, in call order: a read that started before a change can never publish after it."""
    lock = asyncio.Lock()

    async def run(*args, **kwargs):
        async with lock:
            return await fn(*args, **kwargs)
    return run


def _d(key, platform, name, **kw) -> dict:
    return {"key": key, "platform": platform, "name": name, **kw}


def controls_from_config(cfg: dict, wakewords: list[dict], board: str | None = None) -> list[dict]:
    c = "config"
    # 10/11: names tested on an end user without context (two rounds); the entity_id stays
    out = [
        _d("volume", "number", "Volume", min=0, max=100, step=1, unit="%", mode="slider", icon="mdi:volume-high"),
        _d("do_not_disturb", "switch", "Do not disturb", icon="mdi:minus-circle"),
        _d("alarm_volume", "number", "Alarm volume", min=1, max=10, step=1, category=c, mode="slider"),
        _d("alarm_ramp", "number", "Alarm ramp", min=0, max=120, step=1, unit="s", category=c, mode="box"),
        _d("whisper_mode", "switch", "Whisper mode", category=c, icon="mdi:account-voice"),
        # 10/11: the page keeps only end-user controls; engineering settings are `hidden` (no entity, still
        # settable by the integration's forms and friday.set_setting; ranges stay in the descriptor).
        # close_mic_awaiting_reply and continue_listening_while_speaking have no descriptor (protocol only).
        _d("follow_up_mode", "switch", "Follow-up mode", category=c, icon="mdi:chat-processing"),
        _d("reply_wait", "number", "Close if no reply starts within", min=2, max=30, step=1, unit="s", category=c,
           mode="box", hidden=True),
        _d("follow_up_window", "number", "Follow-up window", min=0, max=30, step=1, unit="s", category=c,
           mode="box", hidden=True),
        _d("no_follow_up_while_music", "switch", "No follow-up while music plays", category=c, icon="mdi:music-off",
           hidden=True),
        _d("no_follow_up_after_home_commands", "switch", "No follow-up after home commands", category=c,
           icon="mdi:home-export-outline", hidden=True),
        _d("only_wake_word_interrupts", "switch", "Only the wake word interrupts", category=c,
           icon="mdi:account-voice-off", hidden=True),
        _d("end_of_speech_pause", "number", "End-of-speech pause", min=0.5, max=2.0, step=0.1, unit="s",
           category=c, mode="box", hidden=True),
        # 10/11: R13 speech_max_s; 0 = off. Step 5: the program refuses 1..4 s
        _d("continuous_speech_limit", "number", "Continuous sound cutoff", min=0, max=120, step=5, unit="s",
           category=c, mode="box", icon="mdi:timer-sand", hidden=True),
        # 11/11: ducking and its level stay on the device page; only the restore delay is engineering
        _d("ducking", "switch", "Music ducking", category=c, icon="mdi:music-note-minus"),
        _d("ducking_level", "number", "Ducking level", min=1, max=DUCK_MAX, step=1, unit="%", category=c, mode="box"),
        _d("ducking_restore", "number", "Ducking restore delay", min=0, max=10, step=0.5, unit="s",
           category=c, mode="box", hidden=True),
        _d("voice_enabled", "switch", "Voice Program", category=c, icon="mdi:account-voice"),
        _d("mute", "switch", "Mute", icon="mdi:microphone-off"),
        _d("turn_sounds", "switch", "Turn sounds", category=c, icon="mdi:bell-ring"),
        _d("reboot", "button", "Reboot", device_class="restart", category=c),
        _d("restart_program", "button", "Restart program", hidden=True, available=False, category=c),
        _d("reset_network", "button", "Reset network", category=c, icon="mdi:wifi-cog"),
        _d("reset_home", "button", "Forget home", category=c, icon="mdi:home-remove"),
        # 15/11: every ring state in a row (~2.5 min), only while idle
        _d("ring_preview", "button", "LED ring preview", category="diagnostic", icon="mdi:led-strip-variant"),
        # 18/11: per-satellite recordings; Advanced step only (hidden: no entity). The sync sensor is the proof
        # the recordings reach the VM (mtime of the local stamp the sync script writes after a whole upload)
        _d("record_ambient", "switch", "Record ambient audio", category=c, icon="mdi:waveform", hidden=True),
        _d("record_activations", "switch", "Record activations", category=c, icon="mdi:record-rec", hidden=True),
        # 27/11: music-tolerant wake word (program music_wake.py); Advanced step only. Auto = on (both boards since 26/12)
        _d("music_tolerant_wake", "switch", "Wake word tolerant to music", category=c, icon="mdi:music-note",
           hidden=True),
        _d("recordings_sync_last_ok", "sensor", "Recordings sync last OK", device_class="timestamp",
           category="diagnostic"),
    ]
    if board == "xvf3800":  # settings of the XVF3800 only; the Jabra satellites never see them
        out += [
            # engineering values: the Advanced step shows them (hidden = no entity)
            _d("xvf_sys_delay", "number", "XVF3800 delay", min=0, max=256, step=1, category=c, mode="box",
               icon="mdi:timer-cog-outline", hidden=True),
            _d("beam_lock", "switch", "Beam lock", category=c, icon="mdi:crosshairs-gps", hidden=True),
            # 17/11: USB watchdog (usb_watch.py): reboots of the Pi it made, and one event per reboot or exhausted hour
            # 26/11: two-beam listening (spec 2026-11-26); settings live in the Advanced step (hidden)
            _d("two_beam_listening", "switch", "Two-beam listening", category=c, icon="mdi:account-voice", hidden=True),
            _d("tv_azimuth", "number", "TV direction", min=-1, max=359, step=1, unit="°", category=c, hidden=True),
            _d("tv_elevation", "number", "TV elevation", min=0, max=80, step=5, unit="°", category=c, hidden=True),
            _d("caller_margin", "number", "Caller margin", min=0, max=20, step=0.5, unit="dB", category=c, hidden=True),
            _d("tv_margin", "number", "TV margin", min=0, max=20, step=0.5, unit="dB", category=c, hidden=True),
            _d("caller_silence", "number", "Caller silence", min=0.5, max=5, step=0.5, unit="s", category=c, hidden=True),
            _d("turn_ceiling", "number", "Turn ceiling", min=10, max=300, step=5, unit="s", category=c, hidden=True),
            # 13b: a Pi dirige os turnos também sem a trava de feixe (Advanced step; hidden = sem entidade)
            _d("pi_turns_without_lock", "switch", "Satellite turns without beam lock", category=c,
               icon="mdi:account-voice", hidden=True),
            # 14 (tv-proof): checagem de voz e feixe de escuta; direção e calibração ficam no painel de diagnóstico
            _d("voice_gate", "switch", "Voice check", category=c, icon="mdi:account-check"),
            _d("listen_beam", "switch", "Listening beam", category=c, icon="mdi:crosshairs-gps", hidden=True),
            _d("listening_direction", "sensor", "Listening direction", unit="°", category="diagnostic",
               icon="mdi:compass-rose"),
            _d("calibrate_voice_check", "button", "Calibrate voice check", category="diagnostic",
               icon="mdi:account-check-outline"),
            _d("notice", "event", "Owner notice", event_types=list(KINDS), category="diagnostic",
               icon="mdi:bell-ring-outline"),
            _d("learn_tv_direction", "button", "Learn TV direction", category=c, icon="mdi:television"),
            _d("tv_direction_learn", "event", "TV direction learn", event_types=["stored", "refused"],
               category="diagnostic", icon="mdi:television"),
            _d("usb_recoveries", "sensor", "USB recoveries today", state_class="total_increasing",
               category="diagnostic", icon="mdi:usb"),
            _d("usb_recovery", "event", "USB recovery", event_types=["rebooted", "exhausted"], category="diagnostic",
               icon="mdi:usb"),
        ]
    for w in wakewords:
        n = w["nome"]
        out.append(_d(f"wakeword_{n}_mode", "select", f"Wake word {n} mode", category=c,
                      options=["active", "shadow", "off"], icon="mdi:microphone-message", hidden=True))
        # Task 11b (owner 15/12): a value set here is the owner's and the voice learning never changes it; 0 gives
        # the threshold back to the voice learning (the value in use stays until the next learning)
        out.append(_d(f"wakeword_{n}_threshold", "number", f"Wake word {n} threshold (0 = automatic)", category=c,
                      min=0, max=0.99, step=0.01, mode="box", hidden=True))
    out += [
        _d("program_state", "sensor", "Program state", device_class="enum",
           options=["off", "idle", "listening", "conversation"], category="diagnostic"),
        _d("activations_today", "sensor", "Activations today", category="diagnostic"),
        _d("rejected_today", "sensor", "Rejected today", category="diagnostic"),
        _d("last_activation", "sensor", "Last activation", device_class="timestamp", category="diagnostic"),
        _d("last_wake_word", "sensor", "Last wake word", category="diagnostic", icon="mdi:account-voice"),
        _d("sw_version", "sensor", "Software version", category="diagnostic", hidden=True),  # the update entity shows it
        _d("activation", "event", "Activation", event_types=["conversation", "rejected", "shadow"]),
        _d("next_timer", "sensor", "Next timer", device_class="timestamp", icon="mdi:timer-outline"),
        _d("timer", "event", "Timer", event_types=["finished"], icon="mdi:timer-check-outline"),
        _d("onboarding", "event", "Onboarding", event_types=list(ONBOARDING_RESULTS), category="diagnostic",
           icon="mdi:account-voice"),
    ]
    return out + hw.descriptors()


ROOM_DESCRIPTORS = {
    "room_temperature": ("Room temperature", {"unit": "°C", "device_class": "temperature"}),
    "room_humidity": ("Room humidity", {"unit": "%", "device_class": "humidity"}),
    "room_pressure": ("Room pressure", {"unit": "hPa", "device_class": "pressure"}),
}


def room_descriptors(keys) -> list[dict]:
    """Sensor descriptors for the detected room sensors (the integration consumes temperature/humidity)."""
    return [_d(k, "sensor", ROOM_DESCRIPTORS[k][0], state_class="measurement", **ROOM_DESCRIPTORS[k][1])
            for k in ROOM_DESCRIPTORS if k in keys]


def timers_state(timers) -> dict:
    """Next timer from the program's timers file (list of {id, nome, duracao_s, termino(epoch)})."""
    valid = sorted((t for t in (timers if isinstance(timers, list) else [])
                    if isinstance(t, dict) and isinstance(t.get("termino"), (int, float))),
                   key=lambda t: t["termino"])
    if not valid:
        return {"next_timer": None, "next_timer_attributes": {"total_active": 0}}
    t = valid[0]
    return {"next_timer": datetime.fromtimestamp(t["termino"], timezone.utc).isoformat(),
            "next_timer_attributes": {"name": t.get("nome"), "id": t.get("id"),
                                      "duration_s": t.get("duracao_s"), "total_active": len(valid)}}


def music_tolerant(cfg: dict, board: str | None) -> bool:
    """27/11: the effective state (program music_wake.enabled): an explicit bool wins; None = on with
    both boards since 26/12 (an unknown board is the Jabra, as in the program's placa.ler_placa)."""
    v = cfg.get("music_relaxed_wake")
    if isinstance(v, bool):
        return v
    return board in (None, "jabra", "xvf3800")


class Mapper:
    def __init__(self, board: str | None = None) -> None:
        self.board = board  # the XVF-only keys exist only on the XVF3800
        self.last_duck = DUCK_DEFAULT
        self.last_follow_up = FOLLOW_UP_DEFAULT
        self.program_keys: set[str] = set()  # every key a program answer produced: all go None when it stops

    def down_state(self) -> dict:
        """The program does not answer: its state is unknown, so every key that came from it is None (unavailable in HA,
        never the last value shown as if it were live)."""
        return {"program_state": "off", **{k: None for k in self.program_keys if k != "program_state"}}

    def state(self, cfg: dict | None, wakewords: list[dict], status: dict | None,
              sync_ok_mtime: float | None = None) -> dict:
        """Protocol state from the program's config; None cfg = program down.
        `sync_ok_mtime`: mtime of the local recordings sync stamp (None = no stamp yet)."""
        if cfg is None:
            return self.down_state()
        duck = cfg.get("music_duck_percent")
        if isinstance(duck, int) and duck > 0:
            self.last_duck = duck
        follow = cfg.get("continuacao_s")
        if isinstance(follow, int) and not isinstance(follow, bool) and follow > 0:
            self.last_follow_up = follow
        pct = status.get("volume_pct") if status else None  # the live value: the file lags a button press by 3 s
        if pct is None:
            pct = cfg.get("volume_pct")
        if pct is None:
            pos = cfg.get("volume")
            if pos is None and status:
                pos = status.get("volume")
            pct = None if pos is None else percent_from_position(pos)
        st = {
            "do_not_disturb": bool(cfg.get("nao_perturbe")),
            # software mute (HA) OR the Jabra's own mute button (detected by the program, `mudo` in /status)
            "mute": bool(cfg.get("mudo", False)) or bool(status and status.get("mudo") is True),
            "turn_sounds": cfg.get("sons_turno", True) is not False,
            "alarm_volume": cfg.get("volume_alertas"),
            "alarm_ramp": cfg.get("alarm_ramp_s"),
            "whisper_mode": cfg.get("whisper_min_ratio_db") is not None,
            "reply_wait": cfg.get("espera_resposta_s"),
            "follow_up_window": cfg.get("continuacao_s"),
            "follow_up_mode": bool(follow),
            "no_follow_up_while_music": cfg.get("no_follow_up_while_music", True) is not False,
            "no_follow_up_after_home_commands": cfg.get("no_follow_up_after_home_commands", True) is not False,
            "only_wake_word_interrupts": cfg.get("only_wake_word_interrupts", True) is not False,
            "end_of_speech_pause": cfg.get("end_of_speech_pause_s", 0.8),
            "close_mic_awaiting_reply": cfg.get("close_mic_awaiting_reply") is True,
            "continuous_speech_limit": cfg.get("speech_max_s", 15),
            "continue_listening_while_speaking": cfg.get("keep_listening_while_speaking", True) is not False,
            "ducking": bool(duck),
            "ducking_level": duck if duck else self.last_duck,
            "ducking_restore": cfg.get("music_restore_s"),
            "music_tolerant_wake": music_tolerant(cfg, self.board),
            "program_state": "idle",
        }
        ambient = bool(cfg.get("gravar_ambiente_janela"))  # any window counts: a custom one is still "on"
        activations = cfg.get("gravar_ativacoes") is True
        st["record_ambient"] = ambient
        st["record_activations"] = activations
        st["recordings_sync_last_ok"] = (
            datetime.fromtimestamp(sync_ok_mtime, timezone.utc).isoformat()
            if (ambient or activations) and isinstance(sync_ok_mtime, (int, float))
            and not isinstance(sync_ok_mtime, bool) else None)
        st["recordings_sync_last_ok_attributes"] = {"record_ambient": ambient, "record_activations": activations}
        if self.board == "xvf3800":
            st["xvf_sys_delay"] = cfg.get("xvf_sys_delay", XVF_DELAY_DEFAULT)
            st["voice_gate"] = cfg.get("voice_gate", True) is not False
            st["listen_beam"] = cfg.get("listen_beam", True) is not False
            ld = (status or {}).get("listen_direction")
            ld = ld if isinstance(ld, dict) else {}
            st["listening_direction"] = ld.get("deg")
            st["listening_direction_attributes"] = {"samples": ld.get("samples"), "by_beam": ld.get("by_beam"),
                                                    "second_cluster_deg": ld.get("second_cluster_deg")}
            st["beam_lock"] = cfg.get("beam_lock", True) is not False
            az = cfg.get("tv_azimuth_deg")
            st["two_beam_listening"] = cfg.get("two_beam_listening", True) is not False
            st["tv_azimuth"] = -1 if az is None else az
            st["tv_elevation"] = cfg.get("tv_elevation_deg", 0)
            st["caller_margin"] = cfg.get("caller_margin_db", 3.0)
            st["tv_margin"] = cfg.get("tv_margin_db", 6.0)
            st["caller_silence"] = cfg.get("caller_silence_s", 1.5)
            st["turn_ceiling"] = cfg.get("turn_max_s", 60)
            st["pi_turns_without_lock"] = cfg.get("pi_turns_without_lock", True) is not False
        if pct is not None:
            st["volume"] = pct
        for w in wakewords:
            st[f"wakeword_{w['nome']}_mode"] = MODES.get(w.get("modo"))
            st[f"wakeword_{w['nome']}_threshold"] = w.get("limiar")
        if status:
            st["program_state"] = STATES.get(str(status.get("estado")), "idle")
        self.program_keys = set(st)
        return st

    def to_program(self, cfg: dict, key: str, value) -> dict | None:
        """Translate a `set` into {"config": {...}} or {"wakeword": (name, mode)}; None = unknown key."""
        simple = {"do_not_disturb": "nao_perturbe", "mute": "mudo", "turn_sounds": "sons_turno", "alarm_volume": "volume_alertas", "alarm_ramp": "alarm_ramp_s",
                  "reply_wait": "espera_resposta_s",
                  "follow_up_window": "continuacao_s", "no_follow_up_while_music": "no_follow_up_while_music",
                  "no_follow_up_after_home_commands": "no_follow_up_after_home_commands",
                  "only_wake_word_interrupts": "only_wake_word_interrupts",
                  "end_of_speech_pause": "end_of_speech_pause_s",
                  "ducking_level": "music_duck_percent", "ducking_restore": "music_restore_s",
                  "close_mic_awaiting_reply": "close_mic_awaiting_reply",
                  "continuous_speech_limit": "speech_max_s",
                  "continue_listening_while_speaking": "keep_listening_while_speaking",
                  "xvf_sys_delay": "xvf_sys_delay", "beam_lock": "beam_lock",
                  "two_beam_listening": "two_beam_listening", "tv_elevation": "tv_elevation_deg",
                  "caller_margin": "caller_margin_db", "tv_margin": "tv_margin_db",
                  "caller_silence": "caller_silence_s", "turn_ceiling": "turn_max_s",
                  "pi_turns_without_lock": "pi_turns_without_lock",
                  "voice_gate": "voice_gate", "listen_beam": "listen_beam",
                  "music_tolerant_wake": "music_relaxed_wake"}
        if key == "tv_azimuth":
            value = None if value is None or value < 0 else value
            if isinstance(value, float) and value.is_integer():
                value = int(value)
            return {"config": {"tv_azimuth_deg": value}}
        if key in simple:
            if key in INT_KEYS and isinstance(value, float) and value.is_integer():
                value = int(value)  # HA number entities send 20.0; the program accepts only int here
            return {"config": {simple[key]: value}}
        if key == "record_activations":
            return {"config": {"gravar_ativacoes": bool(value)}}
        if key == "record_ambient":
            if not value:
                return {"config": {"gravar_ambiente_janela": None, "gravar_ambiente_ate": None}}
            # already on (any window): keep it; only a null window gets the factory one
            return {"config": {} if cfg.get("gravar_ambiente_janela") else {"gravar_ambiente_janela": AMBIENT_WINDOW}}
        if key == "follow_up_mode":
            return {"config": {"continuacao_s": int(self.last_follow_up) if value else 0}}
        if key == "volume":
            return {"config": {"volume_pct": int(round(float(value)))}}
        if key == "whisper_mode":
            return {"config": {"whisper_min_ratio_db": WHISPER_DEFAULT_DB if value else None}}
        if key == "ducking":
            return {"config": {"music_duck_percent": int(self.last_duck) if value else 0}}
        m = _WW.match(key)
        if not m:
            return None
        name, kind = m.groups()
        if kind == "mode":
            mode = MODES_BACK.get(value)
            return {"wakeword": (name, mode)} if mode else None
        release = not value  # 0 = automatic (owner 15/12): drop the mark, keep the value in use
        if name == "friday":  # Task 11b: set by hand = the owner's; the voice learning never changes it
            return {"config": {"limiar_palavra_manual": False} if release
                    else {"limiar_palavra": value, "limiar_palavra_manual": True}}
        extras = [(dict(e, limiar_manual=False) if release else dict(e, limiar=value, limiar_manual=True))
                  if e.get("nome") == name else e for e in cfg.get("palavras_extras", [])]
        return {"config": {"palavras_extras": extras}}


_CAUSES = {"verificador": "verifier", "sem_voz": "no_voice", "paciencia": "patience"}
_MODES = {"ativa": "active", "sombra": "shadow"}
_PLAIN = {"limiar": "threshold", "voz": "voice", "limiar_voz": "voice_threshold",
          "nota_verificador": "verifier_score", "limiar_verificador": "verifier_threshold",
          "razao_sussurro_db": "whisper_ratio_db", "sussurro": "whisper", "paciencia": "patience",
          "music_relaxed": "music_relaxed"}
_REC = re.compile(r"^[A-Za-z0-9_-]+\.wav$")


def activation_data(dados: dict) -> dict:
    """Map the program's Portuguese payload to English event attributes (absent stays absent)."""
    data = {"word": dados.get("palavra"), "score": dados.get("nota"), "duration_s": dados.get("duracao_s")}
    if dados.get("causa") in _CAUSES:
        data["cause"] = _CAUSES[dados["causa"]]
    if dados.get("modo") in _MODES:
        data["mode"] = _MODES[dados["modo"]]
    for src, dst in _PLAIN.items():
        if dados.get(src) is not None:
            data[dst] = dados[src]
    rec = dados.get("gravacao")
    if isinstance(rec, str) and _REC.match(rec):
        data["recording"] = rec
    return data


class Tracker:
    """Day counters and conversation state from the program's local events."""

    PENDING_S = 5.0

    def __init__(self, clock=time.monotonic, path: str | None = None, today=None, outbox=None) -> None:
        self._clock = clock
        self._outbox = outbox  # owner notices ("aviso" events) are persisted here; None = not kept
        self._path = path
        self._today = today or (lambda: date.today().isoformat())
        self._pending: dict[str, float] = {}
        self._act = 0
        self._rej = 0
        self._by_word: dict[str, int] = {}
        self._last = None
        self._conv = False
        self._load()

    def _load(self) -> None:
        """Restore today's counts after an agent restart (counts of an earlier day are dropped)."""
        if not self._path:
            return
        try:
            with open(self._path, encoding="utf-8") as f:
                saved = json.load(f)
            if saved.get("date") == self._today():
                self._act, self._rej = int(saved.get("act", 0)), int(saved.get("rej", 0))
                words = saved.get("by_word")
                if isinstance(words, dict):
                    self._by_word = {str(k): int(v) for k, v in words.items()}
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def _save(self) -> None:
        if not self._path:
            return
        try:
            os.makedirs(os.path.dirname(self._path) or ".", exist_ok=True)
            tmp = self._path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"date": self._today(), "act": self._act, "rej": self._rej,
                           "by_word": self._by_word}, f)
            os.replace(tmp, self._path)
        except OSError:
            pass

    def mark_ha(self, keys) -> None:
        """Keys the agent just wrote for HA: their echo from the program is origin `ha`."""
        keys = set(keys)
        if "volume_pct" in keys:
            keys.add("volume")  # the program echoes the pair
        now = self._clock()
        for k in keys:
            self._pending[k] = now + self.PENDING_S

    def _echo_of_ha(self, keys) -> bool:
        now = self._clock()
        self._pending = {k: t for k, t in self._pending.items() if t > now}
        return bool(keys) and all(k in self._pending for k in keys)

    def counters(self) -> dict:
        return {"activations_today": self._act, "rejected_today": self._rej,
                "activations_today_attributes": {"by_word": dict(self._by_word)}}

    def reset_day(self) -> dict:
        self._act = self._rej = 0
        self._by_word = {}
        self._save()
        return self.counters()

    def on_event(self, tipo: str, dados: dict) -> dict | None:
        if tipo == "ativacao":
            kind = RESULTS.get(dados.get("resultado"))
            if kind is None:
                return None
            state = {}
            if kind == "conversation":
                self._act += 1
                self._last = datetime.now(timezone.utc).isoformat()
                state["last_activation"] = self._last
                word = dados.get("palavra")
                if isinstance(word, str) and word:
                    self._by_word[word] = self._by_word.get(word, 0) + 1
                    state["last_wake_word"] = word
                    state["last_wake_word_attributes"] = {"score": dados.get("nota"), "at": self._last}
            elif kind == "rejected":
                self._rej += 1
            self._save()
            state.update(self.counters())
            data = activation_data(dados)
            return {"event": ("activation", kind, data), "state": state}
        if tipo == "onboarding":
            result = dados.get("resultado")
            if result not in ONBOARDING_RESULTS:
                return None
            return {"event": ("onboarding", result, {k: v for k, v in dados.items() if k != "resultado"})}
        if tipo == "tv_direction":
            result = dados.get("result")
            if result not in ("stored", "refused"):
                return None
            return {"event": ("tv_direction_learn", result, {k: v for k, v in dados.items() if k != "result"})}
        if tipo == "aviso":
            kind = dados.get("aviso")
            if self._outbox is None or kind not in KINDS:
                return None
            self._outbox.add(kind, {k: v for k, v in dados.items() if k not in ("aviso", "t")})  # t: program clock
            return {"notice": kind}
        if tipo == "timer":
            return {"event": ("timer", "finished", {"name": dados.get("nome"), "id": dados.get("id"),
                                                    "duration_s": dados.get("duracao_s")})}
        if tipo == "conversa":
            self._conv = dados.get("estado") == "aberta"  # idempotent: last one wins
            return {"state": {"program_state": "conversation" if self._conv else "idle"}}
        if tipo == "config":
            changes = dict(dados.get("mudancas") or {})
            origin = ORIGINS.get(dados.get("origem"), "agent")
            if dados.get("origem") == "porta" and self._echo_of_ha(changes):
                origin = "ha"
            return {"config": changes, "origin": origin}
        return None
