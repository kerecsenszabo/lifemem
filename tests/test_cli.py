"""CLI commands via typer's CliRunner."""

from __future__ import annotations

import json

from typer.testing import CliRunner

from lifemem import config
from lifemem.cli import app

runner = CliRunner()


def _out(result) -> str:
    return (result.output or "") + (result.stderr or "")


def _invoke(*args: str):
    return runner.invoke(app, list(args))


def test_version():
    from lifemem import __version__

    result = _invoke("--version")
    assert result.exit_code == 0
    assert result.output.strip() == f"lifemem {__version__}"


def test_init_demo_then_profile_in_text_json_and_markdown(home):
    result = _invoke("init", "--demo")
    assert result.exit_code == 0, _out(result)
    assert "Lifemem ready" in result.output
    assert "Maya Lindqvist" in result.output
    assert config.db_path(home).exists()

    text = _invoke("profile")
    assert text.exit_code == 0
    assert "identity.name" in text.output
    assert "device.watch" in text.output

    as_json = _invoke("profile", "--json", "--all")
    data = json.loads(as_json.output)
    values = {fact["key"]: fact["value"] for fact in data["facts"]}
    assert values["identity.name"] == "Maya Lindqvist"
    assert values["device.watch"] == "Garmin Forerunner 265"
    assert "preference.job_search.contract_roles" in values

    markdown = _invoke("profile", "--md")
    assert "# Lifemem profile" in markdown.output

    again = _invoke("init")
    assert again.exit_code == 0
    still = json.loads(_invoke("profile", "--json").output)
    assert still["count"] == 6


def test_init_force_wipes_data(home):
    _invoke("init", "--demo")
    result = _invoke("init", "--force")
    assert result.exit_code == 0
    assert "Erased existing data" in result.output
    assert json.loads(_invoke("profile", "--json").output)["count"] == 0


def test_profile_on_empty_store_explains_next_step(home):
    _invoke("init")
    result = _invoke("profile")
    assert result.exit_code == 0
    assert "No facts yet" in result.output


def test_remember_update_unchanged_and_forget(home):
    _invoke("init")
    created = _invoke(
        "remember", "device.watch", "Garmin Forerunner 965", "--domain", "fitness", "--core"
    )
    assert created.exit_code == 0, _out(created)
    assert "Remembered" in created.output

    unchanged = _invoke(
        "remember", "device.watch", "Garmin Forerunner 965", "--domain", "fitness", "--core"
    )
    assert "Unchanged" in unchanged.output

    updated = _invoke(
        "remember", "device.watch", "Garmin Forerunner 975", "--domain", "fitness", "--core"
    )
    assert "Updated" in updated.output
    assert "Garmin Forerunner 965 -> Garmin Forerunner 975" in " ".join(updated.output.split())

    facts = json.loads(_invoke("profile", "--json").output)["facts"]
    assert facts[0]["value"] == "Garmin Forerunner 975"
    assert facts[0]["source"] == "cli"

    number = _invoke("remember", "goal.races.count", "3", "--domain", "goal", "--json")
    assert json.loads(number.output)["value"] == 3

    recalled = json.loads(_invoke("recall", "Forerunner", "--json").output)
    assert recalled["hits"][0]["text"] == "device.watch = Garmin Forerunner 975"

    forgot = _invoke("forget", "device.watch")
    assert forgot.exit_code == 0
    assert "Forgot" in forgot.output
    assert json.loads(_invoke("profile", "--json").output)["count"] == 0

    missing = _invoke("forget", "device.watch")
    assert missing.exit_code == 1
    assert "Error" in _out(missing)


