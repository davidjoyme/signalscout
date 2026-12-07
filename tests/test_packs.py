import pytest

from signalscout.packs import load_all

PACKS = load_all()
AI = PACKS["ai_infra"]
GTM = PACKS["gtm_tools"]


def keys(pack, title, body=""):
    return {m.signal_key for m in pack.match(title, body)}


@pytest.mark.parametrize("title,expected", [
    ("Senior Software Engineer, Inference", {"inference_team"}),
    ("Head of Machine Learning", {"ai_leadership"}),
    ("Director, AI Platform", {"ai_leadership", "llm_platform"}),
    ("GPU Infrastructure Engineer", {"gpu_infra"}),
    ("MLOps Engineer", {"mlops_platform"}),
    ("Staff ML Platform Engineer", {"mlops_platform"}),
    ("Applied AI Engineer", {"llm_platform"}),
    ("Account Executive", set()),
    ("Sales Engineer, Inference", set()),          # excluded: sales role
    ("Machine Learning Intern", set()),            # excluded: intern
    ("Product Designer", set()),
])
def test_ai_infra_titles(title, expected):
    assert keys(AI, title) == expected


def test_body_needs_two_hits_and_is_downweighted():
    one = AI.match("Backend Engineer", "We use embeddings.")
    assert one == []
    two = AI.match("Backend Engineer", "We build RAG with embeddings and a vector database.")
    assert [m.signal_key for m in two] == ["llm_platform"]
    assert two[0].source == "body"
    assert two[0].weight == pytest.approx(1.5 * 0.4)


@pytest.mark.parametrize("title,expected", [
    ("Revenue Operations Manager", {"revops"}),
    ("RevOps Analyst", {"revops"}),
    ("GTM Engineer", {"gtm_engineer"}),
    ("Go-To-Market Engineer", {"gtm_engineer"}),
    ("Founding Account Executive", {"first_sales_leader"}),
    ("VP of Sales", {"first_sales_leader"}),
    ("Manager, Sales Development", {"sdr_leadership"}),
    ("SDR Team Lead", {"sdr_leadership", "sdr_hiring"}),
    ("Sales Development Representative", {"sdr_hiring"}),
    ("Senior Software Engineer", set()),
    ("Growth Engineer", {"gtm_engineer"}),
])
def test_gtm_titles(title, expected):
    assert keys(GTM, title) == expected
