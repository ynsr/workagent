"""Flow store tests (Task 1 TDD)."""
from __future__ import annotations

import json

import pytest

from workagent.errors import HarnessError


def _rejects(steps, needle, **kwargs):
    from workagent import store_flows as sf
    try:
        sf.validate_template(steps, **kwargs)
    except HarnessError as e:
        assert e.exit_code == 2, f"expected exit 2, got {e.exit_code}"
        assert needle in str(e), f"{needle!r} not in {e}"
    else:
        raise AssertionError(f"expected validate_template to reject {steps!r}")


def test_validate_template_rejects_review_cleanup_without_fix(tmp_path):
    from workagent import store_flows as sf
    # Default (then_fix_comments omitted => True) and explicit True are allowed.
    ok_default = sf.validate_template([{"kind": "review"}, {"kind": "cleanup"}])
    assert [s["kind"] for s in ok_default] == ["review", "cleanup"]
    ok_explicit = sf.validate_template([
        {"kind": "review", "config": {"then_fix_comments": True}},
        {"kind": "cleanup"},
    ])
    assert [s["kind"] for s in ok_explicit] == ["review", "cleanup"]
    # Non-boolean then_fix_comments (e.g. string "false") is rejected.
    _rejects([{"kind": "review", "config": {"then_fix_comments": "false"}},
              {"kind": "cleanup"}],
             "must be a boolean")
    # Explicit then_fix_comments=False without a fix_comments step is rejected.
    steps = [{"kind": "review", "config": {"then_fix_comments": False}},
             {"kind": "cleanup"}]
    try:
        sf.validate_template(steps)
    except Exception as e:
        assert "fix_comments" in str(e)
    else:
        raise AssertionError("expected validate_template to reject")


def test_validate_template_ordering_matrix(tmp_path):
    _rejects([{"kind": "start"}, {"kind": "release"},
              {"kind": "cleanup"}], "release")
    _rejects([{"kind": "start"}, {"kind": "release"}], "cleanup")
    _rejects([{"kind": "frobnicate"}, {"kind": "cleanup"}], "unknown step kind")
    _rejects([{"kind": "start"}, {"kind": "release"},
              {"kind": "cleanup"}, {"kind": "release"}], "at most one")


def test_validate_template_allows_late_and_multiple_starts(tmp_path):
    from workagent import store_flows as sf
    steps = [{"kind": "review"}, {"kind": "start"},
             {"kind": "start", "config": {"plan": True}}]
    norm = sf.validate_template(steps)
    assert [s["kind"] for s in norm] == ["review", "start", "start"]
    assert norm[2]["config"] == {"plan": True}


def test_validate_template_rejects_start_after_cleanup(tmp_path):
    """A start after teardown would revive a closed issue (issue #109)."""
    from workagent import store_flows as sf
    _rejects([{"kind": "start"}, {"kind": "cleanup"},
              {"kind": "start"}], "start")
    _rejects([{"kind": "start"}, {"kind": "cleanup"},
              {"kind": "start"}, {"kind": "cleanup"}], "start")
    ok = sf.validate_template([{"kind": "sync"}, {"kind": "start"},
                               {"kind": "cleanup"}])
    assert [s["kind"] for s in ok] == ["sync", "start", "cleanup"]


def test_compose_chains_rejects_starts_after_cleanup(tmp_path):
    """Composing two cleanup-ending templates keeps the teardown last."""
    import pytest
    from workagent import store_flows as sf
    from workagent.errors import HarnessError
    with pytest.raises(HarnessError) as ei:
        sf.compose_chains([("a", [{"kind": "start"}, {"kind": "cleanup"}]),
                           ("b", [{"kind": "start"}, {"kind": "cleanup"}])])
    assert "start" in str(ei.value)


def test_validate_template_action_rules(tmp_path):
    _rejects([{"kind": "start"}, {"kind": "cleanup"},
              {"kind": "action", "action_label": "x"}], "action")
    _rejects([{"kind": "start"}, {"kind": "action"},
              {"kind": "cleanup"}], "action_label")
    _rejects([{"kind": "start"}, {"kind": "action", "action_label": "Nope!"},
              {"kind": "cleanup"}], "action_label")
    _rejects([{"kind": "start"},
              {"kind": "action", "action_label": "nope"},
              {"kind": "cleanup"}], "nope", get_action=lambda label: None)


