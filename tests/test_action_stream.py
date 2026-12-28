"""Tests for issue #415: cross-harness read-only action streaming (agy/omp/gmd) and CLI watch."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from workagent import store_sqlite as sq
from workagent.action_stream import (
    ActionEventEmitter,
    ActionStreamTailer,
    AgyActionParser,
    GmdActionParser,
    IncrementalJsonlTailer,
    OmpActionParser,
    actions_file_for_session,
    format_action_cli_line,
    normalize_action_event,
)
from workagent.cli import app
from workagent.webapp import create_app


def _init_db(tmp_path: Path) -> Path:
    db = tmp_path / "state.db"
    sq.init_db(db)
    return db


def test_normalize_and_format_action_event() -> None:
    ev = normalize_action_event({
        "id": "t1",
        "type": "tool_call",
        "title": "read_file",
        "subtitle": "src/app.py",
        "status": "completed",
        "detail": "file contents",
        "ts": "2026-12-27T10:00:00.000Z",
    })
    assert ev is not None
    assert ev["status"] == "done"
    assert ev["type"] == "tool_call"
    assert format_action_cli_line(ev) == "[tool] read_file — src/app.py"

    err_ev = normalize_action_event({
        "id": "t2",
        "type": "tool_call",
        "title": "bash",
        "subtitle": "pytest",
        "status": "failed",
        "detail": "exit 1",
    })
    assert err_ev is not None
    assert err_ev["status"] == "error"
    assert "(error)" in format_action_cli_line(err_ev)

    think_ev = normalize_action_event({
        "type": "thinking",
        "detail": "Inspecting parser state\nSecond line",
    })
    assert think_ev is not None
    assert think_ev["title"] == "Inspecting parser state"
    assert format_action_cli_line(think_ev).startswith("[thinking] ")

    assert normalize_action_event({}) is None


def test_incremental_jsonl_tailer_partial_lines_and_truncation(tmp_path: Path) -> None:
    p = tmp_path / "stream.jsonl"
    tailer = IncrementalJsonlTailer(p)
    assert tailer.read_new_records() == []

    # Write one complete line and one partial line without newline.
    p.write_text('{"a": 1}\n{"b": 2', encoding="utf-8")
    assert tailer.read_new_records() == [{"a": 1}]
    assert tailer.read_new_records() == []

    # Complete the second line.
    with p.open("a", encoding="utf-8") as fh:
        fh.write("}\n")
    assert tailer.read_new_records() == [{"b": 2}]

    # Truncate/replace file -> resets offset and reads new content.
    p.write_text('{"c": 3}\n', encoding="utf-8")
    assert tailer.read_new_records() == [{"c": 3}]


def test_agy_tailer_streams_brain_transcript_into_run_events(
    isolated_config: Path, monkeypatch,
) -> None:
    db = sq.db_path()
    sq.init_db(db)
    rid = sq.insert_run(db, "start", ["PROJ-1"], None, harness_name="agy", state="running")

    cid = "conv-agy-415"
    agy_home = isolated_config / "antigravity"
    monkeypatch.setenv("ANTIGRAVITY_HOME", str(agy_home))
    brain_log = agy_home / "brain" / cid / ".system_generated" / "logs" / "transcript.jsonl"
    brain_log.parent.mkdir(parents=True, exist_ok=True)

    seen_cli: list[dict[str, str]] = []
    tailer = ActionStreamTailer(
        "agy",
        db_path=db,
        run_id=rid,
        metadata={"conversation_id": cid},
        on_event=seen_cli.append,
    )

    # First write: thinking + running tool_call
    brain_log.write_text(
        json.dumps({
            "step_index": 1,
            "type": "PLANNER_RESPONSE",
            "created_at": "2026-12-27T10:00:00Z",
            "thinking": "Checking repository layout",
            "tool_calls": [
                {"name": "read_file", "args": {"Path": "src/workagent/cli.py"}},
                {"name": "lookup_skills", "args": {"skill_names": ["workagent-start"]}},
            ],
        }) + "\n",
        encoding="utf-8",
    )
    assert tailer.poll_once() == 3

    # Second append: tool results (1 ok, 1 error) + final response
    with brain_log.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "step_index": 2,
            "type": "GENERIC",
            "status": "DONE",
            "exit_code": 0,
            "created_at": "2026-12-27T10:00:02Z",
            "content": "cli.py contents",
        }) + "\n")
        fh.write(json.dumps({
            "step_index": 3,
            "type": "GENERIC",
            "status": "ERROR",
            "exit_code": 1,
            "created_at": "2026-12-27T10:00:03Z",
            "content": "skill not found",
        }) + "\n")
        fh.write(json.dumps({
            "step_index": 4,
            "type": "PLANNER_RESPONSE",
            "created_at": "2026-12-27T10:00:04Z",
            "content": "All set and verified.",
        }) + "\n")
    assert tailer.poll_once() == 3
    # Polling again with no new bytes emits nothing.
    assert tailer.poll_once() == 0

    evs = sq.list_run_events(db, rid)
    assert len(evs) == 6
    assert all(e["kind"] == "action" and e["stream"] == "action" for e in evs)
    payloads = [json.loads(e["payload"]) for e in evs]
    assert payloads[0]["type"] == "thinking"
    assert payloads[1]["type"] == "tool_call" and payloads[1]["status"] == "running"
    assert payloads[2]["type"] == "skill" and payloads[2]["status"] == "running"
    assert payloads[3]["id"] == payloads[1]["id"] and payloads[3]["status"] == "done"
    assert payloads[4]["id"] == payloads[2]["id"] and payloads[4]["status"] == "error"
    assert payloads[5]["type"] == "response" and payloads[5]["detail"] == "All set and verified."
    assert len(seen_cli) == 6


def test_omp_tailer_streams_session_file_into_run_events(isolated_config: Path, tmp_path: Path) -> None:
    db = sq.db_path()
    sq.init_db(db)
    parent_rid = sq.insert_run(db, "start", ["PROJ-2"], None, harness_name="omp", state="running")
    child_rid = sq.insert_run(
        db, "start", ["PROJ-2"], None, harness_name="omp", state="running", parent_run_id=parent_rid
    )

    session_file = tmp_path / "omp-session.jsonl"
    tailer = ActionStreamTailer(
        "omp",
        db_path=db,
        run_id=child_rid,
        session_file=str(session_file),
    )

    session_file.write_text(
        json.dumps({
            "type": "message",
            "timestamp": 1796254196971,
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "Planning test fix"},
                    {"type": "toolCall", "id": "call-1", "name": "bash", "arguments": {"command": "pytest -q"}},
                ],
            },
        }) + "\n",
        encoding="utf-8",
    )
    assert tailer.poll_once() == 2

    with session_file.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "type": "message",
            "message": {
                "role": "toolResult",
                "toolCallId": "call-1",
                "toolName": "bash",
                "isError": False,
                "content": [{"type": "text", "text": "10 passed"}],
            },
        }) + "\n")
        fh.write(json.dumps({
            "type": "message",
            "message": {
                "role": "assistant",
                "content": [{"type": "text", "text": "Fixed and passing."}],
            },
        }) + "\n")
    assert tailer.poll_once() == 2

    # Both parent (web wrapper) and child run see the same events via run_id / step_run_id!
    parent_evs = sq.list_run_events(db, parent_rid)
    child_evs = sq.list_run_events(db, child_rid)
    assert len(parent_evs) == 4
    assert [e["id"] for e in parent_evs] == [e["id"] for e in child_evs]
    payloads = [json.loads(e["payload"]) for e in child_evs]
    assert payloads[0]["type"] == "thinking"
    assert payloads[1]["id"] == "call-1" and payloads[1]["status"] == "running"
    assert payloads[2]["id"] == "call-1" and payloads[2]["status"] == "done"
    assert "10 passed" in payloads[2]["detail"]
    assert payloads[3]["type"] == "response" and payloads[3]["detail"] == "Fixed and passing."


def test_gmd_tailer_forwards_gemdelegate_ndjson_events(isolated_config: Path, tmp_path: Path) -> None:
    db = sq.db_path()
    sq.init_db(db)
    rid = sq.insert_run(db, "start", ["PROJ-3"], None, harness_name="gmd", state="running")

    session_file = tmp_path / "gmd.jsonl"
    events_file = Path(actions_file_for_session(str(session_file)))
    tailer = ActionStreamTailer(
        "gmd",
        db_path=db,
        run_id=rid,
        events_file=str(events_file),
    )

    events_file.write_text(
        json.dumps({
            "ts": "2026-12-27T11:00:00.000Z",
            "id": "think-1",
            "type": "thinking",
            "title": "Analyzing issue #415",
            "subtitle": "",
            "status": "running",
            "detail": "Breaking down requirements",
        }) + "\n"
        + json.dumps({
            "ts": "2026-12-27T11:00:01.000Z",
            "id": "tool-1",
            "type": "tool_call",
            "title": "files_read_batch",
            "subtitle": "src/workagent/cli.py",
            "status": "done",
            "detail": "Read 200 lines",
        }) + "\n",
        encoding="utf-8",
    )
    assert tailer.poll_once() == 2

    # Duplicate event is deduplicated
    with events_file.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "ts": "2026-12-27T11:00:02.000Z",
            "id": "tool-1",
            "type": "tool_call",
            "title": "files_read_batch",
            "subtitle": "src/workagent/cli.py",
            "status": "done",
            "detail": "Read 200 lines",
        }) + "\n")
    assert tailer.poll_once() == 0

    evs = sq.list_run_events(db, rid)
    assert len(evs) == 2
    assert json.loads(evs[0]["payload"])["id"] == "think-1"
    assert json.loads(evs[1]["payload"])["id"] == "tool-1"


def test_watch_and_exec_streams_actions_without_touching_child_output(
    isolated_config: Path, tmp_path: Path,
) -> None:
    db = sq.db_path()
    sq.init_db(db)
    rid = sq.insert_run(db, "start", ["PROJ-4"], None, harness_name="omp", state="running")
    session_file = tmp_path / "term-omp.jsonl"

    # Child script appends an omp toolCall to session_file and prints clean marker to stdout.
    script = tmp_path / "fake_omp.py"
    script.write_text(
        "import json, sys, time\n"
        f"p = {str(session_file)!r}\n"
        "with open(p, 'w', encoding='utf-8') as f:\n"
        "    f.write(json.dumps({'type': 'message', 'message': {'role': 'assistant', 'content': [{'type': 'toolCall', 'id': 'c1', 'name': 'bash', 'arguments': {'command': 'echo ok'}}]}}) + '\\n')\n"
        "time.sleep(0.6)\n"
        "print('CHILD_TTY_CLEAN')\n",
        encoding="utf-8",
    )

    runner = CliRunner()
    res = runner.invoke(
        app,
        [
            "watch-and-exec",
            "--run-id", str(rid),
            "--harness", "omp",
            "--workdir", str(tmp_path),
            "--session-file", str(session_file),
            "--scope-dir", str(tmp_path),
            "--before", "",
            "--",
            sys.executable, str(script),
        ],
    )
    assert res.exit_code == 0
    assert "CHILD_TTY_CLEAN" in res.output
    # No CLI action lines leaked into the interactive child output
    assert "[tool]" not in res.output

    evs = sq.list_run_events(db, rid)
    action_evs = [json.loads(e["payload"]) for e in evs if e["kind"] == "action"]
    assert any(a["id"] == "c1" and a["title"] == "bash" for a in action_evs)


def test_cli_run_watch_and_flow_watch(isolated_config: Path) -> None:
    db = sq.db_path()
    sq.init_db(db)
    rid = sq.insert_run(db, "start", ["PROJ-5"], 0, harness_name="agy", state="finished")
    emitter = ActionEventEmitter(db, rid)
    emitter.emit([
        {"id": "a1", "type": "thinking", "title": "Checking diff", "status": "done", "detail": "Checking diff"},
        {"id": "a2", "type": "tool_call", "title": "pytest", "subtitle": "-q", "status": "done", "detail": "ok"},
    ])

    runner = CliRunner()
    # Human mode
    res = runner.invoke(app, ["run", "watch", f"db-{rid}", "--interval", "0.05"])
    assert res.exit_code == 0
    assert "[thinking] Checking diff" in res.output
    assert "[tool] pytest — -q" in res.output

    # JSON NDJSON mode
    res_json = runner.invoke(app, ["run", "watch", str(rid), "--json", "--interval", "0.05"])
    assert res_json.exit_code == 0
    lines = [json.loads(ln) for ln in res_json.output.strip().splitlines() if ln.strip()]
    assert [ln["id"] for ln in lines] == ["a1", "a2"]

    # Flow watch
    from workagent import store_flows as sf

    flow = sf.create_flow(
        db,
        template_label="quick",
        worktree_ref="PROJ-5",
        effective_steps=[{"kind": "start"}],
    )
    fid = flow["id"]
    sf.update_flow(
        db,
        fid,
        status="done",
        step_results=[{"kind": "start", "status": "ok", "run_id": f"db-{rid}"}],
    )
    res_flow = runner.invoke(app, ["flow", "watch", str(fid), "--interval", "0.05"])
    assert res_flow.exit_code == 0
    assert "[thinking] Checking diff" in res_flow.output
    assert f"flow {fid}: done" in res_flow.output


def test_webapp_replay_and_sse_include_action_events(isolated_config: Path) -> None:
    db = sq.db_path()
    sq.init_db(db)
    rid = sq.insert_run(db, "start", ["PROJ-6"], 0, harness_name="agy", state="finished")
    emitter = ActionEventEmitter(db, rid)
    emitter.emit([
        {"id": "x1", "type": "tool_call", "title": "read_file", "subtitle": "README.md", "status": "done", "detail": "# Hi"},
        {"id": "x2", "type": "response", "title": "Response ready", "status": "done", "detail": "Done!"},
    ])

    client = TestClient(create_app(isolated_config, "127.0.0.1", 8000, {"127.0.0.1", "testserver"}))
    r = client.get(f"/api/runs/db-{rid}")
    assert r.status_code == 200
    data = r.json()
    action_lines = [ln for ln in data["lines"] if ln.get("kind") == "action"]
    assert len(action_lines) == 2
    assert json.loads(action_lines[0]["text"])["title"] == "read_file"
    assert json.loads(action_lines[1]["text"])["detail"] == "Done!"

    # SSE endpoint also streams action events with kind="action"
    sse_res = client.get(f"/api/runs/db-{rid}/events")
    assert sse_res.status_code == 200
    assert '"kind": "action"' in sse_res.text
    assert "read_file" in sse_res.text


def test_normalize_preserves_long_response_and_agy_matches_tool_call_id() -> None:
    long_resp = "A" * 12_000
    resp_ev = normalize_action_event({
        "id": "r1",
        "type": "response",
        "title": "Response ready",
        "status": "done",
        "detail": long_resp,
    })
    assert resp_ev is not None
    assert len(resp_ev["detail"]) == 12_000

    long_tool = "B" * 12_000
    tool_ev = normalize_action_event({
        "id": "t1",
        "type": "tool_call",
        "title": "bash",
        "status": "done",
        "detail": long_tool,
    })
    assert tool_ev is not None
    assert len(tool_ev["detail"]) == 8_000

    parser = AgyActionParser()
    started = parser.parse({
        "step_index": 1,
        "type": "PLANNER_RESPONSE",
        "tool_calls": [
            {"id": "tc-1", "name": "read_file", "args": {"path": "a.py"}},
            {"id": "tc-2", "name": "bash", "args": {"command": "pytest"}},
        ],
    })
    assert [e["id"] for e in started] == ["tc-1", "tc-2"]
    # Out-of-order completion matched by tool_call_id
    out2 = parser.parse({
        "step_index": 2,
        "type": "GENERIC",
        "tool_call_id": "tc-2",
        "status": "DONE",
        "content": "passed",
    })
    assert len(out2) == 1 and out2[0]["id"] == "tc-2" and out2[0]["title"] == "bash"
    out1 = parser.parse({
        "step_index": 3,
        "type": "GENERIC",
        "tool_call_id": "tc-1",
        "status": "DONE",
        "content": "file a",
    })
    assert len(out1) == 1 and out1[0]["id"] == "tc-1" and out1[0]["title"] == "read_file"


def test_flow_watch_polls_running_flow_until_done(isolated_config: Path) -> None:
    import threading
    from workagent import store_flows as sf

    db = sq.db_path()
    sq.init_db(db)
    rid = sq.insert_run(db, "start", ["PROJ-7"], None, harness_name="agy", state="running")
    flow = sf.create_flow(
        db,
        template_label="quick",
        worktree_ref="PROJ-7",
        effective_steps=[{"kind": "start"}],
    )
    fid = flow["id"]
    sf.update_flow(
        db,
        fid,
        status="running",
        step_results=[{"kind": "start", "status": "running", "run_id": f"db-{rid}"}],
    )

    def _finish_soon() -> None:
        time.sleep(0.12)
        ActionEventEmitter(db, rid).emit([
            {"id": "live-1", "type": "tool_call", "title": "pytest", "status": "done", "detail": "ok"},
        ])
        sf.update_flow(db, fid, status="done")

    t = threading.Thread(target=_finish_soon, daemon=True)
    t.start()
    runner = CliRunner()
    res = runner.invoke(app, ["flow", "watch", str(fid), "--interval", "0.05"])
    t.join(timeout=2.0)
    assert res.exit_code == 0, res.output
    assert "[tool] pytest" in res.output
    assert f"flow {fid}: done" in res.output
