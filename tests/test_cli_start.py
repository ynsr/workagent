"""CLI start/harness tests (split from test_cli.py)."""

from __future__ import annotations

import json
import os
import subprocess
import types
from pathlib import Path
import pytest

from workagent import cli, store

from tests.cli_helpers import runner, _invoke, _link_session, _start_mocks

def test_start_dry_run(isolated_config, tmp_path, monkeypatch):
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    monkeypatch.setattr(cli.trackers, "resolve_for_tracker",
                        lambda tid, explicit, cwd, depth=7, yes=False, persist=True: (repo_dir, "recorded"))
    monkeypatch.setattr(cli.repos, "default_branch", lambda repo: "main")
    monkeypatch.setattr(cli.refs, "fetch_issue",
                        lambda parsed: {"title": "Add login", "body": "Details here"})
    r = _invoke("start", "o/r#22", "--dry-run", "--json")
    assert r.exit_code == 0, r.output
    out = json.loads(r.stdout)
    assert out["dry_run"] is True
    assert out["repo"] == str(repo_dir)
    assert out["issue"] == {"title": "Add login"}
    # Dry run must not record links.
    assert store.load_links() == {}


def test_start_passes_github_issue_url_to_gitsmith(isolated_config, tmp_path, monkeypatch):
    """Shorthand refs must reach gitsmith --link as full issue URLs (issue #22)."""
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    worktree = tmp_path / "wt"
    worktree.mkdir()
    _start_mocks(monkeypatch, repo_dir)
    calls = {}
    monkeypatch.setattr(cli.gitsmith, "start_worktree",
                        lambda repo, **kw: calls.update(kw) or {"worktree_path": str(worktree),
                                                              "branch": "feat/22--add-login"})
    monkeypatch.setattr(cli.backend, "launch", lambda *a, **k: 0)
    for ref in ("o/r#22", "github:o/r#22", "https://github.com/o/r/issues/22"):
        calls.clear()
        store.save_links({})
        r = runner.invoke(cli.app, ["start", ref, "--launch", "--json"])
        assert r.exit_code == 0, r.output
        assert calls["link"] == "https://github.com/o/r/issues/22"
        assert calls["issue"] == "22"
def test_start_plan_flag_threads_plan_mode(isolated_config, tmp_path, monkeypatch):
    """Issue #88: `start --plan` builds a plan-mode prompt; default does not."""
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    worktree = tmp_path / "wt"
    worktree.mkdir()
    _start_mocks(monkeypatch, repo_dir)
    monkeypatch.setattr(cli.gitsmith, "start_worktree",
                        lambda repo, **kw: {"worktree_path": str(worktree),
                                            "branch": "feat/22--add-login"})
    monkeypatch.setattr(cli.backend, "launch", lambda *a, **k: 0)
    seen = {}
    orig = cli.backend.prompt_for_issue
    def spy(title, body, ref, **kw):
        seen.update(kw)
        return orig(title, body, ref, **kw)
    monkeypatch.setattr(cli.backend, "prompt_for_issue", spy)
    r = runner.invoke(cli.app, ["start", "o/r#22", "--launch", "--json", "--plan"])
    assert r.exit_code == 0, r.output
    assert seen.get("plan_mode") is True
    seen.clear()
    r = runner.invoke(cli.app, ["start", "o/r#22", "--launch", "--json"])
    assert r.exit_code == 0, r.output
    assert seen.get("plan_mode") in (False, None)

def test_start_reuses_linked_worktree(isolated_config, tmp_path, monkeypatch):
    """Issue #26 rule 1: `start` for an already-linked issue reuses its worktree."""
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    worktree = tmp_path / "wt"
    worktree.mkdir()
    _start_mocks(monkeypatch, repo_dir)
    monkeypatch.setattr(cli.gitsmith, "start_worktree",
                        lambda repo, **kw: (_ for _ in ()).throw(AssertionError("must reuse, not start")))
    monkeypatch.setattr(cli.backend, "launch", lambda *a, **k: 0)
    store.record_link("github:o/r#22", {"worktree": str(worktree), "branch": "b",
                                        "repo": str(repo_dir)})
    r = runner.invoke(cli.app, ["start", "o/r#22", "--launch", "--json"])
    assert r.exit_code == 0, r.output
    assert '"reused": true' in r.output


def test_start_jira_suffixes_key_with_repo(isolated_config, tmp_path, monkeypatch):
    """Jira start records one suffixed row per repo: jira:KEY@repo."""
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    worktree = tmp_path / "wt"
    worktree.mkdir()
    _start_mocks(monkeypatch, repo_dir)
    calls = {}
    monkeypatch.setattr(cli.gitsmith, "start_worktree",
                        lambda repo, **kw: calls.update({"repo": repo}) or {"worktree_path": str(worktree),
                                                                           "branch": "feat/IPG-1011--x"})
    monkeypatch.setattr(cli.backend, "launch", lambda *a, **k: 0)
    r = runner.invoke(cli.app, ["start", "IPG-1011", "--launch", "--json"])
    assert r.exit_code == 0, r.output
    entry = store.load_links()["jira:IPG-1011@proj"]
    assert entry["branch"] == "feat/IPG-1011--x"


def test_start_jira_reuses_bare_legacy_row(isolated_config, tmp_path, monkeypatch):
    """Dual-resolve: a pre-suffix bare jira:KEY row still reuses on start."""
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    worktree = tmp_path / "wt"
    worktree.mkdir()
    _start_mocks(monkeypatch, repo_dir)
    monkeypatch.setattr(cli.gitsmith, "start_worktree",
                        lambda repo, **kw: (_ for _ in ()).throw(AssertionError("must reuse, not start")))
    monkeypatch.setattr(cli.backend, "launch", lambda *a, **k: 0)
    store.record_link("jira:IPG-1011", {"worktree": str(worktree), "branch": "b",
                                        "repo": str(repo_dir)})
    r = runner.invoke(cli.app, ["start", "IPG-1011", "--launch", "--json"])
    assert r.exit_code == 0, r.output
    assert '"reused": true' in r.output


def test_start_jira_explicit_repo_reuses_bare_legacy_row(isolated_config, tmp_path, monkeypatch):
    """Repro: `start IPG --repo <same path>` with a bare legacy row reused,
    never gitsmith --resume + UNIQUE(repo_key, branch) crash (runs/4b7ccb75783d)."""
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    worktree = tmp_path / "wt"
    worktree.mkdir()
    _start_mocks(monkeypatch, repo_dir)
    monkeypatch.setattr(cli.gitsmith, "start_worktree",
                        lambda repo, **kw: (_ for _ in ()).throw(AssertionError("must reuse, not start")))
    monkeypatch.setattr(cli.backend, "launch", lambda *a, **k: 0)
    store.record_link("jira:IPG-1011", {"worktree": str(worktree), "branch": "b",
                                        "repo": str(repo_dir)})
    r = runner.invoke(cli.app, ["start", "IPG-1011", "--repo", str(repo_dir),
                                "--launch", "--json"])
    assert r.exit_code == 0, r.output
    assert '"reused": true' in r.output

def test_start_repo_name_matching_linked_path_reuses(isolated_config, tmp_path, monkeypatch):
    """Issue #95: `--repo <registered name>` matching the linked path reuses,
    never fails 'disagrees with the linked worktree repo' (flow start step)."""
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    worktree = tmp_path / "wt"
    worktree.mkdir()
    _start_mocks(monkeypatch, repo_dir)
    monkeypatch.setattr(cli.gitsmith, "start_worktree",
                        lambda repo, **kw: (_ for _ in ()).throw(AssertionError("must reuse, not start")))
    monkeypatch.setattr(cli.backend, "launch", lambda *a, **k: 0)
    monkeypatch.setattr(store, "load_repos",
                        lambda: {"workagent": {"path": str(repo_dir)}})
    store.record_link("github:o/r#22", {"worktree": str(worktree), "branch": "b",
                                        "repo": str(repo_dir)})
    r = runner.invoke(cli.app, ["start", "o/r#22", "--repo", "workagent",
                                "--launch", "--json"])
    assert r.exit_code == 0, r.output
    assert '"reused": true' in r.output


