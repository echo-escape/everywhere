# Personal Knowledge Capture V1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a one-shot Python worker that reads queued Feishu Base records, extracts text from excerpts, web pages, PDFs, Office files, and images, optionally produces validated Chinese metadata through DeepSeek, and writes reliable terminal states back to Base.

**Architecture:** Keep the domain workflow independent from external systems. A repository protocol supplies and updates Base records, an extractor registry turns one selected input into normalized text, and a model client returns a validated `AnalysisResult`. The worker claims records with a run ID and lock timestamp, applies idempotency and exponential retry rules, cleans temporary files in a `finally` block, and emits a redacted run summary. The initial Feishu adapter invokes the locally authenticated `lark-cli` through a small command wrapper so the worker remains usable offline with fake adapters in tests.

**Tech Stack:** Python 3.11+ managed with `uv`, `argparse`, `dataclasses`, `subprocess`, `urllib`, `hashlib`, `json`, `pytest`, optional `pypdf`, `python-docx`, `openpyxl`, and `Pillow`/Tesseract integrations detected at runtime. Any future Node.js tooling must use `pnpm`; V1 does not require a Node.js package.

---

### Task 1: Establish the Python package and test harness

**Files:**
- Create: `pyproject.toml`
- Create: `.env.example`
- Create: `src/knowledge_worker/__init__.py`
- Create: `tests/conftest.py`
- Create: `tests/test_smoke.py`
- Create: `README.md`

- [ ] **Step 1: Write the failing smoke test**

```python
from knowledge_worker import __version__


def test_package_exposes_a_version():
    assert __version__ == "0.1.0"
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `python -m pytest tests/test_smoke.py -q`

Expected: FAIL because the package and test configuration do not exist.

- [ ] **Step 3: Add the minimal package and project metadata**

`pyproject.toml` must define a `knowledge-worker` console script pointing to `knowledge_worker.cli:main`, a `pytest` test path, and optional extras named `documents` and `ocr`. `__init__.py` must define `__version__ = "0.1.0"`. `.env.example` must list `LARK_APP_TOKEN`, `LARK_TABLE_ID`, `DEEPSEEK_API_KEY`, `DEEPSEEK_MODEL`, `WORKER_BATCH_LIMIT`, `WORKER_STALE_LOCK_MINUTES`, and `WORKER_TEMP_DIR` without values containing secrets. README must document local installation with `uv sync`, test execution with `uv run pytest`, `knowledge-worker --once`, the no-secret-in-logs rule, the required Base field names, and that any Node.js tooling uses `pnpm`.

- [ ] **Step 4: Run the smoke test to verify it passes**

Run: `uv run pytest tests/test_smoke.py -q`

Expected: PASS.

### Task 2: Define record, state, and analysis contracts

**Files:**
- Create: `src/knowledge_worker/domain.py`
- Create: `src/knowledge_worker/errors.py`
- Create: `tests/test_domain.py`

- [ ] **Step 1: Write failing tests for input validation and state transitions**

```python
import pytest

from knowledge_worker.domain import KnowledgeRecord, Status, select_input
from knowledge_worker.errors import MissingInputError


def test_text_excerpt_has_priority_over_attachment_and_link():
    record = KnowledgeRecord(id="rec_1", text_excerpt="  copied text  ", attachment=None, original_link="https://example.com")
    selected = select_input(record)
    assert selected.kind == "excerpt"
    assert selected.value == "copied text"


def test_empty_record_is_rejected_without_touching_external_services():
    with pytest.raises(MissingInputError):
        select_input(KnowledgeRecord(id="rec_1"))


def test_terminal_states_are_explicit():
    assert {Status.COMPLETED, Status.AI_SKIPPED, Status.NEEDS_INPUT, Status.FAILED}.issubset(set(Status))
