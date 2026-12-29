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


def test_flow_notify_auto_mints_only_on_failure_and_persists(isolated_config, monkeypatch):
    from workagent import store

    events = []
    monkeypatch.delenv("WORKAGENT_PIPELINE_ID", raising=False)
    monkeypatch.setenv("WORKAGENT_AUTO_ORCHESTRATOR_HARNESS", "omp")
    monkeypatch.setattr(
        "workagent.notify_service.dispatch_notification_async",
        lambda **kw: events.append(kw) or {"id": 1, "status": "pending"},
    )
    monkeypatch.setattr(
        "workagent.notify_service.mint_orchestrator_uri",
        lambda harness, *, scope: f"omp://session/auto-{scope}",
    )

    flow = store.create_flow(template_label="tpl", worktree_ref="", repo_snapshot={"repo": "o/r"})
    fid = flow["id"]

    # Does not mint on done
    assert cfr._maybe_emit_flow_notification(fid, event="done") is None
    assert events == []

    # Mints lazily on failure and persists into repo_snapshot
    res = cfr._maybe_emit_flow_notification(fid, event="failed", error="boom")
    assert res is not None
    assert len(events) == 1
    assert events[0]["uri"] == f"omp://session/auto-flow-{fid}"
    updated = store.get_flow(fid, include_deleted_worktrees=True)
    assert updated["repo_snapshot"]["notify_orchestrator_uri"] == f"omp://session/auto-flow-{fid}"

    # Subsequent event reuses persisted URI without re-minting
    monkeypatch.setattr(
        "workagent.notify_service.mint_orchestrator_uri",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("should reuse persisted URI")),
    )
    res2 = cfr._maybe_emit_flow_notification(fid, event="done")
    assert res2 is not None
    assert events[-1]["uri"] == f"omp://session/auto-flow-{fid}"


def test_flow_notify_threads_repo_and_worktree_context_to_mint(isolated_config, monkeypatch, tmp_path):
    from workagent import store

    repo_dir = tmp_path / "repo-a"
    wt_dir = tmp_path / "wt-a"
    repo_dir.mkdir()
    wt_dir.mkdir()
    monkeypatch.setattr(store, "load_repos", lambda: {"repo-a": {"path": str(repo_dir), "tool": "gh"}})
    monkeypatch.setattr(
        store,
        "load_links",
        lambda include_inactive=False, include_deleted=False: {
            "github:o/r#5": {"repo": "repo-a", "branch": "feat/5", "worktree": str(wt_dir)}
        },
    )

    seen_mint: list[dict] = []
    monkeypatch.delenv("WORKAGENT_PIPELINE_ID", raising=False)
    monkeypatch.setenv("WORKAGENT_AUTO_ORCHESTRATOR_HARNESS", "gmd")
    monkeypatch.setattr(
        "workagent.notify_service.dispatch_notification_async",
        lambda **kw: {"id": 1, "status": "pending"},
    )
    monkeypatch.setattr(
        "workagent.notify_service.mint_orchestrator_uri",
        lambda harness, *, scope, repo_entries=None, workspace="": (
            seen_mint.append({
                "harness": harness,
                "scope": scope,
                "repo_entries": repo_entries,
                "workspace": workspace,
            })
            or "gmd://chat/https://gemini.google.com/app/ctx-flow"
        ),
    )

    flow = store.create_flow(
        template_label="tpl",
        worktree_ref="github:o/r#5",
        repo_snapshot={"repo": "repo-a"},
    )
    res = cfr._maybe_emit_flow_notification(flow["id"], event="failed", error="boom")
    assert res is not None
    assert seen_mint == [{
        "harness": "gmd",
        "scope": f"flow-{flow['id']}",
        "repo_entries": [("repo-a", str(repo_dir))],
        "workspace": str(wt_dir),
    }]


