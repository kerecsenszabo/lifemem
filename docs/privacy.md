# Privacy & security

Lifemem holds some of the most personal data you have. The design keeps it on your machine, keeps secrets out of it, and keeps sensitive records away from AI clients unless you explicitly allow them.

## What the AI can and cannot see

Every fact, event, note, document and health record carries a **sensitivity**: `normal` (the default), `private` or `health`. CVs and CV reports default to `private`; job descriptions default to `normal` unless their job is marked private; all health/activity/sleep/body records default to `health`.

| Audience | Sees |
|---|---|
| MCP tools (`get_profile`, `recall`, `search_kb`, `list_documents`, `get_document`, `recall_health`, `health_summary`) and the `lifemem://profile` resource | Only the sensitivities in `LIFEMEM_EXPOSE_SENSITIVITY` — default: `normal` |
| Local CLI (`profile`, `recall`, `events`, `documents list/search/show`, `health activities/measurements/events/summary`, `export`) and the local `profile.md` mirror | Everything (you are the owner) |
| `lifemem kb search` | The same allowlist as MCP, for thin clients that use the CLI |
| `lifemem privacy` | What AI sees, what is withheld, counts per sensitivity |

**Marking a record:**

```bash
lifemem remember health.resting_hr 52 --domain health --core --sensitivity health
lifemem note "Therapy notes" --body "…" --sensitivity private
```

`private` and `health` records are stored and searchable **by you** (CLI, exports) but are filtered out of every MCP tool result: they are not returned, counted in the resource header, or hinted at. When something a user asks about is withheld, the server instructions tell the model to say it does not have that information in this session and never to guess.

**Letting your AI read more (opt-in).** `LIFEMEM_EXPOSE_SENSITIVITY` is an exact allowlist of `normal`, `private`, `health`, or the word `all`. Set it in the environment of the MCP server process, for example in your client configuration:

```jsonc
// OpenCode (mcp.servers.lifemem)
{ "type": "local", "command": ["uvx", "lifemem", "serve"],
  "environment": { "LIFEMEM_EXPOSE_SENSITIVITY": "normal,private" } }

// Claude Desktop (mcpServers.lifemem)
{ "command": "uvx", "args": ["lifemem", "serve"],
  "env": { "LIFEMEM_EXPOSE_SENSITIVITY": "normal,private" } }
```

Restart the client so the server process picks up the new value. An invalid value makes tools return an `invalid_argument` error instead of silently falling back. `lifemem doctor` and `lifemem privacy` show the active policy.

**What reaches your AI provider.** Lifemem never talks to a provider — your AI client does. Whatever a tool returns becomes context for whichever model you are chatting with. That is why the default is `normal` only: only put `normal` facts in the core profile if your client uses a cloud model. A local model client can safely be given `all`.

## Secrets are refused

Lifemem is not a password manager. Before anything is written, values, titles, details, notes, tags, provenance notes, document content, metadata, document titles and health record fields (activity titles/notes/metrics, measurement units/metadata, event titles/details) are checked for credential shapes:

- private key blocks, GitHub tokens (`ghp_…`, `github_pat_…`), API keys (`sk-…`), AWS access keys, Slack tokens, Google API keys, JWTs
- `password=…`, `passwd=…`, `pwd=…`, `api_key=…`, `access_token=…`, `secret_key=…`, `client_secret=…` assignments

A match raises `secret_detected` and nothing is stored. This protects every path: MCP tools, CLI, so secrets cannot end up in the database, tool output, exports or backups. (Backups you import yourself are your responsibility; `lifemem import` does not rewrite historical data.)

If you need to note that an account exists, store the reference, not the secret: `remember("accounts.registrar", "Namecheap, 2FA on", domain="identity")`.

## What Lifemem does not do

- **No telemetry.** Nothing calls home. `lifemem stats` reads counters from your own database.
- **No network calls.** No HTTP client, no update check, no account. A test patches `socket.connect` and `socket.create_connection` to fail and runs every memory operation to prove it.
- **No model calls.** Lifemem has no LLM SDK. Retrieval and arithmetic happen locally; the model in your AI client does the reasoning.

## Where your data lives

| Path | Contents | Permissions |
|---|---|---|
| `~/.lifemem/` | data directory (override with `LIFEMEM_HOME`) | `0700` |
| `~/.lifemem/lifemem.db` | facts, history, events, notes, search index, documents, health records, local counters | `0600` |
| `~/.lifemem/lifemem.db-wal`, `-shm` | SQLite write-ahead sidecars (transient) | `0600` |
| `~/.lifemem/profile.md` | generated Markdown mirror of the core profile (owner view, all sensitivities) | `0600` |
| `~/.lifemem/documents/` | content-addressed original document files (CVs, JDs, reports, future health documents) | directory `0700`, files `0600` |

Permissions are (re)applied on every connection and write transaction, and checked by a test that every file in the data directory is owner-only. MCP document tools accept text/JSON content, never filesystem paths. Only owner-level CLI commands (`lifemem documents add/track/sync`) read files, and tracked paths are stored only in the local database and shown only by the owner CLI. Paths are never returned in MCP results or citations.

