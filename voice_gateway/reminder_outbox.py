"""Texts of reminders that Telegram did not take, kept in a file until it takes them (30/12/2026).

The scheduler sends a reminder to Telegram one time only. With the internet down at that moment, the text was lost."""
import asyncio
import json
import logging
import os
import time
from datetime import datetime
from zoneinfo import ZoneInfo

KEEP_S = 7 * 86400
RETRY_S = 120
_MAX = 50
_LOCAL = ZoneInfo("America/Sao_Paulo")


def not_delivered(event) -> bool:
    """A good run whose text did not go out. "unknown" counts: the same text two times is better than none."""
    return (isinstance(event, dict) and event.get("action") == "finished" and event.get("status") == "ok"
            and bool(str(event.get("summary") or "").strip()) and bool(event.get("deliveryError"))
            and event.get("deliveryStatus") != "delivered")


class Outbox:
    def __init__(self, path: str, send, now=time.time, retry_s: float = RETRY_S):
        self._path, self._send, self._now, self._retry_s, self._task = path, send, now, retry_s, None

    def _read(self) -> list[dict]:
        try:
            with open(self._path, encoding="utf-8") as fh:
                items = json.load(fh)
        except (OSError, ValueError):
            return []
        limit = self._now() - KEEP_S
        return [i for i in items if isinstance(i, dict) and isinstance(i.get("text"), str)
                and isinstance(i.get("at"), (int, float)) and i["at"] > limit] if isinstance(items, list) else []

    def _write(self, items: list[dict]) -> None:
        tmp = f"{self._path}.tmp"
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as fh:
            json.dump(items[-_MAX:], fh, ensure_ascii=False)
        os.replace(tmp, self._path)

    def add(self, text: str) -> None:
        """Never raises: the reminder must still ring at home."""
        try:
            self._write([*self._read(), {"text": text, "at": self._now()}])
        except OSError as error:
            logging.error("reminder outbox: not kept (%s)", type(error).__name__)
        self.start()

    def start(self) -> None:
        """Also at the start of the program: a power cut takes the internet and this program at the same time."""
        if self._read() and (self._task is None or self._task.done()):
            self._task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        while self._read():
            await asyncio.sleep(self._retry_s)
            await self.flush()

    async def flush(self) -> None:
        for item in self._read():
            when = datetime.fromtimestamp(item["at"], _LOCAL).strftime("%d/%m às %H:%M")
            try:
                await self._send(f"Lembrete de {when}, que não saiu na hora: {item['text']}")
            except Exception as error:
                logging.info("reminder outbox: still not sent (%s)", type(error).__name__)
                return
            self._write([i for i in self._read() if i != item])
            logging.warning("reminder outbox: one late reminder sent")
