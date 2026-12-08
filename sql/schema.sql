-- SignalScout schema (Postgres 14+). Safe to run repeatedly.

CREATE TABLE IF NOT EXISTS companies (
    domain        TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    ats           TEXT CHECK (ats IN ('greenhouse', 'lever', 'ashby')),
    board_token   TEXT,
    active        BOOLEAN NOT NULL DEFAULT TRUE,
    discovered_at TIMESTAMPTZ,
    last_checked  TIMESTAMPTZ,
    open_jobs     INTEGER
);

CREATE TABLE IF NOT EXISTS postings (
    id            BIGSERIAL PRIMARY KEY,
    ats           TEXT NOT NULL,
    external_id   TEXT NOT NULL,
    domain        TEXT NOT NULL REFERENCES companies(domain) ON DELETE CASCADE,
    title         TEXT NOT NULL,
    department    TEXT,
    location      TEXT,
    url           TEXT,
    description   TEXT,
    content_hash  TEXT NOT NULL,         -- domain + normalized title + location; collapses reposts
    posted_at     TIMESTAMPTZ,           -- as reported by the ATS
    first_seen    TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen     TIMESTAMPTZ NOT NULL DEFAULT now(),
    closed_at     TIMESTAMPTZ,           -- set when a posting disappears from the board
    UNIQUE (ats, external_id)
);
CREATE INDEX IF NOT EXISTS postings_domain_idx ON postings (domain);
CREATE INDEX IF NOT EXISTS postings_hash_idx   ON postings (content_hash);
CREATE INDEX IF NOT EXISTS postings_seen_idx   ON postings (first_seen);

CREATE TABLE IF NOT EXISTS signals (
    posting_id    BIGINT NOT NULL REFERENCES postings(id) ON DELETE CASCADE,
    pack          TEXT NOT NULL,
    signal_key    TEXT NOT NULL,
    label         TEXT NOT NULL,
    weight        REAL NOT NULL,
    match_source  TEXT NOT NULL,         -- 'title' | 'body' | 'llm'
    matched_terms TEXT[] NOT NULL DEFAULT '{}',
    detected_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (posting_id, pack, signal_key)
);
CREATE INDEX IF NOT EXISTS signals_pack_idx ON signals (pack);

CREATE TABLE IF NOT EXISTS account_scores (
    snapshot_date DATE NOT NULL,
    pack          TEXT NOT NULL,
    domain        TEXT NOT NULL REFERENCES companies(domain) ON DELETE CASCADE,
    score         REAL NOT NULL,
    strength      REAL NOT NULL,
    growth_mult   REAL NOT NULL,
    signal_postings INTEGER NOT NULL,
    recent_postings INTEGER NOT NULL,
    reasons       JSONB NOT NULL,
    PRIMARY KEY (snapshot_date, pack, domain)
);

CREATE TABLE IF NOT EXISTS runs (
    id          BIGSERIAL PRIMARY KEY,
    step        TEXT NOT NULL,
    started_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    ok          BOOLEAN,
    stats       JSONB
);

-- Flat daily counts, handy for Tableau / trend charts.
CREATE OR REPLACE VIEW v_daily_signal_counts AS
SELECT date_trunc('day', COALESCE(p.posted_at, p.first_seen))::date AS day,
       s.pack,
       s.signal_key,
       s.label,
       p.domain,
       c.name AS company,
       COUNT(DISTINCT p.content_hash) AS postings
FROM signals s
JOIN postings p ON p.id = s.posting_id
JOIN companies c ON c.domain = p.domain
GROUP BY 1, 2, 3, 4, 5, 6;

-- ---------- Step 2: LLM classification ----------

-- One LLM verdict per distinct job (content_hash) per pack per prompt version.
-- Changing a pack's signals or instructions changes the version, so jobs get re-labeled.
CREATE TABLE IF NOT EXISTS classifications (
    content_hash   TEXT NOT NULL,
    pack           TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    model          TEXT NOT NULL,
    relevant       BOOLEAN NOT NULL,
    signals        TEXT[] NOT NULL DEFAULT '{}',
    summary        TEXT,
    confidence     REAL,
    reason         TEXT,
    posting_id     BIGINT REFERENCES postings(id) ON DELETE SET NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (content_hash, pack, prompt_version)
);

ALTER TABLE signals        ADD COLUMN IF NOT EXISTS note TEXT;
ALTER TABLE account_scores ADD COLUMN IF NOT EXISTS size_mult REAL NOT NULL DEFAULT 1.0;
ALTER TABLE account_scores ADD COLUMN IF NOT EXISTS verified_postings INTEGER NOT NULL DEFAULT 0;
