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


def test_parse_record_normalizes_lark_markdown_hyperlink_to_url() -> None:
    record = parse_record(
        {
            "record_id": "rec_link",
            "fields": {
                "原始链接": "[Example article](https://example.com/article?id=1)",
            },
        }
    )

    assert record.original_link == "https://example.com/article?id=1"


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
    assert "附件" not in fields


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
    assert "附件" not in _serialize_record_fields(record)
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
                "base", "+record-list", "--base-token", "app_id", "--table-id", "tbl",
                "--format", "json", "--limit", "2", "--offset", "0", "--as", "user",
            ],
            {"LARK_APP_TOKEN": app_token},
        )
    ]
    assert app_token not in calls[0][0]


def test_list_pending_recovers_from_transient_cli_transport_eof() -> None:
    attempts = 0

    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        nonlocal attempts
        del args, env, payload
        attempts += 1
        if attempts == 1:
            raise RuntimeError(
                'API call failed: Get "https://open.feishu.cn/open-apis/...": EOF'
            )
        return {
            "items": [
                {"record_id": "rec_1", "fields": {"状态": "Pending"}},
            ]
        }

    repo = LarkCliRepository(
        app_id="app_id",
        app_token="secret-app-token",
        table_id="tbl",
        runner=runner,
        sleeper=lambda delay: None,
    )

    records = repo.list_pending(limit=1)

    assert [record.id for record in records] == ["rec_1"]
    assert attempts == 2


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
    assert payloads == [None, None]


def test_list_due_records_includes_processing_snapshots_for_stale_lock_recovery() -> None:
    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        del env, payload
        assert args[1] == "+record-list"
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


def test_cli_transport_failure_keeps_a_safe_reason() -> None:
    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        del args, env, payload
        raise RuntimeError(
            'API call failed: Get "https://open.feishu.cn/open-apis/...": EOF'
        )

    repo = LarkCliRepository(
        app_id="app_id",
        app_token="secret-app-token",
        table_id="tbl",
        runner=runner,
        sleeper=lambda delay: None,
    )

    with pytest.raises(RetryableProcessingError, match="transport failure"):
        repo.update("rec_1", {"状态": "Failed"})


def test_claim_updates_processing_fields() -> None:
    calls: list[tuple[list[str], dict[str, object] | None]] = []

    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        calls.append((args, payload))
        if args[1] == "+record-get":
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
            ["base", "+record-get", "--base-token", "app_id", "--table-id", "tbl",
             "--record-id", "rec_1", "--format", "json", "--as", "user"],
            None,
        ),
        (
            ["base", "+record-upsert", "--base-token", "app_id", "--table-id", "tbl",
             "--record-id", "rec_1", "--json",
             '{"状态":["Processing"],"运行 ID":"run_1","锁定时间":"2026-08-17 12:00"}',
             "--format", "json", "--as", "user"],
            None,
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
            ["base", "+record-get", "--base-token", "app_id", "--table-id", "tbl",
             "--record-id", "rec_1", "--format", "json", "--as", "user"],
            None,
        )
    ]


def test_claim_refuses_patch_result_that_does_not_return_requested_run_id() -> None:
    calls: list[tuple[list[str], dict[str, object] | None]] = []

    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        calls.append((args, payload))
        if args[1] == "+record-get":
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
    assert [call[0][1] for call in calls] == ["+record-get", "+record-upsert"]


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
            ["base", "+record-upsert", "--base-token", "app_id", "--table-id", "tbl",
             "--record-id", "rec_1", "--json",
             '{"状态":["Processing"],"运行 ID":"run_1"}',
             "--format", "json", "--as", "user"],
            None,
        )
    ]


