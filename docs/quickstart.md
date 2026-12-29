# Quickstart

## Requirements

- Python 3.12 or newer (uv installs one for you if needed)
- [uv](https://docs.astral.sh/uv/)
- Any MCP client for the AI part: OpenCode, Claude Desktop, Claude Code, Codex, Cursor, or another stdio MCP client
- No API key, no Ollama, no internet connection at runtime

## 1. See it work (no setup)

```bash
uvx lifemem demo
```

This runs a scripted tour in a throwaway sandbox with the synthetic persona **Maya Lindqvist**:

- **Session A** saves two facts (`device.watch`, `goal.running.race_day`).
- **Session B** — a fresh handle on the same store — calls `get_profile()` and sees them.
- `recall()` finds cited hits across facts, events and notes.
- A watch change shows superseding: the old value stays queryable with `recall(as_of=...)`.

`--keep` prints the sandbox path so you can inspect the database. Nothing in `~/.lifemem` is touched.

## 2. Create your store

```bash
uvx lifemem init            # empty store at ~/.lifemem
uvx lifemem init --demo     # or start with the sample persona
```

`~/.lifemem/` contains `lifemem.db` (SQLite, mode `0600`) and `profile.md` (generated mirror). Set `LIFEMEM_HOME` to use a different directory.

`lifemem init --force` erases existing Lifemem data in that directory first.

## 3. Connect your AI client

```bash
uvx lifemem connect                 # auto-detect clients on this machine
uvx lifemem connect opencode        # or name one or more explicitly
uvx lifemem connect --print         # print snippets for every client, change nothing
uvx lifemem connect claude-desktop --instructions
```

| Client | What `connect` does |
|---|---|
| OpenCode | runs `opencode mcp add lifemem --global -- uvx lifemem serve` if the `opencode` CLI is on PATH, otherwise prints it |
| Claude Code | runs `claude mcp add --scope user lifemem -- uvx lifemem serve` if available, otherwise prints it |
| Claude Desktop | merges `mcpServers.lifemem` into `claude_desktop_config.json` (a `.bak` of the original is kept) |
| Codex | adds or updates `[mcp_servers.lifemem]` in `~/.codex/config.toml` |
| Cursor | merges `mcpServers.lifemem` into `~/.cursor/mcp.json` |

`--instructions` also appends Lifemem's three-line instruction block (between `<!-- lifemem:start -->` and `<!-- lifemem:end -->`) to the client's global instruction file:

- OpenCode: `~/.config/opencode/AGENTS.md`
- Claude Code: `~/.claude/CLAUDE.md`
- Codex: `~/.codex/AGENTS.md`

Claude Desktop and Cursor have no global instruction file; `connect` prints the block to paste into custom instructions.

`--project` switches OpenCode / Claude Code / Codex to project scope (workspace `AGENTS.md` / `CLAUDE.md`).

## 4. Check everything

```bash
uvx lifemem doctor
```

`doctor` checks Python, SQLite FTS5, the data directory and its permissions, database integrity, runs a live remember → get_profile → recall → forget self-test in a temporary sandbox, and reports detected clients with their registration status.

## 5. Talk to your AI

Start a **new** session in the connected client (so the server entry and instructions are picked up) and try:

- "What do you know about me?"
- "Remember that my watch is a Garmin Forerunner 965."
- "Log that I applied to Acme for Senior AI Engineer today."

Then open **another** new session and ask "What watch do I have?" — it should answer with the fact id it used.

More prompts: [`examples/prompts.md`](../examples/prompts.md).

## Privacy controls

```bash
# mark a sensitive fact: stored and visible to you, withheld from AI tools by default
lifemem remember health.resting_hr 52 --domain health --core --sensitivity health
lifemem note "Therapy notes" --body "Private reflection." --sensitivity private

# see what your AI can and cannot see
lifemem privacy

# opt your AI client in to private records (set it in the MCP server's environment, then restart the client)
LIFEMEM_EXPOSE_SENSITIVITY=normal,private uvx lifemem serve
```

- Default policy: AI tools receive only `normal` records (`private` and `health` are withheld). Your local CLI and `~/.lifemem/profile.md` always show everything to you.
- Anything that looks like a credential (API keys, tokens, private keys, JWTs, `password=…`) is refused with `secret_detected` before it is written.
- `lifemem doctor` includes the active privacy policy. Full details: [privacy.md](privacy.md).

## What happens under the hood

1. The client launches `uvx lifemem serve` (stdio) and reads the server's `instructions` + tool descriptions. OpenCode puts the instructions in the system prompt under `<mcp_instructions>`; other clients pass them to the model as well.
2. At the start of a personal conversation, the model calls `get_profile()` — a handful of core facts.
3. When you state something durable, it calls `remember()` / `log_event()` / `add_note()`.
4. Before answering from your history, it calls `recall()` and cites the ids.
5. Every tool call opens the database from `LIFEMEM_HOME` fresh, so CLI writes are visible to open sessions immediately.

## Using Lifemem from the shell

```bash
lifemem remember device.watch "Garmin Forerunner 965" --domain fitness --core
lifemem remember goal.races.count 3 --domain goal --json
lifemem profile
lifemem profile --all
lifemem recall "Forerunner"
lifemem recall "watch" --as-of 2026-12-01
lifemem log applied "Applied to Acme — Senior AI Engineer" --date 2026-12-28 --domain career --details '{"company": "Acme"}'
lifemem events --since 2026-12-01
lifemem note "Taper plan" --body "Three easy runs in race week." --domain fitness --tags running,plan
lifemem health import activity.fit sleep.csv      # offline FIT/GPX/TCX/JSON/CSV import
lifemem health activities --since 2026-12-01
lifemem health measurements --kind sleep_duration_min
lifemem health summary --json
lifemem forget device.watch
lifemem export -o backup.json
lifemem import backup.json
lifemem purge --key device.watch --yes
lifemem privacy
lifemem stats
```

Health/activity/sleep records default to `health` sensitivity and are withheld from AI tools until you add `health` (or `all`) to `LIFEMEM_EXPOSE_SENSITIVITY`. See [health-data.md](health-data.md).

## Troubleshooting

- **The model doesn't call `get_profile()`** — re-run `lifemem connect <client> --instructions`, start a fresh session, or nudge it: "Use the Lifemem `get_profile` tool first." Check the client actually loaded the server (`lifemem doctor`).
- **A tool returns `{"ok": false, "error": {...}}`** — the message explains what to fix (for example `invalid_key`, `core_limit`, `not_found`). Nothing is half-written: each write runs in a transaction.
- **`opencode` / `claude` CLI not found** — `connect` prints the exact command to run yourself.
- **Existing config was invalid JSON** — `connect` refuses to overwrite it and reports the file; fix the JSON and re-run.
- **Reset everything** — `lifemem purge --yes` clears the store, `lifemem init --force` recreates it.
