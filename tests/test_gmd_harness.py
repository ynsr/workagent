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
        "gmd", "ask", "--stream", "--json", "--strict-outcome", "--headless", "--timeout", "1200",
        "--profile", "work", "--model", "Neon", "fix bug",
    ]
    assert "does not support --effort" in capsys.readouterr().err

    argv_headed = h.command_argv("fix bug", no_tty=True, extra_args=["--headed"])
    assert "--headed" in argv_headed
    assert "--headless" not in argv_headed

    argv_explicit_headless = h.command_argv("fix bug", no_tty=True, extra_args=["--headless"])
    assert argv_explicit_headless.count("--headless") == 1

    argv_tty = h.command_argv("fix bug", no_tty=False, extra_args=["--profile", "custom"])
    assert argv_tty == [
        "gmd", "ask", "--timeout", "1200", "--profile", "custom", "fix bug",
    ]
    assert "--stream" not in argv_tty
    assert "--json" not in argv_tty
    assert "--headless" not in argv_tty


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


def test_launch_silent_hang_watchdog_kills_and_closes_session_file(monkeypatch, tmp_path):
    monkeypatch.setattr(shutil, "which", lambda n: "/usr/bin/gmd" if n == "gmd" else None)
    h = GmdHarness()
    killed: list[int] = []
    r_fd, w_fd = os.pipe()
    r_file = os.fdopen(r_fd, "r", encoding="utf-8")

    class HangingProc:
        pid = 88888

        def __init__(self, argv, **kw):
            self.stdout = r_file
            self.stderr = io.StringIO("")

        def wait(self, timeout=None):
            return -9

    def _fake_killpg(pid, sig):
        killed.append(pid)
        try:
            os.close(w_fd)
        except OSError:
            pass

    opened_handles: list[io.TextIOWrapper] = []
    orig_open = Path.open

    def _spy_open(self, *args, **kwargs):
        handle = orig_open(self, *args, **kwargs)
        if self.name == "sess.jsonl":
            opened_handles.append(handle)
        return handle

    monkeypatch.setattr(subprocess, "Popen", HangingProc)
    monkeypatch.setattr(os, "killpg", _fake_killpg)
    monkeypatch.setattr(Path, "open", _spy_open)

    sf = tmp_path / "sess.jsonl"
    with pytest.raises(HarnessTimeout):
        h.launch("hi", str(tmp_path), no_tty=True, timeout_s=0.05, session_file=str(sf))

    assert 88888 in killed
    assert len(opened_handles) == 1
    assert opened_handles[0].closed is True


