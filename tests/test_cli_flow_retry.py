"""Tests for failure_phase attribution, conversation_id forwarding, and two-mode flow recovery (#364)."""
from __future__ import annotations

import pytest

from workagent.errors import HarnessError


def test_action_pre_execution_failure_raises_phase_inside_flow(monkeypatch, tmp_path):
    from workagent import (
        cli_action,
        cli_flow_steps,
        release_gates,
        store,
        store_custom_actions as sca,
        store_sqlite as sq,
    )

    db = sq.db_path()
    sq.init_db(db)
    sca.create_action(db, name="PreFail", label="prefail", prompt="do it", pre_execution="exit 3")
    wt = tmp_path / "wt"
    wt.mkdir()
    store.save_links({"k1": {"worktree": str(wt), "branch": "feat/x", "repo": "r"}})
    monkeypatch.setattr(cli_action.worktrees, "is_valid_worktree", lambda *a, **k: True)
    monkeypatch.setattr(
        release_gates,
        "run_repo_command",
        lambda *a, **k: (_ for _ in ()).throw(HarnessError("bad pre")),
    )
    monkeypatch.setenv("WORKAGENT_FLOW_ID", "1")

    with pytest.raises(HarnessError) as exc_info:
        cli_flow_steps._call(cli_action.action_run.__wrapped__, "prefail", "k1", launch=True, yes=True)
    assert exc_info.value.failure_phase == "pre_execution"


def test_action_post_execution_failure_raises_phase_inside_flow(monkeypatch, tmp_path):
    from workagent import (
        cli_action,
        cli_flow_steps,
        release_gates,
        store,
        store_custom_actions as sca,
        store_sqlite as sq,
    )

    db = sq.db_path()
    sq.init_db(db)
    sca.create_action(
        db,
        name="PostFail",
        label="postfail",
        prompt="",
        pre_execution="echo ok",
        post_execution="exit 4",
    )
    wt = tmp_path / "wt"
    wt.mkdir()
    store.save_links({"k1": {"worktree": str(wt), "branch": "feat/x", "repo": "r"}})
    monkeypatch.setattr(cli_action.worktrees, "is_valid_worktree", lambda *a, **k: True)

    def _fake_gate(label, phase, *a, **k):
        if phase == "post-execution":
            raise HarnessError("bad post")
        return ""

    monkeypatch.setattr(release_gates, "run_repo_command", _fake_gate)
    monkeypatch.setenv("WORKAGENT_FLOW_ID", "1")

    with pytest.raises(HarnessError) as exc_info:
        cli_flow_steps._call(cli_action.action_run.__wrapped__, "postfail", "k1", launch=True, yes=True)
    assert exc_info.value.failure_phase == "post_execution"


def test_sync_handle_merge_conflict_tags_harness_phase(monkeypatch, tmp_path):
    from workagent import cli, cli_sync

    wt = tmp_path / "wt"
    wt.mkdir()
    monkeypatch.setattr(cli, "_guard_harness", lambda *a, **k: None)
    monkeypatch.setattr(
        cli,
        "_run_harness",
        lambda *a, **k: (_ for _ in ()).throw(HarnessError("harness boom")),
    )
    with pytest.raises(HarnessError) as exc_info:
        cli_sync._handle_merge_conflict(
            "k1", str(wt), "feat/x", str(tmp_path / "state.db"), {}, yes=True,
        )
    assert exc_info.value.failure_phase == "harness"


def test_cleanup_default_harness_invoke_tags_harness_phase(monkeypatch, tmp_path):
    from workagent import cleanup_recovery as cr, cli_harness

    wt = tmp_path / "wt"
    wt.mkdir()
    monkeypatch.setattr(cli_harness, "_guard_harness", lambda *a, **k: None)
    monkeypatch.setattr(
        cli_harness,
        "_run_harness",
        lambda *a, **k: (_ for _ in ()).throw(HarnessError("autofix boom")),
    )
    cfg = cr.RecoveryConfig(auto_fix_tests=True)
    with pytest.raises(HarnessError) as exc_info:
        cr._default_harness_invoke("k1", {"worktree": str(wt), "repo": "r", "branch": "feat/x"}, cfg, "fix tests")
    assert exc_info.value.failure_phase == "harness"


def test_adhoc_continue_run_forwards_conversation_id(monkeypatch, tmp_path):
    from workagent import cli_adhoc, cli_flow_steps, cli_harness, store, store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    wt = tmp_path / "wt"
    wt.mkdir()
    store.save_links({"k1": {"worktree": str(wt), "branch": "feat/x", "repo": "r"}})
    monkeypatch.setattr(cli_adhoc.worktrees, "is_valid_worktree", lambda *a, **k: True)
    monkeypatch.setattr(cli_adhoc, "_guard_harness", lambda *a, **k: None)
    prev = sq.insert_run(
        db, "review", ["k1"], 1, state="failed", worktree_ref="k1",
        harness_name="agy", metadata={"conversation_id": "conv-123"},
    )
    captured = {}

    def _fake_run(hname, body, wt_dir, repo, no_tty, launch, run_result, *a, **k):
        captured["run_result"] = run_result

    monkeypatch.setattr(cli_adhoc, "_run_harness", _fake_run)
    cli_flow_steps._call(
        cli_adhoc.adhoc.__wrapped__, ["k1"],
        prompt="fix it", continue_run=prev, follow_up=True,
        harness="agy", run_mode="headless", yes=True,
    )
    assert captured["run_result"]["session_metadata"]["conversation_id"] == "conv-123"


