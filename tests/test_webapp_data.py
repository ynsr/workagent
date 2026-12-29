"""Webapp data tests: issues/candidates/runs mirror/trackers/resume (split from test_webapp.py)."""

from __future__ import annotations

import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from workagent import cli, refs, store, trackers
from workagent.errors import HarnessError
from workagent.webapp import (
    Registry,
    Run,
    create_app,
)
from tests.webapp_helpers import (
    FAKE_SCRIPTS,
    _issue_row,
    _register_repo,
    _stub_spawn,
    _wait_state,
    client,
)

def test_api_issues_missing_cli(client, monkeypatch):
    """GET /api/issues reads strictly from SQLite (never invokes tracker CLIs synchronously)."""
    called = []

    def boom(*a, **k):
        called.append(a)
        raise HarnessError("command not found")

    monkeypatch.setattr(trackers, "run_cmd", boom)
    sched = client.app.state.cache_scheduler
    monkeypatch.setattr(sched, "enqueue_key_refresh", lambda name, key, fn: True)
    r = client.get("/api/issues")
    assert r.status_code == 200
    body = r.json()
    assert body["issues"] == []
    assert body["stale"] is True
    assert body["refreshing"] is True
    assert body["updated_at"] is None
    assert called == []


def test_api_runs_expose_retry_lineage_fields(client):
    """GET /api/runs and GET /api/runs/{id} expose retry_of_run_id, attempt_number, failure_phase, and retried_by_run_id (#364)."""
    from workagent import store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    r1 = sq.insert_run(
        db, "review", ["k1"], 1, state="failed",
        session_type="review", step_index=0,
        attempt_number=1, failure_phase="harness",
    )
    r2 = sq.insert_run(
        db, "review", ["k1"], 0, state="finished",
        session_type="review", step_index=0,
        retry_of_run_id=r1, attempt_number=2, failure_phase="",
    )

    list_resp = client.get("/api/runs")
    assert list_resp.status_code == 200
    by_id = {item["id"]: item for item in list_resp.json()}
    assert by_id[f"db-{r1}"]["retry_of_run_id"] is None
    assert by_id[f"db-{r1}"]["attempt_number"] == 1
    assert by_id[f"db-{r1}"]["failure_phase"] == "harness"
    assert by_id[f"db-{r1}"]["retried_by_run_id"] == f"db-{r2}"
    assert by_id[f"db-{r2}"]["retry_of_run_id"] == f"db-{r1}"
    assert by_id[f"db-{r2}"]["attempt_number"] == 2
    assert by_id[f"db-{r2}"]["retried_by_run_id"] is None

    det_r1 = client.get(f"/api/runs/db-{r1}")
    assert det_r1.status_code == 200
    assert det_r1.json()["retried_by_run_id"] == f"db-{r2}"
    assert det_r1.json()["failure_phase"] == "harness"

    det_r2 = client.get(f"/api/runs/db-{r2}")
    assert det_r2.status_code == 200
    assert det_r2.json()["retry_of_run_id"] == f"db-{r1}"
    assert det_r2.json()["attempt_number"] == 2


def test_api_issues_force_bypasses_cache(client, monkeypatch):
    """?force=true is a non-blocking alias that enqueues a background refresh."""
    enqueued: list[tuple[str, str]] = []
    sched = client.app.state.cache_scheduler
    monkeypatch.setattr(
        sched,
        "enqueue_key_refresh",
        lambda name, key, fn: enqueued.append((name, key)) or True,
    )

    r1 = client.get("/api/issues")
    assert r1.status_code == 200
    assert r1.json()["issues"] == []
    assert r1.json()["refreshing"] is True
    assert ("issue_cache", "90d:mine") in enqueued

    enqueued.clear()
    r2 = client.get("/api/issues?force=true")
    assert r2.status_code == 200
    assert r2.json()["issues"] == []
    assert r2.json()["refreshing"] is True
    assert ("issue_cache", "90d:mine") in enqueued
def test_release_status_endpoint(client, monkeypatch):
    """GET /api/release/status returns the release_status shape."""
    from workagent import repos as _repos
    monkeypatch.setattr(_repos, "release_status",
                        lambda name, force=False, background=False: {"repo": name, "path": "/r",
                            "default_branch": "main", "release_branch": "master",
                            "diff_count": 2, "releasable": True, "reason": "",
                            "stale": False})
    r = client.get("/api/release/status", params={"name": "rx"})
    assert r.status_code == 200
    body = r.json()
    assert {"repo", "default_branch", "release_branch", "diff_count",
            "releasable", "reason", "stale"} <= set(body)


def test_api_issues_selection_params_requery(client, monkeypatch):
    """?days=&mine= enqueue background refresh under their parameterized cache key."""
    enqueued: list[tuple[str, str]] = []
    sched = client.app.state.cache_scheduler
    monkeypatch.setattr(
        sched,
        "enqueue_key_refresh",
        lambda name, key, fn: enqueued.append((name, key)) or True,
    )
    r = client.get("/api/candidates/issues?days=365&mine=false")
    assert r.status_code == 200
    body = r.json()
    assert body["issues"] == []
    assert body["stale"] is True
    assert body["refreshing"] is True
    assert ("issue_cache", "365d:all") in enqueued


def test_api_issues_jira_ok(client, monkeypatch, tmp_path):
    """GET /api/issues serves persisted Jira issues from SQLite with zero CLI calls."""
    from workagent import store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    cfg = tmp_path / "config.yml"
    cfg.write_text("server: https://jira.example.com\n")
    monkeypatch.setattr(refs, "_JIRA_CONFIGS", (cfg,))

    def fake(*a, **k):
        if a[0] == "gh":
            raise HarnessError("command not found: gh")
        return json.dumps([{"key": "IPG-981", "summary": "T", "status": "In Progress",
                            "created": "2026-09-20T10:00:00.000+0000"}])

    monkeypatch.setattr(trackers, "run_cmd", fake)
    # Populate DB via background/CLI refresh path first
    warnings: list[str] = []
    trackers.list_my_issues(warnings, force=True, days=90, mine=True)
    assert any("gh" in w for w in warnings)

    # Now Web GET must serve from DB without calling run_cmd at all
    monkeypatch.setattr(trackers, "run_cmd", lambda *a, **k: (_ for _ in ()).throw(AssertionError("CLI called on GET")))
    sched = client.app.state.cache_scheduler
    monkeypatch.setattr(sched, "enqueue_key_refresh", lambda name, key, fn: True)
    body = client.get("/api/issues").json()
    assert body["issues"][0]["key"] == "jira:IPG-981"
    assert body["issues"][0]["url"] == "https://jira.example.com/browse/IPG-981"
    assert body["updated_at"] is not None


