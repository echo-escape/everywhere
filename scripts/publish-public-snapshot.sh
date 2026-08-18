#!/usr/bin/env bash

set -euo pipefail

dry_run=false
if [[ "${1:-}" == "--dry-run" ]]; then
  dry_run=true
  shift
fi
if [[ "$#" -gt 0 ]]; then
  printf 'usage: %s [--dry-run]\n' "$0" >&2
  exit 2
fi

script_dir="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
repo_root="$(cd -- "$script_dir/.." && pwd)"
env_file="${KNOWLEDGE_WORKER_ENV_FILE:-$repo_root/.env}"
snapshot_path="$repo_root/web/data/public-snapshot.json"

if [[ ! -f "$env_file" ]]; then
  printf 'environment file does not exist: %s\n' "$env_file" >&2
  exit 1
fi

cd "$repo_root"
set -a
# shellcheck disable=SC1090
source "$env_file"
set +a

uv run python -m knowledge_worker.export_public_snapshot --output "$snapshot_path"
uv run pytest tests/test_export_public_snapshot.py -q
env -u KNOWLEDGE_SITE_DATA_FILE pnpm --dir web build

branch="$(git symbolic-ref --quiet --short HEAD || true)"
if [[ -z "$branch" ]]; then
  printf 'refusing to publish from detached HEAD\n' >&2
  exit 1
fi

if [[ -z "$(git status --porcelain=v1 -- "$snapshot_path")" ]]; then
  printf 'public snapshot unchanged; nothing to commit\n'
  exit 0
fi

if [[ "$dry_run" == true ]]; then
  printf 'dry-run: public snapshot changed; no commit or push performed\n'
  exit 0
fi

git add -- "$snapshot_path"
git commit --only -- "$snapshot_path" -m "chore: update public knowledge snapshot"
git push origin "$branch"
printf 'published public snapshot on branch %s\n' "$branch"
