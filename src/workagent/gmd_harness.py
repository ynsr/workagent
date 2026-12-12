"""Gemini Web harness backed by the `gmd` / `gemdelegate` CLI."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable

from .backend import HARNESSES, NO_EFFORT, NO_MODEL, Harness, check_binary, exec_tty, start_stderr_tee
from .errors import HarnessError, HarnessTimeout

DEFAULT_GMD_TIMEOUT_S = 900
DEFAULT_GMD_RETRIES = 1
LARGE_PROMPT_BYTES = 32_768
CURATED_GMD_MODELS = ("Hydrogen", "Neon")

_NON_RETRYABLE_EXITS = {
    2: "gmd usage/config error",
    3: "gmd network/proxy/MCP/profile error",
    6: "gmd rate-limited (profile halted)",
    8: "gmd acceptance check failed",
    13: "gmd gate mismatch",
}


def resolve_gmd_binary() -> str:
    """Prefer `gmd` on PATH, fall back to `gemdelegate`, else `"gmd"`."""
    if shutil.which("gmd") is not None:
        return "gmd"
    if shutil.which("gemdelegate") is not None:
        return "gemdelegate"
    return "gmd"


def _gmd_timeout_s() -> int:
    raw = os.environ.get("WORKAGENT_GMD_TIMEOUT_S", "").strip()
    if raw:
        try:
            val = int(raw)
            if val > 0:
                return val
        except ValueError:
            pass
    return DEFAULT_GMD_TIMEOUT_S


def _gmd_profile() -> str:
    return os.environ.get("WORKAGENT_GMD_PROFILE", "").strip()


def _gmd_retries() -> int:
    raw = os.environ.get("WORKAGENT_GMD_RETRIES", "").strip()
    if raw:
        try:
            return max(0, int(raw))
        except ValueError:
            pass
    return DEFAULT_GMD_RETRIES


def _has_flag(args: list[str], flag: str) -> bool:
    prefix = flag + "="
    return any(a == flag or a.startswith(prefix) for a in args)


def _is_http_url(val: object) -> bool:
    return isinstance(val, str) and val.startswith(("http://", "https://"))


def _read_last_gmd_events(path: str | None) -> tuple[dict | None, dict | None]:
    """Return `(last_done, last_error)` dicts from a gmd `.jsonl` transcript."""
    if not path:
        return None, None
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None, None
    last_done: dict | None = None
    last_err: dict | None = None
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
        if t == "done":
            last_done = data
        elif t == "gmd_error":
            last_err = data
    return last_done, last_err


def _parse_stderr_error(stderr_text: str) -> dict | None:
    """Extract the last JSON `{"error": {...}}` envelope from stderr text."""
    if not stderr_text:
        return None
    for line in reversed(stderr_text.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
        except (ValueError, TypeError):
            continue
        if isinstance(data, dict) and isinstance(data.get("error"), dict):
            return data["error"]
    return None


def _format_done_text(done: dict) -> str:
    summary = str(done.get("summary") or "").strip()
    body = str(done.get("response") or done.get("reply_excerpt") or "").strip()
    parts: list[str] = []
    if summary:
        parts.append(summary)
    if body and body != summary:
        parts.append(body)
    text = "\n\n".join(parts).strip()
    status = str(done.get("status") or "").strip().lower()
    outcome = str(done.get("outcome") or "").strip().lower()
    chat_url = str(done.get("chat_url") or "").strip()
    if chat_url and (status == "completed_unreported" or outcome == "blocked"):
        text = f"{text}\n\nChat: {chat_url}".strip() if text else f"Chat: {chat_url}"
    return text


def resolve_chat_url(path: str | None = None, metadata: dict | None = None) -> str:
    """Resolve Gemini Web `chat_url` from metadata, transcript, or DB."""
    if isinstance(metadata, dict):
        for key in ("chat_url", "conversation_id"):
            val = metadata.get(key)
            if _is_http_url(val):
                return str(val).strip()
    if path:
        try:
            lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
            for raw in reversed(lines):
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    data = json.loads(raw)
                except (ValueError, TypeError):
                    continue
                if isinstance(data, dict) and data.get("type") == "done":
                    url = data.get("chat_url")
                    if _is_http_url(url):
                        return str(url).strip()
        except OSError:
            pass
        try:
            from . import store_sqlite as _sq
            db = _sq.db_path()
            if db.exists():
                row = _sq.run_by_file_path(db, path)
                if isinstance(row, dict):
                    meta = row.get("metadata")
                    if isinstance(meta, dict):
                        for key in ("chat_url", "conversation_id"):
                            val = meta.get(key)
                            if _is_http_url(val):
                                return str(val).strip()
        except Exception:
            pass
    return ""


def _cancel_task_best_effort(binary: str, task_id: str, env: dict[str, str]) -> None:
    if not task_id:
        return
    try:
        subprocess.run(
            [binary, "task", "cancel", task_id, "--reason", "workagent run cancelled", "--json"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
    except Exception:
        pass


def _kill_process_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    except OSError:
        try:
            proc.terminate()
        except OSError:
            return
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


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
                              effort: str | None) -> list[str]:
        args: list[str] = []
        m = (model or "").strip()
        if m and m.lower() != NO_MODEL:
            args.extend(["--model", m])
        e = (effort or "").strip()
        if e and e.lower() != NO_EFFORT:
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
        extras = list(extra_args or [])
        argv = [binary, "ask"]
        if no_tty:
            argv.extend(["--stream", "--json"])
        if not _has_flag(extras, "--timeout"):
            argv.extend(["--timeout", str(_gmd_timeout_s())])
        profile = _gmd_profile()
        if profile and not _has_flag(extras, "--profile"):
            argv.extend(["--profile", profile])
        argv.extend(self.model_effort_cli_args(model, effort))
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
            deadline = time.monotonic() + eff_timeout if eff_timeout is not None else None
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
                                if ev_type == "start":
                                    tid = ev.get("task_id")
                                    if isinstance(tid, str) and tid.strip():
                                        task_id = tid.strip()
                                    prof = ev.get("profile") or ""
                                    mod = ev.get("model") or ""
                                    print(f"[gmd] profile={prof} model={mod}", file=sys.stderr, flush=True)
                                elif ev_type == "delta":
                                    chunk = ev.get("text")
                                    if isinstance(chunk, str) and chunk:
                                        sys.stderr.write(chunk)
                                        sys.stderr.flush()
                                elif ev_type == "done":
                                    chat_url = str(ev.get("chat_url") or "").strip()
                                    if chat_url and on_conversation_id is not None:
                                        try:
                                            on_conversation_id(chat_url)
                                        except Exception:
                                            pass
                                    st = ev.get("status") or ""
                                    out = ev.get("outcome") or ""
                                    print(
                                        f"\n[gmd] status={st} outcome={out} chat_url={chat_url}",
                                        file=sys.stderr,
                                        flush=True,
                                    )
                        if deadline is not None and time.monotonic() > deadline:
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
            finally:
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
            if sf_handle is not None:
                sf_handle.close()
            return rc
        finally:
            if tmp_prompt_path:
                try:
                    os.unlink(tmp_prompt_path)
                except OSError:
                    pass

    def session_file_flag(self, path: str, metadata: dict | None = None) -> list[str]:
        chat_url = resolve_chat_url(path, metadata)
        return ["--chat-url", chat_url] if chat_url else []

    def resume_argv(self, session_file: str, metadata: dict | None = None,
                    model: str | None = None,
                    effort: str | None = None) -> list[str]:
        binary = resolve_gmd_binary()
        model_args = self.model_effort_cli_args(model, None)
        chat_url = resolve_chat_url(session_file, metadata)
        if chat_url:
            return [binary, "ask", "--chat-url", chat_url, *model_args]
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
        return None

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

    def discover_options(self, env_file: str | None = None):
        from . import env as _env
        from .acp_harness import HarnessOptions as _Options

        binary = resolve_gmd_binary()
        check_binary(binary)
        proc = subprocess.run(
            [binary, "profile", "list", "--json"],
            env=_env.merged_env(env_file),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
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
                elif not first_enabled_model and prof.get("enabled", True):
                    first_enabled_model = first_token

        for curated in CURATED_GMD_MODELS:
            _add_model(curated)

        if not current_model:
            current_model = first_enabled_model or CURATED_GMD_MODELS[0]

        models = [{"id": m, "name": m} for m in seen]
        return _Options(
            models=models,
            efforts=[],
            current_model=current_model,
            current_effort="",
            model_efforts={m: [] for m in seen},
        )


if GmdHarness.name not in HARNESSES:
    HARNESSES[GmdHarness.name] = GmdHarness()
