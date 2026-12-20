"""Helper utilities for the Gemini Web (`gmd` / `gemdelegate`) harness."""

from __future__ import annotations

import json
import os
import signal
import subprocess
from pathlib import Path

DEFAULT_GMD_TIMEOUT_S = 7200
DEFAULT_GMD_RETRIES = 1
LARGE_PROMPT_BYTES = 32_768
CURATED_GMD_MODELS = ("Hydrogen", "Neon", "Auto")
VALID_GMD_THINKING_LEVELS = ("low", "medium", "high")


def explicit_gmd_timeout_s() -> int | None:
    """Return explicit `WORKAGENT_GMD_TIMEOUT_S` override if set and > 0, else None."""
    raw = os.environ.get("WORKAGENT_GMD_TIMEOUT_S", "").strip()
    if raw:
        try:
            val = int(raw)
            if val > 0:
                return val
        except ValueError:
            pass
    return None


def gmd_timeout_s() -> int:
    explicit = explicit_gmd_timeout_s()
    return explicit if explicit is not None else DEFAULT_GMD_TIMEOUT_S


def gmd_profile() -> str:
    return os.environ.get("WORKAGENT_GMD_PROFILE", "").strip()


def gmd_mode() -> str:
    raw = os.environ.get("WORKAGENT_GMD_MODE", "").strip().lower()
    return raw if raw in ("task", "chat") else ""


def gmd_retries() -> int:
    raw = os.environ.get("WORKAGENT_GMD_RETRIES", "").strip()
    if raw:
        try:
            return max(0, int(raw))
        except ValueError:
            pass
    return DEFAULT_GMD_RETRIES


def has_flag(args: list[str], flag: str) -> bool:
    prefix = flag + "="
    return any(a == flag or a.startswith(prefix) for a in args)


def is_http_url(val: object) -> bool:
    return isinstance(val, str) and val.startswith(("http://", "https://"))


def read_last_gmd_events(path: str | None) -> tuple[dict | None, dict | None]:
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


def parse_stderr_error(stderr_text: str) -> dict | None:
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


def format_done_text(done: dict) -> str:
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
            if is_http_url(val):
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
                if isinstance(data, dict) and data.get("type") in ("done", "session"):
                    url = data.get("chat_url")
                    if is_http_url(url):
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
                            if is_http_url(val):
                                return str(val).strip()
        except Exception:
            pass
    return ""


def resolve_unfinished_task_id(path: str | None) -> str:
    """Return the latest unfinished MCP task_id from a gmd `.jsonl` transcript.

    Returns the latest `task_id` from a `start` or `task` event only when no
    subsequent `done` event exists; otherwise returns `""`.
    """
    if not path:
        return ""
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    latest_tid = ""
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
        if t in ("start", "task"):
            tid = data.get("task_id")
            if isinstance(tid, str) and tid.strip():
                latest_tid = tid.strip()
        elif t == "done":
            latest_tid = ""
    return latest_tid


def extract_gmd_run_details(
    session_file: str | None,
    metadata: dict | None = None,
) -> tuple[str, dict | None]:
    """Return `(chat_url, gmd_result)` for a Gemini Web run."""
    chat_url = resolve_chat_url(session_file, metadata)
    last_done, _ = read_last_gmd_events(session_file)
    if not isinstance(last_done, dict):
        return chat_url, None
    raw_files = last_done.get("changed_files")
    raw_cmds = last_done.get("commands_run")
    gmd_result = {
        "outcome": str(last_done.get("outcome") or ""),
        "status": str(last_done.get("status") or ""),
        "summary": str(last_done.get("summary") or last_done.get("response") or last_done.get("reply_excerpt") or ""),
        "changed_files": [str(x) for x in raw_files if str(x).strip()] if isinstance(raw_files, list) else [],
        "commands_run": [str(x) for x in raw_cmds if str(x).strip()] if isinstance(raw_cmds, list) else [],
        "task_id": str(last_done.get("task_id") or ""),
    }
    return chat_url, gmd_result


def cancel_task_best_effort(binary: str, task_id: str, env: dict[str, str]) -> None:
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


def kill_process_group(proc: subprocess.Popen) -> None:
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
