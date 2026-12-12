"""Headless validation loop: verdict parse, gates, judge, retry (spec:
docs/superpowers/specs/2026-11-03-headless-validation-design.md)."""
from __future__ import annotations

VERDICT_TOKENS: tuple[str, ...] = (
    "JOB_DONE",
    "INCOMPLETE_OR_FAILED_JOB",
    "INTENTIONALLY_UNCOMMITTED_CHANGES",
    "WAITING_USER_RESPONSE",
    "MAX_RETRIES_EXCEEDED",
)

VERDICT_PRIORITY: list[str] = [
    "MAX_RETRIES_EXCEEDED",
    "WAITING_USER_RESPONSE",
    "INTENTIONALLY_UNCOMMITTED_CHANGES",
    "JOB_DONE",
    "INCOMPLETE_OR_FAILED_JOB",
]


def _clean_line(line: str) -> str:
    s = line.strip()
    for fence in ("```", "'''"):
        if s.startswith(fence) and s.endswith(fence) and len(s) > len(fence) * 2:
            s = s[len(fence):-len(fence)].strip()
    return s.strip().strip("\"'`").strip()


def _match_verdict_line(raw: str) -> tuple[str | None, str]:
    if raw in VERDICT_TOKENS:
        return raw, "exact"
    cleaned = _clean_line(raw).upper()
    for tok in VERDICT_TOKENS:
        if tok in cleaned:
            return tok, "tolerant"
    return None, "none"


def parse_verdict(text: str) -> tuple[str | None, str]:
    """Last non-empty line → (token, mode). No token → (None, "none").

    A trailing fence closer only counts when a matching opener exists
    above it; the verdict is then the last content line inside the
    block. A stray closer (no opener) yields (None, "none") — an
    earlier mid-message token must never be revived.
    """
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    if not lines:
        return None, "none"
    token, mode = _match_verdict_line(lines[-1].strip())
    if token is not None:
        return token, mode
    # Trailing fence closer (``` / '''): the verdict may sit inside the
    # block, e.g. "```\nINCOMPLETE_OR_FAILED_JOB\n```". Require the
    # matching opener; only the last content line inside the block
    # counts, and scanning stops at the opener.
    if lines[-1].strip() in ("```", "'''"):
        fence = lines[-1].strip()
        opener = next(
            (i for i in range(len(lines) - 2, -1, -1)
             if lines[i].strip() == fence or lines[i].strip().startswith(fence)),
            None,
        )
        if opener is None:
            return None, "none"
        inner = [ln for ln in lines[opener + 1:-1] if ln.strip()]
        if not inner:
            return None, "none"
        return _match_verdict_line(inner[-1].strip())
    return None, "none"


def pick_verdict(candidates: list[str]) -> str | None:
    """Highest-priority token present (spec priority order)."""
    present = {c for c in candidates if c in VERDICT_TOKENS}
    for tok in VERDICT_PRIORITY:
        if tok in present:
            return tok
    return None


def _git(*args: str, cwd: str = "") -> tuple[int, str]:
    import subprocess
    try:
        r = subprocess.run(["git", *args], cwd=cwd or None,
                           capture_output=True, text=True, timeout=30)
        return r.returncode, (r.stdout or "").strip()
    except Exception as e:
        return 128, f"git error: {e}"


def _git_porcelain(worktree: str) -> str:
    code, out = _git("status", "--porcelain", cwd=worktree)
    if code == 0:
        return out
    # Never masquerade a git failure as a clean or dirty tree: callers
    # must fail closed (git-error check) instead of issuing a commit
    # continuation against the error text.
    raise RuntimeError(f"git status failed: {out or f'exit {code}'}")


def _git_diff_stat(worktree: str) -> str:
    code, out = _git("diff", "--stat", "HEAD", "--", cwd=worktree)
    if code == 0:
        return out
    raise RuntimeError(f"git diff failed: {out or f'exit {code}'}")


