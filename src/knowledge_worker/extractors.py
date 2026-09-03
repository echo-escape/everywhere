"""Adapter-neutral source extraction for excerpts, links, and local attachments."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from shutil import copyfileobj, which
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from knowledge_worker.content import normalize_text
from knowledge_worker.domain import AttachmentRef, SelectedInput
from knowledge_worker.errors import (
    NeedsInputError,
    PermanentProcessingError,
    RetryableProcessingError,
)
from knowledge_worker.link_routing import LinkReadResult, LinkKind, classify_link
from knowledge_worker.ports import AttachmentDownloader, LinkReader


_TEXT_SUFFIXES = {".txt", ".md", ".rst", ".log", ".csv", ".tsv"}
_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp"}
LINK_EVIDENCE_MAX_CHARS = 12000
_BLOCK_TAGS = {
    "address",
    "article",
    "aside",
    "blockquote",
    "br",
    "div",
    "dl",
    "fieldset",
    "figcaption",
    "figure",
    "footer",
    "form",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "header",
    "hr",
    "li",
    "main",
    "nav",
    "ol",
    "p",
    "pre",
    "section",
    "table",
    "tr",
    "ul",
}


@dataclass(frozen=True, slots=True)
class ExtractedContent:
    text: str
    content_type: str
    title_hint: str | None
    cleanup_paths: tuple[Path, ...] = ()
    link_kind: LinkKind | None = None


class _VisibleHtmlParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_title = False
        self._title_parts: list[str] = []
        self._description_parts: list[str] = []
        self._text_blocks: list[str] = []
        self._current_fragments: list[str] = []

    @property
    def title(self) -> str | None:
        title = normalize_text(" ".join(self._title_parts)).strip() if self._title_parts else ""
        return title or None

    @property
    def text(self) -> str:
        self._flush_text_block()
        return normalize_text("\n".join(self._text_blocks)) if self._text_blocks else ""

    @property
    def description(self) -> str | None:
        description = normalize_text(" ".join(self._description_parts)).strip()
        return description or None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lowered = tag.casefold()
        if lowered == "title":
            self._in_title = True
            return
        if lowered == "meta":
            attributes = {name.casefold(): value for name, value in attrs if value is not None}
            marker = (attributes.get("name") or attributes.get("property") or "").casefold()
            content = attributes.get("content", "").strip()
            if marker in {"description", "og:description"} and content:
                self._description_parts.append(content)
            return
        if lowered in {"head", "script", "style"}:
            self._skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.casefold()
        if lowered == "title":
            self._in_title = False
            return
        if lowered in {"head", "script", "style"} and self._skip_depth:
            self._skip_depth -= 1
            return
        if lowered in _BLOCK_TAGS:
            self._flush_text_block()

    def handle_data(self, data: str) -> None:
        if self._in_title:
            if data.strip():
                self._title_parts.append(data)
            return
        if self._skip_depth:
            return
        stripped = data.strip()
        if stripped:
            self._current_fragments.append(stripped)

    def _flush_text_block(self) -> None:
        if not self._current_fragments:
            return
        self._text_blocks.append(" ".join(self._current_fragments))
        self._current_fragments.clear()


def extract_input(
    selected_input: SelectedInput,
    *,
    temp_dir: str | Path,
    attachment_downloader: AttachmentDownloader | None = None,
    attachment_record_id: str | None = None,
    link_reader: LinkReader | None = None,
) -> ExtractedContent:
    """Extract normalized text and lightweight metadata from one selected input."""
    working_dir = Path(temp_dir)

    if selected_input.kind == "excerpt":
        if not isinstance(selected_input.value, str):
            raise NeedsInputError("excerpt input is invalid")
        return _ensure_text(
            text=selected_input.value,
            content_type="excerpt",
            title_hint=None,
            cleanup_paths=(),
        )

    if selected_input.kind == "link":
        if not isinstance(selected_input.value, str):
            raise NeedsInputError("link input is invalid")
        read_result = (link_reader or _default_link_reader).read(selected_input.value)
        return _ensure_text(
            text=read_result.text,
            content_type=read_result.content_type,
            title_hint=read_result.title_hint,
            cleanup_paths=(),
            link_kind=read_result.resolution.kind,
        )

    if selected_input.kind == "attachment":
        if not isinstance(selected_input.value, AttachmentRef):
            raise NeedsInputError("attachment input is invalid")
        return _extract_attachment(
            selected_input.value,
            working_dir,
            attachment_downloader=attachment_downloader,
            attachment_record_id=attachment_record_id,
        )

    raise NeedsInputError("selected input kind is unsupported")


def _extract_link(link: str) -> ExtractedContent:
    payload, content_type, _ = _fetch_link(link)
    return _extract_link_payload(payload, content_type)


def _fetch_link(link: str) -> tuple[bytes, str, str]:
    try:
        request: str | Request = link
        if link.startswith("http://") or link.startswith("https://"):
            request = Request(
                link,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/124.0.0.0 Safari/537.36"
                    )
                },
            )
        with urlopen(request, timeout=30) as response:
            payload = response.read()
            content_type = response.headers.get_content_type()
            geturl = getattr(response, "geturl", None)
            final_url = geturl() if callable(geturl) else link
    except ValueError as exc:
        raise NeedsInputError(f"invalid link url: {exc}") from exc
    except (URLError, OSError) as exc:
        raise RetryableProcessingError("failed to fetch link source") from exc
    return payload, content_type, final_url


def _extract_link_payload(payload: bytes, content_type: str) -> ExtractedContent:
    if content_type == "text/html":
        return _extract_html_bytes(payload)
    if content_type.startswith("text/"):
        return _ensure_text(
            text=_decode_text(payload),
            content_type="text",
            title_hint=None,
            cleanup_paths=(),
        )
    raise NeedsInputError(f"unsupported link content type: {content_type}")


class _DefaultLinkReader:
    def read(self, original_url: str) -> LinkReadResult:
        payload, content_type, final_url = _fetch_link(original_url)
        extracted = _extract_link_payload(payload, content_type)
        resolution = classify_link(original_url, final_url)
        evidence_text = extracted.text
        title_hint = extracted.title_hint
        result_content_type = extracted.content_type
        if resolution.kind is LinkKind.GITHUB_REPOSITORY and resolution.github_repo:
            project_evidence = _read_github_project_evidence(
                resolution.github_repo,
                fallback=extracted.text,
            )
            evidence_text = project_evidence.text
            title_hint = project_evidence.title_hint or title_hint
            result_content_type = "github"
        if resolution.kind in {LinkKind.GITHUB_REPOSITORY, LinkKind.WEBSITE}:
            evidence_text = evidence_text[:LINK_EVIDENCE_MAX_CHARS]
        return LinkReadResult(
            resolution=resolution,
            text=evidence_text,
            content_type=result_content_type,
            title_hint=title_hint,
        )


_default_link_reader = _DefaultLinkReader()


@dataclass(frozen=True, slots=True)
class _GithubProjectEvidence:
    text: str
    title_hint: str | None


def _read_github_project_evidence(
    repository: str,
    *,
    fallback: str,
) -> _GithubProjectEvidence:
    api_url = f"https://api.github.com/repos/{repository}"
    try:
        payload, content_type, _ = _fetch_link(api_url)
        if content_type != "application/json":
            return _GithubProjectEvidence(fallback, None)
        metadata = json.loads(_decode_text(payload))
        if not isinstance(metadata, dict):
            return _GithubProjectEvidence(fallback, None)
    except (RetryableProcessingError, json.JSONDecodeError):
        return _GithubProjectEvidence(fallback, None)

    full_name = metadata.get("full_name")
    description = metadata.get("description")
    language = metadata.get("language")
    default_branch = metadata.get("default_branch") or "main"
    parts = [
        f"项目：{full_name}" if isinstance(full_name, str) and full_name.strip() else f"项目：{repository}",
        f"用途：{description.strip()}" if isinstance(description, str) and description.strip() else "用途：暂无项目描述",
        f"主要语言：{language.strip()}" if isinstance(language, str) and language.strip() else "主要语言：未提供",
    ]

    if isinstance(default_branch, str) and default_branch.strip():
        readme_url = (
            f"https://raw.githubusercontent.com/{repository}/"
            f"{default_branch.strip()}/README.md"
        )
        try:
            readme_payload, readme_type, _ = _fetch_link(readme_url)
            if readme_type.startswith("text/"):
                parts.append("README：\n" + _decode_text(readme_payload))
        except RetryableProcessingError:
            pass

    return _GithubProjectEvidence(
        "\n".join(parts),
        full_name.strip() if isinstance(full_name, str) and full_name.strip() else repository,
    )


def _extract_attachment(
    attachment: AttachmentRef,
    working_dir: Path,
    *,
    attachment_downloader: AttachmentDownloader | None = None,
    attachment_record_id: str | None = None,
) -> ExtractedContent:
    download_url = (attachment.download_url or "").strip()
    use_authenticated_downloader = bool(attachment.file_token and attachment_downloader)
    if not download_url and attachment_downloader is None:
        raise NeedsInputError("attachment is missing a download URL")

    filename = _attachment_filename(attachment, download_url)
    suffix = Path(filename).suffix.casefold()
    supported_suffixes = _TEXT_SUFFIXES | {".html", ".htm", ".pdf", ".docx", ".xlsx"} | _IMAGE_SUFFIXES
    if suffix not in supported_suffixes:
        raise NeedsInputError(f"unsupported attachment type: {suffix or 'unknown'}")

    if use_authenticated_downloader:
        local_path = _download_with_adapter(
            attachment,
            working_dir,
            filename,
            attachment_downloader,
            attachment_record_id,
        )
    elif download_url:
        local_path = _download_attachment(download_url, working_dir, filename)
    else:
        local_path = _download_with_adapter(
            attachment,
            working_dir,
            filename,
            attachment_downloader,
            attachment_record_id,
        )
    try:
        if suffix in _TEXT_SUFFIXES:
            text = _read_utf8_text_attachment(local_path)
            return _ensure_text(
                text=text,
                content_type="text",
                title_hint=Path(filename).stem or None,
                cleanup_paths=(local_path,),
            )
        if suffix in {".html", ".htm"}:
            return _with_cleanup(_extract_html_bytes(local_path.read_bytes()), local_path)
        if suffix == ".pdf":
            return _with_cleanup(_extract_pdf(local_path), local_path)
        if suffix == ".docx":
            return _with_cleanup(_extract_docx(local_path), local_path)
        if suffix == ".xlsx":
            return _with_cleanup(_extract_xlsx(local_path), local_path)
        return _with_cleanup(_extract_image_ocr(local_path), local_path)
    except (NeedsInputError, RetryableProcessingError, PermanentProcessingError):
        local_path.unlink(missing_ok=True)
        _remove_dir_if_empty(working_dir)
        raise
    except Exception as exc:
        local_path.unlink(missing_ok=True)
        _remove_dir_if_empty(working_dir)
        raise _parser_failure("attachment", exc) from exc


def _download_attachment(download_url: str, working_dir: Path, filename: str) -> Path:
    working_dir.mkdir(parents=True, exist_ok=True)
    destination = _unique_path(working_dir / filename)
    try:
        with urlopen(download_url, timeout=30) as response, destination.open("wb") as stream:
            copyfileobj(response, stream)
    except (URLError, OSError, ValueError) as exc:
        destination.unlink(missing_ok=True)
        _remove_dir_if_empty(working_dir)
        raise RetryableProcessingError("failed to download attachment") from exc
    return destination


def _download_with_adapter(
    attachment: AttachmentRef,
    working_dir: Path,
    filename: str,
    attachment_downloader: AttachmentDownloader | None,
    record_id: str | None,
) -> Path:
    if attachment_downloader is None:
        raise NeedsInputError("attachment is missing a download URL")
    destination = _unique_path(working_dir / filename)
    try:
        working_dir.mkdir(parents=True, exist_ok=True)
        if record_id is None:
            raise NeedsInputError("attachment record id is missing")
        downloaded = attachment_downloader.download_attachment(
            record_id, attachment, destination
        )
        local_path = Path(downloaded)
        if (
            local_path != destination
            or not _is_within(destination, working_dir)
            or not _is_within(local_path, working_dir)
            or not local_path.is_file()
        ):
            raise RetryableProcessingError(
                "attachment download did not stay inside worker temp directory"
            )
        return local_path
    except (NeedsInputError, RetryableProcessingError, PermanentProcessingError):
        destination.unlink(missing_ok=True)
        _remove_dir_if_empty(working_dir)
        raise
    except Exception as exc:
        destination.unlink(missing_ok=True)
        _remove_dir_if_empty(working_dir)
        raise RetryableProcessingError("failed to download attachment") from exc


def _extract_html_bytes(payload: bytes) -> ExtractedContent:
    parser = _VisibleHtmlParser()
    parser.feed(_decode_text(payload))
    parser.close()
    evidence = [value for value in (parser.description, parser.text) if value]
    return _ensure_text(
        text="\n".join(evidence),
        content_type="html",
        title_hint=parser.title,
        cleanup_paths=(),
    )


def _extract_pdf(path: Path) -> ExtractedContent:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise PermanentProcessingError("pdf extraction dependency is unavailable") from exc

    try:
        reader = PdfReader(str(path))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception as exc:
        raise _parser_failure("pdf", exc) from exc
    return _ensure_text(
        text=text,
        content_type="pdf",
        title_hint=path.stem or None,
        cleanup_paths=(),
    )


def _extract_docx(path: Path) -> ExtractedContent:
    try:
        from docx import Document
    except ImportError as exc:
        raise PermanentProcessingError("docx extraction dependency is unavailable") from exc

    try:
        document = Document(str(path))
        parts = [paragraph.text for paragraph in document.paragraphs]
        for table in document.tables:
            for row in table.rows:
                parts.append("\t".join(cell.text for cell in row.cells))
    except Exception as exc:
        raise _parser_failure("docx", exc) from exc
    return _ensure_text(
        text="\n".join(parts),
        content_type="docx",
        title_hint=path.stem or None,
        cleanup_paths=(),
    )


def _extract_xlsx(path: Path) -> ExtractedContent:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise PermanentProcessingError("xlsx extraction dependency is unavailable") from exc

    workbook = None
    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
        parts: list[str] = []
        for sheet in workbook.worksheets:
            parts.append(sheet.title)
            for row in sheet.iter_rows(values_only=True):
                values = [str(value) for value in row if value is not None and str(value).strip()]
                if values:
                    parts.append("\t".join(values))
    except Exception as exc:
        raise _parser_failure("xlsx", exc) from exc
    finally:
        if workbook is not None:
            workbook.close()
    return _ensure_text(
        text="\n".join(parts),
        content_type="xlsx",
        title_hint=path.stem or None,
        cleanup_paths=(),
    )


def _extract_image_ocr(path: Path) -> ExtractedContent:
    try:
        from PIL import Image
        import pytesseract
    except ImportError as exc:
        raise PermanentProcessingError("image OCR dependencies are unavailable") from exc

    if which("tesseract") is None:
        raise PermanentProcessingError("tesseract executable is unavailable")

    try:
        with Image.open(path) as image:
            language = os.getenv("TESSERACT_LANG", "chi_sim+eng").strip() or "chi_sim+eng"
            tessdata_prefix = os.getenv("TESSDATA_PREFIX", "").strip()
            if not tessdata_prefix:
                user_tessdata = Path.home() / ".local" / "share" / "tessdata"
                languages = [item.strip() for item in language.split("+") if item.strip()]
                if languages and all(
                    (user_tessdata / f"{item}.traineddata").is_file()
                    for item in languages
                ):
                    tessdata_prefix = str(user_tessdata)
            config = (
                f'--tessdata-dir "{tessdata_prefix}"'
                if tessdata_prefix
                else ""
            )
            text = pytesseract.image_to_string(image, lang=language, config=config)
    except Exception as exc:
        raise _parser_failure("image OCR", exc) from exc

    return _ensure_text(
        text=text,
        content_type="image",
        title_hint=path.stem or None,
        cleanup_paths=(),
    )


def _ensure_text(
    *,
    text: str,
    content_type: str,
    title_hint: str | None,
    cleanup_paths: tuple[Path, ...],
    link_kind: LinkKind | None = None,
) -> ExtractedContent:
    normalized = normalize_text(text)
    if not normalized:
        raise NeedsInputError(f"extracted {content_type} content is empty")
    return ExtractedContent(
        text=normalized,
        content_type=content_type,
        title_hint=title_hint.strip() or None if isinstance(title_hint, str) else None,
        cleanup_paths=cleanup_paths,
        link_kind=link_kind,
    )


def _with_cleanup(result: ExtractedContent, path: Path) -> ExtractedContent:
    return ExtractedContent(
        text=result.text,
        content_type=result.content_type,
        title_hint=result.title_hint,
        cleanup_paths=result.cleanup_paths + (path,),
        link_kind=result.link_kind,
    )


def _attachment_filename(attachment: AttachmentRef, download_url: str) -> str:
    candidate = (attachment.name or "").strip()
    if candidate:
        return Path(candidate).name

    parsed = urlparse(download_url)
    path_name = Path(parsed.path).name
    if path_name:
        return path_name

    raise NeedsInputError("attachment filename is unavailable")


def _unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    stem = path.stem
    suffix = path.suffix
    index = 1
    while True:
        candidate = path.with_name(f"{stem}-{index}{suffix}")
        if not candidate.exists():
            return candidate
        index += 1


def _decode_text(payload: bytes) -> str:
    return payload.decode("utf-8", errors="replace")


def _remove_dir_if_empty(path: Path) -> None:
    try:
        path.rmdir()
    except OSError:
        pass


def _is_within(path: Path, root: Path) -> bool:
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
    except (OSError, ValueError):
        return False
    return True


def _read_utf8_text_attachment(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except Exception as exc:
        raise _parser_failure("text", exc) from exc


def _parser_failure(source_type: str, exc: Exception) -> PermanentProcessingError:
    return PermanentProcessingError(f"failed to parse {source_type} content")