def test_update_retries_get_when_summary_has_replication_delay() -> None:
    get_count = 0
    sleeps: list[float] = []

    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        nonlocal get_count
        if args[1] == "+record-upsert":
            return {"data": {"updated": True, "record": {"update": {"运行 ID": "run_1"}}}}
        if args[1] == "+record-get":
            get_count += 1
            if get_count == 1:
                return {"record": {"record_id": "rec_1", "fields": {"状态": "Pending", "运行 ID": "run_old"}}}
            return {"record": {"record_id": "rec_1", "fields": {"状态": "Processing", "运行 ID": "run_1"}}}
        raise AssertionError(f"unexpected command: {args}")

    repo = LarkCliRepository(
        app_id="app_id",
        app_token="secret-app-token",
        table_id="tbl",
        runner=runner,
        sleeper=sleeps.append,
    )

    updated = repo.update("rec_1", {"状态": "Processing", "运行 ID": "run_1"})

    assert updated is not None
    assert updated.run_id == "run_1"
    assert get_count == 2
    assert sleeps == [0.5]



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
            ["base", "+record-upsert", "--base-token", "app_id", "--table-id", "tbl",
             "--record-id", "rec_1", "--json",
             '{"状态":["Failed"],"正文":null,"文件云盘链接":null,"内容保留模式":null,"重试次数":0,"运行 ID":null,"错误信息":null,"下次重试时间":null,"锁定时间":null,"分析时间":null,"分析结构版本":null,"中文摘要":null,"局限性说明":null,"关键观点":null,"主题标签":null,"待办/后续研究":null}',
             "--format", "json", "--as", "user"],
            None,
        )
    ]


def test_download_attachment_uses_official_base_command_and_writes_file(
    tmp_path: Path,
) -> None:
    calls: list[list[str]] = []

    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        del env, payload
        calls.append(args)
        output = Path(args[args.index("--output") + 1])
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"hello")
        return {}

    repo = LarkCliRepository(
        app_id="app_id",
        app_token="secret-app-token",
        table_id="tbl",
        runner=runner,
    )
    destination = tmp_path / "downloaded.txt"

    returned = repo.download_attachment(
        "rec_1", AttachmentRef(name="downloaded.txt", file_token="opaque-token"), destination
    )

    assert returned == destination
    assert destination.read_bytes() == b"hello"
    assert calls[0] == [
        "base",
        "+record-download-attachment",
        "--base-token",
        "app_id",
        "--table-id",
        "tbl",
        "--record-id",
        "rec_1",
        "--file-token",
        "opaque-token",
        "--output",
        str(destination),
        "--overwrite",
        "--as",
        "user",
        "--format",
        "json",
    ]


def test_get_uses_typed_base_record_command() -> None:
    calls: list[list[str]] = []

    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        del env, payload
        calls.append(args)
        return {
            "data": {
                "fields": ["状态", "内容保留模式"],
                "record_id_list": ["rec_1"],
                "data": [["Pending", ["summary_only"]]],
            }
        }

    repo = LarkCliRepository(app_id="base", app_token="secret", table_id="tbl", runner=runner)

    record = repo.get("rec_1")

    assert record is not None and record.status is Status.PENDING
    assert record.content_mode is ContentMode.SUMMARY_ONLY
    assert calls == [[
        "base", "+record-get", "--base-token", "base", "--table-id", "tbl",
        "--record-id", "rec_1", "--format", "json", "--as", "user",
    ]]


def test_update_uses_typed_record_upsert_without_attachment_field() -> None:
    calls: list[list[str]] = []

    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        del env, payload
        calls.append(args)
        return {"record": {"record_id": "rec_1", "fields": {"状态": ["Processing"]}}}

    repo = LarkCliRepository(app_id="base", app_token="secret", table_id="tbl", runner=runner)

    record = repo.update("rec_1", {"状态": "Processing", "附件": [{"file_token": "do-not-write"}]})

    assert record is not None and record.status is Status.PROCESSING
    assert calls == [[
        "base", "+record-upsert", "--base-token", "base", "--table-id", "tbl",
        "--record-id", "rec_1", "--json", '{"状态":["Processing"]}',
        "--format", "json", "--as", "user",
    ]]


def test_update_reads_back_after_typed_upsert_returns_only_update_summary() -> None:
    calls: list[list[str]] = []

    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        del env, payload
        calls.append(args)
        if args[1] == "+record-upsert":
            return {"data": {"record": {"update": {"状态": ["Processing"]}}, "updated": True}}
        return {
            "data": {
                "fields": ["状态"],
                "record_id_list": ["rec_1"],
                "data": [["Processing"]],
                "has_more": False,
            }
        }

    repo = LarkCliRepository(app_id="base", app_token="secret", table_id="tbl", runner=runner)

    record = repo.update("rec_1", {"状态": "Processing"})

    assert record is not None and record.status is Status.PROCESSING
    assert [call[1] for call in calls] == ["+record-upsert", "+record-get"]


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
