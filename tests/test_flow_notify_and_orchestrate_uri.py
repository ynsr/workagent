# tests/test_flow_notify_and_orchestrate_uri.py
from __future__ import annotations

import os
from unittest.mock import patch

from workagent import cli_flow_run as cfr


def test_flow_notify_suppressed_inside_pipeline(monkeypatch):
    events = []
    monkeypatch.setenv("WORKAGENT_PIPELINE_ID", "pipe_abc123")
    monkeypatch.setattr(
        "workagent.notify_service.dispatch_notification_async",
        lambda **kw: events.append(kw) or {"id": 1, "status": "pending"},
    )
    res = cfr._maybe_emit_flow_notification(
        42,
        event="done",
        notify_uri="omp://session/orch-1",
        notify_on=None,
        run_id=7,
    )
    assert res is None
    assert events == []


def test_flow_notify_emits_standalone(monkeypatch):
    events = []
    monkeypatch.delenv("WORKAGENT_PIPELINE_ID", raising=False)
    monkeypatch.setattr(
        "workagent.notify_service.dispatch_notification_async",
        lambda **kw: events.append(kw) or {"id": 1, "status": "pending"},
    )
    res = cfr._maybe_emit_flow_notification(
        42,
        event="failed",
        notify_uri="omp://session/orch-1",
        notify_on="done,failed",
        error="step 1 failed",
        run_id=7,
    )
    assert res is not None
    assert len(events) == 1
    assert events[0]["source"] == "engine"
    assert events[0]["event"] == "failed"
    assert events[0]["flow_id"] == 42
    assert events[0]["uri"] == "omp://session/orch-1"


def test_cli_harness_exports_and_restores_orchestrator_uri(monkeypatch, tmp_path):
    """When propagate_parent_run_id is True, _run_harness sets & restores WORKAGENT_ORCHESTRATOR_URI."""
    from workagent import cli_harness as ch

    seen: dict[str, str | None] = {}
    session_file = tmp_path / "orch.jsonl"
    session_file.write_text("", encoding="utf-8")

    monkeypatch.setenv("WORKAGENT_ORCHESTRATOR_URI", "omp://session/outer")
    monkeypatch.setenv("WORKAGENT_RUN_ID", "99")

    class FakeHarness:
        name = "omp"

        def session_file_flag(self, path, metadata=None):
            return []

        def command_argv(self, prompt, no_tty, extra=None, model=None, effort=None):
            return ["omp", prompt]

        def need_judgment(self):
            return False

        def extract_last_assistant_text(self, path, max_chars=None):
            return "JOB_DONE"

    def fake_launch(*args, **kwargs):
        seen["uri"] = os.environ.get("WORKAGENT_ORCHESTRATOR_URI")
        seen["parent"] = os.environ.get("WORKAGENT_PARENT_RUN_ID")
        return 0

    monkeypatch.setattr("workagent.cli_harness._rescope_session_path", lambda p, *a, **k: p)
    monkeypatch.setattr(
        "workagent.cli_validate.validate_headless",
        lambda **kw: (kw["run_once"](kw["prompt"]), {"verdict": "JOB_DONE", "attempts": 1, "exit_code": 0, "output": "JOB_DONE", "runs": []})[1],
    )
    monkeypatch.setattr("workagent.backend.get_harness", lambda name: FakeHarness())
    monkeypatch.setattr("workagent.backend.launch", fake_launch)
    monkeypatch.setattr("workagent.store_sqlite.newest_transcript", lambda d: None)
    monkeypatch.setattr("workagent.env.ensure_env_file", lambda p=None: None)
    monkeypatch.setattr("workagent.prompts.ensure_prompt_context", lambda p, **kw: p)

    result = {
        "command": "orchestrate",
        "propagate_parent_run_id": True,
        "harness": "omp",
        "session_file": str(session_file),
        "prompt": "hi",
        "worktree": str(tmp_path),
    }

    with patch("workagent.cli_harness._print_result"):
        ch._run_harness(
            "omp",
            "hi",
            str(tmp_path),
            str(tmp_path),
            True,
            True,
            result,
            True,
            run_key="orch-key",
            session_file=str(session_file),
            run_mode="headless",
        )

    assert seen["parent"] is not None
    assert seen["uri"] == f"omp://file/{session_file.resolve()}"
    assert os.environ.get("WORKAGENT_ORCHESTRATOR_URI") == "omp://session/outer"


def test_flow_run_validates_notify_uri_and_notify_on():
    from typer.testing import CliRunner
    from workagent.cli import app

    r = CliRunner()
    bad_uri = r.invoke(app, ["flow", "run", "tpl", "o/r#1", "--notify-orchestrator", "bogus://x"])
    assert bad_uri.exit_code == 2
    bad_ev = r.invoke(app, ["flow", "run", "tpl", "o/r#1", "--notify-on", "done,not_a_real_event"])
    assert bad_ev.exit_code == 2


def test_cli_harness_honors_flow_step_timeout_env(monkeypatch, tmp_path):
    from workagent import cli_harness as ch

    seen_timeout: list[int | None] = []
    session_file = tmp_path / "step.jsonl"
    session_file.write_text("", encoding="utf-8")
    monkeypatch.setenv("WORKAGENT_FLOW_STEP_TIMEOUT_S", "45")

    class FakeHarness:
        name = "omp"

        def session_file_flag(self, path, metadata=None):
            return []

        def command_argv(self, prompt, no_tty, extra=None, model=None, effort=None):
            return ["omp", prompt]

        def need_judgment(self):
            return False

        def extract_last_assistant_text(self, path, max_chars=None):
            return "JOB_DONE"

    def fake_launch(*args, **kwargs):
        seen_timeout.append(kwargs.get("timeout_s"))
        return 0

    monkeypatch.setattr("workagent.cli_harness._rescope_session_path", lambda p, *a, **k: p)
    monkeypatch.setattr(
        "workagent.cli_validate.validate_headless",
        lambda **kw: (kw["run_once"](kw["prompt"]), {"verdict": "JOB_DONE", "attempts": 1, "exit_code": 0, "output": "JOB_DONE", "runs": []})[1],
    )
    monkeypatch.setattr("workagent.backend.get_harness", lambda name: FakeHarness())
    monkeypatch.setattr("workagent.backend.launch", fake_launch)
    monkeypatch.setattr("workagent.store_sqlite.newest_transcript", lambda d: None)
    monkeypatch.setattr("workagent.env.ensure_env_file", lambda p=None: None)
    monkeypatch.setattr("workagent.prompts.ensure_prompt_context", lambda p, **kw: p)

    with patch("workagent.cli_harness._print_result"):
        ch._run_harness(
            "omp",
            "hi",
            str(tmp_path),
            str(tmp_path),
            True,
            True,
            {"command": "start", "harness": "omp", "worktree": str(tmp_path)},
            True,
            run_key="step-key",
            session_file=str(session_file),
            run_mode="headless",
        )

    assert seen_timeout == [45]
