"""git repo helpers: detect repo, default branch, resolve target repo."""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

from . import store
from .errors import HarnessError, run_cmd

FIXED_OVERLAY_BUTTONS: tuple[tuple[str, str], ...] = (
    ("sync", "Sync"),
    ("review", "Review"),
    ("fix-comments", "Fix PR comments"),
    ("prodtest", "Generate prodtest plan"),
    ("adhoc", "Run adhoc prompt"),
    ("cleanup", "Cleanup"),
    ("stop-terminal", "Stop terminal agent"),
    ("open-runs", "Open runs"),
    ("open-flows", "Open flows"),
    ("resume-session", "Resume transcript"),
    ("refresh", "Refresh status"),
    ("dedicated", "Dedicated action/flow buttons"),
)
"""Fixed StatusTable overlay buttons: (id, label); `dedicated` is the master toggle for flagged flow/action buttons."""

OVERLAY_BUTTON_IDS: frozenset[str] = frozenset(b for b, _ in FIXED_OVERLAY_BUTTONS)
"""Fixed overlay ids; per-item ids are `flow:<label>` / `action:<label>` (validated live)."""


def parse_overlay_buttons(raw: str) -> dict:
    """Parse `"a,-b,flow:x"` → {button_id: bool}; raises HarnessError on bad ids.

    Bare `a` = show; `-a` = hide. Fixed ids validate against
    OVERLAY_BUTTON_IDS; per-item ids must be `flow:<label>` or
    `action:<label>` with a non-empty label and no whitespace.
    Empty/whitespace-only input → {} (all visible). Later entries win.
    """
    ids: dict = {}
    for tok in (raw or "").split(","):
        t = tok.strip()
        if not t:
            continue
        show = True
        if t.startswith("-"):
            show = False
            t = t[1:].strip()
        if not t:
            raise HarnessError(f"invalid overlay button id: {tok!r}", exit_code=2)
        if t in OVERLAY_BUTTON_IDS:
            pass
        elif t.startswith(("flow:", "action:")):
            _, _, label = t.partition(":")
            if not label or any(c.isspace() for c in label):
                raise HarnessError(f"invalid overlay button id: {t!r}", exit_code=2)
        else:
            raise HarnessError(
                f"unknown overlay button {t!r} (fixed: {', '.join(b for b, _ in FIXED_OVERLAY_BUTTONS)}; or flow:<label>/action:<label>)",
                exit_code=2)
        ids[t] = show
    return ids


def repo_root(cwd: Path | None = None) -> Path | None:
    try:
        out = run_cmd("git", "rev-parse", "--show-toplevel", cwd=cwd or Path.cwd())
    except HarnessError:
        return None
    return Path(out) if out else None


def repo_name(path: Path) -> str:
    return path.resolve().name


def remote_url(path: Path) -> str | None:
    try:
        return run_cmd("git", "-C", str(path), "remote", "get-url", "origin")
    except HarnessError:
        return None


def all_remote_urls(path: Path) -> dict[str, str]:
    """All configured git remote fetch URLs for *path*, with ``origin`` first.

    Returns ``{remote_name: url}``; empty dict when *path* is not a git repo
    or has no remotes.
    """
    try:
        out = run_cmd("git", "-C", str(path), "remote", "-v", check=False) or ""
    except HarnessError:
        return {}
    remotes: dict[str, str] = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        name, url = parts[0], parts[1]
        kind = parts[2] if len(parts) >= 3 else "(fetch)"
        if kind == "(fetch)" and name not in remotes:
            remotes[name] = url
    if "origin" in remotes:
        ordered = {"origin": remotes["origin"]}
        for k, v in remotes.items():
            if k != "origin":
                ordered[k] = v
        return ordered
    return remotes

def detect_prerelease_command(path: str | Path) -> str | None:
    """Auto-detect a pre-release gate command for *path*; None when unknown.

    Pure function, never raises (unreadable path → None). Delegates to
    ``cleanup_ecosystems.detect_prerelease_command``.
    """
    from . import cleanup_ecosystems as _ce
    return _ce.detect_prerelease_command(path)


def detect_install_command(path: str | Path) -> str | None:
    """Auto-detect ``./install.sh`` when an executable install script exists at repo root.

    Pure function, never raises (unreadable/missing path → None).
    """
    try:
        script = Path(path).expanduser() / "install.sh"
        if script.is_file() and os.access(script, os.X_OK):
            return "./install.sh"
    except OSError:
        return None
    return None