def test_candidates_exclude_linked(client, monkeypatch, tmp_path):
    from workagent import store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    repo = _register_repo(tmp_path)
    store.record_link("github:o/r#1",
                      {"pr_url": "https://github.com/o/r/pull/1", "repo": str(repo)})
    sq.set_pr_candidates_cache(db, [
        {"key": "github:o/r#1", "repo": "o/r", "number": 1, "title": "linked", "branch": "feat/1",
         "updated": "2026-09-20T10:00:00Z",
         "url": "https://github.com/o/r/pull/1", "state": "OPEN"},
        {"key": "github:o/r#2", "repo": "o/r", "number": 2, "title": "open", "branch": "feat/2",
         "updated": "2026-09-21T10:00:00Z",
         "url": "https://github.com/o/r/pull/2", "state": "OPEN"},
    ])
    sq.set_issue_cache(db, "jira:mine90", [])
    sq.set_issue_cache(db, "github:mine90", [])
    body = client.get("/api/candidates").json()
    assert [p["url"] for p in body["prs"]] == ["https://github.com/o/r/pull/2"]
    assert body["prs"][0]["key"] == "github:o/r#2"
    assert body["prs"][0]["repo"] == "o/r"


def test_candidates_issues_initial_superset_window(client, monkeypatch, tmp_path):
    """The initial (assigned/created, 90d) slice is served from SQLite sorted newest-first."""
    from workagent import store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    _register_repo(tmp_path)
    sq.set_pr_candidates_cache(db, [])
    sq.set_issue_cache(db, "jira:mine90", [
        _issue_row(80, "jira:IPG-OLD"),
        _issue_row(20, "jira:IPG-MID"),
        _issue_row(2, "jira:IPG-NEW"),
    ])
    sq.set_issue_cache(db, "github:mine90", [])
    body = client.get("/api/candidates").json()
    assert [i["key"] for i in body["issues"]] == ["jira:IPG-NEW", "jira:IPG-MID", "jira:IPG-OLD"]


def test_candidates_shape_and_warnings(client, monkeypatch, tmp_path):
    _register_repo(tmp_path)
    sched = client.app.state.cache_scheduler
    monkeypatch.setattr(sched, "soft_refresh", lambda name: True)
    monkeypatch.setattr(sched, "enqueue_key_refresh", lambda name, key, fn: True)
    body = client.get("/api/candidates").json()
    assert set(body) == {"prs", "issues", "worktrees", "warnings", "updated_at", "stale", "refreshing"}
    assert body["prs"] == [] and body["issues"] == []
    assert body["worktrees"] == []
    assert body["stale"] is True
    assert body["refreshing"] is True


def test_candidates_per_source_endpoints(client, monkeypatch, tmp_path):
    """Per-tab endpoints return their slice from SQLite with freshness metadata."""
    from workagent import store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    repo = _register_repo(tmp_path)
    store.record_link("github:o/r#1",
                      {"pr_url": "https://github.com/o/r/pull/1", "repo": str(repo)})
    sq.set_pr_candidates_cache(db, [
        {"key": "github:o/r#1", "repo": "o/r", "number": 1, "title": "linked", "branch": "feat/1",
         "updated": "2026-09-20T10:00:00Z",
         "url": "https://github.com/o/r/pull/1", "state": "OPEN"},
        {"key": "github:o/r#2", "repo": "o/r", "number": 2, "title": "open", "branch": "feat/2",
         "updated": "2026-09-21T10:00:00Z",
         "url": "https://github.com/o/r/pull/2", "state": "OPEN"},
    ])
    sq.set_issue_cache(db, "jira:mine90", [
        _issue_row(2, "jira:IPG-NEW"),
    ])
    sq.set_issue_cache(db, "github:mine90", [])
    prs = client.get("/api/candidates/prs").json()
    assert set(prs) == {"prs", "warnings", "stale", "updated_at", "refreshing"}
    assert prs["stale"] is False
    assert [p["url"] for p in prs["prs"]] == ["https://github.com/o/r/pull/2"]
    issues = client.get("/api/candidates/issues").json()
    assert set(issues) == {"issues", "warnings", "stale", "updated_at", "refreshing"}
    assert [i["key"] for i in issues["issues"]] == ["jira:IPG-NEW"]
    wts = client.get("/api/candidates/worktrees").json()
    assert set(wts) == {"worktrees", "warnings"}
    assert wts["worktrees"] == []


def test_api_sessions_endpoints_removed(client):
    """Session endpoints are gone (runs own transcripts): no aliases remain."""
    assert client.get("/api/sessions").status_code == 404
    assert client.get("/api/sessions/some-id").status_code == 404
    # No POST route exists; the SPA GET catch-all answers 405 (never 200).
    assert client.post("/api/sessions/some-id/resume").status_code in (404, 405)


def test_mirror_run_finalizes_child_row(client):
    """A headless child's own transcript row is finalized, never duplicated."""
    from workagent import store_sqlite as sq
    from workagent.webapp import _mirror_run
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO trackers (key_ref, vendor, remote_url) VALUES ('t', 'unknown', 't')")
        conn.execute("INSERT INTO repos (key_ref, path, name) VALUES ('r', '/r', 'r')")
        conn.execute("INSERT INTO tracker_repos (tracker_key, repo_key) VALUES ('t', 'r')")
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at)"
                     " VALUES ('k', '/wt', 'b', 'r', '2026-01-01T00:00:00+00:00')")
    transcript = "/s/runs/omp/2026-09-26T00-00-00-000Z-1234.jsonl"
    rid = sq.insert_run(db, "start",
                        ["IPG-1", "--launch", "--yes",
                         "--session-file", transcript],
                        None, worktree_ref="k", harness_name="omp",
                        initiator_command="start", prompt="hello",
                        file_path=transcript, session_type="start",
                        state="running")
    run = Run(id="abc123", command="start", args=["IPG-1"], target="start",
              argv=["/py", "-m", "workagent", "start", "IPG-1", "--launch", "--yes",
                    "--session-file", transcript],
              session_file=transcript)
    run.append("hello log\n")
    run.exit_code = 0
    _mirror_run(run)
    assert len(sq.list_runs(db, include_deleted_worktrees=True)) == 1
    row = sq.get_run(db, rid)
    assert row["command"] == "start" and row["exit_code"] == 0
    assert row["state"] == "finished"
    assert "hello log" in (row.get("output") or "")


