import json

import pytest

from knowledge_worker.config import ConfigurationError, WorkerConfig
from knowledge_worker.errors import RetryableProcessingError
from knowledge_worker.logging_utils import redact_message
from knowledge_worker.retry import retry_delay_seconds


CONFIG_ENV_VARS = (
    "LARK_APP_TOKEN",
    "LARK_TABLE_ID",
    "LARK_DRIVE_BASE_URL",
    "LARK_DRIVE_FOLDER_TOKEN",
    "DEEPSEEK_API_KEY",
    "DEEPSEEK_MODEL",
    "DEEPSEEK_BASE_URL",
    "WORKER_BATCH_LIMIT",
    "WORKER_MAX_RETRIES",
    "WORKER_STALE_LOCK_MINUTES",
    "WORKER_MAX_TEXT_CHARS",
    "WORKER_ANALYSIS_SCHEMA_VERSION",
    "WORKER_TEMP_DIR",
    "WORKER_REQUEST_TIMEOUT_SECONDS",
    "SITE_PUBLISH_ENABLED",
    "SITE_PUBLIC_URL",
    "SITE_STATE_DIR",
    "VERCEL_TOKEN",
    "VERCEL_ORG_ID",
    "VERCEL_PROJECT_ID",
)


def clear_config_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in CONFIG_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def test_config_defaults_are_batch_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    clear_config_env(monkeypatch)

    config = WorkerConfig.from_env()

    assert config.batch_limit == 20
    assert config.max_retries == 3
    assert config.stale_lock_minutes == 30
    assert config.max_text_chars == 30000
    assert config.analysis_schema_version == "v1"
    assert config.deepseek_model == "deepseek-chat"
    assert config.request_timeout_seconds == 60
    assert config.temp_dir == ".tmp/knowledge-worker"


def test_config_does_not_require_external_credentials_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_config_env(monkeypatch)

    config = WorkerConfig.from_env()

    assert config.lark_app_token == ""
    assert config.lark_table_id == ""
    assert config.deepseek_api_key == ""
    assert config.lark_drive_base_url == ""
    assert config.lark_drive_folder_token == ""


def test_drive_base_url_must_be_https_feishu_tenant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_config_env(monkeypatch)
    monkeypatch.setenv("LARK_DRIVE_BASE_URL", "https://example.com")

    with pytest.raises(ConfigurationError, match="LARK_DRIVE_BASE_URL"):
        WorkerConfig.from_env()


@pytest.mark.parametrize(
    "base_url",
    [
        "http://tenant.feishu.cn",
        "https://tenant.feishu.cn?token=secret",
        "https://tenant.feishu.cn/#fragment",
        "https://tenant.example.invalid",
    ],
)
def test_drive_base_url_rejects_non_https_or_non_tenant_urls(
    monkeypatch: pytest.MonkeyPatch, base_url: str
) -> None:
    clear_config_env(monkeypatch)
    monkeypatch.setenv("LARK_DRIVE_BASE_URL", base_url)

    with pytest.raises(ConfigurationError, match="LARK_DRIVE_BASE_URL"):
        WorkerConfig.from_env()


@pytest.mark.parametrize(
    "base_url",
    [
        "https://feishu.cn",
        "https://tenant.feishu.cn",
        "https://tenant.larksuite.com",
        "https://tenant.doubao.com",
    ],
)
def test_drive_base_url_accepts_supported_tenants(
    monkeypatch: pytest.MonkeyPatch, base_url: str
) -> None:
    clear_config_env(monkeypatch)
    monkeypatch.setenv("LARK_DRIVE_BASE_URL", base_url)
    monkeypatch.setenv("LARK_DRIVE_FOLDER_TOKEN", "fld_folder")

    config = WorkerConfig.from_env()

    assert config.lark_drive_base_url == base_url
    assert config.lark_drive_folder_token == "fld_folder"


def test_site_publishing_defaults_to_disabled_without_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_config_env(monkeypatch)
    monkeypatch.setenv("XDG_STATE_HOME", "/tmp/knowledge-worker-state")

    config = WorkerConfig.from_env()

    assert config.site_publish_enabled is False
    assert config.site_public_url == ""
    assert config.site_state_dir == "/tmp/knowledge-worker-state/knowledge-worker/site"
    assert config.vercel_token == ""
    assert config.vercel_org_id == ""
    assert config.vercel_project_id == ""


