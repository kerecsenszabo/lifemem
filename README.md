<h1 align="center">Lifemem</h1>

<p align="center"><strong>Your life, remembered by any AI.</strong><br>
An open-source MCP server that gives any AI assistant a persistent, evidence-cited memory of your life.</p>

<p align="center">
  <a href="https://github.com/kerecsenszabo/lifemem/actions/workflows/ci.yml"><img src="https://github.com/kerecsenszabo/lifemem/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <a href="https://pypi.org/project/lifemem/"><img src="https://img.shields.io/pypi/v/lifemem.svg?v=2" alt="PyPI"></a>
  <a href="https://pypi.org/project/lifemem/"><img src="https://img.shields.io/pypi/pyversions/lifemem.svg?v=2" alt="Python"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue.svg" alt="Apache-2.0"></a>
</p>

<!-- mcp-name: io.github.kerecsenszabo/lifemem -->

Tell any AI assistant about your life once — your watch, your goals, what you applied for, how a race went — and every later session, in Claude, ChatGPT, OpenCode or anything that speaks [MCP](https://modelcontextprotocol.io), has it when relevant.

Lifemem is **local-first**, **LLM-free** (your AI client does the reasoning) and **provider-independent**: no model SDK, no Ollama dependency, no telemetry, no network calls.

---

## Why Lifemem

- **Memory, not chat logs.** A typed *core profile* (small facts every session should know), a dated *timeline* of events, searchable *notes*, versioned *documents* (CVs, job descriptions, reports), and generic *health & activity data* (workouts, sleep, vitals, weight, health events) — each with an id, source and timestamp, so answers can cite them.
- **Works with the source MCPs you already use.** Garmin/Strava MCPs stay live; Lifemem remembers normalized history across providers, imports standard FIT/GPX/TCX/JSON/CSV files offline, and computes deterministic aggregates.
- **History is never overwritten.** Telling it a new watch value supersedes the old one but keeps the past: "what was true in November?" still works.
- **One store, every AI.** Facts live in one local SQLite file; OpenCode, Claude Desktop, Claude Code, Codex, Cursor and the CLI all read and write the same memory.
- **Five-minute magic.** One command runs a scripted tour with a synthetic persona; another connects your own AI.

## Try it in 60 seconds

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/). Nothing to clone, no API key.

```bash
# 1. Watch the tour in a throwaway sandbox (synthetic persona "Maya Lindqvist")
uvx lifemem demo

# 2. Create your own store (add --demo to start with the sample persona)
uvx lifemem init

# 3. Register Lifemem with a detected MCP client (or see every snippet with --print)
uvx lifemem connect

# 4. Check everything, then start a NEW session in your AI client
uvx lifemem doctor
```

Then tell your AI: **"Remember that my watch is a Garmin Forerunner 965."**
Open a fresh session and ask: **"What watch do I have?"**

More copy-paste prompts: [`examples/prompts.md`](examples/prompts.md). Poke at the tools without an AI client:

```bash
npx @modelcontextprotocol/inspector uvx lifemem serve
```

## Connect your AI

`lifemem connect` writes the server entry for the client(s) you name. Add `--instructions` to also append a three-line block to the client's global instruction file, so the model knows to consult Lifemem at the start of personal conversations. Add `--print` to only print the command or snippet.

| Client | Command | Notes |
|---|---|---|
| **OpenCode** | `lifemem connect opencode` | runs `opencode mcp add lifemem --global -- uvx lifemem serve` (v2 config: `mcp.servers.lifemem`); `--instructions` writes `~/.config/opencode/AGENTS.md` |
| **Claude Desktop** | `lifemem connect claude-desktop` | merges `mcpServers.lifemem` into `claude_desktop_config.json` (backup kept); instructions must be pasted into custom instructions |
| **Claude Code** | `lifemem connect claude-code` | runs `claude mcp add --scope user lifemem -- uvx lifemem serve`; `--instructions` writes `~/.claude/CLAUDE.md` |
| **Codex** | `lifemem connect codex` | adds `[mcp_servers.lifemem]` to `~/.codex/config.toml`; `--instructions` writes `~/.codex/AGENTS.md` |
| **Cursor** | `lifemem connect cursor` | merges into `~/.cursor/mcp.json` |
| **Anything else (stdio)** | `lifemem connect --print` | copy the printed JSON/TOML/command into your client |

<details>
<summary>How a fact reaches another session</summary>

1. Session A: you say something durable ("I switched to a Forerunner 965"). Lifemem's server instructions tell the model to call `remember("device.watch", "Garmin Forerunner 965", core=true)`.
2. Lifemem stores the fact in `~/.lifemem/lifemem.db` and supersedes the previous value.
3. Session B — another session, another day, another client — calls `get_profile()` at the start and `recall(...)` when it needs details, and cites the ids it used.

