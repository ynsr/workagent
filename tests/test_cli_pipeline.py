"""Tests for workagent pipeline CLI and template subcommands."""
from __future__ import annotations

import json

from typer.testing import CliRunner

from workagent import cli, pipeline_engine, store

runner = CliRunner()


def test_pipeline_validate_and_run_detach_json(monkeypatch):
    monkeypatch.setattr(store, "load_repos", lambda: {"workagent": {"path": "/tmp/wa"}})
    monkeypatch.setattr(pipeline_engine, "spawn_coordinator", lambda pid: 42424)
    monkeypatch.setenv("WORKAGENT_PARENT_RUN_ID", "77")

    res_val = runner.invoke(
        cli.app,
        [
            "pipeline",
            "validate",
            "--wave",
            "action:sync:ynsr/workagent#365",
            "--skip-remote-check",
            "--json",
        ],
    )
    assert res_val.exit_code == 0, res_val.output
    data = json.loads(res_val.stdout)
    assert data["ok"] is True

    res_run = runner.invoke(
        cli.app,
        [
            "pipeline",
            "run",
            "--wave",
            "action:sync:ynsr/workagent#365",
            "--skip-remote-check",
            "--detach",
            "--json",
        ],
    )
    assert res_run.exit_code == 0, res_run.output
    out = json.loads(res_run.stdout)
    assert out["pipeline_id"].startswith("pipe_")
    assert out["parent_run_id"] == 77
    assert out["coordinator_pid"] == 42424


def test_pipeline_delete_non_terminal_and_approve_gate_wrong_state():
    p = store.create_pipeline(
        name="p1", spec={"name": "p1", "waves": []}, waves=[], items=[], edges=[]
    )
    store.update_pipeline(p["id"], status="running")

    res_del = runner.invoke(cli.app, ["pipeline", "delete", p["id"], "--yes", "--json"])
    assert res_del.exit_code == 2

    res_gate = runner.invoke(cli.app, ["pipeline", "approve-gate", p["id"], "--json"])
    assert res_gate.exit_code == 2


def test_pipeline_retry_rejects_fresh_retry_with_prompt():
    p = store.create_pipeline(
        name="p2", spec={"name": "p2", "waves": []}, waves=[], items=[], edges=[]
    )
    store.update_pipeline(p["id"], status="failed")
    res = runner.invoke(
        cli.app,
        ["pipeline", "retry", p["id"], "--fresh-retry", "--prompt", "hi", "--json"],
    )
    assert res.exit_code == 2


def test_pipeline_template_cli_roundtrip(tmp_path):
    spec_file = tmp_path / "tpl.yaml"
    spec_file.write_text(
        "name: release_tpl\nwaves:\n  - name: w0\n    items:\n      - id: a\n        kind: action\n        action: sync\n        ref: org/repo#1\n",
        encoding="utf-8",
    )
    r1 = runner.invoke(
        cli.app,
        ["pipeline", "template", "add", "--name", "Release Tpl", "--file", str(spec_file), "--json"],
    )
    assert r1.exit_code == 0, r1.output
    r2 = runner.invoke(cli.app, ["pipeline", "template", "list", "--json"])
    assert r2.exit_code == 0
    assert json.loads(r2.stdout)[0]["label"] == "release_tpl"
    r3 = runner.invoke(
        cli.app, ["pipeline", "template", "delete", "release_tpl", "--yes", "--json"]
    )
    assert r3.exit_code == 0


def test_pipeline_controls_no_detach_waits_for_completion(monkeypatch):
    from workagent import pipeline_controls as pc

    monkeypatch.setattr(pipeline_engine, "spawn_coordinator", lambda pid: 12345)
    for cmd_name, init_status in [
        ("resume", "paused"),
        ("retry", "failed"),
        ("approve-gate", "waiting_approval"),
    ]:
        p = store.create_pipeline(
            name=f"p-{cmd_name}", spec={"name": "p", "waves": []}, waves=[], items=[], edges=[]
        )
        store.update_pipeline(p["id"], status=init_status)
        waited: list[str] = []

        def _fake_wait(pid, json_output):
            waited.append(pid)
            return None

        monkeypatch.setattr("workagent.cli_pipeline._wait_for_pipeline", _fake_wait)
        res = runner.invoke(
            cli.app, ["pipeline", cmd_name, p["id"], "--no-detach", "--json"]
        )
        assert res.exit_code == 0, f"{cmd_name}: {res.output}"
        assert waited == [p["id"]]
    assert pc is not None


def test_pipeline_template_delete_tty_confirmation(tmp_path, monkeypatch):
    import io

    spec_file = tmp_path / "tpl_tty.yaml"
    spec_file.write_text(
        "name: tty_tpl\nwaves:\n  - name: w0\n    items:\n      - id: a\n        kind: action\n        action: sync\n        ref: org/repo#1\n",
        encoding="utf-8",
    )
    r_add = runner.invoke(
        cli.app,
        ["pipeline", "template", "add", "--name", "TTY Tpl", "--file", str(spec_file), "--json"],
    )
    assert r_add.exit_code == 0, r_add.output

    import typer
    from workagent import cli_pipeline_templates as cpt

    class _FakeTTY(io.StringIO):
        def isatty(self):
            return True

    monkeypatch.setattr(cpt.sys, "stdin", _FakeTTY("n\n"))
    try:
        cpt.template_delete("tty_tpl", yes=False, json_output=True)
        assert False, "expected typer.Exit"
    except typer.Exit as exc:
        assert exc.exit_code == 2
    assert store.get_pipeline_template("tty_tpl") is not None

    monkeypatch.setattr(cpt.sys, "stdin", _FakeTTY("y\n"))
    cpt.template_delete("tty_tpl", yes=False, json_output=True)
    assert store.get_pipeline_template("tty_tpl") is None


def test_pipeline_run_default_notify_on_and_opt_out_cli(monkeypatch):
    monkeypatch.setattr("workagent.pipeline_engine.spawn_coordinator", lambda pid: 4242)

    r_def = runner.invoke(
        cli.app,
        [
            "pipeline",
            "run",
            "--name",
            "cli-default-notify",
            "--wave",
            "action:sync:org/repo#11",
            "--detach",
            "--skip-remote-check",
            "--json",
        ],
    )
    assert r_def.exit_code == 0, r_def.output
    data_def = json.loads(r_def.output)
    p_def = store.get_pipeline(data_def["pipeline_id"])
    assert p_def is not None
    assert p_def["notify_on"] == [
        "done",
        "waiting_approval",
        "failed",
        "timeout",
        "item_failed",
    ]

    r_opt = runner.invoke(
        cli.app,
        [
            "pipeline",
            "run",
            "--name",
            "cli-opt-out-notify",
            "--wave",
            "action:sync:org/repo#12",
            "--notify-on",
            "done,waiting_approval,failed,timeout",
            "--detach",
            "--skip-remote-check",
            "--json",
        ],
    )
    assert r_opt.exit_code == 0, r_opt.output
    data_opt = json.loads(r_opt.output)
    p_opt = store.get_pipeline(data_opt["pipeline_id"])
    assert p_opt is not None
    assert p_opt["notify_on"] == ["done", "waiting_approval", "failed", "timeout"]

    r_help = runner.invoke(cli.app, ["pipeline", "run", "--help"])
    assert r_help.exit_code == 0
    assert "item_failed" in r_help.output
