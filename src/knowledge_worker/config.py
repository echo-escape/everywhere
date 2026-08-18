"""Environment-backed configuration for the knowledge worker."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass


class ConfigurationError(ValueError):
    """Raised when worker configuration is missing or has an invalid value."""


_POSITIVE_INTEGER = re.compile(r"^[1-9][0-9]*$")
_STRING_FIELDS = (
    "lark_app_id",
    "lark_app_token",
    "lark_table_id",
    "deepseek_api_key",
    "deepseek_model",
    "deepseek_base_url",
    "analysis_schema_version",
    "temp_dir",
)


def _validate_positive_integer(name: str, value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ConfigurationError(f"{name} must be a positive integer")
    return value


def _read_text(name: str, default: str) -> str:
    value = os.environ.get(name)
    if value is None:
        return default
    if not value.strip():
        raise ConfigurationError(f"{name} must not be empty")
    return value.strip()


def _read_positive_integer(name: str, default: int) -> int:
    value = os.environ.get(name)
    if value is None:
        return default
    if not _POSITIVE_INTEGER.fullmatch(value):
        raise ConfigurationError(f"{name} must be a positive integer")
    return _validate_positive_integer(name, int(value))


@dataclass(frozen=True, slots=True)
class WorkerConfig:
    """Validated settings used by the worker and future CLI entry points."""

    lark_app_id: str = ""
    lark_app_token: str = ""
    lark_table_id: str = ""
    deepseek_api_key: str = ""
    deepseek_model: str = "deepseek-chat"
    deepseek_base_url: str = "https://api.deepseek.com"
    batch_limit: int = 20
    max_retries: int = 3
    stale_lock_minutes: int = 30
    max_text_chars: int = 30000
    analysis_schema_version: str = "v1"
    temp_dir: str = ".tmp/knowledge-worker"
    request_timeout_seconds: int = 60

    def __post_init__(self) -> None:
        for field_name in _STRING_FIELDS:
            if not isinstance(getattr(self, field_name), str):
                raise ConfigurationError(f"{field_name} must be a string")

        for field_name in (
            "batch_limit",
            "max_retries",
            "stale_lock_minutes",
            "max_text_chars",
            "request_timeout_seconds",
        ):
            _validate_positive_integer(field_name, getattr(self, field_name))

    @classmethod
    def from_env(
        cls, *, require_lark: bool = False, require_ai: bool = False
    ) -> "WorkerConfig":
        """Read environment values and independently enforce requested credentials.

        ``require_lark`` checks only ``LARK_APP_TOKEN`` and ``LARK_TABLE_ID``;
        ``require_ai`` checks only ``DEEPSEEK_API_KEY``. Either flag may be
        enabled without requiring credentials from the other integration.
        """
        config = cls(
            lark_app_id=os.environ.get("LARK_APP_ID", "").strip(),
            lark_app_token=os.environ.get("LARK_APP_TOKEN", "").strip(),
            lark_table_id=os.environ.get("LARK_TABLE_ID", "").strip(),
            deepseek_api_key=os.environ.get("DEEPSEEK_API_KEY", "").strip(),
            deepseek_model=_read_text("DEEPSEEK_MODEL", "deepseek-chat"),
            deepseek_base_url=_read_text(
                "DEEPSEEK_BASE_URL", "https://api.deepseek.com"
            ),
            batch_limit=_read_positive_integer("WORKER_BATCH_LIMIT", 20),
            max_retries=_read_positive_integer("WORKER_MAX_RETRIES", 3),
            stale_lock_minutes=_read_positive_integer(
                "WORKER_STALE_LOCK_MINUTES", 30
            ),
            max_text_chars=_read_positive_integer("WORKER_MAX_TEXT_CHARS", 30000),
            analysis_schema_version=_read_text(
                "WORKER_ANALYSIS_SCHEMA_VERSION", "v1"
            ),
            temp_dir=_read_text("WORKER_TEMP_DIR", ".tmp/knowledge-worker"),
            request_timeout_seconds=_read_positive_integer(
                "WORKER_REQUEST_TIMEOUT_SECONDS", 60
            ),
        )

        missing: list[str] = []
        if require_lark:
            if not config.lark_app_token:
                missing.append("LARK_APP_TOKEN")
            if not config.lark_table_id:
                missing.append("LARK_TABLE_ID")
        if require_ai and not config.deepseek_api_key:
            missing.append("DEEPSEEK_API_KEY")
        if missing:
            names = ", ".join(missing)
            raise ConfigurationError(f"Missing required configuration: {names}")

        return config
