from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from typing import Iterator


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


class Database:
    """Thread-safe SQLite WAL connection manager and schema bootstrapper."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=10.0,
            isolation_level=None,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY,
                    source_type TEXT NOT NULL,
                    raw_source TEXT NOT NULL,
                    canonical_url TEXT UNIQUE,
                    domain TEXT,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    content_hash TEXT NOT NULL UNIQUE,
                    word_count INTEGER NOT NULL,
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    tfidf_json TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'READY',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(
                    doc_id UNINDEXED,
                    title,
                    content,
                    tags,
                    tokenize='porter unicode61'
                );

                CREATE TABLE IF NOT EXISTS ingestion_jobs (
                    id TEXT PRIMARY KEY,
                    source_type TEXT NOT NULL,
                    raw_source TEXT NOT NULL,
                    canonical_url TEXT,
                    domain TEXT,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    state TEXT NOT NULL,
                    attempt_count INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL DEFAULT 3,
                    next_run_at REAL NOT NULL,
                    locked_until REAL,
                    last_error TEXT,
                    error_code TEXT,
                    document_id TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_jobs_state_next_run
                    ON ingestion_jobs(state, next_run_at);

                CREATE TABLE IF NOT EXISTS domain_health (
                    domain TEXT PRIMARY KEY,
                    breaker_state TEXT NOT NULL DEFAULT 'CLOSED',
                    failure_count INTEGER NOT NULL DEFAULT 0,
                    opened_at REAL,
                    last_error TEXT,
                    total_requests INTEGER NOT NULL DEFAULT 0,
                    total_failures INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS fault_rules (
                    domain_pattern TEXT PRIMARY KEY,
                    mode TEXT NOT NULL,
                    remaining_hits INTEGER NOT NULL DEFAULT -1
                );
                """
            )
