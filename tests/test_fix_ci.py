"""fix_ci prompt parity, CI polling decisions, and the flow step."""
from __future__ import annotations

import pytest

from workagent import fix_ci, store
from workagent.errors import HarnessError
from workagent.cli_flow_steps import run_fix_ci_step


def test_prompt_empty_and_fallback_url():
    assert fix_ci.build_fix_ci_prompt([]) == "Investigate and fix the failing CI checks on this branch."
    assert fix_ci.build_fix_ci_prompt([], " http://ci/1 ").endswith("\n\nFailing CI job URL: http://ci/1")


def test_prompt_check_with_log_and_fence():
    log = "line1\n```\nline3"
    out = fix_ci.build_fix_ci_prompt(
        [{"name": "unit", "conclusion": "failure", "url": "http://j", "log_tail": log}])
    assert out.splitlines()[0] == "Investigate and fix the failing CI checks: unit."
    assert "- unit (failure) — URL: http://j" in out
    assert "Last 50 lines of terminal log:\n````\nline1\n```\nline3\n````" in out


def test_prompt_no_log_uses_status_and_fallback():
    out = fix_ci.build_fix_ci_prompt([{"name": "lint", "status": "failed"}], "http://fb")
    assert out.endswith("- lint (failed) — URL: http://fb")


def _entry(tmp_path):
    return {"branch": "b", "repo": str(tmp_path), "pr_url": "https://github.com/o/r/pull/1"}


def _poll(tmp_path, results, timeout=60, **kw):
    seq = iter(results)
    clock = [0.0]
    def now(): return clock[0]
    def sleep(s): clock[0] += s
    return fix_ci.poll_and_fetch_ci("k", _entry(tmp_path), ci_timeout_s=timeout,
                                    fetch=lambda *a: next(seq), sleep=sleep, now=now, **kw)


def test_no_pr_skips(isolated_config, tmp_path):
    r = fix_ci.poll_and_fetch_ci("k", {"branch": "b", "repo": str(tmp_path)}, ci_timeout_s=5)
    assert (r["state"], r["reason"]) == ("skipped", "no-pr")


def test_green_skips(isolated_config, tmp_path):
    assert _poll(tmp_path, [("success", "u", [])])["reason"] == "ci-green"


def test_running_then_failure(isolated_config, tmp_path, monkeypatch):
    monkeypatch.setattr(fix_ci.refs_ci, "populate_failing_check_logs", lambda t, c, **k: c)
    chk = {"name": "unit", "conclusion": "failure"}
    r = _poll(tmp_path, [("running", "", []), ("failure", "u", [chk, {"name": "ok", "conclusion": "success"}])])
    assert r["state"] == "failure" and r["failing_checks"] == [chk]


def test_running_past_timeout_raises(isolated_config, tmp_path):
    with pytest.raises(HarnessError) as e:
        _poll(tmp_path, [("running", "", [])] * 20, timeout=20)
    assert e.value.exit_code == 1


def test_not_started_grace_then_skip(isolated_config, tmp_path):
    r = _poll(tmp_path, [("not_started", "", [])] * 20, timeout=120)
    assert r["reason"] == "no-ci"


def test_lookup_error_none_retries_and_fails_on_timeout(isolated_config, tmp_path):
    with pytest.raises(HarnessError) as e:
        _poll(tmp_path, [(None, "", [])] * 20, timeout=45)
    assert e.value.exit_code == 1


def test_poll_falls_back_to_live_worktree_pr_url(isolated_config, tmp_path, monkeypatch):
    from workagent import worktrees
    monkeypatch.setattr(worktrees, "worktree_pr_url",
                        lambda key, entry: "https://github.com/o/r/pull/42")
    clock = [0.0]
    r = fix_ci.poll_and_fetch_ci(
        "k", {"branch": "b", "repo": str(tmp_path)}, ci_timeout_s=30,
        fetch=lambda tool, url, cwd: ("success", url, []),
        sleep=lambda s: clock.__setitem__(0, clock[0] + s),
        now=lambda: clock[0],
    )
    assert (r["state"], r["reason"], r["ci_url"]) == ("skipped", "ci-green", "https://github.com/o/r/pull/42")


def test_flow_step_manual_and_skipped(monkeypatch):
    calls = []
    out = run_fix_ci_step("k", {"launch": False, "ci_timeout": "5m"}, False, None,
                          lambda c, a: calls.append((c, a)) or {"status": "paused"})
    assert calls == [("fix-ci", ["k", "--ci-timeout", "5m"])]
    from workagent import cli_fix_ci
    monkeypatch.setattr("workagent.cli_flow_steps._call",
                        lambda fn, *a, **k: {"key": "k", "status": "skipped", "detail": "ci-green"})
    out = run_fix_ci_step("k", {}, False, None, None)
    assert out == {"key": "k", "status": "skipped", "detail": "ci-green"}