def detect_release_command(path: str | Path) -> str | None:
    """Auto-detect ``./release.sh`` when an executable release script exists at repo root.

    Pure function, never raises (unreadable/missing path → None).
    """
    try:
        script = Path(path).expanduser() / "release.sh"
        if script.is_file() and os.access(script, os.X_OK):
            return "./release.sh"
    except OSError:
        return None
    return None


def default_branch(path: Path) -> str:
    """Detect default branch: gh/glab → origin/HEAD → common names."""
    host_cli = _detect_host_cli(path)
    if host_cli == "gh":
        try:
            out = run_cmd("gh", "repo", "view", "--json", "defaultBranchRef",
                          "--jq", ".defaultBranchRef.name", cwd=path)
            if out:
                return out
        except HarnessError:
            pass
    elif host_cli == "glab":
        try:
            out = run_cmd("glab", "repo", "view", "--output", "json", cwd=path)
            if out:
                name = json.loads(out).get("default_branch")
                if name:
                    return name
        except (HarnessError, json.JSONDecodeError, AttributeError):
            pass
    try:
        out = run_cmd("git", "-C", str(path), "symbolic-ref", "refs/remotes/origin/HEAD")
        if out:
            return out.split("/")[-1]
    except HarnessError:
        pass
    for candidate in ("main", "master", "develop"):
        for ref in (f"origin/{candidate}", candidate):
            try:
                run_cmd("git", "-C", str(path), "rev-parse", "--verify", ref)
                return candidate
            except HarnessError:
                continue
    raise HarnessError(f"cannot determine default branch for {path}", exit_code=2)
from .repos_release import (  # noqa: F401,E402 — public re-exports
    backfill_release_branches,
    detect_release_branch,
    release_diff_count,
    release_status,
    validate_release,
)

def current_branch(path: Path) -> str | None:
    try:
        return run_cmd("git", "-C", str(path), "rev-parse", "--abbrev-ref", "HEAD")
    except HarnessError:
        return None


def branch_tip(worktree: str) -> str:
    """HEAD sha of *worktree*; "" when it cannot be determined."""
    try:
        return run_cmd("git", "-C", str(worktree), "rev-parse", "HEAD") or ""
    except HarnessError:
        return ""

def ahead_behind(path: Path, default_branch: str, branch: str = "") -> dict | None:
    """Behind/ahead counts vs remote-tracking origin/<default> (no fetch).

    Compares the recorded branch tip (not the worktree HEAD), so a link
    whose worktree checkout differs from its recorded branch still reports
    the branch's real position. Falls back to HEAD when `branch` is empty
    or the local branch ref is missing.

    Returns {"behind": n, "ahead": n}, or None when the base
    remote-tracking ref is missing.
    """
    base = f"origin/{default_branch}"
    try:
        run_cmd("git", "-C", str(path), "rev-parse", "--verify", "-q", base)
    except HarnessError:
        return None
    head = branch or "HEAD"
    try:
        run_cmd("git", "-C", str(path), "rev-parse", "--verify", "-q", head)
    except HarnessError:
        head = "HEAD"
    try:
        counts = run_cmd("git", "-C", str(path), "rev-list", "--left-right",
                         "--count", f"{base}...{head}")
    except HarnessError:
        return None
    behind, _, ahead = counts.partition("\t")
    return {"behind": int(behind or 0), "ahead": int(ahead or 0)}


def _common_git_dir(root: Path, common: str) -> Path:
    """Absolute path of git's --git-common-dir (relative output → repo root)."""
    p = Path(common)
    return (root / p).resolve() if not p.is_absolute() else p.resolve()


def worktree_branch(path: Path) -> str | None:
    """Branch of *path* only when it sits in a linked git worktree.

    A linked worktree's ``--git-common-dir`` points at the main repo's .git,
    not the checkout's own ``.git``. The main checkout (even on a feature
    branch) returns None — starting from it still creates a new branch.
    """
    root = repo_root(path)
    try:
        common = run_cmd("git", "-C", str(path), "rev-parse", "--git-common-dir")
    except HarnessError:
        return None
    if not common or _common_git_dir(root, common) == (root / ".git").resolve():
        return None
    return current_branch(path)


def main_repo_root(path: Path) -> Path:
    """Main checkout for *path*: linked worktrees resolve to their repo.

    A worktree's ``--git-common-dir`` is the main repo's ``.git``; its parent
    is the main checkout. Everything (repo registry, links, gitsmith --repo)
    should address the main repo, never a worktree inside it.
    """
    root = repo_root(path)
    common = run_cmd("git", "-C", str(path), "rev-parse", "--git-common-dir")
    if common and _common_git_dir(root, common) != (root / ".git").resolve():
        return _common_git_dir(root, common).parent
    return root


