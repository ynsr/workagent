"""Unit tests for cleanup_recovery: auto-fix-tests, auto-sync, post-push settle, guardrails."""
from __future__ import annotations

from pathlib import Path

import pytest

from workagent import cleanup_recovery as cr
from workagent.cleanup_ecosystems import Ecosystem, TestDiagnostics
from workagent.errors import HarnessError
from workagent.release_gates import CommandFailedError


def _cfg(**overrides) -> cr.RecoveryConfig:
    base = dict(
        auto_sync=True,
        auto_fix_tests=True,
        run_tests=True,
        max_sync_retries=2,
        max_fix_retries=2,
        ci_timeout_s=120,
        test_timeout="10m",
        harness="agy",
        model=None,
        effort=None,
        run_mode="headless",
        env_file=None,
        extra_prompt=None,
    )
    base.update(overrides)
    return cr.RecoveryConfig(**base)


def test_is_sync_fixable_blocker() -> None:
    assert cr.is_sync_fixable_blocker({"mergeable": "CONFLICTING", "merge_state": "DIRTY"}) is True
    assert cr.is_sync_fixable_blocker({"mergeable": "MERGEABLE", "merge_state": "need_rebase"}) is True
    assert cr.is_sync_fixable_blocker({"mergeable": "MERGEABLE", "merge_state": "BEHIND"}) is True
    assert cr.is_sync_fixable_blocker(None, HarnessError("405 Method Not Allowed: out-of-date")) is True

    assert cr.is_sync_fixable_blocker({"mergeable": "MERGEABLE", "merge_state": "draft"}) is False
    assert cr.is_sync_fixable_blocker({"mergeable": "MERGEABLE", "merge_state": "approvals"}) is False
    assert cr.is_sync_fixable_blocker({"mergeable": "MERGEABLE", "merge_state": "discussions_not_resolved"}) is False
    assert cr.is_sync_fixable_blocker({"mergeable": "MERGEABLE", "merge_state": "requested_changes"}) is False
    assert cr.is_sync_fixable_blocker(None, HarnessError("404 not found")) is False


def test_build_fix_tests_prompt_contains_contract(tmp_path: Path) -> None:
    diag = TestDiagnostics(summary="FAILED tests/test_a.py::test_x", failed_tests=("tests/test_a.py::test_x",), signature="abc")
    prompt = cr.build_fix_tests_prompt(
        repo="my-repo",
        branch="feat/x",
        cmd="uv run pytest",
        diag=diag,
        ecosystems=[Ecosystem("python", "uv", tmp_path)],
        attempt=1,
        max_attempts=2,
        extra_prompt="check fixtures",
    )
    assert "my-repo" in prompt
    assert "feat/x" in prompt
    assert "uv run pytest" in prompt
    assert "FAILED tests/test_a.py::test_x" in prompt
    assert "FORBIDDEN" in prompt
    assert "git status" in prompt
    assert "check fixtures" in prompt
    assert "WAITING_USER_RESPONSE" in prompt


def test_run_tests_with_autofix_succeeds_after_one_fix(tmp_path: Path) -> None:
    calls = {"test": 0, "harness": 0}
    heads = iter(["sha1", "sha2"])

    def fake_run_tests():
        calls["test"] += 1
        if calls["test"] == 1:
            raise CommandFailedError("failed", command="pytest", returncode=1, stdout="FAILED test_x", stderr="")

    def fake_harness(prompt: str) -> None:
        calls["harness"] += 1
        assert "FAILED test_x" in prompt

    changed = cr.run_tests_with_autofix(
        key="K-1",
        entry={"repo": str(tmp_path), "worktree": str(tmp_path), "branch": "feat/x"},
        cfg=_cfg(),
        run_tests_fn=fake_run_tests,
        harness_fn=fake_harness,
        dirty_fn=lambda _wt: [],
        head_fn=lambda _wt: next(heads),
        unpushed_fn=lambda _wt, _br: [],
    )
    assert changed is True
    assert calls == {"test": 2, "harness": 1}


