"""Tests for /api/pipelines* and /api/pipeline-templates* REST endpoints."""
from __future__ import annotations

from fastapi.testclient import TestClient

from workagent import pipeline_engine, store, webapp


def _client(tmp_path):
    return TestClient(
        webapp.create_app(tmp_path, "127.0.0.1", 3344, ["testserver"]),
        headers={"Origin": "http://testserver"},
    )


def test_pipeline_rest_crud_and_dry_run(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "load_repos", lambda: {"workagent": {"path": "/tmp/wa"}})
    monkeypatch.setattr(pipeline_engine, "spawn_coordinator", lambda pid: 51515)
    c = _client(tmp_path)

    spec = {
        "name": "api-pipe",
        "waves": [
            {
                "name": "w0",
                "items": [
                    {
                        "id": "a",
                        "kind": "action",
                        "action": "sync",
                        "ref": "ynsr/workagent#365",
                    }
                ],
            }
        ],
    }
    r_dry = c.post(
        "/api/pipelines",
        json={"spec": spec, "dry_run": True, "skip_remote_check": True},
    )
    assert r_dry.status_code == 200 and r_dry.json()["ok"] is True

    r_create = c.post(
        "/api/pipelines", json={"spec": spec, "skip_remote_check": True}
    )
    assert r_create.status_code == 201
    pid = r_create.json()["pipeline"]["id"]

    # Non-terminal delete -> 409
    assert c.delete(f"/api/pipelines/{pid}").status_code == 409
    # approve-gate when not waiting_approval -> 409
    assert c.post(f"/api/pipelines/{pid}/approve-gate", json={}).status_code == 409
    # retry fresh_retry + prompt -> 400
    assert (
        c.post(
            f"/api/pipelines/{pid}/retry",
            json={"fresh_retry": True, "prompt": "fix"},
        ).status_code
        == 400
    )

    # Terminal delete succeeds
    store.update_pipeline(pid, status="done")
    assert c.delete(f"/api/pipelines/{pid}").status_code == 200


def test_pipeline_templates_rest_crud(tmp_path):
    c = _client(tmp_path)
    spec = {
        "name": "t1",
        "waves": [
            {
                "name": "w0",
                "items": [
                    {"id": "a", "kind": "action", "action": "sync", "ref": "org/repo#1"}
                ],
            }
        ],
    }
    r1 = c.post("/api/pipeline-templates", json={"name": "T1", "spec": spec})
    assert r1.status_code == 201
    assert c.get("/api/pipeline-templates").status_code == 200
    assert c.get("/api/pipeline-templates/t1").status_code == 200
    assert (
        c.put("/api/pipeline-templates/t1", json={"name": "T1 Updated"}).status_code
        == 200
    )
    assert c.delete("/api/pipeline-templates/t1").status_code == 200
    assert c.get("/api/pipeline-templates/t1").status_code == 404
