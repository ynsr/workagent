"""Webapp run-args tests: argv building, session-file injection, arg validation (split from test_webapp.py)."""

from __future__ import annotations

import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from workagent import cli, refs, store, trackers
from workagent.errors import HarnessError
from workagent.webapp import (
    VAL_FLAGS,
    Registry,
    Run,
    _build_argv,
    _target_for,
    _validate_args,
    create_app,
)
from tests.webapp_helpers import (
    FAKE_SCRIPTS,
    _stub_spawn,
    _wait_state,
    client,
)

def _seed_worktree(db, *refs: str) -> None:
    """v26 FK: every non-null runs.worktree_ref needs a worktrees row."""
    from workagent import store_sqlite as sq
    with sq.connect(db) as conn:
        for ref in refs:
            conn.execute(
                "INSERT OR IGNORE INTO worktrees"
                " (ref_key, path, branch, added_at, payload)"
                " VALUES (?, ?, 'b', '2026-01-01', '{}')",
                (ref, f"/tmp/wt/{ref}"))

def test_start_accepts_and_forwards_launch(client, monkeypatch):
    """`start --launch` passes validation and reaches the child argv."""
    _stub_spawn(monkeypatch)
    r = client.post("/api/runs", json={
        "command": "start", "args": ["IPG-1", "--no-tty", "--launch"],
        "confirm": True,
    })
    assert r.status_code == 202, r.text
    rid = r.json()["run_id"]
    run = client.app.state.registry.get(rid)
    assert "--launch" in run.argv and "--yes" in run.argv  # server appends --yes
    assert "--session-file" in run.argv and run.session_file.endswith(".jsonl")
    _wait_state(client, rid, {"succeeded"})


def test_start_accepts_and_forwards_plan(client, monkeypatch):
    """Issue #88: `start --plan` passes validation and reaches the child argv."""
    _stub_spawn(monkeypatch)
    r = client.post("/api/runs", json={
        "command": "start", "args": ["IPG-88", "--plan", "--dry-run"],
        "confirm": True,
    })
    assert r.status_code == 202, r.text
    rid = r.json()["run_id"]
    run = client.app.state.registry.get(rid)
    assert "--plan" in run.argv
    _wait_state(client, rid, {"succeeded"})


def test_start_accepts_repeated_related_repo(client, monkeypatch):
    """`start --related-repo a --related-repo b` passes validation, reaches argv."""
    _stub_spawn(monkeypatch)
    r = client.post("/api/runs", json={
        "command": "start",
        "args": ["IPG-1", "--repo", "main", "--related-repo", "a",
                 "--related-repo", "b", "--dry-run"],
        "confirm": True,
    })
    assert r.status_code == 202, r.text
    run = client.app.state.registry.get(r.json()["run_id"])
    assert run.argv.count("--related-repo") == 2
    assert "--related-repo=a" not in run.argv  # separate argv tokens
    _wait_state(client, r.json()["run_id"], {"succeeded"})



def test_review_accepts_launch_shorthand_L(client, monkeypatch):
    """-L (CLI shorthand) passes web validation like --launch."""
    _stub_spawn(monkeypatch)
    r = client.post("/api/runs", json={
        "command": "review", "args": ["o/r#33", "-L", "--dry-run"],
    })
    assert r.status_code == 202, r.text


def test_start_rejects_stale_no_harness_alias(client):
    """Old `--no-harness`/`-N` are rejected with a bad_arg hint (renamed to --launch)."""
    r = client.post("/api/runs", json={
        "command": "start", "args": ["IPG-1", "--no-tty", "--no-harness"],
        "confirm": True,
    })
    assert r.status_code == 400, r.text
    body = r.json()["error"]
    assert body["code"] == "bad_arg" and "--launch" in body["message"]


def test_validate_args_overlay_buttons_allows_leading_dash_and_reset():
    _validate_args("repo", ["update", "proj", "--overlay-buttons", "-adhoc"])
    _validate_args("repo", ["update", "proj", "--overlay-buttons", ""])
    argv = _build_argv("repo", ["update", "proj", "--overlay-buttons", "-adhoc"])
    assert "--overlay-buttons=-adhoc" in argv
    argv = _build_argv("repo", ["update", "proj", "--overlay-buttons", ""])
    assert "--overlay-buttons=" in argv


def test_webapp_review_all_flags_rejected_and_single_target():
    from workagent.web_args import ApiError
    for bad in (["--all"], ["--sequential"], ["--fix"], ["--force-all"]):
        with pytest.raises(ApiError):
            _validate_args("review", bad)
    _validate_args("review", ["o/r#33", "--fix-comments"])
    assert _target_for("review", ["o/r#33"]) == "review:o/r#33"


def test_webapp_open_allowed_and_target():
    _validate_args("open", ["jira:X-1"])
    assert _target_for("open", ["jira:X-1"]) == "open:jira:X-1"


def test_webapp_cleanup_merged_target():
    assert _target_for("cleanup", ["--merged"]) == "cleanup:all"
    assert _target_for("cleanup", ["IPG-1"]) == "cleanup:IPG-1"


def test_api_default_repo_prefers_linked_worktree(client, tmp_path, monkeypatch):
    """Issue #26: /api/default-repo returns the linked-worktree repo, else single-linked."""
    from workagent import repos, trackers, store
    linked = tmp_path / "proj"
    linked.mkdir()
    trackers.check_or_record("jira:IPG", str(linked), persist=True)
    wt = tmp_path / "wt"
    wt.mkdir()
    store.record_link("jira:IPG-1", {"worktree": str(wt), "branch": "b",
                                     "repo": str(linked)})
    r = client.get("/api/default-repo", params={"ref": "IPG-1"})
    assert r.status_code == 200, r.text
    assert r.json() == {"ref": "IPG-1", "repo": str(linked), "repos": [str(linked)]}
    assert client.get("/api/default-repo", params={"ref": "IPG-99"}).json() == {"ref": "IPG-99", "repo": str(linked), "repos": [str(linked)]}


def test_mirror_run_stamps_fix_metadata(client):
    """Exit-0 continue run stamps fixed_at + run id on the review run."""
    from workagent import store_sqlite as sq
    from workagent import web_runs as _wr
    db = sq.db_path()
    sq.init_db(db)
    _seed_worktree(db, "k")
    review_id = sq.insert_run(db, "review", ["k"], 0, worktree_ref="k",
                              harness_name="omp", initiator_command="review",
                              prompt="p", file_path="/s/rev-1.jsonl",
                              session_type="review", state="finished")
    run = client.app.state.registry.create("review", ["k", "--fix-comments", "--use-review-session"], "review:k")
    run.session_file = "/s/rev-1.jsonl"
    run.argv = ["python", "-m", "workagent", "review", "k", "--fix-comments",
                "--use-review-session", "--launch", "--session-file", "/s/rev-1.jsonl"]
    run.exit_code = 0
    _wr._mirror_run(run)
    md = sq.get_run(db, review_id)["metadata"]
    assert md["review_comments_fixed_at"]
    assert md["fixed_by_run_id"] == run.id


def test_mirror_run_failure_leaves_fix_metadata(client):
    """Non-zero continue run leaves prior fix metadata untouched."""
    from workagent import store_sqlite as sq
    from workagent import web_runs as _wr
    db = sq.db_path()
    sq.init_db(db)
    _seed_worktree(db, "k2")
    review_id = sq.insert_run(db, "review", ["k2"], 0, worktree_ref="k2",
                              harness_name="omp", initiator_command="review",
                              prompt="p", file_path="/s/rev-9.jsonl",
                              session_type="review", state="finished",
                              metadata={"review_comments_fixed_at": "old",
                                        "fixed_by_run_id": "old-run"})
    run = client.app.state.registry.create("review", ["k2", "--fix-comments", "--use-review-session"], "review:k2")
    run.session_file = "/s/rev-9.jsonl"
    run.argv = ["python", "-m", "workagent", "review", "k2", "--fix-comments",
                "--use-review-session", "--launch", "--session-file", "/s/rev-9.jsonl"]
    run.exit_code = 1
    _wr._mirror_run(run)
    md = sq.get_run(db, review_id)["metadata"]
    assert md == {"review_comments_fixed_at": "old", "fixed_by_run_id": "old-run"}


def test_api_review_session_returns_latest(client):
    """GET /api/review-session serves the latest review run (run id + path)."""
    from workagent import store_sqlite as sq
    from workagent import store as _store
    db = sq.db_path()
    sq.init_db(db)
    wt = "/tmp/wrs2"
    _store.record_link("rk2", {"worktree": wt, "branch": "branch-rk2", "repo": "/tmp/r"})
    rid = sq.insert_run(db, "review", ["rk2"], 0, worktree_ref="rk2",
                        file_path="/s/rev-2.jsonl", session_type="review",
                        state="finished")
    r = client.get("/api/review-session", params={"ref": "rk2"})
    assert r.status_code == 200, r.text
    assert r.json() == {"ref": "rk2", "run_id": rid, "file_path": "/s/rev-2.jsonl"}
    assert "session_id" not in r.json()  # renaming decision: no shim


def test_run_summaries_carry_session_type(client, monkeypatch):
    """Both run summaries expose session_type for the Runs transcript label.

    A fix-comments launch persists command='review' with the flags dropped, so
    the stored type is the only thing that distinguishes it from the review it
    fixes; the UI reads it instead of re-deriving the type from the command.
    The live run's type must come from the spawn-time precreate row (a
    hand-assigned field would hide a broken wiring).
    """
    from workagent import store_sqlite as sq, web_runs as _wr

    def fake_spawn(run, registry):
        _wr._precreate_run_row(run)
        with run.lock:
            run.exit_code = 0
            run.state = "succeeded"
        registry.release_target(run)

    monkeypatch.setattr("workagent.webapp._spawn", fake_spawn)
    db = sq.db_path()
    sq.init_db(db)
    _seed_worktree(db, "rk3")
    rid = sq.insert_run(db, "review", ["rk3"], 0, worktree_ref="rk3",
                        harness_name="omp", initiator_command="review",
                        prompt="p", file_path="/s/rev-3.jsonl",
                        session_type="fix_comments", state="finished")
    r = client.post("/api/runs", json={"command": "review",
                                       "args": ["rk3", "--no-tty", "--fix-comments"],
                                       "confirm": True})
    assert r.status_code == 202, r.text
    live_id = r.json()["run_id"]
    rows = {str(row["id"]): row for row in client.get("/api/runs").json()}
    assert rows[f"db-{rid}"]["session_type"] == "fix_comments"
    assert rows[live_id]["session_type"] == "fix_comments"


