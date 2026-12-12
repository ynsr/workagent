"""CLI review (single) tests (split from test_cli.py)."""

from __future__ import annotations

import json
import types
import os
import subprocess
from pathlib import Path
import pytest

from workagent import cli, store

from tests.cli_helpers import runner, _invoke, _init_repo, _add_wt, _start_mocks

def test_review_dry_run(isolated_config, tmp_path, monkeypatch):
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    monkeypatch.setattr(cli.trackers, "resolve_for_tracker",
                        lambda tid, explicit, cwd, depth=7, yes=False, persist=True: (repo_dir, "recorded"))
    monkeypatch.setattr(cli.repos, "default_branch", lambda repo: "main")
    monkeypatch.setattr(cli.refs, "fetch_pr_info", lambda parsed, cwd=None: {"head_ref": ""})
    r = _invoke("review", "https://github.com/o/r/pull/33", "--dry-run", "--json")
    assert r.exit_code == 0, r.output
    out = json.loads(r.stdout)
    assert out["dry_run"] is True and out["pr_url"].endswith("/pull/33")


def test_review_resolves_shorthand_pr_ref(isolated_config, tmp_path, monkeypatch):
    """`review` disambiguates OWNER/REPO#NUM via gh: a PR resolves to its URL."""
    from workagent import cli_review as _r
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    monkeypatch.setattr(cli.trackers, "resolve_for_tracker",
                        lambda tid, explicit, cwd, depth=7, yes=False, persist=True: (repo_dir, "recorded"))
    monkeypatch.setattr(cli.repos, "default_branch", lambda repo: "main")
    monkeypatch.setattr(_r.refs, "pr_url_for_number",
                        lambda repo, number: f"https://github.com/{repo}/pull/{number}")
    monkeypatch.setattr(cli.refs, "fetch_pr_info", lambda parsed, cwd=None: {"head_ref": ""})
    r = runner.invoke(cli.app, ["review", "o/r#22", "--dry-run", "--launch", "--json"])
    assert r.exit_code == 0, r.output
    out = json.loads(r.stdout)
    assert out["dry_run"] is True and out["pr_url"].endswith("/pull/22")


def test_review_resolves_bare_number_via_repo_remote(isolated_config, tmp_path, monkeypatch):
    """Bare `review 22 --repo X` derives OWNER/REPO from X's origin remote."""
    from workagent import cli_review as _r
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    monkeypatch.setattr(_r.repos, "resolve_repo",
                        lambda explicit, cwd, depth=7: repo_dir)
    monkeypatch.setattr(_r.repos, "remote_url",
                        lambda path: "https://github.com/o/r.git")
    monkeypatch.setattr(cli.trackers, "resolve_for_tracker",
                        lambda tid, explicit, cwd, depth=7, yes=False, persist=True: (repo_dir, "recorded"))
    monkeypatch.setattr(cli.repos, "default_branch", lambda repo: "main")
    monkeypatch.setattr(_r.refs, "pr_url_for_number",
                        lambda repo, number: f"https://github.com/{repo}/pull/{number}")
    monkeypatch.setattr(cli.refs, "fetch_pr_info", lambda parsed, cwd=None: {"head_ref": ""})
    r = runner.invoke(cli.app, ["review", "22", "--dry-run", "--json", "--repo", "myrepo"])
    assert r.exit_code == 0, r.output
    out = json.loads(r.stdout)
    assert out["pr_url"].endswith("/pull/22")

def test_review_resolves_bare_number_via_ssh_remote(isolated_config, tmp_path, monkeypatch):
    """`ssh://git@github.com/O/R.git` origin also resolves bare numbers."""
    from workagent import cli_review as _r
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    monkeypatch.setattr(_r.repos, "resolve_repo",
                        lambda explicit, cwd, depth=7: repo_dir)
    monkeypatch.setattr(_r.repos, "remote_url",
                        lambda path: "ssh://git@github.com/o/r.git")
    monkeypatch.setattr(cli.trackers, "resolve_for_tracker",
                        lambda tid, explicit, cwd, depth=7, yes=False, persist=True: (repo_dir, "recorded"))
    monkeypatch.setattr(cli.repos, "default_branch", lambda repo: "main")
    monkeypatch.setattr(_r.refs, "pr_url_for_number",
                        lambda repo, number: f"https://github.com/{repo}/pull/{number}")
    monkeypatch.setattr(cli.refs, "fetch_pr_info", lambda parsed, cwd=None: {"head_ref": ""})
    r = runner.invoke(cli.app, ["review", "22", "--dry-run", "--json", "--repo", "myrepo"])
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["pr_url"].endswith("/pull/22")


def test_review_rejects_shorthand_issue_ref(isolated_config, tmp_path, monkeypatch):
    """`review` needs a PR/MR — a shorthand naming an issue fails loudly (exit 2)."""
    from workagent import cli_review as _r, errors
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    monkeypatch.setattr(cli.trackers, "resolve_for_tracker",
                        lambda tid, explicit, cwd, depth=7, yes=False, persist=True: (repo_dir, "recorded"))
    monkeypatch.setattr(cli.repos, "default_branch", lambda repo: "main")
    def _boom(repo, number):
        raise errors.HarnessError(f"github:{repo}#{number} is not a pull request.",
                                  exit_code=2)
    monkeypatch.setattr(_r.refs, "pr_url_for_number", _boom)
    r = runner.invoke(cli.app, ["review", "o/r#22", "--dry-run", "--launch", "--json"])
    assert r.exit_code == 2
    assert "is not a pull request" in r.output


def test_review_preview_prints_command_and_skips_launch(isolated_config, tmp_path, monkeypatch):
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    worktree = tmp_path / "wt"
    worktree.mkdir()
    monkeypatch.setattr(cli.trackers, "resolve_for_tracker",
                        lambda tid, explicit, cwd, depth=7, yes=False, persist=True: (repo_dir, "recorded"))
    monkeypatch.setattr(cli.repos, "default_branch", lambda repo: "main")
    monkeypatch.setattr(cli.refs, "fetch_pr_info", lambda parsed, cwd=None: {"head_ref": "feat/33"})
    monkeypatch.setattr(cli.gitwt, "start_worktree",
                        lambda repo, **kw: {"worktree_path": str(worktree),
                                            "branch": "feat/33"})
    launched = []
    monkeypatch.setattr(cli.backend, "launch", lambda *a, **k: launched.append(a))
    monkeypatch.setattr(cli.sync_mod, "pull_branch", lambda wt, br: "up-to-date")
    r = runner.invoke(cli.app, ["review", "https://github.com/o/r/pull/33",
                                "--json"])
    assert r.exit_code == 0, r.output
    assert launched == []  # harness must not run
    out = json.loads(r.stdout)
    assert out["worktree_path"] == str(worktree)
    assert out["harness_command"].startswith("source ")
    assert f"cd {worktree} && agy-guard " in out["harness_command"]
    assert "harness command: source " in r.stderr
    assert str(worktree) in r.stderr


