"""Thin Postgres helpers (psycopg 3)."""
from __future__ import annotations

import json
from contextlib import contextmanager
from typing import Any, Iterator

import psycopg
from psycopg.rows import dict_row

from . import config


@contextmanager
def connect(url: str | None = None) -> Iterator[psycopg.Connection]:
    conn = psycopg.connect(url or config.require_db_url(), row_factory=dict_row)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_schema(conn: psycopg.Connection) -> None:
    conn.execute(config.SCHEMA_FILE.read_text())


@contextmanager
def run_log(conn: psycopg.Connection, step: str) -> Iterator[dict[str, Any]]:
    """Record a pipeline step in `runs`. Yields a dict the step fills with stats."""
    row = conn.execute("INSERT INTO runs (step) VALUES (%s) RETURNING id", (step,)).fetchone()
    conn.commit()
    stats: dict[str, Any] = {}
    ok = False
    try:
        yield stats
        ok = True
    finally:
        if not ok:
            conn.rollback()
        conn.execute(
            "UPDATE runs SET finished_at = now(), ok = %s, stats = %s WHERE id = %s",
            (ok, json.dumps(stats, default=str), row["id"]),
        )
        conn.commit()
