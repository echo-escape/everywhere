"""Public knowledge contracts and deterministic snapshot construction."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
import hashlib
import json
from types import MappingProxyType
from typing import Final
from urllib.parse import urlsplit

from .ports import PublicKnowledgeSource


_SCHEMA_VERSION: Final = 2
_STATUS_FIELD: Final = "状态"
_PUBLIC_FIELD: Final = "公开展示"
_TITLE_FIELD: Final = "资料标题"
_SOURCE_FIELD: Final = "来源"
_CAPTURED_AT_FIELD: Final = "收集时间"
_ANALYZED_AT_FIELD: Final = "分析时间"
_SUMMARY_FIELD: Final = "中文摘要"
_KEY_POINTS_FIELD: Final = "关键观点"
_TOPIC_TAGS_FIELD: Final = "主题标签"
_FOLLOW_UP_FIELD: Final = "待办/后续研究"
_LIMITATIONS_FIELD: Final = "局限性说明"
_ORIGINAL_URL_FIELD: Final = "原始链接"
_BODY_FIELD: Final = "正文"
_FILE_DRIVE_URL_FIELD: Final = "文件云盘链接"
_CONTENT_MODE_FIELD: Final = "内容保留模式"
_FULL_TEXT_MODE: Final = "full_text"
_SUMMARY_ONLY_MODE: Final = "summary_only"
_FILE_LINK_ONLY_MODE: Final = "file_link_only"
_ALLOWED_DRIVE_DOMAINS: Final = ("feishu.cn", "larksuite.com", "doubao.com")
_FULL_TEXT_LIMIT: Final = 1500

_REQUIRED_PUBLIC_FIELDS: Final = (
    _STATUS_FIELD,
    _PUBLIC_FIELD,
    _TITLE_FIELD,
    _SOURCE_FIELD,
    _CAPTURED_AT_FIELD,
    _ANALYZED_AT_FIELD,
    _SUMMARY_FIELD,
    _KEY_POINTS_FIELD,
    _TOPIC_TAGS_FIELD,
    _FOLLOW_UP_FIELD,
    _LIMITATIONS_FIELD,
    _ORIGINAL_URL_FIELD,
    _BODY_FIELD,
    _FILE_DRIVE_URL_FIELD,
    _CONTENT_MODE_FIELD,
)
_PUBLIC_SNAPSHOT_KEYS: Final = frozenset(
    {"schema_version", "generated_at", "content_hash", "items"}
)

_PUBLIC_ITEM_KEYS: Final = frozenset(
    {
        "slug",
        "title",
        "source",
        "published_at",
        "summary_zh",
        "key_points_zh",
        "topic_tags_zh",
        "follow_up_items_zh",
        "limitations_zh",
        "original_url",
        "body_text",
        "file_drive_url",
        "content_mode",
    }
)


class PublicExportError(ValueError):
    """Raised when a complete public snapshot cannot be safely constructed."""


@dataclass(frozen=True, slots=True)
class PublicSourceRecord:
    """Raw, adapter-neutral record input for the public exporter."""

    record_id: str
    fields: Mapping[str, object]

    def __post_init__(self) -> None:
        if not isinstance(self.record_id, str) or not self.record_id.strip():
            raise ValueError("record_id must be a non-empty string")
        if not isinstance(self.fields, Mapping):
            raise TypeError("fields must be a mapping")
        object.__setattr__(self, "fields", MappingProxyType(dict(self.fields)))


@dataclass(frozen=True, slots=True)
class PublicKnowledgeItem:
    """The only per-record data allowed into a public snapshot."""

    slug: str
    title: str
    source: str | None
    published_at: str
    summary_zh: str
    key_points_zh: tuple[str, ...] = field(default_factory=tuple)
    topic_tags_zh: tuple[str, ...] = field(default_factory=tuple)
    follow_up_items_zh: tuple[str, ...] = field(default_factory=tuple)
    limitations_zh: str | None = None
    original_url: str | None = None
    body_text: str | None = None
    file_drive_url: str | None = None
    content_mode: str = _SUMMARY_ONLY_MODE

    def __post_init__(self) -> None:
        for field_name in (
            "key_points_zh",
            "topic_tags_zh",
            "follow_up_items_zh",
        ):
            values = tuple(getattr(self, field_name))
            object.__setattr__(self, field_name, values)


@dataclass(frozen=True, slots=True)
class PublicSnapshot:
    """Versioned public data plus non-public diagnostics for the current run."""

    schema_version: int
    generated_at: str
    content_hash: str
    items: tuple[PublicKnowledgeItem, ...] = field(default_factory=tuple)
    warnings: tuple[str, ...] = field(default_factory=tuple, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "items", tuple(self.items))
        object.__setattr__(self, "warnings", tuple(self.warnings))


def build_public_snapshot(
    source: PublicKnowledgeSource,
    *,
    generated_at: datetime | str | None = None,
) -> PublicSnapshot:
    """Filter and map source records into a deterministic public snapshot.

    The protocol is imported from ``ports`` as a read-only boundary; it does not
    depend on the concrete Base or Lark adapter.
    """
    try:
        field_names = tuple(source.public_field_names())
    except AttributeError as exc:
        raise PublicExportError("public source does not expose its field schema") from exc
    missing_fields = [field for field in _REQUIRED_PUBLIC_FIELDS if field not in field_names]
    if missing_fields:
        raise PublicExportError(f"public field schema is missing {missing_fields[0]}")

    try:
        records: Iterable[PublicSourceRecord] = source.iter_public_source_records()
    except AttributeError as exc:
        raise PublicExportError("public source does not expose record iteration") from exc

    items: list[PublicKnowledgeItem] = []
    warnings: list[str] = []
    seen_slugs: set[str] = set()
    invalid_url_count = 0

    for source_record in records:
        if not isinstance(source_record, PublicSourceRecord):
            raise PublicExportError("public source yielded an invalid record")
        fields = source_record.fields
        slug = _slug_for_record_id(source_record.record_id)
        if any(
            not isinstance(field_name, str) or field_name not in _REQUIRED_PUBLIC_FIELDS
            for field_name in fields
        ):
            raise PublicExportError(f"public record {slug} contains unapproved fields")
        if fields.get(_STATUS_FIELD) != "Completed" or fields.get(_PUBLIC_FIELD) is not True:
            continue

        if slug in seen_slugs:
            raise PublicExportError(f"duplicate public detail-page slug: {slug}")
        seen_slugs.add(slug)

        title = _required_text(fields.get(_TITLE_FIELD), _TITLE_FIELD, slug)
        summary = _required_text(fields.get(_SUMMARY_FIELD), _SUMMARY_FIELD, slug)
        published_at = _select_published_at(fields, slug)
        original_url, had_invalid_url = _public_url(fields.get(_ORIGINAL_URL_FIELD))
        if had_invalid_url:
            invalid_url_count += 1
        content_mode, body_text, file_drive_url = _public_content(fields, slug)

        items.append(
            PublicKnowledgeItem(
                slug=slug,
                title=title,
                source=_optional_text(fields.get(_SOURCE_FIELD)),
                published_at=published_at,
                summary_zh=summary,
                key_points_zh=_public_string_list(fields.get(_KEY_POINTS_FIELD)),
                topic_tags_zh=_public_string_list(fields.get(_TOPIC_TAGS_FIELD)),
                follow_up_items_zh=_public_string_list(fields.get(_FOLLOW_UP_FIELD)),
                limitations_zh=_optional_text(fields.get(_LIMITATIONS_FIELD)),
                original_url=original_url,
                body_text=body_text,
                file_drive_url=file_drive_url,
                content_mode=content_mode,
            )
        )

    if invalid_url_count:
        warnings.append(
            f"omitted {invalid_url_count} invalid original_url value(s); only http and https URLs are public"
        )

    items.sort(key=lambda item: (-_timestamp(item.published_at), item.slug))
    normalized_generated_at = _normalize_datetime(
        generated_at if generated_at is not None else datetime.now(UTC),
        "generated_at",
    )
    hash_payload = {"schema_version": _SCHEMA_VERSION, "items": [_item_payload(item) for item in items]}
    canonical = _canonical_json(hash_payload)
    content_hash = f"sha256:{hashlib.sha256(canonical.encode('utf-8')).hexdigest()}"
    return PublicSnapshot(
        schema_version=_SCHEMA_VERSION,
        generated_at=normalized_generated_at,
        content_hash=content_hash,
        items=tuple(items),
        warnings=tuple(warnings),
    )


def serialize_snapshot(snapshot: PublicSnapshot) -> str:
    """Serialize only the versioned public snapshot schema as stable JSON."""
    if not isinstance(snapshot, PublicSnapshot):
        raise PublicExportError("snapshot is not a public snapshot")
    if snapshot.schema_version != _SCHEMA_VERSION:
        raise PublicExportError("snapshot has unsupported schema version")
    payload = {
        "schema_version": snapshot.schema_version,
        "generated_at": snapshot.generated_at,
        "content_hash": snapshot.content_hash,
        "items": [_item_payload(item) for item in snapshot.items],
    }
    validate_public_snapshot_payload(payload)
    return _canonical_json(payload)


def _item_payload(item: PublicKnowledgeItem) -> dict[str, object]:
    if not isinstance(item, PublicKnowledgeItem):
        raise PublicExportError("snapshot contains an invalid public item")
    payload = {
        "slug": item.slug,
        "title": item.title,
        "source": item.source,
        "published_at": item.published_at,
        "summary_zh": item.summary_zh,
        "key_points_zh": list(item.key_points_zh),
        "topic_tags_zh": list(item.topic_tags_zh),
        "follow_up_items_zh": list(item.follow_up_items_zh),
        "limitations_zh": item.limitations_zh,
        "original_url": item.original_url,
        "body_text": item.body_text,
        "file_drive_url": item.file_drive_url,
        "content_mode": item.content_mode,
    }
    _validate_public_item_payload(payload)
    return payload


def validate_public_snapshot_payload(payload: object) -> None:
    """Validate the exact public schema at a JSON/publish boundary."""
    if not isinstance(payload, Mapping) or set(payload) != _PUBLIC_SNAPSHOT_KEYS:
        raise PublicExportError("snapshot payload has invalid root fields")
    if payload.get("schema_version") != _SCHEMA_VERSION:
        raise PublicExportError("snapshot payload has unsupported schema version")
    generated_at = payload.get("generated_at")
    if not isinstance(generated_at, str):
        raise PublicExportError("snapshot payload has invalid generated_at")
    try:
        _normalize_datetime(generated_at, "generated_at")
    except PublicExportError as exc:
        raise PublicExportError("snapshot payload has invalid generated_at") from exc
    content_hash = payload.get("content_hash")
    if not isinstance(content_hash, str) or not content_hash.strip():
        raise PublicExportError("snapshot payload has invalid content_hash")
    items = payload.get("items")
    if not isinstance(items, list):
        raise PublicExportError("snapshot payload has invalid items")
    for item in items:
        _validate_public_item_payload(item)


def _validate_public_item_payload(item: object) -> None:
    if not isinstance(item, Mapping) or set(item) != _PUBLIC_ITEM_KEYS:
        raise PublicExportError("snapshot item has invalid fields")

    slug = item.get("slug")
    if not isinstance(slug, str) or not slug.strip():
        raise PublicExportError("snapshot item has invalid slug")
    for field_name in ("title", "summary_zh"):
        value = item.get(field_name)
        if not isinstance(value, str) or not value.strip():
            raise PublicExportError(f"snapshot item has invalid {field_name}")
    published_at = item.get("published_at")
    if not isinstance(published_at, str):
        raise PublicExportError("snapshot item has invalid published_at")
    try:
        _normalize_datetime(published_at, "published_at")
    except PublicExportError as exc:
        raise PublicExportError("snapshot item has invalid published_at") from exc

    for field_name in ("source", "limitations_zh", "original_url"):
        value = item.get(field_name)
        if value is not None and not isinstance(value, str):
            raise PublicExportError(f"snapshot item has invalid {field_name}")
    for field_name in ("key_points_zh", "topic_tags_zh", "follow_up_items_zh"):
        value = item.get(field_name)
        if not isinstance(value, list) or any(not isinstance(entry, str) for entry in value):
            raise PublicExportError(f"snapshot item has invalid {field_name}")

    original_url = item.get("original_url")
    if original_url is not None and _public_url(original_url)[1]:
        raise PublicExportError("snapshot item has invalid original_url")
    _validate_public_content_values(
        item.get("content_mode"),
        item.get("body_text"),
        item.get("file_drive_url"),
        slug,
    )


def _canonical_json(payload: Mapping[str, object]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _slug_for_record_id(record_id: str) -> str:
    digest = hashlib.sha256(record_id.encode("utf-8")).hexdigest()
    return f"k-{digest[:12]}"


def _required_text(value: object, field_name: str, slug: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PublicExportError(f"public record {slug} has invalid required field {field_name}")
    return value.strip()


def _optional_text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def _public_string_list(value: object) -> tuple[str, ...]:
    if isinstance(value, str):
        return tuple(line.strip() for line in value.splitlines() if line.strip())
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(item.strip() for item in value if isinstance(item, str) and item.strip())


def _select_published_at(fields: Mapping[str, object], slug: str) -> str:
    analyzed = _parse_datetime_value(fields.get(_ANALYZED_AT_FIELD), _ANALYZED_AT_FIELD, slug)
    captured = _parse_datetime_value(fields.get(_CAPTURED_AT_FIELD), _CAPTURED_AT_FIELD, slug)
    if analyzed is not None:
        return analyzed
    if captured is not None:
        return captured
    raise PublicExportError(
        f"public record {slug} must have a valid {_ANALYZED_AT_FIELD} or {_CAPTURED_AT_FIELD}"
    )


def _parse_datetime_value(value: object, field_name: str, slug: str) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            parsed = datetime.fromtimestamp(value / 1000, tz=UTC)
        elif isinstance(value, datetime):
            parsed = value
        elif isinstance(value, str):
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        else:
            raise ValueError
        return _normalize_datetime(parsed, field_name)
    except (OverflowError, OSError, TypeError, ValueError) as exc:
        raise PublicExportError(f"public record {slug} has invalid {field_name}") from exc


def _normalize_datetime(value: datetime | str, field_name: str) -> str:
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            parsed = parsed.replace(tzinfo=UTC)
        else:
            parsed = parsed.astimezone(UTC)
        return parsed.isoformat().replace("+00:00", "Z")
    except (TypeError, ValueError) as exc:
        raise PublicExportError(f"invalid {field_name}") from exc


def _timestamp(value: str) -> float:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.timestamp()


def _public_url(value: object) -> tuple[str | None, bool]:
    url = _optional_text(value)
    if url is None:
        return None, False
    parsed = urlsplit(url)
    if parsed.scheme.lower() in {"http", "https"} and parsed.netloc:
        return url, False
    return None, True


def _public_content(
    fields: Mapping[str, object], slug: str
) -> tuple[str, str | None, str | None]:
    return _validate_public_content_values(
        fields.get(_CONTENT_MODE_FIELD),
        fields.get(_BODY_FIELD),
        fields.get(_FILE_DRIVE_URL_FIELD),
        slug,
    )


def _validate_public_content_values(
    mode: object,
    body: object,
    file_url: object,
    slug: str,
) -> tuple[str, str | None, str | None]:
    if not isinstance(mode, str) or mode not in (
        _FULL_TEXT_MODE,
        _SUMMARY_ONLY_MODE,
        _FILE_LINK_ONLY_MODE,
    ):
        raise PublicExportError(f"public item has invalid {_CONTENT_MODE_FIELD}")

    if mode == _FULL_TEXT_MODE:
        if not isinstance(body, str) or not body.strip() or len(body) > _FULL_TEXT_LIMIT:
            raise PublicExportError(f"public item has invalid {_BODY_FIELD}")
        if file_url is not None:
            raise PublicExportError(
                f"public item has invalid {_FILE_DRIVE_URL_FIELD} for {_CONTENT_MODE_FIELD}"
            )
        return mode, body, None

    if mode == _SUMMARY_ONLY_MODE:
        if body is not None or file_url is not None:
            raise PublicExportError(
                f"public item has invalid content fields for {_CONTENT_MODE_FIELD}"
            )
        return mode, None, None

    if body is not None:
        raise PublicExportError(
            f"public item has invalid {_BODY_FIELD} for {_CONTENT_MODE_FIELD}"
        )
    if not _is_safe_drive_url(file_url):
        raise PublicExportError(f"public item has invalid {_FILE_DRIVE_URL_FIELD}")
    if not isinstance(file_url, str):
        raise PublicExportError(f"public item has invalid {_FILE_DRIVE_URL_FIELD}")
    return mode, None, file_url


def _is_safe_drive_url(value: object) -> bool:
    if not isinstance(value, str) or not value:
        return False
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        return False
    hostname = parsed.hostname
    if (
        parsed.scheme.lower() != "https"
        or hostname is None
        or parsed.username is not None
        or parsed.password is not None
        or port is not None
        or not parsed.path.startswith("/file/")
    ):
        return False
    hostname = hostname.lower()
    return any(
        hostname == domain or hostname.endswith(f".{domain}")
        for domain in _ALLOWED_DRIVE_DOMAINS
    )