def test_chat_url_session_flag_and_resume_argv(monkeypatch, tmp_path):
    monkeypatch.setattr(shutil, "which", lambda n: "/usr/bin/gmd" if n == "gmd" else None)
    h = GmdHarness()
    url = "https://gemini.google.com/app/xyz"
    assert resolve_chat_url(None, {"chat_url": url}) == url
    assert resolve_chat_url(None, {"conversation_id": url}) == url
    assert h.session_file_flag("", {"chat_url": url}) == ["--chat-url", url, "--continue"]
    assert h.session_file_flag("", {}) == []

    p = tmp_path / "t.jsonl"
    p.write_text(json.dumps({"type": "done", "chat_url": url}) + "\n")
    assert h.session_file_flag(str(p)) == ["--chat-url", url, "--continue"]
    assert h.resume_argv(str(p), model="Neon") == ["gmd", "ask", "--chat-url", url, "--continue", "--model", "Neon"]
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
    assert [m["id"] for m in fb.models] == ["Hydrogen", "Neon", "Auto"]
    assert fb.efforts == []
    assert fb.model_efforts == {"Auto": [], "Hydrogen": [], "Neon": []}
    assert fb.current_model == "Hydrogen"

    def _fake_run(argv, **kw):
        if argv[1] == "models":
            return subprocess.CompletedProcess(argv, 2, stdout="", stderr="No such command 'models'")
        return subprocess.CompletedProcess(
            argv,
            0,
            stdout=json.dumps([
                {"name": "alt", "type": "chrome", "default_model": "CustomModel|Neon", "enabled": True},
            ]),
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", _fake_run)
    monkeypatch.delenv("WORKAGENT_GMD_PROFILE", raising=False)
    opts = h.discover_options()
    assert [m["id"] for m in opts.models] == ["CustomModel", "Neon", "Hydrogen", "Auto"]
    assert opts.current_model == "CustomModel"
    assert opts.efforts == []
    assert opts.model_efforts == {"CustomModel": [], "Neon": [], "Hydrogen": [], "Auto": []}


def test_discover_options_respects_probe_timeout_and_wraps_timeout_expired(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda n: "/usr/bin/gmd" if n == "gmd" else None)
    monkeypatch.setenv("WORKAGENT_OPTIONS_PROBE_TIMEOUT_SECONDS", "7")
    h = GmdHarness()

    seen_timeouts: list[float] = []

    def _timeout_run(argv, **kw):
        if "models" in argv or "profile" in argv:
            seen_timeouts.append(kw["timeout"])
            raise subprocess.TimeoutExpired(argv, kw["timeout"])
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", _timeout_run)
    with pytest.raises(HarnessError, match="timed out after 7s"):
        h.discover_options()
    assert seen_timeouts == [7.0]


def test_validate_headless_gmd_outcomes_and_non_retryable_exits(tmp_path, monkeypatch):
    from workagent import cli_validate as cv

    monkeypatch.setattr(cv, "dirty_gate", lambda wt, br: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(cv, "run_deterministic_gates", lambda *a, **kw: {"passed": True, "checks": {}, "reasons": []})

    # Exit 5 (NEEDS_HUMAN): WAITING_USER_RESPONSE, 0 retries
    calls = 0
    def run_5(_prompt):
        nonlocal calls
        calls += 1
        p = tmp_path / "e5.jsonl"
        p.write_text(json.dumps({"type": "gmd_error", "exit_code": 5, "stderr": '{"error":{"code":"NEEDS_HUMAN","message":"captcha","hint":"open browser"}}'}) + "\n")
        return {"exit_code": 5, "transcript": "", "transcript_path": str(p)}

    res5 = cv.validate_headless(
        worktree=str(tmp_path), branch="b", prompt="p", session_type="start",
        run_once=run_5, run_judge=None, harness_name="gmd", max_retries=2,
    )
    assert res5["verdict"] == "WAITING_USER_RESPONSE"
    assert res5["waiting"] is True
    assert res5["attempts"] == 0
    assert calls == 1

    # Exit 6 (RATE_LIMITED): INCOMPLETE_OR_FAILED_JOB, 0 retries
    calls = 0
    def run_6(_prompt):
        nonlocal calls
        calls += 1
        return {"exit_code": 6, "transcript": "", "transcript_path": None}

    res6 = cv.validate_headless(
        worktree=str(tmp_path), branch="b", prompt="p", session_type="start",
        run_once=run_6, run_judge=None, harness_name="gmd", max_retries=2,
    )
    assert res6["verdict"] == "INCOMPLETE_OR_FAILED_JOB"
    assert calls == 1

    # Exit 0 + outcome=blocked: WAITING_USER_RESPONSE, 0 retries
    calls = 0
    def run_blocked(_prompt):
        nonlocal calls
        calls += 1
        p = tmp_path / "blk.jsonl"
        p.write_text(json.dumps({"type": "done", "outcome": "blocked", "summary": "need input"}) + "\n")
        return {"exit_code": 0, "transcript": "need input", "transcript_path": str(p)}

    res_blk = cv.validate_headless(
        worktree=str(tmp_path), branch="b", prompt="p", session_type="start",
        run_once=run_blocked, run_judge=None, harness_name="gmd", max_retries=2,
    )
    assert res_blk["verdict"] == "WAITING_USER_RESPONSE"
    assert res_blk["waiting"] is True
    assert calls == 1

    # Exit 0 + outcome=completed: JOB_DONE even if prose ends with WAITING_USER_RESPONSE
    judge_called = False
    def run_judge(_p):
        nonlocal judge_called
        judge_called = True
        return "JOB_DONE"

    def run_ok(_prompt):
        p = tmp_path / "ok.jsonl"
        p.write_text(json.dumps({"type": "done", "outcome": "completed", "summary": "All good\nWAITING_USER_RESPONSE"}) + "\n")
        return {"exit_code": 0, "transcript": "All good\nWAITING_USER_RESPONSE", "transcript_path": str(p)}

    res_ok = cv.validate_headless(
        worktree=str(tmp_path), branch="b", prompt="p", session_type="start",
        run_once=run_ok, run_judge=run_judge, harness_name="gmd", max_retries=1,
    )
    assert res_ok["verdict"] == "JOB_DONE"
    assert judge_called is False

    # Exit 1 (transient): retries up to max_retries=1 -> 2 total calls -> MAX_RETRIES_EXCEEDED
    calls = 0
    def run_1(_prompt):
        nonlocal calls
        calls += 1
        return {"exit_code": 1, "transcript": "err", "transcript_path": None}

    res1 = cv.validate_headless(
        worktree=str(tmp_path), branch="b", prompt="p", session_type="start",
        run_once=run_1, run_judge=None, harness_name="gmd", max_retries=1,
    )
    assert res1["verdict"] == "MAX_RETRIES_EXCEEDED"
    assert calls == 2


def test_cli_harness_rejects_gmd_acp_and_propagates_chat_url(tmp_path, monkeypatch, isolated_config):
    import typer
    from workagent import cli_harness as ch

    monkeypatch.setattr(shutil, "which", lambda n: "/usr/bin/gmd" if n == "gmd" else None)
    wt = tmp_path / "wt"
    wt.mkdir()

    # --acp with gmd fails with EXIT_USAGE (2)
    with pytest.raises(typer.Exit) as exc:
        ch._run_harness("gmd", "hi", str(wt), str(wt), True, False, {"branch": "b", "command": "start"}, False, acp=True)
    assert exc.value.exit_code == 2

    # Preview mode with session_metadata.chat_url includes --chat-url
    res = {
        "branch": "b",
        "command": "adhoc",
        "session_metadata": {"chat_url": "https://gemini.google.com/app/follow1"},
    }
    ch._run_harness("gmd", "follow up", str(wt), str(wt), False, False, res, False)
    assert "--chat-url https://gemini.google.com/app/follow1" in res["harness_command"]


def test_web_api_config_options_and_guards(tmp_path, monkeypatch, isolated_config):
    from fastapi.testclient import TestClient
    from workagent import store_sqlite as sq, web_runs_routes as wrr, webapp

    monkeypatch.setattr(shutil, "which", lambda n: "/usr/bin/gemdelegate" if n == "gemdelegate" else None)
    wrr._OPTIONS_CACHE.clear()
    app = webapp.create_app(
        host="127.0.0.1",
        port=3344,
        static_dir=tmp_path / "static",
        allowed_hosts={"testserver", "127.0.0.1:3344"},
    )
    client = TestClient(app)

    # 1. GET /api/config
    r_cfg = client.get("/api/config")
    assert r_cfg.status_code == 200
    cfg = r_cfg.json()
    assert "gmd" in cfg["supported_harnesses"]
    by_name = {h["name"]: h for h in cfg["harnesses"]}
    assert by_name["gmd"]["label"] == "Gemini Web"
    assert by_name["gmd"]["available"] is True
    assert by_name["gmd"]["supports_acp"] is False
    assert by_name["gmd"]["supports_bare_terminal"] is False
    assert by_name["agy"]["supports_acp"] is True
    assert by_name["agy"]["supports_bare_terminal"] is True

    # 2. GET /api/harnesses/gmd/options (fallback when gmd profile list fails)
    monkeypatch.setattr(
        subprocess, "run",
        lambda *a, **kw: subprocess.CompletedProcess(a[0], 1, stdout="", stderr="err"),
    )
    r_opt = client.get("/api/harnesses/gmd/options")
    assert r_opt.status_code == 200
    opt = r_opt.json()
    assert opt["supported"] is True
    assert opt["fallback"] is True
    assert [m["id"] for m in opt["models"]] == ["Hydrogen", "Neon", "Auto"]
    assert opt["efforts"] == []

    # 3. POST /api/runs rejects --acp / --run-mode acp for gmd synchronously with 400
    r_run = client.post(
        "/api/runs",
        json={"command": "start", "args": ["o/r#1", "--harness", "gmd", "--acp"]},
    )
    assert r_run.status_code == 400
    assert "does not support ACP" in r_run.json()["error"]["message"]

    # 4. POST /api/worktrees/{ref}/terminal rejects gmd with 400 before lock/DB
    db = sq.db_path()
    sq.init_db(db)
    wt = tmp_path / "wt"
    wt.mkdir()
    store.record_link("branch:feat-1", {"worktree": str(wt), "branch": "feat-1", "repo": "o/r"})
    r_term = client.post(
        "/api/worktrees/branch:feat-1/terminal",
        json={"harness": "gmd"},
    )
    assert r_term.status_code == 400
    assert "bare terminal" in r_term.json()["error"]["message"]

    # 5. POST /api/runs/{id}/follow-up defaults to headless for gmd and rejects explicit acp
    run_id = sq.insert_run(
        db,
        command="start",
        args=["o/r#1"],
        worktree_ref="branch:feat-1",
        harness_name="gmd",
        state="finished",
    )
    r_fu_acp = client.post(
        f"/api/runs/db-{run_id}/follow-up",
        json={"prompt": "continue", "run_mode": "acp"},
    )
    assert r_fu_acp.status_code == 400
    assert "does not support ACP" in r_fu_acp.json()["error"]["message"]

    spawned: list[list[str]] = []
    monkeypatch.setattr(wrr, "_spawn", lambda run, reg: spawned.append(run.args))
    r_fu_ok = client.post(
        f"/api/runs/db-{run_id}/follow-up",
        json={"prompt": "continue"},
    )
    assert r_fu_ok.status_code == 202
    assert spawned and "--run-mode" in spawned[0]
    assert spawned[0][spawned[0].index("--run-mode") + 1] == "headless"


def test_default_timeout_is_7200_and_omitted_from_default_argv(monkeypatch):
    from workagent.gmd_helpers import DEFAULT_GMD_TIMEOUT_S

    monkeypatch.delenv("WORKAGENT_GMD_TIMEOUT_S", raising=False)
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gmd" if name == "gmd" else None)
    assert DEFAULT_GMD_TIMEOUT_S == 7200

    h = GmdHarness()
    argv = h.command_argv("hello", no_tty=True)
    assert "--timeout" not in argv
    assert "--strict-outcome" in argv

    tty_argv = h.command_argv("hello", no_tty=False)
    assert "--timeout" not in tty_argv
    assert "--strict-outcome" not in tty_argv

    monkeypatch.setenv("WORKAGENT_GMD_TIMEOUT_S", "1800")
    explicit_argv = h.command_argv("hello", no_tty=True)
    assert "--timeout" in explicit_argv and explicit_argv[explicit_argv.index("--timeout") + 1] == "1800"


@pytest.mark.parametrize("bad_val", ["0", "-5", "abc"])
def test_invalid_timeout_env_omits_flag_and_falls_back_to_7200(monkeypatch, bad_val):
    from workagent.gmd_helpers import gmd_timeout_s

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gmd" if name == "gmd" else None)
    monkeypatch.setenv("WORKAGENT_GMD_TIMEOUT_S", bad_val)
    assert gmd_timeout_s() == 7200
    assert "--timeout" not in GmdHarness().command_argv("hello", no_tty=True)


def test_launch_defaults_eff_timeout_to_7260(monkeypatch, tmp_path):
    monkeypatch.delenv("WORKAGENT_GMD_TIMEOUT_S", raising=False)
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gmd" if name == "gmd" else None)
    recorded_timeouts: list[float] = []

    class _FakeProc:
        pid = 11111
        stdout = iter([])
        stderr = io.StringIO("")

        def wait(self, timeout=None):
            recorded_timeouts.append(timeout)
            return 0

    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: _FakeProc())
    rc = GmdHarness().launch("hi", workdir=str(tmp_path), no_tty=True, timeout_s=None)
    assert rc == 0
    assert recorded_timeouts and 7250.0 <= recorded_timeouts[0] <= 7260.0


def test_session_event_validates_url_deduplicates_and_logs_stderr(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gmd" if name == "gmd" else None)
    chat_url = "https://gemini.google.com/app/dedup-1"

    class _SessionEvents:
        def __iter__(self):
            yield json.dumps({"type": "session", "chat_url": "about:blank"}) + "\n"
            yield json.dumps({"type": "session", "chat_url": chat_url}) + "\n"
            yield json.dumps({"type": "session", "chat_url": chat_url}) + "\n"

    class _FakeProc:
        pid = 22222
        stdout = _SessionEvents()
        stderr = io.StringIO("")

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: _FakeProc())
    observed: list[str] = []
    rc = GmdHarness().launch("hi", workdir=str(tmp_path), no_tty=True, on_conversation_id=observed.append)
    assert rc == 0
    assert observed == [chat_url]
    err = capsys.readouterr().err
    assert err.count(f"[gmd] chat_url={chat_url}") == 1


def test_resolve_unfinished_task_id_prefers_later_task_event(tmp_path):
    from workagent.gmd_helpers import resolve_unfinished_task_id

    sf = tmp_path / "run.jsonl"
    sf.write_text(
        json.dumps({"type": "start", "task_id": "t-1"}) + "\n"
        + json.dumps({"type": "task", "task_id": "t-2"}) + "\n",
        encoding="utf-8",
    )
    assert resolve_unfinished_task_id(str(sf)) == "t-2"


def test_gmd_launch_emits_chat_url_from_start_task_progress_with_dedup(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gmd" if name == "gmd" else None)
    chat_url = "https://gemini.google.com/app/eager-99"

    class _Events:
        def __iter__(self):
            yield json.dumps({"type": "start", "task_id": "t1", "chat_url": chat_url}) + "\n"
            yield json.dumps({"type": "task", "task_id": "t1", "chat_url": chat_url}) + "\n"
            yield json.dumps({"type": "progress", "progress_percent": 50, "chat_url": chat_url}) + "\n"
            yield json.dumps({"type": "done", "status": "ok", "outcome": "completed", "chat_url": chat_url}) + "\n"

    class _FakeProc:
        pid = 33333
        stdout = _Events()
        stderr = io.StringIO("")

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: _FakeProc())
    sf = tmp_path / "run.jsonl"
    observed: list[str] = []
    rc = GmdHarness().launch(
        "hi", workdir=str(tmp_path), no_tty=True, session_file=str(sf), on_conversation_id=observed.append
    )
    assert rc == 0
    assert observed == [chat_url]
    err = capsys.readouterr().err
    assert err.count(f"[gmd] chat_url={chat_url}") == 1

    # resolve_chat_url accepts chat_url from any event type (e.g. start-only crash)
    sf_start_only = tmp_path / "start-only.jsonl"
    sf_start_only.write_text(json.dumps({"type": "start", "chat_url": chat_url}) + "\n", encoding="utf-8")
    assert resolve_chat_url(str(sf_start_only)) == chat_url


def test_command_argv_deduplicates_chat_url_and_resume_task_id(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gmd" if name == "gmd" else None)
    h = GmdHarness()
    argv = h.command_argv(
        "follow up",
        no_tty=True,
        extra_args=[
            "--chat-url", "https://gemini.google.com/app/first",
            "--resume-task-id", "t-first",
            "--chat-url", "https://gemini.google.com/app/second",
            "--chat-url=https://gemini.google.com/app/third",
            "--resume-task-id", "t-second",
            "--resume-task-id=t-third",
            "--continue",
            "--continue",
        ],
    )
    assert argv.count("--continue") == 1
    assert argv.count("--chat-url") == 1
    assert argv[argv.index("--chat-url") + 1] == "https://gemini.google.com/app/first"
    assert not any(a.startswith("--chat-url=") for a in argv)
    assert argv.count("--resume-task-id") == 1
    assert argv[argv.index("--resume-task-id") + 1] == "t-first"
    assert not any(a.startswith("--resume-task-id=") for a in argv)


def test_session_event_persists_chat_url_and_unfinished_task_id_on_crash(monkeypatch, tmp_path):
    from workagent.gmd_helpers import resolve_chat_url, resolve_unfinished_task_id

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gmd" if name == "gmd" else None)
    chat_url = "https://gemini.google.com/app/early-session-123"
    session_file = tmp_path / "run.jsonl"

    class _CrashAfterSession:
        def __iter__(self):
            yield json.dumps({"type": "start", "profile": "work", "model": "Neon", "task_id": "t-unfinished"}) + "\n"
            yield json.dumps({"type": "session", "chat_url": chat_url, "observed_at": "2026-12-20T00:00:00Z"}) + "\n"

    class _FakeProc:
        pid = 54321
        stdout = _CrashAfterSession()
        stderr = io.StringIO('{"error": {"code": "INTERNAL_ERROR", "message": "Target page closed"}}\n')

        def wait(self, timeout=None):
            return 1

    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: _FakeProc())

    observed_urls: list[str] = []
    h = GmdHarness()
    rc = h.launch(
        "review PR",
        workdir=str(tmp_path),
        no_tty=True,
        session_file=str(session_file),
        on_conversation_id=observed_urls.append,
    )
    assert rc == 1
    assert observed_urls == [chat_url]
    assert resolve_chat_url(str(session_file)) == chat_url
    assert resolve_unfinished_task_id(str(session_file)) == "t-unfinished"
    assert h.session_file_flag(str(session_file)) == [
        "--chat-url", chat_url, "--continue", "--resume-task-id", "t-unfinished",
    ]

    # Once a done event is appended, resolve_unfinished_task_id clears and --resume-task-id is omitted
    with session_file.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "done", "chat_url": chat_url, "status": "ok", "outcome": "completed"}) + "\n")
    assert resolve_unfinished_task_id(str(session_file)) == ""
    assert h.session_file_flag(str(session_file)) == ["--chat-url", chat_url, "--continue"]


