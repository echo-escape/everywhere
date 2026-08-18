"""Record processing state machine for the knowledge worker."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable
from uuid import uuid4

from .analysis import analyze_text
from .config import WorkerConfig
from .content import build_title, content_hash, normalize_text
from .domain import KnowledgeRecord, Status, idempotency_key, is_due, is_stale_lock, select_input
from .errors import NeedsInputError, PermanentProcessingError, RetryableProcessingError
from .extractors import extract_input
from .ports import Clock, KnowledgeRepository, ModelClient
from .retry import retry_delay_seconds


@dataclass(frozen=True, slots=True)
class ProcessOutcome:
    """Stable summary of one processor attempt."""

    record: KnowledgeRecord
    skipped_duplicate: bool = False

    @property
    def status(self) -> Status:
        return Status(self.record.status)

    @property
    def retry_after(self) -> datetime | None:
        return self.record.retry_after


class _SystemClock:
    def utcnow(self) -> datetime:
        return datetime.now(timezone.utc)


def process_record(
    record: KnowledgeRecord,
    repository: KnowledgeRepository,
    model_client: ModelClient,
    *,
    config: WorkerConfig | None = None,
    clock: Clock | None = None,
) -> ProcessOutcome:
    """Process one record and persist deterministic immutable state replacements."""

    worker_config = config or WorkerConfig()
    time_source = clock or _SystemClock()
    now = time_source.utcnow()
    stale_after = timedelta(minutes=worker_config.stale_lock_minutes)
    cleanup_paths: tuple[Path, ...] = ()
    current = record

    try:
        selected_input = select_input(record)

        if Status(record.status) is Status.PROCESSING and not is_stale_lock(
            record, now, stale_after
        ):
            return ProcessOutcome(record)

        if Status(record.status) is not Status.COMPLETED and not (
            is_due(record, now) or is_stale_lock(record, now, stale_after)
        ):
            return ProcessOutcome(record)

        if is_due(record, now) or is_stale_lock(record, now, stale_after):
            run_id = uuid4().hex
            claimed = repository.claim(record, run_id, now)
            if not claimed:
                return ProcessOutcome(record)
            current = replace(
                record,
                status=Status.PROCESSING,
                run_id=run_id,
                lock_time=now,
                retry_after=claimed.retry_after,
                error=claimed.error,
            )

        extracted = extract_input(
            selected_input,
            temp_dir=Path(worker_config.temp_dir) / record.id,
        )
        cleanup_paths = extracted.cleanup_paths
        normalized_text = normalize_text(extracted.text)
        digest = content_hash(normalized_text)
        current_key = idempotency_key(
            record.id, digest, worker_config.analysis_schema_version
        )

        if (
            Status(record.status) is Status.COMPLETED
            and record.content_hash is not None
            and record.analysis_schema_version is not None
            and idempotency_key(
                record.id,
                record.content_hash,
                record.analysis_schema_version,
            )
            == current_key
        ):
            return ProcessOutcome(record, skipped_duplicate=True)

        title = build_title(
            page_title=extracted.title_hint or "",
            filename=_title_filename(record),
            source=record.source or selected_input.kind,
            captured_at=record.captured_at or now,
        )
        current = replace(
            current,
            title=title,
            content_hash=digest,
            content_type=extracted.content_type,
            extracted_char_count=len(normalized_text),
        )

        if not current.allow_ai:
            final = replace(
                _cleared_analysis_record(current),
                status=Status.AI_SKIPPED,
                run_id=None,
                lock_time=None,
                retry_after=None,
                error=None,
            )
            repository.save_record(final)
            return ProcessOutcome(final)

        analysis = analyze_text(
            normalized_text,
            model_client=model_client,
            max_text_chars=worker_config.max_text_chars,
        )
        final = replace(
            current,
            title=analysis.title_zh,
            status=Status.COMPLETED,
            run_id=None,
            lock_time=None,
            retry_after=None,
            error=None,
            analyzed_at=now,
            analysis_schema_version=worker_config.analysis_schema_version,
            summary_zh=analysis.summary_zh,
            key_points_zh=analysis.key_points_zh,
            topic_tags_zh=analysis.topic_tags_zh,
            follow_up_items_zh=analysis.follow_up_items_zh,
            limitations_zh=analysis.limitations_zh,
        )
        repository.save_record(final)
        return ProcessOutcome(final)
    except NeedsInputError as exc:
        final = replace(
            _cleared_analysis_record(current),
            status=Status.NEEDS_INPUT,
            run_id=None,
            lock_time=None,
            retry_after=None,
            error=str(exc),
        )
        repository.save_record(final)
        return ProcessOutcome(final)
    except RetryableProcessingError as exc:
        attempt = current.retry_count + 1
        if attempt >= worker_config.max_retries:
            final = replace(
                _cleared_analysis_record(current),
                status=Status.FAILED,
                retry_count=attempt,
                run_id=None,
                lock_time=None,
                retry_after=None,
                error=str(exc),
            )
        else:
            final = replace(
                _cleared_analysis_record(current),
                status=Status.RETRY_WAITING,
                retry_count=attempt,
                run_id=None,
                lock_time=None,
                retry_after=now + timedelta(seconds=retry_delay_seconds(attempt)),
                error=str(exc),
            )
        repository.save_record(final)
        return ProcessOutcome(final)
    except PermanentProcessingError as exc:
        final = replace(
            _cleared_analysis_record(current),
            status=Status.FAILED,
            run_id=None,
            lock_time=None,
            retry_after=None,
            error=str(exc),
        )
        repository.save_record(final)
        return ProcessOutcome(final)
    finally:
        _cleanup_paths(cleanup_paths)


def _cleared_analysis_record(record: KnowledgeRecord) -> KnowledgeRecord:
    return replace(
        record,
        summary_zh=None,
        key_points_zh=(),
        topic_tags_zh=(),
        follow_up_items_zh=(),
        limitations_zh=None,
        analyzed_at=None,
        analysis_schema_version=None,
    )

def _title_filename(record: KnowledgeRecord) -> str:
    if record.attachment is not None and record.attachment.name is not None:
        return record.attachment.name
    return ""


def _cleanup_paths(paths: Iterable[Path]) -> None:
    for path in sorted({Path(path) for path in paths}, key=lambda item: len(item.parts), reverse=True):
        try:
            if path.is_dir():
                path.rmdir()
            else:
                path.unlink(missing_ok=True)
        except OSError:
            continue

        parent = path.parent
        while True:
            try:
                parent.rmdir()
            except OSError:
                break
            if parent.parent == parent:
                break
            parent = parent.parent