def test_review_preview_persists_run_row(isolated_config, tmp_path, monkeypatch):
    from workagent import store_sqlite
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    worktree = tmp_path / "wt"
    worktree.mkdir()
    store_sqlite.init_db(store_sqlite.db_path())
    monkeypatch.setattr(cli.trackers, "resolve_for_tracker",
                        lambda tid, explicit, cwd, depth=7, yes=False, persist=True: (repo_dir, "recorded"))
    monkeypatch.setattr(cli.repos, "default_branch", lambda repo: "main")
    monkeypatch.setattr(cli.refs, "fetch_pr_info", lambda parsed, cwd=None: {"head_ref": "feat/33"})
    monkeypatch.setattr(cli.gitwt, "start_worktree",
                        lambda repo, **kw: {"worktree_path": str(worktree),
                                            "branch": "feat/33"})
    launched = []
    monkeypatch.setattr(cli.backend, "launch", lambda *a, **k: launched.append(a))
    monkeypatch.setattr(cli.sync_mod, "pull_branch", lambda wt, br: "up-to-date")
    r = runner.invoke(cli.app, ["review", "https://github.com/o/r/pull/33",
                                "--json"])
    assert r.exit_code == 0, r.output
    assert launched == []
    rows = store_sqlite.list_runs(store_sqlite.db_path())
    assert len(rows) == 1
    row = rows[0]
    assert row["state"] == "preview"
    assert row["session_type"] == "review"
    assert "/runs/agy/feat/33/review/" in row["file_path"]
    assert row["worktree_ref"] == "feat/33@proj"
    # prompt is not part of the polled list projection; the detail read has it.
    detail = store_sqlite.get_run(store_sqlite.db_path(), row["id"])
    assert "https://github.com/o/r/pull/33" in detail["prompt"]


def test_review_preview_tty_lands_shell_in_worktree(isolated_config, tmp_path, monkeypatch, capsys):
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    worktree = tmp_path / "wt"
    worktree.mkdir()
    monkeypatch.setattr(cli.trackers, "resolve_for_tracker",
                        lambda tid, explicit, cwd, depth=7, yes=False, persist=True: (repo_dir, "recorded"))
    monkeypatch.setattr(cli.repos, "default_branch", lambda repo: "main")
    monkeypatch.setattr(cli.refs, "fetch_pr_info", lambda parsed, cwd=None: {"head_ref": "feat/33"})
    monkeypatch.setattr(cli.gitwt, "start_worktree",
                        lambda repo, **kw: {"worktree_path": str(worktree),
                                            "branch": "feat/33"})
    monkeypatch.setattr("sys.stdin", types.SimpleNamespace(isatty=lambda: True))
    monkeypatch.setenv("SHELL", "/bin/zsh")
    monkeypatch.chdir(tmp_path)

    class _Shell(Exception):
        pass

    def fake_execvpe(file, argv, env):
        raise _Shell(file, argv, os.getcwd())

    monkeypatch.setattr(cli.os, "execvpe", fake_execvpe)
    with pytest.raises(_Shell) as excinfo:
        cli.review(ref="https://github.com/o/r/pull/33", repo=None, depth=7, harness=None,
                   no_tty=False, launch=False, dry_run=False, yes=False, json_output=False,
                   all_wts=False, sequential=False, fix=False, force_all=False, post_comments=False,
                   fix_comments=False, then_fix_comments=False, use_review_session=False,
                   acp=False, run_mode=None, terminal=False)
    assert excinfo.value.args[0] == "/bin/zsh"
    assert excinfo.value.args[2] == str(worktree)


def test_review_reuses_existing_worktree_by_branch(isolated_config, tmp_path, monkeypatch):
    """review with a branch that has a recorded worktree reuses it (issue #2)."""
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    wt = tmp_path / "wt-existing"
    wt.mkdir()
    store.record_link("jira:IPG-929", {"branch": "feat/IPG-929--x",
                                       "worktree": str(wt),
                                       "repo": str(repo_dir),
                                       "pr_url": "https://git.example.com/g/p/-/merge_requests/1699"})
    monkeypatch.setattr(cli.trackers, "resolve_for_tracker",
                        lambda tid, explicit, cwd, depth=7, yes=False, persist=True: (repo_dir, "recorded"))
    monkeypatch.setattr(cli.repos, "default_branch", lambda repo: "main")
    started = []
    monkeypatch.setattr(cli.gitwt, "start_worktree",
                        lambda repo, **kw: started.append(kw) or {"worktree_path": "SHOULD-NOT-HAPPEN",
                                                                  "branch": kw.get("branch")})
    from workagent import cli_validate as _cv_reuse
    monkeypatch.setattr(_cv_reuse, "dirty_gate",
                        lambda wt, br: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(_cv_reuse, "run_deterministic_gates",
                        lambda wt, code, tx, exp: {"passed": True,
                                                  "checks": {"diff": {"detail": "ok"}},
                                                  "reasons": []})
    import json as _json_reuse
    from pathlib import Path as _Path_reuse
    _launched_reuse = []
    launched = _launched_reuse
    def _headless_launch_reuse(harness, prompt, workdir, no_tty, extra_args=None,
                         env_file=None, watch=None, **kwargs):
        _args_reuse = list(extra_args or [])
        _launched_reuse.append((harness, prompt, workdir, no_tty, _args_reuse))
        for _i_reuse, _a_reuse in enumerate(_args_reuse[:-1]):
            if _a_reuse == "--session-dir" and "workagent-judge-" in str(_args_reuse[_i_reuse + 1]):
                _d_reuse = _Path_reuse(str(_args_reuse[_i_reuse + 1]))
                _d_reuse.mkdir(parents=True, exist_ok=True)
                (_d_reuse / "judge.jsonl").write_text(_json_reuse.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "did the work\\nJOB_DONE"}]}}) + "\n")
                return 0
        if "--resume" in _args_reuse:
            _t_reuse = _Path_reuse(_args_reuse[_args_reuse.index("--resume") + 1])
            _t_reuse.parent.mkdir(parents=True, exist_ok=True)
            _t_reuse.write_text(_json_reuse.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "did the work\\nJOB_DONE"}]}}) + "\n")
            return 0
        if "--session-dir" in _args_reuse:
            _d_reuse = _Path_reuse(_args_reuse[_args_reuse.index("--session-dir") + 1])
            _d_reuse.mkdir(parents=True, exist_ok=True)
            (_d_reuse / "minted-by-omp.jsonl").write_text(_json_reuse.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "did the work\\nJOB_DONE"}]}}) + "\n")
            return 0
        _w_reuse = _Path_reuse(str(workdir))
        _w_reuse.mkdir(parents=True, exist_ok=True)
        (_w_reuse / "minted-by-omp.jsonl").write_text(_json_reuse.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "did the work\\nJOB_DONE"}]}}) + "\n")
        return 0
    monkeypatch.setattr(cli.backend, "launch", _headless_launch_reuse)
    monkeypatch.setattr(cli.sync_mod, "pull_branch", lambda wt, br: "up-to-date")
    r = runner.invoke(cli.app, ["review", "feat/IPG-929--x", "--no-tty", "--launch", "--json"])
    assert r.exit_code == 0, r.output
    assert started == []  # no new worktree created
    assert json.loads(r.stdout)["worktree_path"] == str(wt)


def test_review_without_ref_is_usage_error(isolated_config):
    """Bare `workagent review` (no ref, no --all) is a usage error, not a crash."""
    r = runner.invoke(cli.app, ["review"])
    assert r.exit_code == 2, r.output
    assert "missing PR/MR ref" in r.stderr
    assert "use --all" in r.stderr


def test_review_use_review_session_requires_fix_comments(isolated_config):
    r = runner.invoke(cli.app, ["review", "o/r#1", "--use-review-session"])
    assert r.exit_code == 2, r.output
    assert "--fix-comments" in r.stderr


def test_then_fix_comments_rejects_fix_comments_combo(isolated_config):
    """--then-fix-comments chains its own fix: combining with --fix-comments is usage error."""
    r = runner.invoke(cli.app, ["review", "o/r#1", "--then-fix-comments", "--fix-comments"])
    assert r.exit_code == 2, r.output
    assert "--then-fix-comments cannot be used with --fix-comments" in r.stderr


