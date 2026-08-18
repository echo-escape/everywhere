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


_SCHEMA_VERSION: Final = 1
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
    if _PUBLIC_FIELD not in field_names:
        raise PublicExportError(f"public field schema is missing {_PUBLIC_FIELD}")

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
        if fields.get(_STATUS_FIELD) != "Completed" or fields.get(_PUBLIC_FIELD) is not True:
            continue

        slug = _slug_for_record_id(source_record.record_id)
        if slug in seen_slugs:
            raise PublicExportError(f"duplicate public detail-page slug: {slug}")
        seen_slugs.add(slug)

        title = _required_text(fields.get(_TITLE_FIELD), _TITLE_FIELD, slug)
        summary = _required_text(fields.get(_SUMMARY_FIELD), _SUMMARY_FIELD, slug)
        published_at = _select_published_at(fields, slug)
        original_url, had_invalid_url = _public_url(fields.get(_ORIGINAL_URL_FIELD))
        if had_invalid_url:
            invalid_url_count += 1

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
    payload = {
        "schema_version": snapshot.schema_version,
        "generated_at": snapshot.generated_at,
        "content_hash": snapshot.content_hash,
        "items": [_item_payload(item) for item in snapshot.items],
    }
    if set(payload) != {"schema_version", "generated_at", "content_hash", "items"}:
        raise PublicExportError("snapshot serialization contains unknown top-level fields")
    if any(set(item) != _PUBLIC_ITEM_KEYS for item in payload["items"]):
        raise PublicExportError("snapshot serialization contains unknown item fields")
    return _canonical_json(payload)


def _item_payload(item: PublicKnowledgeItem) -> dict[str, object]:
    return {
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
    }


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
