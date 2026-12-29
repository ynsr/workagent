"""SQLite repository: schema migrations, trackers, worktrees, runs."""

import re

import pytest

from workagent import store_sqlite as sq


def test_schema_tables_exist(tmp_path):
    db = tmp_path / "state.db"
    sq.init_db(db)
    import sqlite3
    tables = {r[0] for r in sqlite3.connect(db).execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"trackers", "repos", "worktrees", "pr_cache", "runs"} <= tables
    # v16 folded the sessions table into runs: no session entity survives.
    assert "sessions" not in tables


_LEGACY_RUNS_DDL = ("CREATE TABLE runs (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                    " session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,"
                    " command TEXT NOT NULL, args TEXT NOT NULL, exit_code INTEGER,"
                    " created_at TEXT NOT NULL, output TEXT NOT NULL DEFAULT '',"
                    " truncated INTEGER NOT NULL DEFAULT 0,"
                    " validation TEXT NOT NULL DEFAULT '{}', flow_id INTEGER)")

#: Sessions shape for the pre-v16 seeds (transcript identity plus the
#: columns the v5/v6/v15 migrations expect).
_LEGACY_SESSIONS_DDL = (
    "CREATE TABLE sessions (id TEXT PRIMARY KEY NOT NULL,"
    " worktree_ref TEXT, state TEXT NOT NULL,"
    " harness_name TEXT NOT NULL DEFAULT '',"
    " initiator_command TEXT NOT NULL DEFAULT '',"
    " prompt TEXT NOT NULL DEFAULT '',"
    " file_path TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,"
    " session_type TEXT, metadata TEXT NOT NULL DEFAULT '{}', flow_id INTEGER)")

#: The first shipped runs shape (commit 9443366): command/args carry DEFAULTs,
#: so the pre-fold required-column rebuild would want to fire on it.
_V1_RUNS_DDL = ("CREATE TABLE runs (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                " session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,"
                " command TEXT NOT NULL DEFAULT '',"
                " args TEXT NOT NULL DEFAULT '[]', exit_code INTEGER,"
                " created_at TEXT NOT NULL)")


def _seed_legacy_sessions(db, rows: list[tuple], runs: list[tuple]) -> None:
    """Pre-v16 shape: sessions table + runs carrying the sessions FK.

    *rows* are (id, worktree_ref, state, harness_name, initiator_command,
    prompt, file_path, session_type); *runs* are (session_id, command,
    exit_code, output) in insertion order.
    """
    import sqlite3
    with sqlite3.connect(db) as conn:
        conn.execute(_LEGACY_SESSIONS_DDL)
        conn.execute(_LEGACY_RUNS_DDL)
        for r in rows:
            conn.execute("INSERT INTO sessions (id, worktree_ref, state, harness_name,"
                         " initiator_command, prompt, file_path, session_type,"
                         " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '2026-01-01')", r)
        for sid, command, exit_code, output in runs:
            conn.execute("INSERT INTO runs (session_id, command, args, exit_code,"
                         " created_at, output) VALUES (?, ?, '[]', ?, '2026-01-01', ?)",
                         (sid, command, exit_code, output))
    sq._INIT_CACHE.pop(str(db), None)