def test_chat_url_continuation_passes_continue_flag(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gmd" if name == "gmd" else None)
    h = GmdHarness()
    url = "https://gemini.google.com/app/abc123"
    assert h.session_file_flag("", metadata={"chat_url": url}) == ["--chat-url", url, "--continue"]
    assert h.resume_argv("", metadata={"chat_url": url}, model="Neon") == [
        "gmd", "ask", "--chat-url", url, "--continue", "--model", "Neon",
    ]
    dedup_argv = h.command_argv("follow up", no_tty=True, extra_args=["--chat-url", url, "--continue", "--continue"])
    assert dedup_argv.count("--continue") == 1


def test_classify_headless_result_exit_9_and_10(tmp_path):
    h = GmdHarness()
    t_blocked = tmp_path / "blocked.jsonl"
    t_blocked.write_text(json.dumps({"type": "done", "outcome": "blocked", "summary": "need API key"}) + "\n")
    res9 = h.classify_headless_result(9, str(t_blocked))
    assert res9["verdict"] == "WAITING_USER_RESPONSE"
    assert res9["retryable"] is False
    assert "need API key" in res9["summary"]

    t_failed = tmp_path / "failed.jsonl"
    t_failed.write_text(json.dumps({"type": "done", "outcome": "failed", "summary": "tests failed"}) + "\n")
    res10 = h.classify_headless_result(10, str(t_failed))
    assert res10["verdict"] == "INCOMPLETE_OR_FAILED_JOB"
    assert res10["retryable"] is False
    assert "tests failed" in res10["summary"]


def test_launch_tracks_retry_task_event_and_cancels_latest_task_on_interrupt(monkeypatch, tmp_path):
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gmd" if name == "gmd" else None)
    cancelled: list[str] = []
    monkeypatch.setattr(
        "workagent.gmd_harness._cancel_task_best_effort",
        lambda binary, tid, env: cancelled.append(tid),
    )
    monkeypatch.setattr("workagent.gmd_harness._kill_process_group", lambda proc: None)

    class _StreamInterrupt:
        def __iter__(self):
            yield json.dumps({"type": "start", "profile": "work", "model": "Neon", "task_id": "t-first"}) + "\n"
            yield json.dumps({"type": "task", "task_id": "t-retry", "attempt": 1}) + "\n"
            raise KeyboardInterrupt()

    class _FakeProc:
        pid = 12345
        stdout = _StreamInterrupt()
        stderr = io.StringIO("")
        def wait(self, timeout=None): return 130

    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: _FakeProc())
    h = GmdHarness()
    with pytest.raises(KeyboardInterrupt):
        h.launch("hi", str(tmp_path), no_tty=True)
    assert cancelled == ["t-retry"]


