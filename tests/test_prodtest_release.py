"""Tests for workagent.prodtest_release and prodtest_release_runs store (issue #316)."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from workagent import prodtest_release as pr
from workagent import store


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True, capture_output=True, text=True,
    )
    return (res.stdout or "").strip()


def _make_plan_yaml(issue_key: str, risk: str = "medium", rev: int = 1) -> str:
    return (
        f"issue: {issue_key}\n"
        f"revision: {rev}\n"
        f"risk: {risk}\n"
        "checks:\n"
        "  - id: c1\n"
        "    title: smoke check\n"
    )


def _init_release_repo(tmp_path: Path) -> tuple[Path, str, str]:
    repo = tmp_path / "svc"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "t@t.local")
    _git(repo, "config", "user.name", "Test")
    plans_dir = repo / ".workagent" / "prodtest" / "plans"
    plans_dir.mkdir(parents=True)
    (plans_dir / "OLD-1.yaml").write_text(_make_plan_yaml("OLD-1"), encoding="utf-8")
    (repo / ".workagent" / "prodtest.yaml").write_text(
        "version_check:\n  url: https://prod.example/version\n  consecutive: 1\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "OLD-1: old feature")
    old_tip = _git(repo, "rev-parse", "HEAD")

    (plans_dir / "FEAT-1.yaml").write_text(_make_plan_yaml("FEAT-1", risk="high", rev=2), encoding="utf-8")
    (plans_dir / "FEAT-2.yaml").write_text(_make_plan_yaml("FEAT-2", risk="low", rev=1), encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "FEAT-1 FEAT-2: new features")

    (repo / "README.md").write_text("bump\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "chore: bump deps")
    release_sha = _git(repo, "rev-parse", "HEAD")
    return repo, old_tip, release_sha


# ── Pure rollup & report rendering ──────────────────────────────────────────

def test_rollup_overall_status_precedence():
    assert pr.rollup_overall_status([]) == "skipped"
    assert pr.rollup_overall_status([{"status": "passed"}], gate_blocked=True) == "blocked"
    assert pr.rollup_overall_status([{"status": "passed"}, {"status": "passed"}]) == "passed"
    assert pr.rollup_overall_status([{"status": "passed"}, {"status": "blocked"}]) == "blocked"
    assert pr.rollup_overall_status([{"status": "blocked"}, {"status": "failed"}]) == "failed"


def test_render_overall_report_contains_sections_and_redacts():
    md = pr.render_overall_report({
        "repo_key": "svc",
        "release_branch": "release",
        "release_sha": "abcdef1234567890",
        "mr_url": "https://gl/mr/5",
        "status": "failed",
        "pipeline_status": "success",
        "pipeline_url": "https://gl/p/99",
        "version_gate": {"status": "matched", "observed": "abcdef1", "waited_s": 12},
        "feature_results": [
            {"issue_key": "FEAT-1", "plan_risk": "high", "plan_revision": 2, "status": "failed",
             "report_file": "/tmp/r/FEAT-1/report.md", "gaps_file": ""},
        ],
        "uncovered_subjects": ["chore: bump deps"],
        "started_at": "2026-12-21T00:00:00+00:00",
        "finished_at": "2026-12-21T00:02:00+00:00",
    })
    assert "workagent:prodtest-release-summary v1" in md
    assert "Deployment Verification" in md
    assert "FEAT-1" in md
    assert "chore: bump deps" in md


# ── SQLite prodtest_release_runs CRUD ───────────────────────────────────────

def test_store_prodtest_release_runs_crud():
    rid = store.insert_prodtest_release_run(
        repo_key="svc-a",
        release_branch="release",
        release_sha="1" * 40,
        old_tip="0" * 40,
        mr_url="https://gl/mr/1",
        status="running",
        run_dir="/tmp/run1",
        uncovered_subjects=["chore: x"],
    )
    assert rid > 0
    row = store.get_prodtest_release_run(rid)
    assert row is not None
    assert row["repo_key"] == "svc-a"
    assert row["status"] == "running"
    assert row["uncovered_subjects"] == ["chore: x"]

    store.update_prodtest_release_run(
        rid,
        status="passed",
        pipeline_status="success",
        pipeline_url="https://gl/p/1",
        version_gate={"status": "matched"},
        report_file="/tmp/run1/overall-report.md",
        feature_results=[{"issue_key": "FEAT-1", "status": "passed"}],
        finished_at="2026-12-21T01:00:00+00:00",
    )
    updated = store.get_prodtest_release_run(rid)
    assert updated["status"] == "passed"
    assert updated["version_gate"] == {"status": "matched"}
    assert updated["feature_results"] == [{"issue_key": "FEAT-1", "status": "passed"}]

    rows = store.list_prodtest_release_runs(repo_key="svc-a")
    assert len(rows) == 1
    assert store.list_prodtest_release_runs(repo_key="other") == []


# ── collect_release_plans ───────────────────────────────────────────────────

def test_collect_release_plans_scoped_strictly_to_range(tmp_path: Path):
    repo, old_tip, release_sha = _init_release_repo(tmp_path)
    plans, uncovered = pr.collect_release_plans("svc", str(repo), release_sha, old_tip=old_tip)
    keys = [p.issue_key for p in plans]
    assert keys == ["FEAT-1", "FEAT-2"]
    assert "OLD-1" not in keys
    assert uncovered == ["chore: bump deps"]


# ── run_release_prodtests end-to-end (mocked gates & harness) ───────────────

def _register_repo(repo: Path, monkeypatch) -> None:
    monkeypatch.setattr(store, "load_repos", lambda: {
        "svc": {
            "name": "svc",
            "path": str(repo),
            "default_branch": "main",
            "release_branch": "release",
            "tool": "glab",
        }
    })


def test_run_release_prodtests_zero_plans_skips_cleanly(tmp_path: Path, monkeypatch):
    repo, old_tip, release_sha = _init_release_repo(tmp_path)
    _register_repo(repo, monkeypatch)
    # Use release_sha..release_sha (no new plans) + a commit with no plan
    (repo / "notes.txt").write_text("x\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "docs: update notes")
    tip2 = _git(repo, "rev-parse", "HEAD")

    res = pr.run_release_prodtests("svc", release_sha=tip2, old_tip=release_sha)
    assert res["status"] == "skipped"
    assert res["reason"] == "no-plans"
    assert res["uncovered_subjects"] == ["docs: update notes"]
    assert Path(res["report_file"]).is_file()
    assert Path(res["summary_file"]).is_file()
    row = store.get_prodtest_release_run(res["release_run_id"])
    assert row["status"] == "skipped"


def test_run_release_prodtests_pipeline_gate_failure_blocks_without_harness(tmp_path: Path, monkeypatch):
    repo, old_tip, release_sha = _init_release_repo(tmp_path)
    _register_repo(repo, monkeypatch)

    posted: list[tuple[str, str]] = []
    monkeypatch.setattr(
        pr._gate, "wait_for_release_pipeline",
        lambda *a, **kw: {"status": "failure", "url": "https://gl/p/bad", "error": "deploy failed"},
    )
    monkeypatch.setattr(pr, "_post_mr_summary", lambda url, md: posted.append((url, md)))

    from workagent import cli_prodtest_checks as _checks
    called = []
    monkeypatch.setattr(_checks, "_run_locked", lambda *a, **kw: called.append(a))

    res = pr.run_release_prodtests(
        "svc", release_sha=release_sha, old_tip=old_tip, mr_url="https://gl/mr/42",
    )
    assert res["status"] == "blocked"
    assert res["pipeline_status"] == "failure"
    assert called == []
    assert len(res["feature_results"]) == 2
    assert all(f["status"] == "blocked" for f in res["feature_results"])
    assert len(posted) == 1 and posted[0][0] == "https://gl/mr/42"


def test_run_release_prodtests_sequential_continue_on_failure(tmp_path: Path, monkeypatch):
    repo, old_tip, release_sha = _init_release_repo(tmp_path)
    _register_repo(repo, monkeypatch)

    monkeypatch.setattr(
        pr._gate, "wait_for_release_pipeline",
        lambda *a, **kw: {"status": "success", "url": "https://gl/p/ok", "waited_s": 5, "attempts": 1},
    )
    monkeypatch.setattr(
        pr._gate, "wait_for_deployed_version",
        lambda *a, **kw: {"status": "matched", "expected": release_sha[:7], "observed": release_sha[:7], "waited_s": 3, "attempts": 1},
    )
    monkeypatch.setattr(pr, "_post_mr_summary", lambda url, md: None)

    from workagent import cli_prodtest_checks as _checks
    executed: list[str] = []

    def _fake_run_locked(ik, entry, plan_file, sha, issue_url, fix_mode, skip_vg, sub_dir, *a, **kw):
        executed.append(ik)
        assert skip_vg is True
        assert kw.get("verified_version_gate", {}).get("status") == "matched"
        Path(sub_dir).mkdir(parents=True, exist_ok=True)
        (Path(sub_dir) / "report.md").write_text(f"# Report {ik}\n", encoding="utf-8")
        status = "failed" if ik == "FEAT-1" else "passed"
        store.upsert_prodtest(ik, repo_key="svc", status=status)

    monkeypatch.setattr(_checks, "_run_locked", _fake_run_locked)

    res = pr.run_release_prodtests("svc", release_sha=release_sha, old_tip=old_tip)
    assert executed == ["FEAT-1", "FEAT-2"]
    assert res["status"] == "failed"
    assert {f["issue_key"]: f["status"] for f in res["feature_results"]} == {
        "FEAT-1": "failed",
        "FEAT-2": "passed",
    }
    assert Path(res["report_file"]).is_file()
    row = store.get_prodtest_release_run(res["release_run_id"])
    assert row["status"] == "failed"
    assert len(row["feature_results"]) == 2


def test_run_release_prodtests_skip_plan_binding_forwarded_and_recorded(tmp_path: Path, monkeypatch):
    import json as _json
    from workagent import cli
    from tests.cli_helpers import runner

    repo, old_tip, release_sha = _init_release_repo(tmp_path)
    _register_repo(repo, monkeypatch)

    monkeypatch.setattr(
        pr._gate, "wait_for_release_pipeline",
        lambda *a, **kw: {"status": "success", "url": "https://gl/p/ok", "waited_s": 1, "attempts": 1},
    )
    monkeypatch.setattr(
        pr._gate, "wait_for_deployed_version",
        lambda *a, **kw: {"status": "matched", "expected": release_sha[:7], "observed": release_sha[:7], "waited_s": 1, "attempts": 1},
    )
    monkeypatch.setattr(pr, "_post_mr_summary", lambda url, md: None)

    from workagent import cli_prodtest_checks as _checks
    seen_skip: list[bool] = []

    def _fake_run_locked(ik, entry, plan_file, sha, issue_url, fix_mode, skip_vg, sub_dir, *a, **kw):
        seen_skip.append(bool(kw.get("skip_plan_binding")))
        Path(sub_dir).mkdir(parents=True, exist_ok=True)
        (Path(sub_dir) / "report.md").write_text(f"# Report {ik}\n", encoding="utf-8")
        store.upsert_prodtest(
            ik, repo_key="svc", status="passed",
            run_results=_json.dumps({
                "overall": "PASS",
                "plan_binding_skipped": True,
                "plan_binding_warning": f"plan/release binding blocked:plan-changed-since-release for {ik}",
            }),
        )

    monkeypatch.setattr(_checks, "_run_locked", _fake_run_locked)

    res = pr.run_release_prodtests(
        "svc", release_sha=release_sha, old_tip=old_tip, skip_plan_binding=True,
    )
    assert seen_skip == [True, True]
    assert res["status"] == "passed"
    assert res.get("plan_binding_skipped") is True
    assert all(f.get("plan_binding_skipped") is True for f in res["feature_results"])
    assert all("blocked:plan-changed-since-release" in str(f.get("plan_binding_warning") or "") for f in res["feature_results"])
    report_md = Path(res["report_file"]).read_text(encoding="utf-8")
    assert "--skip-plan-binding" in report_md

    # Subsequent non-skipped run does not inherit stale plan_binding_warning
    # even when _run_locked does not overwrite run_results.
    monkeypatch.setattr(_checks, "_run_locked", lambda *a, **kw: None)
    res_clean = pr.run_release_prodtests(
        "svc", release_sha=release_sha, old_tip=old_tip,
        skip_plan_binding=False,
    )
    assert not res_clean.get("plan_binding_skipped")
    assert all("plan_binding_skipped" not in f for f in res_clean["feature_results"])
    assert all("plan_binding_warning" not in f for f in res_clean["feature_results"])

    # Dry-run via CLI exposes skip_plan_binding for --repo release runs.
    r_dry = runner.invoke(cli.app, [
        "prodtest", "run", "--repo", "svc", "--release-sha", release_sha,
        "--old-tip", old_tip, "--skip-plan-binding", "--dry-run", "--json",
    ])
    assert r_dry.exit_code == 0, r_dry.output
    assert _json.loads(r_dry.stdout)["skip_plan_binding"] is True
