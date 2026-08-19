from pathlib import Path
import sys
import types

import pytest

from knowledge_worker.domain import AttachmentRef, SelectedInput
from knowledge_worker.errors import NeedsInputError, PermanentProcessingError, RetryableProcessingError
from knowledge_worker.extractors import _extract_image_ocr, extract_input


FIXTURES_DIR = Path(__file__).parent / "fixtures"


def test_image_ocr_uses_chinese_and_english_languages_by_default(tmp_path, monkeypatch):
    image_path = tmp_path / "sample.png"
    image_path.write_bytes(b"image")
    calls = []

    class FakeImage:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

    fake_pil = types.SimpleNamespace(
        Image=types.SimpleNamespace(open=lambda path: FakeImage())
    )

    def image_to_string(image, *, lang, config=""):
        del image
        calls.append((lang, config))
        return "中文 OCR"

    monkeypatch.setitem(sys.modules, "PIL", fake_pil)
    monkeypatch.setitem(
        sys.modules,
        "pytesseract",
        types.SimpleNamespace(image_to_string=image_to_string),
    )
    monkeypatch.setattr("knowledge_worker.extractors.which", lambda name: "/usr/bin/tesseract")
    monkeypatch.delenv("TESSERACT_LANG", raising=False)

    result = _extract_image_ocr(image_path)

    assert result.text == "中文 OCR"
    assert calls and calls[0][0] == "chi_sim+eng"


def test_excerpt_extractor_returns_normalized_text_and_no_cleanup_paths(tmp_path):
    result = extract_input(
        SelectedInput(kind="excerpt", value="  Hello\r\n\r\nworld  "),
        temp_dir=tmp_path,
    )

    assert result.content_type == "excerpt"
    assert result.text == "Hello\nworld"
    assert result.title_hint is None
    assert result.cleanup_paths == ()


def test_link_extractor_reads_html_title_and_visible_text(tmp_path):
    result = extract_input(
        SelectedInput(kind="link", value=FIXTURES_DIR.joinpath("sample.html").as_uri()),
        temp_dir=tmp_path,
    )

    assert result.content_type == "html"
    assert result.title_hint == "Fixture Page"
    assert result.text == "Fixture heading\nFirst paragraph.\nSecond paragraph."
    assert result.cleanup_paths == ()


def test_link_extractor_keeps_inline_markup_in_one_text_flow(tmp_path):
    inline_html = tmp_path / "inline.html"
    inline_html.write_text(
        "<html><head><title>Inline</title></head><body><p>Hello <em>world</em> again.</p></body></html>",
        encoding="utf-8",
    )

    result = extract_input(
        SelectedInput(kind="link", value=inline_html.as_uri()),
        temp_dir=tmp_path,
    )

    assert result.content_type == "html"
    assert result.title_hint == "Inline"
    assert result.text == "Hello world again."


def test_attachment_downloads_to_temp_dir_and_extracts_plain_text(tmp_path):
    result = extract_input(
        SelectedInput(
            kind="attachment",
            value=AttachmentRef(
                name="sample.txt",
                download_url=FIXTURES_DIR.joinpath("sample.txt").as_uri(),
            ),
        ),
        temp_dir=tmp_path,
    )

    assert result.content_type == "text"
    assert result.title_hint == "sample"
    assert result.text == "Sample plain text.\nSecond line."
    assert len(result.cleanup_paths) == 1
    downloaded_path = result.cleanup_paths[0]
    assert downloaded_path.parent == tmp_path
    assert downloaded_path.name == "sample.txt"
    assert downloaded_path.exists()


def test_attachment_with_file_token_prefers_authenticated_downloader(tmp_path):
    calls = []

    class Downloader:
        def download_attachment(self, record_id, attachment, destination):
            calls.append((record_id, attachment, destination))
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text("downloaded through Base", encoding="utf-8")
            return destination

    attachment = AttachmentRef(
        name="sample.txt",
        download_url="https://stale.example/public-url.txt",
        file_token="base-file-token",
    )
    result = extract_input(
        SelectedInput(kind="attachment", value=attachment),
        temp_dir=tmp_path,
        attachment_downloader=Downloader(),
        attachment_record_id="rec_1",
    )

    assert result.text == "downloaded through Base"
    assert calls and calls[0][0] == "rec_1" and calls[0][1] == attachment


