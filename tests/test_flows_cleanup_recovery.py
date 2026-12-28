"""Tests for cleanup recovery options in flow steps and web_args parity."""
from __future__ import annotations

from workagent import cli_flow_steps, cli_flow_util, store_flows


def test_cleanup_flags_keep_merge_only_first_and_include_recovery() -> None:
    assert cli_flow_util.CLEANUP_FLAGS[0] == ("merge_only", "--merge-only", "bool")
    names = {k for k, _, _ in cli_flow_util.CLEANUP_FLAGS}
    for expected in (
        "auto_sync",
        "auto_fix_tests",
        "max_sync_retries",
        "max_fix_retries",
        "ci_timeout",
        "harness",
        "model",
        "effort",
        "run_mode",
        "env_file",
        "extra_prompt",
    ):
        assert expected in names
    assert "acp" not in names


def test_validate_template_accepts_cleanup_recovery_options() -> None:
    steps = [
        {"kind": "cleanup", "config": {
            "run_tests": True,
            "auto_sync": True,
            "auto_fix_tests": True,
            "max_sync_retries": 3,
            "max_fix_retries": 2,
            "ci_timeout": "20m",
            "harness": "agy",
            "run_mode": "headless",
        }},
    ]
    store_flows.validate_template(steps)


def test_run_cleanup_step_forwards_recovery_flags_to_manual() -> None:
    seen: list[tuple[str, list[str]]] = []

    def fake_manual(cmd: str, argv: list[str]) -> dict:
        seen.append((cmd, argv))
        return {"status": "manual"}

    cli_flow_steps.run_cleanup_step(
        "K-1",
        {
            "launch": False,
            "auto_sync": True,
            "auto_fix_tests": True,
            "max_sync_retries": 3,
            "ci_timeout": "20m",
            "harness": "omp",
        },
        False,
        spawn=lambda *a: {},
        manual=fake_manual,
    )
    assert len(seen) == 1
    cmd, argv = seen[0]
    assert cmd == "cleanup"
    assert "--auto-sync" in argv
    assert "--auto-fix-tests" in argv
    assert "--max-sync-retries" in argv and "3" in argv
    assert "--ci-timeout" in argv and "20m" in argv
    assert "--harness" in argv and "omp" in argv