def resolve_repo(explicit: str | None, cwd: Path, depth: int = 7) -> Path:
    """Resolve which offline repo to use.

    --repo accepts a registered name, a local path, or a clone URL.
    Without it: cwd repo if inside one, else interactive pick of registered
    repos (TTY) or an error (non-TTY).

    Note: ``start``/``review`` never reach this fallback — they resolve
    via ``trackers.resolve_for_tracker`` (linked-worktree → single linked
    repo), which never defaults to the CWD (issue #26).
    """
    registry = store.load_repos()
    if explicit:
        if explicit in registry:
            p = Path(registry[explicit]["path"]).expanduser()
            if not p.is_dir():
                raise HarnessError(f"registered repo '{explicit}' path missing: {p}")
            return p
        p = Path(explicit).expanduser()
        if p.is_dir():
            return p
        # Treat as clone URL
        return clone_url(explicit, depth)
    root = repo_root(cwd)
    if root is not None:
        return main_repo_root(root)
    import sys
    names = list(registry)
    if not names:
        raise HarnessError(
            "not in a git repo and no repos registered.\n"
            "  Register one: workagent repo add --name <name> --path <path>\n"
            "  Or pass: workagent start <issue> --repo <path|url|name>",
            exit_code=2,
        )
    if not sys.stdin.isatty():
        raise HarnessError(
            f"not in a git repo; pass --repo explicitly (registered: {', '.join(names)})",
            exit_code=2,
        )
    print("Select a repo:", file=sys.stderr)
    for i, name in enumerate(names, 1):
        print(f"  {i}. {name} ({registry[name].get('path', '?')})", file=sys.stderr)
    try:
        choice = input("repo [number/name, or paste path/URL]: ").strip()
    except EOFError:
        raise HarnessError("no repo selected", exit_code=2)
    if choice.isdigit() and 1 <= int(choice) <= len(names):
        return Path(registry[names[int(choice) - 1]]["path"]).expanduser()
    return resolve_repo(choice or None, cwd, depth)


def clone_url(url: str, depth: int = 7) -> Path:
    """Shallow-clone a repo URL next to other checkouts; remember it."""
    dest_base = Path.home() / "projects" / "workagent-clones"
    name = url.rstrip("/").split("/")[-1].removesuffix(".git")
    dest = dest_base / name
    if not dest.is_dir():
        dest_base.mkdir(parents=True, exist_ok=True)
        run_cmd("git", "clone", "--depth", str(int(depth)), url, str(dest))
    register_repo(name, dest)
    return dest

def register_repo(name: str, path: Path, tracker_key: str = "",
                  fetch_enabled: bool | None = None,
                  default_branch_name: str | None = None,
                  release_branch: str | None = None,
                  pre_release: str | None = None,
                  install_cmd: str | None = None,
                  release_cmd: str | None = None) -> None:
    """Register *name* → *path* (+ mandatory tracker derivation).

    Post-migration the SQLite repos row is the registry (``tracker_key``
    NOT NULL): an explicit key wins, else the origin remote is derived
    via ``trackers.default_tracker_for_repo``. fetch_enabled None keeps
    the stored/vendor-aware default; explicit bool sets it.
    Branch args None auto-detect (default via ``default_branch(path)``,
    release via ``detect_release_branch(path)``, pre-release via
    ``detect_prerelease_command(path)``, install via
    ``detect_install_command(path)``, release script via
    ``detect_release_command(path)``); explicit '' clears.
    Pre-migration both the config.json registry and the tracker mapping
    are updated (dual-write).
    """
    from . import trackers as _trackers
    tid = tracker_key or _trackers.default_tracker_for_repo(path)
    if not tid:
        raise HarnessError(
            "cannot derive tracker from origin remote: pass tracker_key (repo add --tracker)", exit_code=2)
    if default_branch_name is None:
        try:
            default_branch_name = default_branch(path)
        except Exception:
            default_branch_name = ""
    if release_branch is None:
        try:
            release_branch = detect_release_branch(path)
        except Exception:
            release_branch = ""
    if pre_release is None:
        try:
            pre_release = detect_prerelease_command(path)
        except Exception:
            pre_release = None
    if install_cmd is None:
        try:
            install_cmd = detect_install_command(path)
        except Exception:
            install_cmd = None
    if release_cmd is None:
        try:
            release_cmd = detect_release_command(path)
        except Exception:
            release_cmd = None
    gate: dict[str, str] = {}
    if pre_release:
        gate["pre-release"] = pre_release
    if install_cmd:
        gate["install"] = install_cmd
    if release_cmd:
        gate["release"] = release_cmd
    if store._sqlite_path() is not None:
        from . import store_sqlite as sq
        sq.register_repo_row(sq.db_path(), name, str(path), tid,
                             remote=remote_url(path), tool=_detect_host_cli(path),
                             fetch_enabled=fetch_enabled,
                             default_branch=default_branch_name or "",
                             release_branch=release_branch or "",
                             commands=gate)
        return
    cfg = store.load_config()
    repos = cfg.setdefault("repos", {})
    other = (repos.get(name) or {}).get("path", "")
    if other and str(Path(other).expanduser().resolve()) != str(Path(str(path)).expanduser().resolve()):
        raise HarnessError(
            f"repo name {name!r} already registered for {other};"
            " use another --name or remove it first", exit_code=2)
    repos[name] = {"path": str(path), "remote": remote_url(path),
                   "tool": _detect_host_cli(path),
                   "default_branch": default_branch_name or "",
                   "release_branch": release_branch or "",
                   "commands": gate}
    store.save_config(cfg)
    store.add_tracker_repo(tid, str(path))


