"""Provisional Lark CLI repository adapter for the knowledge worker."""

from __future__ import annotations

import base64
import json
import os
import subprocess
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .domain import AttachmentRef, KnowledgeRecord, Status, is_due
from .errors import PermanentProcessingError, RetryableProcessingError
from .public_site import PublicSourceRecord, _REQUIRED_PUBLIC_FIELDS
from .retention import ContentMode

_FIELD_TITLE = "资料标题"
_FIELD_LINK = "原始链接"
_FIELD_ATTACHMENT = "附件"
_FIELD_EXCERPT = "文本摘录"
_FIELD_SOURCE = "来源"
_FIELD_NOTE = "备注"
_FIELD_ALLOW_AI = "允许 AI 分析"
_FIELD_PUBLIC = "公开展示"
_FIELD_BODY = "正文"
_FIELD_FILE_DRIVE_URL = "文件云盘链接"
_FIELD_CONTENT_MODE = "内容保留模式"
_FIELD_CAPTURED_AT = "收集时间"
_FIELD_STATUS = "状态"
_FIELD_RETRY_COUNT = "重试次数"
_FIELD_RETRY_AFTER = "下次重试时间"
_FIELD_RUN_ID = "运行 ID"
_FIELD_LOCK_TIME = "锁定时间"
_FIELD_ERROR = "错误信息"
_FIELD_CONTENT_HASH = "内容哈希"
_FIELD_CONTENT_TYPE = "内容类型"
_FIELD_EXTRACTED_CHAR_COUNT = "提取字符数"
_FIELD_ANALYZED_AT = "分析时间"
_FIELD_SCHEMA_VERSION = "分析结构版本"
_FIELD_SUMMARY = "中文摘要"
_FIELD_KEY_POINTS = "关键观点"
_FIELD_TOPIC_TAGS = "主题标签"
_FIELD_FOLLOW_UP = "待办/后续研究"
_FIELD_LIMITATIONS = "局限性说明"

_MISSING_OR_INVALID_SOURCE_HINTS = (
    "missing source",
    "missing file",
    "missing attachment",
    "invalid source",
    "invalid file",
    "invalid attachment",
    "file not found",
    "404",
)

_RECORD_LIST_PATH = "/open-apis/bitable/v1/apps/{app_id}/tables/{table_id}/records"
_RECORD_PATH = "/open-apis/bitable/v1/apps/{app_id}/tables/{table_id}/records/{record_id}"
_ATTACHMENT_DOWNLOAD_PATH = "/open-apis/drive/v1/medias/{file_token}/download"


class _CliInvocationError(RuntimeError):
    """Raised when the lark-cli command exits unsuccessfully."""

    def __init__(self, message: str, *, returncode: int) -> None:
        super().__init__(message)
        self.returncode = returncode


Runner = Callable[[list[str], dict[str, str], dict[str, object] | None], object]


def _default_runner(
    args: list[str], env: dict[str, str], payload: dict[str, object] | None
) -> object:
    command = ["lark-cli", *args]
    if payload:
        if len(args) >= 2 and args[0] == "api" and args[1] == "GET":
            command.extend(["--params", json.dumps(payload, ensure_ascii=False)])
        else:
            command.extend(["--data", json.dumps(payload, ensure_ascii=False)])

    completed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, **env},
    )
    if completed.returncode != 0:
        message = (completed.stderr or completed.stdout or "lark-cli command failed").strip()
        app_token = env.get("LARK_APP_TOKEN")
        if app_token:
            message = message.replace(app_token, "[REDACTED]")
        raise _CliInvocationError(message, returncode=completed.returncode)

    stdout = completed.stdout.strip()
    if not stdout:
        return {}
    try:
        return json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise RetryableProcessingError("lark-cli returned invalid JSON") from exc


