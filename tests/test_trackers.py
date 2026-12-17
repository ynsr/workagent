"""Tracker↔repo relation guards + cleanup ref resolution (TDD RED)."""

from __future__ import annotations

import json

from workagent import refs, store, trackers
from workagent.errors import HarnessError


def test_tracker_id_jira_prefix(isolated_config):
    p = refs.parse_ref("IPG-981")
    assert trackers.tracker_id(p) == "jira:IPG"


def test_tracker_id_github_repo(isolated_config):
    p = refs.parse_ref("https://github.com/OWNER/REPO/issues/22")
    assert trackers.tracker_id(p) == "github:OWNER/REPO"


def test_tracker_id_gitlab_mr(isolated_config):
    p = refs.parse_ref("https://git.jibit.cloud/server/projectx/-/merge_requests/1701")
    assert trackers.tracker_id(p) == "gitlab:git.jibit.cloud/server/projectx"


def test_default_tracker_github_remote(tmp_path, monkeypatch):
    """GitHub origin → github:O/R without spawning a host-CLI probe (issue #19)."""
    import subprocess
    d = tmp_path / "proj"
    d.mkdir()
    subprocess.run(["git", "-C", str(d), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(d), "remote", "add", "origin",
                    "https://github.com/owner/repo.git"], check=True)
    monkeypatch.setattr(trackers.repos, "_detect_host_cli", lambda path: "gh")
    assert trackers.default_tracker_for_repo(d) == "github:owner/repo"


def test_default_tracker_gitlab_remote(tmp_path, monkeypatch):
    import subprocess
    d = tmp_path / "proj"
    d.mkdir()
    subprocess.run(["git", "-C", str(d), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(d), "remote", "add", "origin",
                    "https://git.jibit.cloud/server/projectx.git"], check=True)
    monkeypatch.setattr(trackers.repos, "_detect_host_cli", lambda path: "glab")
    assert trackers.default_tracker_for_repo(d) == "gitlab:git.jibit.cloud/server/projectx"


def test_default_tracker_no_remote_empty(tmp_path, monkeypatch):
    import subprocess
    d = tmp_path / "proj"
    d.mkdir()
    subprocess.run(["git", "-C", str(d), "init", "-q"], check=True)
    monkeypatch.setattr(trackers.repos, "_detect_host_cli", lambda path: "gh")
    assert trackers.default_tracker_for_repo(d) == ""


def test_default_tracker_github_ssh_url(tmp_path, monkeypatch):
    """ssh:// GitHub remote derives like https/scp (review catch)."""
    import subprocess
    d = tmp_path / "proj"
    d.mkdir()
    subprocess.run(["git", "-C", str(d), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(d), "remote", "add", "origin",
                    "ssh://git@github.com/owner/repo.git"], check=True)
    monkeypatch.setattr(trackers.repos, "_detect_host_cli", lambda path: "gh")
    assert trackers.default_tracker_for_repo(d) == "github:owner/repo"

def test_first_use_records_mapping(isolated_config, tmp_path):
    repo = tmp_path / "projectx"
    repo.mkdir()
    assert trackers.check_or_record("jira:IPG", str(repo), yes=True) == "recorded"
    assert store.load_config()["trackers"]["jira:IPG"] == {"repos": [str(repo)]}


def test_same_repo_passes_silently(isolated_config, tmp_path):
    repo = tmp_path / "projectx"
    repo.mkdir()
    trackers.check_or_record("jira:IPG", str(repo), yes=True)
    assert trackers.check_or_record("jira:IPG", str(repo), yes=True) == "ok"


def test_mismatch_non_tty_without_yes_aborts(isolated_config, tmp_path, monkeypatch):
    from workagent.errors import HarnessError

    a = tmp_path / "a"
    a.mkdir()
    b = tmp_path / "b"
    b.mkdir()
    trackers.check_or_record("jira:IPG", str(a), yes=True)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    try:
        trackers.check_or_record("jira:IPG", str(b), yes=False)
    except HarnessError as e:
        assert e.exit_code == 2
        assert "--yes" in str(e)
    else:
        raise AssertionError("expected HarnessError")


def test_mismatch_yes_records_new_repo(isolated_config, tmp_path, monkeypatch):
    a = tmp_path / "a"
    a.mkdir()
    b = tmp_path / "b"
    b.mkdir()
    trackers.check_or_record("jira:IPG", str(a), yes=True)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert trackers.check_or_record("jira:IPG", str(b), yes=True) == "recorded"
    assert str(b) in store.load_config()["trackers"]["jira:IPG"]["repos"]
    assert str(a) in store.load_config()["trackers"]["jira:IPG"]["repos"]


