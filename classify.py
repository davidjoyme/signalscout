"""Step 2: ask an LLM what each keyword-matched posting actually means.

Keywords are the cheap first filter (high recall, some false positives). The LLM reads the
title and description of every keyword match and decides:
  * is this a real buying signal for this pack?  (relevant)
  * which of the pack's signals does it show?    (signals)
  * a short plain-English label                  (summary, e.g. "building an inference team")

Verdicts are cached per job (content_hash) + pack + prompt version, so each job is labeled
once; editing a pack's signals or instructions changes the version and triggers re-labeling.
"""
from __future__ import annotations

import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

from .llm import make_llm, resolve_config
from .packs import Pack, load_all
from .score import LOOKBACK_DAYS

MAX_DESCRIPTION_CHARS = 3500
PROMPT_TEMPLATE_VERSION = "v2-json"

SYSTEM_TEMPLATE = """You label job postings for a B2B sales-intelligence tool called SignalScout.
A posting is a buying signal when it shows the hiring company is building or scaling a capability
in-house, so that team will soon need to buy tools or services for it.

Signal pack: {title}
{description}

Rules for this pack:
{instructions}

Signals you can assign (use only these keys):
{signal_list}

Judge the role from its title and responsibilities, not from boilerplate about the company.

Reply with one JSON object and nothing else, with exactly these fields:
{fields}"""

SCHEMA = {
    "type": "object",
    "properties": {
        "relevant": {
            "type": "boolean",
            "description": "True only if the role itself is a buying signal under the rules.",
        },
        "signals": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Signal keys this posting shows. Empty when relevant is false.",
        },
        "summary": {
            "type": "string",
            "description": "What the hiring shows, max 8 words, lowercase, e.g. "
                           "'building an inference team' or 'scaling outbound'.",
        },
        "confidence": {"type": "number", "description": "0 to 1."},
        "reason": {"type": "string", "description": "One short sentence explaining the call."},
    },
    "required": ["relevant", "signals", "summary", "confidence", "reason"],
}


@dataclass
class Task:
    pack: Pack
    posting: dict  # id, content_hash, title, department, location, description, company, domain


def system_prompt(pack: Pack) -> str:
    signal_list = "\n".join(f"- {s.key}: {s.description}" for s in pack.signals)
    fields = "\n".join(
        f'- "{k}" ({v["type"]}{" of strings" if v["type"] == "array" else ""}): {v["description"]}'
        for k, v in SCHEMA["properties"].items()
    )
    return SYSTEM_TEMPLATE.format(
        title=pack.title, description=pack.description,
        instructions=pack.llm_instructions or "(none)", signal_list=signal_list, fields=fields,
    )


def prompt_version(pack: Pack) -> str:
    """Changes whenever the prompt or the pack's signal definitions change."""
    blob = json.dumps(
        [PROMPT_TEMPLATE_VERSION, system_prompt(pack)], sort_keys=True
    )
    return hashlib.sha1(blob.encode()).hexdigest()[:10]


def user_message(p: dict) -> str:
    desc = (p.get("description") or "")[:MAX_DESCRIPTION_CHARS]
    return (
        f"Company: {p['company']} ({p['domain']})\n"
        f"Title: {p['title']}\n"
        f"Department: {p.get('department') or '-'}\n"
        f"Location: {p.get('location') or '-'}\n\n"
        f"Description:\n{desc or '(no description)'}"
    )


def normalize(pack: Pack, raw: dict[str, Any]) -> dict[str, Any]:
    keys = {s.key for s in pack.signals}
    relevant = bool(raw.get("relevant"))
    signals = [k for k in dict.fromkeys(raw.get("signals") or []) if k in keys]
    if not signals:
        relevant = False
    if not relevant:
        signals = []
    try:
        conf = min(1.0, max(0.0, float(raw.get("confidence", 0.5))))
    except (TypeError, ValueError):
        conf = 0.5
    return {
        "relevant": relevant,
        "signals": signals,
        "summary": (raw.get("summary") or "").strip()[:80] or None,
        "confidence": conf,
        "reason": (raw.get("reason") or "").strip()[:300] or None,
    }