def test_migrate_v16_folds_sessions_into_runs(tmp_path):
    """v16: transcript columns move onto runs, sessions is dropped, chained
    runs link back to the transcript's first run, transcripts move
    sessions/ → runs/ (old stored paths still resolve)."""
    db = tmp_path / "state.db"
    transcript = tmp_path / "sessions" / "omp" / "feat-x" / "review" / "t-1.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text("{}\n")
    _seed_legacy_sessions(db, [("t-1", "", "finished", "omp", "review",
                               "review this PR", str(transcript), "review")],
                          [("t-1", "review", 0, "harness command: omp review"),
                           ("t-1", "review", 0, "review log")])

    sq.init_db(db)

    import sqlite3
    tables = {r[0] for r in sqlite3.connect(db).execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "sessions" not in tables
    with sq.connect(db) as conn:
        rows = [dict(zip(("id", "file_path", "session_type", "harness_name",
                          "initiator_command", "prompt", "state",
                          "continued_from_run_id"), r))
                for r in conn.execute(
                    "SELECT id, file_path, session_type, harness_name,"
                    " initiator_command, prompt, state, continued_from_run_id"
                    " FROM runs ORDER BY id")]
    assert [r["id"] for r in rows] == [1, 2]
    for r in rows:
        assert r["file_path"].endswith("t-1.jsonl")
        assert r["session_type"] == "review"
        assert r["harness_name"] == "omp"
        assert r["initiator_command"] == "review"
        assert r["prompt"] == "review this PR"
    assert rows[0]["state"] == "preview"     # preview rows stay preview
    assert rows[1]["state"] == "finished"    # execution row takes the session state
    assert rows[0]["continued_from_run_id"] is None
    assert rows[1]["continued_from_run_id"] == 1  # later run → transcript's first run

    # The transcript tree moved, the stored path was rewritten to runs/…
    moved = tmp_path / "runs" / "omp" / "feat-x" / "review" / "t-1.jsonl"
    assert moved.is_file() and not transcript.exists()
    assert rows[1]["file_path"] == str(moved)
    # Old-style stored paths (pre-migration rows/backups) still resolve.
    assert sq.resolve_transcript_path(str(transcript), tmp_path) == moved
    legacy_only = tmp_path / "sessions" / "omp" / "old" / "u.jsonl"
    legacy_only.parent.mkdir(parents=True)
    legacy_only.write_text("{}\n")
    assert sq.resolve_transcript_path(
        str(tmp_path / "runs" / "omp" / "old" / "u.jsonl"), tmp_path) == legacy_only
    # An empty stored path (runs.file_path default) never resolves to the CWD.
    assert sq.resolve_transcript_path("", tmp_path) is None

    # list_runs reads transcript columns straight off the run row.
    listed = sq.list_runs(db)
    assert {r["session_type"] for r in listed} == {"review"}
    assert all(r["file_path"].endswith(".jsonl") for r in listed)


def test_fold_retries_transcript_rehome_after_a_crash(tmp_path):
    """A crash between the fold's commit and the tree move leaves rows naming
    the old root: the next init pass moves the files and repoints the paths
    (and repoints a path whose file never landed)."""
    db = tmp_path / "state.db"
    sq.init_db(db)
    legacy = tmp_path / "sessions" / "omp" / "feat-x" / "review" / "t-9.jsonl"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("{}\n")
    gone = tmp_path / "sessions" / "omp" / "feat-y" / "review" / "t-10.jsonl"
    first = sq.insert_run(db, "review", ["k"], 0, file_path=str(legacy))
    second = sq.insert_run(db, "review", ["k"], 0, file_path=str(gone))
    sq._INIT_CACHE.pop(str(db), None)

    sq.init_db(db)  # already folded: the rehome pass still runs

    moved = tmp_path / "runs" / "omp" / "feat-x" / "review" / "t-9.jsonl"
    assert moved.is_file() and not legacy.exists()
    assert sq.get_run(db, first)["file_path"] == str(moved)
    # No file behind it: the stored path still points at the runs/ target the
    # reader's old-root fallback covers.
    assert sq.get_run(db, second)["file_path"] == str(
        tmp_path / "runs" / "omp" / "feat-y" / "review" / "t-10.jsonl")


def test_migrate_v16_keeps_execution_run_state(tmp_path):
    """Real executions also start with the ``harness command:`` banner but
    carry a second output line — the fold must not stamp them preview."""
    db = tmp_path / "state.db"
    _seed_legacy_sessions(
        db, [("t-1", "", "finished", "omp", "review", "p", "", "review")],
        [("t-1", "review", 0, "harness command: omp review --session-dir x"),
         ("t-1", "review", 1,
          "harness command: omp review --session-dir x\nreview log")])
    sq.init_db(db)
    with sq.connect(db) as conn:
        states = [r[0] for r in conn.execute("SELECT state FROM runs ORDER BY id")]
    assert states == ["preview", "finished"]


def test_init_db_is_idempotent_post_fold(tmp_path):
    """A folded DB probes current and keeps its run transcript columns."""
    db = tmp_path / "state.db"
    sq.init_db(db)
    assert sq._schema_current(db)
    sq._INIT_CACHE.pop(str(db), None)
    sq.init_db(db)
    with sq.connect(db) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(runs)")}
    assert {"worktree_ref", "harness_name", "initiator_command", "prompt",
            "file_path", "session_type", "metadata", "state",
            "continued_from_run_id"} <= cols
    # The dead session_id column is never re-created after the fold.
    assert "session_id" not in cols


def test_migrate_v16_drops_dead_session_id_column(tmp_path):
    """The fold rebuilds runs without the session FK column."""
    db = tmp_path / "state.db"
    _seed_legacy_sessions(db, [("t-1", "", "finished", "omp", "start", "p", "", "start")],
                          [("t-1", "start", 0, "log")])
    sq.init_db(db)
    import sqlite3
    cols = {r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(runs)")}
    assert "session_id" not in cols


def test_migrate_v16_never_reuses_a_deleted_run_id(tmp_path):
    """The fold must not lower sqlite_sequence: a run id issued (and then
    deleted) before the migration is never handed out again."""
    import sqlite3
    db = tmp_path / "state.db"
    _seed_legacy_sessions(
        db, [("t-1", "", "finished", "omp", "start", "p", "", "start")],
        [("t-1", "start", 0, "a"), ("t-1", "start", 0, "b"),
         ("t-1", "start", 0, "c")])
    with sqlite3.connect(db) as conn:
        conn.execute("DELETE FROM runs WHERE id = 3")  # highest id gone pre-fold
    sq._INIT_CACHE.pop(str(db), None)
    sq.init_db(db)
    with sq.connect(db) as conn:
        assert conn.execute("SELECT COALESCE(MAX(id), 0) FROM runs").fetchone()[0] == 2
        assert conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'runs'"
                            ).fetchone()[0] == 3
    assert sq.insert_run(db, "start", [], 0) == 4


def test_migrate_v16_folds_first_shipped_runs_ddl(tmp_path):
    """The oldest runs shape migrates end to end.

    The required-column rebuild must not run before the fold on a DB that
    still has sessions: it would drop session_id from runs while the fold's
    linkage UPDATE still reads it (`no such column: runs.session_id`) and
    the DB could not open at all.
    """
    import sqlite3
    db = tmp_path / "state.db"
    with sqlite3.connect(db) as conn:
        conn.execute(_LEGACY_SESSIONS_DDL)
        conn.execute(_V1_RUNS_DDL)
        conn.execute("INSERT INTO sessions (id, worktree_ref, state, harness_name,"
                     " initiator_command, prompt, file_path, session_type,"
                     " created_at) VALUES ('t-1', 'k', 'finished', 'omp',"
                     " 'review', 'review this PR', '/s/t-1.jsonl', 'review',"
                     " '2026-01-01')")
        conn.execute("INSERT INTO runs (session_id, command, exit_code, created_at)"
                     " VALUES ('t-1', 'review', 0, '2026-01-01')")
    sq._INIT_CACHE.pop(str(db), None)

    sq.init_db(db)

    tables = {r[0] for r in sqlite3.connect(db).execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "sessions" not in tables
    with sq.connect(db) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(runs)")}
        assert "session_id" not in cols
        row = conn.execute("SELECT worktree_ref, harness_name, prompt"
                           " FROM runs").fetchone()
    assert tuple(row) == ("k", "omp", "review this PR")


def test_folded_db_with_stale_session_id_column_is_repaired(tmp_path):
    """A DB folded by an intermediate build still declares session_id NOT NULL.

    migrate_sessions_into_runs returns early (sessions is gone) and
    _schema_current reports current, so nothing else would drop the dead
    column while insert_run no longer fills it — every insert would raise
    NOT NULL and the callers swallow it, silently losing history.
    """
    import sqlite3
    db = tmp_path / "state.db"
    sq.init_db(db)
    _seed_link(db, "k")
    first = sq.insert_run(db, "start", ["k"], 0, worktree_ref="k",
                          harness_name="omp", initiator_command="start",
                          prompt="p", file_path="/s/old.jsonl",
                          session_type="start")
    # Intermediate-build canonical shape plus the stale NOT NULL column.
    with sqlite3.connect(db) as conn:
        conn.execute("DROP TABLE runs")
        conn.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                     " session_id TEXT NOT NULL,"
                     " command TEXT NOT NULL, args TEXT NOT NULL,"
                     " exit_code INTEGER, created_at TEXT NOT NULL,"
                     " output TEXT NOT NULL DEFAULT '',"
                     " truncated INTEGER NOT NULL DEFAULT 0,"
                     " validation TEXT NOT NULL DEFAULT '{}', flow_id INTEGER,"
                     " worktree_ref TEXT NOT NULL DEFAULT '',"
                     " harness_name TEXT NOT NULL DEFAULT '',"
                     " initiator_command TEXT NOT NULL DEFAULT '',"
                     " prompt TEXT NOT NULL DEFAULT '',"
                     " file_path TEXT NOT NULL DEFAULT '',"
                     " session_type TEXT,"
                     " metadata TEXT NOT NULL DEFAULT '{}',"
                     " state TEXT NOT NULL DEFAULT 'finished',"
                     " continued_from_run_id INTEGER)")
        conn.execute("INSERT INTO runs (id, session_id, command, args,"
                     " created_at, worktree_ref, harness_name, initiator_command,"
                     " prompt, file_path, session_type)"
                     " VALUES (?, 'legacy-session', 'start', '[]', '2026-01-01',"
                     " 'k', 'omp', 'start', 'p', '/s/old.jsonl', 'start')",
                     (first,))
    sq._INIT_CACHE.pop(str(db), None)
    # The probe must not treat the unrepaired column set as current: the
    # _INIT_CACHE and lock-retry fast paths would skip the repair.
    assert sq._schema_current(db) is False

    sq.init_db(db)

    with sq.connect(db) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(runs)")}
        assert "session_id" not in cols
    assert sq.insert_run(db, "start", ["k"], 0, worktree_ref="k") == first + 1


def test_half_folded_db_still_drops_sessions(tmp_path):
    """sessions present but runs already rebuilt without session_id.

    An intermediate build of this branch committed the pre-fold rebuild
    (dropping session_id) before the fold raised, so both tables survive
    with no linkage column and every reopen dies on
    `no such column: runs.session_id`. The transcript attribution those rows
    would have received is unrecoverable; init_db must still fold — dropping
    sessions — instead of raising.
    """
    import sqlite3
    db = tmp_path / "state.db"
    with sqlite3.connect(db) as conn:
        conn.execute(_LEGACY_SESSIONS_DDL)
        conn.execute(sq._canonical_ddl()["runs"])
        conn.execute("INSERT INTO sessions (id, worktree_ref, state, harness_name,"
                     " initiator_command, prompt, file_path, session_type,"
                     " created_at) VALUES ('t-1', 'k', 'finished', 'omp',"
                     " 'review', 'review this PR', '/s/t-1.jsonl', 'review',"
                     " '2026-01-01')")
        conn.execute("INSERT INTO runs (command, args, exit_code, created_at)"
                     " VALUES ('review', '[]', 0, '2026-01-01')")
    sq._INIT_CACHE.pop(str(db), None)

    sq.init_db(db)

    tables = {r[0] for r in sqlite3.connect(db).execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "sessions" not in tables
    with sq.connect(db) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(runs)")}
        assert "session_id" not in cols
        assert conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 1
    _seed_link(db, "k")
    assert sq.insert_run(db, "review", ["k"], 0, worktree_ref="k") > 0


def test_session_id_shape():
    sid = sq.gen_session_id()
    assert re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}-\d{3}Z-\d{4}", sid)


def test_migrate_copies_and_deletes(tmp_path):
    import json
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "links.json").write_text(json.dumps({
        "jira:IPG-1": {"worktree": "/wt", "branch": "feat/1",
                       "repo": "/r", "issue_url": "http://j/1"}}))
    (cfg / "pr_cache.json").write_text(json.dumps({
        "feat/1": {"pr": {"number": 1}, "checked_at": "2026-09-20"}}))
    (cfg / "harnesses.json").write_text(json.dumps({}))
    (cfg / "config.json").write_text(json.dumps(
        {"repos": {"r": {"path": "/r"}}}))
    out = sq.migrate_json(cfg, cfg / "state.db")
    assert out["worktrees"] == 1 and out["pr_cache"] == 1
    assert not (cfg / "links.json").exists()
    assert (cfg / "config.json").exists()


def test_migrate_corrupt_aborts(tmp_path):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "links.json").write_text("{broken")
    import pytest
    from workagent.errors import HarnessError
    with pytest.raises(HarnessError):
        sq.migrate_json(cfg, cfg / "state.db")
    assert (cfg / "links.json").exists()  # left in place


def test_issue_cache_roundtrip(tmp_path):
    from workagent import store_sqlite as sq
    db = tmp_path / "state.db"
    sq.init_db(db)
    assert sq.get_issue_cache(db, "jira") == ([], None)
    rows = [{"key": "IPG-1", "title": "t", "url": "u", "status": "To Do",
             "created": "2026-09-01"}]
    sq.set_issue_cache(db, "jira", rows)
    got, fetched_at = sq.get_issue_cache(db, "jira")
    assert got == rows
    assert fetched_at is not None


def test_backfill_maps_explicit_tracker(tmp_path):
    """backfill_trackers_repos: explicit config.json mapping wins (issue #26)."""
    db = tmp_path / "state.db"
    cfg = {"repos": {"proj": {"path": "/x/proj"}},
           "trackers": {"jira:IPG": {"repos": ["/x/proj"]}}}
    out = sq.backfill_trackers_repos(db, cfg)
    assert out["trackers"] == 1 and out["repos"] == 1
    assert out["links"] == 1  # repo loop writes the join link directly
    with sq.connect(db) as conn:
        row = conn.execute("SELECT repo_key FROM tracker_repos"
                           " WHERE tracker_key = 'jira:IPG'").fetchone()
        assert row[0] == "proj"



