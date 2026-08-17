# Personal Knowledge Capture: Workflow and PRD

## 1. Document Status

- Status: reviewed product design
- Date: 2026-08-17
- Product stage: V1
- Intended user: one person
- Runtime: a Linux installation that is online only when its owner switches into Linux, typically every two or three days

## 2. Product Summary

This product turns a Feishu Base form into a low-friction intake point for personal knowledge. The user can submit a web link, a file, an image, or a pasted excerpt. When Linux next starts, or when the user manually starts a worker, the worker reads queued records, extracts content, calls the DeepSeek API, and writes structured Chinese results into the same Base.

Feishu is the collection, indexing, task-state, and review surface. The local worker performs extraction, local temporary-file handling, retries, and API calls. DeepSeek performs language understanding only.

## 3. Goals and Non-Goals

### Goals

1. Allow collection in roughly 30 seconds, without requiring a manually typed title or note.
2. Support web links, PDF/Office documents, and images/screenshots in V1.
3. Let the user process accumulated items whenever Linux is started, without a resident server or cloud function.
4. Produce a searchable knowledge index with Chinese summaries, key points, tags, and follow-up items.
5. Keep source files in Feishu and avoid exposing secrets or unnecessary raw content in logs.

### Non-Goals for V1

- Real-time processing while the Linux machine is off.
- Login-state scraping, anti-bot bypassing, or guaranteed extraction from WeChat, X, or QQ pages.
- Multi-user collaboration, public submissions, or permission tiers.
- Personal commentary/reflection fields.
- Full-text semantic/vector retrieval, knowledge Q&A, automatic weekly reports, or automatic deletion of source files.
- Automatically generating a Feishu cloud document for every item.

## 4. Confirmed Product Decisions

| Decision | Choice |
|---|---|
| Users | Personal use only |
| Feishu role | Base is the collection, index, queue, and retrieval UI; source files remain as Base attachments or Drive files |
| V1 inputs | Web links, PDF/Office files, images/screenshots; WeChat/X/QQ are source labels rather than dedicated crawlers |
| Title | Never required in the form; generated automatically from page title, filename, or source plus time |
| Note and attachment | Both optional, provided that at least one of link, attachment, or text excerpt exists |
| AI analysis | Enabled by default and can be disabled for an individual record |
| Output language | Chinese, preserving important original-language terminology where helpful |
| Scheduling | Run once at Linux startup and on manual demand; exit after processing |
| Personal commentary | Deferred to a later version |

## 5. Architecture

```mermaid
flowchart TD
    A["WeChat / X / QQ / web / local file"] --> B["Feishu Base form"]
    B --> C["Feishu Base: index and task queue"]
    C --> D["Base attachment or Feishu Drive file"]
    C --> E["Linux worker: startup or manual run"]
    D --> E
    E --> F["Downloader and extractor"]
    F --> G["DeepSeek API"]
    G --> H["Base: structured analysis result"]
```

### Component Responsibilities

| Component | Responsibility | Must not own |
|---|---|---|
| Feishu form | Fast submission and consent toggle | File parsing, API calls, retry policy |
| Feishu Base | Index, queue state, result display, filtering | Secrets, large temporary extracted text |
| Feishu Drive/Base attachment | Original-file storage | Local parsing cache |
| Linux worker | Queue claiming, download, extraction, chunking, model calls, retry, write-back | Long-term product UI or real-time event serving |
| DeepSeek API | Structured analysis from supplied text | Source retrieval, source-file storage, task state |

## 6. End-to-End Workflow

### 6.1 Collection

1. The user opens a private Feishu Base form.
2. The user supplies at least one of: a link, an attachment, or a text excerpt.
3. The user may add a note, but it is never required.
4. `Allow AI analysis` is enabled by default. The user can turn it off for a single record before submission.
5. Base creates a record with `Status = Pending` and its system creation time.
6. The title is left as an internal placeholder until the worker can generate a meaningful title. It must never block submission.

