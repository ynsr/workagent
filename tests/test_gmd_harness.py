"""Tests for GmdHarness (Gemini Web CLI delegation)."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from workagent import backend, doctor, store
from workagent.acp_harness import OmpAcpHarness
from workagent.agy_harness import AgyAcpHarness
from workagent.errors import HarnessError, HarnessTimeout
from workagent.gmd_harness import (
    LARGE_PROMPT_BYTES,
    GmdHarness,
    resolve_chat_url,
    resolve_gmd_binary,
)


def test_gmd_registered_and_capabilities():
    assert "gmd" in backend.HARNESSES
    assert "gmd" in store.SUPPORTED_HARNESSES
    assert isinstance(backend.get_harness("gmd"), GmdHarness)

    assert AgyAcpHarness.supports_acp is True
    assert AgyAcpHarness.supports_model_options is True
    assert AgyAcpHarness.supports_bare_terminal is True

    assert OmpAcpHarness.supports_acp is True
    assert OmpAcpHarness.supports_model_options is True
    assert OmpAcpHarness.supports_bare_terminal is True

    h = GmdHarness()
    assert h.name == "gmd"
    assert h.label == "Gemini Web"
    assert h.supports_acp is False
    assert h.supports_model_options is True
    assert h.supports_bare_terminal is False
    assert h.watches_headless is False
    assert h.need_judgment() is False
    assert h.judge_argv == ["--no-prefix"]


def test_doctor_checks_gmd_or_gemdelegate(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gmd" if name == "gmd" else None)
    assert doctor.check()["tools"]["gmd"] is True

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gemdelegate" if name == "gemdelegate" else None)
    assert doctor.check()["tools"]["gmd"] is True

    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert doctor.check()["tools"]["gmd"] is False


def test_resolve_gmd_binary(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda n: "/usr/bin/gmd" if n == "gmd" else "/usr/bin/gemdelegate")
    assert resolve_gmd_binary() == "gmd"

    monkeypatch.setattr(shutil, "which", lambda n: "/usr/bin/gemdelegate" if n == "gemdelegate" else None)
    assert resolve_gmd_binary() == "gemdelegate"

    monkeypatch.setattr(shutil, "which", lambda n: None)
    assert resolve_gmd_binary() == "gmd"


def test_command_argv_headless_and_tty(monkeypatch, capsys):
    monkeypatch.setattr(shutil, "which", lambda n: "/usr/bin/gmd" if n == "gmd" else None)
    monkeypatch.setenv("WORKAGENT_GMD_TIMEOUT_S", "1200")
    monkeypatch.setenv("WORKAGENT_GMD_PROFILE", "work")
    h = GmdHarness()

    argv = h.command_argv("fix bug", no_tty=True, model="Neon", effort="high")
    assert argv == [
        "gmd", "ask", "--stream", "--json", "--timeout", "1200",
        "--profile", "work", "--model", "Neon", "fix bug",
    ]
    assert "does not support --effort" in capsys.readouterr().err

    argv_tty = h.command_argv("fix bug", no_tty=False, extra_args=["--profile", "custom"])
    assert argv_tty == [
        "gmd", "ask", "--timeout", "1200", "--profile", "custom", "fix bug",
    ]
    assert "--stream" not in argv_tty
    assert "--json" not in argv_tty


def test_launch_headless_streams_ndjson_and_large_prompt(monkeypatch, tmp_path):
    monkeypatch.setattr(shutil, "which", lambda n: "/usr/bin/gmd" if n == "gmd" else None)
    h = GmdHarness()
    session_file = tmp_path / "sess.jsonl"
    seen: dict = {}
    cids: list[str] = []

    class FakeProc:
        pid = 99999

        def __init__(self, argv, **kw):
            seen["argv"] = argv
            seen["cwd"] = kw.get("cwd")
            if "--file" in argv:
                fp = argv[argv.index("--file") + 1]
                seen["file_path"] = fp
                seen["file_exists_during_run"] = Path(fp).exists()
            self.stdout = io.StringIO(
                json.dumps({"type": "start", "profile": "default", "model": "Hydrogen"}) + "\n"
                + json.dumps({"type": "delta", "text": "Working..."}) + "\n"
                + json.dumps({
                    "type": "done",
                    "status": "completed",
                    "outcome": "completed",
                    "summary": "All done",
                    "chat_url": "https://gemini.google.com/app/abc123",
                }) + "\n"
            )
            self.stderr = io.StringIO("")
            self.returncode = 0

        def wait(self, timeout=None):
            return self.returncode

    monkeypatch.setattr(subprocess, "Popen", FakeProc)
    big_prompt = "x" * (LARGE_PROMPT_BYTES + 100)
    rc = h.launch(
        big_prompt,
        str(tmp_path),
        no_tty=True,
        session_file=str(session_file),
        on_conversation_id=cids.append,
    )
    assert rc == 0
    assert "--repo" in seen["argv"]
    assert seen["file_exists_during_run"] is True
    assert not Path(seen["file_path"]).exists()  # temp file cleaned up
    assert cids == ["https://gemini.google.com/app/abc123"]
    assert "All done" in h.extract_last_assistant_text(str(session_file))


def test_launch_nonzero_records_gmd_error(monkeypatch, tmp_path):
    monkeypatch.setattr(shutil, "which", lambda n: "/usr/bin/gmd" if n == "gmd" else None)
    h = GmdHarness()
    session_file = tmp_path / "err.jsonl"

    class FakeProc:
        pid = 99998

        def __init__(self, argv, **kw):
            self.stdout = io.StringIO("")
            self.stderr = io.StringIO(
                json.dumps({"error": {"code": "NEEDS_HUMAN", "message": "Login required", "hint": "Run gmd login"}}) + "\n"
            )
            self.returncode = 5

        def wait(self, timeout=None):
            return self.returncode

    monkeypatch.setattr(subprocess, "Popen", FakeProc)
    rc = h.launch("hi", str(tmp_path), no_tty=True, session_file=str(session_file))
    assert rc == 5
    res = h.classify_headless_result(5, str(session_file))
    assert res is not None
    assert res["verdict"] == "WAITING_USER_RESPONSE"
    assert res["retryable"] is False
    assert "Login required" in res["reason"]
    assert "Run gmd login" in res["reason"]


def test_launch_timeout_kills_and_cancels_task_if_task_id(monkeypatch, tmp_path):
    monkeypatch.setattr(shutil, "which", lambda n: "/usr/bin/gmd" if n == "gmd" else None)
    h = GmdHarness()
    cancelled: list[list[str]] = []
    killed: list[int] = []

    class FakeProc:
        pid = 77777

        def __init__(self, argv, **kw):
            self.stdout = io.StringIO(
                json.dumps({"type": "start", "task_id": "t-42", "profile": "p", "model": "Hydrogen"}) + "\n"
            )
            self.stderr = io.StringIO("")

        def wait(self, timeout=None):
            raise subprocess.TimeoutExpired(["gmd"], timeout or 1)

    def _fake_run(argv, **kw):
        cancelled.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(subprocess, "Popen", FakeProc)
    monkeypatch.setattr(os, "killpg", lambda pid, sig: killed.append(pid))
    monkeypatch.setattr(subprocess, "run", _fake_run)

    with pytest.raises(HarnessTimeout):
        h.launch("hi", str(tmp_path), no_tty=True, timeout_s=1)

    assert 77777 in killed
    assert any("cancel" in cmd and "t-42" in cmd for cmd in cancelled)


def test_chat_url_session_flag_and_resume_argv(monkeypatch, tmp_path):
    monkeypatch.setattr(shutil, "which", lambda n: "/usr/bin/gmd" if n == "gmd" else None)
    h = GmdHarness()
    url = "https://gemini.google.com/app/xyz"
    assert resolve_chat_url(None, {"chat_url": url}) == url
    assert resolve_chat_url(None, {"conversation_id": url}) == url
    assert h.session_file_flag("", {"chat_url": url}) == ["--chat-url", url]
    assert h.session_file_flag("", {}) == []

    p = tmp_path / "t.jsonl"
    p.write_text(json.dumps({"type": "done", "chat_url": url}) + "\n")
    assert h.session_file_flag(str(p)) == ["--chat-url", url]
    assert h.resume_argv(str(p), model="Neon") == ["gmd", "ask", "--chat-url", url, "--model", "Neon"]
    assert h.resume_argv(str(tmp_path / "missing.jsonl")) == ["gmd", "ask", "--continue"]

    with pytest.raises(HarnessError) as exc:
        h.bare_terminal_argv()
    assert exc.value.exit_code == 2


def test_extract_last_assistant_text_and_tool_error_rate(tmp_path):
    h = GmdHarness()
    p = tmp_path / "d.jsonl"
    p.write_text(
        json.dumps({"type": "start"}) + "\n"
        + json.dumps({"type": "delta", "text": "part 1 "}) + "\n"
        + json.dumps({"type": "delta", "text": "part 2"}) + "\n"
    )
    assert h.extract_last_assistant_text(str(p)) == "part 1 part 2"
    assert h.tool_error_rate(str(p)) is None

    p2 = tmp_path / "unreported.jsonl"
    p2.write_text(
        json.dumps({
            "type": "done",
            "status": "completed_unreported",
            "reply_excerpt": "Here is my answer",
            "chat_url": "https://gemini.google.com/app/999",
        }) + "\n"
    )
    out = h.extract_last_assistant_text(str(p2))
    assert "Here is my answer" in out
    assert "Chat: https://gemini.google.com/app/999" in out


def test_classify_headless_result_matrix(tmp_path):
    h = GmdHarness()

    def _write(name: str, obj: dict) -> str:
        p = tmp_path / name
        p.write_text(json.dumps(obj) + "\n")
        return str(p)

    p_ok = _write("ok.jsonl", {"type": "done", "outcome": "completed", "summary": "done"})
    assert h.classify_headless_result(0, p_ok)["verdict"] == "JOB_DONE"

    p_noprefix = _write("np.jsonl", {"type": "done", "response": "rocket"})
    assert h.classify_headless_result(0, p_noprefix)["verdict"] == "JOB_DONE"

    p_blocked = _write("blk.jsonl", {"type": "done", "outcome": "blocked", "summary": "need key", "chat_url": "https://gemini.google.com/app/1"})
    r_blk = h.classify_headless_result(0, p_blocked)
    assert r_blk["verdict"] == "WAITING_USER_RESPONSE" and r_blk["retryable"] is False

    p_failed = _write("fail.jsonl", {"type": "done", "outcome": "failed", "summary": "tests broken"})
    r_fail = h.classify_headless_result(0, p_failed)
    assert r_fail["verdict"] == "INCOMPLETE_OR_FAILED_JOB" and r_fail["retryable"] is False

    p_unrep = _write("unrep.jsonl", {"type": "done", "status": "completed_unreported", "reply_excerpt": "hi", "chat_url": "https://gemini.google.com/app/2"})
    r_unrep = h.classify_headless_result(7, p_unrep)
    assert r_unrep["verdict"] == "WAITING_USER_RESPONSE" and r_unrep["retryable"] is False
    assert "https://gemini.google.com/app/2" in r_unrep["summary"]

    for code in (2, 3, 6, 8, 13):
        r = h.classify_headless_result(code, None)
        assert r["verdict"] == "INCOMPLETE_OR_FAILED_JOB" and r["retryable"] is False

    for code in (1, 4):
        r = h.classify_headless_result(code, None)
        assert r["verdict"] == "INCOMPLETE_OR_FAILED_JOB" and r["retryable"] is True


def test_max_headless_retries_env(monkeypatch):
    h = GmdHarness()
    monkeypatch.delenv("WORKAGENT_GMD_RETRIES", raising=False)
    assert h.max_headless_retries() == 1
    monkeypatch.setenv("WORKAGENT_GMD_RETRIES", "0")
    assert h.max_headless_retries() == 0
    monkeypatch.setenv("WORKAGENT_GMD_RETRIES", "3")
    assert h.max_headless_retries() == 3


def test_discover_options_and_fallback(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda n: "/usr/bin/gmd" if n == "gmd" else None)
    h = GmdHarness()

    fb = h.fallback_options()
    assert [m["id"] for m in fb.models] == ["Hydrogen", "Neon"]
    assert fb.efforts == []
    assert fb.model_efforts == {"Hydrogen": [], "Neon": []}
    assert fb.current_model == "Hydrogen"

    class FakeRun:
        returncode = 0
        stdout = json.dumps([
            {"name": "alt", "type": "chrome", "default_model": "CustomModel|Neon", "enabled": True},
        ])

    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: FakeRun())
    monkeypatch.delenv("WORKAGENT_GMD_PROFILE", raising=False)
    opts = h.discover_options()
    assert [m["id"] for m in opts.models] == ["CustomModel", "Neon", "Hydrogen"]
    assert opts.current_model == "CustomModel"
    assert opts.efforts == []
    assert opts.model_efforts == {"CustomModel": [], "Neon": [], "Hydrogen": []}
