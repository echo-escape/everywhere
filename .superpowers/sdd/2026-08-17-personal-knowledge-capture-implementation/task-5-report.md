# Task 5 report

Date: 2026-08-17

Commit hash: `74fff1a`

## Files changed

- `src/knowledge_worker/extractors.py`
- `tests/test_extractors.py`
- `tests/fixtures/sample.html`
- `tests/fixtures/sample.txt`

## Design decisions

- Added an adapter-neutral `ExtractedContent` dataclass plus `extract_input()` dispatch for the existing immutable `SelectedInput` contract.
- Kept excerpt extraction local and deterministic by normalizing through `normalize_text()`.
- Implemented link extraction with `urllib.request.urlopen`, handling HTML via a small `HTMLParser` subclass that captures the page title separately from visible body text.
- Implemented attachment extraction through a filename/extension registry, with optional parsers for PDF (`pypdf`), DOCX (`python-docx`), XLSX (`openpyxl`), and OCR images (`Pillow` + `pytesseract` + `tesseract` executable).
- Kept unsupported extensions and empty extracted output classified as `NeedsInputError`.
- Classified fetch/download failures as `RetryableProcessingError`, and missing optional runtime dependencies as `PermanentProcessingError`.
- Avoided leaking full source text in exceptions by using bounded messages that mention only source type or extension, not extracted body content or full failing URLs.
- Ensured successful attachment extraction returns downloaded temporary paths through `cleanup_paths`, and failed attachment extraction cleans up any partially created temp files/directories internally because exceptions cannot return cleanup metadata.

## Test commands and outputs

### Red phase

Command:

```bash
uv run pytest tests/test_extractors.py -q
```

Output:

```text
==================================== ERRORS ====================================
__________________ ERROR collecting tests/test_extractors.py ___________________
ImportError while importing test module '/home/escape/Code/everywhere/tests/test_extractors.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/usr/lib/python3.14/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
tests/test_extractors.py:7: in <module>
    from knowledge_worker.extractors import extract_input
E   ModuleNotFoundError: No module named 'knowledge_worker.extractors'
=========================== short test summary info ============================
ERROR tests/test_extractors.py
!!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
1 error in 0.08s
```

Cleanup regression check after adding the extra temp-dir assertion:

```bash
uv run pytest tests/test_extractors.py -q
```

```text
...F..                                                                   [100%]
=================================== FAILURES ===================================
_ test_unsupported_attachment_becomes_needs_input_without_echoing_source_text __

tmp_path = PosixPath('/tmp/pytest-of-escape/pytest-2/test_unsupported_attachment_be0')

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
>       assert not work_dir.exists()
E       AssertionError: assert not True
E        +  where True = exists()
E        +    where exists = PosixPath('/tmp/pytest-of-escape/pytest-2/test_unsupported_attachment_be0/work').exists

tests/test_extractors.py:76: AssertionError
=========================== short test summary info ============================
FAILED tests/test_extractors.py::test_unsupported_attachment_becomes_needs_input_without_echoing_source_text
1 failed, 5 passed in 0.05s
```

### Green phase

Command:

```bash
uv run pytest tests/test_extractors.py -q
```

Output:

```text
......                                                                   [100%]
6 passed in 0.03s
```

Full suite:

```bash
uv run pytest -q
```

```text
........................................................................ [ 40%]
........................................................................ [ 80%]
..................................                                       [100%]
178 passed in 0.14s
```

## Diff inspection notes

- Scope stayed within the requested implementation files and test fixtures.
- No DeepSeek, Lark, processor, or CLI work was added.
- Exception text stays redacted/bounded and does not embed full extracted body text.
- Attachment failure paths now remove partial temp downloads and empty temp directories.
- Unsupported/empty user content is classified as `NeedsInputError`; transient fetch/download failures are `RetryableProcessingError`; missing optional runtime dependencies are `PermanentProcessingError`.

## Concerns

- Optional PDF, DOCX, XLSX, and OCR branches were implemented against already-declared optional dependencies, but this environment did not exercise those branches with installed fixtures or runtime binaries.

## Fix round 1

### Findings addressed

- Preserved inline HTML text flow so inline markup no longer breaks sentences into separate lines.
- Converted parser and decode failures into worker-domain errors while preserving existing `NeedsInputError`, `RetryableProcessingError`, and `PermanentProcessingError` paths.
- Closed XLSX workbooks deterministically in a `finally` block before temp-file cleanup.

### Added regression tests

- `test_link_extractor_keeps_inline_markup_in_one_text_flow`
- `test_invalid_utf8_text_attachment_becomes_permanent_processing_error`
- `test_xlsx_parser_failures_are_permanent_and_close_the_workbook`

