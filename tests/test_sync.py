"""sync engine: dirty check, local merge, CHANGELOG auto-resolve, push, rebase."""

from __future__ import annotations

import subprocess
from pathlib import Path


from workagent import sync


def _git(*args, cwd):
    subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True)


def _init_repo(path: Path, default: str = "main") -> Path:
    path.mkdir(parents=True)
    _git("init", "-q", "-b", default, cwd=path)
    _git("config", "user.email", "t@t", cwd=path)
    _git("config", "user.name", "t", cwd=path)
    return path


def _commit(path: Path, files: dict[str, str], msg: str) -> None:
    for name, content in files.items():
        p = Path(path) / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    _git("add", "-A", cwd=path)
    _git("commit", "-q", "-m", msg, cwd=path)


def _bare_origin(tmp_path: Path, default: str = "main") -> Path:
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", default, str(origin)],
                   check=True, capture_output=True)
    return origin


def _seed_and_clone(tmp_path: Path, files: dict[str, str]) -> tuple[Path, Path]:
    """Bare origin + working clone with an initial commit pushed."""
    origin = _bare_origin(tmp_path)
    seed = tmp_path / "seed"
    _git("clone", "-q", str(origin), str(seed), cwd=tmp_path)
    _git("config", "user.email", "t@t", cwd=seed)
    _git("config", "user.name", "t", cwd=seed)
    _commit(seed, files, "c0")
    _git("push", "-q", "origin", "main", cwd=seed)
    wt = tmp_path / "wt"
    _git("clone", "-q", str(origin), str(wt), cwd=tmp_path)
    _git("config", "user.email", "t@t", cwd=wt)
    _git("config", "user.name", "t", cwd=wt)
    return origin, wt


def _push_from_sibling(tmp_path, wt: Path, files: dict[str, str]) -> None:
    """Advance origin/main from a sibling clone (origin is bare)."""
    other = tmp_path / "other"
    if not other.exists():
        _git("clone", "-q", str(tmp_path / "origin.git"), str(other), cwd=tmp_path)
        _git("config", "user.email", "t@t", cwd=other)
        _git("config", "user.name", "t", cwd=other)
    _commit(other, files, "on-main")
    _git("push", "-q", "origin", "main", cwd=other)
    return other


def test_dirty_files(tmp_path):
    wt = _init_repo(tmp_path / "wt")
    _commit(wt, {"a.txt": "a\n", "b.txt": "b\n"}, "c0")
    (wt / "a.txt").write_text("dirty\n")
    (wt / "c.txt").write_text("untracked\n")
    assert sync.dirty_files(wt) == ["a.txt", "c.txt"]


def test_dirty_files_empty(tmp_path):
    wt = _init_repo(tmp_path / "clean")
    _commit(wt, {"a.txt": "a\n"}, "c0")
    assert sync.dirty_files(wt) == []


def test_local_merge_up_to_date(tmp_path):
    _, wt = _seed_and_clone(tmp_path, {"f.txt": "1\n"})
    out = sync.local_merge(wt, "main")
    assert out["status"] == "up-to-date"


def test_local_merge_fast_forward(tmp_path):
    _, wt = _seed_and_clone(tmp_path, {"f.txt": "1\n"})
    _git("checkout", "-q", "-b", "feat/x", cwd=wt)
    _commit(wt, {"feat.txt": "f\n"}, "feat")
    _push_from_sibling(tmp_path, wt, {"main.txt": "m\n"})
    out = sync.local_merge(wt, "main")
    assert out["status"] == "merged"
    assert (wt / "main.txt").read_text() == "m\n"
    assert (wt / "feat.txt").read_text() == "f\n"


def test_local_merge_conflict_lists_files(tmp_path):
    _, wt = _seed_and_clone(tmp_path, {"shared.txt": "base\n"})
    _git("checkout", "-q", "-b", "feat/x", cwd=wt)
    _commit(wt, {"shared.txt": "feature\n"}, "feat")
    _push_from_sibling(tmp_path, wt, {"shared.txt": "mainline\n"})
    out = sync.local_merge(wt, "main")
    assert out["status"] == "conflict"
    assert out["conflicts"] == ["shared.txt"]


CHANGELOG_OURS = """# Changelog

## Unreleased

- ours one
- ours two

## 1.0.0

- old
"""

CHANGELOG_THEIRS = """# Changelog

## Unreleased

- theirs only
- ours one

## 1.0.0

- old
"""

CHANGELOG_MERGED = """# Changelog

## Unreleased

- ours one
- ours two
- theirs only

## 1.0.0

- old
"""


def test_unreleased_union_keeps_both():
    assert sync.unreleased_union(CHANGELOG_OURS, CHANGELOG_THEIRS) == CHANGELOG_MERGED


def test_unreleased_union_rejects_other_conflicts():
    theirs = CHANGELOG_THEIRS.replace("- old", "- old changed")
    assert sync.unreleased_union(CHANGELOG_OURS, theirs) is None


