from __future__ import annotations

import pytest
from workagent import cli_flow_steps, store_flows
from workagent.errors import HarnessError


def test_validate_template_allows_release_rollback_and_prodtest_rollback():
    store_flows.validate_template([
        {"kind": "cleanup", "config": {}},
        {"kind": "release", "config": {}},
        {"kind": "rollback", "config": {"trigger": "on_failure"}},
    ])
    store_flows.validate_template([
        {"kind": "cleanup", "config": {}},
        {"kind": "release", "config": {}},
        {"kind": "prodtest_run", "config": {}},
        {"kind": "rollback", "config": {"trigger": "on_failure"}},
    ])
    store_flows.validate_template([
        {"kind": "rollback", "config": {"trigger": "always", "ref": "v1.0.0"}},
    ])


def test_validate_template_rejects_invalid_rollback_placement_and_duplicates():
    with pytest.raises(HarnessError, match="at most one 'rollback'"):
        store_flows.validate_template([
            {"kind": "rollback", "config": {"trigger": "always"}},
            {"kind": "rollback", "config": {"trigger": "always"}},
        ])
    with pytest.raises(HarnessError, match="immediately follow"):
        store_flows.validate_template([
            {"kind": "sync", "config": {}},
            {"kind": "rollback", "config": {"trigger": "on_failure"}},
        ])
    with pytest.raises(HarnessError, match="last step"):
        store_flows.validate_template([
            {"kind": "cleanup", "config": {}},
            {"kind": "release", "config": {}},
            {"kind": "rollback", "config": {"trigger": "on_failure"}},
            {"kind": "sync", "config": {}},
        ])


def test_rollback_is_sequential_only_and_not_harness_step():
    assert "rollback" in store_flows.STEP_KINDS
    assert "rollback" in store_flows.SEQUENTIAL_ONLY_STEPS
    assert "rollback" not in store_flows.HARNESS_STEP_KINDS


def test_run_rollback_step_uses_old_tip_fallback(monkeypatch):
    seen: dict = {}
    from workagent import cli_rollback, release_lock

    monkeypatch.setattr(release_lock, "locked", lambda path: False)

    def fake_apply(repo, ref, **kw):
        seen.update(repo=repo, ref=ref, **kw)
        return {"status": "success", "pipeline_id": 12, "web_url": "https://ex/12"}

    monkeypatch.setattr(cli_rollback, "run_rollback_apply", fake_apply)
    snap = {"repo": "svc", "last_release": {"old_tip": "abc1234", "pinned_sha": "def5678"}}
    out = cli_flow_steps.run_rollback_step(snap, {"trigger": "on_failure"}, True, lambda *a, **k: {}, lambda *a, **k: {})
    assert seen["ref"] == "abc1234"
    assert seen["wait"] is True
    assert out["pipeline_id"] == 12


def test_run_rollback_step_missing_ref_and_old_tip_raises_exit_2(monkeypatch):
    from workagent import release_lock
    monkeypatch.setattr(release_lock, "locked", lambda path: False)
    with pytest.raises(HarnessError) as exc:
        cli_flow_steps.run_rollback_step({"repo": "svc"}, {"trigger": "on_failure"}, True, lambda *a, **k: {}, lambda *a, **k: {})
    assert exc.value.exit_code == 2
    assert "old_tip" in str(exc.value)


def _seed_flow(isolated_config, steps: list[dict], repo_snapshot: dict | None = None) -> int:
    from workagent import store
    store.create_template(label="rb_test", name="rb_test", steps=steps)
    snap = dict(repo_snapshot) if repo_snapshot is not None else {"repo": "svc", "release_branch": "master"}
    snap.setdefault("launch_ref", "svc")
    flow = store.create_flow(
        template_label="rb_test",
        worktree_ref="",
        effective_steps=steps,
        repo_snapshot=snap,
    )
    return int(flow["id"])


