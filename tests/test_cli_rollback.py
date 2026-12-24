from __future__ import annotations

import json
from pathlib import Path
from typer.testing import CliRunner

from workagent import cli, gitsmith, release_lock, store_sqlite

runner = CliRunner()


def _seed_repo(tmp_path: Path, name: str = "svc", release_branch: str = "master", **extra) -> Path:
    repo_dir = tmp_path / name
    repo_dir.mkdir(exist_ok=True)
    args = [
        "repo", "add", "--name", name, "--path", str(repo_dir),
        "--tracker", f"github:acme/{name}", "--no-fetch",
        "--release-branch", release_branch,
    ]
    r = runner.invoke(cli.app, args)
    assert r.exit_code == 0, r.output
    if extra:
        upd = ["repo", "update", name]
        for k, v in extra.items():
            upd += [f"--{k.replace('_', '-')}", str(v)]
        r2 = runner.invoke(cli.app, upd)
        assert r2.exit_code == 0, r2.output
    return repo_dir


def test_rollback_apply_refuses_repo_without_release_branch(isolated_config, tmp_path, monkeypatch):
    _seed_repo(tmp_path, release_branch="")
    monkeypatch.setattr(gitsmith, "rollback_apply", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should not call")))
    r = runner.invoke(cli.app, ["rollback", "apply", "svc", "v1.0.0", "--yes"])
    assert r.exit_code == 2
    assert "release_branch" in r.output or "release-branch" in r.output


def test_rollback_apply_non_tty_requires_yes_or_dry_run(isolated_config, tmp_path, monkeypatch):
    _seed_repo(tmp_path)
    monkeypatch.setattr(gitsmith, "rollback_apply", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should not call")))
    r = runner.invoke(cli.app, ["rollback", "apply", "svc", "v1.0.0"])
    assert r.exit_code == 2
    assert "--yes" in r.output and "--dry-run" in r.output


def test_rollback_apply_dry_run_skips_lock_and_runs_row(isolated_config, tmp_path, monkeypatch):
    _seed_repo(tmp_path)
    monkeypatch.setattr(
        gitsmith, "rollback_apply",
        lambda repo, ref, **kw: {
            "status": "dry_run", "dry_run": True, "provider": "gitlab",
            "repo": str(repo), "release_branch": kw["branch"], "target_ref": ref,
            "target_sha": "abc", "var_name": "ROLLBACK_VERSION", "raw": False,
        },
    )
    r = runner.invoke(cli.app, ["rollback", "apply", "svc", "v1.0.0", "--dry-run", "--json"])
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["dry_run"] is True
    db = store_sqlite.db_path()
    if db.exists():
        rows = store_sqlite.list_runs(db)
        assert [row for row in rows if row.get("session_type") == "rollback"] == []


def test_rollback_apply_records_repo_scoped_run_and_inherits_defaults(isolated_config, tmp_path, monkeypatch):
    _seed_repo(tmp_path, rollback_var="APP_ROLLBACK_VER", rollback_workflow="rb.yml")
    seen: dict = {}

    def fake_apply(repo, ref, **kw):
        seen.update(ref=ref, **kw)
        return {
            "status": "triggered", "dry_run": False, "provider": "github",
            "repo": str(repo), "release_branch": kw["branch"], "target_ref": ref,
            "target_sha": "deadbeef", "var_name": kw["var"], "raw": False,
            "pipeline_id": 99, "pipeline_status": "pending",
            "web_url": "https://example.com/runs/99",
        }

    monkeypatch.setattr(gitsmith, "rollback_apply", fake_apply)
    r = runner.invoke(cli.app, ["rollback", "apply", "svc", "v1.4.0", "--yes", "--json"])
    assert r.exit_code == 0, r.output
    assert seen["var"] == "APP_ROLLBACK_VER"
    assert seen["workflow"] == "rb.yml"
    assert seen["branch"] == "master"

    rows = [row for row in store_sqlite.list_runs(store_sqlite.db_path()) if row.get("session_type") == "rollback"]
    assert len(rows) == 1
    meta = rows[0]["metadata"]
    assert meta["pipeline_id"] == 99
    assert meta["target_ref"] == "v1.4.0"
    assert meta["web_url"] == "https://example.com/runs/99"
    assert rows[0]["state"] == "finished"
    assert rows[0]["exit_code"] == 0


def test_rollback_apply_respects_release_lock(isolated_config, tmp_path, monkeypatch):
    _seed_repo(tmp_path)
    from workagent import release_util
    lp = release_lock.lock_path(str(release_util.worktree_base()), "svc")
    monkeypatch.setattr(gitsmith, "rollback_apply", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should not call")))
    with release_lock.held_lock(lp):
        r = runner.invoke(cli.app, ["rollback", "apply", "svc", "v1.0.0", "--yes"])
    assert r.exit_code == 1
    assert "release/rollback already running" in r.output


def test_rollback_apply_wait_handles_transient_empty_status_then_success(isolated_config, tmp_path, monkeypatch):
    from workagent import cli_rollback
    _seed_repo(tmp_path)
    monkeypatch.setattr(
        gitsmith, "rollback_apply",
        lambda repo, ref, **kw: {
            "status": "triggered", "dry_run": False, "pipeline_id": "",
            "pipeline_status": "pending", "target_ref": ref, "target_sha": "abc",
            "release_branch": kw["branch"], "var_name": "ROLLBACK_VERSION", "raw": False,
        },
    )
    seq = iter([
        [{"pipeline_id": 50, "status": "success", "web_url": "https://ex/50"}],
        [{"pipeline_id": 50, "status": "success", "web_url": "https://ex/50"}],
        [{"pipeline_id": 77, "status": "running", "web_url": "https://ex/77"},
         {"pipeline_id": 50, "status": "success", "web_url": "https://ex/50"}],
        [{"pipeline_id": 77, "status": "passed", "web_url": "https://ex/77"},
         {"pipeline_id": 50, "status": "success", "web_url": "https://ex/50"}],
    ])
    monkeypatch.setattr(gitsmith, "rollback_status", lambda *a, **kw: next(seq))
    clock = {"t": 0.0}
    monkeypatch.setattr(cli_rollback, "_now", lambda: clock["t"])
    monkeypatch.setattr(cli_rollback, "_sleep", lambda s: clock.__setitem__("t", clock["t"] + s))

    r = runner.invoke(cli.app, ["rollback", "apply", "svc", "v1.0.0", "--yes", "--wait", "--timeout", "1m", "--json"])
    assert r.exit_code == 0, r.output
    data = json.loads(r.stdout)
    assert data["pipeline_status"] == "passed"
    assert data["pipeline_id"] == 77


def test_rollback_apply_wait_fails_on_canceled_and_updates_run_row(isolated_config, tmp_path, monkeypatch):
    from workagent import cli_rollback
    _seed_repo(tmp_path)
    monkeypatch.setattr(
        gitsmith, "rollback_apply",
        lambda repo, ref, **kw: {
            "status": "triggered", "dry_run": False, "pipeline_id": 88,
            "pipeline_status": "running", "target_ref": ref, "target_sha": "abc",
            "release_branch": kw["branch"], "var_name": "ROLLBACK_VERSION", "raw": False,
        },
    )
    monkeypatch.setattr(
        gitsmith, "rollback_status",
        lambda *a, **kw: [{"pipeline_id": 88, "status": "canceled", "web_url": "https://ex/88"}],
    )
    monkeypatch.setattr(cli_rollback, "_sleep", lambda s: None)

    r = runner.invoke(cli.app, ["rollback", "apply", "svc", "v1.0.0", "--yes", "--wait", "--json"])
    assert r.exit_code == 1
    rows = [row for row in store_sqlite.list_runs(store_sqlite.db_path()) if row.get("session_type") == "rollback"]
    assert len(rows) == 1
    assert rows[0]["state"] == "failed"
    assert rows[0]["metadata"]["pipeline_status"] == "canceled"


def test_rollback_refs_and_status_commands(isolated_config, tmp_path, monkeypatch):
    _seed_repo(tmp_path, rollback_ref_kind="commits")
    monkeypatch.setattr(
        gitsmith, "rollback_refs",
        lambda repo, **kw: [{"kind": kw["kind"], "ref": "abc123", "sha": "abc123", "date": "2026-12-01", "subject": "fix"}],
    )
    monkeypatch.setattr(
        gitsmith, "rollback_status",
        lambda repo, **kw: [{"pipeline_id": 5, "status": "success", "branch": kw["branch"], "rollback_version": "v1.0.0", "web_url": "https://ex/5"}],
    )
    r_refs = runner.invoke(cli.app, ["rollback", "refs", "svc", "--json"])
    assert r_refs.exit_code == 0, r_refs.output
    assert json.loads(r_refs.stdout)[0]["kind"] == "commits"

    r_status = runner.invoke(cli.app, ["rollback", "status", "svc", "--json"])
    assert r_status.exit_code == 0, r_status.output
    assert json.loads(r_status.stdout)[0]["pipeline_id"] == 5


def test_rollback_apply_invalid_timeout_fails_before_calling_gitsmith(isolated_config, tmp_path, monkeypatch):
    _seed_repo(tmp_path)
    called = []
    monkeypatch.setattr(gitsmith, "rollback_apply", lambda *a, **kw: called.append(1))
    r = runner.invoke(cli.app, ["rollback", "apply", "svc", "v1.0.0", "--yes", "--wait", "--timeout", "not-a-duration"])
    assert r.exit_code == 2
    assert called == []


def test_rollback_apply_wait_times_out_and_marks_run_failed(isolated_config, tmp_path, monkeypatch):
    from workagent import cli_rollback
    _seed_repo(tmp_path)
    monkeypatch.setattr(
        gitsmith, "rollback_apply",
        lambda repo, ref, **kw: {
            "status": "triggered", "dry_run": False, "pipeline_id": 91,
            "pipeline_status": "running", "target_ref": ref, "target_sha": "abc",
            "release_branch": kw["branch"], "var_name": "ROLLBACK_VERSION", "raw": False,
        },
    )
    monkeypatch.setattr(
        gitsmith, "rollback_status",
        lambda *a, **kw: [{"pipeline_id": 91, "status": "running", "web_url": "https://ex/91"}],
    )
    clock = {"t": 0.0}
    monkeypatch.setattr(cli_rollback, "_now", lambda: clock["t"])
    monkeypatch.setattr(cli_rollback, "_sleep", lambda s: clock.__setitem__("t", clock["t"] + s))

    r = runner.invoke(cli.app, ["rollback", "apply", "svc", "v1.0.0", "--yes", "--wait", "--timeout", "5s", "--json"])
    assert r.exit_code == 1
    assert "timed out" in r.output.lower() or "timeout" in r.output.lower()
    rows = [row for row in store_sqlite.list_runs(store_sqlite.db_path()) if row.get("session_type") == "rollback"]
    assert len(rows) == 1
    assert rows[0]["state"] == "failed"


def test_rollback_apply_adopts_workagent_run_id_without_duplicating_row(isolated_config, tmp_path, monkeypatch):
    db = store_sqlite.db_path()
    store_sqlite.init_db(db)
    _seed_repo(tmp_path)
    parent_rid = store_sqlite.insert_run(
        db, "rollback", ["apply", "svc", "v1.4.0", "--yes"], None,
        state="running", worktree_ref=None,
        initiator_command="rollback", session_type="rollback",
        metadata={"origin": "web"},
    )
    monkeypatch.setenv("WORKAGENT_RUN_ID", str(parent_rid))
    monkeypatch.setattr(
        gitsmith, "rollback_apply",
        lambda repo, ref, **kw: {
            "status": "triggered", "dry_run": False, "provider": "gitlab",
            "repo": str(repo), "release_branch": kw["branch"], "target_ref": ref,
            "target_sha": "deadbeef", "var_name": "ROLLBACK_VERSION", "raw": False,
            "pipeline_id": 123, "pipeline_status": "pending",
            "web_url": "https://example.com/pipelines/123",
        },
    )
    r = runner.invoke(cli.app, ["rollback", "apply", "svc", "v1.4.0", "--yes", "--json"])
    assert r.exit_code == 0, r.output
    rows = [row for row in store_sqlite.list_runs(db) if row.get("session_type") == "rollback"]
    assert len(rows) == 1
    assert rows[0]["id"] == parent_rid
    assert rows[0]["state"] == "running"  # web_runs owns lifecycle
    assert rows[0]["metadata"]["origin"] == "web"
    assert rows[0]["metadata"]["pipeline_id"] == 123
    assert rows[0]["metadata"]["web_url"] == "https://example.com/pipelines/123"