def test_unreleased_union_rejects_missing_section():
    theirs = CHANGELOG_THEIRS.replace("## Unreleased", "## Changes")
    assert sync.unreleased_union(CHANGELOG_OURS, theirs) is None


CHANGELOG_BASE = CHANGELOG_OURS
CHANGELOG_THEIRS_RELEASED = """# Changelog

## Unreleased

- theirs only
- ours one

## 1.2.0 - 2026-09-20

- new release

## 1.0.0

- old
"""

CHANGELOG_RELEASED_MERGED = """# Changelog

## Unreleased

- ours one
- ours two
- theirs only

## 1.2.0 - 2026-09-20

- new release

## 1.0.0

- old
"""


def test_unreleased_union_with_base_keeps_released_sections():
    assert sync.unreleased_union(
        CHANGELOG_OURS, CHANGELOG_THEIRS_RELEASED,
        base=CHANGELOG_BASE) == CHANGELOG_RELEASED_MERGED


def test_unreleased_union_with_base_rejects_released_change():
    ours_changed = CHANGELOG_OURS.replace("- old", "- old changed")
    assert sync.unreleased_union(
        ours_changed, CHANGELOG_THEIRS_RELEASED,
        base=CHANGELOG_BASE) is None


def test_unreleased_union_without_base_still_strict():
    assert sync.unreleased_union(
        CHANGELOG_OURS, CHANGELOG_THEIRS_RELEASED) is None


def test_prune_released_from_unreleased():
    text = CHANGELOG_RELEASED_MERGED.replace(
        "- theirs only\n", "- theirs only\n- new release\n", 1)
    pruned = sync.prune_released_from_unreleased(text)
    assert pruned is not None
    unreleased = pruned.split("## Unreleased")[1].split("## 1.2.0")[0]
    assert "- new release" not in unreleased
    assert "- ours one" in unreleased and "- theirs only" in unreleased
    assert "- new release" in pruned.split("## 1.2.0")[1]


def test_prune_released_from_unreleased_noop():
    assert sync.prune_released_from_unreleased(CHANGELOG_MERGED) is None
    assert sync.prune_released_from_unreleased("# Changelog\n") is None


def test_prune_merged_changelog_amends(tmp_path):
    _, wt = _seed_and_clone(tmp_path, {"CHANGELOG.md": CHANGELOG_OURS})
    _git("checkout", "-q", "-b", "feat/x", cwd=wt)
    _commit(wt, {"CHANGELOG.md": CHANGELOG_OURS.replace(
        "## 1.0.0", "## Unreleased\n\n- new release\n\n## 1.0.0")}, "feat")
    _push_from_sibling(tmp_path, wt, {"CHANGELOG.md": CHANGELOG_THEIRS_RELEASED})
    out = sync.local_merge(wt, "main")
    assert out["status"] == "merged"
    # local_merge already runs the post-merge verify (repair + idempotent
    # prune, amended in place): the released duplicate is gone here.
    merged = (wt / "CHANGELOG.md").read_text()
    unreleased = merged.split("## Unreleased")[1].split("## 1.2.0")[0]
    assert "- new release" not in unreleased
    assert "- new release" in merged.split("## 1.2.0")[1]
    before = subprocess.run(["git", "-C", str(wt), "rev-parse", "HEAD"],
                            check=True, capture_output=True, text=True).stdout.strip()
    # Nothing left to prune now; a second call is a no-op.
    assert sync.prune_merged_changelog(wt) is False
    after = subprocess.run(["git", "-C", str(wt), "rev-parse", "HEAD"],
                           check=True, capture_output=True, text=True).stdout.strip()
    assert after == before
def test_auto_resolve_changelog_with_released_addition(tmp_path):
    _, wt = _seed_and_clone(tmp_path, {"CHANGELOG.md": CHANGELOG_OURS})
    _git("checkout", "-q", "-b", "feat/x", cwd=wt)
    _commit(wt, {"CHANGELOG.md": CHANGELOG_OURS.replace("- ours one\n", "- ours one\n- ours two\n")}, "feat")
    _push_from_sibling(tmp_path, wt, {"CHANGELOG.md": CHANGELOG_THEIRS_RELEASED})
    out = sync.local_merge(wt, "main")
    assert out["conflicts"] == ["CHANGELOG.md"]
    assert sync.auto_resolve_changelog(wt, out["conflicts"]) is True
    assert (wt / "CHANGELOG.md").read_text() == CHANGELOG_RELEASED_MERGED
    r = subprocess.run(["git", "diff", "--name-only", "--diff-filter=U"],
                       cwd=str(wt), capture_output=True, text=True, check=False)
    assert r.stdout.strip() == ""

PX_BASE = """# Changelog

## Unreleased

## v3.2.190
### 2026-09-20

- old thing
"""

PX_OURS = """# Changelog

## Unreleased

- my feature entry

## v3.2.190
### 2026-09-20

- old thing
"""

PX_THEIRS = """# Changelog

## Unreleased

## v3.2.191
### 2026-09-30

- other released thing

## v3.2.190
### 2026-09-20

- old thing
"""


