"""SignalScout dashboard: top accounts per signal pack, with the reasons behind each score."""
from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import psycopg
import streamlit as st
from psycopg.rows import dict_row

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from signalscout.packs import load_all  # noqa: E402
from signalscout.score import HALF_LIFE, LOOKBACK_DAYS, RECENT_DAYS, SIZE_PIVOT  # noqa: E402

REPO_URL = os.environ.get("SIGNALSCOUT_REPO_URL", "https://github.com/davidjoyme/signalscout")

st.set_page_config(page_title="SignalScout", page_icon="📡", layout="wide")


def db_url() -> str:
    try:
        return st.secrets["DATABASE_URL"]
    except Exception:
        return os.environ.get("DATABASE_URL", "")


@st.cache_data(ttl=600, show_spinner=False)
def query(sql: str, params: tuple = ()) -> pd.DataFrame:
    with psycopg.connect(db_url(), row_factory=dict_row, connect_timeout=15) as conn:
        rows = conn.execute(sql, params).fetchall()
    return pd.DataFrame(rows)


if not db_url():
    st.error("DATABASE_URL is not configured. Add it under Settings → Secrets.")
    st.stop()

packs = load_all()

# ---------- sidebar ----------
with st.sidebar:
    st.markdown("## 📡 SignalScout")
    st.caption("Finds companies likely to buy soon, based on who they're hiring.")
    pack_name = st.radio(
        "Signal pack",
        list(packs),
        format_func=lambda k: packs[k].title,
        help="Each pack is a YAML file of hiring patterns that suggest buying intent.",
    )
    pack = packs[pack_name]
    st.caption(pack.description)
    top_n = st.slider("Accounts to show", 10, 100, 25, step=5)
    search = st.text_input("Filter companies", placeholder="e.g. anthropic")
    st.divider()
    st.markdown(f"[Source code on GitHub]({REPO_URL})")

# ---------- header metrics ----------
stats = query(
    """SELECT
         (SELECT count(*) FROM companies WHERE active)                      AS companies,
         (SELECT count(*) FROM postings WHERE closed_at IS NULL)            AS open_postings,
         (SELECT count(DISTINCT p.content_hash) FROM signals s
            JOIN postings p ON p.id = s.posting_id
           WHERE s.pack = %s AND p.first_seen > now() - interval '7 days')  AS new_signals_7d,
         (SELECT max(finished_at) FROM runs WHERE step = 'collect' AND ok)  AS last_refresh""",
    (pack_name,),
).iloc[0]

st.title(f"Top accounts · {pack.title}")
c1, c2, c3, c4 = st.columns(4)
c1.metric("Companies tracked", f"{int(stats.companies or 0):,}")
c2.metric("Open postings", f"{int(stats.open_postings or 0):,}")
c3.metric("New signal postings (7d)", f"{int(stats.new_signals_7d or 0):,}")
if pd.notna(stats.last_refresh):
    hours = (datetime.now(timezone.utc) - stats.last_refresh).total_seconds() / 3600
    c4.metric("Data freshness", f"{hours:.0f}h ago" if hours >= 1 else "< 1h ago")
else:
    c4.metric("Data freshness", "no runs yet")

# ---------- ranked accounts ----------
scores = query(
    """SELECT a.domain, c.name, a.score, a.strength, a.growth_mult, a.size_mult,
              a.signal_postings, a.recent_postings, a.verified_postings, a.reasons,
              a.snapshot_date, c.ats, c.open_jobs
       FROM account_scores a JOIN companies c USING (domain)
       WHERE a.pack = %s
         AND a.snapshot_date = (SELECT max(snapshot_date) FROM account_scores WHERE pack = %s)
       ORDER BY a.score DESC""",
    (pack_name, pack_name),
)

if scores.empty:
    st.info("No scores yet for this pack. The daily job fills this in after its first run.")
    st.stop()

if search:
    mask = scores["name"].str.contains(search, case=False) | scores["domain"].str.contains(
        search, case=False
    )
    scores = scores[mask]

scores = scores.head(top_n).reset_index(drop=True)


def top_reason(reasons: list) -> str:
    if not reasons:
        return ""
    r = reasons[0]
    summary = next((e.get("summary") for e in r["examples"] if e.get("summary")), None)
    return f"{r['label']} — “{summary}”" if summary else r["label"]


