"""Ref parsing round-trips."""

from __future__ import annotations

import json

from workagent import refs
from workagent.errors import HarnessError

import pytest


def test_github_issue_url():
    p = refs.parse_ref("https://github.com/OWNER/REPO/issues/22")
    assert p == {"kind": "issue", "tool": "gh", "repo": "OWNER/REPO",
                 "number": "22", "url": "https://github.com/OWNER/REPO/issues/22"}


def test_github_pr_url():
    p = refs.parse_ref("https://github.com/o/r/pull/33")
    assert p["kind"] == "pr" and p["tool"] == "gh" and p["number"] == "33"


def test_gitlab_issue_and_mr():
    assert refs.parse_ref("https://git.example.com/g/r/-/issues/430")["tool"] == "glab"
    m = refs.parse_ref("https://git.example.com/g/r/-/merge_requests/55")
    assert m["kind"] == "mr" and m["number"] == "55"


def test_shorthand_and_bare_number():
    assert refs.parse_ref("o/r#22")["repo"] == "o/r"
    assert refs.parse_ref("22")["kind"] == "issue_or_pr"


def test_shorthand_accepts_tracker_prefixed_repo():
    """Launch sends tracker-qualified refs like github:o/r#22; the repo
    field must not keep the tracker prefix (doubled github:github:o/r)."""
    p = refs.parse_ref("github:ynsr/harness#20")
    assert p["repo"] == "ynsr/harness" and p["number"] == "20"


def test_jira_prefixed_key_round_trip():
    """issue_key() emits jira:KEY; parse_ref must accept it back (issue #16)."""
    p = refs.parse_ref("jira:IPG-984")
    assert p["tool"] == "jira" and p["number"] == "IPG-984"


def test_unknown_rejected():
    with pytest.raises(HarnessError):
        refs.parse_ref("not a ref at all !!!")


def test_issue_key_stable():
    p = refs.parse_ref("https://github.com/o/r/issues/22")
    assert refs.issue_key(p) == "github:o/r#22"


def test_issue_key_jira_repo_suffix():
    p = refs.parse_ref("IPG-1011")
    assert refs.issue_key(p) == "jira:IPG-1011"
    assert refs.issue_key(p, "saman-ipg") == "jira:IPG-1011@saman-ipg"
    assert refs.issue_key(p, "/home/x/My Repo!") == "jira:IPG-1011@my-repo"
    # GitHub keys already embed the repo — suffix ignored.
    g = refs.parse_ref("https://github.com/o/r/issues/22")
    assert refs.issue_key(g, "other") == "github:o/r#22"


def test_related_issue_key():
    p_jira = refs.parse_ref("IPG-1011")
    p_gh = refs.parse_ref("https://github.com/o/r/issues/22")
    p_gl = refs.parse_ref("https://gitlab.com/g/r/-/issues/22")
    assert refs.related_issue_key(p_jira, "other") == "jira:IPG-1011@other"
    assert refs.related_issue_key(p_gh, "other") == "github:o/r#22@other"
    assert refs.related_issue_key(p_gl, "other") == "gitlab:g/r#22@other"
    assert refs.related_issue_key(p_gh, "/home/x/My Repo!") == "github:o/r#22@my-repo"
    assert refs.related_issue_key(p_gh, "") == "github:o/r#22"


def test_branch_key_repo_suffix():
    from pathlib import Path
    assert refs.branch_key("feat/33", "proj") == "feat/33@proj"
    assert refs.branch_key("feat/33", Path("/home/x/My Repo!")) == "feat/33@my-repo"
    assert refs.branch_key("feat/33", "") == "feat/33"
    assert refs.branch_key("", "proj") == ""


def test_split_issue_key_round_trip():
    assert refs.split_issue_key("jira:IPG-1011@saman-ipg") == ("jira:IPG-1011", "saman-ipg")
    assert refs.split_issue_key("jira:IPG-1011") == ("jira:IPG-1011", None)
    assert refs.split_issue_key("github:o/r#22") == ("github:o/r#22", None)
    assert refs.split_issue_key("github:o/r#22@other") == ("github:o/r#22", "other")
    assert refs.split_issue_key("gitlab:g/r#22@other") == ("gitlab:g/r#22", "other")
    assert refs.split_issue_key("gitlab:g/r#22") == ("gitlab:g/r#22", None)


def test_matching_issue_keys_dual_resolve():
    links = {"jira:IPG-1011@saman-ipg": {}, "jira:IPG-999": {}}
    assert refs.matching_issue_keys("jira:IPG-1011@saman-ipg", links) == ["jira:IPG-1011@saman-ipg"]
    assert refs.matching_issue_keys("jira:IPG-1011", links) == ["jira:IPG-1011@saman-ipg"]
    assert refs.matching_issue_keys("jira:IPG-999@other", links) == ["jira:IPG-999"]
    assert refs.matching_issue_keys("jira:IPG-404", links) == []


def test_issue_url_strips_repo_suffix(tmp_path, monkeypatch):
    cfg = tmp_path / "config.yml"
    cfg.write_text("server: https://jira.example.com\n")
    monkeypatch.setattr(refs, "_JIRA_CONFIGS", (cfg,))
    assert refs.issue_url("jira:IPG-1011@saman-ipg") == "https://jira.example.com/browse/IPG-1011"
    assert refs.issue_url("github:o/r#22@other") == "https://github.com/o/r/issues/22"


def test_fetch_pr_list_gh(monkeypatch):
    gh_json = json.dumps([
        {"number": 12, "state": "OPEN", "title": "B", "createdAt": "2026-09-02",
         "author": {"login": "bob"}, "url": "https://github.com/o/r/pull/12",
         "baseRefName": "main"},
        {"number": 11, "state": "MERGED", "title": "A", "createdAt": "2026-09-01",
         "author": {"login": "bob"}, "url": "https://github.com/o/r/pull/11",
         "baseRefName": "main"},
    ])
    monkeypatch.setattr(refs, "run_cmd", lambda *a, **k: gh_json)
    prs = refs.fetch_pr_list_for_branch("gh", "feat/x")
    assert prs[0] == {"number": 12, "state": "open", "title": "B",
                      "author": "bob", "created_at": "2026-09-02",
                      "url": "https://github.com/o/r/pull/12",
                      "target_branch": "main"}
    assert prs[1]["state"] == "merged"


def test_fetch_pr_list_glab(monkeypatch):
    """glab branch query must include merged/closed MRs, not just opened (#31)."""
    seen: list[list[str]] = []
    glab_json = json.dumps([
        {"iid": 1701, "state": "opened", "title": "X",
         "created_at": "2026-09-15T03:01:59Z", "author": {"username": "younes"},
         "web_url": "https://git.jibit.cloud/g/r/-/merge_requests/1701",
         "target_branch": "develop"},
        {"iid": 1720, "state": "merged", "title": "Y",
         "created_at": "2026-09-20T03:01:59Z", "author": {"username": "younes"},
         "web_url": "https://git.jibit.cloud/g/r/-/merge_requests/1720",
         "target_branch": "develop"},
    ])
    def fake_run(*a, **k):
        seen.append(list(a))
        return glab_json
    monkeypatch.setattr(refs, "run_cmd", fake_run)
    prs = refs.fetch_pr_list_for_branch("glab", "feat/x")
    assert "--all" in seen[0]
    assert prs == [{"number": 1701, "state": "open", "title": "X",
                    "author": "younes", "created_at": "2026-09-15T03:01:59Z",
                    "url": "https://git.jibit.cloud/g/r/-/merge_requests/1701",
                    "target_branch": "develop"},
                   {"number": 1720, "state": "merged", "title": "Y",
                    "author": "younes", "created_at": "2026-09-20T03:01:59Z",
                    "url": "https://git.jibit.cloud/g/r/-/merge_requests/1720",
                    "target_branch": "develop"}]


def test_latest_pr_picks_newest():
    prs = [{"number": 1, "created_at": "2026-09-01"},
           {"number": 2, "created_at": "2026-09-15"}]
    assert refs.latest_pr(prs)["number"] == 2
    assert refs.latest_pr([]) is None


def test_pick_branch_pr_prefers_latest_open():
    prs = [{"number": 1, "state": "merged", "created_at": "2026-09-01"},
           {"number": 2, "state": "closed", "created_at": "2026-09-20"},
           {"number": 3, "state": "open", "created_at": "2026-09-05"},
           {"number": 4, "state": "open", "created_at": "2026-09-15"}]
    assert refs.pick_branch_pr(prs)["number"] == 4
    # Newest closed PR does NOT win while an older open PR exists.
    assert refs.pick_branch_pr([
        {"number": 1, "state": "open", "created_at": "2026-09-01"},
        {"number": 2, "state": "closed", "created_at": "2026-09-20"},
    ])["number"] == 1
    # No open PR: latest overall (even merged) identifies the branch fate.
    assert refs.pick_branch_pr([
        {"number": 1, "state": "merged", "created_at": "2026-09-01"},
        {"number": 2, "state": "merged", "created_at": "2026-09-15"},
    ])["number"] == 2
    assert refs.pick_branch_pr([]) is None


def test_fetch_pr_merge_state_github(monkeypatch):
    import workagent.refs as r
    calls = []
    def fake(*a, **k):
        calls.append(a)
        return '{"state": "OPEN", "mergeable": "CONFLICTING", "mergeStateStatus": "DIRTY"}'
    monkeypatch.setattr(r, "run_cmd", fake)
    out = refs.fetch_pr_merge_state("https://github.com/o/r/pull/9")
    assert out == {"state": "OPEN", "mergeable": "CONFLICTING",
                   "merge_state": "DIRTY", "squash": False}
    assert "mergeStateStatus" in str(calls)
    assert "autoMergeRequest" in str(calls)


def test_fetch_pr_merge_state_github_squash_auto_merge(monkeypatch):
    import workagent.refs as r
    monkeypatch.setattr(
        r, "run_cmd",
        lambda *a, **k: '{"state": "OPEN", "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN", "autoMergeRequest": {"mergeMethod": "SQUASH"}}',
    )
    out = refs.fetch_pr_merge_state("https://github.com/o/r/pull/10")
    assert out["squash"] is True


def test_fetch_pr_merge_state_404_surfaces(monkeypatch):
    import workagent.refs as r
    from workagent.errors import HarnessError
    import pytest
    def fake(*a, **k):
        raise HarnessError("gh pr view failed: 404 Not Found")
    monkeypatch.setattr(r, "run_cmd", fake)
    with pytest.raises(HarnessError, match="404"):
        refs.fetch_pr_merge_state("https://github.com/o/r/pull/404")

def test_pr_url_for_number_not_a_pr_hint(monkeypatch):
    """gh 'Could not resolve to a PullRequest' → 'not a pull request' + start hint."""
    import workagent.refs as r
    def fake(*a, **k):
        raise HarnessError("gh pr view 22 failed: GraphQL: Could not resolve to a PullRequest")
    monkeypatch.setattr(r, "run_cmd", fake)
    with pytest.raises(HarnessError, match="is not a pull request"):
        refs.pr_url_for_number("o/r", "22")


def test_pr_url_for_number_transient_error_raw(monkeypatch):
    """Auth/rate-limit failures surface raw, not as 'not a pull request'."""
    import workagent.refs as r
    def fake(*a, **k):
        raise HarnessError("gh pr view 22 failed: HTTP 403 rate limit exceeded")
    monkeypatch.setattr(r, "run_cmd", fake)
    with pytest.raises(HarnessError, match="cannot resolve"):
        refs.pr_url_for_number("o/r", "22")