def test_issue36_union_keeps_branch_entry_unreleased():
    """Issue #36: the resolver must not glue the branch entry to `## vX`."""
    merged = sync.unreleased_union(PX_OURS, PX_THEIRS, base=PX_BASE)
    assert merged is not None
    assert "## Unreleased\n\n- my feature entry\n\n## v3.2.191" in merged
    assert "- my feature entry\n## v3.2.191" not in merged


def test_issue36_repair_moves_misfiled_entry_back():
    """Issue #36: a clean merge that files the entry under the new release
    is repaired — the entry returns to Unreleased, the release keeps its own."""
    misfiled = ("# Changelog\n\n## Unreleased\n\n## v3.2.191\n### 2026-09-30\n\n"
                "- my feature entry\n- other released thing\n\n"
                "## v3.2.190\n### 2026-09-20\n\n- old thing\n")
    fixed = sync.repair_misplaced_unreleased(misfiled, PX_BASE, PX_OURS, PX_THEIRS)
    assert fixed is not None
    assert "## Unreleased\n\n- my feature entry\n\n## v3.2.191" in fixed
    assert "- other released thing" in fixed.split("## v3.2.191")[1]


def test_issue36_repair_ignores_consumed_release():
    """A release that legitimately consumed the entry is prune's case, not
    repair's: theirs released the same line, so the repair must not steal."""
    consumed_theirs = PX_THEIRS.replace("- other released thing",
                                        "- my feature entry")
    merged = ("# Changelog\n\n## Unreleased\n\n## v3.2.191\n### 2026-09-30\n\n"
              "- my feature entry\n\n## v3.2.190\n### 2026-09-20\n\n- old thing\n")
    assert sync.repair_misplaced_unreleased(
        merged, PX_BASE, PX_OURS, consumed_theirs) is None


def test_issue36_wrapped_bullets_survive_union():
    """Indented continuation lines belong to the bullet, not a parse break."""
    wrapped = ("# Changelog\n\n## Unreleased\n\n- my feature entry\n"
               "  continued detail\n\n## v3.2.190\n\n- old\n")
    _, sections, _ = sync._split_changelog(wrapped)
    assert sections["## Unreleased"] == ["- my feature entry\n  continued detail"]
    assert sync.unreleased_union(wrapped, wrapped) == wrapped


def test_issue36_clean_merge_repairs_misplacement(tmp_path):
    """End to end: force git's clean-merge misfile, verify the guard heals."""
    _, wt = _seed_and_clone(tmp_path, {"CHANGELOG.md": PX_BASE})
    _git("checkout", "-q", "-b", "feat/x", cwd=wt)
    _commit(wt, {"CHANGELOG.md": PX_OURS}, "feat")
    _push_from_sibling(tmp_path, wt, {"CHANGELOG.md": PX_THEIRS})
    out = sync.local_merge(wt, "main")
    assert out["status"] in ("merged", "conflict")
    if out["status"] == "conflict":
        assert sync.auto_resolve_changelog(wt, out["conflicts"]) is True
    text = (wt / "CHANGELOG.md").read_text()
    assert "## Unreleased\n\n- my feature entry\n" in text
    assert "- my feature entry\n## v3.2.191" not in text
    # The branch entry must not sit under the new versioned heading.
    versioned = text.split("## v3.2.191")[1]
    assert "- my feature entry" not in versioned


def test_auto_resolve_changelog(tmp_path):
    _, wt = _seed_and_clone(tmp_path, {"CHANGELOG.md": CHANGELOG_OURS})
    _git("checkout", "-q", "-b", "feat/x", cwd=wt)
    # Duplicate "- ours two" right after "- ours one" → same-region edit.
    _commit(wt, {"CHANGELOG.md": CHANGELOG_OURS.replace("- ours one\n", "- ours one\n- ours two\n")}, "feat")
    _push_from_sibling(tmp_path, wt, {"CHANGELOG.md": CHANGELOG_THEIRS})
    out = sync.local_merge(wt, "main")
    assert out["conflicts"] == ["CHANGELOG.md"]
    assert sync.auto_resolve_changelog(wt, out["conflicts"]) is True
    merged = (wt / "CHANGELOG.md").read_text()
    assert "- theirs only" in merged and "- ours two" in merged and "- old" in merged
    r = subprocess.run(["git", "diff", "--name-only", "--diff-filter=U"],
                       cwd=str(wt), capture_output=True, text=True, check=False)
    assert r.stdout.strip() == ""


def test_auto_resolve_rejects_other_files(tmp_path):
    _, wt = _seed_and_clone(tmp_path, {"a.txt": "base\n"})
    _git("checkout", "-q", "-b", "feat/x", cwd=wt)
    _commit(wt, {"a.txt": "feature\n"}, "feat")
    _push_from_sibling(tmp_path, wt, {"a.txt": "mainline\n"})
    out = sync.local_merge(wt, "main")
    assert out["conflicts"] == ["a.txt"]
    assert sync.auto_resolve_changelog(wt, out["conflicts"]) is False


