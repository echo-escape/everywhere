import json
from dataclasses import replace
from datetime import datetime, timezone

from knowledge_worker.config import WorkerConfig
from knowledge_worker.domain import AnalysisResult, KnowledgeRecord, Status
from knowledge_worker.cli import RunSummary, main, run_once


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
        return AnalysisResult(summary_zh=text)


def _config(tmp_path) -> WorkerConfig:
    return WorkerConfig(temp_dir=str(tmp_path))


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
