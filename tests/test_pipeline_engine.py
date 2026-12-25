"""Tests for pipeline coordinator engine, concurrency caps, hooks, gates, recovery, and controls."""
from __future__ import annotations

import sys

import pytest

from workagent import pipeline_engine as pe
from workagent import store


class _FakeProc:
    def __init__(self, rc: int = 0, pid: int = 9999):
        self.rc = rc
        self.pid = pid

    def poll(self):
        return self.rc


def _mk_pipeline(
    spec_waves,
    items,
    edges,
    *,
    on_failure="continue-independent",
    max_concurrency=4,
    max_per_repo=2,
):
    return store.create_pipeline(
        name="eng-test",
        spec={"name": "eng-test", "waves": spec_waves},
        waves=spec_waves,
        items=items,
        edges=edges,
        on_failure=on_failure,
        max_concurrency=max_concurrency,
        max_per_repo=max_per_repo,
    )


def test_build_item_command_flow_and_action():
    flow_cmd = pe.build_item_command(
        {
            "kind": "flow",
            "spec": {"template": "plan_and_pr", "harness": "agy", "run_mode": "headless"},
        },
        rendered_ref="ynsr/workagent#365",
        rendered_extra_prompt="upstream ctx",
        rendered_args=[],
    )
    assert flow_cmd[:4] == [sys.executable, "-m", "workagent", "flow"]
    assert "plan_and_pr" in flow_cmd and "--json" in flow_cmd

    act_cmd = pe.build_item_command(
        {"kind": "action", "spec": {"action": "sync"}},
        rendered_ref="ynsr/workagent#365",
        rendered_extra_prompt="",
        rendered_args=["--yes"],
        repo_scope="/tmp/wa",
    )
    # Sequential action wraps via hidden _run-seq so coordinator never blocks on flock
    assert "_run-seq" in act_cmd
    assert "sync" in act_cmd and "--yes" in act_cmd


def test_build_item_command_flow_inline_steps():
    flow_cmd = pe.build_item_command(
        {"kind": "flow", "spec": {"steps": [{"kind": "start", "plan_mode": True}]}},
        rendered_ref="ynsr/workagent#365",
        rendered_extra_prompt="",
        rendered_args=[],
    )
    assert "_inline" in flow_cmd and "--steps" in flow_cmd


def test_concurrency_caps_and_wave_ordering():
    waves = [{"wave_index": 0, "name": "w0"}, {"wave_index": 1, "name": "w1"}]
    items = [
        {"item_id": "a", "wave_index": 0, "kind": "action", "ref": "r#1", "canonical_target": "t1", "repo_key": "r1", "spec_json": '{"action":"sync"}'},
        {"item_id": "b", "wave_index": 0, "kind": "action", "ref": "r#2", "canonical_target": "t2", "repo_key": "r1", "spec_json": '{"action":"sync"}'},
        {"item_id": "c", "wave_index": 1, "kind": "action", "ref": "r#3", "canonical_target": "t3", "repo_key": "r1", "spec_json": '{"action":"review"}'},
    ]
    edges = [("a", "c"), ("b", "c")]
    p = _mk_pipeline(waves, items, edges, max_concurrency=2, max_per_repo=1)

    events = []

    class FakeProc:
        def __init__(self, item_id, cmd, env):
            self.pid = 1000 + len(events)
            self._item_id = item_id
            events.append(("start", item_id, env.get("WORKAGENT_PIPELINE_ITEM_ID")))
            self._polls = 0

        def poll(self):
            self._polls += 1
            if self._polls >= 2:
                events.append(("done", self._item_id, None))
                return 0
            return None

    status = pe.run_coordinator(
        p["id"],
        spawner=lambda item, cmd, env, log_fh: FakeProc(item["item_id"], cmd, env),
        poll_interval=0.0,
    )
    assert status == "done"
    done_a = next(i for i, e in enumerate(events) if e[:2] == ("done", "a"))
    start_b = next(i for i, e in enumerate(events) if e[:2] == ("start", "b"))
    start_c = next(i for i, e in enumerate(events) if e[:2] == ("start", "c"))
    assert done_a < start_b < start_c