def test_start_repo_name_for_other_path_still_fails(isolated_config, tmp_path, monkeypatch):
    """Issue #95 guard: `--repo <name>` pointing elsewhere still disagrees."""
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    worktree = tmp_path / "wt"
    worktree.mkdir()
    _start_mocks(monkeypatch, repo_dir)
    monkeypatch.setattr(cli.gitsmith, "start_worktree",
                        lambda repo, **kw: (_ for _ in ()).throw(AssertionError("must not start")))
    monkeypatch.setattr(cli.backend, "launch", lambda *a, **k: 0)
    monkeypatch.setattr(store, "load_repos",
                        lambda: {"other-repo": {"path": str(other)}})
    store.record_link("github:o/r#22", {"worktree": str(worktree), "branch": "b",
                                        "repo": str(repo_dir)})
    r = runner.invoke(cli.app, ["start", "o/r#22", "--repo", "other-repo",
                                "--launch", "--json"])
    assert r.exit_code == 2, r.output
    assert "disagrees with the linked worktree repo" in r.output



def test_start_jira_two_variants_need_repo(isolated_config, tmp_path, monkeypatch):
    """Two suffixed rows for one issue → bare start errors, naming --repo."""
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    wt1 = tmp_path / "wt1"
    wt1.mkdir()
    wt2 = tmp_path / "wt2"
    wt2.mkdir()
    _start_mocks(monkeypatch, repo_dir)
    monkeypatch.setattr(cli.gitsmith, "start_worktree",
                        lambda repo, **kw: (_ for _ in ()).throw(AssertionError("must not start")))
    monkeypatch.setattr(cli.backend, "launch", lambda *a, **k: 0)
    store.record_link("jira:IPG-1011@saman-ipg", {"worktree": str(wt1), "branch": "b1",
                                                  "repo": str(repo_dir)})
    store.record_link("jira:IPG-1011@sepehr-ipg", {"worktree": str(wt2), "branch": "b2",
                                                    "repo": str(repo_dir)})
    r = runner.invoke(cli.app, ["start", "IPG-1011", "--launch", "--json"])
    assert r.exit_code == 2, r.output
    assert "--repo" in r.output


def test_start_base_existing_branch_reuses_branch(isolated_config, tmp_path, monkeypatch):
    """--base <non-default> runs on that branch: worktree for it, no new branch."""
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    worktree = tmp_path / "wt"
    worktree.mkdir()
    _start_mocks(monkeypatch, repo_dir)
    calls = {}

    def fake_start_worktree(repo, **kw):
        calls.update(kw)
        calls["repo"] = repo
        return {"worktree_path": str(worktree), "branch": kw["branch"]}

    monkeypatch.setattr(cli.gitsmith, "start_worktree", fake_start_worktree)
    monkeypatch.setattr(cli.backend, "launch", lambda *a, **k: 0)
    r = runner.invoke(cli.app, ["start", "o/r#22", "--base", "chore/IPG-978--cicd", "--launch", "--json"])
    assert r.exit_code == 0, r.output
    assert calls["branch"] == "chore/IPG-978--cicd"
    assert calls["base"] == "main"
    assert "link" not in calls and "issue" not in calls and "slug" not in calls
    out = json.loads(r.stdout)
    assert out["branch"] == "chore/IPG-978--cicd" and out["base"] == "main"
    assert store.load_links()["github:o/r#22"]["branch"] == "chore/IPG-978--cicd"


def test_start_from_worktree_continues_on_current_branch(isolated_config, tmp_path, monkeypatch):
    """Running start from an existing worktree on a non-default branch
    continues on that branch — no new issue-named branch is created."""
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    worktree = tmp_path / "wt"
    _start_mocks(monkeypatch, repo_dir)
    monkeypatch.setattr(cli.repos, "repo_root", lambda cwd=None: Path(worktree))
    monkeypatch.setattr(cli.repos, "worktree_branch", lambda path: "feat/IPG-978--auto-versioning")
    calls = {}

    def fake_start_worktree(repo, **kw):
        calls.update(kw)
        return {"worktree_path": str(worktree), "branch": kw["branch"]}

    monkeypatch.setattr(cli.gitsmith, "start_worktree", fake_start_worktree)
    prompts = []
    monkeypatch.setattr(cli.backend, "prompt_for_issue",
                        lambda title, body, ref, worktree="", branch="", **kw: prompts.append((worktree, branch)))
    monkeypatch.setattr(cli.backend, "launch", lambda *a, **k: 0)
    r = runner.invoke(cli.app, ["start", "o/r#22", "--launch", "--json"])
    assert r.exit_code == 0, r.output
    assert calls["branch"] == "feat/IPG-978--auto-versioning"
    assert "issue" not in calls and "slug" not in calls and "link" not in calls
    out = json.loads(r.stdout)
    assert out["branch"] == "feat/IPG-978--auto-versioning"
    # AI-harness prompt pins the push target to the existing branch.
    assert prompts[-1] == (str(worktree), "feat/IPG-978--auto-versioning")


def test_start_base_default_branch_still_creates_new_branch(isolated_config, tmp_path, monkeypatch):
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    _start_mocks(monkeypatch, repo_dir)
    calls = {}

    def fake_start_worktree(repo, **kw):
        calls.update(kw)
        return {"worktree_path": "/tmp/wt", "branch": "feat/22--add-login"}

    monkeypatch.setattr(cli.gitsmith, "start_worktree", fake_start_worktree)
    monkeypatch.setattr(cli.backend, "launch", lambda *a, **k: 0)
    r = runner.invoke(cli.app, ["start", "o/r#22", "--base", "main", "--launch", "--json"])
    assert r.exit_code == 0, r.output
    assert calls["base"] == "main"
    assert calls["issue"] == "22" and calls["slug"] == "add-login"
    assert "branch" not in calls


def test_start_preview_prints_command_and_skips_launch(isolated_config, tmp_path, monkeypatch):
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    worktree = tmp_path / "wt"
    worktree.mkdir()
    _start_mocks(monkeypatch, repo_dir)
    monkeypatch.setattr(cli.gitsmith, "start_worktree",
                        lambda repo, **kw: {"worktree_path": str(worktree),
                                            "branch": "feat/22--add-login"})
    launched = []
    monkeypatch.setattr(cli.backend, "launch", lambda *a, **k: launched.append(a))
    r = runner.invoke(cli.app, ["start", "o/r#22", "--json"])
    assert r.exit_code == 0, r.output
    assert launched == []  # harness must not run
    out = json.loads(r.stdout)
    assert out["worktree_path"] == str(worktree)
    assert out["harness_command"].startswith("source ")
    assert f"cd {worktree} && agy-guard " in out["harness_command"]
    assert "harness command: source " in r.stderr
    assert str(worktree) in r.stderr


def test_start_terminal_xor_launch(isolated_config, tmp_path, monkeypatch):
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    _start_mocks(monkeypatch, repo_dir)
    monkeypatch.setattr(cli.gitsmith, "start_worktree",
                        lambda repo, **kw: {"worktree_path": "/tmp/wt",
                                            "branch": "feat/22--x"})
    r = runner.invoke(cli.app, ["start", "o/r#22", "--launch", "--terminal",
                                "--json"])
    assert r.exit_code == 2
    assert "--terminal" in r.output


