# Architecture

Lifemem is deliberately small: one service layer over SQLite, two thin adapters (CLI and MCP). The same core is meant to be reused by future adapters (HTTP transport in v0.4, health documents in v0.5, arbitrary source MCPs via the health tools).

```
CLI (typer + rich)        MCP server (mcp SDK, stdio)        future: HTTP, ai-job-assistant
        \                          |                                    /
         \--------------->  memory.py  (service API)  <---------------/
                                   |
                         store.py  (SQLite + FTS5, migrations)
                                   |
                    ~/.lifemem/lifemem.db   +   profile.md (generated mirror)
```

## Modules (`src/lifemem/`)

| Module | Responsibility |
|---|---|
| `config.py` | Data directory resolution (`LIFEMEM_HOME` → `~/.lifemem`), paths, permissions, version lookup |
| `models.py` | Validation rules (keys, values, dates, limits), `LifememError(code, message)`, ID generation, JSON encoding |
| `store.py` | SQLite connection, schema v3, `user_version` migrations, memory and document FTS5 triggers, health tables, counter helper |
| `memory.py` | The memory service API: `get_profile`, `remember`, `forget`, `recall`, `log_event`, `add_note`, plus `list_*`, `export_data`, `import_data`, `purge`, `counts`, `stats_snapshot`, `render_profile_md`. No MCP or CLI imports |
| `documents.py` | Generic document service: stable documents, immutable versions, page rendering, owner-only original blobs, tracked file sources, page-cited search, export/import/purge. No MCP or CLI imports |
| `health.py` | Generic health/activity service: provider-neutral activities, measurements and health events; idempotent writes, exposure-filtered recall, deterministic summaries, export/import/purge. No MCP or CLI imports |
| `health_import.py` | Pure-Python parsers for FIT (binary activity files, CRC-checked), GPX, TCX, generic JSON and CSV/TSV. No database or network access |
| `mcp_server.py` | `MCPServer` instance named `lifemem`: instructions, thirteen tools (six memory, four document, three health) with docstrings and annotations, `lifemem://profile` resource, stdio runner |
| `cli.py` | Typer app: setup, memory commands, data commands |
| `connect.py` | Client detection, config writers (JSON merge, TOML block), CLI-driven registration, instruction-file block |
| `demo.py` | Synthetic persona ("Maya Lindqvist"), seeding, scripted two-session tour, sandbox cleanup |
| `export.py` | Markdown export rendering |

## Key design decisions

**SQLite + FTS5 only.** One file, stdlib driver, zero network, instant startup, no embedding model to download or keep warm. FTS5 with the porter tokenizer handles the "what did I say about X" queries that dominate personal memory, with a substring fallback. Semantic search is a v0.4 option behind an interface, not a dependency.

**Core API separate from transports.** `memory.py` returns plain dicts and raises `LifememError`. The MCP tools are one-line wrappers that translate `LifememError` into `{"ok": false, "error": {...}}`; the CLI prints rich output. A future HTTP transport or the `ai-job-assistant` integration imports `Memory` directly instead of duplicating rules.

**Fresh connection per MCP call.** Each tool call opens the database from `LIFEMEM_HOME`, performs one transaction and closes it. This makes writes from the CLI, another client or another session visible immediately without restarting anything, and avoids stale in-process state. SQLite WAL mode plus `busy_timeout=5000` handles concurrent writers.

**Supersede, never overwrite.** A fact's full history is rows. The partial unique index `facts_one_active ON facts(key) WHERE status = 'active'` guarantees one current value per key at the database level. `as_of` queries become a plain range predicate on `valid_from`/`valid_to`.

**Triggers keep FTS in sync.** Insert/update/delete triggers on the three content tables mirror rows into `search_fts` in the same transaction, so the index can never drift from the data, and hard deletes (purge) automatically clean it.

**Documents are generic and versioned.** A document is a stable record; each change is an immutable version with its own pages and original file. Citations pin document id + version + page. Career is just conventions over kinds and metadata, not a separate jobs/applications schema. Tracked local files are an owner-CLI concern and are sync-driven, not watched by the MCP server.

**Health data is generic and source-agnostic.** Activities, measurements and health events are provider-neutral tables with open `type`/`kind` vocabularies; FIT/GPX/TCX/JSON/CSV import is local-only, and source MCP servers (Garmin, Strava…) stay responsible for live access and credentials. Lifemem is the durable cross-provider memory and computes arithmetic over whatever is stored, with `health` sensitivity by default.

**Small tool surface.** Thirteen tools (six memory, four document, three health) keep the model's tool-selection problem easy and context cost low. `get_profile` is deliberately tiny (core facts only, hard limits of 60 facts × 200 chars) so calling it every session is cheap. Writing facts is explicit; the instructions tell the model exactly when to call which tool.

**No LLM inside.** Provider independence is structural: switching from one model or client to another changes nothing on the Lifemem side.

## Data flow: a fact across sessions

```
Session A (OpenCode, model X)              Session B (Claude Desktop, model Y)
  user: "my watch is a Forerunner 965"       user: "how should I taper?"
  -> remember("device.watch", ...)           -> get_profile()  (reads core facts)
        |                                         -> recall("taper")
        v                                              |
  memory.remember()  --tx-->  facts + FTS triggers     v
        |                    facts row (active)   memory.recall()  --FTS-->  hits with ids
        v                    old row superseded          |
  profile.md regenerated                          model answers, citing ids
```

## Transport roadmap

- **v0.1** stdio (`lifemem serve`) — desktop clients spawn the process.
- **v0.4** Streamable HTTP (`serve --transport http`), mandatory auth for non-loopback binds, remote sensitivity filtering, Docker image and deploy recipes so ChatGPT (incl. iOS) and claude.ai can reach a hosted instance.

## Testing

- Unit tests for every memory invariant and limit (`tests/test_memory.py`, `tests/test_store.py`), for document versions, citations, tracked sync, blobs and privacy (`tests/test_documents.py`), and for health records, dedup, exposure filtering, analytics, export/purge and FIT/GPX/TCX/JSON/CSV import (`tests/test_health.py`, `tests/test_health_import.py`).
- Contract tests over real stdio with the MCP SDK client: tool list, instructions, annotations, input schemas, round-trips across server processes, live CLI writes, error shapes, resource read (`tests/test_mcp.py`).
- CLI tests via Typer's `CliRunner` with an isolated `HOME` and `LIFEMEM_HOME` (`tests/test_cli.py`).
- Connect tests against temporary homes and fake `opencode` / `claude` binaries (`tests/test_connect.py`).
- Demo smoke tests (`tests/test_demo.py`).
- Guardrails: synthetic-data-only check, no-network check, licence/docs/metadata check (`tests/test_guardrails.py`).