def test_validate_template_rejects_banned_flags(tmp_path):
    from workagent import store_flows as sf
    ok = sf.validate_template([{"kind": "review", "config": {"then_fix_comments": True}},
                               {"kind": "fix_comments"}, {"kind": "cleanup"}])
    assert [s["kind"] for s in ok] == ["review", "fix_comments", "cleanup"]
    _rejects([{"kind": "start"},
              {"kind": "cleanup", "config": {"hard_delete": True}}],
             "hard_delete")
    _rejects([{"kind": "start"},
              {"kind": "cleanup", "config": {"flags": "--no-squash"}}],
             "no-squash")


def test_validate_template_accepts_valid_chains(tmp_path):
    from workagent import store_flows as sf
    ok = sf.validate_template([{"kind": "start"}, {"kind": "cleanup"}])
    assert [s["kind"] for s in ok] == ["start", "cleanup"]
    assert ok[0]["config"] == {}
    ok = sf.validate_template(json.dumps([
        {"kind": "start"}, {"kind": "review"}, {"kind": "fix_comments"},
        {"kind": "action", "action_label": "lint"},
        {"kind": "sync"}, {"kind": "cleanup"}, {"kind": "release"}]),
        get_action=lambda label: {"label": label})
    assert [s["kind"] for s in ok] == [
        "start", "review", "fix_comments", "action",
        "sync", "cleanup", "release"]
    assert ok[3]["action_label"] == "lint"


def test_validate_template_prodtest_plan_rules(tmp_path):
    from workagent import store_flows as sf
    # prodtest_plan must come before cleanup.
    _rejects([{"kind": "start"}, {"kind": "cleanup"},
              {"kind": "prodtest_plan"}], "prodtest_plan")
    ok = sf.validate_template(
        [{"kind": "start"}, {"kind": "prodtest_plan"}, {"kind": "cleanup"}])
    assert [s["kind"] for s in ok] == ["start", "prodtest_plan", "cleanup"]


def test_validate_template_cleanup_merge_only(tmp_path):
    from workagent import store_flows as sf
    # merge_only selects merge-PR-only mode — not a banned override.
    ok = sf.validate_template(
        [{"kind": "start"},
         {"kind": "cleanup", "config": {"merge_only": True}}])
    assert ok[1]["config"] == {"merge_only": True}
    # Other hard-delete/no-squash overrides stay banned.
    _rejects([{"kind": "start"},
              {"kind": "cleanup", "config": {"hard_delete": True}}],
             "hard_delete")


def test_validate_template_action_without_cleanup(tmp_path):
    from workagent import store_flows as sf
    ok = sf.validate_template(
        [{"kind": "start"}, {"kind": "action", "action_label": "lint"}],
        get_action=lambda label: {"label": label})
    assert [s["kind"] for s in ok] == ["start", "action"]


def test_validate_template_action_without_start(tmp_path):
    from workagent import store_flows as sf
    ok = sf.validate_template(
        [{"kind": "action", "action_label": "lint"}],
        get_action=lambda label: {"label": label})
    assert [s["kind"] for s in ok] == ["action"]
    assert ok[0]["action_label"] == "lint"

def test_template_crud_round_trip(tmp_path, monkeypatch):
    from workagent import store_flows as sf
    db = tmp_path / "state.db"
    monkeypatch.setattr("workagent.store_sqlite.db_path", lambda: db)
    row = sf.create_template(db, name="End to End",
                             steps=json.dumps([{"kind": "start"}, {"kind": "cleanup"}]))
    assert row["label"] == "end_to_end"
    assert sf.get_template(db, "end_to_end")["name"] == "End to End"
    assert sf.list_templates(db)[0]["label"] == "end_to_end"
    upd = sf.update_template(db, "end_to_end", name="E2E")
    assert upd["name"] == "E2E"
    sf.delete_template(db, "end_to_end")
    assert sf.get_template(db, "end_to_end") is None


