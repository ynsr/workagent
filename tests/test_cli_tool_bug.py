"""Tests for `workagent tool-bug` CLI, pipeline flag, and notify payload (#367)."""
from __future__ import annotations

import json

from typer.testing import CliRunner

from workagent import cli, notify_service, pipeline_spec, store_tool_bugs

runner = CliRunner()


def test_tool_bug_cli_report_escalated_list_show(isolated_config):
    res = runner.invoke(
        cli.app,
        [
            "tool-bug", "report",
            "--tool", "gitsmith",
            "--title", "unclear failure",
            "--fingerprint", "gitsmith:x:y",
            "--root-cause", "needs investigation",
            "--confidence", "medium",
            "--pipeline-id", "pipe_1234",
            "--item-id", "item_a",
            "--json",
        ],
    )
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["action"] == "escalated"
    bug_id = data["tool_bug"]["id"]

    listed = runner.invoke(cli.app, ["tool-bug", "list", "--pipeline-id", "pipe_1234", "--json"])
    assert listed.exit_code == 0
    assert json.loads(listed.stdout)["count"] == 1

    shown = runner.invoke(cli.app, ["tool-bug", "show", bug_id, "--json"])
    assert shown.exit_code == 0
    assert json.loads(shown.stdout)["tool_bug"]["id"] == bug_id


def test_tool_bug_cli_recursion_exits_2_with_json(isolated_config, monkeypatch):
    monkeypatch.setenv("WORKAGENT_AUTO_FIX_BUG_ID", "bug_parent")
    res = runner.invoke(
        cli.app,
        [
            "tool-bug", "report",
            "--tool", "workagent",
            "--title", "recursive",
            "--fingerprint", "workagent:r:1",
            "--root-cause", "loop",
            "--json",
        ],
    )
    assert res.exit_code == 2
    data = json.loads(res.stdout)
    assert data["blocked_recursion"] is True
    assert data["action"] == "blocked_recursion"


def test_tool_bug_cli_auto_fix_dry_run(isolated_config):
    bug = store_tool_bugs.create_tool_bug(
        tool_name="gitsmith",
        target_repo="ynsr/gitsmith",
        title="t",
        fingerprint="f",
        status="filed",
        issue_ref="github:ynsr/gitsmith#1",
    )
    res = runner.invoke(cli.app, ["tool-bug", "auto-fix", bug["id"], "--dry-run", "--json"])
    assert res.exit_code == 0
    data = json.loads(res.stdout)
    assert data["status"] == "skipped_not_allowed"


def test_pipeline_spec_auto_fix_tool_bugs_validation():
    raw = {
        "name": "p",
        "auto_fix_tool_bugs": True,
        "waves": [{"name": "w1", "items": [{"id": "i1", "kind": "action", "ref": "r", "action": "lint"}]}],
    }
    norm = pipeline_spec.normalize_and_validate_spec(raw)
    assert norm["auto_fix_tool_bugs"] is True


def test_notify_payload_includes_auto_fix_tool_bugs():
    _, payload = notify_service.build_engine_notification_payload(
        event="failed",
        pipeline_id="pipe_1",
        auto_fix_tool_bugs=True,
    )
    assert payload["auto_fix_tool_bugs"] is True


def test_tool_bug_cli_log_file_is_tail_bounded(isolated_config, tmp_path):
    log_path = tmp_path / "huge.log"
    log_path.write_text(("X" * 100_000) + "\nFINAL_TAIL_MARKER\n", encoding="utf-8")
    res = runner.invoke(
        cli.app,
        [
            "tool-bug", "report",
            "--tool", "gitsmith",
            "--title", "huge log file",
            "--fingerprint", "gitsmith:log:huge",
            "--root-cause", "needs triage",
            "--confidence", "medium",
            "--log-file", str(log_path),
            "--json",
        ],
    )
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    excerpt = data["tool_bug"]["log_excerpt"]
    assert excerpt.startswith("[... truncated ...]")
    assert "FINAL_TAIL_MARKER" in excerpt
    assert len(excerpt) <= 17_000
