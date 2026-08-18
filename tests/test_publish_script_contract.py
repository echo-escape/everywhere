from __future__ import annotations

from pathlib import Path
import subprocess


SCRIPT = Path(__file__).parents[1] / "scripts" / "publish-public-snapshot.sh"


def test_publish_script_exists_and_has_strict_shell_contract() -> None:
    script = SCRIPT.read_text(encoding="utf-8")

    assert "set -euo pipefail" in script
    assert "KNOWLEDGE_WORKER_ENV_FILE" in script
    assert "--dry-run" in script
    assert 'git push origin "$branch"' in script
    assert "--force" not in script


def test_publish_script_fails_before_external_calls_when_env_file_is_missing(tmp_path: Path) -> None:
    result = subprocess.run(
        [str(SCRIPT), "--dry-run"],
        cwd=SCRIPT.parents[1],
        env={"KNOWLEDGE_WORKER_ENV_FILE": str(tmp_path / "missing.env")},
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0
    assert "environment file" in result.stderr
