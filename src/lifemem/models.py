"""Validation rules, errors and date helpers for Lifemem."""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime
from typing import Any

KEY_SEGMENT_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
DOMAIN_RE = re.compile(r"^[a-z][a-z0-9_-]{0,39}$")
EVENT_TYPE_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,39}$")
SOURCE_RE = re.compile(r"^[a-z][a-z0-9_-]{0,19}$")
DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

MAX_VALUE_CHARS = 2000
MAX_CORE_VALUE_CHARS = 200
MAX_CORE_FACTS = 60
MAX_TITLE_CHARS = 200
MAX_BODY_CHARS = 50_000
MAX_DETAILS_CHARS = 4000
MAX_SOURCE_NOTE_CHARS = 300
MAX_TAGS = 20
MAX_TAG_CHARS = 30
MAX_RECALL_LIMIT = 25
MAX_LIST_CHARS = 100

SENSITIVITIES = ("normal", "private", "health")
RECALL_TYPES = ("fact", "event", "note")
SOURCES = ("user", "cli", "cv", "garmin", "import", "demo", "mcp")
DEFAULT_DOMAINS = ("identity", "career", "fitness", "health", "preference", "goal", "general")


class LifememError(Exception):
    """A user-facing error with a stable machine-readable code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def utc_now() -> datetime:
    return datetime.now(UTC)


def iso(moment: datetime) -> str:
    """Canonical UTC timestamp with microsecond precision (sorts lexicographically)."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def now_iso() -> str:
    return iso(utc_now())


def today_iso() -> str:
    return f"{utc_now().strftime('%Y-%m-%d')}T00:00:00.000000Z"


def _parse_date_only(text: str, field: str) -> str:
    try:
        date.fromisoformat(text)
    except ValueError as exc:
        raise LifememError("invalid_argument", f"{field} is not a valid date: {text!r}") from exc
    return text


def _parse_datetime(text: str, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise LifememError(
            "invalid_argument",
            f"{field} must be an ISO date like 2026-12-28 or an ISO timestamp: {text!r}",
        ) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def parse_instant(value: str | datetime, *, field: str = "date") -> str:
    """Accept YYYY-MM-DD or ISO-8601 and return a canonical UTC instant."""
    if isinstance(value, datetime):
        return iso(value)
    if not isinstance(value, str) or not value.strip():
        raise LifememError("invalid_argument", f"{field} must be an ISO date like 2026-12-28.")
    text = value.strip()
    if DATE_ONLY_RE.fullmatch(text):
        _parse_date_only(text, field)
        return f"{text}T00:00:00.000000Z"
    return iso(_parse_datetime(text, field))


def as_of_cutoff(value: str) -> str:
    """End-of-day for a date-only value, otherwise the exact instant."""
    if not isinstance(value, str) or not value.strip():
        raise LifememError("invalid_argument", "as_of must be an ISO date like 2026-12-28.")
    text = value.strip()
    if DATE_ONLY_RE.fullmatch(text):
        _parse_date_only(text, "as_of")
        return f"{text}T23:59:59.999999Z"
    return iso(_parse_datetime(text, "as_of"))


def validate_key(key: Any) -> str:
    valid = (
        isinstance(key, str)
        and 1 <= len(key) <= 64
        and all(KEY_SEGMENT_RE.fullmatch(part) for part in key.split("."))
    )
    if not valid:
        raise LifememError(
            "invalid_key",
            "key must be dotted lowercase segments of letters, digits, '_' or '-' "
            "(1-64 characters total, for example device.watch or goal.running.half_marathon).",
        )
    return key


def validate_domain(domain: Any) -> str:
    if not isinstance(domain, str) or not DOMAIN_RE.fullmatch(domain):
        raise LifememError(
            "invalid_argument",
            "domain must be a short lowercase word like identity, career, fitness, "
            "health, preference, goal or general.",
        )
    return domain


def validate_sensitivity(sensitivity: Any) -> str:
    if sensitivity not in SENSITIVITIES:
        raise LifememError(
            "invalid_argument", f"sensitivity must be one of: {', '.join(SENSITIVITIES)}."
        )
    return sensitivity


def validate_source(source: Any) -> str:
    if not isinstance(source, str) or not SOURCE_RE.fullmatch(source):
        raise LifememError("invalid_argument", "source must be a short lowercase identifier.")
    return source


def validate_text(value: Any, *, field: str, max_chars: int, required: bool = True) -> str:
    if value is None:
        if required:
            raise LifememError("invalid_argument", f"{field} is required.")
        return ""
    if not isinstance(value, str):
        raise LifememError("invalid_argument", f"{field} must be a string.")
    text = value.strip()
    if required and not text:
        raise LifememError("invalid_argument", f"{field} must not be empty.")
    if len(text) > max_chars:
        raise LifememError(
            "too_large", f"{field} is {len(text)} characters; the limit is {max_chars}."
        )
    return text


def validate_str_list(value: Any, *, field: str, max_items: int, max_chars: int) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise LifememError("invalid_argument", f"{field} must be a list of strings.")
    if len(value) > max_items:
        raise LifememError("invalid_argument", f"{field} accepts at most {max_items} items.")
    cleaned: list[str] = []
    for item in value:
        text = item.strip()
        if not text:
            continue
        if len(text) > max_chars:
            raise LifememError(
                "too_large", f"{field} items must be at most {max_chars} characters."
            )
        cleaned.append(text)
    return cleaned


def encode_value(value: Any, *, core: bool = False) -> str:
    if value is None:
        raise LifememError(
            "invalid_argument",
            "value must not be null; use forget(key) to retract a fact instead.",
        )
    try:
        encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise LifememError(
            "invalid_argument",
            "value must be JSON-serializable: a string, number, boolean, list or object.",
        ) from exc
    if len(encoded) > MAX_VALUE_CHARS:
        raise LifememError(
            "too_large", f"value is {len(encoded)} characters; the limit is {MAX_VALUE_CHARS}."
        )
    if core and len(encoded) > MAX_CORE_VALUE_CHARS:
        raise LifememError(
            "too_large",
            f"core facts must be at most {MAX_CORE_VALUE_CHARS} characters so get_profile() "
            "stays small; store long text with add_note() or remember(core=false).",
        )
    return encoded


def decode_value(encoded: str) -> Any:
    try:
        return json.loads(encoded)
    except (TypeError, json.JSONDecodeError):
        return encoded


def format_value(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def encode_details(details: Any) -> str | None:
    if details is None:
        return None
    try:
        encoded = json.dumps(details, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise LifememError(
            "invalid_argument", "details must be JSON-serializable (an object, list or string)."
        ) from exc
    if len(encoded) > MAX_DETAILS_CHARS:
        raise LifememError(
            "too_large", f"details is {len(encoded)} characters; the limit is {MAX_DETAILS_CHARS}."
        )
    return encoded


def new_id(prefix: str, moment: datetime | None = None) -> str:
    import secrets

    stamp = (moment or utc_now()).astimezone(UTC).strftime("%Y%m%dT%H%M%S")
    return f"{prefix}_{stamp}_{secrets.token_hex(3)}"