def test_start_terminal_claims_lock_and_persists_running(isolated_config, tmp_path, monkeypatch):
    """--terminal persists a running row, claims the terminal lock, and spawns."""
    from workagent import store_sqlite
    from workagent import cli_harness as ch
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    worktree = tmp_path / "wt"
    worktree.mkdir()
    store_sqlite.init_db(store_sqlite.db_path())
    _start_mocks(monkeypatch, repo_dir)
    monkeypatch.setattr(cli.gitsmith, "start_worktree",
                        lambda repo, **kw: {"worktree_path": str(worktree),
                                            "branch": "feat/22--x"})
    spawned = []
    p = subprocess.Popen(["sleep", "30"])
    try:
        monkeypatch.setattr(ch, "spawn_in_terminal",
                            lambda cmd, cwd="": spawned.append((cmd, cwd)) or p.pid)
        r = runner.invoke(cli.app, ["start", "o/r#22", "--terminal", "--json"])
        assert r.exit_code == 0, r.output
        out = json.loads(r.stdout)
        assert out["terminal_pid"] == p.pid
        assert spawned and spawned[0][1] == str(worktree)
        rec = store.active_harness("github:o/r#22")
        assert rec is not None and rec["origin"] == "terminal"
        assert rec["pid"] == p.pid
        rows = store_sqlite.list_runs(store_sqlite.db_path())
        assert len(rows) == 1 and rows[0]["state"] == "running"
        assert rows[0]["exit_code"] is None
        assert out["run_id"] == rows[0]["id"]
    finally:
        store.clear_harness_run("github:o/r#22")
        try:
            p.kill()
        except OSError:
            pass


def test_start_terminal_spawn_failure_marks_run_failed(isolated_config, tmp_path, monkeypatch):
    """If spawn_in_terminal fails, --terminal marks the run failed and exits non-zero (#406)."""
    from workagent import store_sqlite
    from workagent import cli_harness as ch
    from workagent.web_args import ApiError
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    worktree = tmp_path / "wt"
    worktree.mkdir()
    store_sqlite.init_db(store_sqlite.db_path())
    _start_mocks(monkeypatch, repo_dir)
    monkeypatch.setattr(cli.gitsmith, "start_worktree",
                        lambda repo, **kw: {"worktree_path": str(worktree),
                                            "branch": "feat/22--x"})

    def _boom(cmd, cwd=""):
        raise ApiError("no_terminal", "terminal spawn failed (exit 1): cannot open display", 500)

    monkeypatch.setattr(ch, "spawn_in_terminal", _boom)
    r = runner.invoke(cli.app, ["start", "o/r#22", "--terminal", "--json"])
    assert r.exit_code == 1
    assert "cannot open display" in (r.output or "")
    rows = store_sqlite.list_runs(store_sqlite.db_path())
    assert len(rows) == 1
    assert rows[0]["state"] == "failed"
    assert rows[0]["exit_code"] == 1
    assert rows[0]["failure_phase"] == "pre_execution"
    assert "cannot open display" in rows[0]["output"]
    assert store.active_harness("github:o/r#22") is None


def test_start_terminal_blocker_prevents_spawn(isolated_config, tmp_path, monkeypatch):
    """Existing live harness blocks --terminal before spawn_in_terminal is called."""
    from workagent import store_sqlite
    from workagent import cli_harness as ch
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    worktree = tmp_path / "wt"
    worktree.mkdir()
    store_sqlite.init_db(store_sqlite.db_path())
    _start_mocks(monkeypatch, repo_dir)
    monkeypatch.setattr(cli.gitsmith, "start_worktree",
                        lambda repo, **kw: {"worktree_path": str(worktree),
                                            "branch": "feat/22--x"})
    p = subprocess.Popen(["sleep", "30"])
    spawned = []
    try:
        store.record_harness_run("github:o/r#22", "omp", str(worktree),
                                 origin="terminal", pid=p.pid)
        monkeypatch.setattr(ch, "spawn_in_terminal",
                            lambda cmd, cwd="": spawned.append((cmd, cwd)) or 99999)
        r = runner.invoke(cli.app, ["start", "o/r#22", "--terminal", "--json"])
        assert r.exit_code == 1
        assert not spawned
        rows = store_sqlite.list_runs(store_sqlite.db_path())
        assert len(rows) == 1
        assert rows[0]["state"] == "failed"
        assert rows[0]["failure_phase"] == "pre_execution"
    finally:
        store.clear_harness_run("github:o/r#22")
        try:
            p.kill()
        except OSError:
            pass


def test_spawn_in_terminal_detects_immediate_nonzero_exit(monkeypatch):
    """spawn_in_terminal captures stderr and raises ApiError on immediate non-zero exit (#406)."""
    import sys
    from workagent import cli_harness as ch
    from workagent.web_args import ApiError
    monkeypatch.setenv("DISPLAY", ":99")
    monkeypatch.setenv("WORKAGENT_TERMINAL_SPAWN_PROBE_S", "0.5")
    monkeypatch.setattr(ch.shutil, "which", lambda t: "/usr/bin/xterm" if t == "xterm" else None)
    real_popen = subprocess.Popen

    def _fake_popen(argv, **kw):
        # Simulate a terminal emulator that prints an error to stderr and exits 1 immediately.
        return real_popen(
            [sys.executable, "-c", "import sys; sys.stderr.write('cannot open display :99\\n'); sys.exit(1)"],
            stdin=kw.get("stdin"),
            stdout=kw.get("stdout"),
            stderr=kw.get("stderr"),
        )

    monkeypatch.setattr(ch.subprocess, "Popen", _fake_popen)
    with pytest.raises(ApiError) as ei:
        ch.spawn_in_terminal("echo hi", "/tmp")
    assert ei.value.code == "no_terminal"
    assert "exit 1" in ei.value.message
    assert "cannot open display :99" in ei.value.message


def test_spawn_in_terminal_allows_client_server_zero_exit(monkeypatch):
    """Client-server terminals (ptyxis/gnome-terminal) that exit 0 immediately succeed (#406)."""
    import sys
    from workagent import cli_harness as ch
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("WORKAGENT_TERMINAL_SPAWN_PROBE_S", "0.5")
    monkeypatch.setattr(ch.shutil, "which", lambda t: "/usr/bin/ptyxis" if t == "ptyxis" else None)
    real_popen = subprocess.Popen

    def _fake_popen(argv, **kw):
        return real_popen(
            [sys.executable, "-c", "import sys; sys.exit(0)"],
            stdin=kw.get("stdin"),
            stdout=kw.get("stdout"),
            stderr=kw.get("stderr"),
        )

    monkeypatch.setattr(ch.subprocess, "Popen", _fake_popen)
    pid = ch.spawn_in_terminal("echo hi", "/tmp")
    assert isinstance(pid, int) and pid > 0


def test_spawn_in_terminal_ignores_nonfinite_probe_env(monkeypatch):
    """Non-finite WORKAGENT_TERMINAL_SPAWN_PROBE_S falls back to default probe timeout."""
    from workagent import cli_harness as ch
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("WORKAGENT_TERMINAL_SPAWN_PROBE_S", "inf")
    monkeypatch.setattr(ch.shutil, "which", lambda t: "/usr/bin/xterm" if t == "xterm" else None)
    seen_timeouts: list[float] = []

    class _FakeProc:
        pid = 12345

        def wait(self, timeout=None):
            seen_timeouts.append(timeout)
            raise subprocess.TimeoutExpired(["xterm"], timeout)

    monkeypatch.setattr(ch.subprocess, "Popen", lambda argv, **kw: _FakeProc())
    assert ch.spawn_in_terminal("echo hi", "/tmp") == 12345
    assert seen_timeouts == [ch._TERMINAL_SPAWN_PROBE_SEC]


