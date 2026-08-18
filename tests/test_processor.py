from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from knowledge_worker.config import WorkerConfig
from knowledge_worker.content import content_hash
from knowledge_worker.domain import AnalysisResult, AttachmentRef, KnowledgeRecord, Status
from knowledge_worker.errors import PermanentProcessingError, RetryableProcessingError
from knowledge_worker.extractors import ExtractedContent
from knowledge_worker.processor import process_record


class FakeClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def utcnow(self) -> datetime:
        return self._now


class FakeRepository:
    def __init__(self, *, claim_result: KnowledgeRecord | None | bool = True) -> None:
        self.saved_records: list[KnowledgeRecord] = []
        self.claimed_records: list[KnowledgeRecord] = []
        self.claim_calls: list[tuple[str, str, datetime]] = []
        self._claim_result = claim_result

    def list_due_records(self, *, now: datetime, limit: int) -> list[KnowledgeRecord]:
        del now, limit
        return []

    def claim(
        self, record: KnowledgeRecord, run_id: str, lock_time: datetime
    ) -> KnowledgeRecord | None:
        record_id = record.id
        self.claim_calls.append((record_id, run_id, lock_time))
        if self._claim_result in {None, False}:
            return None
        claimed = replace(
            self._claim_result if isinstance(self._claim_result, KnowledgeRecord) else KnowledgeRecord(id=record_id),
            id=record_id,
            status=Status.PROCESSING,
            run_id=run_id,
            lock_time=lock_time,
        )
        self.claimed_records.append(claimed)
        return claimed

    def save_record(self, record: KnowledgeRecord) -> None:
        self.saved_records.append(record)


class FakeModel:
    def __init__(
        self,
        *,
        result: AnalysisResult | None = None,
        error: Exception | None = None,
    ) -> None:
        self._result = result or AnalysisResult(
            title_zh="AI标题",
            summary_zh="总结",
            key_points_zh=("要点 1",),
            topic_tags_zh=("标签",),
            follow_up_items_zh=("后续",),
            limitations_zh="局限",
        )
        self._error = error
        self.calls = 0
        self.inputs: list[str] = []

    def analyze(self, text: str) -> AnalysisResult:
        self.calls += 1
        self.inputs.append(text)
        if self._error is not None:
            raise self._error
        return self._result


