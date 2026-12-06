from datetime import datetime, timedelta, timezone

from workagent import cli, cli_status, store, store_sqlite as sq, swr


def test_open_pr_becomes_stale_after_10m_while_merged_stays_fresh(isolated_config):
    sq.init_db(sq.db_path())
    old_20m = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat()
    open_entry = {"pr": {"state": "open", "number": 1}, "branch_tip": "a", "base_tip": "b", "checked_at": old_20m}
    merged_entry = {"pr": {"state": "merged", "number": 2}, "branch_tip": "a", "base_tip": "b", "checked_at": old_20m}
    assert cli_status._pr_freshness(open_entry, "a", "b") == "stale"
    assert cli_status._pr_freshness(merged_entry, "a", "b") == "fresh"


def test_query_pr_error_fallback_does_not_bump_checked_at(isolated_config, monkeypatch, tmp_path):
    sq.init_db(sq.db_path())
    old_ts = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    repo = str(tmp_path)
    store.cache_pr_status("feat/x", {"state": "open", "number": 9}, branch_tip="t1", base_tip="b1", repo=repo)
    with sq.connect(sq.db_path()) as conn:
        conn.execute("UPDATE pr_cache SET checked_at = ?", (old_ts,))
    monkeypatch.setattr(cli_status, "_query_pr", lambda *a, **kw: (_ for _ in ()).throw(cli_status.HarnessError("offline")))
    monkeypatch.setattr(cli_status, "_repo_default_branch", lambda _r: "main")
    monkeypatch.setattr(cli, "_git_tip", lambda _wt, ref: "t1" if ref in ("feat/x", "HEAD") else "b1")
    entry = {"repo": repo, "branch": "feat/x", "worktree": repo}
    cli_status._pr_cells(entry, refresh_pr=True)
    hit = store.lookup_pr_cache("feat/x", repo)
    assert hit is not None
    assert hit["checked_at"] == old_ts


def test_gone_worktree_ci_cache_hits_when_branch_tip_is_none(isolated_config):
    sq.init_db(sq.db_path())
    store.cache_ci_status("gone-br", "success", sha="", repo="/r")
    hit = store.lookup_pr_cache("gone-br", "/r")
    assert cli_status._ci_freshness(hit, None) == "fresh"


def test_stale_open_pr_triggers_swr_background_in_serve(isolated_config, monkeypatch, tmp_path):
    sq.init_db(sq.db_path())
    old_20m = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat()
    repo = str(tmp_path)
    store.cache_pr_status(
        "feat/swr",
        {"state": "open", "number": 5},
        tool="gh",
        base_branch="main",
        branch_tip="t1",
        base_tip="b1",
        behind=0,
        ahead=1,
        repo=repo,
    )
    with sq.connect(sq.db_path()) as conn:
        conn.execute("UPDATE pr_cache SET checked_at = ?", (old_20m,))
    kicked: list[str] = []
    monkeypatch.setattr(
        swr,
        "serve_stale_or_refresh",
        lambda stale, is_fresh, refresh, key, **kw: (kicked.append(key), (stale, True))[1],
    )
    monkeypatch.setattr(cli, "_git_tip", lambda _wt, ref: "t1" if ref in ("feat/swr", "HEAD") else "b1")
    entry = {"repo": repo, "branch": "feat/swr", "worktree": repo}
    cells = cli_status._pr_cells(entry, refresh_pr=False)
    assert cells["pr_data"]["number"] == 5
    assert len(kicked) == 1
    assert kicked[0].startswith("pr:pr:")


def test_gone_worktree_ci_cache_with_stored_sha_hits_when_branch_tip_is_none(isolated_config):
    sq.init_db(sq.db_path())
    store.cache_ci_status("gone-sha", "success", sha="deadbeef", repo="/r")
    hit = store.lookup_pr_cache("gone-sha", "/r")
    assert cli_status._ci_freshness(hit, None) == "fresh"
    assert cli_status._ci_freshness(hit, "deadbeef") == "fresh"
    assert cli_status._ci_freshness(hit, "other") == "expired"


def test_gone_worktree_reviews_cache_with_stored_sha_hits_when_branch_tip_is_none(isolated_config):
    sq.init_db(sq.db_path())
    store.cache_review_stats("gone-rev", {"reviews": 2, "unresolved": 1, "resolved": 1}, sha="deadbeef", repo="/r")
    hit = store.lookup_pr_cache("gone-rev", "/r")
    assert cli_status._reviews_freshness(hit, None) == "fresh"
    assert cli_status._reviews_freshness(hit, "deadbeef") == "fresh"
    assert cli_status._reviews_freshness(hit, "other") == "expired"