def test_fetch_pr_merge_state_gitlab_passes_json_flag(monkeypatch):
    """glab mr view needs -F json: without it the parse fails and every
    caller degrades to fresh=None (blind merge, no blocked-state gate)."""
    import workagent.refs as r
    calls = []
    def fake(*a, **k):
        calls.append(a)
        return ('{"state": "opened", "detailed_merge_status": '
                '"discussions_not_resolved", "has_conflicts": false}')
    monkeypatch.setattr(r, "run_cmd", fake)
    out = refs.fetch_pr_merge_state(
        "https://git.jibit.cloud/server/projectx/-/merge_requests/1")
    assert out == {"state": "opened",
                   "mergeable": "discussions_not_resolved",
                   "merge_state": "",
                   "squash": False}
    assert "-F" in calls[0] and "json" in calls[0]


def test_issue_url_stored_http_wins():
    assert refs.issue_url("jira:IPG-1", "https://x/browse/IPG-1") == "https://x/browse/IPG-1"


def test_issue_url_jira_from_site_config(tmp_path, monkeypatch):
    cfg = tmp_path / "config.yml"
    cfg.write_text("server: https://jira.example.com/\n")
    monkeypatch.setattr(refs, "_JIRA_CONFIGS", (cfg, tmp_path / "missing.yml"))
    assert refs.issue_url("jira:IPG-959") == "https://jira.example.com/browse/IPG-959"


def test_issue_url_jira_legacy_config_fallback(tmp_path, monkeypatch):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"url": "https://jira.example.com/"}))
    monkeypatch.setattr(refs, "_JIRA_CONFIGS", (tmp_path / "missing.yml", cfg))
    assert refs.issue_url("jira:IPG-959") == "https://jira.example.com/browse/IPG-959"


def test_issue_url_jira_site_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(refs, "_JIRA_CONFIGS", (tmp_path / "missing.yml",))
    assert refs.issue_url("jira:IPG-959") is None


def test_issue_url_jira_invalid_config_skipped(tmp_path, monkeypatch):
    bad = tmp_path / "bad.yml"
    bad.write_text("server: \n")
    good = tmp_path / "good.json"
    good.write_text(json.dumps({"url": "https://jira.example.com"}))
    monkeypatch.setattr(refs, "_JIRA_CONFIGS", (bad, good))
    assert refs.issue_url("jira:IPG-959") == "https://jira.example.com/browse/IPG-959"


def test_issue_url_github_and_gitlab():
    assert refs.issue_url("github:owner/repo#22") == "https://github.com/owner/repo/issues/22"
    assert refs.issue_url("github:local#22") is None
    assert refs.issue_url("gitlab:server/projectx#430") is None


def test_fetch_ci_gh_rollup(monkeypatch):
    calls = []

    def fake_run(cmd, *args, **kw):
        calls.append(args)
        return json.dumps({"statusCheckRollup": [
            {"conclusion": "SUCCESS", "detailsUrl": "https://github.com/o/r/actions/runs/1"},
            {"conclusion": "SUCCESS", "detailsUrl": "https://github.com/o/r/actions/runs/2"}]})

    monkeypatch.setattr(refs, "run_cmd", fake_run)
    assert refs.fetch_ci(
        "gh", "https://github.com/o/r/pull/9", "/repo") == (
            "success", "https://github.com/o/r/actions/runs/1")
    assert refs.fetch_ci_status(
        "gh", "https://github.com/o/r/pull/9", "/repo") == "success"
    assert calls == [("pr", "view", "https://github.com/o/r/pull/9",
                      "--json", "statusCheckRollup")] * 2
    monkeypatch.setattr(
        refs, "run_cmd",
        lambda *a, **k: json.dumps({"statusCheckRollup": [
            {"conclusion": "FAILURE", "detailsUrl": "https://github.com/o/r/actions/runs/9"}]}))
    assert refs.fetch_ci(
        "gh", "https://github.com/o/r/pull/9", "/repo") == (
            "failure", "https://github.com/o/r/actions/runs/9")


def test_fetch_ci_gh_rollup_precedence(monkeypatch):
    # any failure beats any running beats success
    monkeypatch.setattr(refs, "run_cmd", lambda *a, **k: json.dumps(
        {"statusCheckRollup": [
            {"conclusion": "SUCCESS", "detailsUrl": "https://github.com/o/r/actions/runs/1"},
            {"conclusion": "IN_PROGRESS", "detailsUrl": "https://github.com/o/r/actions/runs/2"},
            {"conclusion": "ACTION_REQUIRED", "detailsUrl": "https://github.com/o/r/actions/runs/3"}]}))
    assert refs.fetch_ci(
        "gh", "https://github.com/o/r/pull/9", "/repo") == (
            "failure", "https://github.com/o/r/actions/runs/3")
    monkeypatch.setattr(refs, "run_cmd", lambda *a, **k: json.dumps(
        {"statusCheckRollup": [
            {"conclusion": "SUCCESS", "detailsUrl": "https://github.com/o/r/actions/runs/1"},
            {"conclusion": "QUEUED", "detailsUrl": "https://github.com/o/r/actions/runs/2"}]}))
    assert refs.fetch_ci_status(
        "gh", "https://github.com/o/r/pull/9", "/repo") == "running"
    # empty rollup -> not_started
    monkeypatch.setattr(refs, "run_cmd",
                        lambda *a, **k: json.dumps({"statusCheckRollup": []}))
    assert refs.fetch_ci_status(
        "gh", "https://github.com/o/r/pull/9", "/repo") == "not_started"


def test_fetch_ci_glab_pipeline(monkeypatch):
    calls = []

    def fake_run(*args, **kw):
        calls.append(args)
        api = args[2] if len(args) > 2 else ""
        if api.endswith("/merge_requests/7"):
            return json.dumps({"sha": "newsha"})
        if "/jobs" in api:
            return json.dumps([{"id": 10, "web_url": "https://git.jibit.cloud/g/p/-/jobs/10"},
                               {"id": 11, "web_url": "https://git.jibit.cloud/g/p/-/jobs/11"}])
        return json.dumps([{"id": 1, "status": "failed", "sha": "oldsha"},
                           {"id": 2, "status": "success", "sha": "newsha"}])

    monkeypatch.setattr(refs, "run_cmd", fake_run)
    assert refs.fetch_ci(
        "glab", "https://git.jibit.cloud/g/p/-/merge_requests/7", "/repo"
    ) == ("success", "https://git.jibit.cloud/g/p/-/jobs/11")
    assert calls == [("glab", "api",
                      "projects/g%2Fp/merge_requests/7/pipelines",
                      "--hostname", "git.jibit.cloud"),
                     ("glab", "api",
                      "projects/g%2Fp/merge_requests/7",
                      "--hostname", "git.jibit.cloud"),
                     ("glab", "api",
                      "projects/g%2Fp/pipelines/2/jobs",
                      "--hostname", "git.jibit.cloud")]


def test_fetch_ci_glab_hostname_retry(monkeypatch):
    calls = []

    def fake_run(cmd, *args, **kw):
        calls.append(args)
        if "--hostname" in args:
            raise HarnessError("unknown flag")
        if len(args) > 1 and args[1].endswith("/merge_requests/7"):
            return json.dumps({"sha": "s1"})
        if len(args) > 1 and "/jobs" in args[1]:
            return json.dumps([{"id": 50, "web_url": "https://git.example.com/g/p/-/jobs/50"}])
        return json.dumps([{"id": 5, "status": "running", "sha": "s1"}])

    monkeypatch.setattr(refs, "run_cmd", fake_run)
    got = refs.fetch_ci(
        "glab", "https://git.example.com/g/p/-/merge_requests/7", "/repo")
    assert got == ("running", "https://git.example.com/g/p/-/jobs/50"), got
    assert len(calls) == 6, calls


def test_fetch_ci_glab_status_map(monkeypatch):
    for raw, want in (("canceled", "cancelled"), ("skipped", "not_started"),
                      ("pending", "running")):
        def fake_run(cmd, *args, r=raw, **kw):
            if len(args) > 1 and "/jobs" in args[1]:
                return json.dumps([{"id": 60, "web_url": "https://git.example.com/g/p/-/jobs/60"}])
            return json.dumps([{"id": 1, "status": r}])
        monkeypatch.setattr(refs, "run_cmd", fake_run)
        got = refs.fetch_ci(
            "glab", "https://git.example.com/g/p/-/merge_requests/7", "/repo")
        assert got[0] == want
        # only a real (non-not_started) pipeline resolves a job URL
        assert got[1] == ("" if want == "not_started"
                          else "https://git.example.com/g/p/-/jobs/60")


def test_ci_fetch_failure_is_soft(monkeypatch):
    def boom(*a, **k):
        raise HarnessError("timeout")

    monkeypatch.setattr(refs, "run_cmd", boom)
    assert refs.fetch_ci_status(
        "gh", "https://github.com/o/r/pull/9", "/repo") is None
    assert refs.fetch_ci(
        "glab", "https://git.jibit.cloud/g/p/-/merge_requests/7", "/repo"
    ) == (None, "")
    # unrecognized URL also degrades to None, no raise
    assert refs.fetch_ci_status(
        "glab", "https://example.com/bogus", "/repo") is None


def test_fetch_ci_glab_empty_jobs_falls_back_to_pipeline_url(monkeypatch):
    """A pipeline with no jobs (merge_request_event that never started) still
    yields the pipeline page so the badge never renders as a dead link."""
    def fake_run(cmd, *args, **kw):
        if len(args) > 1 and "/jobs" in args[1]:
            return json.dumps([])
        return json.dumps([{"id": 78899, "status": "failed",
                            "web_url": "https://git.example.com/g/p/-/pipelines/78899"}])

    monkeypatch.setattr(refs, "run_cmd", fake_run)
    assert refs.fetch_ci(
        "glab", "https://git.example.com/g/p/-/merge_requests/7", "/repo"
    ) == ("failure", "https://git.example.com/g/p/-/pipelines/78899")


def test_fetch_ci_glab_job_without_web_url_falls_back_to_pipeline(monkeypatch):
    """Job rows lacking web_url degrade to the pipeline page, not ''."""
    def fake_run(cmd, *args, **kw):
        if len(args) > 1 and "/jobs" in args[1]:
            return json.dumps([{"id": 60, "web_url": ""}])
        return json.dumps([{"id": 5, "status": "success",
                            "web_url": "https://git.example.com/g/p/-/pipelines/5"}])

    monkeypatch.setattr(refs, "run_cmd", fake_run)
    assert refs.fetch_ci(
        "glab", "https://git.example.com/g/p/-/merge_requests/7", "/repo"
    ) == ("success", "https://git.example.com/g/p/-/pipelines/5")


def test_fetch_ci_glab_empty_list(monkeypatch):
    monkeypatch.setattr(refs, "run_cmd", lambda *a, **k: json.dumps([]))
    assert refs.fetch_ci_status(
        "glab", "https://git.example.com/g/p/-/merge_requests/7", "/repo"
    ) == "not_started"