def test_host_scoped_tracker_rejects_foreign_remote_repo(isolated_config, tmp_path, monkeypatch):
    """A host-scoped tracker must refuse a repo whose origin belongs to a
    different host-scoped tracker (filing a GitLab checkout under
    ``github:o/r`` is always a wrong-repo write)."""
    import subprocess
    d = tmp_path / "proj"
    d.mkdir()
    subprocess.run(["git", "-C", str(d), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(d), "remote", "add", "origin",
                    "https://git.example.com/group/proj.git"], check=True)
    monkeypatch.setattr(trackers.repos, "_detect_host_cli", lambda path: "glab")
    monkeypatch.setattr(trackers.repos, "_known_glab_hosts", lambda: {"git.example.com"})
    from workagent.errors import HarnessError
    with __import__("pytest").raises(HarnessError):
        trackers.check_or_record("github:owner/repo", str(d), yes=True)

# ── list_my_issues ────────────────────────────────────────────────────


def test_list_my_issues_jira_request(isolated_config, tmp_path, monkeypatch):
    cfg = tmp_path / "config.yml"
    cfg.write_text("server: https://jira.example.com\n")
    monkeypatch.setattr(refs, "_JIRA_CONFIGS", (cfg,))
    calls = []

    def fake(*a, **k):
        calls.append(a)
        return json.dumps([{"key": "IPG-981", "summary": "T", "status": "In Progress",
                            "created": "2026-09-20T10:00:00.000+0000"}])

    monkeypatch.setattr(trackers, "run_cmd", fake)
    rows = trackers.list_my_issues()
    assert rows[0]["key"] == "jira:IPG-981" and rows[0]["status"] == "In Progress"
    assert rows[0]["title"] == "T" and rows[0]["created"].endswith("+0000")
    assert rows[0]["url"] == "https://jira.example.com/browse/IPG-981"
    assert calls[0][:3] == ("jira", "issue", "list")


def test_list_my_issues_jira_flat_raw(isolated_config, monkeypatch):
    """The new `jira issue list --raw` returns a flat list of issue dicts."""
    calls = []

    def fake(*a, **k):
        calls.append(a)
        return json.dumps([{"key": "IPG-7",
                            "summary": "S", "status": "To Do",
                            "created": "2026-09-20T10:00:00.000+0000"}])

    monkeypatch.setattr(trackers, "run_cmd", fake)
    rows = trackers.list_my_issues()
    assert rows[0]["key"] == "jira:IPG-7" and rows[0]["status"] == "To Do"
    assert calls[0][:2] == ("jira", "issue")
    assert "project IS NOT EMPTY" in calls[0][calls[0].index("-q") + 1]


def test_list_my_issues_jira_plain_fallback(isolated_config, monkeypatch):
    """Raw seam broken: plain issue list, 2+ space column padding,
    right-anchored columns (…|status|created)."""

    def fake(*a, **k):
        if a[:3] == ("jira", "issue", "list") and "--raw" in a:
            raise HarnessError("unknown command")
        if a[0] == "jira":
            assert a[1:3] == ("issue", "list")
            return "\n".join([
                "IPG-5    Fix login flow    In Progress    2026-09-20T10:00:00.000+0000",
                "IPG-6    Other    To Do    2026-09-18T08:00:00.000+0000",
                "",
            ])
        raise HarnessError("command not found: gh")
    monkeypatch.setattr(trackers, "run_cmd", fake)
    rows = trackers.list_my_issues()
    assert [r["key"] for r in rows] == ["jira:IPG-5", "jira:IPG-6"]
    assert rows[0]["title"] == "Fix login flow" and rows[0]["status"] == "In Progress"


def test_list_my_issues_jira_plain_unparseable_warns(isolated_config,
                                                     monkeypatch):
    """A plain seam that answers rc 0 with non-empty garbage must fall
    through to the all-tiers warning, not report zero issues."""

    def fake(*a, **k):
        if a[0] == "jira" and "--raw" in a:
            return "Unknown: raw"  # rc 0, not JSON
        if a[:2] == ("jira", "issue"):
            return "Unknown: issue list"  # rc 0, no parseable rows
        raise HarnessError("command not found: gh")

    monkeypatch.setattr(trackers, "run_cmd", fake)
    warnings = []
    assert trackers.list_my_issues(warnings) == []
    assert any("jira" in w and "issue list" in w for w in warnings)


