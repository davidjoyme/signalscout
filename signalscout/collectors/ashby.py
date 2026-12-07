"""Ashby public Job Posting API: https://developers.ashbyhq.com/docs/public-job-posting-api"""
from __future__ import annotations

from .base import BoardNotFound, Posting, get_json, html_to_text, parse_ts

ats = "ashby"
URL = "https://api.ashbyhq.com/posting-api/job-board/{token}"


def parse(payload: dict) -> list[Posting]:
    out = []
    for j in payload.get("jobs", []):
        if j.get("isListed") is False:
            continue
        out.append(
            Posting(
                ats=ats,
                external_id=str(j["id"]),
                title=(j.get("title") or "").strip(),
                department=j.get("department") or j.get("team"),
                location=j.get("location"),
                url=j.get("jobUrl"),
                description=j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml")),
                posted_at=parse_ts(j.get("publishedAt")),
            )
        )
    return out


def fetch(token: str) -> list[Posting]:
    payload = get_json(ats, URL.format(token=token))
    if not isinstance(payload, dict) or "jobs" not in payload:
        raise BoardNotFound(token)
    return parse(payload)
