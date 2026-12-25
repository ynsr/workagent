"""Backend launcher: run the configured AI harness."""

from __future__ import annotations

import abc
import collections
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable

from .errors import HarnessError, HarnessTimeout

_EFFORT_UNSUPPORTED_RE = re.compile(
    r"(?:"
    r"(?:--?(?:effort|thinking)|\b(?:effort|thinking|thought_level)\b|reasoning[\s_-]+effort)"
    r"[^\n]{0,80}"
    r"(?:is\s+not\s+supported|not\s+supported|unsupported|does\s+not\s+support|doesn't\s+support)"
    r"|"
    r"(?:does\s+not\s+support|doesn't\s+support|not\s+supported|unsupported)"
    r"[^\n]{0,80}"
    r"(?:--?(?:effort|thinking)|\b(?:effort|thinking|thought_level)\b|reasoning[\s_-]+effort)"
    r")",
    re.IGNORECASE,
)


def is_effort_unsupported_error(text: str) -> bool:
    """True when harness error text indicates the model does not support --effort/--thinking."""
    return bool(text and _EFFORT_UNSUPPORTED_RE.search(text))


def warn_effort_retry(model: str | None, effort: str,
                      retry_argv: list[str] | None = None) -> None:
    target = f"model {model!r}" if model else "selected model"
    print(f"warning: {target} does not support --effort {effort!r}; "
          "retrying without --effort", file=sys.stderr, flush=True)
    if retry_argv:
        quoted = " ".join(shlex.quote(a) for a in retry_argv)
        print(f"$ {quoted}", file=sys.stderr, flush=True)


def start_stderr_tee(stream, max_lines: int = 64) -> tuple[threading.Thread | None, collections.deque[str]]:
    """Forward *stream* lines to sys.stderr while keeping the last *max_lines*."""
    captured: collections.deque[str] = collections.deque(maxlen=max_lines)
    if stream is None:
        return None, captured

    def _pump() -> None:
        try:
            for raw in stream:
                sys.stderr.write(raw)
                sys.stderr.flush()
                line = raw.rstrip("\r\n")
                if line:
                    captured.append(line)
        except Exception:
            pass
        finally:
            try:
                stream.close()
            except Exception:
                pass

    t = threading.Thread(target=_pump, name="harness-stderr-tee", daemon=True)
    t.start()
    return t, captured

VERDICT_SUFFIX = (
    "\n\nAt the very end of your reply, print exactly one line containing "
    "only one of: JOB_DONE, INCOMPLETE_OR_FAILED_JOB, "
    "INTENTIONALLY_UNCOMMITTED_CHANGES. INTENTIONALLY_UNCOMMITTED_CHANGES "
    "is only valid when uncommitted changes remain that are intentional "
    "and must stay uncommitted; otherwise use JOB_DONE (done) or "
    "INCOMPLETE_OR_FAILED_JOB (not done). "
    "If you are blocked waiting on a human decision, print only "
    "WAITING_USER_RESPONSE instead.")


def check_binary(binary: str) -> None:
    if shutil.which(binary) is None:
        raise HarnessError(f"`{binary}` not found on PATH")


def run_blocking_cmd(argv: list[str], workdir: str, env_file: str | None = None,
                     timeout_s: int | None = None) -> int:
    from . import env as _env
    merged = _env.merged_env(env_file)
    if timeout_s is None:
        return subprocess.run(argv, cwd=workdir, env=merged).returncode
    proc = subprocess.Popen(argv, cwd=workdir, env=merged, start_new_session=True)
    try:
        proc.wait(timeout=timeout_s)
        return proc.returncode
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGTERM)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
        raise HarnessTimeout(f"command timed out: {' '.join(argv)}")


def run_blocking_cmd_tee_stderr(argv: list[str], workdir: str,
                                env_file: str | None = None,
                                timeout_s: int | None = None) -> tuple[int, str]:
    """Run *argv* blocking, streaming stderr to sys.stderr while capturing it."""
    from . import env as _env
    merged = _env.merged_env(env_file)
    proc = subprocess.Popen(
        argv, cwd=workdir, env=merged,
        stderr=subprocess.PIPE, text=True, bufsize=1,
        start_new_session=(timeout_s is not None),
    )
    t, captured = start_stderr_tee(getattr(proc, "stderr", None))
    try:
        if timeout_s is None:
            rc = proc.wait()
        else:
            try:
                rc = proc.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGTERM)
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
                raise HarnessTimeout(f"command timed out: {' '.join(argv)}")
    finally:
        if t is not None:
            t.join(timeout=2.0)
    return rc, "\n".join(captured)


