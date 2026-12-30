"""A request that reached her cut in the middle runs nothing (28/12/2026).

27/12, 20:38:54: the satellite saw no speech after "Friday" and closed the turn in the middle of a question.
The model filled the gap with a guess and turned off another device.

The text alone does not tell a cut request: from 3/11 to 27/12, the transcript of 28 turns with an action ended in a
word like "de" or "a", and 27 of the actions were right (the transcript loses the last word, the model hears it). So
the guard needs both signs: the turn ended with nothing seen after the word, and the transcript ends in the middle of
a phrase or is empty. Then the tool answers with the fact, and she asks for what is missing.

No Pipecat here: bot.py feeds it and takeover.Session asks it before each tool."""
import asyncio
import re

# Portuguese words that ask for another word after them. "para" is out: "Friday, para" is a complete request (stop).
OPEN_ENDS = frozenset("a o as os um uma de do da dos das no na nos nas em ao aos com por pelo pela pelos pelas pro pra "
                      "e ou meu minha meus minhas".split())
# Tools that change nothing. The request to the brain is out of the guard too: it can answer that something is missing.
HARMLESS = frozenset({"perguntar_ao_cerebro", "homeassistant__GetLiveContext", "llm__GetDateTime", "todo__get_items",
                      "script__calendar_events", "script__previsao_do_tempo", "script__proximo_jogo",
                      "script__music_now_playing", "media_player__search_media", "read_skill", "search_skills",
                      "read_list", "list_reminders", "consultar_timers", "tell_something_new",
                      "encerrar_conversa"})
TRANSCRIPT_WAIT_S = 0.6


def ends_open(text: str) -> bool:
    """True when the text ends in the middle of a phrase, or is empty."""
    words = re.findall(r"\w+", (text or "").lower())
    return not words or words[-1] in OPEN_ENDS


def piece_of(message) -> str:
    """The transcript piece of the person in a message of the model service, or ""."""
    said = getattr(getattr(message, "server_content", None), "input_transcription", None)
    text = getattr(said, "text", None)
    return text if isinstance(text, str) else ""


def fact(text: str) -> dict:
    """What the model reads: a fact, no order, no mechanism."""
    heard = " ".join((text or "").split()[-6:])
    end = f"termina em “{heard}”, sem dizer o resto" if heard else "nada do pedido se ouviu"
    return {"ok": False, "feito": False,
            "situacao": f"Nada foi feito: o pedido chegou pela metade ({end}). Só quem pediu sabe o que faltou."}


class CutRequest:
    """The turn of the person that is open or was the last to close."""

    def __init__(self, sleep=asyncio.sleep):
        self._sleep = sleep
        self._text, self._unseen = "", False
        self.refused = set()  # names of the tools refused in this turn: they are no home command

    def turn_started(self) -> None:
        self._text, self._unseen = "", False
        self.refused.clear()

    def heard(self, piece: str) -> None:
        """A piece of the transcript of the person, as the model service sends it."""
        self._text += piece or ""

    def turn_ended(self, nothing_seen: bool) -> None:
        self._unseen = self._unseen or bool(nothing_seen)

    async def refuse(self, tool: str):
        """None = the tool may run. Else the fact that answers the call."""
        if not self._unseen or tool in HARMLESS:
            return None
        waited = 0.0
        while not self._text.strip() and waited < TRANSCRIPT_WAIT_S:
            await self._sleep(0.1)
            waited += 0.1
        if not ends_open(self._text):
            return None
        self.refused.add(tool)
        return fact(self._text)

