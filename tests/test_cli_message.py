"""tests/test_cli_message.py — message CLI (Tasks 3-4 TDD)."""
def _seed(tmp_path, monkeypatch, repo="r1"):
    from workagent import store_sqlite as sq
    db = tmp_path / "s.db"
    sq.init_db(db)
    conn = sq.connect(db)
    conn.execute("INSERT INTO repos (key_ref, path, name) VALUES (?, ?, ?)", (repo, f"/tmp/{repo}", repo))
    conn.commit()
    monkeypatch.setattr("workagent.store_sqlite.db_path", lambda: db)
    return db
def test_message_add_list_round_trip(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli as cli_mod
    _seed(tmp_path, monkeypatch)
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["message", "add", "--message-id", "p1",
                                      "--repo", "r1", "--content", "hi", "--json"])
    assert res.exit_code == 0, res.output
    res2 = runner.invoke(cli_mod.app, ["message", "list", "--json"])
    assert res2.exit_code == 0, res2.output
    assert "p1" in res2.output


def test_message_show_update_remove_round_trip(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli as cli_mod
    _seed(tmp_path, monkeypatch)
    runner = CliRunner()
    assert runner.invoke(cli_mod.app, ["message", "add", "--message-id", "p1",
                                       "--repo", "r1", "--content", "hi",
                                       "--json"]).exit_code == 0
    show = runner.invoke(cli_mod.app, ["message", "show", "p1", "--json"])
    assert show.exit_code == 0, show.output
    assert "p1" in show.output
    upd = runner.invoke(cli_mod.app, ["message", "update", "p1", "--content", "hey", "--json"])
    assert upd.exit_code == 0, upd.output
    assert "hey" in upd.output
    rm = runner.invoke(cli_mod.app, ["message", "remove", "p1", "--yes", "--json"])
    assert rm.exit_code == 0, rm.output
    assert runner.invoke(cli_mod.app, ["message", "show", "p1", "--json"]).exit_code == 2

def test_message_action_rejects_worktree_category(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli as cli_mod
    import workagent.store_custom_actions as sca
    db = _seed(tmp_path, monkeypatch)
    msg = sca.create_action(db, name="WT only", prompt="p", category="worktree")
    from workagent import store_messages as sm
    sm.create_message(db, message_id="p1", repos=["r1"])
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["message", "action", "run", msg["label"], "p1", "--yes", "--json"])
    assert res.exit_code == 2
    assert "worktree" in (res.output + res.stderr).lower()



def test_message_adhoc_validate_guards(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli as cli_mod
    db = _seed(tmp_path, monkeypatch)
    from workagent import store_messages as sm
    sm.create_message(db, message_id="p1", repos=["r1"])
    runner = CliRunner()
    assert runner.invoke(cli_mod.app, ["message", "custom-prompt", "nope", "--prompt", "hi",
                                       "--dry-run", "--json"]).exit_code == 2
    assert runner.invoke(cli_mod.app, ["message", "custom-prompt", "p1",
                                       "--dry-run", "--json"]).exit_code == 2
    assert runner.invoke(cli_mod.app, ["message", "custom-prompt", "p1", "--prompt", "hi",
                                       "--launch", "--terminal", "--dry-run",
                                       "--json"]).exit_code == 2
    ok = runner.invoke(cli_mod.app, ["message", "custom-prompt", "p1", "--prompt", "hi",
                                     "--dry-run", "--json"])
    assert ok.exit_code == 0, ok.output
    assert runner.invoke(cli_mod.app, ["message", "verify-jira", "nope",
                                       "--dry-run", "--json"]).exit_code == 2

def test_message_flow_suggests_ref_when_unresolvable(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli as cli_mod
    import json as _json
    db = _seed(tmp_path, monkeypatch)
    import workagent.store_flows as sfl
    sfl.create_template(db, name="Syncer", category="message",
                        steps=_json.dumps([{"kind": "sync"}]))
    from workagent import store_messages as sm
    sm.create_message(db, message_id="p1", repos=["r1"])
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["message", "flow", "run", "syncer", "p1", "--yes", "--json"])
    assert res.exit_code == 2
    assert "--ref" in (res.output + res.stderr)
    assert "no linked worktree" in (res.output + res.stderr)


def test_message_flow_resolves_linked_worktree_without_ref(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli as cli_mod
    import json as _json
    db = _seed(tmp_path, monkeypatch)
    import workagent.store_flows as sfl
    sfl.create_template(db, name="Resolv", category="message",
                        steps=_json.dumps([{"kind": "sync"}]))
    from workagent import store_messages as sm
    sm.create_message(db, message_id="p1", repos=["r1"])
    import workagent.cli_message as cm
    monkeypatch.setattr(cm, "_resolve_exec", lambda row, ref, repo: ("/tmp/wt", "k1"))
    monkeypatch.setattr(cm.store, "load_links",
                        lambda: {"k1": {"worktree": "/tmp/wt"}})
    import workagent.worktrees as _wt
    monkeypatch.setattr(_wt, "is_valid_worktree", lambda p: True)
    seen = {}
    monkeypatch.setattr("workagent.cli_flow_run.flow_run",
                        lambda label, ref, **kw: seen.update(label=label, ref=ref))
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["message", "flow", "run", "resolv", "p1", "--yes", "--json"])
    assert res.exit_code == 0, res.output
    assert seen == {"label": "resolv", "ref": "k1"}


def test_message_flow_run_forwards_harness(tmp_path, monkeypatch):
    import json as _json
    from typer.testing import CliRunner
    from workagent import cli as cli_mod
    import workagent.store_flows as sfl
    db = _seed(tmp_path, monkeypatch)
    sfl.create_template(db, name="Syncer", category="message",
                        steps=_json.dumps([{"kind": "sync"}]))
    from workagent import store_messages as sm
    sm.create_message(db, message_id="p1", repos=["r1"])
    import workagent.cli_message as cm
    monkeypatch.setattr(cm, "_resolve_exec", lambda row, ref, repo: ("/tmp/wt", "k1"))
    monkeypatch.setattr(cm.store, "load_links",
                        lambda: {"k1": {"worktree": "/tmp/wt"}})
    import workagent.worktrees as _wt
    monkeypatch.setattr(_wt, "is_valid_worktree", lambda p: True)
    seen = {}
    monkeypatch.setattr("workagent.cli_flow_run.flow_run",
                        lambda label, ref, **kw: seen.update(label=label, ref=ref, kw=kw))
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["message", "flow", "run", "syncer", "p1", "--yes", "--json", "--harness", "omp"])
    assert res.exit_code == 0, res.output
    assert seen.get("kw", {}).get("harness") == "omp"


def test_message_flow_run_calls_real_flow_run_dry_run(tmp_path, monkeypatch):
    """Regression: message flow run must not pass dropped yes= kwarg into cli_flow_run.flow_run."""
    import json as _json
    from typer.testing import CliRunner
    from workagent import cli as cli_mod
    import workagent.store_flows as sfl
    db = _seed(tmp_path, monkeypatch)
    sfl.create_template(db, name="Syncer", category="message",
                        steps=_json.dumps([{"kind": "sync"}]))
    from workagent import store_messages as sm
    sm.create_message(db, message_id="p1", repos=["r1"])
    import workagent.cli_message as cm
    monkeypatch.setattr(cm, "_resolve_exec", lambda row, ref, repo: ("/tmp/wt", "k1"))
    monkeypatch.setattr(cm.store, "load_links",
                        lambda: {"k1": {"worktree": "/tmp/wt"}})
    import workagent.worktrees as _wt
    monkeypatch.setattr(_wt, "is_valid_worktree", lambda p: True)
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["message", "flow", "run", "syncer", "p1", "--dry-run", "--yes", "--json"])
    assert res.exit_code == 0, res.output
    data = _json.loads(res.output)
    assert data["template"] == "syncer"
    assert data["ref"] == "k1"




