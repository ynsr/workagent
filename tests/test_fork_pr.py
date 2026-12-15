"""Tests for issue #301: fork PR & multi-remote support (Topologies A & B)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from typer.testing import CliRunner

from workagent import cli, cli_review, cli_status, gitwt, refs, repos, store, sync, trackers


def _git(*args: str, cwd: Path) -> str:
    proc = subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
    )
    return proc.stdout.strip()


def _init_fork_repo(tmp_path: Path, name: str = "GemBridge", *, add_upstream: bool = True) -> Path:
    repo = tmp_path / name
    repo.mkdir()
    _git("init", "-q", "-b", "main", cwd=repo)
    _git("config", "user.email", "t@t", cwd=repo)
    _git("config", "user.name", "t", cwd=repo)
    (repo / "README.md").write_text("hi\n")
    _git("add", "README.md", cwd=repo)
    _git("commit", "-q", "-m", "init", cwd=repo)
    _git("remote", "add", "origin", "https://github.com/ynsr/GemBridge.git", cwd=repo)
    if add_upstream:
        _git("remote", "add", "upstream", "https://github.com/mingzi206-gh/GemBridge.git", cwd=repo)
    return repo


# ── Task 2: refs.fetch_pr_info & refs.fetch_pr_by_url ─────────────────


def test_fetch_pr_info_extracts_fork_fields_and_keeps_legacy_compat(monkeypatch):
    parsed = refs.parse_ref("https://github.com/mingzi206-gh/GemBridge/pull/49")
    payload = {
        "title": "feat: auto-load",
        "headRefName": "feat/auto-load",
        "body": "desc",
        "isCrossRepository": True,
        "headRepository": {"name": "GemBridge", "nameWithOwner": "ynsr/GemBridge"},
        "headRepositoryOwner": {"login": "ynsr"},
    }
    monkeypatch.setattr(refs, "run_cmd", lambda *a, **k: json.dumps(payload))
    info = refs.fetch_pr_info(parsed)
    assert info["head_ref"] == "feat/auto-load"
    assert info["is_cross_repo"] is True
    assert info["head_repo"] == "ynsr/GemBridge"

    # Legacy payload without fork fields defaults safely
    monkeypatch.setattr(refs, "run_cmd", lambda *a, **k: json.dumps({"title": "t", "headRefName": "b", "body": ""}))
    legacy = refs.fetch_pr_info(parsed)
    assert legacy["is_cross_repo"] is False
    assert legacy["head_repo"] == ""


def test_fetch_pr_by_url_github_and_gitlab(monkeypatch):
    gh_payload = {
        "number": 49, "state": "OPEN", "title": "Auto load",
        "author": {"login": "ynsr"}, "createdAt": "2026-12-15T00:00:00Z",
        "url": "https://github.com/mingzi206-gh/GemBridge/pull/49",
        "baseRefName": "main",
    }
    monkeypatch.setattr(refs, "run_cmd", lambda *a, **k: json.dumps(gh_payload))
    pr, tool = refs.fetch_pr_by_url("https://github.com/mingzi206-gh/GemBridge/pull/49")
    assert tool == "gh"
    assert pr == {
        "number": 49, "state": "open", "title": "Auto load", "author": "ynsr",
        "created_at": "2026-12-15T00:00:00Z",
        "url": "https://github.com/mingzi206-gh/GemBridge/pull/49",
        "target_branch": "main",
    }

    gl_payload = {
        "iid": 12, "state": "opened", "title": "GL MR",
        "author": {"username": "alice"}, "created_at": "2026-12-15T00:00:00Z",
        "web_url": "https://git.example.com/grp/proj/-/merge_requests/12",
        "target_branch": "main",
    }
    monkeypatch.setattr(refs, "run_cmd", lambda *a, **k: json.dumps(gl_payload))
    mr, tool2 = refs.fetch_pr_by_url("https://git.example.com/grp/proj/-/merge_requests/12")
    assert tool2 == "glab"
    assert mr["number"] == 12 and mr["state"] == "open" and mr["author"] == "alice"

    assert refs.fetch_pr_by_url("https://example.com/not-a-pr") == (None, None)


# ── Task 3: gitwt Topology B fetch/upstream & sync.pull_pr_ref ────────


def test_gitwt_ensure_local_branch_fetches_pr_ref_and_skips_upstream(tmp_path, monkeypatch):
    origin = tmp_path / "origin.git"
    _git("init", "-q", "--bare", str(origin), cwd=tmp_path)

    seed = tmp_path / "seed"
    _git("clone", "-q", str(origin), str(seed), cwd=tmp_path)
    _git("config", "user.email", "t@t", cwd=seed)
    _git("config", "user.name", "t", cwd=seed)
    (seed / "a.txt").write_text("v1\n")
    _git("add", "a.txt", cwd=seed)
    _git("commit", "-q", "-m", "v1", cwd=seed)
    _git("push", "-q", "origin", "HEAD:refs/heads/main", cwd=seed)

    # Simulate a contributor fork PR commit pushed only to refs/pull/50/head
    (seed / "pr.txt").write_text("from fork\n")
    _git("add", "pr.txt", cwd=seed)
    _git("commit", "-q", "-m", "fork commit", cwd=seed)
    _git("push", "-q", "origin", "HEAD:refs/pull/50/head", cwd=seed)

    work = tmp_path / "work"
    _git("clone", "-q", "-b", "main", str(origin), str(work), cwd=tmp_path)

    gitwt._ensure_local_branch(work, "pr/50--main", pr_number="50")
    assert _git("rev-parse", "--verify", "refs/heads/pr/50--main", cwd=work)
    # Must NOT have created origin/pr/50--main tracking ref
    check = subprocess.run(
        ["git", "-C", str(work), "rev-parse", "--verify", "--quiet", "refs/remotes/origin/pr/50--main"],
        capture_output=True,
    )
    assert check.returncode != 0

    # start_worktree with set_upstream=False skips _ensure_upstream
    called_upstream = []
    monkeypatch.setattr(gitwt, "require_git_wt", lambda: "git-wt")
    monkeypatch.setattr(gitwt, "_fetch_base", lambda repo, base: None)
    monkeypatch.setattr(gitwt, "_run_start", lambda args, repo: {"worktree_path": str(work), "branch": "pr/50--main"})
    monkeypatch.setattr(gitwt, "_repair_path_mismatch", lambda *a, **k: None)
    monkeypatch.setattr(gitwt, "_ensure_upstream", lambda *a, **k: called_upstream.append(True))

    res = gitwt.start_worktree(work, branch="pr/50--main", base="main", pr_number="50", set_upstream=False)
    assert res["branch"] == "pr/50--main"
    assert called_upstream == []


def test_sync_pull_pr_ref_up_to_date_and_fast_forward(tmp_path):
    origin = tmp_path / "origin.git"
    _git("init", "-q", "--bare", str(origin), cwd=tmp_path)
    seed = tmp_path / "seed"
    _git("clone", "-q", str(origin), str(seed), cwd=tmp_path)
    _git("config", "user.email", "t@t", cwd=seed)
    _git("config", "user.name", "t", cwd=seed)
    (seed / "a.txt").write_text("v1\n")
    _git("add", "a.txt", cwd=seed)
    _git("commit", "-q", "-m", "v1", cwd=seed)
    _git("push", "-q", "origin", "HEAD:refs/pull/50/head", cwd=seed)

    work = tmp_path / "work"
    _git("clone", "-q", str(origin), str(work), cwd=tmp_path)
    _git("fetch", "-q", "origin", "+refs/pull/50/head:refs/heads/pr/50--fix", cwd=work)
    _git("checkout", "-q", "pr/50--fix", cwd=work)

    assert sync.pull_pr_ref(work, "50") == "up-to-date"

    # Push a new commit to refs/pull/50/head
    (seed / "a.txt").write_text("v2\n")
    _git("add", "a.txt", cwd=seed)
    _git("commit", "-q", "-m", "v2", cwd=seed)
    _git("push", "-q", "origin", "HEAD:refs/pull/50/head", cwd=seed)

    assert sync.pull_pr_ref(work, "50") == "fast-forward"
    assert (work / "a.txt").read_text() == "v2\n"


# ── Task 4: Topology A & B in start / review ──────────────────────────


def test_resolve_pr_checkout_topology_a_vs_b(tmp_path):
    repo = _init_fork_repo(tmp_path)
    parsed_a = refs.parse_ref("https://github.com/mingzi206-gh/GemBridge/pull/49")
    info_a = {"is_cross_repo": True, "head_repo": "ynsr/GemBridge"}
    assert cli_review._resolve_pr_checkout(repo, parsed_a, info_a, "feat/x") == ("feat/x", None, True)

    parsed_b = refs.parse_ref("https://github.com/ynsr/GemBridge/pull/50")
    info_b = {"is_cross_repo": True, "head_repo": "contrib/GemBridge"}
    assert cli_review._resolve_pr_checkout(repo, parsed_b, info_b, "main") == ("pr/50--main", "50", False)


def test_start_register_only_upstream_pr_in_fork_repo(isolated_config, tmp_path, monkeypatch):
    """End-to-end reproduction of issue #301: register upstream PR against fork checkout."""
    repo = _init_fork_repo(tmp_path)
    wt = tmp_path / "wt-auto-load"
    wt.mkdir()
    repos.register_repo("GemBridge", repo, tracker_key="github:ynsr/GemBridge", default_branch_name="main")

    monkeypatch.setattr(repos, "default_branch", lambda p: "main")
    monkeypatch.setattr(refs, "fetch_pr_info", lambda parsed, cwd=None: {
        "title": "feat: auto-load",
        "head_ref": "feat/auto-load-memory-rules",
        "body": "",
        "is_cross_repo": True,
        "head_repo": "ynsr/GemBridge",
    })
    monkeypatch.setattr(gitwt, "start_worktree", lambda r, branch=None, base=None, **kw: {
        "worktree_path": str(wt), "branch": branch,
    })

    runner = CliRunner()
    res = runner.invoke(cli.app, [
        "start", "https://github.com/mingzi206-gh/GemBridge/pull/49",
        "--register-only", "--repo", "GemBridge", "--depth", "7",
    ])
    assert res.exit_code == 0, res.output
    links = store.load_links()
    key = refs.branch_key("feat/auto-load-memory-rules", repo)
    assert key in links
    assert links[key]["pr_url"] == "https://github.com/mingzi206-gh/GemBridge/pull/49"
    assert str(repo.resolve()) in [
        str(Path(r).resolve()) for r in trackers.linked_repos("github:mingzi206-gh/GemBridge")
    ]