def test_backfill_preserves_ci_ignore(tmp_path):
    """Issue #184: migrating config.json must not drop repo ci_ignore patterns."""
    import json
    db = tmp_path / "state.db"
    cfg = {"repos": {"proj": {"path": "/x/proj", "ci_ignore": ["trivy:*", "sast"]}},
           "trackers": {"jira:IPG": {"repos": ["/x/proj"]}}}
    sq.backfill_trackers_repos(db, cfg)
    with sq.connect(db) as conn:
        raw = conn.execute("SELECT ci_ignore FROM repos WHERE key_ref = 'proj'").fetchone()[0]
    assert json.loads(raw) == ["trivy:*", "sast"]
    # Re-running the backfill (idempotent) keeps the value.
    sq.backfill_trackers_repos(db, cfg)
    with sq.connect(db) as conn:
        raw = conn.execute("SELECT ci_ignore FROM repos WHERE key_ref = 'proj'").fetchone()[0]
    assert json.loads(raw) == ["trivy:*", "sast"]
    # Re-running with config.json omitting ci_ignore must not clobber existing SQLite value.
    cfg_without = {"repos": {"proj": {"path": "/x/proj"}},
                   "trackers": {"jira:IPG": {"repos": ["/x/proj"]}}}
    sq.backfill_trackers_repos(db, cfg_without)
    with sq.connect(db) as conn:
        raw = conn.execute("SELECT ci_ignore FROM repos WHERE key_ref = 'proj'").fetchone()[0]
    assert json.loads(raw) == ["trivy:*", "sast"]

def test_backfill_derives_tracker(tmp_path):
    """No explicit mapping → derive_tracker writes the join link (issue #26)."""
    db = tmp_path / "state.db"
    cfg = {"repos": {"r1": {"path": "/x/r1"}}, "trackers": {}}
    out = sq.backfill_trackers_repos(db, cfg, derive_tracker=lambda p: "github:o/r")
    assert out["repos"] == 1
    with sq.connect(db) as conn:
        row = conn.execute("SELECT tracker_key FROM tracker_repos"
                           " WHERE repo_key = 'r1'").fetchone()
        assert row[0] == "github:o/r"


def test_backfill_missing_tracker_raises(tmp_path):
    """No mapping and no derivation → ValueError naming the repo."""
    import pytest
    db = tmp_path / "state.db"
    cfg = {"repos": {"r1": {"path": "/x/r1"}}, "trackers": {}}
    with pytest.raises(ValueError, match="r1"):
        sq.backfill_trackers_repos(db, cfg)


def test_load_links_returns_repo_path(tmp_path):
    """load_links_rows resolves entry['repo'] to the registry path, not key_ref."""
    db = tmp_path / "state.db"
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO trackers (key_ref, vendor, remote_url) VALUES ('jira:IPG', 'jira', 'jira:IPG')")
        conn.execute("INSERT INTO repos (key_ref, path, name)"
                     " VALUES ('proj', '/x/proj', 'proj')")
        conn.execute("INSERT INTO tracker_repos (tracker_key, repo_key)"
                     " VALUES ('jira:IPG', 'proj')")
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at)"
                     " VALUES ('jira:IPG-1', '/wt', 'b', 'proj', '2026-01-01T00:00:00+00:00')")
    assert sq.load_links_rows(db)["jira:IPG-1"]["repo"] == "/x/proj"


def test_backfill_repairs_null_legacy_rows(tmp_path):
    """Legacy repos rows (path-keyed, tracker_key NULL — pre-#26 schema)
    are repaired in place: key_ref preserved, tracker filled, link written."""
    import sqlite3
    db = tmp_path / "state.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE trackers (key_ref TEXT PRIMARY KEY)")
        conn.execute("CREATE TABLE repos (key_ref TEXT PRIMARY KEY,"
                     " path TEXT UNIQUE NOT NULL, name TEXT NOT NULL DEFAULT '',"
                     " tracker_key TEXT, remote TEXT NOT NULL DEFAULT '',"
                     " tool TEXT NOT NULL DEFAULT '')")
        conn.execute("CREATE TABLE tracker_repos (tracker_key TEXT NOT NULL,"
                     " repo_key TEXT NOT NULL,"
                     " PRIMARY KEY (tracker_key, repo_key))")
        conn.execute("INSERT INTO repos (key_ref, path, name, tracker_key)"
                     " VALUES ('/x/proj', '/x/proj', 'proj', NULL)")
    cfg = {"repos": {"proj": {"path": "/x/proj"}},
           "trackers": {"jira:IPG": {"repos": ["/x/proj"]}}}
    sq.backfill_trackers_repos(db, cfg)
    with sq.connect(db) as conn:
        row = conn.execute("SELECT key_ref FROM repos").fetchone()
        assert row[0] == "/x/proj"
        assert conn.execute("SELECT COUNT(*) FROM trackers").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM tracker_repos").fetchone()[0] == 1


def test_normalize_vendor_enum():
    """Vendor is a closed enum: jira/github accepted (any case), rest rejected."""
    assert sq.normalize_vendor("") == ""
    assert sq.normalize_vendor("JIRA") == "jira"
    assert sq.normalize_vendor(" github ") == "github"
    assert sq.normalize_vendor("gitlab") == "github"  # legacy remap
    with pytest.raises(ValueError, match="must be one of jira, github"):
        sq.normalize_vendor("Custom")


def test_tracker_meta_derivation():
    """_tracker_meta derives mandatory vendor/remote_url from every key shape."""
    assert sq._tracker_meta("github:o/r") == ("github", "https://github.com/o/r")
    assert sq._tracker_meta("gitlab:h/g/r") == ("github", "https://h/g/r")
    # jira remote_url uses jira's configured site when available.
    vendor, url = sq._tracker_meta("jira:IPG")
    assert vendor == "jira" and (url == "jira:IPG" or url.endswith("/browse/IPG"))
    assert sq._tracker_meta("weird") == ("github", "weird")


def test_upsert_tracker_preserves_vendor_on_blank_ensure(tmp_path):
    """Blank ensure-upserts never clobber an explicitly-set enum vendor."""
    db = tmp_path / "state.db"
    sq.upsert_tracker(db, "jira:IPG", vendor="github", remote_url="https://x")
    sq.add_tracker_repo(db, "jira:IPG", "/r")
    row = sq.load_tracker_rows(db)[0]
    assert (row["vendor"], row["remote_url"]) == ("github", "https://x")


def test_upsert_tracker_rejects_non_enum_vendor(tmp_path):
    """upsert_tracker enforces the enum at the store boundary too."""
    import pytest as _pytest
    db = tmp_path / "state.db"
    with _pytest.raises(ValueError, match="must be one of"):
        sq.upsert_tracker(db, "jira:IPG", vendor="Custom")


def test_migrate_v2_repairs_non_enum_vendor(tmp_path):
    """Legacy rows carrying off-enum vendors are remapped into the enum."""
    import sqlite3
    db = tmp_path / "state.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE trackers (key_ref TEXT PRIMARY KEY,"
                     " vendor TEXT NOT NULL DEFAULT '',"
                     " remote_url TEXT NOT NULL DEFAULT '')")
        conn.execute("INSERT INTO trackers VALUES ('jira:X', 'unknown', 'jira:X')")
        conn.execute("INSERT INTO trackers VALUES ('github:o/r', 'gitlab', 'https://h/g/r')")
    sq.init_db(db)
    with sq.connect(db) as conn:
        rows = dict(conn.execute("SELECT key_ref, vendor FROM trackers"))
    assert rows == {"jira:X": "jira", "github:o/r": "github"}


def test_migrate_v2_repairs_legacy_trackers_and_drops_column(tmp_path):
    """Legacy DB: vendor/remote_url backfilled, tracker_key links seeded, column dropped."""
    import sqlite3
    db = tmp_path / "state.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE trackers (key_ref TEXT PRIMARY KEY)")
        conn.execute("CREATE TABLE repos (key_ref TEXT PRIMARY KEY,"
                     " path TEXT UNIQUE NOT NULL, name TEXT NOT NULL DEFAULT '',"
                     " tracker_key TEXT, remote TEXT NOT NULL DEFAULT '',"
                     " tool TEXT NOT NULL DEFAULT '')")
        conn.execute("CREATE TABLE tracker_repos (tracker_key TEXT NOT NULL,"
                     " repo_key TEXT NOT NULL,"
                     " PRIMARY KEY (tracker_key, repo_key))")
        conn.execute("INSERT INTO trackers (key_ref) VALUES ('github:o/r')")
        conn.execute("INSERT INTO repos (key_ref, path, name, tracker_key)"
                     " VALUES ('r', '/r', 'r', 'github:o/r')")
    sq.init_db(db)
    with sq.connect(db) as conn:
        t = conn.execute("SELECT vendor, remote_url FROM trackers").fetchone()
        assert t[0] == "github" and t[1] == "https://github.com/o/r"
        assert conn.execute("SELECT COUNT(*) FROM tracker_repos").fetchone()[0] == 1
        cols = {r[1] for r in conn.execute("PRAGMA table_info(repos)")}
        assert "tracker_key" not in cols

