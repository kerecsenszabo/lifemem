"""SQLite storage for Lifemem: schema, migrations and FTS5 triggers."""

from __future__ import annotations

import contextlib
import sqlite3
from pathlib import Path

from lifemem.config import db_path, ensure_home, harden_file

SCHEMA_VERSION = 3

_MEMORY_SCHEMA = """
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

_DOCUMENT_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
  id              TEXT PRIMARY KEY,
  kind            TEXT NOT NULL,
  key             TEXT NOT NULL UNIQUE,
  title           TEXT NOT NULL,
  sensitivity     TEXT NOT NULL DEFAULT 'normal'
                  CHECK (sensitivity IN ('normal','private','health')),
  metadata        TEXT NOT NULL DEFAULT '{}',
  current_version INTEGER,
  created_at      TEXT NOT NULL,
  updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS documents_kind ON documents(kind);
CREATE INDEX IF NOT EXISTS documents_sensitivity ON documents(sensitivity);

CREATE TABLE IF NOT EXISTS document_versions (
  id            TEXT PRIMARY KEY,
  document_id   TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  version       INTEGER NOT NULL,
  sha256        TEXT NOT NULL,
  blob_sha256   TEXT NOT NULL,
  content_hash  TEXT NOT NULL,
  source        TEXT NOT NULL,
  doc_date      TEXT,
  language      TEXT,
  metadata      TEXT NOT NULL DEFAULT '{}',
  added_at      TEXT NOT NULL,
  UNIQUE (document_id, version),
  UNIQUE (document_id, content_hash)
);
CREATE INDEX IF NOT EXISTS document_versions_doc ON document_versions(document_id);

CREATE TABLE IF NOT EXISTS document_pages (
  version_id  TEXT NOT NULL REFERENCES document_versions(id) ON DELETE CASCADE,
  page        INTEGER NOT NULL,
  anchor      TEXT,
  text        TEXT NOT NULL,
  method      TEXT NOT NULL DEFAULT 'text' CHECK (method IN ('text','ocr')),
  confidence  REAL,
  PRIMARY KEY (version_id, page)
);

CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(
  document_id UNINDEXED, version_id UNINDEXED, page UNINDEXED, anchor UNINDEXED,
  title, body, tokenize = 'unicode61 remove_diacritics 2'
);

CREATE TABLE IF NOT EXISTS document_sources (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  path          TEXT NOT NULL UNIQUE,
  document_id   TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  kind          TEXT NOT NULL,
  metadata      TEXT NOT NULL DEFAULT '{}',
  last_hash     TEXT,
  last_synced_at TEXT,
  created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS document_sources_doc ON document_sources(document_id);

CREATE TRIGGER IF NOT EXISTS document_pages_ai AFTER INSERT ON document_pages BEGIN
  INSERT INTO documents_fts(document_id, version_id, page, anchor, title, body)
  SELECT v.document_id, new.version_id, new.page, coalesce(new.anchor, ''), d.title, new.text
  FROM document_versions v JOIN documents d ON d.id = v.document_id
  WHERE v.id = new.version_id;
END;

CREATE TRIGGER IF NOT EXISTS document_pages_au AFTER UPDATE ON document_pages BEGIN
  DELETE FROM documents_fts WHERE version_id = old.version_id AND page = old.page;
  INSERT INTO documents_fts(document_id, version_id, page, anchor, title, body)
  SELECT v.document_id, new.version_id, new.page, coalesce(new.anchor, ''), d.title, new.text
  FROM document_versions v JOIN documents d ON d.id = v.document_id
  WHERE v.id = new.version_id;
END;

CREATE TRIGGER IF NOT EXISTS document_pages_ad AFTER DELETE ON document_pages BEGIN
  DELETE FROM documents_fts WHERE version_id = old.version_id AND page = old.page;
END;

CREATE TRIGGER IF NOT EXISTS document_versions_ad AFTER DELETE ON document_versions BEGIN
  DELETE FROM documents_fts WHERE version_id = old.id;
END;

CREATE TRIGGER IF NOT EXISTS documents_au AFTER UPDATE OF title ON documents BEGIN
  DELETE FROM documents_fts WHERE document_id = old.id;
  INSERT INTO documents_fts(document_id, version_id, page, anchor, title, body)
  SELECT d.id, p.version_id, p.page, coalesce(p.anchor, ''), new.title, p.text
  FROM document_pages p
  JOIN document_versions v ON v.id = p.version_id
  JOIN documents d ON d.id = v.document_id
  WHERE d.id = new.id;
END;

CREATE TRIGGER IF NOT EXISTS documents_ad AFTER DELETE ON documents BEGIN
  DELETE FROM documents_fts WHERE document_id = old.id;
END;
"""

