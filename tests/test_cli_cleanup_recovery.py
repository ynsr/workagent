"""CLI tests for cleanup --auto-sync, --auto-fix-tests, --dry-run, and --force interactions."""
from __future__ import annotations

import json
import shlex
from pathlib import Path

import pytest
from typer.testing import CliRunner

from workagent import cleanup_recovery as cr, cli, cli_cleanup, store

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

    from workagent import cli_cleanup
    monkeypatch.setattr(cr, "run_tests_with_autofix", fake_run_tests_with_autofix)
    monkeypatch.setattr(cli_cleanup, "_cleanup_one", lambda *a, **kw: {"key": "K-2", "status": "cleaned", "removed": []})

    res = runner.invoke(cli.app, ["cleanup", "K-2", "--auto-fix-tests", "--force", "--yes", "--json"])
    assert res.exit_code == 0, res.output
    assert len(seen) == 1
    assert seen[0].run_tests is True
    assert seen[0].auto_fix_tests is True


def test_cleanup_integration_autofix_then_autosync_then_merge(isolated_config, monkeypatch, tmp_path: Path) -> None:
    """End-to-end integration: failing test -> auto-fix commit -> re-test pass -> conflicted PR -> auto-sync -> merge -> soft-delete."""
    import subprocess
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)
    flag_file = repo / "ok.txt"
    flag_file.write_text("bad\n")
    subprocess.run(["git", "add", "ok.txt"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "checkout", "-b", "feat/int-294"], cwd=repo, check=True, capture_output=True)

    pr_url = "https://github.com/o/r/pull/294"
    store.record_link("INT-294", {"repo": str(repo), "worktree": str(repo), "branch": "feat/int-294", "pr_url": pr_url})
    monkeypatch.setattr(store, "load_repos", lambda: {"repo": {"path": str(repo), "commands": {"pre-release": "grep -q fixed ok.txt"}}})

    def fake_harness(_key, _entry, _cfg, _prompt):
        flag_file.write_text("fixed\n")
        subprocess.run(["git", "add", "ok.txt"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "fix test"], cwd=repo, check=True, capture_output=True)

    monkeypatch.setattr(cr, "_default_harness_invoke", fake_harness)
    monkeypatch.setattr(cr, "_git_unpushed", lambda _wt, _br: [])
    monkeypatch.setattr(cli, "_status_cells", lambda *a, **kw: {"pr_data": {"state": "OPEN"}})
    monkeypatch.setattr(
        cli, "_resolve_branch_pr",
        lambda *a, **kw: (pr_url, {"state": "OPEN", "mergeable": "CONFLICTING", "merge_state": "DIRTY"}, False),
    )
    from workagent import cli_sync as _cs
    monkeypatch.setattr(_cs, "_sync_one", lambda *a, **kw: {"result": "rebased"})
    monkeypatch.setattr(
        cr, "wait_post_push_settle",
        lambda **kw: {"state": "OPEN", "mergeable": "MERGEABLE", "merge_state": "CLEAN"},
    )
    merged_called = {"n": 0}
    monkeypatch.setattr(cli, "_merge_pr", lambda *a, **kw: merged_called.__setitem__("n", merged_called["n"] + 1) or True)

    res = runner.invoke(cli.app, ["cleanup", "INT-294", "--auto-sync", "--auto-fix-tests", "--yes", "--json"])
    assert res.exit_code == 0, res.output
    out = json.loads(res.stdout)
    assert out["status"] == "cleaned"
    assert merged_called["n"] == 1


def test_cleanup_integration_autofix_env_fix_without_head_change(isolated_config, monkeypatch, tmp_path: Path) -> None:
    """End-to-end: failing test fixed by clearing external cache (HEAD unchanged) -> re-test passes -> merge without settle."""
    import subprocess
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)
    (repo / "README.md").write_text("ok\n")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "checkout", "-b", "feat/int-337"], cwd=repo, check=True, capture_output=True)

    cache_marker = tmp_path / "stale.lastUpdated"
    cache_marker.write_text("stale\n")

    pr_url = "https://github.com/o/r/pull/337"
    store.record_link("INT-337", {"repo": str(repo), "worktree": str(repo), "branch": "feat/int-337", "pr_url": pr_url})
    monkeypatch.setattr(
        store, "load_repos",
        lambda: {"repo": {"path": str(repo), "commands": {"pre-release": f"test ! -f {shlex.quote(str(cache_marker))}"}}},
    )

    def fake_harness(_key, _entry, _cfg, _prompt):
        cache_marker.unlink()

    monkeypatch.setattr(cr, "_default_harness_invoke", fake_harness)
    monkeypatch.setattr(cr, "_git_unpushed", lambda _wt, _br: [])
    monkeypatch.setattr(cli, "_status_cells", lambda *a, **kw: {"pr_data": {"state": "OPEN"}})
    monkeypatch.setattr(
        cli, "_resolve_branch_pr",
        lambda *a, **kw: (pr_url, {"state": "OPEN", "mergeable": "MERGEABLE", "merge_state": "CLEAN"}, False),
    )
    settle_called = {"n": 0}
    monkeypatch.setattr(
        cr, "wait_post_push_settle",
        lambda **kw: settle_called.__setitem__("n", settle_called["n"] + 1) or {"state": "OPEN", "mergeable": "MERGEABLE", "merge_state": "CLEAN"},
    )
    merged_called = {"n": 0}
    monkeypatch.setattr(cli, "_merge_pr", lambda *a, **kw: merged_called.__setitem__("n", merged_called["n"] + 1) or True)

    res = runner.invoke(cli.app, ["cleanup", "INT-337", "--auto-fix-tests", "--yes", "--json"])
    assert res.exit_code == 0, res.output
    out = json.loads(res.stdout)
    assert out["status"] == "cleaned"
    assert merged_called["n"] == 1
    assert settle_called["n"] == 0