def test_list_my_issues_gh_search(isolated_config, monkeypatch):
    def fake(*a, **k):
        if a[0] == "gh":
            return json.dumps([
                {"repository": {"nameWithOwner": "o/r"}, "number": 7,
                 "title": "Crash on save", "updatedAt": "2026-09-21T08:47:57Z",
                 "url": "https://github.com/o/r/issues/7",
                 "createdAt": "2026-09-19T01:00:00Z"}])
        raise HarnessError("command not found: jira")

    monkeypatch.setattr(trackers, "run_cmd", fake)
    rows = trackers.list_my_issues()
    assert rows[0]["key"] == "github:o/r#7" and rows[0]["status"] == "open"
    assert rows[0]["title"] == "Crash on save" and rows[0]["created"].endswith("Z")


def test_list_my_issues_cli_missing(isolated_config, monkeypatch):
    def boom(*a, **k):
        raise HarnessError("command not found")

    monkeypatch.setattr(trackers, "run_cmd", boom)
    assert trackers.list_my_issues() == []


def test_list_my_issues_warnings_collected(isolated_config, monkeypatch):
    def boom(*a, **k):
        raise HarnessError("command not found")

    monkeypatch.setattr(trackers, "run_cmd", boom)
    warnings: list[str] = []
    assert trackers.list_my_issues(warnings) == []
    assert any("jira" in w for w in warnings)
    assert any("github" in w for w in warnings)


def test_parse_created_offsets():
    from datetime import datetime, timezone

    dt = trackers.parse_created("2026-09-20T10:00:00.000+0000")
    assert dt is not None and dt.tzinfo is not None
    assert dt == datetime(2026, 9, 20, 10, 0, tzinfo=timezone.utc)
    assert trackers.parse_created("2026-09-20T10:00:00Z") == dt
    assert trackers.parse_created("garbage") is None
    assert trackers.parse_created("") is None


def test_my_issues_uses_cache_within_ttl(monkeypatch, tmp_path):
    """The initial (assigned/created, 90d) variant serves from its own key."""
    from workagent import trackers
    from workagent import store_sqlite as sq
    import workagent.store as store
    monkeypatch.setattr(store, "config_dir", lambda: tmp_path)
    rows = [{"key": "IPG-1", "title": "t", "url": "u", "status": "To Do",
             "created": "2026-09-01"}]
    sq.set_issue_cache(sq.db_path(), trackers._cache_key("jira", 90, True), rows)
    def _boom(warn, *a, **k):
        raise AssertionError("must use cache")
    monkeypatch.setattr(trackers, "_jira_my_issues", _boom)
    monkeypatch.setattr(trackers, "_gh_my_issues", lambda warn, *a, **k: [])
    got = trackers.list_my_issues([])
    assert [r["key"] for r in got] == ["IPG-1"]


def test_my_issues_force_skips_cache(monkeypatch, tmp_path):
    from workagent import trackers
    from workagent import store_sqlite as sq
    import workagent.store as store
    monkeypatch.setattr(store, "config_dir", lambda: tmp_path)
    sq.set_issue_cache(sq.db_path(), trackers._cache_key("jira", 90, True), [{"key": "STALE"}])
    monkeypatch.setattr(trackers, "_jira_my_issues", lambda warn, *a, **k: [])
    monkeypatch.setattr(trackers, "_gh_my_issues", lambda warn, *a, **k: [])
    got = trackers.list_my_issues([], force=True)
    assert got == []


def test_issue_variant_cache_keys_are_distinct(monkeypatch, tmp_path):
    """A broader selection ((window, scope) outside the initial superset)
    lands on its own key — one network round max per variant."""
    from workagent import trackers
    from workagent import store_sqlite as sq
    import workagent.store as store
    monkeypatch.setattr(store, "config_dir", lambda: tmp_path)
    rows = [{"key": "IPG-1", "title": "t", "url": "u", "status": "To Do",
             "created": "2025-12-01"}]
    sq.set_issue_cache(sq.db_path(), trackers._cache_key("jira", 365, True), rows)
    seen: list = []
    def _boom(warn, *a, **k):
        seen.append((a, k))
        raise AssertionError("must use variant cache")
    monkeypatch.setattr(trackers, "_jira_my_issues", _boom)
    monkeypatch.setattr(trackers, "_gh_my_issues", lambda warn, *a, **k: [])
    got = trackers.list_my_issues([], days=365, mine=True)
    assert [r["key"] for r in got] == ["IPG-1"]
    assert seen == []