def test_persisted_pause_row_is_needs_input(client):
    """A stored flow pause (exit 2) serializes needs_input even when the
    mirror already finished the row as 'failed'.

    The live summary derives needs_input from exit 2; the persisted one used
    to say failed, so a reload flipped a paused flow step to a failure. A
    stored terminal state wins only when the exit code never landed.
    """
    from workagent import store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    _seed_worktree(db, "rk-pause")
    paused = sq.insert_run(db, "flow step review", ["review", "rk-pause"], 2,
                           worktree_ref="rk-pause", session_type="flow",
                           state="finished", output=["paused: answer the question"])
    finished = sq.insert_run(db, "start", ["rk-pause"], 0, worktree_ref="rk-pause",
                             session_type="start", state="finished")
    failed = sq.insert_run(db, "start", ["rk-pause"], None, worktree_ref="rk-pause",
                           session_type="start", state="failed")
    failed_exit2 = sq.insert_run(db, "flow step review", ["review", "rk-pause"], 2,
                                 worktree_ref="rk-pause", session_type="flow",
                                 state="failed", output=["review log"])
    rows = {str(row["id"]): row for row in client.get("/api/runs").json()}
    assert rows[f"db-{paused}"]["state"] == "needs_input"
    assert rows[f"db-{finished}"]["state"] == "succeeded"
    assert rows[f"db-{failed}"]["state"] == "failed"
    # _mirror_run finishes every nonzero run as 'failed'; exit 2 still wins.
    assert rows[f"db-{failed_exit2}"]["state"] == "needs_input"


def test_review_fix_comments_defaults_to_fresh_session(client, monkeypatch):
    """Fix runs default to a fresh minted path (linked back via metadata).

    Only --use-review-session reuses the latest review transcript.
    """
    from workagent import store_sqlite as sq
    from workagent import store as _store
    db = sq.db_path()
    sq.init_db(db)
    _store.record_link("rk-fix", {"worktree": "/tmp/w-fix", "branch": "b-fix",
                                  "repo": "/tmp/r"})
    sq.insert_run(db, "review", ["rk-fix"], 0, worktree_ref="rk-fix",
                  harness_name="omp", initiator_command="review", prompt="p",
                  file_path="/s/review-old.jsonl", session_type="review",
                  state="finished")
    seen: dict = {}

    def fake_spawn(run, registry):
        seen["argv"] = run.argv
        seen["session_file"] = run.session_file
        with run.lock:
            run.exit_code = 0
            run.state = "succeeded"
        registry.release_target(run)

    monkeypatch.setattr("workagent.webapp._spawn", fake_spawn)
    r = client.post("/api/runs", json={"command": "review",
                                       "args": ["rk-fix", "--no-tty", "--fix-comments"],
                                       "confirm": True})
    assert r.status_code == 202, r.text
    assert seen["session_file"] != "/s/review-old.jsonl"
    assert seen["session_file"].endswith(".jsonl")
    idx = seen["argv"].index("--session-file")
    assert seen["argv"][idx + 1] == seen["session_file"]


def test_review_fix_comments_use_review_session_reuses_transcript(client, monkeypatch):
    """--use-review-session reuses the latest review transcript."""
    from workagent import store_sqlite as sq
    from workagent import store as _store
    db = sq.db_path()
    sq.init_db(db)
    _store.record_link("rk-fresh", {"worktree": "/tmp/w-fresh", "branch": "b-fresh",
                                    "repo": "/tmp/r"})
    sq.insert_run(db, "review", ["rk-fresh"], 0, worktree_ref="rk-fresh",
                  harness_name="omp", initiator_command="review", prompt="p",
                  file_path="/s/review-prev.jsonl", session_type="review",
                  state="finished")
    seen: dict = {}

    def fake_spawn(run, registry):
        seen["argv"] = run.argv
        seen["session_file"] = run.session_file
        with run.lock:
            run.exit_code = 0
            run.state = "succeeded"
        registry.release_target(run)

    monkeypatch.setattr("workagent.webapp._spawn", fake_spawn)
    r = client.post("/api/runs", json={"command": "review",
                                       "args": ["rk-fresh", "--no-tty", "--fix-comments",
                                                "--use-review-session"],
                                       "confirm": True})
    assert r.status_code == 202, r.text
    assert seen["session_file"] == "/s/review-prev.jsonl"



def test_fix_continue_keeps_legacy_row_path_and_stamps(client, monkeypatch, isolated_config):
    """A restored row still naming sessions/… is handed to the child verbatim.

    Resolving it server-side to the runs/… sibling made the precreated fix
    row the ONLY row on that path, so _review_run_row() found the fix row
    (session_type fix_comments) as the chain head and the fixed_at stamp was
    silently skipped. The child re-resolves legacy paths itself.
    """
    from pathlib import Path
    from workagent import store_sqlite as sq
    from workagent import store as _store
    from workagent import web_runs as _wr
    db = sq.db_path()
    sq.init_db(db)
    _store.record_link("rk-legacy", {"worktree": "/tmp/w-legacy",
                                     "branch": "b-legacy", "repo": "/tmp/r"})
    rel = Path("omp") / "feat" / "b" / "review" / "rev-legacy.jsonl"
    stored = isolated_config / "sessions" / rel  # never minted at this path
    moved = isolated_config / "runs" / rel       # the transcript actually lives here
    moved.parent.mkdir(parents=True)
    moved.write_text('{"type":"session"}\n')
    review_id = sq.insert_run(db, "review", ["rk-legacy"], 0,
                              worktree_ref="rk-legacy", harness_name="omp",
                              initiator_command="review", prompt="p",
                              file_path=str(stored), session_type="review",
                              state="finished")
    seen: dict = {}

    def fake_spawn(run, registry):
        _wr._precreate_run_row(run)
        seen["session_file"] = run.session_file
        with run.lock:
            run.exit_code = 0
            run.state = "succeeded"
        registry.release_target(run)
        _wr._mirror_run(run)

    monkeypatch.setattr("workagent.webapp._spawn", fake_spawn)
    r = client.post("/api/runs", json={
        "command": "review",
        "args": ["rk-legacy", "--no-tty", "--fix-comments", "--use-review-session"],
        "confirm": True})
    assert r.status_code == 202, r.text
    assert seen["session_file"] == str(stored)  # verbatim, not runs/…
    meta = sq.get_run(db, review_id)["metadata"]
    assert meta["fixed_by_run_id"] == r.json()["run_id"]
    assert meta["review_comments_fixed_at"]


def test_register_run_key_unique_per_path(client):
    r1 = client.post("/api/runs", json={"command": "register",
                                        "args": ["/tmp/wt-a"]})
    r2 = client.post("/api/runs", json={"command": "register",
                                        "args": ["/tmp/wt-b"]})
    assert r1.status_code == 202, r1.text
    assert r2.status_code == 202, r2.text
    assert r1.json()["run_id"] != r2.json()["run_id"]


def test_start_run_injects_session_file(client, monkeypatch):
    seen: dict = {}

    def fake_spawn(run, registry):
        seen["argv"] = run.argv
        seen["session_file"] = run.session_file
        with run.lock:
            run.exit_code = 0
            run.state = "succeeded"
        registry.release_target(run)

    monkeypatch.setattr("workagent.webapp._spawn", fake_spawn)
    r = client.post("/api/runs", json={"command": "start",
                                       "args": ["IPG-1"],
                                       "confirm": True})
    assert r.status_code == 202, r.text
    assert seen["session_file"].endswith(".jsonl")
    assert "--session-file" in seen["argv"]
    detail = client.get(f"/api/runs/{r.json()['run_id']}").json()
    assert detail["session_file"] == seen["session_file"]


def test_sync_explicit_session_file_recorded(client, monkeypatch):
    seen: dict = {}

    def fake_spawn(run, registry):
        seen["argv"] = run.argv
        with run.lock:
            run.exit_code = 0
            run.state = "succeeded"
        registry.release_target(run)

    monkeypatch.setattr("workagent.webapp._spawn", fake_spawn)
    body = {"command": "sync", "args": ["k", "--session-file", "/tmp/s.jsonl"],
            "confirm": True}
    r = client.post("/api/runs", json=body)
    assert r.status_code == 202, r.text
    assert seen["argv"].count("--session-file") == 1
    detail = client.get(f"/api/runs/{r.json()['run_id']}").json()
    assert detail["session_file"] == "/tmp/s.jsonl"


def test_all_runs_rejected(client):
    """Removed bulk --all flags are rejected by /api/runs."""
    for command, args in (
        ("review", ["--all"]),
        ("sync", ["--all"]),
        ("prodtest", ["run", "--all"]),
    ):
        r = client.post("/api/runs", json={"command": command,
                                           "args": args,
                                           "confirm": True})
        assert r.status_code == 400, r.text
        assert r.json()["error"]["code"] == "bad_arg"


def test_review_force_all_rejected():
    """--force-all was removed alongside review --all."""
    from workagent import webapp as _w2
    from workagent.web_args import ApiError
    from workagent.webapp import _validate_args
    with pytest.raises(ApiError):
        _validate_args("review", ["--force-all"])
    for cmd in ("start", "review", "cleanup", "sync", "open", "register", "repo", "link", "tracker"):
        assert cmd in _w2.SPECS, f"SPECS missing {cmd}"


def test_start_review_multi_repo_requires_explicit_repo(client, tmp_path, monkeypatch):
    """Issue #29: ambiguous tracker + no --repo → 400 repo_ambiguous (not a run)."""
    from workagent import store
    from workagent import store_sqlite as _sq
    _stub_spawn(monkeypatch)
    _sq.init_db(_sq.db_path())
    (tmp_path / "a").mkdir(exist_ok=True)
    (tmp_path / "b").mkdir(exist_ok=True)
    wt = tmp_path / "wt-pinned"
    wt.mkdir(exist_ok=True)
    store.add_tracker_repo("jira:IPG", str(tmp_path / "a"))
    store.add_tracker_repo("jira:IPG", str(tmp_path / "b"))
    from workagent import trackers as _t
    assert len(_t.linked_repos("jira:IPG")) == 2, _t.linked_repos("jira:IPG")
    store.add_tracker_repo("github:o/r", str(tmp_path / "a"))
    store.add_tracker_repo("github:o/r", str(tmp_path / "b"))
    for command, ref in (("start", "IPG-987"), ("review", "https://github.com/o/r/pull/1")):
        r = client.post("/api/runs", json={"command": command,
                                           "args": [ref, "--dry-run"],
                                           "confirm": True})
        assert r.status_code == 400, r.text
        body = r.json()
        assert body["error"]["code"] == "repo_ambiguous"
        assert "--repo" in body["error"]["message"]
    # Rule-1 pinned: exact key already linked to a worktree repo skips the guard.
    store.record_link("jira:IPG-987", {"branch": "feat/x", "worktree": str(wt),
                                      "repo": str(tmp_path / "a"),
                                      "added_at": "2026-01-01T00:00:00+00:00"})
    r = client.post("/api/runs", json={"command": "start",
                                       "args": ["IPG-987", "--dry-run"],
                                       "confirm": True})
    assert r.status_code == 202, r.text
    r = client.post("/api/runs", json={"command": "start",
                                       "args": ["IPG-987", "--dry-run", "--repo", str(tmp_path / "a")],
                                       "confirm": True})
    assert r.status_code == 202, r.text


