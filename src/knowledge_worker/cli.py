"""Single-run orchestration and command-line entry point."""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from knowledge_worker import __version__
from knowledge_worker.config import ConfigurationError, WorkerConfig
from knowledge_worker.deepseek import DeepSeekClient
from knowledge_worker.domain import Status, is_stale_lock
from knowledge_worker.errors import KnowledgeWorkerError
from knowledge_worker.lark_cli import LarkCliRepository
from knowledge_worker.lark_drive import LarkDriveArchive
from knowledge_worker.public_site import PublicExportError, build_public_snapshot
from knowledge_worker.ports import (
    AttachmentDownloader,
    Clock,
    FileArchive,
    KnowledgeRepository,
    ModelClient,
)
from knowledge_worker.processor import process_record
from knowledge_worker.site_publisher import PublishResult, SitePublisher, SiteStateStore


class _SystemClock:
    def utcnow(self) -> datetime:
        return datetime.now(timezone.utc)


@dataclass(frozen=True, slots=True)
class RunSummary:
    """JSON-safe counts for one finite worker invocation."""

    processed: int = 0
    completed: int = 0
    skipped: int = 0
    needs_input: int = 0
    retry_waiting: int = 0
    failed: int = 0
    elapsed_seconds: float = 0.0
    publish: dict[str, object] | None = None

    def to_dict(self) -> dict[str, object]:
        payload = asdict(self)
        if payload["publish"] is None:
            payload.pop("publish")
        return payload

    def to_json(self) -> str:
        return json.dumps(
            self.to_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )


def run_once(
    repository: KnowledgeRepository,
    model_client: ModelClient,
    *,
    batch_limit: int | None = None,
    config: WorkerConfig | None = None,
    clock: Clock | None = None,
    dry_run: bool = False,
    file_archive: FileArchive | None = None,
    attachment_downloader: AttachmentDownloader | None = None,
) -> RunSummary:
    """Process at most one finite batch and return only aggregate metadata."""
    worker_config = config or WorkerConfig()
    limit = worker_config.batch_limit if batch_limit is None else batch_limit
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise ValueError("batch_limit must be a positive integer")

    time_source = clock or _SystemClock()
    started = time.monotonic()
    now = time_source.utcnow()
    records = repository.list_due_records(now=now, limit=limit)
    counts = {
        "processed": 0,
        "completed": 0,
        "skipped": 0,
        "needs_input": 0,
        "retry_waiting": 0,
        "failed": 0,
    }
    stale_after = timedelta(minutes=worker_config.stale_lock_minutes)

    for record in records[:limit]:
        counts["processed"] += 1
        if dry_run or (
            Status(record.status) is Status.PROCESSING
            and not is_stale_lock(record, now, stale_after)
        ):
            counts["skipped"] += 1
            continue

        outcome = process_record(
            record,
            repository,
            model_client,
            config=worker_config,
            clock=time_source,
            file_archive=file_archive,
            attachment_downloader=attachment_downloader,
        )
        status = outcome.status
        if outcome.skipped_duplicate or status in {Status.PROCESSING, Status.AI_SKIPPED}:
            counts["skipped"] += 1
        elif status is Status.COMPLETED:
            counts["completed"] += 1
        elif status is Status.NEEDS_INPUT:
            counts["needs_input"] += 1
        elif status is Status.RETRY_WAITING:
            counts["retry_waiting"] += 1
        elif status is Status.FAILED:
            counts["failed"] += 1
        else:
            counts["skipped"] += 1

    counts["elapsed_seconds"] = round(time.monotonic() - started, 6)
    return RunSummary(**counts)


def publish_site(
    repository: object,
    config: WorkerConfig,
    *,
    dry_run: bool = False,
) -> PublishResult:
    """Export the current public records and hand the snapshot to the publisher."""
    if not config.site_publish_enabled:
        return PublishResult("disabled", public_records=0, changed=False)

    try:
        snapshot = build_public_snapshot(repository)  # type: ignore[arg-type]
        publisher = SitePublisher(
            project_dir=Path.cwd(),
            state_store=SiteStateStore(config.site_state_dir),
            enabled=True,
            vercel_token=config.vercel_token or None,
            vercel_org_id=config.vercel_org_id or None,
            vercel_project_id=config.vercel_project_id or None,
            public_url=config.site_public_url or None,
        )
        result = publisher.publish(snapshot, dry_run=dry_run)
        return replace(result, warnings=tuple(snapshot.warnings))
    except (PublicExportError, OSError, RuntimeError, TypeError, ValueError):
        return PublishResult(
            "failed",
            public_records=0,
            changed=True,
            message="public site export failed",
        )


def _publish_summary(result: PublishResult, elapsed_seconds: float) -> dict[str, object]:
    summary: dict[str, object] = {
        "status": result.status,
        "public_records": result.public_records,
        "changed": result.changed,
        "elapsed_seconds": round(elapsed_seconds, 6),
    }
    if result.warnings:
        summary["warning_count"] = len(result.warnings)
    return summary


def _positive_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a positive integer") from exc
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return parsed


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="knowledge-worker",
        description="Personal knowledge capture worker",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=__version__,
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="process one finite batch and exit",
    )
    parser.add_argument(
        "--publish-site",
        action="store_true",
        help="publish the public site without processing the queue",
    )
    parser.add_argument(
        "--skip-publish",
        action="store_true",
        help="process the batch without checking the public site",
    )
    parser.add_argument(
        "--batch-limit",
        type=_positive_int,
        help="override the configured maximum number of records",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="list the due batch without claiming or updating records",
    )
    args = parser.parse_args(argv)
    if args.once and args.publish_site:
        parser.error("--once cannot be combined with --publish-site")
    if args.skip_publish and args.publish_site:
        parser.error("--skip-publish cannot be combined with --publish-site")
    if not args.once and not args.publish_site:
        return 0

    try:
        config = WorkerConfig.from_env(require_lark=True)
        publish_config = config
        if args.publish_site and not config.site_publish_enabled:
            publish_config = replace(config, site_publish_enabled=True)
        if publish_config.site_publish_enabled and (args.publish_site or (args.once and not args.skip_publish)):
            publish_config.validate_for_publish(dry_run=args.dry_run)
        if not config.lark_app_id:
            raise ConfigurationError("Missing required configuration: LARK_APP_ID")
        repository = LarkCliRepository(
            app_id=config.lark_app_id,
            app_token=config.lark_app_token,
            table_id=config.lark_table_id,
        )
        file_archive = (
            LarkDriveArchive(
                config.lark_drive_base_url,
                config.lark_drive_folder_token,
            )
            if config.lark_drive_base_url
            else None
        )
        if args.publish_site:
            started = time.monotonic()
            result = publish_site(repository, publish_config, dry_run=args.dry_run)
            output = {"publish": _publish_summary(result, time.monotonic() - started)}
            print(json.dumps(output, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
            return 2 if result.status == "failed" else 0

        model_client = DeepSeekClient(config)
        summary = run_once(
            repository,
            model_client,
            batch_limit=args.batch_limit,
            config=config,
            dry_run=args.dry_run,
            file_archive=file_archive,
            attachment_downloader=repository,
        )
        if not args.skip_publish:
            started = time.monotonic()
            result = publish_site(repository, publish_config, dry_run=args.dry_run)
            summary = replace(
                summary,
                publish=_publish_summary(result, time.monotonic() - started),
            )
            publish_failed = result.status == "failed"
        else:
            publish_failed = False
    except (ConfigurationError, KnowledgeWorkerError, OSError, RuntimeError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False, sort_keys=True))
        return 1

    print(summary.to_json())
    return 2 if publish_failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
