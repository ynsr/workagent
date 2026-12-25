"""Tests for automatic flow continuation after interactive terminal steps (#372)."""
from __future__ import annotations

import io
import json
import os
import signal
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from workagent import cli_flow, cli_harness, flow_terminal as ft, store, store_sqlite as sq
from workagent import pipeline_engine as pe, store_pipelines as sp


def test_sentinel_atomic_roundtrip(tmp_path):
    p = tmp_path / "nested" / "sentinel.json"
    assert ft.read_sentinel(p) is None
    ft.write_sentinel(p, {"state": "running", "flow_id": 7, "wrapper_pid": 1234})
    assert ft.read_sentinel(p) == {"state": "running", "flow_id": 7, "wrapper_pid": 1234}


def test_terminal_wrap_clean_exit_auto_continue(tmp_path, isolated_config):
    sentinel = tmp_path / "s.json"
    rc = ft.run_terminal_wrap(
        flow_id=1,
        step_index=0,
        run_id=0,
        sentinel=sentinel,
        parent_pid=os.getpid(),
        inner_argv=[sys.executable, "-c", "print('ok')"],
        next_step_kind="review",
        total_steps=2,
        auto_continue=True,
    )
    assert rc == 0
    data = ft.read_sentinel(sentinel)
    assert data is not None
    assert data["state"] == "ok"
    assert data["continue"] is True
    assert data["exit_code"] == 0


def test_terminal_wrap_tty_prompt_yes_and_no(tmp_path, isolated_config, monkeypatch):
    class _FakeTTY(io.StringIO):
        def isatty(self) -> bool:
            return True

    # Default Enter (empty) -> continue
    sentinel_yes = tmp_path / "yes.json"
    monkeypatch.setattr(sys, "stdin", _FakeTTY("\n"))
    rc_yes = ft.run_terminal_wrap(
        flow_id=1,
        step_index=0,
        run_id=0,
        sentinel=sentinel_yes,
        parent_pid=os.getpid(),
        inner_argv=[sys.executable, "-c", "pass"],
        next_step_kind="review",
        total_steps=2,
        auto_continue=False,
    )
    assert rc_yes == 0
    assert ft.read_sentinel(sentinel_yes)["state"] == "ok"
    assert ft.read_sentinel(sentinel_yes)["continue"] is True

    # Explicit 'n' -> paused (user_declined)
    sentinel_no = tmp_path / "no.json"
    monkeypatch.setattr(sys, "stdin", _FakeTTY("n\n"))
    rc_no = ft.run_terminal_wrap(
        flow_id=1,
        step_index=0,
        run_id=0,
        sentinel=sentinel_no,
        parent_pid=os.getpid(),
        inner_argv=[sys.executable, "-c", "pass"],
        next_step_kind="review",
        total_steps=2,
        auto_continue=False,
    )
    assert rc_no == 2
    data_no = ft.read_sentinel(sentinel_no)
    assert data_no["state"] == "paused"
    assert data_no["continue"] is False
    assert data_no["reason"] == "user_declined"


def test_terminal_wrap_nonzero_exit_pauses(tmp_path, isolated_config):
    sentinel = tmp_path / "fail.json"
    rc = ft.run_terminal_wrap(
        flow_id=2,
        step_index=0,
        run_id=0,
        sentinel=sentinel,
        parent_pid=os.getpid(),
        inner_argv=[sys.executable, "-c", "import sys; sys.exit(3)"],
        next_step_kind="review",
        total_steps=2,
        auto_continue=True,
    )
    assert rc == 3
    data = ft.read_sentinel(sentinel)
    assert data["state"] == "paused"
    assert data["continue"] is False
    assert data["exit_code"] == 3
    assert data["reason"] == "exit_code:3"


def test_terminal_wrap_signal_pauses(tmp_path, isolated_config):
    sentinel = tmp_path / "sig.json"
    env = dict(os.environ)
    env["WORKAGENT_CONFIG_DIR"] = str(isolated_config)
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "workagent",
            "_terminal-wrap",
            "--flow-id",
            "3",
            "--step",
            "0",
            "--run-id",
            "0",
            "--sentinel",
            str(sentinel),
            "--parent-pid",
            str(os.getpid()),
            "--total-steps",
            "2",
            "--next-step-kind",
            "review",
            "--auto-continue",
            "--",
            sys.executable,
            "-c",
            "import time; time.sleep(30)",
        ],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        d = ft.read_sentinel(sentinel)
        if d and d.get("child_pid"):
            break
        if proc.poll() is not None:
            break
        time.sleep(0.05)
    proc.send_signal(signal.SIGTERM)
    proc.wait(timeout=10.0)
    data = ft.read_sentinel(sentinel)
    assert data is not None
    assert data["state"] == "paused"
    assert data["continue"] is False
    assert data["signal"] == "SIGTERM"
    assert data["reason"] == "signal:SIGTERM"