def test_repo_remove_worktrees_require_force(client, tmp_path, monkeypatch):
    """repo remove over a repo with linked worktrees 400s unless force."""
    from workagent import store_sqlite as sq
    _stub_spawn(monkeypatch)
    db = sq.db_path()
    sq.register_repo_row(db, "proj", str(tmp_path / "proj"), "jira:IPG")
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at)"
                     " VALUES ('k', '/wt', 'b', 'proj', '2026-01-01T00:00:00+00:00')")
    r = client.post("/api/runs", json={"command": "repo",
                                       "args": ["remove", "proj"],
                                       "confirm": True})
    assert r.status_code == 400, r.text
    assert r.json()["error"]["code"] == "worktrees_exist"
    r = client.post("/api/runs", json={"command": "repo",
                                       "args": ["remove", "proj"],
                                       "confirm": True, "force": True})
    assert r.status_code == 202, r.text


def test_fetch_origins_dedupes_per_repo(tmp_path, monkeypatch):
    """_fetch_origins fetches once per distinct repo; only with refresh."""
    links = {
        "jira:A": {"worktree": str(tmp_path / "wt1"), "repo": str(tmp_path / "repo1")},
        "jira:B": {"worktree": str(tmp_path / "wt2"), "repo": str(tmp_path / "repo1")},
        "jira:C": {"worktree": str(tmp_path / "wt3"), "repo": str(tmp_path / "repo2")},
    }
    for e in links.values():
        open(e["worktree"], "w").close()
    calls = []
    monkeypatch.setattr(cli, "run_cmd",
                        lambda *a, **k: calls.append(a) or "")
    cli._fetch_origins(links, True)
    assert len([a for a in calls if "fetch" in a]) == 2  # deduped per repo
    cli._fetch_origins(links, False)
    assert len([a for a in calls if "fetch" in a]) == 2  # no fetch without refresh


def test_status_endpoint_refresh_fetches(client, isolated_config, tmp_path, monkeypatch):
    """/api/status?refresh=true is non-blocking (never runs git fetch synchronously)
    and enqueues a background pr_cache refresh via the CacheScheduler."""
    wt = tmp_path / "wt"; wt.mkdir()
    store.record_link("jira:IPG-929", {"issue": "IPG-929", "worktree": str(wt),
                                       "branch": "feat/IPG-929--x",
                                       "repo": str(tmp_path / "proj")})
    git_calls = []
    monkeypatch.setattr(cli, "run_cmd",
                        lambda *a, **k: git_calls.append(a) or "")
    triggered: list[str] = []
    from workagent import cache_scheduler

    monkeypatch.setattr(cache_scheduler.CacheScheduler, "soft_refresh", lambda self, name: triggered.append(name))
    r = client.get("/api/status", params={"refresh": True})
    assert r.status_code == 200, r.text
    assert not [a for a in git_calls if "fetch" in a]
    assert "pr_cache" in triggered
    git_calls.clear()
    triggered.clear()
    r = client.get("/api/status")
    assert r.status_code == 200, r.text
    assert not [a for a in git_calls if "fetch" in a]
    assert not triggered


def test_resume_run_unknown_is_404_not_500(client):
    """POST /api/runs/<unknown>/resume -> 404 JSON (never bare 500)."""
    r = client.post("/api/runs/does-not-exist-123/resume")
    assert r.status_code == 404, r.text
    assert r.json()["error"]["code"] == "not_found"


def test_api_default_repo_multi_linked_lists_repos(client, tmp_path):
    """Ambiguous tracker → repo "" with every linked repo in `repos`."""
    from workagent import trackers
    a = tmp_path / "a"
    a.mkdir()
    b = tmp_path / "b"
    b.mkdir()
    trackers.check_or_record("jira:IPG", str(a), persist=True)
    trackers.check_or_record("jira:IPG", str(b), yes=True, persist=True)
    r = client.get("/api/default-repo", params={"ref": "IPG-99"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["repo"] == ""
    assert body["repos"] == [str(a), str(b)]


def test_terminal_stop_endpoint_kills_and_clears(client, isolated_config):
    """POST /api/terminal/stop SIGTERMs the terminal-origin lock holder."""
    import subprocess as sp
    p = sp.Popen(["sleep", "30"])
    store.record_harness_run("jira:T-9", "omp", "", origin="terminal", pid=p.pid)
    try:
        r = client.post("/api/terminal/stop", json={"worktree_ref": "jira:T-9"})
        assert r.status_code == 200, r.text
        assert r.json() == {"worktree_ref": "jira:T-9", "stopped": True}
        p.wait(timeout=10)
        assert store.active_harness("jira:T-9") is None
    finally:
        try:
            p.kill()
        except OSError:
            pass


def test_terminal_stop_endpoint_unknown_ref_is_404(client):
    r = client.post("/api/terminal/stop", json={"worktree_ref": "jira:NOPE"})
    assert r.json()["error"]["code"] == "not_found"


def test_terminal_stop_endpoint_headless_lock_is_404(client, isolated_config):
    """A headless (non-terminal) lock is never stoppable via this endpoint."""
    import subprocess as sp
    p = sp.Popen(["sleep", "30"])
    store.record_harness_run("jira:T-8", "omp", "", pid=p.pid)
    try:
        r = client.post("/api/terminal/stop", json={"worktree_ref": "jira:T-8"})
        assert r.status_code == 404, r.text
        assert p.poll() is None  # untouched
    finally:
        try:
            p.kill()
        except OSError:
            pass


def test_terminal_worktree_launch_records_one_running_run(client, monkeypatch, tmp_path):
    """Bare terminal launch records ONE running run and watches that row."""
    from workagent import store as _store
    from workagent import store_sqlite as sq
    from workagent import cli_harness as _h
    db = sq.db_path()
    sq.init_db(db)
    wt = tmp_path / "wt-term"
    wt.mkdir()
    _store.record_link("rk-term", {"worktree": str(wt), "branch": "b-term",
                                   "repo": "/tmp/r"})
    seen: dict = {}
    monkeypatch.setattr(_h, "spawn_in_terminal",
                        lambda cmd, cwd="": seen.update(cmd=cmd) or 4242)
    r = client.post("/api/worktrees/rk-term/terminal", json={"mode": "prodtest"})
    assert r.status_code == 200, r.text
    body = r.json()
    rid = body["id"]
    assert rid and body["worktree"] == str(wt) and body["mode"] == "prodtest"
    assert body["session_file"]
    rows = sq.list_runs(db, include_deleted_worktrees=True)
    assert len(rows) == 1 and rows[0]["id"] == rid
    row = sq.get_run(db, rid)
    assert row["state"] == "running"
    assert row["exit_code"] is None
    assert row["session_type"] == "prodtest_run"
    assert row["file_path"] == body["session_file"]
    assert row["worktree_ref"] == "rk-term"
    assert "--run-id " + str(rid) in seen["cmd"]
    assert "terminal pid: 4242" in (row["output"] or "")


def test_terminal_worktree_spawn_failure_finalizes_row(client, monkeypatch, tmp_path):
    """A failed terminal spawn must not leave a phantom running preview row."""
    from workagent import store as _store
    from workagent import store_sqlite as sq
    from workagent import cli_harness as _h
    from workagent.web_args import ApiError
    db = sq.db_path()
    sq.init_db(db)
    wt = tmp_path / "wt-term-fail"
    wt.mkdir()
    _store.record_link("rk-term-fail", {"worktree": str(wt), "branch": "b-fail",
                                        "repo": "/tmp/r"})

    calls = []

    def boom(cmd, cwd=""):
        calls.append(cmd)
        raise ApiError("no_terminal", "no terminal emulator found", 500)

    monkeypatch.setattr(_h, "spawn_in_terminal", boom)
    r = client.post("/api/worktrees/rk-term-fail/terminal", json={"mode": "harness"})
    assert r.status_code == 500, r.text
    assert r.json()["error"]["code"] == "no_terminal"
    assert len(calls) == 1  # ApiError must not be retried with a second spawn
    assert _store.active_harness("rk-term-fail") is None  # lock cleared
    rows = sq.list_runs(db, include_deleted_worktrees=True)
    assert len(rows) == 1
    row = sq.get_run(db, rows[0]["id"])
    assert row["state"] == "failed"
    assert row["exit_code"] == 1
    assert row["failure_phase"] == "pre_execution"
    assert "terminal spawn failed" in (row["output"] or "")


def test_record_harness_run_stamps_start_ticks(isolated_config):
    """Claims record /proc start-ticks so pid reuse can't resurrect a dead agent."""
    import os
    store.record_harness_run("jira:T-7", "omp")
    rec = store.active_harness("jira:T-7")
    assert rec is not None and rec["pid"] == os.getpid()
    ticks = rec.get("start_ticks")
    assert isinstance(ticks, int) and ticks > 0


def test_live_rec_rejects_start_ticks_mismatch(isolated_config):
    """A recorded pid now owned by another process is dead for the lock."""
    import os
    store.save_harnesses_raw({"jira:T-6": {"harness": "omp",
                                           "pid": os.getpid(),
                                           "started_at": 1.0,
                                           "start_ticks": 1,
                                           "worktree": "/wt",
                                           "origin": "terminal"}})
    assert store.active_harness("jira:T-6") is None


def test_stop_terminal_run_refuses_pid_reuse(isolated_config):
    """stop_terminal_run refuses to kill a recycled pid (start-ticks mismatch)."""
    import os
    import subprocess as sp
    p = sp.Popen(["sleep", "30"])
    try:
        store.save_harnesses_raw({"jira:T-5": {"harness": "omp",
                                               "pid": p.pid,
                                               "started_at": 1.0,
                                               "start_ticks": 1,
                                               "worktree": "/wt",
                                               "origin": "terminal"}})
        assert store.stop_terminal_run("jira:T-5") is False
        assert p.poll() is None  # untouched
    finally:
        try:
            p.kill()
        except OSError:
            pass


def test_boot_reaps_dead_terminal_lock(isolated_config):
    store.save_harnesses_raw({"jira:OLD": {"harness": "omp", "pid": 999999999,
                                           "started_at": 0.0, "worktree": "/wt",
                                           "origin": "terminal"}})
    assert store.active_harness("jira:OLD") is None
def test_preview_run_pins_session_file(client):
    """Preview pins the web-minted --session-file on its one run row.

    Regression: a preview recorded no file_path, so /runs/db-<id> showed
    no transcript and future runs of the same transcript could not reuse
    the path.
    """
    from workagent import cli_harness as _h
    from workagent import store_sqlite as sq
    from workagent import store as _store
    db = sq.db_path()
    sq.init_db(db)
    _store.record_link("rk-pin", {"worktree": "/tmp/w-pin", "branch": "b-pin",
                                  "repo": "/tmp/r"})
    sid = "2026-10-09T09-01-45-289Z-9100"
    pinned = str(sq.session_file_path(sid, "omp"))
    rid = _h.record_preview_run("rk-pin", "start", "PROMPT", "omp",
                                "harness command: cd /tmp/w-pin && omp 'x'",
                                session_file=pinned)
    assert rid
    row = sq.get_run(db, rid)
    assert row["file_path"] == pinned
    assert row["state"] == "preview"
    assert len(sq.list_runs(db, include_deleted_worktrees=True)) == 1


def test_preview_launch_collision_adopts_existing(isolated_config, tmp_path, monkeypatch):
    """Headless rerun with a pinned --session-file adopts the preview row.

    The same transcript must not gain a second identity row: the launch
    links back to the preview row (continued_from_run_id) and records the
    same transcript under its rescoped path.
    """
    from workagent import cli_harness as _h
    from workagent import store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO trackers (key_ref, vendor, remote_url) VALUES ('t', 'unknown', 't')")
        conn.execute("INSERT INTO repos (key_ref, path, name) VALUES ('r', '/r', 'r')")
        conn.execute("INSERT INTO tracker_repos (tracker_key, repo_key) VALUES ('t', 'r')")
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at)"
                     " VALUES ('k', '/wt', 'b', 'r', '2026-01-01T00:00:00+00:00')")
    sid = "2026-10-09T09-01-45-289Z-9100"
    pinned = str(sq.session_file_path(sid, "omp"))
    first = _h.record_preview_run("k", "start", "P", "omp",
                                  "harness command: cd /wt && omp 'x'",
                                  session_file=pinned)
    assert first
    from workagent import cli_validate as _cv_col
    monkeypatch.setattr(_cv_col, "dirty_gate",
                        lambda wt, br: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(_cv_col, "run_deterministic_gates",
                        lambda wt, code, tx, exp: {"passed": True,
                                                  "checks": {"diff": {"detail": "ok"}},
                                                  "reasons": []})
    def _fake_col(name, prompt, workdir, no_tty, extra_args=None,
                  env_file=None, watch=None, **kwargs):
        import json as _jc
        pth = __import__("pathlib").Path
        a = list(extra_args or [])
        for i, x in enumerate(a[:-1]):
            if x == "--session-dir" and "workagent-judge-" in str(a[i + 1]):
                d = pth(str(a[i + 1])); d.mkdir(parents=True, exist_ok=True)
                (d / "judge.jsonl").write_text(_jc.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "ok\nJOB_DONE"}]}}) + "\n")
                return 0
        if "--resume" in a:
            t = pth(a[a.index("--resume") + 1]); t.parent.mkdir(parents=True, exist_ok=True)
            t.write_text(_jc.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "did the work\nJOB_DONE"}]}}) + "\n")
            return 0
        if "--session-dir" in a:
            d = pth(a[a.index("--session-dir") + 1]); d.mkdir(parents=True, exist_ok=True)
            (d / (sid + ".jsonl")).write_text(_jc.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "did the work\nJOB_DONE"}]}}) + "\n")
        return 0
    monkeypatch.setattr(_h.backend, "launch", _fake_col)
    result = {"key": "k", "command": "start", "branch": "b"}
    _h._run_harness("omp", "P", "/wt", "/r", True, True, result, True,
                    run_key="k", session_file=pinned)
    # branch "b" rescopes the pinned path under runs/omp/b/<action>/ (same sid)
    rescoped = str(sq.session_file_path(sid, "omp", branch="b", session_type="start"))
    assert result.get("session_file") == rescoped
    launch = sq.run_by_file_path(db, rescoped, include_deleted_worktrees=True)
    assert launch is not None and launch["id"] != first
    assert launch["continued_from_run_id"] == first
    assert sq.get_run(db, first)["state"] == "preview"  # adopted row keeps its state
    rows = sq.list_runs(db, include_deleted_worktrees=True)
    assert len([r for r in rows if r["file_path"] in (pinned, rescoped)]) == 2


