"""tests/test_store_messages.py — messages CRUD (Task 1 TDD)."""
def test_create_and_get_round_trip(tmp_path):
    from workagent import store_sqlite as sq
    from workagent import store_messages as sm
    db = tmp_path / "s.db"
    sq.init_db(db)
    conn = sq.connect(db)
    conn.execute("INSERT INTO repos (key_ref, path, name) VALUES (?, ?, ?)",
                 ("r1", "/tmp/r1", "r1"))
    conn.commit()
    row = sm.create_message(db, message_id="p1", app_name="mattermost",
                            sender_username="u", content="hello", ts="2026-11-10T00:00:00+00:00",
                            repos=["r1"])
    assert row["message_id"] == "p1"
    assert row["repos"] == ["r1"]
    assert sm.get_message(db, "p1")["content"] == "hello"


def test_create_requires_known_repo(tmp_path):
    from workagent import store_sqlite as sq
    from workagent import store_messages as sm
    from workagent.errors import HarnessError
    db = tmp_path / "s.db"
    sq.init_db(db)
    try:
        sm.create_message(db, message_id="p9", repos=["nope"])
    except HarnessError as e:
        assert e.exit_code == 2
    else:
        raise AssertionError("expected HarnessError")


def _seed_repo(db):
    from workagent import store_sqlite as sq
    sq.init_db(db)
    conn = sq.connect(db)
    conn.execute("INSERT OR IGNORE INTO repos (key_ref, path, name) VALUES (?, ?, ?)",
                 ("r1", "/tmp/r1", "r1"))
    conn.commit()


def test_duplicate_message_id_rejected(tmp_path):
    from workagent import store_messages as sm
    from workagent.errors import HarnessError
    db = tmp_path / "s.db"
    _seed_repo(db)
    sm.create_message(db, message_id="p1", repos=["r1"])
    try:
        sm.create_message(db, message_id="p1", repos=["r1"])
    except HarnessError as e:
        assert e.exit_code == 2
    else:
        raise AssertionError("expected HarnessError")


def test_bad_app_name_rejected(tmp_path):
    from workagent import store_messages as sm
    from workagent.errors import HarnessError
    db = tmp_path / "s.db"
    _seed_repo(db)
    try:
        sm.create_message(db, message_id="p1", app_name="slack", repos=["r1"])
    except HarnessError as e:
        assert e.exit_code == 2
    else:
        raise AssertionError("expected HarnessError")


def test_unknown_update_field_rejected(tmp_path):
    from workagent import store_messages as sm
    from workagent.errors import HarnessError
    db = tmp_path / "s.db"
    _seed_repo(db)
    sm.create_message(db, message_id="p1", repos=["r1"])
    try:
        sm.update_message(db, "p1", bogus=1)
    except HarnessError as e:
        assert e.exit_code == 2
    else:
        raise AssertionError("expected HarnessError")


def test_thread_listing_and_ambiguity(tmp_path):
    from workagent import store_messages as sm
    from workagent.errors import HarnessError
    db = tmp_path / "s.db"
    _seed_repo(db)
    sm.create_message(db, message_id="p1", thread_id="t1", content="alpha hello", repos=["r1"])
    sm.create_message(db, message_id="p2", thread_id="t1", content="alpha world", repos=["r1"])
    sm.create_message(db, message_id="p3", thread_id="t2", content="other", repos=["r1"])
    assert len(sm.list_messages(db, "t1")) == 2
    assert len(sm.list_messages(db)) == 3
    try:
        sm.resolve_message(db, "alpha")
    except HarnessError as e:
        assert e.exit_code == 2 and "ambiguous" in str(e).lower()
    else:
        raise AssertionError("expected HarnessError")
    try:
        sm.resolve_message(db, "zzz-nope")
    except HarnessError as e:
        assert e.exit_code == 2
    else:
        raise AssertionError("expected HarnessError")