def test_push(tmp_path):
    _, wt = _seed_and_clone(tmp_path, {"f.txt": "1\n"})
    _commit(wt, {"g.txt": "2\n"}, "c1")
    sync.push(wt, "main")
    r = subprocess.run(
        ["git", "log", "--oneline", "-1", "main"],
        cwd=str(tmp_path / "origin.git"), capture_output=True, text=True, check=False)
    assert "c1" in r.stdout


def test_rebase_gh(monkeypatch):
    calls = []
    monkeypatch.setattr(sync, "run_cmd",
                        lambda *a, **k: calls.append(a) or "")
    sync.rebase_remote("gh", {"number": 12, "url": "https://github.com/o/r/pull/12"},
                       Path("/tmp/wt"))
    assert calls[0][:4] == ("gh", "pr", "update-branch", "--rebase")
    assert calls[0][-1] == "https://github.com/o/r/pull/12"


def test_rebase_glab(monkeypatch):
    calls = []
    monkeypatch.setattr(sync, "run_cmd",
                        lambda *a, **k: calls.append(a) or "")
    sync.rebase_remote("glab", {"number": 1701, "url": "https://x/mr/1701"},
                       Path("/tmp/wt"))
    assert calls[0][:3] == ("glab", "mr", "rebase")
    assert calls[0][-1] == "1701"


# ── CLI-level sync flow (auto-push, --yes harness, --all continuation) ──


def _cli_link(isolated_config, tmp_path, monkeypatch, cli, store, wt_dir):
    wt_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(wt_dir)], check=True,
                   capture_output=True)
    monkeypatch.setattr(cli.repos, "default_branch", lambda repo: "main")
    monkeypatch.setattr(cli, "_repo_tool", lambda repo: "glab")
    store.record_link("jira:IPG-929", {"issue": "IPG-929",
                                       "worktree": str(wt_dir),
                                       "branch": "feat/IPG-929--x",
                                       "repo": str(tmp_path / "proj")})


def test_sync_local_merge_pushes_automatically(isolated_config, tmp_path,
                                               monkeypatch):
    from workagent import cli, store
    wt_dir = tmp_path / "wt"
    _cli_link(isolated_config, tmp_path, monkeypatch, cli, store, wt_dir)
    monkeypatch.setattr(cli.sync_mod, "pull_branch", lambda wt, br: "up-to-date")
    monkeypatch.setattr(cli.sync_mod, "local_merge",
                        lambda wt, db: {"status": "merged", "conflicts": []})
    pushed = []
    monkeypatch.setattr(cli.sync_mod, "push",
                        lambda wt, br: pushed.append((str(wt), br)))
    r = cli_test_invoke("sync", "IPG-929", "--merge", "--yes", "--json")
    assert r.exit_code == 0
    import json as _json
    out = _json.loads(r.stdout)
    assert out["result"] == "merged" and out.get("pushed") is True
    from workagent import store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO trackers (key_ref, vendor, remote_url) VALUES ('t', 'unknown', 't')")
        conn.execute("INSERT INTO repos (key_ref, path, name) VALUES ('r', '/r', 'r')")
        conn.execute("INSERT INTO tracker_repos (tracker_key, repo_key) VALUES ('t', 'r')")
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at)"
                     " VALUES ('jira:IPG-929', '/wt', 'b', 'r', '2026-01-01T00:00:00+00:00')")
    r = cli_test_invoke("sync", "IPG-929", "--merge", "--yes", "--json")
    assert r.exit_code == 0
    rows = sq.list_runs(db)
    assert len(rows) == 1 and rows[0]["state"] == "preview"
    assert rows[0]["session_type"] == "sync"
    assert rows[0]["command"] == "sync"


def cli_test_invoke(*args):
    from typer.testing import CliRunner
    from workagent import cli
    return CliRunner().invoke(cli.app, list(args))


def test_sync_conflict_with_yes_runs_non_tty_harness(isolated_config,
                                                     tmp_path, monkeypatch):
    from workagent import cli, store
    wt_dir = tmp_path / "wt"
    _cli_link(isolated_config, tmp_path, monkeypatch, cli, store, wt_dir)
    monkeypatch.setattr(cli.sync_mod, "pull_branch", lambda wt, br: "up-to-date")
    monkeypatch.setattr(cli.sync_mod, "local_merge",
                        lambda wt, db: {"status": "conflict",
                                        "conflicts": ["a.txt"]})
    monkeypatch.setattr(cli.sync_mod, "auto_resolve_changelog",
                        lambda wt, c: False)
    launched = []
    monkeypatch.setattr(cli, "_run_harness",
                        lambda name, prompt, wt, fb, no_tty, launch,
                        result, json_output, run_key=None, session_file=None,
                        terminal=False, env_file=None, timeout_s=None, **kw:
                        launched.append((no_tty, launch, prompt)))
    r = cli_test_invoke("sync", "IPG-929", "--merge", "--yes")
    assert r.exit_code == 0
    assert launched and launched[0][0] is True and launched[0][1] is True
    assert "Use workagent-sync." in launched[0][2]
    assert "Mode: merge" in launched[0][2]


