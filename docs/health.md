# Health documents (v0.5 roadmap)

> **Status:** design sketch for **v0.5**, after v0.2 Career, v0.3 Health data and v0.4 Anywhere. Structured health/activity/sleep data shipped in v0.3 — see [health-data.md](health-data.md); this page covers the doctor-PDF/document layer.
> Nothing on this page is implemented yet. It records *what* we want to build, the privacy rules that come first, and how we will know each phase works.

## Why

In Hungary — and in much of the EU — your health record arrives as a pile of PDFs, not as a database. A typical year produces:

- **beutaló** (GP or specialist referral), often with a printed validity period
- **laboreredmény** (lab results) with dozens of rows: analyte, value, unit, reference interval
- **szakorvosi lelet** (specialist report) and **zárójelentés** (discharge summary)
- **képalkotó lelet** (ultrasound / X-ray / MR / CT report)
- **recept / e-recept** (prescription), **gyógyszertári számla** (pharmacy receipt)
- **táppénz / keresőképtelenség** (sick-leave certificate), **oltási igazolás** (vaccination record)

They are a mix of digital PDFs and phone photos of paper; written in Hungarian with local abbreviations; saved in Downloads by whoever happened to process them. Nobody reads them again until a doctor asks "when was your last TSH?" or a referral quietly expires.

**Lifemem's job for v0.5:** bring these documents into your local memory so that you — and, if you opt in, your AI assistant — can **filter, categorise, get reminded and prepare**. It is evidence about your health, not a medical record system and not a doctor.

## Design principles (health-specific)

1. **Health by default, hidden from AI by default.** Every document, page, extracted lab value and reminder gets `sensitivity = "health"`. MCP tools return none of it until the owner opts in with `LIFEMEM_EXPOSE_SENSITIVITY=health` (or `all`), exactly like health facts today. The CLI is the owner's full view.
2. **Local-only processing.** Text extraction and OCR run on this machine. No cloud OCR, no upload, no telemetry. Optional AI helpers must be local (for example Ollama on the same machine); the Lifemem server still contains no LLM SDK.
3. **The original PDF is the source of truth.** Extracted text, categories, lab rows and dates always point back to `document id + page` and carry the method (`text`, `ocr`) and confidence. Nothing is presented as fact without a citation.
4. **Evidence, not advice.** Lifemem is not a medical device. It never diagnoses, never changes doses, never interprets beyond the printed reference interval. Answers are framed as "what your documents say" and "ask your clinician about this".
5. **Owner-controlled retention.** One command hard-deletes the original file, its pages, extracted fields, reminders and index rows.
6. **Identifiers are masked by default in AI outputs.** TAJ number, tax number, home address, phone numbers and e-mail addresses found in documents are redacted before anything reaches an MCP client; the local CLI shows full text to the owner.
7. **Confirm before trusting.** Categories, reminders and lab values extracted automatically are suggestions until the user confirms or corrects them in `lifemem health review`.

## Shared document layer (v0.2, reused here)

v0.2 Career ships the generic **documents** substrate: stable `documents`, immutable `document_versions` with content-addressed original files under `~/.lifemem/documents/`, `document_pages`, a dedicated FTS5 index and page-level citations. It is used first for CV JSON, job descriptions and generated CV reports. v0.5 reuses this layer with health kinds, PDF page numbers, OCR method/confidence and its own derived tables instead of building a second index or file store. The sketched tables below remain the v0.5 target; the already-shipped foundation is documented in [data-model.md](data-model.md) and [career.md](career.md).

### Data model sketch

| Table | Holds |
|---|---|
| `documents` | `id`, `kind` (`lab_result`, `referral`, `specialist_report`, `imaging_report`, `discharge_summary`, `prescription`, `pharmacy_receipt`, `invoice`, `vaccination`, `sick_leave`, `other`), `title`, `sha256`, `original_path`, `pages`, `doc_date`, `provider`, `specialty`, `patient`, `language`, `sensitivity` (default `health`), `status` (`inbox`, `reviewed`), `meta` JSON, `added_at` |
| `document_pages` | `document_id`, `page`, `text`, `method` (`text` / `ocr`), `confidence` |
| `documents_fts` | FTS5 over page text (Hungarian + English tokenisation) |
| `lab_results` | `id`, `document_id`, `page`, `analyte`, `value`, `unit`, `ref_low`, `ref_high`, `taken_at`, `flag` (`low` / `normal` / `high` from the printed interval only) |
| `reminders` | `id`, `document_id`, `page`, `kind`, `title`, `due_date`, `status` (`pending` / `done` / `dismissed`), `notes`, `created_at` |
| `medications` (derived) | name, dose and schedule **as stated in documents**, with source document ids; never edited into advice |

Originals are stored content-addressed under `~/.lifemem/documents/` (directories `0700`, files `0600`).

## Capabilities

### 1. Ingest and filter

- `lifemem health add <file.pdf …>` or drop files into an inbox folder; duplicates are detected by SHA-256.
- Text-based PDFs are parsed locally (for example `pdfplumber` or PyMuPDF). Scanned pages fall back to local OCR with Hungarian + English language data (Tesseract `hun+eng`); OCR pages are marked as such and never treated as more reliable than the image.
- Handwritten annotations are flagged as unreadable evidence rather than guessed.
- Search and filters: full text, document kind, date range, provider / specialty, patient (self or family member), tags. Examples:
  - `lifemem health list --type lab --since 2026-01-01`
  - `lifemem health search "TSH"`
  - `lifemem health show <doc_id> --pages 2-3`