def test_expired_issue_cache_serves_stale_without_fetch(monkeypatch, tmp_path):
    """Expired-but-present cache serves stale rows instantly with a
    background refresh — the API never blocks on the tracker CLI."""
    import time
    from datetime import datetime, timedelta, timezone
    from workagent import trackers
    from workagent import store_sqlite as sq
    from workagent import swr
    swr.set_background_enabled(True)
    monkeypatch.setattr(sq, "db_path", lambda: tmp_path / "state.db")
    stale_rows = [{"key": "jira:OLD-1", "title": "stale"}]
    sq.set_issue_cache(sq.db_path(), "jira:mine90", stale_rows)
    # Backdate past the 1h fresh TTL but inside the 1d SWR window.
    old = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    with sq.connect(sq.db_path()) as conn:
        conn.execute("UPDATE issue_cache SET fetched_at = ? WHERE source = ?",
                     (old, "jira:mine90"))
    live_calls: list = []
    def fake_fetch(warn):
        live_calls.append(1)
        time.sleep(0.2)
        return [{"key": "jira:NEW-1", "title": "fresh"}]
    t0 = time.monotonic()
    got = trackers._cached_source("jira", fake_fetch, [], False, "jira:mine90")
    elapsed = time.monotonic() - t0
    assert got == stale_rows  # instant, no wait for the 0.2s live fetch
    assert elapsed < 0.2
    time.sleep(0.5)  # background refresh lands
    rows, _ = sq.get_issue_cache(sq.db_path(), "jira:mine90")
    assert rows == [{"key": "jira:NEW-1", "title": "fresh"}]


def test_fresh_issue_cache_never_fetches(monkeypatch, tmp_path):
    """Fresh cache (< 1h) serves instantly with zero fetches."""
    from workagent import trackers
    from workagent import store_sqlite as sq
    monkeypatch.setattr(sq, "db_path", lambda: tmp_path / "state.db")
    sq.set_issue_cache(sq.db_path(), "jira:mine90", [{"key": "jira:A-1"}])
    def boom(warn):
        raise AssertionError("must not fetch on fresh cache")
    assert trackers._cached_source("jira", boom, [], False, "jira:mine90") == [{"key": "jira:A-1"}]
def test_initial_query_is_assigned_or_created_90d():
    """The default fetcher query covers assigned-to-me or created-by-me,
    all statuses, last 90 days."""
    from workagent import trackers
    jql = trackers._issues_jql()
    assert jql == ("(reporter = currentUser() OR assignee = currentUser()) "
                   "AND created >= -90d")
    assert trackers._issues_jql(365, False) == "created >= -365d"


def test_jql_split_tags_assignee_and_reporter():
    """Mine scope runs two origin-tagged JQL queries (assignee-me +
    reporter-me); their union still covers the old OR query's slice."""
    from workagent import trackers
    split = trackers._issues_jql_split()
    assert split == [("assigned_to_me", "assignee = currentUser() AND created >= -90d"),
                     ("created_by_me", "reporter = currentUser() AND created >= -90d")]


def test_jira_rows_carry_query_origin(monkeypatch):
    """A row from the assignee query tags assigned only; a row from both
    queries tags both (dedup keeps one row with OR-ed flags)."""
    import json
    from workagent import trackers
    def payload(key):
        return json.dumps([{"key": key, "fields": {
            "summary": "S", "status": {"name": "To Do"},
            "created": "2026-09-20T10:00:00.000+0000",
            "reporter": {"name": "someone"}, "assignee": {"name": "me"}}}])
    def fake(*a, **k):
        if a[:2] == ("jira", "issue"):
            jql = a[a.index("-q") + 1] if "-q" in a else ""
            if "assignee = currentUser()" in jql:
                return payload("IPG-1")
            return payload("IPG-1") if "reporter = currentUser()" in jql else "Unknown: raw"
        raise HarnessError("command not found: gh")
    monkeypatch.setattr(trackers, "run_cmd", fake)
    rows = trackers._jira_my_issues([], days=90, mine=True)
    assert len(rows) == 1
    assert rows[0]["assigned_to_me"] is True and rows[0]["created_by_me"] is True


def test_gh_rows_carry_search_origin(monkeypatch):
    """Author-only match tags created; a match in both searches tags both."""
    import json
    from workagent import trackers
    mine_only = {"repository": {"nameWithOwner": "o/r"}, "number": 7,
                 "title": "T", "body": "", "author": {"login": "me"},
                 "state": "open", "url": "u", "createdAt": "2026-10-01T00:00:00Z"}
    shared = dict(mine_only, number=8)
    def fake(*a, **k):
        import json as _json
        if "--author=@me" in a:
            return _json.dumps([mine_only, shared])
        return _json.dumps([shared])
    monkeypatch.setattr(trackers, "run_cmd", fake)
    rows = {r["key"]: r for r in trackers._gh_my_issues([], days=90, mine=True)}
    assert rows["github:o/r#7"]["created_by_me"] is True
    assert rows["github:o/r#7"]["assigned_to_me"] is False
    assert rows["github:o/r#8"]["created_by_me"] is True
    assert rows["github:o/r#8"]["assigned_to_me"] is True

