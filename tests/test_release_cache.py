from workagent import refs, refs_ci, repos, repos_release, store, store_sqlite as sq, swr


def test_fresh_release_cache_does_not_trigger_background_git_fetch(isolated_config, monkeypatch, tmp_path):
    db = sq.db_path()
    sq.init_db(db)
    sq.set_release_diff_cache(
        db,
        "demo",
        3,
        default_branch="main",
        release_branch="release",
        ci_json='{"ci":"success","ci_url":"https://ci/1"}',
        ci_fetched_at="2099-01-01T00:00:00+00:00",
    )
    kicked: list[str] = []
    monkeypatch.setattr(
        swr,
        "serve_stale_or_refresh",
        lambda *a, **kw: (kicked.append(kw.get("key") or a[3]), (a[0], False))[1],
    )
    monkeypatch.setattr(
        store,
        "load_repos",
        lambda: {"demo": {"path": str(tmp_path), "default_branch": "main", "release_branch": "release"}},
    )
    monkeypatch.setattr(repos_release, "_behind_count", lambda *a, **kw: 0)
    monkeypatch.setattr(refs_ci, "fetch_branch_ci", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("live CI fetch")))
    swr.set_background_enabled(True)
    res = repos_release.release_status("demo", background=True)
    assert res["diff_count"] == 3
    assert res["ci"] == "success"
    assert res["ci_url"] == "https://ci/1"
    assert kicked == []


def test_branch_change_invalidates_release_diff_cache(isolated_config, monkeypatch, tmp_path):
    db = sq.db_path()
    sq.init_db(db)
    sq.set_release_diff_cache(
        db, "demo", 9, default_branch="main", release_branch="old-release"
    )
    monkeypatch.setattr(
        store,
        "load_repos",
        lambda: {"demo": {"path": str(tmp_path), "default_branch": "main", "release_branch": "new-release"}},
    )
    monkeypatch.setattr(repos_release, "release_diff_count", lambda *a, **kw: 2)
    monkeypatch.setattr(repos_release, "_behind_count", lambda *a, **kw: 0)
    monkeypatch.setattr(refs_ci, "fetch_branch_ci", lambda *a, **kw: (None, ""))
    res = repos_release.release_status("demo", background=False)
    assert res["diff_count"] == 2


def test_force_offline_falls_back_to_cached_count_and_preserves_fetched_at(isolated_config, monkeypatch, tmp_path):
    db = sq.db_path()
    sq.init_db(db)
    sq.set_release_diff_cache(db, "demo", 4, default_branch="main", release_branch="release")
    _, orig_ts = sq.get_release_diff_cache(db, "demo")
    monkeypatch.setattr(
        store,
        "load_repos",
        lambda: {"demo": {"path": str(tmp_path), "default_branch": "main", "release_branch": "release"}},
    )
    monkeypatch.setattr(
        repos_release,
        "release_diff_count",
        lambda *a, **kw: (_ for _ in ()).throw(repos_release.HarnessError("offline")),
    )
    monkeypatch.setattr(refs_ci, "fetch_branch_ci", lambda *a, **kw: (None, ""))
    res = repos_release.release_status("demo", force=True)
    assert res["diff_count"] == 4
    assert res["stale"] is True
    assert res["fetched_at"] == orig_ts


def test_force_ci_soft_fail_preserves_cached_branch_ci(isolated_config, monkeypatch, tmp_path):
    db = sq.db_path()
    sq.init_db(db)
    sq.set_release_diff_cache(
        db,
        "demo",
        2,
        default_branch="main",
        release_branch="release",
        ci_json='{"ci":"success","ci_url":"https://ci/42"}',
        ci_fetched_at="2026-01-01T00:00:00+00:00",
    )
    monkeypatch.setattr(
        store,
        "load_repos",
        lambda: {"demo": {"path": str(tmp_path), "default_branch": "main", "release_branch": "release"}},
    )
    monkeypatch.setattr(repos_release, "release_diff_count", lambda *a, **kw: 2)
    monkeypatch.setattr(repos_release, "_behind_count", lambda *a, **kw: 0)
    monkeypatch.setattr(refs_ci, "fetch_branch_ci", lambda *a, **kw: (None, ""))
    res = repos_release.release_status("demo", force=True)
    assert res["ci"] == "success"
    assert res["ci_url"] == "https://ci/42"
    entry = sq.get_release_diff_cache_entry(db, "demo")
    assert entry is not None and "success" in entry["ci_json"]


