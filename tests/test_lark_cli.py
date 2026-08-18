from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from knowledge_worker.domain import AttachmentRef, KnowledgeRecord, Status
from knowledge_worker.errors import PermanentProcessingError, RetryableProcessingError
from knowledge_worker.lark_cli import (
    LarkCliRepository,
    _serialize_record_fields,
    parse_record,
)
from knowledge_worker.retention import ContentMode


def test_parse_record_maps_base_fields_without_exposing_full_text() -> None:
    record = parse_record(
        {
            "record_id": "rec_1",
            "fields": {
                "资料标题": "Sample",
                "状态": "Pending",
                "文本摘录": "copy",
                "允许 AI 分析": True,
                "收集时间": "2026-08-17T10:00:00Z",
            },
        }
    )

    assert record.id == "rec_1"
    assert record.title == "Sample"
    assert record.status == Status.PENDING
    assert record.text_excerpt == "copy"
    assert record.allow_ai is True
    assert record.captured_at == datetime(2026, 8, 17, 10, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(None, None), (False, False), (True, True)],
)
def test_parse_record_preserves_optional_checkbox_state(raw, expected) -> None:
    record = parse_record(
        {
            "record_id": "rec_1",
            "fields": {"允许 AI 分析": raw, "公开展示": raw},
        }
    )

    assert record.allow_ai is expected
    assert record.public_visible is expected


def test_serialize_record_writes_and_clears_v12_managed_fields() -> None:
    attachment = AttachmentRef(
        name="report.pdf",
        download_url="https://files.example/report.pdf",
        file_token="base-attachment-token",
    )
    record = KnowledgeRecord(
        id="rec_1",
        status=Status.COMPLETED,
        attachment=attachment,
        body_text=None,
        file_drive_url=None,
        content_mode=ContentMode.SUMMARY_ONLY,
        public_visible=True,
        allow_ai=True,
    )

    fields = _serialize_record_fields(record)

    assert fields["正文"] is None
    assert fields["文件云盘链接"] is None
    assert fields["内容保留模式"] == ["summary_only"]
    assert fields["公开展示"] is True
    assert fields["附件"] == [
        {
            "name": "report.pdf",
            "url": "https://files.example/report.pdf",
            "file_token": "base-attachment-token",
        }
    ]


def test_parse_record_maps_base_millisecond_timestamps() -> None:
    record = parse_record(
        {
            "record_id": "rec_1",
            "fields": {
                "状态": "Processing",
                "锁定时间": 1786968000000,
            },
        }
    )

    assert record.lock_time == datetime(2026, 8, 17, 12, 0, tzinfo=UTC)


def test_parse_record_maps_attachment_fields_to_attachment_ref() -> None:
    attachments = [
        {
            "name": "first.pdf",
            "url": "https://files.example/first.pdf",
            "type": "application/pdf",
            "file_token": "file_tok_1",
            "size": 1234,
        },
        {
            "name": "second.xlsx",
            "url": "https://files.example/second.xlsx",
            "type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "file_token": "file_tok_2",
            "size": 2345,
        },
        {
            "name": "third.png",
            "url": "https://files.example/third.png",
            "type": "image/png",
            "file_token": "file_tok_3",
            "size": 3456,
        },
    ]

    record = parse_record(
        {"record_id": "rec_multi", "fields": {"附件": attachments}}
    )
    fields = _serialize_record_fields(record)
    single_record = parse_record(
        {"record_id": "rec_single", "fields": {"附件": attachments[0]}}
    )

    assert record.attachments == tuple(
        AttachmentRef(
            name=item["name"],
            download_url=item["url"],
            content_type=item["type"],
            file_token=item["file_token"],
            size=item["size"],
        )
        for item in attachments
    )
    assert record.attachment == record.attachments[0]
    assert fields["附件"] == attachments
    assert single_record.attachments == (record.attachments[0],)
    assert single_record.attachment == record.attachments[0]


