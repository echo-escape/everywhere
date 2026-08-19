#!/usr/bin/env bash

set -euo pipefail

script_dir="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
repo_root="$(cd -- "$script_dir/.." && pwd)"

exec uv run --project "$repo_root" --all-extras python -m knowledge_worker.cli --once "$@"
