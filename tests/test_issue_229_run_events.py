"""Tests for issue #229: canonical db-<id> runs, single-row steps, and run_events."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from workagent import store_sqlite as sq
from workagent.run_events_writer import DbEventWriter, classify_line, parse_step_marker
from workagent.web_runs import Registry, _precreate_run_row
from workagent.webapp import create_app


def _init_db(tmp_path: Path) -> Path:
    db = tmp_path / "state.db"
    sq.init_db(db)
    return db


def test_finish_adopt_and_validation_helpers(tmp_path: Path) -> None:
    db = _init_db(tmp_path)
    rid = sq.insert_run(
        db, "review", ["jira:TEST-1"], None,
        state="running",
        metadata={"origin": "flow-step", "flow_id": 7, "step": "review", "action_label": ""},
    )
    sq.adopt_run(
        db, rid,
        harness_name="omp",
        prompt="review this",
        file_path="/tmp/t.jsonl",
        session_type="review",
        metadata={"origin": "should-not-overwrite", "extra": 42},
        model_id="claude-sonnet",
        effort="high",
    )
    sq.set_run_validation(db, rid, {"verdict": "JOB_DONE", "attempts": 2, "runs": [{"exit_code": 0}]})
    sq.finish_run(db, rid, "finished", exit_code=0, duration_ms=1234, input_tokens=100, cost_usd=0.02)

    row = sq.get_run(db, rid, include_deleted_worktrees=True)
    assert row is not None
    assert row["state"] == "finished"
    assert row["exit_code"] == 0
    assert row["duration_ms"] == 1234
    assert row["harness_name"] == "omp"
    assert row["file_path"] == "/tmp/t.jsonl"
    assert row["model_id"] == "claude-sonnet"
    assert row["effort"] == "high"
    assert row["metadata"]["origin"] == "flow-step"
    assert row["metadata"]["flow_id"] == 7
    assert row["metadata"]["extra"] == 42
    assert row["validation"]["verdict"] == "JOB_DONE"
    assert row["validation"]["attempts"] == 2


def test_run_events_crud_cap_and_no_cdc(tmp_path: Path) -> None:
    db = _init_db(tmp_path)
    parent = sq.insert_run(db, "flow", ["run", "tpl", "ref"], None, state="running")
    step = sq.insert_run(db, "review", ["ref"], None, state="running", parent_run_id=parent, step_index=0)

    with sq.connect(db) as conn:
        cdc_before = conn.execute("SELECT COUNT(*) FROM change_log").fetchone()[0]

    n = sq.append_run_events(db, parent, [
        {"stream": "system", "kind": "command", "payload": "$ workagent flow run tpl ref"},
        {"stream": "stdout", "kind": "log", "payload": "step 0 log", "step_run_id": step},
        {"stream": "acp", "kind": "acp", "payload": 'ACP: {"t":"question","qid":"q1","text":"hi"}', "step_run_id": step},
    ], max_events=3)
    assert n == 3
    row = sq.get_run(db, parent, include_deleted_worktrees=True)
    assert row is not None and row["truncated"] == 0

    # Overflow head-truncates oldest event, keeps newest 3, and sets truncated = 1
    assert sq.append_run_events(db, parent, [{"payload": "overflow"}], max_events=3) == 1
    row = sq.get_run(db, parent, include_deleted_worktrees=True)
    assert row is not None and row["truncated"] == 1

    # No CDC writes for run_events (only the 1 runs.truncated update)
    with sq.connect(db) as conn:
        cdc_tables = [r[0] for r in conn.execute(
            "SELECT table_name FROM change_log WHERE seq > ?", (cdc_before,)
        ).fetchall()]
    assert "run_events" not in cdc_tables

    parent_evs = sq.list_run_events(db, parent)
    assert [e["payload"] for e in parent_evs] == [
        "step 0 log",
        'ACP: {"t":"question","qid":"q1","text":"hi"}',
        "overflow",
    ]
    step_evs = sq.list_run_events(db, step)
    assert len(step_evs) == 2
    assert [e["payload"] for e in step_evs] == [
        "step 0 log",
        'ACP: {"t":"question","qid":"q1","text":"hi"}',
    ]

    # Cursor replay
    after_first = sq.list_run_events(db, parent, after_id=parent_evs[0]["id"])
    assert len(after_first) == 2

    # ACP-only query
    acp_texts = sq.list_acp_event_texts(db, step)
    assert acp_texts == ['ACP: {"t":"question","qid":"q1","text":"hi"}']

    # Prune keeps newest N runs
    sq.finish_run(db, parent, "finished", exit_code=0)
    sq.finish_run(db, step, "finished", exit_code=0)
    newer = sq.insert_run(db, "sync", ["ref"], 0, state="finished")
    sq.append_run_events(db, newer, [{"payload": "keep me"}])
    pruned = sq.prune_run_events(db, keep_runs=1)
    assert pruned == 3
    assert sq.list_run_events(db, parent) == []
    assert len(sq.list_run_events(db, newer)) == 1


def test_db_event_writer_markers_and_classification(tmp_path: Path) -> None:
    assert parse_step_marker("\x1eWORKAGENT_STEP:42\n") == (True, 42)
    assert parse_step_marker("\x1eWORKAGENT_STEP:\n") == (True, None)
    assert parse_step_marker("normal line\n") == (False, None)
    assert classify_line("ACP: {\"t\":\"text\"}") == ("acp", "acp")
    assert classify_line("$ workagent status") == ("system", "command")
    assert classify_line("harness command: omp -p hi") == ("system", "command")
    assert classify_line("hello world") == ("stdout", "log")

    db = _init_db(tmp_path)
    parent = sq.insert_run(db, "flow", ["run", "tpl"], None, state="running")
    step = sq.insert_run(db, "start", ["ref"], None, state="running", parent_run_id=parent, step_index=0)

    writer = DbEventWriter(db, parent, flush_interval=0.05)
    assert writer.feed_line("$ workagent flow run tpl\n") == "$ workagent flow run tpl"
    assert writer.feed_line(f"\x1eWORKAGENT_STEP:{step}\n") is None
    assert writer.feed_line("\x1b[32mstep output\x1b[0m\n") == "\x1b[32mstep output\x1b[0m"
    assert writer.feed_line("\x1eWORKAGENT_STEP:\n") is None
    assert writer.feed_line("after step\n") == "after step"
    writer.close()

    evs = sq.list_run_events(db, parent)
    assert len(evs) == 3
    assert evs[0]["kind"] == "command" and evs[0]["step_run_id"] is None
    assert evs[1]["payload"] == "step output" and evs[1]["step_run_id"] == step
    assert evs[2]["payload"] == "after step" and evs[2]["step_run_id"] is None


def test_canonical_db_run_id_and_db_backed_sse(isolated_config: Path) -> None:
    db = sq.db_path()
    sq.init_db(db)
    reg = Registry()
    run = reg.create("status", [], "status")
    _precreate_run_row(run, reg)
    assert run.id == f"db-{run.db_run_id}"
    assert reg.runs[run.id] is run
    assert reg.targets["status"] == run.id

    sq.append_run_events(db, run.db_run_id, [
        {"stream": "system", "kind": "command", "payload": "$ workagent status"},
        {"stream": "stdout", "kind": "log", "payload": "all good"},
    ])
    sq.finish_run(db, run.db_run_id, "finished", exit_code=0)

    app = create_app(isolated_config / "static", "127.0.0.1", 8765, {"127.0.0.1", "localhost", "testserver"})
    client = TestClient(app)
    r = client.get(f"/api/runs/{run.id}/events")
    assert r.status_code == 200
    body = r.text
    assert "event: log" in body
    assert '"kind": "command"' in body
    assert '"text": "all good"' in body
    assert "event: state" in body
    assert '"state": "succeeded"' in body

    # Last-Event-ID cursor skips first event
    evs = sq.list_run_events(db, run.db_run_id)
    r2 = client.get(f"/api/runs/{run.id}/events", headers={"Last-Event-ID": str(evs[0]["id"])})
    assert r2.status_code == 200
    assert "$ workagent status" not in r2.text
    assert '"text": "all good"' in r2.text


def test_run_events_head_truncation_single_oversized_batch(tmp_path: Path) -> None:
    db = _init_db(tmp_path)
    rid = sq.insert_run(db, "release", ["projectx"], None, state="running")
    sq.append_run_events(db, rid, [{"payload": "old-0"}], max_events=3)

    inserted = sq.append_run_events(
        db,
        rid,
        [{"payload": f"line-{i}"} for i in range(1, 6)],
        max_events=3,
    )
    assert inserted == 3
    row = sq.get_run(db, rid, include_deleted_worktrees=True)
    assert row is not None and row["truncated"] == 1
    evs = sq.list_run_events(db, rid)
    assert [e["payload"] for e in evs] == ["line-3", "line-4", "line-5"]
    assert [e["seq"] for e in evs] == [3, 4, 5]


def test_db_event_writer_head_truncation_preserves_tail_error(tmp_path: Path) -> None:
    db = _init_db(tmp_path)
    rid = sq.insert_run(db, "release", ["projectx"], None, state="running")

    writer = DbEventWriter(db, rid, batch_size=2, flush_interval=0.05, max_events=3)
    for line in ["line 1", "line 2", "line 3", "line 4", "ERROR: release failed"]:
        writer.feed_line(f"{line}\n")
    writer.close()

    row = sq.get_run(db, rid, include_deleted_worktrees=True)
    assert row is not None and row["truncated"] == 1
    evs = sq.list_run_events(db, rid)
    assert [e["payload"] for e in evs] == ["line 3", "line 4", "ERROR: release failed"]
