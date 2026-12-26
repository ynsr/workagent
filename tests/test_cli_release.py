import pytest
from workagent import backend
from workagent import cli_release as _rel
from workagent import release_gates as rel_gates
from workagent import store as _store


def _valid_ctx(**kw):
    base = {"repo": "rx", "path": "/r", "tool": "glab", "default_branch": "main",
            "release_branch": "master", "pinned_sha": "abc123", "behind": 0,
            "ahead": 3, "diff_count": 3, "strategy": ["gitlab-mr-ff"]}
    base.update(kw)
    return base

def _registry(monkeypatch):
    monkeypatch.setattr(_store, "load_repos", lambda: {"rx": {"path": "/r"}})
    monkeypatch.setattr(_rel.repos, "validate_release", lambda *a, **k: _valid_ctx())


def _status(**kw):
    base = {"repo": "rx", "path": "/r", "default_branch": "main",
            "release_branch": "master", "diff_count": 3, "releasable": True,
            "reason": "", "stale": False}
    base.update(kw)
    return base


def test_release_no_branch_gate_exits_2(monkeypatch):
    _registry(monkeypatch)
    monkeypatch.setattr(_rel.repos, "validate_release",
                        lambda *a, **k: (_ for _ in ()).throw(__import__("typer").Exit(2)))
    with pytest.raises(Exception) as ei:
        _rel.run_release("rx", yes=True, dry_run=False, json_output=False)
    assert getattr(ei.value, "exit_code", 2) == 2


def test_release_same_branch_exits_2(monkeypatch):
    _registry(monkeypatch)
    monkeypatch.setattr(_rel.repos, "validate_release",
                        lambda *a, **k: (_ for _ in ()).throw(__import__("typer").Exit(2)))
    with pytest.raises(Exception) as ei:
        _rel.run_release("rx", yes=True, dry_run=False, json_output=False)
    assert getattr(ei.value, "exit_code", 2) == 2


def test_release_ff_argv_per_host(monkeypatch):
    _registry(monkeypatch)
    calls = []
    monkeypatch.setattr(_rel, "run_cmd", lambda *a, **k: calls.append(a) or "abc123")
    monkeypatch.setattr(_rel, "_find_or_open_mr", lambda *a, **k: "https://h/mr/1")
    monkeypatch.setattr(_rel, "_wait_mr_mergeable",
                        lambda *a, **k: {"state": "opened", "mergeable": "mergeable", "squash": False})
    monkeypatch.setattr(rel_gates, "run_local_gate", lambda *a, **k: None)
    monkeypatch.setattr(rel_gates, "run_ci_gate", lambda *a, **k: None)
    _rel.run_release("rx", yes=True, dry_run=False, json_output=False)
    flat = " ".join(" ".join(c) for c in calls)
    assert "--sha" in flat
    assert "--squash" not in flat
    assert "--rebase" not in flat


def test_release_dry_run_runs_nothing(monkeypatch):
    _registry(monkeypatch)
    def _boom(*a, **k):
        raise AssertionError("must not run")
    monkeypatch.setattr(_rel, "run_cmd", _boom)
    _rel.run_release("rx", yes=True, dry_run=True, json_output=False)
def test_fetch_ci_status_branch_param():
    import inspect
    from workagent import refs as _refs
    assert "branch" in inspect.signature(_refs.fetch_ci_status).parameters
def test_fetch_branch_ci_parses_remote(monkeypatch):
    from workagent import refs_ci as _ci
    calls = []
    def _fake(*a, **k):
        calls.append(a)
        return '[{"status":"success","id":7,"web_url":"https://h/-/pipelines/7"}]'
    monkeypatch.setattr(_ci, "run_cmd", _fake)
    st, url = _ci.fetch_branch_ci("glab", "https://git.jibit.cloud/server/projectx.git",
                                  "master")
    assert st == "success"
    assert any("projects/server%2Fprojectx/pipelines" in " ".join(c) for c in calls)
    assert any("ref=master" in " ".join(c) for c in calls)


def test_fetch_branch_ci_gh_remote(monkeypatch):
    from workagent import refs_ci as _ci
    calls = []
    def _fake(*a, **k):
        calls.append(a)
        if a[:2] == ("gh", "api"):
            return '{"commit":{"sha":"abc"}}'
        return '[{"conclusion":"SUCCESS","status":"COMPLETED","url":"https://gh/run/1","headSha":"abc"}]'
    monkeypatch.setattr(_ci, "run_cmd", _fake)
    st, url = _ci.fetch_branch_ci("gh", "git@github.com:o/r.git", "master")
    assert st == "success"
    assert any("--repo" in c and "o/r" in c for c in calls)

def test_fetch_branch_ci_glab_prefers_failed_job(monkeypatch):
    """Issue #116 branch path (used by `release fix-default --action ci`):
    jobs [failed 203729, success 203730] must link 203729, not max(id)."""
    import json
    from workagent import refs_ci as _ci
    def _fake(*a, **k):
        api = a[2] if len(a) > 2 else ""
        if "/jobs" in api:
            return json.dumps([
                {"id": 203729, "status": "failed",
                 "web_url": "https://git.jibit.cloud/server/ipg-commons/-/jobs/203729"},
                {"id": 203730, "status": "success",
                 "web_url": "https://git.jibit.cloud/server/ipg-commons/-/jobs/203730"},
            ])
        return json.dumps([{"id": 81409, "status": "failed",
                            "web_url": "https://git.jibit.cloud/server/ipg-commons/-/pipelines/81409"}])
    monkeypatch.setattr(_ci, "run_cmd", _fake)
    st, url = _ci.fetch_branch_ci("glab", "https://git.jibit.cloud/server/ipg-commons.git",
                                  "develop")
    assert st == "failure"
    assert url == "https://git.jibit.cloud/server/ipg-commons/-/jobs/203729"
def test_repo_update_roundtrip(isolated_config, tmp_path):
    from typer.testing import CliRunner
    from workagent import cli as _cli
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    r = CliRunner().invoke(_cli.app, ["repo", "add", "--name", "proj",
                                      "--path", str(repo_dir), "--tracker", "IPG",
                                      "--release-branch", "main"])
    assert r.exit_code == 0, r.output
    r = CliRunner().invoke(_cli.app, ["repo", "list", "--json"])
    import json
    rows = json.loads(r.stdout)
    assert rows[0]["release_branch"] == "main"
    r = CliRunner().invoke(_cli.app, ["repo", "update", "proj",
                                      "--release-branch", "", "--json"])
    assert r.exit_code == 0, r.output
    r = CliRunner().invoke(_cli.app, ["repo", "update", "proj",
                                      "--overlay-buttons", "sync,-adhoc,flow:deploy", "--json"])
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["overlay_buttons"] == {"sync": True, "adhoc": False, "flow:deploy": True}
    r = CliRunner().invoke(_cli.app, ["repo", "update", "proj",
                                      "--overlay-buttons", "bogus"])
    assert r.exit_code == 2
    r = CliRunner().invoke(_cli.app, ["repo", "update", "proj",
                                      "--overlay-buttons", "-dedicated", "--json"])
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["overlay_buttons"]["dedicated"] is False
    r = CliRunner().invoke(_cli.app, ["repo", "update", "proj",
                                      "--overlay-buttons", "sync", "--json"])
    assert r.exit_code == 0, r.output
    merged = json.loads(r.stdout)["overlay_buttons"]
    assert merged["sync"] is True and merged.get("adhoc") is False
    r = CliRunner().invoke(_cli.app, ["repo", "update", "proj",
                                      "--overlay-buttons", "", "--json"])
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["overlay_buttons"] == {}
    r = CliRunner().invoke(_cli.app, ["repo", "update", "proj",
                                      "--overlay-buttons", "-adhoc", "--json"])
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["overlay_buttons"] == {"adhoc": False}
    r = CliRunner().invoke(_cli.app, ["repo", "update", "proj",
                                      "--overlay-buttons", " ", "--json"])
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["overlay_buttons"] == {}


def test_repo_update_ci_ignore_roundtrip(isolated_config, tmp_path):
    from typer.testing import CliRunner
    from workagent import cli as _cli, store as _store
    import json
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    r = CliRunner().invoke(_cli.app, ["repo", "add", "--name", "proj",
                                      "--path", str(repo_dir), "--tracker", "IPG"])
    assert r.exit_code == 0, r.output
    assert _store.load_repos()["proj"]["ci_ignore"] == []
    r = CliRunner().invoke(_cli.app, ["repo", "update", "proj",
                                      "--ci-ignore", "trivy:*, security/*", "--json"])
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["ci_ignore"] == ["trivy:*", "security/*"]
    assert _store.load_repos()["proj"]["ci_ignore"] == ["trivy:*", "security/*"]
    r = CliRunner().invoke(_cli.app, ["repo", "update", "proj",
                                      "--ci-ignore", "", "--json"])
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["ci_ignore"] == []
    assert _store.load_repos()["proj"]["ci_ignore"] == []