def test_sync_conflict_without_harness_flags_reports_conflict(
        isolated_config, tmp_path, monkeypatch):
    from workagent import cli, store
    wt_dir = tmp_path / "wt"
    _cli_link(isolated_config, tmp_path, monkeypatch, cli, store, wt_dir)
    monkeypatch.setattr(cli.sync_mod, "pull_branch", lambda wt, br: "up-to-date")
    monkeypatch.setattr(cli.sync_mod, "local_merge",
                        lambda wt, db: {"status": "conflict",
                                        "conflicts": ["a.txt"]})
    monkeypatch.setattr(cli.sync_mod, "auto_resolve_changelog",
                        lambda wt, c: False)
    launched = []
    monkeypatch.setattr(cli, "_run_harness", lambda *a, **k: launched.append(a))
    r = cli_test_invoke("sync", "IPG-929", "--merge", "--yes", "--json")
    assert r.exit_code == 0
    import json as _json
    out = _json.loads(r.stdout)
    assert out["result"] == "conflict-harness"
    assert launched  # --yes auto-launches the harness non-interactively


def test_sync_all_flag_is_usage_error(isolated_config):
    r = cli_test_invoke("sync", "--all", "--merge", "--yes", "--json")
    assert r.exit_code == 2, r.output


# ── pull_rebased: local twin of a server-side rebase ──────────────────


def test_pull_rebased_fast_forward(tmp_path):
    origin, wt = _seed_and_clone(tmp_path, {"f.txt": "1\n"})
    _push_from_sibling(tmp_path, wt, {"f.txt": "1\n", "g.txt": "2\n"})
    subprocess.run(["git", "-C", str(wt), "fetch", "-q", "origin"],
                   check=True, capture_output=True)
    assert sync.pull_rebased(wt, "main") == "fast-forward"
    assert (wt / "g.txt").read_text() == "2\n"


def test_pull_rebased_reset_after_server_rebase(tmp_path):
    origin, wt = _seed_and_clone(tmp_path, {"f.txt": "1\n"})
    _git("checkout", "-q", "-b", "b", cwd=wt)
    _commit(wt, {"b.txt": "p\n"}, "p")
    _git("push", "-q", "origin", "b", cwd=wt)
    # sibling clone: advance main, rebase b onto it, force-push
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(origin), str(other)],
                   check=True, capture_output=True)
    _git("checkout", "-q", "b", cwd=other)
    _git("checkout", "-q", "main", cwd=other)
    _commit(other, {"m.txt": "m\n"}, "m")
    _git("push", "-q", "origin", "main", cwd=other)
    _git("checkout", "-q", "b", cwd=other)
    _git("rebase", "-q", "main", cwd=other)
    _git("push", "-q", "--force", "origin", "b", cwd=other)
    # local worktree still sits on the pre-rebase commit
    assert sync.pull_rebased(wt, "b") == "reset"
    head = subprocess.run(["git", "-C", str(wt), "rev-parse", "HEAD"],
                          check=True, capture_output=True, text=True).stdout
    ob = subprocess.run(["git", "-C", str(wt), "rev-parse", "origin/b"],
                        check=True, capture_output=True, text=True).stdout
    assert head == ob
    assert (wt / "b.txt").read_text() == "p\n"
    assert (wt / "m.txt").read_text() == "m\n"


def test_pull_rebased_skips_genuinely_new_local_commits(tmp_path):
    origin, wt = _seed_and_clone(tmp_path, {"f.txt": "1\n"})
    _git("checkout", "-q", "-b", "b", cwd=wt)
    _commit(wt, {"b.txt": "p\n"}, "p")
    _git("push", "-q", "origin", "b", cwd=wt)
    # sibling: rebase b (same patch, new base) and force-push
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(origin), str(other)],
                   check=True, capture_output=True)
    _git("checkout", "-q", "b", cwd=other)
    _git("checkout", "-q", "main", cwd=other)
    _commit(other, {"m.txt": "m\n"}, "m")
    _git("push", "-q", "origin", "main", cwd=other)
    _git("checkout", "-q", "b", cwd=other)
    _git("rebase", "-q", "main", cwd=other)
    _git("push", "-q", "--force", "origin", "b", cwd=other)
    # local adds a genuinely new commit the server rebase never saw
    _commit(wt, {"c.txt": "n\n"}, "n")
    assert sync.pull_rebased(wt, "b") == "skipped-local-commits"
    head = subprocess.run(["git", "-C", str(wt), "rev-parse", "HEAD"],
                          check=True, capture_output=True, text=True).stdout
    assert (wt / "c.txt").read_text() == "n\n"  # untouched


