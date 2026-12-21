"""`fix-ci` command: wait for CI, then run the harness on failing checks."""
from __future__ import annotations

from typing import Optional

import typer

from . import fix_ci as _fc
from . import store, worktrees
from .cli_core import EXIT_USAGE, _catch_harness_errors, _fail, _init_completions, _print_result, app, eprint
from .cli_harness import _guard_harness, _run_harness, append_extra_prompt
from .release_util import parse_duration

_complete_refs = _init_completions()["refs"]


@app.command("fix-ci")
@_catch_harness_errors
def fix_ci(
    ref: str = typer.Argument(..., autocompletion=_complete_refs, help="Worktree ref (key/branch/path)."),
    launch: bool = typer.Option(False, "--launch", "-L", help="Run headless."),
    terminal: bool = typer.Option(False, "--terminal", help="Run in OS terminal (XOR --launch)."),
    acp: bool = typer.Option(False, "--acp", help="Run via ACP stdio."),
    run_mode: Optional[str] = typer.Option(None, "--run-mode", help="preview|headless|acp|terminal."),
    harness: Optional[str] = typer.Option(None, "--harness", help="Harness to run."),
    model: Optional[str] = typer.Option(None, "--model", help="Model id."),
    effort: Optional[str] = typer.Option(None, "--effort", help="Effort level."),
    extra_prompt: Optional[str] = typer.Option(None, "--extra-prompt", help="Extra instructions appended to the prompt."),
    env_file: Optional[str] = typer.Option(None, "--env-file", help="Shell script sourced before commands."),
    session_file: Optional[str] = typer.Option(None, "--session-file", help="Transcript .jsonl path."),
    ci_timeout: str = typer.Option(_fc.DEFAULT_CI_TIMEOUT, "--ci-timeout", help="Max wait for running CI (e.g. 90s, 15m)."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Print plan without polling or acting."),
    yes: bool = typer.Option(False, "--yes", help="Skip confirmation prompts."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> Optional[dict]:
    """Wait for CI on the branch's PR/MR; if it failed, run the Fix CI prompt. Skips when green/no PR/no CI."""
    if sum(bool(x) for x in (launch, terminal, acp)) > 1:
        _fail("--launch, --terminal, and --acp are mutually exclusive", EXIT_USAGE)
    timeout_s = parse_duration(ci_timeout)
    rm = (run_mode or "").strip().lower()
    if rm and rm not in ("preview", "headless", "acp", "terminal"):
        _fail(f"invalid --run-mode {run_mode!r} (expected preview|headless|acp|terminal)", EXIT_USAGE)
    mode = rm or (
        "acp" if acp else ("terminal" if terminal else ("headless" if launch else "preview")))
    try:
        key, entry, _ = worktrees.resolve_any(ref, store.load_links())
    except worktrees.NoLinkedState as e:
        _fail(str(e), EXIT_USAGE)
    if not key or not entry or entry.get("active", 1) == 0:
        _fail(f"no active linked worktree for {ref}", EXIT_USAGE)
    wt = str(entry.get("worktree", ""))
    if not worktrees.is_valid_worktree(wt):
        _fail(f"invalid worktree {wt}", EXIT_USAGE)
    if dry_run:
        plan = {"key": key, "worktree": wt, "mode": mode,
                "ci_timeout": ci_timeout, "dry_run": True}
        _print_result(plan, json_output)
        return plan
    polled = _fc.poll_and_fetch_ci(key, dict(entry), ci_timeout_s=timeout_s)
    if polled["state"] == "skipped":
        eprint(f"fix-ci: skipping {key} ({polled['reason']})")
        out = {"key": key, "status": "skipped", "detail": polled["reason"]}
        _print_result(out, json_output)
        return out
    harness_name = harness or store.default_harness()
    body = _fc.build_fix_ci_prompt(polled["failing_checks"], polled.get("ci_url") or "",
                                   harness=harness_name)
    if (extra_prompt or "").strip():
        body = append_extra_prompt(body, extra_prompt.strip())
    _guard_harness(key, wt)
    _run_harness(harness_name, body, wt, str(entry.get("repo", wt)),
                 True, mode == "headless",
                 {"command": "fix-ci", "key": key, "branch": str(entry.get("branch", "") or ""),
                  "session_metadata": {"action": "fix_ci", "mode": mode}},
                 json_output, run_key=key, session_file=session_file,
                 terminal=mode == "terminal", env_file=env_file, acp=mode == "acp",
                 run_mode=run_mode, model=model, effort=effort)
    return {"key": key, "status": "ok"}
