# tests/test_notify_adapters.py
from __future__ import annotations

import subprocess

from workagent.notify_adapters import (
    get_notify_adapter,
    is_transient_failure,
    register_notify_adapter,
    run_adapter_once,
)
from workagent.orchestrator_uri import parse_orchestrator_uri


def test_omp_agy_gmd_commands(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    omp_u = parse_orchestrator_uri("omp://session/s-1")
    argv, stdin = get_notify_adapter("omp").build_command(omp_u, "hello")
    assert argv == ["/usr/bin/omp", "-p", "--resume", "s-1", "hello"]
    assert stdin is None

    agy_u = parse_orchestrator_uri("agy://conversation/c-1")
    argv, stdin = get_notify_adapter("agy").build_command(agy_u, "wake")
    assert argv[1:] == ["-p", "--conversation", "c-1", "wake"]
    assert stdin is None

    gmd_u = parse_orchestrator_uri("https://gemini.google.com/app/abc")
    argv, stdin = get_notify_adapter("gmd").build_command(
        gmd_u,
        "body text",
        metadata={"status": "failed", "task_id": "pipe_1", "summary": "boom", "url": "https://example.com/pr/1"},
    )
    assert argv[:4] == ["/usr/bin/gmd", "notify", "--chat-url", "https://gemini.google.com/app/abc"]
    assert "--status" in argv and "failed" in argv
    assert "--task-id" in argv and "pipe_1" in argv
    assert "--summary" in argv and "boom" in argv
    assert "--url" in argv and "https://example.com/pr/1" in argv
    assert stdin == "body text"


def test_transient_vs_permanent_classification():
    assert is_transient_failure(1, "503 Service Temporarily Unavailable") is True
    assert is_transient_failure(137, "") is True
    assert is_transient_failure(2, "invalid option") is False
    assert is_transient_failure(1, "auth token revoked") is False


def test_custom_adapter_registration_and_missing_binary():
    class DummyAdapter:
        scheme = "dummy"

        def build_command(self, uri, message, *, metadata=None):
            return (["dummy-cli", uri.target, message], None)

    register_notify_adapter(DummyAdapter())
    assert get_notify_adapter("dummy").scheme == "dummy"

    def raise_missing(*a, **k):
        raise FileNotFoundError("omp not found")

    res = run_adapter_once(parse_orchestrator_uri("omp://session/x"), "hi", runner=raise_missing)
    assert res.ok is False and res.retryable is False
    assert "omp not found" in res.error

    def raise_timeout(*a, **k):
        raise subprocess.TimeoutExpired(cmd=["omp"], timeout=5)

    res_t = run_adapter_once(parse_orchestrator_uri("omp://session/x"), "hi", timeout_s=5, runner=raise_timeout)
    assert res_t.ok is False and res_t.retryable is True
