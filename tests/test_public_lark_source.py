from __future__ import annotations

import pytest

from knowledge_worker.lark_cli import LarkCliRepository
from knowledge_worker.public_site import PublicSourceRecord
from knowledge_worker.errors import RetryableProcessingError


@pytest.mark.parametrize(
    "response",
    [
        {"items": [{"field_name": "资料标题"}, {"field_name": "公开展示"}]},
        {"data": {"fields": [{"name": "资料标题"}, {"fieldName": "公开展示"}]}},
    ],
)
def test_public_field_names_reads_typed_and_raw_field_responses(
    response: object,
) -> None:
    calls: list[tuple[list[str], dict[str, str], dict[str, object] | None]] = []
    app_token = "secret-app-token"

    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        calls.append((args, env, payload))
        return response

    repo = LarkCliRepository(
        app_id="base_token",
        app_token=app_token,
        table_id="tbl_public",
        runner=runner,
    )

    assert repo.public_field_names() == ("资料标题", "公开展示")
    assert calls == [
        (
            [
                "base",
                "+field-list",
                "--base-token",
                "base_token",
                "--table-id",
                "tbl_public",
                "--format",
                "json",
                "--limit",
                "100",
            ],
            {"LARK_APP_TOKEN": app_token},
            None,
        )
    ]
    assert app_token not in calls[0][0]


def test_iter_public_source_records_reads_every_offset_page_and_projects_public_fields() -> None:
    calls: list[tuple[list[str], dict[str, str], dict[str, object] | None]] = []
    app_token = "secret-app-token"

    def runner(args: list[str], env: dict[str, str], payload: dict[str, object] | None):
        calls.append((args, env, payload))
        if len(calls) == 1:
            return {
                "items": [
                    {
                        "record_id": "rec_first",
                        "fields": {
                            "公开展示": True,
                            "附件": [{"name": "private.pdf", "file_token": "raw-token"}],
                            "文本摘录": "private excerpt",
                            "备注": "private note",
                        },
                    },
                    {
                        "recordId": "rec_string",
                        "fields": {"公开展示": "true"},
                    },
                ],
                "has_more": True,
            }
        return {
            "data": {
                "records": [
                    {"id": "rec_last", "fields": {"公开展示": False}},
                ],
                "hasMore": False,
            }
        }

    repo = LarkCliRepository(
        app_id="base_token",
        app_token=app_token,
        table_id="tbl_public",
        runner=runner,
    )

    records = list(repo.iter_public_source_records(page_size=2))

    assert records == [
        PublicSourceRecord(
            record_id="rec_first",
            fields={"公开展示": True},
        ),
        PublicSourceRecord(record_id="rec_string", fields={"公开展示": "true"}),
        PublicSourceRecord(record_id="rec_last", fields={"公开展示": False}),
    ]
    assert calls == [
        (
            [
                "base",
                "+record-list",
                "--base-token",
                "base_token",
                "--table-id",
                "tbl_public",
                "--format",
                "json",
                "--limit",
                "2",
                "--offset",
                "0",
            ],
            {"LARK_APP_TOKEN": app_token},
            None,
        ),
        (
            [
                "base",
                "+record-list",
                "--base-token",
                "base_token",
                "--table-id",
                "tbl_public",
                "--format",
                "json",
                "--limit",
                "2",
                "--offset",
                "2",
            ],
            {"LARK_APP_TOKEN": app_token},
            None,
        ),
    ]
    assert all(call[2] is None for call in calls)
    assert all(call[0][:2] == ["base", "+record-list"] for call in calls)
    assert all(app_token not in call[0] for call in calls)


def test_iter_public_source_records_decodes_real_json_matrix_response() -> None:
    response = {
        "data": {
            "fields": ["资料标题", "状态", "内容保留模式", "公开展示"],
            "record_id_list": ["rec_matrix"],
            "data": [["公开测试", ["Completed"], ["summary_only"], True]],
            "has_more": False,
        }
    }
    repo = LarkCliRepository(
        app_id="base_token",
        app_token="secret-app-token",
        table_id="tbl_public",
        runner=lambda args, env, payload: response,
    )

    assert list(repo.iter_public_source_records()) == [
        PublicSourceRecord(
            record_id="rec_matrix",
            fields={
                "资料标题": "公开测试",
                "状态": "Completed",
                "内容保留模式": "summary_only",
                "公开展示": True,
            },
        )
    ]


def test_iter_public_source_records_rejects_invalid_page_size() -> None:
    repo = LarkCliRepository(
        app_id="base_token",
        app_token="secret-app-token",
        table_id="tbl_public",
        runner=lambda args, env, payload: {},
    )

    with pytest.raises(ValueError, match="page_size must be between 1 and 200"):
        list(repo.iter_public_source_records(page_size=0))


def test_iter_public_source_records_rejects_success_response_with_unknown_shape() -> None:
    repo = LarkCliRepository(
        app_id="base_token",
        app_token="secret-app-token",
        table_id="tbl_public",
        runner=lambda args, env, payload: {"data": {}, "has_more": False},
    )

    with pytest.raises(RetryableProcessingError, match="invalid public record response"):
        list(repo.iter_public_source_records())