def _unpushed_count(worktree: str, ref: str = "@{u}") -> int | None:
    """Commits on HEAD not on *ref* (None when unknown / git fails)."""
    code, out = _git("rev-list", "--count", f"{ref}..HEAD", cwd=worktree)
    if code != 0:
        return None
    try:
        return max(0, int(out.strip()))
    except (TypeError, ValueError):
        return None


def _remote_tip(worktree: str, branch: str) -> tuple[str | None, str | None]:
    """Resolve (ref, sha) for origin/<branch> (ls-remote first, then the
    local remote-tracking ref). (None, None) when the branch was never
    pushed — a falsy head means the upstream SHA cannot be established."""
    code, head = _git("rev-parse", "HEAD", cwd=worktree)
    head = head.strip() if code == 0 else ""
    if not head:
        return None, None
    code, out = _git("ls-remote", "origin", f"refs/heads/{branch}", cwd=worktree)
    if code == 0 and out.strip():
        return f"origin/{branch}", out.strip().split()[0]
    code, sha = _git("rev-parse", "--verify", f"refs/remotes/origin/{branch}",
                      cwd=worktree)
    if code == 0 and sha.strip():
        return f"origin/{branch}", sha.strip()
    return None, None


def _branch_pushed(worktree: str, branch: str = "") -> tuple[bool, str]:
    code, head = _git("rev-parse", "HEAD", cwd=worktree)
    if code != 0:
        return False, "no HEAD"
    code, upstream = _git("rev-parse", "@{u}", cwd=worktree)
    if code != 0:
        if not branch:
            porcelain = _git_porcelain(worktree)
            return (not porcelain, "no upstream, clean" if not porcelain else "no upstream, dirty tree")
        ref, remote = _remote_tip(worktree, branch)
        if remote is None:
            porcelain = _git_porcelain(worktree)
            return (not porcelain, "no upstream, clean" if not porcelain else "no upstream, dirty tree")
        if head == remote:
            return True, f"in sync with {ref}"
        ahead = _unpushed_count(worktree, ref)
        if ahead is not None and ahead > 0:
            return False, f"ahead of {ref} by {ahead} (unpushed)"
        return False, f"not in sync with {ref}"
    if head == upstream:
        return True, "in sync"
    ahead = _unpushed_count(worktree)
    if ahead is None:
        code, base = _git("merge-base", "HEAD", "@{u}", cwd=worktree)
        if code != 0:
            return False, "no merge-base with upstream"
        # merge-base==HEAD means strictly behind; anything else diverged.
        return False, ("behind upstream" if base == head else "diverged from upstream")
    if ahead > 0:
        return False, f"ahead of upstream by {ahead} (unpushed)"
    return False, "behind upstream"


def _transcript_lines(path: str | None) -> int:
    """Readable line count of a .jsonl file (0 when missing/unreadable)."""
    if not path:
        return 0
    try:
        from pathlib import Path as _Path
        with _Path(path).open(encoding="utf-8", errors="replace") as fh:
            return sum(1 for _ in fh)
    except OSError:
        return 0

def _tool_error_rate(transcript_path: str | None,
                     since_line: int = 0,
                     harness_name: str | None = None) -> tuple[int, int] | None:
    """(errors, total) over toolResult lines; None when none/unreadable."""
    if not transcript_path:
        return None
    if harness_name:
        try:
            from . import backend as _b
            h = _b.get_harness(harness_name)
            return h.tool_error_rate(transcript_path, since_line=since_line)
        except Exception:
            pass
    try:
        from .harness_summary import tool_error_rate as _scan
    except Exception:
        return None
    try:
        return _scan(transcript_path, since_line)
    except TypeError:
        # Test fakes with the legacy 1-arg shape: same result, whole file.
        try:
            from .harness_summary import tool_error_rate as _legacy
            return _legacy(transcript_path)
        except Exception:
            return None
    except Exception:
        return None