def test_log_and_events(home):
    _invoke("init")
    result = _invoke(
        "log",
        "applied",
        "Applied to Acme",
        "--date",
        "2026-12-01",
        "--domain",
        "career",
        "--details",
        '{"company": "Acme"}',
    )
    assert result.exit_code == 0, _out(result)
    assert "Logged" in result.output

    listed = _invoke("events")
    assert "Applied to Acme" in listed.output and "2026-12-01" in listed.output
    data = json.loads(_invoke("events", "--json").output)
    assert data["events"][0]["details"] == {"company": "Acme"}
    assert data["events"][0]["occurred_at"].startswith("2026-12-01")

    bad = _invoke("log", "applied", "Applied to Acme", "--details", "{not json")
    assert bad.exit_code == 1
    assert "Error" in _out(bad)

    invalid = _invoke("log", "Not A Type", "x")
    assert invalid.exit_code == 1


def test_note_and_recall(home, tmp_path):
    _invoke("init")
    added = _invoke(
        "note",
        "Taper plan",
        "--body",
        "Three easy runs in race week.",
        "--domain",
        "fitness",
        "--tags",
        "running,plan",
    )
    assert added.exit_code == 0, _out(added)
    assert "Added note" in added.output

    hits = json.loads(_invoke("recall", "taper", "--domain", "fitness", "--json").output)["hits"]
    assert hits[0]["type"] == "note"

    body_file = tmp_path / "note.md"
    body_file.write_text("Long text loaded from a file.", encoding="utf-8")
    from_file = _invoke("note", "From file", "--file", str(body_file))
    assert from_file.exit_code == 0, _out(from_file)
    assert (
        "Long text loaded"
        in json.loads(_invoke("recall", "loaded from a file", "--json").output)["hits"][0]["text"]
    )

    neither = _invoke("note", "Nothing")
    assert neither.exit_code == 1


def test_recall_text_output_and_empty(home):
    _invoke("init", "--demo")
    result = _invoke("recall", "Northwind")
    assert result.exit_code == 0
    assert "Northwind" in result.output
    empty = _invoke("recall", "zzzzzznothing")
    assert empty.exit_code == 0
    assert "No matches" in empty.output


def test_export_import_purge_and_stats(home, tmp_path, monkeypatch):
    _invoke("init", "--demo")
    export_file = tmp_path / "backup.json"
    exported = _invoke("export", "-o", str(export_file))
    assert exported.exit_code == 0, _out(exported)
    payload = json.loads(export_file.read_text(encoding="utf-8"))
    assert payload["format"] == "lifemem-export"
    assert len(payload["facts"]) >= 6

    markdown = _invoke("export", "--format", "md")
    assert "# Lifemem export" in markdown.output
    assert "## Timeline" in markdown.output

    bad_format = _invoke("export", "--format", "xml")
    assert bad_format.exit_code == 1

    second_home = tmp_path / "second-home"
    monkeypatch.setenv("LIFEMEM_HOME", str(second_home))
    imported = _invoke("import", str(export_file))
    assert imported.exit_code == 0, _out(imported)
    assert "Imported" in imported.output
    second = json.loads(_invoke("profile", "--json", "--all").output)
    assert second["count"] == len(payload["facts"])

    refused = _invoke("purge")
    assert refused.exit_code == 1
    assert "irreversible" in _out(refused)
    purged = _invoke("purge", "--yes")
    assert purged.exit_code == 0
    assert "Purged" in purged.output
    assert json.loads(_invoke("profile", "--json", "--all").output)["count"] == 0

    stats_out = _invoke("stats")
    assert stats_out.exit_code == 0
    assert "active facts" in stats_out.output


def test_purge_single_key(home):
    _invoke("init", "--demo")
    result = _invoke("purge", "--key", "device.watch", "--yes")
    assert result.exit_code == 0
    values = {
        fact["key"] for fact in json.loads(_invoke("profile", "--json", "--all").output)["facts"]
    }
    assert "device.watch" not in values
    assert "identity.name" in values


