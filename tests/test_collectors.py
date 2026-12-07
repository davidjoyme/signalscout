from datetime import datetime, timezone

from signalscout.collectors import ashby, greenhouse, lever
from signalscout.discover import candidate_tokens

from .conftest import load_fixture


def test_greenhouse_parse_unescapes_html():
    jobs = greenhouse.parse(load_fixture("greenhouse_acmeai.json"))
    assert len(jobs) == 7
    j = jobs[0]
    assert j.title == "Senior Software Engineer, Inference"
    assert j.department == "Engineering"
    assert j.location == "San Francisco, CA"
    assert "vLLM" in j.description and "<" not in j.description
    assert j.posted_at == datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc)


def test_lever_parse_includes_lists_and_epoch_ms():
    jobs = lever.parse(load_fixture("lever_globex.json"))
    assert len(jobs) == 6
    gtm = next(j for j in jobs if j.title == "GTM Engineer")
    assert "Clay" in gtm.description and "HubSpot" in gtm.description
    assert gtm.posted_at.year == 2026 and gtm.posted_at.tzinfo is not None
    assert gtm.url.startswith("https://jobs.lever.co/")


def test_ashby_parse_skips_unlisted():
    jobs = ashby.parse(load_fixture("ashby_initech.json"))
    assert [j.external_id for j in jobs] == ["f00-1", "f00-2", "f00-3"]


def test_content_hash_collapses_reposts():
    jobs = greenhouse.parse(load_fixture("greenhouse_acmeai.json"))
    a, b = jobs[0], jobs[4]
    assert a.external_id != b.external_id
    assert a.content_hash("acme.ai") == b.content_hash("acme.ai")


def test_candidate_tokens():
    assert candidate_tokens("Weights & Biases", "wandb.ai")[:2] == ["wandb", "weightsandbiases"]
    assert "mistral" in candidate_tokens("Mistral AI", "mistral.ai")