### 6.2 Batch Processing

1. Linux startup invokes `knowledge-worker --once`. The same command can be run manually.
2. The worker reads records in `Pending` or due `Retry waiting` state, oldest first, subject to a configurable batch limit.
3. Before processing a record, the worker assigns a `run_id`, sets `Status = Processing`, and stores a lock timestamp.
4. The worker validates the record and obtains source content:
   - Link: download and extract the readable page title and body.
   - PDF/Office: download the attachment and extract text.
   - Image/screenshot: download the attachment and run OCR.
   - Text excerpt: use the supplied text directly.
5. The worker normalizes text, derives a source-content hash, and checks whether this exact record/content/version has already been analyzed.
6. If analysis is disabled, it writes an auto-generated title where possible and sets `Status = AI skipped`; it does not call DeepSeek.
7. If analysis is enabled, the worker chunks long text, asks DeepSeek for a schema-conformant result, validates it, then writes the result fields back to Base.
8. The worker sets `Status = Completed`, records analysis time and analysis-schema version, then removes local temporary files.
9. The worker continues until the batch is empty or reaches its configured limit, then exits.

### 6.3 Recovery Workflow

1. Transient errors, such as network interruption, API timeout, or rate limiting, set `Status = Retry waiting`.
2. Retry delays use exponential backoff: 5 minutes, 30 minutes, then 2 hours.
3. After three failed attempts, the worker sets `Status = Failed` and records a short, actionable error message.
4. An unreadable source, inaccessible social-media page, missing attachment, or empty OCR result sets `Status = Needs input` instead of inventing an analysis.
5. The user can repair the record by adding a file, screenshot, or excerpt, then set it back to `Pending`.
6. A processing lock older than the configured stale-lock timeout is treated as abandoned and can be reclaimed by the next run.

## 7. Base Design

The Base contains one principal table, `Knowledge Library`. Operational fields are hidden from the normal library view.

### 7.1 Fields

| Group | Field | Type | Required at submission | Population |
|---|---|---|---|---|
| Identity | Title | Text, primary field | No | Worker: page title, filename, or source plus time |
| Input | Original link | Hyperlink | No | User |
| Input | Attachment | Attachment | No | User; stored by Feishu |
| Input | Text excerpt | Long text | No | User |
| Input | Source | Single select | No | Worker detects URL domain/file type; user can correct it |
| Input | Note | Long text | No | User |
| Consent | Allow AI analysis | Checkbox | No | Default enabled; user can disable |
| System | Captured at | Creation time | N/A | Base system field |
| Queue | Status | Single select | N/A | Worker and user requeue action |
| Queue | Retry count | Number | N/A | Worker, hidden |
| Queue | Retry after | Date/time | N/A | Worker, hidden |
| Queue | Run ID | Text | N/A | Worker, hidden |
| Queue | Lock time | Date/time | N/A | Worker, hidden |
| Queue | Error | Long text | N/A | Worker, hidden outside error view |
| Extraction | Content hash | Text | N/A | Worker, hidden |
| Extraction | Content type | Text | N/A | Worker, hidden |
| Extraction | Extracted character count | Number | N/A | Worker, hidden |
| Result | Chinese summary | Long text | N/A | DeepSeek result via worker |
| Result | Key points | Long text | N/A | DeepSeek result via worker |
| Result | Topic tags | Multi-select | N/A | DeepSeek result; user may edit |
| Result | Follow-up items | Long text | N/A | DeepSeek result via worker |
| Result | Analyzed at | Date/time | N/A | Worker |
| Result | Analysis schema version | Text | N/A | Worker |

The form enforces an "at least one" constraint across `Original link`, `Attachment`, and `Text excerpt`. It does not include `Title` as a user-entered field.

### 7.2 Views