def test_gone_worktree_no_cli_fallback_does_not_bump_checked_at(isolated_config, monkeypatch, tmp_path):
    sq.init_db(sq.db_path())
    old_ts = (datetime.now(timezone.utc) - timedelta(days=40)).isoformat()
    repo = str(tmp_path)
    store.cache_pr_status(
        "feat/gone-nocli",
        {"state": "open", "number": 11, "target_branch": "main"},
        tool="gh",
        base_branch="main",
        repo=repo,
    )
    with sq.connect(sq.db_path()) as conn:
        conn.execute("UPDATE pr_cache SET checked_at = ?", (old_ts,))
    monkeypatch.setattr(cli_status, "_query_pr", lambda *a, **kw: (None, None))
    monkeypatch.setattr(cli_status, "_repo_default_branch", lambda _r: "main")
    gone_wt = str(tmp_path / "does-not-exist")
    entry = {"repo": repo, "branch": "feat/gone-nocli", "worktree": gone_wt}
    cells = cli_status._pr_cells(entry, refresh_pr=False)
    assert cells["pr_data"]["number"] == 11
    assert cells["_tool"] == "gh"
    hit = store.lookup_pr_cache("feat/gone-nocli", repo)
    assert hit is not None
    assert hit["checked_at"] == old_ts


def test_delete_worktree_row_purges_payload_repo_and_preserves_shared_bare_key(isolated_config):
    from workagent import store_links as sl

    db = sq.db_path()
    sq.init_db(db)
    # Two worktrees in different repos sharing the same branch name "shared-br";
    # repo1 is only recorded in payload["repo"] (not in repos table).
    store.save_links({
        "wt-1": {"repo": "/repo1", "branch": "shared-br", "worktree": "/wt1"},
        "wt-2": {"repo": "/repo2", "branch": "shared-br", "worktree": "/wt2"},
    })
    store.cache_pr_status("shared-br", {"state": "open", "number": 1}, repo="/repo1")
    store.cache_pr_status("shared-br", {"state": "open", "number": 2}, repo="/repo2")
    # Legacy bare-branch entry
    store.cache_pr_status("shared-br", {"state": "open", "number": 99}, repo="")

    sl.delete_worktree_row(db, "wt-1")

    with sq.connect(db) as conn:
        keys = {r[0] for r in conn.execute("SELECT branch FROM pr_cache").fetchall()}
    assert "/repo1\x1fshared-br" not in keys
    assert "/repo2\x1fshared-br" in keys
    assert "shared-br" in keys  # preserved because wt-2 still uses shared-br

    # Deleting the last worktree on shared-br cleans up both its scoped key and bare key.
    sl.delete_worktree_row(db, "wt-2")
    with sq.connect(db) as conn:
        keys = {r[0] for r in conn.execute("SELECT branch FROM pr_cache").fetchall()}
    assert "/repo2\x1fshared-br" not in keys
    assert "shared-br" not in keys


def test_gc_soft_deleted_preserves_shared_bare_key(isolated_config):
    from workagent import store_links as sl

    db = sq.db_path()
    sq.init_db(db)
    old_deleted = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    store.save_links({
        "wt-old": {"repo": "/repo1", "branch": "shared-gc", "worktree": "/wt1", "deleted_at": old_deleted},
        "wt-live": {"repo": "/repo2", "branch": "shared-gc", "worktree": "/wt2"},
    })
    store.cache_pr_status("shared-gc", {"state": "open", "number": 1}, repo="/repo1")
    store.cache_pr_status("shared-gc", {"state": "open", "number": 2}, repo="/repo2")
    store.cache_pr_status("shared-gc", {"state": "open", "number": 99}, repo="")

    purged = sl.gc_soft_deleted(db, retention_days=7)
    assert [r["ref_key"] for r in purged] == ["wt-old"]

    with sq.connect(db) as conn:
        keys = {r[0] for r in conn.execute("SELECT branch FROM pr_cache").fetchall()}
    assert "/repo1\x1fshared-gc" not in keys
    assert "/repo2\x1fshared-gc" in keys
    assert "shared-gc" in keys


