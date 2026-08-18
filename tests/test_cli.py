import json
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from knowledge_worker.config import WorkerConfig
from knowledge_worker.domain import AnalysisResult, KnowledgeRecord, Status
from knowledge_worker.cli import RunSummary, main, run_once
from knowledge_worker.site_publisher import PublishResult


class FakeClock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def utcnow(self) -> datetime:
        return self.now


class FakeRepository:
    def __init__(self, records: list[KnowledgeRecord]) -> None:
        self.records = records
        self.claims: list[str] = []
        self.saved: list[KnowledgeRecord] = []

    def list_due_records(self, *, now: datetime, limit: int) -> list[KnowledgeRecord]:
        del now
        return self.records[:limit]

    def claim(
        self, record: KnowledgeRecord, run_id: str, lock_time: datetime
    ) -> KnowledgeRecord | None:
        self.claims.append(record.id)
        return replace(record, status=Status.PROCESSING, run_id=run_id, lock_time=lock_time)

    def save_record(self, record: KnowledgeRecord) -> None:
        self.saved.append(record)


class FakeModel:
    def __init__(self) -> None:
        self.calls = 0

    def analyze(self, text: str) -> AnalysisResult:
        self.calls += 1
        return AnalysisResult(title_zh="CLI fake title", summary_zh=text)


def _config(tmp_path) -> WorkerConfig:
    return WorkerConfig(temp_dir=str(tmp_path))


def _publish_config(tmp_path) -> WorkerConfig:
    return WorkerConfig(
        lark_app_id="app-id",
        temp_dir=str(tmp_path),
        site_publish_enabled=True,
        site_public_url="https://everywhere.example",
        site_state_dir=str(tmp_path / "site-state"),
        vercel_token="vercel-test-token",
    )


def _public_fields() -> tuple[str, ...]:
    return (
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
    )


def test_run_once_processes_due_records_and_returns_counts(tmp_path):
    now = datetime(2026, 8, 18, 1, 0, tzinfo=timezone.utc)
    repository = FakeRepository([KnowledgeRecord(id="rec-1", text_excerpt="hello")])
    model = FakeModel()

    summary = run_once(
        repository,
        model,
        batch_limit=20,
        config=_config(tmp_path),
        clock=FakeClock(now),
    )

    assert summary.processed == 1
    assert summary.completed == 1
    assert summary.skipped == 0
    assert summary.needs_input == 0
    assert summary.retry_waiting == 0
    assert summary.failed == 0
    assert summary.elapsed_seconds >= 0
    assert model.calls == 1


def test_run_once_counts_active_lock_as_skipped_without_claiming(tmp_path):
    now = datetime(2026, 8, 18, 1, 0, tzinfo=timezone.utc)
    record = KnowledgeRecord(
        id="locked",
        text_excerpt="hello",
        status=Status.PROCESSING,
        lock_time=now,
    )
    repository = FakeRepository([record])
    model = FakeModel()

    summary = run_once(
        repository,
        model,
        config=_config(tmp_path),
        clock=FakeClock(now),
    )

    assert summary.processed == 1
    assert summary.skipped == 1
    assert summary.completed == 0
    assert repository.claims == []
    assert repository.saved == []
    assert model.calls == 0


def test_run_once_dry_run_does_not_mutate_or_call_model(tmp_path):
    now = datetime(2026, 8, 18, 1, 0, tzinfo=timezone.utc)
    repository = FakeRepository([KnowledgeRecord(id="rec-1", text_excerpt="hello")])
    model = FakeModel()

    summary = run_once(
        repository,
        model,
        config=_config(tmp_path),
        clock=FakeClock(now),
        dry_run=True,
    )

    assert summary.processed == 1
    assert summary.skipped == 1
    assert repository.claims == []
    assert repository.saved == []
    assert model.calls == 0


def test_run_summary_serializes_to_stable_json():
    summary = RunSummary(
        processed=1,
        completed=2,
        skipped=3,
        needs_input=4,
        retry_waiting=5,
        failed=6,
        elapsed_seconds=0.25,
    )

    assert json.dumps(summary.to_dict(), ensure_ascii=False, sort_keys=True) == (
        '{"completed": 2, "elapsed_seconds": 0.25, "failed": 6, '
        '"needs_input": 4, "processed": 1, "retry_waiting": 5, "skipped": 3}'
    )