def parse_record(payload: Mapping[str, Any]) -> KnowledgeRecord:
    """Map one Base record payload into the adapter-neutral domain model."""
    fields = payload.get("fields")
    if not isinstance(fields, Mapping):
        fields = {}

    record_id = _clean_text(payload.get("record_id")) or _clean_text(payload.get("recordId"))
    if record_id is None:
        raise ValueError("record payload is missing record_id")
    attachments = _parse_attachments(fields.get(_FIELD_ATTACHMENT))

    status_text = _clean_text(fields.get(_FIELD_STATUS))
    status: Status | str = Status.PENDING
    if status_text is not None:
        try:
            status = Status(status_text)
        except ValueError:
            status = status_text

    return KnowledgeRecord(
        id=record_id,
        title=_clean_text(fields.get(_FIELD_TITLE)),
        original_link=_clean_text(fields.get(_FIELD_LINK)),
        attachment=attachments[0] if attachments else None,
        attachments=attachments,
        text_excerpt=_clean_text(fields.get(_FIELD_EXCERPT)),
        source=_clean_text(fields.get(_FIELD_SOURCE)),
        note=_clean_text(fields.get(_FIELD_NOTE)),
        allow_ai=_parse_optional_bool(fields.get(_FIELD_ALLOW_AI)),
        public_visible=_parse_optional_bool(fields.get(_FIELD_PUBLIC)),
        body_text=_clean_text(fields.get(_FIELD_BODY)),
        file_drive_url=_clean_text(fields.get(_FIELD_FILE_DRIVE_URL)),
        content_mode=_parse_content_mode(fields.get(_FIELD_CONTENT_MODE)),
        captured_at=_parse_datetime(fields.get(_FIELD_CAPTURED_AT)),
        status=status,
        retry_count=_parse_int(fields.get(_FIELD_RETRY_COUNT), default=0),
        retry_after=_parse_datetime(fields.get(_FIELD_RETRY_AFTER)),
        run_id=_clean_text(fields.get(_FIELD_RUN_ID)),
        lock_time=_parse_datetime(fields.get(_FIELD_LOCK_TIME)),
        error=_clean_text(fields.get(_FIELD_ERROR)),
        content_hash=_clean_text(fields.get(_FIELD_CONTENT_HASH)),
        content_type=_clean_text(fields.get(_FIELD_CONTENT_TYPE)),
        extracted_char_count=_parse_int(fields.get(_FIELD_EXTRACTED_CHAR_COUNT)),
        analyzed_at=_parse_datetime(fields.get(_FIELD_ANALYZED_AT)),
        analysis_schema_version=_clean_text(fields.get(_FIELD_SCHEMA_VERSION)),
        summary_zh=_clean_text(fields.get(_FIELD_SUMMARY)),
        key_points_zh=_parse_string_list(fields.get(_FIELD_KEY_POINTS)),
        topic_tags_zh=_parse_string_list(fields.get(_FIELD_TOPIC_TAGS)),
        follow_up_items_zh=_parse_string_list(fields.get(_FIELD_FOLLOW_UP)),
        limitations_zh=_clean_text(fields.get(_FIELD_LIMITATIONS)),
    )


