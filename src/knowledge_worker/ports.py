"""Adapter-neutral worker boundary protocols."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from .domain import AnalysisResult, AttachmentRef, KnowledgeRecord, OcrProcessingResult
from .link_routing import LinkReadResult

if TYPE_CHECKING:
    from .public_site import PublicSourceRecord


@runtime_checkable
class KnowledgeRepository(Protocol):
    """Persistence boundary used by the worker orchestration layer."""

    def list_due_records(self, *, now: datetime, limit: int) -> Sequence[KnowledgeRecord]:
        """Return records eligible for processing at the given time."""

    def claim(
        self, record: KnowledgeRecord, run_id: str, lock_time: datetime
    ) -> KnowledgeRecord | None:
        """Attempt to claim a record for processing; return None when not claimed."""

    def save_record(self, record: KnowledgeRecord) -> None:
        """Persist a record state transition."""


@runtime_checkable
class PublicKnowledgeSource(Protocol):
    """Read-only boundary for records eligible for public export."""

    def public_field_names(self) -> Sequence[str]:
        """Return the current Base field schema needed by the public exporter."""

    def iter_public_source_records(self) -> Iterable[PublicSourceRecord]:
        """Yield all source records without claiming or updating any record."""


@runtime_checkable
class ModelClient(Protocol):
    """Analysis boundary for AI-backed or fake model implementations."""

    def analyze(self, text: str) -> AnalysisResult:
        """Return structured analysis for the supplied source text."""

    def analyze_ocr(self, raw_text: str) -> OcrProcessingResult:
        """Return a faithful OCR reconstruction and its structured analysis."""


@runtime_checkable
class AttachmentDownloader(Protocol):
    """Download an attachment reference into a caller-provided local path."""

    def download_attachment(
        self, record_id: str, ref: AttachmentRef, destination: Path
    ) -> Path:
        """Write the attachment to ``destination`` and return that path."""


@runtime_checkable
class LinkReader(Protocol):
    """Read finite evidence from a resolved public link."""

    def read(self, original_url: str) -> LinkReadResult:
        """Return source routing metadata and bounded analysis evidence."""


@runtime_checkable
class Clock(Protocol):
    """Time source boundary for deterministic worker logic."""

    def utcnow(self) -> datetime:
        """Return the current UTC time."""


@runtime_checkable
class FileArchive(Protocol):
    """Archive a local attachment and return its stable Drive URL."""

    def ensure_drive_url(
        self,
        attachment: AttachmentRef,
        local_path: Path,
        *,
        existing_url: str | None = None,
    ) -> str:
        """Reuse an existing reference or archive the local attachment."""