def test_flow_run_on_failure_skipped_when_release_succeeds(isolated_config, monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli, cli_flow, store

    fid = _seed_flow(isolated_config, [
        {"kind": "cleanup", "config": {}},
        {"kind": "release", "config": {}},
        {"kind": "rollback", "config": {"trigger": "on_failure"}},
    ])
    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda *a, **kw: ("wt-1", {"repo": "svc"}, None))
    monkeypatch.setattr(cli_flow, "_run_cleanup_step", lambda *a, **kw: {"status": "done"})
    monkeypatch.setattr(
        cli_flow, "_run_release_step",
        lambda *a, **kw: {"status": "done", "pinned_sha": "def5678", "old_tip": "abc1234", "mr_url": "https://ex/mr/1", "released_issues": []},
    )
    called = []
    monkeypatch.setattr(cli_flow, "_run_rollback_step", lambda *a, **kw: called.append(1) or {})

    r = CliRunner().invoke(cli.app, ["flow", "run", "--resume", str(fid)])
    assert r.exit_code == 0, r.output
    assert called == []
    flow = store.get_flow(fid, include_deleted_worktrees=True)
    assert flow["status"] == "done"
    assert flow["step_results"][2]["kind"] == "rollback"
    assert flow["step_results"][2]["status"] == "skipped"


def test_flow_run_on_failure_triggers_old_tip_and_keeps_flow_failed(isolated_config, monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli, cli_flow, cli_rollback, release_lock, store, store_sqlite

    fid = _seed_flow(
        isolated_config,
        [
            {"kind": "cleanup", "config": {}},
            {"kind": "release", "config": {}},
            {"kind": "prodtest_run", "config": {}},
            {"kind": "rollback", "config": {"trigger": "on_failure"}},
        ],
        repo_snapshot={"repo": "svc", "release_branch": "master"},
    )
    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda *a, **kw: ("wt-1", {"repo": "svc"}, None))
    monkeypatch.setattr(cli_flow, "_run_cleanup_step", lambda *a, **kw: {"status": "done"})
    monkeypatch.setattr(
        cli_flow, "_run_release_step",
        lambda *a, **kw: {"status": "done", "pinned_sha": "def5678", "old_tip": "abc1234", "mr_url": "https://ex/mr/1", "released_issues": []},
    )
    monkeypatch.setattr(
        cli_flow, "_run_prodtest_run_step",
        lambda *a, **kw: (_ for _ in ()).throw(HarnessError("smoke test failed", exit_code=1)),
    )
    monkeypatch.setattr(release_lock, "locked", lambda path: False)
    seen: dict = {}

    def fake_apply(repo, ref, **kw):
        seen.update(repo=repo, ref=ref, **kw)
        return {
            "repo": repo, "release_branch": "master",
            "target_ref": ref, "target_sha": "abc1234",
            "pipeline_id": 42, "pipeline_status": "passed",
            "web_url": "https://ex/rb/42",
        }

    monkeypatch.setattr(cli_rollback, "run_rollback_apply", fake_apply)

    r = CliRunner().invoke(cli.app, ["flow", "run", "--resume", str(fid)])
    assert r.exit_code == 1
    flow = store.get_flow(fid, include_deleted_worktrees=True)
    assert seen.get("ref") == "abc1234", f"output={r.output!r} step_results={flow['step_results']!r}"
    assert flow["status"] == "failed"
    rb_res = flow["step_results"][-1]
    assert rb_res["kind"] == "rollback"
    assert rb_res["status"] == "ok"
    rb_id = int(str(rb_res["run_id"]).removeprefix("db-"))
    rb_run = store_sqlite.get_run(store_sqlite.db_path(), rb_id, include_deleted_worktrees=True)
    assert rb_run["metadata"]["pipeline_id"] == 42
    assert rb_run["metadata"]["target_ref"] == "abc1234"
    assert rb_run["metadata"]["pipeline_status"] == "passed"
    assert rb_run["metadata"]["web_url"] == "https://ex/rb/42"