def test_remove_repo_row_cascades_and_unlinked_register_keeps_row(tmp_path):
    """remove_repo_row cascades joins/worktrees; register_repo_row_unlinked
    must only refresh remote/tool — never delete the repo row."""
    db = tmp_path / "state.db"
    sq.init_db(db)
    sq.register_repo_row(db, "proj", "/proj", "jira:IPG")
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at)"
                     " VALUES ('k', '/wt', 'b', 'proj', '2026-01-01T00:00:00+00:00')")
    # runs/flows carry no FK to the repo (or worktrees): both are purged.
    sq.insert_run(db, "start", ["k"], 0, worktree_ref="k",
                  prompt="p", file_path="/f/k.jsonl")
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO flows (template_label, worktree_ref,"
                     " created_at, modified_at)"
                     " VALUES ('f', 'k', '2026-01-01', '2026-01-01')")
    assert sq.remove_repo_row(db, "proj") is True
    with sq.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM repos").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM tracker_repos").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM worktrees").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM flows").fetchone()[0] == 0
    # re-register, then the unlinked refresh keeps the row
    sq.register_repo_row(db, "proj", "/proj", "jira:IPG")
    sq.register_repo_row_unlinked(db, "proj", "/proj", remote="https://x/y", tool="gh")
    with sq.connect(db) as conn:
        row = conn.execute("SELECT remote, tool FROM repos WHERE key_ref = 'proj'").fetchone()
        assert row == ("https://x/y", "gh")
    assert sq.remove_repo_row(db, "missing") is False

def test_migrate_worktrees_branch_scope_allows_same_branch_per_repo(tmp_path):
    """Legacy UNIQUE(branch) → UNIQUE(repo_key, branch): same branch in two repos."""
    import sqlite3
    db = tmp_path / "state.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE repos (key_ref TEXT PRIMARY KEY, path TEXT UNIQUE NOT NULL,"
                     " name TEXT NOT NULL DEFAULT '', remote TEXT NOT NULL DEFAULT '',"
                     " tool TEXT NOT NULL DEFAULT '')")
        conn.execute("CREATE TABLE worktrees (ref_key TEXT PRIMARY KEY NOT NULL,"
                     " path TEXT UNIQUE NOT NULL, branch TEXT UNIQUE NOT NULL,"
                     " repo_key TEXT, issue_url TEXT NOT NULL DEFAULT '',"
                     " pr_url TEXT NOT NULL DEFAULT '', added_at TEXT NOT NULL,"
                     " payload TEXT NOT NULL DEFAULT '{}', active INTEGER NOT NULL DEFAULT 1)")
        conn.execute("INSERT INTO repos VALUES ('a', '/r/a', 'a', '', '')")
        conn.execute("INSERT INTO repos VALUES ('b', '/r/b', 'b', '', '')")
        conn.execute("INSERT INTO worktrees VALUES ('k1', '/wt/a', 'feat/X', 'a', '', '', '2026-01-01T00:00:00+00:00', '{}', 1)")
    sq.init_db(db)
    with sq.connect(db) as conn:
        idx_cols = [{row[2] for row in conn.execute(f'PRAGMA index_info("{r[1]}")')}
                    for r in conn.execute("PRAGMA index_list(worktrees)")]
        assert {"repo_key", "branch"} in idx_cols
        assert {"branch"} not in [c for c, r in
                                  zip(idx_cols, conn.execute("PRAGMA index_list(worktrees)")) if r[2]]
        # second repo may now track the same branch name
        conn.execute("INSERT INTO worktrees VALUES ('k2', '/wt/b', 'feat/X', 'b', '', '', '2026-01-01T00:00:00+00:00', '{}', 1, '', '[]', '')")
        assert conn.execute("SELECT COUNT(*) FROM worktrees").fetchone()[0] == 2


def test_migrate_worktrees_branch_scope_idempotent(tmp_path):
    """Second init_db is a no-op (rows + composite index survive)."""
    db = tmp_path / "state.db"
    sq.init_db(db)
    sq.init_db(db)
    with sq.connect(db) as conn:
        idx_cols = [{row[2] for row in conn.execute(f'PRAGMA index_info("{r[1]}")')}
                    for r in conn.execute("PRAGMA index_list(worktrees)")]
        assert {"repo_key", "branch"} in idx_cols


def test_register_repo_row_same_path_rename_rekeys_children(tmp_path):
    """Issue #30: same-path re-register under a new name re-keys joins +
    worktrees instead of dying on the FK constraint."""
    db = tmp_path / "state.db"
    sq.init_db(db)
    sq.register_repo_row(db, "proj", "/proj", "jira:IPG")
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at)"
                     " VALUES ('k', '/wt', 'b', 'proj', '2026-01-01T00:00:00+00:00')")
    sq.register_repo_row(db, "proj-renamed", "/proj", "jira:IPG")
    with sq.connect(db) as conn:
        assert conn.execute("SELECT key_ref FROM repos").fetchall() == [("proj-renamed",)]
        assert conn.execute("SELECT repo_key FROM tracker_repos").fetchall() == [("proj-renamed",)]
        assert conn.execute("SELECT repo_key FROM worktrees").fetchall() == [("proj-renamed",)]

def test_cache_review_stats_roundtrip(tmp_path, monkeypatch, isolated_config):
    """Issue #28: cache_review_stats persists reviews/unresolved/resolved."""
    from workagent import store
    monkeypatch.setattr(store, "_sqlite_path", lambda: tmp_path / "state.db")
    store.cache_review_stats("feat/x", {"reviews": 2, "unresolved": 1, "resolved": 3},
                             sha="abc")
    cached = store.load_pr_cache()["feat/x"]
    assert (cached["reviews"], cached["unresolved"], cached["resolved"]) == (2, 1, 3)
    assert cached["reviews_sha"] == "abc"
    assert "reviews_checked_at" in cached
    store.cache_review_stats("feat/x", None)
    assert store.load_pr_cache()["feat/x"]["reviews"] == 2


def test_worktree_count_for_repo(tmp_path):
    db = tmp_path / "state.db"
    sq.init_db(db)
    sq.register_repo_row(db, "proj", "/proj", "jira:IPG")
    assert sq.worktree_count_for_repo(db, "proj") == 0
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at)"
                     " VALUES ('k', '/wt', 'b', 'proj', '2026-01-01T00:00:00+00:00')")
    assert sq.worktree_count_for_repo(db, "proj") == 1


def test_migrate_worktrees_active_defaults_to_active(tmp_path):
    from workagent import store_sqlite as sq
    db = tmp_path / "state.db"
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
            " VALUES ('k1', '/tmp/w1', 'b1', NULL, '2026-01-01', '{}')")
    sq._migrate_worktrees_active(sq.connect(db))
    with sq.connect(db) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(worktrees)")}
        assert "active" in cols
        assert conn.execute("SELECT active FROM worktrees WHERE ref_key='k1'").fetchone()[0] == 1


def test_migrate_worktrees_active_idempotent(tmp_path):
    from workagent import store_sqlite as sq
    db = tmp_path / "state.db"
    sq.init_db(db)
    with sq.connect(db) as conn:
        sq._migrate_worktrees_active(conn)
        sq._migrate_worktrees_active(conn)
        with conn:
            conn.execute("UPDATE worktrees SET active=1 WHERE 0")



def test_migrate_v16_folds_pre_rename_runtime_column(tmp_path):
    """Pre-rename DBs carry sessions.runtime_name: the fold must land it on
    runs.harness_name instead of dropping the harness name."""
    import sqlite3
    db = tmp_path / "state.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY NOT NULL,"
                     " worktree_ref TEXT, state TEXT NOT NULL,"
                     " runtime_name TEXT NOT NULL DEFAULT '',"
                     " initiator_command TEXT NOT NULL DEFAULT '',"
                     " prompt TEXT NOT NULL DEFAULT '',"
                     " file_path TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,"
                     " session_type TEXT, metadata TEXT NOT NULL DEFAULT '{}')")
        conn.execute(_LEGACY_RUNS_DDL)
        conn.execute("INSERT INTO sessions (id, state, runtime_name, initiator_command,"
                     " prompt, file_path, created_at)"
                     " VALUES ('s1', 'running', 'omp', 'start', 'p', '/tmp/s.jsonl', '2026-01-01')")
        conn.execute("INSERT INTO runs (session_id, command, args, created_at)"
                     " VALUES ('s1', 'start', '[]', '2026-01-01')")
    sq._INIT_CACHE.pop(str(db), None)
    sq.init_db(db)
    with sq.connect(db) as conn:
        assert conn.execute("SELECT harness_name FROM runs").fetchone()[0] == "omp"


