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


def test_gmd_action_parser_parses_stream_ndjson_events() -> None:
    parser = GmdActionParser()

    ev_start = parser.parse({
        "type": "start",
        "model": "Neon, Hydrogen",
        "profile": "bs-90",
        "task_id": "abc123",
        "repo_path": "/repo/wt",
        "started_at": "2026-12-29T20:00:00Z",
    })
    assert len(ev_start) == 1
    assert ev_start[0]["id"] == "gmd-start"
    assert ev_start[0]["type"] == "status"
    assert ev_start[0]["status"] == "running"
    assert "bs-90" in ev_start[0]["subtitle"]

    ev_session = parser.parse({
        "type": "session",
        "chat_url": "https://gemini.google.com/app/test123",
        "observed_at": "2026-12-29T20:00:05Z",
    })
    assert [e["id"] for e in ev_session] == ["gmd-start", "gmd-session"]
    assert ev_session[0]["status"] == "done"
    assert ev_session[1]["status"] == "done"
    assert "test123" in ev_session[1]["subtitle"]

    ev_prog1 = parser.parse({
        "type": "progress",
        "task_id": "abc123",
        "progress_percent": 30.0,
        "status_summary": "Inspecting backend pipeline",
        "estimated_remaining_seconds": 180,
    })
    assert len(ev_prog1) == 1
    assert ev_prog1[0]["id"] == "gmd-progress-1"
    assert ev_prog1[0]["status"] == "running"
    assert ev_prog1[0]["title"] == "Inspecting backend pipeline"
    assert "30%" in ev_prog1[0]["subtitle"]
    assert "ETA 180s" in ev_prog1[0]["subtitle"]

    ev_prog2 = parser.parse({
        "type": "progress",
        "task_id": "abc123",
        "progress_percent": 80.0,
        "status_summary": "Running unit tests",
        "estimated_remaining_seconds": 30,
    })
    assert [e["id"] for e in ev_prog2] == ["gmd-progress-1", "gmd-progress-2"]
    assert ev_prog2[0]["status"] == "done"
    assert ev_prog2[1]["status"] == "running"

    ev_done = parser.parse({
        "type": "done",
        "status": "ok",
        "outcome": "completed",
        "summary": "Fixed gmd action extraction and verified tests.",
        "changed_files": ["src/workagent/action_stream.py", "tests/test_action_stream.py"],
        "commands_run": ["uv run pytest -q", "npm test"],
        "elapsed_ms": 42_000,
        "completed_at": "2026-12-29T20:00:42Z",
    })
    by_id = {e["id"]: e for e in ev_done}
    assert by_id["gmd-progress-2"]["status"] == "done"
    assert by_id["gmd-cmd-0"]["type"] == "tool_call"
    assert by_id["gmd-cmd-0"]["subtitle"] == "uv run pytest -q"
    assert by_id["gmd-cmd-1"]["subtitle"] == "npm test"
    assert by_id["gmd-changed-files"]["type"] == "tool_call"
    assert "Modified 2 files" in by_id["gmd-changed-files"]["title"]
    assert by_id["gmd-done"]["status"] == "done"
    assert by_id["gmd-response"]["type"] == "response"
    assert by_id["gmd-response"]["detail"] == "Fixed gmd action extraction and verified tests."

    # Error path transitions active status to error and emits gmd-error
    err_parser = GmdActionParser()
    err_parser.parse({"type": "start", "model": "Neon", "profile": "p1"})
    err_evs = err_parser.parse({"type": "gmd_error", "exit_code": 10, "stderr": "outcome=failed"})
    assert err_evs[0]["id"] == "gmd-start" and err_evs[0]["status"] == "error"
    assert err_evs[1]["status"] == "error"
    assert "exit 10" in err_evs[1]["title"]