def test_mirror_skips_preview_self_recorded_runs(client):
    """A preview row adopted by the launch is not duplicated by the mirror."""
    from workagent import store_sqlite as sq
    from workagent import web_runs as _wr
    db = sq.db_path()
    sq.init_db(db)
    _seed_worktree(db, "k3")
    rid = sq.insert_run(db, "start", ["k3"], 0, worktree_ref="k3",
                        harness_name="omp", initiator_command="start",
                        prompt="p", file_path="/s/prev.jsonl",
                        session_type="start", state="preview")
    before = len(sq.list_runs(db, include_deleted_worktrees=True))
    run = client.app.state.registry.create("start", ["k3"], "start:k3")
    run.session_file = "/s/prev.jsonl"
    run.argv = ["python", "-m", "workagent", "start", "k3", "--yes",
                "--session-file", "/s/prev.jsonl"]
    run.exit_code = 0
    _wr._mirror_run(run)
    assert len(sq.list_runs(db, include_deleted_worktrees=True)) == before
    assert sq.get_run(db, rid)["state"] == "preview"


def test_precreated_row_persists_null_exit_then_finalizes(client):
    """Spawn persists a NULL-exit row adopted at finish (no duplicate)."""
    from workagent import store_sqlite as sq
    from workagent import web_runs as _wr
    db = sq.db_path()
    sq.init_db(db)
    run = client.app.state.registry.create("sync", ["k-missing"], "sync:k-missing")
    _wr._precreate_run_row(run)
    assert run.db_run_id > 0
    rows = sq.list_runs(db, limit=100, include_deleted_worktrees=True)
    assert len(rows) == 1 and rows[0]["exit_code"] is None
    run.exit_code = 1
    _wr._mirror_run(run)
    rows = sq.list_runs(db, limit=100, include_deleted_worktrees=True)
    assert len(rows) == 1 and rows[0]["exit_code"] == 1


def test_precreated_fix_run_types_and_stamps_review(client):
    """Web fix run: precreate types it fix_comments and stamps the review row.

    A 'review' type would masquerade as the fix-continue target, so the
    precreated row must not be the one /api/review-session resolves.
    """
    from workagent import store_sqlite as sq
    from workagent import web_runs as _wr
    db = sq.db_path()
    sq.init_db(db)
    _seed_worktree(db, "k")
    review_id = sq.insert_run(db, "review", ["k"], 0, worktree_ref="k",
                              file_path="/s/rev-7.jsonl", session_type="review",
                              state="finished")
    run = client.app.state.registry.create(
        "review", ["k", "--fix-comments", "--use-review-session"], "review:k")
    run.session_file = "/s/rev-7.jsonl"
    run.argv = ["python", "-m", "workagent", "review", "k", "--fix-comments",
                "--use-review-session", "--launch", "--session-file", "/s/rev-7.jsonl"]
    _wr._precreate_run_row(run)
    assert run.db_run_id > 0
    row = sq.get_run(db, run.db_run_id)
    assert row["session_type"] == "fix_comments"
    assert row["state"] == "running"
    assert row["file_path"] == "/s/rev-7.jsonl"
    run.exit_code = 0
    _wr._mirror_run(run)
    rows = sq.list_runs(db, include_deleted_worktrees=True)
    assert len(rows) == 2  # review row + this web invocation
    assert sq.get_run(db, review_id)["metadata"]["fixed_by_run_id"] == run.id
    assert (sq.latest_review_run(db, "k") or {}).get("id") == review_id

def test_resolve_session_file_adopts_minted(client, tmp_path, monkeypatch):
    """Pinned-but-missing path adopts the omp-minted .jsonl and persists it."""
    from workagent import store_sqlite as sq
    from workagent import web_runs_routes as _rr
    db = sq.db_path()
    sq.init_db(db)
    _seed_worktree(db, "k4")
    sid = "2026-10-09T09-01-45-289Z-9100"
    pinned = str(tmp_path / f"{sid}.jsonl")
    rid = sq.insert_run(db, "start", ["k4"], 0, worktree_ref="k4",
                        harness_name="omp", initiator_command="start",
                        prompt="p", file_path=pinned, session_type="start",
                        state="preview")
    minted = tmp_path / "2026-10-09T09-01-47-227Z_abc.jsonl"
    minted.write_text('{"type":"session"}\n')
    got = _rr._resolve_session_file(pinned, rid)
    assert got == str(minted)
    assert sq.get_run(db, rid)["file_path"] == str(minted)


def test_resolve_session_file_prefers_db_over_stale_pinned(client, tmp_path):
    """Child rescoped branch-less → branch-scoped: registry path is stale,
    but the run row holds the transcript — resolve the DB file, not ""."""
    from workagent import store_sqlite as sq
    from workagent import web_runs_routes as _rr
    db = sq.db_path()
    sq.init_db(db)
    _seed_worktree(db, "k6")
    sid = "2026-10-09T09-01-45-289Z-9100"
    stale = str(tmp_path / "omp" / f"{sid}.jsonl")  # branch-less, never existed
    scoped = tmp_path / "omp" / "feat" / "x" / "review"
    scoped.mkdir(parents=True)
    real = scoped / "2026-10-09T09-01-47-227Z_abc.jsonl"
    real.write_text('{"type":"session"}\n')
    rid = sq.insert_run(db, "review", ["k6"], 0, worktree_ref="k6",
                        harness_name="omp", initiator_command="review",
                        prompt="p", file_path=str(real),
                        session_type="review", state="finished")
    assert _rr._resolve_session_file(stale, rid) == str(real)


def test_resolve_session_file_finds_sibling_branch_dir(client, tmp_path):
    """Rescoped layout: pinned sessions/omp/review/<stem> missing, real
    transcript at sessions/omp/<branch>/review/<stem> — resolve by stem."""
    from workagent import web_runs_routes as _rr
    pinned_parent = tmp_path / "sessions" / "omp" / "review"
    pinned_parent.mkdir(parents=True)
    real_parent = tmp_path / "sessions" / "omp" / "feat-x" / "review"
    real_parent.mkdir(parents=True)
    stem = "2026-11-10T16-13-46-786Z-3703"
    stale = pinned_parent / f"{stem}.jsonl"
    real = real_parent / f"{stem}.jsonl"
    real.write_text('{"type":"session"}\n')
    assert _rr._resolve_session_file(str(stale), "") == str(real)


def test_resolve_session_file_maps_legacy_sessions_path(isolated_config):
    """A row still naming the pre-rename sessions/ tree resumes its runs/ copy.

    Restored backups (and rows the transcripts fold could not rewrite) keep
    the old path; readers try the new tree first (spec §4.1) instead of
    returning "" only because the legacy parent directory is gone.
    """
    from pathlib import Path
    from workagent import store_sqlite as sq
    from workagent import web_runs_routes as _rr
    db = sq.db_path()
    sq.init_db(db)
    _seed_worktree(db, "k-legacy")
    rel = Path("omp") / "feat" / "b" / "start" / "legacy.jsonl"
    stored = isolated_config / "sessions" / rel  # never exists
    moved = isolated_config / "runs" / rel       # the transcript lives here
    moved.parent.mkdir(parents=True)
    moved.write_text('{"type":"session"}\n')
    rid = sq.insert_run(db, "start", ["k-legacy"], 0, worktree_ref="k-legacy",
                        harness_name="omp", initiator_command="start",
                        prompt="p", file_path=str(stored), session_type="start",
                        state="finished")
    assert _rr._resolve_session_file(str(stored), rid) == str(moved)
    # No path from the caller: the row's legacy path still resolves.
    assert _rr._resolve_session_file("", rid) == str(moved)


