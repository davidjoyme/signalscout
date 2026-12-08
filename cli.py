"""Command line entry point:  python -m signalscout <command>

  init-db       create or upgrade tables (safe to re-run)
  discover      find job boards for companies in seeds/companies.csv
  seed          load already-resolved seeds into the database
  collect       pull open postings for every active company
  classify      LLM-label keyword-matched postings (needs OPENAI_API_KEY or DASHSCOPE_API_KEY)
  detect        build signals from keyword matches + LLM labels
  score         rank accounts and save today's snapshot
  run           collect + classify + detect + score, then write status/last_run.json
  eval sample   write 100 random keyword matches to eval/labels_<pack>.csv for hand labels
  eval report   compare keyword vs. LLM precision on your labels
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone

from . import config, db
from .classify import classify
from .collect import collect
from .detect import detect
from .discover import discover, load_seeds
from .score import score


def _print(stats) -> None:
    print(json.dumps(stats, indent=2, default=str))


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="signalscout", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init-db")
    d = sub.add_parser("discover")
    d.add_argument("--limit", type=int, default=None)
    d.add_argument("--retry-missing", action="store_true")
    d.add_argument("--no-db", action="store_true", help="only update the CSV")
    sub.add_parser("seed")
    sub.add_parser("collect")
    c = sub.add_parser("classify")
    c.add_argument("--max", type=int, default=None,
                   help="max postings to label this run (default: $SIGNALSCOUT_LLM_MAX or 300)")
    sub.add_parser("detect")
    sub.add_parser("score")
    sub.add_parser("run")
    e = sub.add_parser("eval")
    e.add_argument("action", choices=["sample", "report"])
    e.add_argument("--pack", required=True)
    e.add_argument("--n", type=int, default=100)
    e.add_argument("--seed", type=int, default=42)
    e.add_argument("--force", action="store_true", help="overwrite an existing labels file")
    args = ap.parse_args(argv)

    if args.cmd == "discover" and args.no_db:
        _print(discover(None, args.limit, args.retry_missing))
        return

    with db.connect() as conn:
        if args.cmd == "init-db":
            db.init_schema(conn)
            print("schema ready")
        elif args.cmd == "discover":
            db.init_schema(conn)
            with db.run_log(conn, "discover") as s:
                s.update(discover(conn, args.limit, args.retry_missing))
            _print(s)
        elif args.cmd == "seed":
            print(f"loaded {load_seeds(conn)} companies")
        elif args.cmd == "classify":
            db.init_schema(conn)
            with db.run_log(conn, "classify") as s:
                s.update(classify(conn, max_items=args.max))
            _print(s)
        elif args.cmd in ("collect", "detect", "score"):
            fn = {"collect": collect, "detect": detect, "score": score}[args.cmd]
            with db.run_log(conn, args.cmd) as s:
                s.update(fn(conn))
            _print(s)
        elif args.cmd == "eval":
            from . import evaluate
            db.init_schema(conn)
            if args.action == "sample":
                _print(evaluate.sample(conn, args.pack, args.n, args.seed, args.force))
            else:
                _print(evaluate.report(conn, args.pack))
        elif args.cmd == "run":
            db.init_schema(conn)
            load_seeds(conn)
            summary = {}
            for step, fn in (("collect", collect), ("classify", classify),
                             ("detect", detect), ("score", score)):
                with db.run_log(conn, step) as s:
                    s.update(fn(conn))
                conn.commit()
                summary[step] = s
            _print(summary)
            _write_status(summary)


def _write_status(summary: dict) -> None:
    out = config.ROOT / "status" / "last_run.json"
    out.parent.mkdir(exist_ok=True)
    c = summary.get("collect", {})
    cl = summary.get("classify", {})
    out.write_text(json.dumps({
        "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "companies": c.get("companies"),
        "open_postings": c.get("open"),
        "new_postings": c.get("new"),
        "errors": len(c.get("errors", {})),
        "llm_labeled": cl.get("labeled", 0),
        "llm_backlog": cl.get("remaining", 0),
        "accounts_scored": {k: v["accounts"] for k, v in summary.get("score", {}).items()},
    }, indent=2) + "\n")