def unregister_repo(name: str) -> bool:
    """Drop *name* from the registry; True when it existed."""
    if store._sqlite_path() is not None:
        from . import store_sqlite as sq
        removed = sq.remove_repo_row(sq.db_path(), name)
        try:
            sq.delete_release_diff_cache(sq.db_path(), name)
        except Exception:
            pass
        return removed
    cfg = store.load_config()
    if name not in cfg.get("repos", {}):
        return False
    del cfg["repos"][name]
    store.save_config(cfg)
    return True


def repo_names() -> list[str]:
    """Registered repo names (local state only; used for shell completion)."""
    return list(store.load_repos())

def _remote_host(url: str) -> str | None:
    """Hostname from an https/ssh git URL (https://h/p, git@h:p, ssh://h/p)."""
    m = (re.match(r"^[a-z][a-z0-9+.-]*://(?:[^/@]+@)?([^/:?#]+)", url, re.IGNORECASE)
         or re.match(r"^[^/@]+@([^/:]+):", url))
    return m.group(1).lower() if m else None


_GH_HOSTS_FILE = Path.home() / ".config" / "gh" / "hosts.yml"
_GLAB_HOSTS_FILE = Path.home() / ".config" / "glab-cli" / "config.yml"


def _known_gh_hosts(path: Path | None = None) -> set[str]:
    """Top-level host keys of gh's hosts.yml (hosts sit at column 0)."""
    try:
        return set(re.findall(r"^(\S+):\s*$",
                              (path or _GH_HOSTS_FILE).read_text(), re.MULTILINE))
    except OSError:
        return set()


def _known_glab_hosts(path: Path | None = None) -> set[str]:
    """Host keys under glab config.yml's ``hosts:`` section (4-space indent)."""
    try:
        lines = (path or _GLAB_HOSTS_FILE).read_text().splitlines()
    except OSError:
        return set()
    hosts, in_hosts = set(), False
    for line in lines:
        if re.match(r"^\S", line):
            in_hosts = line.rstrip().endswith("hosts:")
            continue
        if in_hosts:
            m = re.match(r"^ {4}([^\s#]+):\s*$", line)
            if m:
                hosts.add(m.group(1).lower())
    return hosts


_NO_TOOL_LOCK = threading.Lock()
_NO_TOOL_TTL_S = 300.0
_NO_TOOL_DIRS: dict[str, float] = {}


def _detect_host_cli(path: Path) -> str | None:
    """Host CLI for *path*'s remote: gh only for GitHub hosts, glab otherwise.

    Probe misses are memoized per directory for 5 minutes (self-healing if
    auth or remotes change while `serve` is running).
    """
    key = str(path)
    now = time.monotonic()
    with _NO_TOOL_LOCK:
        ts = _NO_TOOL_DIRS.get(key)
        if ts is not None:
            if now - ts < _NO_TOOL_TTL_S:
                return None
            _NO_TOOL_DIRS.pop(key, None)
    url = remote_url(path)
    if not url:
        with _NO_TOOL_LOCK:
            _NO_TOOL_DIRS[key] = time.monotonic()
        return None
    host = _remote_host(url)
    if host:
        if host in _known_gh_hosts():
            return "gh"
        if host in _known_glab_hosts():
            return "glab"
    for cli in ("gh", "glab"):
        try:
            proc = subprocess.run([cli, "auth", "status"], cwd=str(path),
                                  capture_output=True, timeout=15)
            if proc.returncode == 0:
                return cli
        except (FileNotFoundError, subprocess.TimeoutExpired):
            continue
    with _NO_TOOL_LOCK:
        _NO_TOOL_DIRS[key] = time.monotonic()
    return None
