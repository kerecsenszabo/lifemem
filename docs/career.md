# Career and documents

Lifemem v0.2 adds a generic **documents layer** for things you provide: your CV, job descriptions, generated CV reports, and later health documents. A document is a stable record with immutable versions and page-level citations.

The career tools are conventions on top of that layer:

| Kind | Typical source | Default sensitivity |
|---|---|---|
| `cv` | `kerecsen.xyz/data/cv.json` | `private` (`normal` for a public master CV) |
| `job_description` | `ai-job-assistant/data/job_descriptions/*.txt` | `normal` |
| `cv_report` | `ai-job-assistant/output/*.report.json` | `private` |
| `text`, `markdown`, `json` | anything you supply | `normal` |

Lifemem does **not** track applications. LinkedIn stays the source of truth for where applications stand; there is no application-status tool, no manual duplicate entry and no LinkedIn login or scraping.

## Remembering a document

Files enter only when you pass a path or content explicitly. There are no default repository paths, background watchers or network calls.

```bash
lifemem documents add CV.json --kind cv --key cv:master --title "My CV"
lifemem documents add notes.md --kind markdown
echo '{"name": "…"}' | lifemem documents add - --kind cv --key cv:master
```

`add_document` is also available over MCP for content you paste or otherwise supply in conversation. MCP accepts text/JSON content, never a filesystem path.

## Tracking changes

Track a local file once, then call sync after it changes:

```bash
lifemem documents track data/cv.json --kind cv --key cv:master --title "CV"
lifemem documents sync data/cv.json
lifemem documents sync --all
```

- Content is hashed before writing. Unchanged files are a no-op.
- JSON objects are canonicalised for the change check: whitespace and key order do not create a version; real content changes do.
- The document ID and key stay stable. A changed file creates version 2, 3, … while older versions remain resolvable.
- A malformed file or one containing a credential is skipped; the current version stays intact.
- Removing a source file does not delete what was already remembered. Use `documents purge ID --yes` to hard-delete.
- `documents sources` (owner-only CLI) lists tracked paths. Paths are never returned by MCP.

A git hook or publish script can run `documents sync` after a commit. Example for a hook that syncs exactly what was committed:

```text
git show HEAD:data/cv.json | lifemem documents add - --kind cv --key cv:master --title "CV"
```

## Career sync convenience

```bash
lifemem career sync --cv ../kerecsen.xyz/data/cv.json --cv-sensitivity normal \
  --jobs ../ai-job-assistant/data/job_descriptions \
  --reports ../ai-job-assistant/output
```

- CV: tracked under `cv:master`, private by default. Pass `--cv-sensitivity normal` when the master CV is already public (for example the kerecsen.xyz site); changing the option updates an existing tracked CV's sensitivity. The kerecsen.xyz git hook uses `normal`.
- Job descriptions: each `*.txt` becomes a `job_description` with key `job:<filename-stem>`. Leading `Company:`, `Title:`, `Location:`, `URL:` and `Posted:` header lines are copied to metadata; nothing is guessed from the prose. You can enrich metadata later with the generic tools.
- Reports: `*.report.json` files become private `cv_report` documents. A report is linked to a job by metadata when its `job_fingerprint` equals the SHA-256 of the stripped job-description text. If the report carries `source_cv_sha256` (written by `ai-job-assistant`), it is also linked to the matching CV document and version through `cv_key`, `cv_document_id` and `cv_version`. Otherwise it remains searchable but unlinked. `source_cv_ref` and `source_cv_schema_version` are kept as metadata.
- Sources are opened read-only.

Generated report registration is available for local automation:

```bash
lifemem career register-artifact --job example-labs \
  --file output/example-labs-cv.report.json --generated-at 2026-12-29 --json
```

It adds/updates a private report document and, only when the content is new, logs a private `cv_generated` event. When the report's `source_cv_sha256` matches an already remembered CV version, the report gets the same `cv_key`, `cv_document_id` and `cv_version` links. This records local generation work, not application status. The CLI is optional: Lifemem never imports or requires `ai-job-assistant`.

## Searching and citing

`search_kb` searches current versions by page and returns `document_id`, `version`, `page`, `anchor` and a snippet. `get_document` reads the current or an explicit older version. `list_documents` lists visible documents and can filter by kind.

```json
{"document_id": "d_…", "version": 2, "page": 3, "anchor": "/skills", "text": "…"}
```

CVs and reports are private by default, so default MCP clients see only normal documents such as job descriptions. A public master CV synced with `--cv-sensitivity normal` is visible under the default policy while generated reports stay private. To let an AI client read private career documents too, set `LIFEMEM_EXPOSE_SENSITIVITY=normal,private` (or `all`) in the server environment. The owner CLI (`documents list/search/show`) always shows everything.

```bash
lifemem kb search "Python SQL" --json
```

`lifemem kb search` obeys the same exposure policy as MCP, for thin clients that want the KB over the CLI.

## Originals and deletion

Original bytes are stored content-addressed under `~/.lifemem/documents/`; the directory is `0700` and every file `0600`. Pages are derived text used for search and citations. `lifemem documents purge <document-id> --yes` deletes the document, all versions, pages, tracked-source links and any unreferenced original blob. `lifemem purge --yes` wipes documents too.

Only UTF-8 text and JSON are supported in v0.2. PDF extraction, OCR, categories and health-specific review belong to v0.5 and reuse this same layer.
