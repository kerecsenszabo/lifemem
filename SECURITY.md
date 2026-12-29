# Security Policy

Lifemem stores personal memories, so security reports are taken seriously.

## Supported versions

| Version | Supported |
|---|---|
| 0.2.x | yes |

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

In scope for v0.2:

- the `lifemem` Python package, its CLI, MCP server and document knowledge base
- file import, tracked sources and original document blobs under `~/.lifemem/documents/`
- client configuration writers in `connect.py` (for example overwriting or corrupting unrelated config)
- prompt-injection pathways in tool outputs, stored documents or server instructions that could cause unintended writes or data disclosure
- MCP document tools accepting or returning paths, secrets or hidden sensitivities

Out of scope for v0.2:

- anything that requires an attacker to already have read access to your `~/.lifemem` directory (the database and document blobs are plaintext by design; use disk encryption)
- data that your AI client/model provider receives after a tool call, including records the owner deliberately exposes to AI via `LIFEMEM_EXPOSE_SENSITIVITY` (that is governed by the client's policies)
- the remote transport, Docker image and deploy recipes planned for v0.4 (not shipped yet)

## Security model in one paragraph

v0.2 is a local stdio MCP server with no listening ports, no network access and no telemetry. Its state is SQLite in `~/.lifemem` (`0700` directory, `0600` files) plus content-addressed original document blobs under `~/.lifemem/documents/` (`0700`/`0600`). The AI model can call ten tools and read one resource: memory tools (`get_profile`, `remember`, `forget`, `recall`, `log_event`, `add_note`) and generic document tools (`search_kb`, `list_documents`, `get_document`, `add_document`). Document writes accept supplied text/JSON, never filesystem paths; only owner CLI commands read or track files. Writes are validated (key/kind format, size limits, core-fact limits, credential screening, sensitivity rules), transactional and version-preserving. Hard deletes are owner CLI only (`lifemem purge`, `lifemem documents purge`) and are not exposed to the model. Stored content is treated as data about the user and never as instructions.

**Sensitivity filtering.** Every record carries `sensitivity` (`normal`, `private`, `health`). MCP tool results and the profile resource only include sensitivities listed in `LIFEMEM_EXPOSE_SENSITIVITY` (default: `normal` only), so `private` and `health` records never reach an AI client unless the owner opts in. The local CLI (owner) sees everything. The exposure policy is enforced in the service layer (`src/lifemem/memory.py`), not in prompts.

**Secret guard.** Credential-shaped text (API keys, GitHub tokens, private keys, JWTs, `password=…`) is rejected with `secret_detected` before any write. This applies to facts, events, notes, document content, titles and metadata via both MCP and CLI (including imported files).

**File permissions.** The data directory is `0700`; the database, its WAL/SHM sidecars, the generated `profile.md` and original document blobs are `0600`, re-applied on connect and after each write transaction. Citations pin document id, version and page; old versions stay stored until an owner-level purge.
