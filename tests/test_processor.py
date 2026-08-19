from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from knowledge_worker.config import WorkerConfig
from knowledge_worker.content import content_hash
from knowledge_worker.domain import (
    AnalysisResult,
    AttachmentRef,
    KnowledgeRecord,
    OcrProcessingResult,
    Status,
)
from knowledge_worker.errors import PermanentProcessingError, RetryableProcessingError
from knowledge_worker.extractors import ExtractedContent
from knowledge_worker.link_routing import LinkKind, LinkReadResult, LinkResolution
from knowledge_worker.processor import process_record
from knowledge_worker.retention import ContentMode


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
            self._claim_result if isinstance(self._claim_result, KnowledgeRecord) else record,
            id=record_id,
            status=Status.PROCESSING,
            run_id=run_id,
            lock_time=lock_time,
        )
        self.claimed_records.append(claimed)
        return claimed

    def save_record(self, record: KnowledgeRecord) -> None:
        self.saved_records.append(record)


class FailingSaveRepository(FakeRepository):
    def save_record(self, record: KnowledgeRecord) -> None:
        self.saved_records.append(record)
        raise RuntimeError("record=private token=private body=private")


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
        self.ocr_calls = 0
        self.ocr_inputs: list[str] = []

    def analyze(self, text: str) -> AnalysisResult:
        self.calls += 1
        self.inputs.append(text)
        if self._error is not None:
            raise self._error
        return self._result

    def analyze_ocr(self, raw_text: str) -> OcrProcessingResult:
        self.ocr_calls += 1
        self.ocr_inputs.append(raw_text)
        if self._error is not None:
            raise self._error
        return OcrProcessingResult(reconstructed_text=raw_text, analysis=self._result)


class FakeOcrModel:
    def __init__(self, result: AnalysisResult) -> None:
        self.result = result
        self.ocr_inputs: list[str] = []

    def analyze(self, text: str) -> AnalysisResult:
        raise AssertionError(f"image input must use analyze_ocr, got {text!r}")

    def analyze_ocr(self, raw_text: str):
        self.ocr_inputs.append(raw_text)
        return OcrProcessingResult(
            reconstructed_text="图片会议纪要\n\n- 确认范围",
            analysis=self.result,
        )


class FakeArchive:
    def __init__(self, url: str = "https://example.feishu.cn/file/box_1") -> None:
        self.url = url
        self.calls: list[tuple[AttachmentRef, Path, str | None]] = []

    def ensure_drive_url(
        self,
        attachment: AttachmentRef,
        local_path: Path,
        *,
        existing_url: str | None = None,
    ) -> str:
        self.calls.append((attachment, local_path, existing_url))
        return existing_url or self.url


class FailingArchive:
    def __init__(self) -> None:
        self.calls = 0

    def ensure_drive_url(
        self,
        attachment: AttachmentRef,
        local_path: Path,
        *,
        existing_url: str | None = None,
    ) -> str:
        del attachment, local_path, existing_url
        self.calls += 1
        raise AssertionError("V1 regular attachments must not call the Drive archive")


class FakeAttachmentDownloader:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[tuple[str, AttachmentRef, Path]] = []

    def download_attachment(self, record_id: str, attachment: AttachmentRef, destination: Path) -> Path:
        self.calls.append((record_id, attachment, destination))
        if self.error is not None:
            raise self.error
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text("token-only body", encoding="utf-8")
        return destination


class FakeLinkReader:
    def __init__(
        self,
        *,
        kind: LinkKind = LinkKind.GITHUB_REPOSITORY,
        text: str = "用途：构建智能体应用\n技术栈：Python",
    ) -> None:
        self.kind = kind
        self.text = text
        self.calls: list[str] = []

    def read(self, original_url: str) -> LinkReadResult:
        self.calls.append(original_url)
        final_url = {
            LinkKind.X: "https://x.com/example/status/123",
            LinkKind.WECHAT: "https://mp.weixin.qq.com/s/article-token",
        }.get(self.kind, "https://github.com/OpenAI/Agents/issues/42")
        return LinkReadResult(
            resolution=LinkResolution(
                original_url=original_url,
                final_url=final_url,
                kind=self.kind,
                github_repo="openai/agents" if self.kind is LinkKind.GITHUB_REPOSITORY else None,
            ),
            text=self.text,
            content_type="github" if self.kind is LinkKind.GITHUB_REPOSITORY else "html",
            title_hint="OpenAI Agents",
        )