def test_continue_independent_vs_fail_fast():
    waves = [{"wave_index": 0, "name": "w0"}, {"wave_index": 1, "name": "w1"}]
    items = [
        {"item_id": "a", "wave_index": 0, "kind": "action", "ref": "r#1", "canonical_target": "t1", "repo_key": "r1", "spec_json": '{"action":"sync"}'},
        {"item_id": "b", "wave_index": 0, "kind": "action", "ref": "r#2", "canonical_target": "t2", "repo_key": "r2", "spec_json": '{"action":"sync"}'},
        {"item_id": "c", "wave_index": 1, "kind": "action", "ref": "r#3", "canonical_target": "t3", "repo_key": "r1", "spec_json": '{"action":"review"}'},
    ]
    p = _mk_pipeline(waves, items, [("a", "c"), ("b", "c")], on_failure="continue-independent")

    class FakeProc:
        def __init__(self, item_id):
            self.pid = 2000 if item_id == "a" else 2001
            self._rc = 1 if item_id == "a" else 0
            self._done = False

        def poll(self):
            if not self._done:
                self._done = True
                return self._rc
            return self._rc

    status = pe.run_coordinator(
        p["id"],
        spawner=lambda item, cmd, env, log_fh: FakeProc(item["item_id"]),
        poll_interval=0.0,
    )
    assert status == "failed"
    detail = store.get_pipeline(p["id"])
    by_id = {i["item_id"]: i for i in detail["items"]}
    assert by_id["a"]["status"] == "failed"
    assert by_id["b"]["status"] == "done"
    assert by_id["c"]["status"] == "pending"


def test_approval_gate_pauses_and_approve_advances():
    waves = [
        {"wave_index": 0, "name": "w0"},
        {"wave_index": 1, "name": "w1", "approval_gate_json": '{"message":"Approve wave 1"}'},
    ]
    items = [
        {"item_id": "a", "wave_index": 0, "kind": "action", "ref": "r#1", "canonical_target": "t1", "repo_key": "r1", "spec_json": '{"action":"sync"}'},
        {"item_id": "b", "wave_index": 1, "kind": "action", "ref": "r#2", "canonical_target": "t2", "repo_key": "r1", "spec_json": '{"action":"review"}'},
    ]
    p = _mk_pipeline(waves, items, [("a", "b")])

    class OkProc:
        pid = 3001

        def poll(self):
            return 0

    status = pe.run_coordinator(p["id"], spawner=lambda *a, **k: OkProc(), poll_interval=0.0)
    assert status == "waiting_approval"
    detail = store.get_pipeline(p["id"])
    assert detail["waiting_gate_wave"] == 1

    pe.approve_pipeline_gate(p["id"], spawn=False)
    status2 = pe.run_coordinator(p["id"], spawner=lambda *a, **k: OkProc(), poll_interval=0.0)
    assert status2 == "done"
    assert store.get_pipeline(p["id"])["summary_artifact_id"].startswith("art_")


def test_reconcile_mixed_child_states():
    waves = [{"wave_index": 0, "name": "w0"}]
    items = [
        {"item_id": "live_i", "wave_index": 0, "kind": "action", "ref": "r#1", "canonical_target": "t1", "repo_key": "r1", "spec_json": '{"action":"sync"}'},
        {"item_id": "dead_i", "wave_index": 0, "kind": "action", "ref": "r#2", "canonical_target": "t2", "repo_key": "r1", "spec_json": '{"action":"sync"}'},
    ]
    p = _mk_pipeline(waves, items, [])
    store.update_pipeline(
        p["id"],
        status="running",
        coordinator_pid=999999,
        heartbeat_at="2020-01-01T00:00:00+00:00",
    )
    store.update_pipeline_item(p["id"], "live_i", status="running", child_pid=111)
    store.update_pipeline_item(p["id"], "dead_i", status="running", child_pid=222)

    report = pe.reconcile_pipelines(stale_seconds=1.0, pid_alive=lambda pid: pid == 111)
    assert p["id"] in report["reconciled"]
    by_id = {i["item_id"]: i for i in store.get_pipeline(p["id"])["items"]}
    assert by_id["live_i"]["status"] == "running"
    assert by_id["dead_i"]["status"] == "failed"
    assert by_id["dead_i"]["error"] == "coordinator_crash"


