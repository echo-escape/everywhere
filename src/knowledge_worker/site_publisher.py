from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from typing import Any, Callable, Mapping, Sequence


BUILD_COMMAND = ("pnpm", "--dir", "web", "build")
DEPLOY_COMMAND = (
    "pnpm",
    "--dir",
    "web",
    "exec",
    "vercel",
    "deploy",
    "dist",
    "--prod",
    "--yes",
)

_SNAPSHOT_KEYS = {"schema_version", "generated_at", "content_hash", "items"}
_ITEM_KEYS = {
    "slug",
    "title",
    "source",
    "published_at",
    "summary_zh",
    "key_points_zh",
    "topic_tags_zh",
    "follow_up_items_zh",
    "limitations_zh",
    "original_url",
    "body_text",
    "file_drive_url",
    "content_mode",
}
_FORBIDDEN_JSON_KEYS = {
    "base_record_id",
    "record_id",
    "base_token",
    "table_id",
    "vercel_token",
    "deepseek_api_key",
    "api_key",
    "文本摘录",
    "附件",
    "备注",
    "运行 id",
    "运行_id",
    "错误信息",
    "重试信息",
    "锁定时间",
}
_URL_RE = re.compile(r"https?://[^\s\"'<>]+", re.IGNORECASE)


@dataclass(frozen=True)
class SiteState:
    content_hash: str
    deployment_url: str | None = None


class SiteStateStore:
    """Persist only the last successfully deployed site state."""

    def __init__(self, state_dir: str | Path, *, filename: str = "state.json") -> None:
        self.state_dir = Path(state_dir)
        self.state_path = self.state_dir / filename

    def load(self) -> SiteState | None:
        try:
            payload = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
            return None

        if not isinstance(payload, dict):
            return None
        content_hash = payload.get("content_hash")
        deployment_url = payload.get("deployment_url")
        if not isinstance(content_hash, str) or not content_hash.strip():
            return None
        if deployment_url is not None and not isinstance(deployment_url, str):
            return None
        return SiteState(content_hash=content_hash, deployment_url=deployment_url)

    def save_success(self, content_hash: str, deployment_url: str | None) -> None:
        if not isinstance(content_hash, str) or not content_hash.strip():
            raise ValueError("content_hash must be a non-empty string")
        if deployment_url is not None and not isinstance(deployment_url, str):
            raise ValueError("deployment_url must be a string or null")

        self.state_dir.mkdir(parents=True, exist_ok=True)
        temporary_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.state_dir,
                prefix=f".{self.state_path.name}.",
                suffix=".tmp",
                delete=False,
            ) as temporary:
                temporary_path = Path(temporary.name)
                json.dump(
                    {
                        "content_hash": content_hash,
                        "deployment_url": deployment_url,
                    },
                    temporary,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                )
                temporary.write("\n")
                temporary.flush()
                os.fsync(temporary.fileno())
            os.replace(temporary_path, self.state_path)
            temporary_path = None
        finally:
            if temporary_path is not None:
                try:
                    temporary_path.unlink()
                except OSError:
                    pass


@dataclass(frozen=True)
class PublishResult:
    status: str
    public_records: int
    changed: bool
    deployment_url: str | None = None
    message: str | None = None
    warnings: tuple[str, ...] = ()


class DistScanError(RuntimeError):
    pass


CommandRunner = Callable[..., object]
SnapshotSerializer = Callable[[object], str]


def _run_command(
    argv: Sequence[str], *, cwd: Path, env: Mapping[str, str]
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(argv),
        cwd=cwd,
        env=dict(env),
        check=False,
        capture_output=True,
        text=True,
    )


def _default_snapshot_serializer(snapshot: object) -> str:
    # Keep Task 3 independent from the concrete Task 1 DTO at import time.
    from .public_site import serialize_snapshot

    return serialize_snapshot(snapshot)


def _command_succeeded(result: object) -> bool:
    if isinstance(result, bool):
        return result
    if isinstance(result, int):
        return result == 0
    return getattr(result, "returncode", 0) == 0