```

- [ ] **Step 2: Run the focused test to verify it fails**

Run: `uv run pytest tests/test_domain.py -q`

Expected: FAIL because the domain types do not exist.

- [ ] **Step 3: Implement the domain contracts**

Define `Status` values exactly as `Pending`, `Processing`, `Retry waiting`, `Completed`, `AI skipped`, `Needs input`, and `Failed`. Define immutable `AttachmentRef`, `KnowledgeRecord`, `SelectedInput`, and `AnalysisResult` dataclasses. `select_input()` must trim text excerpts, prefer excerpt then attachment then link, and raise `MissingInputError` when all three are absent. Add helpers for `is_due()`, stale-lock detection, and idempotency key calculation from record ID, content hash, and schema version. Error classes must distinguish `NeedsInputError`, `RetryableProcessingError`, and `PermanentProcessingError`.

- [ ] **Step 4: Run the focused test to verify it passes**

Run: `python -m pytest tests/test_domain.py -q`

Expected: PASS.

### Task 3: Add configuration, redacted logging, and retry policy

**Files:**
- Create: `src/knowledge_worker/config.py`
- Create: `src/knowledge_worker/retry.py`
- Create: `src/knowledge_worker/logging_utils.py`
- Create: `tests/test_config_and_retry.py`

- [ ] **Step 1: Write failing tests for defaults, backoff, and redaction**

```python
from knowledge_worker.config import WorkerConfig
from knowledge_worker.logging_utils import redact_message
from knowledge_worker.retry import retry_delay_seconds


def test_config_defaults_are_batch_safe(monkeypatch):
    monkeypatch.delenv("WORKER_BATCH_LIMIT", raising=False)
    config = WorkerConfig.from_env()
    assert config.batch_limit == 20
    assert config.max_retries == 3


def test_retry_delays_match_product_policy():
    assert [retry_delay_seconds(n) for n in (1, 2, 3)] == [300, 1800, 7200]


def test_redaction_removes_api_keys_and_long_source_text():
    message = redact_message("DEEPSEEK_API_KEY=secret body=" + "x" * 300)
    assert "secret" not in message
    assert len(message) < 240
```

- [ ] **Step 2: Run the focused test to verify it fails**

Run: `uv run pytest tests/test_config_and_retry.py -q`

Expected: FAIL because configuration and retry modules do not exist.

- [ ] **Step 3: Implement configuration and policy**

Implement `WorkerConfig.from_env()` with explicit typed parsing and fail-fast validation for missing `LARK_APP_TOKEN`, `LARK_TABLE_ID`, and `DEEPSEEK_API_KEY` only when AI execution is requested. Use defaults `batch_limit=20`, `max_retries=3`, `stale_lock_minutes=30`, `max_text_chars=30000`, and `analysis_schema_version="v1"`. Implement delays `5m`, `30m`, and `2h`, capped at the third delay. Redaction must remove common secret assignment forms and replace long arbitrary content with a short marker before logging.

- [ ] **Step 4: Run the focused test to verify it passes**

Run: `python -m pytest tests/test_config_and_retry.py -q`

Expected: PASS.

### Task 4: Implement content normalization, hashing, title generation, and chunking

**Files:**
- Create: `src/knowledge_worker/content.py`
- Create: `tests/test_content.py`

- [ ] **Step 1: Write failing tests for deterministic content helpers**

```python
from knowledge_worker.content import build_title, chunk_text, content_hash, normalize_text


def test_normalization_and_hash_are_stable():
    assert normalize_text(" A\\n\\n B ") == "A\nB"
    assert content_hash("same") == content_hash("same")


def test_title_falls_back_to_source_and_time():
    assert build_title(page_title="", filename="", source="web", captured_at="2026-08-17T10:00:00+08:00") == "web · 2026-08-17 10:00"


def test_chunking_preserves_all_text_without_empty_chunks():
    chunks = chunk_text("abcdefghij", max_chars=4)
    assert "".join(chunks) == "abcdefghij"
    assert all(chunks)
```

- [ ] **Step 2: Run the focused test to verify it fails**

Run: `uv run pytest tests/test_content.py -q`

Expected: FAIL because content helpers do not exist.

- [ ] **Step 3: Implement the helpers**

Normalize Unicode whitespace and line endings while preserving meaningful paragraph breaks. Hash normalized UTF-8 text with SHA-256. Generate a title from page title, then filename stem, then normalized source plus local captured time, trimming to 120 characters. Chunk on paragraph or whitespace boundaries where possible, never emit empty chunks, and hard-split a single oversized token so the configured text budget is respected.

- [ ] **Step 4: Run the focused test to verify it passes**

Run: `python -m pytest tests/test_content.py -q`

Expected: PASS.

### Task 5: Build extractor interfaces and local source extraction

**Files:**
- Create: `src/knowledge_worker/extractors.py`
- Create: `tests/test_extractors.py`
- Create: `tests/fixtures/sample.html`
- Create: `tests/fixtures/sample.txt`

- [ ] **Step 1: Write failing tests for excerpt, HTML, and unsupported input behavior**

```python
import pytest

