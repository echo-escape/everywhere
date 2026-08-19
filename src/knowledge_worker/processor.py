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
from .domain import (
    AttachmentRef,
    KnowledgeRecord,
    Status,
    idempotency_key,
    is_due,
    is_stale_lock,
    select_input,
)
from .errors import NeedsInputError, PermanentProcessingError, RetryableProcessingError
from .extractors import extract_input
from .ports import (
    AttachmentDownloader,
    Clock,
    FileArchive,
    KnowledgeRepository,
    LinkReader,
    ModelClient,
)
from .retry import retry_delay_seconds
from .retention import ContentMode, decide_retention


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
    file_archive: FileArchive | None = None,
    attachment_downloader: AttachmentDownloader | None = None,
    link_reader: LinkReader | None = None,
) -> ProcessOutcome:
    """Process one record and persist deterministic immutable state replacements."""

    worker_config = config or WorkerConfig()
    time_source = clock or _SystemClock()
    now = time_source.utcnow()
    stale_after = timedelta(minutes=worker_config.stale_lock_minutes)
    cleanup_paths: tuple[Path, ...] = ()
    current = record
    file_link_ready = False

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
                allow_ai=claimed.allow_ai is not False,
                public_visible=claimed.public_visible is not False,
            )

        temp_dir = _record_temp_dir(worker_config.temp_dir, record.id)
        if attachment_downloader is None and link_reader is None:
            extracted = extract_input(selected_input, temp_dir=temp_dir)
        else:
            extracted = extract_input(
                selected_input,
                temp_dir=temp_dir,
                attachment_downloader=attachment_downloader,
                attachment_record_id=record.id,
                link_reader=link_reader,
            )
        cleanup_paths = extracted.cleanup_paths
        normalized_text = normalize_text(extracted.text)
        decision = decide_retention(
            input_kind=selected_input.kind,
            content_type=extracted.content_type,
            text=normalized_text,
            link_kind=extracted.link_kind,
        )
        is_image_input = (
            selected_input.kind == "attachment" and extracted.content_type == "image"
        )
        digest = content_hash(normalized_text)
        current_key = idempotency_key(
            record.id, digest, worker_config.analysis_schema_version
        )
        if selected_input.kind == "attachment":
            if is_image_input:
                retention_is_current = record.file_drive_url is None and (
                    (
                        decision.mode is ContentMode.FULL_TEXT
                        and isinstance(record.body_text, str)
                        and bool(record.body_text.strip())
                        and record.content_mode == decision.mode
                    )
                    or (
                        decision.mode is ContentMode.SUMMARY_ONLY
                        and record.body_text is None
                        and record.content_mode == decision.mode
                    )
                )
            else:
                retention_is_current = (
                    record.file_drive_url is None
                    and record.content_mode == decision.mode
                    and record.body_text == decision.body_text
                )
        else:
            retention_is_current = record.file_drive_url is None and (
                record.content_mode is None
                or (
                    record.content_mode == decision.mode
                    and record.body_text == decision.body_text
                )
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
            and retention_is_current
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
            body_text=decision.body_text,
            file_drive_url=(
                current.file_drive_url
                if decision.mode is ContentMode.FILE_LINK_ONLY
                else None
            ),
            content_mode=decision.mode,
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

        if is_image_input:
            ocr_result = model_client.analyze_ocr(normalized_text)
            analysis = ocr_result.analysis
            decision = decide_retention(
                input_kind=selected_input.kind,
                content_type=extracted.content_type,
                text=normalized_text,
                body_text=ocr_result.reconstructed_text,
            )
            current = replace(
                current,
                body_text=decision.body_text,
                content_mode=decision.mode,
            )
        else:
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
            _cleared_analysis_record(
                current,
                clear_retention=True,
                preserve_file_link=file_link_ready,
            ),
            status=Status.NEEDS_INPUT,
            run_id=None,
            lock_time=None,
            retry_after=None,
            error=str(exc),
        )
        _save_error_record(repository, final)
        return ProcessOutcome(final)
    except RetryableProcessingError as exc:
        attempt = current.retry_count + 1
        if attempt >= worker_config.max_retries:
            final = replace(
                _cleared_analysis_record(
                    current,
                    clear_retention=True,
                    preserve_file_link=file_link_ready,
                ),
                status=Status.FAILED,
                retry_count=attempt,
                run_id=None,
                lock_time=None,
                retry_after=None,
                error=str(exc),
            )
        else:
            final = replace(
                _cleared_analysis_record(
                    current,
                    clear_retention=True,
                    preserve_file_link=file_link_ready,
                ),
                status=Status.RETRY_WAITING,
                retry_count=attempt,
                run_id=None,
                lock_time=None,
                retry_after=now + timedelta(seconds=retry_delay_seconds(attempt)),
                error=str(exc),
            )
        _save_error_record(repository, final)
        return ProcessOutcome(final)
    except PermanentProcessingError as exc:
        final = replace(
            _cleared_analysis_record(
                current,
                clear_retention=True,
                preserve_file_link=file_link_ready,
            ),
            status=Status.FAILED,
            run_id=None,
            lock_time=None,
            retry_after=None,
            error=str(exc),
        )
        _save_error_record(repository, final)
        return ProcessOutcome(final)
    finally:
        _cleanup_paths(cleanup_paths)


def _cleared_analysis_record(
    record: KnowledgeRecord,
    *,
    clear_retention: bool = False,
    preserve_file_link: bool = False,
) -> KnowledgeRecord:
    values: dict[str, object] = {
        "summary_zh": None,
        "key_points_zh": (),
        "topic_tags_zh": (),
        "follow_up_items_zh": (),
        "limitations_zh": None,
        "analyzed_at": None,
        "analysis_schema_version": None,
    }
    if clear_retention:
        values.update(
            body_text=None,
            file_drive_url=record.file_drive_url if preserve_file_link else None,
            content_mode=(
                ContentMode.FILE_LINK_ONLY if preserve_file_link else None
            ),
        )
    return replace(record, **values)


def _local_attachment_path(paths: Iterable[Path]) -> Path:
    for path in reversed(tuple(Path(path) for path in paths)):
        if path.is_file():
            return path
    raise PermanentProcessingError("attachment archive path is unavailable")


def _title_filename(record: KnowledgeRecord) -> str:
    if record.attachment is not None and record.attachment.name is not None:
        return record.attachment.name
    return ""


def _record_temp_dir(temp_root: str | Path, record_id: str) -> Path:
    """Build a record temp directory without allowing path or symlink escape."""
    if (
        not isinstance(record_id, str)
        or not record_id
        or record_id in {".", ".."}
        or "/" in record_id
        or "\\" in record_id
        or len(Path(record_id).parts) != 1
    ):
        raise PermanentProcessingError("record temporary directory is invalid")
    root = Path(temp_root)
    candidate = root / record_id
    try:
        candidate.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        raise PermanentProcessingError("record temporary directory is invalid") from None
    return candidate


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


def _save_error_record(repository: KnowledgeRepository, record: KnowledgeRecord) -> None:
    """Best-effort error write-back without exposing adapter failure details."""
    try:
        repository.save_record(record)
    except Exception:
        return
