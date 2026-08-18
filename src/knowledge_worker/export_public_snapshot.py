"""Export the approved public Base view into a Git-trackable snapshot."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from datetime import datetime
import json
import os
from pathlib import Path
import tempfile

from .config import ConfigurationError, WorkerConfig
from .lark_cli import LarkCliRepository
from .public_site import PublicKnowledgeSource, build_public_snapshot, serialize_snapshot


DEFAULT_OUTPUT = Path("web/data/public-snapshot.json")


def export_snapshot(
    source: PublicKnowledgeSource,
    output_path: str | Path,
    *,
    generated_at: datetime | str | None = None,
) -> bool:
    """Write a public snapshot only when its content hash has changed."""
    output = Path(output_path)
    if output.exists() and not output.is_file():
        raise ValueError("output path must be a file path")

    snapshot = build_public_snapshot(source, generated_at=generated_at)
    serialized = serialize_snapshot(snapshot) + "\n"

    if output.exists():
        try:
            existing = json.loads(output.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
            existing = None
        if isinstance(existing, dict) and existing.get("content_hash") == snapshot.content_hash:
            return False

    output.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=output.parent,
            prefix=f".{output.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(serialized)
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_path, output)
        temporary_path = None
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink()
            except OSError:
                pass
    return True


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export the public knowledge snapshot")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)

    try:
        config = WorkerConfig.from_env(require_lark=True)
        if not config.lark_app_id:
            raise ConfigurationError("Missing required configuration: LARK_APP_ID")
        source = LarkCliRepository(
            app_id=config.lark_app_id,
            app_token=config.lark_app_token,
            table_id=config.lark_table_id,
        )
        changed = export_snapshot(source, args.output)
    except (ConfigurationError, OSError, RuntimeError, TypeError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False, sort_keys=True))
        return 1

    payload = json.loads(args.output.read_text(encoding="utf-8"))
    print(
        json.dumps(
            {
                "changed": changed,
                "output": str(args.output),
                "content_hash": payload["content_hash"],
                "public_records": len(payload["items"]),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
