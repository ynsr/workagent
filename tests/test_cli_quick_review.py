"""CLI tests for `workagent quick-review`."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

from typer.testing import CliRunner

from workagent import cli
from workagent import quick_review as qr

runner = CliRunner()


def _init_git_repo(path: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=path, check=True, capture_output=True)


def test_cli_quick_review_spec_plan_json(tmp_path: Path, monkeypatch):
    spec = tmp_path / "spec.md"
    plan = tmp_path / "plan.md"
    spec.write_text("# Spec\nAdd foo command with --json.\n", encoding="utf-8")
    plan.write_text("# Plan\nAdd bar command with --yaml.\n", encoding="utf-8")

    captured: dict = {}

    def _fake_popen(argv, **kwargs):
        captured["argv"] = argv
        captured["cwd"] = kwargs.get("cwd")
        verdict = json.dumps({
            "verdict": "changes_requested",
            "summary": "Spec and plan disagree on command name.",
            "contradictions": ["Spec names foo, plan names bar"],
            "blockers": [],
            "suggestions": [],
        })
        proc = MagicMock(returncode=0)
        proc.communicate.return_value = (verdict, "")
        return proc

    monkeypatch.setattr("workagent.backend.check_binary", lambda _b: None)
    monkeypatch.setattr(qr.subprocess, "Popen", _fake_popen)

    res = runner.invoke(
        cli.app,
        ["quick-review", "--type", "spec-plan", "--files", str(spec), str(plan), "--harness", "omp", "--json"],
    )
    assert res.exit_code == 0, res.output
    data = json.loads(res.output)
    assert data["verdict"] == "changes_requested"
    assert data["review_type"] == "spec-plan"
    assert data["harness"] == "omp"
    assert data["contradictions"] == ["Spec names foo, plan names bar"]
    assert isinstance(data["elapsed_ms"], int)
    assert data["targets"] == [str(spec), str(plan)]
    # Both docs bundled into a single call
    assert "Add foo command with --json." in captured["argv"][-1]
    assert "Add bar command with --yaml." in captured["argv"][-1]
    # Runs inside an isolated temp dir, never mutating caller repo
    assert captured["cwd"] != str(tmp_path)


def test_cli_quick_review_task_diff_with_spec_and_fail_on_changes(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)
    src = repo / "calc.py"
    plan = repo / "plan.md"
    src.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    plan.write_text("## Task 1\nHandle negative numbers.\n## Task 2\nDocs.\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=repo, check=True, capture_output=True)

    src.write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    subprocess.run(["git", "add", "calc.py"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "buggy change"], cwd=repo, check=True, capture_output=True)
    head_before = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()

    captured: dict = {}
    real_popen = subprocess.Popen

    def _fake_popen(argv, **kwargs):
        if argv[0] == "git":
            return real_popen(argv, **kwargs)
        captured["argv"] = argv
        out = json.dumps({
            "event": "result",
            "result": {
                "status": "SUCCESS",
                "response": json.dumps({
                    "verdict": "changes_requested",
                    "summary": "Subtraction used instead of addition.",
                    "contradictions": [],
                    "blockers": ["add() subtracts instead of adding"],
                    "suggestions": [],
                }),
            },
        })
        proc = MagicMock(returncode=0)
        proc.communicate.return_value = (out, "")
        return proc

    monkeypatch.setattr("workagent.backend.check_binary", lambda _b: None)
    monkeypatch.setattr(qr.subprocess, "Popen", _fake_popen)

    res = runner.invoke(
        cli.app,
        [
            "quick-review",
            "--type", "task",
            "--diff", "HEAD~1..HEAD",
            "--spec", str(plan),
            "--task-section", "Task 1",
            "--workdir", str(repo),
            "--harness", "agy",
            "--fail-on-changes",
            "--json",
        ],
    )
    assert res.exit_code == 1, res.output
    data = json.loads(res.output)
    assert data["verdict"] == "changes_requested"
    assert data["harness"] == "agy"
    assert data["blockers"] == ["add() subtracts instead of adding"]
    prompt_arg = captured["argv"][-1]
    assert "+    return a - b" in prompt_arg
    assert "Handle negative numbers." in prompt_arg
    assert "## Task 2" not in prompt_arg

    # Repo HEAD and working tree untouched (read-only)
    head_after = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
    assert head_after == head_before
    status_out = subprocess.run(["git", "status", "--porcelain"], cwd=repo, check=True, capture_output=True, text=True).stdout
    assert status_out == ""


def test_cli_quick_review_dry_run_skips_subprocess(tmp_path: Path, monkeypatch):
    spec = tmp_path / "spec.md"
    spec.write_text("# Spec\nDry run check.\n", encoding="utf-8")

    def _fail_if_called(*_a, **_kw):
        raise AssertionError("subprocess.Popen must not be called in --dry-run")

    monkeypatch.setattr(qr.subprocess, "Popen", _fail_if_called)

    res = runner.invoke(
        cli.app,
        ["quick-review", "--type", "spec-plan", "--files", str(spec), "--harness", "gmd", "--mode", "fast", "--dry-run", "--json"],
    )
    assert res.exit_code == 0, res.output
    data = json.loads(res.output)
    assert data["dry_run"] is True
    assert data["harness"] == "gmd"
    assert data["gmd_mode"] == "chat"
    assert "--headless" in data["command"]
    assert "--mode" in data["command"] and "chat" in data["command"]
    assert "--file" in data["command"]
    assert data["bundle_bytes"] > 0


def test_cli_quick_review_resolves_relative_paths_against_workdir(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "spec.md").write_text("# Spec\nRelative path from workdir.\n" + ("W" * 100), encoding="utf-8")
    caller = tmp_path / "caller"
    caller.mkdir()
    (caller / "spec.md").write_text("# Spec\nWrong file from cwd.\n", encoding="utf-8")
    monkeypatch.chdir(caller)

    def _fail_if_called(*_a, **_kw):
        raise AssertionError("subprocess.Popen must not be called in --dry-run")

    monkeypatch.setattr(qr.subprocess, "Popen", _fail_if_called)

    res = runner.invoke(
        cli.app,
        ["quick-review", "--type", "spec-plan", "--files", "spec.md", "--workdir", str(repo), "--harness", "omp", "--dry-run", "--json"],
    )
    assert res.exit_code == 0, res.output
    data = json.loads(res.output)
    assert data["dry_run"] is True
    assert data["bundle_bytes"] > 1_100


def test_cli_quick_review_human_output_and_usage_errors(tmp_path: Path, monkeypatch):
    # Missing files for spec-plan -> exit 2
    bad = runner.invoke(cli.app, ["quick-review", "--type", "spec-plan"])
    assert bad.exit_code == 2

    spec = tmp_path / "spec.md"
    spec.write_text("# Spec\n", encoding="utf-8")
    monkeypatch.setattr("workagent.backend.check_binary", lambda _b: None)

    def _ok_popen(*_a, **_kw):
        out = json.dumps({
            "verdict": "approved",
            "summary": "Clean.",
            "contradictions": [],
            "blockers": [],
            "suggestions": ["Consider adding docs"],
        })
        proc = MagicMock(returncode=0)
        proc.communicate.return_value = (out, "")
        return proc

    monkeypatch.setattr(qr.subprocess, "Popen", _ok_popen)

    ok = runner.invoke(cli.app, ["quick-review", "--files", str(spec), "--harness", "omp"])
    assert ok.exit_code == 0, ok.output
    assert "verdict: approved" in ok.output
    assert "summary: Clean." in ok.output
    assert "Consider adding docs" in ok.output