def test_message_action_run_repo_path_fail_fast(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli as cli_mod
    import workagent.store_custom_actions as sca
    db = _seed(tmp_path, monkeypatch)
    act = sca.create_action(db, name="Replier", prompt="p", category="message")
    from workagent import store_messages as sm
    sm.create_message(db, message_id="p1", repos=["r1"])
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["message", "action", "run", act["label"], "p1", "--yes", "--json"])
    assert res.exit_code == 2
    assert "--ref" in (res.output + res.stderr)


def test_message_adhoc_accepts_permalink(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli as cli_mod
    from workagent import store_messages as sm
    _seed(tmp_path, monkeypatch)
    mid = "abcdefghij1234567890klmnop"
    sm.create_message(sm_db_path(tmp_path), message_id=mid, repos=["r1"])
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["message", "custom-prompt",
                                      f"https://chat.jibit.cloud/myteam/pl/{mid}",
                                      "--prompt", "hi", "--dry-run", "--json"])
    assert res.exit_code == 0, res.output
    assert mid in res.output


def test_message_subcommands_accept_permalink_variants(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli as cli_mod
    from workagent import store_messages as sm
    import workagent.store_custom_actions as sca
    import workagent.store_flows as sfl
    import json as _json
    _seed(tmp_path, monkeypatch)
    mid = "abcdefghij1234567890klmnop"
    db = sm_db_path(tmp_path)
    sm.create_message(db, message_id=mid, repos=["r1"])
    act = sca.create_action(db, name="Replier", prompt="p", category="message")
    sfl.create_template(db, name="MSyncer", category="message",
                        steps=_json.dumps([{"kind": "sync"}]))
    runner = CliRunner()
    base = f"https://chat.jibit.cloud/myteam/pl/{mid}"
    ok = runner.invoke(cli_mod.app, ["message", "verify-jira", base + "/?x=1#frag",
                                     "--dry-run", "--json"])
    assert ok.exit_code == 0, ok.output
    assert mid in ok.output
    # action/flow runs resolve the permalink, then fail on the missing --ref guard
    for args in (["message", "action", "run", act["label"], base, "--yes", "--json"],
                 ["message", "flow", "run", "msyncer", base, "--yes", "--json"]):
        res = runner.invoke(cli_mod.app, args)
        assert res.exit_code == 2
        assert "--ref" in (res.output + res.stderr)
        assert "unknown message" not in (res.output + res.stderr)
    unknown = runner.invoke(cli_mod.app, ["message", "verify-jira",
                                          "https://chat.jibit.cloud/myteam/pl/zzz-nope-unknown",
                                          "--dry-run", "--json"])
    assert unknown.exit_code == 2

def test_message_validate_default_prompt_mentions_jira(tmp_path, monkeypatch):
    from workagent import store_messages as sm
    _seed(tmp_path, monkeypatch)
    mid = "abcdefghij1234567890klmnop"
    sm.create_message(sm_db_path(tmp_path), message_id=mid, repos=["r1"])
    seen = {}
    def _fake(msg, prompt, ref_opt, repo_opt, launch, terminal, harness,
              extra_prompt, env_file, session_file, dry_run, yes, json_output,
              acp=False, run_mode=None, model=None, effort=None, **kw):
        seen["prompt"] = prompt
    monkeypatch.setattr("workagent.cli_message._run_prompt", _fake)
    from typer.testing import CliRunner
    from workagent import cli as cli_mod
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["message", "verify-jira", mid, "--json"])
    assert res.exit_code == 0, res.output
    assert "Validate the claimed issues" in seen["prompt"]
    assert "create-jira-issue" in seen["prompt"] and "Jira" in seen["prompt"]