def run_deterministic_gates(worktree: str, exit_code: int,
                            transcript: str,
                            expect_changes: bool,
                            transcript_path: str | None = None,
                            branch: str = "",
                            tool_since_line: int = 0,
                            harness_name: str | None = None) -> dict:
    """Zero-LLM gates. Never raises; git failures are failed checks."""
    checks: dict = {}
    reasons: list[str] = []
    checks["exit_code"] = {"ok": exit_code == 0,
                           "detail": f"exit={exit_code}"}
    if exit_code != 0:
        reasons.append(f"harness exit code {exit_code}")
    try:
        pushed, pdetail = _branch_pushed(worktree, branch)
    except RuntimeError as e:
        pushed, pdetail = False, f"git error: {e}"
    checks["pushed"] = {"ok": pushed, "detail": pdetail}
    if not pushed:
        reasons.append(f"not pushed: {pdetail}")
    has_text = bool((transcript or "").strip())
    checks["transcript"] = {"ok": has_text,
                            "detail": "non-empty" if has_text else "empty transcript tail"}
    if not has_text:
        reasons.append("empty transcript tail")
    err_rate = (_tool_error_rate(transcript_path, tool_since_line, harness_name=harness_name)
                if transcript_path else None)
    if err_rate is not None and err_rate[1] > 0:
        errors, total = err_rate
        ok = errors * 2 < total
        checks["tool_errors"] = {"ok": ok, "detail": f"{errors}/{total} toolResults errored"}
        if not ok:
            reasons.append(f"tool error rate {errors}/{total} >= 50%")
    else:
        checks["tool_errors"] = {"ok": True, "detail": "no toolResults to score"}
    if expect_changes:
        # Semantics: committed+pushed trees end clean, so the check must not
        # demand uncommitted/unpushed work on top of a verified push — the
        # pushed gate already owns delivery verification. Fail only when
        # there is no sign of work at all (behind/diverged, or clean with
        # nothing delivered).
        try:
            stat = _git_diff_stat(worktree)
            dirty = bool(stat.strip())
            # _branch_pushed verifies HEAD == origin/<branch> even when local @{u}
            # is unset (e.g. `git push origin <branch>` without `-u`, or a stale
            # local remote-tracking ref). Only an unverified "no upstream" state
            # means nothing was pushed.
            verified_push = pushed and not pdetail.startswith("no upstream")
            if verified_push and not dirty:
                ok = True
                detail = "pushed and clean; work delivered"
            else:
                ahead = _unpushed_count(worktree)
                if ahead is None and branch:
                    ahead = _unpushed_count(worktree, f"origin/{branch}")
                if ahead is None:
                    # No upstream: clean tree means nothing verifiable was delivered.
                    ok = dirty
                    detail = stat[:500] if dirty else "no upstream; no uncommitted changes"
                else:
                    ok = ahead > 0 or dirty
                    detail = stat[:500] if ok else "behind/diverged; no unpushed or uncommitted changes"
        except RuntimeError as e:
            checks["diff"] = {"ok": False, "detail": f"git error: {e}"}
            reasons.append(f"git error during diff check: {e}")
            return {"passed": False, "checks": checks, "reasons": reasons}
        checks["diff"] = {"ok": ok, "detail": detail}
        if not ok:
            reasons.append("expected code changes but none found (no unpushed commits, no uncommitted changes)")
    else:
        checks["diff"] = {"ok": True, "detail": "no changes expected"}
    return {"passed": not reasons, "checks": checks, "reasons": reasons}



def dirty_gate(worktree: str, branch: str) -> dict:
    """Phase-1 gate (start/fix_comments): dirty worktree → continuation."""
    try:
        porcelain = _git_porcelain(worktree)
    except RuntimeError as e:
        return {"dirty": False, "porcelain": "", "error": str(e)}
    return {"dirty": bool(porcelain.strip()), "porcelain": porcelain}


