"""Flow store projections: has_resumable_session, step_attempts, recovery (#364)."""
from workagent import store_flows as sf
from workagent import store_sqlite as sq


def test_has_resumable_session_checks_transcript_and_metadata(tmp_path):
    empty_file = tmp_path / "empty.jsonl"
    empty_file.write_text("")
    good_file = tmp_path / "good.jsonl"
    good_file.write_text('{"t":"init"}\n')

    assert sf.has_resumable_session(None) is False
    assert sf.has_resumable_session({"file_path": str(empty_file), "metadata": {}}) is False
    assert sf.has_resumable_session({"file_path": str(tmp_path / "missing.jsonl"), "metadata": {}}) is False
    assert sf.has_resumable_session({"file_path": str(good_file), "metadata": {}}) is True
    assert sf.has_resumable_session({"file_path": "", "metadata": {"conversation_id": "abc"}}) is True
    assert sf.has_resumable_session({"file_path": "", "metadata": {"chat_url": "https://gemini.google.com/app/123"}}) is True
    assert sf.has_resumable_session({"file_path": "", "metadata": {"acp_session_id": "sid-1"}}) is True


def test_enrich_flows_attaches_step_attempts_and_recovery(tmp_path):
    db = tmp_path / "state.db"
    sq.init_db(db)
    transcript = tmp_path / "s.jsonl"
    transcript.write_text('{"t":"msg"}\n')

    flow = sf.create_flow(
        db, template_label="t", worktree_ref="",
        effective_steps=[{"kind": "start"}, {"kind": "review"}],
    )
    fid = flow["id"]
    sf.update_flow(
        db, fid, status="failed", current_step=1,
        step_results=[
            {"kind": "start", "status": "ok", "detail": "started"},
            {"kind": "review", "status": "failed", "detail": "err"},
        ],
    )
    r0 = sq.insert_run(db, "start", ["X"], 0, state="finished", flow_id=fid, step_index=0, session_type="start")
    r1 = sq.insert_run(
        db, "review", ["X"], 1, state="failed", flow_id=fid, step_index=1,
        session_type="review", file_path=str(transcript), failure_phase="harness",
    )
    hook = sq.insert_run(
        db, "flow", ["pre"], 0, state="finished", flow_id=fid,
        step_index=None, session_type="flow_pre_execution",
        metadata={"step": "pre_execution"},
    )

    enriched = sf.enrich_flows_with_runs(db, [sf.get_flow(db, fid, include_deleted_worktrees=True)])[0]
    assert enriched["step_run_ids"] == {"0": f"db-{r0}", "1": f"db-{r1}"}
    assert [a["run_id"] for a in enriched["step_attempts"]["pre_execution"]] == [f"db-{hook}"]
    assert enriched["step_attempts"]["1"][0]["resumable"] is True
    assert enriched["recovery"] == {
        "mode": "resume_session",
        "step_index": 1,
        "phase": "harness",
        "failed_run_id": f"db-{r1}",
        "can_fresh_retry": True,
    }


def test_enrich_flows_paused_harness_is_resume_session(tmp_path):
    db = tmp_path / "state.db"
    sq.init_db(db)
    transcript = tmp_path / "p.jsonl"
    transcript.write_text('{"t":"waiting"}\n')

    flow = sf.create_flow(
        db, template_label="t", worktree_ref="",
        effective_steps=[{"kind": "review"}],
    )
    fid = flow["id"]
    sf.update_flow(
        db, fid, status="paused", current_step=0,
        step_results=[{"kind": "review", "status": "paused", "detail": "waiting"}],
    )
    r0 = sq.insert_run(
        db, "review", ["X"], 2, state="finished", flow_id=fid, step_index=0,
        session_type="review", file_path=str(transcript), failure_phase="",
    )

    enriched = sf.enrich_flows_with_runs(db, [sf.get_flow(db, fid, include_deleted_worktrees=True)])[0]
    assert enriched["recovery"] == {
        "mode": "resume_session",
        "step_index": 0,
        "phase": "",
        "failed_run_id": f"db-{r0}",
        "can_fresh_retry": True,
    }


def test_enrich_flows_missing_transcript_falls_back_to_retry_step(tmp_path):
    db = tmp_path / "state.db"
    sq.init_db(db)

    flow = sf.create_flow(
        db, template_label="t", worktree_ref="",
        effective_steps=[{"kind": "review"}],
    )
    fid = flow["id"]
    sf.update_flow(
        db, fid, status="failed", current_step=0,
        step_results=[{"kind": "review", "status": "failed", "detail": "err"}],
    )
    r0 = sq.insert_run(
        db, "review", ["X"], 1, state="failed", flow_id=fid, step_index=0,
        session_type="review", file_path=str(tmp_path / "gone.jsonl"), failure_phase="harness",
    )

    enriched = sf.enrich_flows_with_runs(db, [sf.get_flow(db, fid, include_deleted_worktrees=True)])[0]
    assert enriched["step_attempts"]["0"][0]["resumable"] is False
    assert enriched["recovery"] == {
        "mode": "retry_step",
        "step_index": 0,
        "phase": "harness",
        "failed_run_id": f"db-{r0}",
        "can_fresh_retry": False,
    }


