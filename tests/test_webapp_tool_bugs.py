"""Tests for /api/tool-bugs REST endpoints and pipeline_read enrichment (#367)."""
from __future__ import annotations

from fastapi.testclient import TestClient

from workagent import pipeline_read, store_pipelines, store_tool_bugs, webapp


def _client(tmp_path) -> TestClient:
    return TestClient(
        webapp.create_app(tmp_path, "127.0.0.1", 3344, ["testserver"]),
        headers={"Origin": "http://testserver"},
    )


def test_list_get_and_404_tool_bugs(isolated_config, tmp_path):
    client = _client(tmp_path)
    assert client.get("/api/tool-bugs").status_code == 200
    assert client.get("/api/tool-bugs/bug_missing").status_code == 404

    bug = store_tool_bugs.create_tool_bug(
        tool_name="gitsmith",
        target_repo="ynsr/gitsmith",
        title="crash",
        fingerprint="gitsmith:x:1",
        status="filed",
        issue_ref="github:ynsr/gitsmith#1",
        pipeline_id="pipe_xyz",
        pipeline_item_id="i1",
    )
    listed = client.get("/api/tool-bugs?pipeline_id=pipe_xyz").json()
    assert listed["count"] == 1
    assert listed["tool_bugs"][0]["id"] == bug["id"]

    shown = client.get(f"/api/tool-bugs/{bug['id']}").json()
    assert shown["tool_bug"]["id"] == bug["id"]


def test_post_auto_fix_returns_409_on_guardrail(isolated_config, tmp_path):
    client = _client(tmp_path)
    bug = store_tool_bugs.create_tool_bug(
        tool_name="gitsmith",
        target_repo="ynsr/gitsmith",
        title="unregistered",
        fingerprint="gitsmith:x:2",
        status="filed",
        issue_ref="github:ynsr/gitsmith#2",
    )
    resp = client.post(f"/api/tool-bugs/{bug['id']}/auto-fix", json={})
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "skipped_not_allowed"


def test_pipeline_read_enriches_tool_bugs_without_flow_or_run(isolated_config):
    pipe = store_pipelines.create_pipeline(
        name="p",
        spec={},
        waves=[{"wave_index": 0, "name": "w0"}],
        items=[{"item_id": "item_1", "wave_index": 0, "kind": "action", "ref": "r"}],
        edges=[],
        auto_fix_tool_bugs=True,
    )
    store_tool_bugs.create_tool_bug(
        tool_name="workagent",
        target_repo="ynsr/workagent",
        title="pre-start failure",
        fingerprint="workagent:pre:1",
        status="filed",
        issue_ref="github:ynsr/workagent#367",
        issue_url="https://github.com/ynsr/workagent/issues/367",
        issue_number=367,
        pipeline_id=pipe["id"],
        pipeline_item_id="item_1",
    )
    detail = pipeline_read.enrich_pipeline_detail(pipe)
    assert detail["auto_fix_tool_bugs"] is True
    assert len(detail["tool_bugs"]) == 1
    assert len(detail["items"][0]["tool_bugs"]) == 1
    assert detail["items"][0]["tool_bugs"][0]["issue_number"] == 367