def test_fetch_pr_comment_stats_gh(monkeypatch):
    """Issue #28: gh counts # Code Review comments + thread resolution.

    Issue #32: plain bot comments without a `Status: RESOLVED` second line
    count as unresolved (no native resolution state on GitHub comments).
    """
    def fake_run(*a, **k):
        if "graphql" in a:
            return json.dumps({"data": {"repository": {"pullRequest": {
                "reviewThreads": {"nodes": [{"isResolved": True},
                                            {"isResolved": False}]}}}}})
        return json.dumps({"comments": [
            {"body": "# Code Review: looks good\nStatus: RESOLVED"},
            {"body": "  # Code Review follow-up"},
            {"body": "just a comment"}]})
    monkeypatch.setattr(refs, "run_cmd", fake_run)
    assert refs.fetch_pr_comment_stats(
        "gh", "https://github.com/o/r/pull/9", "/repo") == {
            "reviews": 2, "unresolved": 2, "resolved": 2}


def test_gh_bot_comment_resolved_marker():
    """Issue #32: `Status:\\s+RESOLVED` second line (case-insensitive) resolves."""
    assert refs._gh_bot_comment_resolved("# Code Review: ok\nStatus: RESOLVED")
    assert refs._gh_bot_comment_resolved("# Code Review: ok\n\n  Status: RESOLVED  \nbody text")
    assert refs._gh_bot_comment_resolved("# Code Review: ok\nstatus: resolved")
    assert refs._gh_bot_comment_resolved("# Code Review: ok\nSTATUS:   RESOLVED")
    assert refs._gh_bot_comment_resolved("# Code Review: ok\nStatus:\tRESOLVED")
    assert not refs._gh_bot_comment_resolved("# Code Review: open finding")
    assert not refs._gh_bot_comment_resolved("# Code Review: ok\nbody\nStatus: RESOLVED")
    assert not refs._gh_bot_comment_resolved("# Code Review: only header, no second line")
    assert not refs._gh_bot_comment_resolved("# Code Review: ok\nStatus:RESOLVED")
    assert not refs._gh_bot_comment_resolved("# Code Review: ok\nStatus: RESOLVED extra")
    assert not refs._gh_bot_comment_resolved("")


def test_fetch_pr_comment_stats_gh_rocket_reaction(monkeypatch):
    """Bot comments with a ROCKET reaction count as resolved."""
    def fake_run(*a, **k):
        if "graphql" in a:
            return json.dumps({"data": {"repository": {"pullRequest": {
                "reviewThreads": {"nodes": []}}}}})
        return json.dumps({"comments": [
            {"body": "# Code Review: resolved by reaction",
             "reactionGroups": [{"content": "ROCKET", "users": {"totalCount": 1}}]},
            {"body": "# Code Review: thumbs up only",
             "reactionGroups": [{"content": "THUMBS_UP", "users": {"totalCount": 1}}]},
            {"body": "# Code Review: zero rockets",
             "reactionGroups": [{"content": "ROCKET", "users": {"totalCount": 0}}]},
        ]})
    monkeypatch.setattr(refs, "run_cmd", fake_run)
    assert refs.fetch_pr_comment_stats(
        "gh", "https://github.com/o/r/pull/9", "/repo") == {
            "reviews": 3, "unresolved": 2, "resolved": 1}


def test_fetch_pr_comment_stats_gh_review_rocket_reaction(monkeypatch):
    """GitHub PR reviews starting with `# Code Review` honor ROCKET reactions."""
    def fake_run(*a, **k):
        if "graphql" in a:
            return json.dumps({"data": {"repository": {"pullRequest": {
                "reviewThreads": {"nodes": []},
                "reviews": {"nodes": [
                    {"id": "PRR_1", "body": "# Code Review\nFindings...",
                     "author": {"login": "bot"},
                     "reactions": {"totalCount": 1}},
                    {"id": "PRR_2", "body": "# Code Review\nOpen findings...",
                     "author": {"login": "bot"},
                     "reactions": {"totalCount": 0}},
                    {"id": "PRR_3", "body": "LGTM",
                     "author": {"login": "human"},
                     "reactions": {"totalCount": 0}},
                ]},
            }}}})
        return json.dumps({"comments": []})
    monkeypatch.setattr(refs, "run_cmd", fake_run)
    stats, threads = refs.fetch_pr_review_details(
        "gh", "https://github.com/o/r/pull/339", "/repo")
    assert stats == {"reviews": 2, "unresolved": 1, "resolved": 1}
    by_id = {t["thread_id"]: t for t in threads}
    assert by_id["PRR_1"]["is_bot"] and by_id["PRR_1"]["resolved"]
    assert by_id["PRR_2"]["is_bot"] and not by_id["PRR_2"]["resolved"]
    assert "PRR_3" not in by_id


def test_has_rocket_reaction_ignores_unfiltered_total_count():
    """Generic helper must not treat unfiltered reactions.totalCount as rocket."""
    from workagent import refs_reviews
    assert not refs_reviews._has_rocket_reaction({"reactions": {"totalCount": 1}})
    assert refs_reviews._has_rocket_reaction({"reactions": {"rocket": 1}})
    assert refs_reviews._has_rocket_reaction({"reactions": {"ROCKET": 2}})
    # Malformed non-int totalCount in reactionGroups must not raise.
    assert not refs_reviews._has_rocket_reaction(
        {"reactionGroups": [{"content": "ROCKET", "users": {"totalCount": "bad"}}]})
    assert not refs_reviews._has_rocket_reaction(
        {"reactionGroups": [{"content": "ROCKET", "users": {"totalCount": True}}]})