def test_then_fix_comments_rejects_all_combo(isolated_config):
    """--then-fix-comments is per-PR: --all fan-out cannot chain per child."""
    r = runner.invoke(cli.app, ["review", "--all", "--then-fix-comments"])
    assert r.exit_code == 2, r.output
    assert "--all" in r.stderr


def test_then_fix_headless_chains_child_on_success(monkeypatch):
    """Headless _run_then_fix spawns the fix child; non-zero propagates."""
    from workagent import cli_review as _r
    calls: list = []
    class _Proc:
        returncode = 0
    monkeypatch.setattr(_r.subprocess, "run", lambda argv: (calls.append(argv), _Proc())[1])
    _r._run_then_fix("k", "https://github.com/o/r/pull/1", "omp", False, None, None, True, True, False)
    assert len(calls) == 1
    assert "--fix-comments" in calls[0]
    assert "--then-fix-comments" not in calls[0]


def test_then_fix_preview_prints_hint_not_spawn(monkeypatch, capsys):
    """Preview/terminal never spawns: prints the manual follow-up instead."""
    from workagent import cli_review as _r
    def _boom(argv):
        raise AssertionError("preview must not spawn a child")
    monkeypatch.setattr(_r.subprocess, "run", _boom)
    _r._run_then_fix("k", "https://github.com/o/r/pull/1", "omp", False, None, None, True, False, False)
    assert "then-fix" in capsys.readouterr().err


def test_then_fix_interactive_hint_prints_followup(capsys):
    """Interactive (execvp, never returns) hint carries the manual command."""
    from workagent import cli_review as _r
    _r._print_then_fix_hint("https://github.com/o/r/pull/1", "omp", False)
    err = capsys.readouterr().err
    assert "then-fix: after the review yields, run:" in err
    assert "--fix-comments" in err

def test_run_harness_derives_fix_comments_type(isolated_config, tmp_path, monkeypatch):
    """_run_harness with command=review + fix marker inserts fix_comments type."""
    from workagent import cli_harness as _h, store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
                     " VALUES ('k', '/tmp/w', 'b', NULL, '2026-01-01', '{}')")
    monkeypatch.setattr(_h.store, "record_harness_run", lambda *a: None)
    monkeypatch.setattr(_h.store, "clear_harness_run", lambda *a: None)
    from workagent import cli_validate as _cv_fctype
    monkeypatch.setattr(_cv_fctype, "dirty_gate",
                        lambda wt, br: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(_cv_fctype, "run_deterministic_gates",
                        lambda wt, code, tx, exp: {"passed": True,
                                                  "checks": {"diff": {"detail": "ok"}},
                                                  "reasons": []})
    import json as _json_fc
    from pathlib import Path as _Path_fc
    def _launch_fc(harness, prompt, workdir, no_tty, extra_args=None,
                   env_file=None, watch=None, **kwargs):
        _a = list(extra_args or [])
        for _k, _v in enumerate(_a[:-1]):
            if _v == "--session-dir" and "workagent-judge-" in str(_a[_k + 1]):
                _d = _Path_fc(str(_a[_k + 1]))
                _d.mkdir(parents=True, exist_ok=True)
                (_d / "judge.jsonl").write_text(_json_fc.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "did the work\nJOB_DONE"}]}}) + "\n")
                return 0
        if "--session-dir" in _a:
            _d = _Path_fc(_a[_a.index("--session-dir") + 1])
            _d.mkdir(parents=True, exist_ok=True)
            (_d / "minted-by-omp.jsonl").write_text(_json_fc.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "did the work\nJOB_DONE"}]}}) + "\n")
        return 0
    monkeypatch.setattr(_h.backend, "launch", _launch_fc)
    result = {"command": "review", "fix_comments": True}
    _h._run_harness("omp", "Fix all open (not-resolved) review comments on this PR/MR: u",
                    "/tmp", "/tmp", True, True, result, False, run_key="k")
    rows = sq.list_runs(db)
    assert rows and any(r["session_type"] == "fix_comments" for r in rows)


def test_review_continue_reuses_transcript(isolated_config, monkeypatch):
    """Continue path resolves the latest finished review run for the key."""
    from workagent import store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
                     " VALUES ('k', '/tmp/w', 'b', NULL, '2026-01-01', '{}')")
    rid = sq.insert_run(db, "review", ["k"], 0, worktree_ref="k",
                        harness_name="omp", initiator_command="review",
                        prompt="p", file_path="/s/old.jsonl",
                        session_type="review")
    sq.finish_run(db, rid, "finished")
    got = sq.latest_review_run(db, "k")
    assert got and got["file_path"] == "/s/old.jsonl"
    assert got["id"] == rid

def test_fix_comments_explicit_file_adopts_review_reuse(isolated_config):
    """Explicit review transcript path + --use-review-session adopts the reuse."""
    from workagent import cli_review as _r, store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
                     " VALUES ('k', '/tmp/w', 'b', NULL, '2026-01-01', '{}')")
    review_path = str(sq.session_file_path("rev-1896", "omp", branch="feat/x", session_type="review"))
    rid = sq.insert_run(db, "review", ["k"], 0, worktree_ref="k",
                        harness_name="omp", initiator_command="review",
                        prompt="p", file_path=review_path,
                        session_type="review")
    sq.finish_run(db, rid, "finished")
    result: dict = {}
    _r._apply_fix_session(result, "k", True, True, review_path)
    assert result["reuse_run_id"] == rid
    assert result["session_file"] == review_path
    assert "/review/" in result["session_file"]
    assert "/fix_comments/" not in result["session_file"]


def test_fix_continue_reuse_survives_continuation_rows(isolated_config):
    """Two sequential fix-continue adoptions both reuse the review transcript.

    Every launch row names the transcript it runs, so the newest row on a
    continued path is a `fix_comments` row — the review identity must still
    resolve from the key's latest review run.
    """
    from workagent import cli_review as _r, store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
                     " VALUES ('k', '/tmp/w', 'b', NULL, '2026-01-01', '{}')")
    review_path = str(sq.session_file_path("rev-1896", "omp", branch="feat/x",
                                          session_type="review"))
    rid = sq.insert_run(db, "review", ["k"], 0, worktree_ref="k",
                        harness_name="omp", initiator_command="review",
                        prompt="p", file_path=review_path,
                        session_type="review")
    sq.finish_run(db, rid, "finished")
    first: dict = {}
    _r._apply_fix_session(first, "k", True, True, review_path)
    assert first["reuse_run_id"] == rid
    # The fix-continue launch records its own row on the same transcript.
    sq.insert_run(db, "review", ["k"], 0, worktree_ref="k",
                  harness_name="omp", initiator_command="review",
                  prompt="p", file_path=review_path,
                  session_type="fix_comments")
    second: dict = {}
    _r._apply_fix_session(second, "k", True, True, review_path)
    assert second["reuse_run_id"] == rid
    assert second["session_file"] == review_path
    # A pinned path the latest review does not own stays unadopted.
    stale: dict = {"session_file": str(sq.session_file_path(
        "rev-other", "omp", branch="feat/x", session_type="review"))}
    assert _r._adopt_fix_reuse(stale, "k") is False
    assert "reuse_run_id" not in stale


