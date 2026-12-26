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
    assert argv == ["/usr/bin/omp", "-p", "--resume=s-1", "--", "hello"]
    assert stdin is None

    agy_u = parse_orchestrator_uri("agy://conversation/c-1")
    argv, stdin = get_notify_adapter("agy").build_command(agy_u, "wake")
    assert argv[1:] == ["--dangerously-skip-permissions", "--conversation", "c-1", "-p=wake"]
    assert stdin is None

    gmd_u = parse_orchestrator_uri("https://gemini.google.com/app/abc")
    argv, stdin = get_notify_adapter("gmd").build_command(
        gmd_u,
        "body text",
        metadata={"status": "failed", "task_id": "pipe_1", "summary": "boom", "url": "https://example.com/pr/1"},
    )
    assert argv[:4] == ["/usr/bin/gmd", "notify", "--chat-url=https://gemini.google.com/app/abc", "--json"]
    assert "--status=failed" in argv
    assert "--task-id=pipe_1" in argv
    assert "--summary=boom" in argv
    assert "--url=https://example.com/pr/1" in argv
    assert argv[-1] == "-"
    assert stdin == "@Gembridge\n\nbody text"


def test_gmd_adapter_passes_stdin_dash_and_standalone_flow_metadata(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    gmd_u = parse_orchestrator_uri("gmd://chat/https://gemini.google.com/app/flow-test")
    adapter = get_notify_adapter("gmd")

    # Standalone flow failure: falls back to flow-<id>, first line of error, and pr_url; appends '-'
    argv, stdin = adapter.build_command(
        gmd_u,
        "full notification body",
        metadata={
            "event": "failed",
            "flow_id": 42,
            "run_id": 99,
            "error": "  review step failed\nsecond line details  ",
            "pr_url": "https://github.com/o/r/pull/7",
        },
    )
    assert "--status=failed" in argv
    assert "--task-id=flow-42" in argv
    assert "--summary=review step failed" in argv
    assert "--url=https://github.com/o/r/pull/7" in argv
    assert argv[-1] == "-"
    assert stdin == "@Gembridge\n\nfull notification body"

    # Run-only fallback + mr_url + explicit summary wins over error
    argv_run, stdin_run = adapter.build_command(
        gmd_u,
        "done body",
        metadata={
            "event": "done",
            "run_id": 77,
            "summary": "flow done cleanly",
            "error": "ignored error",
            "mr_url": "https://gitlab.example/g/r/-/merge_requests/12",
        },
    )
    assert "--status=done" in argv_run
    assert "--task-id=run-77" in argv_run
    assert "--summary=flow done cleanly" in argv_run
    assert "--url=https://gitlab.example/g/r/-/merge_requests/12" in argv_run
    assert argv_run[-1] == "-"
    assert stdin_run == "@Gembridge\n\ndone body"

    # Empty/whitespace message still passes '-' with @Gembridge on stdin
    argv_empty, stdin_empty = adapter.build_command(
        gmd_u,
        "   ",
        metadata={"event": "done", "flow_id": 5},
    )
    assert argv_empty[-1] == "-"
    assert stdin_empty == "@Gembridge"


def test_gmd_adapter_gembridge_mention_dedup_and_edge_cases(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    gmd_u = parse_orchestrator_uri("gmd://chat/https://gemini.google.com/app/mention-test")
    adapter = get_notify_adapter("gmd")

    # Plain message -> prepends @Gembridge
    argv, stdin = adapter.build_command(gmd_u, "pipeline finished")
    assert argv[-1] == "-"
    assert stdin == "@Gembridge\n\npipeline finished"

    # Empty string -> sends @Gembridge on stdin with '-'
    argv_empty, stdin_empty = adapter.build_command(gmd_u, "")
    assert argv_empty[-1] == "-"
    assert stdin_empty == "@Gembridge"

    # Existing @Gembridge mention (any casing) -> not duplicated
    for existing in (
        "@Gembridge check this",
        "please @gembridge inspect the repo",
        "Done (@GEMBRIDGE).",
    ):
        argv_ex, stdin_ex = adapter.build_command(gmd_u, existing)
        assert argv_ex[-1] == "-"
        assert stdin_ex == existing

    # Non-mention lookalikes (email or longer/hyphenated token) still get @Gembridge prepended
    for lookalike in (
        "contact user@gembridge.dev",
        "see @gembridge_bot for info",
        "ping @gembridge-bot for status",
    ):
        argv_lk, stdin_lk = adapter.build_command(gmd_u, lookalike)
        assert argv_lk[-1] == "-"
        assert stdin_lk == f"@Gembridge\n\n{lookalike}"

    # Non-gmd adapters remain untouched
    omp_u = parse_orchestrator_uri("omp://session/s-2")
    omp_argv, omp_stdin = get_notify_adapter("omp").build_command(omp_u, "plain msg")
    assert "@Gembridge" not in " ".join(omp_argv)
    assert omp_stdin is None

    agy_u = parse_orchestrator_uri("agy://conversation/c-2")
    agy_argv, agy_stdin = get_notify_adapter("agy").build_command(agy_u, "plain msg")
    assert "@Gembridge" not in " ".join(agy_argv)
    assert agy_stdin is None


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