def test_resolve_session_file_scopes_legacy_tree_mirror(isolated_config):
    """A legacy scope dir is searched at its runs/ mirror for the minted file.

    Restored pinned sessions/ paths name a guessed stem while omp minted its
    own filename under the mirrored runs/ dir — the scope search must use the
    mirrored directory, not give up on the vanished legacy one.
    """
    from pathlib import Path
    from workagent import store_sqlite as sq
    from workagent import web_runs_routes as _rr
    db = sq.db_path()
    sq.init_db(db)
    pinned = isolated_config / "sessions" / "omp" / "start" / "guessed-id.jsonl"
    minted = isolated_config / "runs" / "omp" / "start" / "2026-11-10T16-13-46-786Z-3703.jsonl"
    minted.parent.mkdir(parents=True)
    minted.write_text('{"type":"session"}\n')
    assert _rr._resolve_session_file(str(pinned), "") == str(minted)


def test_resume_persisted_run_maps_legacy_sessions_path(client, monkeypatch,
                                                       isolated_config, tmp_path):
    """Resume of a db- row naming sessions/… opens the runs/… transcript."""
    from pathlib import Path
    from workagent import store_sqlite as sq
    from workagent import store as _store
    db = sq.db_path()
    sq.init_db(db)
    wt = tmp_path / "wt-legacy-resume"
    wt.mkdir()
    _store.record_link("k-legacy-resume", {"worktree": str(wt), "branch": "b",
                                           "repo": "/tmp/r"})
    rel = Path("omp") / "feat" / "b" / "start" / "resume-legacy.jsonl"
    stored = isolated_config / "sessions" / rel  # never exists
    moved = isolated_config / "runs" / rel
    moved.parent.mkdir(parents=True)
    moved.write_text('{"type":"session"}\n')
    rid = sq.insert_run(db, "start", ["k-legacy-resume"], 0,
                        worktree_ref="k-legacy-resume", harness_name="omp",
                        initiator_command="start", prompt="p",
                        file_path=str(stored), session_type="start",
                        state="finished")
    opened: dict = {}
    monkeypatch.setattr("workagent.webapp._open_terminal",
                        lambda wt_, sf, env=None: opened.update(wt=wt_, sf=sf))
    r = client.post(f"/api/runs/db-{rid}/resume")
    assert r.status_code == 200, r.text
    assert r.json()["session_file"] == str(moved)
    assert opened["sf"] == str(moved)


def test_mirror_run_syncs_rescoped_path(client, tmp_path):
    """Mirror updates the live registry row when the child rescoped the path."""
    from workagent import store_sqlite as sq
    from workagent import web_runs as _wr
    db = sq.db_path()
    sq.init_db(db)
    _seed_worktree(db, "k7")
    sid = "2026-10-09T09-01-45-289Z-9101"
    stale = str(tmp_path / "omp" / f"{sid}.jsonl")
    real = tmp_path / "omp" / "feat" / "x" / "review" / f"{sid}.jsonl"
    real.parent.mkdir(parents=True)
    real.write_text("{}\n")
    sq.insert_run(db, "review", ["k7"], 0, worktree_ref="k7",
                  harness_name="omp", initiator_command="review", prompt="p",
                  file_path=str(real), session_type="review", state="finished")
    run = client.app.state.registry.create("review", ["k7"], "review:k7")
    run.session_file = stale
    run.argv = ["python", "-m", "workagent", "review", "k7", "--launch", "--yes",
                "--session-file", stale]
    run.exit_code = 0
    _wr._mirror_run(run)
    assert run.session_file == str(real)



def test_launch_rescopes_branchless_pinned_path(isolated_config, tmp_path, monkeypatch):
    """Review (branch known only after MR fetch) rescopes the web-minted path.

    The web server mints --session-file without the branch slug; the CLI
    child knows the branch at launch. The scope must move under
    sessions/omp/<branch-slug>/ while the session id (transcript stem) stays
    the same — so the transcript layout matches the start flow.
    """
    from workagent import cli_harness as _h
    from workagent import store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO trackers (key_ref, vendor, remote_url) VALUES ('t', 'unknown', 't')")
        conn.execute("INSERT INTO repos (key_ref, path, name) VALUES ('r', '/r', 'r')")
        conn.execute("INSERT INTO tracker_repos (tracker_key, repo_key) VALUES ('t', 'r')")
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at)"
                     " VALUES ('k5', '/wt5', 'feat/my-branch', 'r', '2026-01-01T00:00:00+00:00')")
    sid = "2026-10-09T11-24-01-825Z-4557"
    pinned = str(sq.session_file_path(sid, "omp", session_type="review"))  # branch-less, as the web mints it
    assert "/feat/my-branch/" not in pinned
    from workagent import cli_validate as _cv_rsc
    monkeypatch.setattr(_cv_rsc, "dirty_gate",
                        lambda wt, br: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(_cv_rsc, "run_deterministic_gates",
                        lambda wt, code, tx, exp: {"passed": True,
                                                  "checks": {"diff": {"detail": "ok"}},
                                                  "reasons": []})
    def _fake_rsc(name, prompt, workdir, no_tty, extra_args=None,
                  env_file=None, watch=None, **kwargs):
        import json as _jr
        pth = __import__("pathlib").Path
        a = list(extra_args or [])
        for i, x in enumerate(a[:-1]):
            if x == "--session-dir" and "workagent-judge-" in str(a[i + 1]):
                d = pth(str(a[i + 1])); d.mkdir(parents=True, exist_ok=True)
                (d / "judge.jsonl").write_text(_jr.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "ok\nJOB_DONE"}]}}) + "\n")
                return 0
        if "--resume" in a:
            t = pth(a[a.index("--resume") + 1]); t.parent.mkdir(parents=True, exist_ok=True)
            t.write_text(_jr.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "did the work\nJOB_DONE"}]}}) + "\n")
            return 0
        if "--session-dir" in a:
            d = pth(a[a.index("--session-dir") + 1]); d.mkdir(parents=True, exist_ok=True)
            (d / (sid + ".jsonl")).write_text(_jr.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "did the work\nJOB_DONE"}]}}) + "\n")
        return 0
    monkeypatch.setattr(_h.backend, "launch", _fake_rsc)
    result = {"key": "k5", "command": "review", "branch": "feat/my-branch"}
    _h._run_harness("omp", "P", "/wt5", "/r", True, True, result, True,
                    run_key="k5", session_file=pinned)
    rescoped = str(sq.session_file_path(sid, "omp", branch="feat/my-branch", session_type="review"))
    assert result.get("session_file") == rescoped
    assert "/feat/my-branch/" in rescoped
    row = sq.run_by_file_path(db, rescoped, include_deleted_worktrees=True)
    assert row is not None and row["file_path"] == rescoped
def test_preview_command_carries_branch_scoped_session_dir(isolated_config, monkeypatch):
    """Printed/copied Review command is branch-scoped from the very first run.

    The user runs the printed command manually (or via Run-in-terminal), so
    the --session-dir in the preview text itself must carry the branch slug
    — not just the launch path the web child never reaches.
    """
    from workagent import cli_harness as _h
    from workagent import store_sqlite as sq
    from workagent import store as _store
    db = sq.db_path()
    sq.init_db(db)
    _store.record_link("rk-prev", {"worktree": "/tmp/w-prev", "branch": "feat/my-branch",
                                   "repo": "/tmp/r"})
    sid = "2026-10-09T11-24-01-825Z-4557"
    pinned = str(sq.session_file_path(sid, "omp", session_type="review"))  # branch-less, as the web mints it
    result = {"key": "rk-prev", "command": "review", "branch": "feat/my-branch"}
    _h._run_harness("omp", "PROMPT", "/tmp/w-prev", "/tmp/r", False, False,
                    result, True, run_key="rk-prev", session_file=pinned)
    rescoped = str(sq.session_file_path(sid, "omp", branch="feat/my-branch", session_type="review"))
    assert result.get("harness_command", "").find(f"--session-dir {rescoped.rsplit('/', 1)[0]}") >= 0         or f"--session-dir '{rescoped.rsplit('/', 1)[0]}'" in result.get("harness_command", "")
    row = sq.run_by_file_path(db, rescoped, include_deleted_worktrees=True)
    assert row is not None and row["file_path"] == rescoped


def test_release_run_accepts_new_flags(client, monkeypatch):
    _stub_spawn(monkeypatch)
    r = client.post("/api/runs", json={"command": "release",
        "args": ["proj", "--checks", "both", "--diff", "local",
                 "--pre-release-timeout", "10m", "--ci-timeout", "15m"],
        "confirm": True})
    assert r.status_code in (202, 409), r.text  # accepted, not 400 bad_arg

def test_confirmed_release_run_appends_yes(client, monkeypatch):
    """Confirmed release runs get --yes: non-TTY children hard-fail without it.

    Regression for issue #68: `release fix-default ... --run-mode terminal`
    from the Fix-default dialog exited 2 with
    "needs --yes in non-interactive mode".
    """
    _stub_spawn(monkeypatch)
    r = client.post("/api/runs", json={"command": "release",
        "args": ["fix-default", "proj", "--action", "both",
                 "--run-mode", "terminal"],
        "confirm": True})
    assert r.status_code in (202, 409), r.text  # accepted, not 400 bad_arg
    run = client.app.state.registry.get(r.json()["run_id"])
    assert "--yes" in run.argv
    _wait_state(client, r.json()["run_id"], {"succeeded"})


def test_release_dry_run_skips_yes_append(client, monkeypatch):
    """--dry-run previews need no confirm: no --yes appended."""
    _stub_spawn(monkeypatch)
    r = client.post("/api/runs", json={"command": "release",
        "args": ["proj", "--checks", "both", "--dry-run"],
        "confirm": True})
    assert r.status_code in (202, 409), r.text
    run = client.app.state.registry.get(r.json()["run_id"])
    assert "--yes" not in run.argv

def test_confirmed_sync_with_yes_alias_skips_append(client, monkeypatch):
    """sync spells --yes also as -y/--force: no redundant --yes appended."""
    _stub_spawn(monkeypatch)
    for alias in ("-y", "--force"):
        r = client.post("/api/runs", json={"command": "sync",
            "args": ["IPG-1", alias],
            "confirm": True})
        assert r.status_code in (202, 409), r.text
        run = client.app.state.registry.get(r.json()["run_id"])
        assert "--yes" not in run.argv
        _wait_state(client, r.json()["run_id"], {"succeeded"})


def test_resume_persisted_run_uses_run_env_file(client, monkeypatch, tmp_path):
    """Persisted-run resume forwards the run's --env-file (WS1)."""
    from workagent import store_sqlite as sq
    from workagent import store as _store
    session = tmp_path / "s.jsonl"
    session.write_text("{}\n")
    env_file = tmp_path / "custom-env.sh"
    env_file.write_text("export A=1\n")
    db = sq.db_path()
    sq.init_db(db)
    wt = tmp_path / "wt"
    wt.mkdir()
    _store.record_link("k", {"worktree": str(wt), "branch": "b", "repo": "/tmp/r"})
    rid = sq.insert_run(db, "start", ["k", "--env-file", str(env_file)], 0,
                        worktree_ref="k", file_path=str(session),
                        session_type="start", state="finished")
    opened: dict = {}
    monkeypatch.setattr("workagent.webapp._open_terminal",
                        lambda wt_, sf, env=None: opened.update(wt=wt_, sf=sf, env=env))
    r = client.post(f"/api/runs/db-{rid}/resume")
    assert r.status_code == 200, r.text
    assert opened == {"wt": str(wt), "sf": str(session), "env": str(env_file)}


