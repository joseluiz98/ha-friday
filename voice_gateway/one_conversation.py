"""One person, one conversation: the wake word on a second satellite ends the conversation left on the first (26/12/2026).

A satellite with an open conversation does not look for the wake word, so it sends no claim and never loses a round: the
arbiter sees one claimant only and both conversations go on. 17/11 to 26/12: 76 pairs of overlapping conversations; in
almost all the same person had called again from the other satellite, and the one left behind answered the room or acted
on it (30/11: it turned on the fan that the person had just told the other one to turn off).

The conversation left behind ends without a sound. Work in progress ends first: her speech, a tool, a request to the
brain. Pure asyncio; the gateway passes the facts and the way to close."""
import asyncio
import logging

STEP_S = 0.2
SETTLE_S = 4.0  # after work: a brain answer waits for 2 s of silence and takes about 1 s more to be spoken


class _Open:
    def __init__(self, sat, busy, close):
        self.sat, self.busy, self.close, self.leaving = sat, busy, close, False


class OpenConversations:
    def __init__(self, step_s=STEP_S, settle_s=SETTLE_S):
        self._step, self._settle = step_s, settle_s
        self._open: dict[str, _Open] = {}
        self._tasks: set = set()

    def joined(self, session: str, sat: str, busy, close) -> None:
        """A person opened `session` on `sat`. `busy()`: work in progress there. `close()` ends it without a sound."""
        for name, other in list(self._open.items()):
            if other.sat != sat and not other.leaving:
                other.leaving = True
                task = asyncio.get_running_loop().create_task(self._leave(name, other))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)
        self._open[session] = _Open(sat, busy, close)

    def left(self, session: str) -> None:
        self._open.pop(session, None)

    async def _leave(self, name: str, conversation: _Open) -> None:
        try:
            quiet = self._settle  # idle now: nothing to wait for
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
