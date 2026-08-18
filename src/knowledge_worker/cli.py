"""Single-run orchestration and command-line entry point."""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone

from knowledge_worker import __version__
from knowledge_worker.config import ConfigurationError, WorkerConfig
from knowledge_worker.deepseek import DeepSeekClient
from knowledge_worker.domain import Status, is_stale_lock
from knowledge_worker.errors import KnowledgeWorkerError
from knowledge_worker.lark_cli import LarkCliRepository
from knowledge_worker.ports import Clock, KnowledgeRepository, ModelClient
from knowledge_worker.processor import process_record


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

    def to_dict(self) -> dict[str, int | float]:
        return asdict(self)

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
    if not args.once:
        return 0

    try:
        config = WorkerConfig.from_env(require_lark=True)
        if not config.lark_app_id:
            raise ConfigurationError("Missing required configuration: LARK_APP_ID")
        repository = LarkCliRepository(
            app_id=config.lark_app_id,
            app_token=config.lark_app_token,
            table_id=config.lark_table_id,
        )
        model_client = DeepSeekClient(config)
        summary = run_once(
            repository,
            model_client,
            batch_limit=args.batch_limit,
            config=config,
            dry_run=args.dry_run,
        )
    except (ConfigurationError, KnowledgeWorkerError, OSError, RuntimeError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False, sort_keys=True))
        return 1

    print(summary.to_json())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
