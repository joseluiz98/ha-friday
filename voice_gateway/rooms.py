"""Commands for another room: find the room by its name and talk to its satellite through the local port."""
import asyncio
import logging
import re

import anuncios
from parar_timers import falar_com, ips, norm

ADDRESS_TIMEOUT_S = 2.5

ARTICLES = frozenset("o a os as no na nos nas do da dos das de em".split())
MESSAGE_RESULTS = {
    "playing": (True, "o recado está tocando agora"),
    "queued": (True, "o recado toca assim que terminar o que está em curso lá"),
    "do_not_disturb": (False, "o não perturbe está ligado lá: o recado não tocou"),
    "retrying": (False, "ainda sem confirmação de que o recado tocou; novas tentativas seguem por até 5 minutos"),
}
NOT_PLAYED = (False, "o recado não tocou")
NO_ANSWER = "sem resposta de lá: não se sabe se valeu"


class RoomError(ValueError):
    """No room matched, or more than one did (`many`). `rooms` lists all of them."""

    def __init__(self, rooms: list, many: bool = False):
        super().__init__("more than one room matches" if many else "no room matches")
        self.rooms, self.many = sorted(rooms), many


def _room(satellites: dict, sid: str) -> str:
    return satellites[sid].get("comodo") or sid


def words(text: str) -> tuple[str, ...]:
    return tuple(w for w in re.split(r"[\W_]+", norm(text)) if w and w not in ARTICLES)


def find_room(name: str | None, satellites: dict, own: str | None) -> str:
    wanted = words(name or "")
    if not wanted and own is not None:
        return own
    found = []
    if wanted:
        named = {sid: words(_room(satellites, sid)) for sid in satellites}
        found = [sid for sid, w in named.items() if w == wanted] or [
            sid for sid, w in named.items() if w and (set(w) <= set(wanted) or set(wanted) <= set(w))]
    if len(found) == 1:
        return found[0]
    if own in found:
        return own
    raise RoomError([_room(satellites, sid) for sid in satellites], many=len(found) > 1)


def other_room(name, satellites: dict, own: str | None, required: bool = False) -> str | None:
    """The satellite of another room that `name` points to; None for the own room."""
    name = "" if name is None else str(name)
    if required and not words(name):
        raise RoomError([_room(satellites, sid) for sid in satellites])
    sid = find_room(name, satellites, own)
    return None if sid == own else sid


def route(args: dict, own: str | None, make_deps, remembered=None):
    """(deps, satellite) for a call; satellite None is the own room. A call with neither a room nor a remembered
    timer id does not call make_deps. Raises RoomError."""
    name, timer_id = args.get("comodo"), args.get("id")
    if name:
        deps = make_deps()
        return deps, other_room(name, deps.satelites, own)
    if remembered and remembered.knows(timer_id):
        deps = make_deps()
        return deps, remembered.sid_for(timer_id, deps.satelites)
    return None, None


def without_room(args: dict) -> dict:
    return {k: v for k, v in args.items() if k != "comodo"}


def room_error(error: RoomError, key: str = "ok") -> dict:
    text = "mais de um cômodo combina" if error.many else "nenhum cômodo com esse nome"
    return {key: False, "erro": text, "comodos": error.rooms}


def from_room(result_of, answer: dict | None) -> dict:
    """The result of a command to another room. With no answer, the command may still have run there."""
    result = result_of(answer)
    return result if answer is not None else {**result, "erro": NO_ANSWER}


def in_room(result: dict, satellites: dict, sid: str) -> dict:
    """A result from another room: it names the room, and nobody here heard a confirmation."""
    return {**{k: v for k, v in result.items() if k != "confirmacao"}, "comodo": _room(satellites, sid)}


def with_own_room(result: dict, room: str, changed: bool) -> dict:
    key = "mudou" if changed else "ja_estava"
    return {**result, "ok": True, key: [*result.get(key, []), room]}


class TimerRooms:
    """The satellite of each timer this conversation made or listed in another room."""

    def __init__(self):
        self._sids = {}

    def remember(self, result: dict, sid: str) -> None:
        for timer in [result.get("timer"), *(result.get("timers") or []), *(result.get("cancelados") or [])]:
            if isinstance(timer, dict) and isinstance(timer.get("id"), str):
                self._sids[timer["id"]] = sid

    def knows(self, timer_id) -> bool:
        return isinstance(timer_id, str) and timer_id in self._sids

    def sid_for(self, timer_id, satellites: dict) -> str | None:
        sid = self._sids.get(timer_id) if self.knows(timer_id) else None
        return sid if sid in satellites else None


def other_rooms(satellites: dict, own: str | None) -> list[str]:
    return sorted({_room(satellites, sid) for sid in satellites if sid != own})


async def _ask(deps, sid: str, request) -> dict | None:
    try:
        answer = await asyncio.wait_for(falar_com(deps, sid, request), getattr(deps, "comando_timeout_s", 3.0))
    except Exception:
        return None
    return answer if isinstance(answer, dict) else None


async def _address(deps, sid: str) -> str | None:
    """The first address of the satellite that answers a status read."""
    for ip in await ips(deps, sid):
        try:
            if isinstance(await deps.status(ip, deps.satelites[sid]["senha"]), dict):
                return ip
        except Exception:
            continue
    return None


async def send_command(deps, sid: str, command: dict) -> dict | None:
    """Sends once: a volume step or a new timer must not be applied twice when only the answer is lost."""
    try:
        ip = await asyncio.wait_for(_address(deps, sid), ADDRESS_TIMEOUT_S)
        if ip is None:
            return None
        answer = await asyncio.wait_for(deps.comandar(ip, deps.satelites[sid]["senha"], command),
                                        getattr(deps, "comando_timeout_s", 3.0))
    except Exception:
        return None
    return answer if isinstance(answer, dict) else None


_running: set = set()  # strong reference: a task with none may be collected midway


def _log_failure(task: asyncio.Task) -> None:
    if not task.cancelled() and task.exception() is not None:
        logging.warning("rooms: work nobody waited for failed", exc_info=task.exception())


async def to_the_end(coro):
    """Waits for `coro` in its own task: a cancelled wait does not stop the work."""
    task = asyncio.ensure_future(coro)
    _running.add(task)
    task.add_done_callback(_running.discard)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        task.add_done_callback(_log_failure)
        raise


async def set_do_not_disturb(deps, sids: list[str], on: bool) -> dict:
    async def one(sid):
        status = await _ask(deps, sid, deps.status)
        if status is None:
            return "sem_resposta"
        if status.get("nao_perturbe") is on:
            return "ja_estava"
        written = await _ask(deps, sid, lambda ip, senha: deps.mudar_config(ip, senha, {"nao_perturbe": on}))
        return "sem_resposta" if written is None else "mudou"

    outcomes = await asyncio.gather(*[one(sid) for sid in sids])
    result = {"ok": any(o != "sem_resposta" for o in outcomes), "nao_perturbe": on}
    for key in ("mudou", "ja_estava", "sem_resposta"):
        names = [_room(deps.satelites, sid) for sid, o in zip(sids, outcomes) if o == key]
        if names:
            result[key] = names
    return result


async def say_in_room(deps, sid: str, message: str) -> dict:
    try:
        sent = await anuncios.anunciar({"text": message, "satellites": [sid]}, deps)
        ok, text = MESSAGE_RESULTS.get(sent["satelites"].get(sid), NOT_PLAYED)
    except ValueError:
        ok, text = NOT_PLAYED
    return {"ok": ok, "comodo": _room(deps.satelites, sid), "situacao": text}
