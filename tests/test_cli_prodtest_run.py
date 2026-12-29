"""CLI prodtest run tests (Task 5)."""
from __future__ import annotations

import json

from workagent import cli

from tests.cli_helpers import runner, _invoke


def test_run_refuses_without_release(isolated_config, tmp_path, monkeypatch):
    from workagent import store_sqlite as sq

    db = tmp_path / "state.db"
    sq.ensure_schema(db)
    monkeypatch.setattr(cli.store, "get_prodtest", lambda key: sq.get_prodtest(db, key))
    r = runner.invoke(cli.app, ["prodtest", "run", "IPG-9", "--dry-run", "--json"])
    assert r.exit_code != 0, r.output
    assert "release" in (r.stdout + r.stderr).lower()


def test_run_dry_run_with_release_ok(isolated_config, tmp_path, monkeypatch):
    from workagent import store_sqlite as sq

    db = tmp_path / "state.db"
    sq.ensure_schema(db)
    sq.upsert_prodtest(db, "IPG-9", plan_path="p.yaml", plan_revision=1,
                       release_sha="abc1234", status="pending_prodtest")
    monkeypatch.setattr(cli.store, "get_prodtest", lambda key: sq.get_prodtest(db, key))
    r = runner.invoke(cli.app, ["prodtest", "run", "IPG-9", "--dry-run", "--json"])
    assert r.exit_code == 0, r.output
    out = json.loads(r.stdout)
    assert out["dry_run"] is True
    assert out["release_sha"] == "abc1234"


def test_run_refuses_bad_fix_mode(isolated_config, tmp_path, monkeypatch):
    from workagent import store_sqlite as sq

    db = tmp_path / "state.db"
    sq.ensure_schema(db)
    sq.upsert_prodtest(db, "IPG-9", release_sha="abc1234")
    monkeypatch.setattr(cli.store, "get_prodtest", lambda key: sq.get_prodtest(db, key))
    r = runner.invoke(cli.app, ["prodtest", "run", "IPG-9", "--fix-mode", "auto"])
    assert r.exit_code != 0, r.output
    assert "fix-mode" in (r.stdout + r.stderr).lower()


def test_run_refuses_held_lock(isolated_config, tmp_path, monkeypatch):
    from workagent import store_sqlite as sq

    db = tmp_path / "state.db"
    sq.ensure_schema(db)
    sq.upsert_prodtest(db, "IPG-9", release_sha="abc1234")
    monkeypatch.setattr(cli.store, "get_prodtest", lambda key: sq.get_prodtest(db, key))
    from workagent import prodtest_lock as _lock

    base = tmp_path / "locks"
    base.mkdir()
    monkeypatch.setattr(cli.store, "config_dir", lambda: base)
    with _lock.held_issue_lock(str(base), "IPG-9"):
        r = runner.invoke(cli.app, ["prodtest", "run", "IPG-9", "--json"])
    assert r.exit_code != 0, r.output
    assert "already in progress" in (r.stdout + r.stderr).lower()