def _seed_flow_env(tmp_path, steps, *, template_label="t_retry", pre_execution="", post_execution=""):
    from workagent import store, store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    wt = tmp_path / "wt"
    wt.mkdir(exist_ok=True)
    transcript = tmp_path / "sess.jsonl"
    transcript.write_text('{"role":"assistant","text":"hi"}\n')
    store.save_links({"k1": {"worktree": str(wt), "branch": "feat/x", "repo": "r"}})
    if store.get_template(template_label) is None:
        store.create_template(
            name=template_label,
            label=template_label,
            steps=steps,
            pre_execution=pre_execution,
            post_execution=post_execution,
        )
    return db, wt, transcript


def test_flow_run_flag_validation_prompt_and_fresh_retry():
    from typer.testing import CliRunner
    from workagent import cli as cli_mod

    runner = CliRunner()
    r1 = runner.invoke(cli_mod.app, ["flow", "run", "tpl", "ref", "--prompt", "hi"])
    assert r1.exit_code == 2
    assert "--prompt requires --resume" in (r1.output or "")

    r2 = runner.invoke(cli_mod.app, ["flow", "run", "tpl", "ref", "--fresh-retry"])
    assert r2.exit_code == 2
    assert "--fresh-retry requires --resume" in (r2.output or "")

    r3 = runner.invoke(cli_mod.app, ["flow", "run", "--resume", "1", "--prompt", "hi", "--fresh-retry"])
    assert r3.exit_code == 2
    assert "--prompt cannot be combined with --fresh-retry" in (r3.output or "")


def test_flow_resume_interactive_exit_0_advances_and_keeps_attempt(monkeypatch, tmp_path):
    from typer.testing import CliRunner
    from workagent import cli_flow, cli_flow_run, cli as cli_mod, store, store_sqlite as sq

    steps = [
        {"kind": "review", "config": {}},
        {"kind": "sync", "config": {}},
    ]
    db, wt, transcript = _seed_flow_env(tmp_path, steps, template_label="t_resume_ok")
    flow = store.create_flow(template_label="t_resume_ok", worktree_ref="k1",
                             repo_snapshot={"repo": "r", "launch_ref": "k1"},
                             effective_steps=steps)
    prev = sq.insert_run(
        db, "review", ["k1"], 1, state="failed", worktree_ref="k1",
        harness_name="agy", session_type="review", flow_id=flow["id"],
        step_index=0, file_path=str(transcript),
        attempt_number=1, failure_phase="harness",
    )
    store.update_flow(
        flow["id"], status="failed", current_step=0,
        step_results=[{"kind": "review", "status": "failed", "detail": "boom", "run_id": f"db-{prev}"}],
    )
    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda ref, **k: ("k1", {"worktree": str(wt), "branch": "feat/x", "repo": "r"}, None))
    captured = {}

    def _fake_adhoc(refs, **kwargs):
        captured["refs"] = refs
        captured["kwargs"] = kwargs

    monkeypatch.setattr(cli_flow_run, "_invoke_resume_adhoc", _fake_adhoc)
    monkeypatch.setattr(cli_flow, "_run_sync_step", lambda *a, **k: {"status": "ok"})
    monkeypatch.setattr(cli_flow, "_tag_flow_run", lambda *a, **k: None)

    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "--resume", str(flow["id"]), "--prompt", "finish review", "--json"])
    assert res.exit_code == 0, res.output
    assert captured["kwargs"]["continue_run"] == prev
    assert captured["kwargs"]["prompt"] == "finish review"
    assert captured["kwargs"]["follow_up"] is True

    updated = store.get_flow(flow["id"])
    assert updated["status"] == "done"
    step0_runs = [r for r in sq.list_runs(db, limit=20) if r["flow_id"] == flow["id"] and r["step_index"] == 0]
    assert len(step0_runs) == 2
    newest = max(step0_runs, key=lambda r: r["id"])
    assert newest["continued_from_run_id"] == prev
    assert newest["retry_of_run_id"] is None
    assert newest["attempt_number"] == 1


def test_flow_resume_interactive_exit_2_stays_paused(monkeypatch, tmp_path):
    from typer.testing import CliRunner
    from workagent import cli_flow, cli_flow_run, cli as cli_mod, store, store_sqlite as sq

    steps = [{"kind": "review", "config": {}}]
    db, wt, transcript = _seed_flow_env(tmp_path, steps, template_label="t_resume_pause")
    flow = store.create_flow(template_label="t_resume_pause", worktree_ref="k1",
                             repo_snapshot={"repo": "r", "launch_ref": "k1"},
                             effective_steps=steps)
    prev = sq.insert_run(
        db, "review", ["k1"], 2, state="finished", worktree_ref="k1",
        harness_name="agy", session_type="review", flow_id=flow["id"],
        step_index=0, file_path=str(transcript),
        attempt_number=1, failure_phase="",
    )
    store.update_flow(
        flow["id"], status="paused", current_step=0,
        step_results=[{"kind": "review", "status": "paused", "detail": "waiting", "run_id": f"db-{prev}"}],
    )
    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda ref, **k: ("k1", {"worktree": str(wt), "branch": "feat/x", "repo": "r"}, None))

    def _pause_adhoc(refs, **kwargs):
        raise HarnessError("waiting for user", exit_code=2, failure_phase="harness")

    monkeypatch.setattr(cli_flow_run, "_invoke_resume_adhoc", _pause_adhoc)

    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "--resume", str(flow["id"]), "--prompt", "clarify"])
    assert res.exit_code == 2
    updated = store.get_flow(flow["id"])
    assert updated["status"] == "paused"
    newest = sq.latest_step_run(db, flow["id"], step_index=0)
    assert newest["state"] == "finished"
    assert newest["exit_code"] == 2
    assert newest["continued_from_run_id"] == prev