from knowledge_worker.domain import AttachmentRef, SelectedInput
from knowledge_worker.extractors import ExtractedContent, extract_input
from knowledge_worker.errors import NeedsInputError


def test_excerpt_extractor_returns_source_and_text():
    result = extract_input(SelectedInput(kind="excerpt", value="hello"), temp_dir="/tmp")
    assert result.content_type == "excerpt"
    assert result.text == "hello"


def test_unsupported_attachment_becomes_needs_input():
    with pytest.raises(NeedsInputError, match="unsupported"):
        extract_input(SelectedInput(kind="attachment", value=AttachmentRef(name="x.bin", download_url="file:///x.bin")), temp_dir="/tmp")
```

- [ ] **Step 2: Run the focused test to verify it fails**

Run: `uv run pytest tests/test_extractors.py -q`

Expected: FAIL because extractor interfaces do not exist.

- [ ] **Step 3: Implement the extractor registry**

Define `ExtractedContent(text, content_type, title_hint, cleanup_paths)` and `extract_input()`. Implement excerpt extraction directly; HTTP extraction with `urllib` plus `HTMLParser` for title/body; PDF extraction through optional `pypdf`; DOCX through optional `python-docx`; XLSX through optional `openpyxl`; and image OCR through optional Pillow plus the `tesseract` executable. Download attachments to a per-record temporary directory, reject unsupported extensions and empty output with `NeedsInputError`, and return all temporary paths so the processor can remove them. Never include full extracted text in exception strings.

- [ ] **Step 4: Run the focused test to verify it passes**

Run: `python -m pytest tests/test_extractors.py -q`

Expected: PASS, with optional dependency tests skipped when the dependency is not installed.

### Task 6: Implement validated DeepSeek client and fakeable external protocols

**Files:**
- Create: `src/knowledge_worker/ports.py`
- Create: `src/knowledge_worker/deepseek.py`
- Create: `tests/test_deepseek.py`

- [ ] **Step 1: Write failing tests for JSON validation and disabled AI**

```python
import pytest

from knowledge_worker.deepseek import parse_analysis_response
from knowledge_worker.errors import RetryableProcessingError


def test_model_json_is_converted_to_analysis_result():
    result = parse_analysis_response('{"summary_zh":"摘要","key_points_zh":["要点"],"topic_tags_zh":["主题"],"follow_up_items_zh":[],"limitations_zh":"有限"}')
    assert result.summary_zh == "摘要"
    assert result.key_points_zh == ["要点"]


def test_malformed_model_json_is_retryable():
    with pytest.raises(RetryableProcessingError):
        parse_analysis_response("not json")
```

- [ ] **Step 2: Run the focused test to verify it fails**

Run: `uv run pytest tests/test_deepseek.py -q`

Expected: FAIL because the model adapter does not exist.

- [ ] **Step 3: Implement ports and client**

Define `KnowledgeRepository`, `ModelClient`, and `Clock` protocols. Implement strict parsing of the five-key JSON contract, accepting only strings for scalar fields and lists of strings for list fields. Implement `DeepSeekClient` with `urllib.request`, configurable model and timeout, an OpenAI-compatible `/chat/completions` payload, a JSON response request, and no logging of request bodies. Expose a `NullModelClient` for AI-skipped records and deterministic tests.

- [ ] **Step 4: Run the focused test to verify it passes**

Run: `python -m pytest tests/test_deepseek.py -q`

Expected: PASS.

### Task 7: Implement the Feishu CLI repository adapter

**Files:**
- Create: `src/knowledge_worker/lark_cli.py`
- Create: `tests/test_lark_cli.py`
- Modify: `README.md`

- [ ] **Step 1: Write failing tests for command serialization and safe parsing**

```python
from knowledge_worker.lark_cli import LarkCliRepository, parse_record