def test_run_tests_with_autofix_succeeds_without_head_change(tmp_path: Path) -> None:
    """Environmental/cache fix (e.g. stale Maven .lastUpdated) leaves HEAD unchanged; re-run passes."""
    calls = {"test": 0, "harness": 0}

    def fake_run_tests():
        calls["test"] += 1
        if calls["test"] == 1:
            raise CommandFailedError("failed", command="mvn verify", returncode=1, stdout="[ERROR] transfer failed", stderr="")

    def fake_harness(prompt: str) -> None:
        calls["harness"] += 1
        assert "transfer failed" in prompt

    changed = cr.run_tests_with_autofix(
        key="K-1",
        entry={"repo": str(tmp_path), "worktree": str(tmp_path), "branch": "feat/x"},
        cfg=_cfg(),
        run_tests_fn=fake_run_tests,
        harness_fn=fake_harness,
        dirty_fn=lambda _wt: [],
        head_fn=lambda _wt: "sha1",
        unpushed_fn=lambda _wt, _br: [],
    )
    assert changed is False
    assert calls == {"test": 2, "harness": 1}


def test_run_tests_with_autofix_dirty_worktree_with_unchanged_head_reports_dirty(tmp_path: Path) -> None:
    """If harness edits files without committing (HEAD unchanged), fail closed as dirty without re-running tests."""
    calls = {"test": 0}
    dirty_seq = iter([[], ["M foo.py"]])

    def fake_run_tests():
        calls["test"] += 1
        raise CommandFailedError("failed", command="pytest", returncode=1, stdout="FAILED a", stderr="")

    with pytest.raises(HarnessError) as exc:
        cr.run_tests_with_autofix(
            key="K-1",
            entry={"repo": str(tmp_path), "worktree": str(tmp_path), "branch": "feat/x"},
            cfg=_cfg(),
            run_tests_fn=fake_run_tests,
            harness_fn=lambda _p: None,
            dirty_fn=lambda _wt: next(dirty_seq),
            head_fn=lambda _wt: "sha1",
            unpushed_fn=lambda _wt, _br: [],
        )
    assert exc.value.exit_code == 1
    assert "dirty" in str(exc.value).lower()
    assert calls["test"] == 1


def test_run_tests_with_autofix_guardrails(tmp_path: Path) -> None:
    entry = {"repo": str(tmp_path), "worktree": str(tmp_path), "branch": "feat/x"}

    # 1. Dirty worktree fails closed before invoking harness
    with pytest.raises(HarnessError) as exc:
        cr.run_tests_with_autofix(
            key="K-1", entry=entry, cfg=_cfg(),
            run_tests_fn=lambda: (_ for _ in ()).throw(CommandFailedError("fail", stdout="FAILED a")),
            harness_fn=lambda _p: pytest.fail("should not invoke harness"),
            dirty_fn=lambda _wt: ["M foo.py"],
            head_fn=lambda _wt: "sha1",
            unpushed_fn=lambda _wt, _br: [],
        )
    assert exc.value.exit_code == 1
    assert "dirty" in str(exc.value).lower()

    # 2. WAITING_USER_RESPONSE (exit 2) propagates immediately
    with pytest.raises(HarnessError) as exc2:
        cr.run_tests_with_autofix(
            key="K-1", entry=entry, cfg=_cfg(),
            run_tests_fn=lambda: (_ for _ in ()).throw(CommandFailedError("fail", stdout="FAILED a")),
            harness_fn=lambda _p: (_ for _ in ()).throw(HarnessError("needs user", exit_code=2)),
            dirty_fn=lambda _wt: [],
            head_fn=lambda _wt: "sha1",
            unpushed_fn=lambda _wt, _br: [],
        )
    assert exc2.value.exit_code == 2

    # 3. No-progress (HEAD unchanged) aborts immediately
    with pytest.raises(HarnessError) as exc3:
        cr.run_tests_with_autofix(
            key="K-1", entry=entry, cfg=_cfg(),
            run_tests_fn=lambda: (_ for _ in ()).throw(CommandFailedError("fail", stdout="FAILED a")),
            harness_fn=lambda _p: None,
            dirty_fn=lambda _wt: [],
            head_fn=lambda _wt: "sha1",
            unpushed_fn=lambda _wt, _br: [],
        )
    assert "no progress" in str(exc3.value).lower()

    # 4. Identical failure signature repeats -> aborts before 2nd harness call
    heads = iter(["sha1", "sha2", "sha2"])
    harness_calls = {"n": 0}
    with pytest.raises(HarnessError) as exc4:
        cr.run_tests_with_autofix(
            key="K-1", entry=entry, cfg=_cfg(max_fix_retries=3),
            run_tests_fn=lambda: (_ for _ in ()).throw(CommandFailedError("fail", stdout="FAILED tests/test_a.py::test_same")),
            harness_fn=lambda _p: harness_calls.__setitem__("n", harness_calls["n"] + 1),
            dirty_fn=lambda _wt: [],
            head_fn=lambda _wt: next(heads),
            unpushed_fn=lambda _wt, _br: [],
        )
    assert harness_calls["n"] == 1
    assert "identical" in str(exc4.value).lower()


