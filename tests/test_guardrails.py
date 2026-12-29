"""Guardrails: synthetic-only repo data, no network calls, licence, docs and disclosure."""

from __future__ import annotations

import json
import socket
import tomllib
from pathlib import Path

from lifemem import __version__
from lifemem.export import export_markdown
from lifemem.memory import Memory

ROOT = Path(__file__).resolve().parent.parent


def test_demo_data_is_clearly_synthetic():
    facts = (ROOT / "examples" / "demo" / "facts.toml").read_text(encoding="utf-8")
    assert "Maya Lindqvist" in facts
    assert "Forerunner 265" in facts
    persona = (ROOT / "src" / "lifemem" / "demo.py").read_text(encoding="utf-8")
    assert 'DEMO_PERSONA = "Maya Lindqvist"' in persona
    assert "synthetic" in persona.lower()
    # Real-user example models were scrubbed from code and docs; the persona uses 265 -> 965 -> 975.
    scrubbed = ("Forerunner " + "570", "Forerunner " + "970")
    text_files = [
        ROOT / "README.md",
        ROOT / "TRANSPARENCY.md",
        ROOT / "examples" / "prompts.md",
        *(ROOT / "docs").glob("*.md"),
        *(ROOT / "src" / "lifemem").glob("*.py"),
    ]
    for path in text_files:
        text = path.read_text(encoding="utf-8")
        for old in scrubbed:
            assert old not in text, path


def test_memory_and_export_make_no_network_calls(monkeypatch, home):
    def blocked(*args, **kwargs):
        raise AssertionError("network access attempted during a local memory operation")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)

    with Memory(home) as memory:
        memory.remember("device.watch", "Garmin Forerunner 265", domain="fitness", core=True)
        memory.remember("device.watch", "Garmin Forerunner 965", domain="fitness", core=True)
        memory.log_event("race", "Berlin tune-up 10k", occurred_at="2026-12-13", domain="fitness")
        memory.add_note("Taper plan", "Three easy runs in race week.", domain="fitness")
        assert memory.get_profile()["count"] == 1
        assert memory.recall("taper watch race")["hits"]
        assert "# Lifemem export" in export_markdown(memory)
        assert memory.export_data()["facts"]
        assert memory.privacy_report()["exposed_to_ai"] == ["normal"]
        memory.forget("device.watch")
        memory.purge()

    from lifemem.documents import Documents

    with Documents(home) as documents:
        documents.add_document(
            "Synthetic CV",
            "cv",
            '{"name": "Maya Lindqvist", "skills": ["Python"]}',
            key="cv:master",
        )
        assert documents.search_kb("Python")["hits"] == []
        assert documents.purge_document("cv:master")["ok"]


def test_licence_packaging_and_core_docs_exist():
    pyproject_text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    pyproject = tomllib.loads(pyproject_text)
    assert pyproject["project"]["name"] == "lifemem"
    assert pyproject["project"]["version"] == __version__
    assert pyproject["project"]["license"] == "Apache-2.0"
    assert pyproject["project"]["requires-python"] == ">=3.12"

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
        "LIFEMEM_EXPOSE_SENSITIVITY",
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
        "health",
        "career",
        "health-data",
    ):
        assert (ROOT / "docs" / f"{doc}.md").exists(), doc
    health_data_doc = (ROOT / "docs" / "health-data.md").read_text(encoding="utf-8")
    for needle in (
        "remember_health",
        "recall_health",
        "health_summary",
        "health import",
        "LIFEMEM_EXPOSE_SENSITIVITY",
        "not tied to any device",
    ):
        assert needle in health_data_doc, needle
    career_doc = (ROOT / "docs" / "career.md").read_text(encoding="utf-8")
    for needle in (
        "documents track",
        "documents sync",
        "search_kb",
        "LIFEMEM_EXPOSE_SENSITIVITY",
        "does **not** track applications",
    ):
        assert needle in career_doc, needle
    health_doc = (ROOT / "docs" / "health.md").read_text(encoding="utf-8")
    for needle in ("v0.5", "Beutaló", "TAJ", "LIFEMEM_EXPOSE_SENSITIVITY", "not a medical device"):
        assert needle in health_doc, needle
    assert "Health documents" in (ROOT / "README.md").read_text(encoding="utf-8")
    privacy_doc = (ROOT / "docs" / "privacy.md").read_text(encoding="utf-8")
    for needle in ("LIFEMEM_EXPOSE_SENSITIVITY", "secret_detected", "withheld", "privacy_scan.py"):
        assert needle in privacy_doc, needle

    ci_workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    for needle in ("pytest", "ruff", "privacy_scan.py"):
        assert needle in ci_workflow, needle

    manifest = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
    assert manifest["version"] == __version__
    assert manifest["packages"][0]["version"] == __version__


def test_ci_test_matrix_matches_supported_python_versions():
    """pyproject classifiers, requires-python, .python-version and the CI matrix stay in sync."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    supported = sorted(
        classifier.rsplit("::", 1)[-1].strip()
        for classifier in project["classifiers"]
        if classifier.startswith("Programming Language :: Python :: 3.")
    )
    assert supported == ["3.12", "3.13", "3.14"]
    assert project["requires-python"] == f">={supported[0]}"
    assert (ROOT / ".python-version").read_text(encoding="utf-8").strip() == supported[-1]

    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    matrix_line = next(line for line in ci.splitlines() if "python:" in line and "[" in line)
    for version in supported:
        assert f'"{version}"' in matrix_line, version
    assert "ubuntu-latest" in ci
    assert "macos" not in ci.lower()
    assert "for py in 3.12 3.14" in ci  # wheel smoke test on oldest and newest supported Python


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
