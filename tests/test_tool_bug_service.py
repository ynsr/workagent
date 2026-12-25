"""Tests for tool_bug_service and tool_bug_autofix guardrails."""
from __future__ import annotations

import json
import subprocess

from workagent import store, store_flows, store_sqlite, store_tool_bugs
from workagent.tool_bug_autofix import trigger_auto_fix
from workagent.tool_bug_service import report_tool_bug


def _register_github_repo(tmp_path, name: str, slug: str) -> None:
    db = store_sqlite.db_path()
    store_sqlite.init_db(db)
    with sq_conn(db) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO trackers (key_ref, remote_url, vendor) VALUES (?, ?, ?)",
            (f"github:{slug}", f"https://github.com/{slug}", "github"),
        )
        conn.execute(
            "INSERT OR IGNORE INTO repos (key_ref, path, name, remote, tool) VALUES (?, ?, ?, ?, ?)",
            (f"github:{slug}", str(tmp_path / name), name, f"https://github.com/{slug}.git", "gh"),
        )
        conn.execute(
            "INSERT OR IGNORE INTO tracker_repos (tracker_key, repo_key) VALUES (?, ?)",
            (f"github:{slug}", f"github:{slug}"),
        )


def sq_conn(db):
    return store_sqlite.connect(db)


def _ok(stdout: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(["gh"], 0, stdout=stdout, stderr="")


def test_medium_confidence_escalates_without_gh(isolated_config, tmp_path):
    called = []
    res = report_tool_bug(
        tool_name="gitsmith",
        title="maybe a bug",
        fingerprint="gitsmith:x:y",
        root_cause="unclear",
        confidence="medium",
        run_gh=lambda args: called.append(args) or _ok(),
        search_dirs=[tmp_path / "missing"],
    )
    assert res["action"] == "escalated"
    assert res["tool_bug"]["status"] == "escalated"
    assert called == []


def test_recursion_is_hard_blocked(isolated_config, tmp_path, monkeypatch):
    monkeypatch.setenv("WORKAGENT_AUTO_FIX_BUG_ID", "bug_origin1")
    called = []
    res = report_tool_bug(
        tool_name="workagent",
        title="nested failure",
        fingerprint="workagent:nested:err",
        root_cause="boom",
        run_gh=lambda args: called.append(args) or _ok(),
        search_dirs=[tmp_path / "missing"],
    )
    assert res["action"] == "blocked_recursion"
    assert res["blocked_recursion"] is True
    assert res["tool_bug"]["status"] == "blocked_recursion"
    assert called == []


def test_new_issue_files_with_label_intersection_and_auto_fix(isolated_config, tmp_path):
    _register_github_repo(tmp_path, "gitsmith", "ynsr/gitsmith")
    calls = []
    spawned = []

    def fake_gh(args):
        calls.append(args)
        if args[:2] == ["issue", "list"]:
            return _ok("[]")
        if args[:2] == ["label", "list"]:
            return _ok(json.dumps([{"name": "bug"}, {"name": "enhancement"}]))
        if args[:2] == ["issue", "create"]:
            return _ok("https://github.com/ynsr/gitsmith/issues/77\n")
        return _ok("")

    res = report_tool_bug(
        tool_name="gitsmith",
        title="empty ref crash",
        fingerprint="gitsmith:wt:empty_ref",
        root_cause="missing validation",
        command="gitsmith wt start ''",
        exit_code=1,
        log_excerpt="token=ghp_1234567890abcdef123456",
        auto_fix=True,
        run_gh=fake_gh,
        spawn_fn=lambda argv, env: spawned.append((argv, env)) or 1234,
        search_dirs=[tmp_path / "missing"],
    )
    assert res["action"] == "filed"
    assert res["labels"] == ["bug"]
    bug = res["tool_bug"]
    assert bug["issue_number"] == 77
    assert bug["issue_ref"] == "github:ynsr/gitsmith#77"
    assert "ghp_1234567890abcdef123456" not in bug["log_excerpt"]
    assert bug["auto_fix_status"] == "launched"
    assert bug["auto_fix_flow_id"] is not None
    assert len(spawned) == 1
    argv, env = spawned[0]
    assert "--yes" not in argv
    assert "--resume" in argv
    assert env["WORKAGENT_AUTO_FIX_BUG_ID"] == bug["id"]

    flow = store.get_flow(bug["auto_fix_flow_id"])
    assert flow is not None
    assert flow["origin"] == "auto_fix_tool_bug"
    assert flow["source_bug_id"] == bug["id"]
    assert flow["template_label"] == "_inline"
    assert flow["effective_steps"][1]["config"]["then_fix_comments"] is True


def test_duplicate_match_comments_and_skips_auto_fix_if_active(isolated_config, tmp_path):
    _register_github_repo(tmp_path, "gitsmith", "ynsr/gitsmith")
    db = store_sqlite.db_path()
    store_flows.create_flow(
        db,
        template_label="_inline",
        repo_snapshot={"launch_ref": "github:ynsr/gitsmith#55"},
        origin="auto_fix_tool_bug",
        source_bug_id="bug_prev",
    )

    def fake_gh(args):
        if args[:2] == ["issue", "list"]:
            return _ok(json.dumps([{
                "number": 55,
                "title": "Existing bug",
                "url": "https://github.com/ynsr/gitsmith/issues/55",
                "body": "Fingerprint: gitsmith:wt:dup_fp",
            }]))
        if args[:2] == ["issue", "comment"]:
            return _ok("commented")
        raise AssertionError(f"unexpected gh call: {args}")

    res = report_tool_bug(
        tool_name="gitsmith",
        title="Existing bug",
        fingerprint="gitsmith:wt:dup_fp",
        root_cause="same bug",
        auto_fix=True,
        run_gh=fake_gh,
        spawn_fn=lambda argv, env: (_ for _ in ()).throw(AssertionError("should not spawn")),
        search_dirs=[tmp_path / "missing"],
    )
    assert res["action"] == "commented"
    assert res["tool_bug"]["auto_fix_status"] == "skipped_duplicate"


def test_rate_limit_blocks_new_issue_creation(isolated_config, tmp_path):
    cfg = store.load_config()
    cfg["tool_bug"] = {"max_issues_per_24h": 1}
    store.save_config(cfg)
    store_tool_bugs.create_tool_bug(
        tool_name="workagent", title="already filed", fingerprint="f:1", status="filed"
    )

    res = report_tool_bug(
        tool_name="gitsmith",
        title="new bug",
        fingerprint="gitsmith:new:2",
        root_cause="crash",
        run_gh=lambda args: _ok("[]") if args[:2] == ["issue", "list"] else (_ for _ in ()).throw(AssertionError(args)),
        search_dirs=[tmp_path / "missing"],
    )
    assert res["action"] == "rate_limited"
    assert res["tool_bug"]["status"] == "rate_limited"


def test_auto_fix_rejects_release_template(isolated_config, tmp_path):
    _register_github_repo(tmp_path, "gitsmith", "ynsr/gitsmith")
    db = store_sqlite.db_path()
    store_flows.create_template(
        db,
        label="bad_release_tpl",
        name="Bad",
        steps=[{"kind": "start"}, {"kind": "cleanup"}, {"kind": "release"}],
    )
    bug = store_tool_bugs.create_tool_bug(
        tool_name="gitsmith",
        target_repo="ynsr/gitsmith",
        title="t",
        fingerprint="f",
        status="filed",
        issue_ref="github:ynsr/gitsmith#10",
        issue_url="https://github.com/ynsr/gitsmith/issues/10",
        issue_number=10,
    )
    res = trigger_auto_fix(bug["id"], template="bad_release_tpl")
    assert res["launched"] is False
    assert res["status"] == "failed"
    assert "release" in res["reason"].lower()


def test_auto_fix_concurrency_cap_and_dry_run(isolated_config, tmp_path):
    _register_github_repo(tmp_path, "gitsmith", "ynsr/gitsmith")
    cfg = store.load_config()
    cfg["tool_bug"] = {"max_concurrent_auto_fix": 1}
    store.save_config(cfg)
    bug = store_tool_bugs.create_tool_bug(
        tool_name="gitsmith",
        target_repo="ynsr/gitsmith",
        title="t",
        fingerprint="f",
        status="filed",
        issue_ref="github:ynsr/gitsmith#99",
        issue_url="https://github.com/ynsr/gitsmith/issues/99",
        issue_number=99,
    )
    # Dry-run does not launch or mutate status
    dr = trigger_auto_fix(bug["id"], dry_run=True)
    assert dr["status"] == "dry_run"
    assert dr["launched"] is False

    # Active flow hits concurrency cap
    store_flows.create_flow(
        store_sqlite.db_path(),
        template_label="_inline",
        repo_snapshot={"launch_ref": "github:ynsr/gitsmith#1"},
        origin="auto_fix_tool_bug",
        source_bug_id="bug_other",
    )
    capped = trigger_auto_fix(bug["id"])
    assert capped["launched"] is False
    assert capped["status"] == "skipped_concurrency"


def test_report_with_issue_url_records_without_gh(isolated_config, tmp_path):
    res = report_tool_bug(
        tool_name="workagent",
        title="already opened",
        fingerprint="workagent:cli:foo",
        root_cause="bad flag",
        issue_url="https://github.com/ynsr/workagent/issues/400",
        auto_fix=False,
        run_gh=lambda args: (_ for _ in ()).throw(AssertionError("should not call gh")),
        search_dirs=[tmp_path / "missing"],
    )
    assert res["action"] == "recorded"
    assert res["tool_bug"]["issue_ref"] == "github:ynsr/workagent#400"
    assert res["tool_bug"]["status"] == "filed"


def test_duplicate_comment_and_stored_fields_are_masked(isolated_config, tmp_path):
    _register_github_repo(tmp_path, "gitsmith", "ynsr/gitsmith")
    captured_comments: list[str] = []

    def fake_gh(args):
        if args[:2] == ["issue", "list"]:
            return _ok(json.dumps([
                {
                    "number": 55,
                    "title": "Existing bug",
                    "body": "Fingerprint: `gitsmith:mask:test`",
                    "url": "https://github.com/ynsr/gitsmith/issues/55",
                }
            ]))
        if args[:2] == ["issue", "comment"]:
            idx = args.index("--body-file") + 1
            from pathlib import Path
            captured_comments.append(Path(args[idx]).read_text(encoding="utf-8"))
            return _ok("")
        return _ok("")

    secret = "ghp_1234567890abcdef123456"
    gl_secret = "glpat-abcdefghijklmnop1234"
    res = report_tool_bug(
        tool_name="gitsmith",
        title=f"leak {secret}",
        fingerprint="gitsmith:mask:test",
        root_cause=f"failed using {secret} and {gl_secret}",
        command=f"curl https://user:pass123@example.com/api",
        log_excerpt=f"Authorization: Bearer {secret}",
        auto_fix=False,
        run_gh=fake_gh,
        search_dirs=[tmp_path / "missing"],
    )
    assert res["action"] == "commented"
    bug = res["tool_bug"]
    assert secret not in bug["title"]
    assert secret not in bug["root_cause"]
    assert gl_secret not in bug["root_cause"]
    assert "pass123" not in bug["command"]
    assert secret not in bug["log_excerpt"]
    assert len(captured_comments) == 1
    assert secret not in captured_comments[0]
    assert gl_secret not in captured_comments[0]


def test_duplicate_search_uses_masked_title(isolated_config, tmp_path):
    _register_github_repo(tmp_path, "gitsmith", "ynsr/gitsmith")
    gh_calls: list[list[str]] = []
    secret = "ghp_1234567890abcdef123456"

    def fake_gh(args):
        gh_calls.append(args)
        if args[:2] == ["issue", "list"]:
            return _ok("[]")
        if args[:2] == ["label", "list"]:
            return _ok("[]")
        if args[:2] == ["issue", "create"]:
            return _ok("https://github.com/ynsr/gitsmith/issues/88\n")
        return _ok("")

    res = report_tool_bug(
        tool_name="gitsmith",
        title=f"crash {secret}",
        fingerprint="gitsmith:search:mask",
        root_cause="bad input",
        auto_fix=False,
        run_gh=fake_gh,
        search_dirs=[tmp_path / "missing"],
    )
    assert res["action"] == "filed"
    search_calls = [c for c in gh_calls if c[:2] == ["issue", "list"]]
    assert search_calls
    for call in search_calls:
        assert all(secret not in arg for arg in call)


def test_issue_url_dry_run_does_not_mutate_db(isolated_config, tmp_path):
    res = report_tool_bug(
        tool_name="workagent",
        title="existing issue",
        fingerprint="workagent:dryrun:url",
        root_cause="test",
        issue_url="https://github.com/ynsr/workagent/issues/401",
        dry_run=True,
        search_dirs=[tmp_path / "missing"],
    )
    assert res["action"] == "recorded"
    assert res["dry_run"] is True
    assert res["issue_ref"] == "github:ynsr/workagent#401"
    assert store_tool_bugs.list_tool_bugs() == []


def test_default_run_gh_handles_missing_binary_and_timeout(monkeypatch):
    from workagent import tool_bug_service

    def raise_missing(*args, **kwargs):
        raise FileNotFoundError("gh not found")

    monkeypatch.setattr(tool_bug_service.subprocess, "run", raise_missing)
    missing = tool_bug_service._default_run_gh(["issue", "list"])
    assert missing.returncode != 0
    assert "gh not found" in missing.stderr

    def raise_timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(["gh", "issue", "list"], timeout=30)

    monkeypatch.setattr(tool_bug_service.subprocess, "run", raise_timeout)
    timed_out = tool_bug_service._default_run_gh(["issue", "list"])
    assert timed_out.returncode == 124
    assert "timed out" in timed_out.stderr.lower()


def test_auto_fix_dry_run_does_not_mutate_db_on_rejection(isolated_config):
    bug = store_tool_bugs.create_tool_bug(
        tool_name="gitsmith",
        target_repo="ynsr/gitsmith",
        title="t",
        fingerprint="f",
        status="filed",
        issue_ref="github:ynsr/gitsmith#12",
    )
    res = trigger_auto_fix(bug["id"], dry_run=True)
    assert res["launched"] is False
    assert res["status"] == "skipped_not_allowed"
    after = store_tool_bugs.get_tool_bug(bug["id"])
    assert after is not None
    assert after["auto_fix_status"] == ""
    assert after["auto_fix_requested"] is False


def test_oversized_log_excerpt_is_truncated(isolated_config, tmp_path):
    big_excerpt = ("A" * 25_000) + "TAIL_MARKER_END"
    res = report_tool_bug(
        tool_name="gitsmith",
        title="big log",
        fingerprint="gitsmith:log:big",
        root_cause="unclear",
        confidence="medium",
        log_excerpt=big_excerpt,
        search_dirs=[tmp_path / "missing"],
    )
    assert res["action"] == "escalated"
    stored = res["tool_bug"]["log_excerpt"]
    assert stored.startswith("[... truncated ...]")
    assert "TAIL_MARKER_END" in stored
    assert len(stored) <= 16_500
