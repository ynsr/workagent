"""Tests for CommandFailedError in release_gates and cleanup_tests hints."""
from __future__ import annotations

from pathlib import Path

import pytest

from workagent import cleanup_tests, release_gates, store
from workagent.errors import HarnessError


def test_run_repo_command_raises_command_failed_error_with_streams(isolated_config, tmp_path: Path) -> None:
    with pytest.raises(release_gates.CommandFailedError) as exc:
        release_gates.run_repo_command(
            "demo",
            "pre-release",
            "echo out-line; echo err-line >&2; exit 3",
            str(tmp_path),
            10,
        )
    err = exc.value
    assert isinstance(err, HarnessError)
    assert err.returncode == 3
    assert "out-line" in err.stdout
    assert "err-line" in err.stderr


def test_validate_run_tests_suggests_detected_prerelease_command(isolated_config, monkeypatch, capsys, tmp_path: Path) -> None:
    import typer
    repo_dir = tmp_path / "my-repo"
    repo_dir.mkdir()
    (repo_dir / "pyproject.toml").write_text("[project]\n")
    (repo_dir / "uv.lock").write_text("")
    monkeypatch.setattr(store, "load_repos", lambda: {"my-repo": {"path": str(repo_dir), "commands": {}}})
    entry = {"repo": str(repo_dir), "worktree": str(repo_dir), "branch": "feat/x"}

    with pytest.raises(typer.Exit) as exc:
        cleanup_tests.validate_run_tests(entry, "10m")
    assert exc.value.exit_code == 2
    assert "workagent repo update my-repo --pre-release 'uv sync --frozen; uv run pytest'" in capsys.readouterr().err