def test_flow_resume_fresh_retry_increments_attempt_and_links(monkeypatch, tmp_path):
    from typer.testing import CliRunner
    from workagent import cli_flow, cli as cli_mod, store, store_sqlite as sq

    steps = [{"kind": "review", "config": {}}]
    db, wt, transcript = _seed_flow_env(tmp_path, steps, template_label="t_fresh_retry")
    flow = store.create_flow(template_label="t_fresh_retry", worktree_ref="k1",
                             repo_snapshot={"repo": "r", "launch_ref": "k1"},
                             effective_steps=steps)
    prev = sq.insert_run(
        db, "review", ["k1"], 1, state="failed", worktree_ref="k1",
        harness_name="agy", session_type="review", flow_id=flow["id"],
        step_index=0, file_path=str(transcript),
        attempt_number=1, failure_phase="harness",
    )
    store.update_flow(
        flow["id"], status="failed", current_step=0,
        step_results=[{"kind": "review", "status": "failed", "detail": "boom", "run_id": f"db-{prev}"}],
    )
    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda ref, **k: ("k1", {"worktree": str(wt), "branch": "feat/x", "repo": "r"}, None))
    monkeypatch.setattr(cli_flow, "_run_review_step", lambda *a, **k: {"status": "ok"})
    monkeypatch.setattr(cli_flow, "_tag_flow_run", lambda *a, **k: None)

    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "--resume", str(flow["id"]), "--fresh-retry", "--json"])
    assert res.exit_code == 0, res.output
    newest = sq.latest_step_run(db, flow["id"], step_index=0)
    assert newest["retry_of_run_id"] == prev
    assert newest["attempt_number"] == 2
    assert newest["continued_from_run_id"] is None


def test_flow_resume_missing_transcript_falls_back_to_fresh_retry(monkeypatch, tmp_path):
    from typer.testing import CliRunner
    from workagent import cli_flow, cli as cli_mod, store, store_sqlite as sq

    steps = [{"kind": "review", "config": {}}]
    db, wt, _ = _seed_flow_env(tmp_path, steps, template_label="t_missing_tx")
    flow = store.create_flow(template_label="t_missing_tx", worktree_ref="k1",
                             repo_snapshot={"repo": "r", "launch_ref": "k1"},
                             effective_steps=steps)
    prev = sq.insert_run(
        db, "review", ["k1"], 1, state="failed", worktree_ref="k1",
        harness_name="agy", session_type="review", flow_id=flow["id"],
        step_index=0, file_path=str(tmp_path / "gone.jsonl"),
        attempt_number=1, failure_phase="harness",
    )
    store.update_flow(
        flow["id"], status="failed", current_step=0,
        step_results=[{"kind": "review", "status": "failed", "detail": "boom", "run_id": f"db-{prev}"}],
    )
    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda ref, **k: ("k1", {"worktree": str(wt), "branch": "feat/x", "repo": "r"}, None))
    monkeypatch.setattr(cli_flow, "_run_review_step", lambda *a, **k: {"status": "ok"})
    monkeypatch.setattr(cli_flow, "_tag_flow_run", lambda *a, **k: None)

    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "--resume", str(flow["id"]), "--json"])
    assert res.exit_code == 0, res.output
    newest = sq.latest_step_run(db, flow["id"], step_index=0)
    assert newest["retry_of_run_id"] == prev
    assert newest["attempt_number"] == 2


def test_flow_resume_action_post_execution_failure_records_phase(monkeypatch, tmp_path):
    from typer.testing import CliRunner
    from workagent import (
        cli_flow, cli_flow_run, cli as cli_mod, release_gates,
        store, store_custom_actions as sca, store_sqlite as sq,
    )

    steps = [{"kind": "action", "action_label": "myact", "config": {}}]
    db, wt, transcript = _seed_flow_env(tmp_path, steps, template_label="t_act_post")
    sca.create_action(db, name="MyAct", label="myact", prompt="do it", post_execution="exit 5")
    flow = store.create_flow(template_label="t_act_post", worktree_ref="k1",
                             repo_snapshot={"repo": "r", "launch_ref": "k1"},
                             effective_steps=steps)
    prev = sq.insert_run(
        db, "action", ["run", "myact", "k1"], 1, state="failed", worktree_ref="k1",
        harness_name="agy", session_type="custom_action", flow_id=flow["id"],
        step_index=0, file_path=str(transcript),
        attempt_number=1, failure_phase="harness",
    )
    store.update_flow(
        flow["id"], status="failed", current_step=0,
        step_results=[{"kind": "action", "status": "failed", "detail": "boom", "run_id": f"db-{prev}"}],
    )
    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda ref, **k: ("k1", {"worktree": str(wt), "branch": "feat/x", "repo": "r"}, None))
    monkeypatch.setattr(cli_flow_run, "_invoke_resume_adhoc", lambda *a, **k: None)
    monkeypatch.setattr(
        release_gates, "run_repo_command",
        lambda *a, **k: (_ for _ in ()).throw(HarnessError("post hook failed")),
    )

    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "--resume", str(flow["id"])])
    assert res.exit_code == 1
    newest = sq.latest_step_run(db, flow["id"], step_index=0)
    assert newest["failure_phase"] == "post_execution"
    assert newest["continued_from_run_id"] == prev


