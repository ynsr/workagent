"""Regression tests for issue #404:
1. Sub-runs persist full executed command/args, model_id, and effort.
2. gmd terminal/preview sub-runs capture chat_url + session_file so Open in Gemini Web
   and Resume session buttons appear on RunDetail.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient

from workagent import backend, cli_core, cli_flow_run, cli_harness, store, store_sqlite as sq
from workagent.gmd_harness import GmdHarness
from workagent.webapp import create_app


def _make_client(tmp_path: Path) -> TestClient:
    app = create_app(
        host="127.0.0.1",
        port=3344,
        static_dir=tmp_path / "static",
        allowed_hosts={"testserver", "127.0.0.1:3344"},
    )
    return TestClient(app)


def _write_gmd_session(
    sessions_dir: Path,
    profile: str,
    workdir: str,
    chat_url: str,
    *,
    model: str = "Neon",
    ui_mode: str = "task",
    updated_at: str = "2026-12-27T10:00:00Z",
) -> Path:
    sessions_dir.mkdir(parents=True, exist_ok=True)
    norm_repo = str(Path(workdir).expanduser().resolve()) if workdir else ""
    digest = hashlib.sha256(f"{profile}\0{norm_repo}".encode()).hexdigest()[:16]
    p = sessions_dir / f"{profile}-{digest}.json"
    p.write_text(
        json.dumps({
            "chat_url": chat_url,
            "mentioned_app": "@Gembridge",
            "task_mode": ui_mode != "chat",
            "ui_mode": ui_mode,
            "model": model,
            "updated_at": updated_at,
        }),
        encoding="utf-8",
    )
    return p


def test_terminal_preview_subrun_records_full_cli_args_and_model(tmp_path, monkeypatch):
    db = sq.db_path()
    sq.init_db(db)
    parent_id = sq.insert_run(
        db,
        "message",
        [
            "custom-prompt", "https://mm.example/pl/abc",
            "--prompt", "check logs", "--repo", "projectx",
            "--harness", "gmd", "--model", "Neon", "--terminal", "--yes",
        ],
        None,
        state="running",
        metadata={"origin": "web-run"},
        model_id="Neon",
    )
    monkeypatch.setenv("WORKAGENT_RUN_ID", str(parent_id))
    cli_core._CLI_ARGV[:] = [
        "message", "custom-prompt", "https://mm.example/pl/abc",
        "--prompt", "check logs", "--repo", "projectx",
        "--harness", "gmd", "--model", "Neon", "--terminal", "--yes",
    ]
    spawned: list[tuple[str, str]] = []
    monkeypatch.setattr(cli_harness, "spawn_in_terminal", lambda cmd, cwd: spawned.append((cmd, cwd)) or 4242)

    repo_dir = tmp_path / "projectx"
    repo_dir.mkdir()
    result: dict = {"command": "message", "session_metadata": {"message_id": "abc"}}
    cli_harness._run_harness(
        "gmd",
        "check logs",
        "",
        str(repo_dir),
        no_tty=False,
        launch=False,
        result=result,
        json_output=True,
        run_key=None,
        session_file=None,
        terminal=True,
        model="Neon",
        effort=None,
    )

    child_id = result["run_id"]
    assert child_id and child_id != parent_id
    row = sq.get_run(db, child_id, include_deleted_worktrees=True)
    assert row is not None
    assert row["parent_run_id"] == parent_id
    assert row["command"] == "message"
    assert row["args"] == [
        "custom-prompt", "https://mm.example/pl/abc",
        "--prompt", "check logs", "--repo", "projectx",
        "--harness", "gmd", "--model", "Neon", "--terminal", "--yes",
    ]
    assert row["model_id"] == "Neon"
    assert spawned and "watch-and-exec" in spawned[0][0]


def test_record_preview_run_never_collapses_unlinked_key_to_empty_string_arg():
    db = sq.db_path()
    sq.init_db(db)

    rid = cli_harness.record_preview_run(
        "unlinked-target",
        "release",
        "PROMPT",
        "gmd",
        "harness command: gmd ask PROMPT",
        model_id="Neon",
        effort="high",
    )
    assert rid is not None
    row = sq.get_run(db, rid, include_deleted_worktrees=True)
    assert row is not None
    assert row["worktree_ref"] == ""
    assert row["args"] == ["unlinked-target"]
    assert row["model_id"] == "Neon"
    assert row["effort"] == "high"

    rid_empty = cli_harness.record_preview_run(
        "",
        "message",
        "PROMPT",
        "gmd",
        "harness command: gmd ask PROMPT",
    )
    assert rid_empty is not None
    row_empty = sq.get_run(db, rid_empty, include_deleted_worktrees=True)
    assert row_empty is not None
    assert row_empty["args"] == []


def test_preview_and_headless_child_runs_preserve_full_args_and_subcommands(tmp_path, monkeypatch):
    db = sq.db_path()
    sq.init_db(db)
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()

    # 1. Preview of multi-word command ("prodtest plan") normalizes command + args
    cli_core._CLI_ARGV[:] = [
        "prodtest", "plan", "projectx", "--harness", "gmd", "--model", "Neon",
    ]
    prev_result: dict = {"command": "prodtest plan", "key": "projectx"}
    cli_harness._run_harness(
        "gmd",
        "plan it",
        "",
        str(repo_dir),
        no_tty=False,
        launch=False,
        result=prev_result,
        json_output=True,
        run_key="projectx",
        run_mode="preview",
        model="Neon",
    )
    prev_row = sq.get_run(db, prev_result["run_id"], include_deleted_worktrees=True)
    assert prev_row is not None
    assert prev_row["command"] == "prodtest"
    assert prev_row["args"] == ["plan", "projectx", "--harness", "gmd", "--model", "Neon"]
    assert prev_row["session_type"] == "prodtest_plan"
    assert prev_row["model_id"] == "Neon"

    # 2. Non-preview child run (cli_harness.py:630 path) preserves all passed CLI flags
    cli_core._CLI_ARGV[:] = [
        "adhoc", "github:o/r#1", "--prompt", "check status",
        "--harness", "gmd", "--model", "Neon", "--launch", "--yes",
    ]
    def _fake_launch(*a, **kw):
        sf = kw.get("session_file")
        if sf:
            Path(sf).parent.mkdir(parents=True, exist_ok=True)
            Path(sf).write_text(
                json.dumps({"type": "done", "status": "ok", "outcome": "completed", "summary": "ok"}) + "\n",
                encoding="utf-8",
            )
        return 0

    monkeypatch.setattr(backend, "launch", _fake_launch)
    exec_result: dict = {"command": "adhoc", "key": "github:o/r#1"}
    cli_harness._run_harness(
        "gmd",
        "check status",
        str(repo_dir),
        str(repo_dir),
        no_tty=False,
        launch=True,
        result=exec_result,
        json_output=True,
        run_key="github:o/r#1",
        model="Neon",
    )
    rows = sq.list_runs(db, include_deleted_worktrees=True)
    adhoc_rows = [r for r in rows if r["command"] == "adhoc"]
    assert adhoc_rows
    assert adhoc_rows[0]["args"] == [
        "github:o/r#1", "--prompt", "check status",
        "--harness", "gmd", "--model", "Neon", "--launch", "--yes",
    ]
    assert adhoc_rows[0]["model_id"] == "Neon"


def test_flow_step_command_info_and_begin_step_run_preserve_flags_and_model():
    db = sq.db_path()
    sq.init_db(db)

    cmd, args, stype = cli_flow_run._step_command_info(
        "start",
        "https://github.com/o/r/issues/42",
        config={
            "repo": "r",
            "harness": "gmd",
            "model": "Neon",
            "effort": "high",
            "plan": True,
        },
    )
    assert cmd == "start"
    assert stype == "start"
    assert args[0] == "https://github.com/o/r/issues/42"
    assert "--repo" in args and "r" in args
    assert "--harness" in args and "gmd" in args
    assert "--model" in args and "Neon" in args
    assert "--effort" in args and "high" in args
    assert "--plan" in args
    assert "--launch" in args

    cmd_t, args_t, _ = cli_flow_run._step_command_info(
        "review",
        "github:o/r#42",
        config={"harness": "agy", "model": "opus", "terminal": True},
    )
    assert cmd_t == "review"
    assert "--terminal" in args_t
    assert "--launch" not in args_t

    flow = store.create_flow(
        template_label="test-flow",
        worktree_ref="",
        effective_steps=[{"kind": "start", "config": {"harness": "gmd", "model": "Neon"}}],
    )
    rid = cli_flow_run._begin_step_run(
        fid=int(flow["id"]),
        flow_key="",
        kind="start",
        banner="### step 0 (start)",
        cmd_target="https://github.com/o/r/issues/42",
        config={"harness": "gmd", "model": "Neon", "effort": "medium", "repo": "r"},
        harness_name="gmd",
    )
    assert rid > 0
    row = sq.get_run(db, rid, include_deleted_worktrees=True)
    assert row is not None
    assert row["command"] == "start"
    assert row["args"][0] == "https://github.com/o/r/issues/42"
    assert "--model" in row["args"] and "Neon" in row["args"]
    assert row["harness_name"] == "gmd"
    assert row["model_id"] == "Neon"
    assert row["effort"] == "medium"


def test_gmd_watch_transcript_persists_chat_url_and_session_file_for_run_detail(tmp_path, monkeypatch):
    db = sq.db_path()
    sq.init_db(db)
    workdir = tmp_path / "projectx"
    workdir.mkdir()
    gmd_cfg = tmp_path / "gmd-cfg"
    monkeypatch.setenv("GEMDELEGATE_CONFIG_DIR", str(gmd_cfg))

    # Pre-existing session for another repo must not be picked
    _write_gmd_session(
        gmd_cfg / "sessions",
        "bs-90",
        str(tmp_path / "other-repo"),
        "https://gemini.google.com/app/oldother0000",
    )

    parent_id = sq.insert_run(
        db,
        "message",
        ["custom-prompt", "https://mm/p1", "--harness", "gmd", "--model", "Neon", "--terminal"],
        0,
        state="finished",
        harness_name="gmd",
        metadata={"origin": "web-run", "workdir": str(workdir)},
        model_id="Neon",
    )
    child_id = sq.insert_run(
        db,
        "message",
        ["custom-prompt", "https://mm/p1", "--harness", "gmd", "--model", "Neon", "--terminal"],
        0,
        state="preview",
        harness_name="gmd",
        parent_run_id=parent_id,
        metadata={"origin": "preview", "workdir": str(workdir)},
        model_id="Neon",
    )

    scope_dir = sq.runs_dir() / "gmd"
    scope_dir.mkdir(parents=True, exist_ok=True)
    stop = threading.Event()
    harness = GmdHarness()
    launched_at = time.time()

    def _mint_later():
        time.sleep(0.15)
        _write_gmd_session(
            gmd_cfg / "sessions",
            "bs-90",
            str(workdir),
            "https://gemini.google.com/app/abc123def456",
            model="Neon",
        )
        time.sleep(1.2)
        stop.set()

    writer = threading.Thread(target=_mint_later, daemon=True)
    writer.start()
    harness.watch_transcript(
        str(workdir),
        scope_dir,
        None,
        child_id,
        db,
        session_file="",
        launched_at=launched_at,
        stop_event=stop,
    )
    writer.join(timeout=5.0)

    child_row = sq.get_run(db, child_id, include_deleted_worktrees=True)
    assert child_row is not None
    assert child_row["metadata"].get("chat_url") == "https://gemini.google.com/app/abc123def456"
    assert child_row["metadata"].get("conversation_id") == "https://gemini.google.com/app/abc123def456"
    assert child_row["file_path"] and Path(child_row["file_path"]).is_file()

    # Parent web-run wrapper row is also backfilled
    parent_row = sq.get_run(db, parent_id, include_deleted_worktrees=True)
    assert parent_row is not None
    assert parent_row["metadata"].get("chat_url") == "https://gemini.google.com/app/abc123def456"
    assert parent_row["file_path"] == child_row["file_path"]

    # RunDetail API returns chat_url, session_file, transcript_ready, resume_command, and full args
    client = _make_client(tmp_path)
    resp = client.get(f"/api/runs/db-{child_id}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["chat_url"] == "https://gemini.google.com/app/abc123def456"
    assert data["session_file"] == child_row["file_path"]
    assert data["transcript_ready"] is True
    assert "--chat-url https://gemini.google.com/app/abc123def456 --continue" in data["resume_command"]
    assert data["args"] == [
        "custom-prompt", "https://mm/p1", "--harness", "gmd", "--model", "Neon", "--terminal",
    ]
    assert data["model_id"] == "Neon"


def test_start_terminal_wraps_watch_and_exec_when_preview_has_empty_session_file(tmp_path, monkeypatch):
    from workagent import webapp as _w

    db = sq.db_path()
    sq.init_db(db)
    workdir = tmp_path / "projectx"
    workdir.mkdir()

    rid = sq.insert_run(
        db,
        "message",
        ["custom-prompt", "https://mm/p1", "--harness", "gmd"],
        0,
        state="preview",
        harness_name="gmd",
        file_path="",
        metadata={"origin": "preview", "workdir": str(workdir)},
        output=["harness command: gmd ask 'hello'"],
    )

    opened: list[tuple[str, str]] = []
    monkeypatch.setattr(_w, "_open_terminal_command", lambda cmd, cwd: opened.append((cmd, cwd)) or 9999)

    client = _make_client(tmp_path)
    resp = client.post(f"/api/runs/db-{rid}/start-terminal")
    assert resp.status_code == 200
    assert opened
    assert "watch-and-exec" in opened[0][0]
    assert f"--run-id {rid}" in opened[0][0]
    assert "--harness gmd" in opened[0][0]


def test_find_gmd_session_ignores_concurrent_other_repo_session(tmp_path):
    from workagent import gmd_helpers as gh

    sessions_dir = tmp_path / "sessions"
    target_repo = tmp_path / "repo-a"
    other_repo = tmp_path / "repo-b"
    target_repo.mkdir()
    other_repo.mkdir()

    snap = gh.snapshot_gmd_sessions(sessions_dir=sessions_dir)
    since = time.time()

    # Another repo mints a brand-new session AFTER since while repo-a has none yet.
    _write_gmd_session(
        sessions_dir,
        "bs-90",
        str(other_repo),
        "https://gemini.google.com/app/otherrepo999",
    )
    assert (
        gh.find_gmd_session_for_workdir(
            str(target_repo), since, snapshot=snap, sessions_dir=sessions_dir
        )
        is None
    )

    # Once repo-a mints its own session, it is matched cleanly.
    _write_gmd_session(
        sessions_dir,
        "bs-90",
        str(target_repo),
        "https://gemini.google.com/app/targetrepo111",
    )
    found = gh.find_gmd_session_for_workdir(
        str(target_repo), since, snapshot=snap, sessions_dir=sessions_dir
    )
    assert found is not None
    assert found["chat_url"] == "https://gemini.google.com/app/targetrepo111"


def test_gmd_watch_transcript_retries_after_transient_db_error(tmp_path, monkeypatch):
    db = sq.db_path()
    sq.init_db(db)
    workdir = tmp_path / "projectx"
    workdir.mkdir()
    gmd_cfg = tmp_path / "gmd-cfg"
    monkeypatch.setenv("GEMDELEGATE_CONFIG_DIR", str(gmd_cfg))

    rid = sq.insert_run(
        db,
        "message",
        ["custom-prompt", "https://mm/p1", "--harness", "gmd", "--terminal"],
        0,
        state="preview",
        harness_name="gmd",
        metadata={"origin": "preview", "workdir": str(workdir)},
    )
    scope_dir = sq.runs_dir() / "gmd"
    scope_dir.mkdir(parents=True, exist_ok=True)
    launched_at = time.time()
    orig_set_meta = sq.set_run_metadata
    attempts = {"n": 0}

    def _flaky_set_meta(*a, **kw):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("sqlite busy")
        return orig_set_meta(*a, **kw)

    monkeypatch.setattr(sq, "set_run_metadata", _flaky_set_meta)
    stop = threading.Event()

    def _mint_and_stop():
        time.sleep(0.15)
        _write_gmd_session(
            gmd_cfg / "sessions",
            "bs-90",
            str(workdir),
            "https://gemini.google.com/app/retryok777",
        )
        time.sleep(2.3)
        stop.set()

    t = threading.Thread(target=_mint_and_stop, daemon=True)
    t.start()
    GmdHarness().watch_transcript(
        str(workdir),
        scope_dir,
        None,
        rid,
        db,
        session_file="",
        launched_at=launched_at,
        stop_event=stop,
    )
    t.join(timeout=5.0)

    assert attempts["n"] >= 2
    row = sq.get_run(db, rid, include_deleted_worktrees=True)
    assert row is not None
    assert row["metadata"].get("chat_url") == "https://gemini.google.com/app/retryok777"
    assert row["file_path"] and Path(row["file_path"]).is_file()