def test_cli_harness_gmd_propagates_parent_run_id_and_updates_orch_uri(isolated_config, monkeypatch, tmp_path):
    from workagent import cli_harness as ch, store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    outer_run_id = sq.insert_run(db, "orchestrate", [], None, harness_name="gmd", state="running")
    session_file = tmp_path / "gmd-orch.jsonl"
    session_file.write_text("", encoding="utf-8")
    chat_url = "https://gemini.google.com/app/gmd-live-1"
    seen: dict[str, str | None] = {}

    monkeypatch.setenv("WORKAGENT_RUN_ID", str(outer_run_id))
    monkeypatch.delenv("WORKAGENT_ORCHESTRATOR_URI", raising=False)

    class FakeGmd:
        name = "gmd"

        def session_file_flag(self, path, metadata=None):
            return []

        def command_argv(self, prompt, no_tty, extra=None, model=None, effort=None):
            return ["gmd", "ask", prompt]

        def need_judgment(self):
            return False

        def extract_last_assistant_text(self, path, max_chars=None):
            return "JOB_DONE"

    def fake_launch(harness_name, prompt, *args, on_conversation_id=None, **kwargs):
        seen["prompt"] = prompt
        seen["parent"] = os.environ.get("WORKAGENT_PARENT_RUN_ID")
        assert on_conversation_id is not None
        on_conversation_id(chat_url)
        seen["live_orch_uri"] = os.environ.get("WORKAGENT_ORCHESTRATOR_URI")
        return 0

    monkeypatch.setattr("workagent.cli_harness._rescope_session_path", lambda p, *a, **k: p)
    monkeypatch.setattr(
        "workagent.cli_validate.validate_headless",
        lambda **kw: (kw["run_once"](kw["prompt"]), {"verdict": "JOB_DONE", "attempts": 1, "exit_code": 0, "output": "JOB_DONE", "runs": []})[1],
    )
    monkeypatch.setattr("workagent.backend.get_harness", lambda name: FakeGmd())
    monkeypatch.setattr("workagent.backend.launch", fake_launch)
    monkeypatch.setattr("workagent.store_sqlite.newest_transcript", lambda d: None)
    monkeypatch.setattr("workagent.env.ensure_env_file", lambda p=None: None)
    monkeypatch.setattr("workagent.prompts.ensure_prompt_context", lambda p, **kw: p)

    result = {
        "command": "orchestrate",
        "propagate_parent_run_id": True,
        "harness": "gmd",
        "session_file": str(session_file),
        "worktree": str(tmp_path),
    }

    with patch("workagent.cli_harness._print_result"):
        ch._run_harness(
            "gmd",
            "Coordinate wave",
            str(tmp_path),
            str(tmp_path),
            True,
            True,
            result,
            True,
            run_key="orch-gmd-key",
            session_file=str(session_file),
            run_mode="headless",
        )

    assert seen["parent"] is not None
    assert f"WORKAGENT_PARENT_RUN_ID={seen['parent']}" in (seen["prompt"] or "")
    assert seen["live_orch_uri"] == f"gmd://chat/{chat_url}"
    assert "WORKAGENT_ORCHESTRATOR_URI" not in os.environ
    outer_row = sq.get_run(db, outer_run_id, include_deleted_worktrees=True)
    assert outer_row["metadata"]["chat_url"] == chat_url


def test_orchestrate_continue_run_carries_chat_url_and_pipeline_reads_run_id(isolated_config, monkeypatch, tmp_path):
    from workagent import cli_orchestrate, cli_pipeline, store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    chat_url = "https://gemini.google.com/app/cont-77"
    prev_sf = tmp_path / "prev.jsonl"
    prev_sf.write_text('{"type":"start","chat_url":"' + chat_url + '"}\n', encoding="utf-8")
    prev_rid = sq.insert_run(
        db, "orchestrate", [], None, harness_name="gmd", file_path=str(prev_sf), metadata={}, state="finished"
    )

    from workagent.orchestrator_uri import resolve_orchestrator_uri_from_run
    assert resolve_orchestrator_uri_from_run(prev_rid) == f"gmd://chat/{chat_url}"

    captured: dict = {}

    def _fake_run_harness(hname, body, wt, fb, no_tty, launch, run_result, *a, **k):
        captured["run_result"] = run_result

    monkeypatch.setattr(cli_orchestrate, "_run_harness", _fake_run_harness)
    cli_orchestrate.orchestrate(
        repo=None,
        prompt="continue",
        harness="gmd",
        launch=True,
        terminal=False,
        run_mode="headless",
        model=None,
        effort=None,
        extra_prompt=None,
        env_file=None,
        session_file=None,
        dry_run=False,
        continue_run=prev_rid,
        yes=True,
        json_output=True,
    )
    assert captured["run_result"]["session_metadata"]["chat_url"] == chat_url

    monkeypatch.delenv("WORKAGENT_PARENT_RUN_ID", raising=False)
    monkeypatch.setenv("WORKAGENT_RUN_ID", "456")
    assert cli_pipeline._read_parent_run_id() == 456