def test_unsupported_attachment_becomes_needs_input_without_echoing_source_text(tmp_path):
    binary_path = tmp_path / "sample.bin"
    binary_path.write_bytes(b"secret-bytes")
    work_dir = tmp_path / "work"

    with pytest.raises(NeedsInputError) as exc_info:
        extract_input(
            SelectedInput(
                kind="attachment",
                value=AttachmentRef(name="sample.bin", download_url=binary_path.as_uri()),
            ),
            temp_dir=work_dir,
        )

    message = str(exc_info.value).lower()
    assert "unsupported" in message
    assert "secret-bytes" not in message
    assert not work_dir.exists()


def test_empty_extracted_attachment_becomes_needs_input(tmp_path):
    empty_file = tmp_path / "empty.txt"
    empty_file.write_text("\n \r\n", encoding="utf-8")

    with pytest.raises(NeedsInputError, match="empty"):
        extract_input(
            SelectedInput(
                kind="attachment",
                value=AttachmentRef(name="empty.txt", download_url=empty_file.as_uri()),
            ),
            temp_dir=tmp_path / "work",
        )


def test_download_failures_are_retryable_and_do_not_leak_full_source_url(tmp_path):
    work_dir = tmp_path / "work"

    with pytest.raises(RetryableProcessingError) as exc_info:
        extract_input(
            SelectedInput(
                kind="attachment",
                value=AttachmentRef(
                    name="missing.txt",
                    download_url="file:///definitely/missing/secret-source.txt",
                ),
            ),
            temp_dir=work_dir,
        )

    message = str(exc_info.value)
    assert "secret-source.txt" not in message
    assert not work_dir.exists() or not any(work_dir.iterdir())


def test_invalid_utf8_text_attachment_becomes_permanent_processing_error(tmp_path):
    invalid_text = tmp_path / "invalid.txt"
    invalid_text.write_bytes(b"\xff\xfe\xfdsecret-body")
    work_dir = tmp_path / "work"

    with pytest.raises(PermanentProcessingError) as exc_info:
        extract_input(
            SelectedInput(
                kind="attachment",
                value=AttachmentRef(name="invalid.txt", download_url=invalid_text.as_uri()),
            ),
            temp_dir=work_dir,
        )

    message = str(exc_info.value)
    assert "secret-body" not in message
    assert not work_dir.exists() or not any(work_dir.iterdir())


def test_xlsx_parser_failures_are_permanent_and_close_the_workbook(tmp_path, monkeypatch):
    workbook_state = {"closed": False}

    class BrokenSheet:
        title = "Sheet 1"

        def iter_rows(self, values_only: bool = True):
            assert values_only is True
            raise ValueError("sheet parse failure")

    class BrokenWorkbook:
        worksheets = [BrokenSheet()]

        def close(self):
            workbook_state["closed"] = True

    fake_openpyxl = types.SimpleNamespace(load_workbook=lambda *args, **kwargs: BrokenWorkbook())
    monkeypatch.setitem(sys.modules, "openpyxl", fake_openpyxl)

    xlsx_path = tmp_path / "broken.xlsx"
    xlsx_path.write_bytes(b"not-a-real-xlsx")
    work_dir = tmp_path / "work"

    with pytest.raises(PermanentProcessingError, match="xlsx"):
        extract_input(
            SelectedInput(
                kind="attachment",
                value=AttachmentRef(name="broken.xlsx", download_url=xlsx_path.as_uri()),
            ),
            temp_dir=work_dir,
        )

    assert workbook_state["closed"] is True
    assert not work_dir.exists() or not any(work_dir.iterdir())
