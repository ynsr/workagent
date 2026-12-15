"""CLI tests for cleanup --auto-sync, --auto-fix-tests, --dry-run, and --force interactions."""
from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from workagent import cleanup_recovery as cr, cli, store

runner = CliRunner()


def test_cleanup_invalid_recovery_flags(isolated_config) -> None:
    for argv in (
        ["cleanup", "--merged", "--yes", "--auto-sync"],
        ["cleanup", "--released", "--yes", "--auto-fix-tests"],
        ["cleanup", "K-1", "--max-sync-retries", "0"],
        ["cleanup", "K-1", "--max-fix-retries", "0"],
        ["cleanup", "K-1", "--ci-timeout", "notaduration"],
        ["cleanup", "K-1", "--run-mode", "bogus"],
        ["cleanup", "K-1", "--acp", "--run-mode", "headless"],
    ):
        res = runner.invoke(cli.app, argv)
        assert res.exit_code == 2, f"expected exit 2 for {argv}, got {res.exit_code}: {res.output}"


def test_cleanup_dry_run_reports_recovery_plan(isolated_config, monkeypatch, tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pyproject.toml").write_text("[project]\n")
    (repo / "uv.lock").write_text("")
    store.record_link("K-1", {"repo": str(repo), "worktree": str(repo), "branch": "feat/k-1", "pr_url": "https://github.com/o/r/pull/1"})
    monkeypatch.setattr(store, "load_repos", lambda: {"repo": {"path": str(repo), "commands": {"pre-release": "uv run pytest"}}})

    res = runner.invoke(
        cli.app,
        ["cleanup", "K-1", "--auto-sync", "--auto-fix-tests", "--max-sync-retries", "3",
         "--max-fix-retries", "4", "--ci-timeout", "20m", "--harness", "omp", "--dry-run", "--json"],
    )
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["auto_sync"] is True
    assert data["auto_fix_tests"] is True
    assert data["run_tests"] is True
    assert data["max_sync_retries"] == 3
    assert data["max_fix_retries"] == 4
    assert data["ci_timeout"] == "20m"
    assert data["test_command"] == "uv run pytest"
    assert data["detected_ecosystems"] == ["python:uv"]
    assert data["harness"] == "omp"
    assert data["run_mode"] == "headless"


def test_cleanup_auto_fix_implies_run_tests_and_force_never_bypasses(isolated_config, monkeypatch, tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    store.record_link("K-2", {"repo": str(repo), "worktree": str(repo), "branch": "feat/k-2"})
    monkeypatch.setattr(store, "load_repos", lambda: {"repo": {"path": str(repo), "commands": {"pre-release": "true"}}})
    seen: list[cr.RecoveryConfig] = []

    def fake_run_tests_with_autofix(*, key, entry, cfg, **kw):
        seen.append(cfg)
        return False

    monkeypatch.setattr(cr, "run_tests_with_autofix", fake_run_tests_with_autofix)
    monkeypatch.setattr(cli, "_cleanup_one", lambda *a, **kw: {"key": "K-2", "status": "cleaned", "removed": []})

    res = runner.invoke(cli.app, ["cleanup", "K-2", "--auto-fix-tests", "--force", "--yes", "--json"])
    assert res.exit_code == 0, res.output
    assert len(seen) == 1
    assert seen[0].run_tests is True
    assert seen[0].auto_fix_tests is True
