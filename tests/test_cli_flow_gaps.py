"""Final-review gap tests: F3 tagging, F4 cleanup banned flag, F6/F7 flows."""
from __future__ import annotations


def _invoke(args, monkeypatch):
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401  (register commands)
    import workagent.cli_flow as cli_mod
    return CliRunner().invoke(cli_mod.app, args)


def test_run_rejects_steps_cleanup_banned_flag(tmp_path, monkeypatch):
    """F4: --steps cannot smuggle hard_delete past the cleanup ban."""
    tpl = {"label": "e2e", "name": "E2E",
           "steps": [{"kind": "start"}, {"kind": "review"},
                     {"kind": "fix_comments"}, {"kind": "cleanup"}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.get_action", lambda l: {"label": l})
    created = []
    monkeypatch.setattr("workagent.store.create_flow",
                        lambda **f: created.append(f) or {"id": 1, **f})
    res = _invoke(["flow", "run", "e2e", "jira:X-1",
                   "--steps", '[{"kind": "start"}, {"kind": "review"}, {"kind": "fix_comments"}, {"kind": "cleanup", "config": {"hard_delete": true}}]'],
                  monkeypatch)
    assert res.exit_code == 2, res.output
    assert created == []


def test_run_rejects_review_cleanup_when_then_fix_comments_disabled(tmp_path, monkeypatch):
    """flow run rejects disabling then_fix_comments on review when cleanup follows without fix_comments."""
    tpl = {"label": "rc", "name": "RC",
           "steps": [{"kind": "start"}, {"kind": "review"}, {"kind": "cleanup"}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.get_action", lambda l: {"label": l})
    monkeypatch.setattr("workagent.store.list_flows", lambda **k: [])
    created = []
    monkeypatch.setattr("workagent.store.create_flow",
                        lambda **f: created.append(f) or {"id": 1, **f})
    res = _invoke(["flow", "run", "rc", "jira:X-1",
                   "--steps", '[{"kind": "start"}, {"kind": "review", "config": {"then_fix_comments": false}}, {"kind": "cleanup"}]'],
                  monkeypatch)
    assert res.exit_code == 2, res.output
    assert created == []


def test_tag_flow_run_stamps_newest(tmp_path, monkeypatch):
    """F3: the just-minted step run is stamped when no row owns a transcript."""
    import workagent.cli_flow as m
    import workagent.store_sqlite as sq
    # runs_for_worktree is ORDER BY id DESC: the just-minted step row is first.
    runs = [{"id": 2, "worktree_ref": "wt-1", "file_path": ""},
            {"id": 1, "worktree_ref": "wt-1", "file_path": ""}]
    monkeypatch.setattr(sq, "runs_for_worktree", lambda db, ref, **k: list(runs))
    stamped = {}
    monkeypatch.setattr(sq, "set_run_flow_id",
                        lambda db, rid, flow_id: stamped.update({rid: flow_id}))
    m._tag_flow_run("wt-1", 9)
    assert stamped == {2: 9}


def test_tag_flow_run_prefers_transcript_owner(tmp_path, monkeypatch, isolated_config):
    """Attempt rows are newer but transcriptless: tag the execution row."""
    import workagent.cli_flow as m
    from workagent import store, store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
                     " VALUES ('wt-1', '/tmp/w', 'b', NULL, '2026-01-01', '{}')")
    flow = store.create_flow(template_label="t", worktree_ref="wt-1",
                             repo_snapshot={}, effective_steps=[])
    transcript = str(sq.session_file_path("rev-1", "omp", branch="b",
                                         session_type="review"))
    launch = sq.insert_run(db, "review", ["wt-1"], 0, worktree_ref="wt-1",
                           harness_name="omp", initiator_command="review",
                           prompt="p", file_path=transcript,
                           session_type="review")
    # Headless validation attempts: attributed, no transcript of their own.
    sq.insert_run(db, "review", ["wt-1"], 0, worktree_ref="wt-1",
                  output=["harness command: omp"],
                  continued_from_run_id=launch)
    sq.insert_run(db, "review", ["wt-1"], 1, worktree_ref="wt-1",
                  output=["harness command: omp"],
                  continued_from_run_id=launch)
    m._tag_flow_run("wt-1", flow["id"])
    rows = {r["id"]: r for r in sq.list_runs(db, limit=100,
                                             include_deleted_worktrees=True)}
    assert rows[launch]["flow_id"] == flow["id"]
    assert rows[launch]["metadata"]["flow_id"] == flow["id"]
    attempts = [r for rid, r in rows.items() if rid != launch]
    assert len(attempts) == 2
    assert all(r["flow_id"] is None and "flow_id" not in r["metadata"]
               for r in attempts)


def test_tag_flow_run_never_steals_another_flows_run(tmp_path, isolated_config):
    """A no-harness step tags its own row, not an earlier flow's transcript."""
    import workagent.cli_flow as m
    from workagent import store, store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
                     " VALUES ('wt-1', '/tmp/w', 'b', NULL, '2026-01-01', '{}')")
    flow1 = store.create_flow(template_label="t", worktree_ref="wt-1",
                              repo_snapshot={}, effective_steps=[])
    flow2 = store.create_flow(template_label="t", worktree_ref="wt-1",
                              repo_snapshot={}, effective_steps=[])
    transcript = str(sq.session_file_path("rev-1", "omp", branch="b",
                                         session_type="review"))
    review = sq.insert_run(db, "review", ["wt-1"], 0, worktree_ref="wt-1",
                           harness_name="omp", initiator_command="review",
                           prompt="p", file_path=transcript,
                           session_type="review")
    sq.set_run_flow_id(db, review, flow1["id"])
    # Flow 2's cleanup/sync step launches no harness: transcriptless row.
    step = sq.insert_run(db, "flow step sync", ["sync", "wt-1"], 0,
                         worktree_ref="wt-1", initiator_command="flow step sync",
                         session_type="flow", flow_id=flow2["id"],
                         metadata={"origin": "flow-step", "flow_id": flow2["id"],
                                   "step": "sync"})
    m._tag_flow_run("wt-1", flow2["id"])
    kept = sq.get_run(db, review)
    assert kept["flow_id"] == flow1["id"]
    assert kept["metadata"]["flow_id"] == flow1["id"]
    tagged = sq.get_run(db, step)
    assert tagged["flow_id"] == flow2["id"]
    assert tagged["metadata"]["flow_id"] == flow2["id"]


def test_tag_flow_run_respects_metadata_only_pause_row(tmp_path, isolated_config):
    """A terminal pause row owns its flow through metadata alone.

    `persist_terminal_pause` writes metadata.flow_id while the column stays
    NULL, so a later flow must not re-stamp that row; a row whose metadata
    names the current flow is owned and gains the column.
    """
    import workagent.cli_flow as m
    from workagent import store, store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
                     " VALUES ('wt-1', '/tmp/w', 'b', NULL, '2026-01-01', '{}')")
    flow1 = store.create_flow(template_label="t", worktree_ref="wt-1",
                              repo_snapshot={}, effective_steps=[])
    flow2 = store.create_flow(template_label="t", worktree_ref="wt-1",
                              repo_snapshot={}, effective_steps=[])
    transcript = str(sq.session_file_path("pause-1", "omp", branch="b",
                                         session_type="start"))
    pause = sq.insert_run(db, "harness", ["wt-1"], 0, worktree_ref="wt-1",
                          harness_name="omp", initiator_command="harness",
                          prompt="p", file_path=transcript,
                          metadata={"flow_id": flow1["id"],
                                    "mode": "flow-terminal"})
    step = sq.insert_run(db, "flow step sync", ["sync", "wt-1"], 0,
                         worktree_ref="wt-1", initiator_command="flow step sync",
                         session_type="flow",
                         metadata={"origin": "flow-step",
                                   "flow_id": flow2["id"], "step": "sync"})
    m._tag_flow_run("wt-1", flow2["id"])
    kept = sq.get_run(db, pause)
    assert kept["flow_id"] is None
    assert kept["metadata"]["flow_id"] == flow1["id"]
    tagged = sq.get_run(db, step)
    assert tagged["flow_id"] == flow2["id"]
    assert tagged["metadata"]["flow_id"] == flow2["id"]


def test_run_fresh_by_default_creates_new_row(tmp_path, monkeypatch):
    """Fresh is now default: flow run creates a new flow row without --resume."""
    import workagent.cli_flow as cli_mod
    tpl = {"label": "e2e", "name": "E2E",
           "steps": [{"kind": "start", "config": {"preview": True}}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.get_action", lambda l: {"label": l})
    existing = {"id": 7, "template_label": "e2e", "worktree_ref": "",
                "repo_snapshot": {"launch_ref": "jira:X-1"},
                "status": "paused", "current_step": 0, "step_results": []}
    monkeypatch.setattr("workagent.store.list_flows", lambda **k: [existing])
    created = []
    monkeypatch.setattr("workagent.store.create_flow",
                        lambda **f: created.append(f) or {"id": 8, **f,
                            "status": "pending", "current_step": 0,
                            "step_results": [], "repo_snapshot": {}})
    monkeypatch.setattr("workagent.store.update_flow",
                        lambda fid, **f: {"id": fid, **f})
    monkeypatch.setattr(cli_mod, "_run_start_step",
                        lambda *a, **k: {"key": "", "preview": True,
                                         "command": "workagent start ..."})
    monkeypatch.setattr(cli_mod, "_resolve_ref",
                        lambda *a, **k: ("", {}, {"kind": "issue"}))
    res = _invoke(["flow", "run", "e2e", "jira:X-1"],
                  monkeypatch)
    assert res.exit_code == 0, res.output
    assert len(created) == 1


def test_release_lock_skip_returns_skipped(tmp_path, monkeypatch):
    """F6: a locked repo short-circuits the release step (no runner call)."""
    import workagent.cli_flow as m
    import workagent.cli_release as r
    import workagent.release_lock as lk
    import workagent.release_util as ut
    monkeypatch.setattr(ut, "worktree_base", lambda: "/tmp/wtbase")
    monkeypatch.setattr(lk, "lock_path", lambda base, repo: f"{base}/{repo}")
    monkeypatch.setattr(lk, "locked", lambda lock: True)
    calls = []
    monkeypatch.setattr(r, "run_release",
                        lambda *a, **k: calls.append((a, k)) or {"merged": True})
    out = m._run_release_step({"repo": "myrepo"}, {}, False)
    assert out.get("skipped") == "release-locked"
    assert calls == []


def test_pre_post_ordering_with_deferred_pre(tmp_path, monkeypatch,
                                             isolated_config):
    """F6: pre runs (deferred until Start mints the worktree), then post."""
    import workagent.cli_flow as cli_mod
    tpl = {"label": "e2e", "name": "E2E", "pre_execution": "make lint",
           "post_execution": "make test",
           "steps": [{"kind": "start"}, {"kind": "cleanup"}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.get_action", lambda l: {"label": l})
    monkeypatch.setattr("workagent.store.list_flows", lambda **k: [])
    monkeypatch.setattr("workagent.store.create_flow",
                        lambda **f: {"id": 5, "template_label": "e2e",
                                     "worktree_ref": "", "repo_snapshot": {},
                                     "status": "pending", "current_step": 0,
                                     "step_results": []})
    states = {}
    monkeypatch.setattr("workagent.store.update_flow",
                        lambda fid, **f: states.update(f) or {"id": fid, **f})
    monkeypatch.setattr("workagent.store.load_repos", lambda: {})
    links = {"wt-1": {"worktree": "/tmp/wt-1",
                      "repo": "r", "branch": "b"}}
    seen = {"n": 0}

    # NB: _resolve_ref is mocked (no load_links there); the first three real
    # load_links calls are the snapshot seed + resume backfill (both
    # include_deleted=True) + the pre-step read — all must see no link so
    # pre stays deferred until the start step mints the worktree.
    def _links(*a, **k):
        seen["n"] += 1
        return {} if seen["n"] <= 3 else links
    monkeypatch.setattr("workagent.store.load_links", _links)
    order = []
    monkeypatch.setattr(cli_mod, "_run_repo_command",
                        lambda repo, phase, cmd, cwd: order.append(phase))
    monkeypatch.setattr(cli_mod, "_run_start_step",
                        lambda *a, **k: {"key": "wt-1", "status": "started"})
    monkeypatch.setattr(cli_mod, "_run_cleanup_step",
                        lambda *a, **k: {"status": "cleaned"})
    monkeypatch.setattr(cli_mod, "_resolve_ref",
                        lambda *a, **k: ("", {}, {"kind": "issue"}))
    res = _invoke(["flow", "run", "e2e", "jira:X-1", "--json"],
                  monkeypatch)
    assert res.exit_code == 0, res.output
    assert order == ["pre-execution", "post-execution"]


def test_soft_delete_hides_flow_undelete_restores(tmp_path, monkeypatch):
    """F6: soft-deleted worktrees hide their flows; undelete restores."""
    from workagent import store_flows as sf
    db = tmp_path / "state.db"
    monkeypatch.setattr("workagent.store_sqlite.db_path", lambda: db)
    import workagent.store_sqlite as sq
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
            " VALUES ('wt-1', '/tmp/wt-1', 'b', NULL, '2026-01-01', '{}')")
    sf.create_template(db, name="E2E",
                       steps='[{"kind": "start"}, {"kind": "cleanup"}]')
    sf.create_flow(db, template_label="e2e", worktree_ref="wt-1")
    assert len(sf.list_flows(db)) == 1
    sq.soft_delete_worktree(db, "wt-1")
    assert sf.list_flows(db) == []
    assert len(sf.list_flows(db, include_deleted_worktrees=True)) == 1
    sq.undelete_worktree(db, "wt-1")
    assert len(sf.list_flows(db)) == 1

def test_terminal_start_forwards_repo_flags(monkeypatch):
    """Terminal/manual start+review steps must carry --repo/--related-repo.

    Regression: the spawned terminal ran bare `workagent start <ref>`,
    so a multi-repo tracker (jira:IPG → 5 repos) errored with
    "linked to multiple repos" even though the step config picked one.
    """
    import workagent.cli  # noqa: F401  (register commands)
    import workagent.cli_flow as m
    spawned = {}
    monkeypatch.setattr("workagent.cli_harness.spawn_in_terminal",
                        lambda cmd, cwd="": spawned.update(cmd=cmd) or 4242)
    out = m._run_start_step(
        "jira:IPG-1052", "",
        {"terminal": True, "repo": "projectx",
         "related_repo": ["ipg-commons"]}, False)
    assert out["preview"] is True and out["terminal_pid"] == 4242
    assert "--repo projectx" in spawned["cmd"]
    assert "--related-repo ipg-commons" in spawned["cmd"]
    out = m._run_start_step("jira:IPG-1052", "", {"preview": True}, False)
    assert out["preview"] is True and "manual_args" in out
    out = m._run_review_step(
        "wt-1", {"terminal": True, "repo": "projectx",
                 "use_review_session": True}, True, False)
    assert "--repo projectx" in out["command"]
    assert "--fix-comments" in out["command"]
    assert "--use-review-session" in out["command"]


def test_terminal_spawn_appends_terminal_flag(monkeypatch):
    """Terminal steps must spawn with --terminal so the child really runs.

    Regression: the flow spawned `workagent start <ref> --repo …` without
    --terminal, so the child ran its preview branch and only printed the
    harness command — the opened terminal never launched the agent.
    sync/cleanup/release have no --terminal flag: they degrade to a
    manual pause with the command printed.
    """
    import workagent.cli  # noqa: F401  (register commands)
    import workagent.cli_flow as m
    import workagent.cli_flow_util as u
    spawned = {}
    monkeypatch.setattr("workagent.cli_harness.spawn_in_terminal",
                        lambda cmd, cwd="": spawned.update(cmd=cmd) or 4242)
    out = m._run_start_step("jira:IPG-1052", "",
                            {"terminal": True, "repo": "projectx"}, False)
    assert out["terminal_pid"] == 4242
    assert spawned["cmd"].rstrip().endswith("--terminal")
    assert "--repo projectx" in spawned["cmd"]
    out = m._run_review_step("wt-1", {"terminal": True}, False, False)
    assert out["command"].rstrip().endswith("--terminal")
    out = u.spawn_terminal_step("sync", ["wt-1"], "")
    assert "--terminal" not in out["command"]
    assert out["command"].endswith("workagent sync wt-1")
    out = u.spawn_terminal_step("cleanup", ["wt-1"], "")
    assert "--terminal" not in out["command"]
    out = u.spawn_terminal_step("release", ["myrepo"], "")
    assert "--terminal" not in out["command"]


def test_terminal_spawn_mints_scope(monkeypatch, tmp_path):
    """Option A: the detached spawn mints the transcript scope pre-spawn.

    Regression: the paused step result held only the terminal pid, so the
    harness-minted .jsonl in the detached terminal was unreachable from
    the flow row. Now `session_scope`/`session_dir` ride on the outcome.
    """
    import workagent.cli_flow_util as u
    monkeypatch.setattr("workagent.store_sqlite.db_path", lambda: tmp_path / "s.db")
    monkeypatch.setattr("workagent.store.config_dir",
                        lambda: tmp_path / "cfg")
    monkeypatch.setattr("workagent.cli_harness.spawn_in_terminal",
                        lambda cmd, cwd="": 4242)
    out = u.spawn_terminal_step("start", ["jira:X-1"], "",
                                branch="feat/x", harness="omp")
    scope = out["session_scope"]
    assert scope.endswith(".jsonl") and "feat" in out["session_dir"]
    from pathlib import Path as _P
    assert _P(out["session_dir"]).is_dir()
    assert not _P(scope).exists()  # never pre-touched


def test_review_step_accepts_suffixed_key_from_skip_adopt(tmp_path, monkeypatch):
    """Skipped-start adopt hands review a `key@repo` link key, not a ref.

    Regression (flow run 4c9ec22baa): `_run_review_step` received
    `jira:IPG-1052@projectx`, `refs.parse_ref` rejected it, and the error
    handler itself crashed on a missing `HarnessError` import.
    """
    import workagent.cli_flow_run as r
    assert hasattr(r, "HarnessError")
    import workagent.cli_flow as m
    import workagent.cli_flow_util as u
    monkeypatch.setattr(m, "_resolve_ref",
                        lambda ref: ("jira:X-1@myrepo", {"worktree": "/tmp/wt"}, {}))
    key, adopted = u.adopt_skipped_start_key(m._resolve_ref, "jira:X-1", "")
    assert key == "jira:X-1@myrepo"
    assert adopted == {"worktree": "/tmp/wt"}


def test_review_key_for_reuses_soft_deleted_row(tmp_path, monkeypatch):
    """A cleanup soft-delete must not make review INSERT a colliding row.

    Regression (run 4c9ec22baa follow-up): `_review_key_for` used the live
    link view, missed the soft-deleted row for the same path/(repo,
    branch), and `record_link` INSERTed a second row → UNIQUE
    (repo_key, branch) violation. Deleted rows are now visible to the
    key builder, and re-recording clears `deleted_at`.
    """
    import workagent.cli_review as r
    import workagent.store as s
    import workagent.store_sqlite as sq
    db = tmp_path / "s.db"
    monkeypatch.setattr("workagent.store_sqlite.db_path", lambda: db)
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO repos (key_ref, path, name) VALUES ('myrepo', 'myrepo', 'myrepo')")
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload, deleted_at)"
            " VALUES ('jira:X-1@myrepo', '/tmp/wt-x', 'b', 'myrepo', '2026-01-01', '{}', '2026-01-02')")
    assert r._review_key_for("https://x/mr/1", "/tmp/wt-x", "b",
                             repo="myrepo") == "jira:X-1@myrepo"
    s.record_link("jira:X-1@myrepo", {"pr_url": "https://x/mr/1"})
    row = s.load_links(include_deleted=True).get("jira:X-1@myrepo", {})
    assert row.get("deleted_at") in (None, "")
    assert row.get("pr_url") == "https://x/mr/1"
    # `_ensure_branch_worktree` reuses the same deleted row instead of
    # INSERTing a branch-name row that collides on UNIQUE(repo, branch).
    import pathlib as _pl
    wt = _pl.Path("/tmp/wt-x"); wt.mkdir(exist_ok=True)
    monkeypatch.setattr("workagent.worktrees.is_valid_worktree",
                        lambda p: _pl.Path(p).is_dir())
    key, _w, _b = r._ensure_branch_worktree(_pl.Path("myrepo"), "b",
                                            "main", "https://x/mr/1")
    assert key == "jira:X-1@myrepo"
def test_adopt_terminal_transcript_resolves_minted(tmp_path, monkeypatch):
    """Resume re-resolves the detached terminal's minted .jsonl."""
    import workagent.cli_flow_util as u
    import workagent.store_sqlite as sq
    db = tmp_path / "s.db"
    monkeypatch.setattr("workagent.store_sqlite.db_path", lambda: db)
    monkeypatch.setattr("workagent.store.config_dir",
                        lambda: tmp_path / "cfg")
    scope_file, scope_dir = u.mint_terminal_scope("start", branch="feat/x")
    assert u.adopt_terminal_transcript(scope_file, 1) == ""  # nothing yet
    from pathlib import Path as _P
    minted = _P(scope_dir) / "minted.jsonl"
    minted.write_text('{"x": 1}\n')
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
            " VALUES ('wt-1', '/tmp/wt', 'b', NULL, '2026-01-01', '{}')")
    rid = sq.insert_run(db, "start", ["wt-1"], 0, worktree_ref="wt-1",
                        harness_name="omp", initiator_command="start",
                        prompt="p", file_path=scope_file,
                        session_type="start", state="preview")
    assert u.adopt_terminal_transcript(scope_file, rid) == str(minted)
    row = sq.get_run(db, rid, include_deleted_worktrees=True)
    assert (row or {}).get("file_path") == str(minted)


def test_backfill_terminal_transcripts_sees_pause_row_past_run_cap(tmp_path,
                                                                   monkeypatch):
    """The resume backfill is worktree-scoped and uncapped.

    A flow's pause row must be found even once 1000+ newer runs exist,
    otherwise the resume proceeds from the stale pre-mint path instead of
    adopting the detached terminal's minted transcript.
    """
    import workagent.cli_flow_util as u
    import workagent.store_sqlite as sq
    db = tmp_path / "s.db"
    monkeypatch.setattr("workagent.store_sqlite.db_path", lambda: db)
    monkeypatch.setattr("workagent.store.config_dir", lambda: tmp_path / "cfg")
    scope_file, scope_dir = u.mint_terminal_scope("start", branch="feat/cap")
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
            " VALUES ('wt-cap', '/tmp/wt', 'b', NULL, '2026-01-01', '{}')")
    pause = sq.insert_run(db, "flow step start", ["start", "wt-cap"], 2,
                          worktree_ref="wt-cap", file_path=scope_file,
                          session_type="flow", state="finished",
                          metadata={"flow_id": 7, "mode": "flow-terminal"})
    with sq.connect(db) as conn:
        # Older than list_runs' newest-1000 window: the pause row is id 1.
        conn.executemany(
            "INSERT INTO runs (command, args, exit_code, created_at, worktree_ref)"
            " VALUES ('flow step review', '[]', 0, '2026-01-02', 'wt-cap')",
            [() for _ in range(1001)])
    from pathlib import Path as _P
    minted = _P(scope_dir) / "minted.jsonl"
    minted.write_text('{"x": 1}\n')
    u.backfill_terminal_transcripts(7, "wt-cap", "wt-cap")
    row = sq.get_run(db, pause, include_deleted_worktrees=True)
    assert (row or {}).get("file_path") == str(minted)


