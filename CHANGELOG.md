# Changelog

All notable changes to Lifemem are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.3.0] - 2026-12-29

The **Health data** milestone: provider-neutral activities, measurements (sleep, vitals,
body metrics) and health events, local standard-format import, deterministic analytics,
and MCP tools meant to sit beside source MCPs such as Garmin or Strava. No vendor
connector, credentials or network calls in core.

### Added
- Generic health memory: `health_activities`, `health_measurements` and `health_events`
  tables with open `type`/`kind` vocabularies, provenance (`source`, `external_id`),
  content fingerprints for idempotent re-import, and `health` sensitivity by default.
- `lifemem health import` for FIT (binary activity files, CRC-checked), GPX, TCX,
  generic JSON and CSV/TSV, with per-file source/sensitivity tags and per-record error
  reporting. `lifemem health activities|measurements|events|summary|purge` owner views.
- Three MCP tools: `remember_health` (normalized writes, up to 200 records per call,
  secret-scanned, idempotent), `recall_health` (exposure-filtered history) and
  `health_summary` (activity totals/weekly buckets, per-kind measurement stats, health
  event counts, and deterministic sleep-vs-activity-day averages).
- Schema v3 migration from v2 (and v1 → v3); export format version 3 includes health
  tables; v1/v2 exports remain importable; full purge removes health records.
- Privacy: health records obey `LIFEMEM_EXPOSE_SENSITIVITY`, appear in `lifemem privacy`,
  `lifemem stats`, `lifemem doctor` and Markdown exports, and can be hard-deleted with
  `lifemem health purge ID --yes` / `--all --yes`.
- Documentation: [docs/health-data.md](docs/health-data.md), updated tools/data-model/
  privacy/architecture/FAQ/comparison/health docs and README roadmap.
- `lifemem career sync --cv-sensitivity` lets a public master CV be stored as `normal`
  while generated reports remain private; re-syncing a tracked CV can update its sensitivity.
- Generated reports carrying `source_cv_sha256` are linked to the matching CV version
  (`cv_key`, `cv_document_id`, `cv_version`) in both `career sync` and
  `career register-artifact`; `source_cv_ref` and `source_cv_schema_version` are kept.

### Changed
- Database schema is version 3; `lifemem export` writes format version 3.
- MCP tool surface is now thirteen tools (six memory, four document, three health).

## [0.2.0] - 2026-12-29

The **Career** milestone, built on a generic documents layer that v0.5 health will reuse.

### Added
- Generic document memory: stable documents with immutable versions, page-level citations
  (`document_id + version + page`), and original files stored content-addressed under
  `~/.lifemem/documents/` with owner-only permissions.
- Four generic MCP tools: `search_kb`, `list_documents`, `get_document` and `add_document`.
  MCP accepts supplied text/JSON, never filesystem paths.
- Tracked local files: `lifemem documents track` binds a file and `documents sync` creates
  a new version only when content changes. JSON formatting/key order is ignored; malformed
  or secret-containing files leave the current version untouched.
- Career convenience import: `lifemem career sync` reads provided CV JSON, job-description
  directories and generated `*.report.json` files. Job descriptions and reports are linked
  by exact job fingerprint; no metadata is guessed from prose.
- `lifemem career register-artifact` records a generated CV report and logs a private
  `cv_generated` event only when the content is new.
- Client-facing `lifemem kb search --json` obeys the exposure policy (unlike owner CLI views).
- Schema v2 migration from v1; export/import includes document versions, pages and blobs,
  and v1 exports remain importable. Full purge removes documents and unreferenced blobs.
- Privacy: sensitivity filtering on every document tool and count, secret scanning of full
  document content/titles/metadata, CVs and reports private by default.
- Documentation: [docs/career.md](docs/career.md), updated tools/data-model/privacy/
  architecture/health docs. No application tracker and no LinkedIn integration by design.
- Roadmap: **v0.5 Health documents** design ([docs/health.md](docs/health.md)).

### Changed
- Database schema is now version 2; `lifemem export` writes format version 2.
- `lifemem documents search/list/show` are the owner's full view; `lifemem kb search` and
  MCP use `LIFEMEM_EXPOSE_SENSITIVITY`.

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

[Unreleased]: https://github.com/kerecsenszabo/lifemem/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/kerecsenszabo/lifemem/releases/tag/v0.3.0
[0.2.0]: https://github.com/kerecsenszabo/lifemem/releases/tag/v0.2.0
[0.1.1]: https://github.com/kerecsenszabo/lifemem/releases/tag/v0.1.1
[0.1.0]: https://github.com/kerecsenszabo/lifemem/releases/tag/v0.1.0