def test_publish_validation_requires_only_values_needed_for_real_enabled_deploy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_config_env(monkeypatch)
    monkeypatch.setenv("SITE_PUBLISH_ENABLED", "true")
    monkeypatch.setenv("SITE_PUBLIC_URL", "https://everywhere.example")

    config = WorkerConfig.from_env()

    config.validate_for_publish(dry_run=True)
    with pytest.raises(ConfigurationError, match="VERCEL_TOKEN"):
        config.validate_for_publish()


def test_publish_validation_requires_public_url_when_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_config_env(monkeypatch)
    monkeypatch.setenv("SITE_PUBLISH_ENABLED", "true")

    with pytest.raises(ConfigurationError, match="SITE_PUBLIC_URL"):
        WorkerConfig.from_env().validate_for_publish(dry_run=True)


@pytest.mark.parametrize("value", ["true", "TRUE", "1", "false", "FALSE", "0"])
def test_site_publish_enabled_accepts_explicit_boolean_environment_values(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    clear_config_env(monkeypatch)
    monkeypatch.setenv("SITE_PUBLISH_ENABLED", value)

    assert WorkerConfig.from_env().site_publish_enabled is (value.casefold() in {"true", "1"})


def test_site_publish_enabled_rejects_ambiguous_environment_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_config_env(monkeypatch)
    monkeypatch.setenv("SITE_PUBLISH_ENABLED", "yes")

    with pytest.raises(ConfigurationError, match="SITE_PUBLISH_ENABLED"):
        WorkerConfig.from_env()


@pytest.mark.parametrize(
    ("require_lark", "require_ai", "missing_names"),
    [
        (True, False, ("LARK_APP_TOKEN", "LARK_TABLE_ID")),
        (False, True, ("DEEPSEEK_API_KEY",)),
    ],
)
def test_config_requires_credentials_only_when_requested(
    monkeypatch: pytest.MonkeyPatch,
    require_lark: bool,
    require_ai: bool,
    missing_names: tuple[str, ...],
) -> None:
    clear_config_env(monkeypatch)

    with pytest.raises(ValueError) as exc_info:
        WorkerConfig.from_env(require_lark=require_lark, require_ai=require_ai)

    for name in missing_names:
        assert name in str(exc_info.value)


def test_require_ai_does_not_require_lark_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_config_env(monkeypatch)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ai-secret")

    config = WorkerConfig.from_env(require_ai=True)

    assert config.deepseek_api_key == "ai-secret"
    assert config.lark_app_token == ""
    assert config.lark_table_id == ""


def test_require_lark_does_not_require_ai_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_config_env(monkeypatch)
    monkeypatch.setenv("LARK_APP_TOKEN", "app-token")
    monkeypatch.setenv("LARK_TABLE_ID", "table-id")

    config = WorkerConfig.from_env(require_lark=True)

    assert config.lark_app_token == "app-token"
    assert config.lark_table_id == "table-id"
    assert config.deepseek_api_key == ""


def test_config_combined_requirements_report_all_missing_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_config_env(monkeypatch)

    with pytest.raises(ValueError) as exc_info:
        WorkerConfig.from_env(require_lark=True, require_ai=True)

    message = str(exc_info.value)
    assert "LARK_APP_TOKEN" in message
    assert "LARK_TABLE_ID" in message
    assert "DEEPSEEK_API_KEY" in message


@pytest.mark.parametrize(
    ("lark_app_token", "lark_table_id", "deepseek_api_key", "missing_names"),
    [
        ("", "", "ai-secret", ("LARK_APP_TOKEN", "LARK_TABLE_ID")),
        ("app-token", "table-id", "", ("DEEPSEEK_API_KEY",)),
        ("app-token", "table-id", "ai-secret", ()),
    ],
)
def test_combined_requirements_cover_missing_matrix(
    monkeypatch: pytest.MonkeyPatch,
    lark_app_token: str,
    lark_table_id: str,
    deepseek_api_key: str,
    missing_names: tuple[str, ...],
) -> None:
    clear_config_env(monkeypatch)
    for name, value in (
        ("LARK_APP_TOKEN", lark_app_token),
        ("LARK_TABLE_ID", lark_table_id),
        ("DEEPSEEK_API_KEY", deepseek_api_key),
    ):
        if value:
            monkeypatch.setenv(name, value)

    if missing_names:
        with pytest.raises(ValueError) as exc_info:
            WorkerConfig.from_env(require_lark=True, require_ai=True)
        message = str(exc_info.value)
        for name in missing_names:
            assert name in message
    else:
        config = WorkerConfig.from_env(require_lark=True, require_ai=True)
        assert config.lark_app_token == lark_app_token
        assert config.lark_table_id == lark_table_id
        assert config.deepseek_api_key == deepseek_api_key


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        ("batch_limit", 0),
        ("max_retries", -1),
        ("stale_lock_minutes", True),
        ("request_timeout_seconds", 1.5),
        ("stale_lock_minutes", "2"),
    ],
)
def test_direct_config_construction_rejects_invalid_numeric_types(
    field_name: str, value: object
) -> None:
    with pytest.raises(ValueError, match=field_name):
        WorkerConfig(**{field_name: value})


