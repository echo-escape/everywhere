from __future__ import annotations

from pathlib import Path

import pytest

from knowledge_worker.domain import AttachmentRef
from knowledge_worker.errors import PermanentProcessingError, RetryableProcessingError
from knowledge_worker.lark_drive import LarkDriveArchive

_REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


def _workspace_file(tmp_path: Path) -> tuple[Path, Path]:
    relative = Path(".tmp") / "knowledge-worker" / "task-4" / tmp_path.name / "report.pdf"
    path = _REPOSITORY_ROOT / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"report")
    return relative, path


def _remove_workspace_file(path: Path) -> None:
    path.unlink(missing_ok=True)
    for parent in path.parents:
        if parent == _REPOSITORY_ROOT:
            break
        try:
            parent.rmdir()
        except OSError:
            break


def test_existing_valid_drive_url_is_reused_without_runner(tmp_path: Path) -> None:
    calls: list[tuple[object, ...]] = []
    archive = LarkDriveArchive(
        base_url="https://example.feishu.cn",
        runner=lambda *args: calls.append(args),
    )

    result = archive.ensure_drive_url(
        AttachmentRef(name="report.pdf"),
        tmp_path / "report.pdf",
        existing_url="https://example.feishu.cn/file/box_existing",
    )

    assert result.endswith("/file/box_existing")
    assert calls == []


def test_attachment_file_token_still_requires_real_upload(tmp_path: Path) -> None:
    relative, path = _workspace_file(tmp_path)
    calls: list[tuple[object, ...]] = []
    try:
        archive = LarkDriveArchive(
            base_url="https://example.feishu.cn",
            runner=lambda *args: (calls.append(args), {"ok": True, "data": {"file_token": "uploaded-token"}})[1],
        )

        result = archive.ensure_drive_url(
            AttachmentRef(name="report.pdf", file_token="base-attachment-token"),
            path,
        )
    finally:
        _remove_workspace_file(path)

    assert result == "https://example.feishu.cn/file/uploaded-token"
    assert len(calls) == 1
    assert calls[0][0][3] == relative.as_posix()


def test_uploaded_file_token_is_url_path_encoded(tmp_path: Path) -> None:
    _, path = _workspace_file(tmp_path)
    archive = LarkDriveArchive(
        base_url="https://example.feishu.cn",
        runner=lambda *args: {"ok": True, "data": {"file_token": "box/token with space"}},
    )

    try:
        result = archive.ensure_drive_url(
            AttachmentRef(name="report.pdf", file_token="base-token"),
            path,
        )
    finally:
        _remove_workspace_file(path)

    assert result == "https://example.feishu.cn/file/box%2Ftoken%20with%20space"


def test_upload_uses_workspace_relative_argv_and_folder_token(tmp_path: Path) -> None:
    relative, path = _workspace_file(tmp_path)
    calls: list[tuple[object, ...]] = []

    def runner(*args: object) -> object:
        calls.append(args)
        return {"ok": True, "data": {"file_token": "box_uploaded"}}

    try:
        archive = LarkDriveArchive(
            base_url="https://example.feishu.cn",
            folder_token="fld_folder",
            runner=runner,
        )
        result = archive.ensure_drive_url(
            AttachmentRef(name="report.pdf"),
            path,
        )
    finally:
        _remove_workspace_file(path)

    assert result == "https://example.feishu.cn/file/box_uploaded"
    assert len(calls) == 1
    assert calls[0][0] == [
        "drive",
        "+upload",
        "--file",
        relative.as_posix(),
        "--as",
        "user",
        "--format",
        "json",
        "--folder-token",
        "fld_folder",
    ]


@pytest.mark.parametrize(
    "response",
    [
        {"ok": True, "data": {}},
        {"ok": True, "data": {"fileToken": ""}},
        "not-json",
    ],
)
def test_upload_rejects_success_response_without_file_token(
    tmp_path: Path, response: object
) -> None:
    relative, path = _workspace_file(tmp_path)
    try:
        archive = LarkDriveArchive(
            base_url="https://example.feishu.cn",
            runner=lambda *args: response,
        )

        with pytest.raises(RetryableProcessingError) as exc_info:
            archive.ensure_drive_url(AttachmentRef(name="report.pdf"), path)
    finally:
        _remove_workspace_file(path)

    assert str(exc_info.value) == "Lark Drive upload response was invalid"
    assert relative.as_posix() not in str(exc_info.value)


def test_upload_rejects_non_success_envelope_without_leaking_details(
    tmp_path: Path,
) -> None:
    relative, path = _workspace_file(tmp_path)
    try:
        archive = LarkDriveArchive(
            base_url="https://example.feishu.cn",
            runner=lambda *args: {"ok": False, "error": "token=secret"},
        )

        with pytest.raises(RetryableProcessingError) as exc_info:
            archive.ensure_drive_url(AttachmentRef(name="report.pdf"), path)
    finally:
        _remove_workspace_file(path)

    assert str(exc_info.value) == "Lark Drive upload failed temporarily"
    assert relative.as_posix() not in str(exc_info.value)
    assert "secret" not in str(exc_info.value)