def test_flow_resume_post_execution_only_skips_steps(monkeypatch, tmp_path):
    from typer.testing import CliRunner
    from workagent import cli_flow, cli as cli_mod, store, store_sqlite as sq

    steps = [{"kind": "review", "config": {}}]
    db, wt, _ = _seed_flow_env(tmp_path, steps, template_label="t_post_only", post_execution="echo post")
    flow = store.create_flow(template_label="t_post_only", worktree_ref="k1",
                             repo_snapshot={"repo": "r", "launch_ref": "k1"},
                             effective_steps=steps)
    prev_hook = sq.insert_run(
        db, "flow", ["post_execution", "echo post"], 1, state="failed",
        worktree_ref="k1", session_type="flow_post_execution",
        flow_id=flow["id"], step_index=None, attempt_number=1,
        failure_phase="post_execution",
    )
    store.update_flow(
        flow["id"], status="failed", current_step=1,
        step_results=[
            {"kind": "review", "status": "ok", "detail": "done"},
            {"kind": "post_execution", "status": "failed", "detail": "bad post", "run_id": f"db-{prev_hook}"},
        ],
    )
    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda ref, **k: ("k1", {"worktree": str(wt), "branch": "feat/x", "repo": "r"}, None))
    review_called = []
    monkeypatch.setattr(cli_flow, "_run_review_step", lambda *a, **k: review_called.append(1))
    monkeypatch.setattr(cli_flow, "_run_repo_command", lambda *a, **k: "")

    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "--resume", str(flow["id"]), "--json"])
    assert res.exit_code == 0, res.output
    assert review_called == []
    newest_hook = sq.latest_step_run(db, flow["id"], session_type="flow_post_execution")
    assert newest_hook["retry_of_run_id"] == prev_hook
    assert newest_hook["attempt_number"] == 2
    assert store.get_flow(flow["id"])["status"] == "done"


def test_flow_resume_from_step_links_retry(monkeypatch, tmp_path):
    from typer.testing import CliRunner
    from workagent import cli_flow, cli as cli_mod, store, store_sqlite as sq

    steps = [{"kind": "review", "config": {}}, {"kind": "sync", "config": {}}]
    db, wt, _ = _seed_flow_env(tmp_path, steps, template_label="t_from_step")
    flow = store.create_flow(template_label="t_from_step", worktree_ref="k1",
                             repo_snapshot={"repo": "r", "launch_ref": "k1"},
                             effective_steps=steps)
    prev = sq.insert_run(
        db, "sync", ["k1"], 1, state="failed", worktree_ref="k1",
        harness_name="agy", session_type="sync", flow_id=flow["id"],
        step_index=1, attempt_number=1, failure_phase="deterministic",
    )
    store.update_flow(
        flow["id"], status="failed", current_step=1,
        step_results=[
            {"kind": "review", "status": "ok", "detail": ""},
            {"kind": "sync", "status": "failed", "detail": "boom", "run_id": f"db-{prev}"},
        ],
    )
    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda ref, **k: ("k1", {"worktree": str(wt), "branch": "feat/x", "repo": "r"}, None))
    monkeypatch.setattr(cli_flow, "_run_sync_step", lambda *a, **k: {"status": "ok"})
    monkeypatch.setattr(cli_flow, "_tag_flow_run", lambda *a, **k: None)

    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "--resume", str(flow["id"]), "--from-step", "1", "--json"])
    assert res.exit_code == 0, res.output
    newest = sq.latest_step_run(db, flow["id"], step_index=1)
    assert newest["retry_of_run_id"] == prev
    assert newest["attempt_number"] == 2


def test_flow_deferred_pre_execution_hook_has_own_run_row(monkeypatch, tmp_path):
    from typer.testing import CliRunner
    from workagent import cli_flow, cli as cli_mod, store, store_sqlite as sq

    steps = [{"kind": "start", "config": {}}]
    db, wt, _ = _seed_flow_env(tmp_path, steps, template_label="t_def_pre", pre_execution="exit 7")
    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda ref, **k: ("", {}, {"kind": "issue", "id": "1"}))
    monkeypatch.setattr(cli_flow, "_run_start_step", lambda *a, **k: {"key": "k1", "status": "ok"})
    monkeypatch.setattr(
        cli_flow, "_run_repo_command",
        lambda *a, **k: (_ for _ in ()).throw(HarnessError("bad deferred pre")),
    )

    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "t_def_pre", "gh:org/r#1"])
    assert res.exit_code == 1
    flows = store.list_flows()
    assert len(flows) == 1
    fid = flows[0]["id"]
    hook = sq.latest_step_run(db, fid, session_type="flow_pre_execution")
    assert hook is not None
    assert hook["step_index"] is None
    assert hook["failure_phase"] == "pre_execution"
    step0 = sq.latest_step_run(db, fid, step_index=0)
    assert step0 is not None
    assert step0["state"] == "finished"


