"""Unit tests for prodtest_detect (local, git ref, remote PR/MR, status preservation)."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
from unittest.mock import patch

from workagent import prodtest_detect, store


def _init_repo(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=path, check=True, capture_output=True)


def test_parse_plan_metadata_prefers_yaml_issue_over_filename():
    raw = b"issue: PROJ-42\nrevision: 3\nrisk:\n  level: high\nbase:\n  diff_hash: abc123\n"
    meta = prodtest_detect.parse_plan_metadata(raw, ".workagent/prodtest/plans/mr-99.yaml")
    assert meta == {
        "issue_key": "PROJ-42",
        "plan_revision": 3,
        "plan_risk": "high",
        "plan_diff_hash": "abc123",
    }


def test_parse_plan_metadata_falls_back_to_filename_stem():
    raw = b"revision: 1\nrisk: low\n"
    meta = prodtest_detect.parse_plan_metadata(raw, ".workagent/prodtest/plans/IPG-7.yaml")
    assert meta is not None
    assert meta["issue_key"] == "IPG-7"
    assert meta["plan_risk"] == "low"


def test_detect_in_git_ref_reads_committed_plans(tmp_path: Path):
    repo = tmp_path / "repo"
    _init_repo(repo)
    plan_file = repo / ".workagent" / "prodtest" / "plans" / "PROJ-10.yaml"
    plan_file.parent.mkdir(parents=True, exist_ok=True)
    plan_file.write_text("issue: PROJ-10\nrevision: 2\nrisk: medium\ndiff_hash: deadbeef\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "add plan"], cwd=repo, check=True, capture_output=True)
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()

    found = prodtest_detect.detect_in_git_ref(str(repo), sha, repo_key="demo", release_sha=sha)
    assert len(found) == 1
    p = found[0]
    assert p.issue_key == "PROJ-10"
    assert p.plan_path == ".workagent/prodtest/plans/PROJ-10.yaml"
    assert p.plan_source == "git"
    assert p.plan_ref == sha
    assert p.repo_key == "demo"
    assert p.release_sha == sha


def test_record_detected_plan_preserves_existing_status():
    store.upsert_prodtest("PROJ-1", status="passed", release_sha="aaa1111")
    detected = prodtest_detect.DetectedPlan(
        issue_key="PROJ-1",
        plan_path=".workagent/prodtest/plans/PROJ-1.yaml",
        plan_revision=2,
        plan_risk="low",
        plan_diff_hash="h1",
        plan_source="git",
        plan_ref="aaa1111",
        repo_key="demo",
        release_sha="aaa1111",
    )
    outcome = prodtest_detect.record_detected_plan(detected)
    assert outcome == "updated"
    row = store.get_prodtest("PROJ-1")
    assert row is not None
    assert row["status"] == "passed"
    assert row["plan_path"] == ".workagent/prodtest/plans/PROJ-1.yaml"
    assert row["plan_source"] == "git"
    assert row["repo_key"] == "demo"

    # Re-recording the same plan is unchanged
    assert prodtest_detect.record_detected_plan(detected) == "unchanged"


def test_record_detected_plan_sets_pending_for_pr_and_pending_prodtest_for_release():
    pr_plan = prodtest_detect.DetectedPlan(
        issue_key="PROJ-2",
        plan_path=".workagent/prodtest/plans/PROJ-2.yaml",
        plan_revision=1,
        plan_source="pr",
        plan_ref="https://github.com/o/r/pull/5",
        repo_key="demo",
    )
    assert prodtest_detect.record_detected_plan(pr_plan) == "discovered"
    assert store.get_prodtest("PROJ-2")["status"] == "pending"

    rel_plan = prodtest_detect.DetectedPlan(
        issue_key="PROJ-3",
        plan_path=".workagent/prodtest/plans/PROJ-3.yaml",
        plan_revision=1,
        plan_source="git",
        plan_ref="abc1234",
        repo_key="demo",
        release_sha="abc1234",
    )
    assert prodtest_detect.record_detected_plan(rel_plan) == "discovered"
    assert store.get_prodtest("PROJ-3")["status"] == "pending_prodtest"


def test_detect_in_remote_prs_github_mocked(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    pr_list_json = json.dumps([
        {
            "number": 42,
            "url": "https://github.com/ynsr/workagent/pull/42",
            "headRefName": "feat/PROJ-9",
            "headRefOid": "1234567890abcdef",
            "files": [{"path": ".workagent/prodtest/plans/PROJ-9.yaml"}],
        }
    ])

    def _fake_run(cmd, **kwargs):
        if cmd[:3] == ["gh", "pr", "list"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=pr_list_json, stderr="")
        if cmd[:2] == ["gh", "api"]:
            return subprocess.CompletedProcess(
                cmd, 0, stdout=b"issue: PROJ-9\nrevision: 1\nrisk: low\n", stderr=b""
            )
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="unexpected")

    with patch("workagent.prodtest_detect.subprocess.run", side_effect=_fake_run):
        found = prodtest_detect.detect_in_remote_prs(str(repo), "workagent", "gh")
    assert len(found) == 1
    assert found[0].issue_key == "PROJ-9"
    assert found[0].plan_source == "pr"
    assert found[0].plan_ref == "https://github.com/ynsr/workagent/pull/42"