def test_mirror_run_closes_stuck_child_row(client):
    """A child that died before closing its row is finished as failed."""
    from workagent import store_sqlite as sq
    from workagent.webapp import _mirror_run
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO trackers (key_ref, vendor, remote_url) VALUES ('t', 'unknown', 't')")
        conn.execute("INSERT INTO repos (key_ref, path, name) VALUES ('r', '/r', 'r')")
        conn.execute("INSERT INTO tracker_repos (tracker_key, repo_key) VALUES ('t', 'r')")
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at)"
                     " VALUES ('k', '/wt', 'b', 'r', '2026-01-01T00:00:00+00:00')")
    transcript = "/s/runs/omp/2026-09-26T06-00-16-776Z-8628.jsonl"
    rid = sq.insert_run(db, "review",
                        ["MR-38", "--launch", "--yes",
                         "--session-file", transcript],
                        None, worktree_ref="k", file_path=transcript,
                        session_type="review", state="running")
    run = Run(id="deadbeef", command="review", args=["MR-38"], target="review",
              argv=["/py", "-m", "workagent", "review", "MR-38", "--launch", "--yes",
                    "--session-file", transcript],
              session_file=transcript)
    run.exit_code = 129
    _mirror_run(run)
    row = sq.get_run(db, rid)
    assert row["state"] == "failed" and row["exit_code"] == 129
    assert len(sq.list_runs(db, include_deleted_worktrees=True)) == 1


def test_mirror_run_skips_without_session(client):
    from workagent.webapp import _mirror_run
    run = Run(id="abc123", command="cleanup", args=["IPG-1", "--dry-run"],
              target="cleanup:IPG-1")
    run.exit_code = 0
    _mirror_run(run)  # no session_file → no-op, never raises


def test_api_repos_includes_tracker(client, monkeypatch):
    import workagent.store as store
    cfg = store.load_config()
    cfg["repos"] = {"p": {"path": "/tmp/proj"}}
    cfg["trackers"] = {"jira:IPG": {"repos": ["/tmp/proj"]}}
    store.save_config(cfg)
    r = client.get("/api/repos")
    assert r.status_code == 200
    assert r.json()[0]["tracker"] == "jira:IPG"


def test_run_tracker_add_requires_remote_url(client, tmp_path, monkeypatch):
    """tracker add via /api/runs is rejected without --remote-url (400)."""
    r = client.post("/api/runs", json={"command": "tracker", "args": ["add", "jira:IPG"]})
    assert r.status_code == 400, r.text
    assert "--remote-url" in r.json()["error"]["message"]


def test_api_trackers_lists_rows(client, tmp_path, monkeypatch):
    """GET /api/trackers returns key/vendor/remote_url + repo counts."""
    from workagent import store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    sq.upsert_tracker(db, "jira:IPG", vendor="jira", remote_url="https://jira/browse/IPG")
    sq.add_tracker_repo(db, "jira:IPG", "/r")
    r = client.get("/api/trackers")
    assert r.status_code == 200, r.text
    assert r.json() == {"trackers": [{"key": "jira:IPG", "vendor": "jira",
                                       "remote_url": "https://jira/browse/IPG",
                                       "fetch_enabled": 1, "is_enabled": 1, "repos": 1}]}


def test_api_repos_includes_trackers_array(client, tmp_path, monkeypatch):
    """GET /api/repos carries the joined trackers array + first-tracker compat."""
    from workagent import store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    sq.ensure_tracker(db, "jira:IPG")
    sq.ensure_tracker(db, "github:o/r")
    sq.register_repo_row(db, "p", "/tmp/proj", "jira:IPG")
    sq.add_tracker_repo(db, "github:o/r", "/tmp/proj")
    r = client.get("/api/repos")
    assert r.status_code == 200, r.text
    row = r.json()[0]
    assert row["trackers"] == ["github:o/r", "jira:IPG"]
    assert row["tracker"] == "github:o/r"


def test_resume_run_needs_session(client):
    run = client.app.state.registry.create("register", ["/tmp/x"],
                                           "register:/tmp/x")
    r = client.post(f"/api/runs/{run.id}/resume")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "no_session"


def test_resume_run_opens_terminal(client, monkeypatch, tmp_path):
    session = tmp_path / "s.jsonl"
    session.write_text("{}\n")
    opened: dict = {}
    monkeypatch.setattr("workagent.webapp._open_terminal",
                        lambda wt, sf, env=None: opened.update(wt=wt, sf=sf))
    run = client.app.state.registry.create("review", ["o/r#1"],
                                           "review:o/r#1")
    run.session_file = str(session)
    run.worktree = "/tmp/wt"
    r = client.post(f"/api/runs/{run.id}/resume")
    assert r.status_code == 200, r.text
    assert opened == {"wt": "/tmp/wt", "sf": str(session)}

def test_start_terminal_runs_harness_command(client, monkeypatch):
    from workagent import web_runs as _wr
    assert _wr._extract_harness_command([]) == ""
    assert _wr._extract_harness_command(["working...", "harness command: cd /wt && omp 'a",
                                         "b'", "later"]) == "cd /wt && omp 'a\nb'"
    opened: dict = {}
    monkeypatch.setattr("workagent.webapp._open_terminal_command",
                        lambda cmd, cwd="": opened.update(cmd=cmd, cwd=cwd))
    run = client.app.state.registry.create("start", ["IPG-1"], "start:IPG-1")
    run.append("harness command: cd /wt && omp 'hello'\n")
    r = client.post(f"/api/runs/{run.id}/start-terminal")
    assert r.status_code == 200, r.text
    assert opened["cmd"].startswith("source ") and opened["cmd"].endswith("cd /wt && omp 'hello'")
    assert opened["cwd"] == ""


def test_start_terminal_missing_command_is_404(client):
    run = client.app.state.registry.create("start", ["IPG-2"], "start:IPG-2")
    run.append("working...\n")
    r = client.post(f"/api/runs/{run.id}/start-terminal")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "no_harness_command"


class _FakeProc:
    """Stand-in Popen for spawn_in_terminal: caller only reads `.pid`."""

    pid = 1