def test_start_preview_persists_run_row(isolated_config, tmp_path, monkeypatch):
    from workagent import store_sqlite
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    worktree = tmp_path / "wt"
    worktree.mkdir()
    store_sqlite.init_db(store_sqlite.db_path())
    _start_mocks(monkeypatch, repo_dir)
    monkeypatch.setattr(cli.gitsmith, "start_worktree",
                        lambda repo, **kw: {"worktree_path": str(worktree),
                                            "branch": "feat/22--add-login"})
    launched = []
    monkeypatch.setattr(cli.backend, "launch", lambda *a, **k: launched.append(a))
    r = runner.invoke(cli.app, ["start", "o/r#22", "--json"])
    assert r.exit_code == 0, r.output
    assert launched == []
    out = json.loads(r.stdout)
    assert out["run_id"], out
    db = store_sqlite.db_path()
    row = store_sqlite.get_run(db, out["run_id"])
    assert row["state"] == "preview"
    assert row["worktree_ref"] == "github:o/r#22"
    assert row["session_type"] == "start"
    assert "Add login" in row["prompt"]
    assert "/runs/agy/feat/22-add-login/start/" in row["file_path"]
    runs = store_sqlite.list_runs(db)
    assert len(runs) == 1 and runs[0]["command"] == "start"
    assert runs[0]["output"].startswith("harness command: source ")
    # stdout stays data-only: no run-row chatter on stdout
    assert "preview run recorded" not in r.stdout


def test_start_preview_tty_lands_shell_in_worktree(isolated_config, tmp_path, monkeypatch, capsys):
    """TTY preview (no --launch) replaces the process with the user's shell in the worktree."""
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    worktree = tmp_path / "wt"
    worktree.mkdir()
    _start_mocks(monkeypatch, repo_dir)
    monkeypatch.setattr(cli.gitsmith, "start_worktree",
                        lambda repo, **kw: {"worktree_path": str(worktree),
                                            "branch": "feat/22--add-login"})
    monkeypatch.setattr("sys.stdin", types.SimpleNamespace(isatty=lambda: True))
    monkeypatch.setenv("SHELL", "/bin/bash")
    monkeypatch.chdir(tmp_path)

    class _Shell(Exception):
        pass

    def fake_execvpe(file, argv, env):
        raise _Shell(file, argv, os.getcwd())

    monkeypatch.setattr(cli.os, "execvpe", fake_execvpe)
    with pytest.raises(_Shell) as excinfo:
        cli.start(ref="o/r#22", repo=None, depth=7, base=None, harness=None,
                  no_tty=False, launch=False, dry_run=False, yes=False, json_output=False,
                  acp=False, run_mode=None, terminal=False)
    assert excinfo.value.args[0] == "/bin/bash"
    assert excinfo.value.args[2] == str(worktree)
    captured = capsys.readouterr()
    assert "harness command: source " in captured.err
    assert f"worktree_path: {worktree}" in captured.out


def test_start_refused_while_harness_live(isolated_config, tmp_path, monkeypatch):
    """Hard guard: a worktree with a live harness refuses a second launch."""
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    _start_mocks(monkeypatch, repo_dir)
    monkeypatch.setattr(cli.store, "active_harness",
                        lambda key: {"harness": "omp", "pid": 99999, "started_at": 1.0})
    launched = []
    monkeypatch.setattr(cli.gitsmith, "start_worktree",
                        lambda repo, **kw: {"worktree_path": "/tmp/wt", "branch": "feat/22--add-login"})
    monkeypatch.setattr(cli.backend, "launch", lambda *a, **k: launched.append(a))
    r = runner.invoke(cli.app, ["start", "o/r#22", "--launch", "--json"])
    assert r.exit_code == 1
    assert "already has a live harness" in r.stderr
    assert launched == []


def test_run_harness_records_and_clears(monkeypatch):
    """_run_harness records the run before launch and clears it after."""
    from workagent import cli_validate as _cv_rec
    monkeypatch.setattr(_cv_rec, "dirty_gate",
                        lambda wt, br: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(_cv_rec, "run_deterministic_gates",
                        lambda wt, code, tx, exp: {"passed": True,
                                                  "checks": {"diff": {"detail": "ok"}},
                                                  "reasons": []})
    rec = []
    def fake_launch(name, prompt, workdir, no_tty, extra_args=None, env_file=None, watch=None, **kwargs):
        import json as _json_rec
        args = list(extra_args or [])
        for _i_rec, _a_rec in enumerate(args[:-1]):
            if _a_rec == "--session-dir" and "workagent-judge-" in str(args[_i_rec + 1]):
                _d_rec = Path(str(args[_i_rec + 1]))
                _d_rec.mkdir(parents=True, exist_ok=True)
                (_d_rec / "judge.jsonl").write_text(_json_rec.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "ok\nJOB_DONE"}]}}) + "\n")
                return 0
        if "--resume" in args:
            _t_rec = Path(args[args.index("--resume") + 1])
            _t_rec.parent.mkdir(parents=True, exist_ok=True)
            _t_rec.write_text(_json_rec.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "did the work\nJOB_DONE"}]}}) + "\n")
            return 0
        if "--session-dir" in args:
            _d_rec = Path(args[args.index("--session-dir") + 1])
            _d_rec.mkdir(parents=True, exist_ok=True)
            (_d_rec / "minted-by-omp.jsonl").write_text(_json_rec.dumps({"message": {
                "role": "assistant", "content": [{"type": "text",
                                                  "text": "did the work\nJOB_DONE"}]}}) + "\n")
            return 0
        return 0
    monkeypatch.setattr(cli.backend, "launch", fake_launch)
    monkeypatch.setattr(cli.store, "record_harness_run",
                        lambda k, h, wt="": rec.append(("rec", k, h)))
    monkeypatch.setattr(cli.store, "clear_harness_run",
                        lambda k: rec.append(("clr", k)))
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False)
    cli._run_harness("omp", "prompt", "/tmp/wt", "/tmp", True, True,
                     {"k": "v"}, False, run_key="jira:X")
    assert ("rec", "jira:X", "omp") in rec and ("clr", "jira:X") in rec


def test_start_preview_not_guarded_when_busy(isolated_config, tmp_path, monkeypatch):
    """Preview (no --launch) starts nothing: never guarded, never refused."""
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    _start_mocks(monkeypatch, repo_dir)
    monkeypatch.setattr(cli.store, "active_harness",
                        lambda key: {"harness": "omp", "pid": 99999, "started_at": 1.0})
    launched = []
    monkeypatch.setattr(cli.gitsmith, "start_worktree",
                        lambda repo, **kw: {"worktree_path": "/tmp/wt", "branch": "feat/22--add-login"})
    monkeypatch.setattr(cli.backend, "launch", lambda *a, **k: launched.append(a))
    r = runner.invoke(cli.app, ["start", "o/r#22", "--json"])
    assert r.exit_code == 0, r.output
    assert "already has a live harness" not in r.stderr
    assert launched == []


def test_run_harness_writes_run_row(isolated_config, tmp_path, monkeypatch):
    from workagent import store_sqlite as sq
    repo_dir = tmp_path / "proj"; wt_dir = tmp_path / "wt"
    wt_dir.mkdir(); subprocess.run(["git", "init", "-q", str(wt_dir)], check=True)
    _link_session(repo_dir, wt_dir, monkeypatch)
    monkeypatch.setattr(cli.backend, "launch", lambda *a, **k: 0)
    # Post-cutover the worktree row exists in SQLite; seed it here.
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO trackers (key_ref, vendor, remote_url) VALUES ('t', 'unknown', 't')")
        conn.execute("INSERT INTO repos (key_ref, path, name) VALUES ('r', '/r', 'r')")
        conn.execute("INSERT INTO tracker_repos (tracker_key, repo_key) VALUES ('t', 'r')")
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at)"
                     " VALUES ('jira:IPG-929', '/wt', 'b', 'r', '2026-01-01T00:00:00+00:00')")
    result = {"key": "jira:IPG-929"}
    cli._run_harness("omp", "prompt", str(wt_dir), str(repo_dir), False,
                     True, result, True, run_key="jira:IPG-929")
    rows = sq.list_runs(sq.db_path())
    assert len(rows) == 1 and rows[0]["state"] == "finished"
    assert rows[0]["harness_name"] == "omp"
    assert rows[0]["worktree_ref"] == "jira:IPG-929"
    assert rows[0]["file_path"].endswith(".jsonl")


