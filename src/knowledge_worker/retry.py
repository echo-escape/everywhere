"""Retry timing policy for transient worker failures."""

from __future__ import annotations


def retry_delay_seconds(attempt: int) -> int:
    """Return the delay after a one-based retry attempt."""
    if isinstance(attempt, bool) or not isinstance(attempt, int) or attempt <= 0:
        raise ValueError("attempt must be a positive integer")
    return {1: 300, 2: 1800}.get(attempt, 7200)
