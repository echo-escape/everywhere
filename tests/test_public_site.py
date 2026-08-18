from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import json

import pytest

from knowledge_worker.public_site import (
    PublicExportError,
    PublicKnowledgeSource,
    PublicSourceRecord,
    build_public_snapshot,
    serialize_snapshot,
)


PUBLIC_FIELDS = (
    "状态",
    "公开展示",
    "资料标题",
    "来源",
    "收集时间",
    "分析时间",
    "中文摘要",
    "关键观点",
    "主题标签",
    "待办/后续研究",
    "局限性说明",
    "原始链接",
    "内容保留模式",
    "正文",
    "文件云盘链接",
)


@dataclass
class FakePublicSource:
    records: list[PublicSourceRecord]
    fields: tuple[str, ...] = PUBLIC_FIELDS

    def public_field_names(self) -> tuple[str, ...]:
        return self.fields

    def iter_public_source_records(self):
        yield from self.records


def make_record(record_id: str = "rec-public", **overrides: object) -> PublicSourceRecord:
    fields: dict[str, object] = {
        "状态": "Completed",
        "公开展示": True,
        "资料标题": "  一个公开标题  ",
        "来源": "网页",
        "收集时间": "2026-08-18T16:00:00+08:00",
        "分析时间": "2026-08-18T15:30:00+08:00",
        "中文摘要": "  一段中文摘要  ",
        "关键观点": ["观点一"],
        "主题标签": ["主题"],
        "待办/后续研究": ["继续研究"],
        "局限性说明": "样本有限",
        "原始链接": "https://example.com/source",
        "内容保留模式": "summary_only",
        "正文": None,
        "文件云盘链接": None,
        "文本摘录": "必须被过滤的私密内容",
        "备注": "必须被过滤的备注",
        "运行 ID": "private-run-id",
    }
    fields.update(overrides)
    return PublicSourceRecord(record_id=record_id, fields=fields)


def test_public_source_protocol_is_read_only_and_source_record_is_immutable() -> None:
    source = FakePublicSource([make_record()])

    assert isinstance(source, PublicKnowledgeSource)
    assert source.public_field_names() == PUBLIC_FIELDS
    assert source.records[0].record_id == "rec-public"


def test_filters_only_exact_completed_and_true_public_records() -> None:
    source = FakePublicSource(
        [
            make_record("included"),
            make_record("false", **{"公开展示": False}),
            make_record("missing", **{"公开展示": None}),
            make_record("pending", **{"状态": "Pending"}),
            make_record("status-whitespace", **{"状态": " Completed"}),
            make_record("true-string", **{"公开展示": "true"}),
        ]
    )

    snapshot = build_public_snapshot(
        source, generated_at="2026-08-18T08:00:00Z"
    )

    assert len(snapshot.items) == 1
    assert snapshot.items[0].title == "一个公开标题"


def test_missing_public_field_schema_aborts_before_filtering() -> None:
    source = FakePublicSource([make_record()], fields=("状态", "资料标题"))

    with pytest.raises(PublicExportError, match="公开展示"):
        build_public_snapshot(source)


@pytest.mark.parametrize("missing_field", ["内容保留模式", "正文", "文件云盘链接"])
def test_missing_v2_public_field_schema_aborts_before_filtering(missing_field: str) -> None:
    fields = tuple(field for field in PUBLIC_FIELDS if field != missing_field)

    with pytest.raises(PublicExportError, match=missing_field):
        build_public_snapshot(FakePublicSource([make_record()], fields=fields))


def test_missing_required_public_fields_abort_the_whole_export() -> None:
    source = FakePublicSource([make_record(**{"中文摘要": "   "})])

    with pytest.raises(PublicExportError, match="中文摘要"):
        build_public_snapshot(source)


def test_analysis_time_falls_back_to_capture_time_and_normalizes_to_utc() -> None:
    source = FakePublicSource(
        [
            make_record(
                "fallback",
                **{"分析时间": None, "收集时间": "2026-08-18T16:00:00+08:00"},
            ),
            make_record(
                "analysis",
                **{
                    "分析时间": datetime(2026, 8, 18, 15, 30, tzinfo=UTC),
                    "收集时间": "2026-08-18T16:00:00+08:00",
                },
            ),
        ]
    )

    snapshot = build_public_snapshot(source, generated_at="2026-08-18T08:00:00Z")

    assert [item.published_at for item in snapshot.items] == [
        "2026-08-18T15:30:00Z",
        "2026-08-18T08:00:00Z",
    ]


def test_invalid_time_in_a_candidate_aborts_instead_of_silently_dropping_it() -> None:
    source = FakePublicSource(
        [make_record(**{"分析时间": "not-a-timestamp"})]
    )

    with pytest.raises(PublicExportError, match="分析时间"):
        build_public_snapshot(source)


