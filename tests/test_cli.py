import runpy
from importlib.metadata import version

import pytest

from appraise.cli import DISTRIBUTION, main


def test_help_describes_the_tool(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--help"])

    assert exit_info.value.code == 0
    assert "six dimensions" in capsys.readouterr().out


def test_version_matches_package_metadata(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])

    assert exit_info.value.code == 0
    assert capsys.readouterr().out.strip() == f"appraise {version(DISTRIBUTION)}"


def test_no_arguments_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert capsys.readouterr().out.startswith("usage: appraise")


def test_runs_as_a_module(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.argv", ["appraise"])

    with pytest.raises(SystemExit) as exit_info:
        runpy.run_module("appraise", run_name="__main__")

    assert exit_info.value.code == 0
    assert capsys.readouterr().out.startswith("usage: appraise")
