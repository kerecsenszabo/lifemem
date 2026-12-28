"""The repository privacy scanner: catches personal data in planted files, passes on the repo."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_SPEC = importlib.util.spec_from_file_location("privacy_scan", ROOT / "scripts" / "privacy_scan.py")
assert _SPEC is not None and _SPEC.loader is not None
privacy_scan = importlib.util.module_from_spec(_SPEC)
sys.modules["privacy_scan"] = privacy_scan
_SPEC.loader.exec_module(privacy_scan)


def _write(directory: Path, name: str, text: str) -> Path:
    path = directory / name
    path.write_text(text, encoding="utf-8")
    return path


def test_scanner_flags_planted_personal_data_and_masks_it(tmp_path):
    email = "jane.doe" + "@" + "acme-corp.com"
    phone = "+36 30 " + "123 4567"
    home_path = "/Users/" + "someone/notes.txt"
    token = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4"
    leaky = _write(
        tmp_path,
        "leaky.md",
        f"contact {email}\ncall {phone}\nsee {home_path}\ntoken {token}\n",
    )

    scanned, findings = privacy_scan.scan_files([leaky], tmp_path)
    assert scanned == 1
    kinds = {finding.kind for finding in findings}
    assert {"email address", "phone number", "absolute home path", "GitHub token"} <= kinds
    assert {finding.line for finding in findings} == {1, 2, 3, 4}
    # Findings are masked so CI logs do not echo the leaked value.
    rendered = "\n".join(str(finding) for finding in findings)
    for raw in (email, phone, token, "someone"):
        assert raw not in rendered


def test_scanner_flags_credential_shapes(tmp_path):
    key_body = "AbCdEfGhIjKlMnOpQrStUvWxYz012345"
    leaky = _write(
        tmp_path,
        "creds.txt",
        "\n".join(
            [
                "sk-" + "proj-" + key_body,
                "AKIA" + "IOSFODNN7EXAMPLE",
                "eyJ"
                + "hbGciOiJIUzI1NiJ9.eyJ"
                + "zdWIiOiIxMjM0NTY3ODkwIn0."
                + "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c",
                "-----BEGIN " + "RSA PRIVATE KEY-----",
                "password" + "=" + "correcthorsebattery",
            ]
        ),
    )
    _, findings = privacy_scan.scan_files([leaky], tmp_path)
    kinds = {finding.kind for finding in findings}
    assert {"API key", "AWS access key", "JWT", "private key", "credential"} <= kinds


def test_scanner_allows_examples_placeholders_and_public_metadata(tmp_path):
    clean = _write(
        tmp_path,
        "clean.md",
        "\n".join(
            [
                "Email noreply@users.noreply.github.com or hello@example.com for examples.",
                "Paths are written as ~/.lifemem, never as absolute home directories.",
                "Dates like 2026-12-28, ids like f_20261228T213916_bf3180, times like 2:00.",
                "Synthetic persona: Maya Lindqvist with a Garmin Forerunner 265.",
            ]
        ),
    )
    scanned, findings = privacy_scan.scan_files([clean], tmp_path)
    assert scanned == 1
    assert findings == []


def test_scanner_skips_binary_files(tmp_path):
    blob = tmp_path / "image.png"
    blob.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" + b"ghp_" + b"a1B2c3D4e5F6g7H8i9J0k1L2m3N4")
    scanned, findings = privacy_scan.scan_files([blob], tmp_path)
    assert scanned == 0 and findings == []


def test_scanner_cli_exit_codes(tmp_path, capsys):
    good = _write(tmp_path, "good.md", "Nothing personal: hello@example.com\n")
    assert privacy_scan.main([str(good)]) == 0
    assert "passed" in capsys.readouterr().out

    bad = _write(tmp_path, "bad.md", "mail " + "a" + "@" + "b" + ".co\n")
    assert privacy_scan.main([str(bad)]) == 1
    captured = capsys.readouterr()
    assert "FAILED" in captured.err
    assert "email address" in captured.err


def test_repository_tracked_files_pass_privacy_scan():
    files = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.split()
    scanned, findings = privacy_scan.scan_files([ROOT / name for name in files], ROOT)
    assert scanned > 30
    assert findings == [], [str(finding) for finding in findings]
