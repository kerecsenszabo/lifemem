"""Generic documents: versions, page citations, tracking, privacy and blobs."""

from __future__ import annotations

import json
import os
import stat

import pytest

from lifemem import config
from lifemem.documents import Documents
from lifemem.memory import Memory
from lifemem.models import LifememError
from lifemem.privacy import ALL_SENSITIVITIES


def _cv(skills: list[str]) -> str:
    return json.dumps(
        {
            "name": "Maya Lindqvist",
            "title": "AI engineer",
            "skills": skills,
        }
    )


def test_document_versions_citations_and_old_version_resolution(home):
    with Documents(home) as docs:
        created = docs.add_document(
            "Maya CV", "cv", _cv(["Python", "SQL"]), key="cv:master", source="cli"
        )
        assert created["status"] == "created"
        assert created["page_count"] == 3

        # CVs default to private, so the default exposure policy hides them.
        assert docs.search_kb("Python")["hits"] == []
        hits = docs.search_kb("Python", expose=ALL_SENSITIVITIES)["hits"]
        assert len(hits) == 1
        hit = hits[0]
        assert hit["document_id"] == created["document_id"]
        assert hit["version"] == 1
        assert hit["page"] == 3
        assert hit["anchor"] == "/skills"

        # Formatting-only JSON changes are a no-op.
        formatted = json.dumps(json.loads(_cv(["Python", "SQL"])), indent=4)
        unchanged = docs.add_document("Maya CV", "cv", formatted, key="cv:master", source="cli")
        assert unchanged["status"] == "unchanged"
        assert unchanged["version"] == 1

        updated = docs.add_document(
            "Maya CV", "cv", _cv(["Python", "SQL", "Statistics"]), key="cv:master", source="cli"
        )
        assert updated["status"] == "updated"
        assert updated["document_id"] == created["document_id"]
        assert updated["version"] == 2

        # Search uses only the current version; old citations still resolve by version.
        hits = docs.search_kb("Statistics", expose=ALL_SENSITIVITIES)["hits"]
        assert hits[0]["version"] == 2
        assert docs.search_kb("SQL", expose=ALL_SENSITIVITIES)["hits"][0]["version"] == 2
        old = docs.get_document(created["document_id"], version=1, expose=ALL_SENSITIVITIES)
        assert "Statistics" not in "\n".join(page["text"] for page in old["pages"])
        new = docs.get_document("cv:master", expose=ALL_SENSITIVITIES)
        assert new["version"]["number"] == 2
        assert "Statistics" in "\n".join(page["text"] for page in new["pages"])


def test_document_kind_validation_sensitivity_and_secret_refusal(home):
    with Documents(home) as docs:
        with pytest.raises(LifememError) as excinfo:
            docs.add_document("Bad", "Not A Kind", "hello")
        assert excinfo.value.code == "invalid_argument"

        with pytest.raises(LifememError) as excinfo:
            docs.add_document("Bad secret", "text", "token " + "ghp_" + "A" * 24)
        assert excinfo.value.code == "secret_detected"
        assert docs.list_documents(expose=ALL_SENSITIVITIES)["count"] == 0

        first = docs.add_document(
            "Private note", "text", "A private document.", key="note:private", sensitivity="private"
        )
        second = docs.add_document(
            "Health note", "text", "A health document.", key="note:health", sensitivity="health"
        )
        assert docs.list_documents()["count"] == 0
        assert docs.list_documents(expose=["normal", "private"])["count"] == 1
        assert docs.list_documents(expose=ALL_SENSITIVITIES)["count"] == 2
        with pytest.raises(LifememError) as excinfo:
            docs.get_document(second["document_id"])
        assert excinfo.value.code == "not_found"
        with pytest.raises(LifememError) as excinfo:
            docs.get_document(first["document_id"], expose=["normal"])
        assert excinfo.value.code == "not_found"


def test_tracked_file_sync_versions_and_keeps_current_on_error(home, tmp_path):
    source = tmp_path / "synthetic-cv.json"
    source.write_text(_cv(["Python"]), encoding="utf-8")
    with Documents(home) as docs:
        first = docs.track(source, "cv", key="cv:master", title="CV", sensitivity="private")
        assert first["status"] == "created"
        no_change = docs.sync(source)
        assert no_change["ok"] is True
        assert no_change["synced"][0]["status"] == "unchanged"

        source.write_text(_cv(["Python", "SQL"]), encoding="utf-8")
        changed = docs.sync(source)
        assert changed["synced"][0]["status"] == "updated"
        assert changed["synced"][0]["version"] == 2

        # Broken JSON must not replace the current version.
        source.write_text("{broken", encoding="utf-8")
        broken = docs.sync(source)
        assert broken["ok"] is False
        assert broken["errors"][0]["code"] == "invalid_argument"
        current = docs.get_document("cv:master", expose=ALL_SENSITIVITIES)
        assert current["version"]["number"] == 2

        # Changing the path does not matter; the tracked source is the same document.
        source.write_text(_cv(["Python", "SQL", "Rust"]), encoding="utf-8")
        changed_again = docs.sync(source)
        assert changed_again["synced"][0]["version"] == 3
        assert docs.list_sources()[0]["document_id"] == first["document_id"]

        docs.untrack(source)
        assert docs.list_sources() == []
        assert docs.get_document(first["document_id"], expose=ALL_SENSITIVITIES)["ok"] is True