def exec_tty(argv: list[str], workdir: str, env_file: str | None = None) -> int:
    from . import env as _env
    # Hydrate graphical session env before popping WORKAGENT_SERVICE so
    # graphical_session_env() still sees the service marker when only a partial
    # graphical env is present (e.g. WAYLAND_DISPLAY + XDG_RUNTIME_DIR).
    os.environ.update(_env.graphical_session_env(os.environ))
    # Only the serve unit's NO_COLOR is dropped (marker set by service.py);
    # a NO_COLOR from the user's shell or env.sh (applied below) is kept.
    if os.environ.get("WORKAGENT_SERVICE"):
        os.environ.pop("NO_COLOR", None)
        os.environ.pop("WORKAGENT_SERVICE", None)
    os.environ.update(_env.launch_env(env_file))
    cd_worktree(workdir)
    os.execvp(argv[0], argv)
    return 0


class Harness(abc.ABC):
    """Abstract AI harness interface."""
    name: str = ""
    label: str = ""
    binary: str = ""
    supports_acp: bool = False
    supports_model_options: bool = False
    supports_bare_terminal: bool = True
    judge_argv: list[str] = []
    watches_headless: bool = True

    @abc.abstractmethod
    def command_argv(self, prompt: str, no_tty: bool,
                     extra_args: list[str] | None = None,
                     model: str | None = None,
                     effort: str | None = None) -> list[str]: ...

    @abc.abstractmethod
    def launch(self, prompt: str, workdir: str, no_tty: bool,
               extra_args: list[str] | None = None,
               env_file: str | None = None,
               timeout_s: int | None = None,
               session_file: str | None = None,
               on_conversation_id: Callable[[str], None] | None = None,
               model: str | None = None,
               effort: str | None = None) -> int: ...

    @abc.abstractmethod
    def session_file_flag(self, path: str, metadata: dict | None = None) -> list[str]: ...

    @abc.abstractmethod
    def resume_argv(self, session_file: str, metadata: dict | None = None,
                    model: str | None = None,
                    effort: str | None = None) -> list[str]: ...

    @abc.abstractmethod
    def bare_terminal_argv(self, scope_dir: str = "",
                           model: str | None = None,
                           effort: str | None = None) -> list[str]: ...

    @abc.abstractmethod
    def watch_transcript(self, workdir: str, scope_dir: Path | None,
                         before: Path | None, run_id: int | None,
                         db: Path, result: dict | None = None,
                         session_file: str = "", launched_at: float = 0.0,
                         stop_event=None) -> None: ...

    @abc.abstractmethod
    def extract_last_assistant_text(self, transcript_path: str,
                                    max_chars: int | None = 4000) -> str: ...

    @abc.abstractmethod
    def tool_error_rate(self, transcript_path: str,
                        since_line: int = 0) -> tuple[int, int] | None: ...

    def discover_options(self, env_file: str | None = None):
        """ACP-discovered model/effort selection (empty for non-ACP)."""
        from .acp_harness import HarnessOptions as _Options
        return _Options()

    def fallback_options(self):
        """Predefined fallback model/effort selection when ACP discovery fails."""
        from .acp_harness import HarnessOptions as _Options
        return _Options()

    def model_effort_cli_args(self, model: str | None,
                              effort: str | None) -> list[str]:
        """Non-ACP CLI flags for --model/--effort (default: none)."""
        return []

    def need_judgment(self) -> bool:
        """Whether headless validation should run the LLM judgment step."""
        return True

    def classify_headless_result(
        self,
        exit_code: int,
        transcript_path: str | None,
        stderr_tail: str = "",
    ) -> dict | None:
        """Optional harness-specific verdict/retry classification."""
        return None

    def max_headless_retries(self) -> int | None:
        """Optional per-harness retry cap override (None = use global default)."""
        return None


HARNESSES: dict[str, Harness] = {}


def _load_harnesses() -> None:
    try:
        from .acp_harness import OmpAcpHarness as _Omp
        if _Omp.name not in HARNESSES:
            HARNESSES[_Omp.name] = _Omp()
    except ImportError:
        # Partial init during the acp_harness import cycle: that module
        # self-registers at its bottom once its classes are defined.
        pass
    try:
        from .agy_harness import AgyAcpHarness as _Agy
        if _Agy.name not in HARNESSES:
            HARNESSES[_Agy.name] = _Agy()
    except ImportError:
        pass
    try:
        from .gmd_harness import GmdHarness as _Gmd
        if _Gmd.name not in HARNESSES:
            HARNESSES[_Gmd.name] = _Gmd()
    except ImportError:
        pass


