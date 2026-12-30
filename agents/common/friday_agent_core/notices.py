"""Persisted outbox of owner notices, shared by the server and satellite agents.

A notice is a sentence the owner must hear about something the house did on its own. Each one is written to disk at
once, sent when the link to Home Assistant is up, and replayed after a reconnect. Notices of the same kind that
arrive within `min_gap_s` of the last one sent go out as a single notice with the sentence of each subject (a
satellite, a word, a voice, a process): the same subject merges (count adds up, data is the latest, first_at is kept). Notices whose last occurrence is older than `max_age_s` are dropped. Never logs notice contents.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from typing import Any, Callable

KINDS = (
    "listen_beam_learned",
    "listen_beam_moved",
    "listen_beam_guard",
    "routing_fallback",
    "profiles_changed",
    "threshold_calibrated",
    "calibration_refused",
    "voice_gate_fail_open",
    "voice_gate_switched",
    "voice_process_stale",
    "wake_threshold_changed",
    "wake_threshold_no_room_audio",
    "wake_threshold_braked",
    "wake_threshold_not_judged",
    "voice_learned",
    "voice_merged",
    "voice_pending",
    "update_urgent",
)

_LOG = logging.getLogger(__name__)

# what a notice is about: two notices of a kind merge only when all of these are equal
_SUBJECT = ("device", "word", "name", "person", "process", "group", "text")
_AT_ONCE = ("update_urgent",)     # these do not wait for `min_gap_s`: something can be down


def _subject(data: dict) -> tuple:
    return tuple(data.get(k) for k in _SUBJECT)


def _sujeito(data: dict) -> str:
    device = data.get("device")
    return f"O {device}" if device else "O satélite"


def _graus(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)  # the program sends degrees as floats: 90.0 reads as 90
    return f"{value} graus"


def _lista(items: list) -> str:
    names = [str(x) for x in items]
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " e " + names[-1]


def _hora(value: Any) -> str | None:
    """retry_at as local HH:MM when it is an epoch number; a non-empty text is shown as it is."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            return time.strftime("%H:%M", time.localtime(float(value)))
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    return text or None


# why the satellite paused its listening side (satellite/program/feixe_escuta.py), in plain words
_PAUSE_WHY = {
    "overload_rate": "porque não estava conseguindo acompanhar o som",
    "overload_queue": "porque estava demorando demais para processar o som",
    "worker_dead": "porque a leitura da direção parou",
}