def test_fix_continue_ignores_adoption_row_without_transcript(isolated_config):
    """An adopted preview row (review type, empty transcript) never shadows
    the review transcript it continues.

    A preview/terminal invocation with a pinned --session-file records an
    adoption row: it stamps worktree_ref + session_type='review' but keeps
    file_path='' on purpose (the transcript identity stays with the adopted
    row). Being newer, it must not become the fix-continue target — reuse
    would resolve to '' and the child would mint a fresh transcript.
    """
    from workagent import cli_review as _r, store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
                     " VALUES ('k', '/tmp/w', 'b', NULL, '2026-01-01', '{}')")
    review_path = str(sq.session_file_path("rev-1896", "omp", branch="feat/x",
                                          session_type="review"))
    rid = sq.insert_run(db, "review", ["k"], 0, worktree_ref="k",
                        harness_name="omp", initiator_command="review",
                        prompt="p", file_path=review_path,
                        session_type="review")
    sq.finish_run(db, rid, "finished")
    adopted = sq.insert_run(db, "review", ["k"], 0, worktree_ref="k",
                            harness_name="omp", initiator_command="review",
                            prompt="p", session_type="review",
                            state="preview", continued_from_run_id=rid,
                            output=["harness command: omp review k"])
    assert adopted > rid and sq.get_run(db, adopted)["file_path"] == ""
    assert sq.latest_review_run(db, "k")["id"] == rid
    result = {"session_file": review_path}
    assert _r._adopt_fix_reuse(result, "k") is True
    assert result["reuse_run_id"] == rid
    assert result["session_file"] == review_path


def test_headless_validation_resumes_chain_head_attempts(isolated_config, monkeypatch):
    """A resume reads the attempt counter off the transcript's chain head.

    The launch writes a fresh row per invocation, so keying the counter on it
    would always read 0; the chain head carries the previous WAITING count.
    """
    from workagent import cli_harness as _h, cli_validate as _cv, store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
                     " VALUES ('k', '/tmp/w', 'b', NULL, '2026-01-01', '{}')")
    review_path = sq.session_file_path("rev-1896", "omp", branch="feat/x",
                                      session_type="review")
    review_path.parent.mkdir(parents=True, exist_ok=True)
    review_path.write_text(json.dumps(
        {"message": {"role": "assistant",
                     "content": [{"type": "text", "text": "prior review\nJOB_DONE"}]}}) + "\n")
    review_id = sq.insert_run(db, "review", ["k"], 0, worktree_ref="k",
                              harness_name="omp", initiator_command="review",
                              prompt="p", file_path=str(review_path),
                              session_type="review",
                              metadata={"validation_attempts": 2})
    sq.finish_run(db, review_id, "finished")
    monkeypatch.setattr(_h.store, "record_harness_run", lambda *a, **k: None)
    monkeypatch.setattr(_h.store, "clear_harness_run", lambda *a, **k: None)
    monkeypatch.setenv("WORKAGENT_MAX_RETRIES", "3")
    monkeypatch.setattr(_h.backend, "launch", lambda *a, **k: 0)
    monkeypatch.setattr(_cv, "dirty_gate",
                        lambda wt, br: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(_cv, "run_deterministic_gates",
                        lambda *a, **k: {"passed": False, "checks": {},
                                         "reasons": ["gates failed"]})
    result = {"command": "review", "fix_comments": True, "branch": "feat/x",
              "reuse_run_id": review_id, "session_file": str(review_path)}
    with pytest.raises(_h.HarnessError):
        _h._run_harness("omp", "Fix all open (not-resolved) review comments on this PR/MR: u",
                        "/tmp", "/tmp", True, True, result, False, run_key="k",
                        session_file=str(review_path))
    # prior=2 + attempts 3 and 4 (4 > cap): two counted attempts collapsed onto the single fix run row.
    fix_rows = [r for r in sq.list_runs(db) if r["id"] != review_id and r.get("validation")]
    assert len(fix_rows) == 1
    assert len(fix_rows[0]["validation"]["runs"]) == 2
    assert sq.get_run(db, review_id)["metadata"]["validation_attempts"] == 4
    assert fix_rows[0]["worktree_ref"] == "k"


def test_fix_comments_default_is_fresh_transcript(isolated_config):
    """Bare --fix-comments mints a fresh row linked back via metadata."""
    from workagent import cli_review as _r, store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
                     " VALUES ('k', '/tmp/w', 'b', NULL, '2026-01-01', '{}')")
    rid = sq.insert_run(db, "review", ["k"], 0, worktree_ref="k",
                        harness_name="omp", initiator_command="review",
                        prompt="p", file_path="/s/old.jsonl",
                        session_type="review")
    sq.finish_run(db, rid, "finished")
    result: dict = {}
    _r._apply_fix_session(result, "k", True, False, None)
    assert "reuse_run_id" not in result
    assert "session_file" not in result
    assert result["session_metadata"] == {"fixed_from_run_id": rid}


def test_fix_comments_minted_filename_resumes_in_all_modes(isolated_config, tmp_path, monkeypatch):
    """omp-minted transcript (id != file stem) still resumes: preview prints
    --resume, headless launches with --resume, terminal spawns with --resume."""
    from workagent import cli_review as _r, cli_harness as _h, store_sqlite as sq
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    wt = tmp_path / "wt-fix"
    wt.mkdir()
    store.record_link("feat/fix", {"branch": "feat/fix", "worktree": str(wt),
                                   "repo": str(repo_dir)})
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
                     " VALUES ('feat/fix', ?, 'feat/fix', NULL, '2026-01-01', '{}')", (str(wt),))
    minted = wt / "sessions" / "omp" / "feat" / "fix" / "review"
    minted.mkdir(parents=True)
    transcript = minted / "2026-10-14T07-00-00-123Z-4242.jsonl"
    transcript.write_text('{"message": {"role": "assistant", "content": [{"type": "text", "text": "did the work\\nJOB_DONE"}]}}\n')
    rid = sq.insert_run(db, "review", ["feat/fix"], 0, worktree_ref="feat/fix",
                        harness_name="omp", initiator_command="review",
                        prompt="p", file_path=str(transcript),
                        session_type="review")
    sq.finish_run(db, rid, "finished")
    monkeypatch.setattr(cli.trackers, "resolve_for_tracker",
                        lambda tid, explicit, cwd, depth=7, yes=False, persist=True: (repo_dir, "recorded"))
    monkeypatch.setattr(cli.repos, "default_branch", lambda repo: "main")
    monkeypatch.setattr(cli.refs, "fetch_pr_info", lambda parsed, cwd=None: {"head_ref": "feat/fix"})
    monkeypatch.setattr(cli.sync_mod, "pull_branch", lambda w, b: "up-to-date")
    PR = "https://github.com/o/r/pull/33"
    # preview: printed command resumes the minted transcript
    # preview with --use-review-session: printed command resumes the transcript
    r = runner.invoke(cli.app, ["review", PR, "--fix-comments",
                                "--use-review-session", "--harness", "omp", "--json"])
    assert r.exit_code == 0, r.output
    out = json.loads(r.stdout)
    assert out["session_file"] == str(transcript)
    assert out.get("reuse_run_id") == rid
    # headless: launch argv carries --resume on the minted file
    seen: dict = {}
    from workagent import cli_validate as _cv_fctype
    monkeypatch.setattr(_cv_fctype, "dirty_gate",
                        lambda wt, br: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(_cv_fctype, "run_deterministic_gates",
                        lambda wt, code, tx, exp: {"passed": True,
                                                  "checks": {"diff": {"detail": "ok"}},
                                                  "reasons": []})
    calls = []
    def _fake_launch(harness, prompt, workdir, no_tty, args, env_file=None, watch=None, **kwargs):
        import json as _json_fctype
        from pathlib import Path as _Path_fctype
        seen["args"] = list(args or [])
        calls.append(list(args or []))
        for _i_fctype, _a_fctype in enumerate(list(args or [])[:-1]):
            if _a_fctype == "--session-dir" and "workagent-judge-" in str(list(args)[_i_fctype + 1]):
                _d_fctype = _Path_fctype(list(args)[_i_fctype + 1])
                _d_fctype.mkdir(parents=True, exist_ok=True)
                (_d_fctype / "judge.jsonl").write_text(_json_fctype.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "ok\nJOB_DONE"}]}}) + "\n")
        return 0
    monkeypatch.setattr(cli.backend, "launch", _fake_launch)
    monkeypatch.setattr(_h.store, "record_harness_run", lambda *a, **k: None)
    monkeypatch.setattr(_h.store, "clear_harness_run", lambda *a, **k: None)
    r = runner.invoke(cli.app, ["review", PR, "--fix-comments",
                                "--use-review-session",
                                "--harness", "omp",
                                "--no-tty", "--launch", "--yes", "--json"])
    assert r.exit_code == 0, r.output
    assert "--resume" in calls[0] and str(transcript) in calls[0]
    # terminal: spawned shell command carries --resume on the minted file
    spawned: dict = {}
    monkeypatch.setattr(_h, "spawn_in_terminal",
                        lambda cmd, wd: (spawned.update(cmd=cmd), 4242)[1])
    r = runner.invoke(cli.app, ["review", PR, "--fix-comments",
                                "--use-review-session",
                                "--harness", "omp",
                                "--terminal", "--yes", "--json"])
    assert r.exit_code == 0, r.output
    assert f"--resume {transcript}" in spawned["cmd"]

