# FAQ

**Does it work if my AI is on my phone?**
Not in v0.1. ChatGPT (including iOS) and claude.ai/Claude mobile do not connect to servers on your machine — their cloud calls a public HTTPS endpoint. v0.1 is a local stdio server for desktop clients (OpenCode, Claude Desktop, Claude Code, Codex CLI, Cursor). Remote mode is v0.4; see [deploy.md](deploy.md).

**Does Lifemem need Ollama or an API key?**
No. It has no LLM inside and no embedding model. The model in your AI client does the reasoning.

**Which clients are supported?**
Anything that speaks MCP over stdio. `lifemem connect` has built-in setup for OpenCode, Claude Desktop, Claude Code, Codex and Cursor; `--print` gives the snippet for everything else.

**Why isn't my AI calling `get_profile()` at the start of a session?**
MCP tools are pull-based — the model has to choose to call them. Lifemem returns instructions at initialisation (OpenCode puts them in the system prompt; Claude and others pass them to the model), and `lifemem connect <client> --instructions` adds a three-line block to the client's global instruction file as a safety net. Start a new session after connecting, and check `lifemem doctor`. You can always nudge: "Use the Lifemem `get_profile` tool first."

**Are my facts sent to the model provider?**
Whatever a tool returns enters your client's model context, exactly like anything else in the conversation. `get_profile()` is intentionally limited to a small set of non-sensitive core facts; `recall()` returns only the hits for the query. Lifemem itself never sends anything anywhere. See [privacy.md](privacy.md).

**Where is my data? How do I back it up or delete it?**
`~/.lifemem/lifemem.db` (override with `LIFEMEM_HOME`). `lifemem export -o backup.json` backs up everything including history; `lifemem import backup.json` restores it. `lifemem forget KEY` retracts; `lifemem purge --key KEY --yes` hard-deletes that key's history; `lifemem purge --yes` wipes everything.

**What happens when I tell it a new value for an existing fact?**
The old value is marked `superseded` with an end time and the new one becomes active. `get_profile()` shows the new value, `recall(as_of=<past date>)` still returns the old one, and the model is told to mention what changed.

**Why core facts only in `get_profile()`?**
Every session that calls it pays for the output in context. Core facts are the handful you want every AI to know without asking (identity, devices, goals, key preferences). Everything else is found on demand with `recall()`.

**Why 60 core facts / 200 characters?**
To keep the profile small enough that calling it every session stays cheap and fast. Longer text belongs in `remember(core=false)` or `add_note()`.

**Is search semantic?**
No — v0.1 uses SQLite FTS5 keyword search (porter stemming, OR over tokens) plus a substring fallback and recency boost. That keeps installs light and offline; optional local embeddings are on the v0.4 roadmap.

**Can two clients write at the same time?**
Yes. SQLite WAL mode and `busy_timeout` serialise writes; every write is one transaction. Each MCP call opens its own connection, so a CLI write is visible to a running session on its next call.

**Can I use several separate profiles?**
Point `LIFEMEM_HOME` at another directory (for example in a shell alias or a per-project MCP env): `LIFEMEM_HOME=~/work-mem lifemem serve`.

**Why is there no update/delete tool for events and notes?**
Events are an append-only timeline by design. Notes can be replaced with `add_note(..., note_id=…)`. Facts are superseded or retracted, never overwritten. Hard deletion is deliberately a human CLI action (`purge`).

**Does Lifemem sync with Garmin or Strava?**
Not directly, and it does not need to. Garmin and Strava have their own MCP servers for live queries and credentials. Lifemem is the durable memory beside them: `lifemem health import` ingests local FIT/GPX/TCX/JSON/CSV exports, and an agent can copy normalized values from a source MCP into Lifemem with `remember_health()` so history and aggregates survive across providers. Everything defaults to `health` sensitivity and is withheld from AI clients unless you opt in. See [health-data.md](health-data.md).

**Can Lifemem read my doctor's PDFs — referrals (beutaló), lab results, prescriptions, receipts?**
Not yet. Structured health data (activities, sleep, vitals, body measurements, health events) works in **v0.3**; PDF document support is planned for **v0.5**: local PDF text extraction with Hungarian OCR fallback, filtering, categorisation, reminders, lab trends and visit-prep summaries. Everything will be stored as `health` records — withheld from AI clients by default, processed locally only, with identifiers masked in AI outputs. Design, privacy rules, phases and open questions: [health.md](health.md).

**Does it work on Windows or Linux?**
Yes; the code is pure Python + stdlib SQLite. The project supports Python 3.12+, and CI runs the test suite on the latest Ubuntu with Python 3.12, 3.13 and 3.14 (plus a wheel smoke test on 3.12 and 3.14). macOS is covered by local runs. Claude Desktop's config path is resolved per platform; on Windows `~/.lifemem` lives in your user profile.

**How does Lifemem differ from `basic-memory`, `engram` or `mem0`?**
See [comparison.md](comparison.md). Short version: those are generic memory/note stores for AI; Lifemem is a typed core profile with temporal facts, a dated life timeline, cited recall, versioned documents, generic health/activity data and deterministic analytics.

**Why can't my AI see my private or health records?**
By design. MCP tools only return records whose `sensitivity` is in `LIFEMEM_EXPOSE_SENSITIVITY`, which defaults to `normal` only; `private` and `health` records are withheld from `get_profile`, `recall` and the `lifemem://profile` resource. Your local CLI (`profile`, `recall`, `export`) and the `profile.md` mirror always show everything to you. Run `lifemem privacy` to see the current policy and counts. To let your AI read more, set `LIFEMEM_EXPOSE_SENSITIVITY` in the MCP server's environment (for example `normal,private`, or `all` for a local model), then restart the client. See [privacy.md](privacy.md).

**Can I store passwords or API keys in Lifemem?**
No. Values, titles, details, notes, tags and provenance notes that look like credentials (API keys, GitHub tokens, private keys, JWTs, `password=…`) are refused with `secret_detected` and nothing is written. Keep secrets in a password manager and store only a reference in memory.

**Does anything personal leak through the repository?**
Only the synthetic persona ("Maya Lindqvist") is used in examples, tests and docs. CI runs `scripts/privacy_scan.py` on every tracked file and fails on email addresses, phone numbers, absolute home paths or credential shapes. The scanner is a safety net, not a guarantee — never paste real memories into issues or pull requests.

**Is this medical or financial advice?**
No. Lifemem stores and retrieves what you tell it and does arithmetic; it does not give advice, diagnosis or coaching. Health/activity/sleep data (v0.3) is labelled `health` sensitivity by default and presented as data, not medical interpretation.

**What licence is it under?**
Apache-2.0. You can use, modify and redistribute it, including commercially, provided you keep the licence and NOTICE notices.