def candidates(conn, packs: dict[str, Pack], only_hashes: set[str] | None = None,
               now: datetime | None = None) -> list[Task]:
    """Distinct jobs inside the scoring window that match at least one keyword signal."""
    rows = conn.execute(
        """SELECT DISTINCT ON (p.content_hash)
                  p.id, p.content_hash, p.title, p.department, p.location, p.description,
                  p.url, p.domain, c.name AS company,
                  COALESCE(p.posted_at, p.first_seen) AS effective_at
           FROM postings p JOIN companies c ON c.domain = p.domain AND c.active
           WHERE COALESCE(p.posted_at, p.first_seen) > %(now)s - make_interval(days => %(lb)s)
             AND (p.closed_at IS NULL OR p.closed_at > %(now)s - make_interval(days => %(lb)s))
           ORDER BY p.content_hash, effective_at DESC""",
        {"now": now or datetime.now(timezone.utc), "lb": LOOKBACK_DAYS},
    ).fetchall()
    if only_hashes is not None:
        rows = [r for r in rows if r["content_hash"] in only_hashes]
    rows.sort(key=lambda r: r["effective_at"], reverse=True)  # newest first
    tasks = []
    for pack in packs.values():
        for r in rows:
            if pack.match(r["title"], r["description"] or ""):
                tasks.append(Task(pack, r))
    return tasks


def already_done(conn, pack: Pack) -> set[str]:
    rows = conn.execute(
        "SELECT content_hash FROM classifications WHERE pack = %s AND prompt_version = %s",
        (pack.name, prompt_version(pack)),
    ).fetchall()
    return {r["content_hash"] for r in rows}


def save(conn, task: Task, model: str, verdict: dict) -> None:
    conn.execute(
        """INSERT INTO classifications (content_hash, pack, prompt_version, model, relevant,
               signals, summary, confidence, reason, posting_id)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT (content_hash, pack, prompt_version) DO UPDATE
           SET model = EXCLUDED.model, relevant = EXCLUDED.relevant, signals = EXCLUDED.signals,
               summary = EXCLUDED.summary, confidence = EXCLUDED.confidence,
               reason = EXCLUDED.reason, posting_id = EXCLUDED.posting_id, created_at = now()""",
        (task.posting["content_hash"], task.pack.name, prompt_version(task.pack), model,
         verdict["relevant"], verdict["signals"], verdict["summary"], verdict["confidence"],
         verdict["reason"], task.posting["id"]),
    )


def classify(
    conn,
    llm: Callable[[str, str], dict] | None = None,
    packs: dict[str, Pack] | None = None,
    max_items: int | None = None,
    only_hashes: set[str] | None = None,
    workers: int = 4,
    now: datetime | None = None,
) -> dict:
    packs = packs or load_all()
    if llm is None:
        cfg = resolve_config()
        if cfg is None:
            return {"skipped": "no LLM key set (OPENAI_API_KEY or DASHSCOPE_API_KEY); "
                               "using keyword signals only"}
        llm = make_llm(cfg)
    model = getattr(llm, "model", "unknown")

    done = {name: already_done(conn, p) for name, p in packs.items()}
    todo = [t for t in candidates(conn, packs, only_hashes, now)
            if t.posting["content_hash"] not in done[t.pack.name]]
    if max_items is None:
        max_items = int(os.environ.get("SIGNALSCOUT_LLM_MAX", "300"))
    batch, remaining = todo[:max_items], max(0, len(todo) - max_items)

    stats: dict[str, Any] = {"model": model, "to_label": len(todo), "labeled": 0,
                             "relevant": 0, "errors": 0, "remaining": remaining,
                             "by_pack": {n: {"labeled": 0, "relevant": 0} for n in packs}}
    prompts = {name: system_prompt(p) for name, p in packs.items()}

    def work(t: Task) -> tuple[Task, dict]:
        return t, normalize(t.pack, llm(prompts[t.pack.name], user_message(t.posting)))

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = [pool.submit(work, t) for t in batch]
        for i, f in enumerate(as_completed(futures), 1):
            try:
                task, verdict = f.result()
            except Exception as e:
                stats["errors"] += 1
                stats.setdefault("first_error", str(e)[:300])
                continue
            save(conn, task, model, verdict)
            stats["labeled"] += 1
            stats["relevant"] += int(verdict["relevant"])
            bp = stats["by_pack"][task.pack.name]
            bp["labeled"] += 1
            bp["relevant"] += int(verdict["relevant"])
            if i % 25 == 0:
                conn.commit()
                print(f"  labeled {i}/{len(batch)}")
    conn.commit()
    return stats


def verdicts(conn, pack: Pack) -> dict[str, dict]:
    """content_hash -> current-version verdict, for detect() and the eval report."""
    rows = conn.execute(
        """SELECT content_hash, relevant, signals, summary, confidence, reason
           FROM classifications WHERE pack = %s AND prompt_version = %s""",
        (pack.name, prompt_version(pack)),
    ).fetchall()
    return {r["content_hash"]: r for r in rows}