def test_running_ci_becomes_stale_after_short_ttl_while_terminal_stays_fresh(isolated_config):
    sq.init_db(sq.db_path())
    old_60s = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
    running_entry = {"ci": "running", "ci_sha": "tip1", "ci_checked_at": old_60s}
    not_started_entry = {"ci": "not_started", "ci_sha": "tip1", "ci_checked_at": old_60s}
    success_entry = {"ci": "success", "ci_sha": "tip1", "ci_checked_at": old_60s}
    failure_entry = {"ci": "failure", "ci_sha": "tip1", "ci_checked_at": old_60s}
    assert cli_status._ci_freshness(running_entry, "tip1") == "stale"
    assert cli_status._ci_freshness(not_started_entry, "tip1") == "stale"
    assert cli_status._ci_freshness(success_entry, "tip1") == "fresh"
    assert cli_status._ci_freshness(failure_entry, "tip1") == "fresh"


def test_ci_running_ttl_env_override_and_fallback(monkeypatch):
    from workagent import cli_repo_util

    monkeypatch.delenv("WORKAGENT_CI_RUNNING_TTL_SECONDS", raising=False)
    monkeypatch.delenv("WORKAGENT_CI_TTL_SECONDS", raising=False)
    assert cli_repo_util._ci_running_ttl() == 30

    monkeypatch.setenv("WORKAGENT_CI_TTL_SECONDS", "10")
    assert cli_repo_util._ci_running_ttl() == 10

    monkeypatch.setenv("WORKAGENT_CI_RUNNING_TTL_SECONDS", "15")
    assert cli_repo_util._ci_running_ttl() == 15


def test_running_ci_stale_kicks_swr_refresh_in_ci_cell(isolated_config, monkeypatch, tmp_path):
    sq.init_db(sq.db_path())
    repo = str(tmp_path)
    store.cache_ci_status("feat/ci-run", "running", sha="tip1", ci_url="https://ci/1", repo=repo)
    old_60s = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
    with sq.connect(sq.db_path()) as conn:
        row = conn.execute("SELECT payload FROM pr_cache WHERE branch = ?", (store.pr_cache_key(repo, "feat/ci-run"),)).fetchone()
        import json
        payload = json.loads(row[0])
        payload["ci_checked_at"] = old_60s
        conn.execute("UPDATE pr_cache SET payload = ? WHERE branch = ?", (json.dumps(payload), store.pr_cache_key(repo, "feat/ci-run")))
    kicked: list[str] = []
    monkeypatch.setattr(
        swr,
        "serve_stale_or_refresh",
        lambda stale, is_fresh, refresh, key, **kw: (kicked.append(key), (stale, True))[1],
    )
    entry = {"repo": repo, "branch": "feat/ci-run", "worktree": repo}
    cells = {"pr_data": {"url": "https://github.com/o/r/pull/1"}, "_tip": "tip1"}
    ci, ci_url = cli_status._ci_cell(entry, cells, refresh_pr=False, key="gh:1")
    assert ci == "running"
    assert ci_url == "https://ci/1"
    assert kicked == [f"pr:ci:{store.pr_cache_key(repo, 'feat/ci-run')}"]



def test_cache_fields_for_action_and_active_runs():
    assert cli_status.cache_fields_for_action("review") == frozenset({"reviews", "pr", "ci", "issue_status"})
    assert cli_status.cache_fields_for_action("review", ["--fix-comments"]) == frozenset({"reviews", "pr", "ci", "issue_status"})
    assert cli_status.cache_fields_for_action("fix-comments") == frozenset({"reviews", "pr", "ci", "issue_status"})
    assert cli_status.cache_fields_for_action("start") == frozenset({"pr", "ci", "issue_status"})
    assert cli_status.cache_fields_for_action("sync") == frozenset({"pr", "ci"})
    assert cli_status.cache_fields_for_action("cleanup") == frozenset({"pr", "issue_status"})
    assert cli_status.cache_fields_for_action("open") == frozenset()
    assert cli_status.active_cache_fields([
        {"state": "running", "command": "review", "args": ["gh:1", "--fix-comments"]},
    ]) == frozenset({"reviews", "pr", "ci", "issue_status"})
    assert cli_status.active_cache_fields([
        {"state": "succeeded", "command": "review"},
        {"state": "failed", "command": "start"},
    ]) == frozenset()