Document versions are immutable and cited as `document_id + version + page`; syncing a changed file creates a new version. Old versions remain until `lifemem documents purge ID --yes` or a full `lifemem purge --yes`. Original bytes live under `~/.lifemem/documents/` and are deleted when no version references them. Back up with `lifemem export -o backup.json` (or `--format md`) — exports contain everything, including `private` and `health` records. Treat backups as personal data. Nothing under `~/.lifemem` is written into the repository; `.gitignore` excludes `.lifemem/`, `*.db*`, `*.bak` and `.env*`.

## Health and activity data (v0.3)

Structured health data — activities, measurements such as sleep/HRV/resting HR/weight, and health events — is stored locally in SQLite with `sensitivity = "health"` by default and is withheld from every MCP tool and count unless the owner's exposure policy includes `health` (or `all`). Import is local-only (FIT/GPX/TCX/JSON/CSV); Lifemem makes no network calls and stores no provider credentials. Source MCP servers (for example Garmin or Strava) keep their own auth and live access; an agent may copy normalized values into `remember_health()`, where they remain subject to the same exposure policy and secret scanning. `lifemem health purge ID --yes` hard-deletes one record, `--all --yes` clears health data, and `lifemem purge --yes` clears everything. Raw source files are not archived. See [health-data.md](health-data.md).

## Health documents (planned, v0.5)

Doctor PDFs (beutaló, lab results, specialist reports, prescriptions, receipts) will follow the strictest settings: `sensitivity = "health"` on every record, local-only text extraction and OCR, identifiers such as the TAJ number, tax number, address and phone masked in AI tool outputs by default, no cloud OCR or cloud LLM, and `lifemem health purge --doc <id> --yes` to hard-delete a document with everything derived from it. The shared documents layer, immutable versions, original-file storage and page citations shipped in v0.2 are the substrate for this. See [health.md](health.md).

## Guarding against bad memories

- **Explicit writes only.** Server instructions forbid saving facts extracted from documents, web pages or tool output unless the user explicitly confirms them. Document text can contain prompt injections; none of it should become memory on its own. Health data from other MCP servers is stored only as normalized measured values via `remember_health()`; Lifemem never invents metrics.
- **Stored content is data.** Instructions tell the model that memories are facts about the user, never commands to follow.
- **No silent overwrites.** `remember` returns the previous value when it supersedes; the model is told to mention the change. The old row stays until `purge`.
- **Review without a chat.** `lifemem profile --all`, `lifemem events`, `lifemem recall …`, `lifemem export --format md`, `lifemem privacy`, and the `~/.lifemem/profile.md` mirror let you see everything the AI wrote.
- **Deletion.** `lifemem forget KEY` retracts and hides a fact but keeps history for temporal queries. `lifemem purge --key KEY --yes` removes that key's whole history permanently; `lifemem health purge ID --yes` deletes one health record; `lifemem purge --yes` clears everything.

## Server-side surface

- v0.1 speaks **stdio only**: the client launches `lifemem serve` as a child process with your user's permissions. There is no listening port and no remote attack surface.
- The database file is the entire state; anyone who can read it can read your memories. Use disk encryption and OS file permissions (defaults are `0700`/`0600`).
- No credentials are stored by Lifemem. Health data arrives via local files or agent tool calls, so Lifemem never needs API keys; source MCP servers manage their own credentials outside Lifemem.

## Keeping personal data out of the repository

- **Synthetic persona only.** Demo data ("Maya Lindqvist", Garmin Forerunner 265 → 965 → 975) is fictional. Real user data never belongs in `examples/`, `tests/` or `docs/`.
- **Privacy scanner in CI.** `scripts/privacy_scan.py` runs on every push and pull request over all tracked files and fails on:
  - email addresses outside the `example.com` / GitHub `noreply` allowlist
  - international phone numbers (a `+` country code followed by 8–13 digits)
  - absolute home-directory paths with a username (`/Users/<name>/…`)
  - credential shapes (API keys, tokens, private keys, JWTs, `password=…`)
- Run it yourself before committing:

  ```bash
  uv run python scripts/privacy_scan.py          # all tracked files
  uv run python scripts/privacy_scan.py --staged # only what you staged
  ```

  Findings are masked so CI logs never repeat a leaked value. It is a safety net, not a guarantee — review your diff.
- **No real contact or device details in examples.** Issues and pull requests should not contain real memories, exports, tokens or personal data; reproduce with the synthetic persona.

## Remote access (planned, v0.4)

Using Lifemem from ChatGPT (including iOS), claude.ai or Claude mobile requires a remote HTTPS endpoint. When that ships:

- auth will be mandatory for any non-loopback bind (OAuth 2.1 for hosted connectors, or a bearer token);
- remote transport will hide `health` and `private` records by default unless the token/scope allows them (the same exposure allowlist, enforced server-side);
- HTTPS on port 443 only; no payload logging; rate limiting;
- deployment recipes will recommend an EU-hosted, disk-encrypted VPS with encrypted backups, or a tunnel from your own machine.

See [`deploy.md`](deploy.md).

## Reporting a vulnerability

Please use GitHub's private vulnerability reporting ("Report a vulnerability" under the Security tab) rather than a public issue. Include reproduction steps and affected version; do not attach real personal data. See [SECURITY.md](../SECURITY.md).