def test_open_terminal_prefers_debian_alternative(monkeypatch, tmp_path):
    """Ubuntu boxes expose ptyxis/x-terminal-emulator, not gnome-terminal —
    the picker must find them instead of raising no_terminal."""
    import os
    from workagent import web_runs as _wr
    session = tmp_path / "s.jsonl"
    session.write_text('{"type":"session"}\n')
    monkeypatch.setattr(os, "environ", {"DISPLAY": ":0", "PATH": os.environ.get("PATH", "")})
    monkeypatch.setattr("shutil.which",
                        lambda t: f"/usr/bin/{t}" if t == "x-terminal-emulator" else None)
    got: dict = {}
    monkeypatch.setattr("subprocess.Popen",
                        lambda argv, **kw: (got.setdefault("argv", argv), _FakeProc())[1])
    _wr._open_terminal("/wt", str(session))
    assert got["argv"][0] == "x-terminal-emulator"


def test_open_terminal_supports_ptyxis_and_kitty(monkeypatch, tmp_path, isolated_config):
    import os
    monkeypatch.delenv("WORKAGENT_SERVICE", raising=False)
    monkeypatch.delenv("NO_COLOR", raising=False)
    from workagent import web_runs as _wr
    session = tmp_path / "s.jsonl"
    session.write_text('{"type":"session"}\n')
    for term, head in (("ptyxis", ["ptyxis", "-x"]),
                       ("kitty", ["kitty"])):
        monkeypatch.setattr("shutil.which",
                            lambda t, term=term: f"/usr/bin/{t}" if t == term else None)
        got: dict = {}
        monkeypatch.setattr("subprocess.Popen",
                            lambda argv, **kw: (got.setdefault("argv", argv), _FakeProc())[1])
        _wr._open_terminal("/wt", str(session), harness_name="omp")
        assert got["argv"][:len(head)] == head
        assert got["argv"][len(head):len(head) + 2] == ["bash", "-lc"]
        assert got["argv"][len(head) + 2].startswith("source ") and got["argv"][len(head) + 2].endswith(f"cd /wt && omp --approval-mode=yolo --resume {session}"), term


def test_open_terminal_generic_fallback_splits_bash_argv(monkeypatch, tmp_path, isolated_config):
    """Issue #34: generic `-e` fallback must pass bash as argv items —
    a single "bash -lc '…'" string makes the kernel look for that whole
    string as the executable (ENOENT)."""
    import os
    from workagent import web_runs as _wr
    session = tmp_path / "s.jsonl"
    session.write_text('{"type":"session"}\n')
    monkeypatch.setattr(os, "environ", {"DISPLAY": ":0", "PATH": os.environ.get("PATH", ""), "WORKAGENT_CONFIG_DIR": os.environ.get("WORKAGENT_CONFIG_DIR", "")})
    monkeypatch.setattr("shutil.which",
                        lambda t: "/usr/bin/xterm" if t == "xterm" else None)
    got: dict = {}
    monkeypatch.setattr("subprocess.Popen",
                        lambda argv, **kw: (got.setdefault("argv", argv), _FakeProc())[1])
    _wr._open_terminal("/wt", str(session), harness_name="omp")
    assert got["argv"][:4] == ["xterm", "-e", "bash", "-lc"]
    assert got["argv"][4].startswith("source ") and got["argv"][4].endswith(f"cd /wt && omp --approval-mode=yolo --resume {session}")

def test_resume_shell_command_splits_fresh_and_real(tmp_path, isolated_config):
    """omp v18+ rejects --resume on missing/empty transcripts: fresh
    paths route via --session-dir, real ones via --resume.
    agy routes via agy-guard [--conversation <id>].
    """
    from workagent import web_runs as _wr
    missing = str(tmp_path / "2026-10-07T10-06-39-103Z-6317.jsonl")
    assert _wr._resume_shell_command("/wt", missing, harness_name="omp").endswith(
        f"cd /wt && omp --approval-mode=yolo --session-dir {tmp_path}")
    empty = tmp_path / "empty.jsonl"
    empty.touch()
    assert _wr._resume_shell_command("/wt", str(empty), harness_name="omp").endswith(
        f"cd /wt && omp --approval-mode=yolo --session-dir {tmp_path}")
    real = tmp_path / "real.jsonl"
    real.write_text('{"type":"session"}\n')
    assert _wr._resume_shell_command("/wt", str(real), harness_name="omp").endswith(
        f"cd /wt && omp --approval-mode=yolo --resume {real}")

    # agy with default harness (omitted harness_name defaults to agy)
    assert _wr._resume_shell_command("/wt", missing).endswith("cd /wt && agy-guard --dangerously-skip-permissions")
    assert _wr._resume_shell_command("/wt", str(real), metadata={"conversation_id": "c-123"}).endswith(
        "cd /wt && agy-guard --dangerously-skip-permissions --conversation c-123")

def test_specs_mirror_cli_flags():
    """Parity: webapp BOOL_FLAGS/VAL_FLAGS mirror the real Typer CLI (#25 checklist).

    Read-only/local commands (status/cd/doctor/migrate/candidates/serve/
    service/completions) are intentionally not web-exposed.
    """
    import typer.main as _tm

    from workagent import webapp as _w

    def _walk(cmd, path):
        out = {}
        bools, vals = set(), set()
        for p in getattr(cmd, "params", []) or []:
            names = list(getattr(p, "opts", []) or []) + list(getattr(p, "secondary_opts", []) or [])
            if not names:
                continue
            (bools if getattr(p, "is_flag", False) else vals).update(names)
        out[" ".join(path)] = (bools, vals)
        for name, sub in (getattr(cmd, "commands", {}) or {}).items():
            out.update(_walk(sub, path + [name]))
        return out

    inv = _walk(_tm.get_command(cli.app), [])
    skip = {"", "completions", "completions install", "completions show",
            "serve", "doctor", "migrate", "candidates", "status", "cd",
            "watch-and-exec",  # hidden interactive shim, never web-invoked
            "_run-supervised",  # hidden detach shim, never web-invoked
            "_terminal-wrap",  # hidden interactive terminal flow shim, never web-invoked
            "_notify-deliver",  # hidden detach shim for `notify --detach`
            "notify",  # CLI-only worker/manual notification primitive
            "quick-review",  # CLI-only stateless fast review (no Web UI in v1)
            "run", "run watch", "flow watch",  # CLI-only read-only live action observers
            "message adhoc", "message validate",  # hidden deprecated aliases (normalized in web_args)
            "repo", "link", "tracker", "action", "backup"}  # bare groups never invoked; subcommands covered
    for path, (b, v) in sorted(inv.items()):
        if path in skip or path == "service" or path.startswith("service ") or path == "artifact" or path.startswith("artifact ") or path == "pipeline" or path.startswith("pipeline ") or path == "tool-bug" or path.startswith("tool-bug "):
            continue
        assert path in _w.BOOL_FLAGS or path in _w.VAL_FLAGS, f"{path} missing from webapp inventory"
        cb = {x for x in b if x.startswith("-")}
        cv = {x for x in v if x.startswith("-")}
        assert cb == set(_w.BOOL_FLAGS.get(path, ())), f"BOOL drift [{path}]"
        assert cv == set(_w.VAL_FLAGS.get(path, ())), f"VAL drift [{path}]"


