"""Generic health, activity and body-data memory.

This module has no MCP or CLI imports. It stores provider-neutral records
(activities, numeric measurements and health events) and computes deterministic
aggregates over whatever data is present. Every record defaults to ``health``
sensitivity and is filtered by the exposure policy on AI-facing reads.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from lifemem import config
from lifemem.models import (
    EVENT_TYPE_RE,
    MAX_TITLE_CHARS,
    SENSITIVITIES,
    LifememError,
    as_of_cutoff,
    encode_details,
    new_id,
    now_iso,
    parse_instant,
    today_iso,
    validate_sensitivity,
    validate_source,
    validate_text,
)
from lifemem.privacy import (
    ALL_SENSITIVITIES,
    assert_no_secret,
    normalise_expose,
)
from lifemem.store import bump, connect, harden_db_files

MAX_HEALTH_BATCH = 200
MAX_HEALTH_RECALL = 200
MAX_HEALTH_LIMIT = 200
MAX_METRICS_CHARS = 4000
MAX_NOTES_CHARS = 4000
MAX_EXTERNAL_ID_CHARS = 200
MAX_UNIT_CHARS = 24
MAX_MAGNITUDE = 1_000_000_000

ACTIVITY_FIELDS = (
    "duration_s",
    "distance_m",
    "elevation_gain_m",
    "avg_hr",
    "max_hr",
    "calories",
    "avg_cadence",
    "avg_power_w",
)
_HEALTH_RECORD_TYPES = ("activity", "measurement", "event")
_SLEEP_KIND = "sleep_duration_min"


def _sensitivity_filter(column: str, visible: frozenset[str], params: list[Any]) -> str:
    if visible >= ALL_SENSITIVITIES:
        return ""
    allowed = sorted(visible)
    params.extend(allowed)
    return f" AND {column} IN ({','.join('?' for _ in allowed)})"


def _validate_identifier(value: Any, *, field: str) -> str:
    if not isinstance(value, str) or not EVENT_TYPE_RE.fullmatch(value):
        raise LifememError(
            "invalid_argument",
            f"{field} must be a short lowercase identifier like run, sleep_duration_min or injury.",
        )
    return value


def _validate_number(value: Any, *, field: str, required: bool = False) -> float | None:
    if value is None:
        if required:
            raise LifememError("invalid_argument", f"{field} is required.")
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LifememError("invalid_argument", f"{field} must be a number.")
    number = float(value)
    if not math.isfinite(number) or abs(number) > MAX_MAGNITUDE:
        raise LifememError("invalid_argument", f"{field} must be a finite number.")
    return number


def _encode_object(value: Any, *, field: str) -> str:
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise LifememError("invalid_argument", f"{field} must be a JSON object.")
    try:
        encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise LifememError("invalid_argument", f"{field} must be JSON-serializable.") from exc
    if len(encoded) > MAX_METRICS_CHARS:
        raise LifememError(
            "too_large", f"{field} is {len(encoded)} characters; the limit is {MAX_METRICS_CHARS}."
        )
    assert_no_secret(encoded, field=field)
    return encoded


def _fingerprint(kind: str, payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(f"{kind}\n{canonical}".encode()).hexdigest()


def _check_date_order(start: str, end: str | None, *, field: str) -> None:
    if end is not None and end < start:
        raise LifememError("invalid_argument", f"{field} must not be before the start date.")


def _build_activity(
    record: Any,
    *,
    source: str,
    sensitivity: str,
    now: str,
    index: int,
) -> tuple[str, dict[str, Any]]:
    if not isinstance(record, dict):
        raise LifememError("invalid_argument", f"activity #{index} must be an object.")
    rec_source = validate_source(record.get("source", source))
    rec_sensitivity = validate_sensitivity(record.get("sensitivity", sensitivity))
    activity_type = _validate_identifier(record.get("type"), field="activity.type")
    started_at = (
        parse_instant(record.get("started_at"), field="activity.started_at")
        if record.get("started_at") is not None
        else None
    )
    if started_at is None:
        raise LifememError("invalid_argument", "activity.started_at is required.")
    ended_at = (
        parse_instant(record["ended_at"], field="activity.ended_at")
        if record.get("ended_at") is not None
        else None
    )
    _check_date_order(started_at, ended_at, field="activity.ended_at")
    title = (
        validate_text(
            record.get("title"), field="activity.title", max_chars=MAX_TITLE_CHARS, required=False
        )
        or None
    )
    assert_no_secret(title, field="activity.title")
    notes = (
        validate_text(
            record.get("notes"), field="activity.notes", max_chars=MAX_NOTES_CHARS, required=False
        )
        or None
    )
    assert_no_secret(notes, field="activity.notes")
    numbers = {
        field: _validate_number(record.get(field), field=f"activity.{field}")
        for field in ACTIVITY_FIELDS
    }
    if numbers["duration_s"] is None and ended_at is not None:
        start_dt = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
        end_dt = datetime.fromisoformat(ended_at.replace("Z", "+00:00"))
        numbers["duration_s"] = round((end_dt - start_dt).total_seconds(), 3)
    external_id = (
        validate_text(
            record.get("external_id"),
            field="activity.external_id",
            max_chars=MAX_EXTERNAL_ID_CHARS,
            required=False,
        )
        or None
    )
    assert_no_secret(external_id, field="activity.external_id")
    known = {
        "type",
        "title",
        "started_at",
        "ended_at",
        "metrics",
        "notes",
        "source",
        "sensitivity",
        "external_id",
        *ACTIVITY_FIELDS,
    }
    extra = {key: value for key, value in record.items() if key not in known and value is not None}
    metrics = record.get("metrics")
    if metrics is None:
        metrics = {}
    if not isinstance(metrics, dict):
        raise LifememError("invalid_argument", "activity.metrics must be a JSON object.")
    metrics = {**metrics, **extra}
    encoded_metrics = _encode_object(metrics, field="activity.metrics")
    row: dict[str, Any] = {
        "id": new_id("ha"),
        "type": activity_type,
        "title": title,
        "started_at": started_at,
        "ended_at": ended_at,
        **numbers,
        "metrics": encoded_metrics,
        "notes": notes,
        "source": rec_source,
        "external_id": external_id,
        "sensitivity": rec_sensitivity,
        "recorded_at": now,
    }
    if external_id is not None:
        basis = {"type": "activity", "source": rec_source, "external_id": external_id}
    else:
        basis = {key: value for key, value in row.items() if key not in ("id", "recorded_at")}
        basis["metrics"] = json.loads(encoded_metrics)
    row["fingerprint"] = _fingerprint("activity", basis)
    return "health_activities", row


def _build_measurement(
    record: Any,
    *,
    source: str,
    sensitivity: str,
    now: str,
    index: int,
) -> tuple[str, dict[str, Any]]:
    if not isinstance(record, dict):
        raise LifememError("invalid_argument", f"measurement #{index} must be an object.")
    rec_source = validate_source(record.get("source", source))
    rec_sensitivity = validate_sensitivity(record.get("sensitivity", sensitivity))
    kind = _validate_identifier(record.get("kind"), field="measurement.kind")
    if record.get("measured_at") is None:
        raise LifememError("invalid_argument", "measurement.measured_at is required.")
    measured_at = parse_instant(record["measured_at"], field="measurement.measured_at")
    value = _validate_number(record.get("value"), field="measurement.value", required=True)
    unit = (
        validate_text(
            record.get("unit"), field="measurement.unit", max_chars=MAX_UNIT_CHARS, required=False
        )
        or None
    )
    assert_no_secret(unit, field="measurement.unit")
    external_id = (
        validate_text(
            record.get("external_id"),
            field="measurement.external_id",
            max_chars=MAX_EXTERNAL_ID_CHARS,
            required=False,
        )
        or None
    )
    assert_no_secret(external_id, field="measurement.external_id")
    known = {
        "kind",
        "measured_at",
        "value",
        "unit",
        "metadata",
        "source",
        "sensitivity",
        "external_id",
    }
    extra = {key: val for key, val in record.items() if key not in known and val is not None}
    metadata = record.get("metadata")
    if metadata is None:
        metadata = {}
    if not isinstance(metadata, dict):
        raise LifememError("invalid_argument", "measurement.metadata must be a JSON object.")
    metadata = {**metadata, **extra}
    encoded_metadata = _encode_object(metadata, field="measurement.metadata")
    row: dict[str, Any] = {
        "id": new_id("hm"),
        "kind": kind,
        "measured_at": measured_at,
        "value": value,
        "unit": unit,
        "metadata": encoded_metadata,
        "source": rec_source,
        "external_id": external_id,
        "sensitivity": rec_sensitivity,
        "recorded_at": now,
    }
    if external_id is not None:
        basis = {"type": "measurement", "source": rec_source, "external_id": external_id}
    else:
        basis = {key: value for key, value in row.items() if key not in ("id", "recorded_at")}
        basis["metadata"] = json.loads(encoded_metadata)
    row["fingerprint"] = _fingerprint("measurement", basis)
    return "health_measurements", row


def _build_event(
    record: Any,
    *,
    source: str,
    sensitivity: str,
    now: str,
    index: int,
) -> tuple[str, dict[str, Any]]:
    if not isinstance(record, dict):
        raise LifememError("invalid_argument", f"health event #{index} must be an object.")
    rec_source = validate_source(record.get("source", source))
    rec_sensitivity = validate_sensitivity(record.get("sensitivity", sensitivity))
    kind = _validate_identifier(record.get("kind"), field="event.kind")
    title = validate_text(record.get("title"), field="event.title", max_chars=MAX_TITLE_CHARS)
    assert_no_secret(title, field="event.title")
    occurred_at = (
        parse_instant(record["occurred_at"], field="event.occurred_at")
        if record.get("occurred_at") is not None
        else today_iso()
    )
    external_id = (
        validate_text(
            record.get("external_id"),
            field="event.external_id",
            max_chars=MAX_EXTERNAL_ID_CHARS,
            required=False,
        )
        or None
    )
    assert_no_secret(external_id, field="event.external_id")
    known = {"kind", "title", "occurred_at", "details", "source", "sensitivity", "external_id"}
    extra = {key: val for key, val in record.items() if key not in known and val is not None}
    details = record.get("details")
    if extra:
        if details is None:
            details = extra
        elif isinstance(details, dict):
            details = {**details, **extra}
        else:
            raise LifememError(
                "invalid_argument", "event.details must be an object when extra fields are given."
            )
    encoded_details = encode_details(details)
    assert_no_secret(encoded_details, field="event.details")
    row: dict[str, Any] = {
        "id": new_id("hx"),
        "kind": kind,
        "title": title,
        "occurred_at": occurred_at,
        "details": encoded_details,
        "source": rec_source,
        "external_id": external_id,
        "sensitivity": rec_sensitivity,
        "recorded_at": now,
    }
    if external_id is not None:
        basis = {"type": "event", "source": rec_source, "external_id": external_id}
    else:
        basis = {key: value for key, value in row.items() if key not in ("id", "recorded_at")}
    row["fingerprint"] = _fingerprint("event", basis)
    return "health_events", row


def _activity_public(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "type": row["type"],
        "title": row["title"],
        "started_at": row["started_at"],
        "ended_at": row["ended_at"],
        "duration_s": row["duration_s"],
        "distance_m": row["distance_m"],
        "elevation_gain_m": row["elevation_gain_m"],
        "avg_hr": row["avg_hr"],
        "max_hr": row["max_hr"],
        "calories": row["calories"],
        "avg_cadence": row["avg_cadence"],
        "avg_power_w": row["avg_power_w"],
        "metrics": json.loads(row["metrics"] or "{}"),
        "notes": row["notes"],
        "source": row["source"],
        "external_id": row["external_id"],
        "sensitivity": row["sensitivity"],
    }


def _measurement_public(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "measured_at": row["measured_at"],
        "value": row["value"],
        "unit": row["unit"],
        "metadata": json.loads(row["metadata"] or "{}"),
        "source": row["source"],
        "external_id": row["external_id"],
        "sensitivity": row["sensitivity"],
    }


def _event_public(row: sqlite3.Row) -> dict[str, Any]:
    details = row["details"]
    return {
        "id": row["id"],
        "kind": row["kind"],
        "title": row["title"],
        "occurred_at": row["occurred_at"],
        "details": json.loads(details) if details is not None else None,
        "source": row["source"],
        "external_id": row["external_id"],
        "sensitivity": row["sensitivity"],
    }


def _round(value: float | None, digits: int = 2) -> float | None:
    if value is None:
        return None
    return round(float(value), digits)


def _validate_limit(limit: Any, *, default: int, maximum: int) -> int:
    if limit is None:
        return default
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= maximum:
        raise LifememError("invalid_argument", f"limit must be an integer from 1 to {maximum}.")
    return limit


class Health:
    """A handle on the health/activity part of one Lifemem data directory."""

    def __init__(self, home: str | Path | None = None) -> None:
        self.home = config.data_home(home)
        self._conn = connect(self.home)

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> Health:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield self._conn
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")
        harden_db_files(self.home)

    # -- writes -----------------------------------------------------------

    def remember_records(
        self,
        *,
        activities: Sequence[Any] | None = None,
        measurements: Sequence[Any] | None = None,
        events: Sequence[Any] | None = None,
        source: str = "manual",
        sensitivity: str = "health",
        strict: bool = True,
    ) -> dict[str, Any]:
        """Insert normalized health records idempotently.

        With ``strict=True`` any invalid record fails the whole batch before
        anything is written. With ``strict=False`` invalid records are skipped
        and reported in ``errors`` (used by bulk file import).
        """
        source = validate_source(source)
        sensitivity = validate_sensitivity(sensitivity)
        total = sum(len(value) for value in (activities, measurements, events) if value is not None)
        if total == 0:
            raise LifememError(
                "invalid_argument",
                "provide at least one activity, measurement or health event.",
            )
        if total > MAX_HEALTH_BATCH:
            raise LifememError(
                "too_large",
                f"a batch may contain at most {MAX_HEALTH_BATCH} health records.",
            )
        for name, value in (
            ("activities", activities),
            ("measurements", measurements),
            ("events", events),
        ):
            if value is not None and not isinstance(value, (list, tuple)):
                raise LifememError("invalid_argument", f"{name} must be a list of objects.")
        now = now_iso()
        builders = (
            ("activities", "activity", activities, _build_activity),
            ("measurements", "measurement", measurements, _build_measurement),
            ("events", "event", events, _build_event),
        )
        rows: list[tuple[str, dict[str, Any]]] = []
        errors: list[dict[str, Any]] = []
        for collection, label, items, builder in builders:
            for index, record in enumerate(items or []):
                try:
                    rows.append(
                        builder(
                            record, source=source, sensitivity=sensitivity, now=now, index=index
                        )
                    )
                except LifememError as exc:
                    if strict:
                        raise
                    errors.append(
                        {
                            "collection": collection,
                            "index": index,
                            "label": label,
                            "code": exc.code,
                            "message": exc.message,
                        }
                    )
        created = {"activities": 0, "measurements": 0, "events": 0}
        collection_key = {
            "health_activities": "activities",
            "health_measurements": "measurements",
            "health_events": "events",
        }
        unchanged = 0
        with self._tx() as conn:
            for table, row in rows:
                columns = ", ".join(row.keys())
                placeholders = ", ".join("?" for _ in row)
                cursor = conn.execute(
                    f"INSERT OR IGNORE INTO {table} ({columns}) VALUES ({placeholders})",
                    list(row.values()),
                )
                if cursor.rowcount > 0:
                    created[collection_key[table]] += 1
                else:
                    unchanged += 1
            bump(conn, "tool.remember_health")
        result: dict[str, Any] = {
            "ok": True,
            "created": created,
            "unchanged": unchanged,
            "skipped_invalid": len(errors),
        }
        if errors:
            result["errors"] = errors
        return result

    # -- reads ------------------------------------------------------------

    def recall(
        self,
        *,
        kinds: Sequence[str] | None = None,
        start: str | None = None,
        end: str | None = None,
        activity_type: str | None = None,
        measurement_kind: str | None = None,
        event_kind: str | None = None,
        source: str | None = None,
        limit: int = 50,
        expose: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        """Query remembered health records, filtered by the exposure policy."""
        visible = normalise_expose(expose)
        limit = _validate_limit(limit, default=50, maximum=MAX_HEALTH_LIMIT)
        selected = list(_HEALTH_RECORD_TYPES) if not kinds else list(kinds)
        invalid = set(selected) - set(_HEALTH_RECORD_TYPES)
        if invalid:
            raise LifememError(
                "invalid_argument", "kinds must be a subset of: activity, measurement, event."
            )
        start_at = parse_instant(start, field="start") if start is not None else None
        end_at = as_of_cutoff(end) if end is not None else None
        if start_at is not None and end_at is not None and start_at > end_at:
            raise LifememError("invalid_argument", "start must not be after end.")
        if activity_type is not None:
            activity_type = _validate_identifier(activity_type, field="activity_type")
        if measurement_kind is not None:
            measurement_kind = _validate_identifier(measurement_kind, field="measurement_kind")
        if event_kind is not None:
            event_kind = _validate_identifier(event_kind, field="event_kind")
        if source is not None:
            source = validate_source(source)

        def base_clauses(time_column: str, params: list[Any]) -> list[str]:
            clauses: list[str] = []
            if start_at is not None:
                clauses.append(f"{time_column} >= ?")
                params.append(start_at)
            if end_at is not None:
                clauses.append(f"{time_column} <= ?")
                params.append(end_at)
            if source is not None:
                clauses.append("source = ?")
                params.append(source)
            sensitivity_clause = _sensitivity_filter("sensitivity", visible, params)
            if sensitivity_clause:
                clauses.append(sensitivity_clause.removeprefix(" AND "))
            return clauses

        activities_out: list[dict[str, Any]] = []
        measurements_out: list[dict[str, Any]] = []
        events_out: list[dict[str, Any]] = []

        if "activity" in selected and (measurement_kind is None and event_kind is None):
            params: list[Any] = []
            clauses = base_clauses("started_at", params)
            if activity_type is not None:
                clauses.append("type = ?")
                params.append(activity_type)
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            params.append(limit)
            rows = self._conn.execute(
                f"SELECT * FROM health_activities {where} "
                "ORDER BY started_at DESC, id DESC LIMIT ?",
                params,
            ).fetchall()
            activities_out = [_activity_public(row) for row in rows]

        if "measurement" in selected and activity_type is None and event_kind is None:
            params = []
            clauses = base_clauses("measured_at", params)
            if measurement_kind is not None:
                clauses.append("kind = ?")
                params.append(measurement_kind)
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            params.append(limit)
            rows = self._conn.execute(
                f"SELECT * FROM health_measurements {where} "
                "ORDER BY measured_at DESC, id DESC LIMIT ?",
                params,
            ).fetchall()
            measurements_out = [_measurement_public(row) for row in rows]

        if "event" in selected and activity_type is None and measurement_kind is None:
            params = []
            clauses = base_clauses("occurred_at", params)
            if event_kind is not None:
                clauses.append("kind = ?")
                params.append(event_kind)
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            params.append(limit)
            rows = self._conn.execute(
                f"SELECT * FROM health_events {where} ORDER BY occurred_at DESC, id DESC LIMIT ?",
                params,
            ).fetchall()
            events_out = [_event_public(row) for row in rows]

        with self._tx() as conn:
            bump(conn, "tool.recall_health")
        return {
            "ok": True,
            "activities": activities_out,
            "measurements": measurements_out,
            "events": events_out,
            "counts": {
                "activities": len(activities_out),
                "measurements": len(measurements_out),
                "events": len(events_out),
            },
        }

    def summary(
        self,
        *,
        since: str | None = None,
        until: str | None = None,
        expose: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        """Deterministic aggregates over visible health data in a date window."""
        visible = normalise_expose(expose)
        start_at = parse_instant(since, field="since") if since is not None else None
        end_at = as_of_cutoff(until) if until is not None else None
        if start_at is not None and end_at is not None and start_at > end_at:
            raise LifememError("invalid_argument", "since must not be after until.")

        def fetch(table: str, time_column: str, order: str) -> list[sqlite3.Row]:
            params: list[Any] = []
            clauses: list[str] = []
            if start_at is not None:
                clauses.append(f"{time_column} >= ?")
                params.append(start_at)
            if end_at is not None:
                clauses.append(f"{time_column} <= ?")
                params.append(end_at)
            sensitivity_clause = _sensitivity_filter("sensitivity", visible, params)
            if sensitivity_clause:
                clauses.append(sensitivity_clause.removeprefix(" AND "))
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            return self._conn.execute(
                f"SELECT * FROM {table} {where} ORDER BY {time_column} ASC, {order} ASC",
                params,
            ).fetchall()

        activities = fetch("health_activities", "started_at", "id")
        measurements = fetch("health_measurements", "measured_at", "id")
        events = fetch("health_events", "occurred_at", "id")

        by_type: dict[str, dict[str, Any]] = {}
        weekly: dict[str, dict[str, Any]] = {}
        totals = {"duration_s": 0.0, "distance_m": 0.0, "elevation_gain_m": 0.0}
        for row in activities:
            bucket = by_type.setdefault(
                row["type"],
                {"count": 0, "duration_s": 0.0, "distance_m": 0.0, "elevation_gain_m": 0.0},
            )
            bucket["count"] += 1
            for field in totals:
                value = row[field]
                if value is not None:
                    bucket[field] += float(value)
                    totals[field] += float(value)
            day = date.fromisoformat(row["started_at"][:10])
            week_start = (day - timedelta(days=day.weekday())).isoformat()
            week = weekly.setdefault(
                week_start, {"activities": 0, "duration_s": 0.0, "distance_m": 0.0}
            )
            week["activities"] += 1
            if row["duration_s"] is not None:
                week["duration_s"] += float(row["duration_s"])
            if row["distance_m"] is not None:
                week["distance_m"] += float(row["distance_m"])

        for bucket in by_type.values():
            for field in totals:
                bucket[field] = _round(bucket[field])
        for week in weekly.values():
            week["duration_s"] = _round(week["duration_s"])
            week["distance_m"] = _round(week["distance_m"])
        activity_summary = {
            "count": len(activities),
            "duration_s": _round(totals["duration_s"]),
            "distance_m": _round(totals["distance_m"]),
            "elevation_gain_m": _round(totals["elevation_gain_m"]),
            "by_type": {key: by_type[key] for key in sorted(by_type)},
            "weekly": [{"week_start": key, **weekly[key]} for key in sorted(weekly)],
        }

        measurement_groups: dict[str, list[sqlite3.Row]] = {}
        for row in measurements:
            measurement_groups.setdefault(row["kind"], []).append(row)
        measurement_summary: dict[str, dict[str, Any]] = {}
        for kind in sorted(measurement_groups):
            rows = measurement_groups[kind]
            values = [float(row["value"]) for row in rows]
            latest = rows[-1]
            unit = latest["unit"]
            if unit is None:
                unit = next(
                    (row["unit"] for row in reversed(rows) if row["unit"] is not None), None
                )
            measurement_summary[kind] = {
                "count": len(rows),
                "min": _round(min(values)),
                "max": _round(max(values)),
                "average": _round(sum(values) / len(values)),
                "sum": _round(sum(values)),
                "unit": unit,
                "latest": {
                    "id": latest["id"],
                    "measured_at": latest["measured_at"],
                    "value": latest["value"],
                    "unit": latest["unit"],
                },
            }

        event_counts: dict[str, int] = {}
        for row in events:
            event_counts[row["kind"]] = event_counts.get(row["kind"], 0) + 1

        cross_domain: dict[str, Any] = {}
        sleep_rows = measurement_groups.get(_SLEEP_KIND)
        if sleep_rows and activities:
            activity_days = {row["started_at"][:10] for row in activities}
            per_day: dict[str, list[float]] = {}
            for row in sleep_rows:
                per_day.setdefault(row["measured_at"][:10], []).append(float(row["value"]))
            on_days: list[float] = []
            rest_days: list[float] = []
            for day, values in per_day.items():
                mean = sum(values) / len(values)
                (on_days if day in activity_days else rest_days).append(mean)

            def group(values: list[float]) -> dict[str, Any]:
                if not values:
                    return {"days": 0, "average": None}
                return {"days": len(values), "average": _round(sum(values) / len(values))}

            cross_domain["sleep_vs_activity"] = {
                "measurement_kind": _SLEEP_KIND,
                "on_activity_days": group(on_days),
                "on_rest_days": group(rest_days),
            }

        with self._tx() as conn:
            bump(conn, "tool.health_summary")
        return {
            "ok": True,
            "window": {"since": start_at, "until": end_at},
            "activities": activity_summary,
            "measurements": measurement_summary,
            "events": {"count": len(events), "by_kind": dict(sorted(event_counts.items()))},
            "cross_domain": cross_domain,
        }

    # -- export / import / deletion / counts ------------------------------

    def export_data(self) -> dict[str, Any]:
        return {
            "health_activities": [
                dict(row)
                for row in self._conn.execute("SELECT * FROM health_activities ORDER BY id")
            ],
            "health_measurements": [
                dict(row)
                for row in self._conn.execute("SELECT * FROM health_measurements ORDER BY id")
            ],
            "health_events": [
                dict(row) for row in self._conn.execute("SELECT * FROM health_events ORDER BY id")
            ],
        }

    def import_data(self, data: dict[str, Any]) -> dict[str, int]:
        counts = {"health_activities": 0, "health_measurements": 0, "health_events": 0}
        with self._tx() as conn:
            for section, table in (
                ("health_activities", "health_activities"),
                ("health_measurements", "health_measurements"),
                ("health_events", "health_events"),
            ):
                rows = data.get(section, [])
                if not isinstance(rows, list):
                    raise LifememError(
                        "invalid_argument", f"export section {section!r} must be a list."
                    )
                for row in rows:
                    if not isinstance(row, dict):
                        raise LifememError(
                            "invalid_argument", f"invalid {section} entry in export."
                        )
                    columns = ", ".join(row.keys())
                    placeholders = ", ".join("?" for _ in row)
                    cursor = conn.execute(
                        f"INSERT OR IGNORE INTO {table} ({columns}) VALUES ({placeholders})",
                        list(row.values()),
                    )
                    counts[section] += max(cursor.rowcount, 0)
        return counts

    def purge_record(self, record_id: str) -> dict[str, Any]:
        if not isinstance(record_id, str) or not record_id.strip():
            raise LifememError("invalid_argument", "record id is required.")
        record_id = record_id.strip()
        table = {
            "ha_": "health_activities",
            "hm_": "health_measurements",
            "hx_": "health_events",
        }.get(record_id[:3])
        if table is None:
            raise LifememError("invalid_argument", "record id must start with ha_, hm_ or hx_.")
        with self._tx() as conn:
            deleted = conn.execute(f"DELETE FROM {table} WHERE id = ?", (record_id,)).rowcount
        if deleted == 0:
            raise LifememError("not_found", f"no health record with id {record_id!r}")
        return {"ok": True, "scope": record_id, "deleted": {table: deleted}}

    def purge_all(self) -> dict[str, int]:
        with self._tx() as conn:
            return {
                "health_activities": conn.execute("DELETE FROM health_activities").rowcount,
                "health_measurements": conn.execute("DELETE FROM health_measurements").rowcount,
                "health_events": conn.execute("DELETE FROM health_events").rowcount,
            }

    def counts(self) -> dict[str, int]:
        return {
            "health_activities": self._conn.execute(
                "SELECT COUNT(*) FROM health_activities"
            ).fetchone()[0],
            "health_measurements": self._conn.execute(
                "SELECT COUNT(*) FROM health_measurements"
            ).fetchone()[0],
            "health_events": self._conn.execute("SELECT COUNT(*) FROM health_events").fetchone()[0],
        }

    def privacy_counts(self) -> dict[str, dict[str, int]]:
        result: dict[str, dict[str, int]] = {}
        for table in ("health_activities", "health_measurements", "health_events"):
            counts = {name: 0 for name in SENSITIVITIES}
            for row in self._conn.execute(
                f"SELECT sensitivity, COUNT(*) AS n FROM {table} GROUP BY sensitivity"
            ):
                counts[row["sensitivity"]] = row["n"]
            result[table] = counts
        return result