class LarkCliRepository:
    """Knowledge repository backed by provisional lark-cli commands."""

    def __init__(
        self,
        *,
        app_id: str,
        app_token: str,
        table_id: str,
        runner: Runner | None = None,
    ) -> None:
        self._app_id = app_id.strip()
        self._app_token = app_token.strip()
        self._table_id = table_id.strip()
        self._runner = runner or _default_runner

    def list_due_records(self, *, now: datetime, limit: int) -> Sequence[KnowledgeRecord]:
        records = self.list_pending(limit=limit, include_processing=True)
        eligible = [
            record
            for record in records
            if is_due(record, now) or record.status == Status.PROCESSING
        ]
        return sorted(eligible, key=_captured_at_sort_key)

    def public_field_names(self) -> Sequence[str]:
        """Read the actual table schema through lark-cli's typed read command."""
        response = self._invoke_typed_base(
            "+field-list",
            "--format",
            "json",
            "--limit",
            "100",
        )
        return tuple(_extract_field_names(response))

    def iter_public_source_records(
        self, page_size: int = 100
    ) -> Iterator[PublicSourceRecord]:
        """Yield every raw Base record for the strict public exporter.

        This method deliberately preserves field values as returned by Base.  In
        particular, checkbox values are not coerced: the exporter requires an
        exact boolean ``True`` before publishing a record.
        """
        if not 1 <= page_size <= 200:
            raise ValueError("page_size must be between 1 and 200")

        offset = 0
        seen_offsets: set[int] = set()
        while offset not in seen_offsets:
            seen_offsets.add(offset)
            response = self._invoke_typed_base(
                "+record-list",
                "--format",
                "json",
                "--limit",
                str(page_size),
                "--offset",
                str(offset),
            )
            page_records = _extract_public_record_items(response)
            for item in page_records:
                record_id = _extract_public_record_id(item)
                fields = item.get("fields")
                if record_id is None or not isinstance(fields, Mapping):
                    raise RetryableProcessingError(
                        "lark-cli public record response has an invalid record shape"
                    )
                yield PublicSourceRecord(
                    record_id=record_id,
                    fields=_normalize_public_record_fields(fields),
                )

            if not _has_more_pages(response):
                break
            if not page_records:
                raise RetryableProcessingError(
                    "lark-cli public record response has_more without records"
                )
            offset += len(page_records)

    def save_record(self, record: KnowledgeRecord) -> None:
        self.update(record.id, _serialize_record_fields(record))

    def list_pending(
        self, *, limit: int, include_processing: bool = False
    ) -> list[KnowledgeRecord]:
        if limit <= 0:
            raise ValueError("limit must be positive")
        allowed_statuses = {Status.PENDING, Status.RETRY_WAITING}
        if include_processing:
            allowed_statuses.add(Status.PROCESSING)
        path = _RECORD_LIST_PATH.format(app_id=self._app_id, table_id=self._table_id)
        records: list[KnowledgeRecord] = []
        page_token: str | None = None
        seen_page_tokens: set[str] = set()

        while len(records) < limit:
            payload: dict[str, object] = {"page_size": limit}
            if page_token is not None:
                payload["page_token"] = page_token
            response = self._invoke("GET", path, payload=payload)
            for item in _extract_items(response):
                record = parse_record(item)
                if record.status in allowed_statuses:
                    records.append(record)

            next_token = _extract_page_token(response)
            if not next_token or next_token in seen_page_tokens:
                break
            seen_page_tokens.add(next_token)
            if not _has_more_pages(response):
                break
            page_token = next_token

        return records[:limit]

    def claim(
        self, record: KnowledgeRecord, run_id: str, lock_time: datetime
    ) -> KnowledgeRecord | None:
        current = self.get(record.id)
        if current is None or not _claim_snapshot_matches(current=current, expected=record):
            return None
        fields = {
            _FIELD_STATUS: Status.PROCESSING.value,
            _FIELD_RUN_ID: run_id,
            _FIELD_LOCK_TIME: _format_datetime(lock_time),
        }
        claimed = self.update(record.id, fields)
        if claimed is None:
            return None
        if claimed.status != Status.PROCESSING or claimed.run_id != run_id:
            return None
        return claimed

    def get(self, record_id: str) -> KnowledgeRecord | None:
        response = self._invoke(
            "GET",
            _RECORD_PATH.format(
                app_id=self._app_id,
                table_id=self._table_id,
                record_id=record_id,
            ),
        )
        record = _extract_record(response)
        return parse_record(record) if record is not None else None

    def update(
        self, record_id: str, fields: Mapping[str, object]
    ) -> KnowledgeRecord | None:
        response = self._invoke(
            "PUT",
            _RECORD_PATH.format(
                app_id=self._app_id,
                table_id=self._table_id,
                record_id=record_id,
            ),
            payload={"fields": dict(fields)},
        )
        record = _extract_record(response)
        return parse_record(record) if record is not None else None

    def download_attachment(self, ref: AttachmentRef, destination: Path) -> Path:
        request_path = _attachment_request_path(ref)
        args = [
            "api",
            "GET",
            request_path,
            "--as",
            "user",
            "--output",
            str(destination),
            "--format",
            "json",
        ]
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            response = self._runner(args, {"LARK_APP_TOKEN": self._app_token}, None)
            return _materialize_attachment_download(response, destination)
        except (PermanentProcessingError, RetryableProcessingError):
            destination.unlink(missing_ok=True)
            raise
        except Exception as exc:
            destination.unlink(missing_ok=True)
            raise self._classify_cli_failure(exc) from None

    def _invoke(
        self,
        method: str,
        path: str,
        *,
        payload: Mapping[str, object] | None = None,
    ) -> object:
        args, env, runner_payload = self._build_command(method, path, payload=payload)
        try:
            return self._runner(args, env, runner_payload)
        except Exception as exc:
            raise self._classify_cli_failure(exc) from None

    def _invoke_typed_base(self, operation: str, *arguments: str) -> object:
        args = [
            "base",
            operation,
            "--base-token",
            self._app_id,
            "--table-id",
            self._table_id,
            *arguments,
        ]
        try:
            return self._runner(args, {"LARK_APP_TOKEN": self._app_token}, None)
        except Exception as exc:
            raise self._classify_cli_failure(exc) from None

    def _build_command(
        self,
        method: str,
        path: str,
        *,
        payload: Mapping[str, object] | None = None,
    ) -> tuple[list[str], dict[str, str], dict[str, object] | None]:
        runner_payload = dict(payload) if payload is not None else None
        return ["api", method, path], {"LARK_APP_TOKEN": self._app_token}, runner_payload

    def _classify_cli_failure(self, exc: Exception) -> Exception:
        message = str(exc).casefold()
        if any(hint in message for hint in _MISSING_OR_INVALID_SOURCE_HINTS):
            return PermanentProcessingError("lark-cli reported a missing or invalid source")
        return RetryableProcessingError("lark-cli command failed")