def test_release_branch_change_clears_stale_ci_json(isolated_config):
    db = sq.db_path()
    sq.init_db(db)
    sq.set_release_diff_cache(
        db,
        "demo",
        2,
        default_branch="main",
        release_branch="release-v1",
        ci_json='{"ci":"failure","ci_url":"https://ci/old"}',
        ci_fetched_at="2099-01-01T00:00:00+00:00",
    )
    sq.set_release_diff_cache(db, "demo", 1, default_branch="main", release_branch="release-v2")
    entry = sq.get_release_diff_cache_entry(db, "demo")
    assert entry is not None
    assert entry["release_branch"] == "release-v2"
    assert entry["ci_json"] == ""
    assert entry["ci_fetched_at"] == ""


def test_release_status_background_false_disables_swr_threads_even_in_serve(isolated_config, monkeypatch, tmp_path):
    from datetime import datetime, timedelta, timezone

    db = sq.db_path()
    sq.init_db(db)
    stale_ts = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    sq.set_release_diff_cache(
        db,
        "demo",
        5,
        default_branch="main",
        release_branch="release",
        ci_json='{"ci":"success","ci_url":"https://ci/5"}',
        ci_fetched_at=stale_ts,
    )
    with sq.connect(db) as conn:
        conn.execute("UPDATE release_diff_cache SET fetched_at = ? WHERE repo_key = ?", (stale_ts, "demo"))
    bg_calls: list[str] = []
    monkeypatch.setattr(swr, "_background", lambda key, refresh: bg_calls.append(key))
    monkeypatch.setattr(
        store,
        "load_repos",
        lambda: {"demo": {"path": str(tmp_path), "default_branch": "main", "release_branch": "release"}},
    )
    monkeypatch.setattr(repos_release, "_behind_count", lambda *a, **kw: 0)
    swr.set_background_enabled(True)
    try:
        res = repos_release.release_status("demo", background=False)
        assert res["diff_count"] == 5
        assert res["ci"] == "success"
        assert bg_calls == []

        res_bg = repos_release.release_status("demo", background=True)
        assert res_bg["diff_count"] == 5
        assert set(bg_calls) == {"release-ci:demo", "release:demo"}
    finally:
        swr.set_background_enabled(False)


def test_release_status_running_ci_becomes_stale_after_short_ttl(isolated_config, monkeypatch, tmp_path):
    from datetime import datetime, timedelta, timezone

    db = sq.db_path()
    sq.init_db(db)
    fresh_diff_ts = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
    sq.set_release_diff_cache(
        db,
        "demo",
        2,
        default_branch="main",
        release_branch="release",
        ci_json='{"ci":"running","ci_url":"https://ci/run"}',
        ci_fetched_at=fresh_diff_ts,
    )
    with sq.connect(db) as conn:
        conn.execute("UPDATE release_diff_cache SET fetched_at = ? WHERE repo_key = ?", (fresh_diff_ts, "demo"))
    bg_calls: list[str] = []
    monkeypatch.setattr(swr, "_background", lambda key, refresh: bg_calls.append(key))
    monkeypatch.setattr(
        store,
        "load_repos",
        lambda: {"demo": {"path": str(tmp_path), "default_branch": "main", "release_branch": "release"}},
    )
    monkeypatch.setattr(repos_release, "_behind_count", lambda *a, **kw: 0)
    swr.set_background_enabled(True)
    try:
        res = repos_release.release_status("demo", background=True)
        assert res["ci"] == "running"
        assert bg_calls == ["release-ci:demo"]
    finally:
        swr.set_background_enabled(False)


def test_release_status_not_started_ci_becomes_stale_after_short_ttl(isolated_config, monkeypatch, tmp_path):
    from datetime import datetime, timedelta, timezone

    db = sq.db_path()
    sq.init_db(db)
    fresh_diff_ts = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
    sq.set_release_diff_cache(
        db,
        "demo",
        2,
        default_branch="main",
        release_branch="release",
        ci_json='{"ci":"not_started","ci_url":""}',
        ci_fetched_at=fresh_diff_ts,
    )
    with sq.connect(db) as conn:
        conn.execute("UPDATE release_diff_cache SET fetched_at = ? WHERE repo_key = ?", (fresh_diff_ts, "demo"))
    bg_calls: list[str] = []
    monkeypatch.setattr(swr, "_background", lambda key, refresh: bg_calls.append(key))
    monkeypatch.setattr(
        store,
        "load_repos",
        lambda: {"demo": {"path": str(tmp_path), "default_branch": "main", "release_branch": "release"}},
    )
    monkeypatch.setattr(repos_release, "_behind_count", lambda *a, **kw: 0)
    swr.set_background_enabled(True)
    try:
        res = repos_release.release_status("demo", background=True)
        assert res["ci"] == "not_started"
        assert bg_calls == ["release-ci:demo"]
    finally:
        swr.set_background_enabled(False)