def test_create_rejects_empty_repos_and_blank_id(tmp_path):
    from workagent import store_messages as sm
    from workagent.errors import HarnessError
    db = tmp_path / "s.db"
    _seed_repo(db)
    for bad in ([], ["nope"]):
        try:
            sm.create_message(db, message_id="px", repos=bad)
        except HarnessError as e:
            assert e.exit_code == 2
        else:
            raise AssertionError(f"expected HarnessError for {bad!r}")
    for blank in ("", "   "):
        try:
            sm.create_message(db, message_id=blank, repos=["r1"])
        except HarnessError as e:
            assert e.exit_code == 2
        else:
            raise AssertionError("expected HarnessError for blank id")


def test_update_rename_guards(tmp_path):
    from workagent import store_messages as sm
    from workagent.errors import HarnessError
    db = tmp_path / "s.db"
    _seed_repo(db)
    sm.create_message(db, message_id="p1", repos=["r1"])
    sm.create_message(db, message_id="p2", repos=["r1"])
    for bad in ("", "   "):
        try:
            sm.update_message(db, "p1", new_message_id=bad)
        except HarnessError as e:
            assert e.exit_code == 2
        else:
            raise AssertionError("expected HarnessError for blank rename")
    try:
        sm.update_message(db, "p1", new_message_id="p2")
    except HarnessError as e:
        assert e.exit_code == 2
    else:
        raise AssertionError("expected HarnessError for duplicate rename")
    try:
        sm.update_message(db, "p1", app_name="slack")
    except HarnessError as e:
        assert e.exit_code == 2
    else:
        raise AssertionError("expected HarnessError for bad app")
    try:
        sm.update_message(db, "p1", repos=["nope"])
    except HarnessError as e:
        assert e.exit_code == 2
    else:
        raise AssertionError("expected HarnessError for bad repos")
    assert sm.update_message(db, "p1", new_message_id="  p3  ")["message_id"] == "p3"


def test_delete_unknown_and_round_trip(tmp_path):
    from workagent import store_messages as sm
    from workagent.errors import HarnessError
    db = tmp_path / "s.db"
    _seed_repo(db)
    sm.create_message(db, message_id="p1", repos=["r1"])
    try:
        sm.delete_message(db, "nope")
    except HarnessError as e:
        assert e.exit_code == 2
    else:
        raise AssertionError("expected HarnessError")
    sm.delete_message(db, "p1")
    assert sm.get_message(db, "p1") is None


def test_runs_for_message_matches_canonical_legacy_and_collapses_wrappers(tmp_path):
    from workagent import store_messages as sm, store_sqlite as sq

    db = tmp_path / "s.db"
    _seed_repo(db)
    mid = "abcdefghij1234567890klmnop"
    sm.create_message(db, message_id=mid, repos=["r1"])

    # CRUD command should be ignored
    sq.insert_run(db, "message", ["add", "--message-id", mid, "--repo", "r1"], 0, state="finished")

    # Legacy web-run wrapper + inner child row (collapsed to child)
    outer_id = sq.insert_run(
        db, "message", ["custom-prompt", f"https://chat.example.com/t/pl/{mid}", "--prompt", "hi"],
        0, metadata={"origin": "web-run", "target": f"message:https://chat.example.com/t/pl/{mid}"},
        state="finished",
    )
    inner_id = sq.insert_run(
        db, "message", [f"msg:{mid}"], 0,
        parent_run_id=outer_id, harness_name="omp", file_path=str(tmp_path / "a.jsonl"),
        metadata={"workdir": "/tmp/r1"}, state="finished",
    )

    # Canonical direct run
    canon_id = sq.insert_run(
        db, "message", [f"msg:{mid}"], 0,
        harness_name="agy", file_path=str(tmp_path / "b.jsonl"),
        metadata={"message_id": mid, "workdir": "/tmp/r1"}, state="finished",
    )

    # Unrelated run and substring-colliding message_id should not match
    sq.insert_run(db, "start", ["jira:IPG-99"], 0, state="finished")
    sm.create_message(db, message_id="p1", repos=["r1"])
    sm.create_message(db, message_id="p10", repos=["r1"])
    sq.insert_run(db, "message", ["custom-prompt", "p10", "--prompt", "mentions p1"], 0,
                  metadata={"message_id": "p10"}, state="finished")
    assert sm.runs_for_message(db, "p1") == []

    rows = sm.runs_for_message(db, mid)
    assert [r["id"] for r in rows] == [canon_id, inner_id]

    uncollapsed = sm.runs_for_message(db, mid, collapse_wrappers=False)
    assert [r["id"] for r in uncollapsed] == [canon_id, inner_id, outer_id]