def _num(value: Any) -> str:
    """0.55 -> 0,55 (decimal comma; no trailing zeros)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    return f"{value:g}".replace(".", ",")


def texto(kind: str, data: dict) -> str:
    """One plain Portuguese sentence for the owner. Never names internals (XVF, agente, servidor, modelo, feixe)."""
    s = _sujeito(data)
    if kind == "listen_beam_learned":
        deg = data.get("deg")
        extra = f" ({_graus(deg)})" if deg is not None else ""
        return f"{s} aprendeu de onde você costuma falar{extra}."
    if kind == "listen_beam_moved":
        a, b = data.get("from_deg"), data.get("to_deg")
        if a is None or b is None:
            return f"{s} mudou o lado de onde escuta."
        return f"{s} mudou o lado de onde escuta, de {_graus(a)} para {_graus(b)}."
    if kind == "listen_beam_guard":
        if data.get("state") == "off":
            quando = _hora(data.get("retry_at"))
            pauses = data.get("pauses")
            why = _PAUSE_WHY.get(data.get("reason"))
            why = f", {why}" if why else ""
            if pauses is not None:
                again = f"; tenta de novo às {quando}" if quando else ""
                return f"{s} pausou {pauses} vezes na última hora os ajustes automáticos do lado de escuta{why}{again}."
            ate = (f", até {quando}" if why else f" até {quando}") if quando else ""
            return f"{s} pausou os ajustes automáticos do lado de escuta{why}{ate}."
        return f"{s} voltou a ajustar sozinho o lado de escuta."
    if kind == "routing_fallback":
        return f"{s} não conseguiu escolher de que lado escutar e usou o ajuste padrão."
    if kind == "profiles_changed":
        people = data.get("people") or []
        onde = f" {_onde(data)}" if data.get("device") else ""
        if not people:
            return f"Atualizei o reconhecimento de voz{onde or ' da casa'}."
        return f"Atualizei o reconhecimento de voz de {_lista(people)}{onde}."
    if kind == "threshold_calibrated":
        windows = data.get("windows")
        base = f", com base em {windows} trechos de conversa" if windows is not None else ""
        return f"{s} ajustou a sensibilidade para ouvir você{base}."
    if kind == "calibration_refused":
        if data.get("reason") == "conversation":
            return (f"{s} não mudou a sensibilidade: uma conversa começou durante a gravação, "
                    "então aperte o botão de novo.")
        windows = data.get("windows")
        trechos = f"os {windows} trechos de conversa" if windows is not None else "os trechos de conversa"
        return f"{s} não mudou a sensibilidade: {trechos} não deram uma medida segura."
    if kind == "voice_gate_fail_open":
        if data.get("state") == "end":
            return f"{s} voltou a confirmar quem está falando."
        since = data.get("since")
        desde = f" desde {since}" if since else ""
        return (
            f"{s} está deixando passar qualquer voz{desde}, "
            "porque não consegue confirmar quem fala."
        )
    if kind == "voice_gate_switched":
        if data.get("on"):
            return f"{s} voltou a confirmar quem está falando antes de responder."
        return f"{s} parou de confirmar quem está falando; qualquer voz pode responder agora."
    if kind == "voice_process_stale":
        what = {
            "profile_growth": "o aprendizado das vozes que já conheço",
            "gate_threshold": "o ajuste de quem eu deixo falar comigo",
            "learned_voice": "o aprendizado de vozes novas",
            "wake_threshold": "o ajuste de quando eu acordo",
        }.get(data.get("process"), "um dos meus aprendizados de voz")
        days = data.get("days")
        quando = f"Há {days} dias" if days is not None else "Há alguns dias"
        return f"{quando} não registro {what}; acho que algo parou."
    if kind == "wake_threshold_changed":
        word, old, new, rate = data.get("word") or "de ativação", data.get("old"), data.get("new"), data.get("rate")
        base = f"{s} mudou sozinho o limiar da palavra {word} de {_num(old)} para {_num(new)}"
        if isinstance(rate, (int, float)) and not isinstance(rate, bool):
            return f"{base}; no som gravado da sala, ela acordaria sem ninguém chamar {_num(rate)} vez por hora."
        return f"{base}."
    if kind == "wake_threshold_no_room_audio":
        word = data.get("word") or "de ativação"
        hours = data.get("hours")
        tem = f"tem {_num(int(hours))} horas" if isinstance(hours, (int, float)) else "tem pouco"
        return (f"{s} não mudou o limiar da palavra {word}: {tem} de som gravado da sala e precisa de "
                f"{_num(data.get('min_hours', 34))}.")
    if kind == "wake_threshold_braked":
        word, th, rate = data.get("word") or "de ativação", data.get("threshold"), data.get("rate")
        vezes = (f" ({_num(rate)} vez por hora)" if isinstance(rate, (int, float)) and not isinstance(rate, bool)
                 else "")
        return (f"{s} ainda acorda com a TV mais do que o combinado na palavra {word}{vezes}; subir mais o limiar "
                f"faria perder chamadas: o mais alto que o som da sala permite é {_num(th)}.")
    if kind == "wake_threshold_not_judged":
        word = data.get("word") or "de ativação"
        return (f"{s} não ajusta sozinho o limiar da palavra {word}: ainda não sei reconhecer essa palavra no som "
                f"da sala, então o limiar fica como está.")
    if kind == "voice_learned":
        return (f"Aprendi uma voz nova {_onde(data)} ({_voz(data.get('name'))}): {data.get('windows')} trechos em "
                f"{data.get('conversations')} conversas, de {data.get('from')} a {data.get('to')}.")
    if kind == "voice_merged":
        return f"A voz que eu chamava de {_voz(data.get('name'))} é de {data.get('person')}; juntei as duas."
    if kind == "voice_pending":
        return (f"Estou quase aprendendo uma voz nova {_onde(data)}: {data.get('windows')} trechos em "
                f"{data.get('conversations')} conversas, parada desde {data.get('since')}.")
    if kind == "update_urgent":     # the message of an update that Telegram did not take (ota/notify.py)
        return str(data.get("text") or "")
    raise ValueError(f"unknown notice kind: {kind!r}")


def _onde(data: dict) -> str:
    """Where a learned voice is: "em <room or name of the satellite>"."""
    device = data.get("device")
    return f"em {device}" if device else "em casa"


def _voz(name) -> str:
    """voz_2 -> voz 2."""
    return str(name or "sem nome").replace("_", " ")


def _last_at(item: dict) -> float:
    return item.get("last_at", item["first_at"])


def _parse(raw: Any) -> tuple[list[dict], dict[str, float]]:
    """Validate the on-disk shape. Raises ValueError on anything unexpected."""
    if not isinstance(raw, dict):
        raise ValueError("outbox root is not an object")
    pending = raw.get("pending", [])
    sent = raw.get("sent", {})
    if not isinstance(pending, list) or not isinstance(sent, dict):
        raise ValueError("outbox sections have the wrong type")
    for item in pending:
        if (
            not isinstance(item, dict)
            or item.get("kind") not in KINDS
            or not isinstance(item.get("id"), str)
            or not isinstance(item.get("data"), dict)
            or not isinstance(item.get("count"), int)
            or not isinstance(item.get("first_at"), (int, float))
        ):
            raise ValueError("malformed pending notice")
    for kind, ts in sent.items():
        if kind not in KINDS or not isinstance(ts, (int, float)):
            raise ValueError("malformed sent record")
    return pending, {k: float(v) for k, v in sent.items()}


class Outbox:
    def __init__(
        self,
        path: str,
        clock: Callable[[], float] = time.time,
        max_age_s: float = 7 * 86400,
        min_gap_s: float = 3600,
    ) -> None:
        self._path = path
        self._clock = clock
        self._max_age_s = max_age_s
        self._min_gap_s = min_gap_s
        self._pending, self._sent = self._load()
        self.drain_lock = asyncio.Lock()  # one drain at a time per outbox: a handed-out notice is never pushed twice

    def add(self, kind: str, data: dict) -> None:
        if kind not in KINDS:
            raise ValueError(f"unknown notice kind: {kind!r}")
        now = self._clock()
        self._prune(now)
        for item in self._pending:
            # merge only into a pending notice no consumer has been handed yet; a handed-out one may be mid-send
            if item["kind"] == kind and not item.get("handed") and _subject(item["data"]) == _subject(data):
                item["count"] += 1
                item["data"] = dict(data)
                item["last_at"] = now
                break
        else:
            self._pending.append(
                {
                    "id": uuid.uuid4().hex[:12],
                    "kind": kind,
                    "data": dict(data),
                    "count": 1,
                    "first_at": now,
                    "handed": False,
                }
            )
        self._save()

    def due(self, now: float | None = None) -> list[dict]:
        """Notices ready to send now. A kind sent before waits `min_gap_s` after its last send, except _AT_ONCE."""
        if now is None:
            now = self._clock()
        changed = self._prune(now)
        ready: dict[str, list[dict]] = {}
        for item in self._pending:
            last = self._sent.get(item["kind"])
            if last is None or item["kind"] in _AT_ONCE or now >= last + self._min_gap_s:
                ready.setdefault(item["kind"], []).append(item)
        out = []
        for kind, items in ready.items():  # one notice of a kind, whatever the number of subjects
            batch = items[0]["id"]
            for item in items:
                if not item.get("handed") or item.get("batch") != batch:
                    item["handed"] = True  # stays pending until sent(); an unacknowledged one is handed out again
                    item["batch"] = batch
                    changed = True
            latest = max(reversed(items), key=_last_at)
            out.append(
                {
                    "id": batch,
                    "kind": kind,
                    "data": dict(latest["data"]),
                    "count": sum(i["count"] for i in items),
                    "subjects": len(items),
                    "first_at": min(i["first_at"] for i in items),
                    "message": " ".join(texto(kind, i["data"]) for i in items),
                }
            )
        if changed:
            self._save()
        return out

    def sent(self, ids) -> None:
        """Mark the given ids (from due) as delivered; anything added after due stays pending."""
        wanted = set(ids)
        now = self._clock()
        keep = []
        for item in self._pending:
            if item["id"] in wanted or item.get("batch") in wanted:
                self._sent[item["kind"]] = now
            else:
                keep.append(item)
        self._pending = keep
        self._save()

    def _prune(self, now: float) -> bool:
        before = (len(self._pending), len(self._sent))
        self._pending = [i for i in self._pending if now - _last_at(i) <= self._max_age_s]
        self._sent = {k: ts for k, ts in self._sent.items() if now - ts <= self._max_age_s}
        return before != (len(self._pending), len(self._sent))

    def _load(self) -> tuple[list[dict], dict[str, float]]:
        try:
            with open(self._path, encoding="utf-8") as f:
                raw = json.load(f)
        except FileNotFoundError:
            return [], {}
        except OSError as exc:
            _LOG.warning("notice outbox unreadable, starting empty: %s", exc)
            return [], {}
        except ValueError as exc:  # JSON or UTF-8 decoding
            return self._set_corrupt_aside(exc)
        try:
            return _parse(raw)
        except ValueError as exc:
            return self._set_corrupt_aside(exc)

    def _set_corrupt_aside(self, exc: Exception) -> tuple[list[dict], dict[str, float]]:
        bad = self._path + ".bad"
        try:
            os.replace(self._path, bad)
            _LOG.warning("notice outbox corrupt (%s), moved to .bad and starting empty", type(exc).__name__)
        except OSError as move_exc:
            _LOG.warning("notice outbox corrupt (%s) and could not be moved aside: %s", type(exc).__name__, move_exc)
        return [], {}

    def _save(self) -> None:
        tmp = self._path + ".tmp"
        try:
            os.makedirs(os.path.dirname(self._path) or ".", exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"pending": self._pending, "sent": self._sent}, f, ensure_ascii=False, indent=1, sort_keys=True)
            os.replace(tmp, self._path)
        except OSError as exc:
            _LOG.warning("notice outbox not saved: %s", exc)


async def drain(core, outbox: Outbox, also: Callable[[dict], Any] | None = None) -> int:
    """Push the owner notices due now, only while Home Assistant is connected; each is marked sent after its push.
    `also` (optional, async) gets each notice right after its push worked (the server agent sends the voice ones to
    Telegram). It is extra: when it fails the notice is still marked sent and the next one still goes out."""
    if not core.connected():
        return 0
    async with outbox.drain_lock:
        sent: list = []
        try:
            for item in outbox.due():
                if not core.connected():
                    break
                # the house adds "(N times in the last hour)" to a count above 1: several subjects say themselves
                count = item["count"] if item["subjects"] == 1 else 1
                await core.push_event("notice", item["kind"], {**item["data"], "message": item["message"], "count": count})
                sent.append(item["id"])
                if also is not None:
                    try:
                        await also(item)
                    except Exception as err:  # noqa: BLE001 - the extra leg never costs the notice
                        _LOG.warning("owner notice extra leg failed: %s", type(err).__name__)
        finally:
            outbox.sent(sent)  # only what was pushed; the rest stays pending
    return len(sent)


async def notice_loop(core, outbox: Outbox, every_s: float = 5.0, tick_s: float = 1.0, on_connect=None,
                      also=None) -> None:
    """Drains on every (re)connect of Home Assistant and then every `every_s` while connected. `on_connect` (optional,
    async) runs once per connect, before the drain. `also` goes to `drain`."""
    was_up = False
    last = None
    while True:
        up = core.connected()
        now = time.monotonic()
        if up and (not was_up or last is None or now - last >= every_s):
            last = now
            if not was_up and on_connect is not None:
                try:
                    await on_connect()
                except Exception as err:  # noqa: BLE001 - the next connect retries
                    _LOG.warning("on-connect step failed: %s", type(err).__name__)
            try:
                await drain(core, outbox, also)
            except Exception as err:  # noqa: BLE001 - the next pass retries
                _LOG.warning("owner notices not delivered this pass: %s", type(err).__name__)
        was_up = up
        await asyncio.sleep(tick_s)