def test_gh_query_unions_author_and_assignee(monkeypatch):
    """The mine path unions author + assignee searches (deduped); the all
    path makes a single unqualified call."""
    from workagent import trackers
    calls = []
    payload = [{"repository": {"nameWithOwner": "o/r"}, "number": 7,
                "title": "T", "body": "", "author": {"login": "me"},
                "state": "closed", "url": "u", "createdAt": "2026-10-01T00:00:00Z"}]
    def fake(*a, **k):
        calls.append(a)
        import json as _json
        return _json.dumps(payload)
    monkeypatch.setattr(trackers, "run_cmd", fake)
    rows = trackers._gh_my_issues([], days=90, mine=True)
    assert len(calls) == 2  # author search + assignee search
    assert rows[0]["key"] == "github:o/r#7" and rows[0]["status"] == "closed"
    calls.clear()
    rows = trackers._gh_my_issues([], days=365, mine=False)
    assert len(calls) == 1  # unqualified search
    assert all("--author" not in a and "--assignee" not in a for a in calls[0])
    from datetime import datetime, timedelta, timezone
    expected = (datetime.now(timezone.utc) - timedelta(days=365)).date().isoformat()
    assert f"created:>={expected}" in calls[0]


def test_my_issues_fetch_exception_never_raises(monkeypatch, tmp_path):
    from workagent import trackers
    import workagent.store as store
    monkeypatch.setattr(store, "config_dir", lambda: tmp_path)
    def _boom(warn):
        raise OSError("no such binary")
    monkeypatch.setattr(trackers, "_jira_my_issues", _boom)
    monkeypatch.setattr(trackers, "_gh_my_issues", lambda warn: [])
    warn: list = []
    assert trackers.list_my_issues(warn) == []
    assert any("jira" in w for w in warn)

def test_gh_my_issues_carries_author_and_body(monkeypatch):
    """gh rows carry author/reporter + description for client-side filters."""
    import json
    from workagent import trackers
    from workagent.errors import run_cmd as _real  # noqa: F841 (documents the seam)
    payload = json.dumps([{
        "repository": {"nameWithOwner": "o/r"}, "number": 7,
        "title": "Fix login", "body": "login breaks on retry",
        "author": {"login": "YounesRahimi"},
        "url": "https://github.com/o/r/issues/7",
        "createdAt": "2026-10-01T00:00:00Z",
        "updatedAt": "2026-10-02T00:00:00Z",
    }])
    seen = {}
    def fake(*a, **k):
        seen["fields"] = a[a.index("--json") + 1]
        return payload
    monkeypatch.setattr(trackers, "run_cmd", fake)
    rows = trackers._gh_my_issues([])
    assert "body" in seen["fields"] and "author" in seen["fields"]
    assert rows[0]["author"] == "YounesRahimi"
    assert rows[0]["reporter"] == "YounesRahimi"
    assert rows[0]["description"] == "login breaks on retry"


def test_jira_payload_carries_reporter_and_description(monkeypatch):
    """Jira payload rows carry reporter + description for client-side filters."""
    import json
    from workagent import trackers
    payload = json.dumps({"issues": [{
        "key": "IPG-9",
        "fields": {"summary": "Fix it", "status": {"name": "To Do"},
                   "created": "2026-10-01T00:00:00.000+0000",
                   "reporter": {"displayName": "Younes Rahimi"},
                   "description": "details here"},
    }]})
    rows = trackers._parse_jira_payload(payload)
    assert rows is not None and rows[0]["reporter"] == "Younes Rahimi"
    assert rows[0]["description"] == "details here"


def test_source_disabled_tracker_skips_fetch(isolated_config, monkeypatch):
    """A sole tracker with is_enabled=0 turns its source gate off (with a warning)."""
    from workagent import trackers
    monkeypatch.setattr(trackers.store, "load_trackers", lambda: {
        "jira:IPG": {"vendor": "jira", "remote_url": "https://jira/x",
                     "fetch_enabled": True, "is_enabled": False, "repos": []}})
    monkeypatch.setattr(trackers.store, "load_config", lambda: {"disabled_tracker_domains": []})
    assert trackers._source_enabled("jira") is False
    assert trackers._source_enabled("github") is True


