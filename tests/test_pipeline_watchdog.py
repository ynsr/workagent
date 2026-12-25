# tests/test_pipeline_watchdog.py
from __future__ import annotations

import os
import time

import pytest

from workagent.pipeline_watchdog import (
    evaluate_item_timeout,
    evaluate_wave_timeout,
    latest_activity_epoch,
    parse_duration_seconds,
    resolve_timeout_settings,
    terminate_process_group,
)


def test_parse_duration_seconds():
    assert parse_duration_seconds("0") == 0
    assert parse_duration_seconds("off") == 0
    assert parse_duration_seconds("none") == 0
    assert parse_duration_seconds(120) == 120
    assert parse_duration_seconds("45s") == 45
    assert parse_duration_seconds("15m") == 900
    assert parse_duration_seconds("2h") == 7200
    assert parse_duration_seconds("1h30m") == 5400
    with pytest.raises(ValueError):
        parse_duration_seconds("-5m")
    with pytest.raises(ValueError):
        parse_duration_seconds("banana")


def test_timeout_precedence(monkeypatch):
    monkeypatch.setenv("WORKAGENT_IDLE_TIMEOUT_S", "600")
    s = resolve_timeout_settings(
        item_spec={"step_timeout": "20m"},
        wave_spec={"idle_timeout": "5m", "wave_timeout": "1h"},
        pipeline_cfg={"idle_timeout_s": 900},
    )
    assert s["step_timeout_s"] == 1200
    assert s["idle_timeout_s"] == 300
    assert s["wave_timeout_s"] == 3600

    # Omitted pipeline_cfg fields fall back to env var
    s_env = resolve_timeout_settings(item_spec={}, wave_spec={}, pipeline_cfg={})
    assert s_env["idle_timeout_s"] == 600
    assert s_env["step_timeout_s"] == 3600
    assert s_env["wave_timeout_s"] == 10800


def test_idle_probe_ignores_sibling_output(tmp_path):
    item_out = tmp_path / "item_a.stdout.log"
    item_out.write_text("old")
    old = time.time() - 1000
    os.utime(item_out, (old, old))
    # Only pass item-scoped paths; sibling activity never enters the probe.
    act = latest_activity_epoch([item_out], floor_epoch=old)
    assert act == old
    hit = evaluate_item_timeout(
        started_epoch=old,
        activity_epoch=act,
        now_epoch=old + 950,
        step_timeout_s=3600,
        idle_timeout_s=900,
    )
    assert hit is not None and hit[0] == "idle"
    wall_hit = evaluate_item_timeout(
        started_epoch=old,
        activity_epoch=old + 3600,
        now_epoch=old + 3650,
        step_timeout_s=3600,
        idle_timeout_s=900,
    )
    assert wall_hit is not None and wall_hit[0] == "wall"
    w_hit = evaluate_wave_timeout(started_epoch=old, now_epoch=old + 11000, wave_timeout_s=10800)
    assert w_hit is not None and w_hit[0] == "wave_wall"


def test_terminate_process_group_handles_missing_pid():
    class FakeProc:
        pid = 999999999

        def poll(self):
            return 0

    terminate_process_group(FakeProc(), grace_s=0.05)