def sm_db_path(tmp_path):
    return tmp_path / "s.db"


def test_message_add_update_related_worktree_round_trip(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli as cli_mod
    from workagent import store_sqlite as sq
    db = _seed(tmp_path, monkeypatch, repo="r1")
    conn = sq.connect(db)
    conn.execute("INSERT INTO repos (key_ref, path, name) VALUES (?, ?, ?)",
                 ("r2", "/tmp/r2", "r2"))
    conn.execute(
        "INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at) VALUES (?, ?, ?, ?, datetime('now'))",
        ("wt1", "/tmp/wt1", "main", "r1"))
    conn.commit()
    runner = CliRunner()
    add = runner.invoke(cli_mod.app, ["message", "add", "--message-id", "p1",
                                      "--repo", "r1", "--related-repo", "r2",
                                      "--worktree", "wt1", "--json"])
    assert add.exit_code == 0, add.output
    assert "p1" in add.output
    show = runner.invoke(cli_mod.app, ["message", "show", "p1", "--json"])
    assert show.exit_code == 0, show.output
    assert "r2" in show.output and "wt1" in show.output
    upd = runner.invoke(cli_mod.app, ["message", "update", "p1",
                                      "--related-repo", "r2",
                                      "--worktree", "wt1", "--json"])
    assert upd.exit_code == 0, upd.output
    bad = runner.invoke(cli_mod.app, ["message", "add", "--message-id", "p2",
                                      "--repo", "r1", "--related-repo", "nope",
                                      "--json"])
    assert bad.exit_code == 2
    bad_wt = runner.invoke(cli_mod.app, ["message", "add", "--message-id", "p3",
                                         "--repo", "r1", "--worktree", "nope",
                                         "--json"])
    assert bad_wt.exit_code == 2

def test_message_adhoc_auto_registers_unregistered_permalink(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli as cli_mod
    from workagent import store_messages as sm
    import workagent.cli_message as cm
    _seed(tmp_path, monkeypatch)
    mid = "swqrz9mfitdqmq7uaxtet7gb1h"
    monkeypatch.setattr(cm, "_mm", lambda *a: {"post": {
        "id": mid, "user": "y.rahimi", "text": "hello world",
        "created_at": "2026-11-14T08:45:07+00:00",
        "thread_root_id": None, "parent_id": None}})
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["message", "custom-prompt",
                                      f"https://chat.jibit.cloud/jibit/pl/{mid}",
                                      "--prompt", "hi", "--dry-run", "--json"])
    assert res.exit_code == 0, res.output
    assert mid in res.output
    row = sm.resolve_message(sm_db_path(tmp_path), mid)
    assert row["content"] == "hello world" and row["repos"] == ["r1"]


def test_message_adhoc_auto_register_names_repos_without_repo_flag(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli as cli_mod
    from workagent import store_sqlite as sq
    import workagent.cli_message as cm
    _seed(tmp_path, monkeypatch, repo="r1")
    conn = sq.connect(sm_db_path(tmp_path))
    conn.execute("INSERT INTO repos (key_ref, path, name) VALUES (?, ?, ?)",
                 ("r2", "/tmp/r2", "r2"))
    conn.commit()
    mid = "swqrz9mfitdqmq7uaxtet7gb1h"
    monkeypatch.setattr(cm, "_mm", lambda *a: {"post": {
        "id": mid, "user": "u", "text": "t", "created_at": "ts",
        "thread_root_id": None, "parent_id": None}})
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["message", "custom-prompt",
                                      f"https://chat.jibit.cloud/jibit/pl/{mid}",
                                      "--prompt", "hi", "--dry-run", "--json"])
    assert res.exit_code == 2
    assert "--repo" in (res.output + res.stderr)


def test_message_adhoc_keeps_unknown_error_when_fetch_fails(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli as cli_mod
    from workagent.errors import HarnessError
    import workagent.cli_message as cm
    _seed(tmp_path, monkeypatch)
    mid = "swqrz9mfitdqmq7uaxtet7gb1h"
    def _boom(*a):
        raise HarnessError("mm down", exit_code=1)
    monkeypatch.setattr(cm, "_mm", _boom)
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["message", "custom-prompt",
                                      f"https://chat.jibit.cloud/jibit/pl/{mid}",
                                      "--prompt", "hi", "--dry-run", "--json"])
    assert res.exit_code == 2
    assert "unknown message" in (res.output + res.stderr)

def test_message_adhoc_unknown_repo_fails_before_fetch(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli as cli_mod
    import workagent.cli_message as cm
    _seed(tmp_path, monkeypatch)
    mid = "swqrz9mfitdqmq7uaxtet7gb1h"
    def _boom(*a):
        raise AssertionError("mm must not be called for unknown --repo")
    monkeypatch.setattr(cm, "_mm", _boom)
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["message", "custom-prompt",
                                      f"https://chat.jibit.cloud/jibit/pl/{mid}",
                                      "--repo", "nope", "--prompt", "hi",
                                      "--dry-run", "--json"])
    assert res.exit_code == 2
    assert "unknown repo" in (res.output + res.stderr)

def test_message_adhoc_registered_wins_over_fetch_with_many_repos(tmp_path, monkeypatch):
    """Registered message must resolve locally even when `mm` fetch succeeds.

    Repro for issue #85: the adhoc button sent a bare 26-char id; the fetch
    succeeded, then the auto-register branch counted every registered repo
    and failed with "not registered — re-run with --repo <name>".
    """
    from typer.testing import CliRunner
    from workagent import cli as cli_mod
    from workagent import store_sqlite as sq
    import workagent.cli_message as cm
    _seed(tmp_path, monkeypatch, repo="r1")
    db = sm_db_path(tmp_path)
    conn = sq.connect(db)
    conn.execute("INSERT INTO repos (key_ref, path, name) VALUES (?, ?, ?)",
                 ("r2", "/tmp/r2", "r2"))
    conn.commit()
    from workagent import store_messages as sm
    mid = "swqrz9mfitdqmq7uaxtet7gb1h"
    sm.create_message(db, message_id=mid, repos=["r1"])
    def _must_not_fetch(*a):
        raise AssertionError("mm must not be called for a registered message")
    monkeypatch.setattr(cm, "_mm", _must_not_fetch)
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["message", "custom-prompt", mid,
                                      "--prompt", "hi", "--dry-run", "--json"])
    assert res.exit_code == 0, res.output
    assert mid in res.output