def _command_output(result: object) -> str:
    parts = []
    for name in ("stdout", "stderr"):
        value = getattr(result, name, "")
        if isinstance(value, str):
            parts.append(value)
    return "\n".join(parts)


def _deployment_url(result: object) -> str | None:
    explicit = getattr(result, "deployment_url", None)
    if isinstance(explicit, str) and explicit:
        return explicit
    match = _URL_RE.search(_command_output(result))
    return match.group(0).rstrip(".,)") if match else None


def _json_keys(value: object) -> list[str]:
    keys: list[str] = []
    if isinstance(value, dict):
        for key, nested in value.items():
            if isinstance(key, str):
                keys.append(key)
            keys.extend(_json_keys(nested))
    elif isinstance(value, list):
        for nested in value:
            keys.extend(_json_keys(nested))
    return keys


def _validate_snapshot_json(value: object) -> None:
    if not isinstance(value, dict):
        return
    if not ("schema_version" in value or "items" in value or "content_hash" in value):
        return
    if set(value) - _SNAPSHOT_KEYS:
        raise DistScanError("snapshot JSON contains an unapproved field")
    items = value.get("items")
    if items is not None and not isinstance(items, list):
        raise DistScanError("snapshot JSON has an invalid items value")
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict) or set(item) - _ITEM_KEYS:
                raise DistScanError("snapshot JSON contains an unapproved item field")


def scan_dist(
    dist_dir: str | Path,
    *,
    privacy_sentinels: Sequence[str] = (),
) -> None:
    """Reject known private values and unapproved snapshot fields in dist."""

    root = Path(dist_dir)
    if not root.is_dir():
        raise DistScanError("web/dist does not exist")

    sentinels = tuple(value for value in privacy_sentinels if value)
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise DistScanError("could not read a dist file") from exc
        text = raw.decode("utf-8", errors="replace")

        if any(sentinel.encode("utf-8") in raw for sentinel in sentinels):
            raise DistScanError("dist contains a private value")
        lowered = text.casefold()
        if any(marker.casefold() in lowered for marker in ("vercel_token", "deepseek_api_key")):
            raise DistScanError("dist contains a credential marker")

        if path.suffix.casefold() == ".json":
            try:
                payload = json.loads(text)
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
            keys = _json_keys(payload)
            if any(key.casefold() in {item.casefold() for item in _FORBIDDEN_JSON_KEYS} for key in keys):
                raise DistScanError("dist JSON contains a private field")
            _validate_snapshot_json(payload)


