"""Web API tests for message-linked runs, filtering, resume, and follow-up (#394)."""
from __future__ import annotations

from fastapi.testclient import TestClient

from workagent import store_messages as sm, store_sqlite as sq, webapp


def _seed(tmp_path, monkeypatch):
    db = tmp_path / "state.db"
    sq.init_db(db)
    monkeypatch.setattr("workagent.store_sqlite.db_path", lambda: db)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO repos (key_ref, path, name) VALUES (?, ?, ?)",
            ("r1", str(tmp_path / "repo1"), "r1"),
        )
    (tmp_path / "repo1").mkdir(exist_ok=True)
    return db


def _make_client(tmp_path):
    static = tmp_path / "static"
    static.mkdir(exist_ok=True)
    app = webapp.create_app(static, "127.0.0.1", 3344, {"127.0.0.1", "testserver", "localhost"})
    return TestClient(app, base_url="http://127.0.0.1:3344")


def test_messages_api_exposes_run_count_latest_run_and_runs_endpoint(tmp_path, monkeypatch):
    db = _seed(tmp_path, monkeypatch)
    mid = "abcdefghij1234567890klmnop"
    sm.create_message(db, message_id=mid, content="prod alert", repos=["r1"])

    transcript = tmp_path / "sess.jsonl"
    transcript.write_text('{"type":"session"}\n')
    rid1 = sq.insert_run(
        db, "message", [f"msg:{mid}"], 0,
        harness_name="omp", file_path=str(transcript),
        metadata={"message_id": mid, "workdir": str(tmp_path / "repo1"), "subcommand": "custom-prompt"},
        state="finished",
    )
    rid2 = sq.insert_run(
        db, "message", [f"msg:{mid}"], 0,
        harness_name="gmd",
        metadata={"message_id": mid, "workdir": str(tmp_path / "repo1"),
                  "chat_url": "https://gemini.google.com/app/xyz789", "subcommand": "draft-reply"},
        state="finished",
    )

    client = _make_client(tmp_path)

    r_list = client.get("/api/messages")
    assert r_list.status_code == 200
    msgs = r_list.json()["messages"]
    assert len(msgs) == 1
    assert msgs[0]["run_count"] == 2
    assert msgs[0]["latest_run"]["id"] == f"db-{rid2}"
    assert msgs[0]["latest_run"]["chat_url"] == "https://gemini.google.com/app/xyz789"
    assert msgs[0]["latest_run"]["workdir"] == str(tmp_path / "repo1")

    r_detail = client.get(f"/api/messages/{mid}")
    assert r_detail.status_code == 200
    assert r_detail.json()["run_count"] == 2
    assert r_detail.json()["latest_run"]["id"] == f"db-{rid2}"

    r_runs = client.get(f"/api/messages/{mid}/runs")
    assert r_runs.status_code == 200
    body = r_runs.json()
    assert body["message_id"] == mid
    assert [r["id"] for r in body["runs"]] == [f"db-{rid2}", f"db-{rid1}"]
    assert body["runs"][1]["transcript_ready"] is True
    assert str(transcript) in body["runs"][1]["resume_command"]

    # Unknown message returns 404
    assert client.get("/api/messages/unknown-ref/runs").status_code == 404

    # /api/runs filtering by ?message= and ?worktree=msg:
    r_by_msg = client.get(f"/api/runs?message={mid}")
    assert r_by_msg.status_code == 200
    assert [r["id"] for r in r_by_msg.json()] == [f"db-{rid2}", f"db-{rid1}"]

    r_by_wt = client.get(f"/api/runs?worktree=msg:{mid}")
    assert r_by_wt.status_code == 200
    assert [r["id"] for r in r_by_wt.json()] == [f"db-{rid2}", f"db-{rid1}"]


def test_message_run_resume_and_follow_up_endpoints(tmp_path, monkeypatch):
    db = _seed(tmp_path, monkeypatch)
    mid = "abcdefghij1234567890klmnop"
    sm.create_message(db, message_id=mid, content="prod alert", repos=["r1"])

    transcript = tmp_path / "sess.jsonl"
    transcript.write_text('{"type":"session"}\n')
    rid = sq.insert_run(
        db, "message", [f"msg:{mid}"], 0,
        harness_name="omp", file_path=str(transcript),
        metadata={"message_id": mid, "workdir": str(tmp_path / "repo1"), "subcommand": "custom-prompt"},
        state="finished",
    )

    opened = {}
    monkeypatch.setattr("workagent.web_runs_routes._open_terminal",
                        lambda wt, sf, ef=None, **kw: opened.update({"wt": wt, "sf": sf}) or 9999)
    spawned = {}
    monkeypatch.setattr("workagent.web_runs_routes._spawn",
                        lambda run, reg: spawned.update({"command": run.command, "args": run.args}))

    client = _make_client(tmp_path)

    headers = {"Origin": "http://127.0.0.1:3344"}
    r_resume = client.post(f"/api/runs/db-{rid}/resume", headers=headers)
    assert r_resume.status_code == 200, r_resume.text
    assert opened["wt"] == str(tmp_path / "repo1")
    assert opened["sf"] == str(transcript)

    r_fu = client.post(
        f"/api/runs/db-{rid}/follow-up",
        json={"prompt": "check logs again", "run_mode": "headless"},
        headers=headers,
    )
    assert r_fu.status_code == 202, r_fu.text
    assert r_fu.json()["message_id"] == mid
    assert spawned["command"] == "message"
    assert spawned["args"][:2] == ["custom-prompt", mid]
    assert "--continue-run" in spawned["args"]
    assert str(rid) in spawned["args"]


def test_unsafe_chat_url_scheme_is_stripped_in_api(tmp_path, monkeypatch):
    db = _seed(tmp_path, monkeypatch)
    mid = "abcdefghij1234567890klmnop"
    sm.create_message(db, message_id=mid, content="xss test", repos=["r1"])
    sq.insert_run(
        db, "message", [f"msg:{mid}"], 0,
        harness_name="gmd",
        metadata={
            "message_id": mid,
            "workdir": str(tmp_path / "repo1"),
            "chat_url": "javascript:alert(1)",
        },
        state="finished",
    )
    client = _make_client(tmp_path)
    msgs = client.get("/api/messages").json()["messages"]
    assert msgs[0]["latest_run"]["chat_url"] is None
    runs = client.get(f"/api/messages/{mid}/runs").json()["runs"]
    assert runs[0]["chat_url"] is None