def _extract_items(response: object) -> list[Mapping[str, Any]]:
    if isinstance(response, Mapping):
        if isinstance(response.get("items"), list):
            return [item for item in response["items"] if isinstance(item, Mapping)]
        data = response.get("data")
        if isinstance(data, Mapping):
            if isinstance(data.get("items"), list):
                return [item for item in data["items"] if isinstance(item, Mapping)]
            if isinstance(data.get("records"), list):
                return [item for item in data["records"] if isinstance(item, Mapping)]
    return []


def _extract_field_names(response: object) -> list[str]:
    candidates: list[Mapping[str, Any]] = []
    if isinstance(response, Mapping):
        candidates.append(response)
        data = response.get("data")
        if isinstance(data, Mapping):
            candidates.append(data)

    names: list[str] = []
    for candidate in candidates:
        for key in ("items", "fields"):
            values = candidate.get(key)
            if not isinstance(values, list):
                continue
            for field in values:
                if not isinstance(field, Mapping):
                    continue
                for name_key in ("field_name", "fieldName", "name"):
                    name = _clean_text(field.get(name_key))
                    if name is not None:
                        names.append(name)
                        break
    return names


def _extract_public_record_items(response: object) -> list[Mapping[str, Any]]:
    if not isinstance(response, Mapping):
        raise RetryableProcessingError(
            "lark-cli public record response has an invalid public record response shape"
        )
    for candidate in (response, response.get("data")):
        if not isinstance(candidate, Mapping):
            continue
        matrix_fields = candidate.get("fields")
        matrix_ids = candidate.get("record_id_list")
        matrix_rows = candidate.get("data")
        if (
            isinstance(matrix_fields, list)
            and all(isinstance(name, str) for name in matrix_fields)
            and isinstance(matrix_ids, list)
            and all(isinstance(record_id, str) for record_id in matrix_ids)
            and isinstance(matrix_rows, list)
        ):
            if len(matrix_ids) != len(matrix_rows):
                raise RetryableProcessingError(
                    "lark-cli public record response has mismatched matrix lengths"
                )
            records: list[Mapping[str, Any]] = []
            for record_id, row in zip(matrix_ids, matrix_rows):
                if not isinstance(row, list) or len(row) != len(matrix_fields):
                    raise RetryableProcessingError(
                        "lark-cli public record response has an invalid matrix row"
                    )
                records.append(
                    {
                        "record_id": record_id,
                        "fields": dict(zip(matrix_fields, row)),
                    }
                )
            return records
        for key in ("items", "records"):
            if key not in candidate:
                continue
            values = candidate.get(key)
            if isinstance(values, list):
                return [item for item in values if isinstance(item, Mapping)]
            raise RetryableProcessingError(
                "lark-cli public record response has an invalid public record response shape"
            )
    raise RetryableProcessingError(
        "lark-cli public record response has an invalid public record response shape"
    )