@pytest.fixture
def fake_now() -> datetime:
    return datetime(2026, 8, 17, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def fake_clock(fake_now: datetime) -> FakeClock:
    return FakeClock(fake_now)


@pytest.fixture
def fake_repo() -> FakeRepository:
    return FakeRepository()


@pytest.fixture
def fake_model() -> FakeModel:
    return FakeModel()


@pytest.fixture
def worker_config(tmp_path: Path) -> WorkerConfig:
    return WorkerConfig(
        max_text_chars=16,
        analysis_schema_version="schema-v1",
        max_retries=3,
        stale_lock_minutes=30,
        temp_dir=str(tmp_path / "processor-temp"),
    )


def _patch_extract(
    monkeypatch: pytest.MonkeyPatch,
    *,
    text: str = "提取后的正文",
    content_type: str = "html",
    title_hint: str | None = "页面标题",
    cleanup_paths: tuple[Path, ...] = (),
) -> None:
    def fake_extract_input(selected_input, *, temp_dir):
        del selected_input, temp_dir
        return ExtractedContent(
            text=text,
            content_type=content_type,
            title_hint=title_hint,
            cleanup_paths=cleanup_paths,
        )

    monkeypatch.setattr("knowledge_worker.processor.extract_input", fake_extract_input)


def _record_with_previous_analysis(**overrides: object) -> KnowledgeRecord:
    base = KnowledgeRecord(
        id="rec_1",
        text_excerpt="摘录",
        allow_ai=True,
        status=Status.PENDING,
        summary_zh="旧摘要",
        key_points_zh=("旧要点",),
        topic_tags_zh=("旧标签",),
        follow_up_items_zh=("旧后续",),
        limitations_zh="旧局限",
        analyzed_at=datetime(2026, 8, 16, 12, 0, tzinfo=timezone.utc),
        analysis_schema_version="old-schema",
    )
    return replace(base, **overrides)


def _assert_analysis_fields_cleared(record: KnowledgeRecord) -> None:
    assert record.summary_zh is None
    assert record.key_points_zh == ()
    assert record.topic_tags_zh == ()
    assert record.follow_up_items_zh == ()
    assert record.limitations_zh is None
    assert record.analyzed_at is None
    assert record.analysis_schema_version is None


def test_ai_disabled_record_is_titled_and_never_calls_model(
    fake_repo: FakeRepository,
    fake_model: FakeModel,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
):
    _patch_extract(monkeypatch, title_hint="手动标题")
    record = KnowledgeRecord(
        id="rec_1",
        text_excerpt="摘录",
        allow_ai=False,
        status=Status.PENDING,
    )

    outcome = process_record(
        record,
        fake_repo,
        fake_model,
        config=worker_config,
        clock=fake_clock,
    )

    assert outcome.status is Status.AI_SKIPPED
    assert fake_model.calls == 0
    assert fake_repo.claimed_records[0].status is Status.PROCESSING
    assert [saved.status for saved in fake_repo.saved_records] == [Status.AI_SKIPPED]
    saved = fake_repo.saved_records[-1]
    assert saved.title == "手动标题"
    assert saved.text_excerpt == "摘录"


def test_same_content_and_schema_is_idempotent(
    fake_repo: FakeRepository,
    fake_model: FakeModel,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
):
    text = "同样的内容"
    _patch_extract(monkeypatch, text=text, content_type="excerpt", title_hint=None)
    record = KnowledgeRecord(
        id="rec_1",
        text_excerpt="摘录",
        allow_ai=True,
        status=Status.COMPLETED,
        content_hash=content_hash(text),
        analysis_schema_version="schema-v1",
    )

    outcome = process_record(
        record,
        fake_repo,
        fake_model,
        config=worker_config,
        clock=fake_clock,
    )

    assert outcome.status is Status.COMPLETED
    assert outcome.skipped_duplicate is True
    assert fake_model.calls == 0
    assert fake_repo.saved_records == []


def test_retryable_error_sets_retry_waiting_and_preserves_input(
    fake_repo: FakeRepository,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
):
    cleanup_path = Path(worker_config.temp_dir) / "retry.txt"
    cleanup_path.parent.mkdir(parents=True, exist_ok=True)
    cleanup_path.write_text("temporary", encoding="utf-8")
    _patch_extract(monkeypatch, cleanup_paths=(cleanup_path,))
    attachment = AttachmentRef(
        name="retry.txt",
        download_url="https://files.example/retry.txt",
        file_token="file_123",
    )
    failing_model = FakeModel(
        error=RetryableProcessingError(
            "DEEPSEEK_API_KEY=secret body=" + "x" * 400
        )
    )
    record = KnowledgeRecord(
        id="rec_1",
        text_excerpt="摘录",
        original_link="https://example.com/article",
        attachment=attachment,
        allow_ai=True,
        status=Status.PENDING,
        retry_count=0,
    )

    outcome = process_record(
        record,
        fake_repo,
        failing_model,
        config=worker_config,
        clock=fake_clock,
    )

    assert outcome.status is Status.RETRY_WAITING
    assert outcome.retry_after == fake_clock.utcnow() + timedelta(seconds=300)
    assert fake_repo.claimed_records[0].status is Status.PROCESSING
    saved = fake_repo.saved_records[-1]
    assert saved.status is Status.RETRY_WAITING
    assert saved.retry_count == 1
    assert saved.retry_after == fake_clock.utcnow() + timedelta(seconds=300)
    assert saved.text_excerpt == "摘录"
    assert saved.original_link == "https://example.com/article"
    assert saved.attachment == attachment
    assert "secret" not in (saved.error or "")
    assert len(saved.error or "") <= 240
    assert not cleanup_path.exists()


def test_missing_input_becomes_needs_input_without_model_call(
    fake_repo: FakeRepository,
    fake_model: FakeModel,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
):
    outcome = process_record(
        KnowledgeRecord(id="rec_1", status=Status.PENDING),
        fake_repo,
        fake_model,
        config=worker_config,
        clock=fake_clock,
    )

    assert outcome.status is Status.NEEDS_INPUT
    assert fake_model.calls == 0
    assert fake_repo.saved_records[-1].status is Status.NEEDS_INPUT


def test_permanent_failure_is_terminal_and_cleans_up_temp_files(
    fake_repo: FakeRepository,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
):
    cleanup_path = Path(worker_config.temp_dir) / "permanent.txt"
    cleanup_path.parent.mkdir(parents=True, exist_ok=True)
    cleanup_path.write_text("temporary", encoding="utf-8")
    _patch_extract(monkeypatch, cleanup_paths=(cleanup_path,))
    failing_model = FakeModel(
        error=PermanentProcessingError("Authorization: Bearer secret-value")
    )

    outcome = process_record(
        KnowledgeRecord(
            id="rec_1", text_excerpt="摘录", allow_ai=True, status=Status.PENDING
        ),
        fake_repo,
        failing_model,
        config=worker_config,
        clock=fake_clock,
    )

    assert outcome.status is Status.FAILED
    saved = fake_repo.saved_records[-1]
    assert saved.status is Status.FAILED
    assert saved.retry_after is None
    assert "secret-value" not in (saved.error or "")
    assert not cleanup_path.exists()


def test_live_processing_lock_is_skipped_without_saving_or_model_call(
    fake_repo: FakeRepository,
    fake_model: FakeModel,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
):
    def fail_if_extracts(*args, **kwargs):
        raise AssertionError("live locks must be skipped before extraction")

    monkeypatch.setattr("knowledge_worker.processor.extract_input", fail_if_extracts)
    record = KnowledgeRecord(
        id="rec_1",
        text_excerpt="摘录",
        allow_ai=True,
        status=Status.PROCESSING,
        lock_time=fake_clock.utcnow() - timedelta(minutes=5),
    )

    outcome = process_record(
        record,
        fake_repo,
        fake_model,
        config=worker_config,
        clock=fake_clock,
    )

    assert outcome.status is Status.PROCESSING
    assert fake_repo.saved_records == []
    assert fake_model.calls == 0


def test_stale_processing_lock_is_reclaimed_and_completed(
    fake_repo: FakeRepository,
    fake_model: FakeModel,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
):
    _patch_extract(monkeypatch)
    record = KnowledgeRecord(
        id="rec_1",
        text_excerpt="摘录",
        allow_ai=True,
        status=Status.PROCESSING,
        lock_time=fake_clock.utcnow() - timedelta(minutes=31),
    )

    outcome = process_record(
        record,
        fake_repo,
        fake_model,
        config=worker_config,
        clock=fake_clock,
    )

    assert outcome.status is Status.COMPLETED
    assert fake_repo.claimed_records[0].status is Status.PROCESSING
    assert fake_repo.claimed_records[0].lock_time == fake_clock.utcnow()
    assert fake_repo.saved_records[-1].status is Status.COMPLETED
    assert fake_model.calls == 1


def test_success_writes_title_and_content_metadata_and_cleans_up(
    fake_repo: FakeRepository,
    fake_model: FakeModel,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
):
    cleanup_path = Path(worker_config.temp_dir) / "success.txt"
    cleanup_path.parent.mkdir(parents=True, exist_ok=True)
    cleanup_path.write_text("temporary", encoding="utf-8")
    text = "第一段\n第二段"
    _patch_extract(
        monkeypatch,
        text=text,
        content_type="html",
        title_hint="页面标题",
        cleanup_paths=(cleanup_path,),
    )
    record = KnowledgeRecord(
        id="rec_1",
        text_excerpt="原始摘录",
        allow_ai=True,
        original_link="https://example.com/post",
        source="web",
        status=Status.PENDING,
    )

    outcome = process_record(
        record,
        fake_repo,
        fake_model,
        config=worker_config,
        clock=fake_clock,
    )

    assert outcome.status is Status.COMPLETED
    saved = fake_repo.saved_records[-1]
    assert saved.title == "AI标题"
    assert saved.content_type == "html"
    assert saved.extracted_char_count == len(text)
    assert saved.content_hash == content_hash(text)
    assert saved.analyzed_at == fake_clock.utcnow()
    assert saved.analysis_schema_version == "schema-v1"
    assert saved.summary_zh == "总结"
    assert saved.key_points_zh == ("要点 1",)
    assert saved.topic_tags_zh == ("标签",)
    assert saved.follow_up_items_zh == ("后续",)
    assert saved.limitations_zh == "局限"
    assert saved.original_link == "https://example.com/post"
    assert saved.text_excerpt == "原始摘录"
    assert not cleanup_path.exists()


def test_third_retryable_failure_becomes_failed(
    fake_repo: FakeRepository,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
):
    _patch_extract(monkeypatch)
    failing_model = FakeModel(error=RetryableProcessingError("temporary dns failure"))
    record = KnowledgeRecord(
        id="rec_1",
        text_excerpt="摘录",
        allow_ai=True,
        status=Status.RETRY_WAITING,
        retry_after=fake_clock.utcnow() - timedelta(seconds=1),
        retry_count=2,
    )

    outcome = process_record(
        record,
        fake_repo,
        failing_model,
        config=worker_config,
        clock=fake_clock,
    )

    assert outcome.status is Status.FAILED
    saved = fake_repo.saved_records[-1]
    assert saved.status is Status.FAILED
    assert saved.retry_count == 3
    assert saved.retry_after is None


def test_repository_claim_refusal_skips_processing_without_extraction_or_model_call(
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
):
    fake_repo = FakeRepository(claim_result=None)
    fake_model = FakeModel()

    def fail_if_extracts(*args, **kwargs):
        raise AssertionError("claim refusal must short-circuit before extraction")

    monkeypatch.setattr("knowledge_worker.processor.extract_input", fail_if_extracts)
    record = KnowledgeRecord(id="rec_1", text_excerpt="摘录", status=Status.PENDING)

    outcome = process_record(
        record,
        fake_repo,
        fake_model,
        config=worker_config,
        clock=fake_clock,
    )

    assert outcome.record == record
    assert fake_repo.claim_calls == [("rec_1", fake_repo.claim_calls[0][1], fake_clock.utcnow())]
    assert fake_repo.claimed_records == []
    assert fake_repo.saved_records == []
    assert fake_model.calls == 0


def test_ai_skipped_clears_previous_analysis_fields(
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
):
    fake_repo = FakeRepository()
    fake_model = FakeModel()
    _patch_extract(monkeypatch, title_hint="清理标题")
    record = _record_with_previous_analysis(allow_ai=False)

    outcome = process_record(
        record,
        fake_repo,
        fake_model,
        config=worker_config,
        clock=fake_clock,
    )

    assert outcome.status is Status.AI_SKIPPED
    saved = fake_repo.saved_records[-1]
    _assert_analysis_fields_cleared(saved)


def test_needs_input_clears_previous_analysis_fields(
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
):
    fake_repo = FakeRepository()
    fake_model = FakeModel()
    record = _record_with_previous_analysis(text_excerpt=None, original_link=None, attachment=None)

    outcome = process_record(
        record,
        fake_repo,
        fake_model,
        config=worker_config,
        clock=fake_clock,
    )

    assert outcome.status is Status.NEEDS_INPUT
    saved = fake_repo.saved_records[-1]
    _assert_analysis_fields_cleared(saved)


def test_retry_waiting_clears_previous_analysis_fields(
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
):
    fake_repo = FakeRepository()
    _patch_extract(monkeypatch)
    failing_model = FakeModel(error=RetryableProcessingError("temporary dns failure"))
    record = _record_with_previous_analysis()

    outcome = process_record(
        record,
        fake_repo,
        failing_model,
        config=worker_config,
        clock=fake_clock,
    )

    assert outcome.status is Status.RETRY_WAITING
    saved = fake_repo.saved_records[-1]
    _assert_analysis_fields_cleared(saved)


def test_failed_clears_previous_analysis_fields(
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
):
    fake_repo = FakeRepository()
    _patch_extract(monkeypatch)
    failing_model = FakeModel(error=PermanentProcessingError("temporary parse failure"))
    record = _record_with_previous_analysis()

    outcome = process_record(
        record,
        fake_repo,
        failing_model,
        config=worker_config,
        clock=fake_clock,
    )

    assert outcome.status is Status.FAILED
    saved = fake_repo.saved_records[-1]
    _assert_analysis_fields_cleared(saved)
