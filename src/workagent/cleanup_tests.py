"""`cleanup --run-tests`: run the repo's `pre-release` command in the worktree."""
from __future__ import annotations

from pathlib import Path

from . import store, worktrees
from .cli_core import EXIT_GENERAL, EXIT_USAGE, _fail, eprint
from .release_util import parse_duration

DEFAULT_TEST_TIMEOUT = "10m"


def _repo_for(entry: dict) -> tuple[str, str]:
    """(registry name, pre-release command) for a link entry; ('', '') if unknown."""
    raw_repo = str(entry.get("repo", "") or "").strip()
    repo_path = Path(raw_repo).expanduser() if raw_repo else None
    effective = worktrees.effective_repo_for_entry(dict(entry), default=repo_path) or repo_path
    if not effective or not str(effective).strip():
        return "", ""
    for name, row in (store.load_repos() or {}).items():
        try:
            same = Path(str(row.get("path", ""))).expanduser().resolve() == Path(effective).resolve()
        except OSError:
            same = False
        if same:
            return name, str((row.get("commands") or {}).get("pre-release") or "").strip()
    return "", ""


def can_run_default_tests(key: str, entry: dict) -> bool:
    """Return True if default-on pre-release tests can run; log skip reason and return False otherwise."""
    name, cmd = _repo_for(entry)
    if not cmd:
        eprint(
            "cleanup: skipping pre-release tests "
            f"(no pre-release command configured for {name or entry.get('repo', '')})."
        )
        return False
    wt = str(entry.get("worktree", "") or "")
    if not wt or not Path(wt).is_dir():
        eprint(f"cleanup: skipping pre-release tests (worktree for {key} is missing).")
        return False
    return True


def validate_run_tests(entry: dict, test_timeout: str) -> tuple[str, str, int]:
    """Fail closed (exit 2) on missing pre-release command/bad timeout; return (name, cmd, secs)."""
    from . import cleanup_ecosystems as _ce
    secs = parse_duration(test_timeout or DEFAULT_TEST_TIMEOUT)
    name, cmd = _repo_for(entry)
    if not cmd:
        wt_or_repo = str(entry.get("worktree", "") or entry.get("repo", "") or "")
        detected = _ce.detect_prerelease_command(wt_or_repo) if wt_or_repo else None
        repo_label = name or "<repo>"
        hint_cmd = detected or "<cmd>"
        _fail(f"--run-tests: no pre-release command for {name or entry.get('repo', '')}.\n"
              f"  Set one with `workagent repo update {repo_label} --pre-release '{hint_cmd}'`.",
              EXIT_USAGE)
    return name, cmd, secs


def run_cleanup_tests(key: str, entry: dict, test_timeout: str = DEFAULT_TEST_TIMEOUT) -> None:
    """Run the pre-release command in the live worktree; raises HarnessError on failure."""
    from . import release_gates
    name, cmd, secs = validate_run_tests(entry, test_timeout)
    wt = str(entry.get("worktree", "") or "")
    if not wt or not Path(wt).is_dir():
        _fail(f"--run-tests: worktree for {key} is missing.", EXIT_GENERAL)
    eprint(f"cleanup: running pre-release tests for {key} in {wt}")
    release_gates.run_repo_command(name, "pre-release", cmd, wt, secs)
    eprint(f"cleanup: tests passed for {key}")
