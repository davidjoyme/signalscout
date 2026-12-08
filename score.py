"""Rank accounts per pack. The formula is deliberately simple enough to explain in one line:

    score = strength x growth_multiplier x size_multiplier

    strength          = sum over distinct signal postings of  weight x 0.5 ^ (age_days / HALF_LIFE)
                        (a posting that triggers several signals counts once, at its top weight)
    growth_multiplier = 1 + 0.25 x log2((recent + 1) / (baseline + 1)),  clipped to [0.75, 1.5]
                        recent   = signal postings in the last RECENT_DAYS
                        baseline = signal postings in the prior window, per RECENT_DAYS
    size_multiplier   = 1 / (1 + log10(open_jobs / SIZE_PIVOT)) for companies with more than
                        SIZE_PIVOT open jobs, else 1. A 50-job startup hiring 3 SDRs is a stronger
                        signal than a 2,000-job enterprise hiring 3 SDRs.
"""
from __future__ import annotations

import json
import math
from collections import defaultdict
from datetime import date, datetime, timezone

HALF_LIFE = 14.0
RECENT_DAYS = 14
LOOKBACK_DAYS = 56
SIZE_PIVOT = 50


def size_multiplier(open_jobs: int | None) -> float:
    if not open_jobs or open_jobs <= SIZE_PIVOT:
        return 1.0
    return round(1 / (1 + math.log10(open_jobs / SIZE_PIVOT)), 3)


def growth_multiplier(recent: int, prior: int) -> float:
    baseline = prior / ((LOOKBACK_DAYS - RECENT_DAYS) / RECENT_DAYS)
    g = 1 + 0.25 * math.log2((recent + 1) / (baseline + 1))
    return round(min(1.5, max(0.75, g)), 3)


def score_rows(rows: list[dict], now: datetime,
               open_jobs: dict[str, int] | None = None) -> list[dict]:
    """rows: one per (posting, signal) with domain, content_hash, effective_at, weight, label...
    open_jobs: domain -> open job count, for the size multiplier (omit to disable)."""
    open_jobs = open_jobs or {}
    by_domain: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        by_domain[r["domain"]][r["content_hash"]].append(r)

    results = []
    for domain, postings in by_domain.items():
        strength = 0.0
        recent = prior = verified = 0
        reasons: dict[str, dict] = {}
        for _hash, rows_for_job in postings.items():
            # A reposted job shows up as several postings with one hash: keep one row per
            # signal, dated by the latest repost (still hiring = still a live signal).
            latest = max(r["effective_at"] for r in rows_for_job)
            sigs = list({r["signal_key"]: r for r in
                         sorted(rows_for_job, key=lambda r: r["effective_at"])}.values())
            age = max(0.0, (now - latest).total_seconds() / 86400)
            decay = 0.5 ** (age / HALF_LIFE)
            top = max(sigs, key=lambda s: s["weight"])
            strength += top["weight"] * decay
            verified += any(x["match_source"] == "llm" for x in sigs)
            if age <= RECENT_DAYS:
                recent += 1
            else:
                prior += 1
            for s in sigs:
                r = reasons.setdefault(
                    s["signal_key"],
                    {"signal": s["signal_key"], "label": s["label"], "postings": 0,
                     "contribution": 0.0, "examples": []},
                )
                r["postings"] += 1
                if s is top:
                    r["contribution"] += top["weight"] * decay
                if len(r["examples"]) < 3:
                    r["examples"].append(
                        {"title": s["title"], "url": s["url"], "age_days": round(age),
                         "source": s["match_source"], "summary": s.get("note")}
                    )
        gm = growth_multiplier(recent, prior)
        sm = size_multiplier(open_jobs.get(domain))
        ordered = sorted(reasons.values(), key=lambda r: (-r["contribution"], -r["postings"]))
        for r in ordered:
            r["contribution"] = round(r["contribution"], 2)
        results.append({
            "domain": domain,
            "score": round(strength * gm * sm, 2),
            "strength": round(strength, 3),
            "growth_mult": gm,
            "size_mult": sm,
            "verified_postings": verified,
            "signal_postings": len(postings),
            "recent_postings": recent,
            "reasons": ordered,
        })
    results.sort(key=lambda r: -r["score"])
    return results


def score(conn, packs: list[str] | None = None, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    snapshot: date = now.date()
    if packs is None:
        packs = [r["pack"] for r in conn.execute("SELECT DISTINCT pack FROM signals").fetchall()]
    stats = {}
    for pack in packs:
        rows = conn.execute(
            """SELECT p.domain, p.content_hash, p.title, p.url, s.signal_key, s.label,
                      s.weight, s.match_source, s.note,
                      LEAST(COALESCE(p.posted_at, p.first_seen), %(now)s) AS effective_at
               FROM signals s JOIN postings p ON p.id = s.posting_id
               JOIN companies c ON c.domain = p.domain AND c.active
               WHERE s.pack = %(pack)s
                 AND COALESCE(p.posted_at, p.first_seen) > %(now)s - make_interval(days => %(lb)s)
                 AND (p.closed_at IS NULL OR p.closed_at > %(now)s - make_interval(days => %(lb)s))""",
            {"pack": pack, "now": now, "lb": LOOKBACK_DAYS},
        ).fetchall()
        sizes = {r["domain"]: r["open_jobs"] for r in conn.execute(
            "SELECT domain, open_jobs FROM companies WHERE active").fetchall()}
        results = score_rows(rows, now, sizes)
        conn.execute(
            "DELETE FROM account_scores WHERE snapshot_date = %s AND pack = %s", (snapshot, pack)
        )
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO account_scores (snapshot_date, pack, domain, score, strength,
                       growth_mult, size_mult, signal_postings, recent_postings,
                       verified_postings, reasons)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                [(snapshot, pack, r["domain"], r["score"], r["strength"], r["growth_mult"],
                  r["size_mult"], r["signal_postings"], r["recent_postings"],
                  r["verified_postings"], json.dumps(r["reasons"]))
                 for r in results],
            )
        stats[pack] = {"accounts": len(results),
                       "top": [(r["domain"], r["score"]) for r in results[:5]]}
    return stats
