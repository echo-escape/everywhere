"""Deterministic text preparation helpers for extracted knowledge content."""

from __future__ import annotations

from datetime import datetime
import hashlib
from pathlib import Path
import re
from typing import Final


_MAX_TITLE_LENGTH: Final = 120
_WHITESPACE_RE = re.compile(r"\s+")


def normalize_text(text: str) -> str:
    """Normalize line endings, Unicode whitespace, and empty paragraph gaps."""
    if not isinstance(text, str):
        raise TypeError("text must be a string")

    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [" ".join(line.split()) for line in text.split("\n")]
    return "\n".join(line for line in lines if line)


def content_hash(text: str) -> str:
    """Return the SHA-256 hash of normalized UTF-8 text."""
    normalized = normalize_text(text)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _clean_title_part(value: str) -> str:
    if not isinstance(value, str):
        raise TypeError("title parts must be strings")
    return _WHITESPACE_RE.sub(" ", value).strip()


def _format_captured_at(captured_at: datetime | str) -> str:
    if isinstance(captured_at, str):
        value = captured_at.strip()
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        captured_at = datetime.fromisoformat(value)
    if not isinstance(captured_at, datetime):
        raise TypeError("captured_at must be a datetime or ISO timestamp")

    if captured_at.tzinfo is not None:
        captured_at = captured_at.astimezone()
    return captured_at.strftime("%Y-%m-%d %H:%M")


def build_title(
    *,
    page_title: str,
    filename: str,
    source: str,
    captured_at: datetime | str,
) -> str:
    """Build a bounded title from the best available source metadata."""
    page_title = _clean_title_part(page_title)
    if page_title:
        return page_title[:_MAX_TITLE_LENGTH]

    filename = _clean_title_part(filename)
    if filename:
        filename = Path(filename).name
        filename = Path(filename).stem or filename
        if filename:
            return filename[:_MAX_TITLE_LENGTH]

    source = _clean_title_part(source) or "unknown"
    fallback = f"{source} · {_format_captured_at(captured_at)}"
    return fallback[:_MAX_TITLE_LENGTH]


def chunk_text(text: str, *, max_chars: int) -> list[str]:
    """Split text without dropping characters, preferring whitespace boundaries."""
    if not isinstance(text, str):
        raise TypeError("text must be a string")
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars <= 0:
        raise ValueError("max_chars must be a positive integer")
    if not text:
        return []

    chunks: list[str] = []
    remaining = text
    while len(remaining) > max_chars:
        window = remaining[:max_chars]
        boundary = max(
            (index + 1 for index, character in enumerate(window) if character.isspace()),
            default=0,
        )
        split_at = boundary or max_chars
        chunks.append(remaining[:split_at])
        remaining = remaining[split_at:]

    if remaining:
        chunks.append(remaining)
    return chunks