def test_probe_item_activity_tracks_flow_child_transcript_and_ignores_siblings(tmp_path):
    from datetime import datetime, timezone

    from workagent import store
    from workagent import store_sqlite as sq
    from workagent.pipeline_watchdog import probe_item_activity_epoch

    db = sq.init_db(sq.db_path())
    base = time.time() - 500.0
    floor = base

    def _iso(ep: float) -> str:
        return datetime.fromtimestamp(ep, tz=timezone.utc).isoformat()

    fl_a = store.create_flow(template_label="t", worktree_ref="", repo_snapshot={}, effective_steps=[])
    fl_b = store.create_flow(template_label="t", worktree_ref="", repo_snapshot={}, effective_steps=[])
    fid_a = int(fl_a["id"])
    fid_b = int(fl_b["id"])

    # Push initial DB timestamps behind floor so we test each signal cleanly.
    with sq.connect(db) as conn:
        conn.execute(
            "UPDATE flows SET created_at = ?, modified_at = ? WHERE id IN (?, ?)",
            (_iso(base - 100), _iso(base - 100), fid_a, fid_b),
        )
        conn.commit()

    # Sibling flow transcript + orchestrate run should never advance fid_a.
    sibling_jsonl = tmp_path / "sibling.jsonl"
    sibling_jsonl.write_text("{}\n", encoding="utf-8")
    os.utime(sibling_jsonl, (base + 400, base + 400))
    sq.insert_run(
        db, "start", ["b"], None, file_path=str(sibling_jsonl),
        flow_id=fid_b, state="running",
    )
    orch_jsonl = tmp_path / "orch.jsonl"
    orch_jsonl.write_text("{}\n", encoding="utf-8")
    os.utime(orch_jsonl, (base + 450, base + 450))
    orch_rid = sq.insert_run(
        db, "orchestrate", ["p"], None, file_path=str(orch_jsonl),
        flow_id=fid_a, state="running",
    )
    with sq.connect(db) as conn:
        conn.execute(
            "UPDATE runs SET created_at = ?, finished_at = ? WHERE flow_id IN (?, ?)",
            (_iso(base - 100), _iso(base - 100), fid_a, fid_b),
        )
        conn.execute(
            "INSERT INTO run_events (run_id, seq, stream, kind, payload, created_at) VALUES (?, 1, 'stdout', 'log', 'orch', ?)",
            (orch_rid, base + 460),
        )
        conn.commit()

    assert probe_item_activity_epoch([], floor_epoch=floor, flow_id=fid_a, db_path=db) == floor

    # Child step .jsonl transcript mtime advances fid_a.
    child_jsonl = tmp_path / "child_a.jsonl"
    child_jsonl.write_text("{}\n", encoding="utf-8")
    os.utime(child_jsonl, (base + 120, base + 120))
    child_rid = sq.insert_run(
        db, "start", ["a"], None, file_path=str(child_jsonl),
        flow_id=fid_a, state="running",
    )
    with sq.connect(db) as conn:
        conn.execute(
            "UPDATE runs SET created_at = ?, finished_at = ? WHERE id = ?",
            (_iso(base - 100), "", child_rid),
        )
        conn.commit()

    assert probe_item_activity_epoch([], floor_epoch=floor, flow_id=fid_a, db_path=db) == pytest.approx(base + 120, abs=0.01)

    # flows.modified_at advances fid_a.
    with sq.connect(db) as conn:
        conn.execute("UPDATE flows SET modified_at = ? WHERE id = ?", (_iso(base + 180), fid_a))
        conn.commit()
    assert probe_item_activity_epoch([], floor_epoch=floor, flow_id=fid_a, db_path=db) == pytest.approx(base + 180, abs=0.01)

    # runs.finished_at advances fid_a.
    with sq.connect(db) as conn:
        conn.execute("UPDATE runs SET finished_at = ? WHERE id = ?", (_iso(base + 220), child_rid))
        conn.commit()
    assert probe_item_activity_epoch([], floor_epoch=floor, flow_id=fid_a, db_path=db) == pytest.approx(base + 220, abs=0.01)

    # run_events.created_at advances fid_a.
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO run_events (run_id, seq, stream, kind, payload, created_at) VALUES (?, 1, 'stdout', 'log', 'step', ?)",
            (child_rid, base + 260),
        )
        conn.commit()
    assert probe_item_activity_epoch([], floor_epoch=floor, flow_id=fid_a, db_path=db) == pytest.approx(base + 260, abs=0.01)

    # Older timestamps stay floored at floor_epoch.
    assert probe_item_activity_epoch([], floor_epoch=base + 500, flow_id=fid_a, db_path=db) == base + 500