def test_flow_show_json_includes_structured_lineage(tmp_path):
    import json
    from typer.testing import CliRunner
    from workagent import cli as cli_mod, store, store_sqlite as sq

    steps = [{"kind": "review", "config": {}}]
    db, wt, transcript = _seed_flow_env(tmp_path, steps, template_label="t_show_lin")
    flow = store.create_flow(template_label="t_show_lin", worktree_ref="k1",
                             repo_snapshot={"repo": "r", "launch_ref": "k1"},
                             effective_steps=steps)
    r1 = sq.insert_run(
        db, "review", ["k1"], 1, state="failed", worktree_ref="k1",
        harness_name="agy", session_type="review", flow_id=flow["id"],
        step_index=0, file_path=str(transcript),
        attempt_number=1, failure_phase="harness",
    )
    store.update_flow(
        flow["id"], status="failed", current_step=0,
        step_results=[{"kind": "review", "status": "failed", "detail": "boom", "run_id": f"db-{r1}"}],
    )
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "show", str(flow["id"]), "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.output)
    assert isinstance(data["step_attempts"], dict)
    assert isinstance(data["step_run_ids"], dict)
    assert isinstance(data["recovery"], dict)
    assert data["recovery"]["mode"] == "resume_session"
    assert data["step_run_ids"]["0"] == f"db-{r1}"
    assert len(data["step_attempts"]["0"]) == 1


def test_flow_resume_from_step_links_subsequent_steps_too(monkeypatch, tmp_path):
    from typer.testing import CliRunner
    from workagent import cli_flow, cli as cli_mod, store, store_sqlite as sq

    steps = [{"kind": "review", "config": {}}, {"kind": "sync", "config": {}}]
    db, wt, _ = _seed_flow_env(tmp_path, steps, template_label="t_from_step_multi")
    flow = store.create_flow(template_label="t_from_step_multi", worktree_ref="k1",
                             repo_snapshot={"repo": "r", "launch_ref": "k1"},
                             effective_steps=steps)
    r0 = sq.insert_run(
        db, "review", ["k1"], 0, state="finished", worktree_ref="k1",
        harness_name="agy", session_type="review", flow_id=flow["id"],
        step_index=0, attempt_number=1, failure_phase="",
    )
    r1 = sq.insert_run(
        db, "sync", ["k1"], 1, state="failed", worktree_ref="k1",
        harness_name="agy", session_type="sync", flow_id=flow["id"],
        step_index=1, attempt_number=1, failure_phase="deterministic",
    )
    store.update_flow(
        flow["id"], status="failed", current_step=1,
        step_results=[
            {"kind": "review", "status": "ok", "detail": "", "run_id": f"db-{r0}"},
            {"kind": "sync", "status": "failed", "detail": "boom", "run_id": f"db-{r1}"},
        ],
    )
    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda ref, **k: ("k1", {"worktree": str(wt), "branch": "feat/x", "repo": "r"}, None))
    monkeypatch.setattr(cli_flow, "_run_review_step", lambda *a, **k: {"status": "ok"})
    monkeypatch.setattr(cli_flow, "_run_sync_step", lambda *a, **k: {"status": "ok"})
    monkeypatch.setattr(cli_flow, "_tag_flow_run", lambda *a, **k: None)

    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "--resume", str(flow["id"]), "--from-step", "0", "--json"])
    assert res.exit_code == 0, res.output
    newest0 = sq.latest_step_run(db, flow["id"], step_index=0)
    newest1 = sq.latest_step_run(db, flow["id"], step_index=1)
    assert newest0["retry_of_run_id"] == r0
    assert newest0["attempt_number"] == 2
    assert newest1["retry_of_run_id"] == r1
    assert newest1["attempt_number"] == 2


def test_flow_deferred_pre_execution_hook_retried_on_resume(monkeypatch, tmp_path):
    from typer.testing import CliRunner
    from workagent import cli_flow, cli as cli_mod, store, store_sqlite as sq

    steps = [{"kind": "start", "config": {}}, {"kind": "review", "config": {}}]
    db, wt, _ = _seed_flow_env(tmp_path, steps, template_label="t_def_pre_resume", pre_execution="echo hi")
    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda ref, **k: ("", {}, {"kind": "issue", "id": "1"}))
    monkeypatch.setattr(cli_flow, "_run_start_step", lambda *a, **k: {"key": "k1", "status": "ok"})
    monkeypatch.setattr(cli_flow, "_tag_flow_run", lambda *a, **k: None)

    hook_calls: list[str] = []

    def _hook(label, heading, cmd, cwd):
        hook_calls.append(heading)
        if len(hook_calls) == 1:
            raise HarnessError("bad deferred pre")

    monkeypatch.setattr(cli_flow, "_run_repo_command", _hook)
    review_calls: list[str] = []
    monkeypatch.setattr(cli_flow, "_run_review_step", lambda *a, **k: (review_calls.append("ok"), {"status": "ok"})[1])

    runner = CliRunner()
    res1 = runner.invoke(cli_mod.app, ["flow", "run", "t_def_pre_resume", "gh:org/r#1"])
    assert res1.exit_code == 1
    fid = store.list_flows()[0]["id"]
    h1 = sq.latest_step_run(db, fid, session_type="flow_pre_execution")
    assert h1 is not None and h1["attempt_number"] == 1
    assert review_calls == []

    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda ref, **k: ("k1", {"worktree": str(wt), "branch": "feat/x", "repo": "r"}, None))
    res2 = runner.invoke(cli_mod.app, ["flow", "run", "--resume", str(fid), "--json"])
    assert res2.exit_code == 0, res2.output
    assert hook_calls == ["pre-execution", "pre-execution"]
    assert review_calls == ["ok"]
    h2 = sq.latest_step_run(db, fid, session_type="flow_pre_execution")
    assert h2 is not None
    assert h2["retry_of_run_id"] == h1["id"]
    assert h2["attempt_number"] == 2
    assert h2["state"] == "finished"