def test_list_runs_includes_persisted_db_rows(client):
    """GET /api/runs merges DB runs (post-restart) with live registry runs."""
    import json
    from workagent import store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    wt = "/tmp/wt-persist"
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO repos (key_ref, path, name) VALUES ('r', '/r', 'r')")
        conn.execute(
            "INSERT OR IGNORE INTO worktrees (ref_key, path, branch, repo_key, added_at)"
            " VALUES ('k', ?, 'b', 'r', '2026-01-01T00:00:00+00:00')", (wt,))
    sq.insert_run(db, "review", ["o/r#9"], 0)
    rows = client.get("/api/runs").json()
    assert any(r["id"] == "db-1" and r["command"] == "review"
               and r["state"] == "succeeded" and r["args"] == ["o/r#9"]
               and r["target"] == "review:o/r#9" for r in rows)


def test_get_persisted_run_detail(client):
    """GET /api/runs/db-<id> returns the persisted row with empty lines."""
    from workagent import store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO repos (key_ref, path, name) VALUES ('r', '/r', 'r')")
        conn.execute(
            "INSERT OR IGNORE INTO worktrees (ref_key, path, branch, repo_key, added_at)"
            " VALUES ('k2', '/tmp/wt2', 'b2', 'r', '2026-01-01T00:00:00+00:00')")
    sq.insert_run(db, "sync", ["k2"], 1)
    rid = sq.list_runs(db)[0]["id"]
    detail = client.get(f"/api/runs/db-{rid}").json()
    assert detail["command"] == "sync" and detail["state"] == "failed"
    assert detail["lines"] == []
    assert client.get("/api/runs/db-999999").status_code == 404


def test_persisted_run_reports_transcript_readiness(client, isolated_config):
    """`transcript_ready` gates copy: a --session-dir scope hint is false, a
    real .jsonl is true, and a legacy sessions/ path surfaces its runs/ file."""
    from workagent import store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    hint = isolated_config / "runs" / "omp" / "IPG-7"
    real = isolated_config / "runs" / "omp" / "IPG-7" / "review" / "a.jsonl"
    real.parent.mkdir(parents=True)
    real.write_text("{}\n")
    legacy = isolated_config / "sessions" / "omp" / "IPG-8" / "review" / "b.jsonl"
    moved = isolated_config / "runs" / "omp" / "IPG-8" / "review" / "b.jsonl"
    moved.parent.mkdir(parents=True)
    moved.write_text("{}\n")
    sq.insert_run(db, "start", ["IPG-7"], 0, file_path=str(hint),
                  session_type="start")
    sq.insert_run(db, "review", ["IPG-9"], 0, file_path=str(real),
                  session_type="review")
    sq.insert_run(db, "sync", ["IPG-8"], 0, file_path=str(legacy),
                  session_type="sync")

    rows = {r["session_type"]: r for r in client.get("/api/runs").json()}

    assert rows["start"]["session_file"] == str(hint)
    assert rows["start"]["transcript_ready"] is False
    assert rows["review"]["transcript_ready"] is True
    assert rows["sync"]["session_file"] == str(moved)
    assert rows["sync"]["transcript_ready"] is True


def test_persisted_run_serves_stored_log(client):
    """GET detail + SSE replay the DB-stored log for post-restart runs."""
    from workagent import store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO repos (key_ref, path, name) VALUES ('r', '/r', 'r')")
        conn.execute(
            "INSERT OR IGNORE INTO worktrees (ref_key, path, branch, repo_key, added_at)"
            " VALUES ('k3', '/tmp/wt3', 'b3', 'r', '2026-01-01T00:00:00+00:00')")
    sq.insert_run(db, "sync", ["k3"], 0,
                  output=["line one", "line two"], truncated=False)
    rid = sq.list_runs(db)[0]["id"]
    detail = client.get(f"/api/runs/db-{rid}").json()
    assert [ln["text"] for ln in detail["lines"]] == ["line one", "line two"]
    assert detail["truncated"] is False
    assert detail["last_seq"] == 2
    r = client.get(f"/api/runs/db-{rid}/events")
    assert r.status_code == 200
    assert '"line one"' in r.text and '"succeeded"' in r.text


def test_repos_detect_endpoint(client, tmp_path):
    (tmp_path / "pom.xml").write_text("<project/>")
    r = client.get("/api/repos/detect", params={"path": str(tmp_path)})
    assert r.status_code == 200
    assert r.json() == {
        "pre-release": "mvn clean; rc=0; mvn verify || rc=$?; command -v ft >/dev/null 2>&1 && ft || true; exit $rc",
        "install": None,
        "release": None,
    }
    rel = tmp_path / "release.sh"
    rel.write_text("#!/usr/bin/env bash\nexit 0\n")
    rel.chmod(0o755)
    r2 = client.get("/api/repos/detect", params={"path": str(tmp_path)})
    assert r2.status_code == 200
    assert r2.json()["release"] == "./release.sh"


def test_repos_detect_unknown_path_is_null(client):
    r = client.get("/api/repos/detect", params={"path": "/nonexistent-xyz"})
    assert r.status_code == 200
    assert r.json() == {"pre-release": None, "install": None, "release": None}


def test_actions_list_empty(client, monkeypatch):
    monkeypatch.setattr(store, "list_actions", lambda: [])
    r = client.get("/api/actions")
    assert r.status_code == 200
    assert r.json() == {"actions": []}


def test_actions_detail_and_404(client, monkeypatch):
    row = {"id": 1, "label": "gen_prd", "name": "Gen", "icon": "Zap",
           "prompt": "p", "pre_execution": "", "post_execution": "",
           "default_options": {}, "created_at": "t", "modified_at": "t"}
    monkeypatch.setattr(store, "get_action",
                        lambda label: row if label == "gen_prd" else None)
    r = client.get("/api/actions/gen_prd")
    assert r.status_code == 200
    assert r.json()["label"] == "gen_prd"
    assert client.get("/api/actions/nope").status_code == 404

