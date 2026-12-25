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