def test_parse_record_handles_sparse_and_invalid_values_defensively() -> None:
    record = parse_record(
        {
            "record_id": "rec_3",
            "fields": {
                "状态": "Unknown",
                "允许 AI 分析": "true",
                "重试次数": "x",
                "关键观点": "not-a-list",
                "附件": {},
            },
        }
    )

    assert record.id == "rec_3"
    assert record.status == "Unknown"
    assert record.allow_ai is True
    assert record.retry_count == 0
    assert record.key_points_zh == ("not-a-list",)
    assert record.attachment is None


def test_list_pending_uses_limit_and_parses_records() -> None:
    calls: list[tuple[list[str], dict[str, str] | None]] = []
    app_token = "secret-app-token"

    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        calls.append((args, env))
        return {
            "items": [
                {"record_id": "rec_1", "fields": {"状态": "Pending"}},
                {"record_id": "rec_2", "fields": {"状态": "Retry waiting"}},
            ]
        }

    repo = LarkCliRepository(
        app_id="app_id",
        app_token=app_token,
        table_id="tbl",
        runner=runner,
    )

    records = repo.list_pending(limit=2)

    assert [record.id for record in records] == ["rec_1", "rec_2"]
    assert calls == [
        (
            [
                "api",
                "GET",
                "/open-apis/bitable/v1/apps/app_id/tables/tbl/records",
            ],
            {"LARK_APP_TOKEN": app_token},
        )
    ]
    assert app_token not in calls[0][0]


def test_list_pending_follows_page_tokens_until_it_finds_eligible_records() -> None:
    payloads: list[dict[str, object] | None] = []

    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        del args, env
        payloads.append(payload)
        if len(payloads) == 1:
            return {
                "data": {
                    "items": [
                        {"record_id": "done", "fields": {"状态": "Completed"}}
                    ],
                    "page_token": "next-page",
                    "has_more": True,
                }
            }
        return {
            "data": {
                "items": [
                    {"record_id": "pending", "fields": {"状态": "Pending"}}
                ],
                "has_more": False,
            }
        }

    repo = LarkCliRepository(
        app_id="app_id",
        app_token="secret-app-token",
        table_id="tbl",
        runner=runner,
    )

    assert [record.id for record in repo.list_pending(limit=1)] == ["pending"]
    assert payloads == [{"page_size": 1}, {"page_size": 1, "page_token": "next-page"}]


def test_list_due_records_includes_processing_snapshots_for_stale_lock_recovery() -> None:
    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        del env, payload
        assert args[1] == "GET"
        return {
            "items": [
                {
                    "record_id": "active",
                    "fields": {
                        "状态": "Processing",
                        "锁定时间": "2026-08-18T01:00:00Z",
                        "收集时间": "2026-08-18T01:00:00Z",
                    },
                },
                {
                    "record_id": "stale",
                    "fields": {
                        "状态": "Processing",
                        "锁定时间": "2026-08-17T00:00:00Z",
                        "收集时间": "2026-08-17T00:00:00Z",
                    },
                },
                {
                    "record_id": "pending",
                    "fields": {
                        "状态": "Pending",
                        "收集时间": "2026-08-16T00:00:00Z",
                    },
                },
            ]
        }

    repo = LarkCliRepository(
        app_id="app_id",
        app_token="secret-app-token",
        table_id="tbl",
        runner=runner,
    )

    records = repo.list_due_records(
        now=datetime(2026, 8, 18, 2, 0, tzinfo=UTC),
        limit=3,
    )

    assert [record.id for record in records] == ["pending", "stale", "active"]