def test_flow_step_failure_prints_error_to_stderr(tmp_path, monkeypatch):
    """Issue #243: a failing flow step must print the error to stderr so
    CLI and Web UI output logs show why the step failed."""
    from workagent.errors import HarnessError
    import workagent.cli_flow as cli_mod

    db = tmp_path / "state.db"
    monkeypatch.setattr("workagent.store_sqlite.db_path", lambda: db)
    import workagent.store_sqlite as sq
    sq.init_db(db)
    from workagent import store_flows as sf
    sf.create_template(db, name="E2E", steps='[{"kind": "start"}]')

    def _boom(*a, **k):
        raise HarnessError("git-wt failed: boom")

    monkeypatch.setattr(cli_mod, "_run_start_step", _boom)
    monkeypatch.setattr(cli_mod, "_resolve_ref",
                        lambda *a, **k: ("", {}, {"kind": "issue"}))
    res = _invoke(["flow", "run", "e2e", "jira:X-1"], monkeypatch)
    assert res.exit_code == 1
    assert "start step failed: git-wt failed: boom" in res.output


def test_flow_start_step_backfills_worktree_ref_while_running(tmp_path, monkeypatch):
    """Issue #246: while a flow's start step is still running (inside harness),
    flows.worktree_ref and parent/step runs.worktree_ref must already be populated
    right after store.record_link so WorktreeDetail shows active flow steps and
    Runs/Flows lists are not empty."""
    import json
    import workagent.cli_flow as cli_mod
    import workagent.cli_start as start_mod
    import workagent.gitsmith as gitsmith_mod
    import workagent.refs as refs_mod
    import workagent.repos as repos_mod
    import workagent.store as store
    import workagent.store_flows as sf
    import workagent.store_sqlite as sq

    db = tmp_path / "state.db"
    monkeypatch.setattr("workagent.store_sqlite.db_path", lambda: db)
    for var in ("WORKAGENT_RUN_ID", "WORKAGENT_PARENT_RUN_ID",
                "WORKAGENT_STEP_RUN_ID", "WORKAGENT_FLOW_ID"):
        monkeypatch.delenv(var, raising=False)
    sq.init_db(db)
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    wt_dir = tmp_path / "wt-246"
    wt_dir.mkdir()
    sf.create_template(db, name="E2E",
                       steps=json.dumps([{"kind": "start", "config": {"repo": str(repo_dir)}}]))

    monkeypatch.setattr(cli_mod, "_resolve_ref",
                        lambda *a, **k: ("", {}, {"kind": "issue"}))
    monkeypatch.setattr(refs_mod, "fetch_issue",
                        lambda parsed, **k: {"title": "Fix bug", "body": "desc", "id": "246",
                                             "url": "https://github.com/o/r/issues/246"})
    monkeypatch.setattr(repos_mod, "resolve_repo", lambda *a, **k: repo_dir)
    monkeypatch.setattr(repos_mod, "register_repo", lambda *a, **k: None)
    monkeypatch.setattr(repos_mod, "default_branch", lambda *a, **k: "main")
    monkeypatch.setattr(gitsmith_mod, "start_worktree",
                        lambda *a, **k: {"worktree_path": str(wt_dir), "branch": "246--fix-bug"})
    monkeypatch.setattr(start_mod, "_start_post_status", lambda *a, **k: None)

    observed: dict = {}

    def _fake_harness(*args, **kwargs):
        flows = store.list_flows()
        observed["flow_refs"] = [f.get("worktree_ref") for f in flows]
        runs = sq.list_runs(db, include_output=False)
        observed["run_refs"] = [(r.get("command"), r.get("worktree_ref")) for r in runs]

    monkeypatch.setattr(start_mod, "_run_harness", _fake_harness)
    res = _invoke(["flow", "run", "e2e", "https://github.com/o/r/issues/246"], monkeypatch)
    assert res.exit_code == 0, res.output
    assert observed["flow_refs"] == ["github:o/r#246"]
    assert observed["run_refs"]
    assert all(wref == "github:o/r#246" for _, wref in observed["run_refs"]), observed["run_refs"]


