"""CLI prodtest plan tests (Task 4)."""
from __future__ import annotations

import json

from workagent import cli

from tests.cli_helpers import runner, _invoke


def test_plan_dry_run_no_harness(isolated_config, tmp_path, monkeypatch):
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    wt_dir = tmp_path / "wt"
    wt_dir.mkdir()
    links = {"jira:IPG-1": {"issue": "IPG-1", "branch": "feat/IPG-1-x",
                             "repo": str(repo_dir), "worktree": str(wt_dir),
                             "issue_url": "https://tribe.jibit.cloud/browse/IPG-1"}}
    monkeypatch.setattr(cli.store, "load_links", lambda **k: dict(links))
    monkeypatch.setattr(cli.repos, "default_branch", lambda repo: "main")
    r = runner.invoke(cli.app, ["prodtest", "plan", "IPG-1", "--dry-run", "--json"])
    assert r.exit_code == 0, r.output
    out = json.loads(r.stdout)
    assert out["dry_run"] is True
    assert "plan" in json.dumps(out).lower()


def test_plan_dry_run_update_detected(isolated_config, tmp_path, monkeypatch):
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    wt_dir = tmp_path / "wt"
    wt_dir.mkdir()
    plan = wt_dir / ".workagent" / "prodtest" / "plans" / "IPG-1.yaml"
    plan.parent.mkdir(parents=True)
    plan.write_text("plan_version: 1\n")
    links = {"jira:IPG-1": {"issue": "IPG-1", "branch": "feat/IPG-1-x",
                             "repo": str(repo_dir), "worktree": str(wt_dir),
                             "issue_url": "https://tribe.jibit.cloud/browse/IPG-1"}}
    monkeypatch.setattr(cli.store, "load_links", lambda **k: dict(links))
    monkeypatch.setattr(cli.repos, "default_branch", lambda repo: "main")
    r = runner.invoke(cli.app, ["prodtest", "plan", "IPG-1", "--dry-run", "--json"])
    assert r.exit_code == 0, r.output
    out = json.loads(r.stdout)
    assert out["update"] is True


def test_finish_plan_rejects_invalid_plan_without_commit_push_or_upsert(isolated_config, tmp_path, monkeypatch, capsys):
    import pytest
    import typer
    import yaml
    from workagent import cli_prodtest, store_sqlite as sq

    db = tmp_path / "state.db"
    sq.ensure_schema(db)
    monkeypatch.setattr(cli.store, "get_prodtest", lambda key: sq.get_prodtest(db, key))
    upserts: list[tuple] = []
    monkeypatch.setattr(cli.store, "upsert_prodtest", lambda key, **kw: upserts.append((key, kw)))

    wt = tmp_path / "wt"
    plan = wt / ".workagent" / "prodtest" / "plans" / "IPG-992.yaml"
    plan.parent.mkdir(parents=True)
    # 7 cases + 2 smoke exceed budget.max_cases=8 (exact repro from #418).
    case = {
        "id": "TC1",
        "title": "Check endpoint",
        "kind": "acceptance",
        "safety": "read-only",
        "priority": "must",
        "covers": {"acceptance": ["AC1"]},
        "subject": "api",
        "if_fails": {"severity": "high", "suspect_hint": "code"},
        "steps": [{
            "id": "s1",
            "tool": "http",
            "request": {"method": "GET", "url": "https://example.test/health"},
            "expect": [{"type": "status", "equals": 200}],
        }],
    }
    cases = [dict(case, id=f"TC{i}") for i in range(1, 8)]
    plan.write_text(yaml.safe_dump({
        "plan_version": 1,
        "issue": "IPG-992",
        "summary": "Budget overrun plan",
        "risk": {"level": "low"},
        "change_kinds": ["backend"],
        "budget": {"max_cases": 8, "max_minutes": 10},
        "not_covered": [],
        "smoke": ["SM1", "SM2"],
        "cases": cases,
    }), encoding="utf-8")

    git_calls: list[tuple] = []
    monkeypatch.setattr("workagent.errors.run_cmd", lambda *a, **k: git_calls.append(a))
    comments: list[tuple] = []
    monkeypatch.setattr("workagent.issue_comments.post_issue_comment", lambda *a, **k: comments.append(a))
    monkeypatch.setattr("workagent.harness_summary.last_assistant_text", lambda sf: "")
    monkeypatch.setattr("workagent.prodtest_result.parse_result_line",
                        lambda text, wt2, tag: {"revision": 1, "risk": "low", "summary_markdown": "ok"})

    with pytest.raises(typer.Exit) as exc:
        cli_prodtest._finish_plan("IPG-992", "IPG-992", str(wt), str(tmp_path),
                                  "feat/IPG-992", plan, "https://jira.test/IPG-992", {"session_file": ""})
    assert exc.value.exit_code == 1
    err_out = capsys.readouterr().err
    assert "7 cases + 2 smoke exceed budget.max_cases=8" in err_out
    assert "refusing to commit/push" in err_out
    assert git_calls == []
    assert comments == []
    assert upserts == []


