# Changelog

All notable changes to Lifemem are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- Roadmap: **v0.5 Health documents** design ([docs/health.md](docs/health.md)) —
  local doctor-PDF inbox for Hungarian health documents (beutaló, leletek, labor,
  recept, számla): ingest + OCR, filter, categorise, remind, analyse and visit prep,
  with health records withheld from AI by default. Documentation only; nothing
  implemented yet.

## [0.1.1] - 2026-12-28

Privacy hardening: sensitive memories stay out of AI clients unless you opt in, and
secrets are refused at write time.

### Added
- Sensitivity exposure policy: `LIFEMEM_EXPOSE_SENSITIVITY` (exact allowlist, default
  `normal`). MCP tools (`get_profile`, `recall`), the `lifemem://profile` resource and its
  counts only include allowed sensitivities, so `private` and `health` records are withheld
  from AI clients by default. Local CLI commands and the `profile.md` mirror remain the
  owner's full view.
- `lifemem privacy` command: shows the active policy, records per sensitivity, what is
  withheld and the store's permissions. `lifemem doctor` reports the privacy policy.
- Secret guard: values, titles, details, notes, tags and provenance notes that look like
  credentials (API keys, GitHub tokens, private keys, JWTs, `password=…`) are rejected with
  error code `secret_detected`; nothing is stored.
- Repository privacy scanner `scripts/privacy_scan.py` (emails, phone numbers, home
  directory paths, credential shapes) wired into CI, with tests.
- MCP server instructions now tell models that some records may be withheld by privacy
  settings (never guess) and never to ask for secrets.

### Changed
- Database sidecar files (`lifemem.db-wal`, `-shm`) are now explicitly owner-only (`0600`),
  re-applied on connect and after every write transaction.
- Example device strings realigned to the synthetic persona (Forerunner 265 → 965 → 975).

## [0.1.0] - 2026-12-28

First public release: the **Memory** milestone.

### Added
- Local-first SQLite store at `~/.lifemem/` (override with `LIFEMEM_HOME`) with facts,
  events and notes, plus a generated human-readable `profile.md` mirror.
- Temporal facts: `remember` supersedes instead of overwriting, `forget` retracts while
  keeping history, and `recall(as_of=...)` answers what was true at a past date.
- MCP server over stdio with six tools (`get_profile`, `remember`, `forget`, `recall`,
  `log_event`, `add_note`), a `lifemem://profile` resource and server instructions that
  tell any AI assistant when to read and write memory.
- CLI: `init`, `demo`, `serve`, `connect`, `doctor`, `remember`, `forget`, `profile`,
  `log`, `events`, `recall`, `note`, `export`, `import`, `purge`, `stats`.
- `lifemem connect` for OpenCode, Claude Desktop, Claude Code, Codex and Cursor, with an
  optional idempotent instruction block for client-global instruction files.
- Scripted sandboxed demo (`lifemem demo`) with the synthetic persona Maya Lindqvist.
- No telemetry, no network calls, no LLM SDK inside the server.
- Documentation: quickstart, tools reference, data model, privacy, architecture, FAQ,
  comparison and deploy notes.
- Transparency and build provenance page (`TRANSPARENCY.md`): who did what, the AI
  coding agent and model used (OpenCode + DeepSeek V4.1 Flash), toolchain versions,
  verification status and sources consulted.

[Unreleased]: https://github.com/kerecsenszabo/lifemem/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/kerecsenszabo/lifemem/releases/tag/v0.1.1
[0.1.0]: https://github.com/kerecsenszabo/lifemem/releases/tag/v0.1.0
