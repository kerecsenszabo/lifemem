"""SQLite storage for Lifemem: schema, migrations and FTS5 triggers."""

from __future__ import annotations

import contextlib
import sqlite3
from pathlib import Path

from lifemem.config import db_path, ensure_home, harden_file

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS facts (
  id            TEXT PRIMARY KEY,
  key           TEXT NOT NULL,
  value         TEXT NOT NULL,
  domain        TEXT NOT NULL DEFAULT 'general',
  core          INTEGER NOT NULL DEFAULT 0,
  sensitivity   TEXT NOT NULL DEFAULT 'normal'
                CHECK (sensitivity IN ('normal','private','health')),
  status        TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active','superseded','retracted')),
  source        TEXT NOT NULL DEFAULT 'user',
  source_note   TEXT,
  valid_from    TEXT NOT NULL,
  valid_to      TEXT,
  supersedes    TEXT REFERENCES facts(id),
  recorded_at   TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS facts_one_active ON facts(key) WHERE status = 'active';
CREATE INDEX IF NOT EXISTS facts_core ON facts(core) WHERE status = 'active';
CREATE INDEX IF NOT EXISTS facts_domain ON facts(domain);

CREATE TABLE IF NOT EXISTS events (
  id           TEXT PRIMARY KEY,
  type         TEXT NOT NULL,
  title        TEXT NOT NULL,
  occurred_at  TEXT NOT NULL,
  details      TEXT,
  domain       TEXT NOT NULL DEFAULT 'general',
  sensitivity  TEXT NOT NULL DEFAULT 'normal'
               CHECK (sensitivity IN ('normal','private','health')),
  source       TEXT NOT NULL DEFAULT 'user',
  recorded_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_time ON events(occurred_at);
CREATE INDEX IF NOT EXISTS events_domain ON events(domain);

CREATE TABLE IF NOT EXISTS notes (
  id          TEXT PRIMARY KEY,
  title       TEXT NOT NULL,
  body        TEXT NOT NULL,
  domain      TEXT NOT NULL DEFAULT 'general',
  tags        TEXT NOT NULL DEFAULT '[]',
  sensitivity TEXT NOT NULL DEFAULT 'normal'
              CHECK (sensitivity IN ('normal','private','health')),
  created_at  TEXT NOT NULL,
  updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS notes_domain ON notes(domain);

CREATE VIRTUAL TABLE IF NOT EXISTS search_fts USING fts5(
  kind UNINDEXED, ref_id UNINDEXED, title, body, tokenize = 'porter unicode61'
);

CREATE TABLE IF NOT EXISTS stats (
  name  TEXT PRIMARY KEY,
  value INTEGER NOT NULL
);

CREATE TRIGGER IF NOT EXISTS facts_ai AFTER INSERT ON facts BEGIN
  INSERT INTO search_fts(kind, ref_id, title, body)
  VALUES ('fact', new.id, new.key, new.value || ' ' || new.domain);
END;

CREATE TRIGGER IF NOT EXISTS facts_au AFTER UPDATE ON facts BEGIN
  DELETE FROM search_fts WHERE kind = 'fact' AND ref_id = old.id;
  INSERT INTO search_fts(kind, ref_id, title, body)
  VALUES ('fact', new.id, new.key, new.value || ' ' || new.domain);
END;

CREATE TRIGGER IF NOT EXISTS facts_ad AFTER DELETE ON facts BEGIN
  DELETE FROM search_fts WHERE kind = 'fact' AND ref_id = old.id;
END;

CREATE TRIGGER IF NOT EXISTS events_ai AFTER INSERT ON events BEGIN
  INSERT INTO search_fts(kind, ref_id, title, body)
  VALUES (
    'event', new.id, new.title,
    new.type || ' ' || new.title || ' ' || coalesce(new.details, '') || ' ' || new.domain
  );
END;

CREATE TRIGGER IF NOT EXISTS events_au AFTER UPDATE ON events BEGIN
  DELETE FROM search_fts WHERE kind = 'event' AND ref_id = old.id;
  INSERT INTO search_fts(kind, ref_id, title, body)
  VALUES (
    'event', new.id, new.title,
    new.type || ' ' || new.title || ' ' || coalesce(new.details, '') || ' ' || new.domain
  );
END;

CREATE TRIGGER IF NOT EXISTS events_ad AFTER DELETE ON events BEGIN
  DELETE FROM search_fts WHERE kind = 'event' AND ref_id = old.id;
END;

CREATE TRIGGER IF NOT EXISTS notes_ai AFTER INSERT ON notes BEGIN
  INSERT INTO search_fts(kind, ref_id, title, body)
  VALUES ('note', new.id, new.title, new.body || ' ' || new.domain || ' ' || new.tags);
END;

CREATE TRIGGER IF NOT EXISTS notes_au AFTER UPDATE ON notes BEGIN
  DELETE FROM search_fts WHERE kind = 'note' AND ref_id = old.id;
  INSERT INTO search_fts(kind, ref_id, title, body)
  VALUES ('note', new.id, new.title, new.body || ' ' || new.domain || ' ' || new.tags);
END;

CREATE TRIGGER IF NOT EXISTS notes_ad AFTER DELETE ON notes BEGIN
  DELETE FROM search_fts WHERE kind = 'note' AND ref_id = old.id;
END;
"""


def connect(home: Path) -> sqlite3.Connection:
    """Open (creating if needed) the Lifemem database in ``home``."""
    ensure_home(home)
    path = db_path(home)
    conn = sqlite3.connect(path, timeout=10.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    with contextlib.suppress(sqlite3.DatabaseError):
        conn.execute("PRAGMA journal_mode = WAL")
    harden_db_files(home)
    migrate(conn)
    harden_db_files(home)
    return conn


def migrate(conn: sqlite3.Connection) -> None:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version == SCHEMA_VERSION:
        return
    if version == 0:
        conn.executescript(_SCHEMA)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        return
    if version > SCHEMA_VERSION:
        raise RuntimeError(
            f"Lifemem database schema v{version} is newer than this version supports "
            f"(v{SCHEMA_VERSION}). Upgrade lifemem."
        )
    raise RuntimeError(
        f"No migration path from Lifemem database schema v{version} to v{SCHEMA_VERSION}."
    )


def harden_db_files(home: Path) -> None:
    """Keep the database and its SQLite sidecar files owner-only (0600)."""
    base = db_path(home)
    for suffix in ("", "-wal", "-shm", "-journal"):
        candidate = base.with_name(base.name + suffix)
        if candidate.exists():
            harden_file(candidate)


def bump(conn: sqlite3.Connection, name: str) -> None:
    """Increment a local counter in the stats table (no telemetry, nothing leaves disk)."""
    conn.execute(
        "INSERT INTO stats(name, value) VALUES (?, 1) "
        "ON CONFLICT(name) DO UPDATE SET value = value + 1",
        (name,),
    )