def test_cli_harness_gmd_quotes_orchestrator_uri_in_prompt(isolated_config, monkeypatch, tmp_path):
    from workagent import cli_harness as ch

    chat_url = "https://gemini.google.com/app/abc?x=1&y=2"
    session_file = tmp_path / "gmd-orch-q.jsonl"
    session_file.write_text("", encoding="utf-8")
    seen: dict[str, str] = {}
    monkeypatch.setenv("WORKAGENT_RUN_ID", "99")

    class FakeGmd:
        name = "gmd"

        def session_file_flag(self, path, metadata=None):
            return []

        def command_argv(self, prompt, no_tty, extra=None, model=None, effort=None):
            return ["gmd", "ask", prompt]

        def need_judgment(self):
            return False

        def extract_last_assistant_text(self, path, max_chars=None):
            return "JOB_DONE"

    def fake_launch(harness_name, prompt, *args, **kwargs):
        seen["prompt"] = prompt
        return 0

    monkeypatch.setattr("workagent.cli_harness._rescope_session_path", lambda p, *a, **k: p)
    monkeypatch.setattr(
        "workagent.cli_validate.validate_headless",
        lambda **kw: (kw["run_once"](kw["prompt"]), {"verdict": "JOB_DONE", "attempts": 1, "exit_code": 0, "output": "JOB_DONE", "runs": []})[1],
    )
    monkeypatch.setattr("workagent.backend.get_harness", lambda name: FakeGmd())
    monkeypatch.setattr("workagent.backend.launch", fake_launch)
    monkeypatch.setattr("workagent.store_sqlite.newest_transcript", lambda d: None)
    monkeypatch.setattr("workagent.env.ensure_env_file", lambda p=None: None)
    monkeypatch.setattr("workagent.prompts.ensure_prompt_context", lambda p, **kw: p)

    result = {
        "command": "orchestrate",
        "propagate_parent_run_id": True,
        "harness": "gmd",
        "session_file": str(session_file),
        "session_metadata": {"chat_url": chat_url},
        "worktree": str(tmp_path),
    }

    with patch("workagent.cli_harness._print_result"):
        ch._run_harness(
            "gmd",
            "Coordinate wave",
            str(tmp_path),
            str(tmp_path),
            True,
            True,
            result,
            True,
            run_key="orch-gmd-quote",
            session_file=str(session_file),
            run_mode="headless",
        )

    assert f"export WORKAGENT_ORCHESTRATOR_URI='gmd://chat/{chat_url}'" in seen["prompt"]