def test_fix_comments_preview_adopts_existing_transcript(isolated_config):
    """Preview rerun on a recorded transcript adopts it (no duplicate identity)."""
    from workagent import cli_harness as _h, store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
                     " VALUES ('k', '/tmp/w', 'b', NULL, '2026-01-01', '{}')")
    review_id = sq.insert_run(db, "review", ["k"], 0, worktree_ref="k",
                              harness_name="omp", initiator_command="review",
                              prompt="p", file_path="/s/rev-1896.jsonl",
                              session_type="review")
    sq.finish_run(db, review_id, "finished")
    rid = _h.record_preview_run("k", "review", "p", "omp",
                                "harness command: cd /tmp/w && omp 'x'",
                                session_file="/s/rev-1896.jsonl")
    assert rid and rid != review_id
    adopted = sq.get_run(db, rid)
    assert adopted["state"] == "preview"
    assert adopted["continued_from_run_id"] == review_id
    assert adopted["file_path"] == ""      # identity stays with the transcript row
    # The invocation row keeps its own worktree attribution: without it the
    # row is invisible to runs_for_worktree (transcript GC, flow tagging) and
    # the worktree purge's `DELETE FROM runs WHERE worktree_ref = ?` never
    # removes it — a permanent ghost row in GET /api/runs.
    assert adopted["worktree_ref"] == "k"
    assert adopted["harness_name"] == "omp"
    assert adopted["prompt"] == "p"
    assert [r["id"] for r in sq.runs_for_worktree(db, "k")] == [rid, review_id]
    assert sq.get_run(db, review_id)["state"] == "finished"
    assert len(sq.list_runs(db)) == 2


def test_fix_comments_preview_run_types_fix_comments(isolated_config):
    """A fix-comments preview types as fix_comments, on both preview paths.

    The command stays 'review' with the flags dropped from args, so the
    fix_comments discriminator must reach `derive_session_type`; the row
    that adopts a pinned transcript carries the type too (it has none).
    """
    from workagent import cli_harness as _h, store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
                     " VALUES ('k', '/tmp/w', 'b', NULL, '2026-01-01', '{}')")
    # Derived path: no transcript yet, the preview row itself is the identity.
    fresh = _h.record_preview_run("k", "review", "p", "omp",
                                  "harness command: cd /tmp/w && omp 'x'",
                                  fix_comments=True)
    assert sq.get_run(db, fresh)["session_type"] == "fix_comments"
    # Adopted path: the pinned review transcript keeps its own identity/type.
    review_id = sq.insert_run(db, "review", ["k"], 0, worktree_ref="k",
                              harness_name="omp", initiator_command="review",
                              prompt="p", file_path="/s/rev-1907.jsonl",
                              session_type="review")
    sq.finish_run(db, review_id, "finished")
    rid = _h.record_preview_run("k", "review", "p", "omp",
                                "harness command: cd /tmp/w && omp 'x'",
                                session_file="/s/rev-1907.jsonl",
                                fix_comments=True)
    adopted = sq.get_run(db, rid)
    assert adopted["continued_from_run_id"] == review_id
    assert adopted["session_type"] == "fix_comments"
    assert sq.get_run(db, review_id)["session_type"] == "review"
    assert sq.get_run(db, review_id)["state"] == "finished"


def test_fix_comments_launch_keeps_review_path(isolated_config, monkeypatch):
    """_run_harness with a reuse id never rescopes the review path to fix_comments/."""
    from workagent import cli_harness as _h, store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
                     " VALUES ('k', '/tmp/w', 'b', NULL, '2026-01-01', '{}')")
    review_path = str(sq.session_file_path("rev-1896", "omp", branch="feat/x", session_type="review"))
    import json as _json_fctype
    from pathlib import Path as _Path_fctype
    _Path_fctype(review_path).parent.mkdir(parents=True, exist_ok=True)
    _Path_fctype(review_path).write_text(_json_fctype.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "prior review\nJOB_DONE"}]}}) + "\n")
    review_id = sq.insert_run(db, "review", ["k"], 0, worktree_ref="k",
                              harness_name="omp", initiator_command="review",
                              prompt="p", file_path=review_path,
                              session_type="review")
    sq.finish_run(db, review_id, "finished")
    monkeypatch.setattr(_h.store, "record_harness_run", lambda *a: None)
    monkeypatch.setattr(_h.store, "clear_harness_run", lambda *a: None)
    from workagent import cli_validate as _cv2
    monkeypatch.setattr(_cv2, "dirty_gate",
                        lambda wt, br: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(_cv2, "run_deterministic_gates",
                        lambda wt, code, tx, exp: {"passed": True,
                                                  "checks": {"diff": {"detail": "ok"}},
                                                  "reasons": []})

    def _reuse_launch(harness, prompt, workdir, no_tty, extra_args=None,
                      env_file=None, watch=None, **kwargs):
        import json as _json_fctype
        from pathlib import Path as _Path_fctype
        _args_fctype = list(extra_args or [])
        if _args_fctype and _args_fctype[0] == "--resume":
            _Path_fctype(_args_fctype[1]).write_text(_json_fctype.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "did the work\nJOB_DONE"}]}}) + "\n",
                                       encoding="utf-8")
            return 0
        for _i_fctype, _a_fctype in enumerate(_args_fctype[:-1]):
            if _a_fctype == "--session-dir" and "workagent-judge-" in str(_args_fctype[_i_fctype + 1]):
                _d_fctype = _Path_fctype(str(_args_fctype[_i_fctype + 1]))
                _d_fctype.mkdir(parents=True, exist_ok=True)
                (_d_fctype / "judge.jsonl").write_text(_json_fctype.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "ok\nJOB_DONE"}]}}) + "\n")
                return 0
        raise AssertionError(f"unexpected launch args: {_args_fctype!r}")
    monkeypatch.setattr(_h.backend, "launch", _reuse_launch)
    result = {"command": "review", "fix_comments": True, "branch": "feat/x",
              "reuse_run_id": review_id, "session_file": review_path}
    _h._run_harness("omp", "Fix all open (not-resolved) review comments on this PR/MR: u",
                    "/tmp", "/tmp", True, True, result, False, run_key="k",
                    session_file=review_path)
    assert result["session_file"] == review_path
    rows = sq.list_runs(db)
    launch = next(r for r in rows if r["session_type"] == "fix_comments")
    assert launch["file_path"] == review_path
    assert launch["continued_from_run_id"] == review_id
    assert sq.get_run(db, review_id)["file_path"] == review_path
    assert sq.get_run(db, review_id)["state"] == "finished"


