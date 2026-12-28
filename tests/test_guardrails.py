"""Guardrails: synthetic-only repo data, no network calls, licence and docs present."""

from __future__ import annotations

import socket
from pathlib import Path

from lifemem.export import export_markdown
from lifemem.memory import Memory

ROOT = Path(__file__).resolve().parent.parent


def test_repository_contains_only_synthetic_demo_data():
    text_suffixes = {".md", ".json", ".jsonl", ".toml", ".py", ".txt", ".yml", ".yaml"}
    checked = 0
    email = "kerecsen.szabo" + "@" + "gmail.com"
    phone = "+36 30 " + "345 3195"
    for folder in ("examples", "tests", "docs"):
        for path in (ROOT / folder).rglob("*"):
            if (
                path.is_file()
                and path.suffix in text_suffixes
                and path.resolve() != Path(__file__).resolve()
            ):
                text = path.read_text(encoding="utf-8")
                checked += 1
                assert email not in text, path
                assert phone not in text, path
    assert checked > 0
    # The demo persona exists only as synthetic example data and is clearly named.
    assert "Maya Lindqvist" in (ROOT / "examples" / "demo" / "facts.toml").read_text(
        encoding="utf-8"
    )


def test_memory_and_export_make_no_network_calls(monkeypatch, home):
    def blocked(*args, **kwargs):
        raise AssertionError("network access attempted during a local memory operation")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)

    with Memory(home) as memory:
        memory.remember("device.watch", "Garmin Forerunner 570", domain="fitness", core=True)
        memory.remember("device.watch", "Garmin Forerunner 970", domain="fitness", core=True)
        memory.log_event("race", "Berlin tune-up 10k", occurred_at="2026-12-13", domain="fitness")
        memory.add_note("Taper plan", "Three easy runs in race week.", domain="fitness")
        assert memory.get_profile()["count"] == 1
        assert memory.recall("taper watch race")["hits"]
        assert "# Lifemem export" in export_markdown(memory)
        assert memory.export_data()["facts"]
        memory.forget("device.watch")
        memory.purge()


def test_licence_packaging_and_core_docs_exist():
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'name = "lifemem"' in pyproject
    assert 'version = "0.1.0"' in pyproject
    assert 'license = "Apache-2.0"' in pyproject
    assert 'requires-python = ">=3.12"' in pyproject

    licence = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert "Apache License" in licence and "Version 2.0" in licence
    assert (ROOT / "NOTICE").exists()

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for needle in (
        "uvx lifemem demo",
        "lifemem connect",
        "get_profile",
        "Apache-2.0",
        "No telemetry",
    ):
        assert needle in readme, needle

    for doc in (
        "quickstart",
        "tools",
        "data-model",
        "privacy",
        "architecture",
        "faq",
        "comparison",
        "deploy",
    ):
        assert (ROOT / "docs" / f"{doc}.md").exists(), doc

    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "pytest" in workflow and "ruff" in workflow


def test_transparency_disclosure_is_present():
    transparency = (ROOT / "TRANSPARENCY.md").read_text(encoding="utf-8")
    for needle in (
        "OpenCode",
        "DeepSeek V4.1 Flash",
        "deepseek-v4.1-flash:1214",
        "Ollama Cloud",
        "What was verified",
        "Not yet verified",
        "Sources consulted",
    ):
        assert needle in transparency, needle

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "## Transparency" in readme
    assert "DeepSeek V4.1 Flash" in readme
    assert "TRANSPARENCY.md" in readme