def test_run_timeout_kills_harness_and_marks_blocked(isolated_config, tmp_path, monkeypatch):
    """Tiny timeout forces the BLOCKED path: group killed, status persisted."""
    import subprocess
    import time
    from workagent import cli, cli_prodtest
    from workagent import store_sqlite as sq

    db = tmp_path / "state.db"
    sq.ensure_schema(db)
    sq.upsert_prodtest(db, "IPG-9", release_sha="abc1234")
    monkeypatch.setattr(cli.store, "get_prodtest", lambda key: sq.get_prodtest(db, key))
    saved_upsert = sq.upsert_prodtest
    monkeypatch.setattr(cli.store, "upsert_prodtest",
                        lambda key, **kw: saved_upsert(db, key, **kw))
    monkeypatch.setattr(cli.store, "load_links", lambda **k: {})
    monkeypatch.setattr("workagent.worktrees.resolve_any",
                        lambda ref, links: ("jira:IPG-9",
                                            {"issue": "IPG-9", "branch": "feat/x",
                                             "repo": "", "worktree": str(tmp_path),
                                             "issue_url": ""},
                                            {"kind": "issue", "number": "IPG-9"}))

    # Stub the harness layer: a real sleeping child in its own process group
    # (mirrors backend kill semantics: SIGTERM then SIGKILL on overrun).
    import os as _os
    import signal as _signal
    from workagent.errors import HarnessTimeout as _HarnessTimeout

    killed = []

    def _sleepy(*a, **k):
        timeout_s = k.get("timeout_s")
        proc = subprocess.Popen(["sleep", "30"], start_new_session=True)
        try:
            proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            _os.killpg(proc.pid, _signal.SIGTERM)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                _os.killpg(proc.pid, _signal.SIGKILL)
                proc.wait()
            killed.append(proc.pid)
            raise _HarnessTimeout("command timed out: sleep 30")
        return None

    monkeypatch.setattr("workagent.cli_prodtest_checks._run_harness", _sleepy)
    # Checkout/validate/render/comment: keep hermetic, avoid FS/network.
    monkeypatch.setattr("workagent.release_worktree.prepare",
                        lambda repo, dest, sha: tmp_path)
    monkeypatch.setattr("workagent.release_worktree.finish",
                        lambda dest, ok: None)
    monkeypatch.setattr("workagent.prodtest_scripts.run_validate",
                        lambda plan, manifest: {"valid": True})
    monkeypatch.setattr("workagent.prodtest_scripts.render",
                        lambda results_yaml: "# partial\n")
    monkeypatch.setattr("workagent.issue_comments.post_issue_comment",
                        lambda url, body: None)

    monkeypatch.setattr("workagent.cli_prodtest_run._run_timeout_s",
                        lambda plan_file, skip: 1)
    t0 = time.monotonic()
    r = runner.invoke(cli.app, ["prodtest", "run", "IPG-9",
                                "--launch", "--no-tty", "--yes", "--json",
                                "--run-dir", str(tmp_path / "run-out")])
    dt = time.monotonic() - t0
    assert r.exit_code != 0, r.output
    assert "marked BLOCKED" in (r.stdout + r.stderr), r.output
    assert killed, "expected the harness process group to be killed"
    # No orphan survives: the sleep child is reaped.
    assert subprocess.run(["ps", "-p", str(killed[0])],
                          capture_output=True).returncode != 0
    # Status persisted despite the overrun.
    row = sq.get_prodtest(db, "IPG-9")
    assert row and row.get("status") == "blocked", row
    assert row.get("last_run_id"), row
    # Lock released and ephemeral checkout finished after the kill.
    from workagent import prodtest_lock as _lock
    base = cli.store.config_dir()
    assert not _lock.is_locked(str(base), "IPG-9")
    # Fast: tiny-plan default timeout would be ~20 min; stub the budget down.
    assert dt < 60
    # Partial artifact exists and is not empty.
    report = tmp_path / "run-out" / "report.md"
    assert report.exists() and report.stat().st_size > 0

def test_stored_divergence_warns_on_revision_mismatch(tmp_path):
    from workagent import cli_prodtest as _cp
    plan = tmp_path / "plan.yaml"
    plan.write_text("revision: 2\ncases: []\n")
    msg = _cp._plan_stored_divergence({"plan_path": str(plan), "plan_revision": 3}, plan)
    assert msg and "plan_revision" in msg
    assert _cp._plan_stored_divergence({"plan_path": str(plan), "plan_revision": 2}, plan) is None