def test_branch_slug_normalizes():
    from workagent import store_sqlite as sq
    assert sq.branch_slug("feature/new-feature") == "feature-new-feature"
    assert sq.branch_slug("feat/IPG-1--Some_Title!") == "feat-ipg-1-some-title"
    assert sq.branch_slug("") == ""
    assert sq.branch_slug("main") == "main"


def test_run_harness_scopes_generated_path_by_branch(isolated_config, tmp_path, monkeypatch):
    """Generated transcript paths live under runs/<harness>/<branch>/<action>/."""
    from workagent import store_sqlite as sq
    repo_dir = tmp_path / "proj"; wt_dir = tmp_path / "wt"
    wt_dir.mkdir(); subprocess.run(["git", "init", "-q", str(wt_dir)], check=True)
    from workagent import cli_validate as _cv_scope
    monkeypatch.setattr(_cv_scope, "dirty_gate",
                        lambda wt, br: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(_cv_scope, "run_deterministic_gates",
                        lambda wt, code, tx, exp: {"passed": True,
                                                  "checks": {"diff": {"detail": "ok"}},
                                                  "reasons": []})

    def fake_launch(name, prompt, workdir, no_tty, extra_args=None, env_file=None, watch=None, **kwargs):
        import json as _json_scope
        args = list(extra_args or [])
        for _i_scope, _a_scope in enumerate(args[:-1]):
            if _a_scope == "--session-dir" and "workagent-judge-" in str(args[_i_scope + 1]):
                _d_scope = Path(str(args[_i_scope + 1]))
                _d_scope.mkdir(parents=True, exist_ok=True)
                (_d_scope / "judge.jsonl").write_text(_json_scope.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "ok\nJOB_DONE"}]}}) + "\n")
                return 0
        if "--resume" in args:
            _t_scope = Path(args[args.index("--resume") + 1])
            _t_scope.parent.mkdir(parents=True, exist_ok=True)
            _t_scope.write_text(_json_scope.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "did the work\nJOB_DONE"}]}}) + "\n")
            return 0
        if "--session-dir" in args:
            _d_scope = Path(args[args.index("--session-dir") + 1])
            _d_scope.mkdir(parents=True, exist_ok=True)
            (_d_scope / "minted-by-omp.jsonl").write_text(_json_scope.dumps({"message": {
                "role": "assistant", "content": [{"type": "text",
                                                  "text": "did the work\nJOB_DONE"}]}}) + "\n")
            return 0
        return 0
    monkeypatch.setattr(cli.backend, "launch", fake_launch)
    monkeypatch.setattr(cli.store, "load_links",
                        lambda *a, **k: {"jira:IPG-930": {"worktree": str(wt_dir), "branch": "feature/new-feature"}})
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO trackers (key_ref, vendor, remote_url) VALUES ('t', 'unknown', 't')")
        conn.execute("INSERT INTO repos (key_ref, path, name) VALUES ('r', '/r', 'r')")
        conn.execute("INSERT INTO tracker_repos (tracker_key, repo_key) VALUES ('t', 'r')")
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at)"
                     " VALUES ('jira:IPG-930', '/wt', 'feature/new-feature', 'r', '2026-01-01T00:00:00+00:00')")
    result = {"key": "jira:IPG-930", "branch": "feature/new-feature", "command": "start"}
    cli._run_harness("omp", "prompt", str(wt_dir), str(repo_dir), True,
                     True, result, True, run_key="jira:IPG-930")
    rows = sq.list_runs(sq.db_path())
    launch = next(r for r in rows if r["file_path"])
    assert "/runs/omp/feature/new-feature/" in launch["file_path"]
    assert launch["state"] == "finished"


def test_run_harness_records_minted_transcript(isolated_config, tmp_path, monkeypatch):
    """A .jsonl minted by the harness during launch replaces the guessed path."""
    from workagent import store_sqlite as sq
    repo_dir = tmp_path / "proj"; wt_dir = tmp_path / "wt"
    wt_dir.mkdir(); subprocess.run(["git", "init", "-q", str(wt_dir)], check=True)
    _link_session(repo_dir, wt_dir, monkeypatch)
    minted_holder: dict = {}

    from workagent import cli_validate as _cv_scope
    monkeypatch.setattr(_cv_scope, "dirty_gate",
                        lambda wt, br: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(_cv_scope, "run_deterministic_gates",
                        lambda wt, code, tx, exp: {"passed": True,
                                                  "checks": {"diff": {"detail": "ok"}},
                                                  "reasons": []})

    def fake_launch(name, prompt, workdir, no_tty, extra_args=None, env_file=None, watch=None, **kwargs):
        import json as _json_scope
        args = list(extra_args or [])
        for _i_scope, _a_scope in enumerate(args[:-1]):
            if _a_scope == "--session-dir" and "workagent-judge-" in str(args[_i_scope + 1]):
                _d_scope = Path(str(args[_i_scope + 1]))
                _d_scope.mkdir(parents=True, exist_ok=True)
                (_d_scope / "judge.jsonl").write_text(_json_scope.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "ok\nJOB_DONE"}]}}) + "\n")
                return 0
        d = minted_holder["dir"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "minted-by-omp.jsonl").write_text(_json_scope.dumps({"message": {
            "role": "assistant", "content": [{"type": "text",
                                              "text": "did the work\nJOB_DONE"}]}}) + "\n")
        return 0
    monkeypatch.setattr(cli.backend, "launch", fake_launch)
    orig_path = sq.session_file_path

    def spy_path(sid, harness, config_dir=None, branch=None, session_type=None):
        p = orig_path(sid, harness, config_dir, branch=branch, session_type=session_type)
        minted_holder["dir"] = p.parent
        return p

    monkeypatch.setattr(sq, "session_file_path", spy_path)
    # cli_harness imported the facade module object, so the patch applies.
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO trackers (key_ref, vendor, remote_url) VALUES ('t', 'unknown', 't')")
        conn.execute("INSERT INTO repos (key_ref, path, name) VALUES ('r', '/r', 'r')")
        conn.execute("INSERT INTO tracker_repos (tracker_key, repo_key) VALUES ('t', 'r')")
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at)"
                     " VALUES ('jira:IPG-931', '/wt', 'b', 'r', '2026-01-01T00:00:00+00:00')")
    result = {"key": "jira:IPG-931", "branch": "b"}
    cli._run_harness("omp", "prompt", str(wt_dir), str(repo_dir), True,
                     True, result, True, run_key="jira:IPG-931")
    rows = sq.list_runs(sq.db_path())
    launch = next(r for r in rows if r["file_path"])
    assert launch["file_path"].endswith("minted-by-omp.jsonl")
    assert launch["state"] == "finished"
    # Headless validation rows follow the launch row (one per attempt).
    assert len([r for r in rows if r["validation"]]) == 1


def test_interactive_launch_routes_through_watch_shim(tmp_path, monkeypatch):
    """Interactive exec goes via watch-and-exec so the minted file lands ASAP."""
    from workagent import backend as _b
    seen: dict = {}
    monkeypatch.setattr(_b.os, "execvp", lambda p, a: seen.update(path=p, argv=a))
    _b.launch("omp", "prompt", str(tmp_path), False, ["--session-dir", "/s"],
              watch={"run_id": 1, "scope_dir": "/s", "before": ""})
    argv = seen["argv"]
    assert argv[1:4] == ["-m", "workagent", "watch-and-exec"]
    assert "--run-id" in argv and "1" in argv
    assert "--" in argv
    assert argv[argv.index("--") + 1] == "omp"


def test_headless_launch_ignores_watch(tmp_path, monkeypatch):
    """Headless runs never exec the shim (child subprocess path)."""
    from workagent import backend as _b
    monkeypatch.setattr(_b.shutil, "which", lambda c: "/usr/bin/omp")
    ran: dict = {}
    monkeypatch.setattr(_b.subprocess, "run",
                        lambda argv, cwd=None, env=None: ran.update(argv=argv) or type("P", (), {"returncode": 0})())
    rc = _b.launch("omp", "prompt", str(tmp_path), True, [],
                   watch={"run_id": 1, "scope_dir": "/s", "before": ""})
    assert rc == 0
    assert "watch-and-exec" not in ran["argv"]