def test_enrich_messages_with_runs_batch_and_uncapped_count(tmp_path):
    from workagent import store_messages as sm, store_sqlite as sq

    db = tmp_path / "s.db"
    _seed_repo(db)
    m1 = sm.create_message(db, message_id="m1_batch_test", repos=["r1"])
    m2 = sm.create_message(db, message_id="m2_batch_test", repos=["r1"])
    m3 = sm.create_message(db, message_id="m3_batch_test", repos=["r1"])

    last_id = 0
    for i in range(55):
        last_id = sq.insert_run(
            db, "message", [f"msg:{m1['message_id']}"], 0,
            harness_name="omp",
            metadata={"message_id": m1["message_id"], "workdir": "/tmp/r1"},
            state="finished",
        )
    outer = sq.insert_run(
        db, "message", ["custom-prompt", m2["message_id"], "--prompt", "hi"], 0,
        metadata={"origin": "web-run", "target": f"message:{m2['message_id']}"},
        state="finished",
    )
    inner = sq.insert_run(
        db, "message", [f"msg:{m2['message_id']}"], 0,
        parent_run_id=outer, harness_name="gmd",
        metadata={"workdir": "/tmp/r1", "chat_url": "https://gemini.google.com/app/batch"},
        state="finished",
    )
    # Non-message run must be ignored
    sq.insert_run(db, "start", ["jira:NOPE-1"], 0, state="finished")

    enriched = sm.enrich_messages_with_runs(db, [m1, m2, m3])
    by_mid = {e["message_id"]: e for e in enriched}
    assert by_mid["m1_batch_test"]["run_count"] == 55
    assert by_mid["m1_batch_test"]["latest_run"]["id"] == f"db-{last_id}"
    assert by_mid["m2_batch_test"]["run_count"] == 1
    assert by_mid["m2_batch_test"]["latest_run"]["id"] == f"db-{inner}"
    assert by_mid["m3_batch_test"]["run_count"] == 0
    assert by_mid["m3_batch_test"]["latest_run"] is None

def test_extract_message_id_passthrough():
    from workagent import store_messages as sm
    assert sm.extract_message_id("p1") == "p1"
    assert sm.extract_message_id("t1") == "t1"
    assert sm.extract_message_id("  p1  ") == "p1"


def test_extract_message_id_permalink_ignores_team():
    from workagent import store_messages as sm
    mid = "abcdefghij1234567890klmnop"
    assert sm.extract_message_id(f"https://chat.jibit.cloud/myteam/pl/{mid}") == mid
    assert sm.extract_message_id(f"https://chat.jibit.cloud/other-team/pl/{mid}") == mid


def test_extract_message_id_permalink_tolerates_suffixes():
    from workagent import store_messages as sm
    mid = "abcdefghij1234567890klmnop"
    base = f"https://chat.jibit.cloud/myteam/pl/{mid}"
    assert sm.extract_message_id(base + "/") == mid
    assert sm.extract_message_id(base + "?x=1") == mid
    assert sm.extract_message_id(base + "#frag") == mid
    assert sm.extract_message_id(base + "/?x=1#frag") == mid