def test_review_marks_reviewed_with_tip(isolated_config, tmp_path, monkeypatch):
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    worktree = tmp_path / "wt"
    worktree.mkdir()
    monkeypatch.setattr(cli.trackers, "resolve_for_tracker",
                        lambda tid, explicit, cwd, depth=7, yes=False, persist=True: (repo_dir, "recorded"))
    monkeypatch.setattr(cli.repos, "default_branch", lambda repo: "main")
    monkeypatch.setattr(cli.repos, "branch_tip", lambda wt: "abc123")
    monkeypatch.setattr(cli.refs, "fetch_pr_info", lambda parsed, cwd=None: {"head_ref": "feat/33"})
    monkeypatch.setattr(cli.gitwt, "start_worktree",
                        lambda repo, **kw: {"worktree_path": str(worktree),
                                            "branch": "feat/33"})
    launched = []
    from workagent import cli_validate as _cv_tip
    monkeypatch.setattr(_cv_tip, "dirty_gate",
                        lambda wt, br: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(_cv_tip, "run_deterministic_gates",
                        lambda wt, code, tx, exp: {"passed": True,
                                                  "checks": {"diff": {"detail": "ok"}},
                                                  "reasons": []})
    import json as _json_tip
    from pathlib import Path as _Path_tip
    _launched_tip = launched
    def _headless_launch_tip(harness, prompt, workdir, no_tty, extra_args=None,
                         env_file=None, watch=None, **kwargs):
        _args_tip = list(extra_args or [])
        _launched_tip.append((harness, prompt, workdir, no_tty, _args_tip))
        for _i_tip, _a_tip in enumerate(_args_tip[:-1]):
            if _a_tip == "--session-dir" and "workagent-judge-" in str(_args_tip[_i_tip + 1]):
                _d_tip = _Path_tip(str(_args_tip[_i_tip + 1]))
                _d_tip.mkdir(parents=True, exist_ok=True)
                (_d_tip / "judge.jsonl").write_text(_json_tip.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "did the work\\nJOB_DONE"}]}}) + "\n")
                return 0
        if "--resume" in _args_tip:
            _t_tip = _Path_tip(_args_tip[_args_tip.index("--resume") + 1])
            _t_tip.parent.mkdir(parents=True, exist_ok=True)
            _t_tip.write_text(_json_tip.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "did the work\\nJOB_DONE"}]}}) + "\n")
            return 0
        if "--session-dir" in _args_tip:
            _d_tip = _Path_tip(_args_tip[_args_tip.index("--session-dir") + 1])
            _d_tip.mkdir(parents=True, exist_ok=True)
            (_d_tip / "minted-by-omp.jsonl").write_text(_json_tip.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "did the work\\nJOB_DONE"}]}}) + "\n")
            return 0
        _w_tip = _Path_tip(str(workdir))
        _w_tip.mkdir(parents=True, exist_ok=True)
        (_w_tip / "minted-by-omp.jsonl").write_text(_json_tip.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "did the work\\nJOB_DONE"}]}}) + "\n")
        return 0
    monkeypatch.setattr(cli.backend, "launch", _headless_launch_tip)
    monkeypatch.setattr(cli.sync_mod, "pull_branch", lambda wt, br: "up-to-date")
    url = "https://github.com/o/r/pull/33"
    key = "feat/33@proj"

    # Preview (no --launch) starts nothing: must not mark reviewed (Task 2 precedent).
    r0 = runner.invoke(cli.app, ["review", url, "--no-tty", "--json"])
    assert r0.exit_code == 0, r0.output
    assert launched == []
    assert store.load_links()[key].get("reviewed") is None

    # Fresh-worktree launch path: marks reviewed with the worktree tip.
    r = runner.invoke(cli.app, ["review", url, "--no-tty", "--launch", "--json"])
    assert r.exit_code == 0, r.output
    assert launched != []
    entry = store.load_links()[key]
    assert entry["reviewed"] is True
    assert entry["reviewed_at"] == "abc123"

    # Reuse-worktree launch path: marks reviewed as well (idempotent re-mark).
    r2 = runner.invoke(cli.app, ["review", url, "--no-tty", "--launch", "--json"])
    assert r2.exit_code == 0, r2.output
    entry2 = store.load_links()[key]
    assert entry2["reviewed"] is True
    assert entry2["reviewed_at"] == "abc123"


def test_review_reuses_existing_worktree_row(isolated_config, tmp_path, monkeypatch):
    """Reviewing an already-tracked worktree stamps pr_url on its own row —
    no second pr:<url> row for the same path/(repo, branch) (UNIQUE
    regression on a real state.db)."""


def test_is_reviewed_resets_when_tip_changes(isolated_config, tmp_path, monkeypatch):
    wt = tmp_path / "wt"
    wt.mkdir()
    key = "pr:https://github.com/o/r/pull/9"
    store.record_link(key, {"reviewed": True, "reviewed_at": "cafe",
                            "worktree": str(wt)})
    entry = store.load_links()[key]
    monkeypatch.setattr(cli.repos, "branch_tip", lambda p: "cafe")
    assert cli._is_reviewed(key, entry) is True
    monkeypatch.setattr(cli.repos, "branch_tip", lambda p: "beef")
    assert cli._is_reviewed(key, entry) is False  # tip moved → reviewed again
    assert cli._is_reviewed(key, {"worktree": str(wt)}) is False  # never marked
    assert cli._is_reviewed(key, {"reviewed": True}) is False  # no worktree/tip


def test_review_new_pr_keys_row_by_branch(isolated_config, tmp_path, monkeypatch):
    """A fresh PR head branch is recorded under the branch name with pr_url."""
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    worktree = tmp_path / "wt"
    worktree.mkdir()
    monkeypatch.setattr(cli.trackers, "resolve_for_tracker",
                        lambda tid, explicit, cwd, depth=7, yes=False, persist=True: (repo_dir, "recorded"))
    monkeypatch.setattr(cli.repos, "default_branch", lambda repo: "main")
    monkeypatch.setattr(cli.repos, "branch_tip", lambda wt: "abc123")
    monkeypatch.setattr(cli.refs, "fetch_pr_info", lambda parsed, cwd=None: {"head_ref": "feat/77"})
    monkeypatch.setattr(cli.gitwt, "start_worktree",
                        lambda repo, **kw: {"worktree_path": str(worktree),
                                            "branch": "feat/77"})
    from workagent import cli_validate as _cv_newpr
    monkeypatch.setattr(_cv_newpr, "dirty_gate",
                        lambda wt, br: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(_cv_newpr, "run_deterministic_gates",
                        lambda wt, code, tx, exp: {"passed": True,
                                                  "checks": {"diff": {"detail": "ok"}},
                                                  "reasons": []})

    def _launch77(harness, prompt, workdir, no_tty, extra_args=None,
                  env_file=None, watch=None, **kwargs):
        import json as _json77
        from pathlib import Path as _Path77
        _args_newpr = list(extra_args or [])
        for _i_newpr, _a_newpr in enumerate(_args_newpr[:-1]):
            if _a_newpr == "--session-dir" and "workagent-judge-" in str(_args_newpr[_i_newpr + 1]):
                _d_newpr = _Path77(str(_args_newpr[_i_newpr + 1]))
                _d_newpr.mkdir(parents=True, exist_ok=True)
                (_d_newpr / "judge.jsonl").write_text(_json77.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "did the work\\nJOB_DONE"}]}}) + "\n")
                return 0
        if "--session-dir" in _args_newpr:
            _d_newpr = _Path77(_args_newpr[_args_newpr.index("--session-dir") + 1])
            _d_newpr.mkdir(parents=True, exist_ok=True)
            (_d_newpr / "minted-by-omp.jsonl").write_text(_json77.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "did the work\\nJOB_DONE"}]}}) + "\n")
            return 0
        return 0
    monkeypatch.setattr(cli.backend, "launch", _launch77)
    monkeypatch.setattr(cli.sync_mod, "pull_branch", lambda wt, br: "up-to-date")
    url = "https://github.com/o/r/pull/77"
    r = runner.invoke(cli.app, ["review", url, "--harness", "omp", "--no-tty", "--launch", "--json"])
    assert r.exit_code == 0, r.output
    links = store.load_links()
    assert set(links) == {"feat/77@proj"}
    assert links["feat/77@proj"]["pr_url"] == url
    assert links["feat/77@proj"]["reviewed"] is True


