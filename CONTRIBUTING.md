# Contributing to Lifemem

Thanks for helping! Lifemem is small on purpose; contributions that keep it so are very welcome.

## Ground rules

- **Never commit real personal data.** Tests, examples and docs use only the synthetic persona "Maya Lindqvist". No real CVs, health data, tokens or emails in issues, PRs or fixtures.
- **Run the privacy scanner before you commit.** `uv run python scripts/privacy_scan.py --staged` (or without `--staged` for all tracked files) fails on email addresses outside the example/noreply allowlist, phone numbers, absolute home paths and credential shapes. CI runs the same scan on every push and pull request.
- **Privacy regressions are release-blocking.** New tools must respect the sensitivity exposure policy (`lifemem.privacy.normalise_expose`), new write paths must call `assert_no_secret`, and new files in the data directory must be owner-only. Add tests for each.
- **No network calls and no telemetry in the core.** Lifemem must keep working offline. Health data arrives through local files or agent tool calls (source MCPs own their own credentials); optional network features (v0.4 remote transport) belong behind explicit commands/flags and must never weaken the local-first defaults.
- **No LLM SDK inside the server.** Provider independence is structural; keep it.
- **Small tool surface.** Adding an MCP tool is a product decision — open an issue first.

## Development setup

```bash
git clone https://github.com/kerecsenszabo/lifemem && cd lifemem
uv sync                      # dev on Python 3.14 (from .python-version); project supports >=3.12
uv run pytest                # full test suite
uv run ruff check . && uv run ruff format --check .
uv run python scripts/privacy_scan.py   # no personal data or secrets in tracked files
uv run lifemem demo          # scripted sandbox tour
```

Run the CLI against a scratch store instead of your real one:

```bash
export LIFEMEM_HOME=$(mktemp -d)
uv run lifemem init --demo
uv run lifemem profile
```

## Project layout

See [docs/architecture.md](docs/architecture.md). The short version:

- `src/lifemem/memory.py` is the single place business rules live (no MCP/CLI imports).
- `src/lifemem/mcp_server.py` and `src/lifemem/cli.py` are thin adapters over it.
- `src/lifemem/store.py` owns schema, migrations and FTS triggers.

If you change a rule, change it in `memory.py` and test it in `tests/test_memory.py`. If you add or change a tool, update `docs/tools.md` and the contract test in `tests/test_mcp.py`.

## What to work on

- Bugs and small improvements: open an issue or a PR directly.
- Bigger ideas (new source adapters, remote transport, semantic search): open an issue first so the design fits the roadmap.
- Good first contributions: more client snippets in `connect.py`, docs fixes, better error messages, additional tests.

## Adding a source adapter (v0.2+)

Source adapters read an external source and turn it into facts, events, notes or documents via the `Memory` service. They must be:

- read-only towards the source (never edit someone's CV repo, Garmin account, etc.);
- idempotent on re-run (stable keys, deterministic ids or upserts);
- explicit about provenance (`source`, `source_note`) and `sensitivity`;
- covered by tests with synthetic fixtures only.

## Commit and PR conventions

- Keep PRs focused; one concern per PR.
- Write commit messages in the imperative mood ("Add recall as_of filter", "Fix key validation").
- Describe what changed and how you tested it. Note any behaviour change for existing stores or tool outputs.
- By contributing you agree your contribution is licensed under Apache-2.0.

## Code style

- Python 3.12+ typing, `from __future__ import annotations`, line length 100.
- Supported versions are 3.12, 3.13 and 3.14; CI tests all three on Ubuntu. Do not use syntax or
  stdlib features newer than 3.12 in `src/` or `tests/`.
- `ruff check` and `ruff format` must pass.
- Prefer stdlib; new runtime dependencies need a clear justification (they affect every user's install).
- Avoid Rich markup around untrusted text (snippets, memories) — Rich would parse `[...]` as markup. Existing code uses `Text(...)` in those places.

## Reporting security issues

Use GitHub private vulnerability reporting; see [SECURITY.md](SECURITY.md). Do not open a public issue for vulnerabilities.