def test_wait_post_push_settle_polls_mergeability_and_ci(tmp_path: Path) -> None:
    states = iter([
        {"state": "OPEN", "mergeable": "UNKNOWN", "merge_state": "checking"},
        {"state": "OPEN", "mergeable": "MERGEABLE", "merge_state": "CLEAN"},
        {"state": "OPEN", "mergeable": "MERGEABLE", "merge_state": "CLEAN"},
    ])
    ci_called = {"n": 0}
    t = [0.0]

    def fake_sleep(s: float) -> None:
        t[0] += s

    fresh = cr.wait_post_push_settle(
        key="K-1",
        entry={"repo": str(tmp_path), "worktree": str(tmp_path), "branch": "feat/x"},
        pr_url="https://github.com/o/r/pull/1",
        host_cwd=str(tmp_path),
        ci_timeout_s=60,
        fetch_pr_fn=lambda _u, _c: next(states),
        poll_ci_fn=lambda _k, _e, ci_timeout_s: ci_called.__setitem__("n", ci_called["n"] + 1) or {"state": "skipped", "reason": "no-ci"},
        sleep=fake_sleep,
        now=lambda: t[0],
    )
    assert fresh is not None and fresh["mergeable"] == "MERGEABLE"
    assert ci_called["n"] == 1


def test_run_merge_with_autosync_syncs_retests_and_merges(tmp_path: Path) -> None:
    entry = {"repo": str(tmp_path), "worktree": str(tmp_path), "branch": "feat/x"}
    state_seq = iter([
        {"state": "OPEN", "mergeable": "CONFLICTING", "merge_state": "DIRTY"},
        {"state": "OPEN", "mergeable": "MERGEABLE", "merge_state": "CLEAN"},
    ])
    heads = iter(["sha1", "sha2"])
    events: list[str] = []

    res = cr.run_merge_with_autosync(
        key="K-1",
        entry=entry,
        pr_url="https://github.com/o/r/pull/1",
        host_cwd=str(tmp_path),
        cfg=_cfg(auto_sync=True, run_tests=True),
        fresh_pr=next(state_seq),
        merge_fn=lambda: events.append("merge") or True,
        sync_fn=lambda extra: events.append("sync") or {"result": "rebased"},
        settle_fn=lambda: events.append("settle") or next(state_seq),
        retest_fn=lambda: events.append("retest") or False,
        dirty_fn=lambda _wt: [],
        head_fn=lambda _wt: next(heads),
    )
    assert res["merged"] is True
    assert events == ["sync", "settle", "retest", "merge"]
