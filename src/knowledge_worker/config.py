"""Environment-backed configuration for the knowledge worker."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit


class ConfigurationError(ValueError):
    """Raised when worker configuration is missing or has an invalid value."""


_POSITIVE_INTEGER = re.compile(r"^[1-9][0-9]*$")
_STRING_FIELDS = (
    "lark_app_id",
    "lark_app_token",
    "lark_table_id",
    "lark_drive_base_url",
    "lark_drive_folder_token",
    "deepseek_api_key",
    "deepseek_model",
    "deepseek_base_url",
    "analysis_schema_version",
    "temp_dir",
    "site_public_url",
    "site_state_dir",
    "vercel_token",
    "vercel_org_id",
    "vercel_project_id",
)
_BOOLEAN_VALUES = {
    "true": True,
    "1": True,
    "false": False,
    "0": False,
}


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


def _read_optional_text(name: str, default: str = "") -> str:
    value = os.environ.get(name)
    return default if value is None else value.strip()


def _read_boolean(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    parsed = _BOOLEAN_VALUES.get(value.strip().casefold())
    if parsed is None:
        raise ConfigurationError(f"{name} must be true or false")
    return parsed


def _default_site_state_dir() -> str:
    state_home = os.environ.get("XDG_STATE_HOME")
    if state_home and state_home.strip():
        return str(Path(state_home.strip()) / "knowledge-worker" / "site")
    return str(Path.home() / ".local" / "state" / "knowledge-worker" / "site")


def _is_supported_tenant_host(host: str | None) -> bool:
    if not host:
        return False
    normalized = host.casefold().rstrip(".")
    return any(
        normalized == domain or normalized.endswith(f".{domain}")
        for domain in ("feishu.cn", "larksuite.com", "doubao.com")
    )


def _validate_lark_drive_base_url(value: str) -> None:
    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname
        parsed.port
    except ValueError:
        raise ConfigurationError(
            "LARK_DRIVE_BASE_URL must be an https Feishu tenant URL without query or fragment"
        ) from None
    if (
        parsed.scheme != "https"
        or not parsed.netloc
        or parsed.query
        or parsed.fragment
        or parsed.username is not None
        or parsed.password is not None
        or not _is_supported_tenant_host(hostname)
    ):
        raise ConfigurationError(
            "LARK_DRIVE_BASE_URL must be an https Feishu tenant URL without query or fragment"
        )


@dataclass(frozen=True, slots=True)
class WorkerConfig:
    """Validated settings used by the worker and future CLI entry points."""

    lark_app_id: str = ""
    lark_app_token: str = ""
    lark_table_id: str = ""
    lark_drive_base_url: str = ""
    lark_drive_folder_token: str = ""
    deepseek_api_key: str = ""
    deepseek_model: str = "deepseek-chat"
    deepseek_base_url: str = "https://api.deepseek.com"
    batch_limit: int = 20
    max_retries: int = 3
    stale_lock_minutes: int = 30
    max_text_chars: int = 30000
    analysis_schema_version: str = "v2"
    temp_dir: str = ".tmp/knowledge-worker"
    request_timeout_seconds: int = 60
    site_publish_enabled: bool = False
    site_public_url: str = ""
    site_state_dir: str = field(default_factory=_default_site_state_dir)
    vercel_token: str = ""
    vercel_org_id: str = ""
    vercel_project_id: str = ""

    def __post_init__(self) -> None:
        for field_name in _STRING_FIELDS:
            if not isinstance(getattr(self, field_name), str):
                raise ConfigurationError(f"{field_name} must be a string")

        if self.lark_drive_base_url:
            _validate_lark_drive_base_url(self.lark_drive_base_url)

        if not isinstance(self.site_publish_enabled, bool):
            raise ConfigurationError("site_publish_enabled must be a boolean")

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
            lark_drive_base_url=_read_optional_text("LARK_DRIVE_BASE_URL"),
            lark_drive_folder_token=_read_optional_text("LARK_DRIVE_FOLDER_TOKEN"),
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
                "WORKER_ANALYSIS_SCHEMA_VERSION", "v2"
            ),
            temp_dir=_read_text("WORKER_TEMP_DIR", ".tmp/knowledge-worker"),
            request_timeout_seconds=_read_positive_integer(
                "WORKER_REQUEST_TIMEOUT_SECONDS", 60
            ),
            site_publish_enabled=_read_boolean("SITE_PUBLISH_ENABLED", False),
            site_public_url=_read_optional_text("SITE_PUBLIC_URL"),
            site_state_dir=_read_optional_text(
                "SITE_STATE_DIR", _default_site_state_dir()
            ),
            vercel_token=_read_optional_text("VERCEL_TOKEN"),
            vercel_org_id=_read_optional_text("VERCEL_ORG_ID"),
            vercel_project_id=_read_optional_text("VERCEL_PROJECT_ID"),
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

    def validate_for_publish(self, *, dry_run: bool = False) -> None:
        """Validate settings needed by an enabled publish operation."""
        if not self.site_publish_enabled:
            return
        parsed = urlsplit(self.site_public_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ConfigurationError(
                "SITE_PUBLIC_URL must be an absolute http or https URL"
            )
        if not self.site_state_dir.strip():
            raise ConfigurationError("SITE_STATE_DIR must not be empty")
        if not dry_run and not self.vercel_token:
            raise ConfigurationError("Missing required configuration: VERCEL_TOKEN")
