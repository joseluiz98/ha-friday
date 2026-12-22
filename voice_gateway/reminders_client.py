"""The OpenClaw scheduler through `openclaw gateway call`, in the same container."""
from __future__ import annotations  # `Scheduler.list` hides `list` in the class on Python 3.11

import asyncio
import contextlib
import json
import os
import signal

_DECODER = json.JSONDecoder()
_MAX_PAGES = 10


class SchedulerError(Exception):
    """`kind` is "refused" (nothing changed) or "unknown". It carries no parameters and no output."""

    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


async def run_command(argv: list[str]) -> tuple[int, bytes]:
    # its own process group: a child of the program would hold the pipe open after the kill
    process = await asyncio.create_subprocess_exec(
        *argv, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, start_new_session=True)
    try:
        out, _ = await process.communicate()
    except BaseException:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        await process.communicate()
        raise
    return process.returncode, out


def _last_json(text: str):
    """The last object or array that starts a line: log lines may come around the answer."""
    found, start = None, 0
    while start < len(text):
        end = start
        if text[start] in "{[":
            with contextlib.suppress(ValueError, RecursionError):
                found, end = _DECODER.raw_decode(text, start)
        newline = text.find("\n", end)
        start = len(text) if newline < 0 else newline + 1
    return found


def _is_refusal(answer) -> bool:
    """The gateway got the request and said no. Any other failure may have been received."""
    if not isinstance(answer, dict) or answer.get("ok") is not False:
        return False
    error = answer.get("error")
    return isinstance(error, dict) and error.get("type") == "gateway_request_error"


def _job(answer) -> dict:
    """An answer that names a job, at the top or under "job"."""
    if isinstance(answer, dict):
        job = answer.get("job", answer)
        if isinstance(job, dict) and isinstance(job.get("id"), str):
            return answer
    raise SchedulerError("unknown")


class Scheduler:
    def __init__(self, run=None, timeout_s: float = 10.0, list_timeout_s: float = 15.0):
        self._run, self._timeout_s = run or run_command, timeout_s
        self._list_timeout_s = list_timeout_s

    async def _call(self, method: str, params: dict):
        argv = ["openclaw", "gateway", "call", method, "--params", json.dumps(params), "--json"]
        try:
            code, out = await asyncio.wait_for(self._run(argv), self._timeout_s)
        except (OSError, asyncio.TimeoutError):
            raise SchedulerError("unknown") from None
        answer = _last_json(out.decode(errors="replace") if isinstance(out, bytes) else out)
        if code != 0:
            raise SchedulerError("refused" if _is_refusal(answer) else "unknown")
        return answer

    async def list(self) -> list[dict]:
        try:
            return await asyncio.wait_for(self._pages(), self._list_timeout_s)
        except asyncio.TimeoutError:
            raise SchedulerError("unknown") from None

    async def _pages(self) -> list[dict]:
        jobs, offset = [], 0
        for _ in range(_MAX_PAGES):
            answer = await self._call("cron.list", {"offset": offset} if offset else {})
            page = answer.get("jobs") if isinstance(answer, dict) else None
            if not isinstance(page, list) or not all(isinstance(job, dict) for job in page):
                raise SchedulerError("unknown")
            jobs += page
            next_offset = answer.get("nextOffset")
            if answer.get("hasMore") is not True or type(next_offset) is not int or next_offset <= offset:
                break
            offset = next_offset
        return jobs

    async def add(self, job: dict) -> dict:
        return _job(await self._call("cron.add", job))

    async def update(self, job_id: str, patch: dict) -> dict:
        return _job(await self._call("cron.update", {"id": job_id, "patch": patch}))

    async def remove(self, job_id: str) -> None:
        answer = await self._call("cron.remove", {"id": job_id})
        answer = answer if isinstance(answer, dict) else {}
        if answer.get("removed") is False or answer.get("ok") is False:
            raise SchedulerError("refused")
        if not (answer.get("removed") is True or answer.get("ok") is True):
            raise SchedulerError("unknown")
