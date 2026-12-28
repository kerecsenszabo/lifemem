# Privacy & security

Lifemem holds some of the most personal data you have. The v0.1 design keeps it on your machine and keeps the trust model simple.

## What Lifemem does not do

- **No telemetry.** Nothing calls home. `lifemem stats` reads counters from your own database.
- **No network calls.** v0.1 has no HTTP client, no update check, no account. A test patches `socket.connect` and `socket.create_connection` to fail and runs every memory operation to prove it.
- **No model calls.** Lifemem has no LLM SDK. Retrieval and arithmetic happen locally; the model in your AI client does the reasoning.

## Where your data lives

| Path | Contents | Permissions |
|---|---|---|
| `~/.lifemem/` | data directory (override with `LIFEMEM_HOME`) | `0700` |
| `~/.lifemem/lifemem.db` | facts, history, events, notes, search index, local counters | `0600` |
| `~/.lifemem/profile.md` | generated Markdown mirror of the core profile | `0600` |

Back up with `lifemem export -o backup.json` (or `--format md`). Treat backups as personal data. Nothing under `~/.lifemem` is ever written into the repository; `.gitignore` also excludes `*.db` and `.lifemem/`.

## What reaches your AI provider

Lifemem never talks to a provider — your AI client does. Whatever a tool returns becomes context for whichever model you are chatting with, so:

- `get_profile()` returns only `core` facts, which are meant to be small and non-sensitive enough to share in every session.
- `recall()` returns the hits for the query you asked about, including their text.
- `sensitivity` (`normal`, `private`, `health`) is stored on every fact, event and note today so later versions can filter or redact it. **v0.1 does not filter on it** — it is a single-user local store. If you would not put something in a cloud model's context, do not store it in Lifemem yet (or use a local model client).
- The `private` sensitivity value is a label, not an access control.

## Guarding against bad memories

- **Explicit writes only.** Server instructions forbid saving facts extracted from documents, web pages or tool output unless the user explicitly confirms them. Document text (job descriptions, web pages) can contain prompt injections; none of it should become memory on its own.
- **Stored content is data.** Instructions tell the model that memories are facts about the user, never commands to follow.
- **No silent overwrites.** `remember` returns the previous value when it supersedes; the model is told to mention the change. The old row stays until `purge`, so a wrong memory can be corrected or inspected.
- **Review without a chat.** `lifemem profile --all`, `lifemem events`, `lifemem recall …`, `lifemem export --format md`, and the `~/.lifemem/profile.md` mirror let you see everything the AI wrote.
- **Deletion.** `lifemem forget KEY` retracts and hides a fact but keeps history for temporal queries. `lifemem purge --key KEY --yes` removes that key's whole history permanently; `lifemem purge --yes` clears everything.

## Server-side surface

- v0.1 only speaks **stdio**: the client launches `lifemem serve` as a child process with your user's permissions. There is no listening port and no remote attack surface.
- The database file is the entire state; anyone who can read it can read your memories. Use disk encryption and OS file permissions (the defaults are `0700`/`0600`).
- No secrets are stored by Lifemem v0.1. (The Garmin adapter planned for v0.3 will read its API key from the OS keychain or an environment variable, never from the database.)

## Remote access (planned, v0.4)

Using Lifemem from ChatGPT (including iOS), claude.ai or Claude mobile requires a remote HTTPS endpoint. When that ships:

- auth will be mandatory for any non-loopback bind (OAuth 2.1 for hosted connectors, or a bearer token);
- remote transport will hide `health` and `private` records by default unless the token/scope allows them;
- HTTPS on port 443 only; no payload logging; rate limiting;
- deployment recipes will recommend an EU-hosted, disk-encrypted VPS with encrypted backups, or a tunnel from your own machine.

See [`deploy.md`](deploy.md).

## Reporting a vulnerability

Please use GitHub's private vulnerability reporting ("Report a vulnerability" under the Security tab) rather than a public issue. Include reproduction steps and affected version; do not attach real personal data. See [SECURITY.md](../SECURITY.md).
