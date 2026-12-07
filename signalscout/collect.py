"""Pull open postings for every active company and upsert them."""
from __future__ import annotations

from datetime import datetime, timezone

from .collectors import COLLECTORS, BoardNotFound, Posting


def upsert_postings(conn, domain: str, postings: list[Posting], now: datetime) -> dict:
    new = 0
    seen_ids = []
    for p in postings:
        row = conn.execute(
            """INSERT INTO postings (ats, external_id, domain, title, department, location, url,
                                     description, content_hash, posted_at, first_seen, last_seen)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (ats, external_id) DO UPDATE
               SET title = EXCLUDED.title, department = EXCLUDED.department,
                   location = EXCLUDED.location, url = EXCLUDED.url,
                   description = EXCLUDED.description, content_hash = EXCLUDED.content_hash,
                   last_seen = EXCLUDED.last_seen, closed_at = NULL
               RETURNING (xmax = 0) AS inserted""",
            (p.ats, p.external_id, domain, p.title, p.department, p.location, p.url,
             p.description, p.content_hash(domain), p.posted_at, now, now),
        ).fetchone()
        new += int(row["inserted"])
        seen_ids.append(p.external_id)
    # Anything on this board we didn't see today has been closed.
    closed = conn.execute(
        """UPDATE postings SET closed_at = %s
           WHERE domain = %s AND closed_at IS NULL AND NOT (external_id = ANY(%s))""",
        (now, domain, seen_ids),
    ).rowcount
    return {"new": new, "open": len(postings), "closed": closed}


def collect(conn, fetchers: dict | None = None, only: list[str] | None = None) -> dict:
    """`fetchers` lets tests swap in fixture-backed fetch functions per ATS."""
    fetchers = fetchers or {ats: mod.fetch for ats, mod in COLLECTORS.items()}
    now = datetime.now(timezone.utc)
    companies = conn.execute(
        "SELECT domain, name, ats, board_token FROM companies WHERE active ORDER BY domain"
    ).fetchall()
    stats = {"companies": 0, "new": 0, "open": 0, "closed": 0, "errors": {}}
    for c in companies:
        if only and c["domain"] not in only:
            continue
        try:
            postings = fetchers[c["ats"]](c["board_token"])
        except BoardNotFound:
            conn.execute("UPDATE companies SET active = FALSE WHERE domain = %s", (c["domain"],))
            stats["errors"][c["domain"]] = "board not found (deactivated)"
            continue
        except Exception as e:  # one broken board shouldn't kill the run
            stats["errors"][c["domain"]] = str(e)[:200]
            continue
        r = upsert_postings(conn, c["domain"], postings, now)
        conn.execute(
            "UPDATE companies SET last_checked = %s, open_jobs = %s WHERE domain = %s",
            (now, len(postings), c["domain"]),
        )
        conn.commit()
        stats["companies"] += 1
        for k in ("new", "open", "closed"):
            stats[k] += r[k]
    return stats
