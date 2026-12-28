"""Gemini Web harness backed by the `gmd` / `gemdelegate` CLI."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable

from .backend import HARNESSES, NO_EFFORT, NO_MODEL, Harness, check_binary, exec_tty, start_stderr_tee
from .errors import HarnessError, HarnessTimeout
from .gmd_helpers import (
    CURATED_GMD_MODELS,
    DEFAULT_GMD_RETRIES,
    DEFAULT_GMD_TIMEOUT_S,
    LARGE_PROMPT_BYTES,
    VALID_GMD_THINKING_LEVELS,
    cancel_task_best_effort as _cancel_task_best_effort,
    explicit_gmd_timeout_s as _explicit_gmd_timeout_s,
    find_gmd_session_for_workdir as _find_gmd_session_for_workdir,
    format_done_text as _format_done_text,
    gmd_mode as _gmd_mode,
    gmd_profile as _gmd_profile,
    gmd_retries as _gmd_retries,
    gmd_timeout_s as _gmd_timeout_s,
    has_flag as _has_flag,
    is_http_url as _is_http_url,
    kill_process_group as _kill_process_group,
    parse_stderr_error as _parse_stderr_error,
    read_last_gmd_events as _read_last_gmd_events,
    resolve_chat_url,
    resolve_unfinished_task_id,
    snapshot_gmd_sessions as _snapshot_gmd_sessions,
    write_gmd_session_event as _write_gmd_session_event,
)


def resolve_gmd_binary() -> str:
    """Prefer `gmd` on PATH, fall back to `gemdelegate`, else `"gmd"`."""
    if shutil.which("gmd") is not None:
        return "gmd"
    if shutil.which("gemdelegate") is not None:
        return "gemdelegate"
    return "gmd"

class _SigTerm(BaseException):
    """Internal signal sentinel raised by the scoped SIGTERM handler in launch()."""


_NON_RETRYABLE_EXITS = {
    2: "gmd usage/config error",
    3: "gmd network/proxy/MCP/profile error",
    6: "gmd rate-limited (profile halted)",
    8: "gmd acceptance check failed",
    13: "gmd gate mismatch",
}


class GmdHarness(Harness):
    """Gemini Web (`gmd` / `gemdelegate`) single-shot MCP delegation harness."""

    name: str = "gmd"
    label: str = "Gemini Web"
    binary: str = "gmd"
    supports_acp: bool = False
    supports_model_options: bool = True
    supports_bare_terminal: bool = False
    judge_argv: list[str] = ["--no-prefix"]
    watches_headless: bool = False

    def need_judgment(self) -> bool:
        return False

    def is_available(self) -> bool:
        return shutil.which("gmd") is not None or shutil.which("gemdelegate") is not None

    def max_headless_retries(self) -> int | None:
        return _gmd_retries()

    def model_effort_cli_args(self, model: str | None,
                              effort: str | None,
                              *,
                              ui_mode: str = "task") -> list[str]:
        args: list[str] = []
        m = (model or "").strip()
        if m and m.lower() != NO_MODEL:
            args.extend(["--model", m])
        e = (effort or "").strip()
        if e and e.lower() != NO_EFFORT:
            if ui_mode == "chat" and e.lower() in VALID_GMD_THINKING_LEVELS:
                args.extend(["--thinking-level", e.lower()])
            else:
                print(
                    f"warning: Gemini Web (gmd) does not support --effort {e!r}; ignoring",
                    file=sys.stderr,
                    flush=True,
                )
        return args

    def command_argv(self, prompt: str, no_tty: bool,
                     extra_args: list[str] | None = None,
                     model: str | None = None,
                     effort: str | None = None) -> list[str]:
        binary = resolve_gmd_binary()
        dedup_extras: list[str] = []
        seen_continue = False
        seen_chat_url = False
        seen_resume_task_id = False
        raw_extras = list(extra_args or [])
        i = 0
        while i < len(raw_extras):
            arg = raw_extras[i]
            if arg == "--continue":
                if seen_continue:
                    i += 1
                    continue
                seen_continue = True
                dedup_extras.append(arg)
                i += 1
                continue
            if arg == "--chat-url":
                if seen_chat_url:
                    i += 2 if i + 1 < len(raw_extras) else 1
                    continue
                seen_chat_url = True
                dedup_extras.append(arg)
                if i + 1 < len(raw_extras):
                    dedup_extras.append(raw_extras[i + 1])
                    i += 2
                else:
                    i += 1
                continue
            if arg.startswith("--chat-url="):
                if seen_chat_url:
                    i += 1
                    continue
                seen_chat_url = True
                dedup_extras.append(arg)
                i += 1
                continue
            if arg == "--resume-task-id":
                if seen_resume_task_id:
                    i += 2 if i + 1 < len(raw_extras) else 1
                    continue
                seen_resume_task_id = True
                dedup_extras.append(arg)
                if i + 1 < len(raw_extras):
                    dedup_extras.append(raw_extras[i + 1])
                    i += 2
                else:
                    i += 1
                continue
            if arg.startswith("--resume-task-id="):
                if seen_resume_task_id:
                    i += 1
                    continue
                seen_resume_task_id = True
                dedup_extras.append(arg)
                i += 1
                continue
            dedup_extras.append(arg)
            i += 1
        extras = dedup_extras
        argv = [binary, "ask"]
        if no_tty:
            argv.extend(["--stream", "--json"])
            if not _has_flag(extras, "--strict-outcome"):
                argv.append("--strict-outcome")
            if not _has_flag(extras, "--headless") and not _has_flag(extras, "--headed"):
                argv.append("--headless")
        explicit_timeout = _explicit_gmd_timeout_s()
        if explicit_timeout is not None and not _has_flag(extras, "--timeout"):
            argv.extend(["--timeout", str(explicit_timeout)])
        profile = _gmd_profile()
        if profile and not _has_flag(extras, "--profile"):
            argv.extend(["--profile", profile])
        effective_mode = "task"
        if _has_flag(extras, "--mode"):
            for i, a in enumerate(extras):
                if a == "--mode" and i + 1 < len(extras):
                    effective_mode = extras[i + 1].strip().lower()
                if a.startswith("--mode="):
                    effective_mode = a.split("=", 1)[1].strip().lower()
        else:
            env_mode = _gmd_mode()
            if env_mode:
                effective_mode = env_mode
                argv.extend(["--mode", env_mode])
        me_args = self.model_effort_cli_args(model, effort, ui_mode=effective_mode)
        if _has_flag(extras, "--thinking-level") and "--thinking-level" in me_args:
            idx = me_args.index("--thinking-level")
            me_args = me_args[:idx] + me_args[idx + 2:]
        argv.extend(me_args)
        argv.extend(extras)
        if not _has_flag(extras, "--file"):
            argv.append(prompt)
        return argv

    def launch(self, prompt: str, workdir: str, no_tty: bool,
               extra_args: list[str] | None = None,
               env_file: str | None = None,
               timeout_s: int | None = None,
               session_file: str | None = None,
               on_conversation_id: Callable[[str], None] | None = None,
               model: str | None = None,
               effort: str | None = None) -> int:
        from . import env as _env

        binary = resolve_gmd_binary()
        check_binary(binary)
        extras = list(extra_args or [])
        if workdir and not _has_flag(extras, "--repo") and not _has_flag(extras, "--no-prefix"):
            extras = ["--repo", workdir, *extras]
        if session_file and not _has_flag(extras, "--events-file"):
            from .action_stream import actions_file_for_session
            ef = actions_file_for_session(session_file)
            if ef:
                extras = [*extras, "--events-file", ef]

        if not no_tty:
            argv = self.command_argv(prompt, no_tty=False, extra_args=extras, model=model, effort=effort)
            return exec_tty(argv, workdir, env_file=env_file)

        tmp_prompt_path: str | None = None
        try:
            if not _has_flag(extras, "--file") and len(prompt.encode("utf-8")) > LARGE_PROMPT_BYTES:
                with tempfile.NamedTemporaryFile(
                    mode="w",
                    encoding="utf-8",
                    prefix="workagent-gmd-",
                    suffix=".md",
                    delete=False,
                ) as tf:
                    tf.write(prompt)
                    tmp_prompt_path = tf.name
                extras = [*extras, "--file", tmp_prompt_path]

            argv = self.command_argv(prompt, no_tty=True, extra_args=extras, model=model, effort=effort)
            merged = _env.merged_env(env_file)
            eff_timeout = timeout_s if timeout_s is not None else (_gmd_timeout_s() + 60)

            proc = subprocess.Popen(
                argv,
                cwd=workdir or None,
                env=merged,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                start_new_session=True,
            )
            stderr_thread, stderr_lines = start_stderr_tee(getattr(proc, "stderr", None), max_lines=64)

            sf_handle = None
            if session_file:
                sf_path = Path(session_file)
                sf_path.parent.mkdir(parents=True, exist_ok=True)
                sf_handle = sf_path.open("a", encoding="utf-8")

            task_id = ""
            last_session_url = ""
            deadline = time.monotonic() + eff_timeout if eff_timeout is not None else None
            timed_out = threading.Event()
            timer: threading.Timer | None = None
            last_timer_reset = 0.0

            def _reset_watchdog(*, force: bool = False) -> None:
                nonlocal timer, deadline, last_timer_reset
                if eff_timeout is None or eff_timeout <= 0 or timed_out.is_set():
                    return
                now = time.monotonic()
                deadline = now + eff_timeout
                min_interval = min(5.0, eff_timeout / 4.0)
                if not force and last_timer_reset > 0.0 and (now - last_timer_reset) < min_interval:
                    return
                if timer is not None:
                    timer.cancel()
                last_timer_reset = now

                def _on_timeout() -> None:
                    if time.monotonic() < deadline:
                        return
                    timed_out.set()
                    _kill_process_group(proc)

                timer = threading.Timer(eff_timeout, _on_timeout)
                timer.daemon = True
                timer.start()

            def _emit_chat_url(raw_url: object) -> str:
                nonlocal last_session_url
                url = str(raw_url or "").strip()
                if _is_http_url(url) and url != last_session_url:
                    last_session_url = url
                    print(f"[gmd] chat_url={url}", file=sys.stderr, flush=True)
                    if on_conversation_id is not None:
                        try:
                            on_conversation_id(url)
                        except Exception:
                            pass
                return url

            try:
                _reset_watchdog(force=True)

                prev_sigterm = None
                sigterm_installed = False
                if hasattr(signal, "SIGTERM") and threading.current_thread() is threading.main_thread():
                    def _on_sigterm(_signum, _frame) -> None:
                        raise _SigTerm()

                    prev_sigterm = signal.signal(signal.SIGTERM, _on_sigterm)
                    sigterm_installed = True

                try:
                    stdout = getattr(proc, "stdout", None)
                    if stdout is not None:
                        for raw_line in stdout:
                            if sf_handle is not None:
                                sf_handle.write(raw_line)
                                sf_handle.flush()
                            line = raw_line.strip()
                            if line:
                                try:
                                    ev = json.loads(line)
                                except (ValueError, TypeError):
                                    ev = None
                                if isinstance(ev, dict):
                                    ev_type = ev.get("type")
                                    if ev.get("chat_url"):
                                        _emit_chat_url(ev.get("chat_url"))
                                    if ev_type == "start":
                                        tid = ev.get("task_id")
                                        if isinstance(tid, str) and tid.strip():
                                            task_id = tid.strip()
                                        prof = ev.get("profile") or ""
                                        mod = ev.get("model") or ""
                                        print(f"[gmd] profile={prof} model={mod}", file=sys.stderr, flush=True)
                                    elif ev_type == "task":
                                        tid = ev.get("task_id")
                                        if isinstance(tid, str) and tid.strip():
                                            task_id = tid.strip()
                                    elif ev_type == "session":
                                        _reset_watchdog()
                                    elif ev_type == "delta":
                                        _reset_watchdog()
                                        chunk = ev.get("text")
                                        if isinstance(chunk, str) and chunk:
                                            sys.stderr.write(chunk)
                                            sys.stderr.flush()
                                    elif ev_type == "progress":
                                        _reset_watchdog(force=True)
                                        pct = ev.get("progress_percent")
                                        summ = str(ev.get("status_summary") or "").strip()
                                        eta = ev.get("estimated_remaining_seconds")
                                        pct_part = f"{pct}%" if isinstance(pct, (int, float)) and not isinstance(pct, bool) else "n/a"
                                        eta_part = f" eta={eta}s" if isinstance(eta, (int, float)) and not isinstance(eta, bool) else ""
                                        print(
                                            f"\n[gmd] progress={pct_part}{eta_part}: {summ}",
                                            file=sys.stderr,
                                            flush=True,
                                        )
                                    elif ev_type == "done":
                                        chat_url = str(ev.get("chat_url") or "").strip()
                                        st = ev.get("status") or ""
                                        out = ev.get("outcome") or ""
                                        print(
                                            f"\n[gmd] status={st} outcome={out} chat_url={chat_url}",
                                            file=sys.stderr,
                                            flush=True,
                                        )
                            if timed_out.is_set() or (deadline is not None and time.monotonic() > deadline):
                                raise subprocess.TimeoutExpired(argv, eff_timeout)

                    if timed_out.is_set():
                        raise subprocess.TimeoutExpired(argv, eff_timeout)
                    remaining = max(0.1, deadline - time.monotonic()) if deadline is not None else None
                    rc = proc.wait(timeout=remaining)
                except subprocess.TimeoutExpired:
                    _kill_process_group(proc)
                    _cancel_task_best_effort(binary, task_id, merged)
                    raise HarnessTimeout(f"command timed out: {' '.join(argv)}")
                except KeyboardInterrupt:
                    _kill_process_group(proc)
                    _cancel_task_best_effort(binary, task_id, merged)
                    raise
                except _SigTerm:
                    _kill_process_group(proc)
                    _cancel_task_best_effort(binary, task_id, merged)
                    raise SystemExit(143)
                finally:
                    if sigterm_installed and prev_sigterm is not None:
                        signal.signal(signal.SIGTERM, prev_sigterm)
                    if timer is not None:
                        timer.cancel()
                    if stderr_thread is not None:
                        stderr_thread.join(timeout=2.0)

                stderr_tail = "\n".join(stderr_lines)
                if rc != 0 and sf_handle is not None:
                    sf_handle.write(json.dumps({
                        "type": "gmd_error",
                        "exit_code": rc,
                        "stderr": stderr_tail,
                    }) + "\n")
                    sf_handle.flush()
                return rc
            finally:
                if sf_handle is not None:
                    sf_handle.close()
        finally:
            if tmp_prompt_path:
                try:
                    os.unlink(tmp_prompt_path)
                except OSError:
                    pass

    def session_file_flag(self, path: str, metadata: dict | None = None) -> list[str]:
        chat_url = resolve_chat_url(path, metadata)
        if not chat_url:
            return []
        flags = ["--chat-url", chat_url, "--continue"]
        unfinished_tid = resolve_unfinished_task_id(path)
        if unfinished_tid:
            flags.extend(["--resume-task-id", unfinished_tid])
        return flags

    def resume_argv(self, session_file: str, metadata: dict | None = None,
                    model: str | None = None,
                    effort: str | None = None) -> list[str]:
        binary = resolve_gmd_binary()
        model_args = self.model_effort_cli_args(model, None)
        chat_url = resolve_chat_url(session_file, metadata)
        if chat_url:
            return [binary, "ask", "--chat-url", chat_url, "--continue", *model_args]
        return [binary, "ask", "--continue", *model_args]

    def bare_terminal_argv(self, scope_dir: str = "",
                           model: str | None = None,
                           effort: str | None = None) -> list[str]:
        raise HarnessError(
            "Gemini Web (gmd) is non-interactive and does not support bare terminal launch.",
            exit_code=2,
        )

    def watch_transcript(self, workdir: str, scope_dir: Path | None,
                         before: Path | None, run_id: int | None,
                         db: Path, result: dict | None = None,
                         session_file: str = "", launched_at: float = 0.0,
                         stop_event=None) -> None:
        from . import store_sqlite as _sq

        since = launched_at or time.time()
        snap = _snapshot_gmd_sessions()
        target_path = session_file or (
            str(scope_dir / f"{_sq.gen_session_id()}.jsonl")
            if scope_dir is not None
            else str(_sq.session_file_path(_sq.gen_session_id(), self.name))
        )
        last_chat_url = ""

        def _persist_if_found() -> bool:
            nonlocal last_chat_url
            info = _find_gmd_session_for_workdir(workdir, since, snapshot=snap)
            if not info:
                return False
            chat_url = str(info.get("chat_url") or "").strip()
            if not chat_url or chat_url == last_chat_url:
                return False
            wrote = _write_gmd_session_event(target_path, info)
            meta_update = {"chat_url": chat_url, "conversation_id": chat_url}
            if result is not None:
                if wrote:
                    result["session_file"] = target_path
                result.setdefault("session_metadata", {}).update(meta_update)
            db_ok = True
            if run_id and db and db.exists():
                try:
                    _sq.set_run_metadata(db, run_id, meta_update)
                    if wrote:
                        _sq.set_run_file_path(db, run_id, target_path)
                    # Backfill parent web-run wrapper (non-flow) when it has no
                    # chat_url/file_path yet so both parent and child show buttons.
                    row = _sq.get_run(db, run_id, include_deleted_worktrees=True)
                    parent_id = row.get("parent_run_id") if isinstance(row, dict) else None
                    if parent_id:
                        prow = _sq.get_run(db, int(parent_id), include_deleted_worktrees=True)
                        pmeta = (prow or {}).get("metadata") if isinstance(prow, dict) else None
                        if (
                            isinstance(prow, dict)
                            and str(prow.get("command") or "") != "flow"
                            and isinstance(pmeta, dict)
                            and pmeta.get("origin") == "web-run"
                        ):
                            if not pmeta.get("chat_url"):
                                _sq.set_run_metadata(db, int(parent_id), meta_update)
                            if wrote and not str(prow.get("file_path") or ""):
                                _sq.set_run_file_path(db, int(parent_id), target_path)
                except Exception:
                    db_ok = False
            if wrote and db_ok:
                last_chat_url = chat_url
                return True
            return False

        while stop_event is None or not stop_event.is_set():
            found = _persist_if_found()
            if found and stop_event is None:
                return
            if stop_event is not None:
                if stop_event.wait(1.0):
                    break
            else:
                time.sleep(1.0)
        _persist_if_found()

    def extract_last_assistant_text(self, transcript_path: str,
                                    max_chars: int | None = 4000) -> str:
        if not transcript_path:
            return ""
        try:
            lines = Path(transcript_path).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return ""
        last_done: dict | None = None
        deltas: list[str] = []
        for raw in lines:
            raw = raw.strip()
            if not raw:
                continue
            try:
                data = json.loads(raw)
            except (ValueError, TypeError):
                continue
            if not isinstance(data, dict):
                continue
            t = data.get("type")
            if t == "start":
                deltas.clear()
            elif t == "delta":
                chunk = data.get("text")
                if isinstance(chunk, str) and chunk:
                    deltas.append(chunk)
            elif t == "done":
                last_done = data
                deltas.clear()
        text = _format_done_text(last_done) if last_done is not None else "".join(deltas).strip()
        if max_chars is not None and len(text) > max_chars:
            text = text[:max_chars].rstrip() + "\n…(truncated)"
        return text

    def tool_error_rate(self, transcript_path: str,
                        since_line: int = 0) -> tuple[int, int] | None:
        return None

    def classify_headless_result(
        self,
        exit_code: int,
        transcript_path: str | None,
        stderr_tail: str = "",
    ) -> dict | None:
        last_done, last_err = _read_last_gmd_events(transcript_path)
        effective_stderr = stderr_tail or (str(last_err.get("stderr") or "") if last_err else "")
        err_obj = _parse_stderr_error(effective_stderr)

        def _err_reason(default: str) -> str:
            if not err_obj:
                return default
            parts = [
                str(err_obj.get("code") or "").strip(),
                str(err_obj.get("message") or "").strip(),
                str(err_obj.get("hint") or "").strip(),
            ]
            joined = " — ".join(p for p in parts if p)
            return joined or default

        if exit_code == 0:
            outcome = str((last_done or {}).get("outcome") or "").strip().lower()
            summary = _format_done_text(last_done) if last_done else ""
            if outcome == "blocked":
                return {
                    "verdict": "WAITING_USER_RESPONSE",
                    "retryable": False,
                    "reason": "gmd reported outcome=blocked",
                    "summary": summary,
                }
            if outcome == "failed":
                return {
                    "verdict": "INCOMPLETE_OR_FAILED_JOB",
                    "retryable": False,
                    "reason": "gmd reported outcome=failed",
                    "summary": summary,
                }
            return {
                "verdict": "JOB_DONE",
                "retryable": False,
                "reason": f"gmd completed (outcome={outcome or 'none'})",
                "summary": summary,
            }

        if exit_code == 5:
            reason = _err_reason("gmd requires human intervention (NEEDS_HUMAN)")
            return {
                "verdict": "WAITING_USER_RESPONSE",
                "retryable": False,
                "reason": reason,
                "summary": reason,
            }

        if exit_code == 7:
            summary = _format_done_text(last_done) if last_done else _err_reason("gmd completed_unreported")
            return {
                "verdict": "WAITING_USER_RESPONSE",
                "retryable": False,
                "reason": "gmd exited 7 (completed_unreported)",
                "summary": summary,
            }

        if exit_code == 9:
            summary = _format_done_text(last_done) if last_done else _err_reason("gmd reported outcome=blocked")
            return {
                "verdict": "WAITING_USER_RESPONSE",
                "retryable": False,
                "reason": "gmd exited 9 (outcome=blocked)",
                "summary": summary,
            }

        if exit_code == 10:
            summary = _format_done_text(last_done) if last_done else _err_reason("gmd reported outcome=failed")
            return {
                "verdict": "INCOMPLETE_OR_FAILED_JOB",
                "retryable": False,
                "reason": "gmd exited 10 (outcome=failed)",
                "summary": summary,
            }

        if exit_code in _NON_RETRYABLE_EXITS:
            reason = _err_reason(_NON_RETRYABLE_EXITS[exit_code])
            return {
                "verdict": "INCOMPLETE_OR_FAILED_JOB",
                "retryable": False,
                "reason": reason,
                "summary": reason,
            }

        reason = _err_reason(f"gmd transient exit code {exit_code}")
        return {
            "verdict": "INCOMPLETE_OR_FAILED_JOB",
            "retryable": True,
            "reason": reason,
            "summary": reason,
        }

    def fallback_options(self):
        from .acp_harness import HarnessOptions as _Options
        models = [{"id": m, "name": m} for m in CURATED_GMD_MODELS]
        return _Options(
            models=models,
            efforts=[],
            current_model=CURATED_GMD_MODELS[0],
            current_effort="",
            model_efforts={m: [] for m in CURATED_GMD_MODELS},
        )

    def _discover_options_from_profiles(
        self,
        binary: str,
        merged_env: dict[str, str],
        probe_timeout: float,
    ):
        from .acp_harness import HarnessOptions as _Options

        try:
            proc = subprocess.run(
                [binary, "profile", "list", "--json"],
                env=merged_env,
                capture_output=True,
                text=True,
                timeout=probe_timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise HarnessError(
                f"`{binary} profile list --json` timed out after {probe_timeout:g}s"
            ) from exc
        if proc.returncode != 0:
            raise HarnessError(f"`{binary} profile list --json` failed (exit {proc.returncode})")
        try:
            payload = json.loads(proc.stdout or "[]")
        except (ValueError, TypeError) as exc:
            raise HarnessError(f"invalid JSON from `{binary} profile list --json`: {exc}")
        profiles = payload if isinstance(payload, list) else (
            payload.get("profiles", []) if isinstance(payload, dict) else []
        )

        seen: list[str] = []

        def _add_model(raw: str) -> None:
            for part in raw.replace("|", ",").split(","):
                m = part.strip()
                if m and m not in seen:
                    seen.append(m)

        target_profile = _gmd_profile()
        current_model = ""
        default_profile_model = ""
        first_enabled_model = ""
        for prof in profiles:
            if not isinstance(prof, dict):
                continue
            dm = str(prof.get("default_model") or "").strip()
            if dm:
                _add_model(dm)
                first_token = dm.replace("|", ",").split(",")[0].strip()
                if target_profile and str(prof.get("name") or "").strip() == target_profile:
                    current_model = first_token
                elif not default_profile_model and prof.get("default") is True:
                    default_profile_model = first_token
                elif not first_enabled_model and prof.get("enabled", True):
                    first_enabled_model = first_token

        for curated in CURATED_GMD_MODELS:
            _add_model(curated)

        if not current_model:
            current_model = default_profile_model or first_enabled_model or CURATED_GMD_MODELS[0]

        models = [{"id": m, "name": m} for m in seen]
        return _Options(
            models=models,
            efforts=[],
            current_model=current_model,
            current_effort="",
            model_efforts={m: [] for m in seen},
        )

    def discover_options(self, env_file: str | None = None):
        from . import env as _env
        from . import store as _store
        from .acp_harness import HarnessOptions as _Options

        binary = resolve_gmd_binary()
        check_binary(binary)
        probe_timeout = float(_store.harness_options_probe_timeout_s())
        merged_env = _env.merged_env(env_file)
        target_profile = _gmd_profile()
        cmd = [binary, "models", "--json"]
        if target_profile:
            cmd.extend(["--profile", target_profile])
        try:
            proc = subprocess.run(
                cmd,
                env=merged_env,
                capture_output=True,
                text=True,
                timeout=probe_timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise HarnessError(
                f"`{' '.join(cmd)}` timed out after {probe_timeout:g}s"
            ) from exc
        if proc.returncode == 2:
            return self._discover_options_from_profiles(binary, merged_env, probe_timeout)
        if proc.returncode != 0:
            raise HarnessError(f"`{' '.join(cmd)}` failed (exit {proc.returncode})")
        try:
            payload = json.loads(proc.stdout or "{}")
        except (ValueError, TypeError) as exc:
            raise HarnessError(f"invalid JSON from `{' '.join(cmd)}`: {exc}")

        raw_models = payload.get("models", []) if isinstance(payload, dict) else []
        models: list[dict[str, str]] = []
        seen_ids: set[str] = set()
        default_from_entry = ""
        for entry in raw_models:
            if not isinstance(entry, dict):
                continue
            mid = str(entry.get("id") or entry.get("name") or "").strip()
            if not mid or mid in seen_ids:
                continue
            seen_ids.add(mid)
            name = str(entry.get("name") or mid).strip() or mid
            models.append({"id": mid, "name": name})
            if not default_from_entry and entry.get("default") is True:
                default_from_entry = mid

        if not models:
            models = [{"id": m, "name": m} for m in CURATED_GMD_MODELS]

        current_model = str(payload.get("default_model") or "").strip() if isinstance(payload, dict) else ""
        if not current_model:
            current_model = default_from_entry or models[0]["id"]

        return _Options(
            models=models,
            efforts=[],
            current_model=current_model,
            current_effort="",
            model_efforts={m["id"]: [] for m in models},
        )


if GmdHarness.name not in HARNESSES:
    HARNESSES[GmdHarness.name] = GmdHarness()