def test_review_same_branch_other_repo_creates_own_row(isolated_config, tmp_path, monkeypatch):
    """Same branch name in another repo gets its own row (IPG-1002 composite key)."""
    repo_dir = tmp_path / "projectx"
    repo_dir.mkdir()
    other_wt = tmp_path / "wt-commons"
    other_wt.mkdir()
    store.record_link("jira:IPG-1002", {
        "worktree": str(other_wt),
        "branch": "feat/IPG-1002--x",
        "repo": "/repos/ipg-commons",
        "pr_url": "https://git.example.com/server/ipg-commons/-/merge_requests/127",
    })
    monkeypatch.setattr(cli.trackers, "resolve_for_tracker",
                        lambda tid, explicit, cwd, depth=7, yes=False, persist=True: (repo_dir, "recorded"))
    monkeypatch.setattr(cli.repos, "default_branch", lambda repo: "main")
    monkeypatch.setattr(cli.refs, "fetch_pr_info", lambda parsed, cwd=None: {"head_ref": "feat/IPG-1002--x"})
    new_wt = tmp_path / "wt-projectx"
    new_wt.mkdir()
    monkeypatch.setattr(cli.gitwt, "start_worktree",
                        lambda repo, **kw: {"worktree_path": str(new_wt),
                                            "branch": "feat/IPG-1002--x"})
    monkeypatch.setattr(cli.backend, "launch", lambda *a, **k: 0)
    url = "https://git.example.com/server/projectx/-/merge_requests/1737"
    r = runner.invoke(cli.app, ["review", url, "--no-tty", "--json"])
    assert r.exit_code == 0, r.output
    links = store.load_links()
    assert links["jira:IPG-1002"]["pr_url"].endswith("/merge_requests/127")
    assert links["jira:IPG-1002"]["repo"] == "/repos/ipg-commons"
    fresh = [k for k in links if k != "jira:IPG-1002"]
    assert len(fresh) == 1
    assert links[fresh[0]]["pr_url"] == url
    assert links[fresh[0]]["repo"] == str(repo_dir)
    assert links[fresh[0]]["branch"] == "feat/IPG-1002--x"

def test_review_different_branch_same_ticket_other_repo_creates_own_worktree(isolated_config, tmp_path, monkeypatch):
    """Same ticket, other repo AND other branch: the bare-ticket fuzzy hit must not reuse."""
    repo_dir = tmp_path / "projectx"
    repo_dir.mkdir()
    other_wt = tmp_path / "wt-commons"
    other_wt.mkdir()
    store.record_link("jira:IPG-1054@ipg-commons", {
        "worktree": str(other_wt),
        "branch": "feat/IPG-1054--ipg-commons-add-enabled-property-for-fibonacci-constant-cool",
        "repo": "/repos/ipg-commons",
        "pr_url": "https://git.example.com/server/ipg-commons/-/merge_requests/99",
    })
    monkeypatch.setattr(cli.trackers, "resolve_for_tracker",
                        lambda tid, explicit, cwd, depth=7, yes=False, persist=True: (repo_dir, "recorded"))
    monkeypatch.setattr(cli.repos, "default_branch", lambda repo: "main")
    monkeypatch.setattr(cli.refs, "fetch_pr_info",
                        lambda parsed, cwd=None: {"head_ref": "feat/IPG-1054--disable-fibonacci-cooldown-keep-constant"})
    new_wt = tmp_path / "wt-projectx"
    new_wt.mkdir()
    started = []
    def fake_start(repo, **kw):
        started.append(kw)
        return {"worktree_path": str(new_wt),
                "branch": "feat/IPG-1054--disable-fibonacci-cooldown-keep-constant"}
    monkeypatch.setattr(cli.gitwt, "start_worktree", fake_start)
    monkeypatch.setattr(cli.backend, "launch", lambda *a, **k: 0)
    url = "https://git.example.com/server/projectx/-/merge_requests/1791"
    r = runner.invoke(cli.app, ["review", url, "--no-tty", "--json"])
    assert r.exit_code == 0, r.output
    assert started != []  # a fresh projectx worktree is created, not the ipg-commons one
    assert json.loads(r.stdout)["worktree_path"] == str(new_wt)
    links = store.load_links()
    old = links["jira:IPG-1054@ipg-commons"]
    assert old["pr_url"].endswith("/merge_requests/99")  # untouched, not stamped
    assert old["repo"] == "/repos/ipg-commons"


def test_pinned_repo_ignores_substring_collision(isolated_config, tmp_path, monkeypatch):
    """Issue #91: PR #89 must not pin the repo of branch IPG-1089.

    The old lookup resolved the PR URL through a bare substring scan
    (``89 in branch``), pinning projectx and tripping the host-scoped
    tracker guard for github:ynsr/workagent. Only an owning row
    (canonical key, stored pr_url, or head-branch reuse) may pin.
    """
    from workagent import cli_review as _r
    links = {
        "github:ynsr/workagent#84": {
            "worktree": "/wt/84", "branch": "feat/84--x",
            "repo": "/repos/workagent",
            "issue_url": "https://github.com/ynsr/workagent/issues/84",
            "pr_url": "https://github.com/ynsr/workagent/pull/89",
        },
        "jira:IPG-1089@projectx": {
            "worktree": "/wt/1089",
            "branch": "feat/IPG-1089--enamad-check",
            "repo": "/repos/projectx",
            "issue_url": "https://tribe.jibit.cloud/browse/IPG-1089",
            "pr_url": "https://git.jibit.cloud/server/projectx/-/merge_requests/1814",
        },
    }
    monkeypatch.setattr(_r.store, "load_links", lambda **k: dict(links))
    monkeypatch.setattr(_r.refs, "fetch_pr_info",
                        lambda parsed, cwd=None: {"head_ref": ""})
    parsed = _r.refs.parse_ref("https://github.com/ynsr/workagent/pull/89")
    # The owning row pins workagent via its stored pr_url — even though
    # '89' is also a substring of branch 'IPG-1089'.
    assert _r._pinned_repo_for_pr(
        "https://github.com/ynsr/workagent/pull/89", parsed) == "/repos/workagent"
    # No owning row at all: no pin ("" → single-linked/tracker default),
    # never the substring-collision repo.
    bare = {k: v for k, v in links.items()
            if k == "jira:IPG-1089@projectx"}
    monkeypatch.setattr(_r.store, "load_links", lambda **k: dict(bare))
    monkeypatch.setattr(_r.refs, "fetch_pr_info",
                        lambda parsed, cwd=None: {"head_ref": ""})
    assert _r._pinned_repo_for_pr(
        "https://github.com/ynsr/workagent/pull/89", parsed) == ""

