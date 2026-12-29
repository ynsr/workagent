"""Tests for per-repo install command config, `workagent install`, and `install` flow step (#400)."""
from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from workagent import cli, cli_install, repos, store, store_flows, store_sqlite

runner = CliRunner()


@pytest.fixture(autouse=True)
def _init_sqlite_db():
    store_sqlite.init_db(store_sqlite.db_path())


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def _init_repo_with_origin(tmp_path: Path, name: str = "mytool", *, executable_install: bool = True) -> tuple[Path, Path]:
    """Create a bare origin + local clone on main, optionally with ./install.sh."""
    origin = tmp_path / f"{name}.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(origin)], check=True, capture_output=True)
    repo = tmp_path / name
    subprocess.run(["git", "clone", str(origin), str(repo)], check=True, capture_output=True)
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test User")
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    if executable_install:
        script = repo / "install.sh"
        script.write_text("#!/usr/bin/env bash\necho installed-ok\n", encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    _git(repo, "push", "-u", "origin", "main")
    return repo, origin


def test_detect_install_command(tmp_path: Path):
    repo = tmp_path / "r"
    repo.mkdir()
    assert repos.detect_install_command(repo) is None
    script = repo / "install.sh"
    script.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    script.chmod(0o644)
    assert repos.detect_install_command(repo) is None
    script.chmod(0o755)
    assert repos.detect_install_command(repo) == "./install.sh"


def test_repo_add_autodetects_and_update_toggles_install_cmd(tmp_path: Path):
    repo, _ = _init_repo_with_origin(tmp_path, "tool1", executable_install=True)
    res = runner.invoke(cli.app, [
        "repo", "add", "--name", "tool1", "--path", str(repo),
        "--tracker", "github:ynsr/tool1", "--json",
    ])
    assert res.exit_code == 0, res.output
    loaded = store.load_repos()["tool1"]
    assert loaded["commands"].get("install") == "./install.sh"

    # Update install cmd
    res = runner.invoke(cli.app, [
        "repo", "update", "tool1", "--install-cmd", "./install.sh --production", "--json",
    ])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["install"] == "./install.sh --production"
    assert store.load_repos()["tool1"]["commands"]["install"] == "./install.sh --production"

    # Repo list includes install
    res = runner.invoke(cli.app, ["repo", "list", "--json"])
    assert res.exit_code == 0
    rows = json.loads(res.stdout)
    assert any(r["name"] == "tool1" and r["install"] == "./install.sh --production" for r in rows)

    # Clear install cmd
    res = runner.invoke(cli.app, ["repo", "update", "tool1", "--install-cmd", "", "--json"])
    assert res.exit_code == 0
    assert json.loads(res.stdout)["install"] == ""
    assert "install" not in store.load_repos()["tool1"]["commands"]


def test_install_unconfigured_exits_2(tmp_path: Path):
    repo, _ = _init_repo_with_origin(tmp_path, "noinstall", executable_install=False)
    repos.register_repo("noinstall", repo, tracker_key="github:ynsr/noinstall")
    res = runner.invoke(cli.app, ["install", "noinstall", "--yes", "--json"])
    assert res.exit_code == 2


def test_install_dry_run_previews_without_mutating(tmp_path: Path):
    repo, _ = _init_repo_with_origin(tmp_path, "tool-dry", executable_install=True)
    repos.register_repo("tool-dry", repo, tracker_key="github:ynsr/tool-dry")
    res = runner.invoke(cli.app, ["install", "tool-dry", "--dry-run", "--no-pull", "--timeout", "5m", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["dry_run"] is True
    assert data["repo"] == "tool-dry"
    assert data["default_branch"] == "main"
    assert data["pull"] is False
    assert data["command"] == "./install.sh"
    assert data["timeout"] == "5m"


def test_install_requires_yes_non_interactive(tmp_path: Path):
    repo, _ = _init_repo_with_origin(tmp_path, "tool-noyes", executable_install=True)
    repos.register_repo("tool-noyes", repo, tracker_key="github:ynsr/tool-noyes")
    res = runner.invoke(cli.app, ["install", "tool-noyes", "--json"])
    assert res.exit_code == 2


def test_install_fails_fast_on_dirty_tree_and_wrong_branch(tmp_path: Path):
    repo, _ = _init_repo_with_origin(tmp_path, "tool-checks", executable_install=True)
    repos.register_repo("tool-checks", repo, tracker_key="github:ynsr/tool-checks")

    # Dirty tree
    (repo / "README.md").write_text("dirty\n", encoding="utf-8")
    res = runner.invoke(cli.app, ["install", "tool-checks", "--yes", "--json"])
    assert res.exit_code == 1
    _git(repo, "checkout", "--", "README.md")

    # Wrong branch
    _git(repo, "checkout", "-b", "feat/other")
    res = runner.invoke(cli.app, ["install", "tool-checks", "--yes", "--json"])
    assert res.exit_code == 1


def test_install_pulls_ff_only_runs_command_and_persists_run(tmp_path: Path):
    repo, origin = _init_repo_with_origin(tmp_path, "tool-ok", executable_install=True)
    marker = tmp_path / "ran.txt"
    script = repo / "install.sh"
    script.write_text(f"#!/usr/bin/env bash\necho ok > {marker}\n", encoding="utf-8")
    script.chmod(0o755)
    _git(repo, "add", "install.sh")
    _git(repo, "commit", "-m", "update install.sh")
    _git(repo, "push", "origin", "main")

    # Push a new commit from a second clone so local checkout is 1 behind origin/main
    other = tmp_path / "other"
    subprocess.run(["git", "clone", str(origin), str(other)], check=True, capture_output=True)
    _git(other, "config", "user.email", "test@example.com")
    _git(other, "config", "user.name", "Test User")
    (other / "NEW.txt").write_text("from-origin\n", encoding="utf-8")
    _git(other, "add", "NEW.txt")
    _git(other, "commit", "-m", "remote commit")
    _git(other, "push", "origin", "main")

    repos.register_repo("tool-ok", repo, tracker_key="github:ynsr/tool-ok")
    res = runner.invoke(cli.app, ["install", "tool-ok", "--yes", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["status"] == "installed"
    assert data["pulled"] is True
    assert data["deferred_service_restart"] is False
    assert (repo / "NEW.txt").read_text(encoding="utf-8") == "from-origin\n"
    assert marker.read_text(encoding="utf-8").strip() == "ok"

    # Verify runs row persisted and finished
    rows = store_sqlite.list_runs(store_sqlite.db_path(), limit=10)
    install_rows = [r for r in rows if r.get("command") == "install"]
    assert len(install_rows) == 1
    assert install_rows[0]["state"] == "finished"
    assert install_rows[0]["exit_code"] == 0
    assert install_rows[0]["session_type"] == "install"


def test_install_defers_service_restart_until_run_finalized(tmp_path: Path, monkeypatch):
    repo, _ = _init_repo_with_origin(tmp_path, "workagent-self", executable_install=True)
    script = repo / "install.sh"
    script.write_text(
        "#!/usr/bin/env bash\n"
        'if [ "${WORKAGENT_DEFER_SERVICE_RESTART:-}" = "1" ] && [ -n "${WORKAGENT_DEFER_RESTART_FILE:-}" ]; then\n'
        '  echo "restart" > "$WORKAGENT_DEFER_RESTART_FILE"\n'
        "fi\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    _git(repo, "add", "install.sh")
    _git(repo, "commit", "-m", "defer test")
    _git(repo, "push", "origin", "main")

    repos.register_repo("workagent-self", repo, tracker_key="github:ynsr/workagent-self")

    observed_states: list[tuple[str, int | None]] = []

    def _fake_schedule(delay_s: int = 2) -> bool:
        rows = store_sqlite.list_runs(store_sqlite.db_path(), limit=5)
        rec = next(r for r in rows if r.get("command") == "install")
        observed_states.append((rec["state"], rec["exit_code"]))
        return True

    monkeypatch.setattr(cli_install, "_schedule_deferred_service_restart", _fake_schedule)
    res = runner.invoke(cli.app, ["install", "workagent-self", "--no-pull", "--yes", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["deferred_service_restart"] is True
    # Run row MUST already be finished with exit_code=0 when deferred restart is scheduled
    assert observed_states == [("finished", 0)]


def test_flow_template_install_validation():
    # Standalone install
    steps = store_flows.validate_template([{"kind": "install"}])
    assert steps == [{"kind": "install", "execution_mode": "sequential", "config": {}}]

    # After cleanup
    steps = store_flows.validate_template([
        {"kind": "start"},
        {"kind": "cleanup"},
        {"kind": "install", "config": {"skip_if_unconfigured": True}},
    ])
    assert steps[-1]["kind"] == "install"
    assert steps[-1]["execution_mode"] == "sequential"

    # Reject parallel
    with pytest.raises(Exception, match="parallel"):
        store_flows.validate_template([{"kind": "install", "execution_mode": "parallel"}])

    # Reject not last
    with pytest.raises(Exception, match="last step"):
        store_flows.validate_template([{"kind": "install"}, {"kind": "cleanup"}])

    # Reject duplicate
    with pytest.raises(Exception, match="at most one"):
        store_flows.validate_template([{"kind": "install"}, {"kind": "install"}])

    # Reject non-bool skip_if_unconfigured
    with pytest.raises(Exception, match="boolean"):
        store_flows.validate_template([{"kind": "install", "config": {"skip_if_unconfigured": "yes"}}])


def test_flow_schema_includes_install():
    res = runner.invoke(cli.app, ["flow", "schema", "--json"])
    assert res.exit_code == 0
    schema = json.loads(res.stdout)
    assert "install" in schema["kinds"]
    assert "install" in schema["sequential_only_kinds"]
    assert "install" in schema["config_by_kind"]
    assert "skip_if_unconfigured" in schema["config_by_kind"]["install"]


def test_flow_run_standalone_install_and_skip_if_unconfigured(tmp_path: Path):
    repo, _ = _init_repo_with_origin(tmp_path, "flowtool", executable_install=True)
    marker = tmp_path / "flow_ran.txt"
    script = repo / "install.sh"
    script.write_text(f"#!/usr/bin/env bash\necho flow-ok > {marker}\n", encoding="utf-8")
    script.chmod(0o755)
    _git(repo, "add", "install.sh")
    _git(repo, "commit", "-m", "flow install script")
    _git(repo, "push", "origin", "main")

    repos.register_repo("flowtool", repo, tracker_key="github:ynsr/flowtool")
    db = store_sqlite.db_path()
    store_flows.create_template(
        db,
        name="Local Install",
        label="local_install",
        steps=[{"kind": "install", "config": {"no_pull": True}}],
    )
    res = runner.invoke(cli.app, ["flow", "run", "local_install", "flowtool", "--json"])
    assert res.exit_code == 0, res.output
    out = json.loads(res.stdout)
    assert out["status"] == "done"
    assert marker.read_text(encoding="utf-8").strip() == "flow-ok"

    # Skip cleanly when skip_if_unconfigured=True and repo has no install cmd
    repo2, _ = _init_repo_with_origin(tmp_path, "plainrepo", executable_install=False)
    repos.register_repo("plainrepo", repo2, tracker_key="github:ynsr/plainrepo")
    store_flows.create_template(
        db,
        name="Optional Install",
        label="opt_install",
        steps=[{"kind": "install", "config": {"skip_if_unconfigured": True}}],
    )
    res2 = runner.invoke(cli.app, ["flow", "run", "opt_install", "plainrepo", "--json"])
    assert res2.exit_code == 0, res2.output
    out2 = json.loads(res2.stdout)
    assert out2["status"] == "done"
    flows = store.list_flows()
    opt_flow = next(f for f in flows if f["template_label"] == "opt_install")
    assert opt_flow["step_results"][-1]["status"] == "skipped"


def test_install_cli_args_records_env_file(tmp_path: Path):
    repo, _ = _init_repo_with_origin(tmp_path, "tool-env", executable_install=True)
    env_script = tmp_path / "custom-env.sh"
    env_script.write_text("export TEST_INSTALL_FLAG=1\n", encoding="utf-8")
    repos.register_repo("tool-env", repo, tracker_key="github:ynsr/tool-env")

    res = runner.invoke(
        cli.app,
        ["install", "tool-env", "--no-pull", "--env-file", str(env_script), "--yes", "--json"],
    )
    assert res.exit_code == 0, res.output
    rows = store_sqlite.list_runs(store_sqlite.db_path(), limit=10)
    rec = next(r for r in rows if r.get("command") == "install")
    assert "--env-file" in rec["args"]
    assert str(env_script) in rec["args"]


def test_flow_install_empty_timeout_and_deferred_restart_after_finalization(tmp_path: Path, monkeypatch):
    repo, _ = _init_repo_with_origin(tmp_path, "flow-defer", executable_install=True)
    script = repo / "install.sh"
    script.write_text(
        "#!/usr/bin/env bash\n"
        'if [ "${WORKAGENT_DEFER_SERVICE_RESTART:-}" = "1" ] && [ -n "${WORKAGENT_DEFER_RESTART_FILE:-}" ]; then\n'
        '  echo "restart" > "$WORKAGENT_DEFER_RESTART_FILE"\n'
        "fi\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    _git(repo, "add", "install.sh")
    _git(repo, "commit", "-m", "flow defer test")
    _git(repo, "push", "origin", "main")

    repos.register_repo("flow-defer", repo, tracker_key="github:ynsr/flow-defer")
    db = store_sqlite.db_path()
    store_flows.create_template(
        db,
        name="Flow Defer Install",
        label="flow_defer_install",
        steps=[{"kind": "install", "config": {"no_pull": True, "timeout": "", "env_file": ""}}],
    )

    observed: list[tuple[str, dict[str, str]]] = []

    def _fake_schedule(delay_s: int = 2) -> bool:
        flows = store.list_flows()
        fl = next(f for f in flows if f["template_label"] == "flow_defer_install")
        runs = store_sqlite.list_runs(db, limit=10)
        states = {
            str(r.get("session_type")): str(r.get("state"))
            for r in runs
            if r.get("flow_id") == fl["id"]
        }
        observed.append((str(fl["status"]), states))
        return True

    monkeypatch.setattr(cli_install, "_schedule_deferred_service_restart", _fake_schedule)
    res = runner.invoke(cli.app, ["flow", "run", "flow_defer_install", "flow-defer", "--json"])
    assert res.exit_code == 0, res.output
    assert observed == [("done", {"install": "finished"})]


def test_run_install_step_resolves_path_and_key_ref(tmp_path: Path, monkeypatch):
    """Issue #437: repo_snapshot['repo'] may be a full path instead of key_ref."""
    from workagent import cli_flow_steps

    repo, _ = _init_repo_with_origin(tmp_path, "workagent-demo", executable_install=True)
    repos.register_repo("workagent-demo", repo, tracker_key="github:ynsr/workagent-demo")

    calls: list[str] = []

    def _fake_run_install(repo_arg: str, **kwargs) -> dict:
        calls.append(repo_arg)
        return {"repo": repo_arg, "status": "installed"}

    monkeypatch.setattr(cli_install, "run_install", _fake_run_install)

    # Full filesystem path with skip_if_unconfigured=True must NOT skip
    out_path = cli_flow_steps.run_install_step(
        {"repo": str(repo)},
        {"skip_if_unconfigured": True},
        True,
        lambda *a, **k: {},
        lambda *a, **k: {},
    )
    assert out_path["status"] == "installed"
    assert out_path["repo"] == "workagent-demo"
    assert calls == ["workagent-demo"]

    # Short key_ref continues to work identically
    out_key = cli_flow_steps.run_install_step(
        {"repo": "workagent-demo"},
        {"skip_if_unconfigured": True},
        True,
        lambda *a, **k: {},
        lambda *a, **k: {},
    )
    assert out_key["status"] == "installed"
    assert out_key["repo"] == "workagent-demo"
    assert calls == ["workagent-demo", "workagent-demo"]

    # Repo without install command still skips cleanly when snapshot holds full path
    plain, _ = _init_repo_with_origin(tmp_path, "plain-demo", executable_install=False)
    repos.register_repo("plain-demo", plain, tracker_key="github:ynsr/plain-demo")
    out_skip = cli_flow_steps.run_install_step(
        {"repo": str(plain)},
        {"skip_if_unconfigured": True},
        True,
        lambda *a, **k: {},
        lambda *a, **k: {},
    )
    assert out_skip == {"repo": "plain-demo", "status": "skipped", "detail": "install-unconfigured"}

    # Whitespace-only repo_snapshot['repo'] must fail with exit_code=2 (not silently skip)
    from workagent.errors import HarnessError

    for fn in (
        cli_flow_steps.run_install_step,
        cli_flow_steps.run_release_step,
        cli_flow_steps.run_prodtest_run_step,
        cli_flow_steps.run_rollback_step,
    ):
        with pytest.raises(HarnessError) as exc_info:
            fn(
                {"repo": "   "},
                {"skip_if_unconfigured": True},
                True,
                lambda *a, **k: {},
                lambda *a, **k: {},
            )
        assert exc_info.value.exit_code == 2


def test_sibling_post_cleanup_steps_resolve_repo_path_to_key_ref(tmp_path: Path, monkeypatch):
    """Issue #437: release, prodtest_run, and rollback steps resolve full repo paths to key_ref."""
    from workagent import cli_flow_steps, cli_release, cli_rollback, prodtest_release, release_lock

    repo, _ = _init_repo_with_origin(tmp_path, "svc-repo", executable_install=False)
    repos.register_repo("svc-repo", repo, tracker_key="github:ynsr/svc-repo")

    lock_args: list[str] = []
    orig_lock_path = release_lock.lock_path

    def _spy_lock_path(base: str, repo_name: str) -> Path:
        lock_args.append(repo_name)
        return orig_lock_path(base, repo_name)

    monkeypatch.setattr(release_lock, "lock_path", _spy_lock_path)
    monkeypatch.setattr(release_lock, "locked", lambda p: False)

    seen_release: list[str] = []
    monkeypatch.setattr(
        cli_release,
        "run_release",
        lambda r, **kw: seen_release.append(r) or {"status": "released", "repo": r},
    )
    rel_out = cli_flow_steps.run_release_step(
        {"repo": str(repo)}, {}, True, lambda *a, **k: {}, lambda *a, **k: {}
    )
    assert rel_out["repo"] == "svc-repo"
    assert seen_release == ["svc-repo"]

    seen_pt: list[str] = []
    monkeypatch.setattr(
        prodtest_release,
        "run_release_prodtests",
        lambda r, **kw: seen_pt.append(r) or {"status": "passed"},
    )
    pt_out = cli_flow_steps.run_prodtest_run_step(
        {"repo": str(repo)}, {}, True, lambda *a, **k: {}, lambda *a, **k: {}
    )
    assert pt_out["repo"] == "svc-repo"
    assert seen_pt == ["svc-repo"]

    seen_rb: list[str] = []
    monkeypatch.setattr(
        cli_rollback,
        "run_rollback_apply",
        lambda r, target, **kw: seen_rb.append(r) or {"status": "rolled_back"},
    )
    rb_out = cli_flow_steps.run_rollback_step(
        {"repo": str(repo), "last_release": {"old_tip": "abc1234"}},
        {"trigger": "always"},
        True,
        lambda *a, **k: {},
        lambda *a, **k: {},
    )
    assert rb_out["repo"] == "svc-repo"
    assert seen_rb == ["svc-repo"]
    assert lock_args == ["svc-repo", "svc-repo"]


def test_flow_cleanup_then_install_with_path_in_link(tmp_path: Path, monkeypatch):
    """Issue #437: cleanup -> install flow runs install when link['repo'] stores a path."""
    from workagent import cli_flow

    repo, _ = _init_repo_with_origin(tmp_path, "post-clean", executable_install=True)
    marker = tmp_path / "post_clean_installed.txt"
    script = repo / "install.sh"
    script.write_text(f"#!/usr/bin/env bash\necho installed-after-cleanup > {marker}\n", encoding="utf-8")
    script.chmod(0o755)
    _git(repo, "add", "install.sh")
    _git(repo, "commit", "-m", "post-clean install script")
    _git(repo, "push", "origin", "main")

    repos.register_repo("post-clean", repo, tracker_key="github:ynsr/post-clean")
    store.record_link(
        "github:ynsr/post-clean#437",
        {
            "repo": str(repo),
            "worktree": str(tmp_path / "wt-437"),
            "branch": "437--demo",
        },
    )
    db = store_sqlite.db_path()
    store_flows.create_template(
        db,
        name="Cleanup Install",
        label="cleanup_install_437",
        steps=[
            {"kind": "cleanup"},
            {"kind": "install", "config": {"skip_if_unconfigured": True, "no_pull": True}},
        ],
    )
    monkeypatch.setattr(cli_flow, "_run_cleanup_step", lambda *a, **k: {"status": "cleaned"})

    res = runner.invoke(
        cli.app,
        ["flow", "run", "cleanup_install_437", "github:ynsr/post-clean#437", "--json"],
    )
    assert res.exit_code == 0, res.output
    out = json.loads(res.stdout)
    assert out["status"] == "done"
    assert marker.read_text(encoding="utf-8").strip() == "installed-after-cleanup"
    fl = next(f for f in store.list_flows(include_deleted_worktrees=True) if f["template_label"] == "cleanup_install_437")
    assert fl["repo_snapshot"]["repo"] == "post-clean"
    assert fl["repo_snapshot"]["default_branch"] == "main"
    assert fl["step_results"][-1]["status"] == "ok"


def test_detect_release_command(tmp_path: Path):
    repo = tmp_path / "r-rel"
    repo.mkdir()
    assert repos.detect_release_command(repo) is None
    script = repo / "release.sh"
    script.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    script.chmod(0o644)
    assert repos.detect_release_command(repo) is None
    script.chmod(0o755)
    assert repos.detect_release_command(repo) == "./release.sh"


def test_repo_add_autodetects_and_update_toggles_release_cmd(tmp_path: Path):
    repo, _ = _init_repo_with_origin(tmp_path, "tool-rel", executable_install=True)
    rel = repo / "release.sh"
    rel.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    rel.chmod(0o755)
    _git(repo, "add", "release.sh")
    _git(repo, "commit", "-m", "add release.sh")
    _git(repo, "push", "origin", "main")

    res = runner.invoke(cli.app, [
        "repo", "add", "--name", "tool-rel", "--path", str(repo),
        "--tracker", "github:ynsr/tool-rel", "--json",
    ])
    assert res.exit_code == 0, res.output
    loaded = store.load_repos()["tool-rel"]
    assert loaded["commands"].get("release") == "./release.sh"
    assert loaded["commands"].get("install") == "./install.sh"

    # Update release cmd
    res = runner.invoke(cli.app, [
        "repo", "update", "tool-rel", "--release-cmd", "./release.sh --yes", "--json",
    ])
    assert res.exit_code == 0, res.output
    assert json.loads(res.stdout)["release"] == "./release.sh --yes"
    assert store.load_repos()["tool-rel"]["commands"]["release"] == "./release.sh --yes"

    # Repo list JSON includes release
    res = runner.invoke(cli.app, ["repo", "list", "--json"])
    assert res.exit_code == 0
    rows = json.loads(res.stdout)
    assert any(r["name"] == "tool-rel" and r["release"] == "./release.sh --yes" for r in rows)

    # Clear release cmd
    res = runner.invoke(cli.app, ["repo", "update", "tool-rel", "--release-cmd", "", "--json"])
    assert res.exit_code == 0
    assert json.loads(res.stdout)["release"] == ""
    assert "release" not in store.load_repos()["tool-rel"]["commands"]


def test_install_runs_release_sh_before_install_sh(tmp_path: Path):
    repo, _ = _init_repo_with_origin(tmp_path, "tool-order", executable_install=True)
    log_file = tmp_path / "order.log"
    rel = repo / "release.sh"
    rel.write_text(f"#!/usr/bin/env bash\necho release >> {log_file}\n", encoding="utf-8")
    rel.chmod(0o755)
    inst = repo / "install.sh"
    inst.write_text(f"#!/usr/bin/env bash\necho install >> {log_file}\n", encoding="utf-8")
    inst.chmod(0o755)
    _git(repo, "add", "release.sh", "install.sh")
    _git(repo, "commit", "-m", "add release and install scripts")
    _git(repo, "push", "origin", "main")

    repos.register_repo("tool-order", repo, tracker_key="github:ynsr/tool-order")

    # Dry-run previews release_command
    dry = runner.invoke(cli.app, ["install", "tool-order", "--dry-run", "--json"])
    assert dry.exit_code == 0, dry.output
    dry_data = json.loads(dry.stdout)
    assert dry_data["release_command"] == "./release.sh"
    assert dry_data["skip_release"] is False
    assert not log_file.exists()

    # Actual install runs release.sh before install.sh
    res = runner.invoke(cli.app, ["install", "tool-order", "--no-pull", "--yes", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["status"] == "installed"
    assert data["release_command"] == "./release.sh"
    assert data["release_ran"] is True
    assert data["skip_release"] is False
    assert log_file.read_text(encoding="utf-8").splitlines() == ["release", "install"]


def test_install_fallback_runs_executable_release_sh_for_existing_repo(tmp_path: Path):
    """Existing registered repo without commands['release'] still runs executable ./release.sh."""
    repo, _ = _init_repo_with_origin(tmp_path, "tool-fallback", executable_install=True)
    # Register before release.sh exists so commands['release'] is absent
    repos.register_repo("tool-fallback", repo, tracker_key="github:ynsr/tool-fallback")
    assert "release" not in store.load_repos()["tool-fallback"]["commands"]

    log_file = tmp_path / "fallback.log"
    rel = repo / "release.sh"
    rel.write_text(f"#!/usr/bin/env bash\necho fallback-release >> {log_file}\n", encoding="utf-8")
    rel.chmod(0o644)  # non-executable should NOT run
    inst = repo / "install.sh"
    inst.write_text(f"#!/usr/bin/env bash\necho fallback-install >> {log_file}\n", encoding="utf-8")
    inst.chmod(0o755)
    _git(repo, "add", "release.sh", "install.sh")
    _git(repo, "commit", "-m", "add non-exec release.sh")
    _git(repo, "push", "origin", "main")

    res1 = runner.invoke(cli.app, ["install", "tool-fallback", "--no-pull", "--yes", "--json"])
    assert res1.exit_code == 0, res1.output
    assert json.loads(res1.stdout)["release_ran"] is False
    assert log_file.read_text(encoding="utf-8").splitlines() == ["fallback-install"]

    # Now make release.sh executable
    log_file.unlink()
    rel.chmod(0o755)
    _git(repo, "add", "release.sh")
    _git(repo, "commit", "-m", "chmod +x release.sh")
    _git(repo, "push", "origin", "main")

    res2 = runner.invoke(cli.app, ["install", "tool-fallback", "--no-pull", "--yes", "--json"])
    assert res2.exit_code == 0, res2.output
    data2 = json.loads(res2.stdout)
    assert data2["release_command"] == "./release.sh"
    assert data2["release_ran"] is True
    assert log_file.read_text(encoding="utf-8").splitlines() == ["fallback-release", "fallback-install"]


def test_install_without_release_sh_runs_install_only(tmp_path: Path):
    repo, _ = _init_repo_with_origin(tmp_path, "tool-norel", executable_install=True)
    log_file = tmp_path / "norel.log"
    inst = repo / "install.sh"
    inst.write_text(f"#!/usr/bin/env bash\necho install-only >> {log_file}\n", encoding="utf-8")
    inst.chmod(0o755)
    _git(repo, "add", "install.sh")
    _git(repo, "commit", "-m", "install only")
    _git(repo, "push", "origin", "main")

    repos.register_repo("tool-norel", repo, tracker_key="github:ynsr/tool-norel")
    res = runner.invoke(cli.app, ["install", "tool-norel", "--no-pull", "--yes", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["release_command"] is None
    assert data["release_ran"] is False
    assert log_file.read_text(encoding="utf-8").splitlines() == ["install-only"]


def test_install_no_release_flag_and_flow_skip_release(tmp_path: Path):
    repo, _ = _init_repo_with_origin(tmp_path, "tool-skiprel", executable_install=True)
    log_file = tmp_path / "skiprel.log"
    rel = repo / "release.sh"
    rel.write_text(f"#!/usr/bin/env bash\necho release >> {log_file}\n", encoding="utf-8")
    rel.chmod(0o755)
    inst = repo / "install.sh"
    inst.write_text(f"#!/usr/bin/env bash\necho install >> {log_file}\n", encoding="utf-8")
    inst.chmod(0o755)
    _git(repo, "add", "release.sh", "install.sh")
    _git(repo, "commit", "-m", "scripts for skip-release test")
    _git(repo, "push", "origin", "main")

    repos.register_repo("tool-skiprel", repo, tracker_key="github:ynsr/tool-skiprel")

    # CLI --no-release skips release.sh
    res = runner.invoke(cli.app, ["install", "tool-skiprel", "--no-pull", "--no-release", "--yes", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["release_command"] is None
    assert data["release_ran"] is False
    assert data["skip_release"] is True
    assert log_file.read_text(encoding="utf-8").splitlines() == ["install"]
    rows = store_sqlite.list_runs(store_sqlite.db_path(), limit=10)
    rec = next(r for r in rows if r.get("command") == "install")
    assert "--no-release" in rec["args"]

    # Flow validation rejects non-bool skip_release and schema exposes skip_release
    with pytest.raises(Exception, match="boolean"):
        store_flows.validate_template([{"kind": "install", "config": {"skip_release": "yes"}}])
    schema_res = runner.invoke(cli.app, ["flow", "schema", "--json"])
    assert schema_res.exit_code == 0
    assert "skip_release" in json.loads(schema_res.stdout)["config_by_kind"]["install"]

    # Flow step with skip_release: True skips release.sh
    log_file.unlink()
    db = store_sqlite.db_path()
    store_flows.create_template(
        db,
        name="Install Skip Release",
        label="install_skip_release",
        steps=[{"kind": "install", "config": {"no_pull": True, "skip_release": True}}],
    )
    res_flow = runner.invoke(cli.app, ["flow", "run", "install_skip_release", "tool-skiprel", "--json"])
    assert res_flow.exit_code == 0, res_flow.output
    assert json.loads(res_flow.stdout)["status"] == "done"
    assert log_file.read_text(encoding="utf-8").splitlines() == ["install"]

    # Flow step without skip_release runs release.sh before install.sh
    log_file.unlink()
    store_flows.create_template(
        db,
        name="Install With Release",
        label="install_with_release",
        steps=[{"kind": "install", "config": {"no_pull": True}}],
    )
    res_flow2 = runner.invoke(cli.app, ["flow", "run", "install_with_release", "tool-skiprel", "--json"])
    assert res_flow2.exit_code == 0, res_flow2.output
    assert json.loads(res_flow2.stdout)["status"] == "done"
    assert log_file.read_text(encoding="utf-8").splitlines() == ["release", "install"]


def test_install_release_sh_failure_aborts_before_install_sh(tmp_path: Path):
    repo, _ = _init_repo_with_origin(tmp_path, "tool-relfail", executable_install=True)
    install_marker = tmp_path / "should_not_exist.txt"
    rel = repo / "release.sh"
    rel.write_text("#!/usr/bin/env bash\necho 'release failed' >&2\nexit 1\n", encoding="utf-8")
    rel.chmod(0o755)
    inst = repo / "install.sh"
    inst.write_text(f"#!/usr/bin/env bash\necho ran > {install_marker}\n", encoding="utf-8")
    inst.chmod(0o755)
    _git(repo, "add", "release.sh", "install.sh")
    _git(repo, "commit", "-m", "failing release.sh")
    _git(repo, "push", "origin", "main")

    repos.register_repo("tool-relfail", repo, tracker_key="github:ynsr/tool-relfail")
    res = runner.invoke(cli.app, ["install", "tool-relfail", "--no-pull", "--yes", "--json"])
    assert res.exit_code == 1
    assert not install_marker.exists()
    rows = store_sqlite.list_runs(store_sqlite.db_path(), limit=10)
    rec = next(r for r in rows if r.get("command") == "install")
    assert rec["state"] == "failed"
    assert rec["exit_code"] == 1


def test_install_pulls_newly_added_release_sh_and_updates_run_metadata(tmp_path: Path):
    """A release.sh newly pulled from origin runs on the same install and updates run metadata even on failure."""
    repo, origin = _init_repo_with_origin(tmp_path, "tool-pulled-rel", executable_install=True)
    log_file = tmp_path / "pulled.log"
    inst = repo / "install.sh"
    inst.write_text(f"#!/usr/bin/env bash\necho install >> {log_file}\n", encoding="utf-8")
    inst.chmod(0o755)
    _git(repo, "add", "install.sh")
    _git(repo, "commit", "-m", "log install")
    _git(repo, "push", "origin", "main")

    # Register repo BEFORE release.sh exists on origin/main
    repos.register_repo("tool-pulled-rel", repo, tracker_key="github:ynsr/tool-pulled-rel")
    assert "release" not in store.load_repos()["tool-pulled-rel"]["commands"]

    # Push a new executable release.sh from a second clone
    other = tmp_path / "other-clone"
    subprocess.run(["git", "clone", str(origin), str(other)], check=True, capture_output=True)
    _git(other, "config", "user.email", "test@example.com")
    _git(other, "config", "user.name", "Test User")
    rel = other / "release.sh"
    rel.write_text(f"#!/usr/bin/env bash\necho pulled-release >> {log_file}\n", encoding="utf-8")
    rel.chmod(0o755)
    _git(other, "add", "release.sh")
    _git(other, "commit", "-m", "add release.sh upstream")
    _git(other, "push", "origin", "main")

    # Running install without --no-pull pulls release.sh and runs it before install.sh
    res = runner.invoke(cli.app, ["install", "tool-pulled-rel", "--yes", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["pulled"] is True
    assert data["release_command"] == "./release.sh"
    assert data["release_ran"] is True
    assert log_file.read_text(encoding="utf-8").splitlines() == ["pulled-release", "install"]

    # Now test a newly pulled failing release.sh updates run metadata before aborting
    repo2, origin2 = _init_repo_with_origin(tmp_path, "tool-pulled-fail", executable_install=True)
    repos.register_repo("tool-pulled-fail", repo2, tracker_key="github:ynsr/tool-pulled-fail")
    other2 = tmp_path / "other-clone-fail"
    subprocess.run(["git", "clone", str(origin2), str(other2)], check=True, capture_output=True)
    _git(other2, "config", "user.email", "test@example.com")
    _git(other2, "config", "user.name", "Test User")
    rel2 = other2 / "release.sh"
    rel2.write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
    rel2.chmod(0o755)
    _git(other2, "add", "release.sh")
    _git(other2, "commit", "-m", "add failing release.sh upstream")
    _git(other2, "push", "origin", "main")

    res2 = runner.invoke(cli.app, ["install", "tool-pulled-fail", "--yes", "--json"])
    assert res2.exit_code == 1
    rows = store_sqlite.list_runs(store_sqlite.db_path(), limit=10)
    failed_rec = next(r for r in rows if r.get("command") == "install" and r.get("state") == "failed")
    assert (failed_rec.get("metadata") or {}).get("release_command") == "./release.sh"
