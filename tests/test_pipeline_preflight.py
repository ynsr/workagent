"""Tests for pipeline pre-flight validation and collision guards."""
from __future__ import annotations

from workagent import pipeline_preflight as pf
from workagent import store


def _base_spec(ref1: str, ref2: str | None = None):
    items = [{"id": "a", "kind": "action", "action": "sync", "ref": ref1}]
    if ref2 is not None:
        items.append({"id": "b", "kind": "action", "action": "sync", "ref": ref2})
    return {"name": "pf", "waves": [{"name": "w0", "items": items}]}


def test_intra_wave_duplicate_target_blocks_without_force(monkeypatch):
    monkeypatch.setattr(store, "load_repos", lambda: {"workagent": {"path": "/tmp/wa"}})
    res = pf.run_preflight(
        _base_spec("ynsr/workagent#365", "ynsr/workagent#365"),
        skip_remote_check=True,
    )
    assert res["ok"] is False
    assert res["collision"] is True
    assert any("duplicate" in e.lower() for e in res["errors"])

    forced = pf.run_preflight(
        _base_spec("ynsr/workagent#365", "ynsr/workagent#365"),
        force=True,
        skip_remote_check=True,
    )
    assert forced["ok"] is True
    assert any("duplicate" in w.lower() for w in forced["warnings"])


def test_cross_pipeline_collision_ignores_terminal(monkeypatch):
    monkeypatch.setattr(store, "load_repos", lambda: {"workagent": {"path": "/tmp/wa"}})
    p = store.create_pipeline(
        name="p1",
        spec={"name": "p1", "waves": []},
        waves=[{"wave_index": 0, "name": "w0"}],
        items=[
            {
                "item_id": "x",
                "wave_index": 0,
                "kind": "action",
                "ref": "ynsr/workagent#365",
                "canonical_target": "github:ynsr/workagent#365",
                "repo_key": "workagent",
                "spec_json": "{}",
            }
        ],
        edges=[],
    )
    store.update_pipeline(p["id"], status="running")
    blocked = pf.run_preflight(_base_spec("ynsr/workagent#365"), skip_remote_check=True)
    assert blocked["ok"] is False and blocked["collision"] is True
    assert p["id"] in " ".join(blocked["errors"])

    # Terminal pipeline is ignored
    store.update_pipeline(p["id"], status="done")
    ok = pf.run_preflight(_base_spec("ynsr/workagent#365"), skip_remote_check=True)
    assert ok["ok"] is True


def test_invalid_harness_and_missing_template_rejected(monkeypatch):
    monkeypatch.setattr(store, "load_repos", lambda: {"workagent": {"path": "/tmp/wa"}})
    monkeypatch.setattr(store, "get_template", lambda _label: None)
    spec = {
        "name": "bad",
        "waves": [
            {
                "name": "w0",
                "items": [
                    {
                        "id": "a",
                        "kind": "flow",
                        "template": "missing_tpl",
                        "ref": "ynsr/workagent#365",
                        "harness": "nonexistent_harness",
                    }
                ],
            }
        ],
    }
    res = pf.run_preflight(spec, skip_remote_check=True)
    assert res["ok"] is False
    assert any("missing_tpl" in e for e in res["errors"])
    assert any("nonexistent_harness" in e for e in res["errors"])
