"""Issues #62/#84/#308: AI-suggested MynaUI registry icon — parse/validate, icon column, migration, CLI guard, registry prompt + used-icons avoidance."""

import pytest


def test_parse_suggested_icon_bare_token():
    from workagent import suggest_icon as si
    assert si.parse_suggested_icon("Rocket") == "Rocket"


def test_parse_suggested_icon_case_insensitive():
    from workagent import suggest_icon as si
    assert si.parse_suggested_icon("  rocket  ") == "Rocket"


def test_parse_suggested_icon_json_last_line():
    from workagent import suggest_icon as si
    text = 'thinking...\n{"icon": "Rocket"}'
    assert si.parse_suggested_icon(text) == "Rocket"


def test_parse_suggested_icon_garbage_returns_none():
    from workagent import suggest_icon as si
    assert si.parse_suggested_icon("not-an-icon-xyz-123") is None
    assert si.parse_suggested_icon("") is None
    assert si.parse_suggested_icon("   \n  ") is None


def test_validate_suggested_icon_accepts_and_rejects():
    from workagent import suggest_icon as si
    from workagent.errors import HarnessError
    assert si.validate_suggested_icon("Rocket") == "Rocket"
    with pytest.raises(HarnessError):
        si.validate_suggested_icon(None)


def test_template_icon_round_trip_defaults_zap(tmp_path):
    from workagent import store_flows as sf
    from workagent import store_sqlite as sq
    db = tmp_path / "state.db"
    sq.init_db(db)
    row = sf.create_template(db, name="Icon Flow", steps=[{"kind": "cleanup"}])
    assert row["icon"] == "Zap"
    updated = sf.update_template(db, row["label"], icon="Rocket")
    assert updated["icon"] == "Rocket"
    assert sf.get_template(db, row["label"])["icon"] == "Rocket"


def test_template_icon_rejects_bad_identifier(tmp_path):
    from workagent import store_flows as sf
    from workagent import store_sqlite as sq
    from workagent.errors import HarnessError
    db = tmp_path / "state.db"
    sq.init_db(db)
    with pytest.raises(HarnessError):
        sf.create_template(db, name="Bad Icon", steps=[{"kind": "cleanup"}],
                           icon="not an icon!")


def test_flow_template_icon_migration_backfills_zap(tmp_path):
    import sqlite3
    from workagent import store_sqlite as sq
    db = tmp_path / "state.db"
    sq.init_db(db)
    conn = sqlite3.connect(db)
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(flow_templates)")}
        assert "icon" in cols
        conn.execute(
            "INSERT INTO flow_templates (label, name, steps, pre_execution, post_execution,"
            " parent_labels, protected, sort_order, dedicated_top_bar, dedicated_overlay,"
            " category, run_immediately, created_at, modified_at)"
            " VALUES ('legacy', 'Legacy', '[]', '', '', '[]', 0, 0, 0, 0,"
            " 'worktree', 0, 't', 't')")
        conn.commit()
    finally:
        conn.close()
    sq.init_db(db)
    conn = sqlite3.connect(db)
    try:
        val = conn.execute("SELECT icon FROM flow_templates WHERE label='legacy'").fetchone()[0]
    finally:
        conn.close()
    assert val == "Zap"


def test_template_add_requires_steps_cli():
    from typer.testing import CliRunner
    import workagent.cli  # noqa: F401  (register commands)
    import workagent.cli_flow as cli_mod
    runner = CliRunner()
    result = runner.invoke(cli_mod.app, ["flow", "template", "add", "--name", "NoSteps"])
    assert result.exit_code == 2, result.output
    assert "at least one step" in result.output

def test_parse_suggested_icon_legacy_alias():
    from workagent import suggest_icon as si
    assert si.parse_suggested_icon("Wand2") == "WandSparkles"
    assert si.parse_suggested_icon("wand2") == "WandSparkles"