def test_skip_and_summary_artifact_and_invalid_approve_gate():
    waves = [{"wave_index": 0, "name": "w0"}]
    items = [
        {"item_id": "a", "wave_index": 0, "kind": "action", "ref": "r#1", "canonical_target": "t1", "repo_key": "r1", "spec_json": '{"action":"sync"}'}
    ]
    p = _mk_pipeline(waves, items, [])
    store.update_pipeline_item(p["id"], "a", status="failed", error="boom")
    store.update_pipeline(p["id"], status="failed")
    with pytest.raises(store.PipelineConflictError):
        pe.approve_pipeline_gate(p["id"], spawn=False)
    pe.skip_pipeline_item(p["id"], "a", reason="non-blocking")
    assert store.get_pipeline(p["id"])["items"][0]["status"] == "skipped"
    art_id = pe.emit_summary_artifact(p["id"])
    assert art_id.startswith("art_")
    assert store.get_artifact(art_id)["filename"] == f"pipeline-{p['id']}-summary.md"


def test_retry_rejects_fresh_retry_with_prompt():
    p = _mk_pipeline([], [], [])
    store.update_pipeline(p["id"], status="failed")
    with pytest.raises(store.PipelineValidationError):
        pe.retry_pipeline(p["id"], fresh_retry=True, prompt="fix it", spawn=False)


def test_pre_wave_hook_failure_halts_wave():
    waves = [
        {"wave_index": 0, "name": "w0", "pre_wave_json": '[{"cmd":"false","repo":""}]'},
    ]
    items = [
        {"item_id": "a", "wave_index": 0, "kind": "action", "ref": "r#1", "canonical_target": "t1", "repo_key": "r1", "spec_json": '{"action":"sync"}'}
    ]
    p = _mk_pipeline(waves, items, [])
    status = pe.run_coordinator(
        p["id"],
        hook_runner=lambda cmd, cwd, log_fh: (1, "hook failed"),
        poll_interval=0.0,
    )
    assert status == "failed"
    detail = store.get_pipeline(p["id"])
    assert detail["waves"][0]["hook_status"] == "failed"
    assert detail["waves"][0]["hook_phase"] == "pre_wave"


def test_resume_and_retry_reject_running_pipeline_and_summary_idempotent():
    import os
    waves = [{"wave_index": 0, "name": "w0"}]
    items = [
        {"item_id": "a", "wave_index": 0, "kind": "action", "ref": "r#1", "canonical_target": "t1", "repo_key": "r1", "spec_json": '{"action":"sync"}'}
    ]
    p = _mk_pipeline(waves, items, [])
    store.update_pipeline(p["id"], status="running", coordinator_pid=os.getpid())
    with pytest.raises(store.PipelineConflictError, match="running"):
        pe.resume_pipeline(p["id"], spawn=False)
    with pytest.raises(store.PipelineConflictError, match="running"):
        pe.retry_pipeline(p["id"], spawn=False)

    aid1 = pe.emit_summary_artifact(p["id"])
    aid2 = pe.emit_summary_artifact(p["id"])
    assert aid1 == aid2