def test_init_db_folds_legacy_schema(tmp_path):
    """init_db on a DB that still has sessions ends folded and current."""
    db = tmp_path / "state.db"
    _seed_legacy_sessions(db, [("s1", "", "finished", "omp", "start", "p", "", "start")],
                          [("s1", "start", 0, "log")])
    assert not sq._schema_current(db)
    sq.init_db(db)
    assert sq._schema_current(db)

def test_load_links_rows_filters_inactive(tmp_path):
    from workagent import store_sqlite as sq, store_links as sl
    db = tmp_path / "state.db"
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload, active)"
            " VALUES ('a', '/tmp/wa', 'ba', NULL, '2026-01-01', '{}', 1),"
            " ('d', '/tmp/wd', 'bd', NULL, '2026-01-01', '{}', 0)")
    assert set(sl.load_links_rows(db).keys()) == {"a"}
    all_rows = sl.load_links_rows(db, include_inactive=True)
    assert set(all_rows.keys()) == {"a", "d"}
    assert all_rows["d"]["active"] == 0


def test_set_worktree_active_round_trip(tmp_path):
    from workagent import store_sqlite as sq, store_links as sl
    db = tmp_path / "state.db"
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
            " VALUES ('k1', '/tmp/w1', 'b1', NULL, '2026-01-01', '{}')")
    sl.set_worktree_active(db, "k1", False)
    assert "k1" not in sl.load_links_rows(db)
    assert sl.load_links_rows(db, include_inactive=True)["k1"]["active"] == 0
    sl.set_worktree_active(db, "k1", True)
    assert sl.load_links_rows(db)["k1"]["active"] == 1


def test_delete_worktree_row_leaves_disk(tmp_path):
    from workagent import store_sqlite as sq, store_links as sl
    db = tmp_path / "state.db"
    sq.init_db(db)
    wt = tmp_path / "wt1"
    wt.mkdir()
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
            " VALUES ('k1', ?, 'b1', NULL, '2026-01-01', '{}')", (str(wt),))
    sl.delete_worktree_row(db, "k1")
    assert wt.exists()
    with sq.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM worktrees WHERE ref_key='k1'").fetchone()[0] == 0
    import pytest
    from workagent.errors import HarnessError
    with pytest.raises(HarnessError):
        sl.delete_worktree_row(db, "k1")


def test_save_links_rows_never_resets_active(tmp_path):
    from workagent import store_sqlite as sq, store_links as sl
    db = tmp_path / "state.db"
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
            " VALUES ('k1', '/tmp/w1', 'b1', NULL, '2026-01-01', '{}')")
    sl.set_worktree_active(db, "k1", False)
    rows = sl.load_links_rows(db, include_inactive=True)
    assert rows["k1"]["active"] == 0
    sl.save_links_rows(db, rows)  # re-save must not resurrect
    assert "k1" not in sl.load_links_rows(db)
    assert sl.load_links_rows(db, include_inactive=True)["k1"]["active"] == 0

def test_migrate_v16_backfills_session_type_from_prompt(tmp_path):
    """Pre-v6 rows carry no session_type; the fix-comments prompt header is
    the only surviving discriminator, so the fold lands fix_comments."""
    import sqlite3
    db = tmp_path / "state.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY NOT NULL,"
                     " worktree_ref TEXT, state TEXT NOT NULL,"
                     " harness_name TEXT NOT NULL DEFAULT '',"
                     " initiator_command TEXT NOT NULL DEFAULT '',"
                     " prompt TEXT NOT NULL DEFAULT '',"
                     " file_path TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL)")
        conn.execute(_LEGACY_RUNS_DDL)
        conn.execute("INSERT INTO sessions (id, state, harness_name, initiator_command,"
                     " prompt, file_path, created_at)"
                     " VALUES ('s1', 'finished', 'omp', 'omp', ?, '/f', '2026-01-01')",
                     ("Fix all open (not-resolved) review comments on this PR/MR: https://x/1",))
        conn.execute("INSERT INTO runs (session_id, command, args, created_at)"
                     " VALUES ('s1', 'omp', '[]', '2026-01-01')")
    sq._INIT_CACHE.pop(str(db), None)
    sq.init_db(db)
    with sq.connect(db) as conn:
        row = conn.execute("SELECT session_type, metadata FROM runs").fetchone()
        assert row[0] == "fix_comments"
        assert row[1] == "{}"


def test_derive_session_type_matrix():
    assert sq.derive_session_type("start", False) == "start"
    assert sq.derive_session_type("sync", False) == "sync"
    assert sq.derive_session_type("review", False) == "review"
    assert sq.derive_session_type("review", True) == "fix_comments"
    assert sq.derive_session_type("cleanup", False) is None
    assert sq.derive_session_type("", False) is None


def test_derive_session_type_adhoc_is_custom_action():
    assert sq.derive_session_type("adhoc", False) == "custom_action"


def _seed_link(db, key: str) -> None:
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
            " VALUES (?, ?, 'b', NULL, '2026-01-01', '{}')",
            (key, f"/tmp/{key}"))


def _run_row(db, ref: str = "") -> int:
    return sq.insert_run(db, "start", [], 0, worktree_ref=ref,
                         file_path=f"/f/{ref or 'repo'}.jsonl")


def test_latest_review_run_resolves_from_runs(tmp_path):
    """The ref's latest non-running review-kind run is the one to continue."""
    db = tmp_path / "state.db"
    sq.init_db(db)
    _seed_link(db, "k")
    rid = sq.insert_run(db, "review", ["k"], 0, worktree_ref="k",
                        session_type="review", file_path="/tmp/x.jsonl")
    assert sq.latest_review_run(db, "k")["id"] == rid


def test_latest_review_run_skips_running_and_other_kinds(tmp_path):
    db = tmp_path / "state.db"
    sq.init_db(db)
    _seed_link(db, "k")
    _seed_link(db, "other")
    done = sq.insert_run(db, "review", ["k"], 0, worktree_ref="k",
                         session_type="review", file_path="/old.jsonl")
    sq.insert_run(db, "review", ["k"], None, worktree_ref="k",
                  session_type="review", file_path="/running.jsonl",
                  state="running")
    sq.insert_run(db, "start", ["k"], 0, worktree_ref="k",
                  session_type="start", file_path="/start.jsonl")
    sq.insert_run(db, "review", ["other"], 0, worktree_ref="other",
                  session_type="review", file_path="/other.jsonl")
    assert sq.latest_review_run(db, "k")["id"] == done
    assert sq.latest_review_run(db, "nope") is None


def test_run_metadata_merges(tmp_path):
    db = tmp_path / "state.db"
    sq.init_db(db)
    _seed_link(db, "k")
    rid = sq.insert_run(db, "review", ["k"], 0, worktree_ref="k",
                        metadata={"flow_id": 7})
    out = sq.set_run_metadata(db, rid,
                              {"review_comments_fixed_at": "2026-09-26T00:00:00+00:00"})
    assert out == {"flow_id": 7,
                   "review_comments_fixed_at": "2026-09-26T00:00:00+00:00"}
    assert sq.get_run(db, rid)["metadata"]["review_comments_fixed_at"].startswith(
        "2026-09-26")
    with pytest.raises(KeyError):
        sq.set_run_metadata(db, 999, {"x": 1})


def test_insert_run_rejects_bad_type_and_state(tmp_path):
    db = tmp_path / "state.db"
    sq.init_db(db)
    with pytest.raises(ValueError):
        sq.insert_run(db, "x", [], 0, session_type="nonsense")
    with pytest.raises(ValueError):
        sq.insert_run(db, "x", [], 0, state="nonsense")
    assert sq.list_runs(db) == []


def test_finish_run_states(tmp_path):
    db = tmp_path / "state.db"
    sq.init_db(db)
    rid = sq.insert_run(db, "start", ["k"], None, state="running")
    assert sq.get_run(db, rid)["state"] == "running"
    sq.finish_run(db, rid, "finished")
    assert sq.get_run(db, rid)["state"] == "finished"
    sq.finish_run(db, rid, "failed")
    assert sq.get_run(db, rid)["state"] == "failed"
    with pytest.raises(ValueError, match="unknown run state"):
        sq.finish_run(db, rid, "nonsense")


def test_finish_run_preview_state(tmp_path):
    db = tmp_path / "state.db"
    sq.init_db(db)
    rid = sq.insert_run(db, "sync", ["k"], None, state="running")
    sq.finish_run(db, rid, "preview")
    assert sq.get_run(db, rid)["state"] == "preview"


def test_get_run_carries_transcript_identity(tmp_path):
    db = tmp_path / "state.db"
    sq.init_db(db)
    _seed_link(db, "k")
    rid = sq.insert_run(db, "review", ["k"], 0, worktree_ref="k",
                        harness_name="omp", initiator_command="review",
                        prompt="p", file_path="/f/x.jsonl",
                        session_type="review", metadata={"a": 1},
                        validation={"attempt": 2})
    row = sq.get_run(db, rid)
    assert row["args"] == ["k"]
    assert row["validation"] == {"attempt": 2}
    assert row["metadata"] == {"a": 1}
    assert (row["harness_name"], row["initiator_command"], row["prompt"],
            row["file_path"], row["session_type"]) == (
        "omp", "review", "p", "/f/x.jsonl", "review")
    assert sq.get_run(db, 999) is None


