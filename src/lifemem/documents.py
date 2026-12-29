"""Generic document memory: original files, immutable versions, pages and citations.

This module has no MCP or CLI imports. Documents are stored as stable logical
records with immutable versions. Original bytes are kept content-addressed under
``~/.lifemem/documents/`` so citations stay resolvable after a source changes.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import re
import secrets
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Any

from lifemem import config
from lifemem.models import (
    MAX_TITLE_CHARS,
    LifememError,
    new_id,
    now_iso,
    utc_now,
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

KIND_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
DOC_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_.:/@-]{0,127}$")
LANGUAGE_RE = re.compile(r"^[a-z]{2,3}(?:-[a-z0-9]{2,8})?$")
TOKEN_RE = re.compile(r"\w+", re.UNICODE)

MAX_DOCUMENT_CHARS = 2_000_000
MAX_PAGE_CHARS = 4_000
MAX_SNIPPET_CHARS = 800
MAX_SEARCH_LIMIT = 20
MAX_LIST_LIMIT = 50
MAX_METADATA_CHARS = 20_000
JSON_KINDS = frozenset({"json", "cv", "cv_report"})
DEFAULT_SENSITIVITY = {"cv": "private", "cv_report": "private"}


def _escape_pointer(part: str) -> str:
    return part.replace("~", "~0").replace("/", "~1")


def _label(key: str) -> str:
    return key.replace("_", " ").strip().capitalize()


def _render_value(value: Any, indent: int = 0) -> str:
    pad = " " * indent
    if isinstance(value, dict):
        lines: list[str] = []
        for key, item in value.items():
            if isinstance(item, (dict, list)) and item:
                lines.append(f"{pad}{_label(str(key))}:")
                lines.append(_render_value(item, indent + 2))
            elif item not in (None, "", [], {}):
                lines.append(f"{pad}{_label(str(key))}: {_scalar(item)}")
        return "\n".join(lines)
    if isinstance(value, list):
        lines = []
        for item in value:
            if isinstance(item, (dict, list)):
                rendered = _render_value(item, indent + 2).strip()
                lines.append(f"{pad}-")
                lines.append(f"{pad}  {rendered}")
            elif item not in (None, ""):
                lines.append(f"{pad}- {_scalar(item)}")
        return "\n".join(lines)
    return f"{pad}{_scalar(value)}"


def _scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return ""
    return str(value)


def _chunk_text(anchor: str, text: str) -> list[tuple[str, str]]:
    """Split long rendered text into page-sized chunks with stable anchors."""
    text = text.strip()
    if not text:
        return []
    if len(text) <= MAX_PAGE_CHARS:
        return [(anchor, text)]
    chunks: list[str] = []
    remaining = text
    while len(remaining) > MAX_PAGE_CHARS:
        cut = remaining.rfind("\n\n", 0, MAX_PAGE_CHARS + 1)
        if cut < MAX_PAGE_CHARS // 2:
            cut = remaining.rfind("\n", 0, MAX_PAGE_CHARS + 1)
        if cut < MAX_PAGE_CHARS // 2:
            cut = remaining.rfind(" ", 0, MAX_PAGE_CHARS + 1)
        if cut <= 0:
            cut = MAX_PAGE_CHARS
        chunks.append(remaining[:cut].rstrip())
        remaining = remaining[cut:].lstrip()
    if remaining:
        chunks.append(remaining)
    return [
        (anchor if i == 0 else f"{anchor}#part-{i + 1}", chunk) for i, chunk in enumerate(chunks)
    ]


def _json_pages(value: Any) -> list[tuple[str, str]]:
    pages: list[tuple[str, str]] = []
    if not isinstance(value, dict):
        pages.extend(_chunk_text("/", _render_value(value)))
        return pages
    for key, item in value.items():
        anchor = f"/{_escape_pointer(str(key))}"
        heading = _label(str(key))
        if isinstance(item, list) and item and all(isinstance(x, dict) for x in item):
            for index, element in enumerate(item):
                text = f"{heading} [{index + 1}]\n{_render_value(element)}"
                pages.extend(_chunk_text(f"{anchor}/{index}", text))
        elif item in (None, "", [], {}):
            continue
        else:
            text = f"{heading}\n{_render_value(item)}"
            pages.extend(_chunk_text(anchor, text))
    if not pages:
        pages.extend(_chunk_text("/", _render_value(value)))
    return pages


def _text_pages(text: str) -> list[tuple[str, str]]:
    """Split plain text on blank lines into bounded pages."""
    blocks = [block.strip() for block in re.split(r"\n\s*\n", text) if block.strip()]
    if not blocks:
        return []
    pages: list[tuple[str, str]] = []
    current: list[str] = []
    size = 0
    for block in blocks:
        addition = len(block) + (2 if current else 0)
        if current and size + addition > MAX_PAGE_CHARS:
            pages.extend(_chunk_text(f"part-{len(pages) + 1}", "\n\n".join(current)))
            current = []
            size = 0
        current.append(block)
        size += addition
    if current:
        pages.extend(_chunk_text(f"part-{len(pages) + 1}", "\n\n".join(current)))
    return pages


def _validate_kind(kind: Any) -> str:
    if not isinstance(kind, str) or not KIND_RE.fullmatch(kind):
        raise LifememError(
            "invalid_argument",
            "kind must be a short lowercase identifier such as text, cv, job_description "
            "or cv_report.",
        )
    return kind


def _validate_doc_key(key: Any) -> str:
    if not isinstance(key, str) or not DOC_KEY_RE.fullmatch(key):
        raise LifememError(
            "invalid_argument",
            "key must start with a lowercase letter or digit and contain lowercase letters, "
            "digits, '_', '.', ':', '/', '@' or '-' (max 128 characters).",
        )
    return key


def _validate_date(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise LifememError("invalid_argument", "doc_date must be an ISO date like 2026-12-28.")
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise LifememError(
            "invalid_argument", "doc_date must be an ISO date like 2026-12-28."
        ) from exc
    return value


def _validate_language(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not LANGUAGE_RE.fullmatch(value.lower()):
        raise LifememError("invalid_argument", "language must be a short code like en or hu.")
    return value.lower()


def _encode_metadata(metadata: Any) -> str:
    if metadata is None:
        return "{}"
    if not isinstance(metadata, dict):
        raise LifememError("invalid_argument", "metadata must be a JSON object.")
    try:
        encoded = json.dumps(metadata, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise LifememError("invalid_argument", "metadata must be JSON-serializable.") from exc
    if len(encoded) > MAX_METADATA_CHARS:
        raise LifememError(
            "too_large", f"metadata is {len(encoded)} characters; limit {MAX_METADATA_CHARS}."
        )
    assert_no_secret(encoded, field="metadata")
    return encoded


def _decode_json(raw: str, field: str = "metadata") -> dict[str, Any]:
    try:
        value = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def _hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _fts_query(query: str) -> str | None:
    tokens = [token for token in TOKEN_RE.findall(query) if 0 < len(token) <= 64][:12]
    if not tokens:
        return None
    return " OR ".join('"' + token.replace('"', '""') + '"' for token in tokens)


def _snippet(text: str, query: str) -> str:
    flat = " ".join(text.split())
    if len(flat) <= MAX_SNIPPET_CHARS:
        return flat
    tokens = [token.lower() for token in TOKEN_RE.findall(query)]
    lower = flat.lower()
    positions = [lower.find(token) for token in tokens if token and lower.find(token) >= 0]
    start = max(0, (min(positions) if positions else 0) - MAX_SNIPPET_CHARS // 4)
    end = min(len(flat), start + MAX_SNIPPET_CHARS)
    prefix = "…" if start else ""
    suffix = "…" if end < len(flat) else ""
    return prefix + flat[start:end].strip() + suffix


def _sensitivity_filter(column: str, visible: frozenset[str], params: list[Any]) -> str:
    if visible >= ALL_SENSITIVITIES:
        return ""
    allowed = sorted(visible)
    params.extend(allowed)
    return f" AND {column} IN ({','.join('?' for _ in allowed)})"


def _recency(iso: str, now: Any) -> float:
    try:
        from datetime import datetime

        when = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    age_days = max(0.0, (now - when).total_seconds() / 86400.0)
    return 1.0 / (1.0 + age_days / 30.0)


def _report_extract(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    extracted: dict[str, Any] = {}
    summary: dict[str, Any] = {}
    mappings = {
        "match_percent": "match_percent",
        "must_have_percent": "must_have_percent",
        "final_page_count": "final_page_count",
    }
    for source, target in mappings.items():
        item = value.get(source)
        if isinstance(item, (int, float)) and not isinstance(item, bool):
            summary[target] = item
    for source, target in (
        ("critical_gap_ids", "critical_gap_count"),
        ("warnings", "warnings_count"),
    ):
        item = value.get(source)
        if isinstance(item, list):
            summary[target] = len(item)
    for source, target in (
        ("profile_fingerprint", "profile_fingerprint"),
        ("job_fingerprint", "job_fingerprint"),
        ("label", "label"),
        ("source_cv_sha256", "source_cv_sha256"),
        ("source_cv_ref", "source_cv_ref"),
    ):
        item = value.get(source)
        if isinstance(item, str) and item:
            extracted[target] = item[:300]
    schema_version = value.get("source_cv_schema_version")
    if isinstance(schema_version, int) and not isinstance(schema_version, bool):
        extracted["source_cv_schema_version"] = schema_version
    if summary:
        extracted["report_summary"] = summary
    return extracted


class Documents:
    """A handle on the document knowledge base in one Lifemem data directory."""

    def __init__(self, home: str | Path | None = None) -> None:
        self.home = config.data_home(home)
        self._conn = connect(self.home)

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> Documents:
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

    # -- parsing -----------------------------------------------------------

    def _parse(
        self, raw: bytes, kind: str, metadata: dict[str, Any]
    ) -> tuple[str, list[tuple[str, str]], dict[str, Any], str]:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise LifememError(
                "invalid_argument",
                "v0.2 document import supports UTF-8 text and JSON files only.",
            ) from exc
        if len(text) > MAX_DOCUMENT_CHARS:
            raise LifememError(
                "too_large",
                f"document is {len(text)} characters; the limit is {MAX_DOCUMENT_CHARS}.",
            )
        assert_no_secret(text, field="content")
        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        extracted: dict[str, Any] = {}
        if kind in JSON_KINDS:
            try:
                value = json.loads(normalized)
            except json.JSONDecodeError as exc:
                raise LifememError(
                    "invalid_argument", f"{kind} content must be valid JSON: {exc.msg}."
                ) from exc
            canonical = json.dumps(
                value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode("utf-8")
            content_hash = _hash_bytes(canonical)
            pages = _json_pages(value)
            if kind == "cv_report":
                extracted = _report_extract(value)
        else:
            content_hash = _hash_bytes(normalized.encode("utf-8"))
            pages = _text_pages(normalized)
        if not pages:
            raise LifememError("invalid_argument", "document content is empty.")
        assert_no_secret("\n".join(page[1] for page in pages), field="content")
        return content_hash, pages, extracted, normalized

    # -- blobs -------------------------------------------------------------

    def _store_blob(self, raw: bytes) -> str:
        sha = _hash_bytes(raw)
        directory = config.ensure_documents_dir(self.home)
        path = directory / sha
        if not path.exists():
            temporary = directory / f".{sha}.{secrets.token_hex(4)}.tmp"
            temporary.write_bytes(raw)
            config.harden_file(temporary)
            temporary.replace(path)
        config.harden_file(path)
        return sha

    def _read_blob(self, sha: str) -> bytes:
        return (config.documents_path(self.home) / sha).read_bytes()

    def _drop_unreferenced_blob(self, sha: str) -> None:
        count = self._conn.execute(
            "SELECT COUNT(*) FROM document_versions WHERE blob_sha256 = ?", (sha,)
        ).fetchone()[0]
        if count == 0:
            with contextlib.suppress(OSError):
                (config.documents_path(self.home) / sha).unlink()

    # -- adding and versioning --------------------------------------------

    def _add_bytes(
        self,
        raw: bytes,
        *,
        title: str,
        kind: str,
        key: str | None,
        sensitivity: str | None,
        metadata: dict[str, Any] | None,
        doc_date: str | None,
        language: str | None,
        source: str,
    ) -> dict[str, Any]:
        kind = _validate_kind(kind)
        title = validate_text(title, field="title", max_chars=MAX_TITLE_CHARS)
        assert_no_secret(title, field="title")
        sensitivity = validate_sensitivity(sensitivity or DEFAULT_SENSITIVITY.get(kind, "normal"))
        source = validate_source(source)
        doc_date = _validate_date(doc_date)
        language = _validate_language(language)
        key = _validate_doc_key(key) if key is not None else None
        base_metadata = metadata or {}
        _encode_metadata(base_metadata)
        content_hash, pages, extracted, _text = self._parse(raw, kind, base_metadata)
        merged_metadata = {**base_metadata, **extracted}
        encoded_metadata = _encode_metadata(merged_metadata)
        blob_sha = self._store_blob(raw)
        now = now_iso()
        doc_id = new_id("d")
        if key is None:
            key = f"auto:{doc_id}"

        with self._tx() as conn:
            document = conn.execute("SELECT * FROM documents WHERE key = ?", (key,)).fetchone()
            if document is not None and document["kind"] != kind:
                raise LifememError(
                    "invalid_argument",
                    f"key {key!r} already belongs to a document of kind {document['kind']!r}.",
                )
            if document is None:
                conn.execute(
                    "INSERT INTO documents (id, kind, key, title, sensitivity, metadata, "
                    "current_version, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?)",
                    (doc_id, kind, key, title, sensitivity, encoded_metadata, now, now),
                )
                existing_version = None
                version_number = 1
                status = "created"
            else:
                doc_id = document["id"]
                existing_version = conn.execute(
                    "SELECT * FROM document_versions WHERE document_id = ? AND content_hash = ?",
                    (doc_id, content_hash),
                ).fetchone()
                if existing_version is not None:
                    conn.execute(
                        "UPDATE documents SET title = ?, sensitivity = ?, metadata = ?, "
                        "current_version = ?, updated_at = ? WHERE id = ?",
                        (
                            title,
                            sensitivity,
                            encoded_metadata,
                            existing_version["version"],
                            now,
                            doc_id,
                        ),
                    )
                    changed = (
                        document["title"] != title
                        or document["sensitivity"] != sensitivity
                        or document["metadata"] != encoded_metadata
                        or document["current_version"] != existing_version["version"]
                    )
                    bump_if = "tool.add_document" if changed else None
                    if bump_if:
                        bump(conn, bump_if)
                    return {
                        "ok": True,
                        "status": "updated" if changed else "unchanged",
                        "document_id": doc_id,
                        "key": key,
                        "version": existing_version["version"],
                        "version_id": existing_version["id"],
                        "page_count": conn.execute(
                            "SELECT COUNT(*) FROM document_pages WHERE version_id = ?",
                            (existing_version["id"],),
                        ).fetchone()[0],
                    }
                version_number = conn.execute(
                    "SELECT COALESCE(MAX(version), 0) + 1 FROM document_versions "
                    "WHERE document_id = ?",
                    (doc_id,),
                ).fetchone()[0]
                status = "updated"

            version_id = new_id("dv")
            conn.execute(
                "INSERT INTO document_versions (id, document_id, version, sha256, blob_sha256, "
                "content_hash, source, doc_date, language, metadata, added_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    version_id,
                    doc_id,
                    version_number,
                    blob_sha,
                    blob_sha,
                    content_hash,
                    source,
                    doc_date,
                    language,
                    encoded_metadata,
                    now,
                ),
            )
            for page_number, (anchor, text) in enumerate(pages, start=1):
                conn.execute(
                    "INSERT INTO document_pages "
                    "(version_id, page, anchor, text, method, confidence) "
                    "VALUES (?, ?, ?, ?, 'text', NULL)",
                    (version_id, page_number, anchor, text),
                )
            conn.execute(
                "UPDATE documents SET title = ?, sensitivity = ?, metadata = ?, "
                "current_version = ?, updated_at = ? WHERE id = ?",
                (title, sensitivity, encoded_metadata, version_number, now, doc_id),
            )
            bump(conn, "tool.add_document")
        return {
            "ok": True,
            "status": status,
            "document_id": doc_id,
            "key": key,
            "version": version_number,
            "version_id": version_id,
            "page_count": len(pages),
        }

    def add_document(
        self,
        title: str,
        kind: str,
        content: str,
        *,
        key: str | None = None,
        sensitivity: str | None = None,
        metadata: dict[str, Any] | None = None,
        doc_date: str | None = None,
        language: str | None = None,
        source: str = "mcp",
    ) -> dict[str, Any]:
        """Remember supplied text/JSON as a document, adding a version for an existing key."""
        if not isinstance(content, str):
            raise LifememError("invalid_argument", "content must be a string.")
        return self._add_bytes(
            content.encode("utf-8"),
            title=title,
            kind=kind,
            key=key,
            sensitivity=sensitivity,
            metadata=metadata,
            doc_date=doc_date,
            language=language,
            source=source,
        )

    def add_file(
        self,
        path: str | Path,
        kind: str,
        *,
        title: str | None = None,
        key: str | None = None,
        sensitivity: str | None = None,
        metadata: dict[str, Any] | None = None,
        doc_date: str | None = None,
        language: str | None = None,
        source: str = "cli",
    ) -> dict[str, Any]:
        """Read a local UTF-8/JSON file and remember it as a document."""
        file_path = Path(path).expanduser().resolve()
        if not file_path.is_file():
            raise LifememError("not_found", f"file not found: {file_path}")
        try:
            raw = file_path.read_bytes()
        except OSError as exc:
            raise LifememError("invalid_argument", f"cannot read {file_path}: {exc}") from exc
        if title is None:
            title = file_path.stem
        if key is None:
            key = f"file:{file_path.stem}:{hashlib.sha256(str(file_path).encode()).hexdigest()[:8]}"
        return self._add_bytes(
            raw,
            title=title,
            kind=kind,
            key=key,
            sensitivity=sensitivity,
            metadata=metadata,
            doc_date=doc_date,
            language=language,
            source=source,
        )

    # -- tracked file sources ---------------------------------------------

    def track(
        self,
        path: str | Path,
        kind: str,
        *,
        key: str | None = None,
        title: str | None = None,
        sensitivity: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Bind a local file to a stable document and import its current version."""
        file_path = Path(path).expanduser().resolve()
        if not file_path.is_file():
            raise LifememError("not_found", f"file not found: {file_path}")
        kind = _validate_kind(kind)
        encoded = _encode_metadata(metadata or {})
        existing = self._conn.execute(
            "SELECT * FROM document_sources WHERE path = ?", (str(file_path),)
        ).fetchone()
        if existing is not None:
            document = self._conn.execute(
                "SELECT * FROM documents WHERE id = ?", (existing["document_id"],)
            ).fetchone()
            result = self.add_file(
                file_path,
                kind,
                title=document["title"] if document else title,
                key=document["key"] if document else key,
                sensitivity=(
                    sensitivity
                    if sensitivity is not None
                    else (document["sensitivity"] if document else None)
                ),
                metadata=metadata,
                source="tracked",
            )
            with self._tx() as conn:
                conn.execute(
                    "UPDATE document_sources SET document_id = ?, kind = ?, metadata = ? "
                    "WHERE id = ?",
                    (result["document_id"], kind, encoded, existing["id"]),
                )
            self._finish_source_sync(file_path, result)
            return result
        if key is None:
            digest = hashlib.sha256(str(file_path).encode()).hexdigest()[:8]
            key = f"file:{file_path.stem}:{digest}"
        result = self.add_file(
            file_path,
            kind,
            title=title,
            key=key,
            sensitivity=sensitivity,
            metadata=metadata,
            source="tracked",
        )
        with self._tx() as conn:
            conn.execute(
                "INSERT INTO document_sources (path, document_id, kind, metadata, last_hash, "
                "last_synced_at, created_at) VALUES (?, ?, ?, ?, NULL, NULL, ?)",
                (str(file_path), result["document_id"], kind, encoded, now_iso()),
            )
        self._finish_source_sync(file_path, result)
        return result

    def _finish_source_sync(self, path: Path, result: dict[str, Any]) -> None:
        content_hash = self._conn.execute(
            "SELECT content_hash FROM document_versions WHERE id = ?", (result["version_id"],)
        ).fetchone()
        with self._tx() as conn:
            conn.execute(
                "UPDATE document_sources SET document_id = ?, last_hash = ?, last_synced_at = ? "
                "WHERE path = ?",
                (
                    result["document_id"],
                    content_hash["content_hash"] if content_hash else None,
                    now_iso(),
                    str(path.resolve()),
                ),
            )

    def find_version_by_content_hash(self, kind: str, content_hash: str) -> dict[str, Any] | None:
        """Find the newest document version of a kind with an exact canonical hash."""
        kind = _validate_kind(kind)
        if not isinstance(content_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", content_hash):
            return None
        row = self._conn.execute(
            "SELECT d.id AS document_id, d.key, d.title, v.version, v.content_hash "
            "FROM document_versions v JOIN documents d ON d.id = v.document_id "
            "WHERE d.kind = ? AND v.content_hash = ? "
            "ORDER BY d.updated_at DESC, v.version DESC LIMIT 1",
            (kind, content_hash),
        ).fetchone()
        if row is None:
            return None
        return {
            "document_id": row["document_id"],
            "key": row["key"],
            "title": row["title"],
            "version": row["version"],
            "content_hash": row["content_hash"],
        }

    def find_by_metadata(
        self, kind: str, field: str, value: Any, *, expose: Sequence[str] | None = None
    ) -> dict[str, Any] | None:
        """Find one visible document of a kind whose metadata field matches exactly."""
        kind = _validate_kind(kind)
        visible = normalise_expose(expose)
        params: list[Any] = [kind]
        clause = "kind = ?"
        sensitivity_clause = _sensitivity_filter("sensitivity", visible, params)
        if sensitivity_clause:
            clause += sensitivity_clause
        for row in self._conn.execute(
            f"SELECT * FROM documents WHERE {clause} ORDER BY updated_at DESC", params
        ):
            metadata = _decode_json(row["metadata"])
            if metadata.get(field) == value:
                return {
                    "id": row["id"],
                    "key": row["key"],
                    "title": row["title"],
                    "metadata": metadata,
                }
        return None

    def list_sources(self) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT s.*, d.title, d.key, d.sensitivity FROM document_sources s "
            "JOIN documents d ON d.id = s.document_id ORDER BY s.path"
        ).fetchall()
        return [
            {
                "path": row["path"],
                "document_id": row["document_id"],
                "key": row["key"],
                "title": row["title"],
                "kind": row["kind"],
                "sensitivity": row["sensitivity"],
                "last_synced_at": row["last_synced_at"],
            }
            for row in rows
        ]

    def untrack(self, path: str | Path) -> dict[str, Any]:
        file_path = Path(path).expanduser().resolve()
        with self._tx() as conn:
            deleted = conn.execute(
                "DELETE FROM document_sources WHERE path = ?", (str(file_path),)
            ).rowcount
        if not deleted:
            raise LifememError("not_found", "that path is not tracked.")
        return {"ok": True, "untracked": str(file_path)}

    def sync(self, path: str | Path | None = None, *, all_sources: bool = False) -> dict[str, Any]:
        """Re-read one tracked file, or every tracked file, and add changed versions."""
        if path is not None:
            resolved = str(Path(path).expanduser().resolve())
            rows = self._conn.execute(
                "SELECT * FROM document_sources WHERE path = ?", (resolved,)
            ).fetchall()
            if not rows:
                raise LifememError("not_found", "that path is not tracked.")
        elif all_sources:
            rows = self._conn.execute("SELECT * FROM document_sources ORDER BY path").fetchall()
        else:
            raise LifememError("invalid_argument", "pass a tracked path or all_sources=true.")
        synced: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        for row in rows:
            source_path = Path(row["path"])
            document = self._conn.execute(
                "SELECT * FROM documents WHERE id = ?", (row["document_id"],)
            ).fetchone()
            metadata = _decode_json(row["metadata"])
            try:
                if document is None:
                    result = self.add_file(
                        source_path,
                        row["kind"],
                        key=None,
                        metadata=metadata,
                        source="tracked",
                    )
                else:
                    result = self.add_file(
                        source_path,
                        row["kind"],
                        title=document["title"],
                        key=document["key"],
                        sensitivity=document["sensitivity"],
                        metadata=metadata,
                        source="tracked",
                    )
                self._finish_source_sync(source_path, result)
                synced.append(result)
            except (LifememError, OSError) as exc:
                errors.append(
                    {
                        "path": row["path"],
                        "key": document["key"] if document is not None else None,
                        "code": getattr(exc, "code", "invalid_argument"),
                        "message": getattr(exc, "message", str(exc)),
                    }
                )
        return {"ok": not errors, "synced": synced, "errors": errors}

    # -- reading and searching --------------------------------------------

    def _document_ref(self, document_id: str, version: int | None = None) -> sqlite3.Row:
        document = self._conn.execute(
            "SELECT * FROM documents WHERE id = ? OR key = ?", (document_id, document_id)
        ).fetchone()
        if document is None:
            raise LifememError("not_found", f"no document with id or key {document_id!r}")
        return document

    def get_document(
        self,
        document_id: str,
        *,
        version: int | None = None,
        page: int | None = None,
        expose: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        visible = normalise_expose(expose)
        document = self._document_ref(document_id)
        if document["sensitivity"] not in visible:
            raise LifememError("not_found", f"no document with id or key {document_id!r}")
        number = version if version is not None else document["current_version"]
        if isinstance(number, bool) or not isinstance(number, int) or number < 1:
            raise LifememError("invalid_argument", "version must be a positive integer.")
        version_row = self._conn.execute(
            "SELECT * FROM document_versions WHERE document_id = ? AND version = ?",
            (document["id"], number),
        ).fetchone()
        if version_row is None:
            raise LifememError("not_found", f"document has no version {number}.")
        clauses = ["version_id = ?"]
        params: list[Any] = [version_row["id"]]
        if page is not None:
            if isinstance(page, bool) or not isinstance(page, int) or page < 1:
                raise LifememError("invalid_argument", "page must be a positive integer.")
            clauses.append("page = ?")
            params.append(page)
        pages = self._conn.execute(
            f"SELECT page, anchor, text, method, confidence FROM document_pages "
            f"WHERE {' AND '.join(clauses)} ORDER BY page",
            params,
        ).fetchall()
        if page is not None and not pages:
            raise LifememError("not_found", f"document has no page {page}.")
        with self._tx() as conn:
            bump(conn, "tool.get_document")
        return {
            "ok": True,
            "document": {
                "id": document["id"],
                "kind": document["kind"],
                "key": document["key"],
                "title": document["title"],
                "sensitivity": document["sensitivity"],
                "metadata": _decode_json(document["metadata"]),
                "current_version": document["current_version"],
                "created_at": document["created_at"],
                "updated_at": document["updated_at"],
            },
            "version": {
                "number": version_row["version"],
                "sha256": version_row["sha256"],
                "source": version_row["source"],
                "doc_date": version_row["doc_date"],
                "language": version_row["language"],
                "metadata": _decode_json(version_row["metadata"]),
                "added_at": version_row["added_at"],
            },
            "pages": [
                {
                    "page": row["page"],
                    "anchor": row["anchor"],
                    "text": row["text"],
                    "method": row["method"],
                    "confidence": row["confidence"],
                }
                for row in pages
            ],
        }

    def list_documents(
        self,
        *,
        kind: str | None = None,
        kind_list: Sequence[str] | None = None,
        query: str | None = None,
        limit: int = 20,
        expose: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_LIST_LIMIT
        ):
            raise LifememError(
                "invalid_argument", f"limit must be an integer from 1 to {MAX_LIST_LIMIT}."
            )
        visible = normalise_expose(expose)
        kinds: list[str] = []
        if kind:
            kinds.append(_validate_kind(kind))
        if kind_list:
            kinds.extend(_validate_kind(item) for item in kind_list)
        clauses = ["1 = 1"]
        params: list[Any] = []
        if kinds:
            clauses.append(f"d.kind IN ({','.join('?' for _ in kinds)})")
            params.extend(kinds)
        if query:
            if not isinstance(query, str) or not query.strip():
                raise LifememError("invalid_argument", "query must be a non-empty string.")
            pattern = "%" + query.strip().replace("\\", "\\\\").replace("%", "\\%") + "%"
            clauses.append(
                "(d.title LIKE ? ESCAPE '\\' OR d.key LIKE ? ESCAPE '\\' "
                "OR d.metadata LIKE ? ESCAPE '\\')"
            )
            params.extend([pattern, pattern, pattern])
        sensitivity_clause = _sensitivity_filter("d.sensitivity", visible, params)
        if sensitivity_clause:
            clauses.append(sensitivity_clause.removeprefix(" AND "))
        params.append(limit)
        rows = self._conn.execute(
            "SELECT d.*, "
            "(SELECT COUNT(*) FROM document_pages p JOIN document_versions v "
            " ON v.id = p.version_id AND v.version = d.current_version "
            " WHERE v.document_id = d.id) AS page_count, "
            "(SELECT COUNT(*) FROM document_versions v WHERE v.document_id = d.id) AS versions "
            "FROM documents d WHERE "
            + " AND ".join(clauses)
            + " ORDER BY d.updated_at DESC, d.id DESC LIMIT ?",
            params,
        ).fetchall()
        with self._tx() as conn:
            bump(conn, "tool.list_documents")
        return {
            "ok": True,
            "documents": [
                {
                    "id": row["id"],
                    "kind": row["kind"],
                    "key": row["key"],
                    "title": row["title"],
                    "sensitivity": row["sensitivity"],
                    "metadata": _decode_json(row["metadata"]),
                    "current_version": row["current_version"],
                    "versions": row["versions"],
                    "page_count": row["page_count"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                }
                for row in rows
            ],
            "count": len(rows),
        }

    def search_kb(
        self,
        query: str,
        *,
        kinds: Sequence[str] | None = None,
        limit: int = 8,
        expose: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(query, str) or not query.strip():
            raise LifememError("invalid_argument", "query must be a non-empty string.")
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= MAX_SEARCH_LIMIT
        ):
            raise LifememError(
                "invalid_argument", f"limit must be an integer from 1 to {MAX_SEARCH_LIMIT}."
            )
        clean_kinds = [_validate_kind(item) for item in kinds] if kinds else []
        visible = normalise_expose(expose)
        now = utc_now()
        hits: list[dict[str, Any]] = []

        def add_rows(rows: Sequence[sqlite3.Row], *, floor: bool = False) -> None:
            for row in rows:
                score = float(row["score"])
                if floor:
                    score = 0.5 + _recency(row["added_at"], now)
                hits.append(
                    {
                        "document_id": row["document_id"],
                        "kind": row["kind"],
                        "title": row["title"],
                        "version": row["version"],
                        "page": row["page"],
                        "anchor": row["anchor"],
                        "text": _snippet(row["text"], query),
                        "score": round(score, 3),
                        "date": row["doc_date"] or row["added_at"],
                    }
                )

        match = _fts_query(query)
        if match is not None:
            clauses = ["d.current_version = v.version"]
            params: list[Any] = [match]
            if clean_kinds:
                clauses.append(f"d.kind IN ({','.join('?' for _ in clean_kinds)})")
                params.extend(clean_kinds)
            sensitivity_clause = _sensitivity_filter("d.sensitivity", visible, params)
            if sensitivity_clause:
                clauses.append(sensitivity_clause.removeprefix(" AND "))
            params.append(limit)
            rows = self._conn.execute(
                "SELECT d.id AS document_id, d.kind, d.title, v.version, p.page, p.anchor, "
                "p.text, v.doc_date, v.added_at, -bm25(documents_fts) AS score "
                "FROM documents_fts "
                "JOIN document_versions v ON v.id = documents_fts.version_id "
                "JOIN document_pages p ON p.version_id = v.id AND p.page = documents_fts.page "
                "JOIN documents d ON d.id = v.document_id "
                "WHERE documents_fts MATCH ? AND "
                + " AND ".join(clauses)
                + " ORDER BY score DESC LIMIT ?",
                params,
            ).fetchall()
            add_rows(rows)
        if not hits:
            escaped = query.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped}%"
            clauses = ["d.current_version = v.version"]
            params = [pattern, pattern]
            clauses.append("(p.text LIKE ? ESCAPE '\\' OR d.title LIKE ? ESCAPE '\\')")
            if clean_kinds:
                clauses.append(f"d.kind IN ({','.join('?' for _ in clean_kinds)})")
                params.extend(clean_kinds)
            sensitivity_clause = _sensitivity_filter("d.sensitivity", visible, params)
            if sensitivity_clause:
                clauses.append(sensitivity_clause.removeprefix(" AND "))
            params.append(limit)
            rows = self._conn.execute(
                "SELECT d.id AS document_id, d.kind, d.title, v.version, p.page, p.anchor, "
                "p.text, v.doc_date, v.added_at, 0 AS score "
                "FROM document_pages p "
                "JOIN document_versions v ON v.id = p.version_id "
                "JOIN documents d ON d.id = v.document_id "
                "WHERE " + " AND ".join(clauses) + " ORDER BY v.added_at DESC LIMIT ?",
                params,
            ).fetchall()
            add_rows(rows, floor=True)
        hits.sort(key=lambda hit: (-hit["score"], hit["date"]), reverse=False)
        hits = hits[:limit]
        with self._tx() as conn:
            bump(conn, "tool.search_kb")
        return {"ok": True, "hits": hits}

    # -- deletion, export, diagnostics ------------------------------------

    def purge_document(self, document_id: str) -> dict[str, Any]:
        with self._tx() as conn:
            document = self._document_ref(document_id)
            blobs = [
                row["blob_sha256"]
                for row in conn.execute(
                    "SELECT DISTINCT blob_sha256 FROM document_versions WHERE document_id = ?",
                    (document["id"],),
                )
            ]
            versions = conn.execute(
                "SELECT COUNT(*) FROM document_versions WHERE document_id = ?", (document["id"],)
            ).fetchone()[0]
            pages = conn.execute(
                "SELECT COUNT(*) FROM document_pages p JOIN document_versions v "
                "ON v.id = p.version_id WHERE v.document_id = ?",
                (document["id"],),
            ).fetchone()[0]
            conn.execute("DELETE FROM documents WHERE id = ?", (document["id"],))
        for sha in blobs:
            self._drop_unreferenced_blob(sha)
        return {
            "ok": True,
            "scope": document["id"],
            "deleted": {"documents": 1, "versions": versions, "pages": pages},
        }

    def purge_all(self) -> dict[str, int]:
        with self._tx() as conn:
            blobs = [
                row["blob_sha256"]
                for row in conn.execute("SELECT DISTINCT blob_sha256 FROM document_versions")
            ]
            documents = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
            versions = conn.execute("SELECT COUNT(*) FROM document_versions").fetchone()[0]
            pages = conn.execute("SELECT COUNT(*) FROM document_pages").fetchone()[0]
            conn.execute("DELETE FROM document_sources")
            conn.execute("DELETE FROM documents")
        for sha in blobs:
            self._drop_unreferenced_blob(sha)
        return {"documents": documents, "document_versions": versions, "document_pages": pages}

    def export_data(self) -> dict[str, Any]:
        documents = [dict(row) for row in self._conn.execute("SELECT * FROM documents ORDER BY id")]
        versions = [
            dict(row) for row in self._conn.execute("SELECT * FROM document_versions ORDER BY id")
        ]
        pages = [
            dict(row)
            for row in self._conn.execute("SELECT * FROM document_pages ORDER BY version_id, page")
        ]
        blobs: dict[str, str] = {}
        for row in versions:
            sha = row["blob_sha256"]
            if sha not in blobs:
                blobs[sha] = base64.b64encode(self._read_blob(sha)).decode("ascii")
        return {
            "documents": documents,
            "document_versions": versions,
            "document_pages": pages,
            "document_blobs": blobs,
        }

    def import_data(self, data: dict[str, Any]) -> dict[str, int]:
        counts = {"documents": 0, "document_versions": 0, "document_pages": 0}
        blobs = data.get("document_blobs", {})
        if not isinstance(blobs, dict):
            raise LifememError("invalid_argument", "document_blobs must be an object.")
        for sha, encoded in blobs.items():
            if not isinstance(sha, str) or not isinstance(encoded, str):
                raise LifememError("invalid_argument", "invalid document blob in export.")
            try:
                raw = base64.b64decode(encoded, validate=True)
            except (ValueError, TypeError) as exc:
                raise LifememError("invalid_argument", "invalid base64 in document blob.") from exc
            directory = config.ensure_documents_dir(self.home)
            path = directory / sha
            if not path.exists():
                temporary = directory / f".{sha}.{secrets.token_hex(4)}.tmp"
                temporary.write_bytes(raw)
                config.harden_file(temporary)
                temporary.replace(path)
            config.harden_file(path)
        with self._tx() as conn:
            for section, table in (
                ("documents", "documents"),
                ("document_versions", "document_versions"),
                ("document_pages", "document_pages"),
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

    def counts(self) -> dict[str, int]:
        return {
            "documents": self._conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0],
            "document_versions": self._conn.execute(
                "SELECT COUNT(*) FROM document_versions"
            ).fetchone()[0],
            "document_pages": self._conn.execute("SELECT COUNT(*) FROM document_pages").fetchone()[
                0
            ],
            "tracked_files": self._conn.execute("SELECT COUNT(*) FROM document_sources").fetchone()[
                0
            ],
        }

    def privacy_counts(self) -> dict[str, int]:
        counts = {"normal": 0, "private": 0, "health": 0}
        for row in self._conn.execute(
            "SELECT sensitivity, COUNT(*) AS n FROM documents GROUP BY sensitivity"
        ):
            counts[row["sensitivity"]] = row["n"]
        return counts

    def stats_snapshot(self) -> dict[str, Any]:
        calls = {
            row["name"].removeprefix("tool."): row["value"]
            for row in self._conn.execute(
                "SELECT name, value FROM stats WHERE name LIKE 'tool.%' ORDER BY name"
            )
        }
        return {"home": str(self.home), "content": self.counts(), "calls": calls}