def test_runner_receives_token_only_in_environment() -> None:
    calls: list[tuple[list[str], dict[str, str], dict[str, object] | None]] = []
    app_token = "secret-app-token"

    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        calls.append((args, env, payload))
        return {"record": {"record_id": "rec_1", "fields": {"状态": "Processing"}}}

    repo = LarkCliRepository(
        app_id="app_id",
        app_token=app_token,
        table_id="tbl",
        runner=runner,
    )

    repo.update("rec_1", {"状态": "Processing"})

    args, env, payload = calls[0]
    assert app_token not in args
    assert app_token not in str(payload)
    assert env == {"LARK_APP_TOKEN": app_token}


def test_cli_failure_does_not_expose_token_in_error() -> None:
    app_token = "secret-app-token"

    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        raise RuntimeError(f"temporary network failure for {app_token}")

    repo = LarkCliRepository(
        app_id="app_id",
        app_token=app_token,
        table_id="tbl",
        runner=runner,
    )

    with pytest.raises(RetryableProcessingError) as exc_info:
        repo.update("rec_1", {"状态": "Failed"})

    assert app_token not in str(exc_info.value)
    assert exc_info.value.__cause__ is None


def test_claim_updates_processing_fields() -> None:
    calls: list[tuple[list[str], dict[str, object] | None]] = []

    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        calls.append((args, payload))
        if args[1] == "GET":
            return {"record": {"record_id": "rec_1", "fields": {"状态": "Pending"}}}
        return {
            "record": {
                "record_id": "rec_1",
                "fields": {"状态": "Processing", "运行 ID": "run_1"},
            }
        }

    repo = LarkCliRepository(
        app_id="app_id",
        app_token="secret-app-token",
        table_id="tbl",
        runner=runner,
    )
    lock_time = datetime(2026, 8, 17, 12, 0, tzinfo=UTC)

    claimed = repo.claim(
        KnowledgeRecord(id="rec_1", status=Status.PENDING),
        "run_1",
        lock_time,
    )

    assert claimed is not None
    assert calls == [
        (
            [
                "api",
                "GET",
                "/open-apis/bitable/v1/apps/app_id/tables/tbl/records/rec_1",
            ],
            None,
        ),
        (
            [
                "api",
                "PUT",
                "/open-apis/bitable/v1/apps/app_id/tables/tbl/records/rec_1",
            ],
            {
                "fields": {
                    "状态": "Processing",
                    "运行 ID": "run_1",
                    "锁定时间": 1786968000000,
                }
            },
        )
    ]


def test_claim_refuses_active_processing_lock_without_patching() -> None:
    calls: list[tuple[list[str], dict[str, object] | None]] = []

    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        calls.append((args, payload))
        return {
            "record": {
                "record_id": "rec_1",
                "fields": {
                    "状态": "Processing",
                    "运行 ID": "run_other",
                    "锁定时间": "2026-08-17T12:01:00Z",
                },
            }
        }

    repo = LarkCliRepository(
        app_id="app_id",
        app_token="secret-app-token",
        table_id="tbl",
        runner=runner,
    )
    lock_time = datetime(2026, 8, 17, 12, 0, tzinfo=UTC)

    claimed = repo.claim(
        KnowledgeRecord(id="rec_1", status=Status.PENDING),
        "run_1",
        lock_time,
    )

    assert claimed is None
    assert calls == [
        (
            [
                "api",
                "GET",
                "/open-apis/bitable/v1/apps/app_id/tables/tbl/records/rec_1",
            ],
            None,
        )
    ]


def test_claim_refuses_patch_result_that_does_not_return_requested_run_id() -> None:
    calls: list[tuple[list[str], dict[str, object] | None]] = []

    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        calls.append((args, payload))
        if args[1] == "GET":
            return {"record": {"record_id": "rec_1", "fields": {"状态": "Pending"}}}
        return {
            "record": {
                "record_id": "rec_1",
                "fields": {"状态": "Processing", "运行 ID": "run_other"},
            }
        }

    repo = LarkCliRepository(
        app_id="app_id",
        app_token="secret-app-token",
        table_id="tbl",
        runner=runner,
    )
    lock_time = datetime(2026, 8, 17, 12, 0, tzinfo=UTC)

    claimed = repo.claim(
        KnowledgeRecord(id="rec_1", status=Status.PENDING),
        "run_1",
        lock_time,
    )

    assert claimed is None
    assert [call[0][1] for call in calls] == ["GET", "PUT"]


