from importlib.metadata import version as distribution_version

import pytest

from knowledge_worker import __version__
from knowledge_worker.cli import main


def test_package_exposes_a_version():
    assert __version__ == "0.1.0"


def test_distribution_metadata_matches_package_version():
    assert distribution_version("knowledge-worker") == __version__


def test_cli_help_is_available(capsys):
    with pytest.raises(SystemExit) as exc_info:
        main(["--help"])

    assert exc_info.value.code == 0
    assert "usage:" in capsys.readouterr().out


def test_cli_version_is_available(capsys):
    with pytest.raises(SystemExit) as exc_info:
        main(["--version"])

    assert exc_info.value.code == 0
    assert capsys.readouterr().out.strip() == "0.1.0"
