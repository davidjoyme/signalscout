"""Measure signal precision against hand labels.

1. `python -m signalscout eval sample --pack ai_infra`
   writes eval/labels_ai_infra.csv: 100 random keyword-matched jobs, with a blank `label`
   column. LLM verdicts are deliberately NOT shown, so you label blind.
2. Open the CSV, put 1 (real buying signal) or 0 (not) in `label` for each row, save.
3. `python -m signalscout eval report --pack ai_infra`
   labels any sampled jobs the LLM hasn't seen yet, then writes eval/report_ai_infra.md
   comparing keyword-only precision with keyword + LLM precision.
"""
from __future__ import annotations

import csv
import random
from datetime import datetime, timezone
from pathlib import Path

from . import config
from .classify import candidates, classify, verdicts
from .packs import load_all

EVAL_DIR = config.ROOT / "eval"
FIELDS = ["posting_id", "content_hash", "company", "title", "url", "keyword_signals",
          "keyword_source", "label", "notes"]
TRUE = {"1", "y", "yes", "true", "t"}
FALSE = {"0", "n", "no", "false", "f"}


def labels_path(pack: str) -> Path:
    return EVAL_DIR / f"labels_{pack}.csv"


def sample(conn, pack_name: str, n: int = 100, seed: int = 42, force: bool = False,
           now: datetime | None = None) -> dict:
    path = labels_path(pack_name)
    if path.exists() and not force:
        raise SystemExit(f"{path} already exists (it may hold your labels). Use --force to replace.")
    pack = load_all()[pack_name]
    tasks = candidates(conn, {pack_name: pack}, now=now)
    picked = random.Random(seed).sample(tasks, min(n, len(tasks)))
    picked.sort(key=lambda t: (t.posting["company"], t.posting["title"]))
    path.parent.mkdir(exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for t in picked:
            matches = pack.match(t.posting["title"], t.posting["description"] or "")
            w.writerow({
                "posting_id": t.posting["id"],
                "content_hash": t.posting["content_hash"],
                "company": t.posting["company"],
                "title": t.posting["title"],
                "url": t.posting.get("url") or "",
                "keyword_signals": "; ".join(m.label for m in matches),
                "keyword_source": "title" if any(m.source == "title" for m in matches) else "body",
                "label": "",
                "notes": "",
            })
    return {"pack": pack_name, "candidates": len(tasks), "sampled": len(picked), "file": str(path)}


def read_labels(pack_name: str) -> list[dict]:
    path = labels_path(pack_name)
    if not path.exists():
        raise SystemExit(f"{path} not found. Run `eval sample --pack {pack_name}` first.")
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    out = []
    for r in rows:
        v = (r.get("label") or "").strip().lower()
        if v in TRUE or v in FALSE:
            r["human"] = v in TRUE
            out.append(r)
    return out


def _pct(a: int, b: int) -> str:
    return f"{a / b:.0%}" if b else "n/a"


def metrics(rows: list[dict]) -> dict:
    """rows need: human (bool), llm (bool), keyword_source."""
    n = len(rows)
    pos = sum(r["human"] for r in rows)
    kept = [r for r in rows if r["llm"]]
    tp = sum(r["human"] for r in kept)
    neg = n - pos
    removed_fp = sum((not r["human"]) and (not r["llm"]) for r in rows)
    by_src = {}
    for src in ("title", "body"):
        sub = [r for r in rows if r["keyword_source"] == src]
        by_src[src] = {"n": len(sub), "precision": _pct(sum(r["human"] for r in sub), len(sub))}
    return {
        "labeled": n,
        "true_signals": pos,
        "keyword_precision": _pct(pos, n),
        "llm_kept": len(kept),
        "llm_precision": _pct(tp, len(kept)),
        "llm_recall": _pct(tp, pos),
        "false_positives_removed": f"{removed_fp} of {neg}",
        "keyword_by_source": by_src,
    }


def report(conn, pack_name: str, llm=None, now: datetime | None = None) -> dict:
    pack = load_all()[pack_name]
    rows = read_labels(pack_name)
    if not rows:
        raise SystemExit("No labeled rows yet: put 1 or 0 in the `label` column.")
    hashes = {r["content_hash"] for r in rows}
    have = verdicts(conn, pack)
    missing = hashes - set(have)
    if missing:
        print(f"  asking the LLM about {len(missing)} sampled jobs it hasn't labeled yet")
        res = classify(conn, llm=llm, packs={pack_name: pack}, only_hashes=missing,
                       max_items=len(missing), now=now)
        if "skipped" in res:
            raise SystemExit("Set OPENAI_API_KEY or DASHSCOPE_API_KEY so the sampled jobs can be labeled.")
        have = verdicts(conn, pack)
    for r in rows:
        v = have.get(r["content_hash"])
        r["llm"] = bool(v and v["relevant"])
        r["llm_summary"] = (v or {}).get("summary") or ""
        r["llm_reason"] = (v or {}).get("reason") or ""
    unlabeled_by_llm = sum(r["content_hash"] not in have for r in rows)
    m = metrics(rows)
    m["pack"] = pack_name
    m["unlabeled_by_llm"] = unlabeled_by_llm
    path = EVAL_DIR / f"report_{pack_name}.md"
    path.write_text(_markdown(pack.title, m, rows), encoding="utf-8")
    m["file"] = str(path)
    return m


def _markdown(title: str, m: dict, rows: list[dict]) -> str:
    when = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    lines = [
        f"# Signal precision: {title}",
        "",
        f"_{m['labeled']} keyword-matched job postings, sampled at random and hand-labeled blind "
        f"({when})._",
        "",
        "| | Keywords only | Keywords + LLM |",
        "|---|---|---|",
        f"| Postings flagged | {m['labeled']} | {m['llm_kept']} |",
        f"| **Precision** (flagged postings that are real signals) | **{m['keyword_precision']}** "
        f"| **{m['llm_precision']}** |",
        f"| Real signals kept | {m['true_signals']} of {m['true_signals']} | "
        f"{m['llm_recall']} of them |",
        f"| False positives removed | n/a | {m['false_positives_removed']} |",
        "",
        "Keyword precision by match type: "
        + ", ".join(f"{k} matches {v['precision']} (n={v['n']})"
                    for k, v in m["keyword_by_source"].items()),
        "",
        "Recall here is measured only among keyword matches; jobs the keywords never matched "
        "are not in the sample.",
        "",
        "## Where the LLM and I disagreed",
        "",
        "| Company | Title | Me | LLM | LLM's reason |",
        "|---|---|---|---|---|",
    ]
    disagree = [r for r in rows if r["human"] != r["llm"]]
    for r in disagree[:25]:
        lines.append(
            f"| {r['company']} | [{r['title']}]({r['url']}) | {'✓' if r['human'] else '✗'} | "
            f"{'✓' if r['llm'] else '✗'} | {r['llm_reason'].replace('|', '/')} |"
        )
    if not disagree:
        lines.append("| | | | | none |")
    return "\n".join(lines) + "\n"
