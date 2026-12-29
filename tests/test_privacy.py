"""Privacy protections: exposure policy, secret guard, permissions, CLI and MCP views."""

from __future__ import annotations

import asyncio
import json
import os
import sys

import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from typer.testing import CliRunner

from lifemem import config
from lifemem.cli import app
from lifemem.memory import Memory
from lifemem.models import LifememError
from lifemem.privacy import (
    ALL_SENSITIVITIES,
    DEFAULT_EXPOSED,
    ENV_EXPOSE,
    detect_secret,
    exposed_sensitivities,
)

runner = CliRunner()

SECRETS = [
    ("GitHub token", "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4"),
    ("GitHub token", "github_pat_" + "11ABCDEFG0123456789_abcdefghijklmnopqrstuvwxyz"),
    ("API key", "sk-" + "proj-" + "AbCdEfGhIjKlMnOpQrStUvWxYz012345"),
    ("AWS access key", "AKIA" + "IOSFODNN7EXAMPLE"),
    ("Slack token", "xoxb-" + "123456789012-abcdefghijklmnop"),
    ("Google API key", "AIza" + "SyA1234567890abcdefghijklmnopqrstu"),
    (
        "JWT",
        "eyJ"
        + "hbGciOiJIUzI1NiJ9.eyJ"
        + "zdWIiOiIxMjM0NTY3ODkwIn0."
        + "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c",
    ),
    ("private key", "-----BEGIN " + "RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA"),
    ("credential", "password" + "=" + "correcthorsebattery"),
    ("credential", "api_key" + ": " + "abcd1234efgh5678"),
]


def _out(result) -> str:
    return (result.output or "") + (result.stderr or "")


def _seed_sensitive(memory: Memory) -> None:
    memory.remember("identity.name", "Maya Lindqvist", domain="identity", core=True)
    memory.remember("health.resting_hr", 52, domain="health", core=True, sensitivity="health")
    memory.remember(
        "preference.salary", "90k EUR", domain="preference", core=True, sensitivity="private"
    )
    memory.remember("fitness.long_run", "21k easy", domain="fitness", core=False)
    memory.log_event(
        "injury",
        "Left knee niggle",
        details={"side": "left"},
        domain="health",
        sensitivity="health",
    )
    memory.log_event("race", "Berlin tune-up 10k", occurred_at="2026-12-13", domain="fitness")
    memory.add_note(
        "Therapy notes", "Private reflection about therapy.", domain="health", sensitivity="health"
    )
    memory.add_note("Taper plan", "Three easy runs in race week.", domain="fitness")


# -- secret guard --------------------------------------------------------


@pytest.mark.parametrize(("kind", "secret"), SECRETS)
def test_detect_secret_patterns(kind, secret):
    assert detect_secret(secret) == kind


@pytest.mark.parametrize(
    "text",
    [
        "My token budget is 5000",
        "Garmin Forerunner 265",
        "f_20261228T213916_bf3180",
        "sub 2:00 on 2027-04-11",
        "the secret to tapering is sleep",
        "https://github.com/kerecsenszabo/lifemem",
        "Password managers are a good idea",
        "Berlin tune-up 10k",
    ],
)
def test_normal_text_is_not_flagged_as_secret(text):
    assert detect_secret(text) is None


def test_memory_refuses_secrets_in_every_write_path(memory):
    _, token = SECRETS[0]
    with pytest.raises(LifememError) as excinfo:
        memory.remember("account.token", token)
    assert excinfo.value.code == "secret_detected"
    assert "password manager" in excinfo.value.message

    with pytest.raises(LifememError) as excinfo:
        memory.remember("note.harmless", {"nested": {"value": SECRETS[2][1]}})
    assert excinfo.value.code == "secret_detected"

    with pytest.raises(LifememError) as excinfo:
        memory.remember("device.watch", "Garmin Forerunner 265", source_note="my key: " + token)
    assert excinfo.value.code == "secret_detected"

    with pytest.raises(LifememError) as excinfo:
        memory.log_event("milestone", "Logged in", details={"Authorization": "Bearer " + token})
    assert excinfo.value.code == "secret_detected"

    with pytest.raises(LifememError) as excinfo:
        memory.log_event("milestone", "My password=" + "correcthorsebattery")
    assert excinfo.value.code == "secret_detected"

    with pytest.raises(LifememError) as excinfo:
        memory.add_note("Keys", "Use " + SECRETS[3][1] + " for AWS")
    assert excinfo.value.code == "secret_detected"

    with pytest.raises(LifememError) as excinfo:
        memory.add_note("Keys", "harmless body", tags=[SECRETS[3][1]])
    assert excinfo.value.code == "secret_detected"

    # Nothing was half-written.
    assert memory.counts() == {
        "active_facts": 0,
        "core_facts": 0,
        "historical_facts": 0,
        "events": 0,
        "notes": 0,
    }
    assert memory._conn.execute("SELECT COUNT(*) FROM search_fts").fetchone()[0] == 0


