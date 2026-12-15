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


def test_detect_in_remote_mrs_skips_deleted_and_caches(isolated_config, monkeypatch, tmp_path):
    import json
    from unittest.mock import MagicMock
    from workagent import prodtest_detect as pd

    yaml_bytes = b"issue: PROJ-20\nrevision: 1\nrisk: medium\nsteps:\n  - check: ok\n"
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        m = MagicMock(returncode=0)
        if cmd[:3] == ["glab", "mr", "list"]:
            m.stdout = json.dumps([
                {"iid": 7, "web_url": "https://gitlab.example.com/group/repo/-/merge_requests/7", "sha": "mrsha1"},
            ])
        elif "changes" in " ".join(cmd):
            m.stdout = json.dumps({
                "changes": [
                    {"new_path": ".workagent/prodtest/plans/PROJ-99.yaml", "deleted_file": True},
                    {"new_path": ".workagent/prodtest/plans/PROJ-20.yaml", "deleted_file": False},
                ]
            })
        elif cmd[:2] == ["glab", "api"]:
            m.stdout = yaml_bytes
        else:
            m.returncode = 1
            m.stdout = ""
        return m

    monkeypatch.setattr("workagent.prodtest_remote.subprocess.run", fake_run)
    found = pd.detect_in_remote_prs(str(tmp_path), "myrepo", "glab")
    assert len(found) == 1
    assert found[0].issue_key == "PROJ-20"
    assert found[0].plan_source == "mr"
    # Second fetch for same plan should hit disk cache without calling glab api again
    api_calls_before = sum(1 for c in calls if c[:2] == ["glab", "api"])
    cached = pd.fetch_remote_plan_bytes(
        str(tmp_path), "mr", "https://gitlab.example.com/group/repo/-/merge_requests/7",
        ".workagent/prodtest/plans/PROJ-20.yaml", head_sha="mrsha1",
    )
    api_calls_after = sum(1 for c in calls if c[:2] == ["glab", "api"])
    assert cached == yaml_bytes
    assert api_calls_after == api_calls_before == 2


def test_record_detected_plan_upgrades_pr_to_git_and_force_release(isolated_config):
    from workagent import prodtest_detect as pd, store

    pr_plan = pd.DetectedPlan(
        issue_key="PROJ-30",
        plan_path=".workagent/prodtest/plans/PROJ-30.yaml",
        plan_revision=1,
        plan_risk="low",
        plan_diff_hash="samehash",
        plan_source="pr",
        plan_ref="https://github.com/ynsr/workagent/pull/9",
        repo_key="myrepo",
    )
    assert pd.record_detected_plan(pr_plan) == "discovered"

    # Upgrading to git with same revision & hash should update plan_source/plan_ref
    git_plan = pd.DetectedPlan(
        issue_key="PROJ-30",
        plan_path=".workagent/prodtest/plans/PROJ-30.yaml",
        plan_revision=1,
        plan_risk="low",
        plan_diff_hash="samehash",
        plan_source="git",
        plan_ref="abc1234",
        repo_key="myrepo",
        release_sha="abc1234",
        released_at="2026-12-15T00:00:00Z",
    )
    assert pd.record_detected_plan(git_plan) == "updated"
    row = store.get_prodtest("PROJ-30")
    assert row["plan_source"] == "git"
    assert row["plan_ref"] == "abc1234"
    assert row["release_sha"] == "abc1234"

    # Simulate passed status, then re-release with force_release=True
    store.upsert_prodtest("PROJ-30", status="passed")
    re_released = pd.DetectedPlan(
        issue_key="PROJ-30",
        plan_path=".workagent/prodtest/plans/PROJ-30.yaml",
        plan_revision=1,
        plan_risk="low",
        plan_diff_hash="samehash",
        plan_source="git",
        plan_ref="def5678",
        repo_key="myrepo",
        release_sha="def5678",
        released_at="2026-12-15T01:00:00Z",
    )
    assert pd.record_detected_plan(re_released, force_release=True) == "updated"
    row2 = store.get_prodtest("PROJ-30")
    assert row2["release_sha"] == "def5678"
    assert row2["status"] == "pending_prodtest"


def test_sync_prodtests_local_only_and_post_release(isolated_config, monkeypatch, tmp_path):
    from workagent import prodtest_detect as pd, store
    from workagent.cli_release import _prodtest_post_release

    repo = tmp_path / "repo"
    _init_repo(repo)
    plan_file = repo / ".workagent" / "prodtest" / "plans" / "PROJ-40.yaml"
    plan_file.parent.mkdir(parents=True, exist_ok=True)
    plan_file.write_text("issue: PROJ-40\nrevision: 1\nrisk: low\nsteps:\n  - check: ok\n")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "add plan"], check=True)
    sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()

    monkeypatch.setattr(store, "load_repos", lambda: {"myrepo": {"path": str(repo), "release_branch": "main", "tool": "gh"}})
    res = pd.sync_prodtests(repo_names=["myrepo"], local_only=True)
    assert len(res["discovered"]) >= 1
    assert store.get_prodtest("PROJ-40")["plan_source"] == "git"

    # _prodtest_post_release should update release_sha and status even if already present
    store.upsert_prodtest("PROJ-40", status="passed", release_sha="oldsha")
    _prodtest_post_release(str(repo), "main", sha, ["[PROJ-40] release"], ["PROJ-40"])
    row = store.get_prodtest("PROJ-40")
    assert row["release_sha"] == sha
    assert row["status"] == "pending_prodtest"


def test_worktreeless_eligibility_skips_deactivated_and_traversal(isolated_config, monkeypatch, tmp_path):
    from workagent import store
    from workagent.cli_prodtest_run import _prodtest_eligibility

    repo = tmp_path / "repo2"
    _init_repo(repo)
    monkeypatch.setattr(store, "load_repos", lambda: {"myrepo": {"path": str(repo), "release_branch": "main", "tool": "gh"}})
    store.upsert_prodtest(
        "PROJ-50",
        release_sha="abc1234",
        repo_key="myrepo",
        plan_path=".workagent/prodtest/plans/PROJ-50.yaml",
        status="pending_prodtest",
    )
    links = {"PROJ-50": {"issue": "PROJ-50", "active": 0, "worktree": str(tmp_path / "wt")}}
    eligible, skipped = _prodtest_eligibility(links)
    assert eligible == []
    assert any(s["key"] == "PROJ-50" and s["status"] == "skipped:deactivated" for s in skipped)
