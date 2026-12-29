# Data model

Everything Lifemem knows lives in one SQLite database: `~/.lifemem/lifemem.db` (override the directory with `LIFEMEM_HOME`). Next to it, `profile.md` is a generated Markdown mirror of the core profile — read it, don't edit it.

- Directory mode `0700`, database mode `0600`; original document blobs live in `~/.lifemem/documents/` (`0700` directory, `0600` files)
- Journal mode WAL, `PRAGMA user_version` carries the schema version (currently `3`)
- All timestamps are ISO-8601 UTC with microsecond precision (`2026-12-28T15:04:05.928702Z`), so string comparison is chronological
- IDs are sortable: `<prefix>_<YYYYMMDDTHHMMSS>_<6 random hex>` (`f_…` fact, `ev_…` event, `n_…` note, `d_…` document, `dv_…` document version, `ha_…` health activity, `hm_…` health measurement, `hx_…` health event)

## Tables

### `facts`

One row per value a fact has ever had. Facts are never overwritten.

| Column | Meaning |
|---|---|
| `id` | Fact id (`f_…`) |
| `key` | Stable dotted name, e.g. `device.watch` |
| `value` | JSON-encoded value |
| `domain` | `identity`, `career`, `fitness`, `health`, `preference`, `goal`, `general`, … |
| `core` | `1` = shown by `get_profile()` in every session |
| `sensitivity` | `normal`, `private`, `health` |
| `status` | `active`, `superseded` or `retracted` |
| `source` | `user`, `cli`, `mcp`, `cv`, `garmin`, `import`, `demo` |
| `source_note` | Optional free-text provenance |
| `valid_from`, `valid_to` | Validity interval; `valid_to` is NULL while active |
| `supersedes` | Id of the fact this row replaced, if any |
| `recorded_at` | When the row was written |

Invariants:

- At most one `active` row per `key` (partial unique index).
- `remember(key, same value)` → `unchanged`, no new row.
- `remember(key, new value)` → old row becomes `superseded` with `valid_to = now`; new row is `active` with `supersedes = old.id`.
- `forget(key)` → `retracted` with `valid_to = now`. Retracting and superseding look the same in `recall(as_of=...)` history; `status` distinguishes them.
- `remember` on a key whose previous fact was retracted creates a fresh active fact (no supersede link).
- `recall(as_of=D)` includes a fact when `valid_from <= D` and (`valid_to IS NULL` or `valid_to > D`). A date-only `as_of` means the end of that day (`23:59:59.999999Z`, UTC); pass a full timestamp for exact instants.

Limits (validated before anything is written):

- `key`: dotted lowercase segments of `[a-z0-9_-]`, each starting with a letter or digit, total 1–64 chars
- `value`: JSON-serializable, not null, serialized ≤ 2000 chars; ≤ 200 chars when `core=true`
- core profile: at most 60 active core facts. Replacing an existing core fact does not count as adding one.

### `events`

Append-only timeline. Columns: `id`, `type`, `title`, `occurred_at`, `details` (JSON or NULL), `domain`, `sensitivity`, `source`, `recorded_at`.

`type` is a short lowercase word matching `[a-z][a-z0-9_.-]{0,39}`; suggested values are `applied`, `interview`, `rejection`, `offer`, `race`, `injury`, `milestone`, `decision`. `occurred_at` defaults to today (`T00:00:00.000000Z` UTC).

### `notes`

Free-form text: `id`, `title`, `body`, `domain`, `tags` (JSON array), `sensitivity`, `created_at`, `updated_at`. Notes are created with `add_note` and replaced in place when `note_id` is given.

### `search_fts`

FTS5 virtual table (`porter unicode61` tokenizer) with `kind` + `ref_id` unindexed columns and `title` / `body` indexed text. Kept in sync by triggers on `facts`, `events` and `notes` (insert, update, delete), inside the same transaction as the write. Superseded and retracted facts remain in the index on purpose — that is what makes history searchable.

### `documents`

Stable logical document records. One row per document, independent of how many versions it has: `id`, `kind` (`text`, `markdown`, `json`, `cv`, `job_description`, `cv_report`, …), unique `key`, `title`, `sensitivity`, `metadata` JSON, `current_version`, timestamps.

- Kinds are validated in code, not by a SQL enum, so v0.5 can register health kinds.
- Sensitivity is document-level and applies to every version and page.
- `key` is the stable identity used by tracked files and by `add_document` to add a new version.

### `document_versions`

Immutable snapshots: `id` (`dv_…`), `document_id`, `version` (1, 2, …), `sha256` and `blob_sha256` (original bytes), `content_hash` (canonical content; JSON ignores formatting/key order), `source`, `doc_date`, `language`, `metadata`, `added_at`.

- `UNIQUE(document_id, version)` and `UNIQUE(document_id, content_hash)`.
- Original bytes are content-addressed under `~/.lifemem/documents/<sha256>`.
- Old versions are never mutated. Citations include document id, version and page, so they stay resolvable.