def test_flow_extra_prompt_preserved_when_upstream_context_disabled():
    p = _mk_pipeline([], [], [])
    detail = store.get_pipeline(p["id"])
    item = {
        "item_id": "f1",
        "wave_index": 0,
        "kind": "flow",
        "spec": {"inject_upstream_context": False},
    }
    env = pe._item_env(detail, item, [], {}, "explicit flow prompt")
    assert env["WORKAGENT_PIPELINE_EXTRA_PROMPT"] == "explicit flow prompt"
    assert "WORKAGENT_PIPELINE_UPSTREAM_JSON" not in env


def test_retry_persists_options_and_forwards_to_build_item_command():
    waves = [{"wave_index": 0, "name": "w0"}]
    items = [
        {
            "item_id": "f1",
            "wave_index": 0,
            "kind": "flow",
            "ref": "r#1",
            "canonical_target": "t1",
            "repo_key": "r1",
            "spec_json": '{"template":"std"}',
        }
    ]
    p = _mk_pipeline(waves, items, [])
    store.update_pipeline_item(p["id"], "f1", status="failed", flow_id=42, error="boom")
    store.update_pipeline(p["id"], status="failed")

    pe.retry_pipeline(p["id"], item_id="f1", fresh_retry=True, spawn=False)
    it = store.get_pipeline(p["id"])["items"][0]
    assert it["retry_fresh"] is True
    assert it["retry_prompt"] == ""

    seen_cmds: list[list[str]] = []

    def _fake_spawn(item, cmd, env, log_fh):
        seen_cmds.append(cmd)
        return _FakeProc(0)

    status = pe.run_coordinator(p["id"], spawner=_fake_spawn, poll_interval=0.0)
    assert status == "done"
    assert "--resume" in seen_cmds[0] and "42" in seen_cmds[0]
    assert "--fresh-retry" in seen_cmds[0]
    # Cleared after launch
    it_after = store.get_pipeline(p["id"])["items"][0]
    assert it_after["retry_fresh"] is False


def test_child_stdout_json_captures_flow_id_and_run_id(tmp_path):
    waves = [{"wave_index": 0, "name": "w0"}]
    items = [
        {
            "item_id": "f1",
            "wave_index": 0,
            "kind": "flow",
            "ref": "r#1",
            "canonical_target": "t1",
            "repo_key": "r1",
            "spec_json": '{"template":"std"}',
        }
    ]
    p = _mk_pipeline(waves, items, [])
    out_file = tmp_path / "child.stdout.json"
    out_file.write_text('{"flow_id": 99, "run_id": 321}\n', encoding="utf-8")

    class _StdoutProc(_FakeProc):
        _stdout_path = out_file

    status = pe.run_coordinator(
        p["id"],
        spawner=lambda item, cmd, env, log_fh: _StdoutProc(0),
        poll_interval=0.0,
    )
    assert status == "done"
    it = store.get_pipeline(p["id"])["items"][0]
    assert it["flow_id"] == 99
    assert it["run_id"] == 321
    assert it["outputs"]["flow_id"] == 99
    assert it["outputs"]["run_id"] == 321


def test_hook_template_rendering_uses_shlex_quote():
    seen: list[str] = []
    wave = {
        "wave_index": 0,
        "pre_wave": [{"cmd": "echo {{items.a.branch}}", "repo": ""}],
    }
    p = _mk_pipeline([{"wave_index": 0, "name": "w0"}], [], [])
    outputs = {"a": {"status": "done", "branch": "feat/$(touch /tmp/pwn); echo hi"}}
    ok, err = pe.run_wave_hooks(
        p["id"],
        wave,
        "pre_wave",
        ["/tmp/repo"],
        runner=lambda cmd, cwd, log_fh: (seen.append(cmd) or (0, "")),
        outputs_by_item=outputs,
        item_meta={"a": {}},
    )
    assert ok is True and err == ""
    assert seen == ["echo 'feat/$(touch /tmp/pwn); echo hi'"]