def test_finish_plan_rejects_validator_exception(isolated_config, tmp_path, monkeypatch, capsys):
    import pytest
    import typer
    from workagent import cli_prodtest

    wt = tmp_path / "wt"
    plan = wt / ".workagent" / "prodtest" / "plans" / "IPG-993.yaml"
    plan.parent.mkdir(parents=True)
    plan.write_text("plan_version: 1\n", encoding="utf-8")

    git_calls: list[tuple] = []
    upserts: list[tuple] = []
    monkeypatch.setattr("workagent.errors.run_cmd", lambda *a, **k: git_calls.append(a))
    monkeypatch.setattr(cli.store, "upsert_prodtest", lambda key, **kw: upserts.append((key, kw)))
    monkeypatch.setattr("workagent.harness_summary.last_assistant_text", lambda sf: "")
    monkeypatch.setattr("workagent.prodtest_result.parse_result_line",
                        lambda text, wt2, tag: {"revision": 1, "risk": "low"})
    monkeypatch.setattr("workagent.prodtest_scripts.run_validate",
                        lambda p, m: (_ for _ in ()).throw(RuntimeError("validator crashed")))

    with pytest.raises(typer.Exit) as exc:
        cli_prodtest._finish_plan("IPG-993", "IPG-993", str(wt), str(tmp_path),
                                  "feat/IPG-993", plan, "", {"session_file": ""})
    assert exc.value.exit_code == 1
    assert "plan validation failed: validator crashed" in capsys.readouterr().err
    assert git_calls == []
    assert upserts == []


def test_prodtest_plan_cli_exits_nonzero_on_invalid_plan(isolated_config, tmp_path, monkeypatch):
    from workagent import cli_prodtest_plan as _cpp

    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    wt_dir = tmp_path / "wt"
    plan = wt_dir / ".workagent" / "prodtest" / "plans" / "IPG-994.yaml"
    plan.parent.mkdir(parents=True)

    links = {"jira:IPG-994": {"issue": "IPG-994", "branch": "feat/IPG-994",
                              "repo": str(repo_dir), "worktree": str(wt_dir),
                              "issue_url": "https://tribe.jibit.cloud/browse/IPG-994"}}
    monkeypatch.setattr(cli.store, "load_links", lambda **k: dict(links))
    monkeypatch.setattr(cli.store, "get_prodtest", lambda key: None)
    monkeypatch.setattr(cli.repos, "default_branch", lambda repo: "main")
    monkeypatch.setattr(_cpp, "_run_harness",
                        lambda *a, **k: plan.write_text("plan_version: 99\n", encoding="utf-8"))
    git_calls: list[tuple] = []
    upserts: list[tuple] = []
    monkeypatch.setattr("workagent.errors.run_cmd", lambda *a, **k: git_calls.append(a))
    monkeypatch.setattr(cli.store, "upsert_prodtest", lambda key, **kw: upserts.append((key, kw)))

    r = runner.invoke(cli.app, ["prodtest", "plan", "IPG-994", "--launch", "--no-tty"])
    assert r.exit_code == 1, r.output
    assert "plan_version must be 1" in (r.stdout + r.stderr)
    assert git_calls == []
    assert upserts == []
