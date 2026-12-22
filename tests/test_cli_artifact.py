"""Tests for `workagent artifact` CLI subcommands."""

from __future__ import annotations

import json
import sys

from typer.testing import CliRunner

from workagent import cli, store, store_sqlite as sq

runner = CliRunner()


def test_artifact_cli_crud_json(tmp_path):
    src = tmp_path / "design.md"
    src.write_text("# Design v1\n", encoding="utf-8")

    res = runner.invoke(
        cli.app,
        [
            "artifact",
            "add",
            str(src),
            "--kind",
            "spec",
            "--worktree",
            "github:ynsr/workagent#300",
            "--prodtest",
            "github:ynsr/workagent#300",
            "--json",
        ],
    )
    assert res.exit_code == 0, res.output
    art = json.loads(res.stdout)["artifact"]
    art_id = art["id"]
    assert art_id.startswith("art_")
    assert art["kind"] == "spec"
    assert art["filename"] == "design.md"

    # list
    res = runner.invoke(
        cli.app,
        ["artifact", "list", "--worktree", "github:ynsr/workagent#300", "--json"],
    )
    assert res.exit_code == 0, res.output
    listed = json.loads(res.stdout)["artifacts"]
    assert [a["id"] for a in listed] == [art_id]

    # update
    src_v2 = tmp_path / "design-v2.md"
    src_v2.write_text("# Design v2\n", encoding="utf-8")
    res = runner.invoke(
        cli.app,
        ["artifact", "update", art_id, str(src_v2), "--note", "v2", "--json"],
    )
    assert res.exit_code == 0, res.output
    upd = json.loads(res.stdout)
    assert upd["artifact"]["current_version"] == 2
    assert upd["version"]["version"] == 2

    # read latest & v1
    res = runner.invoke(cli.app, ["artifact", "read", art_id, "--json"])
    assert res.exit_code == 0, res.output
    payload = json.loads(res.stdout)
    assert payload["content"] == "# Design v2\n"
    assert [v["version"] for v in payload["versions"]] == [2, 1]

    res = runner.invoke(cli.app, ["artifact", "read", art_id, "--version", "1"])
    assert res.exit_code == 0, res.output
    assert res.stdout == "# Design v1\n"

    # read to --output
    out_file = tmp_path / "out.md"
    res = runner.invoke(cli.app, ["artifact", "read", art_id, "--output", str(out_file)])
    assert res.exit_code == 0, res.output
    assert out_file.read_text(encoding="utf-8") == "# Design v2\n"

    # non-TTY delete without --yes -> exit 2
    res = runner.invoke(cli.app, ["artifact", "delete", art_id])
    assert res.exit_code == 2

    # delete with --yes
    res = runner.invoke(cli.app, ["artifact", "delete", art_id, "--yes", "--json"])
    assert res.exit_code == 0, res.output
    assert json.loads(res.stdout)["deleted"] == art_id


def test_artifact_add_stdin_requires_name():
    res = runner.invoke(cli.app, ["artifact", "add", "-"], input="hello")
    assert res.exit_code == 2

    res = runner.invoke(
        cli.app,
        ["artifact", "add", "-", "--name", "notes.txt", "--json"],
        input="hello stdin\n",
    )
    assert res.exit_code == 0, res.output
    art = json.loads(res.stdout)["artifact"]
    assert art["filename"] == "notes.txt"
    _, _, raw = store.read_artifact_content(art["id"])
    assert raw == b"hello stdin\n"


def test_artifact_env_and_cwd_auto_detection(tmp_path, monkeypatch):
    db = sq.db_path()
    sq.init_db(db)
    wt = tmp_path / "wt" / "feat"
    wt.mkdir(parents=True)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, added_at, deleted_at) "
            "VALUES (?, ?, ?, '2026-01-01T00:00:00Z', '')",
            ("wt:cwd", str(wt), "feat/x"),
        )
    monkeypatch.chdir(wt)
    monkeypatch.delenv("WORKAGENT_WORKTREE_REF", raising=False)
    monkeypatch.setenv("WORKAGENT_PRODTEST_REF", "jira:IPG-99")

    res = runner.invoke(
        cli.app,
        ["artifact", "add", "-", "--name", "pt.md", "--json"],
        input="# pt\n",
    )
    assert res.exit_code == 0, res.output
    art = json.loads(res.stdout)["artifact"]
    assert art["worktree_ref"] == "wt:cwd"
    assert art["prodtest_ref"] == "jira:IPG-99"
    assert art["kind"] == "prodtest"


def test_artifact_read_ambiguity_exits_2(tmp_path):
    store.add_artifact("same.md", b"a", worktree_ref="wt:1")
    store.add_artifact("same.md", b"b", worktree_ref="wt:2")

    res = runner.invoke(cli.app, ["artifact", "read", "same.md"])
    assert res.exit_code == 2
    assert "ambiguous" in res.output.lower()


