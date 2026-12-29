# How Lifemem compares

Lifemem sits in the "persistent memory for AI" space, which already has good open-source projects. Here is an honest comparison as of December 2026; stars and features change, so check the projects themselves.

| | **Lifemem** | basic-memory | engram | mem0 | Garmin / Strava MCPs | quantified-self-mcp | life-compass |
|---|---|---|---|---|---|---|---|
| Shape | MCP server + CLI + Python service | MCP server | MCP server (Go binary) | memory layer + MCP | MCP servers per source | MCP server | MCP server + dashboard |
| Licence | Apache-2.0 | AGPL-3.0 | check repo | Apache-2.0 (open-core) | MIT (community) | MIT | MIT |
| Traction (★, approx.) | new | ~5.1k | ~8.7k | large | 100–1700 | ~45 | new |
| Works with any MCP client, no LLM inside | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| Typed core profile shown every session | ✅ | ❌ (notes) | ❌ | extracted memories | ❌ | ❌ | partial (goals) |
| Temporal facts with `as_of` history | ✅ | ❌ | ❌ | partial | ❌ | ❌ | ❌ |
| Dated life timeline (events) | ✅ | ❌ | ❌ | ❌ | raw activities | metrics | habits |
| Notes / documents | notes (v0.1); documents in v0.2 | ✅ knowledge graph | code-focused | ✅ | ❌ | health exports | reflections |
| Career: CV, job descriptions, applications | v0.2 | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| Health & activity: generic activities, sleep, vitals, health events; FIT/GPX/TCX/JSON/CSV import; aggregates | v0.3 | ❌ | ❌ | ❌ | live data only | analytics from exports | ❌ |
| Health documents: doctor PDFs, OCR, categorise, reminders, lab trends | v0.5 | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| Deterministic analytics | v0.3 | ❌ | ❌ | ❌ | ❌ | ✅ | ❌ |
| Local-only, no network | ✅ | ✅ (cloud optional) | ✅ | partial | varies | ✅ | ✅ |

## What Lifemem is for

Lifemem is for the case where **the assistant should know you across sessions and across tools**: your watch, your goals, what you applied for, how the race went — and should be able to say *when* it learned it and *what was true before*.

Its distinguishing pieces are:

1. **A typed core profile with limits** (max 60 facts, ≤ 200 chars) designed to be injected at the start of every session cheaply.
2. **Temporal facts** — `remember` supersedes with validity intervals; `recall(as_of=…)` answers historical questions.
3. **A dated timeline of events** and **notes**, searchable together with facts.
4. **Citations by id** so answers can point at the memory they used.
5. **Domain memory layers** feeding the same timeline and profile: career and documents (v0.2), provider-neutral health/activity data with deterministic analytics (v0.3 — see [health-data.md](health-data.md)), health documents on the roadmap (v0.5 — see [health.md](health.md)). It sits beside source MCPs such as Garmin and Strava rather than replacing them.

## When you should use something else

- **You want a Markdown knowledge graph for human notes** → [basic-memory](https://github.com/basicmachines-co/basic-memory) is mature, local-first and does that very well. (AGPL — relevant if you plan to build on its code.)
- **You want memory for coding agents** → [engram](https://github.com/Gentleman-Programming/engram) or similar tools are focused on project/code memory.
- **You want automatic memory extraction from chats at scale** → mem0 and hosted memory services offer that, with the trade-off of another service in the loop.
- **You only want to ask live questions about Garmin data** → [garmin-personal-mcp](https://github.com/Mason-Levyy/garmin-personal-mcp) (official Garmin Personal API, read-only) is the shortest path.
- **You want local health-export analytics with evidence tiers** → [quantified-self-mcp](https://github.com/Thecimal/quantified-self-mcp) is a strong fit.
- **You want a behavioural goal/habit coach** → [life-compass](https://github.com/naya85/life-compass) is purpose-built for that.

None of them is wrong; they solve neighbouring problems. Lifemem is designed to sit *alongside* source MCPs where they exist, not to replace them.

## What Lifemem deliberately does not do

- No LLM calls or chat interface — your client is the chat.
- No scraping or automatic ingestion from the web.
- No note-taking UI or graph visualisation (read `profile.md` or export Markdown).
- No hosted multi-user service in the open-source roadmap; remote mode (v0.4) is single-user, self-hosted, authenticated.
- No medical, training or career advice — it stores evidence and does arithmetic; the model talks.
