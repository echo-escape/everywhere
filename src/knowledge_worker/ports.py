"""Adapter-neutral worker boundary protocols."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol, runtime_checkable

from .domain import AnalysisResult, KnowledgeRecord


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
class ModelClient(Protocol):
    """Analysis boundary for AI-backed or fake model implementations."""

    def analyze(self, text: str) -> AnalysisResult:
        """Return structured analysis for the supplied source text."""


@runtime_checkable
class Clock(Protocol):
    """Time source boundary for deterministic worker logic."""

    def utcnow(self) -> datetime:
        """Return the current UTC time."""