def test_run_by_file_path_resolves_newest_and_rekeys(tmp_path):
    db = tmp_path / "state.db"
    sq.init_db(db)
    _seed_link(db, "k")
    sq.insert_run(db, "review", ["k"], 0, worktree_ref="k",
                  file_path="/f/t.jsonl")
    new = sq.insert_run(db, "review", ["k"], 0, worktree_ref="k",
                        file_path="/f/t.jsonl")
    assert sq.run_by_file_path(db, "/f/t.jsonl")["id"] == new
    sq.set_run_file_path(db, new, "/f/minted-9.jsonl")
    assert sq.run_by_file_path(db, "/f/minted-9.jsonl")["id"] == new
    assert sq.run_by_file_path(db, "") is None
    assert sq.run_by_file_path(db, "/f/nope.jsonl") is None


def test_list_runs_carries_transcript_columns(tmp_path):
    db = tmp_path / "state.db"
    sq.init_db(db)
    _seed_link(db, "k")
    rid = sq.insert_run(db, "start", ["k"], 3, worktree_ref="k",
                        harness_name="omp", initiator_command="omp start",
                        prompt="do it", file_path="/f/s.jsonl",
                        session_type="start",
                        metadata={"branch_path": "feat-x"},
                        state="failed", output=["one", "two"])
    row = sq.list_runs(db)[0]
    assert row["id"] == rid
    assert row["exit_code"] == 3
    assert row["metadata"] == {"branch_path": "feat-x"}
    assert row["state"] == "failed"
    assert row["harness_name"] == "omp"
    assert row["initiator_command"] == "omp start"
    assert "prompt" not in row  # never projected: /api/runs polls this
    assert row["file_path"] == "/f/s.jsonl"
    assert row["session_type"] == "start"
    assert row["output"] == "one\ntwo"


def test_worktree_hard_delete_purges_its_runs(tmp_path):
    """The v26 cascade drops this ref's runs; repo-scoped rows survive."""
    from workagent import store_links as sl
    db = tmp_path / "state.db"
    sq.init_db(db)
    _seed_link(db, "k")
    _seed_link(db, "k2")
    _run_row(db, "k")
    other = _run_row(db, "k2")
    repo = _run_row(db, "")
    sl.delete_worktree_row(db, "k")
    ids = {r["id"] for r in sq.list_runs(db, include_deleted_worktrees=True)}
    assert ids == {other, repo}


def test_save_links_prune_purges_orphan_runs(tmp_path):
    """The links sweep drops pruned worktrees' runs, never repo-scoped rows."""
    from workagent import store_links as sl
    db = tmp_path / "state.db"
    sq.init_db(db)
    _seed_link(db, "keep")
    _seed_link(db, "gone")
    kept = _run_row(db, "keep")
    _run_row(db, "gone")
    repo = _run_row(db, "")
    sl.save_links_rows(db, {"keep": {"worktree": "/tmp/keep", "branch": "b",
                                     "repo": "/tmp/rk"}})
    ids = {r["id"] for r in sq.list_runs(db, include_deleted_worktrees=True)}
    assert ids == {kept, repo}
    sl.save_links_rows(db, {})
    assert [r["id"] for r in sq.list_runs(db, include_deleted_worktrees=True)] == [repo]


def test_gc_soft_deleted_purges_runs(tmp_path):
    from workagent import store_links as sl
    db = tmp_path / "state.db"
    sq.init_db(db)
    _seed_link(db, "k")
    _run_row(db, "k")
    repo = _run_row(db, "")
    with sq.connect(db) as conn:
        conn.execute("UPDATE worktrees SET deleted_at = '2020-01-01T00:00:00+00:00'"
                     " WHERE ref_key = 'k'")
    assert [r["ref_key"] for r in sl.gc_soft_deleted(db)] == ["k"]
    ids = {r["id"] for r in sq.list_runs(db, include_deleted_worktrees=True)}
    assert ids == {repo}


def test_repos_name_unique_fresh_db(tmp_path):
    """Issue #54: fresh DBs enforce a UNIQUE name on repos (second name dies)."""
    import sqlite3
    db = tmp_path / "state.db"
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO repos (key_ref, path, name) VALUES ('a', '/r/a', 'dup')")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO repos (key_ref, path, name) VALUES ('b', '/r/b', 'dup')")


def test_migrate_repos_name_unique_dedupes_legacy_rows(tmp_path):
    """Issue #54: legacy DBs with duplicate repo names migrate (first wins,
    later rows renamed name-2/name-3) and gain the UNIQUE index."""
    import sqlite3
    db = tmp_path / "state.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE repos (key_ref TEXT PRIMARY KEY, path TEXT UNIQUE NOT NULL,"
                     " name TEXT NOT NULL DEFAULT '', remote TEXT NOT NULL DEFAULT '',"
                     " tool TEXT NOT NULL DEFAULT '')")
        conn.execute("INSERT INTO repos VALUES ('a', '/r/a', 'dup', '', '')")
        conn.execute("INSERT INTO repos VALUES ('b', '/r/b', 'dup', '', '')")
    sq.init_db(db)
    with sq.connect(db) as conn:
        names = sorted(r[0] for r in conn.execute("SELECT name FROM repos"))
        assert names == ["dup", "dup-2"]
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO repos (key_ref, path, name) VALUES ('c', '/r/c', 'dup')")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO repos (key_ref, path, name) VALUES ('d', '/r/d', 'dup-2')")

def test_register_repo_row_rejects_name_collision(tmp_path):
    """Issue #54: registering a taken name for another path fails fast."""
    from workagent.errors import HarnessError
    db = tmp_path / "state.db"
    sq.init_db(db)
    sq.register_repo_row(db, "proj", "/proj", "jira:IPG")
    with pytest.raises(HarnessError, match="already registered"):
        sq.register_repo_row(db, "proj", "/other", "jira:IPG")


def test_register_repo_row_unlinked_rejects_taken_name(tmp_path):
    """Issue #54/PR #56: unlinked refresh raises on a taken name (no silent re-key)."""
    from workagent.errors import HarnessError
    db = tmp_path / "state.db"
    sq.init_db(db)
    sq.register_repo_row(db, "proj", "/proj", "jira:IPG")
    sq.register_repo_row(db, "other", "/other", "jira:IPG")
    with pytest.raises(HarnessError, match="already registered"):
        sq.register_repo_row_unlinked(db, "proj", "/other")
    with sq.connect(db) as conn:
        rows = {r[0]: r[1] for r in conn.execute("SELECT key_ref, name FROM repos")}
        assert rows == {"proj": "proj", "other": "other"}


def test_migrate_repos_unique_name_keeps_unique_padded_name(tmp_path):
    """Issue #54/PR #56: migration rewrites only colliding/empty names."""
    import sqlite3
    db = tmp_path / "state.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE repos (key_ref TEXT PRIMARY KEY, path TEXT UNIQUE NOT NULL,"
                     " name TEXT NOT NULL, remote TEXT, tool TEXT)")
        conn.execute("INSERT INTO repos VALUES ('a', '/r/a', '  spaced  ', '', '')")
        conn.execute("INSERT INTO repos VALUES ('b', '/r/b', 'dup', '', '')")
        conn.execute("INSERT INTO repos VALUES ('c', '/r/c', 'dup', '', '')")
    sq.init_db(db)
    with sq.connect(db) as conn:
        names = {r[0]: r[1] for r in conn.execute("SELECT key_ref, name FROM repos")}
        assert names["a"] == "  spaced  "
        assert sorted([names["b"], names["c"]]) == ["dup", "dup-2"]


def test_insert_run_inherits_flow_id_by_file_path(tmp_path):
    """A row joining a transcript inherits its flow tagging; no path, no flow."""
    db = tmp_path / "state.db"
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO flows (id, template_label, created_at, modified_at)"
                     " VALUES (7, 'tpl', '2026-01-01', '2026-01-01')")
    _seed_link(db, "k")
    first = sq.insert_run(db, "start", ["k"], 0, worktree_ref="k",
                          file_path="/f/t.jsonl", flow_id=7)
    second = sq.insert_run(db, "start", ["k"], 0, worktree_ref="k",
                           file_path="/f/t.jsonl")
    assert sq.get_run(db, first)["flow_id"] == 7
    assert sq.get_run(db, second)["flow_id"] == 7
    plain = sq.insert_run(db, "start", ["k"], 0, worktree_ref="k")
    assert sq.get_run(db, plain)["flow_id"] is None
    other = sq.insert_run(db, "start", ["k"], 0, worktree_ref="k",
                          file_path="/f/other.jsonl")
    assert sq.get_run(db, other)["flow_id"] is None


