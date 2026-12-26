"""`cleanup --run-tests`."""
from __future__ import annotations

import pytest

from workagent import store
from tests.cli_helpers import _invoke


def _setup(tmp_path, monkeypatch, cmd):
    wt = tmp_path / "wt"; wt.mkdir()
    repo = tmp_path / "repo"; repo.mkdir()
    store.record_link("jira:IPG-1", {"issue": "IPG-1", "worktree": str(wt),
                                     "branch": "feat/1", "repo": str(repo)})
    commands = {"pre-release": cmd} if cmd else {}
    monkeypatch.setattr(store, "load_repos",
                        lambda: {"proj": {"path": str(repo), "commands": commands}})
    return wt


@pytest.mark.parametrize("flag", ["--merged", "--released"])
def test_rejected_with_bulk(isolated_config, flag):
    r = _invoke("cleanup", flag, "--run-tests", "--yes")
    assert r.exit_code == 2


def test_missing_pre_release_exit2_even_dry_run(isolated_config, tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, "")
    r = _invoke("cleanup", "jira:IPG-1", "--run-tests", "--dry-run")
    assert r.exit_code == 2


def test_empty_repo_does_not_match_cwd_repo(isolated_config, tmp_path, monkeypatch):
    from pathlib import Path
    import typer
    from workagent import cleanup_tests

    monkeypatch.setattr(store, "load_repos",
                        lambda: {"cwd_repo": {"path": str(Path.cwd()), "commands": {"pre-release": "true"}}})
    with pytest.raises(typer.Exit) as e:
        cleanup_tests.validate_run_tests({"repo": "", "worktree": str(tmp_path)}, "10m")
    assert e.value.exit_code == 2


def test_failing_tests_abort_before_cleanup(isolated_config, tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, "exit 3")
    from workagent import cli_cleanup
    monkeypatch.setattr(cli_cleanup, "_cleanup_one",
                        lambda *a, **k: pytest.fail("cleanup must not run"))
    r = _invoke("cleanup", "jira:IPG-1", "--run-tests", "--yes", "--force")
    assert r.exit_code == 1


def test_failing_tests_abort_merge_only(isolated_config, tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, "exit 3")
    from workagent import cli_cleanup
    monkeypatch.setattr(cli_cleanup, "_merge_only_one",
                        lambda *a, **k: pytest.fail("merge must not run"))
    r = _invoke("cleanup", "jira:IPG-1", "--merge-only", "--run-tests", "--yes")
    assert r.exit_code == 1


def test_passing_tests_proceed(isolated_config, tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, "true")
    from workagent import cli_cleanup
    seen = []
    monkeypatch.setattr(cli_cleanup, "_cleanup_one",
                        lambda *a, **k: seen.append(1) or {"status": "cleaned", "key": "jira:IPG-1"})
    r = _invoke("cleanup", "jira:IPG-1", "--run-tests", "--yes")
    assert r.exit_code == 0, r.output
    assert seen == [1]


def test_dry_run_reports_run_tests_and_command(isolated_config, tmp_path, monkeypatch):
    import json
    _setup(tmp_path, monkeypatch, "pytest -q")
    r = _invoke("cleanup", "jira:IPG-1", "--run-tests", "--dry-run", "--json")
    assert r.exit_code == 0, r.output
    data = json.loads(r.output)
    assert data["run_tests"] is True
    assert data["test_command"] == "pytest -q"


def test_flow_cleanup_step_forwards_run_tests(isolated_config, tmp_path, monkeypatch):
    from workagent import cli_cleanup
    from workagent.cli_flow_steps import run_cleanup_step

    _setup(tmp_path, monkeypatch, "true")
    manual_calls = []
    run_cleanup_step(
        "jira:IPG-1",
        {"launch": False, "run_tests": True, "test_timeout": "5m"},
        False,
        None,
        lambda c, a: manual_calls.append((c, a)) or {"status": "paused"},
    )
    assert manual_calls == [("cleanup", ["jira:IPG-1", "--run-tests", "--test-timeout", "5m"])]

    ran = []
    monkeypatch.setattr(cli_cleanup, "_run_cleanup_tests",
                        lambda key, entry, timeout: ran.append((key, timeout)))
    monkeypatch.setattr(cli_cleanup, "_cleanup_one",
                        lambda *a, **k: {"status": "cleaned", "key": "jira:IPG-1"})
    monkeypatch.setattr(cli_cleanup, "_merge_only_one",
                        lambda *a, **k: {"status": "merged", "key": "jira:IPG-1"})

    out = run_cleanup_step(
        "jira:IPG-1",
        {"run_tests": True, "auto_fix_tests": False, "test_timeout": "4m"},
        False,
        None,
        None,
    )
    assert out["status"] == "cleaned"
    assert ran == [("jira:IPG-1", "4m")]

    ran.clear()
    out2 = run_cleanup_step(
        "jira:IPG-1",
        {"merge_only": True, "run_tests": True, "auto_fix_tests": False},
        False,
        None,
        None,
    )
    assert out2["status"] == "merged"
    assert ran == [("jira:IPG-1", "10m")]

    # Opt-out flags forwarded in manual mode
    manual_calls.clear()
    run_cleanup_step(
        "jira:IPG-1",
        {"launch": False, "run_tests": False, "auto_fix_tests": False, "auto_sync": False},
        False,
        None,
        lambda c, a: manual_calls.append((c, a)) or {"status": "paused"},
    )
    assert manual_calls == [(
        "cleanup",
        ["jira:IPG-1", "--no-run-tests", "--no-auto-sync", "--no-auto-fix-tests"],
    )]