def test_main_without_once_keeps_bootstrap_exit_behavior(capsys):
    assert main([]) == 0
    assert capsys.readouterr().out == ""


def test_main_dry_run_prints_json_and_returns_zero(monkeypatch, capsys, tmp_path):
    config = _config(tmp_path)
    config = replace(config, lark_app_id="app-id", lark_app_token="token", lark_table_id="table-id")
    repository = FakeRepository([KnowledgeRecord(id="rec-1", text_excerpt="hello")])
    model = FakeModel()
    captured = {}

    monkeypatch.setattr("knowledge_worker.cli.WorkerConfig.from_env", lambda **_: config)
    monkeypatch.setattr("knowledge_worker.cli.LarkCliRepository", lambda **kwargs: captured.setdefault("repo", repository))
    monkeypatch.setattr("knowledge_worker.cli.DeepSeekClient", lambda value: captured.setdefault("model", model))

    assert main(["--once", "--batch-limit", "1", "--dry-run"]) == 0

    output = json.loads(capsys.readouterr().out)
    assert output["processed"] == 1
    assert output["skipped"] == 1
    assert captured["repo"] is repository
    assert captured["model"] is model
    assert repository.claims == []


def test_main_returns_nonzero_for_configuration_error(monkeypatch, capsys):
    monkeypatch.setattr(
        "knowledge_worker.cli.WorkerConfig.from_env",
        lambda **_: (_ for _ in ()).throw(ValueError("bad configuration")),
    )

    assert main(["--once"]) == 1
    assert json.loads(capsys.readouterr().out) == {"error": "bad configuration"}


def test_main_rejects_once_and_publish_site_together() -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["--once", "--publish-site"])

    assert exc_info.value.code == 2


def test_main_once_skips_automatic_publishing_when_requested(
    monkeypatch, capsys, tmp_path
) -> None:
    config = _publish_config(tmp_path)
    repository = FakeRepository([])
    called = False

    monkeypatch.setattr("knowledge_worker.cli.WorkerConfig.from_env", lambda **_: config)
    monkeypatch.setattr("knowledge_worker.cli.LarkCliRepository", lambda **_: repository)
    monkeypatch.setattr("knowledge_worker.cli.DeepSeekClient", lambda _: FakeModel())

    def should_not_publish(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("--skip-publish must avoid publishing")

    monkeypatch.setattr("knowledge_worker.cli.publish_site", should_not_publish)

    assert main(["--once", "--skip-publish"]) == 0

    assert called is False
    assert "publish" not in json.loads(capsys.readouterr().out)


def test_main_once_publishes_after_an_empty_successful_batch(
    monkeypatch, capsys, tmp_path
) -> None:
    config = _publish_config(tmp_path)
    repository = FakeRepository([])
    calls: list[tuple[object, bool]] = []

    monkeypatch.setattr("knowledge_worker.cli.WorkerConfig.from_env", lambda **_: config)
    monkeypatch.setattr("knowledge_worker.cli.LarkCliRepository", lambda **_: repository)
    monkeypatch.setattr("knowledge_worker.cli.DeepSeekClient", lambda _: FakeModel())

    def fake_publish(source, config, *, dry_run=False):
        calls.append((source, dry_run))
        return PublishResult("unchanged", public_records=0, changed=False)

    monkeypatch.setattr("knowledge_worker.cli.publish_site", fake_publish)

    assert main(["--once"]) == 0

    output = json.loads(capsys.readouterr().out)
    assert output["processed"] == 0
    assert output["publish"] == {
        "changed": False,
        "elapsed_seconds": output["publish"]["elapsed_seconds"],
        "public_records": 0,
        "status": "unchanged",
    }
    assert calls == [(repository, False)]


def test_main_publish_site_dry_run_does_not_process_queue(
    monkeypatch, capsys, tmp_path
) -> None:
    config = _publish_config(tmp_path)
    repository = FakeRepository([])
    publish_calls: list[bool] = []

    monkeypatch.setattr("knowledge_worker.cli.WorkerConfig.from_env", lambda **_: config)
    monkeypatch.setattr("knowledge_worker.cli.LarkCliRepository", lambda **_: repository)
    monkeypatch.setattr(
        "knowledge_worker.cli.run_once",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("queue must not run")),
    )

    def fake_publish(source, config, *, dry_run=False):
        assert source is repository
        publish_calls.append(dry_run)
        return PublishResult("dry_run", public_records=2, changed=True)

    monkeypatch.setattr("knowledge_worker.cli.publish_site", fake_publish)

    assert main(["--publish-site", "--dry-run"]) == 0

    output = json.loads(capsys.readouterr().out)
    assert output == {
        "publish": {
            "changed": True,
            "elapsed_seconds": output["publish"]["elapsed_seconds"],
            "public_records": 2,
            "status": "dry_run",
        }
    }
    assert publish_calls == [True]