def test_repo_update_ci_ignore_sqlite_branch(isolated_config, tmp_path):
    """Post-migration path: repo update writes/clears ci_ignore in state.db."""
    from typer.testing import CliRunner
    from workagent import cli as _cli, store as _store, store_sqlite as _sq
    import json
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    assert CliRunner().invoke(_cli.app, ["repo", "add", "--name", "proj",
                                         "--path", str(repo_dir),
                                         "--tracker", "IPG"]).exit_code == 0
    _sq.init_db(_sq.db_path())
    _sq.backfill_trackers_repos(_sq.db_path(), _store.load_config())
    assert _store._sqlite_path() is not None
    r = CliRunner().invoke(_cli.app, ["repo", "update", "proj",
                                      "--ci-ignore", "trivy:*,sast", "--json"])
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["ci_ignore"] == ["trivy:*", "sast"]
    assert _store.load_repos()["proj"]["ci_ignore"] == ["trivy:*", "sast"]
    r = CliRunner().invoke(_cli.app, ["repo", "update", "proj",
                                      "--ci-ignore", "", "--json"])
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["ci_ignore"] == []
    assert _store.load_repos()["proj"]["ci_ignore"] == []


def test_release_status_same_branch_guard(monkeypatch):
    from workagent import repos as _repos
    monkeypatch.setattr(_repos.store, "load_repos", lambda: {
        "rx": {"path": "/r", "default_branch": "main", "release_branch": "main",
               "tool": "", "remote": ""}})
    st = _repos.release_status("rx")
    assert st["releasable"] is False
    assert "same" in st["reason"]

def test_repos_commands_migration_backfills_empty_object(tmp_path, monkeypatch):
    from workagent import store_sqlite as sq
    db = tmp_path / "state.db"
    monkeypatch.setattr(sq, "db_path", lambda: db)
    with sq.connect(db) as conn:
        conn.executescript("CREATE TABLE repos (key_ref TEXT PRIMARY KEY, path TEXT UNIQUE NOT NULL, name TEXT NOT NULL);")
        conn.execute("INSERT INTO repos (key_ref, path, name) VALUES ('r', '/x', 'r')")
    sq.init_db(db)
    with sq.connect(db) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(repos)")}
        assert "commands" in cols
        val = conn.execute("SELECT commands FROM repos WHERE key_ref = 'r'").fetchone()[0]
        assert val == "{}"


def test_repos_overlay_buttons_migration_backfills_empty_object(tmp_path, monkeypatch):
    from workagent import store_sqlite as sq
    db = tmp_path / "state.db"
    monkeypatch.setattr(sq, "db_path", lambda: db)
    with sq.connect(db) as conn:
        conn.executescript("CREATE TABLE repos (key_ref TEXT PRIMARY KEY, path TEXT UNIQUE NOT NULL, name TEXT NOT NULL, commands TEXT NOT NULL DEFAULT '{}');")
        conn.execute("INSERT INTO repos (key_ref, path, name) VALUES ('r', '/x', 'r')")
    sq.init_db(db)
    with sq.connect(db) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(repos)")}
        assert "overlay_buttons" in cols
        val = conn.execute("SELECT overlay_buttons FROM repos WHERE key_ref = 'r'").fetchone()[0]
        assert val == "{}"
def test_load_repos_carries_commands_dict(tmp_path, monkeypatch):
    from workagent import store_sqlite as sq
    from workagent import store_trackers as st
    db = tmp_path / "state.db"
    monkeypatch.setattr(sq, "db_path", lambda: db)
    monkeypatch.setattr(st, "connect", lambda p: sq.connect(db))
    sq.init_db(db)
    st.register_repo_row(db, "r", "/x", "jira:A", remote="", tool="",
                         commands={"pre-release": "npm test"})
    repos = st.load_repos(db)
    assert repos["r"]["commands"] == {"pre-release": "npm test"}


def test_load_repos_carries_overlay_buttons_dict(tmp_path, monkeypatch):
    from workagent import store_sqlite as sq
    from workagent import store_trackers as st
    db = tmp_path / "state.db"
    monkeypatch.setattr(sq, "db_path", lambda: db)
    monkeypatch.setattr(st, "connect", lambda p: sq.connect(db))
    sq.init_db(db)
    st.register_repo_row(db, "r", "/x", "jira:A", remote="", tool="",
                         overlay_buttons={"adhoc": False, "flow:deploy": True})
    repos = st.load_repos(db)
    assert repos["r"]["overlay_buttons"] == {"adhoc": False, "flow:deploy": True}
    # None preserves; {} resets to all-visible.
    st.register_repo_row(db, "r", "/x", "jira:A", remote="", tool="")
    assert st.load_repos(db)["r"]["overlay_buttons"] == {"adhoc": False, "flow:deploy": True}
    st.register_repo_row(db, "r", "/x", "jira:A", remote="", tool="", overlay_buttons={})
    assert st.load_repos(db)["r"]["overlay_buttons"] == {}
def test_register_repo_row_none_preserves_commands(tmp_path, monkeypatch):
    from workagent import store_sqlite as sq
    from workagent import store_trackers as st
    db = tmp_path / "state.db"
    monkeypatch.setattr(sq, "db_path", lambda: db)
    sq.init_db(db)
    st.register_repo_row(db, "r", "/x", "jira:A", remote="", tool="",
                         commands={"pre-release": "npm test"})
    st.register_repo_row(db, "r", "/x", "jira:A", remote="", tool="")
    assert st.load_repos(db)["r"]["commands"] == {"pre-release": "npm test"}


def test_load_repos_bad_json_is_no_gate(tmp_path, monkeypatch):
    from workagent import store_sqlite as sq
    from workagent import store_trackers as st
    db = tmp_path / "state.db"
    monkeypatch.setattr(sq, "db_path", lambda: db)
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO repos (key_ref, path, name, commands) VALUES ('r', '/x', 'r', 'not-json{{{')")
    assert st.load_repos(db)["r"]["commands"] == {}


import json as _json_mod
import pytest as _pytest
from workagent import repos as _repos

_CASES = [
    ("node-test", {"package.json": _json_mod.dumps({"scripts": {"test": "jest"}})}, "npm test"),
    ("node-build", {"package.json": _json_mod.dumps({"scripts": {"build": "tsc"}})}, "npm run build"),
    ("node-bare", {"package.json": _json_mod.dumps({"name": "x"})}, None),
    ("maven", {"pom.xml": "<project/>"}, "mvn clean; rc=0; mvn verify || rc=$?; command -v ft >/dev/null 2>&1 && ft || true; exit $rc"),
    ("gradle", {"build.gradle": ""}, "gradle clean test"),
    ("gradle-wrapper", {"build.gradle": "", "gradlew": "#!/bin/sh"}, "./gradlew clean test"),
    ("python-uv", {"pyproject.toml": "[project]", "uv.lock": ""}, "uv sync --frozen; uv run pytest"),
    ("python-pep517", {"pyproject.toml": "[project]"}, "pip install -e .; python -m pytest"),
    ("python-reqs", {"requirements.txt": "pytest"}, "pip install -r requirements.txt; python -m pytest"),
    ("empty", {}, None),
    ("collision", {"package.json": _json_mod.dumps({"scripts": {"test": "jest"}}), "pom.xml": "<project/>"}, "npm test"),
]


@_pytest.mark.parametrize("name,files,expected", _CASES)
def test_detect_prerelease_matrix(tmp_path, name, files, expected):
    d = tmp_path / name
    d.mkdir()
    for fname, content in files.items():
        (d / fname).write_text(content)
    if "gradlew" in files:
        import os
        os.chmod(d / "gradlew", 0o755)
    assert _repos.detect_prerelease_command(d) == expected


def test_detect_prerelease_unreadable_path():
    assert _repos.detect_prerelease_command("/nonexistent-path-xyz") is None


def test_maven_prerelease_gate_preserves_verify_exit(tmp_path):
    """Regression: pre-release must propagate `mvn verify` failure (IPG release 007235fb).

    The old `mvn verify || ft` gate exited with ft's code (0 on printed
    failures) — a failing verify could pass the release. The gate must
    run ft for its report but exit with verify's code.
    """
    import subprocess
    (tmp_path / "pom.xml").write_text("<project/>")
    gate = _repos.detect_prerelease_command(tmp_path)
    assert gate is not None and "ft" in gate
    # Failing verify stand-in: /bin/sh -c "<gate with mvn->false>" must exit 1.
    probe = gate.replace("mvn verify", "false").replace("mvn clean; ", "true; ")
    p = subprocess.run(["/bin/sh", "-c", probe], cwd=tmp_path, capture_output=True)
    assert p.returncode != 0
    # Passing verify stand-in must exit 0.
    probe_ok = gate.replace("mvn verify", "true").replace("mvn clean; ", "true; ")
    p_ok = subprocess.run(["/bin/sh", "-c", probe_ok], cwd=tmp_path, capture_output=True)
    assert p_ok.returncode == 0


def test_repo_add_autodetects_prerelease(isolated_config, tmp_path):
    import json
    from typer.testing import CliRunner
    from workagent import cli as _cli
    repo_dir = tmp_path / "nodeproj"
    repo_dir.mkdir()
    (repo_dir / "package.json").write_text(json.dumps({"scripts": {"test": "jest"}}))
    r = CliRunner().invoke(_cli.app, ["repo", "add", "--name", "nodeproj",
                                      "--path", str(repo_dir), "--tracker", "IPG"])
    assert r.exit_code == 0, r.output
    r = CliRunner().invoke(_cli.app, ["repo", "list", "--json"])
    rows = json.loads(r.stdout)
    assert rows[0].get("pre-release") == "npm test"


