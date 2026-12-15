"""Tests for src/workagent/prodtest_plan.py (prodtest YAML plan reader)."""

from __future__ import annotations

from pathlib import Path

import pytest

from workagent import prodtest_plan, store


def test_read_prodtest_plan(isolated_config: Path, tmp_path: Path) -> None:
    plan = tmp_path / "IPG-42.yaml"
    plan.write_text(
        "issue: IPG-42\n"
        "revision: 2\n"
        "risk: medium\n"
        "summary: Verify checkout endpoint\n"
        "preconditions:\n"
        "  - id: PRE-1\n"
        "    title: Service healthy\n"
        "cases:\n"
        "  - id: TC-1\n"
        "    title: Happy path\n"
        "    kind: smoke\n"
        "    priority: must\n"
        "    safety: read-only\n",
        encoding="utf-8",
    )
    store.upsert_prodtest(
        "IPG-42",
        status="pending",
        plan_path=str(plan),
        plan_revision=2,
        plan_risk="medium",
    )
    out = prodtest_plan.read_prodtest_plan("IPG-42")
    assert out["issue_key"] == "IPG-42"
    assert out["plan_revision"] == 2
    assert out["plan_risk"] == "medium"
    assert out["parse_error"] is None
    assert out["summary"] == "Verify checkout endpoint"
    assert len(out["cases"]) == 1
    assert out["cases"][0]["id"] == "TC-1"
    assert len(out["preconditions"]) == 1

    with pytest.raises(FileNotFoundError):
        prodtest_plan.read_prodtest_plan("UNKNOWN-999")


def test_read_prodtest_plan_resolves_from_linked_worktree_when_plan_path_empty(
    isolated_config: Path, tmp_path: Path
) -> None:
    from workagent import store_sqlite as sq

    sq.init_db(sq.db_path())
    wt = tmp_path / "wt-ipg-1142"
    plan = wt / ".workagent" / "prodtest" / "plans" / "IPG-1142.yaml"
    plan.parent.mkdir(parents=True)
    plan.write_text(
        "plan_version: 1\n"
        "revision: 1\n"
        "issue: IPG-1142\n"
        "base:\n"
        "  default_branch: develop\n"
        "  diff_hash: 'sha256:abc123'\n"
        "summary: Remove legacy bulk IBAN APIs\n"
        "risk:\n"
        "  level: high\n"
        "  reasons:\n"
        "    - Destructive migration\n"
        "preconditions:\n"
        "  - id: P1\n"
        "    description: Baseline active\n"
        "cases:\n"
        "  - id: TC1\n"
        "    title: Migration applied cleanly\n"
        "    kind: acceptance\n",
        encoding="utf-8",
    )
    store.record_link(
        "jira:IPG-1142@projectx",
        {
            "worktree": str(wt),
            "branch": "IPG-1142--remove-legacy",
            "repo": str(tmp_path / "projectx"),
            "issue": "IPG-1142",
        },
    )
    store.upsert_prodtest(
        "IPG-1142",
        status="pending_prodtest",
        plan_path="",
        plan_revision=0,
        plan_risk="",
    )

    for ref in ("IPG-1142", "jira:IPG-1142@projectx"):
        out = prodtest_plan.read_prodtest_plan(ref)
        assert out["issue_key"] == "IPG-1142"
        assert out["plan_path"] == str(plan)
        assert out["plan_revision"] == 1
        assert out["plan_risk"] == "high"
        assert out["plan_diff_hash"] == "sha256:abc123"
        assert out["summary"] == "Remove legacy bulk IBAN APIs"
        assert len(out["cases"]) == 1
        assert out["cases"][0]["id"] == "TC1"


def test_read_prodtest_plan_falls_back_to_registered_repo_when_plan_path_stale(
    isolated_config: Path, tmp_path: Path
) -> None:
    repo = tmp_path / "projectx"
    plan = repo / ".workagent" / "prodtest" / "plans" / "IPG-1069.yaml"
    plan.parent.mkdir(parents=True)
    plan.write_text(
        "issue: IPG-1069\nrevision: 2\nrisk: medium\nsummary: Repo fallback\ncases: []\n",
        encoding="utf-8",
    )
    from workagent import store_sqlite as sq, store_trackers as st

    db = sq.db_path()
    sq.init_db(db)
    st.register_repo_row_unlinked(db, "projectx", str(repo))
    store.upsert_prodtest(
        "IPG-1069",
        status="pending_prodtest",
        plan_path=str(tmp_path / "deleted-wt" / ".workagent" / "prodtest" / "plans" / "IPG-1069.yaml"),
    )

    out = prodtest_plan.read_prodtest_plan("IPG-1069")
    assert out["issue_key"] == "IPG-1069"
    assert out["plan_path"] == str(plan)
    assert out["plan_revision"] == 2
    assert out["plan_risk"] == "medium"
    assert out["summary"] == "Repo fallback"