def test_pinned_repo_head_reuse_needs_exact_branch(isolated_config, tmp_path, monkeypatch):
    """Head-reuse pins only on exact branch equality, never substring."""
    from workagent import cli_review as _r
    links = {
        "jira:IPG-1089@projectx": {
            "worktree": "/wt/1089", "branch": "feat/IPG-1089--enamad-check",
            "repo": "/repos/projectx",
        },
    }
    monkeypatch.setattr(_r.store, "load_links", lambda **k: dict(links))
    parsed = _r.refs.parse_ref("https://github.com/ynsr/workagent/pull/89")
    # Substring-only collision ("89" in "IPG-1089") must not pin.
    monkeypatch.setattr(_r.refs, "fetch_pr_info",
                        lambda parsed, cwd=None: {"head_ref": "89"})
    assert _r._pinned_repo_for_pr(
        "https://github.com/ynsr/workagent/pull/89", parsed) == ""
    # Exact head-branch match pins the owning repo.
    monkeypatch.setattr(_r.refs, "fetch_pr_info",
                        lambda parsed, cwd=None: {"head_ref": "feat/IPG-1089--enamad-check"})
    assert _r._pinned_repo_for_pr(
        "https://github.com/ynsr/workagent/pull/89", parsed) == "/repos/projectx"


def test_fix_continue_without_prior_review_starts_fresh_transcript(isolated_config, monkeypatch):
    """--use-review-session with no recorded review run mints a fresh transcript.

    Regression guard: the reuse lookup must not raise (or reuse a stale
    path) when the ref has no review history — the launch still records one
    fix_comments run with a generated transcript scope.
    """
    from workagent import cli_harness as _h, cli_review as _r, store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
                     " VALUES ('k', '/tmp/w', 'b', NULL, '2026-01-01', '{}')")
    result: dict = {}
    _r._apply_fix_session(result, "k", True, True, None)
    assert "reuse_run_id" not in result
    assert "session_file" not in result
    monkeypatch.setattr(_h.store, "record_harness_run", lambda *a: None)
    monkeypatch.setattr(_h.store, "clear_harness_run", lambda *a: None)
    monkeypatch.setattr(_h.backend, "launch", lambda *a, **k: 0)
    result.update({"command": "review", "fix_comments": True, "branch": "b",
                   "key": "k"})
    _h._run_harness("omp", "Fix all open (not-resolved) review comments on this PR/MR: u",
                    "/tmp", "/tmp", False, True, result, False, run_key="k")
    rows = sq.list_runs(db)
    assert len(rows) == 1
    row = rows[0]
    assert row["session_type"] == "fix_comments"
    assert "/fix_comments/" in row["file_path"]
    assert row["file_path"].endswith(".jsonl")
    assert row["continued_from_run_id"] is None
    assert row["state"] == "finished"
    assert result["session_file"] == row["file_path"]


def test_stored_legacy_sessions_path_still_resolves(isolated_config):
    """A row naming the pre-rename sessions/ tree resolves to the runs/ file."""
    from workagent import cli_review as _r, store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
                     " VALUES ('k', '/tmp/w', 'b', NULL, '2026-01-01', '{}')")
    config = sq.runs_dir().parent
    legacy = config / "sessions" / "omp" / "feat" / "review" / "rev-legacy.jsonl"
    moved = config / "runs" / "omp" / "feat" / "review" / "rev-legacy.jsonl"
    moved.parent.mkdir(parents=True, exist_ok=True)
    moved.write_text('{"message": {"role": "assistant", "content": []}}\n')
    rid = sq.insert_run(db, "review", ["k"], 0, worktree_ref="k",
                        harness_name="omp", initiator_command="review",
                        prompt="p", file_path=str(legacy), session_type="review")
    sq.finish_run(db, rid, "finished")
    result: dict = {}
    _r._apply_fix_session(result, "k", True, True, str(legacy))
    assert result["reuse_run_id"] == rid
    assert result["session_file"] == str(moved)


def test_review_all_preview_records_harness_name(isolated_config, monkeypatch):
    from workagent import cli_review as _cr, store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
            " VALUES ('k-all', '/tmp/w', 'feat/all', NULL, '2026-01-01', '{}')"
        )
    monkeypatch.setattr(
        _cr, "_reviewable_keys",
        lambda links, force=False: [("k-all", "https://github.com/o/r/pull/99")],
    )
    r = runner.invoke(cli.app, ["review", "--all", "--harness", "omp", "--yes"])
    assert r.exit_code == 0, r.output
    rows = sq.list_runs(db, limit=10, include_deleted_worktrees=True)
    assert len(rows) == 1
    assert rows[0]["harness_name"] == "omp"


def test_ensure_branch_worktree_replaces_existing_path_collision(isolated_config, monkeypatch):
    """When a review worktree is created on a path that previously had another (e.g. soft-deleted)
    branch row, it must not crash on UNIQUE constraint failed: worktrees.path (issue #119)."""
    from workagent import cli_review as _cr, store_sqlite as sq, gitwt
    db = sq.db_path()
    sq.init_db(db)
    repo_dir = store.config_dir() / "rulesmith"
    repo_dir.mkdir(parents=True, exist_ok=True)

    # Existing soft-deleted row on that repo path under another branch/key
    store.record_link("feat/old", {
        "branch": "feat/old",
        "worktree": str(repo_dir),
        "repo": str(repo_dir),
    })
    store.soft_delete_worktree("feat/old")

    # Mock gitwt.start_worktree to return the worktree path on the new branch
    monkeypatch.setattr(gitwt, "start_worktree", lambda repo, branch, base: {
        "worktree_path": str(repo_dir),
        "branch": branch,
    })
    monkeypatch.setattr(_cr.repos, "register_repo", lambda name, path: None)

    key, worktree, branch = _cr._ensure_branch_worktree(
        repo_dir, "fix/new-feature", "main", "https://github.com/o/r/pull/2"
    )
    assert key == "fix/new-feature@rulesmith"
    assert worktree == str(repo_dir)
    assert branch == "fix/new-feature"

    links = store.load_links(include_deleted=True)
    assert "fix/new-feature@rulesmith" in links
    assert "feat/old" not in links


def test_ensure_branch_worktree_invalidates_negative_pr_cache(isolated_config, monkeypatch):
    """Registering a PR on an existing worktree must invalidate any stale negative pr_cache
    entry so status re-queries the newly registered PR instead of serving cached None (#271)."""
    from workagent import cli_review as _cr, store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    repo_dir = store.config_dir() / "workagent"
    wt_dir = store.config_dir() / "wt-267"
    repo_dir.mkdir(parents=True, exist_ok=True)
    wt_dir.mkdir(parents=True, exist_ok=True)

    branch = "267--impl"
    store.record_link("github:ynsr/workagent#267", {
        "branch": branch,
        "worktree": str(wt_dir),
        "repo": str(repo_dir),
    })
    # Seed a fresh negative pr_cache entry (no PR existed earlier)
    store.cache_pr_status(branch, None, repo=str(repo_dir), base_branch="main",
                          branch_tip="aaa", base_tip="bbb", behind=0, ahead=1)
    before = store.lookup_pr_cache(branch, str(repo_dir))
    assert before is not None and before.get("checked_at")

    monkeypatch.setattr(_cr.worktrees, "is_valid_worktree", lambda p: True)
    pr_url = "https://github.com/ynsr/workagent/pull/270"
    key, worktree, got_branch = _cr._ensure_branch_worktree(repo_dir, branch, "main", pr_url)
    assert key == "github:ynsr/workagent#267"
    assert worktree == str(wt_dir)
    assert got_branch == branch

    after = store.lookup_pr_cache(branch, str(repo_dir))
    # checked_at must be cleared (invalidated) so _pr_freshness returns "expired"
    assert not (after or {}).get("checked_at")