# -- sensitivity exposure policy -----------------------------------------


def test_default_policy_withholds_private_and_health_records(memory, monkeypatch):
    monkeypatch.delenv(ENV_EXPOSE, raising=False)
    _seed_sensitive(memory)

    profile = memory.get_profile()
    assert [fact["key"] for fact in profile["facts"]] == ["identity.name"]
    assert memory.get_profile(include_all=True)["count"] == 2  # + fitness.long_run (normal)
    for term in ("knee", "therapy", "salary", "resting"):
        assert memory.recall(term)["hits"] == [], term
    # normal records are still visible through the policy
    assert memory.recall("taper")["hits"][0]["title"] == "Taper plan"
    assert memory.recall("10k")["hits"][0]["title"] == "Berlin tune-up 10k"

    md = memory.render_profile_md()
    assert "identity.name" in md
    for hidden in ("health.resting_hr", "preference.salary"):
        assert hidden not in md
    assert "1 core facts" in md

    # The owner's view (CLI / local mirror) sees everything.
    assert memory.get_profile(expose=ALL_SENSITIVITIES)["count"] == 3
    assert memory.recall("knee", expose=ALL_SENSITIVITIES)["hits"][0]["title"] == "Left knee niggle"
    assert memory.recall("therapy", expose=ALL_SENSITIVITIES)["hits"][0]["type"] == "note"
    full_md = memory.render_profile_md(expose=ALL_SENSITIVITIES)
    assert "health.resting_hr" in full_md and "preference.salary" in full_md
    assert "health.resting_hr" in config.profile_path(memory.home).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("policy", "expected_keys"),
    [
        ("normal", {"identity.name"}),
        ("private", {"preference.salary"}),
        ("normal,private", {"identity.name", "preference.salary"}),
        ("health", {"health.resting_hr"}),
        ("normal, health", {"identity.name", "health.resting_hr"}),
        ("all", {"identity.name", "health.resting_hr", "preference.salary"}),
        ("ALL", {"identity.name", "health.resting_hr", "preference.salary"}),
    ],
)
def test_env_policy_is_an_exact_allowlist(memory, monkeypatch, policy, expected_keys):
    """LIFEMEM_EXPOSE_SENSITIVITY is an allowlist: only listed sensitivities reach AI tools."""
    monkeypatch.delenv(ENV_EXPOSE, raising=False)
    _seed_sensitive(memory)
    monkeypatch.setenv(ENV_EXPOSE, policy)
    keys = {fact["key"] for fact in memory.get_profile()["facts"]}
    assert keys == expected_keys
    assert ("knee" in str(memory.recall("knee"))) is (
        "health" in policy.lower() or policy.lower() == "all"
    )
    assert ("salary" in str(memory.recall("salary"))) is (
        "private" in policy.lower() or policy.lower() == "all"
    )


def test_invalid_or_blank_policy_env(memory, monkeypatch):
    monkeypatch.setenv(ENV_EXPOSE, "   ")
    assert exposed_sensitivities() == DEFAULT_EXPOSED
    monkeypatch.setenv(ENV_EXPOSE, "secret,everything")
    with pytest.raises(LifememError) as excinfo:
        exposed_sensitivities()
    assert excinfo.value.code == "invalid_argument"
    with pytest.raises(LifememError):
        memory.get_profile()
    with pytest.raises(LifememError):
        memory.recall("anything")


def test_explicit_expose_validation(memory):
    with pytest.raises(LifememError):
        memory.get_profile(expose=["bogus"])
    with pytest.raises(LifememError):
        memory.recall("x", expose=[])