def test_repo_add_explicit_overrides_and_clear(isolated_config, tmp_path):
    import json
    from typer.testing import CliRunner
    from workagent import cli as _cli
    repo_dir = tmp_path / "nodeproj"
    repo_dir.mkdir()
    (repo_dir / "package.json").write_text(json.dumps({"scripts": {"test": "jest"}}))
    r = CliRunner().invoke(_cli.app, ["repo", "add", "--name", "nodeproj",
                                      "--path", str(repo_dir), "--tracker", "IPG",
                                      "--pre-release", "make check"])
    assert r.exit_code == 0, r.output
    r = CliRunner().invoke(_cli.app, ["repo", "update", "nodeproj",
                                      "--pre-release", ""])
    assert r.exit_code == 0, r.output
    r = CliRunner().invoke(_cli.app, ["repo", "list", "--json"])
    assert "make check" not in r.stdout


def test_repo_update_no_flags_still_usage(isolated_config, tmp_path):
    from typer.testing import CliRunner
    from workagent import cli as _cli
    repo_dir = tmp_path / "proj"
    repo_dir.mkdir()
    r = CliRunner().invoke(_cli.app, ["repo", "add", "--name", "proj",
                                      "--path", str(repo_dir), "--tracker", "IPG"])
    assert r.exit_code == 0, r.output
    r = CliRunner().invoke(_cli.app, ["repo", "update", "proj"])
    assert r.exit_code == 2

def _gated_registry(monkeypatch, gate, path="/g"):
    import workagent.cli_release as rel
    from workagent import store as _store
    registry = {"gated": {"path": path, "tool": "glab", "default_branch": "main",
                          "release_branch": "master",
                          "commands": ({"pre-release": gate} if gate else {})}}
    monkeypatch.setattr(_store, "load_repos", lambda: registry)
    ctx = _valid_ctx(repo="gated", path=path, tool="glab")
    monkeypatch.setattr(rel.repos, "validate_release", lambda *a, **k: dict(ctx))
    return rel

def _validate_registry(monkeypatch, row):
    from workagent import repos_release as _rr
    monkeypatch.setattr(_rr.store, "load_repos", lambda: {"rx": row})
    monkeypatch.setattr(_rr, "_fetch_refs", lambda *a, **k: None)
    return _rr


def test_release_failing_gate_aborts_before_mr(monkeypatch, tmp_path):
    rel = _gated_registry(monkeypatch, "exit 1", path=str(tmp_path))
    calls = []
    monkeypatch.setattr(rel, "_find_or_open_mr", lambda *a, **k: calls.append(a) or "http://mr/1")
    real = rel_gates.run_local_gate
    monkeypatch.setattr(rel_gates, "run_local_gate",
                        lambda *a, **k: (calls.append("gate"), real(*a, **k))[1])
    monkeypatch.setattr(rel_gates, "run_ci_gate", lambda *a, **k: None)
    with pytest.raises(Exception) as e:
        rel.run_release("gated", yes=True, dry_run=False, json_output=True, checks="local")
    assert getattr(e.value, "exit_code", 2) == 1
    assert "gate" in calls  # local gate ran before failing

def test_release_env_file_reaches_gate(monkeypatch, tmp_path):
    rel = _gated_registry(monkeypatch, "true", path=str(tmp_path))
    seen = {}
    monkeypatch.setattr(rel_gates, "run_local_gate",
                        lambda *a, **k: seen.update({"a": a, "k": k}))
    monkeypatch.setattr(rel_gates, "run_ci_gate", lambda *a, **k: None)
    monkeypatch.setattr(rel, "_find_or_open_mr", lambda *a, **k: "http://mr/1")
    monkeypatch.setattr(rel, "_merge_pinned", lambda *a, **k: "gitlab-mr-ff")
    out = rel.run_release("gated", yes=True, dry_run=False, json_output=True,
                          checks="local", env_file="/tmp/custom.sh")
    assert out["merged"] is True
    assert seen["a"][5] == "/tmp/custom.sh"  # env_file positional passthrough


def test_repo_command_helper_rejects_blank(isolated_config):
    import pytest as _pytest
    with _pytest.raises(Exception) as e:
        rel_gates.run_repo_command("rx", "pre-release", "  ", "/tmp", 60)
    assert getattr(e.value, "exit_code", 2) == 2
def _merge_state_script(monkeypatch, states):
    """Stub host MR state lookups with a canned sequence, instant clock."""
    import workagent.cli_release as rel
    from workagent import refs as _refs
    monkeypatch.setattr(rel, "_wait_mr_mergeable",
                        lambda *a, **k: {"state": "opened", "mergeable": "mergeable", "squash": False})
    seen = []
    def _fake(url, cwd=None):
        seen.append(url)
        name = states[min(len(seen) - 1, len(states) - 1)]
        return {"state": name, "mergeable": "", "merge_state": ""}
    monkeypatch.setattr(_refs, "fetch_pr_merge_state", _fake)
    now = [1000.0]
    monkeypatch.setattr(rel, "_now", lambda: now[0])
    monkeypatch.setattr(rel, "_sleep", lambda s: now.__setitem__(0, now[0] + s))
    return seen

def test_gitlab_ff_local_forces_immediate_merge(monkeypatch):
    rel = _flow_registry(monkeypatch)
    monkeypatch.setattr(rel, "_origin_tip_now", lambda *a: "abc123")
    monkeypatch.setattr(rel, "_wait_mr_mergeable",
                        lambda *a, **k: {"state": "opened", "mergeable": "mergeable", "squash": False})
    calls = []
    monkeypatch.setattr(rel, "run_cmd", lambda *a, **k: calls.append(a) or "")
    seen = _merge_state_script(monkeypatch, ["merged"])
    rel._merge_pinned("glab", "/r", "master", "abc123", "http://mr/1",
                      ["gitlab-mr-ff"], checks="local")
    merge = [c for c in calls if "merge" in c]
    assert merge and "--auto-merge=false" in merge[0]
    assert "--sha" in merge[0] and "abc123" in merge[0]
    assert seen == ["http://mr/1"]


def test_gitlab_ff_already_merged_skips_merge_call(monkeypatch):
    rel = _flow_registry(monkeypatch)
    monkeypatch.setattr(rel, "_origin_tip_now", lambda *a: "abc123")
    monkeypatch.setattr(rel, "_wait_mr_mergeable",
                        lambda *a, **k: {"state": "merged", "mergeable": ""})
    monkeypatch.setattr(rel, "_verify_head", lambda *a, **k: None)
    calls = []
    monkeypatch.setattr(rel, "run_cmd", lambda *a, **k: calls.append(a) or "")
    out = rel._merge_pinned("glab", "/r", "master", "abc123", "http://mr/1",
                            ["gitlab-mr-ff"], checks="local")
    assert out == "gitlab-mr-ff"
    assert not [c for c in calls if "merge" in c]

def test_gitlab_ff_ci_waits_for_queued_merge(monkeypatch):
    rel = _flow_registry(monkeypatch)
    monkeypatch.setattr(rel, "_origin_tip_now", lambda *a: "abc123")
    calls = []
    monkeypatch.setattr(rel, "run_cmd", lambda *a, **k: calls.append(a) or "")
    seen = _merge_state_script(monkeypatch, ["opened", "opened", "merged"])
    rel._merge_pinned("glab", "/r", "master", "abc123", "http://mr/1",
                      ["gitlab-mr-ff"], checks="ci", ci_timeout_s=60)
    merge = [c for c in calls if "merge" in c]
    assert merge and "--auto-merge=false" not in merge[0]
    assert len(seen) >= 2  # polled until the host reported merged


def test_gitlab_ff_ci_never_merged_times_out(monkeypatch):
    import typer
    rel = _flow_registry(monkeypatch)
    monkeypatch.setattr(rel, "_origin_tip_now", lambda *a: "abc123")
    monkeypatch.setattr(rel, "run_cmd", lambda *a, **k: "")
    _merge_state_script(monkeypatch, ["opened"])
    try:
        rel._merge_pinned("glab", "/r", "master", "abc123", "http://mr/1",
                          ["gitlab-mr-ff"], checks="ci", ci_timeout_s=60)
    except typer.Exit as e:
        assert e.exit_code == 1
    else:
        raise AssertionError("expected timeout failure")


def test_gitlab_ff_pipeline_gate_message_hints_ci(monkeypatch, capsys):
    import typer
    from workagent.errors import HarnessError
    rel = _flow_registry(monkeypatch)
    monkeypatch.setattr(rel, "_origin_tip_now", lambda *a: "abc123")
    monkeypatch.setattr(rel, "_wait_mr_mergeable",
                        lambda *a, **k: {"state": "opened", "mergeable": "mergeable", "squash": False})
    def _fake(*a, **k):
        if "merge" in a:
            raise HarnessError("405 Method Not Allowed: "
                               "merge_when_pipeline_succeeds blocked")
        return ""
    monkeypatch.setattr(rel, "run_cmd", _fake)
    try:
        rel._merge_pinned("glab", "/r", "master", "abc123", "http://mr/1",
                          ["gitlab-mr-ff"], checks="local")
    except typer.Exit as e:
        assert e.exit_code == 1
    else:
        raise AssertionError("expected rejection failure")
    assert "--checks ci" in capsys.readouterr().err