def continue_prompt(porcelain: str, branch: str, *, need_judgment: bool = True) -> str:
    """Resume-same-session prompt for uncommitted changes."""
    base = (
        "The previous session ended with uncommitted changes:\n"
        f"{porcelain.strip()}\n\n"
        f"Continue the unfinished job: commit and push to origin/{branch}. "
        "Never create or push a different branch."
    )
    if not need_judgment:
        return base
    return (
        f"{base}\n"
        "If the remaining changes are intentional and must stay uncommitted, "
        "reply with only INTENTIONALLY_UNCOMMITTED_CHANGES as the last line and exit.\n"
        "Otherwise end your reply with only JOB_DONE as the last line."
    )


def judge_prompt(original: str, previous: str, gates: dict, diff_stat: str) -> str:
    """Fresh-session judge prompt: validate only, end with one token."""
    orig = (original or "")[:8000]
    prev = (previous or "")[-4000:]
    stat = (diff_stat or "")[:2000]
    return (
        "Validate the previous harness session. Do not do the work again.\n\n"
        f"Original task:\n{orig}\n\n"
        f"Previous session output:\n{prev}\n\n"
        f"Deterministic gate results: {gates}\n"
        f"Worktree diff stat: {stat or '(empty)'}\n\n"
        "If the job is complete, end your reply with exactly one line: JOB_DONE\n"
        "If it is incomplete or failed, end with exactly one line: "
        "INCOMPLETE_OR_FAILED_JOB (put 1-3 reason lines directly above it)."
    )

def _harness_needs_judgment(harness_name: str | None) -> bool:
    """Return False when the configured harness opts out of LLM judgment."""
    if not harness_name:
        return True
    try:
        from . import backend as _backend
        return bool(_backend.get_harness(harness_name).need_judgment())
    except Exception:
        return True


def _judge_may_skip(token: str | None, mode: str, gates: dict,
                    expect_changes: bool,
                    session_type: str | None = None) -> bool:
    """Cost-cap: skip the LLM judge when evidence is already conclusive.

    Skip when ALL hold: gates pass, the worker self-attests a terminal
    success token (JOB_DONE or INTENTIONALLY_UNCOMMITTED_CHANGES) as an
    exact last line, the diff check shows real delivered work (never a
    bare clean tree, never an unverifiable no-upstream state), and the
    session has a task-specific gate (reviews have none — always judge).
    WORKAGENT_ALWAYS_JUDGE=1 forces the old always-judge behavior.
    Skips are recorded as phase "judge-skipped" so the audit trace shows
    the judge was bypassed, not run."""
    import os as _os
    if _os.environ.get("WORKAGENT_ALWAYS_JUDGE") == "1":
        return False
    if token not in ("JOB_DONE", "INTENTIONALLY_UNCOMMITTED_CHANGES"):
        return False
    if mode != "exact":
        return False
    if not gates.get("passed", False):
        return False
    if session_type == "review":
        # Reviews carry no code-change gate: an exact JOB_DONE on a clean
        # tree proves nothing about the review itself. Always judge.
        return False
    if expect_changes:
        try:
            checks = gates.get("checks", {}) or {}
            pushed_detail = ((checks.get("pushed", {}) or {}).get("detail", "")
                             or "")
            diff_detail = ((checks.get("diff", {}) or {}).get("detail", "")
                           or "")
        except Exception:
            return False
        if "no upstream" in str(diff_detail):
            return False
        # Clean-at-upstream with no diff signal is a do-nothing run: the
        # pushed gate passes ("in sync" / "in sync with origin/<branch>") and
        # the diff gate passes on the verified push — but nothing proves the
        # task did anything.
        if str(pushed_detail).startswith("in sync") and "work delivered" in str(diff_detail):
            return False
    return True

DEFAULT_MAX_RETRIES = 3