def test_flow_template_validation():
    from workagent import store_flows as sf
    sf.validate_template([{"kind": "start"}, {"kind": "fix_ci"}, {"kind": "cleanup"}])
    with pytest.raises(HarnessError):
        sf.validate_template([{"kind": "start"}, {"kind": "cleanup"}, {"kind": "fix_ci"}])


def test_poll_log_fetch_soft_fails_and_persists_cache(isolated_config, tmp_path, monkeypatch):
    cached_calls = []
    checks_calls = []
    monkeypatch.setattr(fix_ci.refs_ci, "populate_failing_check_logs",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    monkeypatch.setattr(store, "cache_ci_status",
                        lambda *a, **k: cached_calls.append((a, k)))
    monkeypatch.setattr(store, "replace_pr_checks",
                        lambda *a, **k: checks_calls.append((a, k)))
    chk = {"name": "unit", "conclusion": "failure", "url": "http://ci/job/1"}
    r = _poll(tmp_path, [("failure", "http://ci/1", [chk])])
    assert r["state"] == "failure"
    assert r["failing_checks"] == [chk]
    assert cached_calls and cached_calls[0][0][:2] == ("b", "failure")
    assert checks_calls and checks_calls[0][0][0] == "k"


def test_poll_green_persists_cache(isolated_config, tmp_path, monkeypatch):
    cached_calls = []
    checks_calls = []
    monkeypatch.setattr(store, "cache_ci_status",
                        lambda *a, **k: cached_calls.append((a, k)))
    monkeypatch.setattr(store, "replace_pr_checks",
                        lambda *a, **k: checks_calls.append((a, k)))
    r = _poll(tmp_path, [("success", "http://ci/ok", [{"name": "ci", "conclusion": "success"}])])
    assert (r["state"], r["reason"]) == ("skipped", "ci-green")
    assert cached_calls and cached_calls[0][0][:2] == ("b", "success")
    assert checks_calls and checks_calls[0][0][0] == "k"


def _seed_worktree(tmp_path, monkeypatch, key="jira:IPG-1"):
    from workagent import worktrees
    wt = tmp_path / "wt"; wt.mkdir(exist_ok=True)
    repo = tmp_path / "repo"; repo.mkdir(exist_ok=True)
    store.record_link(key, {"issue": "IPG-1", "worktree": str(wt),
                            "branch": "feat/1", "repo": str(repo),
                            "pr_url": "https://github.com/o/r/pull/1"})
    monkeypatch.setattr(worktrees, "is_valid_worktree", lambda p: p == str(wt))
    return wt, repo


def test_cli_fix_ci_dry_run_skip_run_timeout_and_errors(isolated_config, tmp_path, monkeypatch):
    import json
    from tests.cli_helpers import _invoke
    from workagent import cli_fix_ci

    _seed_worktree(tmp_path, monkeypatch)

    # Mutual exclusion + bad duration -> exit 2
    assert _invoke("fix-ci", "jira:IPG-1", "--launch", "--terminal").exit_code == 2
    assert _invoke("fix-ci", "jira:IPG-1", "--ci-timeout", "bogus").exit_code == 2

    # --dry-run --json returns plan without polling
    monkeypatch.setattr(fix_ci, "poll_and_fetch_ci",
                        lambda *a, **k: pytest.fail("must not poll on --dry-run"))
    r = _invoke("fix-ci", "jira:IPG-1", "--dry-run", "--json")
    assert r.exit_code == 0, r.output
    plan = json.loads(r.output)
    assert plan["key"] == "jira:IPG-1" and plan["dry_run"] is True

    # Skipped (green) -> exit 0, JSON status=skipped
    monkeypatch.setattr(fix_ci, "poll_and_fetch_ci",
                        lambda *a, **k: {"state": "skipped", "reason": "ci-green",
                                         "failing_checks": [], "ci_url": ""})
    r = _invoke("fix-ci", "jira:IPG-1", "--launch", "--json")
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["status"] == "skipped"

    # Failure -> builds prompt (+ extra prompt) and invokes harness once
    monkeypatch.setattr(fix_ci, "poll_and_fetch_ci",
                        lambda *a, **k: {"state": "failure", "reason": "ci-failed",
                                         "failing_checks": [{"name": "lint", "conclusion": "failure"}],
                                         "ci_url": "http://ci/1"})
    monkeypatch.setattr(cli_fix_ci, "_guard_harness", lambda *a, **k: None)
    seen = []
    monkeypatch.setattr(cli_fix_ci, "_run_harness",
                        lambda harness_name, body, wt, repo, no_tty, launch, result, *a, **k:
                            seen.append((harness_name, body, result)))
    r = _invoke("fix-ci", "jira:IPG-1", "--launch", "--extra-prompt", "check ruff")
    assert r.exit_code == 0, r.output
    assert len(seen) == 1
    assert "Investigate and fix the failing CI checks: lint." in seen[0][1]
    assert "check ruff" in seen[0][1]
    assert seen[0][2]["key"] == "jira:IPG-1"
    assert seen[0][2]["branch"] == "feat/1"

    # Timeout -> exit 1
    monkeypatch.setattr(fix_ci, "poll_and_fetch_ci",
                        lambda *a, **k: (_ for _ in ()).throw(HarnessError("CI timed out", exit_code=1)))
    assert _invoke("fix-ci", "jira:IPG-1", "--launch").exit_code == 1


def test_session_type_and_web_runs_target(isolated_config, tmp_path):
    from workagent import store_sqlite as sq, web_runs
    assert "fix_ci" in sq.SESSION_TYPES
    assert sq.derive_session_type("fix-ci") == "fix_ci"
    assert sq.derive_session_type("fix_ci") == "fix_ci"
    wt = tmp_path / "wt"; wt.mkdir()
    store.record_link("jira:IPG-1", {"issue": "IPG-1", "worktree": str(wt),
                                     "branch": "feat/1", "repo": str(tmp_path)})
    assert web_runs._db_row_target("flow step fix_ci", ["fix_ci", "jira:IPG-1"]) == "jira:IPG-1"


def test_flow_fix_ci_skipped_then_cleanup_run_tests(isolated_config, tmp_path, monkeypatch):
    """Integration: 2-step flow (fix_ci skipped -> cleanup with run_tests=True)."""
    from tests.cli_helpers import _invoke
    from workagent import cli_cleanup, store_sqlite as sq

    sq.init_db(sq.db_path())
    wt, repo = _seed_worktree(tmp_path, monkeypatch)
    tpl = {
        "label": "ci-clean",
        "name": "CI + Clean",
        "steps": [
            {"kind": "fix_ci", "config": {}},
            {"kind": "cleanup", "config": {"run_tests": True}},
        ],
    }
    monkeypatch.setattr(store, "get_template", lambda l: tpl if l == "ci-clean" else None)
    monkeypatch.setattr(store, "list_flows", lambda **k: [])
    monkeypatch.setattr(store, "load_repos",
                        lambda: {"proj": {"path": str(repo), "commands": {"pre-release": "true"}}})
    monkeypatch.setattr(fix_ci, "poll_and_fetch_ci",
                        lambda *a, **k: {"state": "skipped", "reason": "ci-green",
                                         "failing_checks": [], "ci_url": ""})
    cleaned = []
    monkeypatch.setattr(cli_cleanup, "_cleanup_one",
                        lambda *a, **k: cleaned.append(a[0]) or {"status": "cleaned", "key": a[0]})

    r = _invoke("flow", "run", "ci-clean", "jira:IPG-1", "--yes")
    assert r.exit_code == 0, r.output
    assert cleaned == ["jira:IPG-1"]


def test_cancelled_ci_skips_without_failure(isolated_config, tmp_path):
    """Issue #283: cancelled CI is skipped, never reported as a failure to fix."""
    r = _poll(tmp_path, [("cancelled", "http://ci/1", [{"name": "test", "conclusion": "cancelled"}])])
    assert (r["state"], r["reason"]) == ("skipped", "ci-cancelled")
    assert r["ci_url"] == "http://ci/1"


def test_cancelled_ci_persists_status_and_checks(isolated_config, tmp_path, monkeypatch):
    """Issue #283: the cancelled branch caches like success/failure so the
    badge and timeline stop showing the previous CI state."""
    cached_calls, checks_calls = [], []
    monkeypatch.setattr(store, "cache_ci_status",
                        lambda *a, **k: cached_calls.append((a, k)))
    monkeypatch.setattr(store, "replace_pr_checks",
                        lambda *a, **k: checks_calls.append((a, k)))
    chk = {"name": "test", "conclusion": "cancelled"}
    r = _poll(tmp_path, [("cancelled", "http://ci/1", [chk])])
    assert r["reason"] == "ci-cancelled"
    assert cached_calls == [(("b", "cancelled"), {"ci_url": "http://ci/1", "repo": str(tmp_path)})]
    assert checks_calls == [(("k", [chk]), {})]