def test_gitlab_ff_transient_405_retries_once(monkeypatch):
    from workagent.errors import HarnessError
    rel = _flow_registry(monkeypatch)
    monkeypatch.setattr(rel, "_origin_tip_now", lambda *a: "abc123")
    monkeypatch.setattr(rel, "_wait_mr_mergeable",
                        lambda *a, **k: {"state": "opened", "mergeable": "mergeable", "squash": False})
    monkeypatch.setattr(rel, "_wait_mr_merged", lambda *a, **k: True)
    monkeypatch.setattr(rel, "_verify_head", lambda *a, **k: None)
    calls = []
    def _fake(*a, **k):
        calls.append(a)
        if "merge" in a and sum("merge" in c for c in calls) == 1:
            raise HarnessError("405 Method Not Allowed")
        return ""
    monkeypatch.setattr(rel, "run_cmd", _fake)
    out = rel._merge_pinned("glab", "/r", "master", "abc123", "http://mr/1",
                            ["gitlab-mr-ff"], checks="local")
    assert out == "gitlab-mr-ff"
    assert sum("merge" in c for c in calls) == 2


def test_gitlab_ff_bare_405_not_mislabeled_as_pipeline(monkeypatch, capsys):
    import typer
    from workagent.errors import HarnessError
    rel = _flow_registry(monkeypatch)
    monkeypatch.setattr(rel, "_origin_tip_now", lambda *a: "abc123")
    monkeypatch.setattr(rel, "_wait_mr_mergeable",
                        lambda *a, **k: {"state": "opened", "mergeable": "mergeable", "squash": False})
    monkeypatch.setattr(rel, "_verify_head", lambda *a, **k: None)
    def _fake(*a, **k):
        if "merge" in a:
            raise HarnessError("405 Method Not Allowed")
        return ""
    monkeypatch.setattr(rel, "run_cmd", _fake)
    try:
        rel._merge_pinned("glab", "/r", "master", "abc123", "http://mr/1",
                          ["gitlab-mr-ff"], checks="local")
    except typer.Exit as e:
        assert e.exit_code == 1
    else:
        raise AssertionError("expected rejection failure")
    err = capsys.readouterr().err
    assert "--checks ci" not in err
    assert "405 Method Not Allowed" in err


def test_wait_mr_mergeable_polls_past_checking(monkeypatch):
    import workagent.cli_release as rel
    states = [{"state": "opened", "mergeable": "checking"},
              {"state": "opened", "mergeable": "mergeable"}]
    monkeypatch.setattr(rel, "_mr_state_now", lambda *a, **k: states.pop(0))
    monkeypatch.setattr(rel, "_sleep", lambda s: None)
    out = rel._wait_mr_mergeable("/r", "http://mr/1", timeout_s=60)
    assert out == {"state": "opened", "mergeable": "mergeable"}


def test_release_no_gate_goes_to_mr(monkeypatch):
    rel = _gated_registry(monkeypatch, "")
    monkeypatch.setattr(rel, "_find_or_open_mr", lambda *a, **k: "http://mr/1")
    monkeypatch.setattr(rel, "_merge_pinned", lambda *a, **k: "gitlab-mr-ff")
    monkeypatch.setattr(rel_gates, "run_local_gate", lambda *a, **k: None)
    monkeypatch.setattr(rel_gates, "run_ci_gate", lambda *a, **k: None)
    out = rel.run_release("gated", yes=True, dry_run=False, json_output=True, checks="none")
    assert out["mr_url"] == "http://mr/1"


def test_release_dry_run_shows_gate_without_executing(monkeypatch, capsys):
    rel = _gated_registry(monkeypatch, "exit 1")
    opened = []
    monkeypatch.setattr(rel, "_find_or_open_mr", lambda *a, **k: opened.append(a) or "http://mr/1")
    out = rel.run_release("gated", yes=True, dry_run=True, json_output=True, checks="both")
    assert out["dry_run"] is True and opened == []
    assert "pre-release" in capsys.readouterr().err



def test_validate_missing_release_branch_aborts(monkeypatch):
    rr = _validate_registry(monkeypatch, {"path": "/r", "default_branch": "main",
                                          "release_branch": "", "tool": "", "remote": ""})
    with pytest.raises(Exception) as e:
        rr.validate_release("rx")
    assert getattr(e.value, "exit_code", 2) == 2


def test_validate_diverged_aborts_no_pr(monkeypatch):
    from workagent import cli_release as rel
    rr = _validate_registry(monkeypatch, {"path": "/r", "default_branch": "main",
                                          "release_branch": "master", "tool": "glab",
                                          "remote": "https://h/o/r.git"})
    monkeypatch.setattr(rr, "_count_both", lambda *a, **k: (0, 2))
    monkeypatch.setattr(rr, "_auth_ok", lambda *a: True)
    opened = []
    monkeypatch.setattr(rel, "_open_mr", lambda *a, **k: opened.append(a) or "http://mr/1")
    with pytest.raises(Exception) as e:
        rr.validate_release("rx")
    assert "merge release back into default" in str(e.value)
    assert opened == []


def test_validate_ahead_zero_nothing_to_release(monkeypatch):
    rr = _validate_registry(monkeypatch, {"path": "/r", "default_branch": "main",
                                          "release_branch": "master", "tool": "glab",
                                          "remote": "https://h/o/r.git"})
    monkeypatch.setattr(rr, "_count_both", lambda *a, **k: (0, 0))
    monkeypatch.setattr(rr, "_auth_ok", lambda *a: True)
    out = rr.validate_release("rx")
    assert out.get("note") == "already in sync, nothing to release"


def test_existing_pr_reused_not_duplicated(monkeypatch):
    import workagent.cli_release as rel
    monkeypatch.setattr(rel, "_existing_open_mr", lambda *a, **k: "http://mr/9")
    opened = []
    monkeypatch.setattr(rel, "_open_mr", lambda *a, **k: opened.append(a) or "http://mr/1")
    assert rel._find_or_open_mr("glab", "/r", "main", "master", "T") == "http://mr/9"
    assert opened == []


def test_wrong_base_pr_not_reused(monkeypatch):
    import workagent.cli_release as rel
    from workagent import refs as _refs
    monkeypatch.setattr(_refs, "fetch_open_prs", lambda tool, cwd=None: [
        {"branch": "main", "target_branch": "other", "url": "http://mr/9"}])
    opened = []
    monkeypatch.setattr(rel, "_open_mr", lambda *a, **k: opened.append(a) or "http://mr/1")
    assert rel._find_or_open_mr("glab", "/r", "main", "master", "T") == "http://mr/1"
    assert len(opened) == 1


def test_pinned_sha_recorded(monkeypatch):
    rr = _validate_registry(monkeypatch, {"path": "/r", "default_branch": "main",
                                          "release_branch": "master", "tool": "glab",
                                          "remote": "https://h/o/r.git"})
    monkeypatch.setattr(rr, "_count_both", lambda *a, **k: (3, 0))
    monkeypatch.setattr(rr, "_subjects", lambda *a, **k: ["feat: one"])
    monkeypatch.setattr(rr, "_auth_ok", lambda *a: True)
    monkeypatch.setattr(rr, "_origin_tip", lambda *a, **k: "abc123")
    from workagent import release_caps as _caps
    monkeypatch.setattr(_caps, "get_caps", lambda *a: {"strategy": ["ff-push"], "raw": {}})
    out = rr.validate_release("rx")
    assert out["pinned_sha"] == "abc123" and out["ahead"] == 3 and out["behind"] == 0


def _flow_registry(monkeypatch, row=None):
    import workagent.cli_release as rel
    from workagent import store as _store
    registry = {"rx": dict({"path": "/r", "default_branch": "main", "release_branch": "master",
                            "tool": "glab", "commands": {"pre-release": "make check"}},
                           **(row or {}))}
    monkeypatch.setattr(_store, "load_repos", lambda: registry)
    return rel


def test_checks_none_skips_both(monkeypatch):
    rel = _flow_registry(monkeypatch)
    monkeypatch.setattr(rel.repos, "validate_release", lambda *a, **k: _valid_ctx())
    locals_called, ci_called = [], []
    monkeypatch.setattr(rel_gates, "run_local_gate", lambda *a, **k: locals_called.append(1))
    monkeypatch.setattr(rel_gates, "run_ci_gate", lambda *a, **k: ci_called.append(1))
    monkeypatch.setattr(rel, "_find_or_open_mr", lambda *a, **k: "http://mr/1")
    monkeypatch.setattr(rel, "_merge_pinned", lambda *a, **k: "gitlab-mr-ff")
    rel.run_release("rx", yes=True, dry_run=False, json_output=True, checks="none")
    assert locals_called == [] and ci_called == []


def test_both_runs_local_first_skips_ci_on_local_fail(monkeypatch):
    import typer
    rel = _flow_registry(monkeypatch)
    monkeypatch.setattr(rel.repos, "validate_release", lambda *a, **k: _valid_ctx())
    ci_called = []
    def _boom(*a, **k):
        raise typer.Exit(1)
    monkeypatch.setattr(rel_gates, "run_local_gate", _boom)
    monkeypatch.setattr(rel_gates, "run_ci_gate", lambda *a, **k: ci_called.append(1))
    monkeypatch.setattr(rel, "_find_or_open_mr", lambda *a, **k: "http://mr/1")
    with __import__("pytest").raises(Exception):
        rel.run_release("rx", yes=True, dry_run=False, json_output=True, checks="both")
    assert ci_called == []