def test_parse_record_maps_base_fields_without_raw_text_logging():
    record = parse_record({"record_id":"rec_1", "fields":{"Title":"T", "Status":"Pending", "Text excerpt":"copy"}})
    assert record.id == "rec_1"
    assert record.status == "Pending"
    assert record.text_excerpt == "copy"


def test_repository_update_passes_fields_as_json(monkeypatch):
    calls = []
    repo = LarkCliRepository(app_token="app", table_id="tbl", runner=lambda args, payload: calls.append((args, payload)))
    repo.update("rec_1", {"Status":"Processing", "Run ID":"run_1"})
    assert calls[0][1] == {"Status":"Processing", "Run ID":"run_1"}
```

- [ ] **Step 2: Run the focused test to verify it fails**

Run: `uv run pytest tests/test_lark_cli.py -q`

Expected: FAIL because the adapter does not exist.

- [ ] **Step 3: Implement the adapter and document the command contract**

Implement a small runner around `subprocess.run` that calls configured `lark-cli` subcommands and exchanges JSON over stdin/stdout. Keep command construction in one place, pass tokens through the environment rather than command arguments, parse records defensively, and map attachment fields to `AttachmentRef`. Add `list_pending(limit)`, `claim(record_id, run_id, lock_time)`, `update(record_id, fields)`, and `download_attachment(ref, destination)`. Treat non-zero CLI exits as retryable unless the command reports a missing/invalid source. README must show the exact environment variables and the adapter's expected JSON shape, with a note to verify commands against the installed `lark-cli --help` before production use.

- [ ] **Step 4: Run the focused test to verify it passes**

Run: `python -m pytest tests/test_lark_cli.py -q`

Expected: PASS.

### Task 8: Implement the record processor and state machine

**Files:**
- Create: `src/knowledge_worker/processor.py`
- Create: `tests/test_processor.py`

- [ ] **Step 1: Write failing tests for the acceptance-critical workflows**

```python
from knowledge_worker.domain import KnowledgeRecord, Status
from knowledge_worker.processor import process_record


def test_ai_disabled_record_is_titled_and_never_calls_model(fake_repo, fake_model):
    record = KnowledgeRecord(id="rec_1", text_excerpt="摘录", allow_ai=False, status=Status.PENDING)
    outcome = process_record(record, fake_repo, fake_model)
    assert outcome.status == Status.AI_SKIPPED
    assert fake_model.calls == 0


def test_same_content_and_schema_is_idempotent(fake_repo, fake_model):
    record = KnowledgeRecord(id="rec_1", text_excerpt="摘录", allow_ai=True, status=Status.COMPLETED, content_hash="known", analysis_schema_version="v1")
    outcome = process_record(record, fake_repo, fake_model)
    assert outcome.skipped_duplicate is True
    assert fake_model.calls == 0


def test_retryable_error_sets_retry_waiting_and_preserves_input(fake_repo, failing_model):
    record = KnowledgeRecord(id="rec_1", text_excerpt="摘录", allow_ai=True, status=Status.PENDING, retry_count=0)
    outcome = process_record(record, fake_repo, failing_model)
    assert outcome.status == Status.RETRY_WAITING
    assert outcome.retry_after is not None
    assert fake_repo.last_update["Text excerpt"] == "摘录"
```

- [ ] **Step 2: Run the focused test to verify it fails**

Run: `uv run pytest tests/test_processor.py -q`

Expected: FAIL because the processor and fake fixtures do not exist.

- [ ] **Step 3: Implement the workflow**

Implement `process_record()` in this order: validate/select input; claim only if status is due and lock is absent or stale; extract and normalize; calculate hash and idempotency key; skip unchanged completed records; write AI-skipped result without invoking the model; otherwise chunk text, call the model, validate the result, and write title/result metadata. Catch `NeedsInputError` into `Needs input`, retryable errors into `Retry waiting` or `Failed` after the third attempt, and permanent errors into `Failed`. Always clear temporary paths after terminal or retry handling, preserve input fields, and write only concise redacted errors. Use an injected clock and repository so concurrent lock behavior is deterministic in tests.

- [ ] **Step 4: Run the focused tests to verify they pass**

Run: `python -m pytest tests/test_processor.py -q`

Expected: PASS.

### Task 9: Add the one-shot CLI and run summary

**Files:**
- Create: `src/knowledge_worker/cli.py`
- Create: `tests/test_cli.py`
- Modify: `README.md`

- [ ] **Step 1: Write failing tests for batch processing and exit behavior**

```python
from knowledge_worker.cli import run_once


