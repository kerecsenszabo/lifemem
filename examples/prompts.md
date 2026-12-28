# Prompts to try

Copy-paste these into any MCP client connected to Lifemem. They work best after
`lifemem init --demo` (synthetic persona "Maya Lindqvist") or with your own facts.

## First session — teach it something

- "What do you know about me?" → the model calls `get_profile()`.
- "Remember that my watch is a Garmin Forerunner 965."
- "Remember that I'm training for the Berlin half marathon on 2027-04-11, goal sub 2:00."
- "Remember that I don't want contract roles — unless they're remote-first and at least three months." (non-core)
- "Log that I applied to Acme for Senior AI Engineer today, referral from Sam."
- "Log that I ran the Berlin tune-up 10k in 47:12 on 2026-12-13."
- "Save a note called 'Taper plan': last long run Sunday 21k, then three easy runs of 30–40 min, no hard intervals after Tuesday."

## Later sessions — check that it remembers

- "How should I taper this week? Use what you know about me."
- "What did I decide about contract roles?"
- "Which roles have I applied to, and what happened with each?"
- "What's my half marathon goal and how does my 10k time look against it?"

## History and corrections

- "Actually I switched to a Garmin Forerunner 975 — update that."
- "What watch did I have before the switch?" → `recall(as_of=<date before the change>)`.
- "Forget that I don't want contract roles — that changed."
- "What changed in my profile this month?"

## If the model forgets to use Lifemem

Some clients need a nudge; name the tool explicitly:

- "Use the Lifemem `get_profile` tool first, then answer."
- "Save that with Lifemem `remember`, key `device.watch`, core true."
- "Search your Lifemem memory with `recall` before answering and cite the ids."

To make this automatic, run `lifemem connect <client> --instructions` to add a
three-line block to the client's global instruction file.
