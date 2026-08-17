"""Domain exceptions with bounded, redacted messages."""

from __future__ import annotations

from .logging_utils import redact_message


def _safe_message(message: object) -> str:
    """Use the canonical log redaction policy for domain error messages."""
    return redact_message(message)


class KnowledgeWorkerError(Exception):
    """Base class for expected worker-domain failures."""

    def __init__(self, message: object = "") -> None:
        super().__init__(_safe_message(message))


class NeedsInputError(KnowledgeWorkerError):
    """The record needs a user-provided or repaired source."""


class MissingInputError(NeedsInputError):
    """No supported input was supplied for a record."""


class ProcessingError(KnowledgeWorkerError):
    """Base class for failures encountered while processing a source."""


class RetryableProcessingError(ProcessingError):
    """A transient failure that may succeed on a later run."""


class PermanentProcessingError(ProcessingError):
    """A processing failure that should not be retried automatically."""