def test_release_status_surfaces_failed_default_branch_ci_over_green_release_branch(
    isolated_config, monkeypatch, tmp_path
):
    db = sq.db_path()
    sq.init_db(db)
    monkeypatch.setattr(
        store,
        "load_repos",
        lambda: {
            "ap-ipg": {
                "path": str(tmp_path),
                "tool": "glab",
                "remote": "https://git.jibit.cloud/server/ap-ipg.git",
                "default_branch": "develop",
                "release_branch": "main",
            }
        },
    )
    monkeypatch.setattr(repos_release, "release_diff_count", lambda *a, **kw: 13)
    monkeypatch.setattr(repos_release, "_behind_count", lambda *a, **kw: 0)

    def _fake_branch_ci(tool, remote, branch, cwd):
        if branch == "develop":
            return ("failure", "https://git.jibit.cloud/server/ap-ipg/-/jobs/213765")
        if branch == "main":
            return ("success", "https://git.jibit.cloud/server/ap-ipg/-/jobs/168766")
        raise AssertionError(f"unexpected branch: {branch}")

    monkeypatch.setattr(refs_ci, "fetch_branch_ci", _fake_branch_ci)

    res = repos_release.release_status("ap-ipg", force=True)
    assert res["ci"] == "failure"
    assert res["ci_url"] == "https://git.jibit.cloud/server/ap-ipg/-/jobs/213765"
    assert res["default_ci"] == "failure"
    assert res["default_ci_url"] == "https://git.jibit.cloud/server/ap-ipg/-/jobs/213765"
    assert res["release_ci"] == "success"
    assert res["release_ci_url"] == "https://git.jibit.cloud/server/ap-ipg/-/jobs/168766"

    # Subsequent fresh read serves the persisted per-branch CI fields from SQLite.
    monkeypatch.setattr(
        refs_ci, "fetch_branch_ci",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should use fresh cache")),
    )
    cached = repos_release.release_status("ap-ipg", background=False)
    assert cached["ci"] == "failure"
    assert cached["ci_url"] == "https://git.jibit.cloud/server/ap-ipg/-/jobs/213765"
    assert cached["default_ci"] == "failure"
    assert cached["release_ci"] == "success"


def test_release_status_surfaces_failed_release_branch_ci_over_green_default_branch(
    isolated_config, monkeypatch, tmp_path
):
    db = sq.db_path()
    sq.init_db(db)
    monkeypatch.setattr(
        store,
        "load_repos",
        lambda: {
            "sepehr-ipg": {
                "path": str(tmp_path),
                "tool": "glab",
                "remote": "https://git.jibit.cloud/server/sepehr-ipg.git",
                "default_branch": "develop",
                "release_branch": "master",
            }
        },
    )
    monkeypatch.setattr(repos_release, "release_diff_count", lambda *a, **kw: 3)
    monkeypatch.setattr(repos_release, "_behind_count", lambda *a, **kw: 0)

    def _fake_branch_ci(tool, remote, branch, cwd):
        if branch == "develop":
            return ("success", "https://git.jibit.cloud/server/sepehr-ipg/-/jobs/300001")
        if branch == "master":
            return ("failure", "https://git.jibit.cloud/server/sepehr-ipg/-/jobs/204155")
        raise AssertionError(f"unexpected branch: {branch}")

    monkeypatch.setattr(refs_ci, "fetch_branch_ci", _fake_branch_ci)

    res = repos_release.release_status("sepehr-ipg", force=True)
    assert res["ci"] == "failure"
    assert res["ci_url"] == "https://git.jibit.cloud/server/sepehr-ipg/-/jobs/204155"
    assert res["default_ci"] == "success"
    assert res["release_ci"] == "failure"
    assert res["release_ci_url"] == "https://git.jibit.cloud/server/sepehr-ipg/-/jobs/204155"