- MCP: `search_kb(query, kinds?, ...)` returns page-cited hits; `get_document(id, version?, page?)` returns one document version with its text (identifiers masked). Both reuse the v0.2 document tools and add health filters without building a second index; they are filtered by the exposure policy first.

### 2. Categorise and review

Two stages, both explainable:

1. **Deterministic Hungarian cues** — keyword and layout rules on the first page and headers (offline, fast, no model): `Beutaló` → referral, `Laboratóriumi lelet` / `vérkép` → lab result, `Zárójelentés` → discharge summary, `Recept` / `e-recept` → prescription, `Számla` / `nyugta` → invoice, `Oltási igazolás` → vaccination, `Táppénz` / `keresőképtelenség` → sick leave, and so on.
2. **Optional local LLM classification** (Ollama on the same machine) for documents the rules cannot place, producing a suggestion with confidence and a short reason.

Metadata extracted with the category: document date (multiple Hungarian date formats), provider / institution, specialty, patient (owner or an explicitly labelled family member), amounts on receipts, and language. `lifemem health review` walks through unconfirmed items one by one; confirmations and corrections are stored with their source.

### 3. Remind

Reminders are derived only from what a document or the user explicitly states — never from assumed medical schedules:

- printed validity / expiry dates (for example a referral's validity period)
- follow-up intervals written on a report ("kontroll …")
- prescription renewal / medication refill dates
- screening or check-up dates mentioned by a clinician
- invoice warranty or claim deadlines

Each reminder links to `document id + page`, is confirmed by the user, and can be marked done or dismissed. There is no notification server in the core; instead:

- MCP: `list_reminders(due_before?)` (health records, so exposure-policy filtered)
- CLI: `lifemem reminders due`, `lifemem reminders done <id>`
- Calendar: `lifemem reminders export --ics reminders.ics` imports into any calendar app

### 4. Analyse and prepare

- **Lab extraction and trends.** Deterministic parsing of lab tables into `lab_results` (analyte, value, unit, reference interval, date). Flags come only from the printed interval. `lifemem health trend "TSH"` shows values over time with document/page citations; `lifemem health compare <doc_a> <doc_b>` lines up two panels.
- **Medication list.** Collects "name, dose, frequency" as written, with source ids and dates, so you can show a clinician what you actually take. It never suggests changes.
- **Visit prep.** `lifemem health summary --since 2026-01-01 -o visit-prep.md` produces a one-page brief: recent documents timeline, active medications as stated, latest labs with out-of-range markers, due reminders and questions to ask. You decide whether to share the file.
- **AI question answering (opt-in).** Once health records are exposed to a client, the model answers from cited pages only, under the same "evidence, not advice" instruction: no diagnosis, no treatment or dose recommendations, no web search of your health details, and an explicit "discuss this with your clinician".

## Safety boundaries and non-goals

- **Not a medical device.** No diagnosis, triage, treatment or dose advice, no drug-interaction checking, no emergency use. The output is data extraction and document navigation.
- **No EESZT / DÁP / e-recept integration in v0.5.** We do not assume an individual-accessible API; importing the PDFs you were given is the path. Revisit only if a usable official export exists.
- **No cloud OCR, no cloud LLM, no telemetry, no sharing** with insurers, employers or anyone else.
- **Family members' documents** are supported only as explicit `patient` labels, kept in the same local store with consent of the owner; nothing becomes visible to AI without the same opt-in.

## Privacy commitments for v0.5

- All health documents default to `sensitivity = "health"` and are withheld from `search_kb`, `get_document`, `list_reminders` and any profile view unless `LIFEMEM_EXPOSE_SENSITIVITY` includes `health`.
- Tool output masks identifiers (TAJ, tax number, address, phone, e-mail) by default; the local CLI/export keeps the full text for the owner.
- Originals and extracted text live only under `~/.lifemem/documents/` with owner-only permissions; the repository privacy scanner keeps real health data out of the repo and tests use synthetic documents only.
- `lifemem health purge --doc <id> --yes` hard-deletes the original, pages, lab rows, reminders, document record and FTS entries.
- Encrypted-at-rest storage (per-document encryption or SQLCipher) is evaluated for v0.5; until then, full-disk encryption is recommended. Backups (`lifemem export`) contain health documents — treat them as sensitive, or use the planned `--exclude-health` flag.

## Phases

| Phase | Scope | Done when |
|---|---|---|
| **0.5.0 — Ingest & find** | local text extraction + OCR fallback, original/page storage, dedupe, FTS, `health add/list/show/search`, identifiers masked, `health purge` | "Find my last TSH lab in the pile and cite the page" |
| **0.5.1 — Categorise & review** | Hungarian cue classifier + optional local LLM suggestion, metadata extraction, `health review`, family-member labels | "All 2026 referrals sorted; one wrong category corrected" |
| **0.5.2 — Remind** | reminder extraction with confirmation, `reminders due/done`, ICS export, MCP `list_reminders` | "Referral expiry and follow-up are in my calendar" |
| **0.5.3 — Analyse & prepare** | lab table extraction + trends, medication list, visit-prep summary, opt-in cited health Q&A | "One-page brief for my GP with out-of-range labs and questions" |

## Open questions

1. Which document types dominate *your* pile? A handful of anonymised samples (or just the layout types) would calibrate the Hungarian cue list and lab-table parser.
2. Hungarian only, or Hungarian + English documents side by side? (OCR plan: `hun+eng`.)
3. Should family members (children, partner) live in the same store with a `patient` label?
4. Reminders: `.ics` export plus MCP tools is enough, or do you want optional local desktop notifications?
5. May v0.5 use a local LLM (Ollama) for classification and summaries, or should it stay heuristics-only?
6. Is encrypted-at-rest a v0.5.0 requirement or a later phase?