def test_message_adhoc_terminal_reaches_harness(tmp_path, monkeypatch):
    """Issue #83: message adhoc --terminal died on a missing json_output arg."""
    from workagent import store_messages as sm
    _seed(tmp_path, monkeypatch)
    sm.create_message(sm_db_path(tmp_path), message_id="p1", repos=["r1"])
    import workagent.cli_message as cm
    calls = {}
    def _fake(name, prompt, wt, fb, no_tty, launch, result, json_output,
              run_key=None, session_file=None, terminal=False, env_file=None,
              timeout_s=None, **kw):
        calls.update(no_tty=no_tty, launch=launch, terminal=terminal)
    monkeypatch.setattr("workagent.cli_harness._run_harness", _fake)
    monkeypatch.setattr("workagent.cli_harness._guard_harness", lambda *a, **k: None)
    monkeypatch.setattr(cm, "_resolve_exec", lambda msg, ref, repo: ("/tmp/r1", ""))
    msg = sm.resolve_message(sm_db_path(tmp_path), "p1")
    cm._run_prompt(msg, "what does this mean?", "", "", False, True,
                   None, None, None, None, False, True, False)
    assert calls == {"no_tty": False, "launch": False, "terminal": True}

def test_message_adhoc_headless_reaches_harness(tmp_path, monkeypatch):
    """Headless sibling of the #83 terminal regression test."""
    from workagent import store_messages as sm
    _seed(tmp_path, monkeypatch)
    sm.create_message(sm_db_path(tmp_path), message_id="p1", repos=["r1"])
    import workagent.cli_message as cm
    calls = {}
    def _fake(name, prompt, wt, fb, no_tty, launch, result, json_output,
              run_key=None, session_file=None, terminal=False, env_file=None,
              timeout_s=None, **kw):
        calls.update(no_tty=no_tty, launch=launch, terminal=terminal)
    monkeypatch.setattr("workagent.cli_harness._run_harness", _fake)
    monkeypatch.setattr("workagent.cli_harness._guard_harness", lambda *a, **k: None)
    monkeypatch.setattr(cm, "_resolve_exec", lambda msg, ref, repo: ("/tmp/r1", ""))
    msg = sm.resolve_message(sm_db_path(tmp_path), "p1")
    cm._run_prompt(msg, "what does this mean?", "", "", True, False,
                   None, None, None, None, False, True, False)
    assert calls == {"no_tty": True, "launch": True, "terminal": False}


