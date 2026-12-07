"""Runtime settings, read from environment variables (or a local .env file)."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKS_DIR = ROOT / "packs"
SEEDS_FILE = ROOT / "seeds" / "companies.csv"
SCHEMA_FILE = ROOT / "sql" / "schema.sql"


def _load_dotenv() -> None:
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()

DATABASE_URL = os.environ.get("DATABASE_URL", "")
USER_AGENT = os.environ.get(
    "SIGNALSCOUT_USER_AGENT", "SignalScout/0.1 (+https://github.com/your-handle/signalscout)"
)
HTTP_TIMEOUT = float(os.environ.get("SIGNALSCOUT_HTTP_TIMEOUT", "20"))
# Pause between requests to the same ATS, in seconds. Be a polite client.
REQUEST_PAUSE = float(os.environ.get("SIGNALSCOUT_REQUEST_PAUSE", "0.25"))


def require_db_url() -> str:
    if not DATABASE_URL:
        raise SystemExit(
            "DATABASE_URL is not set. Copy .env.example to .env and paste your Postgres URL."
        )
    return DATABASE_URL
