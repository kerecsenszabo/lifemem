"""Client registration and instruction-block writers."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

from lifemem.connect import (
    CLIENT_NAMES,
    CODEX_BLOCK,
    INSTRUCTION_BEGIN,
    INSTRUCTION_END,
    add_instruction_block,
    claude_desktop_config_path,
    codex_config_path,
    connect_client,
    cursor_config_path,
    detect_clients,
    registration_status,
    server_command,
    snippet,
)


def _fake_cli(tmp_path, monkeypatch, name: str) -> Path:
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    args_file = tmp_path / "args.txt"
    script = bindir / name
    script.write_text(
        '#!/bin/sh\nprintf \'%s\\n\' "$@" > "$LIFEMEM_ARGS_FILE"\nexit 0\n', encoding="utf-8"
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bindir}:/usr/bin:/bin")
    monkeypatch.setenv("LIFEMEM_ARGS_FILE", str(args_file))
    return args_file


def test_claude_desktop_merge_preserves_existing_config_and_backs_up(tmp_path, sandbox_home):
    config = claude_desktop_config_path(sandbox_home)
    config.parent.mkdir(parents=True)
    original = {"mcpServers": {"other": {"command": "x"}}, "theme": "dark"}
    config.write_text(json.dumps(original), encoding="utf-8")

    result = connect_client("claude-desktop", home=sandbox_home)
    assert result.ok and result.action == "registered"
    data = json.loads(config.read_text(encoding="utf-8"))
    assert data["theme"] == "dark"
    assert data["mcpServers"]["other"] == {"command": "x"}
    assert data["mcpServers"]["lifemem"] == {"command": "uvx", "args": ["lifemem", "serve"]}
    backup = config.with_name(config.name + ".bak")
    assert backup.exists()
    assert json.loads(backup.read_text(encoding="utf-8")) == original

    again = connect_client("claude-desktop", home=sandbox_home)
    assert again.ok
    assert json.loads(config.read_text(encoding="utf-8")) == data
    assert json.loads(backup.read_text(encoding="utf-8")) == original
    assert registration_status("claude-desktop", sandbox_home) == "configured"


def test_cursor_creates_config(sandbox_home):
    result = connect_client("cursor", home=sandbox_home)
    assert result.action == "registered"
    config = cursor_config_path(sandbox_home)
    assert (
        json.loads(config.read_text(encoding="utf-8"))["mcpServers"]["lifemem"]["command"] == "uvx"
    )
    assert registration_status("cursor", sandbox_home) == "configured"


def test_invalid_json_is_not_overwritten(sandbox_home):
    config = cursor_config_path(sandbox_home)
    config.parent.mkdir(parents=True)
    config.write_text("{not json", encoding="utf-8")
    result = connect_client("cursor", home=sandbox_home)
    assert result.action == "error"
    assert not result.ok
    assert config.read_text(encoding="utf-8") == "{not json"
    assert registration_status("cursor", sandbox_home) == "invalid JSON"


def test_codex_toml_block_is_added_replaced_and_idempotent(sandbox_home):
    config = codex_config_path(sandbox_home)
    config.parent.mkdir(parents=True)
    config.write_text('[model]\nname = "gpt-5"\n', encoding="utf-8")

    first = connect_client("codex", home=sandbox_home)
    assert first.action == "added"
    text = config.read_text(encoding="utf-8")
    assert '[model]\nname = "gpt-5"' in text
    assert "[mcp_servers.lifemem]" in text
    assert registration_status("codex", sandbox_home) == "configured"

    second = connect_client("codex", home=sandbox_home)
    assert second.action == "unchanged"

    config.write_text(
        text.replace('args = ["lifemem", "serve"]', 'args = ["old"]') + "\n[other]\nx = 1\n",
        encoding="utf-8",
    )
    third = connect_client("codex", home=sandbox_home)
    assert third.action == "updated"
    updated = config.read_text(encoding="utf-8")
    assert updated.count("[mcp_servers.lifemem]") == 1
    assert 'args = ["lifemem", "serve"]' in updated
    assert "[other]\nx = 1" in updated
    assert CODEX_BLOCK.strip() in updated


def test_print_mode_changes_nothing(sandbox_home):
    result = connect_client("claude-desktop", home=sandbox_home, apply=False)
    assert result.action == "printed"
    assert not claude_desktop_config_path(sandbox_home).exists()
    assert result.path == claude_desktop_config_path(sandbox_home)
    assert json.loads(snippet("claude-desktop"))["mcpServers"]["lifemem"]["args"] == [
        "lifemem",
        "serve",
    ]


def test_server_commands_and_snippets():
    assert server_command("opencode") == [
        "opencode",
        "mcp",
        "add",
        "lifemem",
        "--global",
        "--",
        "uvx",
        "lifemem",
        "serve",
    ]
    assert server_command("opencode", project=True) == [
        "opencode",
        "mcp",
        "add",
        "lifemem",
        "--",
        "uvx",
        "lifemem",
        "serve",
    ]
    assert server_command("claude-code") == [
        "claude",
        "mcp",
        "add",
        "--scope",
        "user",
        "lifemem",
        "--",
        "uvx",
        "lifemem",
        "serve",
    ]
    assert server_command("claude-code", project=True)[3:5] == ["--scope", "project"]
    assert server_command("codex") is None
    assert snippet("opencode") == "opencode mcp add lifemem --global -- uvx lifemem serve"
    assert "[mcp_servers.lifemem]" in snippet("codex")
    assert json.loads(snippet("cursor")) == {
        "mcpServers": {"lifemem": {"command": "uvx", "args": ["lifemem", "serve"]}}
    }


def test_instruction_block_is_added_once_and_updated(tmp_path):
    path = tmp_path / "config" / "AGENTS.md"
    path.parent.mkdir(parents=True)
    path.write_text("# My rules\n\n- Be concise.\n", encoding="utf-8")

    assert add_instruction_block(path) == "added"
    text = path.read_text(encoding="utf-8")
    assert text.startswith("# My rules\n\n- Be concise.\n")
    assert text.count(INSTRUCTION_BEGIN) == 1 and text.count(INSTRUCTION_END) == 1
    assert "get_profile" in text

    assert add_instruction_block(path) == "unchanged"
    path.write_text(
        text.replace("call the Lifemem `get_profile` tool first", "OUTDATED"), encoding="utf-8"
    )
    assert add_instruction_block(path) == "updated"
    assert "OUTDATED" not in path.read_text(encoding="utf-8")


def test_connect_with_instructions_for_opencode_uses_global_agents_md(
    sandbox_home, tmp_path, monkeypatch
):
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    result = connect_client("opencode", home=sandbox_home, apply=False, instructions=True)
    assert result.action == "printed"
    assert result.command == [
        "opencode",
        "mcp",
        "add",
        "lifemem",
        "--global",
        "--",
        "uvx",
        "lifemem",
        "serve",
    ]
    agents = sandbox_home / ".config" / "opencode" / "AGENTS.md"
    assert result.instruction_action == "added"
    assert INSTRUCTION_BEGIN in agents.read_text(encoding="utf-8")

    claude_code = connect_client("claude-code", home=sandbox_home, apply=False, instructions=True)
    assert claude_code.instruction_action == "added"
    assert INSTRUCTION_BEGIN in (sandbox_home / ".claude" / "CLAUDE.md").read_text(encoding="utf-8")


def test_claude_desktop_instructions_are_returned_as_text(sandbox_home):
    result = connect_client("claude-desktop", home=sandbox_home, apply=False, instructions=True)
    assert result.instruction_text is not None
    assert "custom instructions" in result.message


def test_opencode_and_claude_code_cli_commands_are_invoked(tmp_path, sandbox_home, monkeypatch):
    args_file = _fake_cli(tmp_path, monkeypatch, "opencode")
    result = connect_client("opencode", home=sandbox_home)
    assert result.action == "registered"
    assert args_file.read_text(encoding="utf-8").splitlines() == [
        "mcp",
        "add",
        "lifemem",
        "--global",
        "--",
        "uvx",
        "lifemem",
        "serve",
    ]

    args_file = _fake_cli(tmp_path, monkeypatch, "claude")
    project = connect_client("claude-code", home=sandbox_home, project=True)
    assert project.action == "registered"
    assert args_file.read_text(encoding="utf-8").splitlines() == [
        "mcp",
        "add",
        "--scope",
        "project",
        "lifemem",
        "--",
        "uvx",
        "lifemem",
        "serve",
    ]


def test_failing_client_cli_is_reported(tmp_path, sandbox_home, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    script = bindir / "opencode"
    script.write_text("#!/bin/sh\necho boom >&2\nexit 2\n", encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:/usr/bin:/bin")
    result = connect_client("opencode", home=sandbox_home)
    assert result.action == "error"
    assert "boom" in result.message
    assert result.command is not None


def test_detect_clients_uses_binaries_and_config_dirs(sandbox_home, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    assert detect_clients(sandbox_home) == []
    (sandbox_home / ".config" / "opencode").mkdir(parents=True)
    (sandbox_home / ".codex").mkdir()
    cursor_config_path(sandbox_home).parent.mkdir(parents=True)
    assert detect_clients(sandbox_home) == ["opencode", "codex", "cursor"]
    assert set(CLIENT_NAMES) == {"opencode", "claude-desktop", "claude-code", "codex", "cursor"}
    assert os.sep in str(cursor_config_path(sandbox_home))
