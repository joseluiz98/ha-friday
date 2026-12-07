"""The `friday` container log, readable even when an old rotated file is corrupt.

A power cut can leave NUL bytes in a json-file log. `docker logs --since` reads the files from the oldest and exits 1
when it reaches them, whatever the age asked for; a short `--tail` starts after them. On 07/12 this made a healthy
release look unhealthy and rolled it back."""
from __future__ import annotations

import subprocess
from typing import Callable

TAILS = (None, 20000, 4000, 800, 200)  # None = everything since `since`; the tails only when docker refuses that


def friday_log(since: str, run: Callable = subprocess.run, timeout: float = 30) -> str | None:
    """stdout and stderr of the container since `since`; None when docker cannot give even a short tail."""
    for tail in TAILS:
        cut = [] if tail is None else ["--tail", str(tail)]
        r = run(["docker", "logs", "--since", since, *cut, "friday"], stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, errors="replace", timeout=timeout)
        if r.returncode == 0:
            return r.stdout or ""
    return None