def _setup_standalone_flow(monkeypatch, *, step_fn):
    import workagent.cli  # noqa: F401
    import workagent.cli_flow as cli_mod
    from workagent import store, store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    store.record_link(
        "wt-388",
        {"branch": "wt-388", "worktree": str(db.parent / "wt-388"), "repo": "r388"},
    )
    tpl = {"label": "t388", "name": "T388", "steps": [{"kind": "sync", "config": {}}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.get_action", lambda l: {"label": l})
    monkeypatch.setattr("workagent.store.load_links", lambda **k: {})
    monkeypatch.setattr("workagent.store.load_repos", lambda: {})
    monkeypatch.delenv("WORKAGENT_PIPELINE_ID", raising=False)
    monkeypatch.delenv("WORKAGENT_RUN_ID", raising=False)
    monkeypatch.delenv("WORKAGENT_PARENT_RUN_ID", raising=False)
    monkeypatch.setattr(cli_mod, "_resolve_ref", lambda ref: ("wt-388", {}, None))
    monkeypatch.setattr(cli_mod, "_run_sync_step", step_fn)
    return cli_mod, db


def test_standalone_flow_exit_2_harness_error_notifies_failed(isolated_config, monkeypatch):
    from typer.testing import CliRunner
    from workagent import store, store_sqlite as sq
    from workagent.errors import HarnessError

    events = []
    monkeypatch.setattr(
        "workagent.notify_service.dispatch_notification_async",
        lambda **kw: events.append(kw) or {"id": 1, "status": "pending"},
    )

    def _fail_exit2(*a, **k):
        raise HarnessError("needs user action", exit_code=2)

    cli_mod, db = _setup_standalone_flow(monkeypatch, step_fn=_fail_exit2)
    res = CliRunner().invoke(
        cli_mod.app,
        ["flow", "run", "t388", "wt-388", "--notify-orchestrator", "omp://session/orch-388"],
    )
    assert res.exit_code == 2

    flows = store.list_flows(include_deleted_worktrees=True)
    assert len(flows) == 1
    assert flows[0]["status"] == "failed"

    runs = sq.list_runs(db, limit=10, include_deleted_worktrees=True)
    assert [r for r in runs if r["command"] == "flow"] == []
    step_runs = [r for r in runs if r["flow_id"] == flows[0]["id"]]
    assert len(step_runs) == 1
    assert step_runs[0]["state"] == "failed"
    assert step_runs[0]["exit_code"] == 2

    assert len(events) == 1
    assert events[0]["event"] == "failed"
    assert events[0]["flow_id"] == flows[0]["id"]


def test_standalone_flow_exit_2_typer_exit_notifies_failed(isolated_config, monkeypatch):
    import typer
    from typer.testing import CliRunner
    from workagent import store, store_sqlite as sq

    events = []
    monkeypatch.setattr(
        "workagent.notify_service.dispatch_notification_async",
        lambda **kw: events.append(kw) or {"id": 1, "status": "pending"},
    )

    def _exit2(*a, **k):
        raise typer.Exit(2)

    cli_mod, db = _setup_standalone_flow(monkeypatch, step_fn=_exit2)
    res = CliRunner().invoke(
        cli_mod.app,
        ["flow", "run", "t388", "wt-388", "--notify-orchestrator", "omp://session/orch-388"],
    )
    assert res.exit_code == 2

    flows = store.list_flows(include_deleted_worktrees=True)
    assert len(flows) == 1
    assert flows[0]["status"] == "failed"

    runs = sq.list_runs(db, limit=10, include_deleted_worktrees=True)
    assert [r for r in runs if r["command"] == "flow"] == []
    step_runs = [r for r in runs if r["flow_id"] == flows[0]["id"]]
    assert len(step_runs) == 1
    assert step_runs[0]["state"] == "failed"
    assert step_runs[0]["exit_code"] == 2

    assert len(events) == 1
    assert events[0]["event"] == "failed"
    assert events[0]["flow_id"] == flows[0]["id"]


def test_standalone_flow_paused_exit_2_does_not_notify_failed(isolated_config, monkeypatch):
    from typer.testing import CliRunner
    from workagent import store, store_sqlite as sq

    events = []
    monkeypatch.setattr(
        "workagent.notify_service.dispatch_notification_async",
        lambda **kw: events.append(kw) or {"id": 1, "status": "pending"},
    )

    def _pause_step(*a, **k):
        return {"preview": True, "command": "agy --dangerously-skip-permissions", "exit_code": 2}

    cli_mod, db = _setup_standalone_flow(monkeypatch, step_fn=_pause_step)
    res = CliRunner().invoke(
        cli_mod.app,
        ["flow", "run", "t388", "wt-388", "--notify-orchestrator", "omp://session/orch-388"],
    )
    assert res.exit_code == 2

    flows = store.list_flows(include_deleted_worktrees=True)
    assert len(flows) == 1
    assert flows[0]["status"] == "paused"

    runs = sq.list_runs(db, limit=10, include_deleted_worktrees=True)
    assert [r for r in runs if r["command"] == "flow"] == []
    step_runs = [r for r in runs if r["flow_id"] == flows[0]["id"]]
    assert len(step_runs) == 1
    assert step_runs[0]["state"] == "finished"
    assert step_runs[0]["exit_code"] == 2

    assert events == []


def test_standalone_flow_exit_2_system_exit_notifies_failed(isolated_config, monkeypatch):
    from typer.testing import CliRunner
    from workagent import store, store_sqlite as sq

    events = []
    monkeypatch.setattr(
        "workagent.notify_service.dispatch_notification_async",
        lambda **kw: events.append(kw) or {"id": 1, "status": "pending"},
    )

    def _sys_exit2(*a, **k):
        raise SystemExit(2)

    cli_mod, db = _setup_standalone_flow(monkeypatch, step_fn=_sys_exit2)
    res = CliRunner().invoke(
        cli_mod.app,
        ["flow", "run", "t388", "wt-388", "--notify-orchestrator", "omp://session/orch-388"],
    )
    assert res.exit_code == 2

    flows = store.list_flows(include_deleted_worktrees=True)
    assert len(flows) == 1
    assert flows[0]["status"] == "failed"

    runs = sq.list_runs(db, limit=10, include_deleted_worktrees=True)
    assert [r for r in runs if r["command"] == "flow"] == []
    step_runs = [r for r in runs if r["flow_id"] == flows[0]["id"]]
    assert len(step_runs) == 1
    assert step_runs[0]["state"] == "failed"
    assert step_runs[0]["exit_code"] == 2

    assert len(events) == 1
    assert events[0]["event"] == "failed"
    assert events[0]["flow_id"] == flows[0]["id"]


def test_standalone_flow_exit_2_outer_harness_error_notifies_failed(isolated_config, monkeypatch):
    from typer.testing import CliRunner
    from workagent import store, store_sqlite as sq
    from workagent.errors import HarnessError

    events = []
    monkeypatch.setattr(
        "workagent.notify_service.dispatch_notification_async",
        lambda **kw: events.append(kw) or {"id": 1, "status": "pending"},
    )

    step_done = False

    def _ok_step(*a, **k):
        nonlocal step_done
        step_done = True
        return {"status": "ok"}

    cli_mod, db = _setup_standalone_flow(monkeypatch, step_fn=_ok_step)
    tpl_with_post = {
        "label": "t388",
        "name": "T388",
        "steps": [{"kind": "sync", "config": {}}],
        "post_execution": "echo post",
    }
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl_with_post)

    def _post_load_links(**k):
        if step_done:
            raise HarnessError("post check needs user action", exit_code=2)
        return {}

    monkeypatch.setattr("workagent.store.load_links", _post_load_links)

    res = CliRunner().invoke(
        cli_mod.app,
        ["flow", "run", "t388", "wt-388", "--notify-orchestrator", "omp://session/orch-388"],
    )
    assert res.exit_code == 2

    flows = store.list_flows(include_deleted_worktrees=True)
    assert len(flows) == 1
    assert flows[0]["status"] == "failed"

    runs = sq.list_runs(db, limit=10, include_deleted_worktrees=True)
    assert [r for r in runs if r["command"] == "flow"] == []
    step_runs = [r for r in runs if r["flow_id"] == flows[0]["id"]]
    assert len(step_runs) == 1
    assert step_runs[0]["state"] == "finished"

    assert len(events) == 1
    assert events[0]["event"] == "failed"
    assert events[0]["flow_id"] == flows[0]["id"]
    assert "post check needs user action" in events[0]["message"]


def test_standalone_flow_gmd_notification_delivers_full_identity_pr_url_and_error(isolated_config, monkeypatch):
    import subprocess
    from workagent import store, store_sqlite as sq
    from workagent.notify_service import deliver_notification

    monkeypatch.delenv("WORKAGENT_PIPELINE_ID", raising=False)
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")

    db = sq.db_path()
    sq.init_db(db)
    store.record_link(
        "github:ynsr/workagent#392",
        {
            "repo": "workagent",
            "branch": "392--fix",
            "worktree": str(db.parent / "wt-392"),
            "pr_url": "https://github.com/ynsr/workagent/pull/393",
        },
    )
    flow = store.create_flow(
        template_label="issue_start_review_fix",
        worktree_ref="github:ynsr/workagent#392",
        repo_snapshot={"repo": "workagent"},
    )
    fid = flow["id"]
    store.update_flow(
        fid,
        status="failed",
        current_step=1,
        step_results=[
            {"kind": "start", "status": "ok", "detail": "", "run_id": 10},
            {"kind": "review", "status": "failed", "detail": "harness exited 2", "run_id": 11},
        ],
    )

    captured: list[tuple[list[str], str | None]] = []

    def fake_runner(argv, **kwargs):
        captured.append((list(argv), kwargs.get("input")))
        return subprocess.CompletedProcess(argv, returncode=0, stdout='{"ok":true}', stderr="")

    # Deliver failure notification synchronously via fake runner
    dispatched: list[dict] = []
    monkeypatch.setattr(
        "workagent.notify_service.dispatch_notification_async",
        lambda **kw: (
            dispatched.append(kw)
            or deliver_notification(
                store.create_notification(
                    source=kw["source"],
                    event=kw["event"],
                    uri=kw["uri"],
                    harness="gmd",
                    flow_id=kw.get("flow_id"),
                    run_id=kw.get("run_id"),
                    payload={"message": kw["message"], **(kw.get("metadata") or {})},
                )["id"],
                kw["message"],
                metadata=kw.get("metadata"),
                runner=fake_runner,
            )
        ),
    )

    res_fail = cfr._maybe_emit_flow_notification(
        fid,
        event="failed",
        notify_uri="gmd://chat/https://gemini.google.com/app/orch-392",
        error="review step failed: exit 2",
        run_id=55,
        exit_code=2,
    )
    assert res_fail is not None and res_fail["status"] == "sent"
    assert len(captured) == 1
    fail_argv, fail_stdin = captured[0]
    assert fail_argv[-1] == "-"
    assert "--status=failed" in fail_argv
    assert f"--task-id=flow-{fid}" in fail_argv
    assert any(a.startswith("--summary=") and "github:ynsr/workagent#392" in a and "review step failed: exit 2" in a for a in fail_argv)
    assert "--url=https://github.com/ynsr/workagent/pull/393" in fail_argv
    assert fail_stdin is not None
    assert f"flow #{fid}" in fail_stdin
    assert "github:ynsr/workagent#392" in fail_stdin
    assert "review (step 1)" in fail_stdin
    assert "run #55" in fail_stdin
    assert "exit_code=2" in fail_stdin
    assert "review step failed: exit 2" in fail_stdin

    # Done notification includes PR URL via pr_cache fallback when link has no pr_url
    store.record_link(
        "github:ynsr/workagent#394",
        {
            "repo": "workagent",
            "branch": "394--done",
            "worktree": str(db.parent / "wt-394"),
            "pr_url": "",
        },
    )
    saved_link = store.load_links(include_deleted=True)["github:ynsr/workagent#394"]
    sq.upsert_pr_cache_entry(
        db,
        store.pr_cache_key(saved_link["repo"], "394--done"),
        lambda cur: {"pr": {"url": "https://github.com/ynsr/workagent/pull/395", "state": "OPEN"}},
    )
    flow_done = store.create_flow(
        template_label="issue_start_review_fix",
        worktree_ref="github:ynsr/workagent#394",
        repo_snapshot={"repo": "workagent"},
    )
    store.update_flow(
        flow_done["id"],
        status="done",
        current_step=2,
        step_results=[
            {"kind": "start", "status": "ok", "detail": "", "run_id": 20},
            {"kind": "review", "status": "ok", "detail": "", "run_id": 21},
        ],
    )
    res_done = cfr._maybe_emit_flow_notification(
        flow_done["id"],
        event="done",
        notify_uri="gmd://chat/https://gemini.google.com/app/orch-392",
        run_id=66,
        exit_code=0,
    )
    assert res_done is not None and res_done["status"] == "sent"
    assert len(captured) == 2
    done_argv, done_stdin = captured[1]
    assert done_argv[-1] == "-"
    assert "--status=done" in done_argv
    assert f"--task-id=flow-{flow_done['id']}" in done_argv
    assert "--url=https://github.com/ynsr/workagent/pull/395" in done_argv
    assert done_stdin is not None
    assert "https://github.com/ynsr/workagent/pull/395" in done_stdin
    assert "github:ynsr/workagent#394" in done_stdin
    assert "run #66" in done_stdin


def test_resolve_flow_pr_url_includes_inactive_worktree_and_failed_step_uses_entry_index(isolated_config):
    from workagent import store, store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    store.record_link(
        "github:ynsr/workagent#399",
        {
            "repo": "workagent",
            "branch": "399--inactive",
            "worktree": str(db.parent / "wt-399"),
            "pr_url": "https://github.com/ynsr/workagent/pull/399",
        },
    )
    store.set_worktree_active("github:ynsr/workagent#399", False)

    flow_row = {
        "worktree_ref": "github:ynsr/workagent#399",
        "repo_snapshot": {"repo": "workagent"},
        "current_step": 3,
        "step_results": [
            {"kind": "start", "status": "ok"},
            {"kind": "review", "status": "failed"},
            {"kind": "cleanup", "status": "skipped"},
        ],
    }
    assert cfr._resolve_flow_pr_url(flow_row) == "https://github.com/ynsr/workagent/pull/399"
    assert cfr._resolve_flow_step_label(flow_row, event="failed") == "review (step 1)"

    summary = cfr._build_flow_notify_summary(
        flow_id=7,
        event="failed",
        worktree_ref="github:ynsr/workagent#399",
        step="review (step 1)",
        exit_code=1,
        error="  \n  first   line\nsecond line",
    )
    assert summary == "flow #7 (github:ynsr/workagent#399) [review (step 1)] failed (exit 1): first line"


def test_flow_notify_discovers_prior_notification_and_recent_orchestrate_uri(isolated_config, monkeypatch):
    from workagent import store, store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    events: list[dict] = []
    monkeypatch.delenv("WORKAGENT_PIPELINE_ID", raising=False)
    monkeypatch.setenv("WORKAGENT_AUTO_ORCHESTRATOR_HARNESS", "gmd")
    monkeypatch.setattr(
        "workagent.notify_service.dispatch_notification_async",
        lambda **kw: events.append(kw) or {"id": 99, "status": "pending"},
    )
    monkeypatch.setattr(
        "workagent.notify_service.mint_orchestrator_uri",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not mint when existing URI is discoverable")),
    )

    # Flow 1: no notify_orchestrator_uri in repo_snapshot, but prior notification exists for this flow
    flow1 = store.create_flow(template_label="tpl", worktree_ref="", repo_snapshot={"repo": "workagent"})
    fid1 = flow1["id"]
    prior_uri = "gmd://chat/https://gemini.google.com/app/38db21f0ea8c0929"
    store.create_notification(
        source="engine",
        event="failed",
        uri=prior_uri,
        harness="gmd",
        flow_id=fid1,
        status="sent",
    )
    res1 = cfr._maybe_emit_flow_notification(fid1, event="failed", error="cleanup failed")
    assert res1 is not None
    assert events[-1]["uri"] == prior_uri
    assert store.get_flow(fid1, include_deleted_worktrees=True)["repo_snapshot"]["notify_orchestrator_uri"] == prior_uri

    # Flow 2: no prior notification, falls back to recent matching-harness orchestrate run
    orch_url = "https://gemini.google.com/app/active-orch-chat"
    sq.insert_run(
        db,
        "orchestrate",
        [],
        None,
        harness_name="gmd",
        metadata={"chat_url": orch_url, "repos": ["workagent"]},
        state="running",
    )
    flow2 = store.create_flow(template_label="tpl", worktree_ref="", repo_snapshot={"repo": "workagent"})
    fid2 = flow2["id"]
    res2 = cfr._maybe_emit_flow_notification(fid2, event="failed", error="start failed")
    assert res2 is not None
    expected_orch_uri = f"gmd://chat/{orch_url}"
    assert events[-1]["uri"] == expected_orch_uri
    assert store.get_flow(fid2, include_deleted_worktrees=True)["repo_snapshot"]["notify_orchestrator_uri"] == expected_orch_uri


def test_insert_run_does_not_backfill_worktree_ref_onto_orchestrator_parents(tmp_path):
    from workagent import store_sqlite as sq

    db = tmp_path / "state.db"
    sq.ensure_schema(db)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, added_at) VALUES (?, ?, ?, ?)",
            ("jira:IPG-500", str(tmp_path / "wt"), "feat/IPG-500", "2026-12-29T00:00:00Z"),
        )

    for cmd, meta in [
        ("orchestrate", {}),
        ("message", {}),
        ("prodtest", {}),
        ("prodtest run", {}),
        ("custom", {"orchestrator_agent": True}),
    ]:
        parent_id = sq.insert_run(
            db, cmd, [], None, worktree_ref=None, harness_name="omp", metadata=meta, state="running",
        )
        sq.insert_run(
            db,
            "start",
            ["jira:IPG-500"],
            0,
            worktree_ref="jira:IPG-500",
            harness_name="omp",
            parent_run_id=parent_id,
            state="finished",
        )
        parent = sq.get_run(db, parent_id, include_deleted_worktrees=True)
        assert parent is not None
        assert not (parent.get("worktree_ref") or ""), f"{cmd} ({meta}) should not be backfilled"

    # A normal non-orchestrator parent still receives the backfill.
    normal_parent = sq.insert_run(
        db, "start", [], None, worktree_ref=None, harness_name="omp", metadata={}, state="running",
    )
    sq.insert_run(
        db,
        "start",
        ["jira:IPG-500"],
        0,
        worktree_ref="jira:IPG-500",
        harness_name="omp",
        parent_run_id=normal_parent,
        state="finished",
    )
    assert sq.get_run(db, normal_parent, include_deleted_worktrees=True)["worktree_ref"] == "jira:IPG-500"