def test_link_active_pipeline_item_links_flow_and_run_ids(monkeypatch):
    from workagent import store

    p = store.create_pipeline(
        name="eager-link",
        spec={"name": "eager-link", "waves": []},
        waves=[{"wave_index": 0, "name": "w0"}],
        items=[
            {
                "item_id": "item1",
                "wave_index": 0,
                "kind": "flow",
                "ref": "o/r#1",
                "canonical_target": "github:o/r#1",
                "repo_key": "",
                "spec": {"id": "item1", "kind": "flow", "template": "impl", "ref": "o/r#1"},
            }
        ],
        edges=[],
    )

    monkeypatch.delenv("WORKAGENT_PIPELINE_ID", raising=False)
    monkeypatch.delenv("WORKAGENT_PIPELINE_ITEM_ID", raising=False)
    assert store.link_active_pipeline_item(flow_id=42, run_id=99) is False

    monkeypatch.setenv("WORKAGENT_PIPELINE_ID", p["id"])
    monkeypatch.setenv("WORKAGENT_PIPELINE_ITEM_ID", "item1")
    assert store.link_active_pipeline_item(flow_id=42) is True
    it = store.get_pipeline(p["id"])["items"][0]
    assert it["flow_id"] == 42
    assert it["run_id"] is None

    assert store.link_active_pipeline_item(run_id=99) is True
    it2 = store.get_pipeline(p["id"])["items"][0]
    assert it2["flow_id"] == 42
    assert it2["run_id"] == 99

    # only_if_unset=True must not overwrite existing flow_id/run_id.
    assert store.link_active_pipeline_item(flow_id=777, run_id=888, only_if_unset=True) is True
    it3 = store.get_pipeline(p["id"])["items"][0]
    assert it3["flow_id"] == 42
    assert it3["run_id"] == 99

    # Invalid non-numeric IDs return False instead of raising.
    assert store.link_active_pipeline_item(flow_id="not-a-number") is False  # type: ignore[arg-type]
    assert store.link_active_pipeline_item(run_id="bad") is False  # type: ignore[arg-type]


def test_probe_item_activity_tracks_run_id_parent_and_step_events(tmp_path):
    from datetime import datetime, timezone

    from workagent import store_sqlite as sq
    from workagent.pipeline_watchdog import probe_item_activity_epoch

    db = sq.init_db(sq.db_path())
    base = time.time() - 500.0
    floor = base

    def _iso(ep: float) -> str:
        return datetime.fromtimestamp(ep, tz=timezone.utc).isoformat()

    root_rid = sq.insert_run(db, "start", ["root"], None, state="running")
    child_jsonl = tmp_path / "child_step.jsonl"
    child_jsonl.write_text("{}\n", encoding="utf-8")
    os.utime(child_jsonl, (base + 110, base + 110))
    child_rid = sq.insert_run(
        db, "action", ["child"], None,
        file_path=str(child_jsonl), parent_run_id=root_rid, state="running",
    )
    orch_jsonl = tmp_path / "orch_child.jsonl"
    orch_jsonl.write_text("{}\n", encoding="utf-8")
    os.utime(orch_jsonl, (base + 400, base + 400))
    sq.insert_run(
        db, "orchestrate", ["orch"], None,
        file_path=str(orch_jsonl), parent_run_id=root_rid, state="running",
    )
    other_rid = sq.insert_run(db, "start", ["other"], None, state="running")
    with sq.connect(db) as conn:
        conn.execute(
            "UPDATE runs SET created_at = ?, finished_at = ? WHERE id IN (?, ?, ?)",
            (_iso(base - 100), "", root_rid, child_rid, other_rid),
        )
        conn.execute(
            "UPDATE runs SET created_at = ?, finished_at = ? WHERE command = 'orchestrate'",
            (_iso(base - 100), ""),
        )
        conn.commit()

    # Child run transcript mtime advances root_rid; orchestrate child is ignored.
    assert probe_item_activity_epoch([], floor_epoch=floor, run_id=root_rid, db_path=db) == pytest.approx(base + 110, abs=0.01)

    # run_events matching step_run_id advances root_rid.
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO run_events (run_id, step_run_id, seq, stream, kind, payload, created_at) "
            "VALUES (?, ?, 1, 'stdout', 'log', 'step-ev', ?)",
            (other_rid, child_rid, base + 240),
        )
        conn.commit()
    assert probe_item_activity_epoch([], floor_epoch=floor, run_id=root_rid, db_path=db) == pytest.approx(base + 240, abs=0.01)

    # Non-positive run_id/flow_id are ignored cleanly.
    assert probe_item_activity_epoch([], floor_epoch=floor, run_id=0, flow_id=0, db_path=db) == floor