_load_harnesses()


def get_harness(name: str | None = None) -> Harness:
    from . import store as _store
    _load_harnesses()
    key = name or _store.default_harness()
    if key in HARNESSES:
        return HARNESSES[key]
    raise HarnessError(
        f"unknown harness {(name or key)!r} (supported: {', '.join(sorted(HARNESSES))})",
        exit_code=2)


NO_MODEL = "no-model"
NO_EFFORT = "no-effort"


def resolve_model_effort(harness: str | None = None,
                         model: str | None = None,
                         effort: str | None = None) -> tuple[str | None, str | None]:
    """Fall back to configured default_model/default_effort when targeting default_harness.

    Sentinel values ``no-model`` / ``no-effort`` explicitly suppress ``--model`` /
    ``--effort`` even when defaults are configured.
    """
    from . import store as _store
    def_h = _store.default_harness()
    eff_h = harness or def_h
    model_none = (model or "").strip().lower() == NO_MODEL
    effort_none = (effort or "").strip().lower() == NO_EFFORT
    if model_none:
        model = None
    elif eff_h == def_h and not model:
        cfg_model = _store.default_model() or None
        model = None if (cfg_model or "").strip().lower() == NO_MODEL else cfg_model
    if effort_none:
        effort = None
    elif eff_h == def_h and not effort:
        cfg_effort = _store.default_effort() or None
        effort = None if (cfg_effort or "").strip().lower() == NO_EFFORT else cfg_effort
    return model, effort


def command_argv(harness: str | None = None, prompt: str = "", no_tty: bool = False,
                 extra_args: list[str] | None = None,
                 model: str | None = None, effort: str | None = None) -> list[str]:
    """Full harness argv — shared by launch() and the preview (no --launch)."""
    model, effort = resolve_model_effort(harness, model, effort)
    return get_harness(harness).command_argv(prompt, no_tty, extra_args,
                                             model=model, effort=effort)


def cd_worktree(workdir: str) -> None:
    """chdir into the worktree in-place.

    TTY mode replaces this process (os.execvp), so the harness inherits the
    cwd only if we change it here — a child-style cwd= argument is impossible.
    """
    try:
        os.chdir(workdir)
    except OSError as e:
        raise HarnessError(f"cannot cd into {workdir}: {e}") from e


def launch(harness: str | None = None, prompt: str = "", workdir: str = "", no_tty: bool = False,
           extra_args: list[str] | None = None, model: str | None = None,
           effort: str | None = None,
           env_file: str | None = None,
           watch: dict | None = None,
           timeout_s: int | None = None,
           session_file: str | None = None,
           on_conversation_id: Callable[[str], None] | None = None,
           resolved: bool = False) -> int:
    """Exec the harness in the worktree. Returns its exit code.

    TTY mode: chdirs into the worktree and replaces this process (os.execvp)
    so the user gets a real interactive session rooted in the worktree
    (env already sourced by the caller into the shell command). With
    *watch* ({"run_id": ..., "scope_dir": ..., "before": ...}), exec goes
    through the `watch-and-exec` shim instead: it records the minted
    transcript ASAP, then execs the harness — same UX, signals forwarded
    by exec semantics.
    Non-TTY (--no-tty): runs harness in headless mode as a child and waits, with
    the env file parsed into the child environment.
    The full argv is echoed to stderr first so run logs capture it.
    """
    if not resolved:
        model, effort = resolve_model_effort(harness, model, effort)
    argv = get_harness(harness).command_argv(prompt, no_tty, extra_args,
                                                model=model, effort=effort)
    print(f"$ {shlex.join(argv)}", file=sys.stderr, flush=True)
    if watch and not no_tty:
        h_name = get_harness(harness).name
        shim = [sys.executable, "-m", "workagent", "watch-and-exec",
                "--run-id", str(watch["run_id"]),
                "--harness", h_name,
                "--workdir", workdir,
                "--session-file", str(session_file or watch.get("session_file") or ""),
                "--scope-dir", str(watch.get("scope_dir") or ""),
                "--before", str(watch.get("before") or ""),
                "--", *argv]
        # Shim exec replaces this process: apply the overlay first so the
        # harness inherits it (mirrors Harness.launch TTY path).
        return exec_tty(shim, workdir, env_file=env_file)
    return get_harness(harness).launch(prompt, workdir, no_tty, extra_args,
                                       env_file=env_file, timeout_s=timeout_s,
                                       session_file=session_file,
                                       on_conversation_id=on_conversation_id,
                                       model=model, effort=effort)