### Exact commands and outputs

Red check after adding the regression tests:

```bash
uv run pytest tests/test_extractors.py -q
```

```text
..F....FF                                                                [100%]
=================================== FAILURES ===================================
___________ test_link_extractor_keeps_inline_markup_in_one_text_flow ___________

tmp_path = PosixPath('/tmp/pytest-of-escape/pytest-5/test_link_extractor_keeps_inli0')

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
>       assert result.text == "Hello world again."
E       AssertionError: assert 'Hello\\nworld\\nagain.' == 'Hello world again.'
E
E         - Hello world again.
E         + Hello
E         + world
E         + again.

tests/test_extractors.py:53: AssertionError
_____ test_invalid_utf8_text_attachment_becomes_permanent_processing_error _____

tmp_path = PosixPath('/tmp/pytest-of-escape/pytest-5/test_invalid_utf8_text_attachm0')

    def test_invalid_utf8_text_attachment_becomes_permanent_processing_error(tmp_path):
        invalid_text = tmp_path / "invalid.txt"
        invalid_text.write_bytes(b"\\xff\\xfe\\xfdsecret-body")
        work_dir = tmp_path / "work"

        with pytest.raises(PermanentProcessingError) as exc_info:
>           extract_input(
                SelectedInput(
                    kind="attachment",
                    value=AttachmentRef(name="invalid.txt", download_url=invalid_text.as_uri()),
                ),
                temp_dir=work_dir,
            )

tests/test_extractors.py:138:
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ 
src/knowledge_worker/extractors.py:137: in extract_input
    return _extract_attachment(selected_input.value, working_dir)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
src/knowledge_worker/extractors.py:176: in _extract_attachment
    text = local_path.read_text(encoding="utf-8")
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
/usr/lib/python3.14/pathlib/__init__.py:788: in read_text
    return f.read()
           ^^^^^^^^
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ 

self = <encodings.utf_8.IncrementalDecoder object at 0x7f197c5a2620>
input = b'\\xff\\xfe\\xfdsecret-body', final = True

>   ???
E   UnicodeDecodeError: 'utf-8' codec can't decode byte 0xff in position 0: invalid start byte

<frozen codecs>:325: UnicodeDecodeError
________ test_xlsx_parser_failures_are_permanent_and_close_the_workbook ________

tmp_path = PosixPath('/tmp/pytest-of-escape/pytest-5/test_xlsx_parser_failures_are_0')
monkeypatch = <_pytest.monkeypatch.MonkeyPatch object at 0x7f197c584d60>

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
>           extract_input(
                SelectedInput(
                    kind="attachment",
                    value=AttachmentRef(name="broken.xlsx", download_url=xlsx_path.as_uri()),
                ),
                temp_dir=work_dir,
            )

tests/test_extractors.py:175:
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ 
src/knowledge_worker/extractors.py:137: in extract_input
    return _extract_attachment(selected_input.value, working_dir)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
src/knowledge_worker/extractors.py:190: in _extract_attachment
    return _with_cleanup(_extract_xlsx(local_path), local_path)
                         ^^^^^^^^^^^^^^^^^^^^^^^^^
src/knowledge_worker/extractors.py:268: in _extract_xlsx
    for row in sheet.iter_rows(values_only=True):
               ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ 

self = <test_extractors.test_xlsx_parser_failures_are_permanent_and_close_the_workbook.<locals>.BrokenSheet object at 0x7f197c4ffcb0>
values_only = True

    def iter_rows(self, values_only: bool = True):
        assert values_only is True
>       raise ValueError("sheet parse failure")
E       ValueError: sheet parse failure

tests/test_extractors.py:159: ValueError
=========================== short test summary info ============================
FAILED tests/test_extractors.py::test_link_extractor_keeps_inline_markup_in_one_text_flow
FAILED tests/test_extractors.py::test_invalid_utf8_text_attachment_becomes_permanent_processing_error
FAILED tests/test_extractors.py::test_xlsx_parser_failures_are_permanent_and_close_the_workbook
3 failed, 6 passed in 0.08s
```

Covering focused tests after the fixes:

```bash
uv run pytest tests/test_extractors.py -q
```

```text
.........                                                                [100%]
9 passed in 0.04s
```

Full suite after the fixes:

```bash
uv run pytest -q
```

```text
........................................................................ [ 39%]
........................................................................ [ 79%]
.....................................                                    [100%]
181 passed in 0.13s
```

### Fix-round commit hash

`0537a41` (the first fix-round commit before this report was amended into the final repository state)
