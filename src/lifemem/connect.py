"""Register Lifemem with MCP clients and add the global instruction snippet."""

from __future__ import annotations

import json
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

CLIENT_NAMES = ("opencode", "claude-desktop", "claude-code", "codex", "cursor")
SERVER_LAUNCH = ["uvx", "lifemem", "serve"]

INSTRUCTION_BEGIN = "<!-- lifemem:start -->"
INSTRUCTION_END = "<!-- lifemem:end -->"
INSTRUCTION_BLOCK = (
    f"{INSTRUCTION_BEGIN}\n"
    "## Lifemem (personal memory)\n\n"
    "You have Lifemem MCP tools for my persistent personal memory. At the start of any "
    "conversation about me, my goals, work, health or plans, call the Lifemem `get_profile` "
    "tool first. When I tell you a durable fact, preference, goal or event, save it with "
    "`remember` or `log_event`; before answering from my history, call `recall` and cite "
    "what you used.\n"
    f"{INSTRUCTION_END}"
)

SERVER_ENTRY_JSON = {"command": "uvx", "args": ["lifemem", "serve"]}
CODEX_BLOCK = '[mcp_servers.lifemem]\ncommand = "uvx"\nargs = ["lifemem", "serve"]\n'


def _home(home: str | Path | None = None) -> Path:
    return Path(home).expanduser() if home is not None else Path.home()


def claude_desktop_config_path(home: str | Path | None = None, platform: str | None = None) -> Path:
    base = _home(home)
    system = platform or sys.platform
    if system == "darwin":
        return base / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    if system.startswith("win"):
        return base / "AppData" / "Roaming" / "Claude" / "claude_desktop_config.json"
    return base / ".config" / "Claude" / "claude_desktop_config.json"


def cursor_config_path(home: str | Path | None = None) -> Path:
    return _home(home) / ".cursor" / "mcp.json"


def codex_config_path(home: str | Path | None = None) -> Path:
    return _home(home) / ".codex" / "config.toml"


def config_path(client: str, home: str | Path | None = None) -> Path | None:
    if client == "claude-desktop":
        return claude_desktop_config_path(home)
    if client == "cursor":
        return cursor_config_path(home)
    if client == "codex":
        return codex_config_path(home)
    return None


def instructions_path(
    client: str, home: str | Path | None = None, *, project: bool = False
) -> Path | None:
    """Global (or project) instruction file for clients that read one."""
    base = _home(home)
    workspace = Path.cwd()
    if client == "opencode":
        return (workspace if project else base / ".config" / "opencode") / "AGENTS.md"
    if client == "claude-code":
        return (workspace / "CLAUDE.md") if project else base / ".claude" / "CLAUDE.md"
    if client == "codex":
        return (workspace if project else base / ".codex") / "AGENTS.md"
    return None


def server_command(client: str, *, project: bool = False) -> list[str] | None:
    """CLI command that registers the server for clients that ship a manager CLI."""
    if client == "opencode":
        scope = [] if project else ["--global"]
        return ["opencode", "mcp", "add", "lifemem", *scope, "--", *SERVER_LAUNCH]
    if client == "claude-code":
        scope = "project" if project else "user"
        return ["claude", "mcp", "add", "--scope", scope, "lifemem", "--", *SERVER_LAUNCH]
    return None


def snippet(client: str, *, project: bool = False) -> str:
    """Config snippet or command for a client, for --print or manual setup."""
    if client in ("claude-desktop", "cursor"):
        return json.dumps({"mcpServers": {"lifemem": SERVER_ENTRY_JSON}}, indent=2)
    if client == "codex":
        return CODEX_BLOCK.rstrip("\n")
    command = server_command(client, project=project)
    if command is None:
        raise ValueError(f"unknown client: {client}")
    return " ".join(shlex.quote(part) for part in command)


def detect_clients(home: str | Path | None = None) -> list[str]:
    base = _home(home)
    found: list[str] = []
    if shutil.which("opencode") or (base / ".config" / "opencode").exists():
        found.append("opencode")
    if claude_desktop_config_path(base).exists():
        found.append("claude-desktop")
    if shutil.which("claude") or (base / ".claude").exists():
        found.append("claude-code")
    if shutil.which("codex") or (base / ".codex").exists():
        found.append("codex")
    if shutil.which("cursor") or (base / ".cursor").exists():
        found.append("cursor")
    return found


def add_instruction_block(path: Path) -> str:
    """Add or update the Lifemem block in an instruction file. Returns added/updated/unchanged."""
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    if INSTRUCTION_BEGIN in existing and INSTRUCTION_END in existing:
        start = existing.index(INSTRUCTION_BEGIN)
        end = existing.index(INSTRUCTION_END) + len(INSTRUCTION_END)
        updated = existing[:start] + INSTRUCTION_BLOCK + existing[end:]
        action = "unchanged" if updated == existing else "updated"
    elif existing.strip():
        updated = existing.rstrip() + "\n\n" + INSTRUCTION_BLOCK + "\n"
        action = "added"
    else:
        updated = INSTRUCTION_BLOCK + "\n"
        action = "added"
    if action != "unchanged":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(updated, encoding="utf-8")
    return action