def test_active_action_accelerates_reviews_ci_pr_and_issue_freshness(isolated_config, monkeypatch):
    sq.init_db(sq.db_path())
    old_45s = (datetime.now(timezone.utc) - timedelta(seconds=45)).isoformat()
    rev_entry = {"reviews": 2, "unresolved": 1, "resolved": 1, "reviews_sha": "t1", "reviews_checked_at": old_45s}
    ci_entry = {"ci": "failure", "ci_sha": "t1", "ci_checked_at": old_45s}
    pr_entry = {"pr": {"state": "open", "number": 1}, "branch_tip": "t1", "base_tip": "b1", "checked_at": old_45s}
    issue_entry = {"issue_status": "in progress", "issue_status_checked_at": old_45s}

    assert cli_status._reviews_freshness(rev_entry, "t1", accelerate=False) == "fresh"
    assert cli_status._reviews_freshness(rev_entry, "t1", accelerate=True) == "stale"

    assert cli_status._ci_freshness(ci_entry, "t1", accelerate=False) == "fresh"
    assert cli_status._ci_freshness(ci_entry, "t1", accelerate=True) == "stale"

    assert cli_status._pr_freshness(pr_entry, "t1", "b1", accelerate=False) == "fresh"
    assert cli_status._pr_freshness(pr_entry, "t1", "b1", accelerate=True) == "stale"

    assert cli_status._issue_freshness(issue_entry, accelerate=False) == "fresh"
    assert cli_status._issue_freshness(issue_entry, accelerate=True) == "stale"

    monkeypatch.setenv("WORKAGENT_ACTIVE_ACTION_TTL_SECONDS", "60")
    assert cli_status._reviews_freshness(rev_entry, "t1", accelerate=True) == "fresh"


def test_active_review_run_kicks_swr_refresh_in_reviews_cell(isolated_config, monkeypatch, tmp_path):
    import json

    sq.init_db(sq.db_path())
    repo = str(tmp_path)
    branch = "feat/rev-accel"
    store.cache_review_stats(branch, {"reviews": 1, "unresolved": 2, "resolved": 0}, sha="tip1", repo=repo)
    old_45s = (datetime.now(timezone.utc) - timedelta(seconds=45)).isoformat()
    cache_key = store.pr_cache_key(repo, branch)
    with sq.connect(sq.db_path()) as conn:
        row = conn.execute("SELECT payload FROM pr_cache WHERE branch = ?", (cache_key,)).fetchone()
        payload = json.loads(row[0])
        payload["reviews_checked_at"] = old_45s
        conn.execute("UPDATE pr_cache SET payload = ? WHERE branch = ?", (json.dumps(payload), cache_key))

    kicked: list[str] = []
    monkeypatch.setattr(
        swr,
        "serve_stale_or_refresh",
        lambda stale, is_fresh, refresh, key, **kw: (kicked.append(key), (stale, True))[1],
    )
    entry = {"repo": repo, "branch": branch, "worktree": repo}
    cells = {"pr_data": {"url": "https://github.com/o/r/pull/1"}, "_tip": "tip1"}

    # Without active review run: 45s old reviews cache is still fresh (10m TTL).
    stats = cli_status._reviews_cell(entry, cells, refresh_pr=False, key="gh:1", accelerate=False)
    assert stats == {"reviews": 1, "unresolved": 2, "resolved": 0}
    assert kicked == []

    # With active review/fix-comments run: 45s old reviews cache is stale -> kicks SWR refresh.
    stats = cli_status._reviews_cell(entry, cells, refresh_pr=False, key="gh:1", accelerate=True)
    assert stats == {"reviews": 1, "unresolved": 2, "resolved": 0}
    assert kicked == [f"pr:reviews:{cache_key}"]


def test_invalidate_pr_cache_for_worktree_forces_immediate_reviews_refetch(isolated_config, monkeypatch, tmp_path):
    sq.init_db(sq.db_path())
    repo = str(tmp_path)
    branch = "feat/rev-exit"
    store.save_links({"gh:258": {"repo": repo, "branch": branch, "worktree": repo}})
    store.cache_pr_status(branch, {"state": "open", "number": 258, "url": "https://github.com/o/r/pull/258"},
                          tool="gh", base_branch="main", branch_tip="tip1", base_tip="b1", repo=repo)
    store.cache_review_stats(branch, {"reviews": 1, "unresolved": 3, "resolved": 0}, sha="tip1", repo=repo)
    store.cache_ci_status(branch, "success", sha="tip1", repo=repo)

    # Simulate review / fix-comments run exiting -> immediately expires pr_cache timestamps.
    assert cli_status.invalidate_pr_cache_for_worktree("gh:258", "review", ["gh:258", "--fix-comments"]) is True
    hit = store.lookup_pr_cache(branch, repo)
    assert hit is not None
    assert hit["reviews_checked_at"] == ""
    assert hit["ci_checked_at"] == ""
    assert hit["checked_at"] == ""
    # Last-known values remain intact until re-fetched.
    assert hit["unresolved"] == 3
    assert cli_status._reviews_freshness(hit, "tip1") == "expired"

    # Next _reviews_cell call immediately fetches fresh review stats instead of serving stale cache.
    fetched = {"reviews": 2, "unresolved": 0, "resolved": 3}
    monkeypatch.setattr(cli_status.refs, "fetch_pr_comment_stats", lambda *a, **kw: fetched)
    entry = {"repo": repo, "branch": branch, "worktree": repo}
    cells = {"pr_data": {"url": "https://github.com/o/r/pull/258"}, "_tip": "tip1"}
    stats = cli_status._reviews_cell(entry, cells, refresh_pr=False, key="gh:258")
    assert stats == fetched