def test_stored_divergence_normalizes_relative_and_absolute_plan_paths(tmp_path):
    from workagent import cli_prodtest as _cp
    wt = tmp_path / "wt"
    rel_str = ".workagent/prodtest/plans/IPG-992.yaml"
    plan = wt / rel_str
    plan.parent.mkdir(parents=True)
    plan.write_text("revision: 2\ncases: []\n")

    # Relative stored plan_path vs absolute worktree plan_file (with and without explicit roots).
    assert _cp._plan_stored_divergence({"plan_path": rel_str, "plan_revision": 2}, plan) is None
    assert _cp._plan_stored_divergence({"plan_path": rel_str, "plan_revision": 2}, plan, roots=[wt]) is None
    assert _cp._plan_stored_divergence({"plan_path": f"./{rel_str}", "plan_revision": 2}, plan) is None
    # Symmetric: absolute stored vs relative plan_file (with and without explicit roots).
    assert _cp._plan_stored_divergence({"plan_path": str(plan), "plan_revision": 2}, plan.relative_to(wt)) is None
    assert _cp._plan_stored_divergence({"plan_path": str(plan)}, plan.relative_to(wt), roots=[wt]) is None

    # Cross-checkout canonical paths match (e.g. worktree vs ephemeral release checkout).
    ephemeral = tmp_path / "ephemeral" / rel_str
    ephemeral.parent.mkdir(parents=True)
    ephemeral.write_text("revision: 2\ncases: []\n")
    assert _cp._plan_stored_divergence({"plan_path": str(plan), "plan_revision": 2}, ephemeral) is None

    # Revision mismatch is still caught when paths normalize equal.
    rev_msg = _cp._plan_stored_divergence({"plan_path": rel_str, "plan_revision": 3}, plan, roots=[wt])
    assert rev_msg and "plan_revision" in rev_msg

    # Genuinely different filenames or directories still warn.
    other_plan = wt / ".workagent/prodtest/plans/IPG-993.yaml"
    other_plan.write_text("revision: 2\ncases: []\n")
    diff_msg = _cp._plan_stored_divergence({"plan_path": rel_str, "plan_revision": 2}, other_plan, roots=[wt])
    assert diff_msg and "plan_path" in diff_msg

    elsewhere = wt / "other" / "IPG-992.yaml"
    elsewhere.parent.mkdir(parents=True)
    elsewhere.write_text("revision: 2\ncases: []\n")
    elsewhere_msg = _cp._plan_stored_divergence({"plan_path": rel_str}, elsewhere, roots=[wt])
    assert elsewhere_msg and "plan_path" in elsewhere_msg

    # Non-canonical relative path resolves against roots, and rejects mismatches.
    custom = wt / "custom" / "plan.yaml"
    custom.parent.mkdir(parents=True)
    custom.write_text("revision: 1\n")
    assert _cp._plan_stored_divergence({"plan_path": "custom/plan.yaml"}, custom, roots=[wt]) is None
    assert _cp._plan_stored_divergence({"plan_path": "custom/other.yaml"}, custom, roots=[wt]) is not None

    # Prefixed relative paths and known-root nested mismatches are not masked by canonical fallback.
    assert _cp._plan_stored_divergence({"plan_path": f"subdir/{rel_str}"}, plan) is not None
    assert _cp._plan_stored_divergence({"plan_path": f"../other/{rel_str}"}, plan) is not None
    nested = wt / "subdir" / rel_str
    nested.parent.mkdir(parents=True)
    nested.write_text("revision: 2\n")
    assert _cp._plan_stored_divergence({"plan_path": rel_str}, nested, roots=[wt]) is not None
    assert _cp._plan_stored_divergence({"plan_path": str(plan)}, nested, roots=[wt]) is not None


def test_cap_report_truncates_with_note():
    from workagent import cli_prodtest as _cp
    long_text = "x" * (_cp._REPORT_POST_CAP + 100)
    out = _cp._cap_report(long_text)
    assert len(out) < len(long_text)
    assert "truncated" in out
    assert _cp._cap_report("short") == "short"


def test_validate_results_flags_unknown_cases(tmp_path, monkeypatch):
    import yaml
    from workagent import cli_prodtest as _cp
    plan = tmp_path / "plan.yaml"
    plan.write_text(yaml.safe_dump({"cases": [{"id": "C1"}]}))
    results = tmp_path / "results.yaml"
    results.write_text(yaml.safe_dump({"cases": [{"id": "C1"}, {"id": "EVIL"}]}))
    monkeypatch.setattr(_cp, "eprint", lambda *a, **k: None)
    out = _cp._validate_results_for_post(str(results), plan, type("P", (), {
        "render": staticmethod(lambda f: "# report")})())
    assert "EVIL" in out