def growth_label(g: float) -> str:
    if g >= 1.15:
        return "▲ accelerating"
    if g <= 0.9:
        return "▼ slowing"
    return "● steady"


table = pd.DataFrame({
    "Rank": range(1, len(scores) + 1),
    "Company": scores["name"],
    "Score": scores["score"].round(1),
    "Why": scores["reasons"].map(top_reason),
    "Signal roles": scores["signal_postings"],
    "LLM-verified": scores["verified_postings"],
    "Last 14d": scores["recent_postings"],
    "Hiring trend": scores["growth_mult"].map(growth_label),
    "Website": "https://" + scores["domain"],
})

st.caption(
    f"Snapshot {scores['snapshot_date'].iloc[0]} · click a row to see the postings behind it"
)
event = st.dataframe(
    table,
    hide_index=True,
    width="stretch",
    on_select="rerun",
    selection_mode="single-row",
    column_config={
        "Score": st.column_config.ProgressColumn(
            "Score", min_value=0, max_value=float(max(scores["score"].max(), 1)), format="%.1f"
        ),
        "Website": st.column_config.LinkColumn("Website", display_text=r"https://(.*)"),
    },
)

selected = event.selection.rows[0] if event.selection.rows else 0
acct = scores.iloc[selected]

# ---------- account detail ----------
st.divider()
left, right = st.columns([3, 2])
with left:
    st.subheader(f"{acct['name']}  ·  score {acct['score']:.1f}")
    st.caption(
        f"strength {acct['strength']:.2f} × growth {acct['growth_mult']:.2f} "
        f"× size {acct['size_mult']:.2f} "
        f"· {acct['signal_postings']} signal roles in {LOOKBACK_DAYS} days "
        f"· {int(acct['open_jobs'] or 0)} open jobs on {acct['ats'].title()}"
    )
    for r in acct["reasons"]:
        with st.container(border=True):
            st.markdown(f"**{r['label']}** · {r['postings']} role(s)")
            for ex in r["examples"]:
                if ex["source"] == "llm":
                    note = f" · ✓ _{ex['summary']}_" if ex.get("summary") else " · ✓ LLM-verified"
                elif ex["source"] == "body":
                    note = " · _keyword match in description_"
                else:
                    note = " · _keyword match in title_"
                st.markdown(f"- [{ex['title']}]({ex['url']}) · {ex['age_days']}d ago{note}")

with right:
    trend = query(
        """SELECT date_trunc('week', day)::date AS week, sum(postings)::int AS postings
           FROM v_daily_signal_counts
           WHERE pack = %s AND domain = %s AND day > now() - interval '12 weeks'
           GROUP BY 1 ORDER BY 1""",
        (pack_name, acct["domain"]),
    )
    st.markdown("**Signal roles posted per week**")
    if trend.empty:
        st.caption("No dated postings yet.")
    else:
        trend["week"] = pd.to_datetime(trend["week"]).dt.strftime("%Y-%m-%d")  # sorts correctly
        st.bar_chart(trend.set_index("week")["postings"], height=220, x_label="week of")

with st.expander("How the score works"):
    st.markdown(
        f"""
**score = strength × growth multiplier × size multiplier**

* **strength**: each matching role adds its signal weight, halved every {HALF_LIFE:.0f} days
  since it was posted. A role that triggers several signals counts once, at its top weight.
  Reposts of the same job count once.
* **growth multiplier**: roles posted in the last {RECENT_DAYS} days vs. the pace over the
  prior {LOOKBACK_DAYS - RECENT_DAYS} days, between 0.75 and 1.5.
* **size multiplier**: companies with more than {SIZE_PIVOT} open jobs are scaled down
  (500 jobs → 0.5, 2,000 → 0.38), so a startup hiring 3 SDRs outranks an enterprise hiring 3.
* **Keywords then LLM**: keyword patterns find candidate postings. An LLM then reads each one
  and keeps only real buying signals (✓). Postings the LLM hasn't read yet use the keyword
  match: a title match at full weight, a description-only match at
  {pack.body_weight:.0%} weight.

Signal weights for **{pack.title}**:
"""
    )
    st.table(pd.DataFrame(
        [{"Signal": s.label, "Weight": s.weight} for s in pack.signals]
    ).set_index("Signal"))