### `document_pages`

`version_id`, `page` (1-based), `anchor`, `text`, `method` (`text` or `ocr`), `confidence`. Pages are capped at 4,000 characters. JSON sources use JSON Pointer anchors plus `#part-N` when a section is split; plain text uses `part-N`. PDF page numbers and OCR confidence are reserved for v0.5.

### `documents_fts`

FTS5 table (`unicode61 remove_diacritics 2`) over current-version page text and titles, with `document_id`, `version_id`, `page` and `anchor` as unindexed columns. Triggers keep it in sync with pages and document titles. Searches filter by sensitivity and join only each document’s current version.

### `document_sources`

Owner-local tracked files: `path`, `document_id`, `kind`, `metadata`, `last_hash`, `last_synced_at`. Paths are never returned by MCP. `lifemem documents sync` re-reads a track, compares `content_hash`, and creates a version only when content changed.

### `health_activities`

One row per workout/activity: `id`, `type`, `title`, `started_at`, `ended_at`, `duration_s`, `distance_m`, `elevation_gain_m`, `avg_hr`, `max_hr`, `calories`, `avg_cadence`, `avg_power_w`, `metrics` JSON, `notes`, `source`, `external_id`, `fingerprint` (unique), `sensitivity` (default `health`), `recorded_at`. Indexed by time, type and sensitivity.

### `health_measurements`

Numeric time series: `id`, `kind` (open vocabulary, e.g. `sleep_duration_min`, `resting_hr`, `hrv_ms`, `weight_kg`), `measured_at`, `value`, `unit`, `metadata` JSON, `source`, `external_id`, `fingerprint` (unique), `sensitivity` (default `health`), `recorded_at`. Indexed by `(kind, measured_at)` and sensitivity.

### `health_events`

Point-in-time health context: `id`, `kind` (`illness`, `injury`, `medication`, `appointment`, …), `title`, `occurred_at`, `details` JSON, `source`, `external_id`, `fingerprint` (unique), `sensitivity` (default `health`), `recorded_at`.

### Health invariants

- The fingerprint is `sha256(source + external_id)` when a provider id is present, otherwise a hash of the canonical record content. Inserts use `INSERT OR IGNORE`, so duplicate imports and repeated `remember_health()` calls are no-ops.
- `source` is a short lowercase provider tag (`garmin`, `strava`, `apple_health`, `manual`, `import`, …).
- Every health record defaults to `health` sensitivity; AI reads filter by the exposure allowlist exactly like facts, events, notes and documents.
- Raw source files (FIT/GPX/TCX) are parsed locally and not archived; only normalized records are stored.

### `stats`

Local counters (`tool.get_profile`, `tool.remember`, `tool.remember_health`, …) used by `lifemem stats`. They never leave the machine.

## Search behaviour

1. The query is split into word tokens (max 12), each quoted and joined with `OR`: `"half" OR "marathon"`.
2. Each type (`fact`, `event`, `note`) is queried with `bm25()` ordering; facts are filtered to active ones, or to the `as_of` validity window.
3. Score = `-bm25 + recency`, where recency is `1 / (1 + age_days / 30)` (max 1.0 for today, 0.5 at 30 days).
4. If nothing matches, a substring `LIKE` fallback runs (score `0.5 + recency`) so partial words such as `Forerun` still work.
5. Hits are merged, sorted by score and cut to `limit` (default 10, max 25).

## Export, import and deletion

- `lifemem export` → JSON `{format: "lifemem-export", version: 3, exported_at, facts, events, notes, documents, document_versions, document_pages, document_blobs, health_activities, health_measurements, health_events}` or Markdown (`--format md`) for reading. `document_blobs` holds base64 original bytes keyed by SHA-256.
- `lifemem import FILE` inserts rows by id with `INSERT OR IGNORE`, so importing the same file twice is a no-op and existing data is never overwritten. Version 1 (memory only) and version 2 (memory + documents) exports remain importable. Restores history, documents and health records.
- `lifemem forget KEY` retracts (soft). `lifemem purge --key KEY --yes` hard-deletes every row for that key and its search entries. `lifemem purge --yes` empties facts, events, notes, documents, versions, pages, health records and unreferenced blobs. `lifemem init --force` does the same before reseeding.
- `lifemem documents purge DOCUMENT_ID --yes` hard-deletes one document, its versions, pages, tracked sources and unreferenced blobs. `lifemem health purge ID --yes` hard-deletes one health record and `lifemem health purge --all --yes` clears the health tables.

## Storage example

```sql
-- what get_profile() reads
SELECT key, value FROM facts WHERE status = 'active' AND core = 1 ORDER BY domain, key;

-- what recall('watch', as_of => '2026-12-01') reads
SELECT key, value FROM facts
WHERE key LIKE '%watch%'
  AND valid_from <= '2026-12-01T23:59:59.999999Z'
  AND (valid_to IS NULL OR valid_to > '2026-12-01T23:59:59.999999Z');
```