def test_enrich_flows_post_execution_failure_recovery(tmp_path):
    db = tmp_path / "state.db"
    sq.init_db(db)

    flow = sf.create_flow(
        db, template_label="t", worktree_ref="",
        effective_steps=[{"kind": "start"}],
    )
    fid = flow["id"]
    sf.update_flow(
        db, fid, status="failed", current_step=1,
        step_results=[
            {"kind": "start", "status": "ok", "detail": "started"},
            {"kind": "post_execution", "status": "failed", "detail": "lint failed"},
        ],
    )
    hook = sq.insert_run(
        db, "flow", ["post_execution"], 1, state="failed", flow_id=fid,
        step_index=None, session_type="flow_post_execution",
        metadata={"step": "post_execution"}, failure_phase="post_execution",
    )

    enriched = sf.enrich_flows_with_runs(db, [sf.get_flow(db, fid, include_deleted_worktrees=True)])[0]
    assert enriched["recovery"] == {
        "mode": "retry_step",
        "step_index": None,
        "phase": "post_execution",
        "failed_run_id": f"db-{hook}",
        "can_fresh_retry": False,
    }


def test_enrich_flows_composite_step_harness_failure_is_retry_step(tmp_path):
    """Composite steps (cleanup, release, prodtest_run) never recommend resume_session (#409)."""
    db = tmp_path / "state.db"
    sq.init_db(db)
    transcript = tmp_path / "c.jsonl"
    transcript.write_text('{"t":"sync"}\n')

    for kind in ("cleanup", "release", "prodtest_run"):
        flow = sf.create_flow(
            db, template_label=f"t_{kind}", worktree_ref="",
            effective_steps=[{"kind": kind}],
        )
        fid = flow["id"]
        sf.update_flow(
            db, fid, status="failed", current_step=0,
            step_results=[{"kind": kind, "status": "failed", "detail": "harness failed"}],
        )
        r0 = sq.insert_run(
            db, kind, ["X"], 13, state="failed", flow_id=fid, step_index=0,
            session_type=kind, file_path=str(transcript), failure_phase="harness",
            metadata={"chat_url": "https://gemini.google.com/app/abc"},
        )
        enriched = sf.enrich_flows_with_runs(db, [sf.get_flow(db, fid, include_deleted_worktrees=True)])[0]
        assert enriched["step_attempts"]["0"][0]["resumable"] is True
        assert enriched["recovery"] == {
            "mode": "retry_step",
            "step_index": 0,
            "phase": "harness",
            "failed_run_id": f"db-{r0}",
            "can_fresh_retry": False,
        }


def test_enrich_flows_composite_step_fallback_from_step_results(tmp_path):
    """Fallback to step_results when effective_steps is unset (#409)."""
    db = tmp_path / "state.db"
    sq.init_db(db)
    transcript = tmp_path / "c2.jsonl"
    transcript.write_text('{"t":"sync"}\n')

    flow = sf.create_flow(db, template_label="t_legacy", worktree_ref="")
    fid = flow["id"]
    sf.update_flow(
        db, fid, status="failed", current_step=1,
        step_results=[
            {"kind": "start", "status": "ok", "detail": "started"},
            {"kind": "cleanup", "status": "failed", "detail": "auto_sync failed"},
        ],
    )
    r1 = sq.insert_run(
        db, "cleanup", ["X"], 13, state="failed", flow_id=fid, step_index=1,
        session_type="cleanup", file_path=str(transcript), failure_phase="harness",
    )
    enriched = sf.enrich_flows_with_runs(db, [sf.get_flow(db, fid, include_deleted_worktrees=True)])[0]
    assert enriched["recovery"] == {
        "mode": "retry_step",
        "step_index": 1,
        "phase": "harness",
        "failed_run_id": f"db-{r1}",
        "can_fresh_retry": False,
    }


def test_enrich_flows_paused_composite_step_is_retry_step(tmp_path):
    """Paused composite steps with resumable sessions also report retry_step (#409)."""
    db = tmp_path / "state.db"
    sq.init_db(db)
    transcript = tmp_path / "c3.jsonl"
    transcript.write_text('{"t":"sync"}\n')

    flow = sf.create_flow(
        db, template_label="t_paused_cleanup", worktree_ref="",
        effective_steps=[{"kind": "cleanup"}],
    )
    fid = flow["id"]
    sf.update_flow(
        db, fid, status="paused", current_step=0,
        step_results=[{"kind": "cleanup", "status": "paused", "detail": "paused"}],
    )
    r0 = sq.insert_run(
        db, "cleanup", ["X"], 2, state="finished", flow_id=fid, step_index=0,
        session_type="cleanup", file_path=str(transcript), failure_phase="",
    )
    enriched = sf.enrich_flows_with_runs(db, [sf.get_flow(db, fid, include_deleted_worktrees=True)])[0]
    assert enriched["recovery"] == {
        "mode": "retry_step",
        "step_index": 0,
        "phase": "",
        "failed_run_id": f"db-{r0}",
        "can_fresh_retry": False,
    }
