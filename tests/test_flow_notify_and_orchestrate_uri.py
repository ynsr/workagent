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
        acp=False,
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
    top_runs = [r for r in runs if r["command"] == "flow"]
    assert len(top_runs) == 1
    assert top_runs[0]["state"] == "failed"
    assert top_runs[0]["exit_code"] == 2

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
    top_runs = [r for r in runs if r["command"] == "flow"]
    assert len(top_runs) == 1
    assert top_runs[0]["state"] == "failed"
    assert top_runs[0]["exit_code"] == 2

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
    top_runs = [r for r in runs if r["command"] == "flow"]
    assert len(top_runs) == 1
    assert top_runs[0]["state"] == "finished"
    assert top_runs[0]["exit_code"] == 2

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
    top_runs = [r for r in runs if r["command"] == "flow"]
    assert len(top_runs) == 1
    assert top_runs[0]["state"] == "failed"
    assert top_runs[0]["exit_code"] == 2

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
    top_runs = [r for r in runs if r["command"] == "flow"]
    assert len(top_runs) == 1
    assert top_runs[0]["state"] == "failed"
    assert top_runs[0]["exit_code"] == 2

    assert len(events) == 1
    assert events[0]["event"] == "failed"
    assert events[0]["flow_id"] == flows[0]["id"]
    assert "post check needs user action" in events[0]["message"]