def test_flow_crud_round_trip(tmp_path, monkeypatch):
    from workagent import store_flows as sf
    db = tmp_path / "state.db"
    monkeypatch.setattr("workagent.store_sqlite.db_path", lambda: db)
    sf.create_template(db, name="End to End",
                       steps=json.dumps([{"kind": "start"}, {"kind": "cleanup"}]))
    flow = sf.create_flow(db, template_label="end_to_end")
    assert flow["status"] == "pending"
    assert flow["current_step"] == 0
    assert flow["step_results"] == []
    assert sf.get_flow(db, flow["id"])["template_label"] == "end_to_end"
    assert len(sf.list_flows(db)) == 1
    upd = sf.update_flow(db, flow["id"], status="running", current_step=1)
    assert upd["status"] == "running"
    assert upd["current_step"] == 1
    with pytest.raises(HarnessError) as ei:
        sf.update_flow(db, flow["id"], status="bogus")
    assert ei.value.exit_code == 2
    with pytest.raises(HarnessError) as ei:
        sf.update_flow(db, 99999, status="done")
    assert ei.value.exit_code == 2


def test_template_rename_ok_and_retargets_flows(tmp_path, monkeypatch):
    from workagent import store_flows as sf
    db = tmp_path / "state.db"
    monkeypatch.setattr("workagent.store_sqlite.db_path", lambda: db)
    sf.create_template(db, name="End to End",
                       steps=json.dumps([{"kind": "start"}, {"kind": "cleanup"}]))
    sf.create_flow(db, template_label="end_to_end")
    renamed = sf.update_template(db, "end_to_end", new_label="e2e_v2")
    assert renamed["label"] == "e2e_v2"
    assert sf.get_template(db, "end_to_end") is None
    assert sf.get_template(db, "e2e_v2")["name"] == "End to End"
    assert all(f["template_label"] == "e2e_v2" for f in sf.list_flows(db))


def test_template_rename_collision_rejected(tmp_path, monkeypatch):
    from workagent import store_flows as sf
    db = tmp_path / "state.db"
    monkeypatch.setattr("workagent.store_sqlite.db_path", lambda: db)
    sf.create_template(db, name="One",
                       steps=json.dumps([{"kind": "start"}, {"kind": "cleanup"}]))
    sf.create_template(db, name="Two",
                       steps=json.dumps([{"kind": "start"}, {"kind": "cleanup"}]))
    with pytest.raises(HarnessError) as ei:
        sf.update_template(db, "one", new_label="two")
    assert ei.value.exit_code == 2
    assert "two" in str(ei.value)

def test_template_row_parses_parent_labels_default(tmp_path, monkeypatch):
    from workagent import store_flows as sf
    db = tmp_path / "state.db"
    monkeypatch.setattr("workagent.store_sqlite.db_path", lambda: db)
    row = sf.create_template(db, name="T", label="t", steps='[{"kind": "sync"}]')
    assert row["parent_labels"] == []

def test_compose_chains_preserves_starts(tmp_path, monkeypatch):
    from workagent import store_flows as sf
    a = [{"kind": "start"}, {"kind": "sync"}]
    b = [{"kind": "start"}, {"kind": "cleanup"}]
    merged, parents = sf.compose_chains([("a", a), ("b", b)])
    assert [s["kind"] for s in merged] == ["start", "sync", "start", "cleanup"]
    assert parents == ["a", "b"]


def test_compose_chains_index_mapped_error(tmp_path, monkeypatch):
    from workagent import store_flows as sf
    from workagent.errors import HarnessError
    import pytest
    with pytest.raises(HarnessError) as ei:
        sf.compose_chains([("a", [{"kind": "sync"}]),
                           ("b", [{"kind": "release"}])])
    assert "b:1" in str(ei.value)


def test_action_rename_rewrites_template_steps(tmp_path, monkeypatch):
    from workagent import store, store_sqlite as sq
    db = tmp_path / "state.db"
    monkeypatch.setattr("workagent.store_sqlite.db_path", lambda: db)
    sq.init_db(db)
    store.create_action(name="Lint", label="lint", prompt="lint it")
    store.create_template(name="Pipe",
                          steps=json.dumps([{"kind": "start"},
                                            {"kind": "action", "action_label": "lint"},
                                            {"kind": "cleanup"}]))
    row = store.update_action("lint", new_label="lint_v2")
    assert row["label"] == "lint_v2"
    tpl = store.get_template("pipe")
    assert tpl["steps"][1]["action_label"] == "lint_v2"


