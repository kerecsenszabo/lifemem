# Health and activity data (v0.3)

Lifemem v0.3 adds generic, provider-neutral memory for **activities, measurements (sleep, vitals, body metrics) and health events**, plus deterministic aggregates over them. It is not tied to any device, vendor account or API.

Live queries stay with the source tools you already use — for example the Garmin or Strava MCP servers. Lifemem is the durable, cross-provider memory: it can ingest standard export files offline, and an AI agent can copy normalized values from any source MCP into Lifemem with `remember_health()`. Lifemem never holds provider credentials and never calls the network.

## What Lifemem stores

All records have `source` (a short lowercase provider tag such as `garmin`, `strava`, `apple_health`, `manual`, `import`), an optional provider `external_id`, a content fingerprint for idempotent re-import, and a `sensitivity` (default `health`).

### Activities (`health_activities`)

One row per workout or movement session:

| Field | Required | Notes |
|---|---|---|
| `type` | yes | Lowercase identifier: `run`, `ride`, `swim`, `walk`, `hike`, `row`, `strength`, `yoga`, `workout`, `ski`, `snowboard`, … or any other identifier |
| `started_at` | yes | ISO date or timestamp |
| `title` | no | ≤ 200 chars |
| `ended_at` | no | ISO date or timestamp; must not be before `started_at` |
| `duration_s`, `distance_m`, `elevation_gain_m`, `avg_hr`, `max_hr`, `calories`, `avg_cadence`, `avg_power_w` | no | Finite numbers in SI units (seconds, metres, bpm, kcal) |
| `metrics` | no | Small JSON object for extra provider fields; unknown top-level fields are folded in |
| `notes` | no | ≤ 4 000 chars |
| `external_id` | no | Provider id; re-sending the same `source` + `external_id` is a no-op |

When `duration_s` is omitted but `ended_at` is present, the duration is computed from the timestamps.

### Measurements (`health_measurements`)

Numeric time series such as sleep, vitals and body composition:

| Field | Required | Notes |
|---|---|---|
| `kind` | yes | Open lowercase identifier. Conventions: `sleep_duration_min`, `sleep_score`, `resting_hr`, `hrv_ms`, `vo2max`, `weight_kg`, `body_fat_pct`, `steps`, `active_minutes`, `blood_pressure_systolic`, `blood_pressure_diastolic`, `spo2_pct`, `stress_score`, `body_battery` |
| `measured_at` | yes | ISO date or timestamp |
| `value` | yes | Finite number |
| `unit` | no | Short unit label such as `min`, `bpm`, `ms`, `kg`, `%`, `steps` |
| `metadata` | no | Small JSON object, e.g. sleep stages; unknown top-level fields are folded in |
| `external_id` | no | Provider id for idempotent updates |

The kind vocabulary is open: a new device metric can be stored without a schema change. Sleep stage breakdowns belong in `metadata` on a `sleep_duration_min` record (for example `{"deep_min": 82, "rem_min": 94}`).

### Health events (`health_events`)

Point-in-time health context: illness, injury, medication, appointment, symptom, surgery, vaccination, lab note, …

| Field | Required | Notes |
|---|---|---|
| `kind` | yes | Lowercase identifier, e.g. `illness`, `injury`, `medication`, `appointment` |
| `title` | yes | ≤ 200 chars |
| `occurred_at` | no | Defaults to today (UTC midnight) |
| `details` | no | Small JSON value; unknown top-level fields are folded into an object |
| `external_id` | no | Provider id |

## Importing files (`lifemem health import`)

```bash
lifemem health import activity.fit route.gpx ride.tcx health.json daily.csv
lifemem health import exports/ --source strava --json
lifemem health import unknown.json --format json --sensitivity health
```

- Supported formats: **FIT** (binary activity files from Garmin, Polar, Suunto, Wahoo, Zwift, …), **GPX**, **TCX**, generic **JSON**, **CSV/TSV**.
- Format is detected by extension (.fit, .gpx, .tcx, .json, .csv, .tsv) or forced with `--format`. Directories are scanned recursively for supported files.
- `--source` sets the provider tag. Without it, JSON files may carry a top-level `"source"`; otherwise the tag is `import`.
- `--sensitivity` defaults to `health`.
- Every file is validated record by record: valid records are imported, invalid ones are reported with their index and skipped; the command exits non-zero if anything failed.
- Re-importing the same file is a no-op (content fingerprints). Files are read locally and never uploaded.

### JSON format

```json
{
  "source": "strava",
  "activities": [
    {"type": "ride", "started_at": "2026-12-25T10:00:00Z", "duration_s": 2400,
     "distance_m": 20000, "avg_hr": 142, "external_id": "12345"}
  ],
  "measurements": [
    {"kind": "hrv_ms", "measured_at": "2026-12-25", "value": 64, "unit": "ms"},
    {"kind": "sleep_duration_min", "measured_at": "2026-12-25", "value": 455, "unit": "min",
     "metadata": {"deep_min": 80, "rem_min": 95}}
  ],
  "events": [
    {"kind": "medication", "title": "Started vitamin D", "occurred_at": "2026-12-25"}
  ]
}
```

`source`, `activities`, `measurements` and `events` are all optional; the record shapes are the same as for `remember_health()`.

### CSV format

The first row is a header. A `record` column (`activity`, `measurement` or `event`) is optional; without it Lifemem infers the type from the columns present (start/duration/distance columns → activity, `value` → measurement, `title` → event, `kind` → measurement).