# ── Task 5: Cross-repo live PR lookup in status ───────────────────────


def test_status_query_pr_uses_fetch_pr_by_url_for_cross_repo_pr(tmp_path, monkeypatch):
    repo = _init_fork_repo(tmp_path)
    calls = []
    monkeypatch.setattr(
        refs, "fetch_pr_by_url",
        lambda url, cwd=None, timeout=None: (calls.append(("by_url", url)) or ({"number": 49, "state": "open", "url": url}, "gh")),
    )
    monkeypatch.setattr(
        refs, "fetch_pr_list_for_branch",
        lambda tool, branch, cwd=None, timeout=None: (calls.append(("list", branch)) or []),
    )
    monkeypatch.setattr(cli, "_repo_tool", lambda r: "gh")

    # Cross-repo PR (mingzi206-gh/GemBridge vs origin ynsr/GemBridge) → fetch_pr_by_url
    pr, tool = cli_status._query_pr(
        str(repo), "feat/auto-load",
        pr_url="https://github.com/mingzi206-gh/GemBridge/pull/49",
    )
    assert tool == "gh" and pr["number"] == 49 and pr["state"] == "open"
    assert calls == [("by_url", "https://github.com/mingzi206-gh/GemBridge/pull/49")]

    # Same-repo PR (ynsr/GemBridge == origin) → normal fetch_pr_list_for_branch
    calls.clear()
    cli_status._query_pr(
        str(repo), "feat/local",
        pr_url="https://github.com/ynsr/GemBridge/pull/10",
    )
    assert calls == [("list", "feat/local")]