def test_action_rename_retargets_overlay_keys(tmp_path, monkeypatch):
    from workagent import store, store_sqlite as sq, store_trackers as st
    db = tmp_path / "state.db"
    monkeypatch.setattr("workagent.store_sqlite.db_path", lambda: db)
    sq.init_db(db)
    st.register_repo_row(db, "r", "/x", "jira:A", remote="", tool="",
                         overlay_buttons={"action:lint": False})
    store.create_action(name="Lint", label="lint", prompt="lint it")
    store.update_action("lint", new_label="lint_v2")
    assert st.load_repos(db)["r"]["overlay_buttons"] == {"action:lint_v2": False}


def test_action_delete_prunes_overlay_keys(tmp_path, monkeypatch):
    from workagent import store, store_sqlite as sq, store_trackers as st
    db = tmp_path / "state.db"
    monkeypatch.setattr("workagent.store_sqlite.db_path", lambda: db)
    sq.init_db(db)
    st.register_repo_row(db, "r", "/x", "jira:A", remote="", tool="",
                         overlay_buttons={"action:lint": False, "sync": True})
    store.create_action(name="Lint", label="lint", prompt="lint it")
    store.delete_action("lint")
    assert st.load_repos(db)["r"]["overlay_buttons"] == {"sync": True}


def test_template_rename_retargets_and_delete_prunes_overlay_keys(tmp_path, monkeypatch):
    from workagent import store, store_sqlite as sq, store_trackers as st
    db = tmp_path / "state.db"
    monkeypatch.setattr("workagent.store_sqlite.db_path", lambda: db)
    sq.init_db(db)
    st.register_repo_row(db, "r", "/x", "jira:A", remote="", tool="",
                         overlay_buttons={"flow:pipe": False})
    store.create_template(name="Pipe", steps=json.dumps([{"kind": "start"}]))
    store.update_template("pipe", new_label="pipe_v2")
    assert st.load_repos(db)["r"]["overlay_buttons"] == {"flow:pipe_v2": False}
    store.delete_template("pipe_v2")
    assert st.load_repos(db)["r"]["overlay_buttons"] == {}

def test_template_display_columns(tmp_path):
    from workagent import store_flows as sf, store_sqlite as sq
    db = tmp_path / "state.db"
    sq.init_db(db)
    row = sf.create_template(db, name="Full", steps=[{"kind": "cleanup"}],
                             protected=True, sort_order=3,
                             dedicated_top_bar=True, dedicated_overlay=True)
    assert row["protected"] is True
    assert row["sort_order"] == 3
    assert row["dedicated_top_bar"] is True
    assert row["dedicated_overlay"] is True
    got = sf.get_template(db, row["label"])
    assert got is not None and got["run_immediately"] is False


def test_template_run_immediately_round_trip(tmp_path):
    from workagent import store_flows as sf
    from workagent import store_sqlite as sq
    db = tmp_path / "state.db"
    sq.init_db(db)
    row = sf.create_template(db, name="Quick Flow", steps=[{"kind": "cleanup"}], run_immediately=True)
    assert row["run_immediately"] is True
    assert sf.get_template(db, row["label"])["run_immediately"] is True
    updated = sf.update_template(db, row["label"], run_immediately=False)
    assert updated["run_immediately"] is False

def test_templates_ordered_by_sort_order(tmp_path):
    from workagent import store_flows as sf
    from workagent import store_sqlite as sq
    db = tmp_path / "state.db"
    sq.init_db(db)
    sf.create_template(db, name="Second", steps=[{"kind": "cleanup"}], sort_order=2)
    sf.create_template(db, name="First", steps=[{"kind": "cleanup"}], sort_order=1)
    labels = [r["label"] for r in sf.list_templates(db)]
    assert labels == ["first", "second"]


def test_release_step_rejects_bad_checks():
    import pytest
    from workagent import store_flows as sf
    from workagent.errors import HarnessError
    with pytest.raises(HarnessError):
        sf.validate_template([{"kind": "cleanup"}, {"kind": "release", "config": {"checks": "all"}}])
    with pytest.raises(HarnessError):
        sf.validate_template([{"kind": "cleanup"}, {"kind": "release", "config": {"diff": "local2"}}])
    ok = sf.validate_template([{"kind": "cleanup"}, {"kind": "release", "config": {"checks": "both", "diff": "local"}}])
    assert ok[-1]["config"] == {"checks": "both", "diff": "local"}