def test_cancel_pipeline_escalates_sigterm_to_sigkill():
    import signal

    waves = [{"wave_index": 0, "name": "w0"}]
    items = [
        {
            "item_id": "a",
            "wave_index": 0,
            "kind": "action",
            "ref": "r#1",
            "canonical_target": "t1",
            "repo_key": "r1",
            "spec_json": '{"action":"sync"}',
        }
    ]
    p = _mk_pipeline(waves, items, [])
    store.update_pipeline(p["id"], status="running", coordinator_pid=5001)
    store.update_pipeline_item(p["id"], "a", status="running", child_pid=5002)

    signals: list[tuple[int, int]] = []
    pe.cancel_pipeline(
        p["id"],
        kill_fn=lambda pid, sig: signals.append((pid, sig)),
        pid_alive=lambda pid: True,
        grace_seconds=0.0,
    )
    assert (5002, signal.SIGTERM) in signals
    assert (5001, signal.SIGTERM) in signals
    assert (5002, signal.SIGKILL) in signals
    assert (5001, signal.SIGKILL) in signals
    assert store.get_pipeline(p["id"])["status"] == "cancelled"


def test_coordinator_stops_on_paused_item_and_resume_retry_reset_state():
    from workagent import pipeline_controls as pc

    waves = [{"wave_index": 0, "name": "w0"}]
    items = [
        {"item_id": "a", "wave_index": 0, "kind": "action", "ref": "r#1", "canonical_target": "t1", "repo_key": "r1", "spec_json": '{"action":"sync"}'}
    ]
    p = _mk_pipeline(waves, items, [])
    store.update_pipeline_item(p["id"], "a", status="paused")
    # run_coordinator must exit cleanly as 'paused' instead of spinning forever
    assert pe.run_coordinator(p["id"], poll_interval=0.0) == "paused"

    # resume resets paused items to pending and clears summary_artifact_id
    aid = pe.emit_summary_artifact(p["id"])
    assert store.get_pipeline(p["id"])["summary_artifact_id"] == aid
    pc.resume_pipeline(p["id"], spawn=False)
    detail = store.get_pipeline(p["id"])
    assert detail["summary_artifact_id"] == ""
    assert detail["items"][0]["status"] == "pending"

    # retry rejects done and waiting_approval
    for bad_status in ("done", "waiting_approval"):
        store.update_pipeline(p["id"], status=bad_status)
        with pytest.raises(store.PipelineConflictError, match=bad_status):
            pc.retry_pipeline(p["id"], spawn=False)

    # retry resets failed wave hooks and clears summary_artifact_id
    store.update_pipeline_wave(
        p["id"], 0, status="failed", hook_status="failed", hook_phase="pre_wave", hook_error="boom"
    )
    store.update_pipeline(p["id"], status="failed", summary_artifact_id=aid)
    pc.retry_pipeline(p["id"], spawn=False)
    detail2 = store.get_pipeline(p["id"])
    assert detail2["summary_artifact_id"] == ""
    assert detail2["waves"][0]["hook_status"] == ""
    assert detail2["waves"][0]["hook_phase"] == ""
    assert detail2["waves"][0]["hook_error"] == ""


def test_post_wave_hook_receives_refreshed_outputs():
    waves = [
        {"wave_index": 0, "name": "w0", "post_wave_json": '[{"cmd":"echo {{items.a.status}}","repo":""}]'},
    ]
    items = [
        {"item_id": "a", "wave_index": 0, "kind": "action", "ref": "r#1", "canonical_target": "t1", "repo_key": "r1", "spec_json": '{"action":"sync"}'}
    ]
    p = _mk_pipeline(waves, items, [])
    seen: list[str] = []
    status = pe.run_coordinator(
        p["id"],
        spawner=lambda *a, **k: _FakeProc(0),
        hook_runner=lambda cmd, cwd, log_fh: (seen.append(cmd) or (0, "")),
        poll_interval=0.0,
    )
    assert status == "done"
    assert seen == ["echo done"]
