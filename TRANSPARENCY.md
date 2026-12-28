# Transparency: how Lifemem v0.1.0 was built

Lifemem is an AI-assisted project and we want that to be obvious, specific and checkable. This page records **who did what, with which tools, what was verified, what was not, and which sources were consulted**.

## At a glance

| | |
|---|---|
| **Release** | v0.1.0 ("Memory"), 2026-12-28 |
| **Maintainer / human** | Kerecsen Szabó ([@kerecsenszabo](https://github.com/kerecsenszabo)) — product direction, decisions, accountability |
| **AI coding agent** | OpenCode — Plan agent for the design discussion, Build agent for implementation |
| **Model** | DeepSeek V4.1 Flash 1214 (`deepseek-v4.1-flash:1214`), provider: Ollama Cloud |
| **Build session** | One day, 2026-12-28 |
| **Where** | macOS 27.3.1 (arm64), Python 3.14.8 via uv 0.14.0, SQLite 3.53.1, git 2.54.0 |
| **Commit authorship** | Commits use the maintainer's git identity; the agent wrote the code and commit messages |

## Who did what

**Decisions made by the human**

- The goal: an open-source, public, "data-based life coach" MCP that remembers personal facts across sessions and clients.
- Requirements: persistent memory (e.g. a Garmin Forerunner 570), provider independence from any one LLM, Garmin Connect as the health-data source (later phase), availability from the ChatGPT iOS app (later phase), and a repo people can pull, set up and play with.
- The name **Lifemem**, chosen from a shortlist after availability checks.
- The licence: **Apache-2.0** (after an MIT vs Apache-2.0 vs Unlicense discussion; `ai-job-assistant` uses the Unlicense, `project-221b` uses Apache-2.0).
- Approval of the product plan and the instruction to build v0.1.0.
- This transparency page.

**Work done by the AI agent (under the maintainer's direction)**

- Research: survey of existing open-source MCP servers, Garmin/Strava/Intervals.icu access options, MCP client behaviour in OpenCode, Claude and ChatGPT, and name availability checks.
- Product plan, architecture, data model, the six tool contracts, the server instructions text, and the CLI surface.
- **All source code, tests, docs, README, examples, the synthetic demo persona, CI/release workflows and the MCP Registry manifest** in this repository.
- Running the checks (tests, linter, build, smoke tests) and writing the commit.

**Synthetic content.** The demo persona "Maya Lindqvist" is fictional. No real personal data is in the repository; tests enforce that the maintainer's real email and phone number do not appear in `examples/`, `tests/` or `docs/`.

## Toolchain at v0.1.0

Exact versions are pinned in [`uv.lock`](uv.lock).

| Purpose | Tool |
|---|---|
| Language | Python ≥ 3.12 (built and tested on 3.12, 3.13, 3.14) |
| Package / env manager | uv 0.14.0, Hatchling build backend |
| MCP server | MCP Python SDK 2.4.1 (`mcp.server.mcpserver.MCPServer`), Pydantic 2.14.4 |
| CLI | Typer 0.30.3 (Click 8.5.1), Rich 15.0.0 |
| Storage & search | stdlib `sqlite3` with SQLite FTS5 (no ORM, no embeddings, no vector database) |
| Tests | pytest 9.2.0 |
| Lint / format | Ruff 0.17.8 |
| CI | GitHub Actions (`ubuntu-latest`, `macos-latest`; Python 3.12–3.14), PyPI trusted publishing workflow |
| README demo image | Rich `Console.export_svg` via [`scripts/render_demo_svg.py`](scripts/render_demo_svg.py) |
| Research (not bundled) | GitHub search API, GitHub raw READMEs, PyPI / npm registry APIs, DNS-over-HTTPS lookups, MCP Registry API, web docs listed below |

No LLM SDK, HTTP client or telemetry library is a runtime dependency. v0.1.0 makes no network calls.

## What was verified — and what was not

**Verified before this commit**

- 73 pytest tests pass on Python 3.14.8 and 3.12.16:
  - every memory invariant and limit (`tests/test_memory.py`, `tests/test_store.py`);
  - **real stdio contract tests** with the MCP SDK client launching `python -m lifemem.mcp_server`: tool list, instructions, annotations, input schemas, cross-session round-trip, live CLI write visible to a running session, `as_of` history, error shapes, resource read (`tests/test_mcp.py`);
  - CLI commands via Typer's `CliRunner` (`tests/test_cli.py`);
  - `connect` writers against temporary homes and fake `opencode` / `claude` binaries (`tests/test_connect.py`);
  - demo transcript and sandbox cleanup (`tests/test_demo.py`);
  - guardrails: synthetic-data check, no-network check, licence/docs/metadata check (`tests/test_guardrails.py`).
- `ruff check` and `ruff format --check` clean.
- Wheel built (`lifemem-0.1.0-py3-none-any.whl`, metadata `License-Expression: Apache-2.0`) and smoke-tested: `lifemem --version` and `lifemem demo` run from the installed wheel.

**Not yet verified at the time of writing**

- **The golden flow by hand in OpenCode and Claude Desktop** (save a fact in session A → recall it in a fresh session B with citation). It has been exercised through the MCP SDK client over real stdio, which is the same protocol path a client uses, but not yet clicked through in each GUI client. This must be done before the public release is announced.
- The CI matrix has not run on GitHub yet (the repository is still local); the same pytest suite was run locally on Python 3.12 and 3.14.
- No human line-by-line review and no independent security audit. The code is AI-generated and may contain subtle bugs despite tests.
- Windows was not exercised (CI covers Ubuntu and macOS).

## Sources consulted during research

These informed the design; **no code was copied from them** and all source in `src/` and `tests/` was written for this project. Dependencies are used under their own licences.

- **MCP clients:** OpenCode docs — [rules / AGENTS.md](https://opencode.ai/docs/rules/) and [MCP servers](https://opencode.ai/docs/mcp-servers/) (local/remote config, `mcp_instructions` injection, session metadata); Anthropic — [Get started with custom connectors using remote MCP](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp); OpenAI — [Connected apps in ChatGPT](https://help.openai.com/en/articles/11487775-connectors-in-chatgpt) and [MCP servers / Secure MCP Tunnel](https://platform.openai.com/docs/guides/tools-connectors-mcp).
- **Running data access options:** [Strava API rate limits](https://developers.strava.com/docs/rate-limits/), [Strava API Agreement (2026)](https://www.strava.com/legal/api), [Garmin Connect Developer Program overview](https://developer.garmin.com/gc-developer-program/overview/) (Personal API), the [Garmin official Personal API Python client](https://github.com/garmin/connect-personal-api-python), community READMEs ([garmin-personal-mcp](https://github.com/Mason-Levyy/garmin-personal-mcp), [strava-mcp](https://github.com/r-huijts/strava-mcp), [intervals-icu-mcp](https://github.com/hhopke/intervals-icu-mcp)), and [Intervals.icu API docs](https://intervals.icu/api-docs.html).
- **Open-source landscape:** GitHub search results and READMEs of neighbouring projects, including [basic-memory](https://github.com/basicmachines-co/basic-memory), [quantified-self-mcp](https://github.com/Thecimal/quantified-self-mcp), [life-compass](https://github.com/naya85/life-compass), [VictorGoubet/coach](https://github.com/VictorGoubet/coach) and engram; MCP Registry search API.
- **Name availability (2026-12-28):** PyPI JSON API, npm registry API, GitHub users API and DNS-over-HTTPS lookups for candidate names.
- **Package versions:** PyPI JSON API for `mcp`, `fastmcp`, `typer`, `rich`, `platformdirs`, `pytest`, `ruff`.
- **Maintainer context:** local read-only inspection of `ai-job-assistant`, `kerecsen.xyz` and `project-221b` to align the design with existing work; no personal data from them was copied into this repository.

## How the AI assisted in the build session

- The agent had access to a shell on the maintainer's Mac, the project directory `~/Github/lifemem`, this repository's files and the public web pages listed above.
- It inspected the MCP SDK 2.4.1 API by introspection before writing the server (the SDK renamed `FastMCP` to `MCPServer` in 2.x).
- It ran tests iteratively; failures fixed before the commit included key validation accepting `device..`, a string being iterated as note tags, FTS trigger changes being miscounted during import, and Rich parsing `[mcp_servers.lifemem]` as markup in printed snippets.
- No real `~/.lifemem` store or real client configuration was modified during the build.

## Commitments

- AI assistance on significant changes will be disclosed in the changelog and/or this file. This page is updated when the process, models or tools change.
- The maintainer remains accountable for every merged change. Human contributions are assumed human-authored unless stated otherwise; AI-assisted pull requests should say so.
- The product itself has **no telemetry**. Nothing about your use of Lifemem is reported back to the maintainer or anyone else.

## Reproduce the checks

```bash
git clone https://github.com/kerecsenszabo/lifemem && cd lifemem
git checkout v0.1.0
uv sync
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv build
uvx --from dist/lifemem-0.1.0-py3-none-any.whl lifemem --version
uvx --from dist/lifemem-0.1.0-py3-none-any.whl lifemem demo
```
