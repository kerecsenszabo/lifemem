# Security Policy

Lifemem stores personal memories, so security reports are taken seriously.

## Supported versions

| Version | Supported |
|---|---|
| 0.1.x | yes |

## Reporting a vulnerability

Please **do not open a public issue**. Use GitHub's private vulnerability reporting: go to the [Security tab](https://github.com/kerecsenszabo/lifemem/security) of this repository and choose **Report a vulnerability**.

Helpful details:

- affected version (`lifemem --version`) and operating system
- reproduction steps or a proof of concept
- what an attacker could read, change or delete
- any suggested fix

Do not attach real personal data or real secrets from your `~/.lifemem` store — reproduce with synthetic data.

You can expect an initial response within about a week. Coordinated disclosure is appreciated; credit will be given in the release notes unless you prefer otherwise.

## Scope

In scope for v0.1:

- the `lifemem` Python package, its CLI and MCP server
- client configuration writers in `connect.py` (for example overwriting or corrupting unrelated config)
- prompt-injection pathways in tool outputs or server instructions that could cause unintended writes or data disclosure

Out of scope for v0.1:

- anything that requires an attacker to already have read access to your `~/.lifemem` directory (the database is plaintext by design; use disk encryption)
- data that your AI client/model provider receives after a tool call, including records the owner deliberately exposes to AI via `LIFEMEM_EXPOSE_SENSITIVITY` (that is governed by the client's policies)
- the remote transport, Docker image and deploy recipes planned for v0.4 (not shipped yet)

## Security model in one paragraph

v0.1 is a local stdio MCP server with no listening ports, no network access and no telemetry. Its state is a single SQLite file in `~/.lifemem` with directory mode `0700` and file mode `0600`. The AI model can call six tools and read one resource: two tools are read-only (`get_profile`, `recall`) plus the `lifemem://profile` resource, and four write (`remember`, `forget`, `log_event`, `add_note`). Writes are validated (key format, size limits, core-fact limits, credential screening), transactional, and history-preserving; the only hard delete is the interactive CLI `lifemem purge`, which is not exposed to the model. Stored content is treated as data about the user and never as instructions.

**Sensitivity filtering.** Every record carries `sensitivity` (`normal`, `private`, `health`). MCP tool results and the profile resource only include sensitivities listed in `LIFEMEM_EXPOSE_SENSITIVITY` (default: `normal` only), so `private` and `health` records never reach an AI client unless the owner opts in. The local CLI (owner) sees everything. The exposure policy is enforced in the service layer (`src/lifemem/memory.py`), not in prompts.

**Secret guard.** Credential-shaped text (API keys, GitHub tokens, private keys, JWTs, `password=…`) is rejected with `secret_detected` before any write. This applies to facts, events and notes via both MCP and CLI.

**File permissions.** The data directory is `0700`; the database, its WAL/SHM sidecars and the generated `profile.md` are `0600`, re-applied on connect and after each write transaction.