def test_change_log_triggers_and_pruning(tmp_path):
    """T10.1: change_log table + AFTER INSERT/UPDATE/DELETE triggers on all 6 tables + pruning."""
    db = tmp_path / "state.db"
    sq.init_db(db)
    with sq.connect(db) as conn:
        triggers = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger'")}
        assert sq._CDC_TRIGGER_NAMES <= triggers

        # Insert, update, delete across all 6 tracked tables
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, added_at) VALUES (?, ?, ?, ?)",
            ("jira:IPG-1", "/tmp/wt1", "feat/1", "2026-01-01T00:00:00Z"),
        )
        conn.execute("UPDATE worktrees SET pr_url = 'https://pr/1' WHERE ref_key = 'jira:IPG-1'")

        conn.execute(
            "INSERT INTO runs (command, args, created_at, worktree_ref) VALUES (?, ?, ?, ?)",
            ("start", "[]", "2026-01-01T00:00:00Z", "jira:IPG-1"),
        )
        conn.execute("UPDATE runs SET state = 'succeeded' WHERE id = 1")
        conn.execute("DELETE FROM runs WHERE id = 1")

        conn.execute(
            "INSERT INTO flows (template_label, worktree_ref, created_at, modified_at) VALUES (?, ?, ?, ?)",
            ("default", "jira:IPG-1", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
        )
        conn.execute("UPDATE flows SET status = 'running' WHERE id = 1")
        conn.execute("DELETE FROM flows WHERE id = 1")

        conn.execute(
            "INSERT INTO messages (message_id, added_at) VALUES (?, ?)",
            ("msg-1", "2026-01-01T00:00:00Z"),
        )
        conn.execute("UPDATE messages SET content = 'hi' WHERE message_id = 'msg-1'")
        conn.execute("DELETE FROM messages WHERE message_id = 'msg-1'")

        conn.execute(
            "INSERT INTO pr_cache (branch, payload, checked_at) VALUES (?, ?, ?)",
            ("feat/1", "{}", "2026-01-01T00:00:00Z"),
        )
        conn.execute("UPDATE pr_cache SET payload = '{\"ok\":true}' WHERE branch = 'feat/1'")
        conn.execute("DELETE FROM pr_cache WHERE branch = 'feat/1'")

        conn.execute(
            "INSERT INTO prodtest_items (issue_key, updated_at) VALUES (?, ?)",
            ("IPG-1", "2026-01-01T00:00:00Z"),
        )
        conn.execute("UPDATE prodtest_items SET status = 'passed' WHERE issue_key = 'IPG-1'")
        conn.execute("DELETE FROM prodtest_items WHERE issue_key = 'IPG-1'")

        conn.execute(
            "INSERT INTO schedules (name, cron_expr, timezone, target_kind, target_label, created_at, modified_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("nightly", "0 2 * * *", "UTC", "command", "review --all", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
        )
        conn.execute("UPDATE schedules SET enabled = 0 WHERE name = 'nightly'")
        conn.execute("DELETE FROM schedules WHERE name = 'nightly'")

        conn.execute(
            "INSERT INTO pr_candidates_cache (source, payload, fetched_at) VALUES (?, ?, ?)",
            ("prs", "[]", "2026-01-01T00:00:00Z"),
        )
        conn.execute("UPDATE pr_candidates_cache SET payload = '[{}]' WHERE source = 'prs'")
        conn.execute("DELETE FROM pr_candidates_cache WHERE source = 'prs'")

        conn.execute(
            "INSERT INTO issue_cache (source, payload, fetched_at) VALUES (?, ?, ?)",
            ("jira:mine90", "[]", "2026-01-01T00:00:00Z"),
        )
        conn.execute("UPDATE issue_cache SET payload = '[{}]' WHERE source = 'jira:mine90'")
        conn.execute("DELETE FROM issue_cache WHERE source = 'jira:mine90'")

        conn.execute(
            "INSERT INTO release_diff_cache (repo_key, count, fetched_at) VALUES (?, ?, ?)",
            ("demo", 1, "2026-01-01T00:00:00Z"),
        )
        conn.execute("UPDATE release_diff_cache SET count = 2 WHERE repo_key = 'demo'")
        conn.execute("DELETE FROM release_diff_cache WHERE repo_key = 'demo'")

        conn.execute(
            "INSERT INTO repos (key_ref, path, name) VALUES (?, ?, ?)",
            ("demo", "/tmp/demo", "demo"),
        )
        conn.execute("UPDATE repos SET tool = 'gh' WHERE key_ref = 'demo'")
        conn.execute("DELETE FROM repos WHERE key_ref = 'demo'")

        conn.execute(
            "INSERT INTO trackers (key_ref, remote_url, vendor) VALUES (?, ?, ?)",
            ("jira:IPG", "https://jira.example.com", "jira"),
        )
        conn.execute("UPDATE trackers SET is_enabled = 0 WHERE key_ref = 'jira:IPG'")
        conn.execute("DELETE FROM trackers WHERE key_ref = 'jira:IPG'")

        conn.execute(
            "INSERT INTO pr_checks (worktree_ref, name, updated_at) VALUES (?, ?, ?)",
            ("jira:IPG-1", "lint", "2026-01-01T00:00:00Z"),
        )
        conn.execute("UPDATE pr_checks SET conclusion = 'success' WHERE worktree_ref = 'jira:IPG-1'")
        conn.execute("DELETE FROM pr_checks WHERE worktree_ref = 'jira:IPG-1'")

        conn.execute(
            "INSERT INTO pr_review_threads (worktree_ref, thread_id, updated_at) VALUES (?, ?, ?)",
            ("jira:IPG-1", "t-1", "2026-01-01T00:00:00Z"),
        )
        conn.execute("UPDATE pr_review_threads SET resolved = 1 WHERE worktree_ref = 'jira:IPG-1'")
        conn.execute("DELETE FROM pr_review_threads WHERE worktree_ref = 'jira:IPG-1'")

        conn.execute(
            "INSERT INTO release_caps (cache_key, payload, updated_at) VALUES (?, ?, ?)",
            ("gh|/tmp/demo|main", "{}", "2026-01-01T00:00:00Z"),
        )
        conn.execute("UPDATE release_caps SET payload = '{\"strategy\":[\"ff-push\"]}' WHERE cache_key = 'gh|/tmp/demo|main'")
        conn.execute("DELETE FROM release_caps WHERE cache_key = 'gh|/tmp/demo|main'")

        conn.execute(
            "INSERT INTO harness_options (harness, payload, updated_at) VALUES (?, ?, ?)",
            ("agy", "{}", "2026-01-01T00:00:00Z"),
        )
        conn.execute("UPDATE harness_options SET payload = '{\"models\":[]}' WHERE harness = 'agy'")
        conn.execute("DELETE FROM harness_options WHERE harness = 'agy'")

        conn.execute(
            "INSERT INTO prodtest_release_runs (repo_key, release_branch, release_sha, status, started_at) "
            "VALUES (?, ?, ?, ?, ?)",
            ("svc", "release", "abc123", "running", "2026-01-01T00:00:00Z"),
        )
        conn.execute("UPDATE prodtest_release_runs SET status = 'passed' WHERE repo_key = 'svc'")
        conn.execute("DELETE FROM prodtest_release_runs WHERE repo_key = 'svc'")

        conn.execute(
            "INSERT INTO artifacts (id, filename, created_at, updated_at) "
            "VALUES (?, ?, ?, ?)",
            ("art_deadbeef", "spec.md", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
        )
        conn.execute("UPDATE artifacts SET filename = 'spec-v2.md' WHERE id = 'art_deadbeef'")
        conn.execute("DELETE FROM artifacts WHERE id = 'art_deadbeef'")

        conn.execute(
            "INSERT INTO pipeline_templates (label, name, spec_json, created_at, modified_at) "
            "VALUES (?, ?, ?, ?, ?)",
            ("tpl_a", "Tpl A", "{}", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
        )
        conn.execute("UPDATE pipeline_templates SET name = 'Tpl B' WHERE label = 'tpl_a'")
        conn.execute("DELETE FROM pipeline_templates WHERE label = 'tpl_a'")

        conn.execute(
            "INSERT INTO pipelines (id, name, spec_json, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            ("pipe_deadbeef", "Demo", "{}", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
        )
        conn.execute("UPDATE pipelines SET status = 'running' WHERE id = 'pipe_deadbeef'")
        conn.execute(
            "INSERT INTO pipeline_waves (pipeline_id, wave_index, name, updated_at) "
            "VALUES (?, ?, ?, ?)",
            ("pipe_deadbeef", 0, "w0", "2026-01-01T00:00:00Z"),
        )
        conn.execute("UPDATE pipeline_waves SET status = 'running' WHERE pipeline_id = 'pipe_deadbeef'")
        conn.execute(
            "INSERT INTO pipeline_items (pipeline_id, item_id, wave_index, kind, ref, spec_json, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("pipe_deadbeef", "i0", 0, "action", "r#1", "{}", "2026-01-01T00:00:00Z"),
        )
        conn.execute("UPDATE pipeline_items SET status = 'running' WHERE pipeline_id = 'pipe_deadbeef'")
        conn.execute("DELETE FROM pipeline_items WHERE pipeline_id = 'pipe_deadbeef'")
        conn.execute("DELETE FROM pipeline_waves WHERE pipeline_id = 'pipe_deadbeef'")
        conn.execute("DELETE FROM pipelines WHERE id = 'pipe_deadbeef'")

        conn.execute(
            "INSERT INTO notifications (source, event, uri, harness, status, payload_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("engine", "done", "omp://session/s1", "omp", "pending", "{}", "2026-01-01T00:00:00Z"),
        )
        conn.execute("UPDATE notifications SET status = 'sent' WHERE id = 1")
        conn.execute("DELETE FROM notifications WHERE id = 1")

        conn.execute(
            "INSERT INTO tool_bugs (id, tool_name, title, fingerprint, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("bug_deadbeef", "gitsmith", "Crash", "fp1", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
        )
        conn.execute("UPDATE tool_bugs SET status = 'filed' WHERE id = 'bug_deadbeef'")
        conn.execute("DELETE FROM tool_bugs WHERE id = 'bug_deadbeef'")

        conn.execute("DELETE FROM worktrees WHERE ref_key = 'jira:IPG-1'")

    events = sq.read_change_log(db, after_seq=0, limit=100)
    assert len(events) == 72
    by_table_op = {(e["table"], e["op"]) for e in events}
    for tbl, _ in sq.CDC_TABLES:
        for op in ("insert", "update", "delete"):
            assert (tbl, op) in by_table_op
    assert sq.latest_change_seq(db) == events[-1]["seq"]

    # Pruning keeps at most max_rows newest entries
    deleted = sq.prune_change_log(db, max_rows=5)
    assert deleted == 67
    remaining = sq.read_change_log(db, after_seq=0, limit=100)
    assert len(remaining) == 5
    assert [e["seq"] for e in remaining] == [e["seq"] for e in events[-5:]]
    # Pruning when already <= max_rows is a no-op
    assert sq.prune_change_log(db, max_rows=5) == 0


def test_schedules_table_crud_and_lease(tmp_path):
    """T13.1: schedules table CRUD, unique name, and atomic lease claiming."""
    db = tmp_path / "state.db"
    sq.init_db(db)

    created = sq.add_schedule(
        db,
        name="Daily PR review",
        cron_expr="0 9 * * 1-5",
        timezone_name="UTC",
        target_kind="command",
        target_label="review --all",
        args_json={"yes": True},
        enabled=True,
        next_run_at="2026-01-01T09:00:00+00:00",
    )
    assert created["id"] >= 1
    assert created["name"] == "Daily PR review"
    assert created["enabled"] is True
    assert created["args"] == {"yes": True}

    assert sq.get_schedule(db, created["id"])["name"] == "Daily PR review"
    assert sq.get_schedule(db, "Daily PR review")["id"] == created["id"]
    assert len(sq.list_schedules(db)) == 1

    # Lease claim: due at 09:00, second claim within lease returns empty
    claimed = sq.claim_due_schedules(
        db,
        now_iso="2026-01-01T09:00:00+00:00",
        lease_until_iso="2026-01-01T09:01:00+00:00",
    )
    assert len(claimed) == 1
    assert claimed[0]["id"] == created["id"]
    assert sq.claim_due_schedules(
        db,
        now_iso="2026-01-01T09:00:30+00:00",
        lease_until_iso="2026-01-01T09:01:30+00:00",
    ) == []

    # Record run clears lease and advances next_run_at
    updated = sq.record_schedule_run(
        db,
        created["id"],
        last_run_at="2026-01-01T09:00:05+00:00",
        next_run_at="2026-01-02T09:00:00+00:00",
        last_run_id=None,
    )
    assert updated["last_run_at"] == "2026-01-01T09:00:05+00:00"
    assert updated["next_run_at"] == "2026-01-02T09:00:00+00:00"
    assert updated["lease_until"] == ""

    # Update & remove
    toggled = sq.update_schedule(db, created["id"], enabled=False)
    assert toggled["enabled"] is False
    assert sq.remove_schedule(db, created["id"]) is True
    assert sq.list_schedules(db) == []


def test_pr_cache_single_row_update_does_not_churn_other_rows(isolated_config):
    """Updating one branch in pr_cache must upsert only that row (no full-table DELETE+INSERT)."""
    from workagent import store

    db = sq.db_path()
    sq.init_db(db)
    store.cache_pr_status("feat/one", {"number": 1, "state": "open"}, repo="/repo")
    store.cache_pr_status("feat/two", {"number": 2, "state": "open"}, repo="/repo")
    seq_before = sq.latest_change_seq(db)

    store.cache_ci_status("feat/one", "success", sha="abc123", repo="/repo")
    events = sq.read_change_log(db, after_seq=seq_before)
    pr_events = [e for e in events if e["table"] == "pr_cache"]
    assert len(pr_events) == 1
    assert "/repo\x1ffeat/one" in pr_events[0]["row_key"]


def test_runs_retry_lineage_schema_and_migration_idempotent(tmp_path):
    db = tmp_path / "state.db"
    sq.init_db(db)
    assert sq._schema_current(db) is True
    with sq.connect(db) as conn:
        sq._migrate_runs_retry_lineage(conn)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(runs)")}
        assert {"retry_of_run_id", "attempt_number", "failure_phase"} <= cols
        idxs = {r[1] for r in conn.execute("PRAGMA index_list(runs)")}
        assert "idx_runs_retry_of" in idxs


def test_insert_finish_and_lineage_helpers(tmp_path):
    from workagent import store_flows as sf

    db = tmp_path / "state.db"
    sq.init_db(db)
    flow = sf.create_flow(db, template_label="t", worktree_ref="")
    fid = flow["id"]

    r1 = sq.insert_run(
        db, "start", ["X"], None, state="running",
        flow_id=fid, step_index=0, session_type="start",
    )
    sq.finish_run(db, r1, "failed", exit_code=1, failure_phase="harness")
    row1 = sq.get_run(db, r1, include_deleted_worktrees=True)
    assert row1["attempt_number"] == 1
    assert row1["retry_of_run_id"] is None
    assert row1["failure_phase"] == "harness"

    # Backfill helper updates failure_phase on an already-failed row when unset
    r_bf = sq.insert_run(
        db, "review", ["X"], None, state="running",
        flow_id=fid, step_index=1, session_type="review",
    )
    sq.finish_run(db, r_bf, "failed", exit_code=1)
    sq.set_run_failure_phase(db, r_bf, "harness")
    assert sq.get_run(db, r_bf, include_deleted_worktrees=True)["failure_phase"] == "harness"
    # Does not overwrite an already-set phase
    sq.set_run_failure_phase(db, r_bf, "deterministic")
    assert sq.get_run(db, r_bf, include_deleted_worktrees=True)["failure_phase"] == "harness"

    r2 = sq.insert_run(
        db, "start", ["X"], None, state="running",
        flow_id=fid, step_index=0, session_type="start",
        retry_of_run_id=r1, attempt_number=2,
    )
    sq.finish_run(db, r2, "finished", exit_code=0)

    latest = sq.latest_step_run(db, fid, step_index=0)
    assert latest is not None and latest["id"] == r2
    assert sq.retried_by_map(db, [r1, r2]) == {r1: r2}

    listed = sq.list_runs(db, include_deleted_worktrees=True)
    by_id = {r["id"]: r for r in listed}
    assert by_id[r2]["retry_of_run_id"] == r1
    assert by_id[r2]["attempt_number"] == 2
    assert by_id[r1]["failure_phase"] == "harness"

    hook = sq.insert_run(
        db, "flow", ["pre_execution"], None, state="running",
        flow_id=fid, step_index=None, session_type="flow_pre_execution",
        metadata={"step": "pre_execution"},
    )
    sq.finish_run(db, hook, "failed", exit_code=1, failure_phase="pre_execution")
    latest_hook = sq.latest_step_run(db, fid, session_type="flow_pre_execution")
    assert latest_hook is not None and latest_hook["id"] == hook


def test_retry_of_run_id_set_null_on_parent_delete(tmp_path):
    db = tmp_path / "state.db"
    sq.init_db(db)
    r1 = sq.insert_run(db, "sync", ["X"], 1, state="failed", failure_phase="deterministic")
    r2 = sq.insert_run(db, "sync", ["X"], 0, state="finished", retry_of_run_id=r1, attempt_number=2)
    with sq.connect(db) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("DELETE FROM runs WHERE id = ?", (r1,))
    row2 = sq.get_run(db, r2, include_deleted_worktrees=True)
    assert row2["retry_of_run_id"] is None
    assert row2["attempt_number"] == 2
    assert sq.retried_by_map(db, [r1, r2]) == {}


def test_connect_concurrent_wal_init_does_not_raise_locked(tmp_path):
    """Concurrent connect() on a fresh DB retries SQLITE_BUSY during WAL switch."""
    import threading

    for i in range(20):
        db = tmp_path / f"concurrent_{i}" / "state.db"
        barrier = threading.Barrier(4)
        errors: list[Exception] = []

        def worker():
            barrier.wait()
            try:
                sq.connect(db).close()
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
        assert not errors, f"round {i} failed: {errors}"