def _normalize_public_record_fields(fields: Mapping[str, Any]) -> dict[str, Any]:
    normalized = {
        field_name: fields[field_name]
        for field_name in _REQUIRED_PUBLIC_FIELDS
        if field_name in fields
    }
    for field_name in (_FIELD_STATUS, _FIELD_CONTENT_MODE):
        value = normalized.get(field_name)
        if isinstance(value, list) and len(value) == 1 and isinstance(value[0], str):
            normalized[field_name] = value[0]
    return normalized


def _extract_public_record_id(record: Mapping[str, Any]) -> str | None:
    for key in ("record_id", "recordId", "id"):
        record_id = _clean_text(record.get(key))
        if record_id is not None:
            return record_id
    return None


def _extract_page_token(response: object) -> str | None:
    candidates: list[Mapping[str, Any]] = []
    if isinstance(response, Mapping):
        candidates.append(response)
        data = response.get("data")
        if isinstance(data, Mapping):
            candidates.append(data)
    for candidate in candidates:
        for key in ("page_token", "pageToken", "next_page_token", "nextPageToken"):
            value = candidate.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def _has_more_pages(response: object) -> bool:
    candidates: list[Mapping[str, Any]] = []
    if isinstance(response, Mapping):
        candidates.append(response)
        data = response.get("data")
        if isinstance(data, Mapping):
            candidates.append(data)
    for candidate in candidates:
        for key in ("has_more", "hasMore"):
            value = candidate.get(key)
            if isinstance(value, bool):
                return value
    return _extract_page_token(response) is not None


def _extract_record(response: object) -> Mapping[str, Any] | None:
    if not isinstance(response, Mapping):
        return None
    record = response.get("record")
    if isinstance(record, Mapping):
        return record
    data = response.get("data")
    if isinstance(data, Mapping) and isinstance(data.get("record"), Mapping):
        return data["record"]
    return None


def _extract_attachment_content(response: object) -> bytes:
    if not isinstance(response, Mapping):
        raise RetryableProcessingError("lark-cli attachment download returned no payload")
    candidate: object = response.get("content")
    if candidate is None:
        data = response.get("data")
        if isinstance(data, Mapping):
            candidate = data.get("content")
    if isinstance(candidate, str):
        try:
            return base64.b64decode(candidate, validate=True)
        except ValueError as exc:
            raise RetryableProcessingError(
                "lark-cli attachment download returned invalid content"
            ) from exc
    raise RetryableProcessingError("lark-cli attachment download returned no content")


def _materialize_attachment_download(response: object, destination: Path) -> Path:
    metadata = _attachment_download_metadata(response)
    if metadata is not None:
        content_type = metadata.get("content_type")
        saved_path = metadata.get("saved_path")
        size_bytes = metadata.get("size_bytes")
        if (
            not isinstance(content_type, str)
            or not content_type.strip()
            or not isinstance(saved_path, str)
            or not saved_path.strip()
            or isinstance(size_bytes, bool)
            or not isinstance(size_bytes, int)
            or size_bytes < 0
        ):
            raise RetryableProcessingError(
                "lark-cli attachment download returned invalid metadata"
            )
        try:
            destination_matches = Path(saved_path).resolve() == destination.resolve()
            actual_size = destination.stat().st_size
        except OSError as exc:
            _cleanup_verified_saved_path(saved_path, destination)
            raise RetryableProcessingError(
                "lark-cli attachment download did not create a local file"
            ) from exc
        if not destination_matches or actual_size != size_bytes:
            _cleanup_verified_saved_path(saved_path, destination)
            raise RetryableProcessingError(
                "lark-cli attachment download did not create the requested file"
            )
        return destination

    content = _extract_attachment_content(response)
    try:
        destination.write_bytes(content)
    except OSError as exc:
        raise RetryableProcessingError(
            "lark-cli attachment download could not save the local file"
        ) from exc
    return destination


