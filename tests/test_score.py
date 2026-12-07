from datetime import datetime, timedelta, timezone

import pytest

from signalscout.score import growth_multiplier, score_rows

NOW = datetime(2026, 12, 6, tzinfo=timezone.utc)


def row(domain, h, days_ago, weight=2.0, key="k", label="L"):
    return {"domain": domain, "content_hash": h, "effective_at": NOW - timedelta(days=days_ago),
            "weight": weight, "signal_key": key, "label": label, "title": "t", "url": "u",
            "match_source": "title"}


def test_growth_multiplier_bounds():
    assert growth_multiplier(0, 0) == 1.0
    assert growth_multiplier(10, 0) == 1.5          # capped
    assert growth_multiplier(0, 30) == 0.75         # floored
    assert growth_multiplier(3, 9) == 1.0           # steady pace: 3 per 14 days


def test_half_life_decay():
    [fresh] = score_rows([row("a", "1", 0)], NOW)
    [old] = score_rows([row("b", "1", 14)], NOW)
    assert fresh["strength"] == pytest.approx(2.0)
    assert old["strength"] == pytest.approx(1.0)


def test_multi_signal_posting_counts_once_at_top_weight():
    rows = [row("a", "1", 0, 3.0, "lead"), row("a", "1", 0, 1.5, "llm")]
    [r] = score_rows(rows, NOW)
    assert r["strength"] == pytest.approx(3.0)
    assert r["signal_postings"] == 1
    assert [x["signal"] for x in r["reasons"]] == ["lead", "llm"]
    assert r["reasons"][1]["contribution"] == 0


def test_ranking_prefers_more_recent_hiring():
    rows = [row("busy", str(i), 2) for i in range(4)] + [row("quiet", "x", 30)]
    ranked = score_rows(rows, NOW)
    assert [r["domain"] for r in ranked] == ["busy", "quiet"]