def test_web_run_summary_refreshes_worktree_ref_from_db(tmp_path, monkeypatch):
    """Issue #246: live web Registry Run spawned with empty db_worktree_ref/worktree
    must pick up worktree_ref and worktree path once SQLite is backfilled."""
    import workagent.store as store
    import workagent.store_sqlite as sq
    from workagent import web_runs

    db = tmp_path / "state.db"
    monkeypatch.setattr("workagent.store_sqlite.db_path", lambda: db)
    for var in ("WORKAGENT_RUN_ID", "WORKAGENT_PARENT_RUN_ID",
                "WORKAGENT_STEP_RUN_ID", "WORKAGENT_FLOW_ID"):
        monkeypatch.delenv(var, raising=False)
    sq.init_db(db)
    store.record_link("github:o/r#246", {
        "worktree": "/tmp/wt-246", "branch": "246--fix", "repo": "/tmp/repo",
    })
    rid = sq.insert_run(db, "flow", ["run", "e2e", "https://github.com/o/r/issues/246"], None,
                        worktree_ref=None, state="running")
    run = web_runs.Run(
        id="live-1", command="flow", args=["run", "e2e", "https://github.com/o/r/issues/246"],
        target="flow:e2e", state="running", worktree="", db_run_id=rid, db_worktree_ref="",
    )
    sq.adopt_run(db, rid, worktree_ref="github:o/r#246")
    summary = web_runs._summary(run)
    assert run.db_worktree_ref == "github:o/r#246"
    assert summary["worktree"] == "/tmp/wt-246"


