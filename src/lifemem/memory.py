"""Lifemem service API — the single place memory rules live.

This module has no MCP or CLI imports. The MCP server, the CLI and any future
integration (ai-job-assistant, HTTP transport, sync) call these methods.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from lifemem import config
from lifemem.documents import Documents
from lifemem.health import Health
from lifemem.models import (
    EVENT_TYPE_RE,
    MAX_BODY_CHARS,
    MAX_CORE_FACTS,
    MAX_RECALL_LIMIT,
    MAX_SOURCE_NOTE_CHARS,
    MAX_TAG_CHARS,
    MAX_TAGS,
    MAX_TITLE_CHARS,
    RECALL_TYPES,
    SENSITIVITIES,
    LifememError,
    as_of_cutoff,
    decode_value,
    encode_details,
    encode_value,
    format_value,
    new_id,
    now_iso,
    parse_instant,
    today_iso,
    utc_now,
    validate_domain,
    validate_key,
    validate_sensitivity,
    validate_source,
    validate_str_list,
    validate_text,
)
from lifemem.privacy import (
    ALL_SENSITIVITIES,
    ENV_EXPOSE,
    assert_no_secret,
    exposed_sensitivities,
    exposure_description,
    normalise_expose,
)
from lifemem.store import SCHEMA_VERSION, bump, connect, harden_db_files

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)
_SNIPPET_CHARS = 240


def _sensitivity_filter(column: str, visible: frozenset[str], params: list[Any]) -> str:
    """SQL fragment restricting rows to the sensitivities an audience may see."""
    if visible >= ALL_SENSITIVITIES:
        return ""
    allowed = sorted(visible)
    params.extend(allowed)
    return f" AND {column} IN ({','.join('?' for _ in allowed)})"


class Memory:
    """A handle on one Lifemem data directory."""

    def __init__(self, home: str | Path | None = None) -> None:
        self.home = config.data_home(home)
        self._conn = connect(self.home)

    # -- plumbing ---------------------------------------------------------

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> Memory:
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

    def _refresh_profile_file(self) -> None:
        # The local mirror is for the owner (it lives beside the database, 0600):
        # it contains every core fact, including private and health ones.
        path = config.profile_path(self.home)
        path.write_text(self.render_profile_md(expose=ALL_SENSITIVITIES), encoding="utf-8")
        config.harden_file(path)

    # -- facts ------------------------------------------------------------

    @staticmethod
    def _fact_public(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "key": row["key"],
            "value": decode_value(row["value"]),
            "domain": row["domain"],
            "core": bool(row["core"]),
            "sensitivity": row["sensitivity"],
            "valid_from": row["valid_from"],
            "source": row["source"],
            "source_note": row["source_note"],
        }

    def get_profile(
        self,
        domains: Sequence[str] | None = None,
        include_all: bool = False,
        *,
        expose: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        """Return active facts; core facts only unless include_all is true.

        ``expose`` limits results to the given sensitivities. None applies the
        configured privacy policy (LIFEMEM_EXPOSE_SENSITIVITY, default: normal).
        """
        visible = normalise_expose(expose)
        clauses = ["status = 'active'"]
        params: list[Any] = []
        if not include_all:
            clauses.append("core = 1")
        if domains:
            clean = [validate_domain(domain) for domain in domains]
            clauses.append(f"domain IN ({','.join('?' for _ in clean)})")
            params.extend(clean)
        sensitivity_clause = _sensitivity_filter("sensitivity", visible, params)
        if sensitivity_clause:
            clauses.append(sensitivity_clause.removeprefix(" AND "))
        rows = self._conn.execute(
            f"SELECT * FROM facts WHERE {' AND '.join(clauses)} ORDER BY domain, key",
            params,
        ).fetchall()
        with self._tx() as conn:
            bump(conn, "tool.get_profile")
        facts = [self._fact_public(row) for row in rows]
        return {"ok": True, "facts": facts, "count": len(facts)}

    def remember(
        self,
        key: str,
        value: Any,
        *,
        domain: str = "general",
        core: bool = False,
        sensitivity: str = "normal",
        source_note: str | None = None,
        source: str = "user",
    ) -> dict[str, Any]:
        """Create or supersede a fact. Returns created / updated / unchanged."""
        key = validate_key(key)
        domain = validate_domain(domain)
        sensitivity = validate_sensitivity(sensitivity)
        source = validate_source(source)
        if not isinstance(core, bool):
            raise LifememError("invalid_argument", "core must be true or false.")
        encoded = encode_value(value, core=core)
        assert_no_secret(encoded, field="value")
        note = (
            validate_text(
                source_note, field="source_note", max_chars=MAX_SOURCE_NOTE_CHARS, required=False
            )
            or None
        )
        assert_no_secret(note, field="source_note")
        now = now_iso()
        with self._tx() as conn:
            current = conn.execute(
                "SELECT * FROM facts WHERE key = ? AND status = 'active'", (key,)
            ).fetchone()
            if current is not None and current["value"] == encoded:
                bump(conn, "tool.remember")
                return {
                    "ok": True,
                    "status": "unchanged",
                    "key": key,
                    "fact_id": current["id"],
                    "value": decode_value(current["value"]),
                    "valid_from": current["valid_from"],
                }
            if core and not (current is not None and current["core"] == 1):
                active_core = conn.execute(
                    "SELECT COUNT(*) FROM facts WHERE status = 'active' AND core = 1"
                ).fetchone()[0]
                if active_core >= MAX_CORE_FACTS:
                    raise LifememError(
                        "core_limit",
                        f"the core profile already has {active_core} facts (max {MAX_CORE_FACTS}); "
                        "demote one with core=false or forget it first.",
                    )
            if current is not None:
                conn.execute(
                    "UPDATE facts SET status = 'superseded', valid_to = ? WHERE id = ?",
                    (now, current["id"]),
                )
            fact_id = new_id("f")
            conn.execute(
                "INSERT INTO facts (id, key, value, domain, core, sensitivity, status, source, "
                "source_note, valid_from, valid_to, supersedes, recorded_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, NULL, ?, ?)",
                (
                    fact_id,
                    key,
                    encoded,
                    domain,
                    int(core),
                    sensitivity,
                    source,
                    note,
                    now,
                    current["id"] if current is not None else None,
                    now,
                ),
            )
            bump(conn, "tool.remember")
        self._refresh_profile_file()
        created = current is None
        result: dict[str, Any] = {
            "ok": True,
            "status": "created" if created else "updated",
            "key": key,
            "fact_id": fact_id,
            "value": decode_value(encoded),
            "valid_from": now,
        }
        if not created:
            old_value = decode_value(current["value"])
            result["old_value"] = old_value
            result["note"] = f"updated {key}: {old_value!r} -> {decode_value(encoded)!r}"
        return result

    def forget(self, key: str, *, reason: str | None = None) -> dict[str, Any]:
        """Retract the active fact for key; history is preserved."""
        key = validate_key(key)
        now = now_iso()
        with self._tx() as conn:
            current = conn.execute(
                "SELECT * FROM facts WHERE key = ? AND status = 'active'", (key,)
            ).fetchone()
            if current is None:
                raise LifememError("not_found", f"no active fact with key {key!r}")
            conn.execute(
                "UPDATE facts SET status = 'retracted', valid_to = ? WHERE id = ?",
                (now, current["id"]),
            )
            bump(conn, "tool.forget")
        self._refresh_profile_file()
        result: dict[str, Any] = {
            "ok": True,
            "status": "retracted",
            "key": key,
            "old_value": decode_value(current["value"]),
            "fact_id": current["id"],
        }
        if reason:
            result["reason"] = str(reason).strip()[:MAX_SOURCE_NOTE_CHARS]
        return result

    def list_facts(
        self, *, include_history: bool = False, domain: str | None = None
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if not include_history:
            clauses.append("status = 'active'")
        if domain:
            clauses.append("domain = ?")
            params.append(validate_domain(domain))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self._conn.execute(
            f"SELECT * FROM facts {where} ORDER BY domain, key, valid_from DESC", params
        ).fetchall()
        facts = []
        for row in rows:
            item = self._fact_public(row)
            item["status"] = row["status"]
            item["valid_to"] = row["valid_to"]
            item["recorded_at"] = row["recorded_at"]
            facts.append(item)
        return facts

    # -- events -----------------------------------------------------------

    def log_event(
        self,
        event_type: str,
        title: str,
        *,
        occurred_at: str | None = None,
        details: Any = None,
        domain: str = "general",
        sensitivity: str = "normal",
        source: str = "user",
    ) -> dict[str, Any]:
        """Append a dated event to the timeline."""
        if not isinstance(event_type, str) or not EVENT_TYPE_RE.fullmatch(event_type.strip()):
            raise LifememError(
                "invalid_argument",
                "type must be a short lowercase word like applied, interview, rejection, "
                "offer, race, injury, milestone or decision.",
            )
        event_type = event_type.strip()
        title = validate_text(title, field="title", max_chars=MAX_TITLE_CHARS)
        assert_no_secret(title, field="title")
        when = parse_instant(occurred_at, field="occurred_at") if occurred_at else today_iso()
        encoded_details = encode_details(details)
        assert_no_secret(encoded_details, field="details")
        domain = validate_domain(domain)
        sensitivity = validate_sensitivity(sensitivity)
        source = validate_source(source)
        event_id = new_id("ev")
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO events (id, type, title, occurred_at, details, domain, sensitivity, "
                "source, recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    event_id,
                    event_type,
                    title,
                    when,
                    encoded_details,
                    domain,
                    sensitivity,
                    source,
                    now_iso(),
                ),
            )
            bump(conn, "tool.log_event")
        self._refresh_profile_file()
        return {"ok": True, "event_id": event_id, "occurred_at": when}

    def list_events(
        self, *, domain: str | None = None, since: str | None = None
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if domain:
            clauses.append("domain = ?")
            params.append(validate_domain(domain))
        if since:
            clauses.append("occurred_at >= ?")
            params.append(parse_instant(since, field="since"))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self._conn.execute(
            f"SELECT * FROM events {where} ORDER BY occurred_at DESC, id DESC", params
        ).fetchall()
        return [
            {
                "id": row["id"],
                "type": row["type"],
                "title": row["title"],
                "occurred_at": row["occurred_at"],
                "details": json.loads(row["details"]) if row["details"] else None,
                "domain": row["domain"],
                "sensitivity": row["sensitivity"],
                "source": row["source"],
            }
            for row in rows
        ]

    # -- notes ------------------------------------------------------------

    def add_note(
        self,
        title: str,
        body: str,
        *,
        domain: str = "general",
        tags: Sequence[str] | None = None,
        sensitivity: str = "normal",
        note_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a note, or replace the note with id note_id."""
        title = validate_text(title, field="title", max_chars=MAX_TITLE_CHARS)
        body = validate_text(body, field="body", max_chars=MAX_BODY_CHARS)
        assert_no_secret(title, field="title")
        assert_no_secret(body, field="body")
        domain = validate_domain(domain)
        sensitivity = validate_sensitivity(sensitivity)
        raw_tags = list(tags) if isinstance(tags, (list, tuple)) else tags
        clean_tags = validate_str_list(
            raw_tags,
            field="tags",
            max_items=MAX_TAGS,
            max_chars=MAX_TAG_CHARS,
        )
        assert_no_secret(" ".join(clean_tags) or None, field="tags")
        now = now_iso()
        with self._tx() as conn:
            if note_id is not None:
                existing = conn.execute("SELECT id FROM notes WHERE id = ?", (note_id,)).fetchone()
                if existing is None:
                    raise LifememError("not_found", f"no note with id {note_id!r}")
                conn.execute(
                    "UPDATE notes SET title = ?, body = ?, domain = ?, tags = ?, sensitivity = ?, "
                    "updated_at = ? WHERE id = ?",
                    (title, body, domain, json.dumps(clean_tags), sensitivity, now, note_id),
                )
                result_id, updated = note_id, True
            else:
                result_id, updated = new_id("n"), False
                conn.execute(
                    "INSERT INTO notes (id, title, body, domain, tags, sensitivity, created_at, "
                    "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        result_id,
                        title,
                        body,
                        domain,
                        json.dumps(clean_tags),
                        sensitivity,
                        now,
                        now,
                    ),
                )
            bump(conn, "tool.add_note")
        self._refresh_profile_file()
        return {"ok": True, "note_id": result_id, "updated": updated}

    def list_notes(self, *, domain: str | None = None) -> list[dict[str, Any]]:
        params: list[Any] = []
        where = ""
        if domain:
            where = "WHERE domain = ?"
            params.append(validate_domain(domain))
        rows = self._conn.execute(
            f"SELECT * FROM notes {where} ORDER BY updated_at DESC, id DESC", params
        ).fetchall()
        return [
            {
                "id": row["id"],
                "title": row["title"],
                "body": row["body"],
                "domain": row["domain"],
                "tags": json.loads(row["tags"]),
                "sensitivity": row["sensitivity"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
            for row in rows
        ]

    # -- recall -----------------------------------------------------------

    def recall(
        self,
        query: str,
        *,
        domains: Sequence[str] | None = None,
        types: Sequence[str] | None = None,
        as_of: str | None = None,
        limit: int = 10,
        expose: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        """Search facts (temporally aware), events and notes with FTS5 + recency ranking.

        ``expose`` limits results to the given sensitivities. None applies the
        configured privacy policy (LIFEMEM_EXPOSE_SENSITIVITY, default: normal).
        """
        if not isinstance(query, str) or not query.strip():
            raise LifememError("invalid_argument", "query must be a non-empty string.")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_RECALL_LIMIT
        ):
            raise LifememError(
                "invalid_argument", f"limit must be an integer from 1 to {MAX_RECALL_LIMIT}."
            )
        clean_domains = [validate_domain(domain) for domain in domains] if domains else None
        clean_types = list(types) if types else list(RECALL_TYPES)
        for kind in clean_types:
            if kind not in RECALL_TYPES:
                raise LifememError("invalid_argument", "types may only contain fact, event, note.")
        cutoff = as_of_cutoff(as_of) if as_of is not None else None
        visible = normalise_expose(expose)
        now = utc_now()
        hits: list[dict[str, Any]] = []

        match = _fts_query(query)
        if match is not None:
            if "fact" in clean_types:
                hits.extend(
                    self._recall_facts_fts(match, clean_domains, cutoff, limit, now, visible)
                )
            if "event" in clean_types:
                hits.extend(self._recall_events_fts(match, clean_domains, limit, now, visible))
            if "note" in clean_types:
                hits.extend(self._recall_notes_fts(match, clean_domains, limit, now, visible))
        if not hits:
            hits.extend(
                self._recall_like(
                    query.strip(), clean_types, clean_domains, cutoff, limit, now, visible
                )
            )

        hits.sort(key=lambda hit: (-hit["score"], hit["date"]), reverse=False)
        hits = hits[:limit]
        with self._tx() as conn:
            bump(conn, "tool.recall")
        return {"ok": True, "hits": hits}

    def _fact_hit(self, row: sqlite3.Row, score: float) -> dict[str, Any]:
        value = decode_value(row["value"])
        return {
            "type": "fact",
            "id": row["id"],
            "title": row["key"],
            "text": f"{row['key']} = {format_value(value)}",
            "domain": row["domain"],
            "date": row["valid_from"],
            "source": row["source"],
            "status": row["status"],
            "score": round(score, 3),
        }

    def _event_hit(self, row: sqlite3.Row, score: float) -> dict[str, Any]:
        text = f"{row['type']}: {row['title']}"
        if row["details"]:
            details = json.loads(row["details"])
            if isinstance(details, dict) and details:
                extra = ", ".join(f"{key}={format_value(val)}" for key, val in details.items())
            else:
                extra = format_value(details)
            text = f"{text} ({extra})"
        return {
            "type": "event",
            "id": row["id"],
            "title": row["title"],
            "text": text,
            "domain": row["domain"],
            "date": row["occurred_at"],
            "source": row["source"],
            "score": round(score, 3),
        }

    def _note_hit(self, row: sqlite3.Row, score: float) -> dict[str, Any]:
        body = " ".join(row["body"].split())
        snippet = body if len(body) <= _SNIPPET_CHARS else body[: _SNIPPET_CHARS - 1].rstrip() + "…"
        return {
            "type": "note",
            "id": row["id"],
            "title": row["title"],
            "text": snippet,
            "domain": row["domain"],
            "date": row["updated_at"],
            "source": "user",
            "score": round(score, 3),
        }

    @staticmethod
    def _recency(date_iso: str, now: datetime) -> float:
        try:
            when = datetime.fromisoformat(date_iso.replace("Z", "+00:00"))
        except ValueError:
            return 0.0
        age_days = max(0.0, (now - when).total_seconds() / 86400.0)
        return 1.0 / (1.0 + age_days / 30.0)

    def _recall_facts_fts(
        self,
        match: str,
        domains: list[str] | None,
        cutoff: str | None,
        limit: int,
        now: datetime,
        visible: frozenset[str],
    ) -> list[dict[str, Any]]:
        clauses = ["search_fts.kind = 'fact'"]
        params: list[Any] = [match]
        if cutoff is not None:
            clauses.append("f.valid_from <= ? AND (f.valid_to IS NULL OR f.valid_to > ?)")
            params.extend([cutoff, cutoff])
        else:
            clauses.append("f.status = 'active'")
        if domains:
            clauses.append(f"f.domain IN ({','.join('?' for _ in domains)})")
            params.extend(domains)
        sensitivity_clause = _sensitivity_filter("f.sensitivity", visible, params)
        if sensitivity_clause:
            clauses.append(sensitivity_clause.removeprefix(" AND "))
        params.append(limit)
        rows = self._conn.execute(
            "SELECT f.*, bm25(search_fts) AS rank FROM search_fts "
            "JOIN facts f ON f.id = search_fts.ref_id "
            f"WHERE search_fts MATCH ? AND {' AND '.join(clauses)} "
            "ORDER BY rank LIMIT ?",
            params,
        ).fetchall()
        return [
            self._fact_hit(row, -row["rank"] + self._recency(row["valid_from"], now))
            for row in rows
        ]

    def _recall_events_fts(
        self,
        match: str,
        domains: list[str] | None,
        limit: int,
        now: datetime,
        visible: frozenset[str],
    ) -> list[dict[str, Any]]:
        clauses = ["search_fts.kind = 'event'"]
        params: list[Any] = [match]
        if domains:
            clauses.append(f"e.domain IN ({','.join('?' for _ in domains)})")
            params.extend(domains)
        sensitivity_clause = _sensitivity_filter("e.sensitivity", visible, params)
        if sensitivity_clause:
            clauses.append(sensitivity_clause.removeprefix(" AND "))
        params.append(limit)
        rows = self._conn.execute(
            "SELECT e.*, bm25(search_fts) AS rank FROM search_fts "
            "JOIN events e ON e.id = search_fts.ref_id "
            f"WHERE search_fts MATCH ? AND {' AND '.join(clauses)} "
            "ORDER BY rank LIMIT ?",
            params,
        ).fetchall()
        return [
            self._event_hit(row, -row["rank"] + self._recency(row["occurred_at"], now))
            for row in rows
        ]

    def _recall_notes_fts(
        self,
        match: str,
        domains: list[str] | None,
        limit: int,
        now: datetime,
        visible: frozenset[str],
    ) -> list[dict[str, Any]]:
        clauses = ["search_fts.kind = 'note'"]
        params: list[Any] = [match]
        if domains:
            clauses.append(f"n.domain IN ({','.join('?' for _ in domains)})")
            params.extend(domains)
        sensitivity_clause = _sensitivity_filter("n.sensitivity", visible, params)
        if sensitivity_clause:
            clauses.append(sensitivity_clause.removeprefix(" AND "))
        params.append(limit)
        rows = self._conn.execute(
            "SELECT n.*, bm25(search_fts) AS rank FROM search_fts "
            "JOIN notes n ON n.id = search_fts.ref_id "
            f"WHERE search_fts MATCH ? AND {' AND '.join(clauses)} "
            "ORDER BY rank LIMIT ?",
            params,
        ).fetchall()
        return [
            self._note_hit(row, -row["rank"] + self._recency(row["updated_at"], now))
            for row in rows
        ]

    def _recall_like(
        self,
        query: str,
        types: list[str],
        domains: list[str] | None,
        cutoff: str | None,
        limit: int,
        now: datetime,
        visible: frozenset[str],
    ) -> list[dict[str, Any]]:
        """Fallback for queries FTS cannot match (partial words, punctuation)."""
        escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        hits: list[dict[str, Any]] = []
        if "fact" in types:
            clauses = ["(key LIKE ? ESCAPE '\\' OR value LIKE ? ESCAPE '\\')"]
            params: list[Any] = [pattern, pattern]
            if cutoff is not None:
                clauses.append("valid_from <= ? AND (valid_to IS NULL OR valid_to > ?)")
                params.extend([cutoff, cutoff])
            else:
                clauses.append("status = 'active'")
            if domains:
                clauses.append(f"domain IN ({','.join('?' for _ in domains)})")
                params.extend(domains)
            sensitivity_clause = _sensitivity_filter("sensitivity", visible, params)
            if sensitivity_clause:
                clauses.append(sensitivity_clause.removeprefix(" AND "))
            params.append(limit)
            rows = self._conn.execute(
                f"SELECT * FROM facts WHERE {' AND '.join(clauses)} "
                "ORDER BY valid_from DESC LIMIT ?",
                params,
            ).fetchall()
            hits.extend(
                self._fact_hit(row, 0.5 + self._recency(row["valid_from"], now)) for row in rows
            )
        if "event" in types:
            clauses = [
                "(title LIKE ? ESCAPE '\\' OR details LIKE ? ESCAPE '\\' "
                "OR type LIKE ? ESCAPE '\\')"
            ]
            params = [pattern, pattern, pattern]
            if domains:
                clauses.append(f"domain IN ({','.join('?' for _ in domains)})")
                params.extend(domains)
            sensitivity_clause = _sensitivity_filter("sensitivity", visible, params)
            if sensitivity_clause:
                clauses.append(sensitivity_clause.removeprefix(" AND "))
            params.append(limit)
            rows = self._conn.execute(
                f"SELECT * FROM events WHERE {' AND '.join(clauses)} "
                "ORDER BY occurred_at DESC LIMIT ?",
                params,
            ).fetchall()
            hits.extend(
                self._event_hit(row, 0.5 + self._recency(row["occurred_at"], now)) for row in rows
            )
        if "note" in types:
            clauses = ["(title LIKE ? ESCAPE '\\' OR body LIKE ? ESCAPE '\\')"]
            params = [pattern, pattern]
            if domains:
                clauses.append(f"domain IN ({','.join('?' for _ in domains)})")
                params.extend(domains)
            sensitivity_clause = _sensitivity_filter("sensitivity", visible, params)
            if sensitivity_clause:
                clauses.append(sensitivity_clause.removeprefix(" AND "))
            params.append(limit)
            rows = self._conn.execute(
                f"SELECT * FROM notes WHERE {' AND '.join(clauses)} "
                "ORDER BY updated_at DESC LIMIT ?",
                params,
            ).fetchall()
            hits.extend(
                self._note_hit(row, 0.5 + self._recency(row["updated_at"], now)) for row in rows
            )
        return hits

    # -- profile rendering ------------------------------------------------

    def render_profile_md(self, *, expose: Sequence[str] | None = None) -> str:
        """Markdown profile of core facts visible to the given sensitivities.

        None applies the configured privacy policy (LIFEMEM_EXPOSE_SENSITIVITY).
        Counts in the header are computed over visible records only.
        """
        visible = normalise_expose(expose)
        fact_params: list[Any] = []
        fact_filter = _sensitivity_filter("sensitivity", visible, fact_params)
        rows = self._conn.execute(
            "SELECT * FROM facts WHERE status = 'active' AND core = 1"
            f"{fact_filter} ORDER BY domain, key",
            fact_params,
        ).fetchall()
        event_params: list[Any] = []
        event_filter = _sensitivity_filter("sensitivity", visible, event_params)
        event_count = self._conn.execute(
            f"SELECT COUNT(*) FROM events WHERE 1 = 1{event_filter}", event_params
        ).fetchone()[0]
        note_params: list[Any] = []
        note_filter = _sensitivity_filter("sensitivity", visible, note_params)
        note_count = self._conn.execute(
            f"SELECT COUNT(*) FROM notes WHERE 1 = 1{note_filter}", note_params
        ).fetchone()[0]
        lines = [
            "# Lifemem profile",
            "",
            f"_Updated {now_iso()} · {len(rows)} core facts · "
            f"{event_count} events · {note_count} notes_",
            "",
        ]
        if not rows:
            lines.append(
                "_No core facts yet. Use `lifemem remember KEY VALUE --core` "
                "or ask your AI to remember something._"
            )
            lines.append("")
            return "\n".join(lines)
        current_domain = None
        for row in rows:
            if row["domain"] != current_domain:
                current_domain = row["domain"]
                lines.extend([f"## {current_domain}", ""])
            since = row["valid_from"][:10]
            lines.append(
                f"- **{row['key']}** — {format_value(decode_value(row['value']))} "
                f"_(since {since}, source: {row['source']}, `{row['id']}`)_"
            )
        lines.append("")
        return "\n".join(lines)

    # -- export / import / purge / stats ----------------------------------

    def export_data(self) -> dict[str, Any]:
        facts = [
            dict(row) for row in self._conn.execute("SELECT * FROM facts ORDER BY key, valid_from")
        ]
        events = [
            dict(row) for row in self._conn.execute("SELECT * FROM events ORDER BY occurred_at")
        ]
        notes = [dict(row) for row in self._conn.execute("SELECT * FROM notes ORDER BY created_at")]
        with Documents(self.home) as documents:
            document_data = documents.export_data()
        with Health(self.home) as health:
            health_data = health.export_data()
        return {
            "format": "lifemem-export",
            "version": SCHEMA_VERSION,
            "exported_at": now_iso(),
            "facts": facts,
            "events": events,
            "notes": notes,
            **document_data,
            **health_data,
        }

    def import_data(self, data: Any) -> dict[str, Any]:
        if not isinstance(data, dict) or data.get("format") != "lifemem-export":
            raise LifememError(
                "invalid_argument", "not a Lifemem export file (missing format marker)."
            )
        version = data.get("version")
        if version not in (1, 2, SCHEMA_VERSION):
            raise LifememError(
                "invalid_argument",
                f"unsupported export version {version!r}; expected 1, 2 or {SCHEMA_VERSION}.",
            )
        counts = {"facts": 0, "events": 0, "notes": 0}
        with self._tx() as conn:
            for section, table in (("facts", "facts"), ("events", "events"), ("notes", "notes")):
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
        if version >= 2:
            with Documents(self.home) as documents:
                counts.update(documents.import_data(data))
        if version >= 3:
            with Health(self.home) as health:
                counts.update(health.import_data(data))
        self._refresh_profile_file()
        return {"ok": True, "imported": counts}

    def purge(self, key: str | None = None) -> dict[str, Any]:
        """Hard-delete one key's full fact history, or everything."""
        with self._tx() as conn:
            if key is not None:
                key = validate_key(key)
                deleted = conn.execute("DELETE FROM facts WHERE key = ?", (key,)).rowcount
                result = {"ok": True, "scope": key, "deleted": {"facts": deleted}}
            else:
                result = {
                    "ok": True,
                    "scope": "all",
                    "deleted": {
                        "facts": conn.execute("DELETE FROM facts").rowcount,
                        "events": conn.execute("DELETE FROM events").rowcount,
                        "notes": conn.execute("DELETE FROM notes").rowcount,
                    },
                }
        if key is None:
            with Documents(self.home) as documents:
                result["deleted"].update(documents.purge_all())
            with Health(self.home) as health:
                result["deleted"].update(health.purge_all())
        self._refresh_profile_file()
        return result

    def counts(self) -> dict[str, int]:
        row = self._conn.execute(
            "SELECT "
            "(SELECT COUNT(*) FROM facts WHERE status = 'active') AS active_facts, "
            "(SELECT COUNT(*) FROM facts WHERE status = 'active' AND core = 1) AS core_facts, "
            "(SELECT COUNT(*) FROM facts WHERE status != 'active') AS historical_facts, "
            "(SELECT COUNT(*) FROM events) AS events, "
            "(SELECT COUNT(*) FROM notes) AS notes"
        ).fetchone()
        return dict(row)

    def stats_snapshot(self) -> dict[str, Any]:
        calls = {
            row["name"].removeprefix("tool."): row["value"]
            for row in self._conn.execute(
                "SELECT name, value FROM stats WHERE name LIKE 'tool.%' ORDER BY name"
            )
        }
        return {"home": str(self.home), "content": self.counts(), "calls": calls}

    def privacy_report(self) -> dict[str, Any]:
        """Owner-facing summary of what AI clients may see and what is withheld."""
        exposed = exposed_sensitivities()

        def breakdown(table: str, where: str = "") -> dict[str, int]:
            counts = {name: 0 for name in SENSITIVITIES}
            for row in self._conn.execute(
                f"SELECT sensitivity, COUNT(*) AS n FROM {table} {where} GROUP BY sensitivity"
            ):
                counts[row["sensitivity"]] = row["n"]
            return counts

        facts = breakdown("facts", "WHERE status = 'active'")
        events = breakdown("events")
        notes = breakdown("notes")
        health = {
            "activities": breakdown("health_activities"),
            "measurements": breakdown("health_measurements"),
            "events": breakdown("health_events"),
        }

        def withheld(counts: dict[str, int]) -> int:
            return sum(count for name, count in counts.items() if name not in exposed)

        total_withheld = withheld(facts) + withheld(events) + withheld(notes)
        for table in health.values():
            total_withheld += withheld(table)

        return {
            "ok": True,
            "policy_env": ENV_EXPOSE,
            "exposed_to_ai": sorted(exposed),
            "withheld_from_ai": total_withheld,
            "description": exposure_description(exposed),
            "content": {"facts": facts, "events": events, "notes": notes, "health": health},
        }


def _fts_query(query: str) -> str | None:
    tokens = [token for token in _TOKEN_RE.findall(query) if 0 < len(token) <= 64][:12]
    if not tokens:
        return None
    return " OR ".join('"' + token.replace('"', '""') + '"' for token in tokens)
