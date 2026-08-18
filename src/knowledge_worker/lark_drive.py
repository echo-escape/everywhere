"""Offline-testable Feishu Drive archive adapter."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path
from urllib.parse import quote, urlsplit

from .domain import AttachmentRef
from .errors import PermanentProcessingError, RetryableProcessingError

ArchiveRunner = Callable[
    [list[str], dict[str, str], dict[str, object] | None], object
]

_PERMANENT_CLI_HINTS = (
    "permission",
    "forbidden",
    "unauthorized",
    "access denied",
    "not configured",
    "configuration",
    "config",
    "invalid argument",
    "bad request",
    "401",
    "403",
)
_SUPPORTED_TENANT_DOMAINS = ("feishu.cn", "larksuite.com", "doubao.com")
_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


class _ArchiveCliInvocationError(RuntimeError):
    """Raised by the default runner when lark-cli exits unsuccessfully."""

    def __init__(self, message: str, *, returncode: int) -> None:
        super().__init__(message)
        self.returncode = returncode


def _default_runner(
    args: list[str], env: dict[str, str], payload: dict[str, object] | None
) -> object:
    del payload
    completed = subprocess.run(
        ["lark-cli", *args],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, **env},
    )
    if completed.returncode != 0:
        message = (completed.stderr or completed.stdout or "lark-cli command failed").strip()
        raise _ArchiveCliInvocationError(message, returncode=completed.returncode)
    stdout = completed.stdout.strip()
    if not stdout:
        return {}
    try:
        return json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise RetryableProcessingError("lark-cli returned invalid JSON") from exc


def _is_supported_tenant_host(host: str | None) -> bool:
    if not host:
        return False
    normalized = host.casefold().rstrip(".")
    return any(
        normalized == domain or normalized.endswith(f".{domain}")
        for domain in _SUPPORTED_TENANT_DOMAINS
    )


def _is_valid_drive_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname
        parsed.port
    except ValueError:
        return False
    return (
        parsed.scheme == "https"
        and bool(parsed.netloc)
        and not parsed.query
        and not parsed.fragment
        and parsed.username is None
        and parsed.password is None
        and _is_supported_tenant_host(hostname)
        and parsed.path.startswith("/file/")
        and len(parsed.path) > len("/file/")
    )


def _normalize_base_url(value: str) -> str:
    normalized = value.strip()
    if not normalized:
        return ""
    try:
        parsed = urlsplit(normalized)
        hostname = parsed.hostname
        parsed.port
    except ValueError:
        raise PermanentProcessingError("Lark Drive base URL is invalid") from None
    if (
        parsed.scheme != "https"
        or not parsed.netloc
        or parsed.query
        or parsed.fragment
        or parsed.username is not None
        or parsed.password is not None
        or not _is_supported_tenant_host(hostname)
    ):
        raise PermanentProcessingError("Lark Drive base URL is invalid")
    return normalized.rstrip("/")


class LarkDriveArchive:
    """Archive files through lark-cli while preserving idempotent references."""

    def __init__(
        self,
        base_url: str,
        folder_token: str = "",
        runner: ArchiveRunner | None = None,
    ) -> None:
        self._base_url = _normalize_base_url(base_url)
        self._folder_token = folder_token.strip()
        self._runner = runner or _default_runner

    def ensure_drive_url(
        self,
        attachment: AttachmentRef,
        local_path: Path,
        *,
        existing_url: str | None = None,
    ) -> str:
        if existing_url and _is_valid_drive_url(existing_url.strip()):
            return existing_url.strip()

        file_token = _clean_text(attachment.file_token)
        if file_token:
            if not self._base_url:
                raise PermanentProcessingError("Lark Drive archive is not configured")
            return f"{self._base_url}/file/{quote(file_token, safe='')}"

        if not self._base_url:
            raise PermanentProcessingError("Lark Drive archive is not configured")
        relative_path = _workspace_relative_path(local_path)
        args = [
            "drive",
            "+upload",
            "--file",
            relative_path,
            "--as",
            "user",
            "--format",
            "json",
        ]
        if self._folder_token:
            args.extend(["--folder-token", self._folder_token])

        try:
            response = self._runner(args, {}, None)
        except (PermanentProcessingError, RetryableProcessingError):
            raise
        except Exception as exc:
            raise self._classify_runner_failure(exc) from None

        file_token = _extract_file_token(response)
        if file_token is None:
            raise RetryableProcessingError("Lark Drive upload response was invalid")
        return f"{self._base_url}/file/{quote(file_token, safe='')}"

    @staticmethod
    def _classify_runner_failure(exc: Exception) -> Exception:
        message = str(exc).casefold()
        if any(hint in message for hint in _PERMANENT_CLI_HINTS):
            return PermanentProcessingError("Lark Drive upload failed permanently")
        if isinstance(exc, FileNotFoundError) or "no such file" in message:
            return PermanentProcessingError("Lark Drive CLI is unavailable")
        return RetryableProcessingError("Lark Drive upload failed temporarily")


def _clean_text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def _workspace_relative_path(local_path: Path) -> str:
    workspace = _REPOSITORY_ROOT
    try:
        resolved = local_path.resolve()
        relative = resolved.relative_to(workspace)
    except (OSError, ValueError):
        raise PermanentProcessingError(
            "Lark Drive archive path is outside the workspace"
        ) from None
    if not relative.parts:
        raise PermanentProcessingError("Lark Drive archive path is outside the workspace")
    return relative.as_posix()


def _extract_file_token(response: object) -> str | None:
    if not isinstance(response, Mapping):
        return None
    if response.get("ok") is False:
        _raise_response_failure(response)
    if response.get("ok") is not True:
        return None

    data = response.get("data")
    candidates = (data, response)
    for candidate in candidates:
        if not isinstance(candidate, Mapping):
            continue
        for key in ("file_token", "fileToken"):
            token = _clean_text(candidate.get(key))
            if token:
                return token
    return None


def _raise_response_failure(response: Mapping[object, object]) -> None:
    error_text = _response_error_text(response).casefold()
    if any(hint in error_text for hint in _PERMANENT_CLI_HINTS):
        raise PermanentProcessingError("Lark Drive upload failed permanently")
    raise RetryableProcessingError("Lark Drive upload failed temporarily")


def _response_error_text(response: Mapping[object, object]) -> str:
    parts: list[str] = []

    def collect(value: object) -> None:
        if isinstance(value, Mapping):
            for key in (
                "error",
                "code",
                "status",
                "status_code",
                "message",
                "detail",
                "data",
            ):
                if key in value:
                    collect(value[key])
        elif isinstance(value, str):
            parts.append(value)
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            parts.append(str(value))

    collect(response)
    return " ".join(parts)
