"""Tests for workagent.prodtest_deploy_gate (issue #316)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from workagent import prodtest_deploy_gate as gate


def _clock(start: float = 0.0):
    now = [start]

    def _now() -> float:
        return now[0]

    def _sleep(sec: float) -> None:
        now[0] += sec

    return _now, _sleep


# ── wait_for_release_pipeline ───────────────────────────────────────────────

def test_wait_pipeline_grace_then_running_then_success():
    seq = iter([
        ("not_started", ""),
        ("running", "https://gl/p/1"),
        ("success", "https://gl/p/1"),
    ])
    _now, _sleep = _clock()
    res = gate.wait_for_release_pipeline(
        "glab", "/tmp/r", "release", "a" * 40,
        timeout_s=300, grace_s=60,
        _probe=lambda *_: next(seq),
        _now=_now, _sleep=_sleep,
    )
    assert res["status"] == "success"
    assert res["url"] == "https://gl/p/1"
    assert res["attempts"] == 3


def test_wait_pipeline_not_started_past_grace():
    _now, _sleep = _clock()
    res = gate.wait_for_release_pipeline(
        "glab", "/tmp/r", "release", "b" * 40,
        timeout_s=300, grace_s=10,
        _probe=lambda *_: ("not_started", ""),
        _now=_now, _sleep=_sleep,
    )
    assert res["status"] == "not_started"
    assert "grace window" in res["error"]


@pytest.mark.parametrize("terminal", ["failure", "cancelled"])
def test_wait_pipeline_fast_fails_on_terminal_error(terminal: str):
    calls = [0]

    def _probe(*_):
        calls[0] += 1
        return (terminal, "https://gl/p/9")

    _now, _sleep = _clock()
    res = gate.wait_for_release_pipeline(
        "glab", "/tmp/r", "release", "c" * 40,
        timeout_s=300, grace_s=60,
        _probe=_probe, _now=_now, _sleep=_sleep,
    )
    assert res["status"] == terminal
    assert calls[0] == 1


def test_wait_pipeline_manual_polls_to_timeout():
    _now, _sleep = _clock()
    res = gate.wait_for_release_pipeline(
        "glab", "/tmp/r", "release", "d" * 40,
        timeout_s=12, grace_s=60,
        _probe=lambda *_: ("manual", "https://gl/p/2"),
        _now=_now, _sleep=_sleep,
    )
    assert res["status"] == "timeout"
    assert "manual" in res["error"]


# ── _probe_glab_release_pipeline ────────────────────────────────────────────

def test_probe_glab_filters_by_branch_and_respects_allow_failure_and_ignore(monkeypatch):
    sha = "1" * 40
    pipelines = [
        {"id": 10, "ref": "main", "sha": sha, "status": "success", "web_url": "https://gl/p/10"},
        {"id": 11, "ref": "release", "sha": sha, "status": "failed", "web_url": "https://gl/p/11"},
    ]
    jobs = [
        {"id": 1, "name": "deploy", "status": "success", "allow_failure": False, "web_url": "https://gl/j/1"},
        {"id": 2, "name": "optional-lint", "status": "failed", "allow_failure": True, "web_url": "https://gl/j/2"},
        {"id": 3, "name": "trivy:scan", "status": "failed", "allow_failure": False, "web_url": "https://gl/j/3"},
    ]

    def _fake_run(cmd, **kwargs):
        if cmd[0] == "git":
            return subprocess.CompletedProcess(cmd, 0, stdout="git@gitlab.example.com:grp/app.git\n", stderr="")
        if "/jobs" in cmd[2]:
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(jobs), stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(pipelines), stderr="")

    monkeypatch.setattr(gate.subprocess, "run", _fake_run)
    monkeypatch.setattr(gate, "_repo_ci_ignore", lambda _: ["trivy:*"])
    status, url = gate._probe_glab_release_pipeline("/tmp/app", "release", sha)
    assert status == "success"
    assert url == "https://gl/p/11"


def test_probe_glab_returns_manual_for_required_manual_job(monkeypatch):
    sha = "2" * 40
    pipelines = [{"id": 20, "ref": "release", "sha": sha, "status": "manual", "web_url": "https://gl/p/20"}]
    jobs = [{"id": 1, "name": "deploy-prod", "status": "manual", "allow_failure": False, "web_url": "https://gl/j/1"}]

    def _fake_run(cmd, **kwargs):
        if cmd[0] == "git":
            return subprocess.CompletedProcess(cmd, 0, stdout="https://gitlab.com/grp/app.git\n", stderr="")
        if "/jobs" in cmd[2]:
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(jobs), stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(pipelines), stderr="")

    monkeypatch.setattr(gate.subprocess, "run", _fake_run)
    monkeypatch.setattr(gate, "_repo_ci_ignore", lambda _: [])
    status, url = gate._probe_glab_release_pipeline("/tmp/app", "release", sha)
    assert status == "manual"
    assert url == "https://gl/j/1"


# ── _probe_gh_release_pipeline ──────────────────────────────────────────────

def test_probe_gh_filters_by_branch_and_ci_ignore(monkeypatch):
    sha = "3" * 40
    payload = {
        "workflow_runs": [
            {"name": "ci", "head_branch": "main", "head_sha": sha, "status": "completed", "conclusion": "failure", "html_url": "https://gh/1"},
            {"name": "security/trivy", "head_branch": "release", "head_sha": sha, "status": "completed", "conclusion": "failure", "html_url": "https://gh/2"},
            {"name": "deploy-prod", "head_branch": "release", "head_sha": sha, "status": "completed", "conclusion": "success", "html_url": "https://gh/3"},
        ]
    }

    def _fake_run(cmd, **kwargs):
        if cmd[0] == "git":
            return subprocess.CompletedProcess(cmd, 0, stdout="https://github.com/org/app.git\n", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")

    monkeypatch.setattr(gate.subprocess, "run", _fake_run)
    monkeypatch.setattr(gate, "_repo_ci_ignore", lambda _: ["security/*"])
    status, url = gate._probe_gh_release_pipeline("/tmp/app", "release", sha)
    assert status == "success"
    assert url == "https://gh/3"


def test_probe_gh_deduplicates_to_latest_run_per_workflow(monkeypatch):
    sha = "4" * 40
    payload = {
        "workflow_runs": [
            {"id": 100, "workflow_id": 1, "name": "deploy-prod", "head_branch": "release", "head_sha": sha, "status": "completed", "conclusion": "failure", "html_url": "https://gh/old"},
            {"id": 101, "workflow_id": 1, "name": "deploy-prod", "head_branch": "release", "head_sha": sha, "status": "completed", "conclusion": "success", "html_url": "https://gh/new"},
        ]
    }

    def _fake_run(cmd, **kwargs):
        if cmd[0] == "git":
            return subprocess.CompletedProcess(cmd, 0, stdout="https://github.com/org/app.git\n", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")

    monkeypatch.setattr(gate.subprocess, "run", _fake_run)
    monkeypatch.setattr(gate, "_repo_ci_ignore", lambda _: [])
    status, url = gate._probe_gh_release_pipeline("/tmp/app", "release", sha)
    assert status == "success"
    assert url == "https://gh/new"


def test_probe_glab_and_gh_surface_nonzero_exit(monkeypatch, capsys):
    sha = "5" * 40

    def _fake_run(cmd, **kwargs):
        if cmd[0] == "git":
            return subprocess.CompletedProcess(cmd, 0, stdout="https://gitlab.com/grp/app.git\n", stderr="")
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="401 Unauthorized")

    monkeypatch.setattr(gate.subprocess, "run", _fake_run)
    assert gate._probe_glab_release_pipeline("/tmp/app", "release", sha) == ("not_started", "")
    assert "401 Unauthorized" in capsys.readouterr().err
    assert gate._probe_gh_release_pipeline("/tmp/app", "release", sha) == ("not_started", "")
    assert "401 Unauthorized" in capsys.readouterr().err


# ── resolve_expected_version ────────────────────────────────────────────────

def test_resolve_expected_version_modes(tmp_path: Path):
    sha = "abcdef1234567890" + "0" * 24
    assert gate.resolve_expected_version(str(tmp_path), sha, {}) == "abcdef1"
    assert gate.resolve_expected_version(str(tmp_path), sha, {"expect_from": "release_sha_short", "short_len": 10}) == "abcdef1234"
    assert gate.resolve_expected_version(str(tmp_path), sha, {"expect_from": "release_sha"}) == sha
    assert gate.resolve_expected_version(str(tmp_path), sha, {"expect_from": "literal", "expect_literal": "v2.4.0"}) == "v2.4.0"
    with pytest.raises(ValueError):
        gate.resolve_expected_version(str(tmp_path), sha, {"expect_from": "literal"})


def test_resolve_expected_version_release_tag(tmp_path: Path):
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.email", "t@t.local"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.name", "Test"], check=True)
    (tmp_path / "f.txt").write_text("hi\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-m", "init"], check=True, capture_output=True)
    sha = subprocess.run(
        ["git", "-C", str(tmp_path), "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    with pytest.raises(ValueError):
        gate.resolve_expected_version(str(tmp_path), sha, {"expect_from": "release_tag"})
    subprocess.run(["git", "-C", str(tmp_path), "tag", "v1.2.3", sha], check=True)
    assert gate.resolve_expected_version(str(tmp_path), sha, {"expect_from": "release_tag"}) == "v1.2.3"


# ── wait_for_deployed_version ───────────────────────────────────────────────

def test_wait_version_missing_fails_closed_unless_skip():
    res = gate.wait_for_deployed_version("/tmp/r", "a" * 40, {})
    assert res["status"] == "blocked"
    assert "missing version_check" in res["error"]

    skipped = gate.wait_for_deployed_version("/tmp/r", "a" * 40, {}, skip_version_gate=True)
    assert skipped["status"] == "skipped"
    assert skipped["confidence"] == "low"


def test_wait_version_rejects_both_url_and_command_and_non_https():
    both = gate.wait_for_deployed_version(
        "/tmp/r", "a" * 40,
        {"version_check": {"url": "https://a/v", "command": "echo hi"}},
    )
    assert both["status"] == "error"

    http_only = gate.wait_for_deployed_version(
        "/tmp/r", "a" * 40,
        {"version_check": {"url": "http://insecure.example/v"}},
    )
    assert http_only["status"] == "error"
    assert "https://" in http_only["error"]


def test_wait_version_url_requires_consecutive_matches():
    sha = "deadbeef12345678" + "0" * 24
    reads = iter(["old", "deadbee", "old", "deadbee", "deadbee", "deadbee"])
    _now, _sleep = _clock()
    res = gate.wait_for_deployed_version(
        "/tmp/r", sha,
        {"version_check": {"url": "https://prod.example/version", "consecutive": 3, "interval_s": 5, "timeout_s": 120}},
        _now=_now, _sleep=_sleep,
        _fetch_url=lambda _: next(reads),
    )
    assert res["status"] == "matched"
    assert res["expected"] == "deadbee"
    assert res["attempts"] == 6


def test_wait_version_command_probe_regex_and_timeout():
    sha = "cafe1234567890ab" + "0" * 24
    _now, _sleep = _clock()
    ok = gate.wait_for_deployed_version(
        "/tmp/r", sha,
        {"version_check": {
            "command": "echo version=cafe123",
            "expect_from": "literal",
            "expect_literal": r"version=cafe123$",
            "match": "regex",
            "consecutive": 2,
            "interval_s": 2,
            "timeout_s": 30,
        }},
        _now=_now, _sleep=_sleep,
        _run_cmd=lambda cmd, cwd, env_file: "version=cafe123",
    )
    assert ok["status"] == "matched"
    assert ok["attempts"] == 2

    _now2, _sleep2 = _clock()
    to = gate.wait_for_deployed_version(
        "/tmp/r", sha,
        {"version_check": {"command": "echo old", "consecutive": 1, "interval_s": 5, "timeout_s": 10}},
        _now=_now2, _sleep=_sleep2,
        _run_cmd=lambda cmd, cwd, env_file: "old-version",
    )
    assert to["status"] == "timeout"
    assert "old-version" in to["observed"]