def test_web_runs_finalize_rehydrated_run_invalidates_pr_cache(isolated_config, tmp_path):
    from workagent import run_store as rs, web_runs

    sq.init_db(sq.db_path())
    repo = str(tmp_path / "repo")
    branch = "feat/rehydrate-exit"
    store.save_links({"gh:258": {"repo": repo, "branch": branch, "worktree": repo}})
    store.cache_pr_status(branch, {"state": "open", "number": 258, "url": "https://github.com/o/r/pull/258"},
                          tool="gh", base_branch="main", branch_tip="tip1", base_tip="b1", repo=repo)
    store.cache_review_stats(branch, {"reviews": 1, "unresolved": 2, "resolved": 0}, sha="tip1", repo=repo)
    store.cache_ci_status(branch, "success", sha="tip1", repo=repo)

    rid = sq.insert_run(
        sq.db_path(), "review", ["gh:258", "--fix-comments"],
        worktree_ref="gh:258", state="running",
    )
    d = rs.new_run_dir("rehydrate-test")
    (d / "output.log").write_text("done\n")
    rs.write_exit(d, 0)
    meta = {
        "command": "review",
        "args": ["gh:258", "--fix-comments"],
        "target": "review:gh:258",
        "db_run_id": rid,
        "db_worktree_ref": "",
        "created": 1000.0,
    }
    web_runs._finalize_rehydrated_run(d, meta, 0)

    hit = store.lookup_pr_cache(branch, repo)
    assert hit is not None
    assert hit["reviews_checked_at"] == ""
    assert hit["ci_checked_at"] == ""
    assert hit["checked_at"] == ""
    assert hit["unresolved"] == 2


def test_web_runs_tailer_invalidates_pr_cache_on_exit(isolated_config, tmp_path):
    import time
    from workagent import run_store as rs, web_runs

    sq.init_db(sq.db_path())
    repo = str(tmp_path / "repo")
    branch = "feat/tailer-exit"
    store.save_links({"gh:259": {"repo": repo, "branch": branch, "worktree": repo}})
    store.cache_pr_status(branch, {"state": "open", "number": 259, "url": "https://github.com/o/r/pull/259"},
                          tool="gh", base_branch="main", branch_tip="tip1", base_tip="b1", repo=repo)
    store.cache_review_stats(branch, {"reviews": 1, "unresolved": 4, "resolved": 0}, sha="tip1", repo=repo)
    store.cache_ci_status(branch, "running", sha="tip1", repo=repo)

    d = rs.new_run_dir("tailer-test")
    (d / "output.log").write_text("line1\n")
    rs.write_exit(d, 0)

    reg = web_runs.Registry()
    run = web_runs.Run(
        id="tailer-test",
        command="review",
        args=["gh:259"],
        target="review:gh:259",
        run_dir=str(d),
        db_worktree_ref="",
    )
    reg.runs[run.id] = run
    web_runs._start_tailer(run, reg)

    deadline = time.time() + 5.0
    while time.time() < deadline and run.state == "running":
        time.sleep(0.05)
    assert run.state == "succeeded"

    # _invalidate_run_pr_cache runs right after run.state transitions to terminal.
    hit = store.lookup_pr_cache(branch, repo)
    while time.time() < deadline and hit is not None and hit["reviews_checked_at"] != "":
        time.sleep(0.05)
        hit = store.lookup_pr_cache(branch, repo)
    assert hit is not None
    assert hit["reviews_checked_at"] == ""
    assert hit["ci_checked_at"] == ""
    assert hit["checked_at"] == ""
    assert hit["unresolved"] == 4