def _run_all_links(monkeypatch, links, plan_path="p.yaml"):
    from workagent import cli
    monkeypatch.setattr(cli.store, "load_links", lambda **k: links)
    monkeypatch.setattr(cli.store, "get_prodtest", lambda key: {
        "A": {"release_sha": "sha1", "plan_path": plan_path},
        "B": {"release_sha": "", "plan_path": plan_path},
        "C": {"plan_path": plan_path},
        "D": {"release_sha": "sha2", "plan_path": ""},
    }.get(key))


def test_prodtest_eligibility_helper_and_all_flag_rejected(isolated_config, tmp_path, monkeypatch):
    from workagent import cli, cli_prodtest_run
    plan = tmp_path / "p.yaml"
    plan.write_text("plan_version: 1\n")
    (tmp_path / ".workagent" / "prodtest" / "plans").mkdir(parents=True)
    (tmp_path / ".workagent" / "prodtest" / "plans" / "D.yaml").write_text("plan_version: 1\n")
    links = {
        "jira:A": {"worktree": str(tmp_path), "issue": "A"},
        "jira:B": {"worktree": str(tmp_path), "issue": "B"},
        "jira:C": {"worktree": str(tmp_path), "issue": "C"},
        "jira:D": {"worktree": str(tmp_path), "issue": "D"},
    }
    _run_all_links(monkeypatch, links, plan_path=str(plan))

    eligible, skipped = cli_prodtest_run._prodtest_eligibility(links)
    assert [row[0] for row in eligible] == ["jira:A", "jira:D"]
    skipped_by_key = {row["key"]: row["status"] for row in skipped}
    assert skipped_by_key == {
        "jira:B": "skipped:no-release",
        "jira:C": "skipped:no-release",
    }

    r = runner.invoke(cli.app, ["prodtest", "run", "--all", "--dry-run", "--json"])
    assert r.exit_code == 2, r.output


def test_skip_plan_binding_cli_blocks_by_default_and_overrides_with_flag(
    isolated_config, tmp_path, monkeypatch
):
    """Default run blocks on plan/release mismatch; --skip-plan-binding warns, proceeds, and persists metadata."""
    from workagent import cli_prodtest_checks as cpc
    from workagent import store_sqlite as sq

    db = tmp_path / "state.db"
    sq.ensure_schema(db)
    repo = tmp_path / "repo"
    repo.mkdir()
    plan = tmp_path / "IPG-9.yaml"
    plan.write_text("plan_version: 1\nrevision: 1\ncases: []\n", encoding="utf-8")

    sq.upsert_prodtest(db, "IPG-9", plan_path=str(plan), plan_revision=1,
                       release_sha="deadbeef", status="pending_prodtest")
    monkeypatch.setattr(cli.store, "get_prodtest", lambda key: sq.get_prodtest(db, key))
    saved_upsert = sq.upsert_prodtest
    monkeypatch.setattr(cli.store, "upsert_prodtest",
                        lambda key, **kw: saved_upsert(db, key, **kw))
    monkeypatch.setattr(cli.store, "load_links", lambda **k: {})
    monkeypatch.setattr(
        "workagent.worktrees.resolve_any",
        lambda ref, links: (
            "jira:IPG-9",
            {"issue": "IPG-9", "branch": "feat/x", "repo": str(repo),
             "worktree": str(tmp_path), "issue_url": ""},
            {"kind": "issue", "number": "IPG-9"},
        ),
    )
    monkeypatch.setattr("workagent.release_worktree.prepare", lambda r, d, s: tmp_path)
    monkeypatch.setattr("workagent.prodtest_scripts.run_validate", lambda p, m: {"valid": True})
    monkeypatch.setattr("workagent.prodtest_scripts.render", lambda rf: "# pass\n")
    monkeypatch.setattr("workagent.issue_comments.post_issue_comment", lambda u, b: None)
    monkeypatch.setattr(
        "workagent.prodtest_result.parse_result_line",
        lambda text, od, tag: {"overall": "PASS", "run_id": "r-1"},
    )
    monkeypatch.setattr("workagent.cli_prodtest_checks._run_harness", lambda *a, **k: None)

    for reason in ("blocked:plan-changed-since-release", "blocked:plan-unverifiable-at-release"):
        monkeypatch.setattr(cpc, "_plan_release_binding", lambda *a, _r=reason, **k: _r)

        # Without --skip-plan-binding -> blocks with exit code 1.
        r_block = runner.invoke(cli.app, [
            "prodtest", "run", "IPG-9", "--launch", "--no-tty", "--yes",
            "--run-dir", str(tmp_path / f"run-block-{reason.split(':')[1]}"),
        ])
        assert r_block.exit_code == 1, r_block.output
        assert reason in (r_block.stdout + r_block.stderr), r_block.output

        # With --skip-plan-binding -> warns loudly on stderr, proceeds, persists override.
        r_ok = runner.invoke(cli.app, [
            "prodtest", "run", "IPG-9", "--skip-plan-binding",
            "--launch", "--no-tty", "--yes",
            "--run-dir", str(tmp_path / f"run-ok-{reason.split(':')[1]}"),
        ])
        assert r_ok.exit_code == 0, r_ok.output
        combined = r_ok.stdout + r_ok.stderr
        assert "WARNING:" in combined, combined
        assert reason in combined, combined
        assert "--skip-plan-binding" in combined, combined

        row = sq.get_prodtest(db, "IPG-9")
        assert row and row.get("status") == "passed", row
        rr = json.loads(row["run_results"])
        assert rr.get("plan_binding_skipped") is True, rr
        assert reason in str(rr.get("plan_binding_warning") or ""), rr

    # Dry-run JSON exposes skip_plan_binding.
    r_dry = runner.invoke(cli.app, [
        "prodtest", "run", "IPG-9", "--skip-plan-binding", "--dry-run", "--json",
    ])
    assert r_dry.exit_code == 0, r_dry.output
    assert json.loads(r_dry.stdout)["skip_plan_binding"] is True