def test_cli_harness_auto_enables_orchestrator_for_message_and_prodtest_run(monkeypatch, tmp_path):
    from workagent import cli_harness as ch

    monkeypatch.setattr("workagent.cli_harness._rescope_session_path", lambda p, *a, **k: p)
    monkeypatch.setattr("workagent.store_sqlite.newest_transcript", lambda d: None)
    monkeypatch.setattr("workagent.env.ensure_env_file", lambda p=None: None)
    monkeypatch.setattr("workagent.prompts.ensure_prompt_context", lambda p, **kw: p)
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

    monkeypatch.setattr("workagent.backend.get_harness", lambda name: FakeHarness())

    for cmd, extra_meta, outer_msg_env in [
        ("prodtest run", {}, None),
        ("action", {"message_id": "abcdefghij1234567890klmnop"}, "outer-msg-id"),
    ]:
        seen: dict = {}
        if outer_msg_env is None:
            monkeypatch.delenv("WORKAGENT_MESSAGE_ID", raising=False)
        else:
            monkeypatch.setenv("WORKAGENT_MESSAGE_ID", outer_msg_env)

        def fake_launch(harness_name, prompt, *args, **kwargs):
            seen["prompt"] = prompt
            seen["uri"] = os.environ.get("WORKAGENT_ORCHESTRATOR_URI")
            seen["parent"] = os.environ.get("WORKAGENT_PARENT_RUN_ID")
            seen["msg_env"] = os.environ.get("WORKAGENT_MESSAGE_ID")
            return 0

        monkeypatch.setattr("workagent.backend.launch", fake_launch)
        monkeypatch.setattr(
            "workagent.cli_validate.validate_headless",
            lambda **kw: (
                kw["run_once"](kw["prompt"]),
                {"verdict": "JOB_DONE", "attempts": 1, "exit_code": 0, "output": "JOB_DONE", "runs": []},
            )[1],
        )
        sf = tmp_path / f"{cmd.replace(' ', '_')}.jsonl"
        sf.write_text("", encoding="utf-8")
        result = {"command": cmd, "session_metadata": dict(extra_meta)}
        with patch("workagent.cli_harness._print_result"):
            ch._run_harness(
                "omp",
                "base task prompt",
                str(tmp_path),
                str(tmp_path),
                True,
                True,
                result,
                True,
                run_key=f"key-{cmd}",
                session_file=str(sf),
                run_mode="headless",
            )
        assert result.get("propagate_parent_run_id") is True
        assert result["session_metadata"].get("orchestrator_agent") is True
        assert "workagent-orchestrate" in seen["prompt"]
        assert seen["uri"] == f"omp://file/{sf.resolve()}"
        assert seen["parent"] is not None
        assert seen["msg_env"] is None
        assert os.environ.get("WORKAGENT_MESSAGE_ID") == outer_msg_env