def test_update_passes_fields_as_json_payload() -> None:
    calls: list[tuple[list[str], dict[str, object] | None]] = []

    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        calls.append((args, payload))
        return {"record": {"record_id": "rec_1", "fields": {"状态": "Processing"}}}

    repo = LarkCliRepository(
        app_id="app_id",
        app_token="secret-app-token",
        table_id="tbl",
        runner=runner,
    )

    repo.update("rec_1", {"状态": "Processing", "运行 ID": "run_1"})

    assert calls == [
        (
            [
                "api",
                "PUT",
                "/open-apis/bitable/v1/apps/app_id/tables/tbl/records/rec_1",
            ],
            {"fields": {"状态": "Processing", "运行 ID": "run_1"}},
        )
    ]


def test_save_record_emits_cleared_analysis_fields_as_nulls_and_empty_lists() -> None:
    calls: list[tuple[list[str], dict[str, object] | None]] = []

    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        calls.append((args, payload))
        return {"record": {"record_id": "rec_1", "fields": {"状态": "Failed"}}}

    repo = LarkCliRepository(
        app_id="app_id",
        app_token="secret-app-token",
        table_id="tbl",
        runner=runner,
    )

    repo.save_record(
        KnowledgeRecord(
            id="rec_1",
            status=Status.FAILED,
            summary_zh=None,
            key_points_zh=(),
            topic_tags_zh=(),
            follow_up_items_zh=(),
            limitations_zh=None,
            analyzed_at=None,
            analysis_schema_version=None,
        )
    )

    assert calls == [
        (
            [
                "api",
                "PUT",
                "/open-apis/bitable/v1/apps/app_id/tables/tbl/records/rec_1",
            ],
            {
                "fields": {
                    "状态": "Failed",
                    "正文": None,
                    "文件云盘链接": None,
                    "内容保留模式": None,
                    "重试次数": 0,
                    "运行 ID": None,
                    "下次重试时间": None,
                    "锁定时间": None,
                    "错误信息": None,
                    "中文摘要": None,
                    "关键观点": None,
                    "主题标签": None,
                    "待办/后续研究": None,
                    "局限性说明": None,
                    "分析时间": None,
                    "分析结构版本": None,
                }
            },
        )
    ]


def test_download_attachment_writes_bytes_to_destination(tmp_path: Path) -> None:
    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        return {"content": "aGVsbG8="}

    repo = LarkCliRepository(
        app_id="app_id",
        app_token="secret-app-token",
        table_id="tbl",
        runner=runner,
    )
    destination = tmp_path / "downloaded.txt"

    repo.download_attachment(
        AttachmentRef(name="downloaded.txt", file_token="file_tok_1"),
        destination,
    )

    assert destination.read_bytes() == b"hello"


def test_download_attachment_accepts_cli_metadata_after_binary_output(
    tmp_path: Path,
) -> None:
    calls: list[list[str]] = []

    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        del env, payload
        calls.append(args)
        output = Path(args[args.index("--output") + 1])
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"hello")
        return {
            "content_type": "text/plain",
            "saved_path": str(output),
            "size_bytes": 5,
        }

    repo = LarkCliRepository(
        app_id="app_id",
        app_token="secret-app-token",
        table_id="tbl",
        runner=runner,
    )
    destination = tmp_path / "downloaded.txt"

    returned = repo.download_attachment(
        AttachmentRef(name="downloaded.txt", file_token="opaque-token"),
        destination,
    )

    assert returned == destination
    assert destination.read_bytes() == b"hello"
    assert calls[0] == [
        "api",
        "GET",
        "/open-apis/drive/v1/medias/opaque-token/download",
        "--as",
        "user",
        "--output",
        str(destination),
        "--format",
        "json",
    ]


