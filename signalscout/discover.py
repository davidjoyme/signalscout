"""Find each seed company's job board by probing likely board tokens on each ATS.

None of the ATSes let you list every company, so we start from seeds/companies.csv
(name + domain) and try likely slugs. Results are written back to the CSV so you can
review them (and fix wrong guesses by hand) before committing.
"""
from __future__ import annotations

import csv
import re
from datetime import datetime, timezone
from pathlib import Path

from . import config
from .collectors import COLLECTORS, BoardNotFound

FIELDS = ["name", "domain", "ats", "board_token"]


def candidate_tokens(name: str, domain: str) -> list[str]:
    stem = domain.split(".")[0].lower()
    base = name.lower().replace("&", "and")
    words = re.findall(r"[a-z0-9]+", base)
    cands = [
        stem,
        "".join(words),
        "-".join(words),
        "".join(w for w in words if w not in {"ai", "labs", "inc", "hq"}),
    ]
    out: list[str] = []
    for c in cands:
        if c and c not in out:
            out.append(c)
    return out


def probe(name: str, domain: str) -> tuple[str, str, int] | None:
    """Return (ats, token, open_jobs) for the board with the most jobs, or None."""
    best: tuple[str, str, int] | None = None
    for token in candidate_tokens(name, domain):
        for ats, mod in COLLECTORS.items():
            try:
                n = len(mod.fetch(token))
            except BoardNotFound:
                continue
            except Exception as e:  # network hiccup: skip this combo, keep going
                print(f"  ! {ats}/{token}: {e}")
                continue
            if n and (best is None or n > best[2]):
                best = (ats, token, n)
        if best:
            break  # earlier candidates are better guesses; stop at the first that works
    return best


def read_seeds(path: Path | None = None) -> list[dict]:
    with open(path or config.SEEDS_FILE, newline="") as f:
        return [{k: (r.get(k) or "").strip() for k in FIELDS} for r in csv.DictReader(f)]


def write_seeds(rows: list[dict], path: Path | None = None) -> None:
    with open(path or config.SEEDS_FILE, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)


def discover(conn=None, limit: int | None = None, retry_missing: bool = False) -> dict:
    rows = read_seeds()
    stats = {"probed": 0, "found": 0, "not_found": []}
    for row in rows:
        if row["ats"] and row["board_token"]:
            continue
        if row["ats"] == "none" and not retry_missing:
            continue
        if limit is not None and stats["probed"] >= limit:
            break
        stats["probed"] += 1
        hit = probe(row["name"], row["domain"])
        if hit:
            row["ats"], row["board_token"], n = hit
            stats["found"] += 1
            print(f"  + {row['name']}: {row['ats']}/{row['board_token']} ({n} jobs)")
        else:
            row["ats"], row["board_token"] = "none", ""
            stats["not_found"].append(row["name"])
            print(f"  - {row['name']}: no public board found")
    write_seeds(rows)
    if conn is not None:
        stats["loaded"] = load_seeds(conn, rows)
    return stats


def load_seeds(conn, rows: list[dict] | None = None) -> int:
    """Upsert companies that have a resolved board into the DB."""
    rows = rows if rows is not None else read_seeds()
    n = 0
    now = datetime.now(timezone.utc)
    for r in rows:
        if r["ats"] not in COLLECTORS or not r["board_token"]:
            continue
        conn.execute(
            """INSERT INTO companies (domain, name, ats, board_token, discovered_at)
               VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (domain) DO UPDATE
               SET name = EXCLUDED.name, ats = EXCLUDED.ats,
                   board_token = EXCLUDED.board_token, active = TRUE""",
            (r["domain"], r["name"], r["ats"], r["board_token"], now),
        )
        n += 1
    return n