def test_message_add_normalizes_permalink_to_bare_id(tmp_path, monkeypatch):
    """Issue #94: register dialog passes the permalink straight through."""
    from typer.testing import CliRunner
    from workagent import cli as cli_mod
    from workagent import store_messages as sm
    _seed(tmp_path, monkeypatch)
    runner = CliRunner()
    mid = "swqrz9mfitdqmq7uaxtet7gb1h"
    res = runner.invoke(cli_mod.app, ["message", "add",
                                      "--message-id", f"https://chat.jibit.cloud/jibit/pl/{mid}",
                                      "--repo", "r1", "--content", "hi", "--json"])
    assert res.exit_code == 0, res.output
    row = sm.resolve_message(sm_db_path(tmp_path), mid)
    assert row["message_id"] == mid


def test_message_add_fetch_pulls_fields_via_mm(tmp_path, monkeypatch):
    """Issue #94: `message add --fetch` stores sender/content/ts/thread."""
    from typer.testing import CliRunner
    from workagent import cli as cli_mod
    from workagent import store_messages as sm
    import workagent.cli_message as cm
    _seed(tmp_path, monkeypatch)
    mid = "swqrz9mfitdqmq7uaxtet7gb1h"
    monkeypatch.setattr(cm, "_mm", lambda *a: {"post": {
        "id": mid, "user": "y.rahimi", "text": "hello world",
        "created_at": "2026-11-14T08:45:07+00:00",
        "thread_root_id": "t1", "parent_id": None}})
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["message", "add",
                                      "--message-id", f"https://chat.jibit.cloud/jibit/pl/{mid}",
                                      "--repo", "r1", "--fetch", "--json"])
    assert res.exit_code == 0, res.output
    row = sm.resolve_message(sm_db_path(tmp_path), mid)
    assert row["content"] == "hello world"
    assert row["sender_username"] == "y.rahimi"
    assert row["thread_id"] == "t1"