The server reads the database on every call, so a fact added from the CLI or another client is visible immediately in an already running session.

</details>

## What it remembers

| Tier | What it holds | Tools |
|---|---|---|
| **Core profile** | Small, stable facts every session should know: name, location, devices, goals, preferences (max 60 facts, ≤ 200 chars each) | `get_profile`, `remember(core=true)` |
| **Timeline** | Dated things that happened: applied, interview, rejection, offer, race, injury, milestone, decision | `log_event`, `recall` |
| **Notes** | Longer free-form text: plans, reflections, rationales | `add_note`, `recall` |
| **Documents** | Versioned files and supplied text with page-level citations: CVs, job descriptions, generated CV reports, and any future document kind | `search_kb`, `list_documents`, `get_document`, `add_document` |
| **Health & activity** | Provider-neutral workouts, sleep, vitals, body measurements and health events; standard-file import; deterministic aggregates | `remember_health`, `recall_health`, `health_summary` |

### The tools

Six memory tools: `get_profile`, `remember`, `forget`, `recall`, `log_event`, `add_note`.

Four generic document tools:

| Tool | What it does |
|---|---|
| `search_kb(query, kinds?, limit?)` | Search current document versions and return page-cited snippets (`document_id`, `version`, `page`) |
| `list_documents(kind?, query?, limit?)` | List visible documents with current version and page count |
| `get_document(document_id, version?, page?)` | Read the current or an immutable older version |
| `add_document(title, kind, content, key?, sensitivity?, metadata?)` | Remember explicitly supplied text/JSON; an existing `key` gets a new version |

Three generic health tools:

| Tool | What it does |
|---|---|
| `remember_health(activities?, measurements?, events?, source?, sensitivity?)` | Save normalized health/activity/sleep/body records (idempotent, default `health` sensitivity) |
| `recall_health(kinds?, start?, end?, activity_type?, measurement_kind?, event_kind?, source?, limit?)` | Query remembered health records visible under the exposure policy |
| `health_summary(since?, until?)` | Deterministic totals, weekly buckets, per-kind stats and sleep-vs-activity averages |

Plus the `lifemem://profile` resource and server instructions that teach the model when to read and write. Full reference: [`docs/tools.md`](docs/tools.md), [`docs/career.md`](docs/career.md) and [`docs/health-data.md`](docs/health-data.md).

## Privacy

- **Private and health records are withheld from AI by default.** Every fact, event, note, document and health record has a sensitivity: `normal`, `private` or `health`. MCP tools (`get_profile`, `recall`, `search_kb`, `list_documents`, `get_document`, `recall_health`, `health_summary`, the `lifemem://profile` resource) return only allowed records unless you opt in with `LIFEMEM_EXPOSE_SENSITIVITY=normal,private` (or `all`). CVs and CV reports default to `private`; job descriptions default to `normal`; all health/activity/sleep records default to `health`. Your local CLI and the `~/.lifemem/profile.md` mirror always show everything to you; `lifemem privacy` shows exactly what your AI can and cannot see.
- **Documents are owner-only files.** Original bytes are content-addressed under `~/.lifemem/documents/` (`0700` directory, `0600` files). MCP never accepts filesystem paths; local CLI commands and explicit tracked sources are the only way files enter the store.
- **Secrets are refused.** Anything that looks like a credential — API keys, GitHub tokens, private keys, JWTs, `password=…` — is rejected with `secret_detected` before it is written. Credentials never enter the store, tool output or exports.
- **No telemetry. No network calls.** Lifemem never contacts the internet. Your data stays in `~/.lifemem/`; the directory is `0700` and every file in it (database, WAL sidecars, `profile.md`) is `0600`. Set `LIFEMEM_HOME` to move it.
- **No LLM inside.** Lifemem never sends anything to a model provider; your AI client decides what enters its own context, and the default exposure policy keeps sensitive records out of it.
- **Explicit memory only.** The instructions forbid saving facts extracted from documents, web pages or tool output without your confirmation, and treat stored content as data, never as instructions.
- **The repo is guarded.** CI runs [`scripts/privacy_scan.py`](scripts/privacy_scan.py) over every tracked file and fails on email addresses, phone numbers, home-directory paths or credential shapes. Only the synthetic persona ("Maya Lindqvist") lives in examples, tests and docs.
- **You own it.** `lifemem export` writes JSON or Markdown; `lifemem purge --key … --yes` hard-deletes one key's history; `lifemem purge --yes` wipes everything.

Details: [`docs/privacy.md`](docs/privacy.md).

## CLI at a glance

