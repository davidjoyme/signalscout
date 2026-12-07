"""Greenhouse Job Board API: https://developers.greenhouse.io/job-board.html"""
from __future__ import annotations

from .base import Posting, get_json, html_to_text, parse_ts

ats = "greenhouse"
URL = "https://boards-api.greenhouse.io/v1/boards/{token}/jobs"


def parse(payload: dict) -> list[Posting]:
    out = []
    for j in payload.get("jobs", []):
        depts = [d.get("name") for d in j.get("departments") or [] if d.get("name")]
        out.append(
            Posting(
                ats=ats,
                external_id=str(j["id"]),
                title=j.get("title", "").strip(),
                department=", ".join(depts) or None,
                location=(j.get("location") or {}).get("name"),
                url=j.get("absolute_url"),
                description=html_to_text(j.get("content")),
                posted_at=parse_ts(j.get("first_published") or j.get("updated_at")),
            )
        )
    return out


def fetch(token: str) -> list[Posting]:
    return parse(get_json(ats, URL.format(token=token), params={"content": "true"}))
