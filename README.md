# 📡 SignalScout

**Finds companies likely to buy soon, based on who they're hiring.**

SignalScout pulls new job postings every day from public Greenhouse, Lever and Ashby job boards,
matches them against *signal packs* (YAML files of hiring patterns that suggest buying intent),
and ranks accounts by signal strength, recency and hiring growth.

| Pack | Finds companies that are… | Who'd sell to them |
|---|---|---|
| **AI infra** | building inference, GPU, MLOps and LLM-platform teams | GPU clouds, inference platforms, MLOps / vector DB vendors |
| **GTM tools** | building RevOps, outbound and GTM-engineering functions | sales engagement, enrichment, RevOps tooling |

The GTM-tools pack also doubles as a list of companies hiring for GTM roles.

🔗 **Live dashboard:** _add your Streamlit URL_ · **Status:** [`status/last_run.json`](status/last_run.json)

## How it works

```
seeds/companies.csv ─discover─▶ companies ─collect─▶ postings ─classify─▶ classifications ─detect─▶ signals ─score─▶ account_scores
 (name + domain)    probe ATS    (Postgres)  daily API   (dedup by   keywords, then LLM   keyword + LLM    daily snapshot
                    board tokens             pulls       content hash) reads each match   verdicts          ──▶ Streamlit
```

1. **Discover**: the ATS APIs can't list every company, so `discover` probes likely board names
   (`stripe`, `weightsandbiases`, …) for each seed company and writes the matches back to the CSV for review.
2. **Collect**: every active board's open postings get upserted. Postings that disappear are marked closed.
   Reposts of the same job (same company + title + location) share a `content_hash` and count once.
3. **Classify**: keyword patterns are a cheap, high-recall first filter. An LLM (OpenAI or Qwen, via any OpenAI-compatible API)
   then reads every keyword-matched posting and decides whether it's a real buying signal,
   which signals it shows, and a short label like "building an inference team". Verdicts are
   cached per job and pack, re-labeled only when a pack's definitions change, and capped per
   day (`SIGNALSCOUT_LLM_MAX`) to keep costs predictable.
4. **Detect**: LLM verdicts win where they exist. Jobs the LLM hasn't read yet fall back to
   keyword matches: title matches at full weight, description-only matches (2+ terms) at 40%.
5. **Score**: `score = strength × growth × size`.
   *strength* sums signal weights, halving every 14 days since posting.
   *growth* compares the last 14 days to the prior six weeks' pace (clipped to 0.75–1.5).
   *size* scales down companies with more than 50 open jobs, so a startup hiring 3 SDRs
   outranks an enterprise hiring 3.
   Each score keeps its reasons (which signals, which postings) so every rank can be explained.

## Signal precision

Keyword matches were checked against 100 hand-labeled postings per pack, labeled blind
(without seeing the LLM's verdict):

| Pack | Keywords only | Keywords + LLM | Report |
|---|---|---|---|
| AI infra | _tbd_ | _tbd_ | [eval/report_ai_infra.md](eval/report_ai_infra.md) |
| GTM tools | _tbd_ | _tbd_ | [eval/report_gtm_tools.md](eval/report_gtm_tools.md) |

Reproduce: `python -m signalscout eval sample --pack ai_infra`, fill in the `label` column
of `eval/labels_ai_infra.csv` (1 = real signal, 0 = not), then
`python -m signalscout eval report --pack ai_infra`.

## Run it locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env              # paste your Postgres URL
python -m signalscout init-db
python -m signalscout discover    # probes boards for seeds/companies.csv (~5–10 min)
python -m signalscout run         # collect + detect + score
streamlit run app/streamlit_app.py
```

Tests (need a throwaway Postgres):

```bash
TEST_DATABASE_URL=postgresql://localhost/signalscout_test pytest -q
```

## Deploy (all free tiers)

| Piece | Where |
|---|---|
| Database | Neon Postgres |
| Daily job | GitHub Actions (`.github/workflows/daily.yml`, 10:17 UTC) |
| LLM | OpenAI (`OPENAI_API_KEY`) or Qwen on Alibaba Cloud Model Studio (`DASHSCOPE_API_KEY`) as a repo secret; optional, keyword-only without it |
| Dashboard | Streamlit Community Cloud |

1. **Neon**: create a project and copy the connection string.
2. **GitHub**: push this repo, then add a repo secret `DATABASE_URL`
   (Settings → Secrets and variables → Actions).
3. **First run**: locally, run `python -m signalscout discover`, review and commit
   `seeds/companies.csv`, then trigger *daily-pipeline* from the Actions tab.
4. **Streamlit**: New app → this repo → main file `app/streamlit_app.py` →
   Advanced settings → Secrets: `DATABASE_URL = "…"`.

## Add a company or a pack

* **Company**: add `name,domain` to `seeds/companies.csv` and run `discover`, or fill in
  `ats,board_token` yourself if you know them.
* **Pack**: copy `packs/ai_infra.yaml`, change the signals, and it appears in the dashboard automatically.

## Roadmap

- [x] Step 1: collect → detect → score → Streamlit, scheduled daily
- [x] Step 2: LLM classification of postings + precision on 100 hand-labeled postings (keyword vs. LLM)
- [ ] Step 3: MCP server (`top_accounts`, `get_account_signals`, `search_postings`) + Slack digest
- [ ] Step 4: Clay enrichment of top accounts + Tableau Public trends dashboard

## Project layout

```
signalscout/      pipeline package (collectors/, discover, collect, classify, detect, score,
                  evaluate, cli)
eval/             hand labels and precision reports
packs/            signal packs (YAML)
seeds/            starting company list
sql/schema.sql    tables + v_daily_signal_counts view
app/              Streamlit dashboard
tests/            unit + end-to-end tests with recorded API payloads
```
