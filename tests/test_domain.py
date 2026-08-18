from dataclasses import FrozenInstanceError, fields, is_dataclass
from datetime import datetime, timedelta, timezone
import json

import pytest

from knowledge_worker.domain import (
    AnalysisResult,
    AttachmentRef,
    KnowledgeRecord,
    SelectedInput,
    Status,
    idempotency_key,
    is_due,
    is_stale_lock,
    select_input,
)
from knowledge_worker.errors import (
    MissingInputError,
    NeedsInputError,
    PermanentProcessingError,
    RetryableProcessingError,
)
from knowledge_worker.logging_utils import redact_message


def test_text_excerpt_has_priority_and_is_trimmed():
    attachment = AttachmentRef(name="notes.pdf", download_url="https://files.example/notes.pdf")
    record = KnowledgeRecord(
        id="rec_1",
        text_excerpt="  copied text  ",
        attachment=attachment,
        original_link="https://example.com/article",
    )

    selected = select_input(record)

    assert selected.kind == "excerpt"
    assert selected.value == "copied text"


def test_empty_record_raises_without_external_service_call(monkeypatch):
    def fail_if_called(*args, **kwargs):
        raise AssertionError("select_input must not call an external service")

    monkeypatch.setattr("urllib.request.urlopen", fail_if_called)

    with pytest.raises(MissingInputError):
        select_input(KnowledgeRecord(id="rec_1"))


def test_attachment_and_link_are_selected_as_references_not_full_text():
    attachment = AttachmentRef(name="scan.png", download_url="https://files.example/scan.png")
    second_attachment = AttachmentRef(
        name="second.png", download_url="https://files.example/second.png"
    )

    selected_attachment = select_input(
        KnowledgeRecord(id="rec_1", attachments=(attachment, second_attachment))
    )
    inconsistent = KnowledgeRecord(
        id="rec_invalid_first",
        attachment=second_attachment,
        attachments=(AttachmentRef(), attachment),
    )
    empty = KnowledgeRecord(
        id="rec_empty_attachments",
        attachment=AttachmentRef(),
        attachments=(AttachmentRef(),),
    )
    selected_link = select_input(KnowledgeRecord(id="rec_2", original_link="  https://example.com  "))

    assert selected_attachment == SelectedInput(kind="attachment", value=attachment)
    assert selected_link == SelectedInput(kind="link", value="https://example.com")
    assert KnowledgeRecord(id="rec_legacy", attachment=attachment).attachments == (attachment,)
    assert inconsistent.attachment == attachment
    assert inconsistent.attachments == (attachment,)
    assert select_input(inconsistent) == SelectedInput(kind="attachment", value=attachment)
    assert empty.attachment is None
    assert empty.attachments == ()


def test_status_values_match_prd_and_map_from_strings():
    assert {status.value for status in Status} == {
        "Pending",
        "Processing",
        "Retry waiting",
        "Completed",
        "AI skipped",
        "Needs input",
        "Failed",
    }
    assert Status("Pending") is Status.PENDING
    assert Status.COMPLETED == "Completed"


def test_domain_models_are_dataclasses_and_cover_required_contract_fields():
    for model in (AttachmentRef, KnowledgeRecord, SelectedInput, AnalysisResult):
        assert is_dataclass(model)

    record_fields = {field.name for field in fields(KnowledgeRecord)}
    assert {
        "id",
        "title",
        "original_link",
        "attachment",
        "text_excerpt",
        "source",
        "note",
        "allow_ai",
        "captured_at",
        "status",
        "retry_count",
        "retry_after",
        "run_id",
        "lock_time",
        "error",
        "content_hash",
        "content_type",
        "extracted_char_count",
        "analyzed_at",
        "analysis_schema_version",
    } <= record_fields

    result_fields = {field.name for field in fields(AnalysisResult)}
    assert {
        "summary_zh",
        "key_points_zh",
        "topic_tags_zh",
        "follow_up_items_zh",
        "limitations_zh",
    } <= result_fields


def test_domain_models_are_immutable():
    record = KnowledgeRecord(id="rec_1")

    with pytest.raises(FrozenInstanceError):
        record.title = "changed"


@pytest.mark.parametrize("value", [None, False, True])
def test_checkbox_fields_preserve_three_state_values(value: bool | None) -> None:
    record = KnowledgeRecord(
        id="rec_1",
        allow_ai=value,
        public_visible=value,
    )

    assert record.allow_ai is value
    assert record.public_visible is value


