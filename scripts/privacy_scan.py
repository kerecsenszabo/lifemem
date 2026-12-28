#!/usr/bin/env python3
"""Privacy scanner: fail if repository files contain personal data or secrets.

Scans git-tracked files (or ones you pass, or with --staged the index) for:

* email addresses outside the example / GitHub noreply allowlist
* international phone numbers (a leading + country code followed by 8-13 digits)
* absolute home-directory paths containing a username
* credential patterns (API keys, tokens, private keys, JWTs, ``password=...``)

Run it before committing:

    uv run python scripts/privacy_scan.py            # all tracked files
    uv run python scripts/privacy_scan.py --staged   # files staged for commit
    uv run python scripts/privacy_scan.py path ...   # specific files
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from lifemem.privacy import SECRET_PATTERNS  # noqa: E402

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
EMAIL_ALLOWED_DOMAINS = (
    "example.com",
    "example.org",
    "example.net",
    "users.noreply.github.com",
    "noreply.github.com",
)
PHONE_RE = re.compile(r"(?<![\w+.-])\+\d{1,3}[ -]\(?\d{1,4}\)?[ -]?\d{3,4}[ -]?\d{3,4}(?![\w-])")
HOME_PATH_RE = re.compile(r"(?:/Users/|/home/|[A-Za-z]:\\Users\\)[A-Za-z0-9._-]+")
BINARY_SUFFIXES = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".ico",
    ".webp",
    ".woff",
    ".woff2",
    ".pdf",
    ".whl",
    ".gz",
    ".zip",
    ".db",
    ".sqlite",
    ".sqlite3",
}
MAX_FILE_BYTES = 2_000_000


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    kind: str
    match: str  # masked excerpt, never the full value

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.kind}: {self.match}"


def mask(value: str) -> str:
    """Show enough to locate a leak without repeating it in logs."""
    if len(value) <= 6:
        return value[0] + "***"
    return f"{value[:3]}***{value[-2:]}"


def _email_allowed(email: str) -> bool:
    domain = email.rsplit("@", 1)[-1].lower()
    return domain in EMAIL_ALLOWED_DOMAINS or domain.endswith(".example")


def scan_text(relpath: str, text: str) -> list[Finding]:
    findings: list[Finding] = []
    for number, line in enumerate(text.splitlines(), start=1):
        for match in EMAIL_RE.finditer(line):
            if not _email_allowed(match.group(0)):
                findings.append(Finding(relpath, number, "email address", mask(match.group(0))))
        for match in PHONE_RE.finditer(line):
            findings.append(Finding(relpath, number, "phone number", mask(match.group(0))))
        for match in HOME_PATH_RE.finditer(line):
            findings.append(Finding(relpath, number, "absolute home path", mask(match.group(0))))
        for kind, pattern in SECRET_PATTERNS:
            match = pattern.search(line)
            if match:
                findings.append(Finding(relpath, number, kind, mask(match.group(0))))
    return findings


def scan_files(paths: list[Path], root: Path) -> tuple[int, list[Finding]]:
    """Scan the given files. Returns (files_scanned, findings)."""
    findings: list[Finding] = []
    scanned = 0
    for path in paths:
        if not path.is_file() or path.suffix.lower() in BINARY_SUFFIXES:
            continue
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
            data = path.read_bytes()
        except OSError:
            continue
        if b"\x00" in data:
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        try:
            relpath = str(path.resolve().relative_to(root.resolve()))
        except ValueError:
            relpath = str(path)
        scanned += 1
        findings.extend(scan_text(relpath, text))
    return scanned, findings


def _git_files(*args: str) -> list[Path]:
    result = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=True)
    names = result.stdout.decode("utf-8", errors="replace").splitlines()
    return [ROOT / name for name in names if name]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "paths", nargs="*", type=Path, help="Files to scan (default: git tracked files)"
    )
    parser.add_argument("--staged", action="store_true", help="Scan only files staged for commit")
    args = parser.parse_args(argv)

    if args.paths:
        paths = args.paths
    elif args.staged:
        paths = _git_files("diff", "--cached", "--name-only", "--diff-filter=ACMR")
    else:
        paths = _git_files("ls-files")

    scanned, findings = scan_files(paths, ROOT)
    if findings:
        print(
            f"Privacy scan FAILED: {len(findings)} finding(s) in {scanned} file(s):",
            file=sys.stderr,
        )
        for finding in findings:
            print(f"  {finding}", file=sys.stderr)
        print(
            "\nRemove the personal data or secret, or use an example.com / GitHub noreply "
            "address. This scanner is a safety net, not a guarantee — review your diff.",
            file=sys.stderr,
        )
        return 1
    print(f"Privacy scan passed: {scanned} file(s) scanned, no personal data or secrets found.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