def test_download_attachment_metadata_mismatch_cleans_requested_output(
    tmp_path: Path,
) -> None:
    destination = tmp_path / "downloaded.txt"
    wrong_path = tmp_path / "other.txt"

    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        del env, payload
        output = Path(args[args.index("--output") + 1])
        output.write_bytes(b"hello")
        return {
            "content_type": "text/plain",
            "saved_path": str(wrong_path),
            "size_bytes": 5,
        }

    repo = LarkCliRepository(
        app_id="app_id",
        app_token="secret-app-token",
        table_id="tbl",
        runner=runner,
    )

    with pytest.raises(RetryableProcessingError, match="requested file"):
        repo.download_attachment(
            AttachmentRef(name="downloaded.txt", file_token="opaque-token"),
            destination,
        )

    assert not destination.exists()


def test_download_attachment_metadata_mismatch_cleans_verified_saved_path(
    tmp_path: Path,
) -> None:
    destination = tmp_path / "requested.txt"
    saved_path = tmp_path / "cli-saved.txt"

    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        del args, env, payload
        saved_path.write_bytes(b"hello")
        return {
            "content_type": "text/plain",
            "saved_path": str(saved_path),
            "size_bytes": 5,
        }

    repo = LarkCliRepository(
        app_id="app_id",
        app_token="secret-app-token",
        table_id="tbl",
        runner=runner,
    )

    with pytest.raises(RetryableProcessingError, match="local file"):
        repo.download_attachment(
            AttachmentRef(name="requested.txt", file_token="opaque-token"),
            destination,
        )

    assert not saved_path.exists()


def test_download_attachment_metadata_mismatch_does_not_delete_external_saved_path(
    tmp_path: Path,
) -> None:
    destination = tmp_path / "requested" / "requested.txt"
    external_path = tmp_path / "external" / "cli-saved.txt"

    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        del args, env, payload
        external_path.parent.mkdir(parents=True, exist_ok=True)
        external_path.write_bytes(b"hello")
        return {
            "content_type": "text/plain",
            "saved_path": str(external_path),
            "size_bytes": 5,
        }

    repo = LarkCliRepository(
        app_id="app_id",
        app_token="secret-app-token",
        table_id="tbl",
        runner=runner,
    )

    with pytest.raises(RetryableProcessingError, match="local file"):
        repo.download_attachment(
            AttachmentRef(name="requested.txt", file_token="opaque-token"),
            destination,
        )

    assert external_path.exists()


def test_download_attachment_size_mismatch_cleans_requested_file(
    tmp_path: Path,
) -> None:
    destination = tmp_path / "requested.txt"

    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        del env, payload
        output = Path(args[args.index("--output") + 1])
        output.write_bytes(b"hello")
        return {
            "content_type": "text/plain",
            "saved_path": str(output),
            "size_bytes": 99,
        }

    repo = LarkCliRepository(
        app_id="app_id",
        app_token="secret-app-token",
        table_id="tbl",
        runner=runner,
    )

    with pytest.raises(RetryableProcessingError, match="requested file"):
        repo.download_attachment(
            AttachmentRef(name="requested.txt", file_token="opaque-token"),
            destination,
        )

    assert not destination.exists()


@pytest.mark.parametrize(
    ("stderr", "error_type"),
    [
        ("missing source file", PermanentProcessingError),
        ("invalid source url", PermanentProcessingError),
        ("temporary network failure", RetryableProcessingError),
    ],
)
def test_non_zero_exit_is_classified_by_source_error(stderr: str, error_type: type[Exception]) -> None:
    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        raise RuntimeError(stderr)

    repo = LarkCliRepository(
        app_id="app_id",
        app_token="secret-app-token",
        table_id="tbl",
        runner=runner,
    )

    with pytest.raises(error_type):
        repo.update("rec_1", {"状态": "Failed"})