def test_flow_run_standalone_always_rollback_finishes_done(isolated_config, monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli, cli_flow, cli_rollback, release_lock, store, store_sqlite

    fid = _seed_flow(
        isolated_config,
        [{"kind": "rollback", "config": {"trigger": "always", "ref": "v1.2.3"}}],
        repo_snapshot={"repo": "svc", "release_branch": "master"},
    )
    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda *a, **kw: ("", {"repo": "svc"}, None))
    monkeypatch.setattr(release_lock, "locked", lambda path: False)
    monkeypatch.setattr(
        cli_rollback, "run_rollback_apply",
        lambda repo, ref, **kw: {
            "repo": repo, "release_branch": "master",
            "target_ref": ref, "target_sha": "deadbeef",
            "pipeline_id": 55, "pipeline_status": "success",
            "web_url": "https://ex/rb/55",
        },
    )

    r = CliRunner().invoke(cli.app, ["flow", "run", "--resume", str(fid)])
    assert r.exit_code == 0, r.output
    flow = store.get_flow(fid, include_deleted_worktrees=True)
    assert flow["status"] == "done"
    rb_res = flow["step_results"][0]
    assert rb_res["kind"] == "rollback"
    assert rb_res["status"] == "ok"
    rb_id = int(str(rb_res["run_id"]).removeprefix("db-"))
    rb_run = store_sqlite.get_run(store_sqlite.db_path(), rb_id, include_deleted_worktrees=True)
    assert rb_run["metadata"]["pipeline_id"] == 55
    assert rb_run["metadata"]["target_ref"] == "v1.2.3"
    assert rb_run["metadata"]["pipeline_status"] == "success"