def test_source_stays_on_while_any_tracker_usable(isolated_config, monkeypatch):
    """Disabling one tracker (jira:PAN) must not blank the source while a
    sibling (jira:IPG) is still enabled — the user's exact regression."""
    from workagent import trackers
    monkeypatch.setattr(trackers.store, "load_trackers", lambda: {
        "jira:IPG": {"vendor": "jira", "remote_url": "https://tribe.jibit.cloud/browse/IPG",
                     "fetch_enabled": True, "is_enabled": True, "repos": []},
        "jira:PAN": {"vendor": "jira", "remote_url": "https://tribe.jibit.cloud/browse/PAN",
                     "fetch_enabled": True, "is_enabled": False, "repos": []}})
    monkeypatch.setattr(trackers.store, "load_config", lambda: {"disabled_tracker_domains": []})
    warnings: list[str] = []
    assert trackers._enabled_sources(warnings) == {"jira", "github"}
    assert warnings == []


def test_source_all_disabled_warns(isolated_config, monkeypatch):
    """Every tracker of a vendor unusable → source off + one warning naming it."""
    from workagent import trackers
    monkeypatch.setattr(trackers.store, "load_trackers", lambda: {
        "jira:IPG": {"vendor": "jira", "remote_url": "https://jira/x",
                     "fetch_enabled": True, "is_enabled": False, "repos": []}})
    monkeypatch.setattr(trackers.store, "load_config", lambda: {"disabled_tracker_domains": []})
    warnings: list[str] = []
    assert trackers._enabled_sources(warnings) == {"github"}
    assert warnings == ["skipped disabled issue source(s): jira"]


def test_source_disabled_domain_skips_fetch(isolated_config, monkeypatch):
    """A tracker on a disabled domain turns its source gate off (subdomains match)."""
    from workagent import trackers
    monkeypatch.setattr(trackers.store, "load_trackers", lambda: {
        "jira:IPG": {"vendor": "jira", "remote_url": "https://tribe.jibit.cloud/browse/IPG",
                     "fetch_enabled": True, "is_enabled": True, "repos": []}})
    monkeypatch.setattr(trackers.store, "load_config", lambda: {"disabled_tracker_domains": ["jibit.cloud"]})
    assert trackers._source_enabled("jira") is False


def test_source_other_domain_stays_on(isolated_config, monkeypatch):
    """An unrelated domain leaves the gate on."""
    from workagent import trackers
    monkeypatch.setattr(trackers.store, "load_trackers", lambda: {
        "jira:IPG": {"vendor": "jira", "remote_url": "https://tribe.jibit.cloud/browse/IPG",
                     "fetch_enabled": True, "is_enabled": True, "repos": []}})
    monkeypatch.setattr(trackers.store, "load_config", lambda: {"disabled_tracker_domains": ["example.com"]})
    assert trackers._source_enabled("jira") is True

def test_disabled_domains_roundtrip(isolated_config):
    """Config accessors normalize (lowercase, dedupe, sorted), default empty."""
    from workagent import store
    assert store.load_disabled_tracker_domains() == []
    assert store.save_disabled_tracker_domains(["Example.COM ", "example.com", "sub.example.com"]) == [
        "example.com", "sub.example.com"]
    assert store.load_disabled_tracker_domains() == ["example.com", "sub.example.com"]


def test_default_repo_for_pr_url_resolves_head_worktree(isolated_config, tmp_path, monkeypatch):
    """Branch name without the PR number: only a head_ref fetch can find it."""
    wt = tmp_path / "wt"
    wt.mkdir()
    store.record_link("branch:feat/add-login",
                      {"branch": "feat/add-login", "worktree": str(wt),
                       "repo": "/repo/proj"})
    monkeypatch.setattr(refs, "fetch_pr_info",
                        lambda parsed, cwd=None: {"head_ref": "feat/add-login"})
    assert trackers.default_repo_for_ref("https://github.com/o/r/pull/33") == "/repo/proj"


def test_default_repo_for_pr_url_fetch_failure_falls_through(isolated_config, monkeypatch):
    def _boom(parsed, cwd=None):
        raise Exception("no auth")
    monkeypatch.setattr(refs, "fetch_pr_info", _boom)
    assert trackers.default_repo_for_ref("https://github.com/o/r/pull/33") == ""
def test_default_repo_for_mr_url_exact_remote_match(isolated_config, monkeypatch):
    """Pasted MR URL auto-selects the repo whose remote matches exactly."""
    from workagent import store as _store
    monkeypatch.setattr(_store, "load_repos", lambda: {
        "projectx": {"path": "/r/projectx", "remote": "https://git.jibit.cloud/server/projectx.git"},
        "other": {"path": "/r/other", "remote": "https://git.jibit.cloud/server/other.git"},
    })
    monkeypatch.setattr(trackers.refs, "fetch_pr_info", lambda parsed, cwd=None: {})
    got = trackers.default_repo_for_ref("https://git.jibit.cloud/server/projectx/-/merge_requests/1766")
    assert got == "/r/projectx"