def test_glab_award_lookup_cap_warns_once(monkeypatch, capsys):
    """Hitting _MAX_GLAB_AWARD_LOOKUPS logs a single warning to stderr."""
    from workagent import refs_reviews
    lookups = [0]
    monkeypatch.setattr(refs, "run_cmd", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not call API")))
    assert not refs_reviews._glab_note_has_rocket("git.example.com", "g/p", "7", {"id": 1, "body": "x"}, "/repo", lookups)
    assert not refs_reviews._glab_note_has_rocket("git.example.com", "g/p", "7", {"id": 2, "body": "x"}, "/repo", lookups)
    err = capsys.readouterr().err
    assert err.count("award_emoji lookup cap (20) reached") == 1


def test_fetch_pr_comment_stats_glab_rocket_award_emoji(monkeypatch):
    """GitLab bot notes with a rocket award emoji (inline or API) count as resolved."""
    def fake_run(*a, **k):
        api = a[2] if len(a) > 2 else ""
        if "/notes/11/award_emoji" in api:
            return json.dumps([{"name": "rocket"}])
        if "/notes/12/award_emoji" in api:
            return json.dumps([{"name": "thumbsup"}])
        return json.dumps([
            {"resolved": False, "notes": [
                {"id": 10, "body": "# Code Review: inline rocket", "resolved": False,
                 "resolvable": True, "award_emoji": [{"name": "rocket"}]}]},
            {"resolved": False, "notes": [
                {"id": 11, "body": "# Code Review: api rocket", "resolved": False,
                 "resolvable": True}]},
            {"resolved": False, "notes": [
                {"id": 12, "body": "# Code Review: no rocket", "resolved": False,
                 "resolvable": True}]},
            # Inline diff note must ignore award_emoji / rocket reactions.
            {"resolved": False, "notes": [
                {"id": 13, "body": "# Code Review: inline diff", "resolved": False,
                 "resolvable": True, "type": "DiffNote",
                 "position": {"new_path": "a.py", "new_line": 10},
                 "award_emoji": [{"name": "rocket"}]}]},
        ])
    monkeypatch.setattr(refs, "run_cmd", fake_run)
    assert refs.fetch_pr_comment_stats(
        "glab", "https://git.example.com/g/p/-/merge_requests/7", "/repo") == {
            "reviews": 4, "unresolved": 2, "resolved": 2}


def test_fetch_pr_comment_stats_glab_non_resolvable_bot_note(monkeypatch):
    """Non-resolvable top-level GitLab bot notes must check rocket/marker, not default to resolved."""
    def fake_run(*a, **k):
        api = a[2] if len(a) > 2 else ""
        if "/notes/20/award_emoji" in api:
            return json.dumps([{"name": "rocket"}])
        if "/notes/21/award_emoji" in api:
            return json.dumps([])
        return json.dumps([
            {"resolved": False, "notes": [
                {"id": 20, "body": "# Code Review: resolved by api rocket",
                 "resolvable": False}]},
            {"resolved": False, "notes": [
                {"id": 21, "body": "# Code Review: still open",
                 "resolvable": False}]},
        ])
    monkeypatch.setattr(refs, "run_cmd", fake_run)
    assert refs.fetch_pr_comment_stats(
        "glab", "https://git.example.com/g/p/-/merge_requests/7", "/repo") == {
            "reviews": 2, "unresolved": 1, "resolved": 1}

def test_fetch_pr_comment_stats_glab(monkeypatch):
    """Issue #28: glab counts # Code Review notes + discussion resolution.
    A bot `# Code Review` note counts as resolved when natively resolved
    OR its second non-empty line matches `Status:\\s+RESOLVED`
    (case-insensitive); a bot discussion is resolved only when every bot
    note in it is resolved. Non-bot threads keep native resolution.
    """
    monkeypatch.setattr(refs, "run_cmd", lambda *a, **k: json.dumps([
        {"resolved": True, "notes": [
            {"body": "# Code Review: done", "resolved": True,
             "resolvable": True}]},
        {"notes": [{"body": "fix this", "resolved": False,
                    "resolvable": True}]},
        {"individual_note": True, "notes": [
            {"system": True, "body": "added 2 commits", "resolvable": False}]},
    ]))
    assert refs.fetch_pr_comment_stats(
        "glab", "https://git.example.com/g/p/-/merge_requests/7", "/repo") == {
            "reviews": 1, "unresolved": 1, "resolved": 1}


def test_fetch_pr_comment_stats_glab_bot_marker(monkeypatch):
    """Bot note resolved when natively resolved OR marker present (either suffices)."""
    monkeypatch.setattr(refs, "run_cmd", lambda *a, **k: json.dumps([
        # Marker present but native flags say unresolved → resolved anyway.
        {"resolved": False, "notes": [
            {"body": "# Code Review: ok\nStatus: RESOLVED", "resolved": False,
             "resolvable": True}]},
        # No marker but natively resolved → resolved (MR 1766 shape).
        {"resolved": True, "notes": [
            {"body": "# Code Review: open finding", "resolved": True,
             "resolvable": True}]},
        # Mixed bot notes in one discussion, none natively resolved and one
        # missing the marker → unresolved (all() required on both paths).
        {"notes": [
            {"body": "# Code Review: one\nStatus: RESOLVED",
             "resolved": False, "resolvable": True},
            {"body": "# Code Review: two", "resolved": False,
             "resolvable": True}]},
        # Non-bot thread keeps native resolution.
        {"resolved": True, "notes": [
            {"body": "looks good", "resolved": True, "resolvable": True}]},
    ]))
    assert refs.fetch_pr_comment_stats(
        "glab", "https://git.example.com/g/p/-/merge_requests/7", "/repo") == {
            "reviews": 4, "unresolved": 1, "resolved": 3}

def test_pr_comment_stats_failure_is_soft(monkeypatch):
    def boom(*a, **k):
        raise HarnessError("timeout")
    monkeypatch.setattr(refs, "run_cmd", boom)
    assert refs.fetch_pr_comment_stats(
        "gh", "https://github.com/o/r/pull/9", "/repo") is None
    assert refs.fetch_pr_comment_stats(
        "glab", "https://git.example.com/g/p/-/merge_requests/7", "/repo") is None


# ── fetch_open_prs / pr_key ───────────────────────────────────────────


def test_fetch_open_prs_gh(monkeypatch):
    calls = []

    def fake(*a, **k):
        calls.append((a, k))
        return json.dumps([
            {"number": 33, "title": "T1", "headRefName": "feat/x",
             "baseRefName": "main",
             "updatedAt": "2026-09-20T10:00:00Z",
             "url": "https://github.com/o/r/pull/33"}])

    monkeypatch.setattr(refs, "run_cmd", fake)
    prs = refs.fetch_open_prs("gh", "/repo")
    assert prs == [{"number": 33, "title": "T1", "branch": "feat/x",
                    "target_branch": "main",
                    "updated": "2026-09-20T10:00:00Z",
                    "url": "https://github.com/o/r/pull/33",
                    "author": "", "state": "OPEN"}]
    assert calls[0][0][:5] == ("gh", "pr", "list", "--state", "open")
    assert calls[0][1].get("cwd") == "/repo"


def test_fetch_open_prs_glab_state_flag(monkeypatch):
    calls = []

    def fake(*a, **k):
        calls.append(a)
        return json.dumps([{"iid": 1706, "title": "T2",
                            "source_branch": "feat/y",
                            "updated_at": "2026-09-21T00:06:18.549Z",
                            "state": "opened",
                            "web_url": "https://git.x/g/r/-/merge_requests/1706"}])

    monkeypatch.setattr(refs, "run_cmd", fake)
    prs = refs.fetch_open_prs("glab", "/repo")
    assert prs[0]["number"] == 1706 and prs[0]["branch"] == "feat/y"
    assert prs[0]["state"] == "OPEN" and prs[0]["updated"].endswith("Z")
    assert prs[0]["url"].endswith("/-/merge_requests/1706")
    assert prs[0]["author"] == ""
    assert calls[0][:4] == ("glab", "mr", "list", "--state")


def test_fetch_open_prs_glab_falls_back_without_state(monkeypatch):
    """glab ≥1.x `mr list` rejects --state and defaults to open MRs."""
    calls = []

    def fake(*a, **k):
        calls.append(a)
        if "--state" in a:
            raise HarnessError("Unknown flag: --state")
        return json.dumps([])

    monkeypatch.setattr(refs, "run_cmd", fake)
    assert refs.fetch_open_prs("glab", "/repo") == []
    assert len(calls) == 2 and "--state" not in calls[1]


def test_fetch_open_prs_unknown_tool(monkeypatch):
    with pytest.raises(HarnessError):
        refs.fetch_open_prs("bzr", "/repo")


def test_pr_key():
    assert refs.pr_key("https://github.com/o/r/pull/33") == "github:o/r#33"
    assert refs.pr_key(
        "https://git.jibit.cloud/server/projectx/-/merge_requests/1706"
    ) == "gitlab:git.jibit.cloud/server/projectx#1706"
    assert refs.pr_key("https://example.com/whatever") == ""
    assert refs.pr_key("") == ""


def test_fetch_ci_details_gh(monkeypatch):
    monkeypatch.setattr(refs, "run_cmd", lambda *a, **k: json.dumps({
        "statusCheckRollup": [
            {
                "name": "pytest",
                "status": "COMPLETED",
                "conclusion": "FAILURE",
                "detailsUrl": "https://github.com/o/r/runs/1",
            },
            {
                "name": "lint",
                "status": "COMPLETED",
                "conclusion": "SUCCESS",
                "detailsUrl": "https://github.com/o/r/runs/2",
            },
        ]
    }))
    state, url, checks = refs.fetch_ci_details("gh", "https://github.com/o/r/pull/151", "/repo")
    assert state == "failure"
    assert url == "https://github.com/o/r/runs/1"
    assert len(checks) == 2
    assert checks[0]["name"] == "pytest"
    assert checks[0]["conclusion"] == "failure"
    assert checks[1]["name"] == "lint"
    assert checks[1]["conclusion"] == "success"


def test_fetch_ci_details_glab_does_not_leak_or_fetch_older_commit_pipelines(monkeypatch):
    """Issue #199: when the last commit's pipeline has no jobs, older commits'
    pipelines must not be fetched or used for fallback URLs/checks."""
    calls = []

    def fake(*a, **k):
        api = a[2]
        calls.append(api)
        if api.endswith("/pipelines"):
            return json.dumps([
                {"id": 200, "status": "failed", "sha": "newsha", "web_url": "https://git.x/p/200"},
                {"id": 100, "status": "success", "sha": "oldsha", "web_url": "https://git.x/p/100"},
            ])
        if api.endswith("/merge_requests/9"):
            return json.dumps({"sha": "newsha"})
        if "/pipelines/200/jobs" in api:
            return json.dumps([])
        if "/pipelines/100/jobs" in api:
            return json.dumps([
                {"id": 10, "name": "old-job", "status": "success", "web_url": "https://git.x/j/10"},
            ])
        return "[]"

    monkeypatch.setattr(refs, "run_cmd", fake)
    state, url, checks = refs.fetch_ci_details(
        "glab", "https://git.x/g/r/-/merge_requests/9", "/repo"
    )
    assert state == "failure"
    assert url == "https://git.x/p/200"
    assert checks == []
    assert not any("/pipelines/100/jobs" in c for c in calls)


def test_fetch_ci_details_glab_preserves_newest_checks_without_web_url(monkeypatch):
    """When newest pipeline has jobs without web_url, its checks are preserved."""
    def fake(*a, **k):
        api = a[2]
        if api.endswith("/pipelines"):
            return json.dumps([
                {"id": 200, "status": "failed", "sha": "newsha", "web_url": "https://git.x/p/200"},
            ])
        if "/pipelines/200/jobs" in api:
            return json.dumps([
                {"id": 20, "name": "unit", "status": "failed", "web_url": ""},
            ])
        return "[]"

    monkeypatch.setattr(refs, "run_cmd", fake)
    state, url, checks = refs.fetch_ci_details(
        "glab", "https://git.x/g/r/-/merge_requests/9", "/repo"
    )
    assert state == "failure"
    assert url == "https://git.x/p/200"
    assert len(checks) == 1
    assert checks[0]["name"] == "unit"
    assert checks[0]["conclusion"] == "failure"

def test_fetch_ci_glab_prefers_failed_job_over_newer_success(monkeypatch):
    """Issue #116: pipeline listing jobs [..., failed 203729, success 203730]
    must link the failed job, not max(id)."""
    def fake(*a, **k):
        api = a[2]
        if "/pipelines/81409/jobs" in api:
            return json.dumps([
                {"id": 203729, "name": "test", "status": "failed",
                 "web_url": "https://git.jibit.cloud/server/ipg-commons/-/jobs/203729"},
                {"id": 203730, "name": "test", "status": "success",
                 "web_url": "https://git.jibit.cloud/server/ipg-commons/-/jobs/203730"},
            ])
        return json.dumps([{"id": 81409, "status": "failed",
                            "sha": "abc",
                            "web_url": "https://git.jibit.cloud/server/ipg-commons/-/pipelines/81409"}])

    monkeypatch.setattr(refs, "run_cmd", fake)
    state, url, checks = refs.fetch_ci_details(
        "glab", "https://git.jibit.cloud/server/ipg-commons/-/merge_requests/1", "/repo"
    )
    assert state == "failure"
    assert url == "https://git.jibit.cloud/server/ipg-commons/-/jobs/203729"
    assert {c["conclusion"] for c in checks} == {"failure", "success"}


def test_pick_job_url_prefers_running_over_success():
    from workagent.refs_ci import _pick_job_url
    jobs = [
        {"id": 1, "status": "success", "web_url": "https://x/j/1"},
        {"id": 2, "status": "running", "web_url": "https://x/j/2"},
    ]
    assert _pick_job_url(jobs) == "https://x/j/2"
    assert _pick_job_url([]) == ""
    # Jobs without web_url never compete.
    assert _pick_job_url([{"id": 3, "status": "failed", "web_url": ""}]) == ""
    # Issue #283: cancelled jobs (either spelling) are not failures; they only
    # win over skipped/manual leftovers.
    assert _pick_job_url([
        {"id": 1, "status": "skipped", "web_url": "https://x/j/1"},
        {"id": 2, "status": "canceled", "web_url": "https://x/j/2"},
    ]) == "https://x/j/2"
    assert _pick_job_url([
        {"id": 1, "status": "skipped", "web_url": "https://x/j/1"},
        {"id": 2, "status": "cancelled", "web_url": "https://x/j/2"},
    ]) == "https://x/j/2"
    # A real failure still wins over a cancelled job.
    assert _pick_job_url([
        {"id": 1, "status": "canceled", "web_url": "https://x/j/1"},
        {"id": 2, "status": "failed", "web_url": "https://x/j/2"},
    ]) == "https://x/j/2"

def test_fetch_pr_review_details_gh(monkeypatch):
    def fake(*a, **k):
        if a[:3] == ("gh", "pr", "view"):
            return json.dumps({
                "comments": [
                    {
                        "id": "IC_1",
                        "body": "# Code Review\nNeeds fix",
                        "author": {"login": "bot"},
                    }
                ]
            })
        return json.dumps({
            "data": {
                "repository": {
                    "pullRequest": {
                        "reviewThreads": {"nodes": [
                            {
                                "id": "PRRT_1",
                                "isResolved": False,
                                "comments": {"nodes": [
                                    {
                                        "body": "Handle None",
                                        "path": "src/a.py",
                                        "line": 12,
                                        "author": {"login": "alice"},
                                    }
                                ]},
                            }
                        ]},
                    }
                }
            }
        })

    monkeypatch.setattr(refs, "run_cmd", fake)
    stats, threads = refs.fetch_pr_review_details(
        "gh", "https://github.com/o/r/pull/151", "/repo"
    )
    assert stats == {"reviews": 1, "unresolved": 2, "resolved": 0}
    assert len(threads) == 2
    assert {t["thread_id"] for t in threads} == {"IC_1", "PRRT_1"}
    inline = next(t for t in threads if t["thread_id"] == "PRRT_1")
    assert inline["file"] == "src/a.py" and inline["line"] == 12 and not inline["resolved"]


def test_fetch_pr_review_details_glab(monkeypatch):
    monkeypatch.setattr(refs, "run_cmd", lambda *a, **k: json.dumps([
        {
            "id": "disc-1",
            "resolved": False,
            "notes": [
                {
                    "id": 101,
                    "body": "Check edge case",
                    "resolved": False,
                    "resolvable": True,
                    "author": {"username": "bob"},
                    "position": {"new_path": "src/b.py", "new_line": 33},
                    "updated_at": "2026-11-22T00:02:00Z",
                }
            ],
        },
        {
            "id": "disc-2",
            "resolved": True,
            "notes": [
                {
                    "id": 102,
                    "body": "# Code Review\nStatus: RESOLVED",
                    "resolved": True,
                    "resolvable": True,
                    "author": {"username": "review-bot"},
                    "updated_at": "2026-11-22T00:03:00Z",
                }
            ],
        },
    ]))
    stats, threads = refs.fetch_pr_review_details(
        "glab", "https://git.x/g/r/-/merge_requests/7", "/repo"
    )
    assert stats == {"reviews": 1, "unresolved": 1, "resolved": 1}
    assert len(threads) == 2
    t1 = next(t for t in threads if t["thread_id"] == "disc-1")
    assert t1["file"] == "src/b.py" and t1["line"] == 33 and not t1["resolved"]
    t2 = next(t for t in threads if t["thread_id"] == "disc-2")
    assert t2["is_bot"] and t2["resolved"]


def test_fetch_ci_glab_ignores_side_ci_security_when_main_fails(monkeypatch):
    """Issue #184: main CI (#81906) fails while later side-CI (#81907, security) passes."""
    def fake(*a, **k):
        api = a[2]
        if api.endswith("/pipelines"):
            return json.dumps([
                {"id": 81907, "status": "success", "sha": "a9892b0e",
                 "source": "merge_request_event",
                 "web_url": "https://git.jibit.cloud/server/projectx/-/pipelines/81907"},
                {"id": 81906, "status": "failed", "sha": "a9892b0e",
                 "source": "push",
                 "web_url": "https://git.jibit.cloud/server/projectx/-/pipelines/81906"},
            ])
        if "/pipelines/81907/jobs" in api:
            return json.dumps([
                {"id": 9001, "name": "trivy:source", "stage": "security", "status": "success",
                 "web_url": "https://git.jibit.cloud/server/projectx/-/jobs/9001"},
            ])
        if "/pipelines/81906/jobs" in api:
            return json.dumps([
                {"id": 8001, "name": "test", "stage": "check", "status": "failed",
                 "web_url": "https://git.jibit.cloud/server/projectx/-/jobs/8001"},
                {"id": 8002, "name": "trivy:source", "stage": "security", "status": "success",
                 "web_url": "https://git.jibit.cloud/server/projectx/-/jobs/8002"},
            ])
        return "[]"

    monkeypatch.setattr(refs, "run_cmd", fake)
    state, url, checks = refs.fetch_ci_details(
        "glab", "https://git.jibit.cloud/server/projectx/-/merge_requests/1823", "/repo"
    )
    assert state == "failure"
    assert url == "https://git.jibit.cloud/server/projectx/-/jobs/8001"
    assert [c["name"] for c in checks] == ["test", "trivy:source"]


def test_fetch_ci_glab_ignores_side_ci_when_main_passes(monkeypatch):
    """Issue #184: main CI passes while later side-CI fails -> still report success + main link."""
    def fake(*a, **k):
        api = a[2]
        if api.endswith("/pipelines"):
            return json.dumps([
                {"id": 81907, "status": "failed", "sha": "a9892b0e",
                 "source": "merge_request_event",
                 "web_url": "https://git.jibit.cloud/server/projectx/-/pipelines/81907"},
                {"id": 81906, "status": "success", "sha": "a9892b0e",
                 "source": "push",
                 "web_url": "https://git.jibit.cloud/server/projectx/-/pipelines/81906"},
            ])
        if "/pipelines/81907/jobs" in api:
            return json.dumps([
                {"id": 9001, "name": "trivy:source", "stage": "security", "status": "failed",
                 "web_url": "https://git.jibit.cloud/server/projectx/-/jobs/9001"},
            ])
        if "/pipelines/81906/jobs" in api:
            return json.dumps([
                {"id": 8001, "name": "test", "stage": "check", "status": "success",
                 "web_url": "https://git.jibit.cloud/server/projectx/-/jobs/8001"},
            ])
        return "[]"

    monkeypatch.setattr(refs, "run_cmd", fake)
    state, url = refs.fetch_ci(
        "glab", "https://git.jibit.cloud/server/projectx/-/merge_requests/1823", "/repo"
    )
    assert state == "success"
    assert url == "https://git.jibit.cloud/server/projectx/-/jobs/8001"


def test_fetch_ci_glab_falls_back_when_all_pipelines_match_side_ci(monkeypatch):
    """If only the side-CI pipeline exists for the SHA, fall back to it instead of not_started."""
    def fake(*a, **k):
        api = a[2]
        if api.endswith("/pipelines"):
            return json.dumps([
                {"id": 81907, "status": "success", "sha": "a9892b0e",
                 "source": "merge_request_event",
                 "web_url": "https://git.jibit.cloud/server/projectx/-/pipelines/81907"},
            ])
        if "/pipelines/81907/jobs" in api:
            return json.dumps([
                {"id": 9001, "name": "trivy:source", "stage": "security", "status": "success",
                 "web_url": "https://git.jibit.cloud/server/projectx/-/jobs/9001"},
            ])
        return "[]"

    monkeypatch.setattr(refs, "run_cmd", fake)
    state, url = refs.fetch_ci(
        "glab", "https://git.jibit.cloud/server/projectx/-/merge_requests/1823", "/repo"
    )
    assert state == "success"
    assert url == "https://git.jibit.cloud/server/projectx/-/jobs/9001"


def test_fetch_ci_branch_glab_ignores_side_ci(monkeypatch):
    """Branch CI lookup also ignores later side-CI pipelines on the same SHA."""
    def fake(*a, **k):
        api = a[2]
        if "/pipelines?" in api:
            return json.dumps([
                {"id": 81907, "status": "success", "sha": "a9892b0e",
                 "source": "merge_request_event",
                 "web_url": "https://git.jibit.cloud/server/projectx/-/pipelines/81907"},
                {"id": 81906, "status": "failed", "sha": "a9892b0e",
                 "source": "push",
                 "web_url": "https://git.jibit.cloud/server/projectx/-/pipelines/81906"},
            ])
        if "/pipelines/81907/jobs" in api:
            return json.dumps([
                {"id": 9001, "name": "trivy:source", "stage": "security", "status": "success",
                 "web_url": "https://git.jibit.cloud/server/projectx/-/jobs/9001"},
            ])
        if "/pipelines/81906/jobs" in api:
            return json.dumps([
                {"id": 8001, "name": "test", "stage": "check", "status": "failed",
                 "web_url": "https://git.jibit.cloud/server/projectx/-/jobs/8001"},
            ])
        return "[]"

    monkeypatch.setattr(refs, "run_cmd", fake)
    from workagent import refs_ci
    state, url = refs_ci.fetch_branch_ci(
        "glab", "https://git.jibit.cloud/server/projectx.git", "feat/x", "/repo"
    )
    assert state == "failure"
    assert url == "https://git.jibit.cloud/server/projectx/-/jobs/8001"


def test_fetch_ci_gh_ignores_configured_side_ci(monkeypatch):
    from workagent import refs_ci
    monkeypatch.setattr(refs_ci, "_repo_ci_ignore", lambda cwd: ["trivy-*"])
    monkeypatch.setattr(refs, "run_cmd", lambda *a, **k: json.dumps({
        "statusCheckRollup": [
            {"name": "test", "status": "COMPLETED", "conclusion": "SUCCESS",
             "detailsUrl": "https://github.com/o/r/runs/1"},
            {"name": "trivy-scan", "status": "COMPLETED", "conclusion": "FAILURE",
             "detailsUrl": "https://github.com/o/r/runs/2"},
        ]
    }))
    state, url, checks = refs.fetch_ci_details("gh", "https://github.com/o/r/pull/1", "/repo")
    assert state == "success"
    assert url == "https://github.com/o/r/runs/1"
    assert [c["name"] for c in checks] == ["test"]


def test_fetch_ci_glab_main_without_jobs_never_links_side_ci(monkeypatch):
    """Issue #184: main pipeline with no job URL must not fall back to a side-CI link."""
    def fake(*a, **k):
        api = a[2]
        if api.endswith("/pipelines"):
            return json.dumps([
                {"id": 81907, "status": "success", "sha": "a9892b0e",
                 "source": "merge_request_event",
                 "web_url": "https://git.jibit.cloud/server/projectx/-/pipelines/81907"},
                {"id": 81906, "status": "running", "sha": "a9892b0e",
                 "source": "push",
                 "web_url": "https://git.jibit.cloud/server/projectx/-/pipelines/81906"},
            ])
        if "/pipelines/81907/jobs" in api:
            return json.dumps([
                {"id": 9001, "name": "trivy:source", "stage": "security", "status": "success",
                 "web_url": "https://git.jibit.cloud/server/projectx/-/jobs/9001"},
            ])
        if "/pipelines/81906/jobs" in api:
            return "[]"  # main pipeline: nothing started yet
        return "[]"

    monkeypatch.setattr(refs, "run_cmd", fake)
    state, url = refs.fetch_ci(
        "glab", "https://git.jibit.cloud/server/projectx/-/merge_requests/1823", "/repo"
    )
    assert state == "running"
    assert url == "https://git.jibit.cloud/server/projectx/-/pipelines/81906"


def test_fetch_ci_glab_survives_jobs_api_failure(monkeypatch):
    """A transient jobs error on one candidate must not blank the CI cell."""
    from workagent.errors import HarnessError

    def fake(*a, **k):
        api = a[2]
        if api.endswith("/pipelines"):
            return json.dumps([
                {"id": 81907, "status": "success", "sha": "a9892b0e",
                 "source": "merge_request_event",
                 "web_url": "https://git.jibit.cloud/server/projectx/-/pipelines/81907"},
                {"id": 81906, "status": "failed", "sha": "a9892b0e",
                 "source": "push",
                 "web_url": "https://git.jibit.cloud/server/projectx/-/pipelines/81906"},
            ])
        if "/pipelines/81907/jobs" in api:
            return "{broken"
        if "/pipelines/81906/jobs" in api:
            return json.dumps([
                {"id": 8001, "name": "test", "stage": "check", "status": "failed",
                 "web_url": "https://git.jibit.cloud/server/projectx/-/jobs/8001"},
            ])
        return "[]"

    monkeypatch.setattr(refs, "run_cmd", fake)
    state, url = refs.fetch_ci(
        "glab", "https://git.jibit.cloud/server/projectx/-/merge_requests/1823", "/repo"
    )
    assert (state, url) == ("failure", "https://git.jibit.cloud/server/projectx/-/jobs/8001")


def test_repo_ci_ignore_prefers_longest_repo_path(monkeypatch):
    """Nested registered repos: the innermost match wins, not config order."""
    from workagent import refs_ci, store as _store
    monkeypatch.setattr(_store, "load_repos", lambda: {
        "outer": {"path": "/work", "ci_ignore": ["outer-ci"]},
        "inner": {"path": "/work/proj", "ci_ignore": ["trivy:*"]},
    })
    assert refs_ci._repo_ci_ignore("/work/proj/src") == ["trivy:*"]
    assert refs_ci._repo_ci_ignore("/work/other") == ["outer-ci"]


def test_repo_ci_ignore_resolves_linked_worktree(monkeypatch):
    """A linked worktree inherits its main repo's ci_ignore patterns."""
    from workagent import refs_ci, store as _store
    monkeypatch.setattr(_store, "load_repos", lambda: {
        "proj": {"path": "/work/proj", "ci_ignore": ["trivy:*"]},
    })
    monkeypatch.setattr(_store, "load_links", lambda: {
        "jira:IPG-1": {"worktree": "/wt/IPG-1", "repo": "/work/proj"},
    })
    assert refs_ci._repo_ci_ignore("/wt/IPG-1") == ["trivy:*"]
    assert refs_ci._repo_ci_ignore("/wt/IPG-1/src/sub") == ["trivy:*"]
    assert refs_ci._repo_ci_ignore("/wt/IPG-10") == []


def test_fetch_ci_glab_aggregates_all_pipelines_of_last_commit(monkeypatch):
    """Issue #199: all non-ignored pipelines on the MR's last commit are checked."""
    def fake(*a, **k):
        api = a[2]
        if api.endswith("/pipelines"):
            return json.dumps([
                {"id": 302, "status": "success", "sha": "headsha",
                 "source": "merge_request_event", "web_url": "https://git.x/p/302"},
                {"id": 301, "status": "failed", "sha": "headsha",
                 "source": "push", "web_url": "https://git.x/p/301"},
                {"id": 200, "status": "success", "sha": "oldsha",
                 "source": "push", "web_url": "https://git.x/p/200"},
            ])
        if api.endswith("/merge_requests/9"):
            return json.dumps({"sha": "headsha"})
        if "/pipelines/302/jobs" in api:
            return json.dumps([
                {"id": 20, "name": "lint", "stage": "check", "status": "success",
                 "web_url": "https://git.x/j/20"},
            ])
        if "/pipelines/301/jobs" in api:
            return json.dumps([
                {"id": 10, "name": "test", "stage": "check", "status": "failed",
                 "web_url": "https://git.x/j/10"},
            ])
        return "[]"

    monkeypatch.setattr(refs, "run_cmd", fake)
    state, url, checks = refs.fetch_ci_details(
        "glab", "https://git.x/g/r/-/merge_requests/9", "/repo"
    )
    assert state == "failure"
    assert url == "https://git.x/j/10"
    assert [c["name"] for c in checks] == ["lint", "test"]


def test_fetch_ci_glab_last_commit_without_pipelines_returns_not_started(monkeypatch):
    """Issue #199: when MR head_sha has no pipelines yet, older commits are ignored."""
    def fake(*a, **k):
        api = a[2]
        if api.endswith("/pipelines"):
            return json.dumps([
                {"id": 200, "status": "success", "sha": "oldsha",
                 "source": "push", "web_url": "https://git.x/p/200"},
            ])
        if api.endswith("/merge_requests/9"):
            return json.dumps({"sha": "brandnewsha"})
        return "[]"

    monkeypatch.setattr(refs, "run_cmd", fake)
    assert refs.fetch_ci_details(
        "glab", "https://git.x/g/r/-/merge_requests/9", "/repo"
    ) == ("not_started", "", [])


def test_fetch_ci_glab_prefers_mr_head_sha_over_retriggered_older_pipeline(monkeypatch):
    """Issue #199: a newer-id pipeline on an older commit must not shadow MR head_sha."""
    def fake(*a, **k):
        api = a[2]
        if api.endswith("/pipelines"):
            return json.dumps([
                {"id": 500, "status": "failed", "sha": "oldsha",
                 "source": "web", "web_url": "https://git.x/p/500"},
                {"id": 400, "status": "success", "sha": "headsha",
                 "source": "push", "web_url": "https://git.x/p/400"},
            ])
        if api.endswith("/merge_requests/9"):
            return json.dumps({"sha": "headsha"})
        if "/pipelines/400/jobs" in api:
            return json.dumps([
                {"id": 40, "name": "test", "stage": "check", "status": "success",
                 "web_url": "https://git.x/j/40"},
            ])
        return "[]"

    monkeypatch.setattr(refs, "run_cmd", fake)
    state, url, checks = refs.fetch_ci_details(
        "glab", "https://git.x/g/r/-/merge_requests/9", "/repo"
    )
    assert (state, url) == ("success", "https://git.x/j/40")
    assert [c["name"] for c in checks] == ["test"]


def test_fetch_ci_branch_gh_checks_all_runs_of_last_commit(monkeypatch):
    """Issue #199: branch CI on GitHub aggregates all runs of the remote head commit."""
    from workagent import refs_ci

    def fake(*a, **k):
        if a[:2] == ("gh", "api"):
            return json.dumps({"commit": {"sha": "head123"}})
        return json.dumps([
            {"name": "lint", "workflowName": "Lint", "status": "COMPLETED",
             "conclusion": "SUCCESS", "headSha": "head123",
             "url": "https://github.com/o/r/actions/runs/20"},
            {"name": "test", "workflowName": "Test", "status": "COMPLETED",
             "conclusion": "FAILURE", "headSha": "head123",
             "url": "https://github.com/o/r/actions/runs/19"},
            {"name": "test", "workflowName": "Test", "status": "COMPLETED",
             "conclusion": "SUCCESS", "headSha": "old999",
             "url": "https://github.com/o/r/actions/runs/10"},
        ])

    monkeypatch.setattr(refs, "run_cmd", fake)
    assert refs_ci.fetch_branch_ci("gh", "https://github.com/o/r.git", "feat/x", "/repo") == (
        "failure", "https://github.com/o/r/actions/runs/19"
    )

    # Head commit has no runs yet -> not_started (older commit runs ignored)
    def fake_no_head(*a, **k):
        if a[:2] == ("gh", "api"):
            return json.dumps({"commit": {"sha": "newhead"}})
        return json.dumps([
            {"name": "test", "workflowName": "Test", "status": "COMPLETED",
             "conclusion": "SUCCESS", "headSha": "old999",
             "url": "https://github.com/o/r/actions/runs/10"},
        ])

    monkeypatch.setattr(refs, "run_cmd", fake_no_head)
    assert refs_ci.fetch_branch_ci("gh", "https://github.com/o/r.git", "feat/x", "/repo") == (
        "not_started", ""
    )


def test_fetch_ci_branch_gh_does_not_keep_passing_url_when_failure_has_empty_url(monkeypatch):
    """Worse state resets worst_url even if empty, and a later same-state URL fills it."""
    from workagent import refs_ci

    def fake(*a, **k):
        if a[:2] == ("gh", "api"):
            return json.dumps({"commit": {"sha": "head123"}})
        return json.dumps([
            {"name": "lint", "workflowName": "Lint", "status": "COMPLETED",
             "conclusion": "SUCCESS", "headSha": "head123",
             "url": "https://github.com/o/r/actions/runs/30"},
            {"name": "build", "workflowName": "Build", "status": "COMPLETED",
             "conclusion": "FAILURE", "headSha": "head123", "url": ""},
            {"name": "test", "workflowName": "Test", "status": "COMPLETED",
             "conclusion": "FAILURE", "headSha": "head123",
             "url": "https://github.com/o/r/actions/runs/28"},
        ])

    monkeypatch.setattr(refs, "run_cmd", fake)
    assert refs_ci.fetch_branch_ci("gh", "https://github.com/o/r.git", "feat/x", "/repo") == (
        "failure", "https://github.com/o/r/actions/runs/28"
    )


def test_fetch_ci_branch_gh_passes_ghes_hostname_to_api(monkeypatch):
    """GHES remote host is forwarded through _api_gh (--hostname) for head SHA lookup."""
    from workagent import refs_ci

    api_calls = []

    def fake(*a, **k):
        if a[:2] == ("gh", "api"):
            api_calls.append(a)
            return json.dumps({"commit": {"sha": "head123"}})
        return json.dumps([
            {"name": "test", "workflowName": "Test", "status": "COMPLETED",
             "conclusion": "SUCCESS", "headSha": "head123",
             "url": "https://gh.corp.local/o/r/actions/runs/1"},
        ])

    monkeypatch.setattr(refs, "run_cmd", fake)
    assert refs_ci.fetch_branch_ci("gh", "https://gh.corp.local/o/r.git", "feat/x", "/repo") == (
        "success", "https://gh.corp.local/o/r/actions/runs/1"
    )
    assert api_calls == [("gh", "api", "repos/o/r/branches/feat%2Fx", "--hostname", "gh.corp.local")]


def test_fetch_ci_branch_glab_checks_all_pipelines_of_last_commit(monkeypatch):
    """Issue #199: branch CI on GitLab aggregates all non-ignored pipelines of remote head."""
    from workagent import refs_ci

    def fake(*a, **k):
        api = a[2]
        if "/repository/branches/" in api:
            return json.dumps({"commit": {"id": "head123"}})
        if "/pipelines?" in api:
            return json.dumps([
                {"id": 302, "status": "success", "sha": "head123",
                 "source": "push", "web_url": "https://git.x/p/302"},
                {"id": 301, "status": "running", "sha": "head123",
                 "source": "trigger", "web_url": "https://git.x/p/301"},
                {"id": 200, "status": "failed", "sha": "old999",
                 "source": "push", "web_url": "https://git.x/p/200"},
            ])
        if "/pipelines/302/jobs" in api:
            return json.dumps([
                {"id": 20, "name": "lint", "stage": "check", "status": "success",
                 "web_url": "https://git.x/j/20"},
            ])
        if "/pipelines/301/jobs" in api:
            return json.dumps([
                {"id": 10, "name": "e2e", "stage": "test", "status": "running",
                 "web_url": "https://git.x/j/10"},
            ])
        return "[]"

    monkeypatch.setattr(refs, "run_cmd", fake)
    assert refs_ci.fetch_branch_ci(
        "glab", "https://git.x/g/r.git", "feat/x", "/repo"
    ) == ("running", "https://git.x/j/10")


def test_fetch_ci_glab_failing_pipeline_without_jobs_keeps_failing_pipeline_url(monkeypatch):
    """If a failing pipeline on head_sha has no jobs, do not link a sibling passing job."""
    def fake(*a, **k):
        api = a[2]
        if api.endswith("/pipelines"):
            return json.dumps([
                {"id": 302, "status": "success", "sha": "headsha",
                 "source": "merge_request_event", "web_url": "https://git.x/p/302"},
                {"id": 301, "status": "failed", "sha": "headsha",
                 "source": "push", "web_url": "https://git.x/p/301"},
            ])
        if api.endswith("/merge_requests/9"):
            return json.dumps({"sha": "headsha"})
        if "/pipelines/302/jobs" in api:
            return json.dumps([
                {"id": 20, "name": "lint", "stage": "check", "status": "success",
                 "web_url": "https://git.x/j/20"},
            ])
        return "[]"

    monkeypatch.setattr(refs, "run_cmd", fake)
    state, url, _ = refs.fetch_ci_details(
        "glab", "https://git.x/g/r/-/merge_requests/9", "/repo"
    )
    assert (state, url) == ("failure", "https://git.x/p/301")


def test_fetch_ci_branch_gh_ignores_configured_side_ci(monkeypatch):
    """Branch CI lookup on GitHub skips runs matching ci_ignore and falls back if all match."""
    from workagent import refs_ci
    monkeypatch.setattr(refs_ci, "_repo_ci_ignore", lambda cwd: ["trivy*", "security*"])

    # data[0] matches ci_ignore via workflowName -> pick data[1] (main run).
    monkeypatch.setattr(refs, "run_cmd", lambda *a, **k: json.dumps([
        {"name": "scan", "workflowName": "Security Scan", "status": "COMPLETED",
         "conclusion": "SUCCESS", "url": "https://github.com/o/r/actions/runs/2"},
        {"name": "CI", "workflowName": "Build & Test", "status": "COMPLETED",
         "conclusion": "FAILURE", "url": "https://github.com/o/r/actions/runs/1"},
    ]))
    state, url = refs_ci.fetch_branch_ci("gh", "https://github.com/o/r.git", "feat/x", "/repo")
    assert (state, url) == ("failure", "https://github.com/o/r/actions/runs/1")

    # data[0] matches ci_ignore via name -> pick data[1].
    monkeypatch.setattr(refs, "run_cmd", lambda *a, **k: json.dumps([
        {"name": "trivy-scan", "workflowName": "Misc", "status": "COMPLETED",
         "conclusion": "FAILURE", "url": "https://github.com/o/r/actions/runs/4"},
        {"name": "pytest", "workflowName": "CI", "status": "COMPLETED",
         "conclusion": "SUCCESS", "url": "https://github.com/o/r/actions/runs/3"},
    ]))
    state, url = refs_ci.fetch_branch_ci("gh", "https://github.com/o/r.git", "feat/x", "/repo")
    assert (state, url) == ("success", "https://github.com/o/r/actions/runs/3")

    # All runs match ci_ignore -> fall back to data[0] rather than not_started.
    monkeypatch.setattr(refs, "run_cmd", lambda *a, **k: json.dumps([
        {"name": "trivy-scan", "workflowName": "Security", "status": "COMPLETED",
         "conclusion": "SUCCESS", "url": "https://github.com/o/r/actions/runs/6"},
        {"name": "security-audit", "workflowName": "Security", "status": "COMPLETED",
         "conclusion": "FAILURE", "url": "https://github.com/o/r/actions/runs/5"},
    ]))
    state, url = refs_ci.fetch_branch_ci("gh", "https://github.com/o/r.git", "feat/x", "/repo")
    assert (state, url) == ("success", "https://github.com/o/r/actions/runs/6")


def test_fetch_ci_job_log_gitlab_tails_50_lines_and_strips_ansi(monkeypatch):
    from workagent import refs_ci

    calls = []
    raw_lines = [f"\x1b[31mline {i}\x1b[0m" for i in range(1, 71)]
    raw_lines.append("progress 10%\rprogress 100% FAILED")

    def fake(*args, **kwargs):
        calls.append(args)
        return "\n".join(raw_lines)

    monkeypatch.setattr(refs, "run_cmd", fake)
    out = refs_ci.fetch_ci_job_log(
        "glab",
        "https://git.jibit.cloud/server/projectx/-/jobs/203729",
        cwd="/repo",
    )
    assert calls == [(
        "glab", "api", "projects/server%2Fprojectx/jobs/203729/trace",
        "--hostname", "git.jibit.cloud",
    )]
    lines = out.splitlines()
    assert len(lines) == 50
    assert lines[0] == "line 22"
    assert lines[-2] == "line 70"
    assert lines[-1] == "progress 100% FAILED"
    assert "\x1b[" not in out


def test_fetch_ci_job_log_gitlab_pipeline_url_picks_failed_job(monkeypatch):
    from workagent import refs_ci

    def fake(*args, **kwargs):
        api = args[2]
        if "/pipelines/81409/jobs" in api:
            return json.dumps([
                {"id": 100, "name": "lint", "status": "success"},
                {"id": 101, "name": "test", "status": "failed"},
            ])
        if "/jobs/101/trace" in api:
            return "FAILED test_foo\n"
        return ""

    monkeypatch.setattr(refs, "run_cmd", fake)
    out = refs_ci.fetch_ci_job_log(
        "glab",
        "https://git.jibit.cloud/server/projectx/-/pipelines/81409",
        cwd="/repo",
    )
    assert out == "FAILED test_foo"


def test_fetch_ci_job_log_github_variants(monkeypatch):
    from workagent import refs_ci

    calls = []

    def fake_run_job(*args, **kwargs):
        calls.append(args)
        return "\n".join(f"gh-line-{i}" for i in range(1, 65))

    monkeypatch.setattr(refs, "run_cmd", fake_run_job)
    out = refs_ci.fetch_ci_job_log(
        "gh",
        "https://github.com/ynsr/workagent/actions/runs/555/job/777",
        cwd="/repo",
    )
    assert calls == [(
        "gh", "run", "view", "555", "--job", "777", "--log-failed", "--repo", "ynsr/workagent"
    )]
    assert len(out.splitlines()) == 50
    assert out.splitlines()[0] == "gh-line-15"
    assert out.splitlines()[-1] == "gh-line-64"

    # Empty --log-failed falls back to gh api job logs
    calls.clear()

    def fake_fallback(*args, **kwargs):
        calls.append(args)
        if "run" in args:
            return ""
        return "job cancelled by user"

    monkeypatch.setattr(refs, "run_cmd", fake_fallback)
    out_fb = refs_ci.fetch_ci_job_log(
        "gh",
        "https://github.com/ynsr/workagent/actions/runs/555/job/777",
        cwd="/repo",
    )
    assert out_fb == "job cancelled by user"
    assert calls[1] == ("gh", "api", "repos/ynsr/workagent/actions/jobs/777/logs")

    # /runs/<id> (including query string) and ?check_run_id=<id>
    calls.clear()
    monkeypatch.setattr(refs, "run_cmd", lambda *a, **k: (calls.append(a) or "api check log"))
    assert refs_ci.fetch_ci_job_log("gh", "https://github.com/ynsr/workagent/runs/999") == "api check log"
    assert refs_ci.fetch_ci_job_log(
        "gh", "https://github.com/ynsr/workagent/runs/999?check_suite_focus=true"
    ) == "api check log"
    assert refs_ci.fetch_ci_job_log(
        "gh", "https://github.com/ynsr/workagent/pull/12/checks?check_run_id=888"
    ) == "api check log"
    assert calls == [
        ("gh", "api", "repos/ynsr/workagent/actions/jobs/999/logs"),
        ("gh", "api", "repos/ynsr/workagent/actions/jobs/999/logs"),
        ("gh", "api", "repos/ynsr/workagent/actions/jobs/888/logs"),
    ]


def test_fetch_ci_job_log_soft_fails_and_populate_failing_check_logs(monkeypatch):
    from workagent import refs_ci
    from workagent.errors import HarnessError

    def boom(*_a, **_k):
        raise HarnessError("network down")

    monkeypatch.setattr(refs, "run_cmd", boom)
    assert refs_ci.fetch_ci_job_log("gh", "https://github.com/o/r/actions/runs/1/job/2") == ""
    assert refs_ci.fetch_ci_job_log("gh", "https://external-ci.example/build/1") == ""

    fetched_urls = []

    def fake_ok(*args, **kwargs):
        fetched_urls.append(args)
        return "AssertionError: boom"

    monkeypatch.setattr(refs, "run_cmd", fake_ok)
    checks = [
        {"name": "lint", "status": "completed", "conclusion": "success",
         "url": "https://github.com/o/r/actions/runs/1/job/10", "log_tail": ""},
        {"name": "test", "status": "completed", "conclusion": "failure",
         "url": "https://github.com/o/r/actions/runs/1/job/20", "log_tail": ""},
        {"name": "cached", "status": "completed", "conclusion": "failure",
         "url": "https://github.com/o/r/actions/runs/1/job/30", "log_tail": "already here"},
    ]
    refs_ci.populate_failing_check_logs("gh", checks, cwd="/repo")
    assert checks[0]["log_tail"] == ""
    assert checks[1]["log_tail"] == "AssertionError: boom"
    assert checks[2]["log_tail"] == "already here"
    assert len(fetched_urls) == 1


def test_strip_ansi_and_cr_preserves_line_with_trailing_cr():
    from workagent import refs_ci

    assert refs_ci._strip_ansi_and_cr("FAILED test_x\r") == "FAILED test_x"
    assert refs_ci._strip_ansi_and_cr("progress 10%\rprogress 20%\r\nnext") == "progress 20%\nnext"


def test_populate_failing_check_logs_dedups_urls_and_uses_fallback_url(monkeypatch):
    from workagent import refs_ci

    calls = []

    def fake_fetch(tool, url, *, cwd=None, tail_lines=50):
        calls.append((tool, url, cwd))
        return f"log for {url}"

    monkeypatch.setattr(refs_ci, "fetch_ci_job_log", fake_fetch)
    pipeline_url = "https://git.jibit.cloud/server/projectx/-/pipelines/81409"
    checks = [
        {"name": "job1", "status": "failed", "conclusion": "failure", "url": "", "log_tail": ""},
        {"name": "job2", "status": "failed", "conclusion": "failure", "url": "", "log_tail": ""},
        {"name": "job3", "status": "failed", "conclusion": "failure", "url": pipeline_url, "log_tail": ""},
        {"name": "job4", "status": "failed", "conclusion": "failure",
         "url": "https://git.jibit.cloud/server/projectx/-/jobs/999", "log_tail": ""},
    ]
    refs_ci.populate_failing_check_logs(
        "glab", checks, cwd="/repo", max_checks=2, fallback_url=pipeline_url
    )
    assert calls == [
        ("glab", pipeline_url, "/repo"),
        ("glab", "https://git.jibit.cloud/server/projectx/-/jobs/999", "/repo"),
    ]
    assert checks[0]["url"] == pipeline_url
    assert checks[1]["url"] == pipeline_url
    assert checks[0]["log_tail"] == f"log for {pipeline_url}"
    assert checks[1]["log_tail"] == f"log for {pipeline_url}"
    assert checks[2]["log_tail"] == f"log for {pipeline_url}"
    assert checks[3]["log_tail"] == "log for https://git.jibit.cloud/server/projectx/-/jobs/999"


def test_infer_pr_tool_detects_ghes_gitlab_and_cached():
    from workagent import refs_ci

    assert refs_ci.infer_pr_tool("https://ghe.example.com/org/repo/pull/12") == "gh"
    assert refs_ci.infer_pr_tool("https://github.com/org/repo/pull/12") == "gh"
    assert refs_ci.infer_pr_tool("https://git.jibit.cloud/server/projectx/-/merge_requests/10") == "glab"
    assert refs_ci.infer_pr_tool("https://ghe.example.com/org/repo/pull/12", {"tool": "glab"}) == "glab"
    assert refs_ci.infer_pr_tool("") == ""


def test_fetch_ci_glab_running_pipeline_escalates_on_required_failed_job(monkeypatch):
    """Issue #279: running GitLab pipeline with a failed required job reports failure immediately."""
    def fake_run(cmd, *args, **kw):
        api = args[1] if len(args) > 1 else ""
        if api.endswith("/pipelines"):
            return json.dumps([
                {"id": 83551, "status": "running", "sha": "abc123", "source": "push",
                 "web_url": "https://git.example.com/g/p/-/pipelines/83551"},
            ])
        if api.endswith("/merge_requests/1858"):
            return json.dumps({"sha": "abc123"})
        if "/pipelines/83551/jobs" in api:
            return json.dumps([
                {"id": 211936, "name": "script-tests", "stage": "check", "status": "success",
                 "allow_failure": False, "web_url": "https://git.example.com/g/p/-/jobs/211936"},
                {"id": 211937, "name": "test", "stage": "test", "status": "failed",
                 "allow_failure": False, "web_url": "https://git.example.com/g/p/-/jobs/211937"},
                {"id": 211938, "name": "trivy:source", "stage": "security", "status": "running",
                 "allow_failure": True, "web_url": "https://git.example.com/g/p/-/jobs/211938"},
                {"id": 211939, "name": "trivy:ship", "stage": "security", "status": "created",
                 "allow_failure": True, "web_url": "https://git.example.com/g/p/-/jobs/211939"},
            ])
        return "[]"

    monkeypatch.setattr(refs, "run_cmd", fake_run)
    state, url, checks = refs.fetch_ci_details(
        "glab", "https://git.example.com/g/p/-/merge_requests/1858", "/repo"
    )
    assert state == "failure"
    assert url == "https://git.example.com/g/p/-/jobs/211937"
    assert any(c["name"] == "test" and c["conclusion"] == "failure" for c in checks)


def test_fetch_ci_glab_running_pipeline_ignores_allow_failure_job(monkeypatch):
    """Issue #279: a failed allow_failure=True job must not escalate a running pipeline."""
    def fake_run(cmd, *args, **kw):
        api = args[1] if len(args) > 1 else ""
        if api.endswith("/pipelines"):
            return json.dumps([
                {"id": 900, "status": "running", "sha": "abc123", "source": "push",
                 "web_url": "https://git.example.com/g/p/-/pipelines/900"},
            ])
        if api.endswith("/merge_requests/10"):
            return json.dumps({"sha": "abc123"})
        if "/pipelines/900/jobs" in api:
            return json.dumps([
                {"id": 10, "name": "trivy:source", "stage": "security", "status": "failed",
                 "allow_failure": True, "web_url": "https://git.example.com/g/p/-/jobs/10"},
                {"id": 11, "name": "test", "stage": "test", "status": "running",
                 "allow_failure": False, "web_url": "https://git.example.com/g/p/-/jobs/11"},
            ])
        return "[]"

    monkeypatch.setattr(refs, "run_cmd", fake_run)
    state, url, _ = refs.fetch_ci_details(
        "glab", "https://git.example.com/g/p/-/merge_requests/10", "/repo"
    )
    assert state == "running"
    assert url == "https://git.example.com/g/p/-/jobs/11"


def test_fetch_ci_glab_running_pipeline_respects_ci_ignore_and_retries(monkeypatch):
    """Issue #279: ignored jobs and superseded retried job failures do not escalate running pipelines."""
    from workagent import refs_ci

    monkeypatch.setattr(refs_ci, "_repo_ci_ignore", lambda cwd: ["flaky:*"])

    def fake_run(cmd, *args, **kw):
        api = args[1] if len(args) > 1 else ""
        if api.endswith("/pipelines"):
            return json.dumps([
                {"id": 901, "status": "running", "sha": "abc123", "source": "push",
                 "web_url": "https://git.example.com/g/p/-/pipelines/901"},
            ])
        if api.endswith("/merge_requests/11"):
            return json.dumps({"sha": "abc123"})
        if "/pipelines/901/jobs" in api:
            return json.dumps([
                {"id": 10, "name": "test", "stage": "test", "status": "failed",
                 "allow_failure": False, "web_url": "https://git.example.com/g/p/-/jobs/10"},
                {"id": 20, "name": "test", "stage": "test", "status": "running",
                 "allow_failure": False, "web_url": "https://git.example.com/g/p/-/jobs/20"},
                {"id": 21, "name": "flaky:e2e", "stage": "e2e", "status": "failed",
                 "allow_failure": False, "web_url": "https://git.example.com/g/p/-/jobs/21"},
            ])
        return "[]"

    monkeypatch.setattr(refs, "run_cmd", fake_run)
    state, url, _ = refs.fetch_ci_details(
        "glab", "https://git.example.com/g/p/-/merge_requests/11", "/repo"
    )
    assert state == "running"
    assert url == "https://git.example.com/g/p/-/jobs/20"


def test_fetch_ci_glab_success_pipeline_with_allow_failure_stays_success(monkeypatch):
    """A completed success pipeline with a failed allow_failure=True job remains success."""
    def fake_run(cmd, *args, **kw):
        api = args[1] if len(args) > 1 else ""
        if api.endswith("/pipelines"):
            return json.dumps([
                {"id": 902, "status": "success", "sha": "abc123", "source": "push",
                 "web_url": "https://git.example.com/g/p/-/pipelines/902"},
            ])
        if api.endswith("/merge_requests/12"):
            return json.dumps({"sha": "abc123"})
        if "/pipelines/902/jobs" in api:
            return json.dumps([
                {"id": 30, "name": "test", "stage": "test", "status": "success",
                 "allow_failure": False, "web_url": "https://git.example.com/g/p/-/jobs/30"},
                {"id": 31, "name": "trivy:source", "stage": "security", "status": "failed",
                 "allow_failure": True, "web_url": "https://git.example.com/g/p/-/jobs/31"},
            ])
        return "[]"

    monkeypatch.setattr(refs, "run_cmd", fake_run)
    state, _, _ = refs.fetch_ci_details(
        "glab", "https://git.example.com/g/p/-/merge_requests/12", "/repo"
    )
    assert state == "success"


def test_pick_job_url_prefers_required_failed_job_over_allow_failure():
    from workagent import refs_ci

    jobs = [
        {"id": 100, "status": "failed", "allow_failure": False,
         "web_url": "https://git.example.com/g/p/-/jobs/100"},
        {"id": 200, "status": "failed", "allow_failure": True,
         "web_url": "https://git.example.com/g/p/-/jobs/200"},
    ]
    assert refs_ci._pick_job_url(jobs) == "https://git.example.com/g/p/-/jobs/100"


def test_pick_job_url_respects_retries_and_ci_ignore():
    from workagent import refs_ci

    jobs = [
        {"id": 10, "name": "test", "stage": "test", "status": "failed",
         "allow_failure": False, "web_url": "https://git.example.com/g/p/-/jobs/10"},
        {"id": 20, "name": "test", "stage": "test", "status": "success",
         "allow_failure": False, "web_url": "https://git.example.com/g/p/-/jobs/20"},
        {"id": 30, "name": "lint", "stage": "lint", "status": "failed",
         "allow_failure": False, "web_url": "https://git.example.com/g/p/-/jobs/30"},
        {"id": 40, "name": "flaky:e2e", "stage": "e2e", "status": "failed",
         "allow_failure": False, "web_url": "https://git.example.com/g/p/-/jobs/40"},
    ]
    assert refs_ci._pick_job_url(jobs, ["flaky:*"]) == "https://git.example.com/g/p/-/jobs/30"


def test_issue283_glab_cancelled_pipeline_is_not_failure(monkeypatch):
    """Issue #283: a cancelled GitLab pipeline/job is `cancelled`, never `failure`."""
    from workagent import refs_ci

    assert refs_ci._glab_state("canceled") == "cancelled"
    assert refs_ci._glab_state("cancelled") == "cancelled"
    assert refs_ci._glab_state("failed") == "failure"

    def fake(*a, **k):
        api = a[2]
        if api.endswith("/pipelines"):
            return json.dumps([
                {"id": 83555, "status": "canceled", "sha": "abc",
                 "source": "push", "web_url": "https://git.x/p/83555"},
            ])
        if api.endswith("/merge_requests/7"):
            return json.dumps({"sha": "abc"})
        if "/pipelines/83555/jobs" in api:
            return json.dumps([
                {"id": 500, "name": "test", "stage": "check", "status": "canceled",
                 "allow_failure": False, "web_url": "https://git.x/j/500"},
            ])
        return "[]"

    monkeypatch.setattr(refs, "run_cmd", fake)
    state, url, checks = refs.fetch_ci_details(
        "glab", "https://git.x/g/r/-/merge_requests/7", "/repo")
    assert state == "cancelled"
    assert url == "https://git.x/j/500"
    assert {c["conclusion"] for c in checks} == {"cancelled"}


def test_issue283_gh_cancelled_check_is_not_failure(monkeypatch):
    """Issue #283: `CANCELLED` check runs on GitHub map to `cancelled`."""
    monkeypatch.setattr(refs, "run_cmd", lambda *a, **k: json.dumps({
        "statusCheckRollup": [
            {"name": "pytest", "status": "COMPLETED", "conclusion": "CANCELLED",
             "detailsUrl": "https://github.com/o/r/actions/runs/1"},
        ]
    }))
    assert refs.fetch_ci_details(
        "gh", "https://github.com/o/r/pull/9", "/repo")[0] == "cancelled"
    assert refs.fetch_ci_status(
        "gh", "https://github.com/o/r/pull/9", "/repo") == "cancelled"

    # A real failure still beats a cancelled sibling.
    monkeypatch.setattr(refs, "run_cmd", lambda *a, **k: json.dumps({
        "statusCheckRollup": [
            {"name": "pytest", "status": "COMPLETED", "conclusion": "CANCELLED",
             "detailsUrl": "https://github.com/o/r/actions/runs/1"},
            {"name": "lint", "status": "COMPLETED", "conclusion": "FAILURE",
             "detailsUrl": "https://github.com/o/r/actions/runs/2"},
        ]
    }))
    assert refs.fetch_ci(
        "gh", "https://github.com/o/r/pull/9", "/repo") == (
            "failure", "https://github.com/o/r/actions/runs/2")


def test_issue283_cancelled_job_does_not_escalate_running_pipeline(monkeypatch):
    """Issue #283: a cancelled required job must not turn a running pipeline red."""
    from workagent import refs_ci

    pipe = {"status": "running", "id": 1, "sha": "abc"}
    jobs = [{"id": 10, "name": "test", "status": "canceled", "allow_failure": False},
            {"id": 11, "name": "lint", "status": "running", "allow_failure": False}]
    assert refs_ci._glab_pipeline_effective_state(pipe, jobs, []) == "running"

    # A genuinely failed required job still escalates immediately.
    jobs = [{"id": 10, "name": "test", "status": "failed", "allow_failure": False}]
    assert refs_ci._glab_pipeline_effective_state(pipe, jobs, []) == "failure"

    # A cancelled pipeline with no failed required job stays cancelled.
    assert refs_ci._glab_pipeline_effective_state(
        {"status": "canceled", "id": 1},
        [{"id": 10, "name": "test", "status": "canceled", "allow_failure": False}],
        []) == "cancelled"

    # GitLab keeps job statuses when a pipeline is cancelled, so a real red
    # required job must still surface as failure (issue #283's inverse).
    assert refs_ci._glab_pipeline_effective_state(
        {"status": "canceled", "id": 1}, jobs, []) == "failure"


def test_issue283_cancelled_pipeline_with_failed_job_reports_failure(monkeypatch):
    """A cancelled pipeline containing a failed required job is a failure."""
    from workagent import refs_ci, store_timeline

    def fake(*a, **k):
        api = a[2]
        if api.endswith("/pipelines"):
            return json.dumps([
                {"id": 9001, "status": "canceled", "sha": "abc",
                 "source": "push", "web_url": "https://git.x/p/9001"},
            ])
        if api.endswith("/merge_requests/8"):
            return json.dumps({"sha": "abc"})
        if "/pipelines/9001/jobs" in api:
            return json.dumps([
                {"id": 700, "name": "pytest", "stage": "test", "status": "failed",
                 "allow_failure": False, "web_url": "https://git.x/j/700"},
                {"id": 701, "name": "lint", "stage": "lint", "status": "canceled",
                 "allow_failure": False, "web_url": "https://git.x/j/701"},
            ])
        return "[]"

    monkeypatch.setattr(refs, "run_cmd", fake)
    state, url, checks = refs.fetch_ci_details(
        "glab", "https://git.x/g/r/-/merge_requests/8", "/repo")
    assert state == "failure"
    assert url == "https://git.x/j/700"
    assert [c["name"] for c in checks if store_timeline.is_failing_check(c)] == ["pytest"]
