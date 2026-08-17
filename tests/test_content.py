from datetime import datetime, timezone
import hashlib

import pytest

from knowledge_worker.content import build_title, chunk_text, content_hash, normalize_text


def test_normalize_text_collapses_irrelevant_whitespace_and_paragraph_breaks():
    assert normalize_text(" A\n\n B ") == "A\nB"


def test_normalize_text_normalizes_unicode_whitespace_and_crlf():
    assert normalize_text("\u2003 A\u00a0\tB \r\n\r\n C\u3000") == "A B\nC"


def test_normalize_text_rejects_non_strings():
    with pytest.raises(TypeError):
        normalize_text(123)  # type: ignore[arg-type]


def test_content_hash_is_deterministic_sha256_of_normalized_utf8():
    assert content_hash("same") == content_hash(" same\n")
    assert content_hash("same") == hashlib.sha256(b"same").hexdigest()
    assert len(content_hash("same")) == 64
    assert all(character in "0123456789abcdef" for character in content_hash("same"))


def test_title_falls_back_to_source_and_local_captured_time():
    assert (
        build_title(
            page_title="",
            filename="",
            source="web",
            captured_at="2026-08-17T10:00:00+08:00",
        )
        == "web · 2026-08-17 10:00"
    )


def test_title_prefers_cleaned_page_title_over_filename_and_source():
    assert (
        build_title(
            page_title="  A\n\n useful  title ",
            filename="report.pdf",
            source="file",
            captured_at="2026-08-17T10:00:00+08:00",
        )
        == "A useful title"
    )


def test_title_uses_filename_stem_when_page_title_is_empty():
    assert (
        build_title(
            page_title="\u00a0",
            filename="/tmp/annual-report.final.pdf",
            source="file",
            captured_at=datetime(2026, 8, 17, 10, 0, tzinfo=timezone.utc),
        )
        == "annual-report.final"
    )


def test_title_is_limited_to_120_characters_after_cleaning():
    title = build_title(
        page_title="x" * 121,
        filename="fallback.txt",
        source="file",
        captured_at="2026-08-17T10:00:00+08:00",
    )

    assert title == "x" * 120
    assert len(title) == 120


def test_chunking_hard_splits_long_tokens_and_preserves_every_character():
    text = "abcdefghij"
    chunks = chunk_text(text, max_chars=4)

    assert "".join(chunks) == text
    assert all(chunks)
    assert all(len(chunk) <= 4 for chunk in chunks)
    assert chunks == ["abcd", "efgh", "ij"]


def test_chunking_prefers_whitespace_boundaries_without_dropping_text():
    text = "one two\nthree four"
    chunks = chunk_text(text, max_chars=8)

    assert "".join(chunks) == text
    assert all(chunks)
    assert all(len(chunk) <= 8 for chunk in chunks)
    assert chunks[0].endswith(" ") or chunks[0].endswith("\n")


def test_chunking_preserves_unicode_and_crlf_characters():
    text = "你好\r\n世界\u00a0end"
    chunks = chunk_text(text, max_chars=3)

    assert "".join(chunks) == text
    assert all(chunks)
    assert all(len(chunk) <= 3 for chunk in chunks)


@pytest.mark.parametrize("max_chars", [0, -1, True, 1.5, "4"])
def test_chunking_rejects_non_positive_or_non_integer_limits(max_chars: object):
    with pytest.raises(ValueError):
        chunk_text("text", max_chars=max_chars)  # type: ignore[arg-type]