def test_pull_branch_ff_and_merge(tmp_path):
    origin, wt = _seed_and_clone(tmp_path, {"f.txt": "1\n"})
    _git("checkout", "-q", "-b", "b", cwd=wt)
    _commit(wt, {"b.txt": "p\n"}, "p")
    _git("push", "-q", "origin", "b", cwd=wt)
    # sibling pushes a remote-only commit on b
    other = tmp_path / "other"
    import subprocess as _sp
    _sp.run(["git", "clone", "-q", str(origin), str(other)], check=True)
    _git("checkout", "-q", "b", cwd=other)
    _commit(other, {"r.txt": "r\n"}, "r")
    _git("push", "-q", "origin", "b", cwd=other)
    # local b is behind only → fast-forward
    assert sync.pull_branch(wt, "b") == "fast-forward"
    assert (wt / "r.txt").read_text() == "r\n"
    # divergent: local + remote commits → merge commit
    _commit(wt, {"l.txt": "l\n"}, "l")
    _commit(other, {"r2.txt": "r2\n"}, "r2")
    _git("push", "-q", "origin", "b", cwd=other)
    assert sync.pull_branch(wt, "b") == "merged"
    assert (wt / "r2.txt").read_text() == "r2\n"
    # push the merge so remote matches, then already current → up-to-date
    _git("push", "-q", "origin", "b", cwd=wt)
    assert sync.pull_branch(wt, "b") == "up-to-date"


def test_sync_local_merge_pushes_pull_created_merge_commit(
        isolated_config, tmp_path, monkeypatch):
    """pull_branch merged remote-only commits, base merge is a no-op:
    the pull-created merge commit must still be pushed (was: result
    overwritten to up-to-date, push gate skipped, remote never updated)."""
    from workagent import cli, store
    wt_dir = tmp_path / "wt"
    _cli_link(isolated_config, tmp_path, monkeypatch, cli, store, wt_dir)
    monkeypatch.setattr(cli.sync_mod, "pull_branch", lambda wt, br: "merged")
    monkeypatch.setattr(cli.sync_mod, "local_merge",
                        lambda wt, db: {"status": "up-to-date", "conflicts": []})
    pushed = []
    monkeypatch.setattr(cli.sync_mod, "push",
                        lambda wt, br: pushed.append((str(wt), br)))
    r = cli_test_invoke("sync", "IPG-929", "--merge", "--yes", "--json")
    assert r.exit_code == 0
    import json as _json
    out = _json.loads(r.stdout)
    assert pushed == [(str(wt_dir), "feat/IPG-929--x")]
    assert out.get("pushed") is True


def test_pull_rebased_single_branch_clone(tmp_path):
    """_fetch_branch writes origin/<branch> on single-branch clones.

    Regression: bare `git fetch origin <branch>` only updates FETCH_HEAD
    when remote.origin.fetch maps a single branch, so the follow-up
    `git cherry origin/<branch>` failed with "unknown commit".
    """
    origin, wt = _seed_and_clone(tmp_path, {"f.txt": "1\n"})
    _git("checkout", "-q", "-b", "b", cwd=wt)
    _commit(wt, {"b.txt": "p\n"}, "p")
    _git("push", "-q", "origin", "b", cwd=wt)
    subprocess.run(["git", "-C", str(wt), "config", "remote.origin.fetch",
                    "+refs/heads/main:refs/remotes/origin/main"],
                   check=True, capture_output=True)
    subprocess.run(["git", "-C", str(wt), "update-ref", "-d",
                    "refs/remotes/origin/b"], check=True, capture_output=True)
    assert sync.pull_rebased(wt, "b") == "fast-forward"


def test_fetch_branch_deleted_remote(tmp_path):
    """A deleted remote branch surfaces an actionable error."""
    from workagent.errors import HarnessError

    _, wt = _seed_and_clone(tmp_path, {"f.txt": "1\n"})
    try:
        sync._fetch_branch(wt, "nope/missing")
    except HarnessError as e:
        assert "no longer exists" in str(e)
    else:
        raise AssertionError("expected HarnessError")


# ── local_rebase: deterministic CHANGELOG.md Unreleased auto-resolve ───


def test_local_rebase_up_to_date(tmp_path):
    _, wt = _seed_and_clone(tmp_path, {"CHANGELOG.md": CHANGELOG_OURS})
    _git("checkout", "-q", "-b", "feat/x", cwd=wt)
    _commit(wt, {"feat.txt": "f\n"}, "feat")
    out = sync.local_rebase(wt, "main")
    assert out["status"] == "up-to-date"


def test_local_rebase_single_commit_changelog_unreleased_conflict(tmp_path):
    """Single-commit branch conflicting solely on CHANGELOG.md Unreleased
    (including upstream cutting a new versioned release) auto-resolves
    respecting rebase stage polarity (:2:=onto/upstream, :3:=replayed, :1:=parent)."""
    _, wt = _seed_and_clone(tmp_path, {"CHANGELOG.md": CHANGELOG_BASE})
    _git("checkout", "-q", "-b", "feat/x", cwd=wt)
    _commit(
        wt,
        {"CHANGELOG.md": CHANGELOG_BASE.replace(
            "- ours two\n", "- ours two\n- feat entry\n")},
        "feat: add entry",
    )
    # Upstream releases 1.2.0 and edits Unreleased differently.
    _push_from_sibling(tmp_path, wt, {"CHANGELOG.md": CHANGELOG_THEIRS_RELEASED})

    out = sync.local_rebase(wt, "main")
    assert out["status"] == "rebased"
    assert out["conflicts"] == []
    assert out.get("changelog_auto_resolved") == 1
    assert sync.rebase_in_progress(wt) is False
    text = (wt / "CHANGELOG.md").read_text(encoding="utf-8")
    unreleased = text.split("## Unreleased")[1].split("## 1.2.0")[0]
    assert "- feat entry" in unreleased
    assert "- theirs only" in unreleased
    assert "- new release" not in unreleased
    assert "## 1.2.0 - 2026-09-20" in text
    assert "- new release" in text.split("## 1.2.0")[1]


