# tests/test_store_notifications.py
from __future__ import annotations

from workagent import store
from workagent import store_sqlite as sq


def test_notifications_table_cdc_and_pipeline_columns():
    db = sq.db_path()
    sq.init_db(db)
    conn = sq.connect(db)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "notifications" in tables
        # Idempotent re-run
        sq._migrate_notifications(conn)
        sq._migrate_pipelines(conn)
        triggers = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
        assert "trg_cdc_notifications_insert" in triggers
        p_cols = {r[1] for r in conn.execute("PRAGMA table_info(pipelines)")}
        for col in (
            "notify_orchestrator_uri",
            "notify_on_json",
            "step_timeout_s",
            "idle_timeout_s",
            "wave_timeout_s",
            "max_recovery_attempts",
        ):
            assert col in p_cols
        pi_cols = {r[1] for r in conn.execute("PRAGMA table_info(pipeline_items)")}
        for col in (
            "recovery_attempts",
            "max_recovery_attempts",
            "last_failure_fingerprint",
            "consecutive_same_fingerprint",
            "circuit_open",
            "timeout_kind",
        ):
            assert col in pi_cols
    finally:
        conn.close()


def test_notification_crud_and_worker_rate_query():
    n1 = store.create_notification(
        source="worker",
        event="worker_escalation",
        uri="omp://session/s1",
        harness="omp",
        pipeline_id="pipe_1",
        payload={"msg": "need secret"},
    )
    assert n1["status"] == "pending"
    updated = store.update_notification(
        n1["id"],
        status="sent",
        attempts=1,
        exit_code=0,
        delivered_at="2026-12-25T00:00:00+00:00",
    )
    assert updated["status"] == "sent" and updated["attempts"] == 1
    rows = store.list_notifications(pipeline_id="pipe_1")
    assert len(rows) == 1 and rows[0]["id"] == n1["id"]
    # rate_limited and failed rows must not count toward worker cap
    store.create_notification(
        source="worker",
        event="worker_escalation",
        uri="omp://session/s1",
        harness="omp",
        pipeline_id="pipe_1",
        status="rate_limited",
    )
    store.create_notification(
        source="worker",
        event="worker_escalation",
        uri="omp://session/s1",
        harness="omp",
        pipeline_id="pipe_1",
        status="failed",
    )
    cnt, latest = store.count_recent_worker_notifications(uri="omp://session/s1", pipeline_id="pipe_1")
    assert cnt == 1 and latest
    # Fallback to per-uri scope when all scope IDs are empty
    cnt_uri, _ = store.count_recent_worker_notifications(uri="omp://session/s1")
    assert cnt_uri == 1


def test_create_pipeline_persists_notify_and_timeout_fields():
    p = store.create_pipeline(
        name="notify-pipe",
        spec={"name": "notify-pipe", "waves": []},
        waves=[],
        items=[],
        edges=[],
        notify_orchestrator_uri="agy://conversation/c-99",
        notify_on=["done", "failed", "timeout", "wave_done"],
        step_timeout_s=1200,
        idle_timeout_s=300,
        wave_timeout_s=7200,
        max_recovery_attempts=4,
    )
    assert p["notify_orchestrator_uri"] == "agy://conversation/c-99"
    assert p["notify_on"] == ["done", "failed", "timeout", "wave_done"]
    assert p["step_timeout_s"] == 1200
    assert p["idle_timeout_s"] == 300
    assert p["wave_timeout_s"] == 7200
    assert p["max_recovery_attempts"] == 4


def test_create_pipeline_default_notify_on_includes_item_failed():
    from workagent.notify_service import DEFAULT_NOTIFY_ON

    p = store.create_pipeline(
        name="notify-default",
        spec={"name": "notify-default", "waves": []},
        waves=[],
        items=[],
        edges=[],
    )
    expected = ["done", "waiting_approval", "failed", "timeout", "item_failed"]
    assert list(DEFAULT_NOTIFY_ON) == expected
    assert p["notify_on"] == expected