@pytest.mark.parametrize(
    "field_name",
    [
        "lark_app_token",
        "lark_table_id",
        "deepseek_api_key",
        "deepseek_model",
        "deepseek_base_url",
        "lark_drive_base_url",
        "lark_drive_folder_token",
        "analysis_schema_version",
        "temp_dir",
        "site_public_url",
        "site_state_dir",
        "vercel_token",
        "vercel_org_id",
        "vercel_project_id",
    ],
)
@pytest.mark.parametrize("value", [True, 1, 1.5])
def test_direct_config_construction_rejects_invalid_string_types(
    field_name: str, value: object
) -> None:
    with pytest.raises(ValueError, match=field_name):
        WorkerConfig(**{field_name: value})


@pytest.mark.parametrize(
    "name",
    [
        "WORKER_BATCH_LIMIT",
        "WORKER_MAX_RETRIES",
        "WORKER_STALE_LOCK_MINUTES",
        "WORKER_MAX_TEXT_CHARS",
        "WORKER_REQUEST_TIMEOUT_SECONDS",
    ],
)
@pytest.mark.parametrize("value", ["not-an-integer", "-1", "0", "1.5"])
def test_numeric_config_values_must_be_positive_integers(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    clear_config_env(monkeypatch)
    monkeypatch.setenv(name, value)

    with pytest.raises(ValueError, match=name):
        WorkerConfig.from_env()


def test_retry_delays_match_product_policy() -> None:
    assert [retry_delay_seconds(attempt) for attempt in (1, 2, 3)] == [300, 1800, 7200]
    assert retry_delay_seconds(10) == 7200


@pytest.mark.parametrize("attempt", [0, -1])
def test_retry_attempt_must_be_positive(attempt: int) -> None:
    with pytest.raises(ValueError):
        retry_delay_seconds(attempt)


def test_redaction_removes_api_keys_and_long_source_text() -> None:
    message = redact_message("DEEPSEEK_API_KEY=secret body=" + "x" * 300)

    assert "secret" not in message
    assert len(message) <= 240
    assert "x" * 300 not in message


@pytest.mark.parametrize(
    ("message", "secret"),
    [
        ("token=secret-token", "secret-token"),
        ("secret: secret-value", "secret-value"),
        ("password = pass-value", "pass-value"),
        ("Authorization: Bearer authorization-secret", "authorization-secret"),
        ("Bearer bare-secret", "bare-secret"),
    ],
)
def test_redaction_removes_assignment_and_bearer_secrets(message: str, secret: str) -> None:
    redacted = redact_message(message)

    assert secret not in redacted


def test_redaction_does_not_keep_a_large_error_or_body() -> None:
    redacted = redact_message("error=" + "failure details " * 100)

    assert len(redacted) <= 240
    assert "failure details " * 100 not in redacted


@pytest.mark.parametrize(
    ("message", "secret"),
    [
        ('{"token": "json-secret"}', "json-secret"),
        ('{"password": "json-pass"}', "json-pass"),
        ("raw API key sk-1234567890abcdef", "sk-1234567890abcdef"),
    ],
)
def test_redaction_removes_json_and_raw_api_key_secrets(
    message: str, secret: str
) -> None:
    redacted = redact_message(message)

    assert secret not in redacted
    assert len(redacted) <= 240


@pytest.mark.parametrize(
    ("message", "secret"),
    [
        ('TOKEN="secret value"', "secret value"),
        ("password: 'two words'", "two words"),
        ('Authorization: Bearer "secret value"', "secret value"),
        ("Bearer 'two words'", "two words"),
    ],
)
def test_redaction_removes_quoted_assignment_and_bearer_secrets(
    message: str, secret: str
) -> None:
    redacted = redact_message(message)

    assert secret not in redacted
    assert len(redacted) <= 240


def test_redaction_preserves_authorization_bearer_shape() -> None:
    assert redact_message('Authorization: Bearer "secret value"') == (
        "Authorization: Bearer <redacted>"
    )


@pytest.mark.parametrize(
    ("message", "secret"),
    [
        ('{"token": "json secret"}', "json secret"),
        ('{"password": "json pass"}', "json pass"),
        ('{"api_key": "json api secret"}', "json api secret"),
    ],
)
def test_redaction_removes_json_string_secrets(
    message: str, secret: str
) -> None:
    redacted = redact_message(message)

    assert secret not in redacted
    assert len(redacted) <= 240


def test_redaction_recursively_replaces_sensitive_values_in_mappings_and_sequences() -> None:
    payload = {
        "token": 12345,
        "nested": [
            {"password": ["secret value", {"api_key": False}]},
            {"safe": "kept"},
        ],
    }

    redacted = redact_message(payload)

    assert json.loads(redacted) == {
        "token": "<redacted>",
        "nested": [
            {"password": "<redacted>"},
            {"safe": "kept"},
        ],
    }
    assert len(redacted) <= 240


def test_redaction_replaces_non_string_sensitive_values_in_json_text() -> None:
    redacted = redact_message(
        '{"token": 12345, "nested": [{"password": false}, {"api_key": null}]}'
    )

    assert json.loads(redacted) == {
        "token": "<redacted>",
        "nested": [{"password": "<redacted>"}, {"api_key": "<redacted>"}],
    }


@pytest.mark.parametrize(
    ("message", "secret"),
    [
        ('response={"token":12345}', "12345"),
        (r'response={"to\u006ben":"unicode secret"}', "unicode secret"),
    ],
)
def test_redaction_scans_embedded_json_fragments(
    message: str, secret: str
) -> None:
    redacted = redact_message(message)

    assert secret not in redacted
    assert len(redacted) <= 240


@pytest.mark.parametrize(
    ("message", "secret"),
    [
        ('access-token="access assignment secret"', "access assignment secret"),
        ("refreshToken: 'refresh assignment secret'", "refresh assignment secret"),
        ("authorization=Basic assignment secret", "assignment secret"),
        ("authorization: Digest digest assignment secret", "digest assignment secret"),
        ('authorization="authorization assignment secret"', "authorization assignment secret"),
        ('{"access-token":"access JSON secret"}', "access JSON secret"),
        ('{"refreshToken":"refresh JSON secret"}', "refresh JSON secret"),
        ('{"authorization":"authorization JSON secret"}', "authorization JSON secret"),
    ],
)
def test_redaction_recognizes_hyphenated_and_camel_case_sensitive_keys(
    message: str, secret: str
) -> None:
    redacted = redact_message(message)

    assert secret not in redacted


def test_redaction_converts_tuple_mapping_keys_before_json_encoding() -> None:
    payload = {
        ("record", 1): {"password": "tuple-key secret"},
        "token": 987,
    }

    redacted = redact_message(payload)

    assert json.loads(redacted) == {
        "('record', 1)": {"password": "<redacted>"},
        "token": "<redacted>",
    }
    assert "tuple-key secret" not in redacted


@pytest.mark.parametrize(
    ("message", "secret"),
    [
        ("{'token': 'repr-secret'}", "repr-secret"),
        ("[{'password': 'repr-password'}]", "repr-password"),
    ],
)
def test_redaction_parses_python_mapping_and_sequence_repr_safely(
    message: str, secret: str
) -> None:
    redacted = redact_message(message)

    assert secret not in redacted
    assert json.loads(redacted)
    assert len(redacted) <= 240


def test_redaction_keeps_structured_message_fields_valid_json() -> None:
    payload = {
        "message": "Authorization: Basic structured-secret",
        "status": "kept",
    }

    redacted = redact_message(payload)

    assert json.loads(redacted) == {
        "message": "Authorization: <redacted>",
        "status": "kept",
    }
    assert "structured-secret" not in redacted


def test_redaction_decodes_escaped_json_fragments_without_rewriting_plain_text() -> None:
    message = r'prefix {\"token\":\"quoted-secret\"} suffix \\u4e2d'

    redacted = redact_message(message)

    assert "quoted-secret" not in redacted
    assert r"\u4e2d" in redacted
    assert len(redacted) <= 240


def test_redaction_decodes_escaped_json_values_with_escaped_quotes() -> None:
    json_text = '{"token":"secret \\"quoted\\" value"}'
    escaped_json = json.dumps(json_text)[1:-1]
    message = f"prefix {escaped_json}"

    redacted = redact_message(message)

    assert "secret" not in redacted
    assert "quoted" not in redacted
    assert len(redacted) <= 240


@pytest.mark.parametrize(
    ("message", "secret"),
    [
        ("Authorization: Basic basic-secret", "basic-secret"),
        ("Authorization: Digest digest-secret", "digest-secret"),
        ("Authorization: Custom custom-secret", "custom-secret"),
        ("Authorization Basic no-colon-secret", "no-colon-secret"),
        ('Authorization: Basic "quoted}secret"', "quoted}secret"),
    ],
)
def test_redaction_removes_non_bearer_authorization_credentials(
    message: str, secret: str
) -> None:
    redacted = redact_message(message)

    assert secret not in redacted
    assert "authorization" in redacted.casefold()
    assert len(redacted) <= 240


def test_redaction_removes_entire_authorization_line_value() -> None:
    redacted = redact_message(
        'Authorization: Basic "quoted}secret" trailing-secret'
    )

    assert "quoted" not in redacted
    assert "secret" not in redacted
    assert "trailing-secret" not in redacted


def test_redaction_preserves_outer_quotes_around_authorization_header() -> None:
    redacted = redact_message('"Authorization: Basic quoted-secret"')

    assert redacted == '"Authorization: <redacted>"'
    assert "quoted-secret" not in redacted


@pytest.mark.parametrize(
    ("message", "secret"),
    [
        ("response={'token': 'embedded-secret'}", "embedded-secret"),
        ("items=[{'password': 'embedded-password'}]", "embedded-password"),
    ],
)
def test_redaction_parses_prefixed_embedded_python_repr_safely(
    message: str, secret: str
) -> None:
    redacted = redact_message(message)

    assert secret not in redacted
    assert "<redacted>" in redacted


def test_redaction_scans_embedded_python_repr_beyond_four_thousand_characters() -> None:
    message = (
        "response={'token': 'early-secret', 'padding': '"
        + "x" * 5000
        + "'}"
    )

    redacted = redact_message(message)

    assert '"token": "<redacted>"' in redacted
    assert "early-secret" not in redacted


@pytest.mark.parametrize(
    "payload",
    [
        {"message": "kept " * 100},
        json.dumps({"message": "kept " * 100}),
    ],
)
def test_redaction_returns_valid_json_summary_for_long_structured_inputs(
    payload: object,
) -> None:
    redacted = redact_message(payload)

    assert json.loads(redacted) == {"redacted": True, "truncated": True}
    assert len(redacted) <= 240


def test_redaction_handles_cyclic_mapping_and_sequence_payloads() -> None:
    payload: dict[str, object] = {}
    loop: list[object] = []
    payload["self"] = payload
    payload["loop"] = loop
    loop.append(loop)
    payload["token"] = "cycle-secret"

    redacted = redact_message(payload)
    error = RetryableProcessingError(payload)

    assert "cycle-secret" not in redacted
    assert "cycle-secret" not in str(error)
    assert "<cycle>" in redacted
    assert len(redacted) <= 240
    assert len(str(error)) <= 240


class _ExplodingString:
    def __str__(self) -> str:
        raise RuntimeError("secret should not escape")


def test_redaction_handles_unprintable_mapping_keys_and_values() -> None:
    payload = {_ExplodingString(): _ExplodingString()}

    redacted = redact_message(payload)
    error = RetryableProcessingError(payload)

    assert "secret should not escape" not in redacted
    assert "secret should not escape" not in str(error)
    assert "<unprintable>" in redacted
    assert len(redacted) <= 240
    assert len(str(error)) <= 240