def test_read_prodtest_plan_falls_back_to_release_sha_git_blob(
    isolated_config: Path, tmp_path: Path
) -> None:
    import subprocess

    repo = tmp_path / "gitrepo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    plan = repo / ".workagent" / "prodtest" / "plans" / "IPG-1099.yaml"
    plan.parent.mkdir(parents=True)
    plan.write_text(
        "issue: IPG-1099\nrevision: 4\nrisk:\n  level: critical\nsummary: From release sha\ncases: []\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "add plan"], cwd=repo, check=True)
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    plan.unlink()

    from workagent import store_sqlite as sq, store_trackers as st

    db = sq.db_path()
    sq.init_db(db)
    st.register_repo_row_unlinked(db, "gitrepo", str(repo))
    store.upsert_prodtest(
        "IPG-1099",
        status="pending_prodtest",
        plan_path="",
        release_sha=sha,
    )

    out = prodtest_plan.read_prodtest_plan("IPG-1099")
    assert out["issue_key"] == "IPG-1099"
    assert out["plan_path"] == f"{sha[:12]}:.workagent/prodtest/plans/IPG-1099.yaml"
    assert out["plan_revision"] == 4
    assert out["plan_risk"] == "critical"
    assert out["summary"] == "From release sha"


def test_read_prodtest_plan_rejects_non_yaml_stored_path(
    isolated_config: Path, tmp_path: Path
) -> None:
    bad = tmp_path / "IPG-50.txt"
    bad.write_text("not yaml", encoding="utf-8")
    store.upsert_prodtest("IPG-50", status="pending", plan_path=str(bad))

    with pytest.raises(prodtest_plan.PlanPathError):
        prodtest_plan.read_prodtest_plan("IPG-50")


def test_read_prodtest_plan_expands_tilde_in_stored_path(
    isolated_config: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    plan = tmp_path / "plans" / "IPG-77.yaml"
    plan.parent.mkdir(parents=True)
    plan.write_text("issue: IPG-77\nrevision: 1\nsummary: Tilde path\ncases: []\n", encoding="utf-8")
    store.upsert_prodtest("IPG-77", status="pending", plan_path="~/plans/IPG-77.yaml")

    out = prodtest_plan.read_prodtest_plan("IPG-77")
    assert out["plan_path"] == str(plan)
    assert out["summary"] == "Tilde path"


def test_read_prodtest_plan_skips_repo_scan_when_plan_found_directly(
    isolated_config: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = tmp_path / "IPG-78.yaml"
    plan.write_text("issue: IPG-78\nrevision: 1\nsummary: Direct hit\ncases: []\n", encoding="utf-8")
    store.upsert_prodtest("IPG-78", status="pending", plan_path=str(plan))

    called = False

    def _boom(_entry):
        nonlocal called
        called = True
        raise AssertionError("_candidate_repo_dirs should not run on direct hit")

    monkeypatch.setattr(prodtest_plan, "_candidate_repo_dirs", _boom)
    out = prodtest_plan.read_prodtest_plan("IPG-78")
    assert out["summary"] == "Direct hit"
    assert not called


def test_read_prodtest_plan_ignores_invalid_release_sha(
    isolated_config: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from workagent import store_sqlite as sq, store_trackers as st

    repo = tmp_path / "gitrepo"
    repo.mkdir()
    db = sq.db_path()
    sq.init_db(db)
    st.register_repo_row_unlinked(db, "gitrepo", str(repo))
    store.upsert_prodtest("IPG-79", status="pending_prodtest", plan_path="", release_sha="--help")

    def _fail_run(*_args, **_kwargs):
        raise AssertionError("subprocess.run must not be called for invalid release_sha")

    monkeypatch.setattr(prodtest_plan.subprocess, "run", _fail_run)
    with pytest.raises(FileNotFoundError):
        prodtest_plan.read_prodtest_plan("IPG-79")