def _resolve_max_retries(explicit: int | None = None) -> int:
    """Effective retry cap: explicit kwarg > env > config > default (3).

    ``WORKAGENT_MAX_RETRIES`` wins over the ``validation.max_retries``
    config key. Unusable values (non-integer, negative, bool) fall
    through to the next source instead of failing the run. Zero is
    valid: the first failed attempt returns MAX_RETRIES_EXCEEDED."""
    if isinstance(explicit, int) and not isinstance(explicit, bool) and explicit >= 0:
        return explicit
    import os as _os
    candidates: list = [_os.environ.get("WORKAGENT_MAX_RETRIES")]
    try:
        from . import store as _store
        cfg = _store.load_config().get("validation", {}) or {}
        candidates.append(cfg.get("max_retries") if isinstance(cfg, dict) else None)
    except Exception:
        pass
    for raw in candidates:
        if isinstance(raw, bool):
            continue
        if isinstance(raw, int) and raw >= 0:
            return raw
        if isinstance(raw, str) and raw.strip():
            try:
                value = int(raw.strip())
            except ValueError:
                continue
            if value >= 0:
                return value
    return DEFAULT_MAX_RETRIES


def _attempt_store():
    """Run-metadata seam: (load, save) or (None, None) when unavailable."""
    try:
        from . import store_sqlite as _sq
        return _sq.get_run, _sq.set_run_metadata
    except Exception:
        return None, None