def test_template_category_round_trip(tmp_path):
    from workagent import store_flows as sf
    from workagent import store_sqlite as sq
    db = tmp_path / "state.db"
    sq.init_db(db)
    row = sf.create_template(db, name="Msg flow", steps=[{"kind": "cleanup"}], category="message")
    assert row["category"] == "message"
    assert sf.get_template(db, row["label"])["category"] == "message"


def test_template_category_rejects_bad_value(tmp_path):
    from workagent import store_flows as sf
    from workagent import store_sqlite as sq
    from workagent.errors import HarnessError
    db = tmp_path / "state.db"
    sq.init_db(db)
    try:
        sf.create_template(db, name="X", steps=[{"kind": "cleanup"}], category="sms")
    except HarnessError as e:
        assert e.exit_code == 2
    else:
        raise AssertionError("expected HarnessError")

def test_execution_mode_defaults(tmp_path):
    from workagent import store_flows as sf
    ok = sf.validate_template([{"kind": "start"}, {"kind": "sync"}, {"kind": "cleanup"}])
    assert [s["execution_mode"] for s in ok] == ["parallel", "sequential", "sequential"]


def test_execution_mode_parallel_allowed(tmp_path):
    from workagent import store_flows as sf
    ok = sf.validate_template(
        [{"kind": "start", "execution_mode": "sequential"},
         {"kind": "review", "execution_mode": "parallel"},
         {"kind": "fix_comments"}, {"kind": "cleanup"}])
    assert ok[0]["execution_mode"] == "sequential"
    assert ok[1]["execution_mode"] == "parallel"
    assert ok[3]["execution_mode"] == "sequential"


def test_execution_mode_rejects_unknown_and_forced_sequential():
    _rejects([{"kind": "review", "execution_mode": "sometimes"},
              {"kind": "fix_comments"}, {"kind": "cleanup"}], "execution_mode")
    _rejects([{"kind": "review", "execution_mode": "parallel"},
              {"kind": "fix_comments"},
              {"kind": "cleanup", "execution_mode": "parallel"}],
             "sequentially")
    _rejects([{"kind": "review"}, {"kind": "fix_comments"},
              {"kind": "cleanup"},
              {"kind": "release", "execution_mode": "parallel"}],
             "sequentially")

def test_execution_mode_case_insensitive(tmp_path):
    from workagent import store_flows as sf
    ok = sf.validate_template(
        [{"kind": "start"}, {"kind": "review", "execution_mode": "Parallel"},
         {"kind": "fix_comments"}, {"kind": "cleanup"}])
    assert ok[0]["execution_mode"] == "parallel"
    assert ok[1]["execution_mode"] == "parallel"


def test_execution_mode_survives_template_round_trip(tmp_path, monkeypatch):
    from workagent import store_flows as sf
    db = tmp_path / "state.db"
    monkeypatch.setattr("workagent.store_sqlite.db_path", lambda: db)
    sf.create_template(db, name="Modes",
                       steps=[{"kind": "start"},
                              {"kind": "review", "execution_mode": "Parallel"},
                              {"kind": "fix_comments"}, {"kind": "cleanup"}])
    row = sf.get_template(db, "modes")
    assert [s["execution_mode"] for s in row["steps"]] == [
        "parallel", "parallel", "sequential", "sequential"]


def test_template_default_harness_model_effort_round_trip(tmp_path, monkeypatch):
    from workagent import store_flows as sf
    db = tmp_path / "state.db"
    monkeypatch.setattr("workagent.store_sqlite.db_path", lambda: db)
    sf.create_template(
        db, name="Defaults",
        steps=[{"kind": "start"}],
        default_harness="omp",
        default_model="claude-sonnet",
        default_effort="high",
    )
    row = sf.get_template(db, "defaults")
    assert row["default_harness"] == "omp"
    assert row["default_model"] == "claude-sonnet"
    assert row["default_effort"] == "high"

    updated = sf.update_template(
        db, "defaults",
        default_harness="agy",
        default_model="",
        default_effort="medium",
    )
    assert updated["default_harness"] == "agy"
    assert updated["default_model"] == ""
    assert updated["default_effort"] == "medium"