def test_due_and_stale_lock_helpers_cover_queue_and_lock_states():
    now = datetime(2026, 8, 17, 12, tzinfo=timezone.utc)
    assert is_due(KnowledgeRecord(id="pending", status=Status.PENDING), now)
    assert is_due(
        KnowledgeRecord(id="retry", status=Status.RETRY_WAITING, retry_after=now), now
    )
    assert not is_due(
        KnowledgeRecord(
            id="later",
            status=Status.RETRY_WAITING,
            retry_after=now + timedelta(minutes=1),
        ),
        now,
    )
    assert not is_due(KnowledgeRecord(id="done", status=Status.COMPLETED), now)

    assert is_stale_lock(
        KnowledgeRecord(id="unlocked", status=Status.PROCESSING),
        now,
        timedelta(minutes=30),
    )
    assert is_stale_lock(
        KnowledgeRecord(
            id="old",
            status=Status.PROCESSING,
            lock_time=now - timedelta(minutes=31),
        ),
        now,
        timedelta(minutes=30),
    )
    assert not is_stale_lock(
        KnowledgeRecord(
            id="active",
            status=Status.PROCESSING,
            lock_time=now - timedelta(minutes=29),
        ),
        now,
        timedelta(minutes=30),
    )


def test_due_and_stale_lock_helpers_normalize_naive_and_aware_datetimes():
    aware_now = datetime(2026, 8, 17, 12, tzinfo=timezone.utc)
    naive_now = datetime(2026, 8, 17, 12)

    assert is_due(
        KnowledgeRecord(
            id="mixed-retry",
            status=Status.RETRY_WAITING,
            retry_after=naive_now,
        ),
        aware_now,
    )
    assert is_due(
        KnowledgeRecord(
            id="mixed-retry-reverse",
            status=Status.RETRY_WAITING,
            retry_after=aware_now,
        ),
        naive_now,
    )
    assert not is_stale_lock(
        KnowledgeRecord(
            id="mixed-active",
            status=Status.PROCESSING,
            lock_time=naive_now,
        ),
        aware_now,
        timedelta(minutes=30),
    )
    assert is_stale_lock(
        KnowledgeRecord(
            id="mixed-stale",
            status=Status.PROCESSING,
            lock_time=naive_now - timedelta(minutes=31),
        ),
        aware_now,
        timedelta(minutes=30),
    )


def test_empty_attachment_reference_is_not_selectable():
    with pytest.raises(MissingInputError):
        select_input(KnowledgeRecord(id="empty-attachment", attachment=AttachmentRef()))


def test_empty_attachment_reference_falls_through_to_a_valid_link():
    selected = select_input(
        KnowledgeRecord(
            id="empty-attachment-link",
            attachment=AttachmentRef(name="  "),
            original_link="https://example.com",
        )
    )

    assert selected.kind == "link"
    assert selected.value == "https://example.com"


def test_idempotency_key_is_deterministic_and_input_sensitive():
    first = idempotency_key("rec_1", "hash_1", "v1")

    assert first == idempotency_key("rec_1", "hash_1", "v1")
    assert len(first) == 64
    assert first != idempotency_key("rec_1", "hash_2", "v1")
    assert first != idempotency_key("rec_1", "hash_1", "v2")


def test_error_hierarchy_is_clear_and_messages_are_redacted():
    assert issubclass(MissingInputError, NeedsInputError)
    assert issubclass(NeedsInputError, Exception)
    assert issubclass(RetryableProcessingError, Exception)
    assert issubclass(PermanentProcessingError, Exception)

    error = RetryableProcessingError("api_key=secret-value source text " + "x" * 500)

    assert "secret-value" not in str(error)
    assert len(str(error)) < 300


def test_error_messages_redact_environment_prefixed_api_keys_and_bearer_tokens():
    env_error = RetryableProcessingError("DEEPSEEK_API_KEY=secret")
    bearer_error = RetryableProcessingError("Authorization: Bearer secret-value")
    bare_bearer_error = RetryableProcessingError("Bearer secret-value")

    assert "secret" not in str(env_error)
    assert "secret-value" not in str(bearer_error)
    assert "secret-value" not in str(bare_bearer_error)


@pytest.mark.parametrize(
    ("message", "secret"),
    [
        ('{"token": "json-secret"}', "json-secret"),
        ('{"password": "json-pass"}', "json-pass"),
        ("raw API key sk-1234567890abcdef", "sk-1234567890abcdef"),
    ],
)
def test_error_messages_redact_json_and_raw_api_key_secrets(
    message: str, secret: str
) -> None:
    error = RetryableProcessingError(message)

    assert secret not in str(error)
    assert len(str(error)) <= 240


@pytest.mark.parametrize(
    ("payload", "secrets"),
    [
        ('TOKEN="secret value"', ("secret value",)),
        (
            {"token": "dict token", "nested": [{"password": "dict password"}]},
            ("dict token", "dict password"),
        ),
        ('{"api_key": "json api secret"}', ("json api secret",)),
    ],
)
def test_logging_redacts_quoted_dict_and_json_inputs(
    payload: object, secrets: tuple[str, ...]
) -> None:
    redacted = redact_message(payload)

    for secret in secrets:
        assert secret not in redacted
    assert len(redacted) <= 240