def test_message_add_fetch_miss_fails_cleanly(tmp_path, monkeypatch):
    """Issue #94: unfetchable permalink → exit 2, no row written."""
    from typer.testing import CliRunner
    from workagent import cli as cli_mod
    from workagent import store_messages as sm
    import workagent.cli_message as cm
    _seed(tmp_path, monkeypatch)
    monkeypatch.setattr(cm, "_mm", lambda *a: {"post": {}})
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["message", "add",
                                      "--message-id", "https://chat.jibit.cloud/jibit/pl/nope-nope-nope-nope00",
                                      "--repo", "r1", "--fetch", "--json"])
    assert res.exit_code == 2
    assert sm.get_message(sm_db_path(tmp_path), "nope-nope-nope-nope00") is None


def test_message_adhoc_auto_register_uses_ref_worktree_repo(tmp_path, monkeypatch):
    """Issue #94: --ref worktree disambiguates multi-repo auto-register."""
    from typer.testing import CliRunner
    from workagent import cli as cli_mod
    from workagent import store_messages as sm
    from workagent import store_sqlite as sq
    import workagent.cli_message as cm
    _seed(tmp_path, monkeypatch, repo="r1")
    db = sm_db_path(tmp_path)
    conn = sq.connect(db)
    conn.execute("INSERT INTO repos (key_ref, path, name) VALUES (?, ?, ?)",
                 ("r2", "/tmp/r2", "r2"))
    conn.commit()
    from workagent import store as _store
    _store.record_link("jira:IPG-1", {"worktree": "/tmp/wt-k2", "repo": "r2", "branch": "feat/x"})
    mid = "swqrz9mfitdqmq7uaxtet7gb1h"
    monkeypatch.setattr(cm, "_mm", lambda *a: {"post": {
        "id": mid, "user": "u", "text": "t", "created_at": "ts",
        "thread_root_id": None, "parent_id": None}})
    monkeypatch.setattr("workagent.cli_message._resolve_exec", lambda msg, ref, repo: ("/tmp/r2", "k2"))
    monkeypatch.setattr("workagent.cli_harness._run_harness", lambda *a, **k: None)
    monkeypatch.setattr("workagent.cli_harness._guard_harness", lambda *a, **k: None)
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["message", "custom-prompt",
                                      f"https://chat.jibit.cloud/jibit/pl/{mid}",
                                      "--ref", "jira:IPG-1",
                                      "--prompt", "hi", "--dry-run", "--json"])
    assert res.exit_code == 0, res.output
    assert sm.resolve_message(db, mid)["repos"] == ["r2"]


def test_message_header_includes_surrounding_context_rule():
    from workagent.cli_message import MESSAGE_CONTEXT_RULE, _message_header
    hdr = _message_header({
        "message_id": "m1",
        "app_name": "mattermost",
        "sender_username": "alice",
        "ts": "2026-12-02T00:00:00Z",
        "content": "report missing",
        "thread_id": "",
        "repos": ["r1"],
    })
    assert MESSAGE_CONTEXT_RULE in hdr
    assert "surrounding messages" in hdr
    assert "ignore unrelated messages" in hdr