def test_action_add_needs_no_confirm(client, monkeypatch):
    """action add is a plain row write — no confirm:true needed.

    Regression: the blanket command-level gate rejected
    POST /api/runs {action, [add, ...]} with confirm_required.
    delete/run stay gated (destructive).
    """
    from tests.webapp_helpers import _stub_spawn
    _stub_spawn(monkeypatch)
    r = client.post("/api/runs", json={
        "command": "action",
        "args": ["add", "--name", "Open MR to Develop",
                 "--prompt", "Open a merge request.",
                 "--default-options", '{"run_mode": "headless"}'],
    })
    assert r.status_code == 202, r.text
    r = client.post("/api/runs", json={
        "command": "action",
        "args": ["delete", "open_mr_to_develop", "--yes"],
    })
    assert r.status_code == 400, r.text
    assert r.json()["error"]["code"] == "confirm_required"

def test_adhoc_needs_confirm_and_validates_prompt(client, monkeypatch):
    """adhoc spawns an agent: confirm-gated, prompt-validated, keyed by ref."""
    from tests.webapp_helpers import _stub_spawn
    from workagent import web_args as _w
    _stub_spawn(monkeypatch)
    r = client.post("/api/runs", json={
        "command": "adhoc",
        "args": ["k", "--prompt", "do x", "--yes"],
    })
    assert r.status_code == 400, r.text
    assert r.json()["error"]["code"] == "confirm_required"
    r = client.post("/api/runs", json={
        "command": "adhoc",
        "args": ["k", "--prompt", "do x", "--yes"],
        "confirm": True,
    })
    assert r.status_code == 202, r.text
    assert _w._target_for("adhoc", ["k", "--prompt", "do x"]) == "adhoc:k"


def test_api_messages_roundtrip(client):
    """GET /api/messages lists registered messages; GET /api/messages/{id} shows one."""
    from workagent import store_sqlite as sq
    from workagent import store_messages as sm
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO repos (key_ref, path, name) VALUES ('r1', '/tmp/r1', 'r1')")
    sm.create_message(db, message_id="p1", thread_id="t1", sender_username="u",
                      content="hi", repos=["r1"])
    sm.create_message(db, message_id="p2", thread_id="t2", sender_username="v",
                      content="yo", repos=["r1"])
    r = client.get("/api/messages")
    assert r.status_code == 200, r.text
    msgs = r.json()["messages"]
    assert {m["message_id"] for m in msgs} == {"p1", "p2"}
    full = next(m for m in msgs if m["message_id"] == "p1")
    assert (full["thread_id"], full["app_name"], full["sender_username"],
            full["content"], full["repos"]) == ("t1", "mattermost", "u", "hi", ["r1"])
    assert "added_at" in full
    scoped = client.get("/api/messages?thread=t1")
    assert [m["message_id"] for m in scoped.json()["messages"]] == ["p1"]
    ok = client.get("/api/messages/p1")
    assert ok.status_code == 200, ok.text
    assert ok.json()["message_id"] == "p1"
    miss = client.get("/api/messages/nope")
    assert miss.status_code == 404


def test_api_prodtests_roundtrip(client):
    """GET /api/prodtests lists items; GET /api/prodtests/{ref} shows one (issue #50)."""
    from workagent import store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    sq.upsert_prodtest(db, "IPG-932", status="passed", plan_path="plans/p932.md",
                       worktree_ref="wt-932")
    sq.upsert_prodtest(db, "IPG-933", status="pending")
    r = client.get("/api/prodtests")
    assert r.status_code == 200, r.text
    rows = r.json()["prodtests"]
    assert {p["issue_key"] for p in rows} == {"IPG-932", "IPG-933"}
    full = next(p for p in rows if p["issue_key"] == "IPG-932")
    assert (full["status"], full["plan_path"], full["worktree_ref"]) == ("passed", "plans/p932.md", "wt-932")
    ok = client.get("/api/prodtests/IPG-932")
    assert ok.status_code == 200, ok.text
    assert ok.json()["issue_key"] == "IPG-932"
    miss = client.get("/api/prodtests/nope")
    assert miss.status_code == 404


def test_api_prodtest_releases_roundtrip_and_target_key(client):
    """GET /api/prodtest-releases lists release runs; /{id} returns one; target key scopes by repo."""
    from workagent import store_sqlite as sq
    from workagent import web_args as _wa
    db = sq.db_path()
    sq.init_db(db)
    rid = sq.insert_prodtest_release_run(
        db,
        repo_key="svc",
        release_branch="release",
        release_sha="abcdef1234567890",
        status="passed",
        pipeline_status="success",
        version_gate={"status": "matched"},
        feature_results=[{"issue_key": "FEAT-1", "status": "passed"}],
    )
    r = client.get("/api/prodtest-releases?repo=svc")
    assert r.status_code == 200, r.text
    runs = r.json()["releases"]
    assert len(runs) == 1
    assert runs[0]["id"] == rid
    assert runs[0]["repo_key"] == "svc"

    one = client.get(f"/api/prodtest-releases/{rid}")
    assert one.status_code == 200, one.text
    assert one.json()["status"] == "passed"
    assert client.get("/api/prodtest-releases/999999").status_code == 404

    assert _wa._target_for("prodtest", ["run", "--repo", "svc", "--yes"]) == "prodtest:release:svc"
    assert _wa._target_for("prodtest", ["run", "--repo=svc", "--yes"]) == "prodtest:release:svc"