class SitePublisher:
    def __init__(
        self,
        *,
        project_dir: str | Path,
        state_store: SiteStateStore | None = None,
        command_runner: CommandRunner = _run_command,
        snapshot_serializer: SnapshotSerializer | None = None,
        enabled: bool = True,
        vercel_token: str | None = None,
        vercel_org_id: str | None = None,
        vercel_project_id: str | None = None,
        public_url: str | None = None,
        privacy_sentinels: Sequence[str] = (),
    ) -> None:
        self.project_dir = Path(project_dir)
        self.state_store = state_store or SiteStateStore(self.project_dir / ".state" / "site")
        self.command_runner = command_runner
        self.snapshot_serializer = snapshot_serializer or _default_snapshot_serializer
        self.enabled = enabled
        self.vercel_token = vercel_token
        self.vercel_org_id = vercel_org_id
        self.vercel_project_id = vercel_project_id
        self.public_url = public_url
        self.privacy_sentinels = tuple(privacy_sentinels)

    def publish(self, snapshot: object, *, dry_run: bool = False) -> PublishResult:
        public_records = self._public_record_count(snapshot)
        if not self.enabled:
            return PublishResult("disabled", public_records, changed=False)

        try:
            content_hash = self._content_hash(snapshot)
        except (AttributeError, TypeError, ValueError):
            return PublishResult(
                "failed",
                public_records,
                changed=False,
                message="snapshot has no valid content hash",
            )

        previous = self.state_store.load()
        changed = previous is None or previous.content_hash != content_hash
        if dry_run:
            return PublishResult("dry_run", public_records, changed=changed)
        if not changed:
            return PublishResult(
                "unchanged",
                public_records,
                changed=False,
                deployment_url=previous.deployment_url if previous else None,
            )

        snapshot_path: Path | None = None
        try:
            serialized = self.snapshot_serializer(snapshot)
            if not isinstance(serialized, str):
                raise TypeError("snapshot serializer must return text")
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                prefix="knowledge-site-snapshot-",
                suffix=".json",
                delete=False,
            ) as temporary:
                snapshot_path = Path(temporary.name)
                temporary.write(serialized)
                temporary.flush()
                os.fsync(temporary.fileno())

            build_env = self._build_env(snapshot_path)
            build_result = self._invoke(BUILD_COMMAND, build_env)
            if not _command_succeeded(build_result):
                return PublishResult(
                    "failed",
                    public_records,
                    changed=True,
                    message="site build failed",
                )

            scan_dist(
                self.project_dir / "web" / "dist",
                privacy_sentinels=self._scan_sentinels(),
            )
            deploy_result = self._invoke(DEPLOY_COMMAND, self._deployment_env())
            if not _command_succeeded(deploy_result):
                return PublishResult(
                    "failed",
                    public_records,
                    changed=True,
                    message="site deployment failed",
                )

            deployment_url = _deployment_url(deploy_result)
            try:
                self.state_store.save_success(content_hash, deployment_url)
            except Exception:
                return PublishResult(
                    "failed",
                    public_records,
                    changed=True,
                    message="site state update failed",
                )
            return PublishResult(
                "deployed",
                public_records,
                changed=True,
                deployment_url=deployment_url,
            )
        except Exception as exc:
            # Never return command output or exception text: it may contain a secret.
            message = "site publish failed"
            if isinstance(exc, DistScanError):
                message = "site dist privacy scan failed"
            return PublishResult("failed", public_records, changed=True, message=message)
        finally:
            if snapshot_path is not None:
                try:
                    snapshot_path.unlink()
                except OSError:
                    pass

    def _invoke(self, argv: Sequence[str], env: dict[str, str]) -> object:
        try:
            return self.command_runner(tuple(argv), cwd=self.project_dir, env=env)
        except Exception:
            return SimpleFailedCommand()

    @staticmethod
    def _content_hash(snapshot: object) -> str:
        content_hash = getattr(snapshot, "content_hash")
        if not isinstance(content_hash, str) or not content_hash.strip():
            raise ValueError("invalid snapshot hash")
        return content_hash

    @staticmethod
    def _public_record_count(snapshot: object) -> int:
        items = getattr(snapshot, "items", ())
        try:
            return len(items)
        except TypeError:
            return sum(1 for _ in items)

    def _build_env(self, snapshot_path: Path) -> dict[str, str]:
        env = os.environ.copy()
        for name in tuple(env):
            upper_name = name.upper()
            if (
                upper_name.endswith(("_API_KEY", "_TOKEN", "_SECRET", "_PASSWORD"))
                or upper_name in {
                    "LARK_APP_ID",
                    "LARK_TABLE_ID",
                    "DEEPSEEK_BASE_URL",
                    "DEEPSEEK_MODEL",
                    "VERCEL_ORG_ID",
                    "VERCEL_PROJECT_ID",
                }
            ):
                env.pop(name, None)
        env["KNOWLEDGE_SITE_DATA_FILE"] = str(snapshot_path)
        if self.public_url is not None:
            env["SITE_PUBLIC_URL"] = self.public_url
        return env

    def _deployment_env(self) -> dict[str, str]:
        env = os.environ.copy()
        if self.vercel_token is not None:
            env["VERCEL_TOKEN"] = self.vercel_token
        if self.vercel_org_id is not None:
            env["VERCEL_ORG_ID"] = self.vercel_org_id
        if self.vercel_project_id is not None:
            env["VERCEL_PROJECT_ID"] = self.vercel_project_id
        return env

    def _scan_sentinels(self) -> tuple[str, ...]:
        values = list(self.privacy_sentinels)
        if self.vercel_token:
            values.append(self.vercel_token)
        return tuple(values)


class SimpleFailedCommand:
    returncode = 1