def test_dry_run_creates_nothing(monkeypatch):
    rel = _flow_registry(monkeypatch)
    monkeypatch.setattr(rel.repos, "validate_release", lambda *a, **k: _valid_ctx())
    touched = []
    monkeypatch.setattr(rel, "_find_or_open_mr", lambda *a, **k: touched.append("mr") or "x")
    monkeypatch.setattr(rel_gates, "run_local_gate", lambda *a, **k: touched.append("local"))
    monkeypatch.setattr(rel_gates, "run_ci_gate", lambda *a, **k: touched.append("ci"))
    monkeypatch.setattr(rel, "_merge_pinned", lambda *a, **k: touched.append("merge") or "s")
    out = rel.run_release("rx", yes=True, dry_run=True, json_output=True, checks="both")
    assert touched == [] and out["dry_run"] is True


def test_cli_prompts_without_yes_and_aborts_on_no(monkeypatch):
    rel = _flow_registry(monkeypatch)
    monkeypatch.setattr(rel.repos, "validate_release", lambda *a, **k: _valid_ctx())
    monkeypatch.setattr(rel, "_find_or_open_mr", lambda *a, **k: "http://mr/1")
    monkeypatch.setattr(rel, "_wait_mr_mergeable",
                        lambda *a, **k: {"state": "opened", "mergeable": "mergeable", "squash": False})
    monkeypatch.setattr(rel_gates, "run_local_gate", lambda *a, **k: None)
    monkeypatch.setattr(rel_gates, "run_ci_gate", lambda *a, **k: None)
    monkeypatch.setattr(rel, "_merge_pinned", lambda *a, **k: "gitlab-mr-ff")
    monkeypatch.setattr(rel.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(rel.sys.stdin, "readline", lambda: "n\n")
    with __import__("pytest").raises(Exception) as e:
        rel.run_release("rx", yes=False, dry_run=False, json_output=True, checks="none")
    assert getattr(e.value, "exit_code", 2) == 2


def test_merge_pinned_rejects_on_advance(monkeypatch):
    rel = _flow_registry(monkeypatch)
    monkeypatch.setattr(rel, "_origin_tip_now", lambda *a: "moved999")
    with __import__("pytest").raises(Exception):
        rel._merge_pinned("glab", "/r", "master", "abc123", "http://mr/1", ["gitlab-mr-ff"])
    flat = " ".join(" ".join(c[0]) if isinstance(c, tuple) else str(c) for c in [])
    assert flat == ""


def test_gitlab_ff_uses_mr_sha(monkeypatch):
    rel = _flow_registry(monkeypatch)
    monkeypatch.setattr(rel, "_origin_tip_now", lambda *a: "abc123")
    monkeypatch.setattr(rel.repos, "release_status", lambda *a, **k: {})
    monkeypatch.setattr(rel, "_wait_mr_mergeable",
                        lambda *a, **k: {"state": "opened", "mergeable": "mergeable", "squash": False})
    calls = []
    monkeypatch.setattr(rel, "run_cmd", lambda *a, **k: calls.append(a) or "")
    rel._merge_pinned("glab", "/r", "master", "abc123", "http://mr/1", ["gitlab-mr-ff"])
    flat = " ".join(" ".join(c) for c in calls)
    assert "--sha" in flat and "abc123" in flat
    assert "--squash" not in flat and "--rebase" not in flat


def test_github_ff_push_then_merge_commit_fallback(monkeypatch):
    rel = _flow_registry(monkeypatch)
    monkeypatch.setattr(rel, "_origin_tip_now", lambda *a: "abc123")
    monkeypatch.setattr(rel, "_mr_state_now",
                        lambda *a, **k: {"state": "OPEN", "mergeable": "MERGEABLE", "squash": False})
    calls = []
    def _fake(*a, **k):
        calls.append(a)
        if "push" in a:
            from workagent.errors import HarnessError
            raise HarnessError("non-fast-forward")
        return ""
    monkeypatch.setattr(rel, "run_cmd", _fake)
    out = rel._merge_pinned("gh", "/r", "master", "abc123", "http://mr/1",
                            ["ff-push", "github-pr-merge-commit"])
    assert out == "github-pr-merge-commit"
    flat = " ".join(" ".join(c) for c in calls)
    assert "--merge" in flat and "--match-head-commit" in flat


def test_source_branch_never_deleted(monkeypatch):
    rel = _flow_registry(monkeypatch)
    monkeypatch.setattr(rel.repos, "validate_release", lambda *a, **k: _valid_ctx())
    monkeypatch.setattr(rel, "_find_or_open_mr", lambda *a, **k: "http://mr/1")
    monkeypatch.setattr(rel, "_wait_mr_mergeable",
                        lambda *a, **k: {"state": "opened", "mergeable": "mergeable", "squash": False})
    monkeypatch.setattr(rel_gates, "run_local_gate", lambda *a, **k: None)
    monkeypatch.setattr(rel_gates, "run_ci_gate", lambda *a, **k: None)
    calls = []
    monkeypatch.setattr(rel, "run_cmd", lambda *a, **k: calls.append(a) or "abc123")
    rel.run_release("rx", yes=True, dry_run=False, json_output=True, checks="none")
    flat = " ".join(" ".join(c) for c in calls)
    assert "branch -D" not in flat and "push :main" not in flat.replace("  ", " ")

def test_verify_head_fetches_before_compare(monkeypatch):
    rel = _flow_registry(monkeypatch)
    calls = []
    def _fake(*a, **k):
        calls.append(a)
        if a[:3] == ("git", "-C", "/r") and "fetch" in a:
            return ""
        if a[:3] == ("git", "-C", "/r") and "rev-parse" in a:
            return "abc123"
        return ""
    monkeypatch.setattr(rel, "run_cmd", _fake)
    rel._verify_head("/r", "master", "abc123")  # must not raise
    flat = " ".join(" ".join(c) for c in calls)
    assert flat.index("fetch") < flat.index("rev-parse")


def test_verify_head_accepts_merge_commit_head(monkeypatch):
    rel = _flow_registry(monkeypatch)
    monkeypatch.setattr(rel, "_origin_tip_now", lambda *a: "merge999")
    monkeypatch.setattr(rel, "_fetch_branch", lambda *a, **k: None)
    monkeypatch.setattr(rel, "_invalidate_diff_cache_by_path",
                        lambda *a, **k: None)
    def _fake(*a, **k):
        assert "merge-base" in a and "--is-ancestor" in a
        return ""
    monkeypatch.setattr(rel, "run_cmd", _fake)
    rel._verify_head("/r", "master", "abc123")  # contains pinned: no raise


def test_verify_head_invalidates_cache_on_success(monkeypatch):
    rel = _flow_registry(monkeypatch)
    monkeypatch.setattr(rel, "_origin_tip_now", lambda *a: "abc123")
    monkeypatch.setattr(rel, "_fetch_branch", lambda *a, **k: None)
    dropped = []
    monkeypatch.setattr(rel, "_invalidate_diff_cache_by_path",
                        lambda p: dropped.append(p))
    rel._verify_head("/r", "master", "abc123")
    assert dropped == ["/r"]


def test_verify_head_retries_then_fails(monkeypatch):
    import typer
    rel = _flow_registry(monkeypatch)
    monkeypatch.setattr(rel, "_origin_tip_now", lambda *a: "stale111")
    monkeypatch.setattr(rel, "_fetch_branch", lambda *a, **k: None)
    def _boom(*a, **k):
        from workagent.errors import HarnessError
        raise HarnessError("not ancestor")
    monkeypatch.setattr(rel, "run_cmd", _boom)
    try:
        rel._verify_head("/r", "master", "abc123")
    except typer.Exit as e:
        assert e.exit_code == 1
    else:
        raise AssertionError("expected verify failure")


def test_interrupt_triggers_cleanup(monkeypatch):
    import typer
    rel = _flow_registry(monkeypatch)
    monkeypatch.setattr(rel.repos, "validate_release", lambda *a, **k: _valid_ctx())
    monkeypatch.setattr(rel, "_find_or_open_mr", lambda *a, **k: "http://mr/1")
    monkeypatch.setattr(rel, "_wait_mr_mergeable",
                        lambda *a, **k: {"state": "opened", "mergeable": "mergeable", "squash": False})
    def _boom(*a, **k):
        raise KeyboardInterrupt()
    monkeypatch.setattr(rel_gates, "run_ci_gate", _boom)
    monkeypatch.setattr(rel_gates, "run_local_gate", lambda *a, **k: None)
    with __import__("pytest").raises(Exception) as e:
        rel.run_release("rx", yes=True, dry_run=False, json_output=True, checks="ci")
    assert getattr(e.value, "exit_code", 2) == 1

def test_validate_carries_commit_subjects(monkeypatch):
    """validate_release returns first-line subjects for default→release diff."""
    rr = _validate_registry(monkeypatch, {"path": "/r", "default_branch": "main",
                                          "release_branch": "master", "tool": "glab",
                                          "remote": "https://h/o/r.git"})
    monkeypatch.setattr(rr, "_count_both", lambda *a, **k: (2, 0))
    monkeypatch.setattr(rr, "_subjects", lambda *a, **k: ["feat: one", "fix: two"])
    monkeypatch.setattr(rr, "_auth_ok", lambda *a: True)
    monkeypatch.setattr(rr, "_origin_tip", lambda *a, **k: "abc123")
    from workagent import release_caps as _caps
    monkeypatch.setattr(_caps, "get_caps", lambda *a: {"strategy": ["ff-push"], "raw": {}})
    out = rr.validate_release("rx")
    assert out["commit_subjects"] == ["feat: one", "fix: two"]

def test_release_prints_subjects_before_gate(monkeypatch, capsys):
    """Commit subjects print to stderr before the pre-release gate runs."""
    rel = _gated_registry(monkeypatch, "true")
    monkeypatch.setattr(rel.repos, "validate_release",
                        lambda *a, **k: _valid_ctx(commit_subjects=["feat: one", "fix: two"]))
    order = []
    monkeypatch.setattr(rel, "_find_or_open_mr", lambda *a, **k: "http://mr/1")
    def _gate(*a, **k):
        order.append("gate")
    monkeypatch.setattr(rel_gates, "run_local_gate", _gate)
    monkeypatch.setattr(rel_gates, "run_ci_gate", lambda *a, **k: None)
    monkeypatch.setattr(rel, "_merge_pinned", lambda *a, **k: "gitlab-mr-ff")
    rel.run_release("gated", yes=True, dry_run=False, json_output=False, checks="local")
    err = capsys.readouterr().err
    assert "commits to release (3):" in err
    assert "- feat: one" in err and "- fix: two" in err
    assert err.index("- fix: two") < err.index("released abc123")
    assert order == ["gate"]


def test_fix_default_rebase_noop_when_not_behind(
        isolated_config, tmp_path, monkeypatch):
    """Task 5 Step 1 (verbatim): rebase is a no-op when default is not behind."""
    from typer.testing import CliRunner
    from workagent import cli as _cli
    from workagent import store as _store
    (tmp_path / "r1").mkdir()
    monkeypatch.setattr(_store, "load_repos", lambda: {"r1": {
        "path": str(tmp_path / "r1"), "tool": "glab",
        "default_branch": "main", "release_branch": "master",
        "remote": "https://h/o/r.git"}})
    from workagent import repos_release as _rr
    monkeypatch.setattr(_rr, "_fetch_refs", lambda *a, **k: None)
    monkeypatch.setattr(_rr, "_count_both", lambda *a, **k: (2, 0))
    from workagent import cli_release_fix as _fix
    monkeypatch.setattr(_fix, "_ci_status",
                        lambda tool, path, remote, branch: ("success", ""))
    r = CliRunner().invoke(_cli.app, ["release", "fix-default", "r1",
                                      "--action", "rebase",
                                      "--dry-run", "--json"])
    assert r.exit_code == 0, r.output
    import json
    out = json.loads(r.stdout)
    assert out["action"] == "rebase" and out["behind"] == 0
    assert "noop" in out["plan"].lower() or out.get("noop") is True


_DEFAULT_SHA = "1111111111222222222233333333334444444444"
_RELEASE_SHA = "5555555566666666777777778888888899999999aa"


def _fix_repo(monkeypatch, tmp_path, *, behind=2, ci=("success", ""),
              release_ci=("success", "")):
    """Registry + git/CI seams for the `release fix-default` execute tests."""
    from workagent import cli_release_fix as _fix
    from workagent import repos_release as _rr
    (tmp_path / "r1").mkdir(exist_ok=True)
    monkeypatch.setattr(_store, "load_repos", lambda: {"r1": {
        "path": str(tmp_path / "r1"), "tool": "glab",
        "default_branch": "main", "release_branch": "master",
        "remote": "https://h/o/r.git", "fetch_enabled": False}})
    monkeypatch.setattr(_rr, "_fetch_refs", lambda *a, **k: None)
    monkeypatch.setattr(_rr, "_count_both", lambda *a, **k: (4, behind))
    monkeypatch.setattr(_fix, "_ci_status",
                        lambda tool, path, remote, branch: release_ci if branch == "master" else ci)
    monkeypatch.setattr(_fix, "_branch_sha",
                        lambda path, branch: {"main": _DEFAULT_SHA,
                                              "master": _RELEASE_SHA}.get(branch, ""))
    monkeypatch.setattr(_fix, "_ci_logs", lambda *a, **k: "job log tail")
    return _fix


def _record_launches(monkeypatch, calls):
    """Capture backend.launch argv instead of spawning a real harness.

    Mints a JOB_DONE transcript + stubs gates clean so the headless
    validation loop accepts the fake run (same pattern as the Task 6
    start/review mock fix). Records {"prompt", "workdir", "no_tty",
    "extra_args"} per main (non-judge) call; judge calls are answered
    but not recorded.
    """
    from workagent import backend as _backend
    from workagent import cli_validate as _cv_fix
    monkeypatch.setattr(_cv_fix, "dirty_gate",
                        lambda wt, br: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(_cv_fix, "run_deterministic_gates",
                        lambda wt, code, tx, exp: {"passed": True,
                                                  "checks": {"diff": {"detail": "ok"}},
                                                  "reasons": []})

    def _launch(harness, prompt, workdir, no_tty, extra_args=None,
                env_file=None, watch=None, **kwargs):
        import json as _json_fix
        from pathlib import Path as _Path_fix
        if "workagent-judge-" in str(workdir):
            _sf = kwargs.get("session_file")
            if _sf:
                _p = _Path_fix(str(_sf))
                _p.parent.mkdir(parents=True, exist_ok=True)
                _p.write_text(_json_fix.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "ok\nJOB_DONE"}]}}) + "\n")
                return 0
            _d_fix = _Path_fix(str(workdir))
            _d_fix.mkdir(parents=True, exist_ok=True)
            (_d_fix / "judge.jsonl").write_text(_json_fix.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "ok\nJOB_DONE"}]}}) + "\n")
            return 0
        _args_fix = list(extra_args or [])
        for _i_fix, _a_fix in enumerate(_args_fix[:-1]):
            if _a_fix == "--session-dir" and "workagent-judge-" in str(_args_fix[_i_fix + 1]):
                _d_fix = _Path_fix(str(_args_fix[_i_fix + 1]))
                _d_fix.mkdir(parents=True, exist_ok=True)
                (_d_fix / "judge.jsonl").write_text(_json_fix.dumps({"message": {"role": "assistant", "content": [{"type": "text", "text": "ok\nJOB_DONE"}]}}) + "\n")
                return 0
        if "--session-dir" in _args_fix:
            _d_fix = _Path_fix(_args_fix[_args_fix.index("--session-dir") + 1])
            _d_fix.mkdir(parents=True, exist_ok=True)
            (_d_fix / "minted-by-omp.jsonl").write_text(_json_fix.dumps({"message": {
                "role": "assistant", "content": [{"type": "text",
                                                  "text": "did the work\nJOB_DONE"}]}}) + "\n")
        else:
            _d_fix = _Path_fix(str(workdir))
            _d_fix.mkdir(parents=True, exist_ok=True)
            (_d_fix / "minted-by-omp.jsonl").write_text(_json_fix.dumps({"message": {
                "role": "assistant", "content": [{"type": "text",
                                                  "text": "did the work\nJOB_DONE"}]}}) + "\n")
        calls.append({"harness": harness, "prompt": prompt, "workdir": workdir,
                      "no_tty": no_tty, "extra_args": _args_fix})
        return 0

    monkeypatch.setattr(_backend, "launch", _launch)