| View | Filter and purpose |
|---|---|
| Quick capture | Form-focused input surface: link, attachment, text excerpt, note, and AI toggle |
| Pending | Pending or retryable records, oldest first |
| Processing | Active records, run ID, lock time, and elapsed time |
| Needs input | Items needing a screenshot, exported file, or copied text |
| Knowledge library | Completed items with title, summary, tags, key points, follow-up items, and source |
| Failures | Terminal failures with error and retry/requeue controls |

### 7.3 Retrieval

V1 retrieval uses Base filtering and search over title, source, tags, summary, and key points. The original file/link remains the source of truth. V1 does not store unlimited full text in Base; this keeps the table manageable and avoids duplicating large content. Semantic full-text retrieval is a future, separate capability.

## 8. Functional Requirements

| ID | Requirement |
|---|---|
| FR-01 | The form must accept a link, attachment, or text excerpt without requiring a title or note. |
| FR-02 | The form must reject only records that contain none of the three accepted inputs. |
| FR-03 | `Allow AI analysis` must default to enabled and must be editable before or after submission. |
| FR-04 | The worker must process web links, PDF, common Office files, images, and text excerpts. |
| FR-05 | The worker must assign a usable title without user input. |
| FR-06 | The worker must write Chinese summary, key points, tags, follow-up items, status, and analysis metadata to Base. |
| FR-07 | The worker must not invoke DeepSeek when analysis is disabled. |
| FR-08 | The worker must use a record lock and idempotency key to avoid duplicate analysis on overlapping manual/startup runs. |
| FR-09 | The worker must distinguish retryable failures, unrecoverable failures, and records requiring additional user input. |
| FR-10 | The user must be able to requeue a repaired or failed record by changing its status to `Pending`. |
| FR-11 | The worker must support a manual, one-run invocation and exit when the run is complete. |

## 9. Processing Contract

### 9.1 Input Priority

When more than one input is present, use this order unless a future UI allows explicit selection:

1. Text excerpt, when it is nonempty and intentional.
2. Attachment, when it contains readable content.
3. Original link.

The worker records the actual source used in the error/processing metadata. It should use a file or excerpt to repair a social link that cannot be read without a login session.

### 9.2 Idempotency and Concurrency

- One active worker is the normal V1 operating model.
- The worker writes a run ID and lock time before any expensive work.
- The idempotency key logically combines Base record ID, content hash, and analysis-schema version.
- A completed record with an unchanged key is not billed again.
- A stale lock is reclaimable after a configured timeout. A still-live lock is skipped.

### 9.3 Model Output Contract

The DeepSeek prompt requests JSON with these keys:

```json
{
  "summary_zh": "string",
  "key_points_zh": ["string"],
  "topic_tags_zh": ["string"],
  "follow_up_items_zh": ["string"],
  "limitations_zh": "string"
}
```

The worker validates the response before writing it. If JSON validation fails, the request is retryable and the malformed body is not written into normal result fields.

### 9.4 Text and Cost Controls

- Long documents are split into bounded chunks, then summarized into one final record-level result.
- The batch size and per-record text budget are configurable locally.
- Deduplication prevents repeated processing of unchanged content.
- API token counts and detailed raw model input are not stored in Base by default.

## 10. Security, Privacy, and Data Handling

1. The form and Base are private to the owner. V1 does not publish a public submission form.
2. The worker accesses Feishu personal resources through a user-authorized Lark CLI identity. Required authorization scopes are limited to the specific Base/Drive read/write operations used by the worker.
3. The DeepSeek API key is stored only in a local environment variable or OS secret store. It must never be placed in Base cells, Feishu documents, shell history, or logs.
4. AI analysis is enabled by default. The form visibly exposes the toggle because enabled records transmit extracted content to DeepSeek.
5. Disabled records are indexed and titled when possible but are never sent to DeepSeek.
6. Local source copies and OCR intermediates are temporary. The worker removes them after success or terminal failure.
7. Logs contain record IDs, state transitions, durations, and concise errors. They must not contain API keys or full extracted source text.
8. AI output is labeled as generated analysis; the source link/file remains the authority for important claims.

## 11. Error Taxonomy