def test_preview_then_launch_share_one_transcript(isolated_config, tmp_path, monkeypatch):
    """Pinned --session-file preview then a real launch adopt one transcript."""
    from workagent import cli_harness as ch, store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO trackers (key_ref, vendor, remote_url)"
                     " VALUES ('t', 'unknown', 't')")
        conn.execute("INSERT INTO repos (key_ref, path, name) VALUES ('r', '/r', 'r')")
        conn.execute("INSERT INTO tracker_repos (tracker_key, repo_key) VALUES ('t', 'r')")
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at)"
                     " VALUES ('k', '/wt', 'b', 'r', '2026-01-01T00:00:00+00:00')")
    pinned = str(sq.session_file_path("pinned-1", "omp", branch="b",
                                      session_type="start"))
    preview_id = ch.record_preview_run(
        "k", "start", "PROMPT", "omp",
        "harness command: cd /wt && omp 'x'", session_file=pinned)
    assert preview_id
    monkeypatch.setattr(cli.backend, "launch", lambda *a, **k: 0)
    result = {"command": "start", "branch": "b", "key": "k",
              "session_file": pinned}
    cli._run_harness("omp", "PROMPT", str(tmp_path), str(tmp_path), False, True,
                     result, True, run_key="k", session_file=pinned)
    rows = sq.list_runs(db)
    assert len(rows) == 2  # preview + launch, one transcript
    preview = sq.get_run(db, preview_id)
    launch = sq.get_run(db, max(r["id"] for r in rows))
    assert launch["id"] != preview["id"]
    assert launch["file_path"] == preview["file_path"] == pinned
    assert launch["continued_from_run_id"] == preview["id"]
    assert preview["state"] == "preview"  # adopted row keeps its state
    assert launch["state"] == "finished"  # launch row tracks the execution

def test_run_harness_preview_persists_row(isolated_config, tmp_path):
    """Preview `_run_harness` records a preview run row (no transcript file)."""
    from workagent import store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO trackers (key_ref, vendor, remote_url) VALUES ('t', 'unknown', 't')")
        conn.execute("INSERT INTO repos (key_ref, path, name) VALUES ('r', '/r', 'r')")
        conn.execute("INSERT INTO tracker_repos (tracker_key, repo_key) VALUES ('t', 'r')")
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at)"
                     " VALUES ('k', '/wt', 'b', 'r', '2026-01-01T00:00:00+00:00')")
    result = {"key": "k", "command": "start"}
    cli._run_harness("omp", "prompt", "/tmp/wt", "/tmp", False,
                     False, result, True, run_key="k")
    rows = sq.list_runs(db)
    assert len(rows) == 1 and rows[0]["state"] == "preview"
    assert result["run_id"] == rows[0]["id"]


def test_preview_run_helper_stores_full_prompt(isolated_config):
    from workagent import cli_harness as ch
    from workagent import store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO trackers (key_ref, vendor, remote_url) VALUES ('t', 'unknown', 't')")
        conn.execute("INSERT INTO repos (key_ref, path, name) VALUES ('r', '/r', 'r')")
        conn.execute("INSERT INTO tracker_repos (tracker_key, repo_key) VALUES ('t', 'r')")
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at)"
                     " VALUES ('jira:IPG-1', '/wt', 'b', 'r', '2026-01-01T00:00:00+00:00')")
    rid = ch.record_preview_run("jira:IPG-1", "start", "PROMPT-BODY",
                                "omp", "jira:IPG-1: preview")
    assert rid
    row = sq.get_run(db, rid)
    assert row["state"] == "preview"
    assert row["prompt"] == "PROMPT-BODY"
    assert row["file_path"] == ""
    assert row["session_type"] == "start"
    assert row["worktree_ref"] == "jira:IPG-1"
    runs = sq.list_runs(db)
    assert len(runs) == 1 and runs[0]["command"] == "start"
    assert runs[0]["output"] == "jira:IPG-1: preview"

def test_cutover_link_write_preserves_runs(isolated_config):
    import json
    from workagent import store_sqlite as sq
    d = Path(str(isolated_config))
    (d / "links.json").write_text(json.dumps({
        "jira:IPG-1": {"worktree": "/wt1", "branch": "feat/1", "repo": "/r"},
        "jira:IPG-2": {"worktree": "/wt2", "branch": "feat/2", "repo": "/r"}}))
    r = _invoke("migrate", "--json")
    assert r.exit_code == 0, r.output
    db = sq.db_path()
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO trackers (key_ref, vendor, remote_url) VALUES ('t', 'unknown', 't')")
        conn.execute("INSERT INTO repos (key_ref, path, name) VALUES ('x', '/x', 'x')")
        conn.execute("INSERT INTO tracker_repos (tracker_key, repo_key) VALUES ('t', 'x')")
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at)"
                     " VALUES ('jira:IPG-9', '/wt9', 'b9', 'x', '2026-01-01T00:00:00+00:00')")
    rid = sq.insert_run(db, "start", ["jira:IPG-9"], 0,
                        worktree_ref="jira:IPG-9", harness_name="omp",
                        initiator_command="start", prompt="p",
                        file_path="/tmp/s.jsonl")
    store.record_link("jira:IPG-3", {"worktree": "/wt3", "branch": "feat/3",
                                     "repo": "/r"})
    assert sq.get_run(db, rid) is not None
    assert "jira:IPG-3" in store.load_links()


def test_run_file_path_is_generated_scope(isolated_config, tmp_path, monkeypatch):
    from workagent import store_sqlite as sq
    repo_dir = tmp_path / "proj"; wt_dir = tmp_path / "wt"
    wt_dir.mkdir(); subprocess.run(["git", "init", "-q", str(wt_dir)], check=True)
    _link_session(repo_dir, wt_dir, monkeypatch)
    monkeypatch.setattr(cli.backend, "launch", lambda *a, **k: 0)
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO trackers (key_ref, vendor, remote_url) VALUES ('t', 'unknown', 't')")
        conn.execute("INSERT INTO repos (key_ref, path, name) VALUES ('r', '/r', 'r')")
        conn.execute("INSERT INTO tracker_repos (tracker_key, repo_key) VALUES ('t', 'r')")
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at)"
                     " VALUES ('jira:IPG-929', '/wt', 'b', 'r', '2026-01-01T00:00:00+00:00')")
    result = {"key": "jira:IPG-929"}
    cli._run_harness("omp", "prompt", str(wt_dir), str(repo_dir), False,
                     True, result, True, run_key="jira:IPG-929")
    rows = sq.list_runs(db)
    assert len(rows) == 1
    assert rows[0]["file_path"] == result["session_file"]
    assert rows[0]["file_path"].endswith(".jsonl")


def test_run_harness_lock_blocked_spawns_nothing(monkeypatch):
    """A live record on the same worktree refuses the launch, spawn-free."""
    monkeypatch.setattr(cli.store, "record_harness_run",
                        lambda k, h, wt="": {"harness": "omp", "pid": 4242,
                                            "worktree": wt})
    launched = []
    monkeypatch.setattr(cli.backend, "launch", lambda *a, **k: launched.append(a))
    result = {"command": "sync"}
    import typer as _typer
    with __import__("pytest").raises(_typer.Exit):
        cli._run_harness("omp", "prompt", "/tmp/wt", "/tmp", True, True,
                         result, False, run_key="jira:X")
    assert launched == []


