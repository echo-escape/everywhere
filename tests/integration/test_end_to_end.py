from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone

import pytest

from knowledge_worker.cli import run_once
from knowledge_worker.config import WorkerConfig
from knowledge_worker.domain import AnalysisResult, KnowledgeRecord, Status
from knowledge_worker.errors import PermanentProcessingError, RetryableProcessingError


class FakeClock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def utcnow(self) -> datetime:
        return self.now


class FakeRepository:
    """In-memory repository that applies claim/save replacements like a real adapter."""

    def __init__(self, records: list[KnowledgeRecord]) -> None:
        self.records = records
        self.claims: list[str] = []
        self.saves: list[KnowledgeRecord] = []

    def list_due_records(self, *, now: datetime, limit: int) -> list[KnowledgeRecord]:
        del now
        return self.records[:limit]

    def claim(
        self, record: KnowledgeRecord, run_id: str, lock_time: datetime
    ) -> KnowledgeRecord:
        claimed = replace(record, status=Status.PROCESSING, run_id=run_id, lock_time=lock_time)
        self.claims.append(record.id)
        self._replace(claimed)
        return claimed

    def save_record(self, record: KnowledgeRecord) -> None:
        self.saves.append(record)
        self._replace(record)

    def _replace(self, record: KnowledgeRecord) -> None:
        for index, existing in enumerate(self.records):
            if existing.id == record.id:
                self.records[index] = record
                return
        self.records.append(record)


class FakeModel:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls = 0

    def analyze(self, text: str) -> AnalysisResult:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return AnalysisResult(title_zh="集成 fake 标题", summary_zh=f"摘要: {text}")


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(datetime(2026, 8, 18, 1, 0, tzinfo=timezone.utc))


@pytest.fixture
def config(tmp_path) -> WorkerConfig:
    return WorkerConfig(temp_dir=str(tmp_path / "worker-temp"))


@pytest.fixture(autouse=True)
def no_real_network(monkeypatch):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("integration tests must not access the network")

    monkeypatch.setattr("knowledge_worker.extractors.urlopen", fail_if_called)


def test_text_only_reaches_completed_with_fake_adapters(clock, config):
    repository = FakeRepository([KnowledgeRecord(id="text", text_excerpt="离线摘录")])
    model = FakeModel()

    summary = run_once(repository, model, config=config, clock=clock)

    assert summary.completed == 1
    assert repository.records[0].status is Status.COMPLETED
    assert repository.records[0].summary_zh == "摘要: 离线摘录"
    assert model.calls == 1


def test_ai_disabled_reaches_ai_skipped_without_calling_model(clock, config):
    repository = FakeRepository(
        [KnowledgeRecord(id="no-ai", text_excerpt="只提取", allow_ai=False)]
    )
    model = FakeModel()

    summary = run_once(repository, model, config=config, clock=clock)

    assert summary.skipped == 1
    assert repository.records[0].status is Status.AI_SKIPPED
    assert model.calls == 0


def test_missing_input_reaches_needs_input_without_calling_model(clock, config):
    repository = FakeRepository([KnowledgeRecord(id="missing")])
    model = FakeModel()

    summary = run_once(repository, model, config=config, clock=clock)

    assert summary.needs_input == 1
    assert repository.records[0].status is Status.NEEDS_INPUT
    assert model.calls == 0


def test_retryable_model_error_reaches_retry_waiting(clock, config):
    repository = FakeRepository([KnowledgeRecord(id="retry", text_excerpt="稍后重试")])
    model = FakeModel(error=RetryableProcessingError("temporary model failure"))

    summary = run_once(repository, model, config=config, clock=clock)

    saved = repository.records[0]
    assert summary.retry_waiting == 1
    assert saved.status is Status.RETRY_WAITING
    assert saved.retry_count == 1
    assert saved.retry_after is not None


def test_permanent_model_error_reaches_failed(clock, config):
    repository = FakeRepository([KnowledgeRecord(id="failed", text_excerpt="永久失败")])
    model = FakeModel(error=PermanentProcessingError("invalid model response"))

    summary = run_once(repository, model, config=config, clock=clock)

    saved = repository.records[0]
    assert summary.failed == 1
    assert saved.status is Status.FAILED
    assert saved.retry_after is None


def test_dry_run_does_not_claim_save_or_call_model(clock, config):
    original = KnowledgeRecord(id="dry", text_excerpt="不应变更")
    repository = FakeRepository([original])
    model = FakeModel()

    summary = run_once(repository, model, config=config, clock=clock, dry_run=True)

    assert summary.processed == 1
    assert summary.skipped == 1
    assert repository.records == [original]
    assert repository.claims == []
    assert repository.saves == []
    assert model.calls == 0
