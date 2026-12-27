"""One person, one conversation: the wake word on a second satellite ends the conversation left on the first (26/12/2026).

A satellite with an open conversation does not look for the wake word, so it sends no claim and never loses a round: the
arbiter sees one claimant only and both conversations go on. 17/11 to 26/12: 76 pairs of overlapping conversations; in
almost all the same person had called again from the other satellite, and the one left behind answered the room or acted
on it (30/11: it turned on the fan that the person had just told the other one to turn off).

The conversation left behind takes no new request from that moment and ends without a sound. Work in progress ends first:
the turn already begun, her speech, a tool, a request to the brain. If the wake word cuts her there again, the person is
back: that conversation goes on and the other one leaves. Pure asyncio; the gateway passes the facts and the actions."""
import asyncio
import logging

STEP_S = 0.2
SETTLE_S = 4.0  # after work: a brain answer waits for 2 s of silence and takes about 1 s more to be spoken
IDLE_S = 2.0    # with no work in sight: a request just said, or an answer just handed over, shows up within this time


class _Open:
    def __init__(self, sat, busy, close, leave):
        self.sat, self.busy, self.close, self.leave, self.task = sat, busy, close, leave, None


class OpenConversations:
    def __init__(self, step_s=STEP_S, settle_s=SETTLE_S, idle_s=IDLE_S):
        self._step, self._settle, self._idle = step_s, settle_s, idle_s
        self._open: dict[str, _Open] = {}

    def joined(self, session: str, sat: str, busy, close, leave=lambda leaving: None) -> None:
        """A person opened `session` on `sat`. `busy()`: work in progress there. `close()` ends it without a sound.
        `leave(True)`: it takes no new request; `leave(False)`: it does again."""
        self._others_leave(sat)
        self._open[session] = _Open(sat, busy, close, leave)

    def returned(self, session: str) -> None:
        """The wake word cut her in `session`: the person is there."""
        conversation = self._open.get(session)
        if conversation is None:
            return
        if conversation.task is not None:
            conversation.task.cancel()
            conversation.task = None
            conversation.leave(False)
        self._others_leave(conversation.sat)

    def left(self, session: str) -> None:
        self._open.pop(session, None)

    def _others_leave(self, sat: str) -> None:
        for name, other in list(self._open.items()):
            if other.sat != sat and other.task is None:
                other.leave(True)
                other.task = asyncio.get_running_loop().create_task(self._end(name, other))

    async def _end(self, name: str, conversation: _Open) -> None:
        try:
            quiet = self._settle - self._idle
            while self._open.get(name) is conversation:
                if conversation.busy():
                    quiet = 0.0
                elif quiet >= self._settle:
                    logging.info("one conversation [%s]: the person is talking to another satellite", name)
                    conversation.close()
                    return
                else:
                    quiet += self._step
                await asyncio.sleep(self._step)
        except Exception:  # the new conversation must not depend on the old one
            logging.exception("one conversation: could not end [%s]", name)