def _merge_json_config(path: Path, entry: dict[str, object]) -> None:
    data: dict[str, object] = {}
    if path.exists():
        text = path.read_text(encoding="utf-8")
        if text.strip():
            data = json.loads(text)
            if not isinstance(data, dict):
                raise ValueError(f"{path} does not contain a JSON object")
        backup = path.with_name(path.name + ".bak")
        if not backup.exists():
            shutil.copy2(path, backup)
    servers = data.get("mcpServers")
    if not isinstance(servers, dict):
        servers = {}
        data["mcpServers"] = servers
    servers["lifemem"] = entry
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _set_toml_block(path: Path, block: str) -> str:
    """Insert or replace a TOML table block. Returns added/updated/unchanged."""
    header = block.splitlines()[0].strip()
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    lines = existing.splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines) if line.strip() == header), None)
    if start is None:
        prefix = existing.rstrip() + "\n\n" if existing.strip() else ""
        updated = prefix + block
        action = "added"
    else:
        end = len(lines)
        for i in range(start + 1, len(lines)):
            if lines[i].lstrip().startswith("["):
                end = i
                break
        owned = lines[start:end]
        while owned and owned[-1].strip() == "":
            owned.pop()
        replacement = block.splitlines(keepends=True)
        updated = "".join(lines[:start] + replacement + lines[start + len(owned) :])
        if not updated.endswith("\n"):
            updated += "\n"
        action = "unchanged" if updated == existing else "updated"
    if action != "unchanged":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(updated, encoding="utf-8")
    return action


@dataclass
class ConnectResult:
    client: str
    action: str  # registered | printed | updated | unchanged | error
    message: str
    command: list[str] | None = None
    path: Path | None = None
    instruction_action: str | None = None
    instruction_text: str | None = None

    @property
    def ok(self) -> bool:
        return self.action != "error"


def connect_client(
    client: str,
    *,
    home: str | Path | None = None,
    apply: bool = True,
    instructions: bool = False,
    project: bool = False,
) -> ConnectResult:
    """Connect one client: register the server and optionally add the instruction block."""
    if client not in CLIENT_NAMES:
        raise ValueError(f"unknown client {client!r}; choose from {', '.join(CLIENT_NAMES)}")

    result: ConnectResult
    if client in ("opencode", "claude-code"):
        command = server_command(client, project=project)
        assert command is not None
        if apply and shutil.which(command[0]):
            try:
                completed = subprocess.run(command, capture_output=True, text=True, timeout=60)
            except (OSError, subprocess.SubprocessError) as exc:
                result = ConnectResult(
                    client, "error", f"{command[0]} failed: {exc}", command=command
                )
            else:
                if completed.returncode == 0:
                    result = ConnectResult(
                        client, "registered", f"registered via `{command[0]}` CLI", command=command
                    )
                else:
                    detail = (completed.stderr or completed.stdout or "").strip()[-300:]
                    result = ConnectResult(
                        client,
                        "error",
                        f"`{shlex.join(command)}` exited {completed.returncode}: {detail}",
                        command=command,
                    )
        else:
            result = ConnectResult(
                client, "printed", "run this command to register Lifemem", command=command
            )
    else:
        target = config_path(client, home)
        assert target is not None
        if not apply:
            result = ConnectResult(
                client,
                "printed",
                f"add this to {target} (or re-run without --print to write it)",
                path=target,
            )
        else:
            try:
                if client == "codex":
                    action = _set_toml_block(target, CODEX_BLOCK)
                    result = ConnectResult(
                        client, action, f"{action} [mcp_servers.lifemem] in {target}", path=target
                    )
                else:
                    _merge_json_config(target, SERVER_ENTRY_JSON)
                    result = ConnectResult(
                        client, "registered", f"registered in {target}", path=target
                    )
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                result = ConnectResult(
                    client, "error", f"could not update {target}: {exc}", path=target
                )

    if instructions:
        target = instructions_path(client, home, project=project)
        if target is not None:
            try:
                result.instruction_action = add_instruction_block(target)
                result.message += f"; instructions {result.instruction_action} in {target}"
            except OSError as exc:
                result.action = "error"
                result.message += f"; could not write instructions to {target}: {exc}"
        else:
            result.instruction_text = INSTRUCTION_BLOCK
            result.message += (
                "; this client has no global instruction file — paste the Lifemem block into "
                "its custom instructions"
            )
    return result


def registration_status(client: str, home: str | Path | None = None) -> str:
    """Best-effort check of whether the server is configured for a client."""
    target = config_path(client, home)
    if target is None:
        return "managed by client CLI"
    if not target.exists():
        return "not configured"
    try:
        text = target.read_text(encoding="utf-8")
    except OSError:
        return "unreadable"
    if client == "codex":
        return "configured" if "[mcp_servers.lifemem]" in text else "not configured"
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return "invalid JSON"
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    return "configured" if isinstance(servers, dict) and "lifemem" in servers else "not configured"
