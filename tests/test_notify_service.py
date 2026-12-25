# tests/test_notify_service.py
from __future__ import annotations

import json
import subprocess

from workagent import store
from workagent.notify_service import (
    build_engine_notification_payload,
    check_worker_rate_limit,
    compute_failure_fingerprint,
    deliver_notification,
    dispatch_notification_async,
)


def test_failure_fingerprint_normalizes_volatile_tokens():
    fp1 = compute_failure_fingerprint(
        "impl_366",
        "2026-12-25T07:00:00Z pid=1234 timeout 905s sha abc123456 line 12:3",
        timeout_kind="idle",
    )
    fp2 = compute_failure_fingerprint(
        "impl_366",
        "2026-12-26T08:11:22Z pid=9999 timeout 912s sha deadbeef99 line 45:8",
        timeout_kind="idle",
    )
    assert fp1 == fp2
    assert fp1.startswith("idle:impl_366:")
    assert len(fp1.split(":")[2]) == 12


def test_build_engine_payload_contains_markdown_and_json_block():
    text, data = build_engine_notification_payload(
        event="timeout",
        pipeline_id="pipe_1234",
        wave_index=1,
        wave_name="impl",
        item_id="impl_366",
        flow_id=42,
        run_id=118,
        worker_session_uri="agy://conversation/abc",
        timeout_kind="idle",
        error="watchdog timeout (idle)",
        failure_fingerprint="idle:impl_366:a1b2c3d4e5f6",
        attempt_count=1,
        max_recovery_attempts=3,
        consecutive_same_fingerprint=1,
        circuit_open=False,
    )
    assert "pipe_1234" in text and "```json" in text
    block = text.split("```json\n", 1)[1].split("\n```", 1)[0]
    parsed = json.loads(block)
    assert parsed["remaining_nudge_budget"] == 2
    assert parsed["source"] == "engine"
    assert parsed == data


def test_deliver_notification_retries_transient_then_succeeds():
    n = store.create_notification(source="engine", event="done", uri="omp://session/s1", harness="omp")
    calls = []

    def flaky_runner(argv, **k):
        calls.append(1)
        if len(calls) == 1:
            return subprocess.CompletedProcess(argv, returncode=1, stdout="", stderr="503 Service Unavailable")
        return subprocess.CompletedProcess(argv, returncode=0, stdout="ok", stderr="")

    out = deliver_notification(n["id"], "done", runner=flaky_runner, backoffs=(0.0, 0.0), sleep_fn=lambda _: None)
    assert out["status"] == "sent" and out["attempts"] == 2
    assert len(calls) == 2


def test_worker_rate_limit_enforces_max_and_cooldown(monkeypatch):
    monkeypatch.setenv("WORKAGENT_WORKER_NOTIFY_MAX", "2")
    monkeypatch.setenv("WORKAGENT_WORKER_NOTIFY_COOLDOWN_S", "0")
    ok, _ = check_worker_rate_limit("omp://session/s1", pipeline_id="pipe_rl")
    assert ok is True
    store.create_notification(
        source="worker", event="worker_escalation", uri="omp://session/s1", pipeline_id="pipe_rl", status="sent"
    )
    store.create_notification(
        source="worker", event="worker_escalation", uri="omp://session/s1", pipeline_id="pipe_rl", status="sent"
    )
    ok2, reason = check_worker_rate_limit("omp://session/s1", pipeline_id="pipe_rl")
    assert ok2 is False and "cap" in reason.lower()

    # Cooldown check on fresh scope
    monkeypatch.setenv("WORKAGENT_WORKER_NOTIFY_MAX", "10")
    monkeypatch.setenv("WORKAGENT_WORKER_NOTIFY_COOLDOWN_S", "60")
    store.create_notification(
        source="worker", event="worker_escalation", uri="omp://session/s2", pipeline_id="pipe_cd", status="sent"
    )
    ok3, reason3 = check_worker_rate_limit("omp://session/s2", pipeline_id="pipe_cd")
    assert ok3 is False and "cooldown" in reason3.lower()


def test_dispatch_notification_async_creates_row_and_delivers():
    done_ev = []

    def ok_runner(argv, **k):
        done_ev.append(1)
        return subprocess.CompletedProcess(argv, returncode=0, stdout="ok", stderr="")

    row = dispatch_notification_async(
        uri="omp://session/s9",
        event="done",
        message="all done",
        pipeline_id="pipe_async",
        runner=ok_runner,
    )
    assert row["id"] > 0 and row["uri"] == "omp://session/s9"
    # Wait briefly for background daemon thread
    import time
    for _ in range(50):
        cur = store.get_notification(row["id"])
        if cur and cur["status"] == "sent":
            break
        time.sleep(0.02)
    cur = store.get_notification(row["id"])
    assert cur is not None and cur["status"] == "sent" and done_ev == [1]