def test_local_rebase_multi_commit_changelog_unreleased_conflicts(tmp_path):
    """Multi-commit branch where more than one replayed commit conflicts on
    CHANGELOG.md Unreleased auto-resolves all commits in a loop."""
    base_cl = (
        "# Changelog\n\n"
        "## Unreleased\n\n"
        "- base item\n\n"
        "## 1.0.0\n\n"
        "- old\n"
    )
    _, wt = _seed_and_clone(tmp_path, {"CHANGELOG.md": base_cl})
    _git("checkout", "-q", "-b", "feat/multi", cwd=wt)
    c1_cl = base_cl.replace("- base item\n", "- base item\n- feat commit 1\n")
    _commit(wt, {"CHANGELOG.md": c1_cl, "f1.txt": "1\n"}, "feat: commit 1")
    c2_cl = c1_cl.replace("- feat commit 1\n", "- feat commit 1\n- feat commit 2\n")
    _commit(wt, {"CHANGELOG.md": c2_cl, "f2.txt": "2\n"}, "feat: commit 2")

    # Upstream adds a conflicting bullet right after - base item.
    upstream_cl = base_cl.replace("- base item\n", "- base item\n- upstream item\n")
    _push_from_sibling(tmp_path, wt, {"CHANGELOG.md": upstream_cl})

    out = sync.local_rebase(wt, "main")
    assert out["status"] == "rebased"
    assert out["conflicts"] == []
    assert out.get("changelog_auto_resolved", 0) >= 2
    assert sync.rebase_in_progress(wt) is False
    text = (wt / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "- base item" in text
    assert "- upstream item" in text
    assert "- feat commit 1" in text
    assert "- feat commit 2" in text
    assert (wt / "f1.txt").read_text() == "1\n"
    assert (wt / "f2.txt").read_text() == "2\n"


def test_local_rebase_non_unreleased_changelog_conflict_aborts(tmp_path):
    """Conflicts in a released CHANGELOG.md section are not auto-resolved;
    local_rebase aborts cleanly and reports conflict for escalation."""
    _, wt = _seed_and_clone(tmp_path, {"CHANGELOG.md": CHANGELOG_BASE})
    _git("checkout", "-q", "-b", "feat/released-edit", cwd=wt)
    _commit(
        wt,
        {"CHANGELOG.md": CHANGELOG_BASE.replace("- old", "- old edited by feat")},
        "feat: edit released section",
    )
    _push_from_sibling(
        tmp_path,
        wt,
        {"CHANGELOG.md": CHANGELOG_BASE.replace("- old", "- old edited by main")},
    )
    head_before = subprocess.run(
        ["git", "-C", str(wt), "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()

    out = sync.local_rebase(wt, "main")
    assert out["status"] == "conflict"
    assert out["conflicts"] == ["CHANGELOG.md"]
    assert sync.rebase_in_progress(wt) is False
    assert sync.dirty_files(wt) == []
    head_after = subprocess.run(
        ["git", "-C", str(wt), "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    assert head_after == head_before


def test_local_rebase_non_changelog_file_conflict_aborts(tmp_path):
    """Conflicts touching non-CHANGELOG files abort cleanly and escalate."""
    _, wt = _seed_and_clone(tmp_path, {"CHANGELOG.md": CHANGELOG_BASE, "app.py": "x = 1\n"})
    _git("checkout", "-q", "-b", "feat/code-conflict", cwd=wt)
    _commit(
        wt,
        {
            "CHANGELOG.md": CHANGELOG_BASE.replace("- ours two\n", "- ours two\n- feat\n"),
            "app.py": "x = 2\n",
        },
        "feat: change code and changelog",
    )
    _push_from_sibling(
        tmp_path,
        wt,
        {
            "CHANGELOG.md": CHANGELOG_BASE.replace("- ours two\n", "- ours two\n- main\n"),
            "app.py": "x = 3\n",
        },
    )

    out = sync.local_rebase(wt, "main")
    assert out["status"] == "conflict"
    assert "app.py" in out["conflicts"]
    assert sync.rebase_in_progress(wt) is False
    assert sync.dirty_files(wt) == []


def test_local_rebase_clean_no_conflicts(tmp_path):
    """Clean rebase with disjoint changes completes without auto-resolve."""
    _, wt = _seed_and_clone(tmp_path, {"a.txt": "base\n"})
    _git("checkout", "-q", "-b", "feat/clean", cwd=wt)
    _commit(wt, {"feat.txt": "feat\n"}, "feat")
    _push_from_sibling(tmp_path, wt, {"main.txt": "main\n"})

    out = sync.local_rebase(wt, "main")
    assert out["status"] == "rebased"
    assert out["conflicts"] == []
    assert "changelog_auto_resolved" not in out
    assert sync.rebase_in_progress(wt) is False
    assert (wt / "feat.txt").read_text() == "feat\n"
    assert (wt / "main.txt").read_text() == "main\n"


def test_local_rebase_skips_empty_commit_after_changelog_resolve(tmp_path):
    """When auto-resolving a CHANGELOG.md-only commit yields no diff against
    onto (entry already present upstream), local_rebase runs `rebase --skip`."""
    base_cl = (
        "# Changelog\n\n"
        "## Unreleased\n\n"
        "- base item\n\n"
        "## 1.0.0\n\n"
        "- old\n"
    )
    _, wt = _seed_and_clone(tmp_path, {"CHANGELOG.md": base_cl})
    _git("checkout", "-q", "-b", "feat/dup", cwd=wt)
    # Commit 1 only adds a bullet that upstream also already landed alongside
    # another bullet, so the replayed commit conflicts then becomes empty.
    c1_cl = base_cl.replace("- base item\n", "- base item\n- shared item\n")
    _commit(wt, {"CHANGELOG.md": c1_cl}, "chore: shared changelog")
    _commit(wt, {"code.txt": "ok\n"}, "feat: real code")

    upstream_cl = base_cl.replace(
        "- base item\n", "- base item\n- upstream other\n- shared item\n"
    )
    _push_from_sibling(tmp_path, wt, {"CHANGELOG.md": upstream_cl})

    out = sync.local_rebase(wt, "main")
    assert out["status"] == "rebased"
    assert out["conflicts"] == []
    assert out.get("changelog_auto_resolved") == 1
    assert sync.rebase_in_progress(wt) is False
    text = (wt / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "- shared item" in text
    assert "- upstream other" in text
    assert (wt / "code.txt").read_text() == "ok\n"


def test_local_rebase_aborts_cleanly_on_loop_exception(tmp_path, monkeypatch):
    """Unexpected exceptions inside the auto-resolve loop abort the rebase
    so the worktree is never left stuck in an in-progress rebase."""
    _, wt = _seed_and_clone(tmp_path, {"CHANGELOG.md": CHANGELOG_BASE})
    _git("checkout", "-q", "-b", "feat/err", cwd=wt)
    _commit(
        wt,
        {"CHANGELOG.md": CHANGELOG_BASE.replace(
            "- ours two\n", "- ours two\n- feat entry\n")},
        "feat: add entry",
    )
    _push_from_sibling(tmp_path, wt, {"CHANGELOG.md": CHANGELOG_THEIRS_RELEASED})

    monkeypatch.setattr(
        sync,
        "auto_resolve_changelog_rebase",
        lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")),
    )
    try:
        sync.local_rebase(wt, "main")
    except OSError as e:
        assert "disk full" in str(e)
    else:
        raise AssertionError("expected OSError")
    assert sync.rebase_in_progress(wt) is False
    assert sync.dirty_files(wt) == []


def test_sync_remote_branch_for_rebase_ff_and_divergence(tmp_path):
    """sync_remote_branch_for_rebase fast-forwards behind HEAD and refuses
    diverged branches instead of letting force-with-lease clobber commits."""
    origin, wt = _seed_and_clone(tmp_path, {"a.txt": "1\n"})
    _git("checkout", "-q", "-b", "feat/sync-check", cwd=wt)
    _commit(wt, {"b.txt": "2\n"}, "local 1")
    # Unpushed branch returns no-remote.
    assert sync.sync_remote_branch_for_rebase(wt, "feat/sync-check") == "no-remote"
    _git("push", "-q", "origin", "feat/sync-check", cwd=wt)
    assert sync.sync_remote_branch_for_rebase(wt, "feat/sync-check") == "up-to-date"

    # Push a remote-only commit from a sibling clone.
    sib = tmp_path / "sib-ff"
    _git("clone", "-q", str(origin), str(sib), cwd=tmp_path)
    _git("config", "user.email", "t@t", cwd=sib)
    _git("config", "user.name", "t", cwd=sib)
    _git("checkout", "-q", "feat/sync-check", cwd=sib)
    _commit(sib, {"remote.txt": "from-remote\n"}, "remote commit")
    _git("push", "-q", "origin", "feat/sync-check", cwd=sib)

    assert sync.sync_remote_branch_for_rebase(wt, "feat/sync-check") == "fast-forward"
    assert (wt / "remote.txt").read_text() == "from-remote\n"

    # Now create divergence: local commit + different remote commit.
    _commit(wt, {"local_div.txt": "L\n"}, "local diverge")
    _commit(sib, {"remote_div.txt": "R\n"}, "remote diverge")
    _git("push", "-q", "origin", "feat/sync-check", cwd=sib)
    try:
        sync.sync_remote_branch_for_rebase(wt, "feat/sync-check")
    except sync.HarnessError as e:
        assert "diverged" in str(e)
    else:
        raise AssertionError("expected HarnessError on diverged branch")
