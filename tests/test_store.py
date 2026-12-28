"""Schema, migrations, FTS triggers and file permissions."""

from __future__ import annotations

import sqlite3
import stat

import pytest

from lifemem import config
from lifemem.memory import Memory
from lifemem.store import SCHEMA_VERSION


def test_schema_version_and_permissions(home):
    with Memory(home) as memory:
        version = memory._conn.execute("PRAGMA user_version").fetchone()[0]
        assert version == SCHEMA_VERSION
        tables = {
            row["name"]
            for row in memory._conn.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table')"
            )
        }
        assert {"facts", "events", "notes", "search_fts", "stats"} <= tables
    assert stat.S_IMODE(config.db_path(home).stat().st_mode) == 0o600
    assert stat.S_IMODE(home.stat().st_mode) == 0o700


def test_reopening_is_idempotent(home):
    with Memory(home) as first:
        first.remember("device.watch", "Garmin Forerunner 570", core=True)
    with Memory(home) as second:
        assert second.get_profile()["count"] == 1


def test_newer_schema_is_refused(home):
    with Memory(home) as memory:
        memory._conn.execute("PRAGMA user_version = 99")
    with pytest.raises(RuntimeError, match="newer"):
        Memory(home)


def test_fts_triggers_track_fact_history(home, memory):
    created = memory.remember("device.watch", "Garmin Forerunner 265", core=True)
    updated = memory.remember("device.watch", "Garmin Forerunner 570", core=True)
    rows = memory._conn.execute(
        "SELECT ref_id FROM search_fts WHERE kind = 'fact' ORDER BY ref_id"
    ).fetchall()
    assert {row["ref_id"] for row in rows} == {created["fact_id"], updated["fact_id"]}

    memory.purge("device.watch")
    assert (
        memory._conn.execute("SELECT COUNT(*) FROM search_fts WHERE kind = 'fact'").fetchone()[0]
        == 0
    )


def test_fts_triggers_track_events_and_notes(home, memory):
    event = memory.log_event("race", "Berlin tune-up 10k", occurred_at="2026-12-13")
    note = memory.add_note("Taper plan", "Three easy runs in race week.", tags=["running"])
    kinds = {
        (row["kind"], row["ref_id"])
        for row in memory._conn.execute("SELECT kind, ref_id FROM search_fts")
    }
    assert ("event", event["event_id"]) in kinds
    assert ("note", note["note_id"]) in kinds

    memory.add_note("Taper plan v2", "Two easy runs only.", note_id=note["note_id"])
    hits = memory.recall("easy runs")["hits"]
    assert hits and hits[0]["id"] == note["note_id"]
    assert "Two easy runs" in hits[0]["text"]


def test_fts5_is_available():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
    conn.execute("INSERT INTO t(x) VALUES ('full text search works')")
    assert conn.execute("SELECT count(*) FROM t WHERE t MATCH 'search'").fetchone()[0] == 1
