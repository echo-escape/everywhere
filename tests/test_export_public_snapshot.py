from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import json

import pytest

from knowledge_worker.export_public_snapshot import export_snapshot
from knowledge_worker.public_site import PublicSourceRecord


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

    def public_field_names(self) -> tuple[str, ...]:
        return PUBLIC_FIELDS

    def iter_public_source_records(self):
        yield from self.records


def make_record(record_id: str = "rec-public", *, title: str = "公开标题") -> PublicSourceRecord:
    return PublicSourceRecord(
        record_id=record_id,
        fields={
            "状态": "Completed",
            "公开展示": True,
            "资料标题": title,
            "来源": "测试来源",
            "收集时间": "2026-08-18T16:00:00+08:00",
            "分析时间": "2026-08-18T15:30:00+08:00",
            "中文摘要": "公开摘要",
            "关键观点": ["观点"],
            "主题标签": ["标签"],
            "待办/后续研究": ["后续"],
            "局限性说明": "有限",
            "原始链接": "https://example.com",
            "内容保留模式": "summary_only",
            "正文": None,
            "文件云盘链接": None,
        },
    )


def test_export_snapshot_writes_only_approved_public_contract(tmp_path: Path) -> None:
    output = tmp_path / "data" / "public-snapshot.json"

    changed = export_snapshot(
        FakePublicSource([make_record()]),
        output,
        generated_at="2026-08-18T08:00:00Z",
    )

    assert changed is True
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["generated_at"] == "2026-08-18T08:00:00Z"
    assert payload["schema_version"] == 2
    assert len(payload["items"]) == 1
    assert payload["items"][0]["content_mode"] == "summary_only"
    assert payload["items"][0]["body_text"] is None
    assert payload["items"][0]["file_drive_url"] is None
    assert "文本摘录" not in output.read_text(encoding="utf-8")
    assert "备注" not in output.read_text(encoding="utf-8")


def test_export_snapshot_does_not_rewrite_when_content_hash_is_unchanged(tmp_path: Path) -> None:
    output = tmp_path / "public-snapshot.json"
    source = FakePublicSource([make_record()])
    export_snapshot(source, output, generated_at="2026-08-18T08:00:00Z")
    original = output.read_text(encoding="utf-8")

    changed = export_snapshot(source, output, generated_at="2026-08-19T08:00:00Z")

    assert changed is False
    assert output.read_text(encoding="utf-8") == original


def test_export_snapshot_replaces_file_when_public_content_changes(tmp_path: Path) -> None:
    output = tmp_path / "public-snapshot.json"
    export_snapshot(
        FakePublicSource([make_record(title="旧标题")]),
        output,
        generated_at="2026-08-18T08:00:00Z",
    )

    changed = export_snapshot(
        FakePublicSource([make_record(title="新标题")]),
        output,
        generated_at="2026-08-18T09:00:00Z",
    )

    assert changed is True
    assert "新标题" in output.read_text(encoding="utf-8")


def test_export_snapshot_rejects_directory_output(tmp_path: Path) -> None:
    output = tmp_path / "snapshot-dir"
    output.mkdir()

    with pytest.raises(ValueError, match="output path"):
        export_snapshot(FakePublicSource([make_record()]), output)