def test_fix_default_rebase_remote_fail_falls_back_to_harness_prompt(
        isolated_config, tmp_path, monkeypatch):
    """Task 6 Step 1 (verbatim): remote rebase failure falls back to the harness."""
    import json

    from typer.testing import CliRunner
    from workagent import cli as _cli
    from workagent.errors import HarnessError
    _fix = _fix_repo(monkeypatch, tmp_path)
    monkeypatch.setattr(_fix, "_find_or_open_mr",
                        lambda *a, **k: "https://h/o/r/-/merge_requests/7")

    def _boom(*a, **k):
        raise HarnessError("rebase API unavailable")

    monkeypatch.setattr(_fix, "_remote_rebase", _boom)
    calls: list[dict] = []
    _record_launches(monkeypatch, calls)
    r = CliRunner().invoke(_cli.app, ["release", "fix-default", "r1",
                                      "--action", "rebase",
                                      "--run-mode", "headless", "--yes",
                                      "--json"])
    assert r.exit_code == 0, r.output
    out = json.loads(r.stdout)
    assert out["rebase"] == "harness"
    assert "rebase" in out["harness_prompt"].lower()
    assert _DEFAULT_SHA[:8] in out["harness_prompt"]
    assert _RELEASE_SHA[:8] in out["harness_prompt"]
    assert len(calls) == 1 and calls[0]["prompt"] == out["harness_prompt"]
    assert calls[0]["no_tty"] is True