def test_slug_is_stable_and_does_not_expose_record_id() -> None:
    snapshot = build_public_snapshot(
        FakePublicSource([make_record("rec-public")]),
        generated_at="2026-08-18T08:00:00Z",
    )
    payload = json.loads(serialize_snapshot(snapshot))

    assert payload["schema_version"] == 2
    assert snapshot.items[0].slug == "k-33d3deb7723c"
    assert "rec-public" not in json.dumps(payload, ensure_ascii=False)
    assert set(payload["items"][0]) == {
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


@pytest.mark.parametrize(
    ("mode", "body", "file_url"),
    [
        ("full_text", "完整正文", None),
        ("summary_only", None, None),
        ("file_link_only", None, "https://example.feishu.cn/file/box_1"),
    ],
)
def test_public_modes_serialize_exact_v2_contract(
    mode: str, body: str | None, file_url: str | None
) -> None:
    source = FakePublicSource(
        [
            make_record(
                **{
                    "内容保留模式": mode,
                    "正文": body,
                    "文件云盘链接": file_url,
                }
            )
        ]
    )

    snapshot = build_public_snapshot(source, generated_at="2026-08-18T08:00:00Z")
    item = snapshot.items[0]

    assert item.content_mode == mode
    assert item.body_text == body
    assert item.file_drive_url == file_url


@pytest.mark.parametrize(
    ("mode", "body", "file_url", "error_field"),
    [
        ("full_text", None, None, "正文"),
        ("full_text", "x" * 1501, None, "正文"),
        ("full_text", "正文", "https://example.feishu.cn/file/box_1", "文件云盘链接"),
        ("summary_only", "正文", None, "内容保留模式"),
        ("summary_only", None, "https://example.feishu.cn/file/box_1", "内容保留模式"),
        ("file_link_only", "正文", "https://example.feishu.cn/file/box_1", "正文"),
        ("file_link_only", None, None, "文件云盘链接"),
        ("file_link_only", None, "http://example.feishu.cn/file/box_1", "文件云盘链接"),
        ("file_link_only", None, "https://evil.example/file/box_1", "文件云盘链接"),
        ("file_link_only", None, "https://example.feishu.cn/share/box_1", "文件云盘链接"),
        ("unknown_mode", None, None, "内容保留模式"),
    ],
)
def test_invalid_public_content_combinations_abort_export(
    mode: str, body: str | None, file_url: str | None, error_field: str
) -> None:
    source = FakePublicSource(
        [
            make_record(
                **{
                    "内容保留模式": mode,
                    "正文": body,
                    "文件云盘链接": file_url,
                }
            )
        ]
    )

    with pytest.raises(PublicExportError, match=error_field):
        build_public_snapshot(source)


@pytest.mark.parametrize(
    "host",
    ["feishu.cn", "sub.feishu.cn", "larksuite.com", "sub.larksuite.com", "doubao.com", "sub.doubao.com"],
)
def test_file_link_only_accepts_allowed_drive_domains(host: str) -> None:
    source = FakePublicSource(
        [
            make_record(
                **{
                    "内容保留模式": "file_link_only",
                    "正文": None,
                    "文件云盘链接": f"https://{host}/file/box_1",
                }
            )
        ]
    )

    item = build_public_snapshot(source).items[0]

    assert item.file_drive_url == f"https://{host}/file/box_1"


def test_serialized_v2_item_never_contains_raw_private_fields() -> None:
    source = FakePublicSource(
        [
            make_record(
                **{
                    "附件": [{"file_token": "raw-attachment-token"}],
                    "文件 token": "raw-file-token",
                    "临时 URL": "https://tmp.example/private-token",
                    "错误信息": "private-processing-error",
                }
            )
        ]
    )

    serialized = serialize_snapshot(build_public_snapshot(source))

    assert "raw-attachment-token" not in serialized
    assert "raw-file-token" not in serialized
    assert "tmp.example" not in serialized
    assert "private-processing-error" not in serialized
    assert "必须被过滤的私密内容" not in serialized


def test_hash_slug_collision_aborts_the_export(monkeypatch: pytest.MonkeyPatch) -> None:
    import knowledge_worker.public_site as public_site

    monkeypatch.setattr(public_site, "_slug_for_record_id", lambda _: "k-collision")

    source = FakePublicSource([make_record("first"), make_record("second")])

    with pytest.raises(PublicExportError, match="slug"):
        build_public_snapshot(source)


def test_only_http_and_https_original_urls_are_kept_and_invalid_urls_warn() -> None:
    source = FakePublicSource(
        [
            make_record("http", **{"原始链接": "http://example.com/source"}),
            make_record("https", **{"原始链接": "https://example.com/source"}),
            make_record("ftp", **{"原始链接": "ftp://example.com/source"}),
            make_record("javascript", **{"原始链接": "javascript:alert(1)"}),
            make_record("empty", **{"原始链接": "   "}),
        ]
    )

    snapshot = build_public_snapshot(source)

    urls = [item.original_url for item in snapshot.items]
    assert sorted(url for url in urls if url is not None) == [
        "http://example.com/source",
        "https://example.com/source",
    ]
    assert sum(url is None for url in urls) == 3
    assert snapshot.warnings
    assert "ftp://" not in serialize_snapshot(snapshot)
    assert "javascript:" not in serialize_snapshot(snapshot)


def test_content_hash_is_deterministic_and_ignores_generated_at() -> None:
    source = FakePublicSource([make_record()])
    first = build_public_snapshot(source, generated_at="2026-08-18T08:00:00Z")
    second = build_public_snapshot(source, generated_at="2026-08-19T08:00:00Z")

    assert first.generated_at == "2026-08-18T08:00:00Z"
    assert second.generated_at == "2026-08-19T08:00:00Z"
    assert first.content_hash.startswith("sha256:")
    assert first.content_hash == second.content_hash
    assert serialize_snapshot(first) != serialize_snapshot(second)


def test_snapshot_serialization_is_sorted_stable_json() -> None:
    snapshot = build_public_snapshot(
        FakePublicSource([make_record()]), generated_at="2026-08-18T08:00:00Z"
    )

    serialized = serialize_snapshot(snapshot)

    assert serialized == serialize_snapshot(snapshot)
    assert serialized.startswith('{"content_hash":"sha256:')
    assert "\n" not in serialized