class SymlinkDestinationDownloader:
    def __init__(self, source: Path) -> None:
        self.source = source
        self.calls: list[Path] = []

    def download_attachment(self, record_id: str, attachment: AttachmentRef, destination: Path) -> Path:
        del attachment
        self.calls.append(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.symlink_to(self.source)
        return destination


class OutsidePathDownloader:
    def __init__(self, outside_path: Path) -> None:
        self.outside_path = outside_path

    def download_attachment(self, record_id: str, attachment: AttachmentRef, destination: Path) -> Path:
        del record_id, attachment, destination
        self.outside_path.write_text("private source", encoding="utf-8")
        return self.outside_path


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


def test_github_link_is_analyzed_from_evidence_but_never_retained_as_body(
    fake_repo: FakeRepository,
    fake_model: FakeModel,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
):
    reader = FakeLinkReader()
    original_url = "https://short.example/github"
    record = KnowledgeRecord(
        id="rec_github",
        original_link=original_url,
        status=Status.PENDING,
    )

    outcome = process_record(
        record,
        fake_repo,
        fake_model,
        config=worker_config,
        clock=fake_clock,
        link_reader=reader,
    )

    assert outcome.status is Status.COMPLETED
    assert reader.calls == [original_url]
    model_input = "".join(fake_model.inputs)
    assert "用途：构建智能体应用" in model_input
    assert "技术栈：Python" in model_input
    assert outcome.record.original_link == original_url
    assert outcome.record.content_mode is ContentMode.SUMMARY_ONLY
    assert outcome.record.body_text is None


@pytest.mark.parametrize("kind", [LinkKind.X, LinkKind.WECHAT])
def test_existing_content_link_routes_keep_short_body_retention(
    kind: LinkKind,
    fake_repo: FakeRepository,
    fake_model: FakeModel,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
):
    reader = FakeLinkReader(kind=kind, text="短链接正文")
    outcome = process_record(
        KnowledgeRecord(
            id=f"rec_{kind.value}",
            original_link="https://short.example/content",
            status=Status.PENDING,
        ),
        fake_repo,
        fake_model,
        config=worker_config,
        clock=fake_clock,
        link_reader=reader,
    )

    assert outcome.status is Status.COMPLETED
    assert outcome.record.content_mode is ContentMode.FULL_TEXT
    assert outcome.record.body_text == "短链接正文"


def test_image_record_keeps_reconstruction_but_hashes_and_counts_raw_ocr(
    fake_repo: FakeRepository,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
):
    raw_ocr = "图片会议纪要\n确认范围"
    _patch_extract(monkeypatch, text=raw_ocr, content_type="image", title_hint="scan")
    model = FakeOcrModel(
        AnalysisResult(
            title_zh="会议纪要",
            summary_zh="范围已经确认。",
            key_points_zh=("确认范围",),
            topic_tags_zh=("项目",),
            follow_up_items_zh=("安排开发",),
            limitations_zh="",
        )
    )
    record = KnowledgeRecord(
        id="rec_image",
        attachment=AttachmentRef(name="scan.png", file_token="file_image"),
        allow_ai=True,
        status=Status.PENDING,
    )

    outcome = process_record(
        record,
        fake_repo,
        model,
        config=worker_config,
        clock=fake_clock,
    )

    assert outcome.status is Status.COMPLETED
    assert model.ocr_inputs == [raw_ocr]
    saved = fake_repo.saved_records[-1]
    assert saved.body_text == "图片会议纪要\n\n- 确认范围"
    assert saved.content_hash == content_hash(raw_ocr)
    assert saved.extracted_char_count == len(raw_ocr)


def test_long_image_ocr_does_not_keep_even_a_short_reconstruction(
    fake_repo: FakeRepository,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
):
    raw_ocr = "原" * 1501
    _patch_extract(monkeypatch, text=raw_ocr, content_type="image")
    model = FakeOcrModel(AnalysisResult(title_zh="长图", summary_zh="摘要"))
    record = KnowledgeRecord(
        id="rec_long_image",
        attachment=AttachmentRef(name="long.png", file_token="file_long"),
        allow_ai=True,
        status=Status.PENDING,
    )

    outcome = process_record(
        record, fake_repo, model, config=worker_config, clock=fake_clock
    )

    assert outcome.status is Status.COMPLETED
    assert outcome.record.content_mode is ContentMode.SUMMARY_ONLY
    assert outcome.record.body_text is None
    assert outcome.record.extracted_char_count == len(raw_ocr)


def test_ai_disabled_image_never_calls_model_or_saves_raw_ocr(
    fake_repo: FakeRepository,
    fake_model: FakeModel,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
):
    raw_ocr = "私有 OCR 原文"
    _patch_extract(monkeypatch, text=raw_ocr, content_type="image")
    record = KnowledgeRecord(
        id="rec_skipped_image",
        attachment=AttachmentRef(name="skip.png", file_token="file_skip"),
        allow_ai=False,
        status=Status.PENDING,
    )

    outcome = process_record(
        record, fake_repo, fake_model, config=worker_config, clock=fake_clock
    )

    assert outcome.status is Status.AI_SKIPPED
    assert fake_model.calls == 0
    assert fake_model.ocr_calls == 0
    assert outcome.record.body_text is None


def test_image_reconstruction_failure_retries_without_saving_raw_ocr(
    fake_repo: FakeRepository,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
):
    raw_ocr = "不能公开的 OCR 原文"
    _patch_extract(monkeypatch, text=raw_ocr, content_type="image")
    model = FakeModel(error=RetryableProcessingError("temporary model outage"))
    record = KnowledgeRecord(
        id="rec_failed_image",
        attachment=AttachmentRef(name="failed.png", file_token="file_failed"),
        allow_ai=True,
        status=Status.PENDING,
    )

    outcome = process_record(
        record, fake_repo, model, config=worker_config, clock=fake_clock
    )

    assert outcome.status is Status.RETRY_WAITING
    assert model.ocr_calls == 1
    assert outcome.record.body_text is None
    assert raw_ocr not in (outcome.record.error or "")


def test_old_completed_image_reprocesses_under_the_new_schema_version(
    fake_repo: FakeRepository,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
):
    raw_ocr = "旧图 OCR"
    _patch_extract(monkeypatch, text=raw_ocr, content_type="image")
    model = FakeOcrModel(AnalysisResult(title_zh="新标题", summary_zh="摘要"))
    record = KnowledgeRecord(
        id="rec_old_image",
        attachment=AttachmentRef(name="old.png", file_token="file_old"),
        allow_ai=True,
        status=Status.COMPLETED,
        content_hash=content_hash(raw_ocr),
        analysis_schema_version="v1",
        content_mode=ContentMode.FULL_TEXT,
        body_text="旧 OCR 正文",
    )

    outcome = process_record(
        record,
        fake_repo,
        model,
        config=replace(worker_config, analysis_schema_version="v2"),
        clock=fake_clock,
    )

    assert outcome.skipped_duplicate is False
    assert model.ocr_inputs == [raw_ocr]
    assert outcome.record.analysis_schema_version == "v2"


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


def test_duplicate_old_file_link_record_is_migrated_to_v1_summary_only(
    fake_repo: FakeRepository,
    fake_model: FakeModel,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
):
    text = "同样的文件内容"
    _patch_extract(monkeypatch, text=text, content_type="pdf")
    attachment = AttachmentRef(name="report.pdf", file_token="base-attachment-token")
    record = KnowledgeRecord(
        id="rec_1",
        attachment=attachment,
        allow_ai=True,
        status=Status.COMPLETED,
        content_hash=content_hash(text),
        analysis_schema_version="schema-v1",
        file_drive_url="https://example.feishu.cn/file/old-v2-link",
        content_mode=ContentMode.FILE_LINK_ONLY,
    )

    outcome = process_record(
        record,
        fake_repo,
        fake_model,
        config=worker_config,
        clock=fake_clock,
    )

    assert outcome.status is Status.COMPLETED
    assert outcome.skipped_duplicate is False
    assert fake_model.calls == 1
    assert outcome.record.attachment == attachment
    assert outcome.record.file_drive_url is None
    assert outcome.record.content_mode is ContentMode.SUMMARY_ONLY
    assert outcome.record.body_text is None
    assert fake_repo.saved_records[-1] == outcome.record


@pytest.mark.parametrize(
    ("content_type", "expected_mode", "expected_body", "expected_analysis_calls", "expected_ocr_calls"),
    [
        ("pdf", ContentMode.SUMMARY_ONLY, None, 1, 0),
        ("image", ContentMode.FULL_TEXT, "附件内容需要重新判断", 0, 1),
    ],
)
def test_attachment_without_content_mode_is_not_duplicate_short_circuited(
    content_type: str,
    expected_mode: ContentMode,
    expected_body: str | None,
    expected_analysis_calls: int,
    expected_ocr_calls: int,
    fake_repo: FakeRepository,
    fake_model: FakeModel,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
):
    text = "附件内容需要重新判断"
    _patch_extract(monkeypatch, text=text, content_type=content_type)
    attachment = AttachmentRef(name="report.pdf", file_token="base-attachment-token")
    record = KnowledgeRecord(
        id="rec_1",
        attachment=attachment,
        allow_ai=True,
        status=Status.COMPLETED,
        content_hash=content_hash(text),
        analysis_schema_version="schema-v1",
        file_drive_url=None,
        content_mode=None,
    )

    outcome = process_record(
        record,
        fake_repo,
        fake_model,
        config=worker_config,
        clock=fake_clock,
    )

    assert outcome.status is Status.COMPLETED
    assert outcome.skipped_duplicate is False
    assert fake_model.calls == expected_analysis_calls
    assert fake_model.ocr_calls == expected_ocr_calls
    assert outcome.record.attachment == attachment
    assert outcome.record.file_drive_url is None
    assert outcome.record.content_mode is expected_mode
    assert outcome.record.body_text == expected_body
    assert fake_repo.saved_records[-1] == outcome.record


def test_duplicate_v1_summary_only_file_still_short_circuits(
    fake_repo: FakeRepository,
    fake_model: FakeModel,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
):
    text = "已经符合 V1 的文件内容"
    _patch_extract(monkeypatch, text=text, content_type="pdf")
    attachment = AttachmentRef(name="report.pdf", file_token="base-attachment-token")
    record = KnowledgeRecord(
        id="rec_1",
        attachment=attachment,
        allow_ai=True,
        status=Status.COMPLETED,
        content_hash=content_hash(text),
        analysis_schema_version="schema-v1",
        file_drive_url=None,
        content_mode=ContentMode.SUMMARY_ONLY,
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


def test_null_switches_become_true_on_success(
    fake_model: FakeModel,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
):
    _patch_extract(monkeypatch, text="短正文", content_type="excerpt")
    fake_repo = FakeRepository(
        claim_result=KnowledgeRecord(
            id="rec_1",
            allow_ai=None,
            public_visible=None,
        )
    )
    record = KnowledgeRecord(
        id="rec_1",
        text_excerpt="短正文",
        allow_ai=None,
        public_visible=None,
    )

    outcome = process_record(
        record,
        fake_repo,
        fake_model,
        config=worker_config,
        clock=fake_clock,
    )

    assert outcome.record.allow_ai is True
    assert outcome.record.public_visible is True


def test_authoritative_claim_false_switches_override_stale_record(
    fake_model: FakeModel,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
):
    _patch_extract(monkeypatch, text="短正文", content_type="excerpt")
    fake_repo = FakeRepository(
        claim_result=KnowledgeRecord(
            id="rec_1",
            allow_ai=False,
            public_visible=False,
        )
    )
    stale_record = KnowledgeRecord(
        id="rec_1",
        text_excerpt="短正文",
        allow_ai=None,
        public_visible=True,
    )

    outcome = process_record(
        stale_record,
        fake_repo,
        fake_model,
        config=worker_config,
        clock=fake_clock,
    )

    assert fake_model.calls == 0
    assert outcome.status is Status.AI_SKIPPED
    assert outcome.record.allow_ai is False
    assert outcome.record.public_visible is False


def test_explicit_false_switches_are_not_overwritten(
    fake_repo: FakeRepository,
    fake_model: FakeModel,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
):
    _patch_extract(monkeypatch, text="短正文", content_type="excerpt")
    record = KnowledgeRecord(
        id="rec_1",
        text_excerpt="短正文",
        allow_ai=False,
        public_visible=False,
    )

    outcome = process_record(
        record,
        fake_repo,
        fake_model,
        config=worker_config,
        clock=fake_clock,
    )

    assert outcome.record.status is Status.AI_SKIPPED
    assert outcome.record.allow_ai is False
    assert outcome.record.public_visible is False


@pytest.mark.parametrize(
    ("text", "expected_body", "expected_mode"),
    [
        ("字" * 1500, "字" * 1500, ContentMode.FULL_TEXT),
        ("字" * 1501, None, ContentMode.SUMMARY_ONLY),
    ],
)
def test_retention_boundary_and_ai_title_writeback(
    text: str,
    expected_body: str | None,
    expected_mode: ContentMode,
    fake_repo: FakeRepository,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
):
    _patch_extract(monkeypatch, text=text, content_type="excerpt")
    fake_model = FakeModel(
        result=AnalysisResult(
            title_zh="AI 自动标题",
            summary_zh="总结",
        )
    )
    original_excerpt = "原始摘录"
    record = KnowledgeRecord(id="rec_1", text_excerpt=original_excerpt)

    outcome = process_record(
        record,
        fake_repo,
        fake_model,
        config=worker_config,
        clock=fake_clock,
    )

    completed = outcome.record
    assert completed.body_text == expected_body
    assert completed.content_mode is expected_mode
    assert completed.title == "AI 自动标题"
    assert completed.text_excerpt == original_excerpt


def test_retention_uses_normalized_text_before_decision(
    fake_repo: FakeRepository,
    fake_model: FakeModel,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
):
    raw_text = "字  字\r\n字"
    _patch_extract(monkeypatch, text=raw_text, content_type="excerpt")
    record = KnowledgeRecord(id="rec_1", text_excerpt="摘录")

    outcome = process_record(
        record,
        fake_repo,
        fake_model,
        config=worker_config,
        clock=fake_clock,
    )

    assert fake_model.inputs == ["字 字\n字"]
    assert outcome.record.body_text == "字 字\n字"
    assert outcome.record.content_mode is ContentMode.FULL_TEXT


def test_file_retention_keeps_base_attachment_and_clears_body_without_archive(
    fake_repo: FakeRepository,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    temp_path = tmp_path / "report.pdf"
    temp_path.write_text("文件正文", encoding="utf-8")
    _patch_extract(
        monkeypatch,
        text="文件正文",
        content_type="pdf",
        cleanup_paths=(temp_path,),
    )
    attachment = AttachmentRef(name="report.pdf", download_url="https://files.example/report.pdf")
    archive = FakeArchive()
    record = KnowledgeRecord(id="rec_1", attachment=attachment)

    outcome = process_record(
        record,
        fake_repo,
        FakeModel(),
        config=worker_config,
        clock=fake_clock,
        file_archive=archive,
    )

    completed = outcome.record
    assert archive.calls == []
    assert completed.body_text is None
    assert completed.file_drive_url is None
    assert completed.content_mode is ContentMode.SUMMARY_ONLY
    assert completed.attachment == attachment
    assert not temp_path.exists()


@pytest.mark.parametrize("drive_base_url", [None, "https://example.feishu.cn"])
def test_regular_file_is_summary_only_and_never_calls_archive(
    drive_base_url: str | None,
    fake_repo: FakeRepository,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
):
    if drive_base_url is None:
        monkeypatch.delenv("LARK_DRIVE_BASE_URL", raising=False)
    else:
        monkeypatch.setenv("LARK_DRIVE_BASE_URL", drive_base_url)
    _patch_extract(monkeypatch, text="文件正文", content_type="pdf")
    attachment = AttachmentRef(
        name="report.pdf",
        download_url="https://files.example/report.pdf",
        file_token="raw-base-attachment-token",
    )
    archive = FailingArchive()

    outcome = process_record(
        KnowledgeRecord(id="rec_1", attachment=attachment),
        fake_repo,
        FakeModel(),
        config=worker_config,
        clock=fake_clock,
        file_archive=archive,
    )

    assert outcome.status is Status.COMPLETED
    assert outcome.record.title == "AI标题"
    assert outcome.record.summary_zh == "总结"
    assert outcome.record.body_text is None
    assert outcome.record.file_drive_url is None
    assert outcome.record.content_mode is ContentMode.SUMMARY_ONLY
    assert outcome.record.attachment == attachment
    assert archive.calls == 0


def test_token_only_attachment_uses_injected_downloader_without_archiving(
    fake_repo: FakeRepository,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
):
    attachment = AttachmentRef(name="notes.txt", file_token="opaque-token")
    downloader = FakeAttachmentDownloader()
    archive = FakeArchive()

    outcome = process_record(
        KnowledgeRecord(id="rec_1", attachment=attachment),
        fake_repo,
        FakeModel(),
        config=worker_config,
        clock=fake_clock,
        attachment_downloader=downloader,
        file_archive=archive,
    )

    assert outcome.status is Status.COMPLETED
    assert downloader.calls[0][0] == "rec_1"
    assert downloader.calls[0][1] == attachment
    assert downloader.calls[0][2].parent == Path(worker_config.temp_dir) / "rec_1"
    assert outcome.record.summary_zh == "总结"
    assert outcome.record.body_text is None
    assert outcome.record.content_mode is ContentMode.SUMMARY_ONLY
    assert outcome.record.file_drive_url is None
    assert outcome.record.attachment == attachment
    assert archive.calls == []
    assert not downloader.calls[0][2].exists()


def test_attachment_download_failure_is_bounded_and_saved_as_retry(
    fake_repo: FakeRepository,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
):
    downloader = FakeAttachmentDownloader(error=RuntimeError("private download detail"))

    outcome = process_record(
        KnowledgeRecord(
            id="rec_1",
            attachment=AttachmentRef(name="notes.txt", file_token="opaque-token"),
        ),
        fake_repo,
        FakeModel(),
        config=worker_config,
        clock=fake_clock,
        attachment_downloader=downloader,
    )

    assert outcome.status is Status.RETRY_WAITING
    assert outcome.record.error == "failed to download attachment"
    assert fake_repo.saved_records[-1] == outcome.record


def test_attachment_download_and_error_writeback_failure_is_bounded_and_redacted(
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
):
    repository = FailingSaveRepository()
    downloader = FakeAttachmentDownloader(error=RuntimeError("private download detail"))

    outcome = process_record(
        KnowledgeRecord(
            id="rec_1",
            attachment=AttachmentRef(name="notes.txt", file_token="opaque-token"),
        ),
        repository,
        FakeModel(),
        config=worker_config,
        clock=fake_clock,
        attachment_downloader=downloader,
    )

    assert outcome.status is Status.RETRY_WAITING
    assert outcome.record.error == "failed to download attachment"
    assert "private" not in (outcome.record.error or "")
    assert repository.saved_records[-1] == outcome.record


def test_completed_writeback_failure_is_not_swallowed(
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
):
    repository = FailingSaveRepository()

    with pytest.raises(RuntimeError, match="record=private"):
        process_record(
            KnowledgeRecord(id="rec_1", text_excerpt="摘录"),
            repository,
            FakeModel(),
            config=worker_config,
            clock=fake_clock,
        )


def test_permanent_error_writeback_failure_is_bounded_and_redacted(
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
):
    repository = FailingSaveRepository()
    model = FakeModel(error=PermanentProcessingError("attachment parse failed"))

    outcome = process_record(
        KnowledgeRecord(id="rec_1", text_excerpt="摘录"),
        repository,
        model,
        config=worker_config,
        clock=fake_clock,
    )

    assert outcome.status is Status.FAILED
    assert outcome.record.error == "attachment parse failed"
    assert "record=private" not in (outcome.record.error or "")


def test_record_id_traversal_is_rejected_before_attachment_download(
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
):
    downloader = FakeAttachmentDownloader()

    outcome = process_record(
        KnowledgeRecord(
            id="../escape",
            attachment=AttachmentRef(name="notes.txt", file_token="opaque-token"),
        ),
        FakeRepository(),
        FakeModel(),
        config=worker_config,
        clock=fake_clock,
        attachment_downloader=downloader,
    )

    assert outcome.status is Status.FAILED
    assert outcome.record.error == "record temporary directory is invalid"
    assert downloader.calls == []


@pytest.mark.parametrize("record_id", [".", "..", "foo/..", "foo/bar", r"foo\bar"])
def test_record_id_path_components_are_rejected_before_attachment_download(
    record_id: str,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
):
    downloader = FakeAttachmentDownloader()

    outcome = process_record(
        KnowledgeRecord(
            id=record_id,
            attachment=AttachmentRef(name="notes.txt", file_token="opaque-token"),
        ),
        FakeRepository(),
        FakeModel(),
        config=worker_config,
        clock=fake_clock,
        attachment_downloader=downloader,
    )

    assert outcome.status is Status.FAILED
    assert outcome.record.error == "record temporary directory is invalid"
    assert downloader.calls == []


def test_record_temp_symlink_escape_is_rejected_before_attachment_download(
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    tmp_path: Path,
):
    temp_root = Path(worker_config.temp_dir)
    temp_root.mkdir(parents=True)
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    (temp_root / "rec_1").symlink_to(outside_dir, target_is_directory=True)
    downloader = FakeAttachmentDownloader()

    outcome = process_record(
        KnowledgeRecord(
            id="rec_1",
            attachment=AttachmentRef(name="notes.txt", file_token="opaque-token"),
        ),
        FakeRepository(),
        FakeModel(),
        config=worker_config,
        clock=fake_clock,
        attachment_downloader=downloader,
    )

    assert outcome.status is Status.FAILED
    assert outcome.record.error == "record temporary directory is invalid"
    assert downloader.calls == []
    assert not (outside_dir / "notes.txt").exists()


def test_symlinked_download_destination_is_rejected_without_reading_outside_file(
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    tmp_path: Path,
):
    outside_file = tmp_path / "outside.txt"
    outside_file.write_text("private source", encoding="utf-8")
    downloader = SymlinkDestinationDownloader(outside_file)
    model = FakeModel()

    outcome = process_record(
        KnowledgeRecord(
            id="rec_1",
            attachment=AttachmentRef(name="notes.txt", file_token="opaque-token"),
        ),
        FakeRepository(),
        model,
        config=worker_config,
        clock=fake_clock,
        attachment_downloader=downloader,
        file_archive=FakeArchive(),
    )

    assert outcome.status is Status.RETRY_WAITING
    assert outcome.record.error == "attachment download did not stay inside worker temp directory"
    assert model.calls == 0
    assert outside_file.read_text(encoding="utf-8") == "private source"


def test_downloader_returning_outside_path_is_rejected_with_bounded_error(
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    tmp_path: Path,
):
    outside_path = tmp_path / "outside.txt"
    downloader = OutsidePathDownloader(outside_path)

    outcome = process_record(
        KnowledgeRecord(
            id="rec_1",
            attachment=AttachmentRef(name="notes.txt", file_token="opaque-token"),
        ),
        FakeRepository(),
        FakeModel(),
        config=worker_config,
        clock=fake_clock,
        attachment_downloader=downloader,
    )

    assert outcome.status is Status.RETRY_WAITING
    assert outcome.record.error == "attachment download did not stay inside worker temp directory"
    assert str(outside_path) not in (outcome.record.error or "")


def test_file_completes_without_archive_and_cleans_temp_path(
    fake_repo: FakeRepository,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    temp_path = tmp_path / "private-report.pdf"
    temp_path.write_text("文件正文", encoding="utf-8")
    _patch_extract(
        monkeypatch,
        text="文件正文",
        content_type="pdf",
        cleanup_paths=(temp_path,),
    )
    record = KnowledgeRecord(
        id="rec_1",
        attachment=AttachmentRef(name="report.pdf", download_url="https://files.example/report.pdf"),
    )

    outcome = process_record(
        record,
        fake_repo,
        FakeModel(),
        config=worker_config,
        clock=fake_clock,
    )

    assert outcome.status is Status.COMPLETED
    assert str(temp_path) not in (outcome.record.error or "")
    assert outcome.record.body_text is None
    assert outcome.record.file_drive_url is None
    assert outcome.record.content_mode is ContentMode.SUMMARY_ONLY
    assert not temp_path.exists()


@pytest.mark.parametrize(
    ("previous_mode", "new_text", "new_content_type", "expected_body", "expected_url"),
    [
        (ContentMode.FULL_TEXT, "字" * 1501, "excerpt", None, None),
        (ContentMode.FILE_LINK_ONLY, "摘录", "excerpt", "摘录", None),
        (ContentMode.FULL_TEXT, "文件正文", "pdf", None, None),
    ],
)
def test_reprocessing_clears_mutually_exclusive_retention_fields(
    previous_mode: ContentMode,
    new_text: str,
    new_content_type: str,
    expected_body: str | None,
    expected_url: str | None,
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    fake_repo = FakeRepository()
    cleanup_paths: tuple[Path, ...] = ()
    attachment = None
    archive = None
    if new_content_type == "pdf":
        temp_path = tmp_path / "new.pdf"
        temp_path.write_text(new_text, encoding="utf-8")
        cleanup_paths = (temp_path,)
        attachment = AttachmentRef(name="new.pdf", download_url="https://files.example/new.pdf")
        archive = FakeArchive("https://example.feishu.cn/file/new")
    _patch_extract(
        monkeypatch,
        text=new_text,
        content_type=new_content_type,
        cleanup_paths=cleanup_paths,
    )
    record = KnowledgeRecord(
        id="rec_1",
        text_excerpt=None if attachment else "摘录",
        attachment=attachment,
        body_text="旧正文",
        file_drive_url=(
            "https://example.feishu.cn/file/old"
            if previous_mode is ContentMode.FILE_LINK_ONLY
            else None
        ),
        content_mode=previous_mode,
        content_hash="old-hash",
        analysis_schema_version="old-schema",
    )

    outcome = process_record(
        record,
        fake_repo,
        FakeModel(),
        config=worker_config,
        clock=fake_clock,
        file_archive=archive,
    )

    assert outcome.record.body_text == expected_body
    assert outcome.record.file_drive_url == expected_url
    assert outcome.record.content_mode in {
        ContentMode.FULL_TEXT if expected_body is not None else None,
        ContentMode.SUMMARY_ONLY if expected_body is None and expected_url is None else None,
        ContentMode.FILE_LINK_ONLY if expected_url is not None else None,
    }


def test_file_retry_does_not_archive_or_preserve_drive_link(
    fake_clock: FakeClock,
    worker_config: WorkerConfig,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    file_dir = tmp_path / "files"
    file_dir.mkdir(parents=True)
    first_path = file_dir / "first.pdf"
    first_path.write_text("文件正文", encoding="utf-8")
    archive = FakeArchive()
    _patch_extract(monkeypatch, text="文件正文", content_type="pdf", cleanup_paths=(first_path,))
    attachment = AttachmentRef(name="report.pdf", download_url="https://files.example/report.pdf")
    repository = FakeRepository()
    first = process_record(
        KnowledgeRecord(id="rec_1", attachment=attachment),
        repository,
        FakeModel(error=RetryableProcessingError("temporary model failure")),
        config=worker_config,
        clock=fake_clock,
        file_archive=archive,
    )

    assert first.status is Status.RETRY_WAITING
    assert first.record.file_drive_url is None
    assert first.record.content_mode is None

    file_dir.mkdir(parents=True)
    second_path = file_dir / "second.pdf"
    second_path.write_text("文件正文", encoding="utf-8")
    _patch_extract(monkeypatch, text="文件正文", content_type="pdf", cleanup_paths=(second_path,))
    second = process_record(
        replace(
            first.record,
            retry_after=fake_clock.utcnow() - timedelta(seconds=1),
        ),
        repository,
        FakeModel(),
        config=worker_config,
        clock=fake_clock,
        file_archive=archive,
    )

    assert second.status is Status.COMPLETED
    assert second.record.file_drive_url is None
    assert second.record.content_mode is ContentMode.SUMMARY_ONLY
    assert archive.calls == []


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