def validate_headless(*, worktree: str, branch: str, prompt: str,
                      session_type: str | None,
                      run_once, run_judge,
                      max_retries: int | None = None,
                      transcript_path: str | None = None,
                      run_db=None, run_id: int | None = None,
                      harness_name: str | None = None) -> dict:
    """Retry loop. run_once(prompt)->{exit_code, transcript[, transcript_path]}.

    Every run_once call (main attempt or dirty continuation) appends exactly one
    record to ``runs``: {"exit_code", "output", "trace"}, where ``trace`` is the
    decision taken on that run's output. The terminal verdict is stored as
    ``trace["terminal"]`` on the last record; no extra entry is appended.

    ``run_db``/``run_id`` persist ``validation_attempts`` into the run row's
    metadata (best effort, via store_sqlite.set_run_metadata) so a
    WAITING resume restarts validation where it stopped. ``run_once`` may
    return ``transcript_path`` to retarget the tool-error scan per attempt.

    Order per attempt: run_once -> WAITING short-circuit -> exit-code gate
    (non-zero = failed attempt, no judge spent) -> Phase-1 dirty gate for
    start/fix_comments (dirty = continuation via run_once(continue_prompt),
    which takes the same WAITING / exit-code / INTENTIONAL checks) -> Phase-2
    deterministic gates (fail = retry without judge) -> judge. Judge failure
    never raises (counts as a failed attempt). WAITING_USER_RESPONSE exits
    without consuming a retry. expect_changes is True for start/fix_comments
    (code-change sessions) and False otherwise.
    ``max_retries`` is None by default and resolves through
    _resolve_max_retries (env WORKAGENT_MAX_RETRIES, then the
    validation.max_retries config key, then DEFAULT_MAX_RETRIES).
    """
    max_retries = _resolve_max_retries(max_retries)
    expect_changes = session_type in ("start", "fix_comments")
    runs: list[dict] = []
    attempts = 0

    _get_run, _set_meta = _attempt_store()
    if run_db is not None and run_id and _get_run is not None:
        try:
            row = _get_run(run_db, run_id, include_deleted_worktrees=True)
            prior = ((row or {}).get("metadata") or {}).get("validation_attempts", 0)
            attempts = max(0, int(prior))
        except Exception:
            pass

    def _save_attempts() -> None:
        if run_db is None or not run_id or _set_meta is None:
            return
        try:
            _set_meta(run_db, run_id, {"validation_attempts": attempts})
        except Exception:
            pass

    def _run(run_prompt: str) -> tuple[int, str]:
        # Fatal harness errors (missing binary, spawn failure) propagate:
        # callers translate them into documented exit codes and bookkeeping
        # (e.g. review clears the reviewed mark). Only unexpected breakage
        # inside run_once degrades to a failed attempt.
        from .errors import HarnessError as _HarnessError
        # Line count at attempt start: the tool-error gate only scores
        # toolResults appended by this attempt (same-file resume would
        # otherwise re-score earlier attempts' failures forever).
        start_lines = _transcript_lines(transcript_path)
        try:
            out = run_once(run_prompt) or {}
        except _HarnessError:
            raise
        except Exception as e:
            out = {"exit_code": 1, "transcript": f"harness error: {e}"}
        try:
            code = int(out.get("exit_code", 0))
        except (TypeError, ValueError):
            code = 1
        text = str(out.get("transcript", "") or "")
        path = out.get("transcript_path") or transcript_path
        runs.append({"exit_code": code, "output": text, "trace": None,
                     "transcript_path": path,
                     "tool_since_line": start_lines
                     if path == transcript_path else 0})
        return code, text

    def _decide(phase: str, verdict: str, parse: str, text: str,
                reasons: list[str] | None = None) -> None:
        """Attach this decision to the latest run's record (one per run)."""
        entry = {"attempt": attempts, "phase": phase, "verdict": verdict,
                 "parse": parse, "tail": text[-2000:]}
        if reasons is not None:
            entry["reasons"] = reasons
        runs[-1]["trace"] = entry

    def _finish(verdict: str, waiting: bool = False) -> dict:
        runs[-1]["trace"]["terminal"] = verdict
        _save_attempts()
        return {"verdict": verdict, "attempts": attempts,
                "runs": runs, "waiting": waiting}


    def _retry(phase: str, parse: str, text: str, reasons: list[str]) -> dict | None:
        """Counted failed attempt on the latest run; terminal dict once capped."""
        _decide(phase, "INCOMPLETE_OR_FAILED_JOB", parse, text, reasons)
        return _finish("MAX_RETRIES_EXCEEDED") if attempts > max_retries else None

    needs_judgment = _harness_needs_judgment(harness_name)

    def _verdict_tail(*, inline: bool = False) -> str:
        if not needs_judgment:
            return "." if inline else ""
        return (", then end your reply with only JOB_DONE as the last line."
                if inline else "\nEnd your reply with only JOB_DONE as the last line.")

    def _dirty_error_prompt(err: object) -> str:
        return (
            f"Continue the unfinished job. The validation could not "
            f"read the worktree state ({err}). "
            f"Fix the git/worktree problem{_verdict_tail(inline=True)}"
        )

    def _exit_prompt(code: int, transcript: str) -> str:
        return (f"Continue the unfinished job. The previous run "
                f"exited with code {code}. Stderr/output tail:\n"
                f"{transcript[-2000:]}{_verdict_tail()}")
    def _classify_harness_result(
        h_name: str,
        rc: int,
        t_path: str | None,
    ) -> dict | None:
        if not h_name:
            return None
        try:
            from . import backend as _backend
            h = _backend.get_harness(h_name)
            return h.classify_headless_result(rc, t_path)
        except Exception:
            return None

    def _unfinish_waiting(verdict: str) -> dict:
        """WAITING exits without consuming retry budget: the count was
        already incremented for this run, so step it back before
        persisting — a resume re-runs attempt N, not N+1."""
        nonlocal attempts
        attempts = max(0, attempts - 1)
        runs[-1]["trace"]["terminal"] = verdict
        _save_attempts()
        return {"verdict": verdict, "attempts": attempts,
                "runs": runs, "waiting": True}

    current_prompt = prompt
    while True:
        attempts += 1
        code, transcript = _run(current_prompt)
        classified = _classify_harness_result(
            harness_name, code, runs[-1].get("transcript_path")
        )
        if classified is not None:
            c_verdict = str(classified.get("verdict") or "")
            c_reason = str(classified.get("reason") or "")
            c_summary = str(classified.get("summary") or "") or transcript
            if c_verdict == "WAITING_USER_RESPONSE":
                _decide("main", c_verdict, "harness", c_summary, [c_reason] if c_reason else None)
                return _unfinish_waiting(c_verdict)
            if c_verdict == "INCOMPLETE_OR_FAILED_JOB":
                if not classified.get("retryable", True):
                    _decide("gates", c_verdict, "harness", c_summary, [c_reason] if c_reason else None)
                    return _finish(c_verdict)
                done = _retry("gates", "harness", c_summary,
                              [c_reason] if c_reason else [f"harness exit code {code}"])
                if done is not None:
                    return done
                current_prompt = _exit_prompt(code, c_summary)
                continue
            token, mode = "JOB_DONE", "harness"
        else:
            token, mode = parse_verdict(transcript)
            if token == "WAITING_USER_RESPONSE":
                _decide("main", token, mode, transcript)
                return _unfinish_waiting(token)
            if code != 0:
                done = _retry("gates", mode, transcript,
                              [f"harness exit code {code}: {transcript[-500:]}"])
                if done is not None:
                    return done
                current_prompt = _exit_prompt(code, transcript)
                continue
        if expect_changes and token == "INTENTIONALLY_UNCOMMITTED_CHANGES":
            _decide("dirty-gate", token, mode, transcript)
            return _finish(token)
        if expect_changes:
            try:
                dirty = dirty_gate(worktree, branch)
            except Exception as e:
                dirty = {"dirty": False, "porcelain": "",
                         "error": f"dirty gate error: {e}"}
            if dirty.get("error"):
                done = _retry("dirty-gate", mode, transcript,
                              [f"git error: {dirty['error']}"[-500:]])
                if done is not None:
                    return done
                current_prompt = _dirty_error_prompt(dirty["error"])
                continue
            if dirty.get("dirty"):
                porcelain = str(dirty.get("porcelain", "") or "")
                _decide("dirty-gate", "INCOMPLETE_OR_FAILED_JOB", mode, transcript,
                        [f"uncommitted changes; continuation issued: {porcelain[-500:]}"])
                code, transcript = _run(continue_prompt(porcelain, branch, need_judgment=needs_judgment))
                classified = _classify_harness_result(
                    harness_name, code, runs[-1].get("transcript_path")
                )
                if classified is not None:
                    c_verdict = str(classified.get("verdict") or "")
                    c_reason = str(classified.get("reason") or "")
                    c_summary = str(classified.get("summary") or "") or transcript
                    if c_verdict == "WAITING_USER_RESPONSE":
                        _decide("dirty-gate", c_verdict, "harness", c_summary, [c_reason] if c_reason else None)
                        return _unfinish_waiting(c_verdict)
                    if c_verdict == "INCOMPLETE_OR_FAILED_JOB":
                        if not classified.get("retryable", True):
                            _decide("gates", c_verdict, "harness", c_summary, [c_reason] if c_reason else None)
                            return _finish(c_verdict)
                        done = _retry("gates", "harness", c_summary,
                                      [c_reason] if c_reason else [f"harness exit code {code}"])
                        if done is not None:
                            return done
                        current_prompt = _exit_prompt(code, c_summary)
                        continue
                    token, mode = "JOB_DONE", "harness"
                else:
                    token, mode = parse_verdict(transcript)
                    if token == "WAITING_USER_RESPONSE":
                        _decide("dirty-gate", token, mode, transcript)
                        return _unfinish_waiting(token)
                    if code != 0:
                        done = _retry("gates", mode, transcript,
                                      [f"harness exit code {code}: {transcript[-500:]}"])
                        if done is not None:
                            return done
                        current_prompt = _exit_prompt(code, transcript)
                        continue
                if token == "INTENTIONALLY_UNCOMMITTED_CHANGES":
                    _decide("dirty-gate", token, mode, transcript)
                    return _finish(token)
                try:
                    recheck = dirty_gate(worktree, branch)
                except Exception as e:
                    recheck = {"dirty": True, "porcelain": f"dirty gate error: {e}"}
                if recheck.get("error"):
                    done = _retry("dirty-gate", mode, transcript,
                                  [f"git error: {recheck['error']}"[-500:]])
                    if done is not None:
                        return done
                    current_prompt = _dirty_error_prompt(recheck["error"])
                    continue
                if recheck.get("dirty"):
                    remaining = str(recheck.get("porcelain", "") or "")
                    done = _retry("dirty-gate", mode, transcript,
                                  [f"uncommitted changes remain: {remaining[-500:]}"])
                    if done is not None:
                        return done
                    current_prompt = (
                        f"Continue the unfinished job. Uncommitted changes "
                        f"remain:\n{remaining[-2000:]}\n"
                        f"Commit and push to origin/{branch}"
                        f"{_verdict_tail(inline=True)}")
                    continue
        try:
            import inspect as _inspect
            try:
                _params = _inspect.signature(run_deterministic_gates).parameters
                _takes_harness = "harness_name" in _params
                _takes_offset = len(_params) >= 7
                _takes_branch = len(_params) >= 6
                _takes_path = len(_params) >= 5
            except (TypeError, ValueError):
                _takes_harness = _takes_offset = _takes_branch = _takes_path = True
            if _takes_harness:
                gates = run_deterministic_gates(
                    worktree, code, transcript[-4000:], expect_changes,
                    runs[-1].get("transcript_path"), branch,
                    runs[-1].get("tool_since_line", 0),
                    harness_name=harness_name)
            elif _takes_offset:  # real 7-arg gates: score this attempt only
                gates = run_deterministic_gates(
                    worktree, code, transcript[-4000:], expect_changes,
                    runs[-1].get("transcript_path"), branch,
                    runs[-1].get("tool_since_line", 0))
            elif _takes_branch:
                gates = run_deterministic_gates(
                    worktree, code, transcript[-4000:], expect_changes,
                    runs[-1].get("transcript_path"), branch)
            elif _takes_path:
                gates = run_deterministic_gates(
                    worktree, code, transcript[-4000:], expect_changes,
                    runs[-1].get("transcript_path"))
            else:
                # Test fakes with the legacy 4-arg shape: same result, no scan.
                gates = run_deterministic_gates(worktree, code, transcript[-4000:],
                                                expect_changes)
        except Exception as e:
            gates = {"passed": False, "checks": {},
                     "reasons": [f"deterministic gates crashed: {e}"]}
        if not gates.get("passed", False):
            reasons = [str(r) for r in gates.get("reasons", [])]
            done = _retry("gates", mode, transcript, reasons)
            if done is not None:
                return done
            current_prompt = (
                f"Continue the unfinished job. Deterministic gates failed: "
                f"{'; '.join(reasons)[:2000]}{_verdict_tail()}")
            continue
        if not needs_judgment or run_judge is None:
            if token == "INCOMPLETE_OR_FAILED_JOB":
                done = _retry("gates", mode, transcript,
                              ["harness reported INCOMPLETE_OR_FAILED_JOB"])
                if done is not None:
                    return done
                current_prompt = (
                    "Continue the unfinished job. You previously reported "
                    f"INCOMPLETE_OR_FAILED_JOB.{_verdict_tail()}")
                continue
            _decide("judge-skipped", token or "JOB_DONE", mode, transcript)
            return _finish(token or "JOB_DONE")
        if _judge_may_skip(token, mode, gates, expect_changes, session_type):
            _decide("judge-skipped", token, mode, transcript)
            return _finish(token)
        try:
            checks = gates.get("checks", {}) or {}
            diff_detail = (checks.get("diff", {}) or {}).get("detail", "")
            diff_stat = str(diff_detail or "")
        except Exception:
            diff_stat = ""
        try:
            judge_text = run_judge(judge_prompt(prompt, transcript,
                                                gates, diff_stat))
        except Exception as e:
            judge_text = f"judge crashed: {e}\nINCOMPLETE_OR_FAILED_JOB"
        jtoken, jmode = parse_verdict(judge_text or "")
        _decide("judge", jtoken or "INCOMPLETE_OR_FAILED_JOB", jmode, transcript)
        if jtoken == "JOB_DONE":
            return _finish("JOB_DONE")
        if attempts > max_retries:
            return _finish("MAX_RETRIES_EXCEEDED")
        current_prompt = (f"Continue the unfinished job. The validation judge "
                          f"reported: {(judge_text or '')[-2000:]}\n"
                          f"End your reply with only JOB_DONE as the last line.")