| Error class | Example | Resulting state | User action |
|---|---|---|---|
| Input missing | No link, attachment, or excerpt | Form rejects submission | Provide one input |
| Source unavailable | X/WeChat page needs login, page removed | Needs input | Add screenshot, export, or copied text |
| Extraction failure | Corrupted PDF, unsupported encrypted Office file, OCR empty | Needs input | Replace/add source material |
| Temporary platform/API error | Network failure, timeout, rate limit | Retry waiting | Usually none; worker retries |
| Repeated processing failure | Three retryable failures | Failed | Review error and manually requeue after correction |
| AI disabled | User unticks consent | AI skipped | No action needed |

## 12. Non-Functional Requirements

| Area | Requirement |
|---|---|
| Availability | The system is batch-oriented and remains correct when the Linux machine is offline for days. |
| Reliability | No record may silently disappear; every queued item must end in Completed, AI skipped, Needs input, Retry waiting, or Failed. |
| Recoverability | Interrupted work can be reclaimed through stale-lock recovery and requeueing. |
| Cost | No always-on server; only configured DeepSeek requests incur variable cost. |
| Observability | A local run summary reports processed, completed, skipped, needs-input, retried, and failed counts. |
| Maintainability | File parsing, OCR, Lark access, model client, and Base mapping are separate modules with versioned configuration. |
| Accuracy | Model output is assistive metadata, not a replacement for the original source. |

## 13. Acceptance Criteria

| ID | Scenario | Expected result |
|---|---|---|
| AC-01 | Submit a normal web link with all optional fields empty | Form creates a Pending record; worker generates title and analysis on next run |
| AC-02 | Submit a PDF attachment without a link | Worker extracts PDF text and writes a completed result |
| AC-03 | Submit an image/screenshot | Worker runs OCR and analyzes readable text, or marks Needs input if text is unusable |
| AC-04 | Submit only a text excerpt | Worker analyzes the excerpt without downloading a file |
| AC-05 | Disable AI analysis | Worker does not call DeepSeek and records AI skipped |
| AC-06 | Process a private/social URL that cannot be read | Worker writes a clear Needs input reason and never fabricates a summary |
| AC-07 | Lose network access during a run | Record moves to Retry waiting; later run retries without losing input |
| AC-08 | Run the worker twice close together | The second run skips actively locked records; no duplicate analysis is written |
| AC-09 | Reprocess unchanged content | Idempotency prevents a duplicate model call for the same schema version |
| AC-10 | Inspect logs and Base cells | No API key or complete raw source text appears outside the permitted source fields |

## 14. Delivery Phases

### V1

- Private Base form and table with all fields and views in this document.
- Lark CLI-backed queue read/write and attachment download.
- Web/PDF/Office/image/text extraction path.
- DeepSeek structured analysis and Base write-back.
- Locking, retry, error states, local cleanup, and run summary.

### V1.1

- Scheduled periodic processing while Linux remains online.
- User-triggered reanalysis and analysis-schema upgrades.
- Curated tag rules and optional Feishu cloud-document guide pages.

### V2

- Personal commentary/reflection field and review workflows.
- Semantic retrieval, question answering, related-item recommendations, and periodic digests.

## 15. Implementation Validation Items

These are implementation checks, not unresolved product decisions:

1. Verify the exact Base form configuration needed to enforce the one-of-three input rule while keeping the title out of the form.
2. Verify the minimum user authorization scopes for Base record read/write and attachment download.
3. Choose concrete parsers/OCR engine based on the Linux distribution and the documents encountered in a smoke-test corpus.
4. Choose the specific DeepSeek model and local token limits after reviewing current API availability and pricing.
5. Confirm the behavior of Base attachment download and whether a dedicated Drive folder is needed for any inputs that exceed form attachment limits.

## 16. Approval Gate

This document is the approved product and workflow design. The next step, if implementation is desired, is an implementation plan that maps the requirements into the Feishu Base setup, local configuration, modules, tests, and staged rollout.