def test_discover_options_prefers_gmd_models_json(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gmd" if name == "gmd" else None)
    monkeypatch.setenv("WORKAGENT_GMD_PROFILE", "work")
    calls: list[list[str]] = []

    def _fake_run(argv, **kwargs):
        if argv and argv[0] != "gmd":
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        calls.append(argv)
        return subprocess.CompletedProcess(
            argv,
            0,
            stdout=json.dumps({
                "profile": "work",
                "default_model": "Pro",
                "models": [
                    {"id": "Pro", "name": "Pro", "default": True, "source": "profile"},
                    {"id": "Neon", "name": "Neon", "default": False, "source": "builtin"},
                ],
            }),
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", _fake_run)
    opts = GmdHarness().discover_options()
    assert calls == [["gmd", "models", "--json", "--profile", "work"]]
    assert opts.current_model == "Pro"
    assert [m["id"] for m in opts.models] == ["Pro", "Neon"]


def test_discover_options_falls_back_to_profile_list_on_exit_2(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gmd" if name == "gmd" else None)
    monkeypatch.delenv("WORKAGENT_GMD_PROFILE", raising=False)

    def _fake_run(argv, **kwargs):
        if argv[1] == "models":
            return subprocess.CompletedProcess(argv, 2, stdout="", stderr="No such command 'models'")
        return subprocess.CompletedProcess(
            argv,
            0,
            stdout=json.dumps([
                {"name": "free1", "default": False, "enabled": True, "default_model": "Flash"},
                {"name": "work", "default": True, "enabled": True, "default_model": "Pro"},
            ]),
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", _fake_run)
    opts = GmdHarness().discover_options()
    assert opts.current_model == "Pro"
    assert any(m["id"] == "Flash" for m in opts.models)


def test_chat_mode_and_thinking_level_mapping(monkeypatch, capsys):
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gmd" if name == "gmd" else None)
    h = GmdHarness()

    # Env WORKAGENT_GMD_MODE=chat maps --effort high -> --thinking-level high
    monkeypatch.setenv("WORKAGENT_GMD_MODE", "chat")
    argv = h.command_argv("hello", no_tty=True, model="Neon", effort="high")
    assert "--mode" in argv and argv[argv.index("--mode") + 1] == "chat"
    assert "--thinking-level" in argv and argv[argv.index("--thinking-level") + 1] == "high"
    assert capsys.readouterr().err == ""

    # Task mode ignores --effort with warning
    monkeypatch.delenv("WORKAGENT_GMD_MODE", raising=False)
    argv_task = h.command_argv("hello", no_tty=True, model="Neon", effort="high")
    assert "--thinking-level" not in argv_task
    assert "does not support --effort" in capsys.readouterr().err

    # Explicit --mode chat in extra_args also enables thinking-level mapping
    argv_extra = h.command_argv("hello", no_tty=True, extra_args=["--mode", "chat"], effort="low")
    assert "--thinking-level" in argv_extra and argv_extra[argv_extra.index("--thinking-level") + 1] == "low"


def test_launch_handles_progress_event_and_resets_watchdog(monkeypatch, tmp_path, capsys):
    import time as _time
    from workagent import harness_summary as hs

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gmd" if name == "gmd" else None)
    monkeypatch.setattr("workagent.gmd_harness._kill_process_group", lambda proc: None)

    class _SlowProgressStream:
        def __iter__(self):
            yield json.dumps({"type": "start", "profile": "bs-90", "model": "Neon", "task_id": "t-prog"}) + "\n"
            _time.sleep(0.08)
            yield json.dumps({
                "type": "progress",
                "task_id": "t-prog",
                "progress_percent": 50.0,
                "status_summary": "Running tests",
                "estimated_remaining_seconds": 60,
            }) + "\n"
            _time.sleep(0.08)
            yield json.dumps({
                "type": "done",
                "status": "ok",
                "outcome": "completed",
                "summary": "All green",
                "chat_url": "https://gemini.google.com/app/p1",
            }) + "\n"

    class _FakeProc:
        pid = 22222
        stdout = _SlowProgressStream()
        stderr = io.StringIO("")
        def wait(self, timeout=None): return 0

    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: _FakeProc())
    sf = tmp_path / "prog.jsonl"
    # Total duration ~0.16s > timeout_s=0.12s, but progress event at 0.08s resets watchdog!
    rc = GmdHarness().launch("hi", str(tmp_path), no_tty=True, timeout_s=0.12, session_file=str(sf))
    assert rc == 0
    err = capsys.readouterr().err
    assert "[gmd] progress=50.0% eta=60s: Running tests" in err

    # Verify harness_summary extracts progress when no done event exists yet
    prog_only = tmp_path / "prog_only.jsonl"
    prog_only.write_text(
        json.dumps({"type": "progress", "progress_percent": 40.0, "status_summary": "Building"}) + "\n",
        encoding="utf-8",
    )
    assert hs.last_assistant_text(prog_only) == "[40%] Building"
