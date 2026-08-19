"""Pure domain contracts for queued knowledge records."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from hashlib import sha256
from typing import Literal

from knowledge_worker.errors import MissingInputError
from knowledge_worker.retention import ContentMode


class Status(StrEnum):
    """Queue and terminal states persisted in the Base status field."""

    PENDING = "Pending"
    PROCESSING = "Processing"
    RETRY_WAITING = "Retry waiting"
    COMPLETED = "Completed"
    AI_SKIPPED = "AI skipped"
    NEEDS_INPUT = "Needs input"
    FAILED = "Failed"


@dataclass(frozen=True, slots=True)
class AttachmentRef:
    """A reference to an attachment; it is not the attachment's extracted body."""

    name: str | None = None
    download_url: str | None = None
    content_type: str | None = None
    file_token: str | None = None
    size: int | None = None

    def is_valid(self) -> bool:
        """Return whether this reference has a usable identity or download handle."""
        return any(
            value is not None and bool(value.strip())
            for value in (self.name, self.download_url, self.file_token)
        )


@dataclass(frozen=True, slots=True)
class SelectedInput:
    """The source selected for extraction, still represented as a reference."""

    kind: Literal["excerpt", "attachment", "link"]
    value: str | AttachmentRef


@dataclass(frozen=True, slots=True)
class AnalysisResult:
    """The structured Chinese result returned by a future analysis client.

    JSON write-back code at the boundary should use ``list(tuple_value)`` for
    list-valued fields.
    """

    summary_zh: str = ""
    key_points_zh: tuple[str, ...] = field(default_factory=tuple)
    topic_tags_zh: tuple[str, ...] = field(default_factory=tuple)
    follow_up_items_zh: tuple[str, ...] = field(default_factory=tuple)
    limitations_zh: str = ""
    title_zh: str = ""

    def __post_init__(self) -> None:
        for field_name in ("key_points_zh", "topic_tags_zh", "follow_up_items_zh"):
            object.__setattr__(self, field_name, _freeze_strings(getattr(self, field_name)))


@dataclass(frozen=True, slots=True)
class OcrProcessingResult:
    """A faithful OCR reconstruction paired with its structured AI analysis."""

    reconstructed_text: str
    analysis: AnalysisResult


@dataclass(frozen=True, slots=True)
class KnowledgeRecord:
    """A Base record spanning input, queue, extraction, and result metadata."""

    id: str
    title: str | None = None
    original_link: str | None = None
    attachment: AttachmentRef | None = None
    text_excerpt: str | None = None
    source: str | None = None
    note: str | None = None
    allow_ai: bool | None = None
    public_visible: bool | None = None
    body_text: str | None = None
    file_drive_url: str | None = None
    content_mode: ContentMode | str | None = None
    captured_at: datetime | None = None
    status: Status | str = Status.PENDING
    retry_count: int = 0
    retry_after: datetime | None = None
    run_id: str | None = None
    lock_time: datetime | None = None
    error: str | None = None
    content_hash: str | None = None
    content_type: str | None = None
    extracted_char_count: int | None = None
    analyzed_at: datetime | None = None
    analysis_schema_version: str | None = None
    summary_zh: str | None = None
    key_points_zh: tuple[str, ...] = field(default_factory=tuple)
    topic_tags_zh: tuple[str, ...] = field(default_factory=tuple)
    follow_up_items_zh: tuple[str, ...] = field(default_factory=tuple)
    limitations_zh: str | None = None
    attachments: tuple[AttachmentRef, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        attachments = tuple(
            attachment for attachment in self.attachments if attachment.is_valid()
        )
        if not attachments and self.attachment is not None and self.attachment.is_valid():
            attachments = (self.attachment,)
        primary = attachments[0] if attachments else None
        object.__setattr__(self, "attachment", primary)
        object.__setattr__(self, "attachments", attachments)
        for field_name in ("key_points_zh", "topic_tags_zh", "follow_up_items_zh"):
            object.__setattr__(self, field_name, _freeze_strings(getattr(self, field_name)))


def select_input(record: KnowledgeRecord) -> SelectedInput:
    """Select excerpt, attachment, or link without fetching or extracting content."""
    if record.text_excerpt is not None:
        excerpt = record.text_excerpt.strip()
        if excerpt:
            return SelectedInput(kind="excerpt", value=excerpt)

    if record.attachment is not None and record.attachment.is_valid():
        return SelectedInput(kind="attachment", value=record.attachment)

    if record.original_link is not None:
        link = record.original_link.strip()
        if link:
            return SelectedInput(kind="link", value=link)

    raise MissingInputError("record has no excerpt, attachment, or link")


def _status(record: KnowledgeRecord) -> Status:
    return Status(record.status)


def _freeze_strings(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(values)


def _as_utc(value: datetime) -> datetime:
    """Interpret naive datetimes as UTC and normalize aware ones to UTC."""
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def is_due(record: KnowledgeRecord, now: datetime) -> bool:
    """Return whether a record is eligible for a processing attempt now."""
    status = _status(record)
    if status is Status.PENDING:
        return True
    if status is Status.RETRY_WAITING:
        return record.retry_after is None or _as_utc(record.retry_after) <= _as_utc(now)
    return False


def is_stale_lock(record: KnowledgeRecord, now: datetime, stale_after: timedelta) -> bool:
    """Return whether a Processing record has no lock or an expired lock."""
    if _status(record) is not Status.PROCESSING:
        return False
    if record.lock_time is None:
        return True
    return _as_utc(now) - _as_utc(record.lock_time) >= stale_after


def idempotency_key(record_id: str, content_hash: str, schema_version: str) -> str:
    """Build a deterministic SHA-256 key for one record/content/schema combination."""
    payload = json.dumps(
        [record_id, content_hash, schema_version],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return sha256(payload).hexdigest()