def test_resume_persisted_run_defaults_env_file(client, monkeypatch, tmp_path):
    """Persisted-run resume with no --env-file passes None (default resolves downstream)."""
    from workagent import store_sqlite as sq
    from workagent import store as _store
    session = tmp_path / "s.jsonl"
    session.write_text("{}\n")
    db = sq.db_path()
    sq.init_db(db)
    wt = tmp_path / "wt"
    wt.mkdir()
    _store.record_link("k", {"worktree": str(wt), "branch": "b", "repo": "/tmp/r"})
    rid = sq.insert_run(db, "start", ["k"], 0, worktree_ref="k",
                        file_path=str(session), session_type="start",
                        state="finished")
    opened: dict = {}
    monkeypatch.setattr("workagent.webapp._open_terminal",
                        lambda wt_, sf, env=None: opened.update(wt=wt_, sf=sf, env=env))
    r = client.post(f"/api/runs/db-{rid}/resume")
    assert r.status_code == 200, r.text
    assert opened == {"wt": str(wt), "sf": str(session), "env": None}

def test_resume_endpoint_claims_terminal_lock(client, monkeypatch, tmp_path):
    """Run resume must record_harness_run with origin=terminal (WS5)."""
    import subprocess as sp
    from workagent import store as _store
    session = tmp_path / "s-lock.jsonl"
    session.write_text("{}\n")
    wt = tmp_path / "wt-lock"
    wt.mkdir()
    _store.record_link("rk-lock", {"worktree": str(wt), "branch": "b-lock",
                                   "repo": "/tmp/r"})
    holder = sp.Popen(["sleep", "30"])
    try:
        monkeypatch.setattr("workagent.web_runs_routes._open_terminal",
                            lambda wt, sf, env=None: holder.pid)
        run = client.app.state.registry.create("review", ["rk-lock"],
                                               "review:rk-lock")
        run.session_file = str(session)
        run.worktree = str(wt)
        run.args = ["rk-lock", "--no-tty"]
        r = client.post(f"/api/runs/{run.id}/resume")
        assert r.status_code == 200, r.text
        rec = _store.active_harness("rk-lock")
        assert rec is not None and rec.get("origin") == "terminal"
        assert rec.get("pid") == holder.pid
    finally:
        holder.kill()
        _store.clear_harness_run("rk-lock")


def test_resume_endpoint_blocked_by_live_lock_is_409(client, monkeypatch, tmp_path):
    """Run resume on a live terminal lock must 409 conflict (WS5)."""
    import subprocess as sp
    from workagent import store as _store
    session = tmp_path / "s-lock2.jsonl"
    session.write_text("{}\n")
    wt = tmp_path / "wt-lock2"
    wt.mkdir()
    _store.record_link("rk-lock2", {"worktree": str(wt), "branch": "b-lock2",
                                    "repo": "/tmp/r"})
    holder = sp.Popen(["sleep", "30"])
    _store.record_harness_run("rk-lock2", "omp", str(wt),
                              origin="terminal", pid=holder.pid)
    spawned: dict = {}
    monkeypatch.setattr("workagent.web_runs_routes._open_terminal",
                        lambda wt, sf, env=None: spawned.update(wt=wt) or holder.pid)
    try:
        run = client.app.state.registry.create("review", ["rk-lock2"],
                                               "review:rk-lock2")
        run.session_file = str(session)
        run.worktree = str(wt)
        run.args = ["rk-lock2", "--no-tty"]
        r = client.post(f"/api/runs/{run.id}/resume")
        assert r.status_code == 409, r.text
        assert r.json()["error"]["code"] == "conflict"
        assert spawned == {}
    finally:
        holder.kill()
        _store.clear_harness_run("rk-lock2")


def test_start_terminal_claims_terminal_lock(client, monkeypatch, tmp_path):
    """Start-terminal must record_harness_run with origin=terminal (WS5)."""
    import subprocess as sp
    from workagent import store as _store
    wt = tmp_path / "wt-st"
    wt.mkdir()
    _store.record_link("rk-st", {"worktree": str(wt), "branch": "b-st",
                                 "repo": "/tmp/r"})
    holder = sp.Popen(["sleep", "30"])
    try:
        monkeypatch.setattr("workagent.webapp._open_terminal_command",
                            lambda cmd, cwd="": holder.pid)
        run = client.app.state.registry.create("start", ["rk-st"], "start:rk-st")
        run.append(f"harness command: cd {wt} && omp 'hello'\n")
        r = client.post(f"/api/runs/{run.id}/start-terminal")
        assert r.status_code == 200, r.text
        rec = _store.active_harness("rk-st")
        assert rec is not None and rec.get("origin") == "terminal"
        assert rec.get("pid") == holder.pid
    finally:
        holder.kill()
        _store.clear_harness_run("rk-st")


def test_resume_persisted_run_claims_terminal_lock(client, monkeypatch, tmp_path):
    """Persisted-run resume must record_harness_run with origin=terminal (WS5)."""
    from workagent import store_sqlite as sq
    from workagent import store as _store
    import subprocess as sp
    session = tmp_path / "s-lock3.jsonl"
    session.write_text("{}\n")
    db = sq.db_path()
    sq.init_db(db)
    wt = tmp_path / "wt3"
    wt.mkdir()
    _store.record_link("k3", {"worktree": str(wt), "branch": "b3", "repo": "/tmp/r3"})
    rid = sq.insert_run(db, "start", ["k3"], 0, worktree_ref="k3",
                        file_path=str(session), session_type="start",
                        state="finished")
    holder = sp.Popen(["sleep", "30"])
    try:
        monkeypatch.setattr("workagent.web_runs_routes._open_terminal",
                            lambda wt_, sf, env=None: holder.pid)
        r = client.post(f"/api/runs/db-{rid}/resume")
        assert r.status_code == 200, r.text
        rec = _store.active_harness("k3")
        assert rec is not None and rec.get("origin") == "terminal"
        assert rec.get("pid") == holder.pid
    finally:
        holder.kill()
        _store.clear_harness_run("k3")

def test_spawn_writes_log_file_and_completes(client):
    from workagent import web_runs
    run = web_runs.Run(id="tail1", command="cleanup", args=["--dry-run"],
                       target="cleanup:tail1", argv=["/bin/echo", "hi-tail"])
    reg = client.app.state.registry
    reg.runs[run.id] = run
    web_runs._spawn(run, reg)
    assert web_runs._wait_log(run, "hi-tail", timeout=5)
    deadline = time.time() + 5
    while run.state == "running" and time.time() < deadline:
        time.sleep(0.05)
    assert run.state == "succeeded"
    assert any("hi-tail" in t for _, t in run.lines)
    assert (web_runs._run_dir(run) / "exit_code").read_text().strip() == "0"

def test_rehydrate_adopts_live_run(client):
    import subprocess
    from workagent import run_store, web_runs
    d = run_store.new_run_dir("live1")
    p = subprocess.Popen(["sleep", "30"], start_new_session=True)
    try:
        from workagent import store
        run_store.write_meta(d, {"command": "sync", "args": ["IPG-1"],
                                 "target": "sync:IPG-1", "created": 0.0})
        run_store.write_pid(d, p.pid, store._proc_start_ticks(p.pid))
        out = web_runs.rehydrate(client.app.state.registry)
        assert "live1" in out["adopted"]
        run = client.app.state.registry.get("live1")
        assert run.state == "running" and run.target == "sync:IPG-1"
    finally:
        p.kill()
        p.wait()


def test_rehydrate_closes_spawn_failure(client):
    from workagent import run_store, store_sqlite as sq, web_runs
    db = sq.db_path()
    sq.init_db(db)
    rid = sq.insert_run(db, "sync", [], None, state="running")
    d = run_store.new_run_dir("ghost1")
    run_store.write_meta(d, {"command": "sync", "args": [],
                             "target": "sync:ghost1", "created": 0.0,
                             "db_run_id": rid})
    out = web_runs.rehydrate(client.app.state.registry)
    assert "ghost1" in out["closed"]
    assert run_store.is_unknown(d)
    assert run_store.read_exit(d) is None
    row = sq.get_run(db, rid, include_deleted_worktrees=True)
    assert row is not None
    assert row["state"] == "unknown"
    assert row["exit_code"] is None


def test_persisted_summary_maps_stale_running_row_to_unknown():
    """Issue #307 (F-06): DB row with no exit code and state='running' is unknown."""
    from workagent import web_runs

    row = {"id": 42, "command": "sync", "args": ["IPG-1"],
           "state": "running", "exit_code": None, "created_at": "",
           "file_path": "", "worktree_ref": "",
           "validation": {}, "truncated": False}
    out = web_runs._persisted_summary(row)
    assert out["state"] == "unknown"


def test_persisted_summary_keeps_live_parent_and_live_pid_running(monkeypatch):
    """PR #356 review: active flow-step child or live-PID CLI row stays 'running'."""
    import os
    from workagent import web_runs

    child_row = {
        "id": 43,
        "command": "review",
        "args": ["IPG-1"],
        "state": "running",
        "exit_code": None,
        "parent_run_id": 10,
        "created_at": "",
        "file_path": "",
        "worktree_ref": "",
        "validation": {},
        "truncated": False,
    }
    assert web_runs._persisted_summary(child_row, live_running_db_ids={10})["state"] == "running"
    assert web_runs._persisted_summary(child_row, live_running_db_ids={99})["state"] == "unknown"

    pid_row = {
        "id": 44,
        "command": "start",
        "args": ["IPG-2"],
        "state": "running",
        "exit_code": None,
        "metadata": {"pid": os.getpid()},
        "created_at": "",
        "file_path": "",
        "worktree_ref": "",
        "validation": {},
        "truncated": False,
    }
    assert web_runs._persisted_summary(pid_row)["state"] == "running"

    dead_pid_row = {**pid_row, "metadata": {"pid": 99999999}}
    monkeypatch.setattr("workagent.store._pid_alive", lambda _pid: False)
    assert web_runs._persisted_summary(dead_pid_row)["state"] == "unknown"

    # A recorded dead child PID must stay 'unknown' even if its parent is live.
    dead_child_row = {**child_row, "metadata": {"pid": 99999999}}
    assert web_runs._persisted_summary(dead_child_row, live_running_db_ids={10})["state"] == "unknown"

    # PID reuse detected via pid_ticks mismatch must report 'unknown'.
    monkeypatch.setattr("workagent.store._pid_alive", lambda _pid: True)
    monkeypatch.setattr("workagent.store._proc_start_ticks", lambda _pid: 222)
    reused_pid_row = {**pid_row, "metadata": {"pid": os.getpid(), "pid_ticks": 111}}
    assert web_runs._persisted_summary(reused_pid_row)["state"] == "unknown"
    matching_pid_row = {**pid_row, "metadata": {"pid": os.getpid(), "pid_ticks": 222}}
    assert web_runs._persisted_summary(matching_pid_row)["state"] == "running"


