# Changelog

All notable changes to Lifemem are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
[Semantic Versioning](https://semver.org/).

## [Unreleased]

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

[Unreleased]: https://github.com/kerecsenszabo/lifemem/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/kerecsenszabo/lifemem/releases/tag/v0.1.0
