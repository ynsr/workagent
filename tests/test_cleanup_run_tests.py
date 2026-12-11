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