def test_artifact_survives_worktree_hard_delete(tmp_path):
    db = sq.db_path()
    sq.init_db(db)
    repo = tmp_path / "repo"
    wt = tmp_path / "wt"
    repo.mkdir()
    wt.mkdir()
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO repos (key_ref, path, name) VALUES ('r', ?, 'r')",
            (str(repo),),
        )
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, deleted_at) "
            "VALUES ('github:o/r#42', ?, 'feat/42', 'r', '2026-01-01T00:00:00Z', '')",
            (str(wt),),
        )
    art = store.add_artifact(
        "postmortem.md",
        b"# Survives teardown\n",
        worktree_ref="github:o/r#42",
        prodtest_ref="github:o/r#42",
    )
    # Simulate hard-deleting the worktree row (same SQL teardown used by cleanup --hard-delete)
    with sq.connect(db) as conn:
        conn.execute("DELETE FROM worktrees WHERE ref_key = 'github:o/r#42'")
        conn.commit()

    # Artifact and snapshot remain queryable by ID, worktree_ref, and prodtest_ref
    res = runner.invoke(
        cli.app,
        ["artifact", "list", "--worktree", "github:o/r#42", "--json"],
    )
    assert res.exit_code == 0
    assert [a["id"] for a in json.loads(res.stdout)["artifacts"]] == [art["id"]]

    res = runner.invoke(cli.app, ["artifact", "read", art["id"]])
    assert res.exit_code == 0
    assert res.stdout == "# Survives teardown\n"


def test_artifact_empty_flags_override_autodetect_and_update_empty_name_fails(tmp_path, monkeypatch):
    db = sq.db_path()
    sq.init_db(db)
    wt = tmp_path / "wt" / "feat"
    wt.mkdir(parents=True)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, added_at, deleted_at) "
            "VALUES (?, ?, ?, '2026-01-01T00:00:00Z', '')",
            ("wt:cwd", str(wt), "feat/x"),
        )
    monkeypatch.chdir(wt)
    monkeypatch.setenv("WORKAGENT_WORKTREE_REF", "wt:env")
    monkeypatch.setenv("WORKAGENT_PRODTEST_REF", "jira:IPG-99")

    res = runner.invoke(
        cli.app,
        [
            "artifact",
            "add",
            "-",
            "--name",
            "global.md",
            "--worktree",
            "",
            "--prodtest",
            "",
            "--json",
        ],
        input="# global\n",
    )
    assert res.exit_code == 0, res.output
    art = json.loads(res.stdout)["artifact"]
    assert art["worktree_ref"] == ""
    assert art["prodtest_ref"] == ""
    assert art["kind"] == "doc"

    v2 = tmp_path / "v2.md"
    v2.write_text("# v2\n", encoding="utf-8")
    res_bad = runner.invoke(
        cli.app,
        ["artifact", "update", art["id"], str(v2), "--name", ""],
    )
    assert res_bad.exit_code == 2


def test_run_harness_does_not_leak_non_worktree_run_key(tmp_path, monkeypatch):
    import os
    from workagent import backend, cli_harness, cli_validate

    seen: dict[str, str | None] = {}

    class _FakeHarness:
        watches_headless = False
        supports_acp = True

        def session_file_flag(self, path, metadata=None):
            return []

        def command_argv(self, prompt, workdir, extra_args=None, **kwargs):
            return ["echo", "ok"]

        def launch_acp(self, prompt, workdir, **kwargs):
            seen["WORKAGENT_WORKTREE_REF"] = os.environ.get("WORKAGENT_WORKTREE_REF")
            return 0

        def extract_last_assistant_text(self, path, max_chars=None):
            return "JOB_DONE"

    def _fake_validate(*, run_once, prompt, **kwargs):
        res = run_once(prompt)
        return {"verdict": "JOB_DONE", "attempts": 1, "runs": [{"output": res["transcript"]}]}

    monkeypatch.setattr(backend, "get_harness", lambda name: _FakeHarness())
    monkeypatch.setattr(cli_validate, "validate_headless", _fake_validate)
    monkeypatch.delenv("WORKAGENT_WORKTREE_REF", raising=False)
    wt = tmp_path / "unlinked"
    wt.mkdir()
    cli_harness._run_harness(
        "fake",
        "hello",
        str(wt),
        str(wt),
        no_tty=True,
        launch=False,
        result={"command": "orchestrate"},
        json_output=False,
        run_key="orchestrate",
        acp=True,
    )
    assert seen["WORKAGENT_WORKTREE_REF"] is None
    assert "WORKAGENT_WORKTREE_REF" not in os.environ