def test_default_repo_for_mr_url_no_substring_match(isolated_config, monkeypatch):
    """Similar names never collide: projectx-fork URL must not match projectx."""
    from workagent import store as _store
    monkeypatch.setattr(_store, "load_repos", lambda: {
        "projectx": {"path": "/r/projectx", "remote": "https://git.jibit.cloud/server/projectx.git"},
    })
    monkeypatch.setattr(trackers.refs, "fetch_pr_info", lambda parsed, cwd=None: {})
    assert trackers.default_repo_for_ref("https://git.jibit.cloud/server/projectx-fork/-/merge_requests/1") == ""


def test_guard_allows_upstream_remote_github_and_persists(isolated_config, tmp_path):
    """Issue #301: upstream remote on a fork checkout passes guard and persists."""
    import subprocess
    from pathlib import Path
    repo = tmp_path / "GemBridge"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "remote", "add", "origin", "https://github.com/ynsr/GemBridge.git"], cwd=repo, check=True)
    subprocess.run(["git", "remote", "add", "upstream", "https://github.com/mingzi206-gh/GemBridge.git"], cwd=repo, check=True)
    # Exact and case-insensitive upstream match both pass
    trackers._guard_host_scoped_tracker("github:mingzi206-gh/GemBridge", str(repo))
    trackers._guard_host_scoped_tracker("github:MINGZI206-GH/gembridge", str(repo))
    outcome = trackers.check_or_record("github:mingzi206-gh/GemBridge", str(repo), yes=True, persist=True)
    assert outcome == "recorded"
    assert str(repo.resolve()) in [str(Path(r).resolve()) for r in trackers.linked_repos("github:mingzi206-gh/GemBridge")]


def test_guard_allows_github_fork_parent_without_upstream_remote(isolated_config, tmp_path, monkeypatch):
    """Issue #301: fork clone without upstream remote falls back to gh repo view --json isFork,parent."""
    import subprocess
    repo = tmp_path / "GemBridge"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "remote", "add", "origin", "https://github.com/ynsr/GemBridge.git"], cwd=repo, check=True)

    def fake_run_cmd(*args, **kwargs):
        if args[:3] == ("gh", "repo", "view"):
            return '{"isFork": true, "parent": {"owner": {"login": "mingzi206-gh"}, "name": "GemBridge"}}'
        raise AssertionError(f"unexpected run_cmd: {args}")

    monkeypatch.setattr(trackers, "run_cmd", fake_run_cmd)
    trackers._guard_host_scoped_tracker("github:mingzi206-gh/GemBridge", str(repo))


def test_guard_rejects_unrelated_repo_even_with_fallback(isolated_config, tmp_path, monkeypatch):
    """Unrelated repo (not a fork of tid) still raises exit 2."""
    import subprocess
    import pytest
    from workagent.errors import HarnessError
    repo = tmp_path / "GemBridge"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "remote", "add", "origin", "https://github.com/ynsr/GemBridge.git"], cwd=repo, check=True)
    monkeypatch.setattr(trackers, "run_cmd", lambda *a, **k: '{"isFork": false, "parent": null}')
    with pytest.raises(HarnessError) as exc:
        trackers._guard_host_scoped_tracker("github:other/unrelated", str(repo))
    assert exc.value.exit_code == 2
    assert "does not match repo remote" in str(exc.value)


def test_default_repo_for_ref_rule_1c_matches_upstream_remote(isolated_config, tmp_path, monkeypatch):
    """Rule 1c: first-time upstream PR paste resolves registered fork via its upstream remote."""
    import subprocess
    from workagent import store as _store
    repo = tmp_path / "GemBridge"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "remote", "add", "origin", "https://github.com/ynsr/GemBridge.git"], cwd=repo, check=True)
    subprocess.run(["git", "remote", "add", "upstream", "https://github.com/mingzi206-gh/GemBridge.git"], cwd=repo, check=True)
    monkeypatch.setattr(_store, "load_repos", lambda: {
        "GemBridge": {"path": str(repo), "remote": "https://github.com/ynsr/GemBridge.git"},
    })
    monkeypatch.setattr(trackers.refs, "fetch_pr_info", lambda parsed, cwd=None: {})
    assert trackers.default_repo_for_ref("https://github.com/mingzi206-gh/GemBridge/pull/49") == str(repo)