def test_flow_run_fresh_standalone_always_rollback_resolves_repo_and_records_meta(isolated_config, tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli, cli_rollback, release_lock, store, store_sqlite

    store.create_template(
        label="rb_fresh",
        name="rb_fresh",
        steps=[{"kind": "rollback", "config": {"trigger": "always", "ref": "v2.0.0"}}],
    )
    repo_dir = tmp_path / "svc"
    repo_dir.mkdir()
    r_add = CliRunner().invoke(
        cli.app,
        ["repo", "add", "--name", "svc", "--path", str(repo_dir), "--tracker", "github:acme/svc", "--no-fetch", "--release-branch", "master"],
    )
    assert r_add.exit_code == 0, r_add.output
    monkeypatch.setattr(release_lock, "locked", lambda path: False)
    seen: dict = {}

    def fake_apply(repo, ref, **kw):
        seen.update(repo=repo, ref=ref)
        return {
            "repo": str(repo_dir), "release_branch": "master",
            "status": "triggered",
            "target_ref": ref, "target_sha": "faceb00c",
            "var_name": "ROLLBACK_VERSION", "raw": False,
            "pipeline_id": 66, "pipeline_status": "passed",
            "web_url": "https://ex/rb/66",
        }

    monkeypatch.setattr(cli_rollback, "run_rollback_apply", fake_apply)
    r = CliRunner().invoke(cli.app, ["flow", "run", "rb_fresh", "svc"])
    assert r.exit_code == 0, r.output
    assert seen["repo"] == "svc"
    assert seen["ref"] == "v2.0.0"

    runs = [row for row in store_sqlite.list_runs(store_sqlite.db_path()) if row.get("session_type") == "rollback"]
    assert len(runs) == 1
    meta = runs[0]["metadata"]
    assert meta["var_name"] == "ROLLBACK_VERSION"
    assert meta["raw"] is False
    assert meta["pipeline_id"] == 66


def test_run_rollback_step_preserves_repo_name_and_computed_status(monkeypatch):
    from workagent import cli_rollback, release_lock

    monkeypatch.setattr(release_lock, "locked", lambda path: False)
    monkeypatch.setattr(
        cli_rollback, "run_rollback_apply",
        lambda repo, ref, **kw: {
            "repo": "/abs/path/to/svc",
            "status": "triggered",
            "pipeline_id": 12,
            "web_url": "https://ex/12",
        },
    )
    snap = {"repo": "svc", "last_release": {"old_tip": "abc1234", "pinned_sha": "def5678"}}
    out = cli_flow_steps.run_rollback_step(snap, {"trigger": "on_failure"}, True, lambda *a, **k: {}, lambda *a, **k: {})
    assert out["repo"] == "svc"
    assert out["status"] == "triggered"


def test_flow_run_on_failure_failed_rollback_retains_audit_metadata_and_repo_args(isolated_config, tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli, cli_flow, cli_rollback, gitsmith, release_lock, store, store_sqlite

    store_sqlite.init_db(store_sqlite.db_path())
    repo_dir = tmp_path / "svc"
    repo_dir.mkdir()
    r_add = CliRunner().invoke(
        cli.app,
        ["repo", "add", "--name", "svc", "--path", str(repo_dir),
         "--tracker", "github:acme/svc", "--no-fetch", "--release-branch", "master"],
    )
    assert r_add.exit_code == 0, r_add.output

    fid = _seed_flow(
        isolated_config,
        [
            {"kind": "cleanup", "config": {}},
            {"kind": "release", "config": {}},
            {"kind": "prodtest_run", "config": {}},
            {"kind": "rollback", "config": {"trigger": "on_failure"}},
        ],
        repo_snapshot={"repo": "svc", "release_branch": "master"},
    )
    monkeypatch.setattr(cli_flow, "_resolve_ref", lambda *a, **kw: ("wt-1", {"repo": "svc"}, None))
    monkeypatch.setattr(cli_flow, "_run_cleanup_step", lambda *a, **kw: {"status": "done"})
    monkeypatch.setattr(
        cli_flow, "_run_release_step",
        lambda *a, **kw: {"status": "done", "pinned_sha": "def5678", "old_tip": "abc1234", "mr_url": "https://ex/mr/1", "released_issues": []},
    )
    monkeypatch.setattr(
        cli_flow, "_run_prodtest_run_step",
        lambda *a, **kw: (_ for _ in ()).throw(HarnessError("smoke test failed", exit_code=1)),
    )
    monkeypatch.setattr(release_lock, "locked", lambda path: False)
    monkeypatch.setattr(
        gitsmith, "rollback_apply",
        lambda repo, ref, **kw: {
            "status": "triggered", "dry_run": False, "pipeline_id": 707,
            "pipeline_status": "running", "target_ref": ref, "target_sha": "abc1234",
            "release_branch": kw["branch"], "var_name": "ROLLBACK_VERSION", "raw": False,
            "web_url": "https://ex/rb/707",
        },
    )
    monkeypatch.setattr(
        gitsmith, "rollback_status",
        lambda *a, **kw: [{"pipeline_id": 707, "status": "failed", "web_url": "https://ex/rb/707"}],
    )
    monkeypatch.setattr(cli_rollback, "_sleep", lambda s: None)

    r = CliRunner().invoke(cli.app, ["flow", "run", "--resume", str(fid)])
    assert r.exit_code == 1
    flow = store.get_flow(fid, include_deleted_worktrees=True)
    rb_res = flow["step_results"][-1]
    assert rb_res["kind"] == "rollback"
    assert rb_res["status"] == "failed"
    rb_id = int(str(rb_res["run_id"]).removeprefix("db-"))
    rb_run = store_sqlite.get_run(store_sqlite.db_path(), rb_id, include_deleted_worktrees=True)
    assert rb_run["args"] == ["apply", "svc"]
    assert rb_run["state"] == "failed"
    assert rb_run["metadata"]["pipeline_id"] == 707
    assert rb_run["metadata"]["pipeline_status"] == "failed"
    assert rb_run["metadata"]["web_url"] == "https://ex/rb/707"
    assert rb_run["metadata"]["target_ref"] == "abc1234"

