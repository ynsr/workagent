"""CLI flow tests (Task 2 TDD)."""


def test_template_clone_copies_steps_with_lineage(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401  (register commands)
    import workagent.cli_flow as cli_mod
    src = {"label": "base", "name": "Base", "steps": [{"kind": "sync", "config": {}}],
           "pre_execution": "", "post_execution": ""}
    monkeypatch.setattr("workagent.store.get_template", lambda label: src if label == "base" else None)
    created = {}
    def fake_create(**fields):
        created.update(fields)
        return {"id": 2, "label": fields.get("label") or "base_copy", "name": fields["name"]}
    monkeypatch.setattr("workagent.store.create_template", fake_create)
    runner = CliRunner()
    result = runner.invoke(cli_mod.app, ["flow", "template", "clone", "base", "--name", "Base Copy"])
    assert result.exit_code == 0, result.output
    assert created["parent_labels"] == ["base"]

def test_template_compose_preserves_both_starts(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401  (register commands)
    import workagent.cli_flow as cli_mod
    rows = {
        "a": {"label": "a", "name": "A", "steps": [{"kind": "start"}, {"kind": "sync"}]},
        "b": {"label": "b", "name": "B", "steps": [{"kind": "start"}, {"kind": "cleanup"}]},
    }
    monkeypatch.setattr("workagent.store.get_template", lambda label: rows.get(label))
    created = {}
    def fake_create(**fields):
        created.update(fields)
        return {"id": 3, "label": fields.get("label") or "composed", "name": fields["name"]}
    monkeypatch.setattr("workagent.store.create_template", fake_create)
    runner = CliRunner()
    result = runner.invoke(cli_mod.app, ["flow", "template", "compose", "composed", "--from", "a,b"])
    assert result.exit_code == 0, result.output
    assert created["parent_labels"] == ["a", "b"]
    assert [s["kind"] for s in created["steps"]] == ["start", "sync", "start", "cleanup"]

def test_flow_run_steps_override_persisted(tmp_path, monkeypatch, isolated_config):
    """--steps replaces the template chain; the run stores effective_steps."""
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401  (register commands)
    import workagent.cli_flow as cli_mod
    import json as _json
    tpl = {"label": "t", "name": "T", "steps": [{"kind": "sync", "config": {}}],
           "pre_execution": "", "post_execution": ""}
    monkeypatch.setattr("workagent.store.get_template", lambda label: tpl)
    monkeypatch.setattr("workagent.store.get_action", lambda label: None)
    saved = {}
    def fake_create(**fields):
        saved.update(fields)
        return {"id": 1, "template_label": "t", "worktree_ref": "k",
                "repo_snapshot": {"repo": "r"}, "status": "pending",
                "current_step": 0, "step_results": []}
    monkeypatch.setattr("workagent.store.create_flow", fake_create)
    monkeypatch.setattr("workagent.store.update_flow",
                        lambda fid, **fields: {**saved, **fields})
    monkeypatch.setattr("workagent.store.get_flow", lambda *a, **k: None)
    monkeypatch.setattr("workagent.store.load_links", lambda **k: {})
    monkeypatch.setattr("workagent.store.load_repos", lambda: {})
    monkeypatch.setattr(cli_mod, "_resolve_ref",
                        lambda ref: ("k", {"repo": "", "worktree": "/tmp/wt",
                                           "branch": "b"}, None))
    monkeypatch.setattr(cli_mod, "_run_sync_step",
                        lambda *a, **k: (_ for _ in ()).throw(
                            cli_mod.HarnessError("stop after persist", 1)))
    runner = CliRunner()
    result = runner.invoke(cli_mod.app,
        ["flow", "run", "t", "k", "--steps", '[{"kind": "sync"}, {"kind": "cleanup"}]'])
    assert result.exit_code == 1  # halted at sync — after effective_steps persisted
    eff = saved["effective_steps"]
    eff = _json.loads(eff) if isinstance(eff, str) else eff
    assert [s["kind"] for s in eff] == ["sync", "cleanup"]

def test_run_dry_run_prints_chain(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401  (register commands)
    import workagent.cli_flow as cli_mod
    import json as _json
    tpl = {"label": "e2e", "name": "End to End",
           "steps": [{"kind": "start"}, {"kind": "cleanup"}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "e2e", "jira:X-1", "--dry-run", "--json"])
    assert res.exit_code == 0, res.output
    body = _json.loads(res.stdout)
    assert [s["kind"] for s in body["chain"]] == ["start", "cleanup"]


def test_run_unknown_action_label_fails_fast(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401  (register commands)
    import workagent.cli_flow as cli_mod
    tpl = {"label": "bad", "name": "Bad",
           "steps": [{"kind": "start"}, {"kind": "action", "action_label": "gone"},
                     {"kind": "cleanup"}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.get_action", lambda l: None)
    created = []
    monkeypatch.setattr("workagent.store.create_flow",
                        lambda **f: created.append(f) or {"id": 1, **f})
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "bad", "jira:X-1"])
    assert res.exit_code == 2
    assert created == []


def test_run_resume_cursor_skips_green_steps(tmp_path, monkeypatch):
    """Seed a failed flow at current_step=1; step 0 must not re-execute."""
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401  (register commands)
    import workagent.cli_flow as cli_mod
    tpl = {"label": "e2e", "name": "End to End",
           "steps": [{"kind": "start"}, {"kind": "cleanup"}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    existing = {"id": 7, "template_label": "e2e", "worktree_ref": "wt-1",
                "repo_snapshot": {"repo": "r", "default_branch": "main",
                                  "release_branch": ""},
                "status": "failed", "current_step": 1,
                "step_results": [{"kind": "start", "status": "ok", "detail": ""}]}
    monkeypatch.setattr("workagent.store.get_flow", lambda fid, **k: existing)
    updated = {}

    def _update(fid, **fields):
        updated.update(fields)
        return {**existing, **updated}

    monkeypatch.setattr("workagent.store.update_flow", _update)
    monkeypatch.setattr("workagent.store.get_flow",
                        lambda fid, **k: {**existing, **updated})
    ran = []
    monkeypatch.setattr(cli_mod, "_run_start_step",
                        lambda *a, **k: ran.append("start") or {"key": "wt-1", "preview": False})
    monkeypatch.setattr(cli_mod, "_run_cleanup_step",
                        lambda *a, **k: ran.append("cleanup") or {"status": "cleaned"})
    monkeypatch.setattr(cli_mod, "_resolve_ref",
                        lambda *a, **k: ("wt-1", {"worktree": "/tmp/wt",
                                              "repo": "r", "branch": "b",
                                              "active": 1}, None))
    runner = CliRunner()
    res = runner.invoke(cli_mod.app,
                        ["flow", "run", "--resume", "7", "--from-step", "1", "--json"])
    assert res.exit_code == 0, res.output
    assert ran == ["cleanup"]


def test_run_executes_late_and_repeated_start_steps(tmp_path, monkeypatch,
                                                    isolated_config):
    """Issue #109: a start step may come later than step 1 and repeat."""
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401  (register commands)
    import workagent.cli_flow as cli_mod
    tpl = {"label": "dual", "name": "Dual",
           "steps": [{"kind": "sync"}, {"kind": "start"},
                     {"kind": "start", "config": {"plan": True}}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.list_flows", lambda **k: [])
    monkeypatch.setattr("workagent.store.create_flow",
                        lambda **f: {"id": 11, "template_label": "dual",
                                     "worktree_ref": "wt-1", "repo_snapshot": {},
                                     "status": "pending", "current_step": 0,
                                     "step_results": []})
    monkeypatch.setattr("workagent.store.update_flow",
                        lambda fid, **f: {"id": fid, **f})
    ran = []
    monkeypatch.setattr(cli_mod, "_run_sync_step",
                        lambda *a, **k: ran.append(("sync", {})) or {"status": "synced"})
    monkeypatch.setattr(cli_mod, "_run_start_step",
                        lambda ref, key, config, *a, **k:
                        ran.append(("start", config)) or {"key": key, "preview": False})
    monkeypatch.setattr(cli_mod, "_resolve_ref",
                        lambda *a, **k: ("wt-1", {"worktree": "/tmp/wt", "repo": "r"}, None))
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "dual", "wt-1", "--json"])
    assert res.exit_code == 0, res.output
    assert [kind for kind, _ in ran] == ["sync", "start", "start"]
    assert ran[2][1] == {"plan": True}


def test_run_rejects_cleanup_override(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401  (register commands)
    import workagent.cli_flow as cli_mod
    tpl = {"label": "e2e", "name": "End to End",
           "steps": [{"kind": "start"}, {"kind": "cleanup"}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.get_action", lambda l: {"label": l})
    monkeypatch.setattr("workagent.store.list_flows", lambda **k: [])
    created = []
    monkeypatch.setattr("workagent.store.create_flow",
                        lambda **f: created.append(f) or {"id": 1, **f})
    runner = CliRunner()
    res = runner.invoke(cli_mod.app,
                        ["flow", "run", "e2e", "jira:X-1",
                         "--steps", '[{"kind": "start"}, {"kind": "cleanup", "config": {"hard_delete": true}}]'])
    assert res.exit_code == 2, res.output
    assert created == []


def test_run_paused_on_preview(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401  (register commands)
    import workagent.cli_flow as cli_mod
    tpl = {"label": "solo", "name": "Solo",
           "steps": [{"kind": "start", "config": {"preview": True}}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.get_action", lambda l: {"label": l})
    monkeypatch.setattr("workagent.store.list_flows", lambda **k: [])
    monkeypatch.setattr("workagent.store.create_flow",
                        lambda **f: {"id": 3, "template_label": "solo",
                                     "worktree_ref": "", "repo_snapshot": {},
                                     "status": "pending", "current_step": 0,
                                     "step_results": []})
    states = {}
    monkeypatch.setattr("workagent.store.update_flow",
                        lambda fid, **f: states.update(f) or {"id": fid, **f})
    monkeypatch.setattr(cli_mod, "_run_start_step",
                        lambda *a, **k: {"key": "wt-9", "preview": True,
                                     "command": "omp run ..."})
    monkeypatch.setattr(cli_mod, "_resolve_ref",
                        lambda *a, **k: ("", {}, {"kind": "issue"}))
    runner = CliRunner()
    res = runner.invoke(cli_mod.app,
                        ["flow", "run", "solo", "jira:X-1"])
    assert res.exit_code == 0, res.output
    assert states.get("status") == "paused"


def test_paused_step_run_finishes_not_failed(tmp_path, monkeypatch, isolated_config):
    """A resumable pause keeps the step's run row finished (exit 2), not failed."""
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401  (register commands)
    import workagent.cli_flow as cli_mod
    from workagent import store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    tpl = {"label": "p", "name": "P",
           "steps": [{"kind": "start", "config": {"preview": True}}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.get_action", lambda l: {"label": l})
    monkeypatch.setattr("workagent.store.list_flows", lambda **k: [])
    monkeypatch.setattr(cli_mod, "_run_start_step",
                        lambda *a, **k: {"key": "wt-9", "preview": True,
                                         "command": "omp run ..."})
    monkeypatch.setattr(cli_mod, "_resolve_ref",
                        lambda *a, **k: ("", {}, {"kind": "issue"}))
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "p", "jira:X-1"])
    assert res.exit_code == 0, res.output
    rows = sq.list_runs(db, limit=100, include_deleted_worktrees=True)
    # 2-level model (#413): no synthetic command='flow' wrapper; only the step run exists.
    assert [r for r in rows if r["command"] == "flow"] == []
    steps = [r for r in rows if r["flow_id"] is not None]
    assert len(steps) == 1
    assert steps[0]["exit_code"] == 2
    assert steps[0]["state"] == "finished"


def test_run_prints_step_banner_separators(tmp_path, monkeypatch):
    """Each step prints a ### banner with ##### separators (cmd vs output)."""
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401  (register commands)
    import workagent.cli_flow as cli_mod
    tpl = {"label": "b", "name": "B",
           "steps": [{"kind": "sync", "config": {}}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.get_action", lambda l: {"label": l})
    monkeypatch.setattr("workagent.store.list_flows", lambda **k: [])
    monkeypatch.setattr("workagent.store.create_flow",
                        lambda **f: {"id": 9, "template_label": "b",
                                     "worktree_ref": "k", "repo_snapshot": {},
                                     "status": "pending", "current_step": 0,
                                     "step_results": []})
    monkeypatch.setattr("workagent.store.update_flow",
                        lambda fid, **f: {"id": fid, **f})
    monkeypatch.setattr("workagent.store.get_flow", lambda *a, **k: None)
    monkeypatch.setattr("workagent.store.load_links", lambda **k: {})
    monkeypatch.setattr(cli_mod, "_resolve_ref",
                        lambda ref: ("k", {"repo": "", "worktree": "/tmp/wt",
                                           "branch": "b"}, None))
    monkeypatch.setattr(cli_mod, "_run_sync_step",
                        lambda *a, **k: {"status": "ok"})
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "b", "k"])
    assert res.exit_code == 0, res.output
    assert "### step 0 (sync)" in res.output
    assert res.output.count("#" * 72) >= 2


def test_run_creates_child_row_per_step(tmp_path, monkeypatch, isolated_config):
    """Each step creates a child run row at start (NULL-exit → final exit)."""
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401  (register commands)
    import workagent.cli_flow as cli_mod
    from workagent import store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    tpl = {"label": "c", "name": "C",
           "steps": [{"kind": "sync", "config": {}}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.get_action", lambda l: {"label": l})
    monkeypatch.setattr("workagent.store.list_flows", lambda **k: [])
    monkeypatch.setattr("workagent.store.load_links", lambda **k: {})
    monkeypatch.setattr("workagent.store.load_repos", lambda: {})
    monkeypatch.setattr(cli_mod, "_resolve_ref",
                        lambda ref: ("k", {}, None))
    monkeypatch.setattr(cli_mod, "_run_sync_step",
                        lambda *a, **k: {"status": "ok"})
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "c", "jira:X-9"])
    assert res.exit_code == 0, res.output
    rows = sq.list_runs(db, limit=100, include_deleted_worktrees=True)
    assert len(rows) == 1
    assert rows[0]["exit_code"] == 0
    assert rows[0]["flow_id"] is not None




def test_seam_start_calls_runner_headless_skips_preview(monkeypatch):
    import workagent.cli_flow as m
    import workagent.cli_start as s
    calls = []
    monkeypatch.setattr(s.start, "__wrapped__",
                        lambda *a, **k: calls.append((a, k)) or None)
    monkeypatch.setattr(m, "_resolve_ref", lambda ref: (ref, {}, None))
    out = m._run_start_step("jira:X-1", "wt-1", {"launch": True}, False)
    assert calls and calls[0][0][0] == "jira:X-1"
    assert calls[0][1].get("launch") is True and calls[0][1].get("no_tty") is True
    assert "preview" not in out and out["status"] == "started"
    before = len(calls)
    out = m._run_start_step("jira:X-1", "wt-1", {"launch": False}, False)
    assert out["preview"] is True and out["command"]
    assert len(calls) == before


def test_seam_start_forwards_plan_flag(monkeypatch):
    """Issue #88: flow start step config `plan: true` reaches start --plan."""
    import workagent.cli_flow as m
    import workagent.cli_start as s
    calls = []
    monkeypatch.setattr(s.start, "__wrapped__",
                        lambda *a, **k: calls.append((a, k)) or None)
    monkeypatch.setattr(m, "_resolve_ref", lambda ref: (ref, {}, None))
    m._run_start_step("jira:X-1", "wt-1", {"launch": True, "plan": True}, False)
    assert calls and calls[0][1].get("plan") is True



def test_seam_start_runs_worktree_key_through_recorded_issue(tmp_path, monkeypatch):
    """Issue #109: a late start gets the link key; start must still run.

    Flows launched from the FlowsMenu pass the worktree key as the ref, so
    `run_start_step` has to hand `start` the link's recorded issue instead
    of feeding the key to `refs.parse_ref` (which rejects it, exit 2).
    """
    import pytest
    import workagent.cli_flow as m
    import workagent.cli_start as s
    from workagent.errors import HarnessError
    wt = tmp_path / "wt"
    wt.mkdir()
    links = {"jira:IPG-1052@proj": {"issue": "jira:IPG-1052",
                                    "worktree": str(wt),
                                    "branch": "feat/IPG-1052",
                                    "repo": str(tmp_path)}}
    monkeypatch.setattr("workagent.store.load_links", lambda **k: links)
    launched = {}
    monkeypatch.setattr(s, "_launch_in_worktree",
                        lambda key, *a, **k: launched.update(key=key))
    monkeypatch.setattr("workagent.issue_status.set_issue_status",
                        lambda *a, **k: None)
    out = m._run_start_step("jira:IPG-1052@proj", "jira:IPG-1052@proj",
                            {"launch": True}, False)
    assert launched.get("key") == "jira:IPG-1052@proj"
    assert out["key"] == "jira:IPG-1052@proj"
    links["branch:feat/x"] = {"worktree": str(wt), "branch": "feat/x",
                              "repo": str(tmp_path)}
    with pytest.raises(HarnessError) as ei:
        m._run_start_step("branch:feat/x", "branch:feat/x",
                          {"launch": True}, False)
    assert ei.value.exit_code == 2
    assert "records no issue" in str(ei.value)

def test_seam_review_calls_runner_headless_skips_preview(monkeypatch):
    import workagent.cli_flow as m
    import workagent.cli_review as r
    calls = []
    monkeypatch.setattr(r.review, "__wrapped__",
                        lambda *a, **k: calls.append((a, k)) or None)
    out = m._run_review_step("wt-1", {"launch": True}, False, False)
    assert calls and calls[0][1].get("fix_comments") is False
    assert calls[0][1].get("launch") is True and calls[0][1].get("no_tty") is True
    assert "preview" not in out and out["status"] == "reviewed"
    before = len(calls)
    out = m._run_review_step("wt-1", {"launch": True}, True, False)
    assert calls and calls[-1][1].get("fix_comments") is True
    out = m._run_review_step("wt-1", {"terminal": True}, False, False)
    assert out["preview"] is True and out["command"]
    assert len(calls) == before + 1


def test_seam_sync_calls_runner_headless_skips_preview(monkeypatch):
    import workagent.cli_flow as m
    import workagent.cli_sync as s
    calls = []
    monkeypatch.setattr(s.sync_cmd, "__wrapped__",
                        lambda *a, **k: calls.append((a, k)) or None)
    out = m._run_sync_step("wt-1", {"merge": True}, False)
    assert calls and calls[0][0][0] == "wt-1"
    assert calls[0][1].get("merge") is True
    assert "preview" not in out and out["status"] == "synced"
    before = len(calls)
    out = m._run_sync_step("wt-1", {"dry_run": True}, False)
    assert out["preview"] is True and out["command"]
    assert len(calls) == before


def test_seam_sync_forwards_rebase_and_rejects_merge_with_rebase(monkeypatch, capsys):
    import pytest
    import typer
    import workagent.cli_flow as m
    import workagent.cli_sync as s

    calls = []
    monkeypatch.setattr(s.sync_cmd, "__wrapped__",
                        lambda *a, **k: calls.append((a, k)) or None)
    out = m._run_sync_step("wt-1", {"rebase": True}, False)
    assert calls and calls[0][0][0] == "wt-1"
    assert calls[0][1].get("rebase") is True
    assert "preview" not in out and out["status"] == "synced"

    preview = m._run_sync_step("wt-1", {"rebase": True, "dry_run": True}, False)
    assert preview["preview"] is True
    assert "--rebase" in preview["command"]

    monkeypatch.undo()
    with pytest.raises(typer.Exit) as exc_info:
        m._run_sync_step("wt-1", {"merge": True, "rebase": True}, False)
    assert exc_info.value.exit_code == 2
    assert "cannot combine --rebase and --merge" in capsys.readouterr().err


def test_seam_action_calls_runner_headless_skips_preview(monkeypatch):
    import workagent.cli_flow as m
    import workagent.cli_action as a
    import workagent.store as st
    monkeypatch.setattr(st, "get_action", lambda label: {"label": label})
    calls = []
    monkeypatch.setattr(a.action_run, "__wrapped__",
                        lambda *a_, **k: calls.append((a_, k)) or None)
    out = m._run_action_step("wt-1", "gen", {"launch": True}, False)
    assert calls and calls[0][0][:2] == ("gen", "wt-1")
    assert "preview" not in out and out["status"] == "acted"
    before = len(calls)
    out = m._run_action_step("wt-1", "gen", {"launch": False}, False)
    assert out["preview"] is True and len(calls) == before


def test_seam_cleanup_calls_cleanup_one(monkeypatch):
    import workagent.cli_flow as m
    import workagent.cli_cleanup as c
    import workagent.store as st
    calls = []
    monkeypatch.setattr(st, "load_links",
                        lambda *a, **k: {"wt-1": {"worktree": "/tmp/wt",
                                                 "repo": "r", "branch": "b"}})
    monkeypatch.setattr(c, "_cleanup_one",
                        lambda *a, **k: calls.append((a, k)) or {"status": "x"})
    out = m._run_cleanup_step("wt-1", {}, False)
    assert calls and calls[0][0][0] == "wt-1"
    assert calls[0][1].get("hard_delete") is False
    assert "preview" not in out and out["status"] == "cleaned"


def test_seam_release_calls_run_release_skips_preview(monkeypatch):
    import workagent.cli_flow as m
    import workagent.cli_release as r
    import workagent.release_lock as lk
    import workagent.release_util as ut
    monkeypatch.setattr(ut, "worktree_base", lambda: "/tmp/wtbase")
    monkeypatch.setattr(lk, "lock_path", lambda base, repo: f"{base}/{repo}")
    monkeypatch.setattr(lk, "locked", lambda lock: False)
    calls = []
    monkeypatch.setattr(r, "run_release",
                        lambda *a, **k: calls.append((a, k)) or {"merged": True})
    out = m._run_release_step({"repo": "myrepo"}, {}, False)
    assert calls and calls[0][0][0] == "myrepo"
    assert "preview" not in out and out["status"]
    before = len(calls)
    out = m._run_release_step({"repo": "myrepo"}, {"preview": True}, False)
    assert out["preview"] is True and len(calls) == before


def test_action_step_skip_exception_maps_to_skipped(monkeypatch):
    import workagent.cli_action as a
    import workagent.cli_flow as m
    import workagent.store as st
    from workagent.release_gates import SkippedGate
    monkeypatch.setattr(st, "get_action", lambda label: {"label": label})
    def _raise(*a_, **k):
        raise SkippedGate("nothing-ahead")
    monkeypatch.setattr(a.action_run, "__wrapped__", _raise)
    out = m._run_action_step("wt-1", "myact", {"launch": True}, False)
    assert out == {"key": "wt-1", "label": "myact",
                   "status": "skipped", "detail": "nothing-ahead"}


def test_action_step_skipped_dict_maps_to_skipped(monkeypatch):
    import workagent.cli_action as a
    import workagent.cli_flow as m
    import workagent.store as st
    monkeypatch.setattr(st, "get_action", lambda label: {"label": label})
    monkeypatch.setattr(a.action_run, "__wrapped__",
                        lambda *a_, **k: {"label": "myact", "key": "wt-1",
                                          "skipped": "on-base"})
    out = m._run_action_step("wt-1", "myact", {"launch": True}, False)
    assert out == {"key": "wt-1", "label": "myact",
                   "status": "skipped", "detail": "on-base"}


def test_run_action_skip_records_skipped_and_continues(monkeypatch):
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401  (register commands)
    import workagent.cli_flow as cli_mod
    import json as _json
    tpl = {"label": "skipflow", "name": "Skip Flow",
           "steps": [{"kind": "start"},
                     {"kind": "action", "action_label": "myact"},
                     {"kind": "cleanup"}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.get_action", lambda l: {"label": l})
    monkeypatch.setattr("workagent.store.list_flows", lambda **k: [])
    monkeypatch.setattr("workagent.store.create_flow",
                        lambda **f: {"id": 9, "template_label": "skipflow",
                                     "worktree_ref": "wt-1",
                                     "repo_snapshot": {"repo": "r", "launch_ref": "wt-1",
                                                       "default_branch": "main",
                                                       "release_branch": ""},
                                     "status": "pending", "current_step": 0,
                                     "step_results": []})
    updates = []
    def _update(fid, **fields):
        updates.append({"id": fid, **fields})
        return updates[-1]
    monkeypatch.setattr("workagent.store.update_flow", _update)
    monkeypatch.setattr(cli_mod, "_resolve_ref",
                        lambda ref: ("wt-1", {"worktree": "/tmp/wt", "repo": "r",
                                             "branch": "b", "active": 1}, None))
    monkeypatch.setattr(cli_mod, "_run_start_step",
                        lambda *a, **k: {"key": "wt-1", "status": "started"})
    monkeypatch.setattr(cli_mod, "_run_action_step",
                        lambda *a, **k: {"key": "wt-1", "label": "myact",
                                         "status": "skipped",
                                         "detail": "nothing-ahead"})
    ran = []
    monkeypatch.setattr(cli_mod, "_run_cleanup_step",
                        lambda *a, **k: ran.append("cleanup") or {"key": "wt-1",
                                                                  "status": "cleaned"})
    monkeypatch.setattr(cli_mod, "_tag_flow_run", lambda *a, **k: None)
    runner = CliRunner()
    res = runner.invoke(cli_mod.app,
                        ["flow", "run", "skipflow", "wt-1", "--json"])
    assert res.exit_code == 0, res.output
    assert ran == ["cleanup"]
    done = [u for u in updates if u.get("status") == "done"][-1]
    assert done["step_results"] == [
        {"kind": "start", "status": "ok", "detail": "started"},
        {"kind": "action", "status": "skipped", "detail": "nothing-ahead"},
        {"kind": "cleanup", "status": "ok", "detail": "cleaned"}]
    assert _json.loads(res.stdout) == {"flow": 9, "status": "done", "steps": 3}


def test_template_update_new_label_passed_through(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401  (register commands)
    import workagent.cli_flow as cli_mod
    import json as _json
    seen = {}

    def _update(label, **fields):
        seen.update({"label": label, **fields})
        return {"id": 1, "label": fields.get("new_label", label),
                "name": "Pipe"}

    monkeypatch.setattr("workagent.store.update_template", _update)
    runner = CliRunner()
    res = runner.invoke(cli_mod.app,
                        ["flow", "template", "update", "pipe",
                         "--new-label", "pipe_v2", "--json"])
    assert res.exit_code == 0, res.output
    assert seen == {"label": "pipe", "new_label": "pipe_v2"}
    assert _json.loads(res.stdout)["updated"] == "pipe_v2"


def test_terminal_action_step_spawns_and_pauses(monkeypatch):
    """run_mode: terminal routes through spawn_in_terminal, then pauses."""
    import workagent.cli  # noqa: F401  (register commands)
    import workagent.cli_flow as cli_mod
    monkeypatch.setattr("workagent.store.get_action",
                        lambda label: {"label": label})
    monkeypatch.setattr("workagent.store.load_links",
                        lambda *a, **k: {"wt-1": {"worktree": "/tmp/wt"}})
    spawned = {}
    monkeypatch.setattr("workagent.cli_harness.spawn_in_terminal",
                        lambda cmd, cwd="": spawned.update(cmd=cmd, cwd=cwd) or 4242)
    out = cli_mod._run_action_step(
        "wt-1", "myact", {"terminal": True}, False)
    assert out["preview"] is True
    assert out["terminal_pid"] == 4242
    assert spawned["cmd"].startswith("source ") and spawned["cmd"].endswith("workagent action run myact wt-1 --terminal")
    assert spawned["cwd"] == "/tmp/wt"


def test_terminal_spawn_failure_degrades_to_manual_pause(monkeypatch):
    """No emulator/display: pause carries the command + the spawn error."""
    import workagent.cli  # noqa: F401  (register commands)
    import workagent.cli_flow as cli_mod
    monkeypatch.setattr("workagent.store.get_action",
                        lambda label: {"label": label})
    monkeypatch.setattr("workagent.store.load_links", lambda *a, **k: {})

    def _boom(cmd, cwd=""):
        raise RuntimeError("no terminal emulator found")

    monkeypatch.setattr("workagent.cli_harness.spawn_in_terminal", _boom)
    out = cli_mod._run_action_step(
        "wt-1", "myact", {"terminal": True}, False)
    assert out["preview"] is True
    assert "terminal_pid" not in out
    assert "no terminal emulator" in str(out.get("terminal_error", ""))


def test_resume_from_step_preserves_prior_and_clears_after(monkeypatch):
    """--resume <id> --from-step N preserves results < N and starts at N."""
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401  (register commands)
    import workagent.cli_flow as cli_mod
    import json as _json
    tpl = {"label": "pipe", "name": "Pipe",
           "steps": [{"kind": "start"}, {"kind": "sync"}, {"kind": "cleanup"}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    existing = {"id": 11, "template_label": "pipe", "worktree_ref": "wt-1",
                "repo_snapshot": {"repo": "r", "default_branch": "main",
                                  "release_branch": ""},
                "status": "paused", "current_step": 1,
                "step_results": [
                    {"kind": "start", "status": "ok", "detail": "started"},
                    {"kind": "sync", "status": "paused", "detail": "paused"},
                    {"kind": "cleanup", "status": "ok", "detail": "old"},
                ]}
    updates = []

    def _update(fid, **fields):
        updates.append({"fid": fid, **fields})
        return {**existing, **updates[-1]}

    monkeypatch.setattr("workagent.store.update_flow", _update)
    monkeypatch.setattr("workagent.store.get_flow",
                        lambda fid, **k: {**existing, **(updates[-1] if updates else {})})
    ran = []
    monkeypatch.setattr(cli_mod, "_run_start_step",
                        lambda *a, **k: ran.append("start") or {"status": "x"})
    monkeypatch.setattr(cli_mod, "_run_review_step",
                        lambda *a, **k: ran.append("review") or {"status": "ok"})
    monkeypatch.setattr(cli_mod, "_run_cleanup_step",
                        lambda *a, **k: ran.append("cleanup") or {"status": "cleaned"})
    monkeypatch.setattr(cli_mod, "_resolve_ref",
                        lambda ref: ("wt-1", {"worktree": "/tmp/wt", "repo": "r",
                                             "branch": "b", "active": 1}, None))
    monkeypatch.setattr(cli_mod, "_tag_flow_run", lambda *a, **k: None)
    runner = CliRunner()
    res = runner.invoke(cli_mod.app,
                        ["flow", "run", "--resume", "11", "--from-step", "2", "--json"])
    assert res.exit_code == 0, res.output
    assert ran == ["cleanup"]
    done = [u for u in updates if u.get("status") == "done"][-1]
    kinds = [(r["kind"], r["status"]) for r in done["step_results"]]
    assert kinds == [("start", "ok"), ("sync", "skipped"), ("cleanup", "ok")]
    assert _json.loads(res.stdout) == {"flow": 11, "status": "done", "steps": 3}


def test_resume_done_flow_starts_from_step_zero(monkeypatch):
    """--resume on a completed (done) flow with no failed/paused step starts at 0."""
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401
    import workagent.cli_flow as cli_mod
    import json as _json
    tpl = {"label": "pipe", "name": "Pipe",
           "steps": [{"kind": "sync"}, {"kind": "review"}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    existing = {"id": 12, "template_label": "pipe", "worktree_ref": "wt-1",
                "repo_snapshot": {"repo": "r"},
                "status": "done", "current_step": 2,
                "step_results": [
                    {"kind": "sync", "status": "ok", "detail": ""},
                    {"kind": "review", "status": "ok", "detail": ""},
                ]}
    monkeypatch.setattr("workagent.store.update_flow",
                        lambda fid, **f: {**existing, **f})
    monkeypatch.setattr("workagent.store.get_flow",
                        lambda fid, **k: existing)
    monkeypatch.setattr(cli_mod, "_resolve_ref",
                        lambda ref: ("wt-1", {"worktree": "/tmp/wt", "repo": "r",
                                             "branch": "b", "active": 1}, None))
    ran = []
    monkeypatch.setattr(cli_mod, "_run_sync_step",
                        lambda *a, **k: ran.append("sync") or {"status": "ok"})
    monkeypatch.setattr(cli_mod, "_run_review_step",
                        lambda *a, **k: ran.append("review") or {"status": "ok"})
    monkeypatch.setattr(cli_mod, "_tag_flow_run", lambda *a, **k: None)
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "--resume", "12", "--json"])
    assert res.exit_code == 0, res.output
    assert ran == ["sync", "review"]
    assert _json.loads(res.stdout) == {"flow": 12, "status": "done", "steps": 2}


def test_from_step_requires_resume(monkeypatch):
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401
    import workagent.cli_flow as cli_mod
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "pipe", "wt-1", "--from-step", "1"])
    assert res.exit_code == 2
    assert "--from-step requires --resume" in res.output


def test_from_step_rejects_out_of_range(monkeypatch):
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401
    import workagent.cli_flow as cli_mod
    tpl = {"label": "pipe", "name": "Pipe",
           "steps": [{"kind": "start"}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    existing = {"id": 13, "template_label": "pipe", "worktree_ref": "wt-1",
                "repo_snapshot": {}, "status": "paused", "current_step": 0,
                "step_results": []}
    monkeypatch.setattr("workagent.store.get_flow", lambda fid, **k: existing)
    monkeypatch.setattr("workagent.store.update_flow",
                        lambda fid, **f: {**existing, **f})
    monkeypatch.setattr(cli_mod, "_resolve_ref",
                        lambda ref: ("wt-1", {}, None))
    runner = CliRunner()
    res = runner.invoke(cli_mod.app,
                        ["flow", "run", "--resume", "13", "--from-step", "5"])
    assert res.exit_code == 2
    assert "out of range" in res.output


def test_resume_with_steps_updates_effective_steps(monkeypatch):
    """--resume <id> --steps <json> updates effective_steps before executing."""
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401  (register commands)
    import workagent.cli_flow as cli_mod
    tpl = {"label": "rfc", "name": "RFC",
           "steps": [{"kind": "review"}, {"kind": "fix_comments"},
                     {"kind": "sync"}, {"kind": "cleanup"}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.get_action", lambda l: None)
    existing = {"id": 53, "template_label": "rfc", "worktree_ref": "k",
                "repo_snapshot": {"repo": "r"}, "status": "paused",
                "current_step": 1,
                "step_results": [{"kind": "review", "status": "ok", "detail": ""}],
                "effective_steps": [{"kind": "review", "execution_mode": "sequential",
                                     "config": {}},
                                    {"kind": "fix_comments", "execution_mode": "sequential",
                                     "config": {}},
                                    {"kind": "sync", "execution_mode": "sequential",
                                     "config": {}},
                                    {"kind": "cleanup", "execution_mode": "sequential",
                                     "config": {}}]}
    updates = []
    monkeypatch.setattr("workagent.store.get_flow", lambda fid, **k: existing)
    monkeypatch.setattr("workagent.store.update_flow",
                        lambda fid, **f: updates.append(f) or {**existing, **f})
    monkeypatch.setattr(cli_mod, "_resolve_ref",
                        lambda ref: ("k", {"repo": "r"}, None))
    ran = []
    monkeypatch.setattr(cli_mod, "_run_sync_step",
                        lambda *a, **k: ran.append("sync") or {"status": "synced"})
    monkeypatch.setattr(cli_mod, "_run_cleanup_step",
                        lambda *a, **k: ran.append("cleanup") or {"status": "cleaned"})
    runner = CliRunner()
    res = runner.invoke(cli_mod.app,
                        ["flow", "run", "--resume", "53", "--from-step", "0",
                         "--steps", '[{"kind": "sync"}, {"kind": "cleanup"}]'])
    assert res.exit_code == 0, res.output
    assert ran == ["sync", "cleanup"]
    assert any(
        [s["kind"] for s in u.get("effective_steps", [])] == ["sync", "cleanup"]
        for u in updates
    )



def test_no_start_template_seeds_repo_snapshot(monkeypatch):
    """cleanup_release (no start step) must still seed repo_snapshot so the
    release step finds its repo (flow 26 root cause: snapshot stayed
    {'launch_ref'} → 'flow has no repo snapshot — cannot release')."""
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401  (register commands)
    import workagent.cli_flow as cli_mod
    tpl = {"label": "norun", "name": "NoRun",
           "steps": [{"kind": "sync"}, {"kind": "cleanup"},
                     {"kind": "release"}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    created = {}

    def _create(**fields):
        created.update(fields)
        return {"id": 21, **fields, "status": "running",
                "current_step": 0, "step_results": []}

    monkeypatch.setattr("workagent.store.create_flow", _create)
    monkeypatch.setattr("workagent.store.list_flows", lambda **k: [])
    monkeypatch.setattr("workagent.store.update_flow",
                        lambda fid, **f: {"id": fid, **f})
    monkeypatch.setattr("workagent.store.get_flow",
                        lambda fid, **k: {"id": fid,
                                          "repo_snapshot": created.get("repo_snapshot", {})})
    monkeypatch.setattr(cli_mod, "_resolve_ref",
                        lambda ref: ("wt-1", {"repo": "r",
                                             "worktree": "/tmp/wt",
                                             "branch": "b"}, None))
    monkeypatch.setattr("workagent.store.load_repos",
                        lambda: {"r": {"default_branch": "main",
                                      "release_branch": "rel"}})
    monkeypatch.setattr(cli_mod, "_run_sync_step",
                        lambda *a, **k: (_ for _ in ()).throw(
                            cli_mod.HarnessError("stop after seed", 1)))
    runner = CliRunner()
    res = runner.invoke(cli_mod.app,
                        ["flow", "run", "norun", "wt-1"])
    assert res.exit_code == 1  # halted at sync — after the seed ran
    assert created["repo_snapshot"]["repo"] == "r"
    assert created["repo_snapshot"]["default_branch"] == "main"
    assert created["repo_snapshot"]["launch_ref"] == "wt-1"


def test_resume_after_soft_delete_keeps_repo_snapshot(monkeypatch):
    """Resume of a flow whose worktree was soft-deleted must still see the
    key and the seeded snapshot (flow 26 resume: deleted row hidden from
    load_links/list_flows/get_flow defaults)."""
    import workagent.cli_flow as cli_mod
    monkeypatch.setattr("workagent.store.load_links",
                        lambda **k: {"wt-9": {"repo": "r"}} if k.get("include_deleted") else {})
    key, entry, _ = cli_mod._resolve_ref("wt-9")
    assert key == "wt-9"
    assert entry.get("repo") == "r"



def test_resume_repairs_empty_repo_snapshot(monkeypatch):
    """Pre-fix rows (flow 26) resume without 'no repo snapshot' — the
    snapshot is backfilled from the deleted-aware link row."""
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401  (register commands)
    import workagent.cli_flow as cli_mod
    tpl = {"label": "cr", "name": "CR",
           "steps": [{"kind": "sync"}, {"kind": "cleanup"},
                     {"kind": "release"}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    existing = {"id": 26, "template_label": "cr", "worktree_ref": "wt-1",
                "repo_snapshot": {"launch_ref": "wt-1"},
                "status": "failed", "current_step": 2, "step_results": []}
    monkeypatch.setattr("workagent.store.get_flow", lambda fid, **k: existing)
    updates = {}
    monkeypatch.setattr("workagent.store.update_flow",
                        lambda fid, **f: updates.update(f) or {"id": fid, **f})
    monkeypatch.setattr("workagent.store.get_flow",
                        lambda fid, **k: {**existing, **updates})
    monkeypatch.setattr(cli_mod, "_resolve_ref",
                        lambda ref: ("wt-1", {"repo": "r",
                                             "worktree": "/tmp/wt",
                                             "branch": "b"}, None))
    monkeypatch.setattr("workagent.store.load_links",
                        lambda **k: {"wt-1": {"repo": "r"}})
    monkeypatch.setattr("workagent.store.load_repos",
                        lambda: {"r": {"default_branch": "main",
                                      "release_branch": "rel"}})
    seen = {}
    monkeypatch.setattr(cli_mod, "_run_release_step",
                        lambda snap, *a, **k: seen.update(snap) or {"status": "released"})
    runner = CliRunner()
    res = runner.invoke(cli_mod.app,
                        ["flow", "run", "--resume", "26", "--from-step", "2", "--json"])
    assert res.exit_code == 0, res.output
    assert seen.get("repo") == "r"
    assert updates.get("repo_snapshot", {}).get("repo") == "r"


def test_resume_repairs_repo_snapshot_preserving_existing_keys(monkeypatch):
    """Resume repo_snapshot repair must merge instead of wiping notify_orchestrator_uri / last_release."""
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401
    import workagent.cli_flow as cli_mod

    tpl = {"label": "cr", "name": "CR", "steps": [{"kind": "sync"}, {"kind": "cleanup"}, {"kind": "release"}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    existing_uri = "gmd://chat/https://gemini.google.com/app/38db21f0ea8c0929"
    last_release = {"pinned_sha": "deadbeef", "old_tip": "cafebabe", "mr_url": "", "released_issues": []}
    existing = {
        "id": 492,
        "template_label": "cr",
        "worktree_ref": "wt-1",
        "repo_snapshot": {
            "launch_ref": "wt-1",
            "notify_orchestrator_uri": existing_uri,
            "last_release": last_release,
        },
        "status": "failed",
        "current_step": 2,
        "step_results": [{"kind": "sync", "status": "ok"}, {"kind": "cleanup", "status": "ok"}],
    }
    updates: dict = {}
    monkeypatch.setattr("workagent.store.update_flow", lambda fid, **f: updates.update(f) or {"id": fid, **f})
    monkeypatch.setattr("workagent.store.get_flow", lambda fid, **k: {**existing, **updates})
    monkeypatch.setattr(
        cli_mod,
        "_resolve_ref",
        lambda ref: ("wt-1", {"repo": "r", "worktree": "/tmp/wt", "branch": "b"}, None),
    )
    monkeypatch.setattr("workagent.store.load_links", lambda **k: {"wt-1": {"repo": "r"}})
    monkeypatch.setattr("workagent.store.load_repos", lambda: {"r": {"default_branch": "main", "release_branch": "rel"}})
    seen: dict = {}
    monkeypatch.setattr(cli_mod, "_run_release_step", lambda snap, *a, **k: seen.update(snap) or {"status": "released"})

    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "--resume", "492", "--from-step", "2", "--json"])
    assert res.exit_code == 0, res.output
    snap = updates.get("repo_snapshot", {})
    assert snap["repo"] == "r"
    assert snap["launch_ref"] == "wt-1"
    assert snap["default_branch"] == "main"
    assert snap["release_branch"] == "rel"
    assert snap["notify_orchestrator_uri"] == existing_uri
    assert snap["last_release"] == last_release
    assert seen["notify_orchestrator_uri"] == existing_uri
    assert seen["last_release"] == last_release


def test_start_step_backfills_repo_snapshot_preserving_existing_keys(monkeypatch, tmp_path):
    """Post-start repo_snapshot backfill (regular and terminal continuation) must preserve existing keys."""
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401
    import workagent.cli_flow as cli_mod
    import workagent.cli_flow_run as cfr

    existing_uri = "gmd://chat/https://gemini.google.com/app/preserve-after-start"
    last_release = {"pinned_sha": "1111aaaa"}

    for terminal_mode in (False, True):
        tpl = {"label": "st", "name": "ST", "steps": [{"kind": "start"}]}
        monkeypatch.setattr("workagent.store.get_template", lambda l, _t=tpl: _t)
        state = {
            "id": 700 + int(terminal_mode),
            "template_label": "st",
            "worktree_ref": "",
            "repo_snapshot": {
                "launch_ref": "gh:org/r#408",
                "notify_orchestrator_uri": existing_uri,
                "last_release": last_release,
            },
            "status": "failed",
            "current_step": 0,
            "step_results": [],
        }

        def _fake_update(fid, _s=state, **fields):
            _s.update(fields)
            return dict(_s)

        monkeypatch.setattr("workagent.store.update_flow", _fake_update)
        monkeypatch.setattr("workagent.store.get_flow", lambda fid, _s=state, **k: dict(_s))
        monkeypatch.setattr("workagent.store.load_repos", lambda: {"r": {"default_branch": "main", "release_branch": "rel"}})

        resolved_after = ("gh:org/r#408", {"repo": "r", "worktree": str(tmp_path), "branch": "408--fix"})
        call_count = {"n": 0}

        def _fake_resolve(ref, **kw):
            call_count["n"] += 1
            if call_count["n"] == 1:
                return "", {}, {"kind": "issue", "repo": ""}
            return resolved_after[0], resolved_after[1], {"kind": "issue", "repo": "r"}

        monkeypatch.setattr(cli_mod, "_resolve_ref", _fake_resolve)
        monkeypatch.setattr(cfr, "_resolve_ref", _fake_resolve)
        monkeypatch.setattr(
            "workagent.store.load_links",
            lambda **k: {"gh:org/r#408": {"repo": "r", "worktree": str(tmp_path), "branch": "408--fix"}}
            if call_count["n"] > 1
            else {},
        )
        if terminal_mode:
            sentinel = tmp_path / "term.sentinel"
            monkeypatch.setattr(
                cli_mod,
                "_run_start_step",
                lambda *a, **k: {"preview": True, "terminal_wrapped": True, "sentinel_path": str(sentinel), "command": "start"},
            )
            monkeypatch.setattr(
                "workagent.flow_terminal.wait_for_terminal_step",
                lambda p: {"state": "ok", "continue": True},
            )
        else:
            monkeypatch.setattr(
                cli_mod,
                "_run_start_step",
                lambda *a, **k: {"status": "ok", "key": "gh:org/r#408"},
            )
            monkeypatch.setattr(
                "workagent.store.load_links",
                lambda **k: {"gh:org/r#408": {"repo": "r", "worktree": str(tmp_path), "branch": "408--fix"}},
            )

        runner = CliRunner()
        res = runner.invoke(cli_mod.app, ["flow", "run", "--resume", str(state["id"]), "--json"])
        assert res.exit_code == 0, res.output
        snap = state["repo_snapshot"]
        assert snap["repo"] == "r"
        assert snap["launch_ref"] == "gh:org/r#408"
        assert snap["default_branch"] == "main"
        assert snap["release_branch"] == "rel"
        assert snap["notify_orchestrator_uri"] == existing_uri
        assert snap["last_release"] == last_release


def test_template_add_display_flags(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401  (register commands)
    import workagent.cli_flow as cli_mod
    created = {}
    def fake_create(**fields):
        created.update(fields)
        return {"id": 7, "label": "full", "name": fields["name"]}
    monkeypatch.setattr("workagent.store.create_template", fake_create)
    runner = CliRunner()
    result = runner.invoke(cli_mod.app, ["flow", "template", "add", "--name", "Full",
        "--steps", '[{"kind": "cleanup"}]', "--protected",
        "--sort-order", "5", "--dedicated-top-bar", "--dedicated-overlay", "--yes"])
    assert result.exit_code == 0, result.output
    assert created.get("protected") is True
    assert created.get("sort_order") == 5
    assert created.get("dedicated_top_bar") is True
    assert created.get("dedicated_overlay") is True


def test_template_update_display_flags(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401  (register commands)
    import workagent.cli_flow as cli_mod
    updated = {}
    def fake_update(label, **fields):
        updated.update(fields)
        return {"id": 7, "label": label, "name": "T"}
    monkeypatch.setattr("workagent.store.update_template", fake_update)
    runner = CliRunner()
    result = runner.invoke(cli_mod.app, ["flow", "template", "update", "full",
        "--protected", "--sort-order", "9", "--no-dedicated-top-bar", "--yes"])
    assert result.exit_code == 0, result.output
    assert updated.get("protected") is True
    assert updated.get("sort_order") == 9
    assert updated.get("dedicated_top_bar") is False


def test_start_step_returns_recorded_key_not_url(monkeypatch):
    """Flow #71: start must hand downstream steps a link key, not the URL.

    Repro: GitHub issue URL with both a jira:IPG-1069@... kin row and a
    github:o/r#69 row linked — returning {"key": <url>} made the review
    step resolve to [jira:.., github:..] and fail "ambiguous ref" under
    --yes. The start step must return the canonical recorded key.
    """
    import workagent.cli_flow_steps as m
    import workagent.cli_start as s
    url = "https://github.com/ynsr/workagent/issues/69"
    links = {
        "jira:IPG-1069@projectx": {"worktree": "/wt/a", "branch": "b1",
                                   "repo": "/r1", "issue_url": url},
        "github:ynsr/workagent#69": {"worktree": "/wt/b", "branch": "feat/69--x",
                                     "repo": "/r2", "issue_url": url},
    }
    monkeypatch.setattr(s.start, "__wrapped__",
                        lambda *a, **k: None)
    monkeypatch.setattr("workagent.store.load_links",
                        lambda **k: dict(links))
    out = m.run_start_step(url, "", {"launch": True}, False,
                           lambda *a, **k: {}, lambda *a, **k: {})
    assert out["key"] == "github:ynsr/workagent#69"
    assert out["status"] == "started"


def test_resolve_url_with_cross_tracker_kin_prefers_exact(monkeypatch):
    """Flow #71 resolver half: a stored issue_url match wins over kin."""
    from workagent import worktrees
    url = "https://github.com/ynsr/workagent/issues/69"
    links = {
        "jira:IPG-1069@projectx": {"worktree": "/wt/a", "branch": "b1",
                                   "repo": "/r1", "issue_url": url},
        "github:ynsr/workagent#69": {"worktree": "/wt/b", "branch": "feat/69--x",
                                     "repo": "/r2", "issue_url": url},
    }

def test_start_step_skips_soft_deleted_canonical(monkeypatch):
    """A soft-deleted canonical row must not win the recovery."""
    import workagent.cli_flow_steps as m
    import workagent.cli_start as s
    url = "https://github.com/ynsr/workagent/issues/69"
    links = {
        "github:ynsr/workagent#69": {"worktree": "/wt/b", "branch": "feat/69--x",
                                     "repo": "/r2", "issue_url": url,
                                     "deleted_at": "2026-11-14T00:00:00"},
        "jira:IPG-1069@projectx": {"worktree": "/wt/a", "branch": "b1",
                                    "repo": "/r1", "issue_url": url},
    }
    monkeypatch.setattr(s.start, "__wrapped__",
                        lambda *a, **k: None)
    # load_links() excludes soft-deleted rows now; deleted_at rides along
    # on the raw row the store filters out.
    monkeypatch.setattr("workagent.store.load_links",
                        lambda **k: (dict(links) if k.get("include_deleted")
                                     else {k2: v for k2, v in links.items()
                                           if not v.get("deleted_at")}))
    out = m.run_start_step(url, "", {"launch": True}, False,
                           lambda *a, **k: {}, lambda *a, **k: {})
    assert out["key"] == "jira:IPG-1069@projectx"


def test_resolve_unique_stored_url_without_canonical():
    """A URL stored on exactly one row resolves even absent its key."""
    from workagent import worktrees
    url = "https://jira.example.com/browse/IPG-1069"
    links = {
        "jira:IPG-1069@a": {"worktree": "/wt/a", "branch": "b1",
                             "repo": "/r1", "issue_url": url},
        "jira:IPG-1069@b": {"worktree": "/wt/b", "branch": "b2",
                             "repo": "/r2"},
    }
    assert worktrees.resolve_worktree(url, links) == "jira:IPG-1069@a"


def test_flow_review_step_inherits_link_repo(isolated_config, monkeypatch):
    """Issue #91: a review step without --repo inherits the flow's repo.

    Templates set --repo once on start; without inheritance the review
    step re-resolved via a fuzzy worktree lookup and could pin an
    unrelated repo (substring number collision → tracker guard exit 2).
    """
    import workagent.cli_flow as m
    import workagent.cli_flow_steps as st
    import workagent.cli_review as r
    links = {"k1": {"worktree": "/wt/k1", "branch": "b1",
                    "repo": "/repos/workagent"}}
    monkeypatch.setattr("workagent.store.load_links", lambda **k: dict(links))
    calls = []
    monkeypatch.setattr(r.review, "__wrapped__",
                        lambda *a, **k: calls.append((a, k)) or None)
    out = m._run_review_step("k1", {"launch": True}, False, False)
    assert out["status"] == "reviewed"
    assert calls and calls[0][1].get("repo") == "/repos/workagent"


def test_flow_review_step_explicit_repo_wins(isolated_config, monkeypatch):
    """Issue #91: an explicit per-step --repo is never overridden."""
    import workagent.cli_flow as m
    import workagent.cli_flow_steps as st
    import workagent.cli_review as r
    links = {"k1": {"worktree": "/wt/k1", "branch": "b1",
                    "repo": "/repos/workagent"}}
    monkeypatch.setattr("workagent.store.load_links", lambda **k: dict(links))
    calls = []
    monkeypatch.setattr(r.review, "__wrapped__",
                        lambda *a, **k: calls.append((a, k)) or None)
    out = m._run_review_step("k1", {"launch": True, "repo": "/repos/other"}, False, False)
    assert out["status"] == "reviewed"
    assert calls and calls[0][1].get("repo") == "/repos/other"


def test_flow_run_harness_cli_applies_to_flow_default_and_preserves_explicit_step(tmp_path, monkeypatch):
    """Issue #227: --harness applies to Flow Default steps; explicit step harness is preserved."""
    import json as _json
    from typer.testing import CliRunner
    from workagent import cli_flow as cli_mod
    tpl = {"label": "t1", "name": "T1",
           "steps": [
               {"kind": "start", "config": {"harness": "agy"}},
               {"kind": "review", "config": {"use_flow_default": True}},
           ]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "t1", "jira:X-1", "--dry-run", "--json", "--harness", "omp"])
    assert res.exit_code == 0, res.output
    body = _json.loads(res.stdout)
    assert body["chain"][0]["config"]["harness"] == "agy"
    assert body["chain"][1]["config"]["harness"] == "omp"


def test_flow_run_unknown_harness(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli_flow as cli_mod
    tpl = {"label": "t1", "name": "T1", "steps": [{"kind": "start"}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "t1", "jira:X-1", "--harness", "unknown-harness"])
    assert res.exit_code == 2


def test_flow_run_model_skips_step_with_explicit_harness(tmp_path, monkeypatch):
    """Issues #130 / #227: flow-level --harness/--model/--effort apply only to Flow Default steps."""
    import json as _json
    from typer.testing import CliRunner
    from workagent import cli_flow as cli_mod
    tpl = {"label": "t1", "name": "T1", "steps": [{"kind": "start"}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.default_harness", lambda: "agy")
    steps_json = _json.dumps([
        {"kind": "start", "execution_mode": "sequential",
         "config": {"repo": "projectx", "related_repo": ["ap-ipg"], "harness": "omp"}},
        {"kind": "review", "execution_mode": "parallel", "config": {}},
        {"kind": "sync", "execution_mode": "sequential", "config": {"harness": "agy"}},
    ])
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, [
        "flow", "run", "t1", "jira:X-1", "--dry-run", "--json",
        "--model", "gemini-4-hydrogen-medium", "--effort", "medium",
        "--steps", steps_json,
    ])
    assert res.exit_code == 0, res.output
    chain = _json.loads(res.stdout)["chain"]
    assert chain[0]["config"]["harness"] == "omp"
    assert "model" not in chain[0]["config"]
    assert "effort" not in chain[0]["config"]
    assert chain[1]["config"]["model"] == "gemini-4-hydrogen-medium"
    assert chain[1]["config"]["effort"] == "medium"
    assert chain[2]["config"]["harness"] == "agy"
    assert "model" not in chain[2]["config"]
    # Explicit --harness + --model apply to Flow Default steps while preserving explicit step configs.
    res2 = runner.invoke(cli_mod.app, [
        "flow", "run", "t1", "jira:X-1", "--dry-run", "--json",
        "--harness", "omp", "--model", "m1", "--steps", steps_json,
    ])
    assert res2.exit_code == 0, res2.output
    chain2 = _json.loads(res2.stdout)["chain"]
    assert chain2[0]["config"]["harness"] == "omp"
    assert "model" not in chain2[0]["config"]
    assert chain2[1]["config"]["harness"] == "omp"
    assert chain2[1]["config"]["model"] == "m1"
    assert chain2[2]["config"]["harness"] == "agy"
    assert "model" not in chain2[2]["config"]


def test_flow_run_resume_model_skips_step_with_different_harness(tmp_path, monkeypatch):
    """Issue #130: resume path _apply_cascade also skips stored steps with a different harness."""
    from typer.testing import CliRunner
    from workagent import cli_flow as cli_mod
    tpl = {"label": "t1", "name": "T1", "steps": [{"kind": "start"}, {"kind": "review"}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.default_harness", lambda: "agy")
    existing = {
        "id": 77,
        "template_label": "t1",
        "worktree_ref": "jira:X-1",
        "repo_snapshot": {"repo": "projectx"},
        "status": "running",
        "current_step": 0,
        "step_results": [],
        "effective_steps": [
            {"kind": "start", "execution_mode": "sequential", "config": {"harness": "omp"}},
            {"kind": "review", "execution_mode": "parallel", "config": {}},
        ],
    }
    monkeypatch.setattr("workagent.store.get_flow", lambda fid, **k: existing)
    monkeypatch.setattr("workagent.store.update_flow", lambda fid, **f: {**existing, **f})
    monkeypatch.setattr(cli_mod, "_resolve_ref", lambda ref: ("jira:X-1", {"repo": "projectx"}, None))
    seen_cfgs = {}
    monkeypatch.setattr(
        cli_mod, "_run_start_step",
        lambda ref, wt, cfg, no_tty: seen_cfgs.setdefault("start", dict(cfg)) and {"status": "ok"} or {"status": "ok"},
    )
    monkeypatch.setattr(
        cli_mod, "_run_review_step",
        lambda wt, cfg, seq, no_tty: seen_cfgs.setdefault("review", dict(cfg)) and {"status": "ok"} or {"status": "ok"},
    )
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, [
        "flow", "run", "--resume", "77",
        "--model", "gemini-4-hydrogen-medium", "--effort", "medium",
    ])
    assert res.exit_code == 0, res.output
    assert seen_cfgs["start"]["harness"] == "omp"
    assert "model" not in seen_cfgs["start"]
    assert "effort" not in seen_cfgs["start"]
    assert seen_cfgs["review"]["model"] == "gemini-4-hydrogen-medium"
    assert seen_cfgs["review"]["effort"] == "medium"


def test_flow_run_steps_starts_fresh_after_step0_failure(monkeypatch):
    """Issue #132: a prior run that failed at step 0 must not block a new --steps run."""
    import json as _json
    from typer.testing import CliRunner
    from workagent import cli_flow as cli_mod

    tpl = {"label": "workagent_start_to_cleanup", "name": "E2E",
           "steps": [{"kind": "start"}, {"kind": "review"}, {"kind": "fix_comments"},
                     {"kind": "sync"}, {"kind": "cleanup"}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.get_action", lambda l: None)
    monkeypatch.setattr("workagent.store.default_harness", lambda: "agy")
    monkeypatch.setattr("workagent.store.load_links", lambda **k: {})
    monkeypatch.setattr("workagent.store.load_repos", lambda: {})
    monkeypatch.setattr(cli_mod, "_resolve_ref",
                        lambda ref: ("", {}, {"tool": "jira", "number": "IPG-1098"}))

    failed_step0 = {
        "id": 106,
        "template_label": "workagent_start_to_cleanup",
        "worktree_ref": "",
        "repo_snapshot": {"launch_ref": "https://tribe.jibit.cloud/browse/IPG-1098"},
        "status": "failed",
        "current_step": 0,
        "step_results": [{"kind": "start", "status": "failed", "detail": "boom"}],
        "effective_steps": [
            {"kind": "start", "execution_mode": "sequential",
             "config": {"repo": "projectx", "related_repo": ["sepehr-ipg", "saman-ipg"],
                        "harness": "omp"}},
            {"kind": "review", "execution_mode": "parallel",
             "config": {"model": "gemini-4-hydrogen-medium"}},
            {"kind": "fix_comments", "execution_mode": "parallel",
             "config": {"model": "gemini-4-hydrogen-medium"}},
            {"kind": "sync", "execution_mode": "sequential",
             "config": {"model": "gemini-4-hydrogen-medium"}},
            {"kind": "cleanup", "execution_mode": "sequential",
             "config": {"model": "gemini-4-hydrogen-medium"}},
        ],
    }
    monkeypatch.setattr("workagent.store.list_flows", lambda **k: [failed_step0])
    created = []
    monkeypatch.setattr("workagent.store.create_flow",
                        lambda **f: created.append(f) or {"id": 107, "current_step": 0,
                                                          "step_results": [], **f})
    monkeypatch.setattr("workagent.store.update_flow", lambda fid, **f: {"id": fid, **f})
    monkeypatch.setattr(cli_mod, "_run_start_step",
                        lambda *a, **k: {"key": "jira:IPG-1098@projectx", "status": "started"})
    monkeypatch.setattr(cli_mod, "_run_review_step", lambda *a, **k: {"status": "ok"})
    monkeypatch.setattr(cli_mod, "_run_sync_step", lambda *a, **k: {"status": "ok"})
    monkeypatch.setattr(cli_mod, "_run_cleanup_step", lambda *a, **k: {"status": "ok"})

    new_steps = _json.dumps([
        {"kind": "start", "execution_mode": "sequential",
         "config": {"repo": "projectx", "related_repo": ["saman-ipg", "sepehr-ipg"]}},
        {"kind": "review", "execution_mode": "parallel", "config": {}},
        {"kind": "fix_comments", "execution_mode": "parallel", "config": {}},
        {"kind": "sync", "execution_mode": "sequential", "config": {}},
        {"kind": "cleanup", "execution_mode": "sequential", "config": {}},
    ])
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, [
        "flow", "run", "workagent_start_to_cleanup",
        "https://tribe.jibit.cloud/browse/IPG-1098",
        "--harness", "omp", "--steps", new_steps,
    ])
    assert res.exit_code == 0, res.output
    assert len(created) == 1
    assert created[0]["effective_steps"][0]["config"]["related_repo"] == ["saman-ipg", "sepehr-ipg"]
    assert created[0]["effective_steps"][0]["config"]["harness"] == "omp"

    # Legacy row (effective_steps=None) that failed at step 0 also starts fresh.
    monkeypatch.setattr("workagent.store.list_flows",
                        lambda **k: [{**failed_step0, "effective_steps": None}])
    res2 = runner.invoke(cli_mod.app, [
        "flow", "run", "workagent_start_to_cleanup",
        "https://tribe.jibit.cloud/browse/IPG-1098",
        "--harness", "omp", "--steps", new_steps,
    ])
    assert res2.exit_code == 0, res2.output
    assert len(created) == 2

    # Even with a paused flow at step 0, fresh runs start a new flow row.
    monkeypatch.setattr("workagent.store.list_flows",
                        lambda **k: [{**failed_step0, "status": "paused"}])
    res3 = runner.invoke(cli_mod.app, [
        "flow", "run", "workagent_start_to_cleanup",
        "https://tribe.jibit.cloud/browse/IPG-1098",
        "--harness", "omp", "--steps", new_steps,
    ])
    assert res3.exit_code == 0, res3.output
    assert len(created) == 3


def test_flow_run_review_fix_with_mr_url_resolves_via_pr_url(tmp_path, monkeypatch, isolated_config):
    """Issue #188: review_fix <MR URL> resolves branch-keyed link via pr_url."""
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401
    import workagent.cli_flow as cli_mod

    mr_url = "https://git.jibit.cloud/server/projectx/-/merge_requests/1824"
    links = {
        "ao/terminal-priority/ipg-1076": {
            "branch": "ao/terminal-priority/ipg-1076",
            "worktree": str(tmp_path / "wt"),
            "repo": "/repos/projectx",
            "pr_url": mr_url,
            "issue_url": "",
        },
        "other-wt": {
            "branch": "feat/other",
            "worktree": str(tmp_path / "other"),
            "repo": "/repos/other",
        },
    }
    tpl = {"label": "review_fix", "name": "Review + Fix",
           "steps": [{"kind": "review", "config": {}},
                     {"kind": "fix_comments", "config": {}}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.get_action", lambda l: {"label": l})
    monkeypatch.setattr("workagent.store.list_flows", lambda **k: [])
    monkeypatch.setattr("workagent.store.load_links", lambda **k: links)
    monkeypatch.setattr("workagent.store.load_repos", lambda: {})
    created = []
    monkeypatch.setattr("workagent.store.create_flow",
                        lambda **f: (created.append(f), {
                            "id": 1, **f, "status": "pending",
                            "current_step": 0, "step_results": [],
                        })[1])
    monkeypatch.setattr("workagent.store.update_flow", lambda fid, **f: {"id": fid, **f})
    monkeypatch.setattr("workagent.store.get_flow", lambda *a, **k: None)
    seen_keys = []
    monkeypatch.setattr(cli_mod, "_run_review_step",
                        lambda key, cfg, fix, j: (seen_keys.append((key, fix)), {"status": "reviewed"})[1])

    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "review_fix", mr_url])
    assert res.exit_code == 0, res.output
    assert created and created[0]["worktree_ref"] == "ao/terminal-priority/ipg-1076"
    assert seen_keys == [
        ("ao/terminal-priority/ipg-1076", False),
        ("ao/terminal-priority/ipg-1076", True),
    ]


def test_flow_run_without_start_step_fails_fast_when_unlinked(tmp_path, monkeypatch, isolated_config):
    """Issue #188: flow without a start step fails fast instead of running with key=''."""
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401
    import workagent.cli_flow as cli_mod

    ref = "jira:IPG-9999"
    tpl = {"label": "review_fix", "name": "Review + Fix",
           "steps": [{"kind": "review", "config": {}},
                     {"kind": "fix_comments", "config": {}}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.get_action", lambda l: {"label": l})
    monkeypatch.setattr("workagent.store.list_flows", lambda **k: [])
    monkeypatch.setattr("workagent.store.load_links", lambda **k: {})
    created = []
    monkeypatch.setattr("workagent.store.create_flow", lambda **f: created.append(f))

    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "review_fix", ref])
    assert res.exit_code == 2, res.output
    assert "no linked worktree" in res.output
    assert created == []


def test_flow_template_add_and_update_default_harness_model_effort(isolated_config):
    import json as _json
    from typer.testing import CliRunner
    from workagent import cli_flow as cli_mod

    runner = CliRunner()
    res = runner.invoke(cli_mod.app, [
        "flow", "template", "add",
        "--name", "With Defaults",
        "--label", "with_defaults",
        "--steps", '[{"kind": "review"}]',
        "--harness", "omp",
        "--model", "claude-sonnet",
        "--effort", "high",
        "--json",
    ])
    assert res.exit_code == 0, res.output
    show1 = runner.invoke(cli_mod.app, ["flow", "template", "show", "with_defaults", "--json"])
    assert show1.exit_code == 0, show1.output
    added = _json.loads(show1.stdout)
    assert added["default_harness"] == "omp"
    assert added["default_model"] == "claude-sonnet"
    assert added["default_effort"] == "high"

    res2 = runner.invoke(cli_mod.app, [
        "flow", "template", "update", "with_defaults",
        "--harness", "agy",
        "--model", "",
        "--effort", "medium",
        "--json",
    ])
    assert res2.exit_code == 0, res2.output
    show2 = runner.invoke(cli_mod.app, ["flow", "template", "show", "with_defaults", "--json"])
    assert show2.exit_code == 0, show2.output
    updated = _json.loads(show2.stdout)
    assert updated["default_harness"] == "agy"
    assert updated["default_model"] == ""
    assert updated["default_effort"] == "medium"


def test_flow_run_resume_uses_template_default_harness_for_cascade(monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli_flow as cli_mod

    tpl = {
        "label": "t1", "name": "T1",
        "default_harness": "omp",
        "steps": [{"kind": "start"}, {"kind": "review"}],
    }
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.default_harness", lambda: "agy")
    existing = {
        "id": 78,
        "template_label": "t1",
        "worktree_ref": "jira:X-1",
        "repo_snapshot": {"repo": "projectx"},
        "status": "running",
        "current_step": 0,
        "step_results": [],
        "effective_steps": [
            {"kind": "start", "execution_mode": "sequential", "config": {"harness": "agy"}},
            {"kind": "review", "execution_mode": "parallel", "config": {}},
        ],
    }
    monkeypatch.setattr("workagent.store.get_flow", lambda fid, **k: existing)
    monkeypatch.setattr("workagent.store.update_flow", lambda fid, **f: {**existing, **f})
    monkeypatch.setattr(cli_mod, "_resolve_ref", lambda ref: ("jira:X-1", {"repo": "projectx"}, None))
    cascade_default_harnesses = []
    from workagent import cli_flow_run as cfr_mod
    orig_apply = cfr_mod._apply_cascade
    def spy_apply(steps_arg, cascade_arg, dh_arg):
        cascade_default_harnesses.append(dh_arg)
        return orig_apply(steps_arg, cascade_arg, dh_arg)
    monkeypatch.setattr(cfr_mod, "_apply_cascade", spy_apply)
    seen_cfgs = {}
    monkeypatch.setattr(
        cli_mod, "_run_start_step",
        lambda ref, wt, cfg, no_tty: seen_cfgs.setdefault("start", dict(cfg)) and {"status": "ok"} or {"status": "ok"},
    )
    monkeypatch.setattr(
        cli_mod, "_run_review_step",
        lambda wt, cfg, seq, no_tty: seen_cfgs.setdefault("review", dict(cfg)) and {"status": "ok"} or {"status": "ok"},
    )
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, [
        "flow", "run", "--resume", "78",
        "--model", "m1", "--effort", "high",
    ])
    assert res.exit_code == 0, res.output
    assert cascade_default_harnesses == ["omp"]
    assert seen_cfgs["review"]["harness"] == "omp"
    assert seen_cfgs["review"]["model"] == "m1"
    assert seen_cfgs["review"]["effort"] == "high"


def test_flow_run_harness_override_clears_template_model_effort(monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli_flow as cli_mod

    tpl = {
        "label": "t2", "name": "T2",
        "default_harness": "omp",
        "default_model": "claude-sonnet",
        "default_effort": "high",
        "steps": [{"kind": "review"}],
    }
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.default_harness", lambda: "agy")
    monkeypatch.setattr("workagent.store.list_flows", lambda **k: [])
    monkeypatch.setattr("workagent.store.create_flow", lambda **f: {"id": 79, "current_step": 0, "step_results": [], **f})
    monkeypatch.setattr("workagent.store.update_flow", lambda fid, **f: {"id": fid, **f})
    monkeypatch.setattr(cli_mod, "_resolve_ref", lambda ref: ("jira:X-1", {"repo": "projectx"}, None))
    seen_cfg = {}
    monkeypatch.setattr(
        cli_mod, "_run_review_step",
        lambda wt, cfg, seq, no_tty: seen_cfg.update(cfg) or {"status": "ok"},
    )
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, [
        "flow", "run", "t2", "jira:X-1", "--harness", "agy",
    ])
    assert res.exit_code == 0, res.output
    assert seen_cfg["harness"] == "agy"
    assert "model" not in seen_cfg
    assert "effort" not in seen_cfg





def test_flow_run_flow_default_step_inherits_and_explicit_step_preserved(monkeypatch):
    """Issue #227: Flow Default steps inherit flow-level harness/model/effort; explicit steps keep theirs."""
    import json as _json
    from typer.testing import CliRunner
    from workagent import cli_flow as cli_mod

    tpl = {
        "label": "t227",
        "name": "T227",
        "default_harness": "omp",
        "default_model": "claude-sonnet",
        "default_effort": "high",
        "steps": [
            {"kind": "start", "config": {"use_flow_default": True, "repo": "proj"}},
            {"kind": "review", "config": {"harness": "agy", "model": "gemini-4-hydrogen", "effort": "low"}},
            {"kind": "sync", "config": {"use_flow_default": False}},
            {"kind": "fix_comments", "config": {}},
        ],
    }
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.default_harness", lambda: "agy")
    runner = CliRunner()

    # 1) Template defaults apply only to Flow Default steps (use_flow_default=True or legacy empty).
    res = runner.invoke(cli_mod.app, ["flow", "run", "t227", "jira:X-1", "--dry-run", "--json"])
    assert res.exit_code == 0, res.output
    chain = _json.loads(res.stdout)["chain"]
    assert chain[0]["config"]["harness"] == "omp"
    assert chain[0]["config"]["model"] == "claude-sonnet"
    assert chain[0]["config"]["effort"] == "high"
    # Explicit step keeps its exact harness/model/effort.
    assert chain[1]["config"]["harness"] == "agy"
    assert chain[1]["config"]["model"] == "gemini-4-hydrogen"
    assert chain[1]["config"]["effort"] == "low"
    # Explicit global-default step (use_flow_default=False) does NOT inherit flow defaults.
    assert "harness" not in chain[2]["config"]
    assert "model" not in chain[2]["config"]
    assert "effort" not in chain[2]["config"]
    # Legacy empty step inherits flow defaults.
    assert chain[3]["config"]["harness"] == "omp"
    assert chain[3]["config"]["model"] == "claude-sonnet"
    assert chain[3]["config"]["effort"] == "high"

    # 2) Flow-run CLI overrides (--harness/--model/--effort) apply to Flow Default steps,
    #    NOT to steps with an explicit step-level selection; --run-mode still cascades to all.
    res2 = runner.invoke(cli_mod.app, [
        "flow", "run", "t227", "jira:X-1", "--dry-run", "--json",
        "--harness", "agy", "--model", "m-run", "--effort", "medium", "--run-mode", "terminal",
    ])
    assert res2.exit_code == 0, res2.output
    chain2 = _json.loads(res2.stdout)["chain"]
    assert chain2[0]["config"]["harness"] == "agy"
    assert chain2[0]["config"]["model"] == "m-run"
    assert chain2[0]["config"]["effort"] == "medium"
    assert chain2[0]["config"]["terminal"] is True
    # Explicit step keeps its exact model/effort AND gets --run-mode.
    assert chain2[1]["config"]["harness"] == "agy"
    assert chain2[1]["config"]["model"] == "gemini-4-hydrogen"
    assert chain2[1]["config"]["effort"] == "low"
    assert chain2[1]["config"]["terminal"] is True
    # Explicit global-default step does NOT inherit flow-run harness/model/effort, still gets --run-mode.
    assert "harness" not in chain2[2]["config"]
    assert "model" not in chain2[2]["config"]
    assert "effort" not in chain2[2]["config"]
    assert chain2[2]["config"]["terminal"] is True
    # --acp is rejected cleanly on CLI (issue #412).
    res_acp = runner.invoke(cli_mod.app, ["flow", "run", "t227", "jira:X-1", "--acp"])
    assert res_acp.exit_code == 2


def test_flow_run_execution_does_not_overwrite_explicit_step_harness(monkeypatch):
    """Issue #227: flow_run loop must not clobber an explicit step harness with CLI --harness."""
    from typer.testing import CliRunner
    from workagent import cli_flow as cli_mod

    tpl = {
        "label": "t227exec",
        "name": "T227Exec",
        "steps": [
            {"kind": "review", "config": {"harness": "agy", "model": "gemini-4-hydrogen", "effort": "low"}},
            {"kind": "sync", "config": {"use_flow_default": True}},
        ],
    }
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.default_harness", lambda: "agy")
    monkeypatch.setattr("workagent.store.list_flows", lambda **k: [])
    monkeypatch.setattr("workagent.store.create_flow", lambda **f: {"id": 88, "current_step": 0, "step_results": [], **f})
    monkeypatch.setattr("workagent.store.update_flow", lambda fid, **f: {"id": fid, **f})
    monkeypatch.setattr(cli_mod, "_resolve_ref", lambda ref: ("jira:X-1", {"repo": "projectx"}, None))
    seen = {}
    monkeypatch.setattr(cli_mod, "_run_review_step", lambda wt, cfg, fix, jo: seen.setdefault("review", dict(cfg)) and {"status": "ok"} or {"status": "ok"})
    monkeypatch.setattr(cli_mod, "_run_sync_step", lambda wt, cfg, jo: seen.setdefault("sync", dict(cfg)) and {"status": "ok"} or {"status": "ok"})

    runner = CliRunner()
    res = runner.invoke(cli_mod.app, [
        "flow", "run", "t227exec", "jira:X-1",
        "--harness", "omp", "--model", "claude-sonnet", "--effort", "high",
    ])
    assert res.exit_code == 0, res.output
    assert seen["review"]["harness"] == "agy"
    assert seen["review"]["model"] == "gemini-4-hydrogen"
    assert seen["review"]["effort"] == "low"
    assert seen["sync"]["harness"] == "omp"
    assert seen["sync"]["model"] == "claude-sonnet"
    assert seen["sync"]["effort"] == "high"


def test_flow_run_resume_harness_change_clears_stale_flow_default_model_effort(monkeypatch):
    """Issue #227: resuming with a different --harness clears stale model/effort on Flow Default steps."""
    from typer.testing import CliRunner
    from workagent import cli_flow as cli_mod

    tpl = {
        "label": "t227resume",
        "name": "T227Resume",
        "default_harness": "omp",
        "default_model": "claude-sonnet",
        "default_effort": "high",
        "steps": [
            {"kind": "review", "config": {"use_flow_default": True}},
            {"kind": "sync", "config": {"harness": "omp", "model": "claude-opus", "effort": "high"}},
        ],
    }
    existing = {
        "id": 91,
        "template_label": "t227resume",
        "worktree_ref": "jira:X-1",
        "repo_snapshot": {"repo": "projectx"},
        "status": "paused",
        "current_step": 0,
        "step_results": [],
        "effective_steps": [
            {
                "kind": "review",
                "execution_mode": "sequential",
                "config": {"use_flow_default": True, "harness": "omp", "model": "claude-sonnet", "effort": "high"},
            },
            {
                "kind": "sync",
                "execution_mode": "sequential",
                "config": {"harness": "omp", "model": "claude-opus", "effort": "high"},
            },
        ],
    }
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.default_harness", lambda: "agy")
    monkeypatch.setattr("workagent.store.get_flow", lambda fid, **k: existing)
    monkeypatch.setattr("workagent.store.update_flow", lambda fid, **f: {**existing, **f})
    monkeypatch.setattr(cli_mod, "_resolve_ref", lambda ref: ("jira:X-1", {"repo": "projectx"}, None))
    seen = {}
    monkeypatch.setattr(cli_mod, "_run_review_step", lambda wt, cfg, fix, jo: seen.setdefault("review", dict(cfg)) and {"status": "ok"} or {"status": "ok"})
    monkeypatch.setattr(cli_mod, "_run_sync_step", lambda wt, cfg, jo: seen.setdefault("sync", dict(cfg)) and {"status": "ok"} or {"status": "ok"})

    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "--resume", "91", "--harness", "agy"])
    assert res.exit_code == 0, res.output
    # Flow Default step switched to agy and dropped stale omp model/effort.
    assert seen["review"]["harness"] == "agy"
    assert "model" not in seen["review"]
    assert "effort" not in seen["review"]
    # Explicit step kept its exact omp model/effort.
    assert seen["sync"]["harness"] == "omp"
    assert seen["sync"]["model"] == "claude-opus"
    assert seen["sync"]["effort"] == "high"


def test_flow_sync_no_harness_adopts_step_run_without_duplicate(tmp_path, monkeypatch, isolated_config):
    """Issue #197: a flow sync step that finishes without launching a harness
    must adopt the pre-created step run instead of inserting a duplicate run."""
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401
    import workagent.cli_flow as cli_mod
    import workagent.cli_sync as sync_mod
    from workagent import store
    from workagent import store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    wt = tmp_path / "wt"
    wt.mkdir()
    store.record_link("jira:X-197", {"worktree": str(wt), "branch": "feat/x", "repo": "r"})

    tpl = {"label": "sync197", "name": "Sync197",
           "steps": [{"kind": "sync", "execution_mode": "sequential", "config": {}}]}
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.get_action", lambda l: {"label": l})
    monkeypatch.setattr("workagent.store.list_flows", lambda **k: [])
    monkeypatch.setattr(cli_mod, "_resolve_ref", lambda ref: ("jira:X-197", {"repo": "r", "worktree": str(wt), "branch": "feat/x"}, None))

    def _fake_sync_one(key, entry, merge, **kw):
        res_d = {"key": key, "branch": "feat/x", "strategy": "rebase", "result": "up-to-date"}
        sync_mod._record_no_harness_run(key, res_d, exit_code=0)
        return res_d

    import workagent.cli as _cli
    monkeypatch.setattr(_cli, "_sync_one", _fake_sync_one)

    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "sync197", "jira:X-197"])
    assert res.exit_code == 0, res.output
    rows = sq.list_runs(db, limit=100, include_deleted_worktrees=True)
    # 2-level model (#413): 1 adopted sync step run, no synthetic flow wrapper row.
    assert len(rows) == 1
    assert rows[0]["command"] == "sync"
    assert rows[0]["parent_run_id"] is None
    assert rows[0]["flow_id"] is not None
    assert rows[0]["exit_code"] == 0


def test_run_events_writer_classify_line_and_parent_propagation(tmp_path, monkeypatch, isolated_config):
    """Issue #197: classify_line handles validation/step markers without
    misclassifying markdown/diff headers, and append_run_events routes
    validation/command events through parent_run_id+step_run_id."""
    from workagent import run_events_writer as rew
    from workagent import store_sqlite as sq

    assert rew.classify_line("harness command: omp -p hi") == ("system", "command")
    assert rew.classify_line("validation: JOB_DONE (attempts=1)") == ("system", "validation")
    assert rew.classify_line("### step 0 (action adhoc_prompt)") == ("system", "step")
    assert rew.classify_line("#" * 72) == ("system", "step")
    assert rew.classify_line("--- pre-execution ok (exit 0)") == ("system", "step")
    assert rew.classify_line("### Summary") == ("stdout", "log")
    assert rew.classify_line("--- a/src/foo.py") == ("stdout", "log")
    assert rew.classify_line("Hey you. Done!") == ("stdout", "log")

    db = sq.db_path()
    sq.init_db(db)
    parent_id = sq.insert_run(db, "flow", ["run", "t", "k"], None, state="running")
    child_id = sq.insert_run(db, "action", ["run", "a", "k"], None, state="running",
                             parent_run_id=parent_id, step_index=0)
    ev_batch = [
        {"stream": "system", "kind": "command", "payload": "harness command: agy -p hi"},
        {"stream": "system", "kind": "validation", "payload": "validation: JOB_DONE (attempts=1)"},
    ]
    sq.append_run_events(db, parent_id, [{**ev, "step_run_id": child_id} for ev in ev_batch])
    parent_evs = sq.list_run_events(db, parent_id)
    child_evs = sq.list_run_events(db, child_id)
    assert [(e["kind"], e["payload"]) for e in parent_evs] == [
        ("command", "harness command: agy -p hi"),
        ("validation", "validation: JOB_DONE (attempts=1)"),
    ]
    assert [(e["kind"], e["payload"]) for e in child_evs] == [
        ("command", "harness command: agy -p hi"),
        ("validation", "validation: JOB_DONE (attempts=1)"),
    ]

    assert rew.classify_line("--- validation: judge ---") == ("system", "validation")
    assert rew.classify_line("--- end validation: judge ---") == ("system", "validation")


def test_enrich_flows_with_runs_attaches_step_run_ids_and_latest_run(tmp_path, isolated_config):
    from workagent import store_flows as sf, store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    f1 = sf.create_flow(db, template_label="t1", worktree_ref="wt-1")
    f2 = sf.create_flow(db, template_label="t2", worktree_ref="wt-2")
    r1 = sq.insert_run(db, "action", ["run", "a", "wt-1"], None,
                       flow_id=f1["id"], step_index=0, state="finished")
    r2 = sq.insert_run(db, "sync", ["wt-2"], None,
                       flow_id=f2["id"], step_index=1, state="finished")

    enriched = sf.enrich_flows_with_runs(db, [f1, f2])
    assert enriched[0]["step_run_ids"] == {"0": f"db-{r1}"}
    assert enriched[0]["latest_run_id"] == f"db-{r1}"
    assert enriched[0]["latest_run_at"]
    assert enriched[1]["step_run_ids"] == {"1": f"db-{r2}"}
    assert enriched[1]["latest_run_id"] == f"db-{r2}"


def test_flow_start_step_overrides_mismatched_template_repo_for_github_issue(isolated_config, tmp_path, monkeypatch):
    """Issue #312: start step auto-corrects a mismatched template repo (projectx -> workagent)."""
    import subprocess
    import workagent.cli_flow_steps as st
    import workagent.cli_start as s
    from workagent import store as _store

    proj = tmp_path / "projectx"
    wa = tmp_path / "workagent"
    for p, url in (
        (proj, "https://git.jibit.cloud/server/projectx.git"),
        (wa, "https://github.com/ynsr/workagent.git"),
    ):
        p.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=p, check=True)
        subprocess.run(["git", "remote", "add", "origin", url], cwd=p, check=True)
    monkeypatch.setattr("workagent.repos._known_glab_hosts", lambda: {"git.jibit.cloud"})
    monkeypatch.setattr(_store, "load_repos", lambda: {
        "projectx": {"path": str(proj), "remote": "https://git.jibit.cloud/server/projectx.git"},
        "workagent": {"path": str(wa), "remote": "https://github.com/ynsr/workagent.git"},
    })
    calls = []
    monkeypatch.setattr(s.start, "__wrapped__", lambda *a, **k: calls.append((a, k)) or None)
    st.run_start_step(
        "https://github.com/ynsr/workagent/issues/312",
        "",
        {"launch": True, "repo": "projectx"},
        False,
        lambda *a, **k: {},
        lambda *a, **k: {},
    )
    assert calls and calls[0][1].get("repo") == str(wa)

    # Matching related_repo entries are pruned when repo is overridden
    calls.clear()
    st.run_start_step(
        "https://github.com/ynsr/workagent/issues/312",
        "",
        {"launch": True, "repo": "projectx", "related_repo": ["workagent", "projectx"]},
        False,
        lambda *a, **k: {},
        lambda *a, **k: {},
    )
    assert calls and calls[0][1].get("repo") == str(wa)
    assert calls[0][1].get("related_repo") == ["projectx"]

    calls.clear()
    st.run_start_step(
        "https://github.com/ynsr/workagent/issues/312",
        "",
        {"launch": True, "repo": "projectx", "related_repo": ["workagent"]},
        False,
        lambda *a, **k: {},
        lambda *a, **k: {},
    )
    assert calls and calls[0][1].get("repo") == str(wa)
    assert "related_repo" not in calls[0][1]

    # Jira issue keeps the template repo untouched
    calls.clear()
    st.run_start_step(
        "IPG-932",
        "",
        {"launch": True, "repo": "projectx"},
        False,
        lambda *a, **k: {},
        lambda *a, **k: {},
    )
    assert calls and calls[0][1].get("repo") == "projectx"

    # Unknown host-scoped repo with no matching registered repo keeps config so start reports the error
    calls.clear()
    st.run_start_step(
        "https://github.com/unknown/nonexistent/issues/1",
        "",
        {"launch": True, "repo": "projectx"},
        False,
        lambda *a, **k: {},
        lambda *a, **k: {},
    )
    assert calls and calls[0][1].get("repo") == "projectx"


def test_cleanup_step_failure_overrides_inner_harness_zero_exit(isolated_config, monkeypatch):
    """If an inner harness (e.g. auto-fix-tests/auto-sync) finalized the step run
    with state='finished', exit_code=0, a subsequent step failure must flip the
    step run row to failed and append the error detail (#326).
    """
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401
    import workagent.cli_flow as cli_mod
    from workagent import store_sqlite as sq
    from workagent.errors import HarnessError

    db = sq.db_path()
    sq.init_db(db)
    tpl = {
        "label": "c_fail",
        "name": "C Fail",
        "steps": [{"kind": "cleanup", "config": {"run_tests": True, "auto_fix_tests": True}}],
    }
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    monkeypatch.setattr("workagent.store.get_action", lambda l: {"label": l})
    monkeypatch.setattr("workagent.store.list_flows", lambda **k: [])
    from workagent import store
    store.record_link("github:o/r#324", {"repo": "/tmp/r", "branch": "feat/324", "worktree": "/tmp/wt-324"})
    monkeypatch.setattr(
        cli_mod,
        "_resolve_ref",
        lambda *a, **k: ("github:o/r#324", {"repo": "/tmp/r", "branch": "feat/324", "worktree": "/tmp/wt-324"}, {"kind": "issue"}),
    )

    captured_rid: list[int] = []

    def _fake_cleanup_step(*a, **k):
        from workagent.cli_harness import _ADOPT_RUN_ID
        rid = _ADOPT_RUN_ID.get()
        assert rid
        captured_rid.append(rid)
        # Simulate inner auto-fix-tests / auto-sync harness succeeding and closing the row.
        sq.finish_run(db, rid, "finished", exit_code=0)
        # Then post-harness check / retry / merge fails.
        raise HarnessError("tests still failing after auto-fix", exit_code=1)

    monkeypatch.setattr(cli_mod, "_run_cleanup_step", _fake_cleanup_step)
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "c_fail", "github:o/r#324"])
    assert res.exit_code == 1
    assert len(captured_rid) == 1

    row = sq.get_run(db, captured_rid[0], include_deleted_worktrees=True)
    assert row is not None
    assert row["command"] == "cleanup"
    assert row["session_type"] == "cleanup"
    assert row["state"] == "failed"
    assert row["exit_code"] == 1
    assert "tests still failing after auto-fix" in (row.get("output") or "")


def test_finish_step_run_preserves_waiting_user_response_and_existing_failure(isolated_config):
    """_finish_step_run must not clobber exit_code=2 (WAITING_USER_RESPONSE) or an existing failure (#326)."""
    from workagent import cli_flow_run as cfr
    from workagent import store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)

    wait_rid = sq.insert_run(db, "cleanup", ["github:o/r#1"], None, state="running", session_type="cleanup")
    sq.finish_run(db, wait_rid, "finished", exit_code=2)
    cfr._finish_step_run(wait_rid, 2, ["waiting for human"])
    wait_row = sq.get_run(db, wait_rid, include_deleted_worktrees=True)
    assert wait_row["state"] == "finished"
    assert wait_row["exit_code"] == 2

    fail_rid = sq.insert_run(db, "cleanup", ["github:o/r#2"], None, state="running", session_type="cleanup")
    sq.finish_run(db, fail_rid, "failed", exit_code=1)
    cfr._finish_step_run(fail_rid, 143, ["aborted later"])
    fail_row = sq.get_run(db, fail_rid, include_deleted_worktrees=True)
    assert fail_row["state"] == "failed"
    assert fail_row["exit_code"] == 1

    # Inner finish without an explicit exit_code (None) is still overridden on outer failure.
    assert "release" in sq.SESSION_TYPES
    rel_rid = sq.insert_run(db, "release", ["github:o/r#3"], None, state="running", session_type="release")
    sq.finish_run(db, rel_rid, "finished")
    cfr._finish_step_run(rel_rid, 1, ["outer release failure"])
    rel_row = sq.get_run(db, rel_rid, include_deleted_worktrees=True)
    assert rel_row["session_type"] == "release"
    assert rel_row["state"] == "failed"
    assert rel_row["exit_code"] == 1
    assert "outer release failure" in (rel_row.get("output") or "")


def test_start_step_picks_matching_repo_when_issue_has_multiple_worktrees(monkeypatch):
    """Issue #324: start step must recover the key matching config['repo']
    when the same Jira issue already has worktrees in other repos (instead of
    falling back to the stale wrong key from an unrelated repo)."""
    import workagent.cli_flow_steps as m
    import workagent.cli_start as s

    links = {
        "IPG-1163--branchless-rollback-docs@projectx": {
            "worktree": "/wt/projectx",
            "branch": "IPG-1163--branchless-rollback-docs",
            "repo": "/repos/projectx",
            "issue_url": "https://tribe.jibit.cloud/browse/IPG-1163",
        },
        "jira:IPG-1163@ap-ipg": {
            "worktree": "/wt/ap-ipg",
            "branch": "IPG-1163--ci-cd",
            "repo": "/repos/ap-ipg",
            "issue_url": "https://tribe.jibit.cloud/browse/IPG-1163",
        },
        "jira:IPG-1163@behpardakht-ipg": {
            "worktree": "/wt/behpardakht-ipg",
            "branch": "IPG-1163--ci-cd",
            "repo": "/repos/behpardakht-ipg",
            "issue_url": "https://tribe.jibit.cloud/browse/IPG-1163",
        },
    }
    repo_map = {
        "ap-ipg": "/repos/ap-ipg",
        "behpardakht-ipg": "/repos/behpardakht-ipg",
        "projectx": "/repos/projectx",
    }
    monkeypatch.setattr(s.start, "__wrapped__", lambda *a, **k: None)
    monkeypatch.setattr("workagent.store.load_links", lambda **k: dict(links))
    monkeypatch.setattr("workagent.repos.resolve_repo", lambda r, cwd=None: repo_map.get(r, r))

    out = m.run_start_step(
        "IPG-1163",
        "IPG-1163--branchless-rollback-docs@projectx",
        {"launch": True, "repo": "ap-ipg"},
        False,
        lambda *a, **k: {},
        lambda *a, **k: {},
    )
    assert out["key"] == "jira:IPG-1163@ap-ipg"
    assert out["status"] == "started"


def test_flow_run_ignores_mismatched_repo_worktree_before_start_step(tmp_path, monkeypatch):
    """Issue #324: when launching a flow with a start step targeting --repo ap-ipg,
    a pre-existing worktree for the same Jira issue in projectx must not be
    reused as the flow's initial worktree_ref (or stamped onto run rows)."""
    from typer.testing import CliRunner
    from workagent import cli_flow as cf
    from workagent import repos, store

    runner = CliRunner()
    ap_repo = tmp_path / "ap-ipg"
    px_repo = tmp_path / "projectx"
    ap_repo.mkdir()
    px_repo.mkdir()
    repos.register_repo("ap-ipg", ap_repo, tracker_key="jira:IPG")
    repos.register_repo("projectx", px_repo, tracker_key="jira:IPG")
    store.record_link(
        "IPG-1163--branchless-rollback-docs@projectx",
        {
            "issue": "IPG-1163",
            "worktree": str(px_repo),
            "branch": "IPG-1163--branchless-rollback-docs",
            "repo": str(px_repo),
            "issue_url": "https://tribe.jibit.cloud/browse/IPG-1163",
        },
    )
    store.create_template(
        label="issue_start_review_test_324",
        name="Issue Start Review Test 324",
        steps=[
            {"kind": "start", "execution_mode": "parallel", "config": {"repo": "ap-ipg"}},
            {"kind": "review", "execution_mode": "parallel", "config": {}},
        ],
    )

    seen: dict = {}

    def fake_start(ref, key, cfg, json_out):
        seen["start_key_in"] = key
        ap_wt = tmp_path / "wt-ap-ipg"
        ap_wt.mkdir()
        store.record_link(
            "jira:IPG-1163@ap-ipg",
            {
                "issue": "IPG-1163",
                "worktree": str(ap_wt),
                "branch": "IPG-1163--ci-cd",
                "repo": str(ap_repo),
                "issue_url": "https://tribe.jibit.cloud/browse/IPG-1163",
            },
        )
        return {"key": "jira:IPG-1163@ap-ipg", "status": "started"}

    def fake_review(key, cfg, fix, json_out):
        seen["review_key"] = key
        return {"key": key, "status": "reviewed"}

    monkeypatch.setattr(cf, "_run_start_step", fake_start)
    monkeypatch.setattr(cf, "_run_review_step", fake_review)

    res = runner.invoke(cf.app, ["flow", "run", "issue_start_review_test_324", "IPG-1163"])
    assert res.exit_code == 0, res.output
    assert seen["start_key_in"] == ""
    assert seen["review_key"] == "jira:IPG-1163@ap-ipg"
    flows = [f for f in store.list_flows() if f.get("template_label") == "issue_start_review_test_324"]
    assert flows and flows[-1]["worktree_ref"] == "jira:IPG-1163@ap-ipg"


def test_start_step_disambiguates_branch_keyed_worktree_via_list_branch(monkeypatch):
    """PR #325 review: exercise the resolve_worktree list branch when the
    matching repo row is branch-keyed (not matched by matching_issue_keys)."""
    import workagent.cli_flow_steps as m
    import workagent.cli_start as s

    links = {
        "IPG-1163--branchless-rollback-docs@projectx": {
            "worktree": "/wt/projectx",
            "branch": "IPG-1163--branchless-rollback-docs",
            "repo": "/repos/projectx",
            "issue_url": "https://tribe.jibit.cloud/browse/IPG-1163",
        },
        "IPG-1163--ci-cd@ap-ipg": {
            "worktree": "/wt/ap-ipg",
            "branch": "IPG-1163--ci-cd",
            "repo": "/repos/ap-ipg",
            "issue_url": "https://tribe.jibit.cloud/browse/IPG-1163",
        },
    }
    repo_map = {"ap-ipg": "/repos/ap-ipg", "projectx": "/repos/projectx"}
    monkeypatch.setattr(s.start, "__wrapped__", lambda *a, **k: None)
    monkeypatch.setattr("workagent.store.load_links", lambda **k: dict(links))
    monkeypatch.setattr("workagent.repos.resolve_repo", lambda r, cwd=None: repo_map.get(r, r))
    monkeypatch.setattr("workagent.refs.matching_issue_keys", lambda canon, l: [])
    monkeypatch.setattr(
        "workagent.worktrees.resolve_worktree",
        lambda ref, l: list(links.keys()),
    )

    out = m.run_start_step(
        "IPG-1163",
        "IPG-1163--branchless-rollback-docs@projectx",
        {"launch": True, "repo": "ap-ipg"},
        False,
        lambda *a, **k: {},
        lambda *a, **k: {},
    )
    assert out["key"] == "IPG-1163--ci-cd@ap-ipg"
    assert out["status"] == "started"


def test_start_step_clears_stale_cross_repo_key_on_zero_or_multiple_matches(monkeypatch):
    """PR #325 review: stale cross-repo key must be cleared when 0 or >1
    matching rows exist in want_repo."""
    import workagent.cli_flow_steps as m
    import workagent.cli_start as s

    repo_map = {"ap-ipg": "/repos/ap-ipg", "projectx": "/repos/projectx"}
    monkeypatch.setattr(s.start, "__wrapped__", lambda *a, **k: None)
    monkeypatch.setattr("workagent.repos.resolve_repo", lambda r, cwd=None: repo_map.get(r, r))

    # Case 1: 0 matches in want_repo
    links_zero = {
        "IPG-1163--branchless-rollback-docs@projectx": {
            "worktree": "/wt/projectx",
            "branch": "IPG-1163--branchless-rollback-docs",
            "repo": "/repos/projectx",
        },
    }
    monkeypatch.setattr("workagent.store.load_links", lambda **k: dict(links_zero))
    out_zero = m.run_start_step(
        "IPG-1163",
        "IPG-1163--branchless-rollback-docs@projectx",
        {"launch": True, "repo": "ap-ipg"},
        False,
        lambda *a, **k: {},
        lambda *a, **k: {},
    )
    assert out_zero["key"] == "IPG-1163"

    # Case 2: 2 live matches in want_repo
    links_multi = {
        **links_zero,
        "jira:IPG-1163@ap-ipg": {
            "worktree": "/wt/ap-ipg-1",
            "branch": "IPG-1163--one",
            "repo": "/repos/ap-ipg",
        },
        "IPG-1163--two@ap-ipg": {
            "worktree": "/wt/ap-ipg-2",
            "branch": "IPG-1163--two",
            "repo": "/repos/ap-ipg",
        },
    }
    monkeypatch.setattr("workagent.store.load_links", lambda **k: dict(links_multi))
    monkeypatch.setattr(
        "workagent.refs.matching_issue_keys",
        lambda canon, l: ["jira:IPG-1163@ap-ipg", "IPG-1163--two@ap-ipg"],
    )
    monkeypatch.setattr(
        "workagent.worktrees.resolve_worktree",
        lambda ref, l: list(links_multi.keys()),
    )
    out_multi = m.run_start_step(
        "IPG-1163",
        "IPG-1163--branchless-rollback-docs@projectx",
        {"launch": True, "repo": "ap-ipg"},
        False,
        lambda *a, **k: {},
        lambda *a, **k: {},
    )
    assert out_multi["key"] == "IPG-1163"


def test_entry_matches_repo_handles_repo_name_vs_path(monkeypatch):
    """PR #325 review: entry['repo'] stored as a registered repo name must
    match a path target (and vice versa) via repos.resolve_repo."""
    from workagent import cli_flow_util as fu

    repo_map = {"ap-ipg": "/repos/ap-ipg", "projectx": "/repos/projectx"}
    monkeypatch.setattr(
        "workagent.repos.resolve_repo",
        lambda r, cwd=None: repo_map.get(r, r),
    )
    assert fu.entry_matches_repo({"repo": "ap-ipg"}, "/repos/ap-ipg")
    assert fu.entry_matches_repo({"repo": "/repos/ap-ipg"}, "ap-ipg")
    assert not fu.entry_matches_repo({"repo": "projectx"}, "/repos/ap-ipg")


def test_flow_run_filters_ambiguous_cross_repo_worktrees_before_pick(tmp_path, monkeypatch):
    """PR #325 review: when 2+ worktrees already exist for the same Jira issue
    across repos, flow_run must filter by the start step's repo before
    pick_worktree instead of aborting with 'ambiguous ref'."""
    from typer.testing import CliRunner
    from workagent import cli_flow as cf
    from workagent import repos, store

    runner = CliRunner()
    ap_repo = tmp_path / "ap-ipg"
    px_repo = tmp_path / "projectx"
    bp_repo = tmp_path / "behpardakht-ipg"
    for d in (ap_repo, px_repo, bp_repo):
        d.mkdir()
    repos.register_repo("ap-ipg", ap_repo, tracker_key="jira:IPG")
    repos.register_repo("projectx", px_repo, tracker_key="jira:IPG")
    repos.register_repo("behpardakht-ipg", bp_repo, tracker_key="jira:IPG")

    store.record_link(
        "IPG-1163--branchless-rollback-docs@projectx",
        {
            "issue": "IPG-1163",
            "worktree": str(px_repo),
            "branch": "IPG-1163--branchless-rollback-docs",
            "repo": str(px_repo),
        },
    )
    store.record_link(
        "jira:IPG-1163@behpardakht-ipg",
        {
            "issue": "IPG-1163",
            "worktree": str(bp_repo),
            "branch": "IPG-1163--ci-cd",
            "repo": str(bp_repo),
        },
    )
    store.create_template(
        label="issue_ambig_325",
        name="Issue Ambig 325",
        steps=[
            {"kind": "start", "execution_mode": "parallel", "config": {"repo": "ap-ipg"}},
            {"kind": "review", "execution_mode": "parallel", "config": {}},
        ],
    )

    seen: dict = {}

    def fake_start(ref, key, cfg, json_out):
        seen["start_key_in"] = key
        ap_wt = tmp_path / "wt-ap-ipg"
        ap_wt.mkdir()
        store.record_link(
            "jira:IPG-1163@ap-ipg",
            {
                "issue": "IPG-1163",
                "worktree": str(ap_wt),
                "branch": "IPG-1163--ci-cd",
                "repo": str(ap_repo),
            },
        )
        return {"key": "jira:IPG-1163@ap-ipg", "status": "started"}

    def fake_review(key, cfg, fix, json_out):
        seen["review_key"] = key
        return {"key": key, "status": "reviewed"}

    monkeypatch.setattr(cf, "_run_start_step", fake_start)
    monkeypatch.setattr(cf, "_run_review_step", fake_review)

    res = runner.invoke(cf.app, ["flow", "run", "issue_ambig_325", "IPG-1163"])
    assert res.exit_code == 0, res.output
    assert seen["start_key_in"] == ""
    assert seen["review_key"] == "jira:IPG-1163@ap-ipg"


def test_resume_after_failed_step_clears_stale_step_results(monkeypatch):
    """Issue #328: resuming a failed flow strips stale failed entries from
    step_results immediately on status='running' and keeps step_results 1:1
    with effective_steps instead of accumulating duplicate retry entries."""
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401
    import workagent.cli_flow as cli_mod
    import json as _json

    tpl = {
        "label": "review_fix",
        "name": "Review Fix",
        "steps": [
            {"kind": "sync"},
            {"kind": "review"},
            {"kind": "fix_comments"},
            {"kind": "cleanup"},
        ],
    }
    monkeypatch.setattr("workagent.store.get_template", lambda l: tpl)
    existing = {
        "id": 378,
        "template_label": "review_fix",
        "worktree_ref": "wt-314",
        "repo_snapshot": {"repo": "r", "default_branch": "main", "release_branch": ""},
        "status": "failed",
        "current_step": 0,
        "effective_steps": tpl["steps"],
        "step_results": [{"kind": "sync", "status": "failed", "detail": "conflict"}],
    }
    monkeypatch.setattr("workagent.store.get_flow", lambda fid, **k: existing)
    updates: list[dict] = []

    def _update(fid, **fields):
        snap = {k: (list(v) if isinstance(v, list) else v) for k, v in fields.items()}
        updates.append({"fid": fid, **snap})
        return {**existing, **snap}

    monkeypatch.setattr("workagent.store.update_flow", _update)
    monkeypatch.setattr("workagent.store.get_flow", lambda fid, **k: {**existing, **(updates[-1] if updates else {})})
    monkeypatch.setattr(cli_mod, "_resolve_ref", lambda *a, **k: ("wt-314", {"worktree": "/tmp/wt", "repo": "r", "branch": "b", "active": 1}, None))
    monkeypatch.setattr(cli_mod, "_run_sync_step", lambda *a, **k: {"status": "synced"})
    monkeypatch.setattr(cli_mod, "_run_review_step", lambda *a, **k: {"status": "reviewed"})
    monkeypatch.setattr(cli_mod, "_run_cleanup_step", lambda *a, **k: {"status": "cleaned"})
    monkeypatch.setattr(cli_mod, "_tag_flow_run", lambda *a, **k: None)

    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["flow", "run", "--resume", "378", "--json"])
    assert res.exit_code == 0, res.output
    assert _json.loads(res.stdout) == {"flow": 378, "status": "done", "steps": 4}

    running_updates = [u for u in updates if u.get("status") == "running"]
    assert running_updates, "expected status='running' update on resume"
    assert running_updates[0]["step_results"] == []

    done = [u for u in updates if u.get("status") == "done"][-1]
    assert [(r["kind"], r["status"]) for r in done["step_results"]] == [
        ("sync", "ok"),
        ("review", "ok"),
        ("fix_comments", "ok"),
        ("cleanup", "ok"),
    ]
