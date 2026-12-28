"""Privacy guards: sensitivity exposure policy and secret detection.

Two protections live here:

* **Sensitivity exposure policy** — which record sensitivities MCP tools may return
  to an AI client. Controlled by the ``LIFEMEM_EXPOSE_SENSITIVITY`` environment
  variable; default is ``normal`` only, so records marked ``private`` or ``health``
  never reach a model unless the owner explicitly opts in.
* **Secret detection** — values that look like credentials (API keys, tokens,
  private keys, JWTs, ``password=...``) are refused before anything is written,
  so secrets cannot end up in the store, in tool output or in exports.
"""

from __future__ import annotations

import os
import re
from collections.abc import Collection

from lifemem.models import SENSITIVITIES, LifememError

ENV_EXPOSE = "LIFEMEM_EXPOSE_SENSITIVITY"
DEFAULT_EXPOSED: frozenset[str] = frozenset({"normal"})
ALL_SENSITIVITIES: frozenset[str] = frozenset(SENSITIVITIES)

# Ordered from most specific to most generic. Keep in sync with the privacy scanner.
SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    (
        "GitHub token",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
    ),
    ("API key", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}\b")),
    ("AWS access key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b")),
    (
        "JWT",
        re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{8,}\b"),
    ),
    (
        "credential",
        re.compile(
            r"(?i)\b(?:password|passwd|pwd|api[_-]?key|access[_-]?token|secret[_-]?key"
            r"|client[_-]?secret)\s*[:=]\s*['\"]?[A-Za-z0-9_\-./+]{8,}"
        ),
    ),
)


def detect_secret(text: str) -> str | None:
    """Return the kind of credential found in ``text``, or None."""
    for kind, pattern in SECRET_PATTERNS:
        if pattern.search(text):
            return kind
    return None


def assert_no_secret(text: str | None, *, field: str) -> None:
    """Refuse to store anything that looks like a credential."""
    if not text:
        return
    kind = detect_secret(text)
    if kind is not None:
        raise LifememError(
            "secret_detected",
            f"{field} looks like a {kind}. Lifemem refuses to store credentials or secrets — "
            "keep them in a password manager or environment variables instead.",
        )


def exposed_sensitivities() -> frozenset[str]:
    """Sensitivities MCP clients may see, from LIFEMEM_EXPOSE_SENSITIVITY (default: normal)."""
    raw = os.environ.get(ENV_EXPOSE)
    if raw is None or not raw.strip():
        return DEFAULT_EXPOSED
    value = raw.strip().lower()
    if value == "all":
        return ALL_SENSITIVITIES
    parts = {part.strip() for part in value.split(",") if part.strip()}
    invalid = parts - ALL_SENSITIVITIES
    if not parts or invalid:
        raise LifememError(
            "invalid_argument",
            f"{ENV_EXPOSE} must be a comma-separated list of normal, private, health "
            "(or the word all).",
        )
    return frozenset(parts)


def normalise_expose(expose: Collection[str] | None) -> frozenset[str]:
    """None means the configured policy; otherwise an explicit set (CLI owner access)."""
    if expose is None:
        return exposed_sensitivities()
    parts = set(expose)
    invalid = parts - ALL_SENSITIVITIES
    if not parts or invalid:
        raise LifememError(
            "invalid_argument",
            "expose must contain one or more of: normal, private, health.",
        )
    return frozenset(parts)


def exposure_description(exposed: frozenset[str]) -> str:
    """Human-readable summary of who can see what."""
    hidden = sorted(ALL_SENSITIVITIES - exposed)
    shown = ", ".join(sorted(exposed))
    if not hidden:
        return f"AI clients may receive: {shown} (all records)"
    return f"AI clients may receive: {shown}; withheld from AI: {', '.join(hidden)}"