def test_flow_resume_start_step_backfills_worktree_ref(monkeypatch, tmp_path):
    from typer.testing import CliRunner
    from workagent import cli_flow, cli_flow_run, cli as cli_mod, store, store_sqlite as sq

    steps = [{"kind": "start", "config": {}}]
    db, wt, transcript = _seed_flow_env(tmp_path, steps, template_label="t_start_wt")
    flow = store.create_flow(template_label="t_start_wt", worktree_ref="",
                             repo_snapshot={"repo": "r", "launch_ref": "gh:org/r#1"},
                             effective_steps=steps)
    r1 = sq.insert_run(
        db, "start", ["gh:org/r#1"], 1, state="failed", worktree_ref=None,
        harness_name="agy", session_type="start", flow_id=flow["id"],
        step_index=0, file_path=str(transcript),
        attempt_number=1, failure_phase="harness",
    )
    store.update_flow(
        flow["id"], status="failed", current_step=0,
        step_results=[{"kind": "start", "status": "failed", "detail": "boom", "run_id": f"db-{r1}"}],
    )
    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda ref, **k: ("k1", {"worktree": str(wt), "branch": "feat/x", "repo": "r"}, None))
    monkeypatch.setattr(cli_flow_run, "_invoke_resume_adhoc", lambda refs, **kw: None)
    monkeypatch.setattr(cli_flow, "_tag_flow_run", lambda *a, **k: None)

    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "--resume", str(flow["id"]), "--json"])
    assert res.exit_code == 0, res.output
    updated = store.get_flow(flow["id"])
    assert updated is not None
    assert updated["worktree_ref"] == "k1"
    assert updated["status"] == "done"


def test_flow_single_start_deferred_pre_execution_resume_does_not_rerun_start(monkeypatch, tmp_path):
    from typer.testing import CliRunner
    from workagent import cli_flow, cli as cli_mod, store, store_sqlite as sq

    steps = [{"kind": "start", "config": {}}]
    db, wt, _ = _seed_flow_env(tmp_path, steps, template_label="t_single_def_pre", pre_execution="echo hi")
    start_calls: list[str] = []
    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda ref, **k: ("", {}, {"kind": "issue", "id": "1"}))
    monkeypatch.setattr(
        cli_flow, "_run_start_step",
        lambda *a, **k: (start_calls.append("start"), {"key": "k1", "status": "ok"})[1],
    )
    monkeypatch.setattr(cli_flow, "_tag_flow_run", lambda *a, **k: None)

    hook_calls: list[str] = []

    def _hook(label, heading, cmd, cwd):
        hook_calls.append(heading)
        if len(hook_calls) == 1:
            raise HarnessError("bad deferred pre")

    monkeypatch.setattr(cli_flow, "_run_repo_command", _hook)

    runner = CliRunner()
    res1 = runner.invoke(cli_mod.app, ["flow", "run", "t_single_def_pre", "gh:org/r#1"])
    assert res1.exit_code == 1
    fid = store.list_flows()[0]["id"]
    assert start_calls == ["start"]

    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda ref, **k: ("k1", {"worktree": str(wt), "branch": "feat/x", "repo": "r"}, None))
    res2 = runner.invoke(cli_mod.app, ["flow", "run", "--resume", str(fid), "--json"])
    assert res2.exit_code == 0, res2.output
    assert start_calls == ["start"]  # start step must NOT re-run
    assert hook_calls == ["pre-execution", "pre-execution"]
    h2 = sq.latest_step_run(db, fid, session_type="flow_pre_execution")
    assert h2 is not None and h2["attempt_number"] == 2 and h2["state"] == "finished"