def test_enforce_plan_release_binding_warn_mode_matches_stderr_and_return(tmp_path, monkeypatch, capsys):
    """Under manifest plan_binding: warn + --skip-plan-binding, stderr and returned warning match."""
    from workagent import cli_prodtest_checks as cpc

    repo = tmp_path / "repo"
    (repo / ".workagent").mkdir(parents=True)
    (repo / ".workagent" / "prodtest.yaml").write_text(
        "fix_policy:\n  plan_binding: warn\n", encoding="utf-8",
    )
    monkeypatch.setattr(cpc, "_plan_release_binding", lambda *a, **k: "blocked:plan-changed-since-release")

    warn = cpc._enforce_plan_release_binding(
        "IPG-9", item=None, plan_file=None, release_sha="deadbeef",
        repo=str(repo), checkout=repo, skip_plan_binding=True,
    )
    err = capsys.readouterr().err
    assert warn is not None
    assert "--skip-plan-binding override active" in warn
    assert warn in err


def test_prodtest_run_validated_enables_orchestrator_mode(tmp_path, monkeypatch):
    """_run_validated marks prodtest run sessions as orchestrator agents by default."""
    from workagent import cli_prodtest_checks as cpc

    captured: dict = {}

    def fake_run_harness(harness_name, prompt, worktree, fallback_dir, no_tty, launch, result, json_output, **kwargs):
        captured["prompt"] = prompt
        captured["result"] = dict(result)
        return result

    monkeypatch.setattr(cpc, "_run_harness", fake_run_harness)

    cpc._run_validated(
        "IPG-9",
        {"issue": "IPG-9", "worktree": str(tmp_path), "branch": "feat/x", "repo": str(tmp_path)},
        None,
        "abc1234",
        "https://jira.example.com/browse/IPG-9",
        "issue",
        False,
        tmp_path / "out",
        60,
        False,
        False,
        False,
        True,
        "omp",
        None,
        None,
        None,
        str(tmp_path),
        tmp_path,
    )

    assert captured["result"]["propagate_parent_run_id"] is True
    assert captured["result"]["session_metadata"]["orchestrator_agent"] is True
