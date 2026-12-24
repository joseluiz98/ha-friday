"""The downloads of the System OTA from public sources. Nothing that identifies the house goes out: a generic
User-Agent, no cookie, no token. Every download has a time limit and a size limit."""
from __future__ import annotations

import time
import urllib.request

USER_AGENT = "system-ota"
TIMEOUT_S = 60                      # one wait for the server
TOTAL_S = 900                       # the whole file
PAGE_MAX = 300 * 1024 * 1024        # the Debian tracker is about 100 MB
_CHUNK = 1024 * 1024


def _copy(url: str, write, max_bytes: int) -> None:
    """A missing page raises urllib's HTTPError (an OSError with `code` 404)."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    end, size = time.monotonic() + TOTAL_S, 0
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
        while chunk := response.read(_CHUNK):
            size += len(chunk)
            if size > max_bytes:
                raise OSError("download over the size limit")
            if time.monotonic() > end:
                raise OSError("download over the time limit")
            write(chunk)


def fetch_page(url: str, max_bytes: int = PAGE_MAX) -> bytes:
    out = bytearray()
    _copy(url, out.extend, max_bytes)
    return bytes(out)


def download(url: str, path: str, max_bytes: int) -> None:
    with open(path, "wb") as f:
        _copy(url, f.write, max_bytes)