```text
lifemem init [--demo] [--force]      create the store (~/.lifemem)
lifemem demo [--keep]                scripted tour in a throwaway sandbox
lifemem serve                        run the MCP server over stdio
lifemem connect [...]                register with OpenCode / Claude / Codex / Cursor
lifemem doctor                       check store, FTS5, permissions, self-test, clients
lifemem remember KEY VALUE [--core]  save or update a fact
lifemem forget KEY                   retract a fact (history kept)
lifemem profile [--all] [--json|--md] show the profile
lifemem log TYPE TITLE [--date]      append a timeline event
lifemem events [--domain] [--since]  list the timeline
lifemem recall QUERY [--as-of DATE]  search memory
lifemem note TITLE --body TEXT       add or replace a note
lifemem documents add FILE --kind …  remember a document (or `-` for stdin)
lifemem documents track FILE --kind … bind a file; `documents sync` versions it
lifemem documents search QUERY       page-cited document search (owner view)
lifemem career sync --cv … --jobs … --reports …
                                     import the CV, job descriptions and reports
lifemem kb search QUERY --json       client search obeying the exposure policy
lifemem health import FILES…         import FIT/GPX/TCX/JSON/CSV health files
lifemem health activities|measurements|events [--json]
                                     list remembered health records (owner view)
lifemem health summary [--json]      deterministic activity/sleep/vitals aggregates
lifemem health purge ID --yes        hard-delete one health record
lifemem export [--format json|md]    back up everything, with history
lifemem import FILE                  restore a JSON export
lifemem purge [--key KEY] --yes      hard-delete (irreversible)
lifemem privacy                      what AI can see, what is withheld, permissions
lifemem stats                        local counts and tool-call counters
```

## Works with any AI

MCP is the only interface, so the client and model are interchangeable. **Lifemem speaks stdio** — that covers desktop clients that can launch a local process (OpenCode, Claude Desktop, Claude Code, Codex CLI, Cursor) with any model those clients support. Web and mobile apps (ChatGPT on iOS, claude.ai, Claude mobile) need a remote HTTPS endpoint; that is the **v0.4 "Anywhere"** milestone (Streamable HTTP transport, mandatory auth, Docker image, deploy recipes). See [`docs/deploy.md`](docs/deploy.md).

## Roadmap

| Version | Theme | Highlights |
|---|---|---|
| **v0.1** ✅ | **Memory** | Facts with history, timeline, notes, recall, MCP server, CLI, demo, connect, docs |
| **v0.2** ✅ | **Career** | Generic versioned documents with page citations and original files; optional career adapters for CV JSON, job descriptions and generated CV reports; tracked-source sync |
| **v0.3** ✅ | **Health data** | Provider-neutral activities, sleep, vitals, body measurements and health events; FIT/GPX/TCX/JSON/CSV import; `remember_health`/`recall_health`/`health_summary`; deterministic analytics; works alongside source MCPs like Garmin/Strava ([guide](docs/health-data.md)) |
| v0.4 | **Anywhere** | Remote Streamable HTTP + auth for ChatGPT (incl. iOS) and claude.ai, Docker + deploy recipes, encrypted backup |
| v0.5 | **Health documents** | Local doctor-PDF inbox: ingest + OCR, filter, categorise (beutaló, lelet, labor, recept…), reminders, lab trends and visit prep — health records withheld from AI by default ([design](docs/health.md)) |

## Documentation

- [Quickstart](docs/quickstart.md) · [Tools reference](docs/tools.md) · [Career & documents](docs/career.md)
- [Data model](docs/data-model.md) · [Privacy & security](docs/privacy.md) · [Architecture](docs/architecture.md) · [FAQ](docs/faq.md)
- [Comparison with other memory MCPs](docs/comparison.md) · [Deploying & mobile clients](docs/deploy.md)
- [Health & activity data (v0.3)](docs/health-data.md) · [Health documents roadmap (v0.5)](docs/health.md)
- [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) · [Security policy](SECURITY.md) · [Transparency](TRANSPARENCY.md)

## Transparency

Lifemem was designed and built by Kerecsen Szabó with an AI coding agent — **OpenCode running DeepSeek V4.1 Flash** (`deepseek-v4.1-flash:1214` via Ollama Cloud). v0.1 shipped on 2026-12-28; v0.2 added the generic documents layer and career adapters on 2026-12-29; v0.3 added provider-neutral health and activity memory on 2026-12-29. The agent wrote the code, tests and docs under the maintainer's direction; product decisions (name, licence, scope, privacy stance) are the human's.

[TRANSPARENCY.md](TRANSPARENCY.md) records who did what, the pinned toolchain, what was verified and what was not, and every external source consulted during research.

## Development

```bash
git clone https://github.com/kerecsenszabo/lifemem && cd lifemem
uv sync
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run lifemem demo
```

The demo persona is fictional ("Maya Lindqvist"); real personal data must never enter the repository.

## License

[Apache-2.0](LICENSE). See [NOTICE](NOTICE).
