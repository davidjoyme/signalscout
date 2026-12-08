"""Run every signal pack over open postings and store the matches.

Signals are rebuilt from scratch each run, so edits to a pack take effect on the next run.
For each posting:
  * if the LLM has labeled this job for this pack (Step 2), its verdict wins:
    relevant -> one row per LLM signal at full weight (match_source = 'llm');
    not relevant -> no rows (a keyword false positive, filtered out)
  * otherwise the keyword match is used (match_source = 'title' or 'body')
"""
from __future__ import annotations

from datetime import datetime, timezone

from .classify import verdicts
from .packs import Pack, load_all


def detect(conn, packs: dict[str, Pack] | None = None, days: int = 120,
           now: datetime | None = None) -> dict:
    packs = packs or load_all()
    postings = conn.execute(
        """SELECT id, title, description, content_hash FROM postings
           WHERE closed_at IS NULL OR closed_at > %s - make_interval(days => %s)""",
        (now or datetime.now(timezone.utc), days),
    ).fetchall()
    stats: dict[str, dict] = {}
    for name, pack in packs.items():
        llm = verdicts(conn, pack)
        conn.execute("DELETE FROM signals WHERE pack = %s", (name,))
        rows = []
        filtered = 0
        for p in postings:
            matches = pack.match(p["title"], p["description"] or "")
            v = llm.get(p["content_hash"])
            if v is not None:
                if not v["relevant"]:
                    filtered += bool(matches)
                    continue
                terms = sorted({t for m in matches for t in m.terms})
                for key in v["signals"]:
                    s = pack.signal(key)
                    if s:
                        rows.append((p["id"], name, key, s.label, s.weight, "llm", terms,
                                     v["summary"]))
                continue
            for m in matches:
                rows.append((p["id"], name, m.signal_key, m.label, m.weight, m.source, m.terms,
                             None))
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO signals (posting_id, pack, signal_key, label, weight,
                                        match_source, matched_terms, note)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (posting_id, pack, signal_key) DO NOTHING""",
                rows,
            )
        stats[name] = {
            "signals": len(rows),
            "postings": len({r[0] for r in rows}),
            "llm_verified": sum(r[5] == "llm" for r in rows),
            "llm_filtered_out": filtered,
        }
    stats["scanned"] = len(postings)  # type: ignore[assignment]
    return stats
