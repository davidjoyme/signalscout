"""End-to-end: fixtures -> Postgres -> detect -> score. Needs TEST_DATABASE_URL."""
from datetime import datetime, timezone

from signalscout.collect import collect
from signalscout.collectors import ashby, greenhouse, lever
from signalscout.detect import detect
from signalscout.discover import load_seeds
from signalscout.score import score

from .conftest import load_fixture

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
SEEDS = [
    {"name": "Acme AI", "domain": "acme.ai", "ats": "greenhouse", "board_token": "acmeai"},
    {"name": "Globex", "domain": "globex.com", "ats": "lever", "board_token": "globex"},
    {"name": "Initech", "domain": "initech.com", "ats": "ashby", "board_token": "initech"},
    {"name": "NoBoard", "domain": "noboard.io", "ats": "none", "board_token": ""},
]
FETCHERS = {
    "greenhouse": lambda t: greenhouse.parse(load_fixture("greenhouse_acmeai.json")),
    "lever": lambda t: lever.parse(load_fixture("lever_globex.json")),
    "ashby": lambda t: ashby.parse(load_fixture("ashby_initech.json")),
}


def run_all(conn):
    load_seeds(conn, SEEDS)
    c = collect(conn, FETCHERS)
    d = detect(conn, now=NOW)
    s = score(conn, now=NOW)
    conn.commit()
    return c, d, s


def top(conn, pack):
    return conn.execute(
        "SELECT * FROM account_scores WHERE pack = %s ORDER BY score DESC", (pack,)
    ).fetchall()


def test_end_to_end(db_conn):
    c, d, s = run_all(db_conn)
    assert c["companies"] == 3 and c["open"] == 7 + 6 + 3 and c["new"] == 16

    ai = top(db_conn, "ai_infra")
    assert ai[0]["domain"] == "acme.ai"
    labels = [r["label"] for r in ai[0]["reasons"]]
    # a leadership hire (weight 3.0) outranks a single inference role (2.5)
    assert labels[:2] == ["Hiring an AI/ML leader (budget owner)", "Building an inference team"]
    # the repost counts once, the intern posting is excluded
    inference = next(r for r in ai[0]["reasons"] if r["signal"] == "inference_team")
    assert inference["postings"] == 1
    # Initech's MLOps role is 96 days old: outside the lookback window
    initech = next(r for r in ai if r["domain"] == "initech.com")
    assert {r["signal"] for r in initech["reasons"]} == {"llm_platform"}

    gtm = top(db_conn, "gtm_tools")
    assert [r["domain"] for r in gtm] == ["globex.com", "initech.com"]
    assert gtm[0]["recent_postings"] == 5


def test_rerun_is_idempotent_and_tracks_closures(db_conn):
    run_all(db_conn)
    # Next day Globex removes its GTM Engineer posting.
    fewer = [j for j in load_fixture("lever_globex.json") if j["text"] != "GTM Engineer"]
    fetchers = dict(FETCHERS, lever=lambda t: lever.parse(fewer))
    c = collect(db_conn, fetchers)
    assert c["new"] == 0 and c["closed"] == 1
    closed = db_conn.execute(
        "SELECT title FROM postings WHERE closed_at IS NOT NULL"
    ).fetchall()
    assert [r["title"] for r in closed] == ["GTM Engineer"]
    # Recently closed postings still count as signal (the company was hiring).
    detect(db_conn, now=NOW)
    score(db_conn, now=NOW)
    gtm = top(db_conn, "gtm_tools")
    assert any(r["signal"] == "gtm_engineer" for r in gtm[0]["reasons"])
    assert db_conn.execute("SELECT count(*) AS n FROM postings").fetchone()["n"] == 16