def test_doctor_passes_and_reports_clients(home, sandbox_home, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    _invoke("init", "--demo")
    result = _invoke("doctor")
    assert result.exit_code == 0, _out(result)
    assert "Self-test" in result.output
    assert "SQLite FTS5" in result.output
    assert "no supported client detected" in result.output


def test_connect_print_all_clients(home, sandbox_home, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    result = _invoke("connect", "--print")
    assert result.exit_code == 0, _out(result)
    assert "opencode mcp add lifemem --global -- uvx lifemem serve" in result.output
    assert "[mcp_servers.lifemem]" in result.output
    assert "mcpServers" in result.output

    one = _invoke("connect", "cursor", "--print")
    assert one.exit_code == 0
    assert "mcpServers" in one.output

    unknown = _invoke("connect", "not-a-client", "--print")
    assert unknown.exit_code == 1


def test_demo_command_is_sandboxed(home):
    result = _invoke("demo")
    assert result.exit_code == 0, _out(result)
    text = " ".join(result.output.split())
    assert "Session A" in text and "Session B" in text
    assert "Garmin Forerunner 965" in text and "Garmin Forerunner 975" in text
    assert "Done." in text
    assert not home.exists()


def test_help_lists_commands():
    result = _invoke("--help")
    assert result.exit_code == 0
    for command in (
        "init",
        "demo",
        "serve",
        "connect",
        "doctor",
        "remember",
        "recall",
        "export",
        "import",
        "purge",
        "stats",
        "documents",
        "career",
    ):
        assert command in result.output


def test_documents_add_search_show_and_version(home, tmp_path):
    cv = tmp_path / "synthetic-cv.json"
    cv.write_text(
        json.dumps({"name": "Maya Lindqvist", "skills": ["Python", "SQL"]}), encoding="utf-8"
    )
    added = _invoke(
        "documents",
        "add",
        str(cv),
        "--kind",
        "cv",
        "--title",
        "Maya CV",
        "--key",
        "cv:master",
        "--json",
    )
    assert added.exit_code == 0, _out(added)
    created = json.loads(added.output)
    assert created["status"] == "created"
    assert created["version"] == 1

    listed = json.loads(_invoke("documents", "list", "--json").output)
    assert listed["documents"][0]["sensitivity"] == "private"
    searched = json.loads(_invoke("documents", "search", "Python", "--json").output)
    hit = searched["hits"][0]
    assert hit["document_id"] == created["document_id"]
    assert hit["version"] == 1
    shown = json.loads(
        _invoke("documents", "show", created["document_id"], "--version", "1", "--json").output
    )
    assert "Maya Lindqvist" in "\n".join(page["text"] for page in shown["pages"])

    cv.write_text(
        json.dumps({"name": "Maya Lindqvist", "skills": ["Python", "SQL", "Statistics"]}),
        encoding="utf-8",
    )
    updated = json.loads(
        _invoke(
            "documents",
            "add",
            str(cv),
            "--kind",
            "cv",
            "--title",
            "Maya CV",
            "--key",
            "cv:master",
            "--json",
        ).output
    )
    assert updated["status"] == "updated"
    assert updated["version"] == 2
    assert updated["document_id"] == created["document_id"]


def test_documents_track_and_sync_changed_file(home, tmp_path):
    source = tmp_path / "notes.md"
    source.write_text("First version of the synthetic note.", encoding="utf-8")
    tracked = _invoke(
        "documents",
        "track",
        str(source),
        "--kind",
        "markdown",
        "--key",
        "note:synthetic",
        "--title",
        "Synthetic note",
        "--json",
    )
    assert tracked.exit_code == 0, _out(tracked)
    first = json.loads(tracked.output)
    assert first["status"] == "created"

    source.write_text("Second version of the synthetic note.", encoding="utf-8")
    synced = json.loads(_invoke("documents", "sync", "--all", "--json").output)
    assert synced["ok"] is True
    assert synced["synced"][0]["status"] == "updated"
    assert synced["synced"][0]["version"] == 2
    assert synced["synced"][0]["document_id"] == first["document_id"]


def test_kb_search_respects_exposure_policy(home, monkeypatch, tmp_path):
    monkeypatch.delenv("LIFEMEM_EXPOSE_SENSITIVITY", raising=False)
    cv = tmp_path / "cv.json"
    cv.write_text(json.dumps({"name": "Maya Lindqvist", "skills": ["Python"]}), encoding="utf-8")
    _invoke("documents", "add", str(cv), "--kind", "cv", "--key", "cv:master", "--title", "CV")
    hidden = json.loads(_invoke("kb", "search", "Python", "--json").output)
    assert hidden["hits"] == []
    monkeypatch.setenv("LIFEMEM_EXPOSE_SENSITIVITY", "normal,private")
    visible = json.loads(_invoke("kb", "search", "Python", "--json").output)
    assert visible["hits"][0]["kind"] == "cv"


def test_career_register_artifact_logs_cv_generated_event(home, tmp_path):
    report = tmp_path / "example-cv.report.json"
    report.write_text(
        json.dumps({"label": "Synthetic CV audit", "match_percent": 70.0}), encoding="utf-8"
    )
    first = _invoke(
        "career",
        "register-artifact",
        "--job",
        "example-labs",
        "--file",
        str(report),
        "--generated-at",
        "2026-12-29",
        "--json",
    )
    assert first.exit_code == 0, _out(first)
    payload = json.loads(first.output)
    assert payload["status"] == "created"
    assert payload["event_id"]
    again = _invoke(
        "career", "register-artifact", "--job", "example-labs", "--file", str(report), "--json"
    )
    assert again.exit_code == 0
    assert json.loads(again.output)["status"] == "unchanged"
    assert json.loads(again.output)["event_id"] is None
    events = json.loads(_invoke("events", "--json").output)["events"]
    assert len(events) == 1
    assert events[0]["type"] == "cv_generated"
    assert events[0]["sensitivity"] == "private"
    assert events[0]["details"]["document_id"] == payload["document_id"]


def test_career_sync_imports_cv_jobs_and_matching_report(home, tmp_path):
    import hashlib

    jobs = tmp_path / "jobs"
    jobs.mkdir()
    jd_text = "Title: Synthetic ML Engineer\nCompany: Example Labs\n\nPython and SQL."
    (jobs / "example-labs.txt").write_text(jd_text, encoding="utf-8")
    cv = tmp_path / "cv.json"
    cv.write_text(
        json.dumps({"name": "Maya Lindqvist", "skills": ["Python", "SQL"]}), encoding="utf-8"
    )
    reports = tmp_path / "reports"
    reports.mkdir()
    report = {
        "label": "Synthetic CV audit",
        "match_percent": 75.0,
        "must_have_percent": 80.0,
        "critical_gap_ids": ["gap1"],
        "warnings": [],
        "job_fingerprint": hashlib.sha256(jd_text.strip().encode()).hexdigest(),
        "requirements": [{"id": "r1", "text": "Python"}],
        "evidence": [{"id": "e1", "text": "Built a Python service"}],
    }
    (reports / "example-labs-cv.report.json").write_text(json.dumps(report), encoding="utf-8")

    result = _invoke(
        "career",
        "sync",
        "--cv",
        str(cv),
        "--jobs",
        str(jobs),
        "--reports",
        str(reports),
        "--json",
    )
    assert result.exit_code == 0, _out(result)
    payload = json.loads(result.output)
    assert payload["ok"] is True
    assert len(payload["synced"]) == 3
    by_key = {item["key"]: item for item in payload["synced"]}
    assert "cv:master" in by_key
    assert "job:example-labs" in by_key
    assert "cv_report:example-labs-cv" in by_key

    documents = json.loads(_invoke("documents", "list", "--json").output)["documents"]
    report_doc = next(doc for doc in documents if doc["kind"] == "cv_report")
    assert report_doc["metadata"]["job_key"] == "job:example-labs"
    assert report_doc["metadata"]["report_summary"]["match_percent"] == 75.0
    job_doc = next(doc for doc in documents if doc["kind"] == "job_description")
    assert job_doc["title"] == "Synthetic ML Engineer"
    assert job_doc["metadata"]["company"] == "Example Labs"

    cv.write_text(
        json.dumps({"name": "Maya Lindqvist", "skills": ["Python", "SQL", "Statistics"]}),
        encoding="utf-8",
    )
    synced = _invoke("documents", "sync", "--all", "--json")
    assert synced.exit_code == 0, _out(synced)
    updated = [item for item in json.loads(synced.output)["synced"] if item["key"] == "cv:master"]
    assert updated[0]["version"] == 2


def _canonical_hash(value: object) -> str:
    import hashlib

    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def test_career_sync_public_cv_sensitivity_and_report_version_link(home, tmp_path):
    cv_data = {
        "schema_version": 1,
        "name": "Maya Lindqvist",
        "summary": "Public synthetic CV.",
        "skills": ["Python", "SQL"],
    }
    cv = tmp_path / "cv.json"
    cv.write_text(json.dumps(cv_data, indent=2), encoding="utf-8")
    reports = tmp_path / "reports"
    reports.mkdir()
    digest = _canonical_hash(cv_data)
    report = {
        "label": "Synthetic CV audit",
        "source_cv_sha256": digest,
        "source_cv_schema_version": 1,
        "source_cv_ref": "kerecsen.xyz@abc123:data/cv.json",
    }
    (reports / "example-cv.report.json").write_text(json.dumps(report), encoding="utf-8")

    # Existing tracked CVs can move from private to normal when explicitly requested.
    first = _invoke("career", "sync", "--cv", str(cv), "--json")
    assert first.exit_code == 0, _out(first)
    listed = json.loads(_invoke("documents", "list", "--json").output)["documents"]
    assert listed[0]["sensitivity"] == "private"

    synced = _invoke(
        "career",
        "sync",
        "--cv",
        str(cv),
        "--cv-sensitivity",
        "normal",
        "--reports",
        str(reports),
        "--json",
    )
    assert synced.exit_code == 0, _out(synced)
    documents = json.loads(_invoke("documents", "list", "--json").output)["documents"]
    cv_doc = next(doc for doc in documents if doc["key"] == "cv:master")
    report_doc = next(doc for doc in documents if doc["kind"] == "cv_report")
    assert cv_doc["sensitivity"] == "normal"
    assert cv_doc["current_version"] == 1
    assert report_doc["sensitivity"] == "private"
    metadata = report_doc["metadata"]
    assert metadata["cv_key"] == "cv:master"
    assert metadata["cv_version"] == 1
    assert metadata["cv_document_id"] == cv_doc["id"]
    assert metadata["source_cv_sha256"] == digest
    assert metadata["source_cv_schema_version"] == 1
    assert metadata["source_cv_ref"] == "kerecsen.xyz@abc123:data/cv.json"

    # Default MCP/kb exposure now sees the public CV but not the private report.
    hits = json.loads(_invoke("kb", "search", "Maya", "--json").output)["hits"]
    assert {hit["kind"] for hit in hits} == {"cv"}


def test_career_register_artifact_links_matching_cv_version(home, tmp_path):
    cv_data = {"name": "Maya Lindqvist", "skills": ["Python"]}
    cv = tmp_path / "cv.json"
    cv.write_text(json.dumps(cv_data), encoding="utf-8")
    synced = _invoke("career", "sync", "--cv", str(cv), "--cv-sensitivity", "normal", "--json")
    assert synced.exit_code == 0, _out(synced)
    report = tmp_path / "example-cv.report.json"
    report.write_text(
        json.dumps({"label": "Synthetic CV audit", "source_cv_sha256": _canonical_hash(cv_data)}),
        encoding="utf-8",
    )

    registered = _invoke(
        "career", "register-artifact", "--job", "example-labs", "--file", str(report), "--json"
    )
    assert registered.exit_code == 0, _out(registered)
    documents = json.loads(_invoke("documents", "list", "--json").output)["documents"]
    report_doc = next(doc for doc in documents if doc["kind"] == "cv_report")
    assert report_doc["metadata"]["cv_key"] == "cv:master"
    assert report_doc["metadata"]["cv_version"] == 1
