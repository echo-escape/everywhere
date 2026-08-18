from __future__ import annotations

import json
import subprocess
from pathlib import Path

from knowledge_worker.public_site import PublicSourceRecord, build_public_snapshot
from knowledge_worker.site_publisher import BUILD_COMMAND, DEPLOY_COMMAND, SitePublisher, SiteStateStore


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


class FakePublicBase:
    def __init__(self, records: list[PublicSourceRecord]) -> None:
        self.records = records
        self.schema_reads = 0
        self.record_reads = 0

    def public_field_names(self) -> tuple[str, ...]:
        self.schema_reads += 1
        return PUBLIC_FIELDS

    def iter_public_source_records(self):
        self.record_reads += 1
        yield from self.records


def _record(record_id: str, **fields: object) -> PublicSourceRecord:
    return PublicSourceRecord(
        record_id=record_id,
        fields={
            "状态": "Completed",
            "公开展示": True,
            "资料标题": f"标题 {record_id}",
            "中文摘要": f"摘要 {record_id}",
            "分析时间": "2026-08-18T08:00:00+08:00",
            "内容保留模式": "summary_only",
            "正文": None,
            "文件云盘链接": None,
            **fields,
        },
    )


def test_public_export_and_publish_pipeline_only_builds_approved_records(
    tmp_path: Path, monkeypatch
) -> None:
    source = FakePublicBase(
        [
            _record(
                "rec-public",
                资料标题="公开标题",
                中文摘要="公开摘要",
                原始链接="https://example.com/public",
            ),
            _record("rec-private", **{"公开展示": False}),
            _record("rec-pending", **{"状态": "Pending"}),
            _record("rec-ai-skipped", **{"状态": "AI skipped"}),
        ]
    )
    snapshot = build_public_snapshot(source, generated_at="2026-08-18T00:00:00Z")
    calls: list[tuple[tuple[str, ...], dict[str, str]]] = []

    def runner(argv, *, cwd, env):
        calls.append((tuple(argv), dict(env)))
        if tuple(argv) == BUILD_COMMAND:
            dist = Path(cwd) / "web" / "dist"
            dist.mkdir(parents=True, exist_ok=True)
            Path(dist / "snapshot.json").write_text(
                Path(env["KNOWLEDGE_SITE_DATA_FILE"]).read_text(encoding="utf-8"),
                encoding="utf-8",
            )
        return subprocess.CompletedProcess(argv, 0, stdout="https://everywhere.example\n")

    publisher = SitePublisher(
        project_dir=tmp_path,
        state_store=SiteStateStore(tmp_path / "state"),
        command_runner=runner,
        vercel_token="vercel-secret",
        privacy_sentinels=("rec-private",),
    )
    monkeypatch.setenv("LARK_APP_TOKEN", "lark-secret")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "deepseek-secret")

    result = publisher.publish(snapshot)

    assert result.status == "deployed"
    assert result.public_records == 1
    assert source.schema_reads == 1
    assert source.record_reads == 1
    assert len(calls) == 2
    assert calls[0][0] == BUILD_COMMAND
    assert calls[1][0] == DEPLOY_COMMAND
    assert "vercel-secret" not in calls[0][0]
    assert calls[0][1]["KNOWLEDGE_SITE_DATA_FILE"]
    assert calls[0][1].get("VERCEL_TOKEN") != "vercel-secret"
    assert calls[0][1].get("LARK_APP_TOKEN") is None
    assert calls[0][1].get("DEEPSEEK_API_KEY") is None
    assert calls[1][1]["VERCEL_TOKEN"] == "vercel-secret"
    payload = json.loads((tmp_path / "web" / "dist" / "snapshot.json").read_text())
    assert payload["schema_version"] == 2
    assert [item["title"] for item in payload["items"]] == ["公开标题"]
    assert "rec-public" not in json.dumps(payload, ensure_ascii=False)
    assert "rec-private" not in json.dumps(payload, ensure_ascii=False)
    assert SiteStateStore(tmp_path / "state").load().content_hash == snapshot.content_hash


def test_failed_build_keeps_last_successful_state_and_does_not_deploy(tmp_path: Path) -> None:
    state_store = SiteStateStore(tmp_path / "state")
    state_store.save_success("sha256:old", "https://old.example")
    snapshot = build_public_snapshot(
        FakePublicBase([_record("rec-new")]), generated_at="2026-08-18T00:00:00Z"
    )
    calls: list[tuple[str, ...]] = []

    def runner(argv, **kwargs):
        del kwargs
        calls.append(tuple(argv))
        return subprocess.CompletedProcess(argv, 1, stderr="private build detail")

    result = SitePublisher(
        project_dir=tmp_path,
        state_store=state_store,
        command_runner=runner,
        vercel_token="vercel-secret",
    ).publish(snapshot)

    assert result.status == "failed"
    assert calls == [BUILD_COMMAND]
    assert state_store.load().content_hash == "sha256:old"
    assert state_store.load().deployment_url == "https://old.example"


def test_dry_run_reads_public_data_without_building_deploying_or_writing_state(tmp_path: Path) -> None:
    state_store = SiteStateStore(tmp_path / "state")
    snapshot = build_public_snapshot(FakePublicBase([_record("rec-public")]))
    calls: list[tuple[str, ...]] = []

    def runner(argv, **kwargs):
        del kwargs
        calls.append(tuple(argv))
        raise AssertionError("dry-run must not invoke build or deploy")

    result = SitePublisher(
        project_dir=tmp_path,
        state_store=state_store,
        command_runner=runner,
        vercel_token="vercel-secret",
    ).publish(snapshot, dry_run=True)

    assert result.status == "dry_run"
    assert result.public_records == 1
    assert result.changed is True
    assert calls == []
    assert state_store.load() is None