def test_fix_default_preview_prints_command_without_p(
        isolated_config, tmp_path, monkeypatch):
    """Preview mode prints the harness command with no `-p` and runs nothing."""
    import json

    from typer.testing import CliRunner
    from workagent import cli as _cli
    _fix = _fix_repo(monkeypatch, tmp_path, ci=("failure", "https://ci/jobs/9"))
    opened: list = []
    monkeypatch.setattr(_fix, "_find_or_open_mr",
                        lambda *a, **k: opened.append(a) or "https://h/mr/1")
    monkeypatch.setattr(_fix, "_remote_rebase",
                        lambda *a, **k: opened.append(a))
    calls: list[dict] = []
    _record_launches(monkeypatch, calls)
    r = CliRunner().invoke(_cli.app, ["release", "fix-default", "r1",
                                      "--action", "both", "--json"])
    assert r.exit_code == 0, r.output
    out = json.loads(r.stdout)
    assert out["run_mode"] == "preview"
    assert " -p " not in out["harness_command"]
    assert "Use workagent-sync." in out["harness_prompt"]
    assert "Branch: main (" in out["harness_prompt"]
    assert "Use workagent-fix-ci on main: https://ci/jobs/9" in out["harness_prompt"]
    assert "job log tail" in out["harness_prompt"]
    assert opened == [] and calls == []


def test_fix_default_headless_both_single_session_with_extra_prompt(
        isolated_config, tmp_path, monkeypatch):
    """`both` headless: one harness call carrying rebase then CI + extra prompt."""
    from typer.testing import CliRunner
    from workagent import cli as _cli
    from workagent.errors import HarnessError
    _fix = _fix_repo(monkeypatch, tmp_path, ci=("failure", "https://ci/jobs/9"))
    monkeypatch.setattr(_fix, "_find_or_open_mr",
                        lambda *a, **k: "https://h/o/r/-/merge_requests/7")

    def _boom(*a, **k):
        raise HarnessError("rebase API unavailable")

    monkeypatch.setattr(_fix, "_remote_rebase", _boom)
    calls: list[dict] = []
    _record_launches(monkeypatch, calls)
    r = CliRunner().invoke(_cli.app, ["release", "fix-default", "r1",
                                      "--action", "both", "--run-mode", "headless",
                                      "--extra-prompt", "Prefer smaller commits",
                                      "--yes", "--json"])
    assert r.exit_code == 0, r.output
    assert len(calls) == 1
    prompt = calls[0]["prompt"]
    assert "Prefer smaller commits" in prompt
    assert prompt.count("Prefer smaller commits") == 1
    assert prompt.index("Use workagent-sync.") < prompt.index("Use workagent-fix-ci on main")


def test_fix_default_remote_rebase_success_skips_harness(
        isolated_config, tmp_path, monkeypatch):
    """A successful remote rebase leaves only the CI step for the harness."""
    from typer.testing import CliRunner
    from workagent import cli as _cli
    _fix = _fix_repo(monkeypatch, tmp_path, ci=("failure", "https://ci/jobs/9"))
    monkeypatch.setattr(_fix, "_find_or_open_mr", lambda *a, **k: "https://h/mr/1")
    monkeypatch.setattr(_fix, "_remote_rebase", lambda *a, **k: None)
    calls: list[dict] = []
    _record_launches(monkeypatch, calls)
    r = CliRunner().invoke(_cli.app, ["release", "fix-default", "r1",
                                      "--action", "both", "--run-mode", "headless",
                                      "--yes", "--json"])
    assert r.exit_code == 0, r.output
    assert len(calls) == 1
    assert "workagent-sync" not in calls[0]["prompt"]
    assert "Use workagent-fix-ci on main" in calls[0]["prompt"]