def _attachment_download_metadata(response: object) -> Mapping[str, object] | None:
    if not isinstance(response, Mapping):
        return None
    if all(key in response for key in ("content_type", "saved_path", "size_bytes")):
        return response
    data = response.get("data")
    if isinstance(data, Mapping) and all(
        key in data for key in ("content_type", "saved_path", "size_bytes")
    ):
        return data
    return None


def _cleanup_verified_saved_path(saved_path: str, destination: Path) -> None:
    """Remove only a verified regular file below the requested temp directory."""
    candidate = Path(saved_path)
    try:
        if candidate.is_symlink() or not candidate.is_file():
            return
        candidate.resolve().relative_to(destination.parent.resolve())
    except (OSError, ValueError):
        return
    try:
        candidate.unlink()
    except OSError:
        return


def _attachment_request_path(ref: AttachmentRef) -> str:
    file_token = _clean_text(ref.file_token)
    if file_token:
        return _ATTACHMENT_DOWNLOAD_PATH.format(file_token=file_token)
    download_url = _clean_text(ref.download_url)
    if download_url:
        parts = urlsplit(download_url)
        if parts.scheme and parts.netloc:
            return parts.path + (f"?{parts.query}" if parts.query else "")
        return download_url
    raise PermanentProcessingError("attachment reference is missing a download handle")


def _serialize_record_fields(record: KnowledgeRecord) -> dict[str, object]:
    fields: dict[str, object] = {_FIELD_STATUS: str(record.status)}
    scalar_fields = (
        (_FIELD_TITLE, record.title),
        (_FIELD_LINK, record.original_link),
        (_FIELD_EXCERPT, record.text_excerpt),
        (_FIELD_SOURCE, record.source),
        (_FIELD_NOTE, record.note),
        (_FIELD_CONTENT_HASH, record.content_hash),
        (_FIELD_CONTENT_TYPE, record.content_type),
    )
    for field_name, value in scalar_fields:
        if value is not None:
            fields[field_name] = value

    if record.allow_ai is not None:
        fields[_FIELD_ALLOW_AI] = record.allow_ai
    if record.public_visible is not None:
        fields[_FIELD_PUBLIC] = record.public_visible
    fields[_FIELD_BODY] = record.body_text
    fields[_FIELD_FILE_DRIVE_URL] = record.file_drive_url
    content_mode = _clean_text(record.content_mode)
    fields[_FIELD_CONTENT_MODE] = [content_mode] if content_mode is not None else None
    if record.captured_at is not None:
        fields[_FIELD_CAPTURED_AT] = _format_datetime(record.captured_at)
    if record.retry_count is not None:
        fields[_FIELD_RETRY_COUNT] = record.retry_count
    fields[_FIELD_RUN_ID] = record.run_id
    fields[_FIELD_ERROR] = record.error
    fields[_FIELD_RETRY_AFTER] = (
        _format_datetime(record.retry_after) if record.retry_after is not None else None
    )
    fields[_FIELD_LOCK_TIME] = (
        _format_datetime(record.lock_time) if record.lock_time is not None else None
    )
    if record.extracted_char_count is not None:
        fields[_FIELD_EXTRACTED_CHAR_COUNT] = record.extracted_char_count
    fields[_FIELD_ANALYZED_AT] = (
        _format_datetime(record.analyzed_at) if record.analyzed_at is not None else None
    )
    fields[_FIELD_SCHEMA_VERSION] = record.analysis_schema_version
    fields[_FIELD_SUMMARY] = record.summary_zh
    fields[_FIELD_LIMITATIONS] = record.limitations_zh
    fields[_FIELD_KEY_POINTS] = "\n".join(record.key_points_zh) if record.key_points_zh else None
    fields[_FIELD_TOPIC_TAGS] = "\n".join(record.topic_tags_zh) if record.topic_tags_zh else None
    fields[_FIELD_FOLLOW_UP] = "\n".join(record.follow_up_items_zh) if record.follow_up_items_zh else None
    attachment_refs = record.attachments or (
        (record.attachment,) if record.attachment is not None else ()
    )
    serialized_attachments = [
        _serialize_attachment(attachment)
        for attachment in attachment_refs
        if attachment.is_valid()
    ]
    if serialized_attachments:
        fields[_FIELD_ATTACHMENT] = serialized_attachments
    return fields


