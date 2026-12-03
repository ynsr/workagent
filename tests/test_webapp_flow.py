"""Web flow endpoints: templates list/detail + flows filter (Task 3)."""

from __future__ import annotations

from tests.webapp_helpers import client  # noqa: F401 (pytest fixture)
from workagent import store
from workagent.webapp import _target_for, _validate_args


def test_flow_endpoints_list_templates(client):
    store.create_template(name="Full", label="full",
                          steps='[{"kind": "start"}]')
    body = client.get("/api/flow-templates").json()
    assert [t["label"] for t in body["templates"]] == ["full"]
    detail = client.get("/api/flow-templates/full").json()
    assert detail["name"] == "Full"
    assert client.get("/api/flow-templates/nope").status_code == 404


def test_flow_endpoints_filter_by_worktree(client):
    store.create_template(name="Full", label="full",
                          steps='[{"kind": "start"}]')
    store.create_flow(template_label="full", worktree_ref="jira:IPG-1")
    store.create_flow(template_label="full", worktree_ref="jira:IPG-2")
    body = client.get("/api/flows").json()
    assert len(body["flows"]) == 2
    scoped = client.get("/api/flows", params={"worktree": "jira:IPG-1"}).json()
    assert [f["worktree_ref"] for f in scoped["flows"]] == ["jira:IPG-1"]


def test_flow_run_validates_and_targets(client):
    _validate_args("flow", ["run", "full", "IPG-1", "--dry-run"])
    assert _target_for("flow", ["run", "full", "IPG-1"]) == "flow:full:IPG-1"
    _validate_args("flow", ["template", "list"])


def test_flow_template_mutations_require_confirm(client, monkeypatch):
    """F2: template delete is confirm-gated; add is a plain row write.

    Regression mirror of the action-add bug: blanket confirm on the whole
    command blocked template add without confirm:true. Only run/delete
    need the gate now.
    """
    from tests.webapp_helpers import _stub_spawn
    _stub_spawn(monkeypatch)
    store.create_template(name="Full", label="full",
                          steps='[{"kind": "start"}]')
    r = client.post("/api/runs", json={
        "command": "flow",
        "args": ["template", "add", "--name", "X",
                 "--steps", '[{"kind": "start"}]'],
    })
    assert r.status_code == 202, r.text
    r = client.post("/api/runs", json={
        "command": "flow",
        "args": ["template", "delete", "full", "--yes"],
    })
    assert r.status_code == 400, r.text
    assert r.json()["error"]["code"] == "confirm_required"
    r = client.post("/api/runs", json={
        "command": "flow",
        "args": ["template", "delete", "full", "--yes"],
        "confirm": True,
    })
    assert r.status_code == 202, r.text

def test_flow_run_requires_confirm(client, monkeypatch):
    """Issue #99: POST /api/runs flow run without confirm:true 400s."""
    from tests.webapp_helpers import _stub_spawn
    _stub_spawn(monkeypatch)
    store.create_template(name="Full", label="workagent_review_fix_cleanup",
                          steps='[{"kind": "start"}]')
    r = client.post("/api/runs", json={
        "command": "flow",
        "args": ["run", "workagent_review_fix_cleanup",
                 "github:ynsr/workagent#95"],
    })
    assert r.status_code == 400, r.text
    assert r.json()["error"]["code"] == "confirm_required"
    r = client.post("/api/runs", json={
        "command": "flow",
        "args": ["run", "workagent_review_fix_cleanup",
                 "github:ynsr/workagent#95"],
        "confirm": True,
    })
    assert r.status_code == 202, r.text


def test_api_flows_sorts_by_latest_run_and_includes_step_run_ids(client):
    from workagent import store_flows as sf, store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    f_old = sf.create_flow(db, template_label="t_old", worktree_ref="wt-1")
    f_new = sf.create_flow(db, template_label="t_new", worktree_ref="wt-2")
    # Insert a newer run for f_old so f_old has the most recent run activity.
    r_old_step0 = sq.insert_run(db, "action", ["run", "a", "wt-1"], None,
                                flow_id=f_old["id"], step_index=0, state="finished")
    with sq.connect(db) as conn:
        conn.execute("UPDATE runs SET created_at = '2099-01-02T00:00:00+00:00' WHERE id = ?",
                     (r_old_step0,))

    res = client.get("/api/flows")
    assert res.status_code == 200
    flows = res.json()["flows"]
    assert [f["id"] for f in flows[:2]] == [f_old["id"], f_new["id"]]
    assert flows[0]["step_run_ids"] == {"0": f"db-{r_old_step0}"}
    assert flows[0]["latest_run_id"] == f"db-{r_old_step0}"