def _worktree_branch_lines(worktree: str, branch: str) -> str:
    """Compact worktree/branch input fields for harness prompts."""
    lines: list[str] = []
    if worktree:
        lines.append(f"Worktree: {worktree}")
    if branch:
        lines.append(f"Branch: {branch}")
    return "\n".join(lines)


def prompt_for_issue(title: str, body: str, issue_ref: str,
                     worktree: str = "", branch: str = "",
                     related_paths: list[tuple[str, str]] | None = None,
                     plan_mode: bool = False, *,
                     harness: str | None = None,
                     pr_url: str = "",
                     pr_title: str = "") -> str:
    from . import prompts as _prompts

    skill = _prompts.skill_ref("workagent-start", harness)
    pr_skill = _prompts.skill_ref("opening-pull-requests", harness)
    parts: list[str] = [f"Use {skill} skill for {issue_ref}."]
    if plan_mode:
        parts.append("Plan mode: true")
    wb = _worktree_branch_lines(worktree, branch)
    if wb:
        parts.append(wb)
    if related_paths:
        lines = "\n".join(f"- {name}: {path}" for name, path in related_paths)
        parts.append(f"Related repo worktrees:\n{lines}")
    if (body or "").strip():
        parts.append(body.strip())
    parts.append(f"When opening or updating a PR/MR, use the {pr_skill} skill.")
    prompt = "\n\n".join(parts)

    is_pr_ref = bool(pr_url) and issue_ref == pr_url
    return _prompts.prepend_context_header(
        prompt,
        issue_ref="" if is_pr_ref else issue_ref,
        issue_title="" if is_pr_ref else title,
        pr_url=pr_url,
        pr_title=pr_title or (title if is_pr_ref else ""),
    )


def prompt_for_review(pr_url: str, worktree: str = "", branch: str = "", *,
                      harness: str | None = None,
                      auto_fix: bool = False,
                      prodtest_plan_changed: bool = False,
                      then_fix_comments: bool = False,
                      prodtest_warning: str = "",
                      issue_ref: str = "",
                      issue_title: str = "",
                      pr_title: str = "") -> str:
    from . import prompts as _prompts

    skill = _prompts.skill_ref("workagent-review", harness)
    reviewing_prs_unattended_skill = _prompts.skill_ref("reviewing-prs-unattended", harness)
    parts: list[str] = [f"Use {skill} and {reviewing_prs_unattended_skill} skills on {pr_url} to review the PR/MR."]
    wb = _worktree_branch_lines(worktree, branch)
    if wb:
        parts.append(wb)
    opts: list[str] = []
    if auto_fix:
        opts.append("Auto-fix: true")
    if prodtest_plan_changed:
        opts.append("Prodtest plan changed: true")
    if opts:
        parts.append("\n".join(opts))
    prompt = "\n\n".join(parts)
    if then_fix_comments:
        fix_skill = _prompts.skill_ref("workagent-fix-comments", harness)
        receiving_code_review_skill = _prompts.skill_ref("receiving-code-review", harness)
        fix_parts: list[str] = [f"Use {fix_skill} and {receiving_code_review_skill} skills on {pr_url} to fix the PR comments and review findings."]
        if (prodtest_warning or "").strip():
            fix_parts.append(prodtest_warning.strip())
        fix_body = "\n\n".join(fix_parts)
        prompt = f"{prompt}\n\nAfter review is done:\n\n{fix_body}"
    return _prompts.prepend_context_header(
        prompt,
        issue_ref=issue_ref,
        issue_title=issue_title,
        pr_url=pr_url,
        pr_title=pr_title,
    )


def prompt_for_fix_comments(pr_url: str, worktree: str = "", branch: str = "", *,
                            harness: str | None = None,
                            prodtest_warning: str = "",
                            issue_ref: str = "",
                            issue_title: str = "",
                            pr_title: str = "") -> str:
    """Apply/fix open PR/MR review findings (issue #32)."""
    from . import prompts as _prompts

    skill = _prompts.skill_ref("workagent-fix-comments", harness)
    receiving_code_review_skill = _prompts.skill_ref("receiving-code-review", harness)
    parts: list[str] = [f"Use {skill} and {receiving_code_review_skill} skills on {pr_url} to fix the PR comments and review findings."]
    wb = _worktree_branch_lines(worktree, branch)
    if wb:
        parts.append(wb)
    if (prodtest_warning or "").strip():
        parts.append(prodtest_warning.strip())
    prompt = "\n\n".join(parts)
    return _prompts.prepend_context_header(
        prompt,
        issue_ref=issue_ref,
        issue_title=issue_title,
        pr_url=pr_url,
        pr_title=pr_title,
    )