def test_run_once_processes_due_records_and_returns_counts(fake_repo, fake_model):
    summary = run_once(fake_repo, fake_model, batch_limit=20)
    assert summary.processed == 1
    assert summary.completed + summary.skipped + summary.failed + summary.needs_input + summary.retry_waiting == 1
```

- [ ] **Step 2: Run the focused test to verify it fails**

Run: `uv run pytest tests/test_cli.py -q`

Expected: FAIL because the CLI runner does not exist.

- [ ] **Step 3: Implement CLI wiring**

Implement `run_once()` to list pending/due retry records oldest first, process up to the configured limit, skip active locks, and return a `RunSummary` containing processed, completed, skipped, needs-input, retry-waiting, failed, and elapsed seconds. `main()` must parse `--once`, `--batch-limit`, `--dry-run`, and `--version`, load environment configuration, construct the Lark and DeepSeek adapters, log only record IDs and states, print one JSON summary, and exit nonzero only for configuration or infrastructure errors. Do not add a daemon loop.

- [ ] **Step 4: Run the focused test to verify it passes**

Run: `python -m pytest tests/test_cli.py -q`

Expected: PASS.

### Task 10: Add integration fixtures, documentation, and full verification

**Files:**
- Create: `tests/integration/test_end_to_end.py`
- Create: `scripts/knowledge-worker-once.sh`
- Create: `systemd/knowledge-worker.service.example`
- Modify: `README.md`

- [ ] **Step 1: Write an end-to-end fake-adapter test covering the acceptance matrix**

```python
def test_text_only_record_reaches_completed_without_external_network(fake_repo, fake_model):
    summary = run_once(fake_repo, fake_model, batch_limit=20)
    assert summary.completed == 1
    assert fake_repo.records[0].status == "Completed"
    assert fake_repo.records[0].fields["Chinese summary"]
```

- [ ] **Step 2: Run it to verify the integration test fails**

Run: `uv run pytest tests/integration/test_end_to_end.py -q`

Expected: FAIL until all adapters and processor wiring are present.

- [ ] **Step 3: Add operational files and docs**

The shell wrapper must activate the project environment and execute `python -m knowledge_worker.cli --once`. The systemd example must use a oneshot service with `After=network-online.target`, `EnvironmentFile` pointing to a user-owned `.env`, and no secret values in the unit file. README must include a Base field setup table, status values, input priority, requeue procedure, stale-lock recovery, optional dependency installation, startup invocation, and a smoke-test command using fake adapters.

- [ ] **Step 4: Run the complete verification suite**

Run: `uv run pytest -q`

Expected: all tests pass; optional parser/OCR tests are skipped only with a clear reason. Also run `python -m knowledge_worker.cli --help` and `python -m compileall src`.

- [ ] **Step 5: Run a secret-safety scan**

Run: `rg -n "DEEPSEEK_API_KEY=|sk-[A-Za-z0-9]|api_key.*[A-Za-z0-9]{20}" . --glob '!*.pyc'`

Expected: no real secrets or full source payloads are present in source, fixtures, logs, or documentation.

## Self-review checklist

- PRD FR-01/02: Tasks 2 and 8 validate at least one input and preserve title/note optionality.
- PRD FR-03/07: Tasks 2 and 8 cover the consent default and no-model AI-skipped path.
- PRD FR-04/05: Tasks 4 and 5 cover all requested extraction families and title fallbacks.
- PRD FR-06/09/10/11: Tasks 6 through 9 cover structured writes, error classes, requeue-compatible states, and one-shot execution.
- PRD FR-08 and AC-08/09: Tasks 2 and 8 cover locks and idempotency.
- PRD security requirements: Tasks 3, 6, 7, 8, and 10 cover secret handling, redacted logs, temporary cleanup, and verification.
- No server, semantic retrieval, public form, login scraping, personal commentary, or V1.1/V2 scope is introduced.
