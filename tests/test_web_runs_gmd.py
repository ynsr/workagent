"""Tests for Gemini Web `chat_url` and `gmd_result` enrichment on GET /api/runs/{id}."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from workagent import store, store_sqlite as sq, webapp
from workagent.gmd_helpers import extract_gmd_run_details


def test_extract_gmd_run_details_parses_done_event_and_validates_url(tmp_path: Path) -> None:
    transcript = tmp_path / "run.jsonl"
    transcript.write_text(
        json.dumps({"type": "start", "task_id": "t1"}) + "\n"
        + json.dumps({
            "type": "done",
            "status": "ok",
            "outcome": "completed",
            "summary": "Updated parser",
            "changed_files": ["src/a.py", "tests/test_a.py"],
            "commands_run": ["pytest -q"],
            "chat_url": "https://gemini.google.com/app/xyz",
            "task_id": "t1",
        }) + "\n",
        encoding="utf-8",
    )
    url, res = extract_gmd_run_details(str(transcript), metadata={})
    assert url == "https://gemini.google.com/app/xyz"
    assert res == {
        "outcome": "completed",
        "status": "ok",
        "summary": "Updated parser",
        "changed_files": ["src/a.py", "tests/test_a.py"],
        "commands_run": ["pytest -q"],
        "task_id": "t1",
    }


def test_extract_gmd_run_details_rejects_non_http_url() -> None:
    url, res = extract_gmd_run_details(None, metadata={"chat_url": "javascript:alert(1)"})
    assert url == ""
    assert res is None


def test_get_run_enriches_persisted_gmd_run_and_omits_for_non_gmd(tmp_path: Path, isolated_config) -> None:
    db = sq.db_path()
    sq.init_db(db)
    wt = tmp_path / "wt"
    wt.mkdir()
    store.record_link("branch:feat-269", {"worktree": str(wt), "branch": "feat-269", "repo": "o/r"})

    transcript = tmp_path / "gmd-run.jsonl"
    transcript.write_text(
        json.dumps({
            "type": "done",
            "status": "ok",
            "outcome": "completed",
            "summary": "Done!",
            "changed_files": ["src/a.py"],
            "commands_run": ["pytest -q"],
            "chat_url": "https://gemini.google.com/app/run269",
            "task_id": "task-9",
        }) + "\n",
        encoding="utf-8",
    )
    gmd_run_id = sq.insert_run(
        db,
        command="start",
        args=["o/r#269"],
        worktree_ref="branch:feat-269",
        harness_name="gmd",
        file_path=str(transcript),
        state="finished",
    )
    agy_run_id = sq.insert_run(
        db,
        command="start",
        args=["o/r#269"],
        worktree_ref="branch:feat-269",
        harness_name="agy",
        state="finished",
    )

    app = webapp.create_app(
        host="127.0.0.1",
        port=3344,
        static_dir=tmp_path / "static",
        allowed_hosts={"testserver", "127.0.0.1:3344"},
    )
    client = TestClient(app)

    r_gmd = client.get(f"/api/runs/db-{gmd_run_id}")
    assert r_gmd.status_code == 200
    body = r_gmd.json()
    assert body["chat_url"] == "https://gemini.google.com/app/run269"
    assert body["gmd_result"] == {
        "outcome": "completed",
        "status": "ok",
        "summary": "Done!",
        "changed_files": ["src/a.py"],
        "commands_run": ["pytest -q"],
        "task_id": "task-9",
    }

    r_agy = client.get(f"/api/runs/db-{agy_run_id}")
    assert r_agy.status_code == 200
    agy_body = r_agy.json()
    assert "chat_url" not in agy_body
    assert "gmd_result" not in agy_body

    # List endpoint must NOT include chat_url or gmd_result
    r_list = client.get("/api/runs")
    assert r_list.status_code == 200
    for item in r_list.json():
        assert "chat_url" not in item
        assert "gmd_result" not in item
