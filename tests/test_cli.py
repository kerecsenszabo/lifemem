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
    ):
        assert command in result.output