def test_suggest_prompt_lists_mynaui_registry_set():
    import re
    from pathlib import Path
    from workagent import suggest_icon as si

    action_icons_ts = (
        Path(__file__).resolve().parent.parent
        / "web"
        / "src"
        / "components"
        / "ui"
        / "action-icons.ts"
    ).read_text(encoding="utf-8")
    block = action_icons_ts.split("export const ACTION_ICON_REGISTRY", 1)[1].split("}", 1)[0]
    frontend_keys = re.findall(r"^\s+([A-Za-z0-9_]+),\s*$", block, flags=re.MULTILINE)
    assert len(frontend_keys) == 83
    assert set(si.SUGGEST_ICON_CHOICES) == set(frontend_keys)
    assert len(si.SUGGEST_ICON_CHOICES) == 83
    assert "AlarmClock" not in si.SUGGEST_ICON_CHOICES
    assert si.parse_suggested_icon("AlarmClock") is None

    prompt = si.suggest_prompt(kind="custom action", name="N", label="l",
                               prompt="p", steps="", pre="", post="")
    for name in ("Rocket", "Zap", "WandSparkles"):
        assert name in prompt
    assert "Lucide" not in prompt
    assert "MynaUI" in prompt
    assert "do NOT suggest" not in prompt


def test_suggest_prompt_warns_about_used_icons():
    from workagent import suggest_icon as si
    prompt = si.suggest_prompt(kind="flow template", name="N", label="l",
                               prompt="", steps="[]", pre="", post="",
                               used=["Rocket", "Zap"])
    assert "do NOT suggest" in prompt
    assert "Rocket" in prompt and "Zap" in prompt


def test_used_icons_collects_both_stores_and_excludes_current(tmp_path):
    from workagent import suggest_icon as si
    from workagent import store_custom_actions as ca
    from workagent import store_flows as sf
    from workagent import store_sqlite as sq
    import workagent.store as store
    db = tmp_path / "state.db"
    sq.init_db(db)
    monkey_db = sq.db_path
    sq.db_path = lambda: db
    try:
        ca.create_action(db, name="Lint", icon="Rocket", prompt="lint it")
        sf.create_template(db, name="Flow", steps=[{"kind": "cleanup"}], icon="Zap")
        assert si.used_icons() == ["Rocket", "Zap"]
        assert si.used_icons(exclude_label="lint", exclude_kind="action") == ["Zap"]
        assert si.used_icons(exclude_label="flow", exclude_kind="flow") == ["Rocket"]
    finally:
        sq.db_path = monkey_db


def test_used_icons_never_raises():
    from workagent import suggest_icon as si
    import workagent.store as store
    orig = store.list_actions
    store.list_actions = lambda: (_ for _ in ()).throw(RuntimeError("boom"))
    try:
        assert si.used_icons() == []
    finally:
        store.list_actions = orig

def test_suggest_prompt_dedups_used_case_insensitively():
    from workagent import suggest_icon as si
    prompt = si.suggest_prompt(kind="custom action", name="N", label="l",
                               prompt="", steps="", pre="", post="",
                               used=["Rocket", "rocket", "  ZAP ", "Zap"])
    taken_segment = prompt.split("do NOT suggest")[1].split("Valid choices")[0]
    assert taken_segment.count("Rocket") == 1
    assert taken_segment.count("ZAP") == 1


def test_union_used_icons_merges_explicit_and_store(tmp_path, monkeypatch):
    from workagent import suggest_icon as si
    monkeypatch.setattr(si, "used_icons",
                        lambda *, exclude_label="", exclude_kind="": ["Rocket", "rocket"])
    assert si.union_used_icons(["Zap", "zap", "Rocket"],
                               exclude_label="x",
                               exclude_kind="action") == ["Rocket", "Zap"]


def test_suggest_icon_agy_harness(tmp_path, monkeypatch):
    from workagent import suggest_icon as si
    from workagent import backend
    calls = []

    def fake_launch(harness, prompt, workdir, no_tty, extra_args=None,
                    env_file=None, watch=None, timeout_s=None,
                    session_file=None, on_conversation_id=None):
        calls.append({
            "harness": harness,
            "workdir": workdir,
            "session_file": session_file,
            "extra_args": extra_args,
        })
        if session_file:
            from pathlib import Path
            p = Path(session_file)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text('{"event": "result", "result": {"response": "Rocket"}}\n', encoding="utf-8")
        return 0

    monkeypatch.setattr(backend, "launch", fake_launch)
    res = si.run_suggest_icon("suggest an icon", harness="agy")
    assert res == "Rocket"
    assert len(calls) == 1
    assert calls[0]["harness"] == "agy"
    assert calls[0]["session_file"] is not None
    assert str(calls[0]["session_file"]).endswith("judge.jsonl")
    assert calls[0]["workdir"] != ""

