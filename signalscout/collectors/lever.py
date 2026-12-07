"""Lever Postings API: https://github.com/lever/postings-api"""
from __future__ import annotations

from .base import BoardNotFound, Posting, get_json, html_to_text, parse_ts

ats = "lever"
URL = "https://api.lever.co/v0/postings/{token}"


def parse(payload: list) -> list[Posting]:
    out = []
    for j in payload or []:
        cats = j.get("categories") or {}
        sections = " ".join(
            f"{s.get('text', '')} {html_to_text(s.get('content'))}" for s in j.get("lists") or []
        )
        description = " ".join(
            filter(None, [j.get("descriptionPlain"), sections, j.get("additionalPlain")])
        )
        out.append(
            Posting(
                ats=ats,
                external_id=str(j["id"]),
                title=(j.get("text") or "").strip(),
                department=cats.get("department") or cats.get("team"),
                location=cats.get("location"),
                url=j.get("hostedUrl"),
                description=description.strip(),
                posted_at=parse_ts(j.get("createdAt")),
            )
        )
    return out


def fetch(token: str) -> list[Posting]:
    payload = get_json(ats, URL.format(token=token), params={"mode": "json"})
    if isinstance(payload, dict):  # Lever returns {"ok": false, ...} for unknown boards
        raise BoardNotFound(token)
    return parse(payload)