def test_start_accepts_pr_ref(isolated_config, tmp_path, monkeypatch):
    """start <PR-url> creates the branch worktree and launches the harness."""
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    worktree = tmp_path / "wt"
    worktree.mkdir()
    monkeypatch.setattr(cli.trackers, "resolve_for_tracker",
                        lambda tid, explicit, cwd, depth=7, yes=False, persist=True: (repo_dir, "recorded"))
    monkeypatch.setattr(cli.repos, "default_branch", lambda repo: "main")
    monkeypatch.setattr(cli.refs, "fetch_pr_info",
                        lambda parsed, cwd=None: {"title": "T", "body": "B",
                                                  "head_ref": "feat/88"})
    monkeypatch.setattr(cli.gitsmith, "start_worktree",
                        lambda repo, **kw: {"worktree_path": str(worktree),
                                            "branch": "feat/88"})
    monkeypatch.setattr(cli.backend, "prompt_for_issue", lambda *a, **k: "PROMPT")
    launched = []
    from workagent import cli_validate as _cv_pr
    monkeypatch.setattr(_cv_pr, "dirty_gate",
                        lambda wt, br: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(_cv_pr, "run_deterministic_gates",
                        lambda wt, code, tx, exp: {"passed": True,
                                                  "checks": {"diff": {"detail": "ok"}},
                                                  "reasons": []})
    import json as _json_pr
    from pathlib import Path as _Path_pr
    _launched_pr = launched
    def _headless_launch_pr(harness, prompt, workdir, no_tty, extra_args=None,
                         env_file=None, watch=None, **kwargs):
        _args_pr = list(extra_args or [])
        _launched_pr.append((harness, prompt, workdir, no_tty, _args_pr))
        for _i_pr, _a_pr in enumerate(_args_pr[:-1]):
            if _a_pr == "--session-dir" and "workagent-judge-" in str(_args_pr[_i_pr + 1]):
                _d_pr = _Path_pr(str(_args_pr[_i_pr + 1]))
                _d_pr.mkdir(parents=True, exist_ok=True)
                (_d_pr / "judge.jsonl").write_text(_json_pr.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "did the work\\nJOB_DONE"}]}}) + "\n")
                return 0
        if "--resume" in _args_pr:
            _t_pr = _Path_pr(_args_pr[_args_pr.index("--resume") + 1])
            _t_pr.parent.mkdir(parents=True, exist_ok=True)
            _t_pr.write_text(_json_pr.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "did the work\\nJOB_DONE"}]}}) + "\n")
            return 0
        if "--session-dir" in _args_pr:
            _d_pr = _Path_pr(_args_pr[_args_pr.index("--session-dir") + 1])
            _d_pr.mkdir(parents=True, exist_ok=True)
            (_d_pr / "minted-by-omp.jsonl").write_text(_json_pr.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "did the work\\nJOB_DONE"}]}}) + "\n")
            return 0
        _w_pr = _Path_pr(str(workdir))
        _w_pr.mkdir(parents=True, exist_ok=True)
        (_w_pr / "minted-by-omp.jsonl").write_text(_json_pr.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "did the work\\nJOB_DONE"}]}}) + "\n")
        return 0
    monkeypatch.setattr(cli.backend, "launch", _headless_launch_pr)
    url = "https://github.com/o/r/pull/88"
    r = runner.invoke(cli.app, ["start", url, "--no-tty", "--launch", "--json"])
    assert r.exit_code == 0, r.output
    assert launched != []
    links = store.load_links()
    assert set(links) == {"feat/88@proj"}
    assert links["feat/88@proj"]["pr_url"] == url


def test_start_pr_dry_run_suffixes_key_with_repo(isolated_config, tmp_path, monkeypatch):
    """start <PR-url> --dry-run reports `<branch>@<repo>` as key."""
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    monkeypatch.setattr(cli.trackers, "resolve_for_tracker",
                        lambda tid, explicit, cwd, depth=7, yes=False, persist=True: (repo_dir, "recorded"))
    monkeypatch.setattr(cli.repos, "default_branch", lambda repo: "main")
    monkeypatch.setattr(cli.refs, "fetch_pr_info",
                        lambda parsed, cwd=None: {"title": "T", "body": "B",
                                                  "head_ref": "feat/88"})
    r = runner.invoke(cli.app, ["start", "https://github.com/o/r/pull/88", "--dry-run", "--json"])
    assert r.exit_code == 0, r.output
    import json as _json
    assert _json.loads(r.stdout)["key"] == "feat/88@proj"


def test_start_pr_dry_run_reuses_existing_recorded_key(isolated_config, tmp_path, monkeypatch):
    """start <PR-url> --dry-run reports the existing recorded key when one exists."""
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    wt_dir = tmp_path / "wt"
    wt_dir.mkdir()
    store.record_link("github:o/r#88@proj", {
        "worktree": str(wt_dir),
        "branch": "feat/88",
        "repo": str(repo_dir),
    })
    monkeypatch.setattr(cli.trackers, "resolve_for_tracker",
                        lambda tid, explicit, cwd, depth=7, yes=False, persist=True: (repo_dir, "recorded"))
    monkeypatch.setattr(cli.repos, "default_branch", lambda repo: "main")
    monkeypatch.setattr(cli.refs, "fetch_pr_info",
                        lambda parsed, cwd=None: {"title": "T", "body": "B",
                                                  "head_ref": "feat/88"})
    r = runner.invoke(cli.app, ["start", "https://github.com/o/r/pull/88", "--dry-run", "--json"])
    assert r.exit_code == 0, r.output
    import json as _json
    assert _json.loads(r.stdout)["key"] == "github:o/r#88@proj"


def test_start_register_only_skips_harness(tmp_path, monkeypatch, isolated_config):
    """`start --register-only` creates/registers the worktree without launching a harness."""
    from typer.testing import CliRunner
    from workagent import cli, store
    import json

    repo = tmp_path / "repo"
    repo.mkdir()
    wt = tmp_path / "wt"
    wt.mkdir()
    monkeypatch.setattr(cli.trackers, "resolve_repo_for_ref",
                        lambda *a, **k: (repo, "main", "github:o/r", "ok"))
    monkeypatch.setattr(cli.refs, "fetch_issue", lambda *a, **k: {"title": "Register me", "body": ""})
    monkeypatch.setattr(cli.gitsmith, "start_worktree",
                        lambda *a, **k: {"worktree_path": str(wt), "branch": "feat/99--register-me"})
    monkeypatch.setattr(cli.repos, "register_repo", lambda *a, **k: None)
    launched = []
    monkeypatch.setattr(cli.backend, "launch", lambda *a, **k: launched.append(a))

    runner = CliRunner()
    r = runner.invoke(cli.app, ["start", "o/r#99", "--register-only", "--no-status", "--yes", "--json"])
    assert r.exit_code == 0, r.output
    data = json.loads(r.stdout)
    assert data["register_only"] is True
    assert data["worktree_path"] == str(wt)
    assert launched == []
    links = store.load_links()
    assert "github:o/r#99" in links


def test_start_reuses_mr_registered_worktree_by_branch_key(isolated_config, tmp_path, monkeypatch):
    """Issue #322: `start` accepts a branch-keyed ref registered via MR."""
    repo_dir = tmp_path / "projectx"
    repo_dir.mkdir()
    worktree = tmp_path / "wt-ipg-1163"
    worktree.mkdir()
    key = "IPG-1163--branchless-rollback-docs@projectx"
    store.record_link(key, {
        "pr_url": "https://gitlab.example.com/group/projectx/-/merge_requests/42",
        "worktree": str(worktree),
        "branch": "IPG-1163--branchless-rollback-docs",
        "repo": str(repo_dir),
    })
    monkeypatch.setattr(cli.gitsmith, "start_worktree",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("must reuse, not start")))
    monkeypatch.setattr(cli.backend, "launch", lambda *a, **k: 0)

    r = runner.invoke(cli.app, ["start", key, "--repo", str(repo_dir), "--launch", "--json"])
    assert r.exit_code == 0, r.output
    out = json.loads(r.stdout)
    assert out["reused"] is True
    assert out["key"] == key
    assert out["worktree_path"] == str(worktree)
    assert out["branch"] == "IPG-1163--branchless-rollback-docs"