def test_gmd_tailer_ingests_session_stream_and_events_file_into_run_events(
    isolated_config: Path, tmp_path: Path,
) -> None:
    db = sq.db_path()
    sq.init_db(db)
    rid = sq.insert_run(db, "start", ["PROJ-441"], None, harness_name="gmd", state="running")

    session_file = tmp_path / "gmd-run.jsonl"
    events_file = Path(actions_file_for_session(str(session_file)))

    tailer = ActionStreamTailer(
        "gmd",
        db_path=db,
        run_id=rid,
        session_file=str(session_file),
        events_file=str(events_file),
    )

    # Write gmd --stream --json records to session_file (without any .actions.jsonl yet!)
    session_file.write_text(
        json.dumps({
            "type": "start",
            "model": "Neon",
            "profile": "bs-90",
            "task_id": "t441",
            "started_at": "2026-12-29T20:00:00Z",
        }) + "\n"
        + json.dumps({
            "type": "session",
            "chat_url": "https://gemini.google.com/app/441abc",
            "observed_at": "2026-12-29T20:00:04Z",
        }) + "\n"
        + json.dumps({
            "type": "progress",
            "task_id": "t441",
            "progress_percent": 50.0,
            "status_summary": "Patching parser",
            "estimated_remaining_seconds": 60,
        }) + "\n",
        encoding="utf-8",
    )
    assert tailer.poll_once() >= 3

    # Also append a DOM action to events_file and done record to session_file
    events_file.write_text(
        json.dumps({
            "ts": "2026-12-29T20:00:10.000Z",
            "id": "dom-think-1",
            "type": "thinking",
            "title": "Checking DOM steps",
            "status": "done",
            "detail": "DOM detail",
        }) + "\n",
        encoding="utf-8",
    )
    with session_file.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "type": "done",
            "status": "ok",
            "outcome": "completed",
            "summary": "All done.",
            "commands_run": ["pytest -q"],
            "changed_files": ["src/workagent/action_stream.py"],
            "completed_at": "2026-12-29T20:00:30Z",
        }) + "\n")
    assert tailer.poll_once() >= 4
    assert tailer.poll_once() == 0

    evs = sq.list_run_events(db, rid)
    assert all(e["kind"] == "action" and e["stream"] == "action" for e in evs)
    payloads = [json.loads(e["payload"]) for e in evs]
    ids = [p["id"] for p in payloads]
    assert "gmd-start" in ids
    assert "gmd-session" in ids
    assert "gmd-progress-1" in ids
    assert "dom-think-1" in ids
    assert "gmd-cmd-0" in ids
    assert "gmd-changed-files" in ids
    assert "gmd-done" in ids
    assert any(p["type"] == "response" and p["detail"] == "All done." for p in payloads)


def test_get_run_backfills_gmd_actions_from_session_file_when_run_events_empty(
    isolated_config: Path, tmp_path: Path,
) -> None:
    db = sq.db_path()
    sq.init_db(db)
    session_file = tmp_path / "historical-gmd.jsonl"
    session_file.write_text(
        json.dumps({
            "type": "start",
            "model": "Neon",
            "profile": "bs-90",
            "started_at": "2026-12-29T19:00:00Z",
        }) + "\n"
        + json.dumps({
            "type": "session",
            "chat_url": "https://gemini.google.com/app/hist441",
            "observed_at": "2026-12-29T19:00:05Z",
        }) + "\n"
        + json.dumps({
            "type": "done",
            "status": "ok",
            "outcome": "completed",
            "summary": "Historical gmd summary.",
            "commands_run": ["uv run pytest -q"],
            "changed_files": ["src/workagent/action_stream.py"],
            "completed_at": "2026-12-29T19:01:00Z",
        }) + "\n",
        encoding="utf-8",
    )
    rid = sq.insert_run(
        db,
        "start",
        ["PROJ-441"],
        0,
        harness_name="gmd",
        file_path=str(session_file),
        state="finished",
    )
    sq.append_run_events(db, rid, [
        {"stream": "system", "kind": "command", "payload": "$ gmd ask --stream --json ..."},
        {"stream": "stderr", "kind": "log", "payload": "[gmd] status=ok outcome=completed"},
    ])

    client = TestClient(create_app(isolated_config, "127.0.0.1", 8000, {"127.0.0.1", "testserver"}))
    resp = client.get(f"/api/runs/db-{rid}")
    assert resp.status_code == 200
    body = resp.json()
    action_lines = [ln for ln in body["lines"] if ln.get("kind") == "action"]
    assert len(action_lines) >= 5
    parsed = [json.loads(ln["text"]) for ln in action_lines]
    assert any(p["id"] == "gmd-session" for p in parsed)
    assert any(p["id"] == "gmd-cmd-0" and p["subtitle"] == "uv run pytest -q" for p in parsed)
    assert any(p["type"] == "response" and p["detail"] == "Historical gmd summary." for p in parsed)