@pytest.mark.parametrize(
    ("payload", "secrets"),
    [
        ('password: "error secret value"', ("error secret value",)),
        (
            {"token": "error dict token", "nested": [{"password": "error dict password"}]},
            ("error dict token", "error dict password"),
        ),
        ('{"api_key": "error json api secret"}', ("error json api secret",)),
    ],
)
def test_domain_errors_use_the_same_redaction_for_quoted_dict_and_json_inputs(
    payload: object, secrets: tuple[str, ...]
) -> None:
    error = RetryableProcessingError(payload)

    assert str(error) == redact_message(payload)
    for secret in secrets:
        assert secret not in str(error)
    assert len(str(error)) <= 240


@pytest.mark.parametrize(
    ("payload", "secret"),
    [
        ('response={"token":12345}', "12345"),
        (r'response={"to\u006ben":"logging unicode secret"}', "logging unicode secret"),
        ('{"access-token":"logging access secret"}', "logging access secret"),
        ("refreshToken: 'logging refresh secret'", "logging refresh secret"),
    ],
)
def test_logging_redacts_embedded_json_and_extended_sensitive_keys(
    payload: str, secret: str
) -> None:
    redacted = redact_message(payload)

    assert secret not in redacted
    assert len(redacted) <= 240


@pytest.mark.parametrize(
    ("payload", "secret"),
    [
        ('response={"token":12345}', "12345"),
        (r'response={"to\u006ben":"error unicode secret"}', "error unicode secret"),
        ('{"access-token":"error access secret"}', "error access secret"),
        ("refreshToken: 'error refresh secret'", "error refresh secret"),
    ],
)
def test_domain_errors_redact_embedded_json_and_extended_sensitive_keys(
    payload: str, secret: str
) -> None:
    error = RetryableProcessingError(payload)

    assert secret not in str(error)
    assert len(str(error)) <= 240


@pytest.mark.parametrize(
    ("message", "secret"),
    [
        ("Authorization: Basic domain-basic-secret", "domain-basic-secret"),
        ("Authorization: Digest domain-digest-secret", "domain-digest-secret"),
        ("Authorization: Custom domain-custom-secret", "domain-custom-secret"),
        ("Authorization Basic domain-no-colon-secret", "domain-no-colon-secret"),
        ("authorization=Basic domain-assignment-secret", "domain-assignment-secret"),
    ],
)
def test_domain_errors_redact_non_bearer_authorization_credentials(
    message: str, secret: str
) -> None:
    error = RetryableProcessingError(message)

    assert secret not in str(error)
    assert "authorization" in str(error).casefold()
    assert len(str(error)) <= 240


def test_domain_errors_preserve_quoted_authorization_and_redact_embedded_python_repr() -> None:
    quoted_error = RetryableProcessingError('"Authorization: Basic domain-quoted-secret"')
    repr_error = RetryableProcessingError(
        "response={'token': 'domain-embedded-secret'}"
    )

    assert str(quoted_error) == '"Authorization: <redacted>"'
    assert "domain-quoted-secret" not in str(quoted_error)
    assert "domain-embedded-secret" not in str(repr_error)


def test_domain_errors_redact_embedded_python_repr_beyond_four_thousand_characters() -> None:
    message = (
        "response={'token': 'domain-early-secret', 'padding': '"
        + "x" * 5000
        + "'}"
    )

    error = RetryableProcessingError(message)

    assert '"token": "<redacted>"' in str(error)
    assert "domain-early-secret" not in str(error)


@pytest.mark.parametrize(
    "payload",
    [
        {"message": "kept " * 100},
        json.dumps({"message": "kept " * 100}),
    ],
)
def test_domain_errors_keep_long_structured_messages_valid_json(payload: object) -> None:
    error = RetryableProcessingError(payload)

    assert json.loads(str(error)) == {"redacted": True, "truncated": True}
    assert len(str(error)) <= 240


def test_domain_errors_construct_from_cyclic_mapping_and_sequence_payloads() -> None:
    payload: dict[str, object] = {}
    loop: list[object] = []
    payload["self"] = payload
    payload["loop"] = loop
    loop.append(loop)

    error = RetryableProcessingError(payload)

    assert "<cycle>" in str(error)
    assert len(str(error)) <= 240


def test_error_message_length_limit_includes_ellipsis():
    exact_error = RetryableProcessingError("x" * 240)
    long_error = RetryableProcessingError("x" * 241)

    assert len(str(exact_error)) == 240
    assert len(str(long_error)) == 240
    assert str(long_error).endswith("...")


def test_idempotency_key_uses_unambiguous_structured_encoding():
    first = idempotency_key("a\x1fb", "c", "d")
    second = idempotency_key("a", "b\x1fc", "d")

    assert first != second


def test_frozen_models_convert_analysis_lists_to_immutable_tuples():
    key_points = ["要点"]
    record = KnowledgeRecord(id="rec_1", key_points_zh=key_points)
    result = AnalysisResult(key_points_zh=key_points)

    key_points.append("外部修改")

    assert record.key_points_zh == ("要点",)
    assert result.key_points_zh == ("要点",)
    assert list(result.key_points_zh) == ["要点"]
    with pytest.raises(AttributeError):
        result.key_points_zh.append("不能修改")