def test_default_repo_for_ref_rule_1c_ambiguous_returns_empty(isolated_config, tmp_path, monkeypatch):
    """Rule 1c returns '' when 2+ registered repos share the same upstream remote."""
    import subprocess
    from workagent import store as _store
    r1, r2 = tmp_path / "g1", tmp_path / "g2"
    for r in (r1, r2):
        r.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=r, check=True)
        subprocess.run(["git", "remote", "add", "origin", f"https://github.com/u/{r.name}.git"], cwd=r, check=True)
        subprocess.run(["git", "remote", "add", "upstream", "https://github.com/mingzi206-gh/GemBridge.git"], cwd=r, check=True)
    monkeypatch.setattr(_store, "load_repos", lambda: {
        "g1": {"path": str(r1), "remote": "https://github.com/u/g1.git"},
        "g2": {"path": str(r2), "remote": "https://github.com/u/g2.git"},
    })
    monkeypatch.setattr(trackers.refs, "fetch_pr_info", lambda parsed, cwd=None: {})
    assert trackers.default_repo_for_ref("https://github.com/mingzi206-gh/GemBridge/pull/49") == ""


def test_default_repo_for_issue_url_matches_registered_repo_https_and_ssh(isolated_config, monkeypatch):
    """Issue #312: GitHub/GitLab issue URLs and shorthands resolve registered repos (HTTPS + SSH)."""
    from workagent import store as _store
    monkeypatch.setattr(_store, "load_repos", lambda: {
        "gemdelegate": {"path": "/r/gemdelegate", "remote": "git@github.com:ynsr/gemdelegate.git"},
        "workagent": {"path": "/r/workagent", "remote": "https://github.com/ynsr/workagent.git"},
        "projectx": {"path": "/r/projectx", "remote": "git@git.jibit.cloud:server/projectx.git"},
    })
    assert trackers.default_repo_for_ref("https://github.com/ynsr/gemdelegate/issues/11") == "/r/gemdelegate"
    assert trackers.default_repo_for_ref("ynsr/gemdelegate#11") == "/r/gemdelegate"
    assert trackers.default_repo_for_ref("https://github.com/ynsr/workagent/issues/312") == "/r/workagent"
    assert trackers.default_repo_for_ref("https://git.jibit.cloud/server/projectx/-/issues/42") == "/r/projectx"
    default, cands = trackers.repos_for_ref("https://github.com/ynsr/gemdelegate/issues/11")
    assert default == "/r/gemdelegate"
    assert "/r/gemdelegate" in cands


def test_default_repo_for_issue_url_ignores_unrelated_jira_worktrees(isolated_config, tmp_path, monkeypatch):
    """Issue #312: unrelated Jira worktrees containing '11' never hijack GitHub issue #11."""
    from workagent import store as _store
    wt = tmp_path / "wt-1146"
    wt.mkdir()
    store.record_link("jira:IPG-1146@projectx", {
        "branch": "feat/IPG-1146--foo", "worktree": str(wt), "repo": "/r/projectx",
    })
    monkeypatch.setattr(_store, "load_repos", lambda: {
        "gemdelegate": {"path": "/r/gemdelegate", "remote": "https://github.com/ynsr/gemdelegate.git"},
        "projectx": {"path": "/r/projectx", "remote": "https://git.jibit.cloud/server/projectx.git"},
    })
    assert trackers.default_repo_for_ref("https://github.com/ynsr/gemdelegate/issues/11") == "/r/gemdelegate"


def test_resolve_for_tracker_auto_detects_registered_repo(isolated_config, tmp_path, monkeypatch):
    """Issue #312: host-scoped tracker with no explicit link auto-detects registered repo."""
    import subprocess
    from workagent import store as _store
    repo = tmp_path / "gemdelegate"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "remote", "add", "origin", "git@github.com:ynsr/gemdelegate.git"], cwd=repo, check=True)
    monkeypatch.setattr(_store, "load_repos", lambda: {
        "gemdelegate": {"path": str(repo), "remote": "git@github.com:ynsr/gemdelegate.git"},
    })
    got, outcome = trackers.resolve_for_tracker("github:ynsr/gemdelegate", None, tmp_path, yes=True)
    assert got == repo
    assert outcome == "recorded"


def test_resolve_for_tracker_skips_missing_registered_repo_dir(isolated_config, tmp_path, monkeypatch):
    """Stale registered repo path that no longer exists on disk is not auto-selected."""
    import pytest
    from workagent import store as _store
    from workagent.errors import HarnessError
    missing = tmp_path / "deleted-repo"
    monkeypatch.setattr(_store, "load_repos", lambda: {
        "gemdelegate": {"path": str(missing), "remote": "git@github.com:ynsr/gemdelegate.git"},
    })
    with pytest.raises(HarnessError) as exc:
        trackers.resolve_for_tracker("github:ynsr/gemdelegate", None, tmp_path, yes=True)
    assert exc.value.exit_code == 2


