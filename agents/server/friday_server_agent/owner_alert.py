"""Voice notices on Telegram: the server agent forwards them to the bot's POST /owner_alert.

The phone push of a notice is made by Home Assistant (`friday_notice` event). This is the second leg: the same
sentence, to the owner's Telegram, through the bot that already holds the Telegram connection. Same pattern as
`announce.py`: the bearer is the announce token (the agent creates it, the bot reads it), never logged. Every failure
is swallowed here: Telegram is extra, the push must go out anyway.

Kinds that reach Telegram are the ones the VM itself puts in its outbox, the learned voices (Task 13) included.
Notices that the satellites emit on their own (`wake_threshold_changed`, `wake_threshold_no_room_audio`,
`voice_gate_switched`) go from the satellite to Home Assistant and never pass through the VM: push only.
`update_urgent` is in the outbox because Telegram did not take it, and it waits for Telegram in its own queue.
"""

from __future__ import annotations

import asyncio
import functools
import logging

from . import announce

LOG = logging.getLogger(__name__)

BOT_URL = "http://127.0.0.1:7860/owner_alert"
TIMEOUT_S = 10  # a slow Telegram must not hold the next notices for long
TELEGRAM_KINDS = frozenset({
    "profiles_changed",
    "voice_process_stale",
    "threshold_calibrated",
    "calibration_refused",
    "wake_threshold_braked",
    "wake_threshold_not_judged",
    "voice_learned",
    "voice_merged",
    "voice_pending",
})


def make_sender(post=functools.partial(announce.http_post, timeout=TIMEOUT_S), path: str | None = None,
                url: str = BOT_URL):
    """`async send(text) -> bool`. Never raises, never logs the token or the text."""
    bearer: list[str] = []

    async def send(text: str) -> bool:
        if not bearer:
            try:
                bearer.append(await asyncio.to_thread(announce.token, path or announce.token_path()))
            except OSError:
                LOG.warning("owner alert: no token")
                return False
        try:
            status, _ = await asyncio.to_thread(post, url, bearer[0], {"text": text})
        except (OSError, ValueError) as err:
            LOG.warning("owner alert: bot not reached (%s)", type(err).__name__)
            return False
        if status != 200:
            LOG.warning("owner alert: bot answered %s", status)
            return False
        return True

    return send


def make_mirror(send=None):
    """`async also(item)` for `notices.drain`: sends the notice of a listed kind to Telegram, with the count the
    phone push shows."""
    send = send or make_sender()

    async def also(item: dict) -> None:
        if item.get("kind") not in TELEGRAM_KINDS:
            return
        text = str(item["message"])
        if (item.get("count") or 1) > 1 and item.get("subjects", 1) == 1:  # several subjects say themselves
            text += f" ({item['count']} vezes na última hora)"
        await send(text)

    return also