def test_default_branch_change_clears_stale_ci_json(isolated_config):
    db = sq.db_path()
    sq.init_db(db)
    sq.set_release_diff_cache(
        db,
        "demo",
        2,
        default_branch="develop",
        release_branch="main",
        ci_json='{"ci":"failure","ci_url":"https://ci/old"}',
        ci_fetched_at="2099-01-01T00:00:00+00:00",
    )
    sq.set_release_diff_cache(db, "demo", 1, default_branch="trunk", release_branch="main")
    entry = sq.get_release_diff_cache_entry(db, "demo")
    assert entry is not None
    assert entry["default_branch"] == "trunk"
    assert entry["ci_json"] == ""
    assert entry["ci_fetched_at"] == ""


def test_partial_branch_ci_soft_fail_preserves_cached_failure_and_skips_cache_write(
    isolated_config, monkeypatch, tmp_path
):
    db = sq.db_path()
    sq.init_db(db)
    orig_ci_json = (
        '{"ci":"failure","ci_url":"https://ci/dev-fail",'
        '"default_ci":"failure","default_ci_url":"https://ci/dev-fail",'
        '"release_ci":"success","release_ci_url":"https://ci/main-1"}'
    )
    orig_ts = "2026-01-01T00:00:00+00:00"
    sq.set_release_diff_cache(
        db,
        "demo",
        2,
        default_branch="develop",
        release_branch="main",
        ci_json=orig_ci_json,
        ci_fetched_at=orig_ts,
    )
    monkeypatch.setattr(
        store,
        "load_repos",
        lambda: {"demo": {"path": str(tmp_path), "default_branch": "develop", "release_branch": "main"}},
    )
    monkeypatch.setattr(repos_release, "release_diff_count", lambda *a, **kw: 2)
    monkeypatch.setattr(repos_release, "_behind_count", lambda *a, **kw: 0)

    def _partial_fail(tool, remote, branch, cwd):
        if branch == "develop":
            return (None, "")
        if branch == "main":
            return ("success", "https://ci/main-2")
        raise AssertionError(f"unexpected branch: {branch}")

    monkeypatch.setattr(refs_ci, "fetch_branch_ci", _partial_fail)

    res = repos_release.release_status("demo", force=True)
    assert res["ci"] == "failure"
    assert res["ci_url"] == "https://ci/dev-fail"
    assert res["default_ci"] == "failure"
    assert res["default_ci_url"] == "https://ci/dev-fail"
    assert res["release_ci"] == "success"
    assert res["release_ci_url"] == "https://ci/main-2"

    # Partial soft-failure must not overwrite the cached CI or refresh its timestamp.
    entry = sq.get_release_diff_cache_entry(db, "demo")
    assert entry is not None
    assert entry["ci_json"] == orig_ci_json
    assert entry["ci_fetched_at"] == orig_ts


def test_release_status_branch_not_started_uses_short_ttl_even_when_other_branch_green(
    isolated_config, monkeypatch, tmp_path
):
    from datetime import datetime, timedelta, timezone

    db = sq.db_path()
    sq.init_db(db)
    fresh_diff_ts = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
    sq.set_release_diff_cache(
        db,
        "demo",
        2,
        default_branch="develop",
        release_branch="main",
        ci_json=(
            '{"ci":"success","ci_url":"https://ci/main-ok",'
            '"default_ci":"not_started","default_ci_url":"",'
            '"release_ci":"success","release_ci_url":"https://ci/main-ok"}'
        ),
        ci_fetched_at=fresh_diff_ts,
    )
    with sq.connect(db) as conn:
        conn.execute("UPDATE release_diff_cache SET fetched_at = ? WHERE repo_key = ?", (fresh_diff_ts, "demo"))
    bg_calls: list[str] = []
    monkeypatch.setattr(swr, "_background", lambda key, refresh: bg_calls.append(key))
    monkeypatch.setattr(
        store,
        "load_repos",
        lambda: {"demo": {"path": str(tmp_path), "default_branch": "develop", "release_branch": "main"}},
    )
    monkeypatch.setattr(repos_release, "_behind_count", lambda *a, **kw: 0)
    swr.set_background_enabled(True)
    try:
        res = repos_release.release_status("demo", background=True)
        assert res["ci"] == "success"
        assert res["default_ci"] == "not_started"
        assert bg_calls == ["release-ci:demo"]
    finally:
        swr.set_background_enabled(False)