def test_start_reuses_branch_key_dry_run_without_issue_or_pr(isolated_config, tmp_path, monkeypatch):
    """Issue #322: branch-keyed worktree with no issue_url/pr_url supports --dry-run."""
    repo_dir = tmp_path / "projectx"
    repo_dir.mkdir()
    worktree = tmp_path / "wt-local"
    worktree.mkdir()
    key = "feat/local-branch@projectx"
    store.record_link(key, {
        "worktree": str(worktree),
        "branch": "feat/local-branch",
        "repo": str(repo_dir),
    })
    monkeypatch.setattr(cli.gitsmith, "start_worktree",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("must reuse, not start")))

    r = runner.invoke(cli.app, ["start", key, "--dry-run", "--json"])
    assert r.exit_code == 0, r.output
    out = json.loads(r.stdout)
    assert out["dry_run"] is True
    assert out["reused"] is True
    assert out["key"] == key
    assert out["tracker"] == ""


def test_start_branch_key_repo_mismatch_exits_2(isolated_config, tmp_path):
    """Issue #322: conflicting --repo on a branch-keyed worktree exits 2."""
    repo_a = tmp_path / "projectx"
    repo_a.mkdir()
    repo_b = tmp_path / "other"
    repo_b.mkdir()
    worktree = tmp_path / "wt-ipg-1163"
    worktree.mkdir()
    key = "IPG-1163--branchless-rollback-docs@projectx"
    store.record_link(key, {
        "pr_url": "https://gitlab.example.com/group/projectx/-/merge_requests/42",
        "worktree": str(worktree),
        "branch": "IPG-1163--branchless-rollback-docs",
        "repo": str(repo_a),
    })
    r = runner.invoke(cli.app, ["start", key, "--repo", str(repo_b), "--dry-run", "--json"])
    assert r.exit_code == 2
    assert "disagrees" in r.output


def test_start_unparseable_unknown_ref_still_exits_2(isolated_config):
    """Non-existent unparseable ref still fails with cannot parse issue/PR ref."""
    r = runner.invoke(cli.app, ["start", "nonexistent--branch@projectx", "--dry-run"])
    assert r.exit_code == 2
    assert "cannot parse issue/PR ref" in r.output


def test_start_unparseable_prefix_collision_with_populated_links_exits_2(isolated_config, tmp_path):
    """Unparseable ref sharing a `--` prefix must not fuzzy-match an existing worktree."""
    repo_dir = tmp_path / "projectx"
    repo_dir.mkdir()
    worktree = tmp_path / "wt-ipg-1163"
    worktree.mkdir()
    store.record_link("IPG-1163--branchless-rollback-docs@projectx", {
        "pr_url": "https://gitlab.example.com/group/projectx/-/merge_requests/42",
        "worktree": str(worktree),
        "branch": "IPG-1163--branchless-rollback-docs",
        "repo": str(repo_dir),
    })
    r = runner.invoke(cli.app, ["start", "IPG-1163--wrong-branch@projectx", "--dry-run"])
    assert r.exit_code == 2
    assert "cannot parse issue/PR ref" in r.output


def test_start_branch_key_missing_worktree_dir_exits_2(isolated_config, tmp_path):
    """Branch-keyed link whose worktree directory no longer exists still exits 2."""
    repo_dir = tmp_path / "projectx"
    repo_dir.mkdir()
    missing_wt = tmp_path / "wt-missing"
    key = "IPG-1163--branchless-rollback-docs@projectx"
    store.record_link(key, {
        "pr_url": "https://gitlab.example.com/group/projectx/-/merge_requests/42",
        "worktree": str(missing_wt),
        "branch": "IPG-1163--branchless-rollback-docs",
        "repo": str(repo_dir),
    })
    r = runner.invoke(cli.app, ["start", key, "--dry-run"])
    assert r.exit_code == 2
    assert "cannot parse issue/PR ref" in r.output


def test_start_branch_match_ignores_dead_worktree(isolated_config, tmp_path):
    """When two links share a branch and only one exists on disk, reuse the live one."""
    repo_a = tmp_path / "proj-a"
    repo_a.mkdir()
    repo_b = tmp_path / "proj-b"
    repo_b.mkdir()
    live_wt = tmp_path / "wt-live"
    live_wt.mkdir()
    dead_wt = tmp_path / "wt-dead"
    branch = "feat/shared-branch"
    store.record_link(f"{branch}@proj-a", {
        "worktree": str(dead_wt),
        "branch": branch,
        "repo": str(repo_a),
    })
    store.record_link(f"{branch}@proj-b", {
        "worktree": str(live_wt),
        "branch": branch,
        "repo": str(repo_b),
    })
    r = runner.invoke(cli.app, ["start", branch, "--dry-run", "--json"])
    assert r.exit_code == 0, r.output
    out = json.loads(r.stdout)
    assert out["reused"] is True
    assert out["key"] == f"{branch}@proj-b"
    assert out["worktree"] == str(live_wt)


def test_start_branch_match_ambiguous_non_tty_exits_2(isolated_config, tmp_path):
    """Two live worktrees with the exact same branch name fail as ambiguous in non-TTY."""
    repo_a = tmp_path / "proj-a"
    repo_a.mkdir()
    repo_b = tmp_path / "proj-b"
    repo_b.mkdir()
    wt_a = tmp_path / "wt-a"
    wt_a.mkdir()
    wt_b = tmp_path / "wt-b"
    wt_b.mkdir()
    branch = "feat/shared-branch"
    store.record_link(f"{branch}@proj-a", {
        "worktree": str(wt_a),
        "branch": branch,
        "repo": str(repo_a),
    })
    store.record_link(f"{branch}@proj-b", {
        "worktree": str(wt_b),
        "branch": branch,
        "repo": str(repo_b),
    })
    r = runner.invoke(cli.app, ["start", branch, "--dry-run"])
    assert r.exit_code == 2
    assert "ambiguous ref" in r.output


def test_start_branch_key_terminal_mode(isolated_config, tmp_path, monkeypatch):
    """Issue #322: `start <branch>@<repo> --terminal` reuses MR-registered worktree."""
    repo_dir = tmp_path / "projectx"
    repo_dir.mkdir()
    worktree = tmp_path / "wt-ipg-1163"
    worktree.mkdir()
    key = "IPG-1163--branchless-rollback-docs@projectx"
    store.record_link(key, {
        "pr_url": "https://gitlab.example.com/group/projectx/-/merge_requests/42",
        "worktree": str(worktree),
        "branch": "IPG-1163--branchless-rollback-docs",
        "repo": str(repo_dir),
    })
    monkeypatch.setattr(cli.gitsmith, "start_worktree",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("must reuse, not start")))
    captured: dict = {}

    def _fake_launch(*args, **kwargs):
        captured["kwargs"] = kwargs

    monkeypatch.setattr("workagent.cli_start._launch_in_worktree", _fake_launch)
    r = runner.invoke(cli.app, ["start", key, "--terminal", "--json"])
    assert r.exit_code == 0, r.output
    assert captured["kwargs"]["terminal"] is True


def test_start_branch_key_pr_related_repo_exits_2(isolated_config, tmp_path):
    """`--related-repo` is rejected when reusing a PR/MR-registered branch-keyed worktree."""
    repo_dir = tmp_path / "projectx"
    repo_dir.mkdir()
    other_dir = tmp_path / "other"
    other_dir.mkdir()
    worktree = tmp_path / "wt-ipg-1163"
    worktree.mkdir()
    key = "IPG-1163--branchless-rollback-docs@projectx"
    store.record_link(key, {
        "pr_url": "https://gitlab.example.com/group/projectx/-/merge_requests/42",
        "worktree": str(worktree),
        "branch": "IPG-1163--branchless-rollback-docs",
        "repo": str(repo_dir),
    })
    r = runner.invoke(cli.app, ["start", key, "--related-repo", str(other_dir), "--dry-run"])
    assert r.exit_code == 2
    assert "--related-repo is not supported in PR/MR mode" in r.output