def test_flow_resume_cleanup_harness_failure_does_not_short_circuit(monkeypatch, tmp_path):
    """Resuming a failed cleanup step with a resumable harness sub-phase must run cleanup (#409)."""
    from typer.testing import CliRunner
    from workagent import cli_flow, cli_flow_run, cli as cli_mod, store, store_sqlite as sq

    steps = [
        {"kind": "start", "config": {}},
        {"kind": "cleanup", "config": {"run_tests": True, "auto_fix_tests": True, "auto_sync": True}},
        {"kind": "install", "config": {}},
    ]
    db, wt, transcript = _seed_flow_env(tmp_path, steps, template_label="t_cleanup_resume")
    flow = store.create_flow(
        template_label="t_cleanup_resume",
        worktree_ref="k1",
        repo_snapshot={"repo": "r", "launch_ref": "gh:org/r#406"},
        effective_steps=steps,
    )
    r0 = sq.insert_run(
        db, "start", ["k1"], 0, state="finished", worktree_ref="k1",
        harness_name="gmd", session_type="start", flow_id=flow["id"],
        step_index=0, attempt_number=1,
    )
    prev = sq.insert_run(
        db, "cleanup", ["k1"], 13, state="failed", worktree_ref="k1",
        harness_name="gmd", session_type="cleanup", flow_id=flow["id"],
        step_index=1, file_path=str(transcript),
        metadata={"chat_url": "https://gemini.google.com/app/deadbeef"},
        attempt_number=1, failure_phase="harness",
    )
    store.update_flow(
        flow["id"], status="failed", current_step=1,
        step_results=[
            {"kind": "start", "status": "ok", "detail": "started", "run_id": f"db-{r0}"},
            {"kind": "cleanup", "status": "failed", "detail": "auto_sync GATE_MISMATCH", "run_id": f"db-{prev}"},
        ],
    )
    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda ref, **k: ("k1", {"worktree": str(wt), "branch": "feat/x", "repo": "r"}, None))
    adhoc_calls: list[dict] = []
    monkeypatch.setattr(cli_flow_run, "_invoke_resume_adhoc", lambda refs, **kw: adhoc_calls.append({"refs": refs, **kw}))
    cleanup_calls: list[str] = []
    monkeypatch.setattr(
        cli_flow, "_run_cleanup_step",
        lambda key, cfg, json_out: (cleanup_calls.append(key), {"key": key, "status": "cleaned"})[1],
    )
    install_calls: list[dict] = []
    monkeypatch.setattr(
        cli_flow, "_run_install_step",
        lambda snap, cfg, json_out: (install_calls.append(snap), {"status": "installed"})[1],
    )
    monkeypatch.setattr(cli_flow, "_tag_flow_run", lambda *a, **k: None)

    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "--resume", str(flow["id"]), "--json"])
    assert res.exit_code == 0, res.output
    assert adhoc_calls == [], "cleanup must not short-circuit via _invoke_resume_adhoc"
    assert cleanup_calls == ["k1"], "cleanup step must execute its merge/teardown logic on resume"
    assert len(install_calls) == 1

    updated = store.get_flow(flow["id"], include_deleted_worktrees=True)
    assert updated is not None
    assert updated["status"] == "done"
    newest = sq.latest_step_run(db, flow["id"], step_index=1)
    assert newest is not None
    assert newest["retry_of_run_id"] == prev
    assert newest["continued_from_run_id"] is None
    assert newest["attempt_number"] == 2


def test_flow_resume_prodtest_run_harness_failure_does_not_short_circuit(monkeypatch, tmp_path):
    """Resuming a failed prodtest_run step with a resumable session re-runs prodtest_run (#409)."""
    from typer.testing import CliRunner
    from workagent import cli_flow, cli_flow_run, cli as cli_mod, store, store_sqlite as sq

    steps = [
        {"kind": "cleanup", "config": {}},
        {"kind": "release", "config": {}},
        {"kind": "prodtest_run", "config": {}},
    ]
    db, wt, transcript = _seed_flow_env(tmp_path, steps, template_label="t_pt_resume")
    flow = store.create_flow(
        template_label="t_pt_resume",
        worktree_ref="k1",
        repo_snapshot={"repo": "r", "launch_ref": "k1"},
        effective_steps=steps,
    )
    prev = sq.insert_run(
        db, "prodtest", ["run", "--repo", "r"], 1, state="failed", worktree_ref="k1",
        harness_name="agy", session_type="prodtest_run", flow_id=flow["id"],
        step_index=2, file_path=str(transcript),
        attempt_number=1, failure_phase="harness",
    )
    store.update_flow(
        flow["id"], status="failed", current_step=2,
        step_results=[
            {"kind": "cleanup", "status": "ok", "detail": "cleaned"},
            {"kind": "release", "status": "ok", "detail": "released"},
            {"kind": "prodtest_run", "status": "failed", "detail": "plan failed", "run_id": f"db-{prev}"},
        ],
    )
    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda ref, **k: ("k1", {"worktree": str(wt), "branch": "feat/x", "repo": "r"}, None))
    adhoc_calls: list[dict] = []
    monkeypatch.setattr(cli_flow_run, "_invoke_resume_adhoc", lambda refs, **kw: adhoc_calls.append({"refs": refs, **kw}))
    pt_calls: list[dict] = []
    monkeypatch.setattr(
        cli_flow, "_run_prodtest_run_step",
        lambda snap, cfg, json_out: (pt_calls.append(snap), {"repo": "r", "status": "passed"})[1],
    )
    monkeypatch.setattr(cli_flow, "_tag_flow_run", lambda *a, **k: None)

    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "--resume", str(flow["id"]), "--json"])
    assert res.exit_code == 0, res.output
    assert adhoc_calls == []
    assert len(pt_calls) == 1
    newest = sq.latest_step_run(db, flow["id"], step_index=2)
    assert newest is not None
    assert newest["retry_of_run_id"] == prev
    assert newest["continued_from_run_id"] is None
    assert newest["attempt_number"] == 2