def test_message_show_includes_linked_runs(tmp_path, monkeypatch):
    import json
    from typer.testing import CliRunner
    from workagent import cli as cli_mod, store_messages as sm, store_sqlite as sq

    db = _seed(tmp_path, monkeypatch)
    mid = "abcdefghij1234567890klmnop"
    sm.create_message(db, message_id=mid, content="check prod", repos=["r1"])
    transcript = tmp_path / "sess.jsonl"
    transcript.write_text('{"type":"session"}\n')
    rid = sq.insert_run(
        db, "message", [f"msg:{mid}"], 0,
        harness_name="omp", file_path=str(transcript),
        metadata={"message_id": mid, "workdir": "/tmp/r1", "subcommand": "custom-prompt"},
        state="finished",
    )
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, ["message", "show", mid, "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.output)
    assert data["run_count"] == 1
    assert data["latest_run"]["id"] == f"db-{rid}"
    assert data["latest_run"]["transcript_ready"] is True
    assert data["latest_run"]["workdir"] == "/tmp/r1"
    assert len(data["runs"]) == 1


def test_message_repo_scoped_preview_records_message_metadata(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli as cli_mod, store_messages as sm

    db = _seed(tmp_path, monkeypatch)
    mid = "abcdefghij1234567890klmnop"
    sm.create_message(db, message_id=mid, content="investigate", repos=["r1"])
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, [
        "message", "custom-prompt", mid, "--prompt", "check logs", "--yes", "--json",
    ])
    assert res.exit_code == 0, res.output
    runs = sm.runs_for_message(db, mid)
    assert len(runs) == 1
    assert runs[0]["worktree_ref"] == ""
    assert runs[0]["metadata"]["message_id"] == mid
    assert runs[0]["metadata"]["workdir"] == "/tmp/r1"


def test_message_resume_preview_terminal_and_missing(tmp_path, monkeypatch):
    import json
    from typer.testing import CliRunner
    from workagent import cli as cli_mod, store_messages as sm, store_sqlite as sq

    db = _seed(tmp_path, monkeypatch)
    mid = "abcdefghij1234567890klmnop"
    sm.create_message(db, message_id=mid, content="check prod", repos=["r1"])
    runner = CliRunner()

    # No sessions yet → exit 2
    empty = runner.invoke(cli_mod.app, ["message", "resume", mid, "--json"])
    assert empty.exit_code == 2

    transcript = tmp_path / "sess.jsonl"
    transcript.write_text('{"type":"session"}\n')
    rid = sq.insert_run(
        db, "message", [f"msg:{mid}"], 0,
        harness_name="omp", file_path=str(transcript),
        metadata={"message_id": mid, "workdir": "/tmp/r1", "subcommand": "custom-prompt"},
        state="finished",
    )

    prev = runner.invoke(cli_mod.app, ["message", "resume", mid, "--json"])
    assert prev.exit_code == 0, prev.output
    pdata = json.loads(prev.output)
    assert pdata["run_id"] == f"db-{rid}"
    assert pdata["workdir"] == "/tmp/r1"
    assert str(transcript) in pdata["resume_command"]

    spawned = {}
    monkeypatch.setattr("workagent.cli_harness.spawn_in_terminal",
                        lambda cmd, cwd="": spawned.update({"cmd": cmd, "cwd": cwd}) or 4321)
    term = runner.invoke(cli_mod.app, ["message", "resume", mid, "--run", str(rid), "--terminal", "--json"])
    assert term.exit_code == 0, term.output
    tdata = json.loads(term.output)
    assert tdata["terminal_pid"] == 4321
    assert spawned["cwd"] == "/tmp/r1"
    assert str(transcript) in spawned["cmd"]


def test_message_custom_prompt_continue_run_propagates_context(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli as cli_mod, store_messages as sm, store_sqlite as sq

    db = _seed(tmp_path, monkeypatch)
    mid = "abcdefghij1234567890klmnop"
    sm.create_message(db, message_id=mid, content="check prod", repos=["r1"])
    prev_id = sq.insert_run(
        db, "message", [f"msg:{mid}"], 0,
        harness_name="gmd",
        metadata={"message_id": mid, "workdir": "/tmp/r1", "chat_url": "https://gemini.google.com/app/abc123",
                  "acp_session_id": "acp-99"},
        state="finished",
    )
    captured = {}
    def _fake_run_harness(harness_name, prompt, worktree, fallback_dir, no_tty, launch,
                          result, json_output, **kw):
        captured["result"] = result
    monkeypatch.setattr("workagent.cli_harness._run_harness", _fake_run_harness)
    monkeypatch.setattr("workagent.cli_harness._guard_harness", lambda *a, **k: None)
    runner = CliRunner()
    res = runner.invoke(cli_mod.app, [
        "message", "custom-prompt", mid, "--prompt", "follow up",
        "--continue-run", str(prev_id), "--launch", "--yes", "--json",
    ])
    assert res.exit_code == 0, res.output
    assert captured["result"]["continued_from_run_id"] == prev_id
    assert captured["result"]["resume_session_id"] == "acp-99"
    assert captured["result"]["session_metadata"]["chat_url"] == "https://gemini.google.com/app/abc123"
    assert captured["result"]["session_metadata"]["message_id"] == mid


def test_message_resume_and_continue_run_reject_unlinked_and_other_message_runs(tmp_path, monkeypatch):
    from typer.testing import CliRunner
    from workagent import cli as cli_mod, store_messages as sm, store_sqlite as sq

    db = _seed(tmp_path, monkeypatch)
    mid1 = "abcdefghij1234567890klmnop"
    mid2 = "zzzzzzzzzz1234567890klmnop"
    sm.create_message(db, message_id=mid1, content="first", repos=["r1"])
    sm.create_message(db, message_id=mid2, content="second", repos=["r1"])
    other_msg_run = sq.insert_run(
        db, "message", [f"msg:{mid2}"], 0,
        harness_name="omp", metadata={"message_id": mid2, "workdir": "/tmp/r1"},
        state="finished",
    )
    non_msg_run = sq.insert_run(
        db, "start", ["jira:IPG-99"], 0,
        harness_name="omp", metadata={}, state="finished",
    )
    runner = CliRunner()

    # message resume rejects non-message run
    r1 = runner.invoke(cli_mod.app, ["message", "resume", mid1, "--run", str(non_msg_run), "--json"])
    assert r1.exit_code == 2
    assert "not linked to any message" in (r1.output + r1.stderr)

    # message resume rejects run belonging to another message
    r2 = runner.invoke(cli_mod.app, ["message", "resume", mid1, "--run", str(other_msg_run), "--json"])
    assert r2.exit_code == 2
    assert mid2 in (r2.output + r2.stderr)

    # --continue-run rejects unknown, non-message, and other-message run ids
    monkeypatch.setattr("workagent.cli_harness._run_harness", lambda *a, **k: (_ for _ in ()).throw(AssertionError("should fail before harness")))
    for bad_id, needle in [
        (99999, "unknown --continue-run"),
        (non_msg_run, "not linked to any message"),
        (other_msg_run, mid2),
    ]:
        res = runner.invoke(cli_mod.app, [
            "message", "custom-prompt", mid1, "--prompt", "hi",
            "--continue-run", str(bad_id), "--launch", "--yes", "--json",
        ])
        assert res.exit_code == 2, f"expected exit 2 for {bad_id}, got {res.exit_code}: {res.output}{res.stderr}"
        assert needle in (res.output + res.stderr)


def test_message_commands_default_to_orchestrator_agent(tmp_path, monkeypatch):
    import os
    from typer.testing import CliRunner
    from workagent import cli as cli_mod, store_messages as sm

    db = _seed(tmp_path, monkeypatch)
    mid = "abcdefghij1234567890klmnop"
    sm.create_message(db, message_id=mid, content="bug report", repos=["r1"])

    captured: list[dict] = []

    def fake_run_harness(harness_name, body, workdir, fallback_dir, no_tty, launch, result, json_output, **kwargs):
        captured.append({
            "harness": harness_name,
            "body": body,
            "result": dict(result),
            "env_msg_id": os.environ.get("WORKAGENT_MESSAGE_ID"),
        })
        return result

    monkeypatch.setattr("workagent.cli_harness._run_harness", fake_run_harness)
    monkeypatch.setattr("workagent.cli_harness._guard_harness", lambda *a, **k: None)
    runner = CliRunner()

    # custom-prompt, verify-jira, draft-reply all set propagate_parent_run_id + orchestrator_agent
    for argv in [
        ["message", "custom-prompt", mid, "--prompt", "triage", "--yes", "--json"],
        ["message", "verify-jira", mid, "--yes", "--json"],
        ["message", "draft-reply", mid, "--yes", "--json"],
    ]:
        res = runner.invoke(cli_mod.app, argv)
        assert res.exit_code == 0, res.output

    assert len(captured) == 3
    for item in captured:
        assert item["result"].get("propagate_parent_run_id") is True
        assert item["result"]["session_metadata"].get("orchestrator_agent") is True