def test_gmd_action_parser_retry_task_error_status_and_delta_error() -> None:
    parser = GmdActionParser()
    ev_t1 = parser.parse({"type": "task", "task_id": "t1", "attempt": 1})
    assert [e["id"] for e in ev_t1] == ["gmd-task"]
    assert ev_t1[0]["status"] == "running"

    # Retry attempt closes prior gmd-task and starts gmd-task-2
    ev_t2 = parser.parse({"type": "task", "task_id": "t1", "attempt": 2})
    assert [(e["id"], e["status"]) for e in ev_t2] == [
        ("gmd-task", "done"),
        ("gmd-task-2", "running"),
    ]

    # Progress closes gmd-task-2
    ev_p = parser.parse({"type": "progress", "progress_percent": 50, "status_summary": "Retrying"})
    assert [(e["id"], e["status"]) for e in ev_p] == [
        ("gmd-task-2", "done"),
        ("gmd-progress-1", "running"),
    ]

    # Done with status="error" and no outcome emits "Task failed"
    ev_done = parser.parse({"type": "done", "status": "error", "summary": "transport error"})
    by_id = {e["id"]: e for e in ev_done}
    assert by_id["gmd-progress-1"]["status"] == "error"
    assert by_id["gmd-done"]["title"] == "Task failed"
    assert by_id["gmd-done"]["status"] == "error"

    # Delta followed by gmd_error closes gmd-response to status="error"
    err_parser = GmdActionParser()
    ev_d = err_parser.parse({"type": "delta", "text": "partial response"})
    assert len(ev_d) == 1 and ev_d[0]["id"] == "gmd-response" and ev_d[0]["status"] == "running"
    ev_err = err_parser.parse({"type": "gmd_error", "exit_code": 1, "stderr": "boom"})
    assert any(e["id"] == "gmd-response" and e["status"] == "error" for e in ev_err)


def test_gmd_tailer_set_session_file_updates_derived_events_file(tmp_path: Path) -> None:
    s1 = tmp_path / "initial.jsonl"
    s2 = tmp_path / "rescoped.jsonl"
    tailer = ActionStreamTailer("gmd", session_file=str(s1))
    assert tailer.events_file == actions_file_for_session(str(s1))

    tailer.set_session_file(str(s2))
    assert tailer.events_file == actions_file_for_session(str(s2))
    assert tailer._tailer.path == Path(actions_file_for_session(str(s2)))
    assert tailer._secondary_tailer is not None and tailer._secondary_tailer.path == s2

    # Explicitly custom events_file is preserved across set_session_file()
    custom_ef = tmp_path / "custom.actions.jsonl"
    tailer_custom = ActionStreamTailer("gmd", session_file=str(s1), events_file=str(custom_ef))
    tailer_custom.set_session_file(str(s2))
    assert tailer_custom.events_file == str(custom_ef)


def test_gmd_legacy_sessions_path_backfill_and_sse_preserves_action_kind(
    isolated_config: Path,
) -> None:
    db = sq.db_path()
    sq.init_db(db)
    runs_sf = sq.runs_dir() / "gmd" / "legacy-run.jsonl"
    runs_sf.parent.mkdir(parents=True, exist_ok=True)
    runs_sf.write_text(
        json.dumps({"type": "start", "model": "Neon", "profile": "bs-90"}) + "\n"
        + json.dumps({"type": "done", "status": "ok", "outcome": "completed", "summary": "Legacy ok"}) + "\n",
        encoding="utf-8",
    )
    # Record legacy sessions/ path in DB (before sessions/ -> runs/ rename)
    legacy_path = isolated_config / "sessions" / "gmd" / "legacy-run.jsonl"
    rid = sq.insert_run(
        db,
        "start",
        ["PROJ-441"],
        0,
        harness_name="gmd",
        file_path=str(legacy_path),
        state="finished",
    )

    client = TestClient(create_app(isolated_config, "127.0.0.1", 8000, {"127.0.0.1", "testserver"}))
    resp = client.get(f"/api/runs/db-{rid}")
    assert resp.status_code == 200
    action_lines = [ln for ln in resp.json()["lines"] if ln.get("kind") == "action"]
    assert len(action_lines) >= 3

    # SSE stream for a run with zero run_events preserves kind="action" on backfilled lines
    sse_res = client.get(f"/api/runs/db-{rid}/events")
    assert sse_res.status_code == 200
    raw_stream = sse_res.text
    assert '"kind": "action"' in raw_stream or '"kind":"action"' in raw_stream
