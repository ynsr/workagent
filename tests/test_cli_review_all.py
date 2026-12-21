"""CLI review bulk-flag removal and review helper tests."""

from __future__ import annotations

import pytest

from workagent import cli, cli_review, store

from tests.cli_helpers import runner


@pytest.mark.parametrize(
    "args",
    [
        ["review", "--all"],
        ["review", "--sequential"],
        ["review", "https://github.com/o/r/pull/1", "--fix"],
        ["review", "https://github.com/o/r/pull/1", "--force-all"],
        ["review", "--all", "--fix-comments"],
    ],
)
def test_review_removed_bulk_flags_fail_with_usage_error(args):
    r = runner.invoke(cli.app, args)
    assert r.exit_code == 2, r.output


def test_reviewable_keys_helper_dedupes_and_skips_reviewed(isolated_config, tmp_path, monkeypatch):
    """_reviewable_keys helper dedupes jira:/pr: aliases and skips reviewed tips."""
    wt = tmp_path / "a"
    wt.mkdir()
    (wt / ".git").mkdir()
    pr = "https://github.com/o/r/pull/1"
    store.record_link("jira:A-1", {"branch": "feat/a", "worktree": str(wt), "pr_url": pr})
    store.record_link(f"pr:{pr}", {"pr_url": pr, "branch": "feat/a", "worktree": str(wt)})
    monkeypatch.setattr(cli.worktrees, "is_valid_worktree", lambda p: True)
    monkeypatch.setattr(cli.store, "active_harness", lambda key: None)
    monkeypatch.setattr(cli.repos, "branch_tip", lambda p: "tip1")

    eligible = cli_review._reviewable_keys(store.load_links())
    assert len(eligible) == 1
    assert eligible[0][1] == pr

    links = store.load_links()
    links[f"pr:{pr}"]["reviewed"] = True
    links[f"pr:{pr}"]["reviewed_at"] = "tip1"
    store.save_links(links)
    assert cli_review._reviewable_keys(store.load_links()) == []
    assert len(cli_review._reviewable_keys(store.load_links(), force=True)) == 1


def test_review_launch_failure_clears_reviewed(isolated_config, tmp_path,
                                               monkeypatch):
    """A failed non-exec launch reverts the reviewed fields (spec bookkeeping)."""
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    worktree = tmp_path / "wt"
    worktree.mkdir()
    monkeypatch.setattr(cli.trackers, "resolve_for_tracker",
                        lambda tid, explicit, cwd, depth=7, yes=False,
                        persist=True: (repo_dir, "recorded"))
    monkeypatch.setattr(cli.repos, "default_branch", lambda repo: "main")
    monkeypatch.setattr(cli.repos, "branch_tip", lambda wt: "abc123")
    monkeypatch.setattr(cli.refs, "fetch_pr_info",
                        lambda parsed, cwd=None: {"head_ref": "feat/33"})
    monkeypatch.setattr(cli.gitsmith, "start_worktree",
                        lambda repo, **kw: {"worktree_path": str(worktree),
                                            "branch": "feat/33"})

    from workagent.errors import HarnessError

    def boom(*a, **k):
        raise HarnessError("no such harness", 1)

    monkeypatch.setattr(cli.backend, "launch", boom)
    url = "https://github.com/o/r/pull/33"
    key = "feat/33@proj"
    r = runner.invoke(cli.app, ["review", url, "--no-tty", "--launch", "--json"])
    assert r.exit_code == 1
    entry = store.load_links()[key]
    assert "reviewed" not in entry and "reviewed_at" not in entry