def test_main_explicit_publish_site_is_independent_of_automatic_publish_flag(
    monkeypatch, capsys, tmp_path
) -> None:
    config = WorkerConfig(
        lark_app_id="app-id",
        site_public_url="https://everywhere.example",
        site_state_dir=str(tmp_path / "site-state"),
        vercel_token="vercel-test-token",
    )
    repository = FakeRepository([])

    monkeypatch.setattr("knowledge_worker.cli.WorkerConfig.from_env", lambda **_: config)
    monkeypatch.setattr("knowledge_worker.cli.LarkCliRepository", lambda **_: repository)

    def fake_publish(source, publish_config, *, dry_run=False):
        assert source is repository
        assert publish_config.site_publish_enabled is True
        assert dry_run is True
        return PublishResult("dry_run", public_records=0, changed=False)

    monkeypatch.setattr("knowledge_worker.cli.publish_site", fake_publish)

    assert main(["--publish-site", "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["publish"]["status"] == "dry_run"


def test_main_returns_two_when_publish_fails_after_successful_batch(
    monkeypatch, capsys, tmp_path
) -> None:
    config = _publish_config(tmp_path)
    repository = FakeRepository([])

    monkeypatch.setattr("knowledge_worker.cli.WorkerConfig.from_env", lambda **_: config)
    monkeypatch.setattr("knowledge_worker.cli.LarkCliRepository", lambda **_: repository)
    monkeypatch.setattr("knowledge_worker.cli.DeepSeekClient", lambda _: FakeModel())
    monkeypatch.setattr(
        "knowledge_worker.cli.publish_site",
        lambda *args, **kwargs: PublishResult("failed", public_records=1, changed=True),
    )

    assert main(["--once"]) == 2

    output = json.loads(capsys.readouterr().out)
    assert output["processed"] == 0
    assert output["publish"]["status"] == "failed"


def test_publish_summary_reports_aggregate_warnings_without_public_urls(
    monkeypatch, capsys, tmp_path
) -> None:
    config = _publish_config(tmp_path)
    repository = FakeRepository([])
    warning = "omitted 1 invalid original_url value(s); only http and https URLs are public"

    monkeypatch.setattr("knowledge_worker.cli.WorkerConfig.from_env", lambda **_: config)
    monkeypatch.setattr("knowledge_worker.cli.LarkCliRepository", lambda **_: repository)
    monkeypatch.setattr("knowledge_worker.cli.DeepSeekClient", lambda _: FakeModel())
    monkeypatch.setattr(
        "knowledge_worker.cli.publish_site",
        lambda *args, **kwargs: PublishResult(
            "deployed", public_records=1, changed=True, warnings=(warning,)
        ),
    )

    assert main(["--once"]) == 0

    output = json.loads(capsys.readouterr().out)
    assert output["publish"]["warning_count"] == 1
    assert "original_url" not in json.dumps(output)


def test_main_returns_one_and_does_not_publish_when_batch_raises(
    monkeypatch, capsys, tmp_path
) -> None:
    config = _publish_config(tmp_path)
    repository = FakeRepository([])

    monkeypatch.setattr("knowledge_worker.cli.WorkerConfig.from_env", lambda **_: config)
    monkeypatch.setattr("knowledge_worker.cli.LarkCliRepository", lambda **_: repository)
    monkeypatch.setattr("knowledge_worker.cli.DeepSeekClient", lambda _: FakeModel())
    monkeypatch.setattr(
        "knowledge_worker.cli.run_once",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("batch failure")),
    )
    monkeypatch.setattr(
        "knowledge_worker.cli.publish_site",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not publish")),
    )

    assert main(["--once"]) == 1

    assert json.loads(capsys.readouterr().out) == {"error": "batch failure"}