def test_migrate_flow_step_defaults_backfills_templates_and_flows(tmp_path):
    """Issue #227: existing steps without explicit harness/model/effort get use_flow_default=True."""
    import json
    from workagent import store_flows as sf, store_sqlite as sq

    db = tmp_path / "state.db"
    sq.init_db(db)

    raw_steps = [
        {"kind": "start", "execution_mode": "parallel", "config": {"repo": "proj"}},
        {"kind": "review", "execution_mode": "sequential", "config": {"harness": "omp"}},
        {"kind": "fix_comments", "execution_mode": "sequential", "config": {"model": "gemini-pro"}},
        {"kind": "sync", "execution_mode": "sequential", "config": {"effort": "high"}},
        {"kind": "prodtest_plan", "execution_mode": "sequential", "config": {"use_flow_default": False}},
        {"kind": "cleanup", "execution_mode": "sequential", "config": {}},
        {"kind": "release", "execution_mode": "sequential", "config": {}},
    ]
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO flow_templates (label, name, steps, created_at, modified_at) "
            "VALUES (?, ?, ?, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
            ("legacy_tpl", "Legacy", json.dumps(raw_steps)),
        )
        conn.execute(
            "INSERT INTO flows (template_label, worktree_ref, repo_snapshot, status, current_step, "
            "step_results, effective_steps, created_at, modified_at) "
            "VALUES (?, '', '{}', 'paused', 0, '[]', ?, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
            ("legacy_tpl", json.dumps(raw_steps)),
        )
        # Clear init cache so init_db runs migrations against the seeded rows.
        sq._INIT_CACHE.clear()

    sq.init_db(db)

    tpl = sf.get_template(db, "legacy_tpl")
    assert tpl is not None
    steps = tpl["steps"]
    # start had no harness/model/effort -> backfilled
    assert steps[0]["config"] == {"repo": "proj", "use_flow_default": True}
    # review/fix_comments/sync had explicit harness/model/effort -> untouched
    assert steps[1]["config"] == {"harness": "omp"}
    assert steps[2]["config"] == {"model": "gemini-pro"}
    assert steps[3]["config"] == {"effort": "high"}
    # prodtest_plan explicitly opted out (use_flow_default=False) -> untouched
    assert steps[4]["config"] == {"use_flow_default": False}
    # cleanup/release are non-harness steps -> untouched
    assert steps[5]["config"] == {}
    assert steps[6]["config"] == {}

    flows = sf.list_flows(db)
    assert len(flows) == 1
    eff = flows[0]["effective_steps"]
    assert eff[0]["config"] == {"repo": "proj", "use_flow_default": True}
    assert eff[1]["config"] == {"harness": "omp"}
    assert eff[4]["config"] == {"use_flow_default": False}
    assert eff[5]["config"] == {}

    # Idempotent: re-running migration does not alter rows.
    sq._INIT_CACHE.clear()
    sq.init_db(db)
    tpl_again = sf.get_template(db, "legacy_tpl")
    assert tpl_again["steps"] == steps


def test_flow_prodtest_run_step_ordering_and_mode_validation():
    """Issue #316: prodtest_run must follow release, be sequential-only, and appear at most once."""
    from workagent import store_flows as sf
    from workagent.errors import HarnessError

    valid = sf.validate_template([
        {"kind": "cleanup"},
        {"kind": "release"},
        {"kind": "prodtest_run", "config": {"fix_mode": "report-only", "deploy_timeout": "20m"}},
    ])
    assert [s["kind"] for s in valid] == ["cleanup", "release", "prodtest_run"]
    assert valid[2]["execution_mode"] == "sequential"

    # Reject parallel execution_mode
    with pytest.raises(HarnessError, match="sequential"):
        sf.validate_template([
            {"kind": "cleanup"},
            {"kind": "release"},
            {"kind": "prodtest_run", "execution_mode": "parallel"},
        ])

    # Reject without preceding release
    with pytest.raises(HarnessError, match="release"):
        sf.validate_template([
            {"kind": "cleanup"},
            {"kind": "prodtest_run"},
        ])

    # Reject duplicate prodtest_run
    with pytest.raises(HarnessError, match="prodtest_run"):
        sf.validate_template([
            {"kind": "cleanup"},
            {"kind": "release"},
            {"kind": "prodtest_run"},
            {"kind": "prodtest_run"},
        ])

    # Reject steps after prodtest_run
    with pytest.raises(HarnessError, match="last|after"):
        sf.validate_template([
            {"kind": "cleanup"},
            {"kind": "release"},
            {"kind": "prodtest_run"},
            {"kind": "sync"},
        ])