def test_message_run_passthrough_accepts_subcommand(client, monkeypatch):
    """POST /api/runs message adhoc is accepted (runs keyed message:<ref>)."""
    from tests.webapp_helpers import _stub_spawn
    from workagent import web_args as _wa
    _stub_spawn(monkeypatch)
    r = client.post("/api/runs", json={"command": "message", "confirm": True,
                                       "args": ["custom-prompt", "p1", "--prompt", "hi"]})
    assert r.status_code in (200, 201, 202), r.text
    assert _wa._target_for("message", ["custom-prompt", "p1", "--prompt", "hi"]) == "message:p1"
    assert _wa._target_for("message", ["action", "run", "lbl", "p1"]) == "message:action:p1"
    assert _wa._target_for("message", ["flow", "run", "tmpl", "p1"]) == "message:flow:p1"
    assert _wa._target_for("message", ["action", "run", "a", "p1"]) != \
        _wa._target_for("message", ["action", "run", "a", "p2"])
    assert _wa._needs_confirm("message", ["custom-prompt", "p1"]) is True
    assert _wa._needs_confirm("message", ["verify-jira", "p1"]) is True
    assert _wa._needs_confirm("message", ["draft-reply", "p1"]) is True
    assert _wa._needs_confirm("message", ["action", "run", "lbl", "p1"]) is True
    assert _wa._needs_confirm("message", ["add", "--message-id", "p1"]) is False
    r_vj = client.post("/api/runs", json={"command": "message", "confirm": True,
                                          "args": ["verify-jira", "p1"]})
    assert r_vj.status_code in (200, 201, 202), r_vj.text
    r_dr = client.post("/api/runs", json={"command": "message", "confirm": True,
                                          "args": ["draft-reply", "p1"]})
    assert r_dr.status_code in (200, 201, 202), r_dr.text
    from workagent import web_runs_routes as _wrr
    assert _wrr._message_needs_yes(["draft-reply", "p1"]) is True
    assert _wrr._message_needs_yes(["verify-jira", "p1"]) is True
    assert _wrr._message_needs_yes(["custom-prompt", "p1"]) is True
    bad = client.post("/api/runs", json={"command": "message", "confirm": True,
                                         "args": ["custom-prompt", "p1", "--bogus-flag"]})
    assert bad.status_code == 400, bad.text
    unconfirmed = client.post("/api/runs", json={"command": "message",
                                                 "args": ["remove", "p1", "--yes"]})
    assert unconfirmed.status_code == 400, unconfirmed.text


def test_api_message_detail_ambiguous_is_404(client):
    """Substring matches on two messages resolve ambiguous → 404 (exit 2)."""
    from workagent import store_sqlite as sq
    from workagent import store_messages as sm
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO repos (key_ref, path, name) VALUES ('r1', '/tmp/r1', 'r1')")
    sm.create_message(db, message_id="abc-one", repos=["r1"])
    sm.create_message(db, message_id="abc-two", repos=["r1"])
    assert client.get("/api/messages/abc").status_code == 404


def test_api_worktree_timeline_and_status_fields(client, tmp_path):
    """T09.3: GET /api/worktrees/{ref}/timeline returns checks, threads, events & summary."""
    from workagent import store_sqlite as sq
    from workagent import store_timeline as tl

    db = sq.db_path()
    sq.init_db(db)
    wt_dir = tmp_path / "wt-146"
    wt_dir.mkdir()
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, added_at, payload)"
            " VALUES ('jira:IPG-146', ?, 'feat/146', '2026-01-01', '{}')",
            (str(wt_dir),),
        )
    tl.replace_pr_checks(db, "jira:IPG-146", [
        {"name": "pytest", "commit_sha": "abc", "status": "completed",
         "conclusion": "failure", "url": "https://ci/1", "log_tail": "AssertionError"},
        {"name": "lint", "commit_sha": "abc", "status": "completed",
         "conclusion": "success", "url": "https://ci/2", "log_tail": ""},
    ])
    tl.replace_pr_review_threads(db, "jira:IPG-146", [
        {"thread_id": "t1", "author": "alice", "file": "src/a.py", "line": 42,
         "body": "Handle empty list", "resolved": False, "is_bot": False},
        {"thread_id": "t2", "author": "bot", "file": "", "line": None,
         "body": "# Code Review\nStatus: RESOLVED", "resolved": True, "is_bot": True},
    ])
    tl.append_worktree_event(db, "jira:IPG-146", "ci_failed", "CI failed: pytest", {"failing_checks": ["pytest"]})

    r = client.get("/api/worktrees/jira:IPG-146/timeline")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ref"] == "jira:IPG-146"
    assert len(body["checks"]) == 2
    assert len(body["threads"]) == 2
    assert len(body["events"]) == 1
    assert body["summary"] == {"failing_checks": ["pytest"], "unresolved_threads": 1}

    miss = client.get("/api/worktrees/missing-ref/timeline")
    assert miss.status_code == 404


def test_api_worktree_timeline_fetch_logs_populates_gitlab_and_github(client, tmp_path, monkeypatch):
    """GET /api/worktrees/{ref}/timeline reads strictly from SQLite; ?fetch_logs=true enqueues background refresh."""
    from workagent import refs, store, store_sqlite as sq, store_timeline as tl

    db = sq.db_path()
    sq.init_db(db)
    wt_gl = tmp_path / "wt-gl"
    wt_gh = tmp_path / "wt-gh"
    wt_gl.mkdir()
    wt_gh.mkdir()
    store.record_link("jira:IPG-200", {
        "worktree": str(wt_gl),
        "branch": "feat/gl",
        "repo": str(tmp_path),
        "pr_url": "https://git.jibit.cloud/server/projectx/-/merge_requests/10",
    })
    store.record_link("github:o/r#201", {
        "worktree": str(wt_gh),
        "branch": "feat/gh",
        "repo": str(tmp_path),
        "pr_url": "https://github.com/o/r/pull/201",
    })
    tl.replace_pr_checks(db, "jira:IPG-200", [
        {"name": "test", "commit_sha": "aaa", "status": "failed", "conclusion": "failure",
         "url": "https://git.jibit.cloud/server/projectx/-/jobs/194493",
         "log_tail": "\n".join(f"gl-line-{i}" for i in range(11, 61))},
    ])
    tl.replace_pr_checks(db, "github:o/r#201", [
        {"name": "pytest", "commit_sha": "bbb", "status": "completed", "conclusion": "failure",
         "url": "https://github.com/o/r/actions/runs/500/job/600",
         "log_tail": "\n".join(f"gh-line-{i}" for i in range(11, 61))},
    ])

    called = []
    monkeypatch.setattr(refs, "run_cmd", lambda *a, **k: called.append(a))
    enqueued = []
    sched = client.app.state.cache_scheduler
    monkeypatch.setattr(sched, "enqueue_key_refresh", lambda name, key, fn: enqueued.append((name, key)) or True)

    r_gl = client.get("/api/worktrees/jira:IPG-200/timeline?fetch_logs=true")
    assert r_gl.status_code == 200, r_gl.text
    assert r_gl.json()["refreshing"] is True
    gl_tail = r_gl.json()["checks"][0]["log_tail"]
    assert len(gl_tail.splitlines()) == 50
    assert gl_tail.splitlines()[0] == "gl-line-11"
    assert gl_tail.splitlines()[-1] == "gl-line-60"
    assert ("pr_checks", "jira:IPG-200") in enqueued

    r_gh = client.get("/api/worktrees/github:o%2Fr%23201/timeline?fetch_logs=true")
    assert r_gh.status_code == 200, r_gh.text
    assert r_gh.json()["refreshing"] is True
    gh_tail = r_gh.json()["checks"][0]["log_tail"]
    assert len(gh_tail.splitlines()) == 50
    assert ("pr_checks", "github:o/r#201") in enqueued
    assert called == []


