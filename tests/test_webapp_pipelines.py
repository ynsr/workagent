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


def test_list_pipelines_enrichment_and_parent_run_filter(tmp_path):
    c = _client(tmp_path)
    p1 = store.create_pipeline(
        name="parented",
        spec={"name": "parented", "waves": []},
        waves=[
            {"wave_index": 0, "name": "w0"},
            {"wave_index": 1, "name": "w1"},
        ],
        items=[
            {"item_id": "a", "wave_index": 0, "kind": "action", "ref": "r1", "repo_key": "org/b"},
            {"item_id": "b", "wave_index": 1, "kind": "action", "ref": "r2", "repo_key": "org/a"},
        ],
        edges=[],
        parent_run_id=42,
    )
    store.create_pipeline(
        name="other",
        spec={"name": "other", "waves": []},
        waves=[{"wave_index": 0, "name": "w0"}],
        items=[],
        edges=[],
        parent_run_id=99,
    )
    store.update_pipeline_wave(p1["id"], 0, status="done")
    store.update_pipeline_item(p1["id"], "a", status="done")
    store.update_pipeline_item(p1["id"], "b", status="running")

    resp = c.get("/api/pipelines?parent_run_id=42")
    assert resp.status_code == 200
    rows = resp.json()["pipelines"]
    assert len(rows) == 1
    row = rows[0]
    assert row["wave_count"] == 2
    assert row["completed_waves"] == 1
    assert row["item_count"] == 2
    assert row["done_items"] == 1
    assert row["running_items"] == 1
    assert row["failed_items"] == 0
    assert row["repos"] == ["org/a", "org/b"]


def test_get_pipeline_detail_handles_missing_foreign_refs(tmp_path):
    c = _client(tmp_path)
    p = store.create_pipeline(
        name="dangling",
        spec={"name": "dangling", "waves": []},
        waves=[{"wave_index": 0, "name": "w0"}],
        items=[{"item_id": "a", "wave_index": 0, "kind": "flow", "ref": "r1"}],
        edges=[],
        parent_run_id=99999,
    )
    store.update_pipeline_item(p["id"], "a", flow_id=99999, run_id=99999)

    resp = c.get(f"/api/pipelines/{p['id']}")
    assert resp.status_code == 200
    detail = resp.json()["pipeline"]
    assert detail["parent_run"] is None
    assert detail["items"][0]["flow"] is None
    assert detail["items"][0]["run"] is None


def test_get_pipeline_detail_enriches_flow_and_run(tmp_path):
    from workagent import store_sqlite as sq

    c = _client(tmp_path)
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        cur = conn.execute(
            "INSERT INTO runs (command, args, state, worktree_ref, harness_name, session_type, metadata, created_at) "
            "VALUES ('orchestrate', '[]', 'running', NULL, 'omp', 'acp', '{\"conversation_id\": \"conv-parent\"}', '2026-12-25T00:00:00Z')"
        )
        parent_rid = int(cur.lastrowid)
        cur2 = conn.execute(
            "INSERT INTO runs (command, args, state, worktree_ref, harness_name, session_type, metadata, created_at) "
            "VALUES ('review', '[]', 'finished', NULL, 'omp', 'headless', '{\"conversation_id\": \"conv-item\"}', '2026-12-25T00:01:00Z')"
        )
        item_rid = int(cur2.lastrowid)
        cur3 = conn.execute(
            "INSERT INTO flows (template_label, worktree_ref, repo_snapshot, status, current_step, step_results, created_at, modified_at) "
            "VALUES ('impl', 'gh:org/repo#1', '{}', 'running', 0, '[]', '2026-12-25T00:00:30Z', '2026-12-25T00:00:30Z')"
        )
        fid = int(cur3.lastrowid)
        conn.commit()

    p = store.create_pipeline(
        name="enriched",
        spec={"name": "enriched", "waves": []},
        waves=[{"wave_index": 0, "name": "w0"}],
        items=[{"item_id": "a", "wave_index": 0, "kind": "flow", "ref": "r1"}],
        edges=[],
        parent_run_id=parent_rid,
    )
    store.update_pipeline_item(p["id"], "a", flow_id=fid, run_id=item_rid)

    resp = c.get(f"/api/pipelines/{p['id']}")
    assert resp.status_code == 200
    detail = resp.json()["pipeline"]
    assert detail["parent_run"]["id"] == parent_rid
    assert detail["parent_run"]["command"] == "orchestrate"
    assert detail["items"][0]["run"]["id"] == item_rid
    assert detail["items"][0]["run"]["conversation_id"] == "conv-item"
    assert detail["items"][0]["flow"]["id"] == fid
    assert "step_attempts" in detail["items"][0]["flow"]


def test_pipeline_log_missing_existing_and_404(tmp_path):
    from workagent import pipeline_outputs

    c = _client(tmp_path)
    assert c.get("/api/pipelines/pipe_missing/log").status_code == 404

    p = store.create_pipeline(
        name="logtest",
        spec={"name": "logtest", "waves": []},
        waves=[],
        items=[],
        edges=[],
    )
    r0 = c.get(f"/api/pipelines/{p['id']}/log")
    assert r0.status_code == 200
    assert r0.json() == {"pipeline_id": p["id"], "lines": [], "truncated": False, "exists": False}

    log_path = pipeline_outputs.pipeline_log_path(p["id"])
    log_path.write_text("\n".join(f"line-{i}" for i in range(10)) + "\n", encoding="utf-8")
    r1 = c.get(f"/api/pipelines/{p['id']}/log?tail=3")
    assert r1.status_code == 200
    body = r1.json()
    assert body["exists"] is True
    assert body["truncated"] is True
    assert body["lines"] == ["line-7", "line-8", "line-9"]


def test_parse_spec_json_yaml_and_errors(tmp_path):
    c = _client(tmp_path)
    yaml_text = (
        "name: demo\n"
        "waves:\n"
        "  - name: w0\n"
        "    items:\n"
        "      - id: a\n"
        "        kind: action\n"
        "        action: review\n"
        "        ref: org/repo#1\n"
    )
    r_ok = c.post("/api/pipelines/parse-spec", json={"text": yaml_text})
    assert r_ok.status_code == 200
    assert r_ok.json()["normalized"]["name"] == "demo"

    r_json = c.post(
        "/api/pipelines/parse-spec",
        json={"text": '{"name": "jdemo", "waves": [{"name": "w0", "items": [{"id": "a", "kind": "action", "action": "sync", "ref": "org/repo#1"}]}]}'},
    )
    assert r_json.status_code == 200
    assert r_json.json()["normalized"]["name"] == "jdemo"

    assert c.post("/api/pipelines/parse-spec", json={"text": ""}).status_code == 400
    assert c.post("/api/pipelines/parse-spec", json={"text": ":::bad:::"}).status_code == 400
    assert c.post("/api/pipelines/parse-spec", json={"text": "- a\n- b\n"}).status_code == 400
