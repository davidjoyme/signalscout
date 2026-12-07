"""Run every signal pack over open postings and store the matches.

Keyword matches are recomputed from scratch each run, so edits to a pack's YAML take
effect on the next run. LLM labels (match_source = 'llm', added in Step 2) are kept.
"""
from __future__ import annotations

from .packs import Pack, load_all


def detect(conn, packs: dict[str, Pack] | None = None, days: int = 120) -> dict:
    packs = packs or load_all()
    postings = conn.execute(
        """SELECT id, title, description FROM postings
           WHERE closed_at IS NULL OR closed_at > now() - make_interval(days => %s)""",
        (days,),
    ).fetchall()
    stats: dict[str, dict] = {}
    for name, pack in packs.items():
        conn.execute(
            "DELETE FROM signals WHERE pack = %s AND match_source IN ('title', 'body')", (name,)
        )
        rows = []
        for p in postings:
            for m in pack.match(p["title"], p["description"] or ""):
                rows.append((p["id"], name, m.signal_key, m.label, m.weight, m.source, m.terms))
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO signals (posting_id, pack, signal_key, label, weight,
                                        match_source, matched_terms)
                   VALUES (%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (posting_id, pack, signal_key) DO NOTHING""",
                rows,
            )
        stats[name] = {
            "signals": len(rows),
            "postings": len({r[0] for r in rows}),
            "title_matches": sum(r[5] == "title" for r in rows),
        }
    stats["scanned"] = len(postings)  # type: ignore[assignment]
    return stats