def test_extract_message_id_garbage_passthrough():
    from workagent import store_messages as sm
    assert sm.extract_message_id("not a url at all") == "not a url at all"
    assert sm.extract_message_id("zzz-nope") == "zzz-nope"


def test_resolve_message_accepts_permalink(tmp_path):
    from workagent import store_messages as sm
    db = tmp_path / "s.db"
    _seed_repo(db)
    mid = "abcdefghij1234567890klmnop"
    sm.create_message(db, message_id=mid, repos=["r1"])
    row = sm.resolve_message(db, f"https://chat.jibit.cloud/myteam/pl/{mid}")
    assert row["message_id"] == mid


def _seed_repo_key(conn, key):
    conn.execute("INSERT OR IGNORE INTO repos (key_ref, path, name) VALUES (?, ?, ?)",
                 (key, f"/tmp/{key}", key))


def _seed_worktree_key(conn, key):
    conn.execute(
        "INSERT OR IGNORE INTO worktrees (ref_key, path, branch, repo_key, added_at)"
        " VALUES (?, ?, ?, ?, datetime('now'))",
        (key, f"/tmp/{key}", "main", "r1"))


def test_create_with_related_repos_and_worktrees_round_trip(tmp_path):
    from workagent import store_sqlite as sq
    from workagent import store_messages as sm
    db = tmp_path / "s.db"
    sq.init_db(db)
    conn = sq.connect(db)
    _seed_repo_key(conn, "r1")
    _seed_repo_key(conn, "r2")
    _seed_worktree_key(conn, "wt1")
    conn.commit()
    row = sm.create_message(db, message_id="p1", repos=["r1"],
                            related_repos=["r2"], worktrees=["wt1"])
    assert row["related_repos"] == ["r2"]
    assert row["worktrees"] == ["wt1"]
    assert sm.get_message(db, "p1")["related_repos"] == ["r2"]


def test_create_rejects_unknown_related_and_worktree(tmp_path):
    from workagent import store_sqlite as sq
    from workagent import store_messages as sm
    from workagent.errors import HarnessError
    db = tmp_path / "s.db"
    _seed_repo(db)
    try:
        sm.create_message(db, message_id="p1", repos=["r1"],
                          related_repos=["nope"])
    except HarnessError as e:
        assert e.exit_code == 2
    else:
        raise AssertionError("expected HarnessError for unknown related repo")
    try:
        sm.create_message(db, message_id="p1", repos=["r1"],
                          worktrees=["nope"])
    except HarnessError as e:
        assert e.exit_code == 2
    else:
        raise AssertionError("expected HarnessError for unknown worktree")


def test_update_related_repos_and_worktrees(tmp_path):
    from workagent import store_sqlite as sq
    from workagent import store_messages as sm
    from workagent.errors import HarnessError
    db = tmp_path / "s.db"
    sq.init_db(db)
    conn = sq.connect(db)
    _seed_repo_key(conn, "r1")
    _seed_repo_key(conn, "r2")
    _seed_worktree_key(conn, "wt1")
    conn.commit()
    sm.create_message(db, message_id="p1", repos=["r1"])
    row = sm.update_message(db, "p1", related_repos=["r2"], worktrees=["wt1"])
    assert row["related_repos"] == ["r2"]
    assert row["worktrees"] == ["wt1"]
    try:
        sm.update_message(db, "p1", worktrees=["nope"])
    except HarnessError as e:
        assert e.exit_code == 2
    else:
        raise AssertionError("expected HarnessError for unknown worktree")


def test_row_back_compat_missing_new_columns(tmp_path):
    from workagent import store_messages as sm
    row = sm._row({"id": 1, "message_id": "p1", "repos": '["r1"]'})
    assert row["repos"] == ["r1"]
    assert row["related_repos"] == []
    assert row["worktrees"] == []