def test_api_worktree_timeline_fetch_logs_ghes_and_persistence_fallback(
    client, tmp_path, monkeypatch
):
    """GET /api/worktrees/{ref}/timeline never blocks on external CLIs even with ?fetch_logs=true."""
    from workagent import refs, store, store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    wt_ghes = tmp_path / "wt-ghes"
    wt_ghes.mkdir()
    store.record_link("github:org/repo#12", {
        "worktree": str(wt_ghes),
        "branch": "feat/ghes",
        "repo": str(tmp_path),
        "pr_url": "https://ghe.example.com/org/repo/pull/12",
    })

    called = []
    monkeypatch.setattr(refs, "fetch_ci_details", lambda *a, **k: called.append(a))
    monkeypatch.setattr(refs, "run_cmd", lambda *a, **k: called.append(a))
    enqueued = []
    sched = client.app.state.cache_scheduler
    monkeypatch.setattr(sched, "enqueue_key_refresh", lambda name, key, fn: enqueued.append((name, key)) or True)

    r = client.get("/api/worktrees/github:org%2Frepo%2312/timeline?fetch_logs=true")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["checks"] == []
    assert body["refreshing"] is True
    assert ("pr_checks", "github:org/repo#12") in enqueued
    assert called == []


def test_api_prodtest_plan_endpoint(client, tmp_path):
    """GET /api/prodtests/{issue_key}/plan returns raw YAML + parsed cases/metadata."""
    from workagent import store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    plan = tmp_path / "IPG-77.yaml"
    plan.write_text(
        "issue: IPG-77\nrevision: 3\nrisk: high\nsummary: Smoke check\n"
        "cases:\n  - id: C1\n    title: Login works\n    kind: smoke\n",
        encoding="utf-8",
    )
    sq.upsert_prodtest(db, "IPG-77", status="pending", plan_path=str(plan), plan_revision=3, plan_risk="high")

    r = client.get("/api/prodtests/IPG-77/plan")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["issue_key"] == "IPG-77"
    assert body["plan_revision"] == 3
    assert body["plan_risk"] == "high"
    assert "Login works" in body["yaml"]
    assert len(body["cases"]) == 1
    assert body["cases"][0]["id"] == "C1"

    assert client.get("/api/prodtests/UNKNOWN-1/plan").status_code == 404


def test_api_prodtest_plan_resolves_worktree_and_slash_refs(client, tmp_path):
    """GET /api/prodtests/{issue_key:path}/plan resolves empty plan_path from worktree and accepts slash refs."""
    from workagent import store, store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    wt = tmp_path / "wt-gh"
    plan = wt / ".workagent" / "prodtest" / "plans" / "github-org-repo-12.yaml"
    plan.parent.mkdir(parents=True)
    plan.write_text(
        "issue: 'github:org/repo#12'\nrevision: 1\nrisk:\n  level: low\nsummary: Slash ref plan\ncases: []\n",
        encoding="utf-8",
    )
    store.record_link(
        "github:org/repo#12",
        {
            "worktree": str(wt),
            "branch": "feat/12",
            "repo": str(tmp_path / "repo"),
        },
    )
    sq.upsert_prodtest(db, "github:org/repo#12", status="pending_prodtest", plan_path="")

    r = client.get("/api/prodtests/github:org/repo%2312/plan")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["issue_key"] == "github:org/repo#12"
    assert body["plan_risk"] == "low"
    assert body["summary"] == "Slash ref plan"


def test_api_runs_hides_deleted_by_default_and_shows_when_filtered_by_worktree(client):
    from workagent import store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO repos (key_ref, path, name) VALUES ('r1', '/tmp/r1', 'r1')"
        )
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, deleted_at) "
            "VALUES ('wt-live', '/tmp/wt-live', 'feat/live', 'r1', '2026-12-17T00:00:00Z', ''),"
            "       ('wt-del', '/tmp/wt-del', 'feat/del', 'r1', '2026-12-17T00:00:00Z', '2026-12-17T01:00:00Z')"
        )
    live_rid = sq.insert_run(db, "start", ["wt-live"], 0, worktree_ref="wt-live")
    del_rid = sq.insert_run(db, "start", ["wt-del"], 0, worktree_ref="wt-del")

    unfiltered = client.get("/api/runs").json()
    ids_unfiltered = {r["id"] for r in unfiltered}
    assert f"db-{live_rid}" in ids_unfiltered
    assert f"db-{del_rid}" not in ids_unfiltered

    filtered = client.get("/api/runs?worktree=wt-del").json()
    ids_filtered = {r["id"] for r in filtered}
    assert ids_filtered == {f"db-{del_rid}"}
    assert filtered[0]["worktree_ref"] == "wt-del"


def test_api_flows_shows_deleted_worktree_when_filtered(client):
    from workagent import store, store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO repos (key_ref, path, name) VALUES ('r1', '/tmp/r1', 'r1')"
        )
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, deleted_at) "
            "VALUES ('wt-del', '/tmp/wt-del', 'feat/del', 'r1', '2026-12-17T00:00:00Z', '2026-12-17T01:00:00Z')"
        )
    fl = store.create_flow(template_label="t1", worktree_ref="wt-del")

    unfiltered = client.get("/api/flows").json()["flows"]
    assert all(f["id"] != fl["id"] for f in unfiltered)

    filtered = client.get("/api/flows?worktree=wt-del").json()["flows"]
    assert [f["id"] for f in filtered] == [fl["id"]]


def test_web_args_validate_flow_run_recovery_flags():
    import pytest
    from workagent.web_args import ApiError, _validate_args

    with pytest.raises(ApiError) as e1:
        _validate_args("flow", ["run", "tpl", "ref", "--prompt", "hi"])
    assert e1.value.status == 400 and "--resume" in e1.value.message

    with pytest.raises(ApiError) as e2:
        _validate_args("flow", ["run", "tpl", "ref", "--fresh-retry"])
    assert e2.value.status == 400 and "--resume" in e2.value.message

    with pytest.raises(ApiError) as e3:
        _validate_args("flow", ["run", "--resume", "5", "--prompt", "hi", "--fresh-retry"])
    assert e3.value.status == 400 and "--fresh-retry" in e3.value.message

    _validate_args("flow", ["run", "--resume", "5", "--prompt", "hi"])
    _validate_args("flow", ["run", "--resume", "5", "--fresh-retry"])
