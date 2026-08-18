from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from knowledge_worker.site_publisher import DEPLOY_COMMAND, SitePublisher, SiteStateStore


@dataclass(frozen=True)
class FakeSnapshot:
    content_hash: str
    items: tuple[dict[str, Any], ...] = ()
    generated_at: str = "2026-08-18T08:00:00Z"


def serialize_fake_snapshot(snapshot: FakeSnapshot) -> str:
    return json.dumps(
        {
            "schema_version": 1,
            "generated_at": snapshot.generated_at,
            "content_hash": snapshot.content_hash,
            "items": list(snapshot.items),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def test_vercel_cli_is_declared_in_the_web_project() -> None:
    manifest = json.loads((Path(__file__).parents[1] / "web" / "package.json").read_text())

    assert manifest["devDependencies"]["vercel"]
    assert DEPLOY_COMMAND[:4] == ("pnpm", "--dir", "web", "exec")


def completed(returncode: int = 0, *, stdout: str = "", stderr: str = "") -> SimpleNamespace:
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


def test_state_store_saves_and_loads_success_atomically(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    replacements: list[tuple[Path, Path]] = []
    real_replace = __import__("os").replace

    def recording_replace(source: str | Path, target: str | Path) -> None:
        replacements.append((Path(source), Path(target)))
        real_replace(source, target)

    monkeypatch.setattr("knowledge_worker.site_publisher.os.replace", recording_replace)
    store = SiteStateStore(tmp_path / "state")

    store.save_success("sha256:abc", "https://example.vercel.app")

    assert store.load() is not None
    assert store.load().content_hash == "sha256:abc"
    assert store.load().deployment_url == "https://example.vercel.app"
    assert replacements
    assert replacements[-1][1] == tmp_path / "state" / "state.json"
    assert not list((tmp_path / "state").glob("*.tmp"))


def test_state_store_treats_missing_and_malformed_state_as_empty(tmp_path: Path) -> None:
    store = SiteStateStore(tmp_path / "state")
    assert store.load() is None

    store.state_path.parent.mkdir()
    store.state_path.write_text("not-json", encoding="utf-8")
    assert store.load() is None

    store.state_path.write_text(json.dumps({"content_hash": 42}), encoding="utf-8")
    assert store.load() is None


def test_unchanged_content_skips_build_and_deploy(tmp_path: Path) -> None:
    store = SiteStateStore(tmp_path / "state")
    store.save_success("sha256:same", "https://old.example")
    calls: list[tuple[tuple[str, ...], dict[str, str]]] = []

    def runner(argv: tuple[str, ...], *, cwd: Path, env: dict[str, str]) -> SimpleNamespace:
        calls.append((argv, env))
        raise AssertionError("unchanged content must not invoke a command")

    publisher = SitePublisher(
        project_dir=tmp_path,
        state_store=store,
        command_runner=runner,
        snapshot_serializer=serialize_fake_snapshot,
    )

    result = publisher.publish(FakeSnapshot("sha256:same"))

    assert result.status == "unchanged"
    assert result.changed is False
    assert result.deployment_url == "https://old.example"
    assert calls == []


def test_dry_run_never_builds_deploys_or_updates_state(tmp_path: Path) -> None:
    store = SiteStateStore(tmp_path / "state")
    store.save_success("sha256:old", "https://old.example")
    calls: list[tuple[str, ...]] = []

    def runner(argv: tuple[str, ...], *, cwd: Path, env: dict[str, str]) -> SimpleNamespace:
        calls.append(argv)
        return completed()

    publisher = SitePublisher(
        project_dir=tmp_path,
        state_store=store,
        command_runner=runner,
        snapshot_serializer=serialize_fake_snapshot,
    )

    result = publisher.publish(FakeSnapshot("sha256:new"), dry_run=True)

    assert result.status == "dry_run"
    assert result.changed is True
    assert result.public_records == 0
    assert calls == []
    assert store.load().content_hash == "sha256:old"


def test_disabled_publishing_does_not_read_state_or_run_commands(tmp_path: Path) -> None:
    class ExplodingStateStore:
        def load(self) -> None:
            raise AssertionError("disabled publishing must not inspect state")

    def runner(argv: tuple[str, ...], *, cwd: Path, env: dict[str, str]) -> SimpleNamespace:
        raise AssertionError("disabled publishing must not invoke commands")

    publisher = SitePublisher(
        project_dir=tmp_path,
        state_store=ExplodingStateStore(),  # type: ignore[arg-type]
        command_runner=runner,
        snapshot_serializer=serialize_fake_snapshot,
        enabled=False,
    )

    result = publisher.publish(FakeSnapshot("sha256:new", items=({"title": "公开"},)))

    assert result.status == "disabled"
    assert result.changed is False
    assert result.public_records == 1


def test_build_receives_snapshot_file_and_deploy_uses_project_locked_vercel(
    tmp_path: Path,
) -> None:
    store = SiteStateStore(tmp_path / "state")
    calls: list[tuple[tuple[str, ...], Path, dict[str, str]]] = []
    secret = "vercel-secret-value"

    def runner(argv: tuple[str, ...], *, cwd: Path, env: dict[str, str]) -> SimpleNamespace:
        calls.append((argv, cwd, env))
        if argv == ("pnpm", "--dir", "web", "build"):
            snapshot_path = Path(env["KNOWLEDGE_SITE_DATA_FILE"])
            assert snapshot_path.exists()
            assert json.loads(snapshot_path.read_text(encoding="utf-8"))["content_hash"] == "sha256:new"
            dist = tmp_path / "web" / "dist"
            dist.mkdir(parents=True)
            (dist / "index.html").write_text("public", encoding="utf-8")
            return completed()
        assert argv == ("pnpm", "--dir", "web", "exec", "vercel", "deploy", "dist", "--prod", "--yes")
        assert secret not in argv
        assert env["VERCEL_TOKEN"] == secret
        return completed(stdout="Production: https://new.example.vercel.app\n")

    publisher = SitePublisher(
        project_dir=tmp_path,
        state_store=store,
        command_runner=runner,
        snapshot_serializer=serialize_fake_snapshot,
        vercel_token=secret,
    )

    result = publisher.publish(FakeSnapshot("sha256:new", items=({"title": "公开"},)))

    assert result.status == "deployed"
    assert result.changed is True
    assert result.public_records == 1
    assert result.deployment_url == "https://new.example.vercel.app"
    assert len(calls) == 2
    assert calls[0][0] == ("pnpm", "--dir", "web", "build")
    assert calls[0][1] == tmp_path
    assert calls[0][2]["KNOWLEDGE_SITE_DATA_FILE"]
    assert calls[0][2].get("VERCEL_TOKEN") != secret
    assert not Path(calls[0][2]["KNOWLEDGE_SITE_DATA_FILE"]).exists()
    assert store.load().content_hash == "sha256:new"
    assert store.load().deployment_url == "https://new.example.vercel.app"


def test_privacy_scan_failure_does_not_deploy_or_replace_successful_state(tmp_path: Path) -> None:
    store = SiteStateStore(tmp_path / "state")
    store.save_success("sha256:old", "https://old.example")
    calls: list[tuple[str, ...]] = []

    def runner(argv: tuple[str, ...], *, cwd: Path, env: dict[str, str]) -> SimpleNamespace:
        calls.append(argv)
        dist = tmp_path / "web" / "dist"
        dist.mkdir(parents=True)
        (dist / "index.html").write_text("PRIVATE_TEST_SENTINEL", encoding="utf-8")
        return completed()

    publisher = SitePublisher(
        project_dir=tmp_path,
        state_store=store,
        command_runner=runner,
        snapshot_serializer=serialize_fake_snapshot,
        privacy_sentinels=("PRIVATE_TEST_SENTINEL",),
    )

    result = publisher.publish(FakeSnapshot("sha256:new"))

    assert result.status == "failed"
    assert "PRIVATE_TEST_SENTINEL" not in (result.message or "")
    assert calls == [("pnpm", "--dir", "web", "build")]
    assert store.load().content_hash == "sha256:old"
    assert not list(tmp_path.glob("knowledge-site-snapshot-*.json"))


@pytest.mark.parametrize("failure_stage", ["build", "deploy"])
def test_build_or_deploy_failure_preserves_successful_state_and_cleans_snapshot(
    tmp_path: Path, failure_stage: str
) -> None:
    store = SiteStateStore(tmp_path / "state")
    store.save_success("sha256:old", "https://old.example")
    calls: list[tuple[str, ...]] = []

    def runner(argv: tuple[str, ...], *, cwd: Path, env: dict[str, str]) -> SimpleNamespace:
        calls.append(argv)
        if argv == ("pnpm", "--dir", "web", "build"):
            if failure_stage == "build":
                return completed(1, stderr="build failed with private details")
            dist = tmp_path / "web" / "dist"
            dist.mkdir(parents=True)
            (dist / "index.html").write_text("public", encoding="utf-8")
            return completed()
        return completed(1, stderr="deployment failed with private details")

    publisher = SitePublisher(
        project_dir=tmp_path,
        state_store=store,
        command_runner=runner,
        snapshot_serializer=serialize_fake_snapshot,
        vercel_token="secret",
    )

    result = publisher.publish(FakeSnapshot("sha256:new"))

    assert result.status == "failed"
    assert store.load().content_hash == "sha256:old"
    assert store.load().deployment_url == "https://old.example"
    assert not list(tmp_path.glob("knowledge-site-snapshot-*.json"))
    if failure_stage == "build":
        assert calls == [("pnpm", "--dir", "web", "build")]
    else:
        assert calls == [
            ("pnpm", "--dir", "web", "build"),
            ("pnpm", "--dir", "web", "exec", "vercel", "deploy", "dist", "--prod", "--yes"),
        ]


def test_unknown_private_keys_in_dist_json_fail_scan(tmp_path: Path) -> None:
    store = SiteStateStore(tmp_path / "state")

    def runner(argv: tuple[str, ...], *, cwd: Path, env: dict[str, str]) -> SimpleNamespace:
        dist = tmp_path / "web" / "dist"
        dist.mkdir(parents=True)
        (dist / "data.json").write_text(
            json.dumps({"schema_version": 1, "items": [], "base_record_id": "rec-private"}),
            encoding="utf-8",
        )
        return completed()

    publisher = SitePublisher(
        project_dir=tmp_path,
        state_store=store,
        command_runner=runner,
        snapshot_serializer=serialize_fake_snapshot,
    )

    result = publisher.publish(FakeSnapshot("sha256:new"))

    assert result.status == "failed"
    assert "base_record_id" not in (result.message or "")