| Column | Used by | Notes |
|---|---|---|
| `record` | all | `activity`, `measurement` or `event` |
| `type` / `activity_type` | activity | Activity type |
| `kind` | measurement, event | Measurement kind or event kind |
| `started_at`, `ended_at`, `duration_s`, `distance_m`, `elevation_gain_m`, `avg_hr`, `max_hr`, `calories`, `avg_cadence`, `avg_power_w` | activity | Numbers are parsed as decimals |
| `measured_at`, `value`, `unit` | measurement | `value` must be numeric |
| `occurred_at`, `title` | event | |
| `date` | measurement, event | Fallback for `measured_at` / `occurred_at` |
| `external_id`, `source`, `sensitivity` | all | Optional per-row overrides where applicable |
| `metadata`, `details` | measurement, event | JSON objects |
| any other column | activity / measurement / event | Folded into `metrics` / `metadata` / `details` |

### FIT, GPX and TCX

- **FIT**: session totals (sport/sub-sport, start time, timer time, distance, calories, heart rate, cadence, power, ascent) are used, falling back to lap and record messages. FIT scaling (distance ×1/100, altitude ×1/5 − 500) is applied. The file CRC is verified. Non-activity FIT files (for example monitoring files) are skipped with a warning.
- **GPX**: each track becomes one activity; distance is computed with the haversine formula, elevation gain from positive altitude deltas, heart rate from extensions when present.
- **TCX**: each `Activity` becomes one activity using lap totals and trackpoint fallbacks; `Id` is kept as `external_id`.
- Unknown sports map to a small normalized vocabulary (`run`, `ride`, `swim`, `walk`, `hike`, `row`, `ski`, `snowboard`, `strength`, `yoga`, `pilates`, `climb`, `golf`, `tennis`, `soccer`, `basketball`, `workout`, `other`).

Raw source files are not archived by v0.3; only the normalized records are stored.

## CLI views (owner access)

```bash
lifemem health activities [--type run] [--since 2026-12-01] [--until 2026-12-31] [--source garmin] [--json]
lifemem health measurements [--kind sleep_duration_min] [--since …] [--until …] [--json]
lifemem health events [--kind injury] [--since …] [--until …] [--json]
lifemem health summary [--since …] [--until …] [--json]
lifemem health purge ID --yes
lifemem health purge --all --yes
```

These commands are the owner's full view and ignore `LIFEMEM_EXPOSE_SENSITIVITY`, like `lifemem documents list`. `lifemem privacy`, `lifemem stats` and `lifemem doctor` include health counts.

## MCP tools

Three tools, all filtered by `LIFEMEM_EXPOSE_SENSITIVITY` like every other AI-facing tool:

- **`remember_health(activities?, measurements?, events?, source="manual", sensitivity="health")`** — save up to 200 normalized records per call. Invalid records fail the whole call (nothing is written). Secrets are refused with `secret_detected`. Returns `{ok, created: {activities, measurements, events}, unchanged, skipped_invalid}`. Idempotent via `source` + `external_id`, or content fingerprint.
- **`recall_health(kinds?, start?, end?, activity_type?, measurement_kind?, event_kind?, source?, limit?)`** — newest-first records with ids, dates, values, provenance and sensitivity. `limit` is 1–200 per collection; default 50.
- **`health_summary(since?, until?)`** — deterministic aggregates: activity totals, per-type sums and weekly buckets; per-kind measurement count/min/max/average/sum/latest/unit; health event counts; and when both `sleep_duration_min` measurements and activities exist, average sleep on activity days versus rest days.

### Working alongside Garmin / Strava MCPs

The Garmin and Strava MCP servers answer live questions from their own data. Lifemem complements them:

1. The agent queries the source MCP for current data (activity, sleep, HRV, weight…).
2. When a value is worth remembering, it calls `remember_health()` with normalized fields and the provider's `external_id`, `source="garmin"` or `"strava"`.
3. Later sessions recall history across providers with `recall_health()` and compute trends with `health_summary()` without re-querying every source, and without Lifemem ever needing API keys.

Because health records default to `sensitivity="health"`, the AI only receives them back when the owner sets `LIFEMEM_EXPOSE_SENSITIVITY` to include `health` (or `all`). The owner can always read everything locally.

## Analytics rules

- Arithmetic only over stored values; no coaching, diagnosis, imputation or guessing. Missing values are skipped, never inferred.
- Averages/sums are rounded to 2 decimals; weekly buckets use ISO weeks starting Monday (UTC date of `started_at`).
- The cross-domain sleep comparison groups `sleep_duration_min` records by UTC date, averages multiple records per day first, then splits days into days with at least one activity and rest days. It is reported even when one group has zero days.
- Window bounds accept ISO dates (`YYYY-MM-DD`, expanded to start/end of day UTC) or full timestamps.

## Privacy and deletion

- Every health record defaults to `health` sensitivity and is withheld from MCP tools, counts and summaries under the default `LIFEMEM_EXPOSE_SENSITIVITY=normal`.
- Values, titles, units, metadata and details are secret-scanned before writing.
- `lifemem health purge ID --yes` hard-deletes one record; `--all --yes` clears all health records; `lifemem purge --yes` clears everything including health.
- `lifemem export` includes health tables (format version 3); `lifemem import` restores them idempotently alongside facts, events, notes and documents.

## Relationship to v0.5 Health documents

v0.3 handles **structured device/app data** (activities, measurements, health events). v0.5 [Health documents](health.md) handles **doctor PDFs and scanned paperwork** with OCR, page citations, categorisation and reminders. They share the same exposure policy and naming: v0.5 can later feed lab values or document-derived measurements into the same health tables or its own `lab_results` table.
