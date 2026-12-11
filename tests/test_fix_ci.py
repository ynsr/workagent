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