def test_privacy_report_counts_by_sensitivity(memory, monkeypatch):
    monkeypatch.delenv(ENV_EXPOSE, raising=False)
    _seed_sensitive(memory)
    report = memory.privacy_report()
    assert report["policy_env"] == ENV_EXPOSE
    assert report["exposed_to_ai"] == ["normal"]
    assert report["withheld_from_ai"] == 4  # health fact, private fact, health event, health note
    empty = {"normal": 0, "private": 0, "health": 0}
    assert report["content"] == {
        "facts": {"normal": 2, "private": 1, "health": 1},
        "events": {"normal": 1, "private": 0, "health": 1},
        "notes": {"normal": 1, "private": 0, "health": 1},
        "health": {
            "activities": empty,
            "measurements": empty,
            "events": empty,
        },
    }
    monkeypatch.setenv(ENV_EXPOSE, "all")
    assert memory.privacy_report()["withheld_from_ai"] == 0


# -- filesystem permissions ----------------------------------------------


def test_every_file_in_the_store_is_owner_only(memory):
    _seed_sensitive(memory)
    memory.purge("fitness.long_run")  # forces more WAL activity
    files = [path for path in memory.home.iterdir() if path.is_file()]
    assert files
    for path in files:
        mode = path.stat().st_mode & 0o777
        assert mode & 0o077 == 0, f"{path.name} is group/world accessible: {oct(mode)}"
    assert memory.home.stat().st_mode & 0o077 == 0


# -- CLI -----------------------------------------------------------------