def _claim_snapshot_matches(
    *, current: KnowledgeRecord, expected: KnowledgeRecord
) -> bool:
    if current.id != expected.id:
        return False
    return (
        current.status == expected.status
        and current.run_id == expected.run_id
        and current.lock_time == expected.lock_time
        and current.retry_after == expected.retry_after
        and current.retry_count == expected.retry_count
    )


def _serialize_attachment(ref: AttachmentRef) -> dict[str, object]:
    payload: dict[str, object] = {}
    if ref.name is not None:
        payload["name"] = ref.name
    if ref.download_url is not None:
        payload["url"] = ref.download_url
    if ref.content_type is not None:
        payload["type"] = ref.content_type
    if ref.file_token is not None:
        payload["file_token"] = ref.file_token
    if ref.size is not None:
        payload["size"] = ref.size
    return payload


def _parse_attachment_item(item: object) -> AttachmentRef | None:
    if not isinstance(item, Mapping):
        return None
    attachment = AttachmentRef(
        name=_clean_text(item.get("name") or item.get("file_name")),
        download_url=_clean_text(item.get("url") or item.get("download_url")),
        content_type=_clean_text(item.get("type") or item.get("content_type")),
        file_token=_clean_text(item.get("file_token")),
        size=_parse_int(item.get("size")),
    )
    return attachment if attachment.is_valid() else None


def _parse_attachments(value: object) -> tuple[AttachmentRef, ...]:
    if isinstance(value, Mapping):
        items = (value,)
    elif isinstance(value, list):
        items = value
    else:
        return ()
    attachments: list[AttachmentRef] = []
    for item in items:
        attachment = _parse_attachment_item(item)
        if attachment is not None:
            attachments.append(attachment)
    return tuple(attachments)


def _parse_string_list(value: object) -> tuple[str, ...]:
    if isinstance(value, str):
        return tuple(line.strip() for line in value.splitlines() if line.strip())
    if not isinstance(value, list):
        return ()
    strings: list[str] = []
    for item in value:
        cleaned = _clean_text(item)
        if cleaned is not None:
            strings.append(cleaned)
    return tuple(strings)


def _parse_optional_bool(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        if value == 1:
            return True
        if value == 0:
            return False
    if isinstance(value, str):
        normalized = value.strip().casefold()
        if normalized in {"true", "1", "yes", "y", "on"}:
            return True
        if normalized in {"false", "0", "no", "n", "off"}:
            return False
    return None


def _parse_content_mode(value: object) -> ContentMode | str | None:
    if isinstance(value, list):
        if len(value) != 1:
            return None
        value = value[0]
    mode_text = _clean_text(value)
    if mode_text is None:
        return None
    try:
        return ContentMode(mode_text)
    except ValueError:
        return mode_text


def _parse_int(value: object, default: int | None = None) -> int | None:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return default
    return default


def _parse_datetime(value: object) -> datetime | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(value / 1000, tz=UTC)
        except (OSError, OverflowError, ValueError):
            return None
    text = _clean_text(value)
    if text is None:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return None


def _format_datetime(value: datetime) -> int:
    if value.tzinfo is None or value.utcoffset() is None:
        normalized = value.replace(tzinfo=UTC)
    else:
        normalized = value.astimezone(UTC)
    return round(normalized.timestamp() * 1000)


def _captured_at_sort_key(record: KnowledgeRecord) -> float:
    if record.captured_at is None:
        return float("inf")
    value = record.captured_at
    if value.tzinfo is None or value.utcoffset() is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).timestamp()


def _clean_text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None
