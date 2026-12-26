# tests/test_cli_notify.py
from __future__ import annotations

import json
from typer.testing import CliRunner

from workagent import store
from workagent.cli import app
from workagent.notify_adapters import NotifyDeliveryResult

runner = CliRunner()


def test_cli_notify_dry_run_and_env_uri(monkeypatch):
    monkeypatch.setenv("WORKAGENT_ORCHESTRATOR_URI", "omp://session/env-s1")
    res = runner.invoke(app, ["notify", "--message", "ping", "--dry-run", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["dry_run"] is True and data["uri"] == "omp://session/env-s1" and data["harness"] == "omp"


def test_cli_notify_missing_uri_or_message_exits_2(monkeypatch):
    monkeypatch.delenv("WORKAGENT_ORCHESTRATOR_URI", raising=False)
    monkeypatch.delenv("WORKAGENT_PARENT_RUN_ID", raising=False)
    r1 = runner.invoke(app, ["notify", "--message", "hi"])
    assert r1.exit_code == 2
    r2 = runner.invoke(app, ["notify", "omp://session/s1"])
    assert r2.exit_code == 2


def test_cli_notify_sync_delivery_and_stdin(monkeypatch):
    monkeypatch.setattr(
        "workagent.notify_adapters.run_adapter_once",
        lambda *a, **k: NotifyDeliveryResult(ok=True, exit_code=0, retryable=False, stdout="sent", stderr="", error=""),
    )
    res = runner.invoke(app, ["notify", "agy://conversation/c1", "--json"], input="from stdin")
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["status"] == "sent" and data["uri"] == "agy://conversation/c1"


def test_cli_notify_detach_and_rate_limit(monkeypatch):
    monkeypatch.setattr("subprocess.Popen", lambda *a, **k: type("P", (), {"pid": 4242})())
    res = runner.invoke(app, ["notify", "omp://session/s1", "--message", "async", "--detach", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["status"] == "pending" and data["notification_id"] > 0

    monkeypatch.setenv("WORKAGENT_WORKER_NOTIFY_MAX", "1")
    monkeypatch.setenv("WORKAGENT_WORKER_NOTIFY_COOLDOWN_S", "0")
    monkeypatch.setenv("WORKAGENT_PIPELINE_ID", "pipe_rl_cli")
    store.create_notification(
        source="worker",
        event="worker_escalation",
        uri="omp://session/s1",
        pipeline_id="pipe_rl_cli",
        status="sent",
    )
    rl = runner.invoke(app, ["notify", "omp://session/s1", "--message", "spam"])
    assert rl.exit_code == 2


def test_cli_notify_rejects_zero_timeout_and_empty_message():
    r_to = runner.invoke(app, ["notify", "omp://session/s1", "--message", "hi", "--timeout", "0", "--dry-run"])
    assert r_to.exit_code == 2
    r_empty = runner.invoke(app, ["notify", "omp://session/s1", "--message", ""], input="should-not-read")
    assert r_empty.exit_code == 2


def test_cli_notify_gmd_dry_run_includes_stdin_dash_and_flow_task_id():
    res = runner.invoke(
        app,
        [
            "notify",
            "gmd://chat/https://gemini.google.com/app/test-cli",
            "--flow-id",
            "42",
            "--status",
            "failed",
            "--message",
            "worker failed with details",
            "--dry-run",
            "--json",
        ],
    )
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["harness"] == "gmd"
    assert "--task-id=flow-42" in data["argv"]
    assert "--status=failed" in data["argv"]
    assert data["argv"][-1] == "-"
    assert data["stdin_chars"] == len("@Gembridge\n\nworker failed with details")


def test_cli_notify_gmd_end_to_end_delivers_gembridge_mention(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    captured: list[tuple[list[str], str | None]] = []

    def fake_run(argv, *, input=None, **kwargs):
        captured.append((list(argv), input))
        return type("P", (), {"returncode": 0, "stdout": '{"ok": true}', "stderr": ""})()

    monkeypatch.setattr("subprocess.run", fake_run)

    res = runner.invoke(
        app,
        [
            "notify",
            "gmd://chat/https://gemini.google.com/app/e2e-test",
            "--flow-id",
            "12",
            "--status",
            "done",
            "--message",
            "all waves finished",
            "--json",
        ],
    )
    assert res.exit_code == 0, res.output
    assert len(captured) == 1
    argv, stdin_text = captured[0]
    assert argv[:4] == ["/usr/bin/gmd", "notify", "--chat-url=https://gemini.google.com/app/e2e-test", "--json"]
    assert "--status=done" in argv
    assert "--task-id=flow-12" in argv
    assert argv[-1] == "-"
    assert stdin_text == "@Gembridge\n\nall waves finished"

    # Existing @gembridge mention is not duplicated
    captured.clear()
    res2 = runner.invoke(
        app,
        [
            "notify",
            "gmd://chat/https://gemini.google.com/app/e2e-test",
            "--message",
            "Hey @gembridge check status",
            "--json",
        ],
    )
    assert res2.exit_code == 0, res2.output
    assert len(captured) == 1
    assert captured[0][1] == "Hey @gembridge check status"
