"""Small stdlib HTTP helpers with retries and polite back-off (no requests dependency)."""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import __version__

log = logging.getLogger(__name__)

USER_AGENT = f"sg-satellite-studio/{__version__}"
RETRY_STATUSES = {429, 500, 502, 503, 504}


def _request(url: str, data: bytes | None, headers: dict[str, str], timeout: float):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT, **headers})
    return urllib.request.urlopen(req, timeout=timeout)  # noqa: S310 - https URLs from config


def request_json(
    url: str, payload: dict | None = None, *, timeout: float = 60, retries: int = 4
) -> Any:
    """GET (or POST when ``payload`` is given) a JSON document, retrying transient errors."""
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    for attempt in range(retries + 1):
        try:
            with _request(url, data, headers, timeout) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            if exc.code not in RETRY_STATUSES or attempt == retries:
                raise
            wait = 2**attempt
            log.warning("HTTP %s from %s, retrying in %ss", exc.code, url, wait)
            time.sleep(wait)
        except urllib.error.URLError:
            if attempt == retries:
                raise
            time.sleep(2**attempt)
    raise RuntimeError("unreachable")


def download(url: str, dest: Path, *, timeout: float = 300) -> Path:
    """Stream ``url`` to ``dest`` via a temporary file so partial downloads never look complete."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    with _request(url, None, {}, timeout) as resp, open(tmp, "wb") as fh:
        while chunk := resp.read(1 << 20):
            fh.write(chunk)
    tmp.replace(dest)
    return dest