def test_cli_privacy_command_doctor_and_owner_view(home, sandbox_home, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    monkeypatch.delenv(ENV_EXPOSE, raising=False)
    assert runner.invoke(app, ["init"]).exit_code == 0
    for args in (
        ["remember", "identity.name", "Maya Lindqvist", "--domain", "identity", "--core"],
        [
            "remember",
            "health.resting_hr",
            "52",
            "--domain",
            "health",
            "--core",
            "--sensitivity",
            "health",
        ],
        [
            "remember",
            "preference.salary",
            "90k EUR",
            "--domain",
            "preference",
            "--core",
            "--sensitivity",
            "private",
        ],
    ):
        assert runner.invoke(app, args).exit_code == 0
    assert (
        runner.invoke(
            app,
            ["note", "Therapy notes", "--body", "Private reflection.", "--sensitivity", "health"],
        ).exit_code
        == 0
    )

    report = runner.invoke(app, ["privacy"])
    assert report.exit_code == 0, _out(report)
    text = " ".join(report.output.split())
    assert "AI clients may receive: normal" in text
    assert "withheld from AI: health, private" in text
    assert "3 record(s) withheld from AI" in text
    assert "never stored" in text.lower()

    # The owner's local CLI view still shows everything.
    owner = json.loads(runner.invoke(app, ["profile", "--json"]).output)
    assert {fact["key"] for fact in owner["facts"]} == {
        "identity.name",
        "health.resting_hr",
        "preference.salary",
    }
    recalled = json.loads(runner.invoke(app, ["recall", "therapy", "--json"]).output)
    assert recalled["hits"] and recalled["hits"][0]["type"] == "note"
    md = runner.invoke(app, ["profile", "--md"]).output
    assert "health.resting_hr" in md

    doctor = runner.invoke(app, ["doctor"])
    assert doctor.exit_code == 0, _out(doctor)
    assert "Privacy policy" in doctor.output
    assert "withheld from AI" in doctor.output

    # Opting the environment in changes what the policy reports.
    monkeypatch.setenv(ENV_EXPOSE, "all")
    opted_in = runner.invoke(app, ["privacy"])
    assert "AI clients may receive: health, normal, private" in " ".join(opted_in.output.split())
    assert "record(s) withheld" not in opted_in.output

    # A broken policy value is a visible failure, not a silent default.
    monkeypatch.setenv(ENV_EXPOSE, "bogus")
    bad = runner.invoke(app, ["privacy"])
    assert bad.exit_code == 1
    assert "Error" in _out(bad)


def test_cli_refuses_to_remember_secrets(home):
    runner.invoke(app, ["init"])
    result = runner.invoke(app, ["remember", "account.token", SECRETS[0][1]])
    assert result.exit_code == 1
    assert "secret" in _out(result).lower()
    assert json.loads(runner.invoke(app, ["profile", "--json", "--all"]).output)["count"] == 0


def test_cli_help_lists_privacy():
    result = runner.invoke(app, ["--help"])
    assert "privacy" in result.output


# -- MCP over stdio ------------------------------------------------------


def _with_mcp_session(home_dir, env_extra: dict[str, str] | None, action) -> None:
    env = {**os.environ, "LIFEMEM_HOME": str(home_dir)}
    env.pop(ENV_EXPOSE, None)
    if env_extra:
        env.update(env_extra)
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "lifemem.mcp_server"], env=env
    )

    async def runner_coro() -> None:
        async with (
            stdio_client(params) as (read, write),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            await action(session)

    asyncio.run(runner_coro())


def test_mcp_withholds_sensitive_records_by_default_and_releases_on_opt_in(tmp_path):
    home_dir = tmp_path / "mcp-privacy-home"
    with Memory(home_dir) as memory:
        _seed_sensitive(memory)

    async def default_policy(session: ClientSession) -> None:
        facts = (await session.call_tool("get_profile", {"include_all": True})).structured_content[
            "facts"
        ]
        assert {fact["key"] for fact in facts} == {"identity.name", "fitness.long_run"}
        for term in ("knee", "therapy", "salary", "resting"):
            hits = (await session.call_tool("recall", {"query": term})).structured_content["hits"]
            assert hits == [], term
        visible = await session.call_tool("recall", {"query": "taper"})
        assert visible.structured_content["hits"][0]["title"] == "Taper plan"
        md = (await session.read_resource("lifemem://profile")).contents[0].text
        assert "identity.name" in md
        assert "health.resting_hr" not in md and "preference.salary" not in md

    _with_mcp_session(home_dir, None, default_policy)

    async def opt_in(session: ClientSession) -> None:
        facts = (await session.call_tool("get_profile", {"include_all": True})).structured_content[
            "facts"
        ]
        assert {fact["key"] for fact in facts} == {
            "identity.name",
            "health.resting_hr",
            "preference.salary",
            "fitness.long_run",
        }
        hits = (await session.call_tool("recall", {"query": "knee"})).structured_content["hits"]
        assert hits and hits[0]["title"] == "Left knee niggle"
        md = (await session.read_resource("lifemem://profile")).contents[0].text
        assert "health.resting_hr" in md and "preference.salary" in md

    _with_mcp_session(home_dir, {ENV_EXPOSE: "all"}, opt_in)


def test_mcp_refuses_secret_via_tool_and_invalid_policy_is_an_error(tmp_path):
    home_dir = tmp_path / "mcp-secret-home"

    async def refuse(session: ClientSession) -> None:
        result = await session.call_tool(
            "remember", {"key": "account.token", "value": SECRETS[0][1]}
        )
        assert result.structured_content["ok"] is False
        assert result.structured_content["error"]["code"] == "secret_detected"
        note = await session.call_tool(
            "add_note", {"title": "Keys", "body": "AWS " + SECRETS[3][1]}
        )
        assert note.structured_content["error"]["code"] == "secret_detected"
        profile = await session.call_tool("get_profile", {"include_all": True})
        assert profile.structured_content["count"] == 0

    _with_mcp_session(home_dir, None, refuse)

    async def broken_policy(session: ClientSession) -> None:
        result = await session.call_tool("get_profile", {})
        assert result.structured_content["ok"] is False
        assert result.structured_content["error"]["code"] == "invalid_argument"

    _with_mcp_session(home_dir, {ENV_EXPOSE: "bogus"}, broken_policy)


def test_mcp_instructions_mention_privacy_and_secrets(tmp_path):
    home_dir = tmp_path / "mcp-instructions-home"
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "lifemem.mcp_server"],
        env={**os.environ, "LIFEMEM_HOME": str(home_dir)},
    )

    async def read_instructions() -> str:
        async with (
            stdio_client(params) as (read, write),
            ClientSession(read, write) as session,
        ):
            init = await session.initialize()
            return init.instructions or ""

    text = asyncio.run(read_instructions())
    assert "withheld by the user's privacy settings" in text
    assert "never guess or reconstruct withheld details" in text
    assert "Lifemem refuses to store credentials" in text