def test_resume_from_step_pads_missing_results_for_alignment(tmp_path, monkeypatch):
    """--resume --from-step N pads skipped placeholders when len(step_results) < N."""
    import json
    import workagent.cli_flow as cli_mod
    import workagent.cli_flow_run as cfr
    import workagent.store as store
    import workagent.store_flows as sf
    import workagent.store_sqlite as sq

    db = tmp_path / "state.db"
    monkeypatch.setattr("workagent.store_sqlite.db_path", lambda: db)
    for var in ("WORKAGENT_RUN_ID", "WORKAGENT_PARENT_RUN_ID",
                "WORKAGENT_STEP_RUN_ID", "WORKAGENT_FLOW_ID"):
        monkeypatch.delenv(var, raising=False)
    sq.init_db(db)
    steps = [{"kind": "sync"}, {"kind": "review"}, {"kind": "fix_comments"}]
    sf.create_template(db, name="PadFlow", steps=json.dumps(steps))
    flow = store.create_flow(
        template_label="padflow",
        worktree_ref="wt-1",
        repo_snapshot={"repo": "r1", "launch_ref": "wt-1"},
        effective_steps=steps,
    )
    store.update_flow(
        flow["id"],
        status="failed",
        current_step=0,
        step_results=[{"kind": "sync", "status": "failed", "detail": "boom"}],
    )
    monkeypatch.setattr(cfr, "_resolve_ref", lambda *a, **k: ("wt-1", {"worktree": str(tmp_path), "repo": "r1"}, {}))
    ran: list[tuple[str, bool]] = []
    monkeypatch.setattr(cfr, "_run_review_step", lambda key, cfg, fix, j: (ran.append((key, fix)), {"detail": "ok"})[1])

    res = _invoke(["flow", "run", "--resume", str(flow["id"]), "--from-step", "2"], monkeypatch)
    assert res.exit_code == 0, res.output
    assert ran == [("wt-1", True)]
    updated = store.get_flow(flow["id"], include_deleted_worktrees=True)
    assert updated is not None
    assert updated["status"] == "done"
    sr = updated["step_results"]
    assert len(sr) == 3
    assert [s["kind"] for s in sr] == ["sync", "review", "fix_comments"]
    assert sr[0]["status"] == "skipped"
    assert sr[1]["status"] == "skipped"
    assert sr[1]["detail"] == "skipped (--from-step)"
    assert sr[2]["status"] == "ok"