def test_blobs_are_owner_only_and_purge_removes_unreferenced_files(home):
    with Documents(home) as docs:
        created = docs.add_document(
            "Synthetic CV", "cv", _cv(["Python"]), key="cv:master", sensitivity="private"
        )
        directory = config.documents_path(home)
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700
        blobs = list(directory.iterdir())
        assert len(blobs) == 1
        assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in blobs)

        docs.purge_document(created["document_id"])
        assert list(directory.iterdir()) == []
        assert docs.list_documents(expose=ALL_SENSITIVITIES)["count"] == 0
        with pytest.raises(LifememError) as excinfo:
            docs.get_document(created["document_id"], expose=ALL_SENSITIVITIES)
        assert excinfo.value.code == "not_found"


def test_export_import_preserves_documents_and_blobs(tmp_path, home):
    with Documents(home) as docs:
        created = docs.add_document(
            "Synthetic JD",
            "job_description",
            "About the job\n\nPython and SQL for analytics.",
            key="job:synthetic",
            metadata={"company": "Example Labs"},
        )
        exported = docs.export_data()
        assert exported["documents"]
        assert exported["document_versions"]
        assert exported["document_blobs"]

    target = tmp_path / "restored"
    with Documents(target) as restored:
        counts = restored.import_data(json.loads(json.dumps(exported)))
        assert counts["documents"] == 1
        assert counts["document_versions"] == 1
        assert counts["document_pages"] >= 1
        again = restored.import_data(json.loads(json.dumps(exported)))
        assert again == {"documents": 0, "document_versions": 0, "document_pages": 0}
        found = restored.search_kb("analytics")["hits"]
        assert found[0]["document_id"] == created["document_id"]
        restored.purge_document(created["document_id"])
        assert list(config.documents_path(target).iterdir()) == []


def test_memory_export_and_full_purge_include_documents(home, tmp_path):
    with Memory(home) as memory, Documents(home) as docs:
        memory.remember("identity.name", "Maya Lindqvist", domain="identity")
        created = docs.add_document(
            "Synthetic CV", "cv", _cv(["Python"]), key="cv:master", sensitivity="private"
        )
        exported = memory.export_data()
        assert exported["documents"]
        assert exported["document_blobs"]

    target = tmp_path / "restored"
    with Memory(target) as restored:
        imported = restored.import_data(json.loads(json.dumps(exported)))
        assert imported["imported"]["documents"] == 1
        with Documents(target) as docs:
            assert docs.get_document(created["document_id"], expose=ALL_SENSITIVITIES)["ok"]

    with Memory(home) as memory:
        purged = memory.purge()
        assert purged["deleted"]["documents"] == 1
        assert list(config.documents_path(home).iterdir()) == []


def test_v1_database_migrates_to_v2_without_losing_memory(home):
    from lifemem.store import _MEMORY_SCHEMA

    home.mkdir(parents=True, exist_ok=True)
    path = config.db_path(home)
    import sqlite3

    conn = sqlite3.connect(path)
    conn.executescript(_MEMORY_SCHEMA)
    conn.execute("PRAGMA user_version = 1")
    conn.execute(
        "INSERT INTO facts (id, key, value, domain, core, sensitivity, status, source, "
        "valid_from, recorded_at) VALUES ('f_old', 'device.watch', '\"Garmin\"', 'general', "
        "0, 'normal', 'active', 'cli', '2026-01-01T00:00:00.000000Z', "
        "'2026-01-01T00:00:00.000000Z')"
    )
    conn.commit()
    conn.close()
    os.chmod(path, 0o600)

    with Memory(home) as memory:
        assert memory.recall("Garmin")["hits"][0]["id"] == "f_old"
        assert memory._conn.execute("PRAGMA user_version").fetchone()[0] == 3
        tables = {
            row["name"]
            for row in memory._conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        assert {
            "health_activities",
            "health_measurements",
            "health_events",
        } <= tables
    with Documents(home) as docs:
        assert docs.add_document("Synthetic", "text", "migrated and indexed")["ok"] is True
        assert docs.search_kb("migrated")["hits"]