def test_flow_resume_review_restores_reviewed_marker(monkeypatch, tmp_path):
    """Resuming a review step via resume_session_mode restores the reviewed marker (#409)."""
    from typer.testing import CliRunner
    from workagent import cli_flow, cli_flow_run, cli as cli_mod, store, store_sqlite as sq

    steps = [{"kind": "review", "config": {"then_fix_comments": True}}]
    db, wt, transcript = _seed_flow_env(tmp_path, steps, template_label="t_review_mark")
    flow = store.create_flow(
        template_label="t_review_mark",
        worktree_ref="k1",
        repo_snapshot={"repo": "r", "launch_ref": "k1"},
        effective_steps=steps,
    )
    prev = sq.insert_run(
        db, "review", ["k1"], 1, state="failed", worktree_ref="k1",
        harness_name="agy", session_type="review", flow_id=flow["id"],
        step_index=0, file_path=str(transcript),
        attempt_number=1, failure_phase="harness",
    )
    store.update_flow(
        flow["id"], status="failed", current_step=0,
        step_results=[{"kind": "review", "status": "failed", "detail": "boom", "run_id": f"db-{prev}"}],
    )
    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda ref, **k: ("k1", {"worktree": str(wt), "branch": "feat/x", "repo": "r"}, None))
    adhoc_calls: list[dict] = []
    monkeypatch.setattr(cli_flow_run, "_invoke_resume_adhoc", lambda refs, **kw: adhoc_calls.append({"refs": refs, **kw}))
    monkeypatch.setattr(cli_flow, "_tag_flow_run", lambda *a, **k: None)

    assert not store.load_links()["k1"].get("reviewed")
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "--resume", str(flow["id"]), "--json"])
    assert res.exit_code == 0, res.output
    assert len(adhoc_calls) == 1
    assert store.load_links()["k1"].get("reviewed") is True


def test_flow_resume_paused_cleanup_does_not_short_circuit(monkeypatch, tmp_path):
    """Resuming a paused cleanup step with a resumable session must re-run cleanup (#409)."""
    from typer.testing import CliRunner
    from workagent import cli_flow, cli_flow_run, cli as cli_mod, store, store_sqlite as sq

    steps = [
        {"kind": "start", "config": {}},
        {"kind": "cleanup", "config": {}},
    ]
    db, wt, transcript = _seed_flow_env(tmp_path, steps, template_label="t_cleanup_paused")
    flow = store.create_flow(
        template_label="t_cleanup_paused",
        worktree_ref="k1",
        repo_snapshot={"repo": "r", "launch_ref": "k1"},
        effective_steps=steps,
    )
    prev = sq.insert_run(
        db, "cleanup", ["k1"], 2, state="finished", worktree_ref="k1",
        harness_name="gmd", session_type="cleanup", flow_id=flow["id"],
        step_index=1, file_path=str(transcript),
        attempt_number=1, failure_phase="",
    )
    store.update_flow(
        flow["id"], status="paused", current_step=1,
        step_results=[
            {"kind": "start", "status": "ok", "detail": "started"},
            {"kind": "cleanup", "status": "paused", "detail": "paused", "run_id": f"db-{prev}"},
        ],
    )
    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda ref, **k: ("k1", {"worktree": str(wt), "branch": "feat/x", "repo": "r"}, None))
    adhoc_calls: list[dict] = []
    monkeypatch.setattr(cli_flow_run, "_invoke_resume_adhoc", lambda refs, **kw: adhoc_calls.append({"refs": refs, **kw}))
    cleanup_calls: list[str] = []
    monkeypatch.setattr(
        cli_flow, "_run_cleanup_step",
        lambda key, cfg, json_out: (cleanup_calls.append(key), {"key": key, "status": "cleaned"})[1],
    )
    monkeypatch.setattr(cli_flow, "_tag_flow_run", lambda *a, **k: None)

    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "--resume", str(flow["id"]), "--json"])
    assert res.exit_code == 0, res.output
    assert adhoc_calls == []
    assert cleanup_calls == ["k1"]
    newest = sq.latest_step_run(db, flow["id"], step_index=1)
    assert newest is not None
    assert newest["retry_of_run_id"] == prev
    assert newest["continued_from_run_id"] is None


def test_flow_resume_review_exit_zero_restores_reviewed_marker(monkeypatch, tmp_path):
    """_invoke_resume_adhoc raising typer.Exit(0) still restores the reviewed marker (#409)."""
    import typer
    from typer.testing import CliRunner
    from workagent import cli_flow, cli_flow_run, cli as cli_mod, store, store_sqlite as sq

    steps = [{"kind": "review", "config": {"then_fix_comments": True}}]
    db, wt, transcript = _seed_flow_env(tmp_path, steps, template_label="t_review_exit0")
    flow = store.create_flow(
        template_label="t_review_exit0",
        worktree_ref="k1",
        repo_snapshot={"repo": "r", "launch_ref": "k1"},
        effective_steps=steps,
    )
    prev = sq.insert_run(
        db, "review", ["k1"], 1, state="failed", worktree_ref="k1",
        harness_name="agy", session_type="review", flow_id=flow["id"],
        step_index=0, file_path=str(transcript),
        attempt_number=1, failure_phase="harness",
    )
    store.update_flow(
        flow["id"], status="failed", current_step=0,
        step_results=[{"kind": "review", "status": "failed", "detail": "boom", "run_id": f"db-{prev}"}],
    )
    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda ref, **k: ("k1", {"worktree": str(wt), "branch": "feat/x", "repo": "r"}, None))

    def _raise_exit0(refs, **kw):
        raise typer.Exit(0)

    monkeypatch.setattr(cli_flow_run, "_invoke_resume_adhoc", _raise_exit0)
    monkeypatch.setattr(cli_flow, "_tag_flow_run", lambda *a, **k: None)

    assert not store.load_links()["k1"].get("reviewed")
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "--resume", str(flow["id"]), "--json"])
    assert res.exit_code == 0, res.output
    assert store.load_links()["k1"].get("reviewed") is True