def test_persisted_summary_maps_step_rows_to_real_command():
    """Step rows render a runnable argv; legacy [ref] never reads a kind."""
    from workagent import web_runs

    def row(command, args):
        return {"id": 1, "command": command, "args": args,
                "state": "succeeded", "exit_code": 0, "created_at": "",
                "file_path": "", "worktree_ref": "",
                "validation": {}, "truncated": False}

    out = web_runs._persisted_summary(row("flow step review", ["review", "IPG-1"]))
    assert out["command"] == "review" and out["args"] == ["IPG-1"]
    # Legacy single-element row whose ref collides with a kind name keeps the ref.
    out = web_runs._persisted_summary(row("flow step review", ["review"]))
    assert out["command"] == "review" and out["args"] == ["review"]
    out = web_runs._persisted_summary(row("flow step sync", ["IPG-2"]))
    assert out["command"] == "sync" and out["args"] == ["IPG-2"]


def test_resume_shell_command_uses_harness(tmp_path, isolated_config):
    from workagent.web_runs import _resume_shell_command
    # agy with metadata conversation_id
    cmd = _resume_shell_command("/wt", str(tmp_path / "sess.jsonl"),
                                harness_name="agy", metadata={"conversation_id": "conv-9"})
    assert cmd.startswith("source ") and cmd.endswith("cd /wt && agy-guard --dangerously-skip-permissions --conversation conv-9")
    assert "omp" not in cmd

    # agy default without cid
    cmd_bare = _resume_shell_command("/wt", str(tmp_path / "sess.jsonl"), harness_name="agy")
    assert cmd_bare.startswith("source ") and cmd_bare.endswith("cd /wt && agy-guard --dangerously-skip-permissions")

    # omp harness with real file
    real = tmp_path / "real.jsonl"
    real.write_text("{}\n")
    cmd_omp = _resume_shell_command("/wt", str(real), harness_name="omp")
    assert cmd_omp.startswith("source ") and cmd_omp.endswith(f"cd /wt && omp --approval-mode=yolo --resume {real}")


def test_worktree_terminal_spawns_agy_and_locks(client, monkeypatch, tmp_path):
    import subprocess as sp
    from workagent import store as _store
    wt = tmp_path / "wt-term"
    wt.mkdir()
    _store.record_link("rk-term", {"worktree": str(wt), "branch": "b-term", "repo": "/tmp/r"})
    holder = sp.Popen(["sleep", "30"])
    spawned = {}
    monkeypatch.setattr("workagent.cli_harness.spawn_in_terminal",
                        lambda cmd, cwd="": (spawned.update(cmd=cmd, cwd=cwd), holder.pid)[1])
    try:
        r_bad = client.post("/api/worktrees/rk-term/terminal", json={"mode": "harness", "harness": "unknown-harness"})
        assert r_bad.status_code == 400

        r = client.post("/api/worktrees/rk-term/terminal", json={"mode": "harness", "harness": "agy"})
        assert r.status_code == 200, r.text
        assert spawned["cwd"] == str(wt)
        assert "agy-guard" in spawned["cmd"]
        assert "omp" not in spawned["cmd"]
        rec = _store.active_harness("rk-term")
        assert rec is not None
        assert rec.get("harness") == "agy"
        assert rec.get("origin") == "terminal"
        assert rec.get("pid") == holder.pid
    finally:
        holder.kill()
        _store.clear_harness_run("rk-term")


def test_start_terminal_wraps_watch_and_exec(client, monkeypatch, tmp_path):
    import subprocess as sp
    from workagent import store as _store
    wt = tmp_path / "wt-wrap"
    wt.mkdir()
    _store.record_link("rk-wrap", {"worktree": str(wt), "branch": "b-wrap", "repo": "/tmp/r"})
    sess = tmp_path / "s-wrap.jsonl"
    sess.write_text("{}\n")
    holder = sp.Popen(["sleep", "30"])
    opened = {}
    monkeypatch.setattr("workagent.webapp._open_terminal_command",
                        lambda cmd, cwd="": (opened.update(cmd=cmd, cwd=cwd), holder.pid)[1])
    run = client.app.state.registry.create("start", ["rk-wrap"], "start:rk-wrap")
    run.worktree = str(wt)
    run.session_file = str(sess)
    run.db_run_id = 42
    run.harness_name = "agy"
    run.append("harness command: cd /tmp && agy-guard -i=hello\n")
    try:
        r = client.post(f"/api/runs/{run.id}/start-terminal")
        assert r.status_code == 200, r.text
        cmd = opened["cmd"]
        assert "watch-and-exec" in cmd
        assert "--run-id 42" in cmd
        assert "--harness agy" in cmd
        assert f"--workdir {wt}" in cmd
        assert f"--session-file {sess}" in cmd
        assert f"--before {sess}" in cmd
        rec = _store.active_harness("rk-wrap")
        assert rec is not None and rec.get("harness") == "agy"
        assert rec.get("pid") == holder.pid
    finally:
        holder.kill()
        _store.clear_harness_run("rk-wrap")


def test_run_summary_json_contains_harness_and_resume_command(client, tmp_path):
    sess = tmp_path / "sess.jsonl"
    sess.write_text('{"type":"session"}\n')
    run = client.app.state.registry.create("start", ["IPG-10"], "start:IPG-10")
    run.worktree = str(tmp_path)
    run.session_file = str(sess)
    run.harness_name = "agy"

    r = client.get(f"/api/runs/{run.id}")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["harness_name"] == "agy"
    assert data["resume_command"].startswith("source ") and data["resume_command"].endswith(f"cd {tmp_path} && agy-guard --dangerously-skip-permissions")

    # When transcript not ready, resume_command must be empty string
    empty_sess = tmp_path / "empty.jsonl"
    run2 = client.app.state.registry.create("start", ["IPG-11"], "start:IPG-11")
    run2.worktree = str(tmp_path)
    run2.session_file = str(empty_sess)
    r2 = client.get(f"/api/runs/{run2.id}")
    assert r2.status_code == 200
    assert r2.json()["resume_command"] == ""


def test_resolve_session_file_adopts_agy_workspace(isolated_config, tmp_path, monkeypatch):
    import sqlite3
    import json
    from workagent import store_sqlite as sq, store as _store
    from workagent.web_runs_routes import _resolve_session_file

    db = sq.db_path()
    sq.init_db(db)
    wt = tmp_path / "wt-adopt"
    wt.mkdir()
    _store.record_link("rk-adopt", {"worktree": str(wt), "branch": "b-adopt", "repo": "/tmp/r"})
    _seed_worktree(db, "rk-adopt")

    agy_home = tmp_path / "antigravity"
    agy_home.mkdir()
    monkeypatch.setenv("ANTIGRAVITY_HOME", str(agy_home))

    sum_db = agy_home / "conversation_summaries.db"
    with sqlite3.connect(sum_db) as conn:
        conn.execute("CREATE TABLE conversation_summaries (conversation_id TEXT, workspace_uris TEXT, last_modified_time TEXT)")
        conn.execute(
            "INSERT INTO conversation_summaries VALUES (?, ?, ?)",
            ("conv-adopt-123", json.dumps([wt.resolve().as_uri()]), "2099-01-01T00:00:00+00:00")
        )
    brain_log = agy_home / "brain" / "conv-adopt-123" / ".system_generated" / "logs"
    brain_log.mkdir(parents=True)
    (brain_log / "transcript.jsonl").write_text('{"event":"test"}\n')

    rid = sq.insert_run(db, "start", ["rk-adopt"], None, worktree_ref="rk-adopt",
                        harness_name="agy", file_path="", state="running")

    resolved = _resolve_session_file("", run_id=rid)
    assert resolved and resolved.endswith(".jsonl")
    assert (brain_log / "transcript.jsonl").read_text() == '{"event":"test"}\n'
    row = sq.get_run(db, rid)
    assert row["file_path"] == resolved
    assert row["metadata"].get("conversation_id") == "conv-adopt-123"


def test_resolve_session_file_mirrors_known_conversation_id(isolated_config, tmp_path, monkeypatch):
    import sqlite3
    import json
    from pathlib import Path
    from workagent import store_sqlite as sq, store as _store
    from workagent.web_runs_routes import _resolve_session_file

    db = sq.db_path()
    sq.init_db(db)
    wt = tmp_path / "wt-known"
    wt.mkdir()
    _store.record_link("rk-known", {"worktree": str(wt), "branch": "b-known", "repo": "/tmp/r"})
    _seed_worktree(db, "rk-known")

    agy_home = tmp_path / "antigravity"
    agy_home.mkdir()
    monkeypatch.setenv("ANTIGRAVITY_HOME", str(agy_home))

    # Known conversation transcript in brain
    brain_known = agy_home / "brain" / "conv-known-456" / ".system_generated" / "logs"
    brain_known.mkdir(parents=True)
    (brain_known / "transcript.jsonl").write_text('{"event":"known_transcript"}\n')

    # Newer conversation in conversation_summaries.db that should NOT be adopted
    sum_db = agy_home / "conversation_summaries.db"
    with sqlite3.connect(sum_db) as conn:
        conn.execute("CREATE TABLE conversation_summaries (conversation_id TEXT, workspace_uris TEXT, last_modified_time TEXT)")
        conn.execute(
            "INSERT INTO conversation_summaries VALUES (?, ?, ?)",
            ("conv-newer-789", json.dumps([wt.resolve().as_uri()]), "2026-11-17T12:00:00+00:00")
        )
    brain_newer = agy_home / "brain" / "conv-newer-789" / ".system_generated" / "logs"
    brain_newer.mkdir(parents=True)
    (brain_newer / "transcript.jsonl").write_text('{"event":"newer_unrelated"}\n')

    rid = sq.insert_run(db, "start", ["rk-known"], None, worktree_ref="rk-known",
                        harness_name="agy", file_path="", state="running",
                        metadata={"conversation_id": "conv-known-456"})

    resolved = _resolve_session_file("", run_id=rid)
    assert resolved and resolved.endswith(".jsonl")
    content = Path(resolved).read_text(encoding="utf-8")
    assert "conv-known-456" in content
    assert "known_transcript" in content
    assert "newer_unrelated" not in content
    row = sq.get_run(db, rid)
    assert row["file_path"] == resolved
    assert row["metadata"].get("conversation_id") == "conv-known-456"


def test_resolve_session_file_resolves_worktree_from_command_target(isolated_config, tmp_path, monkeypatch):
    import sqlite3
    import json
    from pathlib import Path
    from workagent import store_sqlite as sq, store as _store
    from workagent.web_runs_routes import _resolve_session_file

    db = sq.db_path()
    sq.init_db(db)
    wt = tmp_path / "wt-target"
    wt.mkdir()
    _store.record_link("rk-target", {"worktree": str(wt), "branch": "b-target", "repo": "/tmp/r"})
    _seed_worktree(db, "rk-target")

    agy_home = tmp_path / "antigravity"
    agy_home.mkdir()
    monkeypatch.setenv("ANTIGRAVITY_HOME", str(agy_home))

    sum_db = agy_home / "conversation_summaries.db"
    with sqlite3.connect(sum_db) as conn:
        conn.execute("CREATE TABLE conversation_summaries (conversation_id TEXT, workspace_uris TEXT, last_modified_time TEXT)")
        conn.execute(
            "INSERT INTO conversation_summaries VALUES (?, ?, ?)",
            ("conv-target-999", json.dumps([wt.resolve().as_uri()]), "2099-01-01T00:00:00+00:00")
        )
    brain_log = agy_home / "brain" / "conv-target-999" / ".system_generated" / "logs"
    brain_log.mkdir(parents=True)
    (brain_log / "transcript.jsonl").write_text('{"event":"target_test"}\n')

    # Run with empty worktree_ref, so worktree must be resolved from command target "start:rk-target"
    rid = sq.insert_run(db, "start", ["rk-target"], None, worktree_ref=None,
                        harness_name="agy", file_path="", state="running")

    resolved = _resolve_session_file("", run_id=rid)
    assert resolved and resolved.endswith(".jsonl")
    content = Path(resolved).read_text(encoding="utf-8")
    assert "conv-target-999" in content
    assert "target_test" in content
    row = sq.get_run(db, rid)
    assert row["file_path"] == resolved
    assert row["metadata"].get("conversation_id") == "conv-target-999"