def test_resume_from_step_bypassing_start_adopts_key_and_backfills_transcripts(tmp_path, monkeypatch):
    """--resume --from-step 1 past a paused start step adopts worktree_ref and backfills transcripts."""
    import json
    import workagent.cli_flow_run as cfr
    import workagent.cli_flow_util as futil
    import workagent.store as store
    import workagent.store_flows as sf
    import workagent.store_sqlite as sq

    db = tmp_path / "state.db"
    monkeypatch.setattr("workagent.store_sqlite.db_path", lambda: db)
    for var in ("WORKAGENT_RUN_ID", "WORKAGENT_PARENT_RUN_ID",
                "WORKAGENT_STEP_RUN_ID", "WORKAGENT_FLOW_ID"):
        monkeypatch.delenv(var, raising=False)
    sq.init_db(db)
    steps = [{"kind": "start", "config": {"repo": "r1"}}, {"kind": "review"}]
    sf.create_template(db, name="StartThenReview", steps=json.dumps(steps))
    flow = store.create_flow(
        template_label="startthenreview",
        worktree_ref="",
        repo_snapshot={"launch_ref": "jira:X-99"},
        effective_steps=steps,
    )
    store.update_flow(
        flow["id"],
        status="paused",
        current_step=0,
        step_results=[{"kind": "start", "status": "paused", "detail": "terminal"}],
    )
    adopted_entry = {"worktree": str(tmp_path / "wt-99"), "repo": "r1"}
    monkeypatch.setattr(cfr, "_resolve_ref", lambda *a, **k: ("", {}, {"kind": "issue"}))
    monkeypatch.setattr(futil, "adopt_skipped_start_key", lambda resolver, ref, key: ("jira:X-99@r1", adopted_entry))
    backfilled: list[tuple[int, str, str]] = []
    monkeypatch.setattr(futil, "backfill_terminal_transcripts", lambda fid, key, ref: backfilled.append((fid, key, ref)))
    ran: list[tuple[str, bool]] = []
    monkeypatch.setattr(cfr, "_run_review_step", lambda key, cfg, fix, j: (ran.append((key, fix)), {"detail": "ok"})[1])

    res = _invoke(["flow", "run", "--resume", str(flow["id"]), "--from-step", "1"], monkeypatch)
    assert res.exit_code == 0, res.output
    assert ran == [("jira:X-99@r1", False)]
    assert backfilled == [(flow["id"], "jira:X-99@r1", "jira:X-99")]
    updated = store.get_flow(flow["id"], include_deleted_worktrees=True)
    assert updated is not None
    assert updated["worktree_ref"] == "jira:X-99@r1"
    assert updated["status"] == "done"


