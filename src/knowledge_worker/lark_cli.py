"""Provisional Lark CLI repository adapter for the knowledge worker."""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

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
_TRANSPORT_ERROR_HINTS = (
    "eof",
    "timeout",
    "timed out",
    "connection reset",
    "connection refused",
    "network",
)
_CLI_RETRY_DELAYS_SECONDS = (0.25, 1.0)

_MARKDOWN_HTTP_LINK = re.compile(
    r"^\[[^\]]*\]\((https?://[^\s)]+)\)$",
    re.IGNORECASE,
)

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
        original_link=_parse_link(fields.get(_FIELD_LINK)),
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
        sleeper: Callable[[float], None] | None = None,
    ) -> None:
        self._app_id = app_id.strip()
        self._app_token = app_token.strip()
        self._table_id = table_id.strip()
        self._runner = runner or _default_runner
        self._sleeper = sleeper or time.sleep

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
        records: list[KnowledgeRecord] = []
        offset = 0
        seen_offsets: set[int] = set()

        while len(records) < limit and offset not in seen_offsets:
            seen_offsets.add(offset)
            response = self._invoke_typed_base(
                "+record-list",
                "--format", "json",
                "--limit", str(limit),
                "--offset", str(offset),
                "--as", "user",
            )
            page_records = _extract_public_record_items(response)
            for item in page_records:
                record = parse_record(_normalize_typed_record_item(item))
                if record.status in allowed_statuses:
                    records.append(record)
            if not _has_more_pages(response):
                break
            if not page_records:
                raise RetryableProcessingError(
                    "lark-cli record response has_more without records"
                )
            offset += len(page_records)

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
        response = self._invoke_typed_base(
            "+record-get",
            "--record-id", record_id,
            "--format", "json",
            "--as", "user",
        )
        items = _extract_typed_record_items(response)
        return parse_record(_normalize_typed_record_item(items[0])) if items else None

    def update(
        self, record_id: str, fields: Mapping[str, object]
    ) -> KnowledgeRecord | None:
        typed_fields = _serialize_typed_update_fields(fields)
        response = self._invoke_typed_base(
            "+record-upsert",
            "--record-id", record_id,
            "--json", json.dumps(typed_fields, ensure_ascii=False, separators=(",", ":")),
            "--format", "json",
            "--as", "user",
        )
        if _is_typed_update_summary(response):
            refreshed = self.get(record_id)
            expected_run_id = fields.get(_FIELD_RUN_ID)
            if refreshed is not None and expected_run_id and refreshed.run_id != expected_run_id:
                for _ in range(3):
                    self._sleeper(0.5)
                    refreshed = self.get(record_id)
                    if refreshed is not None and refreshed.run_id == expected_run_id:
                        break
            return refreshed
        items = _extract_typed_record_items(response)
        return parse_record(_normalize_typed_record_item(items[0])) if items else None

    def download_attachment(
        self, record_id: str, ref: AttachmentRef, destination: Path
    ) -> Path:
        file_token = _clean_text(ref.file_token)
        if not file_token:
            raise PermanentProcessingError(
                "attachment reference is missing a Base file token"
            )
        args = [
            "base",
            "+record-download-attachment",
            "--base-token",
            self._app_id,
            "--table-id",
            self._table_id,
            "--record-id",
            record_id,
            "--file-token",
            file_token,
            "--output",
            str(destination),
            "--overwrite",
            "--as",
            "user",
            "--format",
            "json",
        ]
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            response = self._run_with_cli_retry(
                args, {"LARK_APP_TOKEN": self._app_token}, None
            )
            del response
            if not destination.is_file():
                raise RetryableProcessingError(
                    "lark-cli attachment download did not create a local file"
                )
            return destination
        except (PermanentProcessingError, RetryableProcessingError):
            destination.unlink(missing_ok=True)
            raise
        except Exception as exc:
            destination.unlink(missing_ok=True)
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
        return self._run_with_cli_retry(
            args, {"LARK_APP_TOKEN": self._app_token}, None
        )

    def _run_with_cli_retry(
        self,
        args: list[str],
        env: dict[str, str],
        payload: dict[str, object] | None,
    ) -> object:
        for attempt in range(len(_CLI_RETRY_DELAYS_SECONDS) + 1):
            try:
                return self._runner(args, env, payload)
            except Exception as exc:
                classified = self._classify_cli_failure(exc)
                if not isinstance(classified, RetryableProcessingError):
                    raise classified from None
                if attempt == len(_CLI_RETRY_DELAYS_SECONDS):
                    raise classified from None
                self._sleeper(_CLI_RETRY_DELAYS_SECONDS[attempt])
        raise AssertionError("CLI retry loop returned without a result")

    def _classify_cli_failure(self, exc: Exception) -> Exception:
        message = str(exc).casefold()
        if any(hint in message for hint in _MISSING_OR_INVALID_SOURCE_HINTS):
            return PermanentProcessingError("lark-cli reported a missing or invalid source")
        if any(hint in message for hint in _TRANSPORT_ERROR_HINTS):
            return RetryableProcessingError("lark-cli transport failure")
        return RetryableProcessingError("lark-cli command failed")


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


def _extract_typed_record_items(response: object) -> list[Mapping[str, Any]]:
    """Decode one typed record response, including the CLI's raw matrix form."""
    if isinstance(response, Mapping):
        record = response.get("record")
        if isinstance(record, Mapping):
            return [record]
        data = response.get("data")
        if isinstance(data, Mapping):
            record = data.get("record")
            if isinstance(record, Mapping):
                return [record]
    return _extract_public_record_items(response)


def _is_typed_update_summary(response: object) -> bool:
    if not isinstance(response, Mapping):
        return False
    data = response.get("data")
    return isinstance(data, Mapping) and data.get("updated") is True


def _normalize_typed_record_item(item: Mapping[str, Any]) -> Mapping[str, Any]:
    fields = item.get("fields")
    if not isinstance(fields, Mapping):
        return item
    normalized = dict(fields)
    for field_name in (_FIELD_STATUS, _FIELD_CONTENT_MODE):
        value = normalized.get(field_name)
        if isinstance(value, list) and len(value) == 1:
            normalized[field_name] = value[0]
    return {**item, "fields": normalized}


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
    return fields


def _serialize_typed_update_fields(fields: Mapping[str, object]) -> dict[str, object]:
    """Convert domain fields to typed Base CellValues without touching attachments."""
    typed: dict[str, object] = {}
    datetime_fields = {
        _FIELD_CAPTURED_AT,
        _FIELD_RETRY_AFTER,
        _FIELD_LOCK_TIME,
        _FIELD_ANALYZED_AT,
    }
    for field_name, value in fields.items():
        if field_name == _FIELD_ATTACHMENT:
            continue
        if field_name == _FIELD_STATUS and isinstance(value, str):
            typed[field_name] = [value]
        elif field_name in datetime_fields and isinstance(value, (int, float)):
            typed[field_name] = datetime.fromtimestamp(value / 1000, tz=UTC).strftime(
                "%Y-%m-%d %H:%M"
            )
        else:
            typed[field_name] = value
    return typed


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


def _parse_link(value: object) -> str | None:
    link = _clean_text(value)
    if link is None:
        return None
    match = _MARKDOWN_HTTP_LINK.fullmatch(link)
    return match.group(1) if match is not None else link