def test_cli_harness_terminal_strips_message_id_and_propagates_web_parent_meta(
    isolated_config, monkeypatch, tmp_path
):
    from workagent import cli_harness as ch, store_sqlite as sq

    db = sq.db_path()
    sq.ensure_schema(db)
    web_parent_id = sq.insert_run(
        db, "prodtest", ["run", "IPG-9"], None, worktree_ref=None, harness_name="omp", metadata={}, state="running"
    )

    monkeypatch.setattr("workagent.cli_harness._rescope_session_path", lambda p, *a, **k: p)
    monkeypatch.setattr("workagent.store_sqlite.newest_transcript", lambda d: None)
    monkeypatch.setattr("workagent.env.ensure_env_file", lambda p=None: None)
    monkeypatch.setattr("workagent.prompts.ensure_prompt_context", lambda p, **kw: p)
    monkeypatch.setenv("WORKAGENT_RUN_ID", str(web_parent_id))
    monkeypatch.setenv("WORKAGENT_MESSAGE_ID", "term-msg-id")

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

    monkeypatch.setattr("workagent.backend.get_harness", lambda name: FakeHarness())

    term_seen: dict = {}

    def fake_spawn(cmd, cwd):
        term_seen["msg_env"] = os.environ.get("WORKAGENT_MESSAGE_ID")
        return 4242

    monkeypatch.setattr("workagent.cli_harness.spawn_in_terminal", fake_spawn)
    sf = tmp_path / "term.jsonl"
    sf.write_text("", encoding="utf-8")
    result = {"command": "action", "session_metadata": {"message_id": "term-msg-id"}}
    with patch("workagent.cli_harness._print_result"):
        ch._run_harness(
            "omp",
            "base prompt",
            str(tmp_path),
            str(tmp_path),
            False,
            False,
            result,
            True,
            run_key="",
            session_file=str(sf),
            terminal=True,
            run_mode="terminal",
        )
    assert term_seen["msg_env"] is None
    assert os.environ.get("WORKAGENT_MESSAGE_ID") == "term-msg-id"

    # Also verify non-terminal prodtest run stamps orchestrator_agent on web parent row.
    monkeypatch.delenv("WORKAGENT_MESSAGE_ID", raising=False)
    monkeypatch.setattr("workagent.backend.launch", lambda *a, **k: 0)
    monkeypatch.setattr(
        "workagent.cli_validate.validate_headless",
        lambda **kw: (
            kw["run_once"](kw["prompt"]),
            {"verdict": "JOB_DONE", "attempts": 1, "exit_code": 0, "output": "JOB_DONE", "runs": []},
        )[1],
    )
    sf2 = tmp_path / "pt.jsonl"
    sf2.write_text("", encoding="utf-8")
    with patch("workagent.cli_harness._print_result"):
        ch._run_harness(
            "omp",
            "prodtest prompt",
            str(tmp_path),
            str(tmp_path),
            True,
            True,
            {"command": "prodtest run", "session_metadata": {}},
            True,
            run_key="key-pt",
            session_file=str(sf2),
            run_mode="headless",
        )
    parent = sq.get_run(db, web_parent_id, include_deleted_worktrees=True)
    assert parent is not None
    assert (parent.get("metadata") or {}).get("orchestrator_agent") is True
