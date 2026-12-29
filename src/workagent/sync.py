"""Branch synchronization engine: local merge, conflict helpers, rebase.

`workagent sync` supports two strategies:
  - remote rebase (default): `gh pr update-branch --rebase` / `glab mr rebase`;
    the remote host pushes the rebased branch server-side.
  - local merge: fetch, fast-forward the local default branch, merge it into
    the session branch inside the worktree; push only on request.

Sole-conflict CHANGELOG.md auto-resolve: when every conflicted hunk lives
inside `## Unreleased` on both sides, union the bullet lists.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from .errors import HarnessError, run_cmd


def dirty_files(worktree: Path) -> list[str]:
    """Tracked+untracked paths with pending changes (git status --porcelain)."""
    out = run_cmd("git", "-C", str(worktree), "status", "--porcelain") or ""
    files = []
    for line in out.splitlines():
        if not line.strip():
            continue
        m = re.match(r"\S\S?\s+(.+)", line)  # run_cmd strips the first line's pad
        if m:
            files.append(m.group(1).strip('"'))
    return files

def merge_in_progress(worktree: Path) -> bool:
    """True when a merge is left in progress (MERGE_HEAD present)."""
    try:
        gitdir = run_cmd("git", "-C", str(worktree), "rev-parse",
                         "--path-format=absolute", "--git-dir")
    except HarnessError:
        return False
    return (Path(gitdir) / "MERGE_HEAD").exists()


def rebase_in_progress(worktree: Path) -> bool:
    """True when a rebase is left in progress (rebase-merge or rebase-apply)."""
    try:
        gitdir = run_cmd("git", "-C", str(worktree), "rev-parse",
                         "--path-format=absolute", "--git-dir")
    except HarnessError:
        return False
    gd = Path(gitdir)
    return (gd / "rebase-merge").exists() or (gd / "rebase-apply").exists()


def _changelog_blob(worktree: Path, rev: str) -> str | None:
    """Read CHANGELOG.md at *rev* (HEAD^1/HEAD^2 parents); None if absent."""
    try:
        out = run_cmd("git", "-C", str(worktree), "show", f"{rev}:CHANGELOG.md")
    except HarnessError:
        return None
    return out if out else None


def local_merge(worktree: Path, default_branch: str) -> dict:
    """Merge origin/<default> into the current branch inside *worktree*.

    Returns {"status": "merged"|"up-to-date"|"conflict", "conflicts": [...]}.
    On conflict the merge is left in progress for the caller to resolve.
    A clean merge that misfiles the branch's `## Unreleased` entries under
    a newly released `## vX` heading is repaired (amended) in place —
    issue #36 broke auto-versioning exactly this way.
    """
    _fetch_branch(worktree, default_branch)
    # Fast-forward the local default branch to origin (ignore failure: local
    # default may not exist or may be checked out elsewhere).
    try:
        run_cmd("git", "-C", str(worktree), "fetch", "origin",
                f"{default_branch}:{default_branch}")
    except HarnessError:
        pass
    base = run_cmd("git", "-C", str(worktree), "rev-parse", "--verify", "-q",
                   f"origin/{default_branch}") or default_branch
    try:
        run_cmd("git", "-C", str(worktree), "merge", base)
    except HarnessError:
        conflicts = _conflicted_files(worktree)
        if not conflicts:
            raise
        return {"status": "conflict", "conflicts": conflicts}
    # Up-to-date: merging an already-merged base is a no-op (no new commit).
    head = run_cmd("git", "-C", str(worktree), "rev-parse", "HEAD")
    if base == head:
        return {"status": "up-to-date", "conflicts": []}
    # Clean merge done: repair a misfiled Unreleased entry before reporting.
    # HEAD^1 = our pre-merge tip, HEAD^2 = the merged-in tip; their merge
    # base is the common ancestor git itself merged. Reports back whether
    # the file was repaired so callers can surface it.
    changelog_fixed = False
    try:
        merge_base = run_cmd("git", "-C", str(worktree), "merge-base",
                             "HEAD^1", "HEAD^2")
    except HarnessError:
        merge_base = None
    if merge_base:
        parent_ours = _changelog_blob(worktree, "HEAD^1")
        parent_theirs = _changelog_blob(worktree, "HEAD^2")
        try:
            parent_base = run_cmd(
                "git", "-C", str(worktree), "show",
                f"{merge_base}:CHANGELOG.md")
        except HarnessError:
            parent_base = None
        if parent_ours is not None and parent_theirs is not None \
                and parent_base:
            changelog_fixed = verify_changelog_placement(
                worktree, parent_base, parent_ours, parent_theirs)
    out: dict = {"status": "merged", "conflicts": []}
    if changelog_fixed:
        out["changelog_repaired"] = True
    return out


def _last_merge_msg(worktree: Path) -> str:
    try:
        return run_cmd("git", "-C", str(worktree), "log", "-1", "--format=%B")
    except HarnessError:
        return ""


def _conflicted_files(worktree: Path) -> list[str]:
    try:
        out = run_cmd("git", "-C", str(worktree), "diff", "--name-only",
                      "--diff-filter=U") or ""
    except HarnessError:
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


_UNRELEASED_HEADING = "## Unreleased"


def _split_changelog(text: str) -> tuple[list[str], dict[str, list[str]], list[str]]:
    """Split CHANGELOG text into (leading lines, section→bullet lines, trailing).

    Sections are `#`/`##`/`###` headings; bullets are `- ` lines directly
    under them, with indented continuation lines folded into the preceding
    bullet (wrapped entries are common in real changelogs). Any other
    non-bullet, non-blank line inside a section breaks the parse.
    """
    lines = text.splitlines()
    sections: dict[str, list[str]] = {}
    order: list[str] = []
    current: str | None = None
    prefix: list[str] = []
    for line in lines:
        m = re.match(r"^(#{1,3}\s+.+?)\s*$", line)
        if m:
            current = m.group(1)
            if current == _UNRELEASED_HEADING and current in sections:
                # Duplicate Unreleased heading (e.g. both sides added one):
                # later bullets belong to the same logical section.
                continue
            order.append(current)
            sections[current] = []
            continue
        if current is None:
            if line.strip():
                prefix.append(line)
            continue
        if line.startswith("- "):
            sections[current].append(line)
        elif line.strip() and sections[current] and line[0] in (" ", "\t"):
            # Indented continuation of the previous bullet (wrapped entry).
            sections[current][-1] += "\n" + line
        elif line.strip():
            return text, {}, ["non-bullet"]
    return "\n".join(prefix), sections, order


_HEADING = re.compile(r"^#{1,3}\s+.+?\s*$")


def _splice_unreleased(text: str, bullets: list[str]) -> str:
    """Replace the `## Unreleased` bullet block with *bullets*.

    Shared by the union writer, the prune writer, and the misplacement
    repair: the block ends at a blank line, a heading, or EOF, with
    indented continuation lines folded into the preceding bullet. A blank
    line is kept between the block and the following section so entries
    are never glued to a released `## vX` heading (issue #36).
    """
    lines = text.splitlines()
    out: list[str] = []
    i = 0
    done = False
    while i < len(lines):
        if not done and lines[i].strip() == _UNRELEASED_HEADING:
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            end = j
            while end < len(lines):
                nxt = lines[end]
                if not nxt.strip() or _HEADING.match(nxt):
                    break
                if nxt.startswith("- ") or (nxt[0] in (" ", "\t") and end > j):
                    end += 1
                    continue
                break
            block: list[str] = []
            for b in bullets:
                block.extend(b.split("\n"))
            out.extend(lines[i:j] + block)
            done = True
            i = end
            # Skip blank separators after the old block; exactly one is
            # re-added below when content follows.
            while i < len(lines) and not lines[i].strip():
                i += 1
            if i < len(lines):
                out.append("")
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


def unreleased_union(ours: str, theirs: str, base: str | None = None) -> str | None:
    """Union CHANGELOGs keeping only-Unreleased differences.

    Returns ours with the Unreleased bullet list replaced by the union of
    both sides (ours order first, deduped). With base=None (default) the
    files must be identical outside that section; with base, changes in
    released sections are allowed as long as OURS didn't make them.
    """
    ours_prefix, ours_sections, ours_order = _split_changelog(ours)
    t_prefix, t_sections, t_order = _split_changelog(theirs)
    if base is None:
        if ours_prefix != t_prefix or ours_order != t_order:
            return None
        if set(ours_sections) != set(t_sections):
            return None
        for name in ours_sections:
            if name == "## Unreleased":
                continue
            if ours_sections[name] != t_sections.get(name):
                return None
        template = ours
    else:
        b_prefix, b_sections, b_order = _split_changelog(base)
        if ours_prefix != b_prefix or ours_order != b_order:
            return None
        if set(ours_sections) != set(b_sections):
            return None
        for name in ours_sections:
            if name == "## Unreleased":
                continue
            if ours_sections[name] != b_sections.get(name):
                return None
        template = theirs
    if "## Unreleased" not in ours_sections or "## Unreleased" not in t_sections:
        return ours if ours == theirs else None
    bullets: list[str] = []
    for b in ours_sections["## Unreleased"] + t_sections["## Unreleased"]:
        if b not in bullets:
            bullets.append(b)
    # Splice the union into the template via the shared writer, which stops
    # the block at the next heading/blank line so branch entries stay under
    # `## Unreleased` instead of leaking below a released `## vX` heading
    # (issue #36).
    return _splice_unreleased(template, bullets)


def prune_released_from_unreleased(text: str) -> str | None:
    """Remove Unreleased bullets already present in a versioned section.

    Exact line match: a bullet stays under `## Unreleased` only when no
    other section contains that exact line. Returns the pruned text, or
    None when there is no `## Unreleased` section or nothing to prune.
    The splice preserves the file's formatting everywhere else.
    """
    _, sections, _ = _split_changelog(text)
    if not sections or "## Unreleased" not in sections:
        return None
    released: Counter[str] = Counter()
    for name, bullets in sections.items():
        if name == "## Unreleased":
            continue
        released.update(bullets)
    kept: list[str] = []
    for b in sections["## Unreleased"]:
        if released.get(b, 0) > 0:
            released[b] -= 1
            continue
        kept.append(b)
    if len(kept) == len(sections["## Unreleased"]):
        return None
    # Splice via the shared writer (duplicate `## Unreleased` blocks, if the
    # merge left both sides' headings in, collapse into the first).
    merged = _splice_unreleased(text, kept)
    # Drop any later duplicate `## Unreleased` bullet blocks the merge left.
    lines = merged.splitlines()
    out: list[str] = []
    i = 0
    seen = False
    while i < len(lines):
        if lines[i].strip() == _UNRELEASED_HEADING and seen:
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            end = j
            while end < len(lines):
                nxt = lines[end]
                if not nxt.strip() or _HEADING.match(nxt):
                    break
                if nxt.startswith("- ") or (nxt[0] in (" ", "\t") and end > j):
                    end += 1
                    continue
                break
            i = end
            while i < len(lines) and not lines[i].strip():
                i += 1
            continue
        if lines[i].strip() == _UNRELEASED_HEADING:
            seen = True
        out.append(lines[i])
        i += 1
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


def repair_misplaced_unreleased(merged: str, base: str, ours: str,
                                theirs: str) -> str | None:
    """Move branch-owned Unreleased bullets back under `## Unreleased`.

    Git's content merge (and a careless manual/harness resolution) can file
    a branch's `## Unreleased` entry under a newly released `## vX` heading
    that only exists on the other side — exactly the issue #36 report
    (entry pushed below `## v3.2.191`). The entry then rides the release
    instead of staying unreleased, breaking auto-versioning.

    A versioned-section bullet is "misplaced" when it is owned by our
    `## Unreleased` (present in ours, absent from base Unreleased) but the
    versioned section holding it is new in theirs (absent from base).
    Misplaced bullets are removed from the versioned sections and
    re-appended (deduped, ours order first) to the merged Unreleased block.
    Returns the repaired text, or None when nothing qualifies.
    """
    for doc in (merged, base, ours, theirs):
        _, sections, _ = _split_changelog(doc)
        if not sections:
            return None
    _, m_sections, _ = _split_changelog(merged)
    _, b_sections, _ = _split_changelog(base)
    _, o_sections, _ = _split_changelog(ours)
    _, t_sections, _ = _split_changelog(theirs)
    if _UNRELEASED_HEADING not in m_sections:
        return None
    base_unreleased = set(b_sections.get(_UNRELEASED_HEADING, []))
    ours_owned = [b for b in o_sections.get(_UNRELEASED_HEADING, [])
                  if b not in base_unreleased]
    if not ours_owned:
        return None
    owned = set(ours_owned)
    # Versioned sections that are new in theirs (not in base at all): only
    # bullets under those headings can be merge-misplaced branch entries.
    # A section the branch itself created is left alone.
    new_sections = {n for n in t_sections
                    if n != _UNRELEASED_HEADING and n not in b_sections
                    and n not in o_sections}
    if not new_sections:
        return None
    misplaced: list[str] = []
    for name in new_sections:
        for b in m_sections.get(name, []):
            if b in owned and b not in misplaced:
                misplaced.append(b)
    if not misplaced:
        return None
    # Never steal a bullet theirs also released deliberately: it must be
    # absent from theirs' versioned sections (theirs may legitimately
    # release the same line, e.g. a release that consumed the entry — the
    # prune step owns that case, not the repair).
    theirs_released: set[str] = set()
    for name, bullets in t_sections.items():
        if name == _UNRELEASED_HEADING:
            continue
        theirs_released.update(bullets)
    misplaced = [b for b in misplaced if b not in theirs_released]
    if not misplaced:
        return None
    # Strip the misplaced bullets from the new versioned sections.
    lines = merged.splitlines()
    out: list[str] = []
    current: str | None = None
    pending_cont: bool = False
    for line in lines:
        m = _HEADING.match(line)
        if m:
            current = m.group(0).strip()
            pending_cont = False
            out.append(line)
            continue
        if (current in new_sections and line.startswith("- ")
                and line in misplaced):
            pending_cont = True
            continue
        if pending_cont and line[:1] in (" ", "\t") and line.strip():
            continue
        pending_cont = False
        out.append(line)
    stripped = "\n".join(out) + ("\n" if merged.endswith("\n") else "")
    _, s_sections, _ = _split_changelog(stripped)
    if not s_sections:
        return None
    unreleased = list(s_sections.get(_UNRELEASED_HEADING, []))
    for b in ours_owned:
        if b in misplaced and b not in unreleased:
            unreleased.append(b)
    return _splice_unreleased(stripped, unreleased)

def _resolve_changelog_file(worktree: Path, conflicts: list[str],
                            *, rebase: bool = False) -> bool:
    """Resolve a CHANGELOG.md-only Unreleased conflict and stage it.

    Stage polarity:
      - merge:  :1:=base, :2:=ours (branch), :3:=theirs (upstream)
      - rebase: :1:=commit parent, :2:=onto (upstream), :3:=replayed commit
    """
    if conflicts != ["CHANGELOG.md"]:
        return False
    try:
        stage2 = run_cmd("git", "-C", str(worktree), "show", ":2:CHANGELOG.md")
        stage3 = run_cmd("git", "-C", str(worktree), "show", ":3:CHANGELOG.md")
    except HarnessError:
        return False
    if not stage2 or not stage3:
        return False
    try:
        base = run_cmd("git", "-C", str(worktree), "show", ":1:CHANGELOG.md")
    except HarnessError:
        base = None
    ours, theirs = (stage3, stage2) if rebase else (stage2, stage3)
    merged = unreleased_union(ours, theirs, base=base)
    if merged is None:
        return False
    if not merged.endswith("\n"):
        merged += "\n"
    if base is not None:
        repaired = repair_misplaced_unreleased(merged, base, ours, theirs)
        if repaired is not None:
            merged = repaired
    pruned = prune_released_from_unreleased(merged)
    if pruned is not None:
        merged = pruned
    (worktree / "CHANGELOG.md").write_text(merged, encoding="utf-8")
    run_cmd("git", "-C", str(worktree), "add", "CHANGELOG.md")
    return True


def auto_resolve_changelog(worktree: Path, conflicts: list[str]) -> bool:
    """Auto-resolve when the sole conflict is CHANGELOG.md inside Unreleased."""
    if not _resolve_changelog_file(worktree, conflicts, rebase=False):
        return False
    run_cmd("git", "-C", str(worktree), "commit", "--no-edit")
    return True


def auto_resolve_changelog_rebase(worktree: Path, conflicts: list[str]) -> bool:
    """Auto-resolve a CHANGELOG.md-only Unreleased conflict during git rebase.

    Stages CHANGELOG.md; caller runs `git rebase --continue` (or `--skip`).
    """
    return _resolve_changelog_file(worktree, conflicts, rebase=True)


def _abort_rebase(worktree: Path) -> None:
    """Best-effort abort of an in-progress rebase."""
    if not rebase_in_progress(worktree):
        return
    try:
        run_cmd("git", "-C", str(worktree), "rebase", "--abort")
    except HarnessError:
        pass


def sync_remote_branch_for_rebase(worktree: Path, branch: str) -> str:
    """Ensure local HEAD includes origin/<branch> before rebasing + force-pushing.

    Returns "no-remote" (branch not yet pushed), "up-to-date" (origin/<branch>
    is already an ancestor of HEAD), or "fast-forward" (HEAD fast-forwarded to
    origin/<branch>). Raises HarnessError when local HEAD and origin/<branch>
    have diverged so a subsequent `push --force-with-lease` cannot silently
    clobber remote-only commits.
    """
    try:
        _fetch_branch(worktree, branch)
    except HarnessError as e:
        if "no longer exists" in str(e):
            return "no-remote"
        raise
    remote = run_cmd("git", "-C", str(worktree), "rev-parse", "--verify",
                     "-q", f"origin/{branch}")
    if not remote:
        return "no-remote"
    head = run_cmd("git", "-C", str(worktree), "rev-parse", "HEAD")
    if head == remote or _is_ancestor(worktree, f"origin/{branch}", "HEAD"):
        return "up-to-date"
    if _is_ancestor(worktree, "HEAD", f"origin/{branch}"):
        run_cmd("git", "-C", str(worktree), "merge", "--ff-only",
                f"origin/{branch}")
        return "fast-forward"
    raise HarnessError(
        f"local {branch} and origin/{branch} have diverged — "
        f"reconcile before rebasing"
    )


def local_rebase(worktree: Path, default_branch: str) -> dict:
    """Rebase the current branch onto origin/<default_branch> inside *worktree*.

    Deterministically auto-resolves replayed commits whose sole conflict is
    `CHANGELOG.md` inside `## Unreleased`, continuing in a loop across
    multi-commit branches. On any other conflict (non-CHANGELOG file or
    non-Unreleased section), aborts the rebase cleanly so the worktree is
    left unmodified and returns {"status": "conflict", "conflicts": [...]}.
    """
    _fetch_branch(worktree, default_branch)
    try:
        run_cmd("git", "-C", str(worktree), "fetch", "origin",
                f"{default_branch}:{default_branch}")
    except HarnessError:
        pass
    base = run_cmd("git", "-C", str(worktree), "rev-parse", "--verify", "-q",
                   f"origin/{default_branch}") or default_branch
    if _is_ancestor(worktree, base, "HEAD"):
        return {"status": "up-to-date", "conflicts": []}
    try:
        run_cmd("git", "-C", str(worktree), "rebase", base)
        return {"status": "rebased", "conflicts": []}
    except HarnessError:
        if not rebase_in_progress(worktree):
            raise
    resolved_count = 0
    max_steps = 200
    try:
        for _ in range(max_steps):
            conflicts = _conflicted_files(worktree)
            if not conflicts or not auto_resolve_changelog_rebase(worktree, conflicts):
                _abort_rebase(worktree)
                return {"status": "conflict", "conflicts": conflicts or ["<unknown>"]}
            resolved_count += 1
            is_empty = False
            try:
                run_cmd("git", "-C", str(worktree), "diff", "--cached", "--quiet")
                is_empty = True
            except HarnessError:
                is_empty = False
            try:
                if is_empty:
                    run_cmd("git", "-C", str(worktree), "rebase", "--skip")
                else:
                    run_cmd("git", "-C", str(worktree), "rebase", "--continue",
                            env_extra={"GIT_EDITOR": "true"})
            except HarnessError:
                if not rebase_in_progress(worktree):
                    raise
                continue
            if not rebase_in_progress(worktree):
                return {
                    "status": "rebased",
                    "conflicts": [],
                    "changelog_auto_resolved": resolved_count,
                }
    except Exception:
        _abort_rebase(worktree)
        raise
    _abort_rebase(worktree)
    return {"status": "conflict", "conflicts": ["CHANGELOG.md"]}


def verify_changelog_placement(worktree: Path, base: str, ours: str,
                               theirs: str) -> bool:
    """Repair a clean merge that misfiled Unreleased bullets (issue #36).

    Git can merge CHANGELOG.md without conflict yet file the branch's
    `## Unreleased` entry under a newly released `## vX` heading from the
    other side. The entry then ships with the release instead of staying
    unreleased (breaks auto-versioning). When the working-tree file parses
    and the repair moves bullets back, the fix is amended into the merge
    commit. Returns True when the file changed. Best effort, never raises.
    """
    path = worktree / "CHANGELOG.md"
    try:
        merged = path.read_text(encoding="utf-8")
    except OSError:
        return False
    try:
        repaired = repair_misplaced_unreleased(merged, base, ours, theirs)
    except Exception:
        return False
    if repaired is None or repaired == merged:
        # Still run the idempotent prune: a clean merge may have duplicated
        # a released line into Unreleased (release consumed the entry).
        try:
            pruned = prune_released_from_unreleased(merged)
        except Exception:
            return False
        if pruned is None:
            return False
        try:
            path.write_text(pruned, encoding="utf-8")
            run_cmd("git", "-C", str(worktree), "add", "CHANGELOG.md")
            run_cmd("git", "-C", str(worktree), "commit", "--amend", "--no-edit")
        except (HarnessError, OSError):
            return False
        return True
    try:
        # Repair first, then prune anything the repair left duplicated.
        pruned = prune_released_from_unreleased(repaired)
        final = pruned if pruned is not None else repaired
        path.write_text(final, encoding="utf-8")
        run_cmd("git", "-C", str(worktree), "add", "CHANGELOG.md")
        run_cmd("git", "-C", str(worktree), "commit", "--amend", "--no-edit")
    except (HarnessError, OSError):
        return False
    return True


def prune_merged_changelog(worktree: Path) -> bool:
    """Prune Unreleased bullets already released; amend when changed.

    Reads the working-tree CHANGELOG.md, drops Unreleased lines that also
    appear under a versioned section, and amends the current commit when
    the merge is already committed. Returns True when the file changed.
    No-ops (False) when the file is missing, unparseable, or has nothing
    to prune. Never raises — a best-effort post-merge cleanup.
    """
    path = worktree / "CHANGELOG.md"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    pruned = prune_released_from_unreleased(text)
    if pruned is None:
        return False
    try:
        path.write_text(pruned, encoding="utf-8")
        run_cmd("git", "-C", str(worktree), "add", "CHANGELOG.md")
        run_cmd("git", "-C", str(worktree), "commit", "--amend", "--no-edit")
    except (HarnessError, OSError):
        return False
    return True


def pull_branch(worktree: Path, branch: str) -> str:
    """Fetch origin/<branch> and integrate it into the checked-out worktree.

    Returns "up-to-date" (nothing new remotely), "fast-forward" (HEAD moved
    cleanly to the remote tip), or "merged" (a local merge commit folded the
    remote-only commits in). A merge conflict is left in progress for the
    caller to resolve, reported as {"status": "conflict", ...} — same
    contract as local_merge.
    """
    _fetch_branch(worktree, branch)
    head = run_cmd("git", "-C", str(worktree), "rev-parse", "HEAD")
    remote = run_cmd("git", "-C", str(worktree), "rev-parse", "--verify",
                     "-q", f"origin/{branch}")
    if not remote or head == remote:
        return "up-to-date"
    if _is_ancestor(worktree, "HEAD", f"origin/{branch}"):
        run_cmd("git", "-C", str(worktree), "merge", "--ff-only",
                f"origin/{branch}")
        return "fast-forward"
    try:
        run_cmd("git", "-C", str(worktree), "merge", f"origin/{branch}")
    except HarnessError:
        conflicts = _conflicted_files(worktree)
        if not conflicts:
            raise
        raise HarnessError(
            f"conflicts pulling origin/{branch}: {', '.join(conflicts)}")
    try:
        merge_base = run_cmd("git", "-C", str(worktree), "merge-base",
                             "HEAD^1", "HEAD^2")
    except HarnessError:
        merge_base = None
    if merge_base:
        parent_ours = _changelog_blob(worktree, "HEAD^1")
        parent_theirs = _changelog_blob(worktree, "HEAD^2")
        try:
            parent_base = run_cmd(
                "git", "-C", str(worktree), "show",
                f"{merge_base}:CHANGELOG.md")
        except HarnessError:
            parent_base = None
        if parent_ours is not None and parent_theirs is not None \
                and parent_base:
            verify_changelog_placement(worktree, parent_base, parent_ours,
                                       parent_theirs)
    return "merged"


def pull_pr_ref(worktree: Path, pr_number: str, remote: str = "origin") -> str:
    """Fetch ``refs/pull/<pr_number>/head`` from *remote* and integrate into HEAD.

    Used when refreshing an existing Topology B (external contributor fork PR)
    worktree whose branch does not exist on ``origin``. Returns ``"up-to-date"``,
    ``"fast-forward"``, or ``"merged"``.
    """
    run_cmd("git", "-C", str(worktree), "fetch", remote,
            f"refs/pull/{pr_number}/head")
    head = run_cmd("git", "-C", str(worktree), "rev-parse", "HEAD")
    fetched = run_cmd("git", "-C", str(worktree), "rev-parse", "--verify",
                      "-q", "FETCH_HEAD")
    if not fetched or head == fetched:
        return "up-to-date"
    if _is_ancestor(worktree, "FETCH_HEAD", "HEAD"):
        return "up-to-date"
    if _is_ancestor(worktree, "HEAD", "FETCH_HEAD"):
        run_cmd("git", "-C", str(worktree), "merge", "--ff-only", "FETCH_HEAD")
        return "fast-forward"
    try:
        run_cmd("git", "-C", str(worktree), "merge", "FETCH_HEAD")
    except HarnessError:
        conflicts = _conflicted_files(worktree)
        if not conflicts:
            raise
        raise HarnessError(
            f"conflicts pulling PR #{pr_number}: {', '.join(conflicts)}")
    return "merged"


def push(worktree: Path, branch: str) -> None:
    run_cmd("git", "-C", str(worktree), "push", "origin", branch)


def push_force_with_lease(worktree: Path, branch: str) -> None:
    run_cmd("git", "-C", str(worktree), "push", "--force-with-lease",
            "origin", branch)
def _is_ancestor(worktree: Path, a: str, b: str) -> bool:
    try:
        run_cmd("git", "-C", str(worktree), "merge-base", "--is-ancestor", a, b)
        return True
    except HarnessError:
        return False


def pull_rebased(worktree: Path, branch: str) -> str:
    """Bring the local branch in line with its server-rebased remote twin.

    A server-side rebase rewrites history, so a plain pull would try to
    re-merge the pre-rebase commits. Fetch, fast-forward when the remote
    branch is a descendant, else hard-reset when every local commit's
    patch-id exists on the rebased branch (equivalent rebased commits);
    otherwise leave the worktree untouched and report.
    """
    _fetch_branch(worktree, branch)
    if _is_ancestor(worktree, "HEAD", f"origin/{branch}"):
        run_cmd("git", "-C", str(worktree), "merge", "--ff-only",
                f"origin/{branch}")
        return "fast-forward"
    fresh = run_cmd("git", "-C", str(worktree), "cherry",
                    f"origin/{branch}", "HEAD") or ""
    if any(line.startswith("+") for line in fresh.splitlines()):
        return "skipped-local-commits"
    run_cmd("git", "-C", str(worktree), "reset", "--hard", f"origin/{branch}")
    return "reset"


def rebase_remote(tool: str, pr: dict, worktree: Path) -> None:
    """Rebase the PR/MR branch on its base — remotely (host pushes server-side)."""
    if tool == "gh":
        run_cmd("gh", "pr", "update-branch", "--rebase", str(pr["url"]), cwd=worktree)
    else:
        run_cmd("glab", "mr", "rebase", str(pr["number"]), cwd=worktree)

def _fetch_branch(worktree: Path, branch: str) -> None:
    """Fetch origin/<branch> into its remote-tracking ref.

    A bare `git fetch origin <branch>` only updates FETCH_HEAD on
    single-branch clones (remote.origin.fetch maps just one branch),
    leaving origin/<branch> missing/stale. The explicit refspec
    writes the tracking ref directly; `+` allows non-fast-forward
    updates after a server-side rebase. A deleted remote branch
    surfaces as an actionable error naming the branch.
    """
    try:
        run_cmd("git", "-C", str(worktree), "fetch", "origin",
                f"+refs/heads/{branch}:refs/remotes/origin/{branch}")
    except HarnessError as e:
        if "couldn't find remote ref" in str(e):
            raise HarnessError(
                f"origin/{branch} no longer exists on the remote — "
                f"the branch was deleted (merged PR/MR?)") from e
        raise