def test_resolve_session_file_refreshes_agy_meta_stub(isolated_config, tmp_path, monkeypatch):
    import json
    from pathlib import Path
    from workagent import store_sqlite as sq
    from workagent.web_runs_routes import _resolve_session_file

    db = sq.db_path()
    sq.init_db(db)
    agy_home = tmp_path / "antigravity"
    agy_home.mkdir()
    monkeypatch.setenv("ANTIGRAVITY_HOME", str(agy_home))

    stub = sq.session_file_path("stub-id", "agy", branch="feat/stub", session_type="start")
    stub.write_text(json.dumps({"type": "agy_meta", "conversation_id": "conv-web-stub"}) + "\n", encoding="utf-8")

    brain_log = agy_home / "brain" / "conv-web-stub" / ".system_generated" / "logs"
    brain_log.mkdir(parents=True)
    (brain_log / "transcript.jsonl").write_text(
        json.dumps({"type": "PLANNER_RESPONSE", "status": "DONE", "content": "web-stub-refreshed"}) + "\n",
        encoding="utf-8",
    )

    resolved = _resolve_session_file(str(stub))
    assert resolved == str(stub)
    assert "web-stub-refreshed" in Path(resolved).read_text(encoding="utf-8")


def test_resolve_session_file_resolves_inactive_link_from_issue_url_target(isolated_config, tmp_path, monkeypatch):
    import json, sqlite3
    from pathlib import Path
    from workagent import store_sqlite as sq, store as _store
    from workagent.web_runs_routes import _resolve_session_file

    db = sq.db_path()
    sq.init_db(db)
    wt = tmp_path / "wt-web-inact"
    wt.mkdir()
    _store.record_link(
        "github:o/r#88",
        {
            "worktree": str(wt),
            "branch": "feat/88",
            "repo": "/tmp/r",
            "issue_url": "https://github.com/o/r/issues/88",
        },
    )
    _store.set_worktree_active("github:o/r#88", False)

    agy_home = tmp_path / "antigravity"
    agy_home.mkdir()
    monkeypatch.setenv("ANTIGRAVITY_HOME", str(agy_home))
    sum_db = agy_home / "conversation_summaries.db"
    with sqlite3.connect(sum_db) as conn:
        conn.execute("CREATE TABLE conversation_summaries (conversation_id TEXT, workspace_uris TEXT, last_modified_time TEXT)")
        conn.execute(
            "INSERT INTO conversation_summaries VALUES (?, ?, ?)",
            ("conv-web-inact-88", json.dumps([wt.resolve().as_uri()]), "2099-01-01T00:00:00+00:00"),
        )
    brain_log = agy_home / "brain" / "conv-web-inact-88" / ".system_generated" / "logs"
    brain_log.mkdir(parents=True)
    (brain_log / "transcript.jsonl").write_text('{"event":"web_inact_88"}\n', encoding="utf-8")

    rid = sq.insert_run(
        db, "start", ["https://github.com/o/r/issues/88"], None,
        worktree_ref=None, harness_name="agy", file_path="", state="running",
    )
    resolved = _resolve_session_file("", run_id=rid)
    assert resolved and resolved.endswith(".jsonl")
    assert "web_inact_88" in Path(resolved).read_text(encoding="utf-8")




def test_get_run_includes_spawned_runs_for_orchestrator(isolated_config, tmp_path):
    from fastapi.testclient import TestClient
    from workagent import store as _store, store_sqlite as sq, webapp

    db = sq.db_path()
    sq.init_db(db)
    wt1 = tmp_path / "wt-1"
    wt2 = tmp_path / "wt-2"
    wt1.mkdir()
    wt2.mkdir()
    _store.record_link(
        "github:o/r#201",
        {"worktree": str(wt1), "branch": "feat/201-auth", "repo": "/tmp/r"},
    )
    _store.record_link(
        "github:o/r#202",
        {"worktree": str(wt2), "branch": "feat/202-billing", "repo": "/tmp/r"},
    )

    parent_id = sq.insert_run(
        db, "orchestrate", ["--prompt", "split auth and billing"], 0,
        harness_name="omp", state="finished",
    )
    child1_id = sq.insert_run(
        db, "start", ["github:o/r#201"], None,
        worktree_ref="github:o/r#201", harness_name="omp", state="running",
        parent_run_id=parent_id,
    )
    child2_id = sq.insert_run(
        db, "start", ["github:o/r#202"], 0,
        worktree_ref="github:o/r#202", harness_name="agy", state="finished",
        parent_run_id=parent_id,
    )

    client = TestClient(webapp.create_app(tmp_path, "127.0.0.1", 8000, {"127.0.0.1", "testserver"}))
    res = client.get(f"/api/runs/db-{parent_id}")
    assert res.status_code == 200, res.text
    body = res.json()
    spawned = body.get("spawned_runs")
    assert isinstance(spawned, list) and len(spawned) == 2
    by_id = {item["id"]: item for item in spawned}
    assert by_id[f"db-{child1_id}"]["worktree_ref"] == "github:o/r#201"
    assert by_id[f"db-{child1_id}"]["branch"] == "feat/201-auth"
    assert by_id[f"db-{child1_id}"]["state"] == "unknown"
    assert by_id[f"db-{child1_id}"]["harness_name"] == "omp"
    assert by_id[f"db-{child2_id}"]["worktree_ref"] == "github:o/r#202"
    assert by_id[f"db-{child2_id}"]["branch"] == "feat/202-billing"
    assert by_id[f"db-{child2_id}"]["state"] == "succeeded"
    assert by_id[f"db-{child2_id}"]["harness_name"] == "agy"


def test_get_run_dedupes_spawned_runs_by_step_index(isolated_config, tmp_path):
    """Flow steps sharing the same step_index collapse to the latest run (#350)."""
    from fastapi.testclient import TestClient
    from workagent import store_sqlite as sq, webapp

    db = sq.db_path()
    sq.init_db(db)
    parent_id = sq.insert_run(
        db, "flow", ["run", "workagent_start_to_cleanup", "github:o/r#315"], 0,
        harness_name="gmd", state="finished",
    )
    # Three runs all claiming step_index=0 (e.g. inherited WORKAGENT_STEP_INDEX).
    sq.insert_run(
        db, "start", ["github:o/r#315"], 2,
        harness_name="agy", state="failed",
        parent_run_id=parent_id, step_index=0,
    )
    sq.insert_run(
        db, "start", ["github:o/r#315"], 0,
        harness_name="gmd", state="finished",
        parent_run_id=parent_id, step_index=0,
    )
    latest_start_id = sq.insert_run(
        db, "start", ["github:o/r#315"], 0,
        harness_name="gmd", state="finished",
        parent_run_id=parent_id, step_index=0,
    )
    review_id = sq.insert_run(
        db, "review", ["github:o/r#315"], 0,
        harness_name="gmd", state="finished",
        parent_run_id=parent_id, step_index=1,
    )

    client = TestClient(webapp.create_app(tmp_path, "127.0.0.1", 8000, {"127.0.0.1", "testserver"}))
    res = client.get(f"/api/runs/db-{parent_id}")
    assert res.status_code == 200, res.text
    spawned = res.json().get("spawned_runs")
    assert isinstance(spawned, list) and len(spawned) == 2
    assert spawned[0]["id"] == f"db-{latest_start_id}"
    assert spawned[0]["step_index"] == 0
    assert spawned[0]["harness_name"] == "gmd"
    assert spawned[0]["state"] == "succeeded"
    assert spawned[1]["id"] == f"db-{review_id}"
    assert spawned[1]["step_index"] == 1


def test_create_run_appends_no_tty_for_headless_prodtest_and_start(isolated_config, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from workagent import web_runs_routes, webapp

    captured: list[list[str]] = []

    def fake_spawn(run, registry):
        captured.append(list(run.argv))
        registry.release_target(run)

    monkeypatch.setattr(web_runs_routes, "_spawn", fake_spawn)
    client = TestClient(webapp.create_app(tmp_path, "127.0.0.1", 8000, {"127.0.0.1", "testserver"}))

    # prodtest plan --launch without --no-tty -> server injects --no-tty (issue #297)
    res = client.post("/api/runs", json={
        "command": "prodtest",
        "args": ["plan", "jira:IPG-1153@projectx", "--launch"],
        "confirm": True,
    })
    assert res.status_code == 202, res.text
    assert "--no-tty" in captured[-1]

    # prodtest plan --launch --no-tty -> not duplicated
    res = client.post("/api/runs", json={
        "command": "prodtest",
        "args": ["plan", "jira:IPG-1154@projectx", "--launch", "--no-tty"],
        "confirm": True,
    })
    assert res.status_code == 202, res.text
    assert captured[-1].count("--no-tty") == 1

    # prodtest plan preview (no --launch) -> no --no-tty injected
    res = client.post("/api/runs", json={
        "command": "prodtest",
        "args": ["plan", "jira:IPG-1155@projectx"],
        "confirm": True,
    })
    assert res.status_code == 202, res.text
    assert "--no-tty" not in captured[-1]

    # prodtest run --launch -> server injects --no-tty
    res = client.post("/api/runs", json={
        "command": "prodtest",
        "args": ["run", "jira:IPG-1156@projectx", "--launch"],
        "confirm": True,
    })
    assert res.status_code == 202, res.text
    assert "--no-tty" in captured[-1]

    # leading -v before prodtest plan --launch -> still injects --no-tty
    res = client.post("/api/runs", json={
        "command": "prodtest",
        "args": ["-v", "plan", "jira:IPG-1157@projectx", "--launch"],
        "confirm": True,
    })
    assert res.status_code == 202, res.text
    assert "--no-tty" in captured[-1]

    # start --launch -> server injects --no-tty; start --terminal -> no --no-tty
    res = client.post("/api/runs", json={
        "command": "start",
        "args": ["github:o/r#301", "--launch"],
        "confirm": True,
    })
    assert res.status_code == 202, res.text
    assert "--no-tty" in captured[-1]

    res = client.post("/api/runs", json={
        "command": "start",
        "args": ["github:o/r#302", "--terminal"],
        "confirm": True,
    })
    assert res.status_code == 202, res.text
    assert "--no-tty" not in captured[-1]