@pytest.mark.parametrize(
    "response",
    [
        {
            "ok": False,
            "error": "permission denied token=folder-secret path=/private/report.pdf",
        },
        {
            "ok": False,
            "error": {
                "code": "INVALID_CONFIGURATION",
                "message": "configuration contains token=folder-secret",
            },
        },
        {
            "ok": False,
            "data": {"error": "permission denied token=folder-secret"},
        },
    ],
)
def test_json_permission_or_configuration_failure_is_permanent_and_redacted(
    tmp_path: Path, response: object
) -> None:
    relative, path = _workspace_file(tmp_path)
    try:
        archive = LarkDriveArchive(
            base_url="https://example.feishu.cn",
            runner=lambda *args: response,
        )

        with pytest.raises(PermanentProcessingError) as exc_info:
            archive.ensure_drive_url(AttachmentRef(name="report.pdf"), path)
    finally:
        _remove_workspace_file(path)

    assert str(exc_info.value) == "Lark Drive upload failed permanently"
    assert "folder-secret" not in str(exc_info.value)
    assert "/private/report.pdf" not in str(exc_info.value)
    assert relative.as_posix() not in str(exc_info.value)


def test_json_transient_failure_remains_retryable_without_leaking_details(
    tmp_path: Path,
) -> None:
    relative, path = _workspace_file(tmp_path)
    try:
        archive = LarkDriveArchive(
            base_url="https://example.feishu.cn",
            runner=lambda *args: {
                "ok": False,
                "error": "rate limit token=folder-secret path=/private/report.pdf",
            },
        )

        with pytest.raises(RetryableProcessingError) as exc_info:
            archive.ensure_drive_url(AttachmentRef(name="report.pdf"), path)
    finally:
        _remove_workspace_file(path)

    assert str(exc_info.value) == "Lark Drive upload failed temporarily"
    assert "folder-secret" not in str(exc_info.value)
    assert "/private/report.pdf" not in str(exc_info.value)
    assert relative.as_posix() not in str(exc_info.value)


@pytest.mark.parametrize("cwd_kind", ["repository-subdirectory", "outside-repository"])
def test_upload_argv_is_repository_relative_from_any_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cwd_kind: str
) -> None:
    relative, path = _workspace_file(tmp_path)
    calls: list[tuple[object, ...]] = []
    cwd = _REPOSITORY_ROOT / "src" if cwd_kind == "repository-subdirectory" else tmp_path
    monkeypatch.chdir(cwd)

    try:
        archive = LarkDriveArchive(
            base_url="https://example.feishu.cn",
            runner=lambda *args: (
                calls.append(args), {"ok": True, "data": {"file_token": "box_uploaded"}}
            )[1],
        )
        archive.ensure_drive_url(AttachmentRef(name="report.pdf"), path)
    finally:
        _remove_workspace_file(path)

    assert calls[0][0][3] == relative.as_posix()


def test_upload_rejects_path_outside_workspace_without_leaking_path(
    tmp_path: Path,
) -> None:
    outside_path = tmp_path / "outside" / "report.pdf"
    archive = LarkDriveArchive(
        base_url="https://example.feishu.cn",
        runner=lambda *args: pytest.fail("runner must not be called"),
    )

    with pytest.raises(PermanentProcessingError) as exc_info:
        archive.ensure_drive_url(AttachmentRef(name="report.pdf"), outside_path)

    assert str(exc_info.value) == "Lark Drive archive path is outside the workspace"
    assert str(outside_path) not in str(exc_info.value)


def test_empty_base_url_is_only_rejected_when_upload_is_needed(tmp_path: Path) -> None:
    archive = LarkDriveArchive(base_url="")

    assert archive.ensure_drive_url(
        AttachmentRef(name="report.pdf"),
        tmp_path / "report.pdf",
        existing_url="https://example.feishu.cn/file/existing",
    ) == "https://example.feishu.cn/file/existing"

    with pytest.raises(PermanentProcessingError, match="Lark Drive archive is not configured"):
        archive.ensure_drive_url(AttachmentRef(name="report.pdf"), tmp_path / "report.pdf")


@pytest.mark.parametrize(
    "message",
    ["permission denied token=folder-secret", "403 forbidden /private/report.pdf"],
)
def test_permanent_runner_failures_are_redacted(
    tmp_path: Path, message: str
) -> None:
    relative, path = _workspace_file(tmp_path)
    try:
        archive = LarkDriveArchive(
            base_url="https://example.feishu.cn",
            runner=lambda *args: (_ for _ in ()).throw(RuntimeError(message)),
        )

        with pytest.raises(PermanentProcessingError) as exc_info:
            archive.ensure_drive_url(AttachmentRef(name="report.pdf"), path)
    finally:
        _remove_workspace_file(path)

    assert "folder-secret" not in str(exc_info.value)
    assert str(outside := Path(message.split()[-1])) not in str(exc_info.value)
    assert relative.as_posix() not in str(exc_info.value)


def test_temporary_runner_failures_are_retryable_without_path_or_token(
    tmp_path: Path,
) -> None:
    relative, path = _workspace_file(tmp_path)
    try:
        archive = LarkDriveArchive(
            base_url="https://example.feishu.cn",
            runner=lambda *args: (_ for _ in ()).throw(
                RuntimeError("temporary network failure token=folder-secret")
            ),
        )

        with pytest.raises(RetryableProcessingError) as exc_info:
            archive.ensure_drive_url(AttachmentRef(name="report.pdf"), path)
    finally:
        _remove_workspace_file(path)

    assert "folder-secret" not in str(exc_info.value)
    assert relative.as_posix() not in str(exc_info.value)
