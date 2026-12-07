"""Shared pieces for the job-board collectors."""
from __future__ import annotations

import hashlib
import html
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol

import requests

from .. import config


@dataclass
class Posting:
    ats: str
    external_id: str
    title: str
    department: str | None
    location: str | None
    url: str | None
    description: str
    posted_at: datetime | None

    def content_hash(self, domain: str) -> str:
        """Same company + same normalized title + same location = same job (catches reposts)."""
        norm_title = re.sub(r"[^a-z0-9]+", " ", self.title.lower()).strip()
        norm_loc = re.sub(r"[^a-z0-9]+", " ", (self.location or "").lower()).strip()
        return hashlib.sha1(f"{domain}|{norm_title}|{norm_loc}".encode()).hexdigest()


class BoardNotFound(Exception):
    """The board token doesn't exist on this ATS."""


class Collector(Protocol):
    ats: str

    def fetch(self, token: str) -> list[Posting]: ...


_session: requests.Session | None = None
_last_call: dict[str, float] = {}


def session() -> requests.Session:
    global _session
    if _session is None:
        _session = requests.Session()
        _session.headers["User-Agent"] = config.USER_AGENT
    return _session


def get_json(ats: str, url: str, params: dict | None = None, retries: int = 3):
    """GET with per-ATS pacing, retries on 429/5xx, and BoardNotFound on 404."""
    for attempt in range(retries):
        wait = config.REQUEST_PAUSE - (time.monotonic() - _last_call.get(ats, 0))
        if wait > 0:
            time.sleep(wait)
        _last_call[ats] = time.monotonic()
        try:
            r = session().get(url, params=params, timeout=config.HTTP_TIMEOUT)
        except requests.RequestException:
            if attempt == retries - 1:
                raise
            time.sleep(2 ** attempt)
            continue
        if r.status_code == 404:
            raise BoardNotFound(url)
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(float(r.headers.get("Retry-After", 2 ** (attempt + 1))))
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError(f"Gave up on {url} after {retries} attempts")


_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


def html_to_text(raw: str | None) -> str:
    if not raw:
        return ""
    text = html.unescape(raw)          # Greenhouse double-escapes its HTML
    text = _TAG.sub(" ", text)
    return _WS.sub(" ", html.unescape(text)).strip()


def parse_ts(value) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):  # Lever: epoch milliseconds
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