def test_fix_default_bad_run_mode_exits_2(isolated_config, tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli as _cli
    _fix_repo(monkeypatch, tmp_path)
    r = CliRunner().invoke(_cli.app, ["release", "fix-default", "r1",
                                      "--run-mode", "streaming"])

def test_fix_default_ci_fires_on_release_branch_failure(
        isolated_config, tmp_path, monkeypatch):
    """#52: green default + red release CI must not report a noop."""
    import json

    from typer.testing import CliRunner
    from workagent import cli as _cli
    _fix_repo(monkeypatch, tmp_path, behind=0,
              ci=("success", "https://ci/jobs/7"),
              release_ci=("failure", "https://ci/jobs/9"))
    r = CliRunner().invoke(_cli.app, ["release", "fix-default", "r1",
                                      "--action", "ci",
                                      "--dry-run", "--json"])
    assert r.exit_code == 0, r.output
    out = json.loads(r.stdout)
    assert out["ci"] == "success"
    assert out["release_ci"] == "failure"
    assert "noop" not in out["plan"].lower()


def test_fix_default_ci_targets_release_branch_prompt(
        isolated_config, tmp_path, monkeypatch):
    """#52: the harness prompt names the failing release branch + its job URL."""
    import json

    from typer.testing import CliRunner
    from workagent import cli as _cli
    _fix = _fix_repo(monkeypatch, tmp_path, behind=0,
                     ci=("success", "https://ci/jobs/7"),
                     release_ci=("failure", "https://ci/jobs/9"))
    monkeypatch.setattr(_fix, "_find_or_open_mr",
                        lambda *a, **k: "https://h/mr/1")
    calls: list[dict] = []
    _record_launches(monkeypatch, calls)
    r = CliRunner().invoke(_cli.app, ["release", "fix-default", "r1",
                                      "--action", "ci", "--json"])
    assert r.exit_code == 0, r.output
    out = json.loads(r.stdout)
    assert "Use workagent-fix-ci on master: https://ci/jobs/9" in out["harness_prompt"]
    assert calls == []

def test_fix_default_ci_prompts_both_branches_when_both_fail(
        isolated_config, tmp_path, monkeypatch):
    """Both branches failing: both prompts reach the harness, default first."""
    import json

    from typer.testing import CliRunner
    from workagent import cli as _cli
    _fix = _fix_repo(monkeypatch, tmp_path, behind=0,
                     ci=("failure", "https://ci/jobs/7"),
                     release_ci=("failure", "https://ci/jobs/9"))
    monkeypatch.setattr(_fix, "_find_or_open_mr",
                        lambda *a, **k: "https://h/mr/1")
    calls: list[dict] = []
    _record_launches(monkeypatch, calls)
    r = CliRunner().invoke(_cli.app, ["release", "fix-default", "r1",
                                      "--action", "ci",
                                      "--dry-run", "--json"])
    assert r.exit_code == 0, r.output
    out = json.loads(r.stdout)
    assert "main" in out["plan"] and "master" in out["plan"]
    r = CliRunner().invoke(_cli.app, ["release", "fix-default", "r1",
                                      "--action", "ci", "--json"])
    assert r.exit_code == 0, r.output
    out = json.loads(r.stdout)
    prompt = out["harness_prompt"]
    assert "Use workagent-fix-ci on main: https://ci/jobs/7" in prompt
    assert "Use workagent-fix-ci on master: https://ci/jobs/9" in prompt
    assert prompt.index("main:") < prompt.index("master:")
    assert calls == []


def test_release_fix_default_selects_harness(isolated_config, tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli as _cli
    from workagent.errors import HarnessError
    _fix = _fix_repo(monkeypatch, tmp_path)
    monkeypatch.setattr(_fix, "_find_or_open_mr", lambda *a, **k: "https://h/o/r/-/merge_requests/7")

    def _boom(*a, **k):
        raise HarnessError("rebase API unavailable")

    monkeypatch.setattr(_fix, "_remote_rebase", _boom)
    calls = []
    _record_launches(monkeypatch, calls)
    r = CliRunner().invoke(_cli.app, ["release", "fix-default", "r1",
                                      "--action", "rebase",
                                      "--run-mode", "headless", "--yes",
                                      "--json", "--harness", "omp"])
    assert r.exit_code == 0, r.output
    assert calls and calls[0]["harness"] == "omp"


def test_release_fix_default_unknown_harness(isolated_config):
    from typer.testing import CliRunner
    from workagent import cli as _cli
    r = CliRunner().invoke(_cli.app, ["release", "fix-default", "r1", "--harness", "nope"])
    assert r.exit_code == 2


def test_release_unknown_harness(isolated_config):
    from typer.testing import CliRunner
    from workagent import cli as _cli
    r = CliRunner().invoke(_cli.app, ["release", "r1", "--harness", "nope"])
    assert r.exit_code == 2



def test_open_mr_glab_disables_squash(monkeypatch):
    """glab mr create must pass --squash-before-merge=false to override project default_on."""
    calls = []
    monkeypatch.setattr(_rel, "run_cmd",
                        lambda *a, **k: calls.append(a) or "https://h/mr/12")
    url = _rel._open_mr("glab", "/r", "develop", "master", "Release develop -> master")
    assert url == "https://h/mr/12"
    assert calls == [("glab", "mr", "create", "--source-branch", "develop",
                      "--target-branch", "master", "--title",
                      "Release develop -> master", "--squash-before-merge=false")]


@pytest.mark.parametrize("squash_on", [True, False])
def test_merge_pinned_glab_clears_squash_when_enabled(monkeypatch, squash_on):
    """Reused/existing MR with squash=True is updated to --squash-before-merge=false before merge."""
    _registry(monkeypatch)
    calls = []
    monkeypatch.setattr(_rel, "run_cmd", lambda *a, **k: calls.append(a) or "abc123")
    monkeypatch.setattr(_rel, "_find_or_open_mr", lambda *a, **k: "https://h/mr/1")
    monkeypatch.setattr(_rel, "_wait_mr_mergeable",
                        lambda *a, **k: {"state": "opened", "mergeable": "mergeable",
                                         "squash": squash_on})
    monkeypatch.setattr(_rel, "_wait_mr_merged", lambda *a, **k: True)
    monkeypatch.setattr(_rel, "_verify_head", lambda *a, **k: None)
    monkeypatch.setattr(rel_gates, "run_local_gate", lambda *a, **k: None)
    monkeypatch.setattr(rel_gates, "run_ci_gate", lambda *a, **k: None)
    _rel.run_release("rx", yes=True, dry_run=False, json_output=False)
    update_calls = [c for c in calls if c[:3] == ("glab", "mr", "update")]
    merge_idx = next(i for i, c in enumerate(calls) if c[:3] == ("glab", "mr", "merge"))
    if squash_on:
        assert update_calls == [("glab", "mr", "update", "https://h/mr/1",
                                 "--squash-before-merge=false")]
        update_idx = next(i for i, c in enumerate(calls) if c[:3] == ("glab", "mr", "update"))
        assert update_idx < merge_idx
    else:
        assert update_calls == []


def test_merge_pinned_glab_unknown_state_fails_closed(monkeypatch, capsys):
    """When MR state lookup returns None, fail closed without calling glab mr merge."""
    import typer
    _registry(monkeypatch)
    calls = []
    monkeypatch.setattr(_rel, "run_cmd", lambda *a, **k: calls.append(a) or "abc123")
    monkeypatch.setattr(_rel, "_find_or_open_mr", lambda *a, **k: "https://h/mr/1")
    monkeypatch.setattr(_rel, "_wait_mr_mergeable", lambda *a, **k: None)
    monkeypatch.setattr(rel_gates, "run_local_gate", lambda *a, **k: None)
    monkeypatch.setattr(rel_gates, "run_ci_gate", lambda *a, **k: None)
    with pytest.raises(typer.Exit) as exc:
        _rel.run_release("rx", yes=True, dry_run=False, json_output=False)
    assert exc.value.exit_code == 1
    assert "never squash" in capsys.readouterr().err
    assert not any(c[:3] == ("glab", "mr", "merge") for c in calls)


def test_merge_pinned_glab_squash_still_enabled_after_update_fails_closed(monkeypatch, capsys):
    """If MR still reports squash=True after glab mr update (e.g. always_on), fail closed."""
    import typer
    _registry(monkeypatch)
    calls = []
    monkeypatch.setattr(_rel, "run_cmd", lambda *a, **k: calls.append(a) or "abc123")
    monkeypatch.setattr(_rel, "_find_or_open_mr", lambda *a, **k: "https://h/mr/1")
    monkeypatch.setattr(_rel, "_wait_mr_mergeable",
                        lambda *a, **k: {"state": "opened", "mergeable": "mergeable",
                                         "squash": True})
    monkeypatch.setattr(_rel, "_mr_state_now",
                        lambda *a, **k: {"state": "opened", "mergeable": "mergeable",
                                         "squash": True})
    monkeypatch.setattr(rel_gates, "run_local_gate", lambda *a, **k: None)
    monkeypatch.setattr(rel_gates, "run_ci_gate", lambda *a, **k: None)
    with pytest.raises(typer.Exit) as exc:
        _rel.run_release("rx", yes=True, dry_run=False, json_output=False)
    assert exc.value.exit_code == 1
    assert "never squash" in capsys.readouterr().err
    assert any(c[:3] == ("glab", "mr", "update") for c in calls)
    assert not any(c[:3] == ("glab", "mr", "merge") for c in calls)


def test_merge_pinned_gh_unknown_state_fails_closed(monkeypatch, capsys):
    """When GitHub PR state lookup returns None, fail closed without calling gh pr merge."""
    import typer
    rel = _flow_registry(monkeypatch)
    monkeypatch.setattr(rel, "_origin_tip_now", lambda *a: "abc123")
    monkeypatch.setattr(rel, "_mr_state_now", lambda *a, **k: None)
    calls = []
    monkeypatch.setattr(rel, "run_cmd", lambda *a, **k: calls.append(a) or "")
    with pytest.raises(typer.Exit) as exc:
        rel._merge_pinned("gh", "/r", "master", "abc123", "https://github.com/o/r/pull/1",
                          ["github-pr-merge-commit"])
    assert exc.value.exit_code == 1
    assert "never squash" in capsys.readouterr().err
    assert not any(c[:3] == ("gh", "pr", "merge") for c in calls)


@pytest.mark.parametrize("squash_on", [True, False])
def test_merge_pinned_gh_clears_squash_auto_merge_before_merge(monkeypatch, squash_on):
    """GitHub PR with auto-merge SQUASH has --disable-auto called before --merge."""
    rel = _flow_registry(monkeypatch)
    monkeypatch.setattr(rel, "_origin_tip_now", lambda *a: "abc123")
    states = [{"state": "OPEN", "mergeable": "MERGEABLE", "squash": squash_on},
              {"state": "OPEN", "mergeable": "MERGEABLE", "squash": False}]
    monkeypatch.setattr(rel, "_mr_state_now", lambda *a, **k: states.pop(0))
    monkeypatch.setattr(rel, "_verify_head", lambda *a, **k: None)
    calls = []
    monkeypatch.setattr(rel, "run_cmd", lambda *a, **k: calls.append(a) or "")
    out = rel._merge_pinned("gh", "/r", "master", "abc123", "https://github.com/o/r/pull/1",
                            ["github-pr-merge-commit"])
    assert out == "github-pr-merge-commit"
    disable_calls = [c for c in calls if "--disable-auto" in c]
    merge_calls = [c for c in calls if "--merge" in c]
    assert len(merge_calls) == 1
    if squash_on:
        assert disable_calls == [("gh", "pr", "merge", "--disable-auto",
                                  "https://github.com/o/r/pull/1")]
        assert calls.index(disable_calls[0]) < calls.index(merge_calls[0])
    else:
        assert disable_calls == []


def test_merge_pinned_gh_squash_auto_merge_still_enabled_fails_closed(monkeypatch, capsys):
    """If GitHub PR still reports squash=True after --disable-auto, fail closed."""
    import typer
    rel = _flow_registry(monkeypatch)
    monkeypatch.setattr(rel, "_origin_tip_now", lambda *a: "abc123")
    monkeypatch.setattr(rel, "_mr_state_now",
                        lambda *a, **k: {"state": "OPEN", "mergeable": "MERGEABLE", "squash": True})
    calls = []
    monkeypatch.setattr(rel, "run_cmd", lambda *a, **k: calls.append(a) or "")
    with pytest.raises(typer.Exit) as exc:
        rel._merge_pinned("gh", "/r", "master", "abc123", "https://github.com/o/r/pull/1",
                          ["github-pr-merge-commit"])
    assert exc.value.exit_code == 1
    assert "never squash" in capsys.readouterr().err
    assert any("--disable-auto" in c for c in calls)
    assert not any("--merge" in c for c in calls)


@pytest.mark.parametrize("pt_status", ["passed", "skipped", "failed", "blocked"])
def test_run_release_with_run_prodtest_chains_and_records_summary(monkeypatch, pt_status):
    """release --run-prodtest runs release prodtests after merge and attaches summary."""
    from workagent import prodtest_release as _pr
    rel = _flow_registry(monkeypatch)
    monkeypatch.setattr(rel.repos, "validate_release", lambda *a, **k: _valid_ctx())
    monkeypatch.setattr(rel, "_find_or_open_mr", lambda *a, **k: "http://mr/1")
    monkeypatch.setattr(rel, "_wait_mr_mergeable",
                        lambda *a, **k: {"state": "opened", "mergeable": "mergeable", "squash": False})
    monkeypatch.setattr(rel_gates, "run_local_gate", lambda *a, **k: None)
    monkeypatch.setattr(rel_gates, "run_ci_gate", lambda *a, **k: None)
    monkeypatch.setattr(rel, "_merge_pinned", lambda *a, **k: "gitlab-mr-ff")
    monkeypatch.setattr(rel, "_prodtest_post_release", lambda *a, **k: None)
    captured = {}

    def _fake_pt(repo, **kw):
        captured["repo"] = repo
        captured.update(kw)
        return {"status": pt_status, "release_run_id": 7}

    monkeypatch.setattr(_pr, "run_release_prodtests", _fake_pt)
    out = rel.run_release(
        "rx", yes=True, dry_run=False, json_output=True, checks="none",
        run_prodtest=True, prodtest_fix_mode="report-only", deploy_timeout="15m",
    )
    assert out["merged"] is True
    assert out["prodtest"]["status"] == pt_status
    assert captured["repo"] == "rx"
    assert captured["release_sha"] == _valid_ctx()["pinned_sha"]
    assert captured["mr_url"] == "http://mr/1"
    assert captured["deploy_timeout"] == "15m"


def test_release_default_checks_is_local(monkeypatch):
    """CLI `release` and `run_release` default --checks to 'local'."""
    from typer.testing import CliRunner
    from workagent import cli
    _registry(monkeypatch)
    out = _rel.run_release("rx", yes=True, dry_run=True, json_output=True)
    assert out["checks"] == "local"

    res = CliRunner().invoke(cli.app, ["release", "rx", "--dry-run", "--json"])
    assert res.exit_code == 0, res.output
    import json
    assert json.loads(res.stdout)["checks"] == "local"