def test_cleanup_defaults_enabled_and_opt_out_flags(isolated_config, monkeypatch, tmp_path: Path) -> None:
    """Cleanup enables run-tests, auto-fix-tests, and auto-sync by default and supports opt-out."""
    repo = tmp_path / "repo"
    repo.mkdir()
    store.record_link("DEF-1", {"repo": str(repo), "worktree": str(repo), "branch": "feat/def-1"})
    monkeypatch.setattr(store, "load_repos", lambda: {"repo": {"path": str(repo), "commands": {"pre-release": "pytest"}}})

    # Default dry-run enables all three
    res = runner.invoke(cli.app, ["cleanup", "DEF-1", "--dry-run", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["run_tests"] is True
    assert data["auto_fix_tests"] is True
    assert data["auto_sync"] is True
    assert data["test_command"] == "pytest"

    # --no-run-tests implicitly disables auto_fix_tests while keeping auto_sync
    res2 = runner.invoke(cli.app, ["cleanup", "DEF-1", "--no-run-tests", "--dry-run", "--json"])
    assert res2.exit_code == 0, res2.output
    data2 = json.loads(res2.stdout)
    assert data2.get("run_tests") is None
    assert data2["auto_fix_tests"] is False
    assert data2["auto_sync"] is True

    # Opting out of all three leaves no recovery block
    res3 = runner.invoke(cli.app, ["cleanup", "DEF-1", "--no-run-tests", "--no-auto-sync", "--dry-run", "--json"])
    assert res3.exit_code == 0, res3.output
    data3 = json.loads(res3.stdout)
    assert "run_tests" not in data3
    assert "auto_sync" not in data3
    assert "auto_fix_tests" not in data3

    # Explicit contradiction rejected
    res4 = runner.invoke(cli.app, ["cleanup", "DEF-1", "--no-run-tests", "--auto-fix-tests", "--dry-run"])
    assert res4.exit_code == 2


def test_cleanup_default_run_tests_skips_when_no_prerelease_configured(isolated_config, monkeypatch, tmp_path: Path) -> None:
    """Default-on run_tests skips gracefully when repo has no pre-release command; explicit --run-tests still exits 2."""
    repo = tmp_path / "repo"
    repo.mkdir()
    store.record_link("DEF-2", {"repo": str(repo), "worktree": str(repo), "branch": "feat/def-2"})
    monkeypatch.setattr(store, "load_repos", lambda: {"repo": {"path": str(repo), "commands": {}}})

    res = runner.invoke(cli.app, ["cleanup", "DEF-2", "--dry-run", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert "run_tests" not in data
    assert data["auto_sync"] is True
    assert data["auto_fix_tests"] is False

    res_explicit = runner.invoke(cli.app, ["cleanup", "DEF-2", "--run-tests", "--dry-run"])
    assert res_explicit.exit_code == 2

    # --no-auto-fix-tests alone should still skip gracefully when repo has no pre-release
    res_no_af = runner.invoke(cli.app, ["cleanup", "DEF-2", "--no-auto-fix-tests", "--dry-run", "--json"])
    assert res_no_af.exit_code == 0, res_no_af.output
    data_no_af = json.loads(res_no_af.stdout)
    assert "run_tests" not in data_no_af
    assert data_no_af["auto_fix_tests"] is False
    assert data_no_af["auto_sync"] is True


def test_cleanup_default_run_tests_skips_when_worktree_missing(isolated_config, monkeypatch, tmp_path: Path) -> None:
    """Default-on run_tests skips pre-release tests when the worktree directory is missing (dry-run and real run)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    missing_wt = tmp_path / "missing-wt"
    store.record_link("DEF-3", {"repo": str(repo), "worktree": str(missing_wt), "branch": "feat/def-3"})
    monkeypatch.setattr(store, "load_repos", lambda: {"repo": {"path": str(repo), "commands": {"pre-release": "pytest"}}})

    # --dry-run must mirror the real skip decision
    res_dry = runner.invoke(cli.app, ["cleanup", "DEF-3", "--dry-run", "--json"])
    assert res_dry.exit_code == 0, res_dry.output
    data_dry = json.loads(res_dry.stdout)
    assert "run_tests" not in data_dry
    assert "test_command" not in data_dry
    assert data_dry["auto_fix_tests"] is False
    assert data_dry["auto_sync"] is True

    # Non-dry-run also skips tests and proceeds to cleanup
    seen: list[dict] = []
    monkeypatch.setattr(cli_cleanup, "_cleanup_one", lambda *a, **k: seen.append(k) or {"status": "cleaned", "key": "DEF-3"})
    monkeypatch.setattr(cli_cleanup, "_run_cleanup_tests", lambda *a, **k: pytest.fail("tests must be skipped"))
    res_real = runner.invoke(cli.app, ["cleanup", "DEF-3", "--yes"])
    assert res_real.exit_code == 0, res_real.output
    assert len(seen) == 1
    assert seen[0]["recovery"].run_tests is False
    assert seen[0]["recovery"].auto_fix_tests is False
    assert seen[0]["recovery"].auto_sync is True


def test_flow_cleanup_step_rejects_no_run_tests_with_auto_fix(isolated_config, tmp_path: Path) -> None:
    """run_cleanup_step rejects {run_tests: false, auto_fix_tests: true} with exit_code=2."""
    from workagent.cli_flow_steps import run_cleanup_step
    from workagent.errors import HarnessError

    with pytest.raises(HarnessError) as exc_info:
        run_cleanup_step("DEF-4", {"run_tests": False, "auto_fix_tests": True}, False, None, None)
    assert exc_info.value.exit_code == 2