_HEALTH_SCHEMA = """
CREATE TABLE IF NOT EXISTS health_activities (
  id                TEXT PRIMARY KEY,
  type              TEXT NOT NULL,
  title             TEXT,
  started_at        TEXT NOT NULL,
  ended_at          TEXT,
  duration_s        REAL,
  distance_m        REAL,
  elevation_gain_m  REAL,
  avg_hr            REAL,
  max_hr            REAL,
  calories          REAL,
  avg_cadence       REAL,
  avg_power_w       REAL,
  metrics           TEXT NOT NULL DEFAULT '{}',
  notes             TEXT,
  source            TEXT NOT NULL DEFAULT 'manual',
  external_id       TEXT,
  fingerprint       TEXT NOT NULL UNIQUE,
  sensitivity       TEXT NOT NULL DEFAULT 'health'
                    CHECK (sensitivity IN ('normal','private','health')),
  recorded_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS health_activities_time ON health_activities(started_at);
CREATE INDEX IF NOT EXISTS health_activities_type ON health_activities(type);
CREATE INDEX IF NOT EXISTS health_activities_sensitivity ON health_activities(sensitivity);

CREATE TABLE IF NOT EXISTS health_measurements (
  id            TEXT PRIMARY KEY,
  kind          TEXT NOT NULL,
  measured_at   TEXT NOT NULL,
  value         REAL NOT NULL,
  unit          TEXT,
  metadata      TEXT NOT NULL DEFAULT '{}',
  source        TEXT NOT NULL DEFAULT 'manual',
  external_id   TEXT,
  fingerprint   TEXT NOT NULL UNIQUE,
  sensitivity   TEXT NOT NULL DEFAULT 'health'
                CHECK (sensitivity IN ('normal','private','health')),
  recorded_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS health_measurements_kind_time
  ON health_measurements(kind, measured_at);
CREATE INDEX IF NOT EXISTS health_measurements_sensitivity
  ON health_measurements(sensitivity);

CREATE TABLE IF NOT EXISTS health_events (
  id            TEXT PRIMARY KEY,
  kind          TEXT NOT NULL,
  title         TEXT NOT NULL,
  occurred_at   TEXT NOT NULL,
  details       TEXT,
  source        TEXT NOT NULL DEFAULT 'manual',
  external_id   TEXT,
  fingerprint   TEXT NOT NULL UNIQUE,
  sensitivity   TEXT NOT NULL DEFAULT 'health'
                CHECK (sensitivity IN ('normal','private','health')),
  recorded_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS health_events_time ON health_events(occurred_at);
CREATE INDEX IF NOT EXISTS health_events_sensitivity ON health_events(sensitivity);
"""

_SCHEMA = _MEMORY_SCHEMA + _DOCUMENT_SCHEMA + _HEALTH_SCHEMA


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
    if version == 1:
        conn.executescript(_DOCUMENT_SCHEMA)
        conn.execute("PRAGMA user_version = 2")
        version = 2
    if version == 2:
        conn.executescript(_HEALTH_SCHEMA)
        conn.execute("PRAGMA user_version = 3")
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
