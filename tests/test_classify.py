"""Step 2 tests. The LLM is replaced by a fake function, so no API key or network is needed."""
import csv

import pytest

from signalscout import evaluate
from signalscout.classify import classify, normalize, prompt_version, system_prompt
from signalscout.detect import detect
from signalscout.packs import load_all
from signalscout.score import score, size_multiplier

from .test_pipeline import NOW, run_all, top

PACKS = load_all()


def fake_llm(rules):
    """rules: substring of the job title -> verdict dict. Unmatched titles are 'not relevant'."""
    calls = []

    def call(system, user):
        calls.append(user)
        title = next(l for l in user.splitlines() if l.startswith("Title: "))[7:]
        for needle, verdict in rules.items():
            if needle in title:
                return verdict
        return {"relevant": False, "signals": [], "summary": "not a buying signal",
                "confidence": 0.9, "reason": "generic role"}

    call.model = "fake-model"
    call.calls = calls
    return call


RULES = {
    "Inference": {"relevant": True, "signals": ["inference_team"],
                  "summary": "building an inference team", "confidence": 0.95, "reason": "serving"},
    "Head of Machine Learning": {"relevant": True, "signals": ["ai_leadership"],
                                 "summary": "hiring an ml leader", "confidence": 0.9, "reason": "x"},
    "GTM Engineer": {"relevant": True, "signals": ["gtm_engineer", "made_up_key"],
                     "summary": "automating outbound", "confidence": 0.9, "reason": "clay"},
}


def test_normalize_drops_unknown_keys_and_forces_consistency():
    ai = PACKS["ai_infra"]
    v = normalize(ai, {"relevant": True, "signals": ["nope"], "summary": "x", "confidence": 7})
    assert v["relevant"] is False and v["signals"] == [] and v["confidence"] == 1.0
    v = normalize(ai, {"relevant": False, "signals": ["gpu_infra"], "confidence": "bad"})
    assert v["signals"] == [] and v["confidence"] == 0.5


def test_prompt_version_tracks_pack_changes():
    ai = PACKS["ai_infra"]
    v1 = prompt_version(ai)
    assert "inference_team" in system_prompt(ai)
    ai.llm_instructions += "\nextra rule"
    try:
        assert prompt_version(ai) != v1
    finally:
        ai.llm_instructions = ai.llm_instructions.removesuffix("\nextra rule")
    assert prompt_version(ai) == v1


def test_skips_without_api_key(db_conn, monkeypatch):
    for var in ("OPENAI_API_KEY", "DASHSCOPE_API_KEY", "LLM_API_KEY", "LLM_BASE_URL",
                "SIGNALSCOUT_LLM_PROVIDER"):
        monkeypatch.delenv(var, raising=False)
    run_all(db_conn)
    assert "skipped" in classify(db_conn, now=NOW)


def test_classify_filters_false_positives_and_caches(db_conn):
    run_all(db_conn)
    llm = fake_llm(RULES)
    s = classify(db_conn, llm=llm, max_items=100, now=NOW)
    # keyword candidates in the window: acme 4 jobs (repost collapsed, intern excluded),
    # globex 5 gtm (two SDR roles in different cities) + initech 1 ai + 1 gtm = 11
    assert s["labeled"] == s["to_label"] == len(llm.calls) == 11
    assert s["errors"] == 0 and s["remaining"] == 0

    # second run: everything cached, no new LLM calls
    again = classify(db_conn, llm=llm, max_items=100, now=NOW)
    assert again["to_label"] == 0 and len(llm.calls) == 11

    d = detect(db_conn, now=NOW)
    assert d["ai_infra"]["llm_filtered_out"] == 3     # GPU infra, backend RAG, applied AI
    score(db_conn, now=NOW)
    ai = top(db_conn, "ai_infra")
    assert [r["domain"] for r in ai] == ["acme.ai"]   # initech's only match was filtered out
    acme = ai[0]
    assert acme["verified_postings"] == 2
    assert {r["signal"] for r in acme["reasons"]} == {"ai_leadership", "inference_team"}
    ex = acme["reasons"][0]["examples"][0]
    assert ex["source"] == "llm" and ex["summary"] == "hiring an ml leader"

    gtm = top(db_conn, "gtm_tools")
    globex = next(r for r in gtm if r["domain"] == "globex.com")
    assert [r["signal"] for r in globex["reasons"]] == ["gtm_engineer"]  # unknown key dropped


def test_classify_respects_cap_and_reports_backlog(db_conn):
    run_all(db_conn)
    s = classify(db_conn, llm=fake_llm(RULES), max_items=4, now=NOW)
    assert s["labeled"] == 4 and s["remaining"] == 7
    # unlabeled postings keep their keyword signals
    d = detect(db_conn, now=NOW)
    assert d["ai_infra"]["signals"] + d["gtm_tools"]["signals"] > 0


def test_llm_errors_are_counted_not_fatal(db_conn):
    run_all(db_conn)

    def broken(system, user):
        raise RuntimeError("rate limited")

    s = classify(db_conn, llm=broken, max_items=100, now=NOW)
    assert s["labeled"] == 0 and s["errors"] == 11 and "rate limited" in s["first_error"]


def test_size_multiplier():
    assert size_multiplier(None) == size_multiplier(40) == 1.0
    assert size_multiplier(500) == pytest.approx(0.5)
    assert size_multiplier(2000) < size_multiplier(500)


def test_eval_sample_and_report(db_conn, tmp_path, monkeypatch):
    monkeypatch.setattr(evaluate, "EVAL_DIR", tmp_path)
    run_all(db_conn)
    s = evaluate.sample(db_conn, "ai_infra", n=100, now=NOW)
    assert s["sampled"] == 5
    with pytest.raises(SystemExit):
        evaluate.sample(db_conn, "ai_infra", now=NOW)  # never overwrite labels silently

    path = tmp_path / "labels_ai_infra.csv"
    rows = list(csv.DictReader(open(path, encoding="utf-8")))
    assert "llm" not in ",".join(rows[0].keys())  # labeling is blind
    truth = {"Inference": "1", "Head of": "y", "ML Infrastructure": "1", "Backend": "0",
             "Applied AI": "0"}
    for r in rows:
        r["label"] = next(v for k, v in truth.items() if k in r["title"])
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=evaluate.FIELDS)
        w.writeheader()
        w.writerows(rows)

    m = evaluate.report(db_conn, "ai_infra", llm=fake_llm(RULES), now=NOW)
    assert m["labeled"] == 5 and m["true_signals"] == 3
    assert m["keyword_precision"] == "60%"
    assert m["llm_kept"] == 2 and m["llm_precision"] == "100%"
    assert m["llm_recall"] == "67%"                       # missed the ML infra role
    assert m["false_positives_removed"] == "2 of 2"
    md = (tmp_path / "report_ai_infra.md").read_text(encoding="utf-8")
    assert "ML Infrastructure Engineer" in md          # listed as a disagreement


def test_metrics_handles_empty_llm():
    m = evaluate.metrics([{"human": True, "llm": False, "keyword_source": "title"}])
    assert m["llm_precision"] == "n/a" and m["llm_recall"] == "0%"