def test_terminal_wrap_dead_parent_fallback(tmp_path, isolated_config, monkeypatch):
    db = sq.db_path()
    sq.init_db(db)
    store.create_template(
        name="Plan Ship",
        label="plan_ship",
        steps=[{"kind": "start", "config": {"terminal": True}}, {"kind": "review"}],
    )
    flow = store.create_flow(
        template_label="plan_ship",
        worktree_ref="wt-1",
        repo_snapshot={"repo": "r"},
        effective_steps=[{"kind": "start", "config": {"terminal": True}}, {"kind": "review"}],
    )
    rid = sq.insert_run(db, "start", ["wt-1"], None, state="running", flow_id=flow["id"], step_index=0)
    spawned: list[list[str]] = []

    class _FakeProc:
        pid = 99999

    def _fake_popen(argv, **kwargs):
        if "_terminal-wrap" not in argv and "flow" in argv and "run" in argv:
            spawned.append(list(argv))
            return _FakeProc()
        return real_popen(argv, **kwargs)

    real_popen = subprocess.Popen
    monkeypatch.setattr(subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(store, "_pid_alive", lambda pid: False)

    sentinel = tmp_path / "deadparent.json"
    rc = ft.run_terminal_wrap(
        flow_id=flow["id"],
        step_index=0,
        run_id=rid,
        sentinel=sentinel,
        parent_pid=999999,
        inner_argv=[sys.executable, "-c", "pass"],
        next_step_kind="review",
        total_steps=2,
        auto_continue=True,
        key="wt-1",
        ref="wt-1",
    )
    assert rc == 0
    assert spawned, "expected dead-parent fallback to spawn flow run --resume --from-step 1"
    assert "--resume" in spawned[0] and str(flow["id"]) in spawned[0]
    assert "--from-step" in spawned[0] and "1" in spawned[0]
    updated_flow = store.get_flow(flow["id"], include_deleted_worktrees=True)
    assert updated_flow["step_results"][0]["status"] == "ok"


def test_terminal_wrap_tmux_detach_and_clean_exit(tmp_path, isolated_config, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    state_file = tmp_path / "tmux_alive"
    tmux_script = bin_dir / "tmux"
    tmux_script.write_text(
        f"""#!/usr/bin/env bash
cmd="$1"; shift
case "$cmd" in
  new-session)
    # Run the inner command immediately if MODE=clean
    if [ "${{FAKE_TMUX_MODE:-detach}}" = "clean" ]; then
      # args: -d -s <sess> bash -lc <inner>
      bash -lc "$6"
      rm -f "{state_file}"
    else
      echo alive > "{state_file}"
    fi
    exit 0
    ;;
  attach-session)
    exit 0
    ;;
  has-session)
    test -f "{state_file}"
    ;;
  *)
    exit 0
    ;;
esac
""",
        encoding="utf-8",
    )
    tmux_script.chmod(tmux_script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")

    # Case 1: detached while tmux session remains alive
    monkeypatch.setenv("FAKE_TMUX_MODE", "detach")
    s_detach = tmp_path / "tmux_detach.json"
    rc_d = ft.run_terminal_wrap(
        flow_id=9,
        step_index=0,
        run_id=0,
        sentinel=s_detach,
        parent_pid=os.getpid(),
        inner_argv=[sys.executable, "-c", "pass"],
        next_step_kind="review",
        total_steps=2,
        auto_continue=True,
        use_tmux=True,
    )
    assert rc_d == 2
    d_data = ft.read_sentinel(s_detach)
    assert d_data["state"] == "paused"
    assert d_data["reason"] == "tmux_detached"
    assert d_data["tmux_session"] == "wa-flow-9-step-0"

    # Case 2: clean exit inside tmux session (clear leftover session state from Case 1)
    state_file.unlink(missing_ok=True)
    monkeypatch.setenv("FAKE_TMUX_MODE", "clean")
    s_clean = tmp_path / "tmux_clean.json"
    rc_c = ft.run_terminal_wrap(
        flow_id=9,
        step_index=0,
        run_id=0,
        sentinel=s_clean,
        parent_pid=os.getpid(),
        inner_argv=[sys.executable, "-c", "pass"],
        next_step_kind="review",
        total_steps=2,
        auto_continue=True,
        use_tmux=True,
    )
    assert rc_c == 0
    c_data = ft.read_sentinel(s_clean)
    assert c_data["state"] == "ok"
    assert c_data["continue"] is True


def test_wait_for_terminal_step_dead_wrapper_and_timeout(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKAGENT_TERMINAL_POLL_S", "0.01")
    monkeypatch.setenv("WORKAGENT_TERMINAL_STARTUP_GRACE_S", "0.08")

    # Startup timeout when sentinel never appears
    res_to = ft.wait_for_terminal_step(tmp_path / "missing.json")
    assert res_to["state"] == "paused"
    assert res_to["reason"] == "terminal_startup_timeout"

    # Dead wrapper PID detected promptly
    s_dead = tmp_path / "dead.json"
    ft.write_sentinel(s_dead, {"state": "running", "wrapper_pid": 888888})
    monkeypatch.setattr(store, "_pid_alive", lambda pid: False)
    res_dead = ft.wait_for_terminal_step(s_dead)
    assert res_dead["state"] == "paused"
    assert res_dead["reason"] == "wrapper_exited_unexpectedly"


def test_flow_run_terminal_auto_continues_and_pauses(tmp_path, isolated_config, monkeypatch):
    db = sq.db_path()
    sq.init_db(db)
    store.create_template(
        name="Plan Review",
        label="plan_review",
        steps=[{"kind": "start", "config": {"terminal": True, "auto_continue": True}}, {"kind": "review"}],
    )
    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda ref, **kw: ("wt-1", {"worktree": str(tmp_path), "repo": "r"}, None))
    monkeypatch.setattr(cli_flow, "_tag_flow_run", lambda key, fid: None)
    review_called: list[str] = []
    monkeypatch.setattr(cli_flow, "_run_review_step", lambda key, cfg, fix, jo: (review_called.append(key), {"status": "reviewed"})[1])

    sentinel_ok = tmp_path / "flow_ok.json"
    ft.write_sentinel(sentinel_ok, {"state": "ok", "continue": True, "exit_code": 0})
    monkeypatch.setattr(
        cli_flow,
        "_run_start_step",
        lambda ref, key, cfg, jo: {
            "preview": True,
            "terminal_wrapped": True,
            "sentinel_path": str(sentinel_ok),
            "terminal_pid": 111,
            "command": "workagent start wt-1 --terminal",
        },
    )

    runner = CliRunner()
    res = runner.invoke(cli_flow.flow_app, ["run", "plan_review", "wt-1", "--json"])
    assert res.exit_code == 0, res.output
    payload = json.loads(res.stdout)
    assert payload["status"] == "done"
    assert review_called == ["wt-1"]

    # Now simulate window close / paused sentinel: must NOT run step 1
    review_called.clear()
    sentinel_pause = tmp_path / "flow_pause.json"
    ft.write_sentinel(sentinel_pause, {"state": "paused", "continue": False, "reason": "signal:SIGHUP"})
    monkeypatch.setattr(
        cli_flow,
        "_run_start_step",
        lambda ref, key, cfg, jo: {
            "preview": True,
            "terminal_wrapped": True,
            "sentinel_path": str(sentinel_pause),
            "terminal_pid": 222,
            "command": "workagent start wt-1 --terminal",
        },
    )
    res2 = runner.invoke(cli_flow.flow_app, ["run", "plan_review", "wt-1", "--json"])
    assert res2.exit_code == 2, res2.output
    payload2 = json.loads(res2.stdout)
    assert payload2["status"] == "paused"
    assert payload2["step"] == 0
    assert review_called == []


def test_flow_resume_mark_step_done_mid_and_final_and_conflicts(tmp_path, isolated_config, monkeypatch):
    db = sq.db_path()
    sq.init_db(db)
    store.create_template(
        name="Two Step",
        label="two_step",
        steps=[{"kind": "review"}, {"kind": "sync"}],
    )
    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda ref, **kw: ("wt-1", {"worktree": str(tmp_path), "repo": "r"}, None))
    monkeypatch.setattr(cli_flow, "_tag_flow_run", lambda key, fid: None)
    synced: list[str] = []
    monkeypatch.setattr(cli_flow, "_run_sync_step", lambda key, cfg, jo: (synced.append(key), {"status": "synced"})[1])

    runner = CliRunner()
    # Flag conflicts
    assert runner.invoke(cli_flow.flow_app, ["run", "two_step", "wt-1", "--mark-step-done"]).exit_code == 2
    assert runner.invoke(cli_flow.flow_app, ["run", "--resume", "1", "--mark-step-done", "--from-step", "0"]).exit_code == 2
    assert runner.invoke(cli_flow.flow_app, ["run", "--resume", "1", "--mark-step-done", "--fresh-retry"]).exit_code == 2
    assert runner.invoke(cli_flow.flow_app, ["run", "--resume", "1", "--mark-step-done", "--prompt", "hi"]).exit_code == 2

    # Mid-flow paused at step 0 -> marks step 0 ok and runs step 1
    f1 = store.create_flow(template_label="two_step", worktree_ref="wt-1", repo_snapshot={"repo": "r"})
    store.update_flow(
        f1["id"],
        status="paused",
        current_step=0,
        step_results=[{"kind": "review", "status": "paused", "detail": "terminal"}],
    )
    res_mid = runner.invoke(cli_flow.flow_app, ["run", "--resume", str(f1["id"]), "--mark-step-done", "--json"])
    assert res_mid.exit_code == 0, res_mid.output
    assert synced == ["wt-1"]
    f1_after = store.get_flow(f1["id"], include_deleted_worktrees=True)
    assert f1_after["status"] == "done"
    assert f1_after["step_results"][0]["status"] == "ok"
    assert f1_after["step_results"][1]["status"] == "ok"

    # Final step paused -> marks step 1 ok and finishes flow done
    synced.clear()
    f2 = store.create_flow(template_label="two_step", worktree_ref="wt-1", repo_snapshot={"repo": "r"})
    store.update_flow(
        f2["id"],
        status="paused",
        current_step=1,
        step_results=[
            {"kind": "review", "status": "ok", "detail": ""},
            {"kind": "sync", "status": "paused", "detail": "terminal"},
        ],
    )
    res_final = runner.invoke(cli_flow.flow_app, ["run", "--resume", str(f2["id"]), "--mark-step-done", "--json"])
    assert res_final.exit_code == 0, res_final.output
    assert synced == []
    f2_after = store.get_flow(f2["id"], include_deleted_worktrees=True)
    assert f2_after["status"] == "done"
    assert f2_after["step_results"][1]["status"] == "ok"

    # Reject --mark-step-done on a non-paused (done) flow
    res_done = runner.invoke(cli_flow.flow_app, ["run", "--resume", str(f2["id"]), "--mark-step-done", "--json"])
    assert res_done.exit_code == 2


def test_run_harness_inline_when_inside_terminal_wrap(tmp_path, isolated_config, monkeypatch):
    monkeypatch.setenv(ft.TERMINAL_WRAP_ENV, "1")
    spawn_called = False
    inline_ran: list[list[str]] = []

    def _boom_spawn(*a, **kw):
        nonlocal spawn_called
        spawn_called = True
        raise AssertionError("should not spawn a nested terminal")

    class _FakeCompleted:
        returncode = 0

    monkeypatch.setattr(cli_harness, "spawn_in_terminal", _boom_spawn)
    monkeypatch.setattr(subprocess, "run", lambda argv, **kw: (inline_ran.append(list(argv)), _FakeCompleted())[1])
    monkeypatch.setattr(cli_harness, "record_preview_run", lambda *a, **kw: None)
    monkeypatch.setattr(cli_harness, "_print_result", lambda *a, **kw: None)

    cli_harness._run_harness(
        "omp",
        "plan prompt",
        str(tmp_path),
        str(tmp_path),
        False,
        False,
        {"command": "start", "key": "wt-inline", "branch": "b"},
        False,
        run_key="wt-inline",
        terminal=True,
    )
    assert not spawn_called
    assert len(inline_ran) == 1
    assert store.active_harness("wt-inline") is None


def test_reconcile_stale_flows_preserves_live_terminal_wrapper(isolated_config, monkeypatch):
    db = sq.db_path()
    sq.init_db(db)
    flow = store.create_flow(template_label="t", worktree_ref="k", repo_snapshot={"repo": "r"})
    store.update_flow(flow["id"], status="running")
    parent_rid = sq.insert_run(
        db,
        "flow",
        ["run", "t", "k"],
        None,
        state="running",
        metadata={"origin": "web-run", "web_run_id": "db-999"},
        flow_id=flow["id"],
    )
    child_rid = sq.insert_run(
        db,
        "start",
        ["k"],
        None,
        state="running",
        metadata={"origin": "flow-step", "flow_id": flow["id"], "terminal_wrapper_pid": os.getpid()},
        flow_id=flow["id"],
        parent_run_id=parent_rid,
        step_index=0,
    )
    reconciled = sq.reconcile_stale_flows(db, active_web_ids=set())
    assert flow["id"] not in reconciled
    assert store.get_flow(flow["id"], include_deleted_worktrees=True)["status"] == "running"
    assert sq.get_run(db, parent_rid, include_deleted_worktrees=True)["state"] == "running"
    assert sq.get_run(db, child_rid, include_deleted_worktrees=True)["state"] == "running"


def test_pipeline_coordinator_pauses_on_paused_flow_exit_2(isolated_config, tmp_path):
    db = sq.db_path()
    sq.init_db(db)
    flow = store.create_flow(template_label="t", worktree_ref="k", repo_snapshot={"repo": "r"})
    store.update_flow(flow["id"], status="paused", current_step=0)
    p = store.create_pipeline(
        name="interactive-pipe",
        spec={"name": "interactive-pipe", "waves": [{"wave_index": 0, "name": "w1"}]},
        waves=[{"wave_index": 0, "name": "w1"}],
        items=[
            {
                "item_id": "i1",
                "wave_index": 0,
                "kind": "flow",
                "ref": "k",
                "canonical_target": "t:k",
                "repo_key": "r",
                "spec_json": json.dumps({"template": "t", "ref": "k"}),
            }
        ],
        edges=[],
    )

    class _DoneProc:
        pid = 12345

        def __init__(self, out_path: Path):
            out_path.write_text(json.dumps({"flow": flow["id"], "status": "paused"}), encoding="utf-8")
            self._stdout_path = out_path
            self._stderr_path = None

        def poll(self):
            return 2

    def _spawner(item, cmd, env, log_fh):
        return _DoneProc(tmp_path / "item_out.json")

    status = pe.run_coordinator(p["id"], spawner=_spawner, poll_interval=0.0)
    assert status == "paused"
    updated = store.get_pipeline(p["id"])
    assert updated["items"][0]["status"] == "paused"


def test_run_via_tmux_exports_env_and_reattaches_existing_session(tmp_path, isolated_config, monkeypatch):
    calls: list[list[str]] = []

    def _fake_run(argv, **kwargs):
        calls.append(list(argv))
        class _Res:
            returncode = 0
        # First call is has-session: report session does NOT exist for case 1,
        # and DOES exist for case 2.
        if argv[:2] == ["tmux", "has-session"]:
            r = _Res()
            r.returncode = has_rc[0]
            return r
        return _Res()

    class _FakeAttach:
        def wait(self):
            return 0

    monkeypatch.setattr(subprocess, "run", _fake_run)
    monkeypatch.setattr(subprocess, "Popen", lambda argv, **kw: (calls.append(list(argv)), _FakeAttach())[1])

    # Case 1: new session -> exports env vars inside inner shell and uses deterministic .rc file
    has_rc = [1]
    s1 = tmp_path / "sent-1.json"
    env = {
        "WORKAGENT_IN_TERMINAL_WRAP": "1",
        "WORKAGENT_FLOW_ID": "42",
        "WORKAGENT_STEP_INDEX": "1",
        "WORKAGENT_STEP_RUN_ID": "99",
        "WORKAGENT_CONFIG_DIR": str(isolated_config),
    }
    ft._run_via_tmux(
        session_name="wa-flow-42-step-1",
        inner_argv=["echo", "hi"],
        child_env=env,
        sentinel=s1,
        base_state={"state": "running"},
        run_id=0,
    )
    new_sess = [c for c in calls if c[:2] == ["tmux", "new-session"]]
    assert len(new_sess) == 1
    inner_shell = new_sess[0][-1]
    assert "export WORKAGENT_IN_TERMINAL_WRAP=1;" in inner_shell
    assert "export WORKAGENT_FLOW_ID=42;" in inner_shell
    assert str(s1.parent / "wa-flow-42-step-1.rc") in inner_shell

    # Case 2: existing session -> skips new-session and attaches directly
    calls.clear()
    has_rc[0] = 0
    ft._run_via_tmux(
        session_name="wa-flow-42-step-1",
        inner_argv=["echo", "hi"],
        child_env=env,
        sentinel=s1,
        base_state={"state": "running"},
        run_id=0,
    )
    assert not any(c[:2] == ["tmux", "new-session"] for c in calls)
    assert any(c[:2] == ["tmux", "attach-session"] for c in calls)


def test_run_harness_inline_uses_bash_lc_without_watch_shim(tmp_path, isolated_config, monkeypatch):
    monkeypatch.setenv(ft.TERMINAL_WRAP_ENV, "1")
    inline_ran: list[list[str]] = []

    class _FakeCompleted:
        returncode = 0

    monkeypatch.setattr(cli_harness, "spawn_in_terminal", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("nested spawn")))
    monkeypatch.setattr(subprocess, "run", lambda argv, **kw: (inline_ran.append(list(argv)), _FakeCompleted())[1])
    monkeypatch.setattr(cli_harness, "record_preview_run", lambda *a, **kw: None)
    monkeypatch.setattr(cli_harness, "_print_result", lambda *a, **kw: None)

    cli_harness._run_harness(
        "omp",
        "plan prompt",
        str(tmp_path),
        str(tmp_path),
        False,
        False,
        {"command": "start", "key": "wt-bashlc", "branch": "b"},
        False,
        run_key="wt-bashlc",
        terminal=True,
    )
    assert len(inline_ran) == 1
    assert inline_ran[0][:2] == ["bash", "-lc"]


def test_terminal_wrap_cmd_preserves_inner_double_dash(tmp_path, monkeypatch):
    captured: list[list[str]] = []

    def _fake_wrap(**kwargs):
        captured.append(kwargs["inner_argv"])
        return 0

    monkeypatch.setattr(ft, "run_terminal_wrap", _fake_wrap)
    runner = CliRunner()
    res = runner.invoke(
        cli_harness.app,
        [
            "_terminal-wrap",
            "--flow-id", "1",
            "--step", "0",
            "--sentinel", str(tmp_path / "s.json"),
            "--",
            "git", "checkout", "--", "README.md",
        ],
    )
    assert res.exit_code == 0, res.output
    assert captured == [["git", "checkout", "--", "README.md"]]


def test_backfill_runs_after_adopt_start_key_parent_and_fallback(tmp_path, isolated_config, monkeypatch):
    from workagent import cli_flow_util as futil

    db = sq.db_path()
    sq.init_db(db)
    store.create_template(
        name="Start Only",
        label="start_only",
        steps=[{"kind": "start", "config": {"terminal": True, "auto_continue": True}}],
    )

    events: list[tuple[str, str]] = []

    def _fake_adopt(_resolve, ref, key):
        events.append(("adopt", key))
        return ("adopted-key", {"worktree": str(tmp_path), "repo": "r"})

    def _fake_backfill(fid, key, ref):
        events.append(("backfill", key))

    monkeypatch.setattr(futil, "adopt_skipped_start_key", _fake_adopt)
    monkeypatch.setattr(futil, "backfill_terminal_transcripts", _fake_backfill)
    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda ref, **kw: ("", {}, None))
    monkeypatch.setattr(cli_flow, "_tag_flow_run", lambda key, fid: None)

    sentinel_ok = tmp_path / "s_ok.json"
    ft.write_sentinel(sentinel_ok, {"state": "ok", "continue": True, "exit_code": 0})
    monkeypatch.setattr(
        cli_flow,
        "_run_start_step",
        lambda ref, key, cfg, jo: {
            "preview": True,
            "terminal_wrapped": True,
            "sentinel_path": str(sentinel_ok),
            "terminal_pid": 111,
            "command": "workagent start ref-1 --terminal",
        },
    )

    runner = CliRunner()
    res = runner.invoke(cli_flow.flow_app, ["run", "start_only", "ref-1", "--json"])
    assert res.exit_code == 0, res.output
    assert ("adopt", "") in events
    assert ("backfill", "adopted-key") in events
    assert events.index(("adopt", "")) < events.index(("backfill", "adopted-key"))

    # Now verify _fallback_continue_flow also adopts before backfilling
    events.clear()
    flow = store.create_flow(template_label="start_only", worktree_ref="", repo_snapshot={})
    ft._fallback_continue_flow(flow["id"], 0, 0, "", "ref-1", 1)
    assert events == [("adopt", ""), ("backfill", "adopted-key")]
