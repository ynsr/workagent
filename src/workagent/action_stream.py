"""Cross-harness read-only action streaming into SQLite ``run_events``.

Provides:
- Normalized action event schema (``kind="action"``, JSON payload with
  ``{id, type, title, subtitle, status, detail, ts}``).
- Incremental byte-offset JSONL file tailing (~500ms polling) with partial-line
  buffering and truncation recovery.
- Pluggable read-only parsers/tailers for ``agy``, ``omp``, and ``gmd``.
- Compact one-line CLI formatter for foreground headless runs and ``watch``.
"""
from __future__ import annotations

import collections
import datetime
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

VALID_ACTION_TYPES: frozenset[str] = frozenset({
    "thinking",
    "tool_call",
    "skill",
    "memory",
    "response",
    "status",
})

VALID_ACTION_STATUSES: frozenset[str] = frozenset({
    "running",
    "done",
    "error",
})

DEFAULT_POLL_INTERVAL_S = 0.5
MAX_TITLE_CHARS = 160
MAX_SUBTITLE_CHARS = 240
MAX_DETAIL_CHARS = 8_000
MAX_RESPONSE_DETAIL_CHARS = 100_000


def utc_now_iso() -> str:
    """Return UTC ISO-8601 timestamp with millisecond precision and trailing 'Z'."""
    now = datetime.datetime.now(datetime.timezone.utc)
    return now.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def _first_line(text: str, limit: int = MAX_TITLE_CHARS) -> str:
    for line in text.splitlines():
        s = line.strip()
        if s:
            return _truncate(s, limit)
    return ""


def _format_json_detail(value: Any, limit: int = MAX_DETAIL_CHARS) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return _truncate(value, limit)
    try:
        rendered = json.dumps(value, ensure_ascii=False, indent=2)
    except (TypeError, ValueError):
        rendered = str(value)
    return _truncate(rendered, limit)


def _summarize_args(args: Any) -> str:
    """Extract a concise human-readable subtitle from tool call arguments."""
    if args is None:
        return ""
    if isinstance(args, str):
        return _first_line(args, MAX_SUBTITLE_CHARS)
    if not isinstance(args, dict):
        return _first_line(str(args), MAX_SUBTITLE_CHARS)
    for key in (
        "command",
        "cmd",
        "path",
        "Path",
        "file_path",
        "TargetFile",
        "AbsolutePath",
        "pattern",
        "query",
        "url",
        "skill_names",
        "memory_id",
        "explanation",
    ):
        val = args.get(key)
        if val is None or val == "":
            continue
        if isinstance(val, list):
            joined = ", ".join(str(v) for v in val[:4])
            if joined:
                return _truncate(joined, MAX_SUBTITLE_CHARS)
        else:
            s = str(val).strip().strip('"').strip("'")
            if s:
                return _first_line(s, MAX_SUBTITLE_CHARS)
    # Fallback: first scalar value
    for val in args.values():
        if isinstance(val, (str, int, float)) and str(val).strip():
            return _first_line(str(val).strip().strip('"'), MAX_SUBTITLE_CHARS)
    return ""


def _classify_tool_type(name: str, args: Any = None) -> str:
    """Classify a tool call as ``skill``, ``memory``, or ``tool_call``."""
    low = (name or "").strip().lower()
    if "skill" in low:
        return "skill"
    if low.startswith("memory_") or low in ("memory_save", "memory_view", "memory_manage"):
        return "memory"
    if isinstance(args, dict):
        for v in args.values():
            if isinstance(v, str) and "SKILL.md" in v:
                return "skill"
    return "tool_call"


def normalize_action_event(raw: dict[str, Any], *, fallback_id: str = "") -> dict[str, str] | None:
    """Normalize a raw action dict into the canonical ``run_events`` action schema.

    Returns ``None`` if *raw* is not a valid action event (missing non-empty title
    and detail).
    """
    if not isinstance(raw, dict):
        return None
    action_type = str(raw.get("type") or "").strip().lower()
    if action_type not in VALID_ACTION_TYPES:
        action_type = "status"
    status = str(raw.get("status") or "").strip().lower()
    if status not in VALID_ACTION_STATUSES:
        if status in ("completed", "ok", "success", "finished"):
            status = "done"
        elif status in ("failed", "failure"):
            status = "error"
        else:
            status = "done"
    title = _truncate(str(raw.get("title") or "").strip(), MAX_TITLE_CHARS)
    subtitle = _truncate(str(raw.get("subtitle") or "").strip(), MAX_SUBTITLE_CHARS)
    detail_limit = MAX_RESPONSE_DETAIL_CHARS if action_type == "response" else MAX_DETAIL_CHARS
    detail = _truncate(str(raw.get("detail") or ""), detail_limit)
    if not title:
        if action_type == "thinking":
            title = _first_line(detail) or "Thinking"
        elif action_type == "response":
            title = "Response ready" if status == "done" else "Generating response"
        elif detail:
            title = _first_line(detail)
        else:
            return None
    ev_id = str(raw.get("id") or fallback_id or "").strip()
    if not ev_id:
        ev_id = f"{action_type}-{abs(hash((title, subtitle))) % 10_000_000}"
    ts = str(raw.get("ts") or "").strip() or utc_now_iso()
    return {
        "id": ev_id,
        "type": action_type,
        "title": title,
        "subtitle": subtitle,
        "status": status,
        "detail": detail,
        "ts": ts,
    }


def format_action_cli_line(ev: dict[str, Any], *, prefix: str = "") -> str:
    """Format a normalized action event into a compact one-line CLI update."""
    atype = str(ev.get("type") or "status").strip().lower()
    tag_map = {
        "thinking": "thinking",
        "tool_call": "tool",
        "skill": "skill",
        "memory": "memory",
        "response": "response",
        "status": "status",
    }
    tag = tag_map.get(atype, atype)
    title = _first_line(str(ev.get("title") or ""), 80)
    subtitle = _first_line(str(ev.get("subtitle") or ""), 80)
    status = str(ev.get("status") or "").strip().lower()

    parts = [f"[{tag}]", title] if title else [f"[{tag}]"]
    if subtitle and subtitle != title:
        parts.append(f"— {subtitle}")
    if status == "error":
        parts.append("(error)")
    elif status == "running" and atype in ("tool_call", "skill", "memory"):
        parts.append("…")
    line = " ".join(parts)
    return f"{prefix}{line}" if prefix else line


def actions_file_for_session(session_file: str) -> str:
    """Derive a sibling NDJSON action events file path for a session file (used by ``gmd``)."""
    if not session_file:
        return ""
    p = Path(session_file)
    return str(p.with_name(f"{p.stem}.actions.jsonl"))


class ActionEventEmitter:
    """Deduplicating writer that persists normalized action events to SQLite ``run_events``.

    When *run_id* has a ``parent_run_id`` (e.g. a web-launched run wrapper or a
    flow parent run), events are written with ``run_id=parent_run_id`` and
    ``step_run_id=child_run_id`` so ``list_run_events`` on either the parent or
    child run observes the exact same events without duplication.
    """

    def __init__(
        self,
        db_path: Path | None,
        run_id: int | None,
        *,
        on_event: Callable[[dict[str, str]], None] | None = None,
    ) -> None:
        self.db_path = Path(db_path) if db_path else None
        self.run_id = int(run_id) if run_id else 0
        self.on_event = on_event
        self._lock = threading.Lock()
        self._seen: dict[str, tuple[str, str, str, str, str]] = {}
        self._target_run_id: int = self.run_id
        self._step_run_id: int | None = None
        self._resolved_target = False

    def _resolve_target(self) -> None:
        if self._resolved_target:
            return
        self._resolved_target = True
        if not self.run_id or self.db_path is None or not self.db_path.exists():
            return
        try:
            from . import store_sqlite as _sq
            row = _sq.get_run(self.db_path, self.run_id, include_deleted_worktrees=True)
            parent_id = row.get("parent_run_id") if isinstance(row, dict) else None
            if parent_id and int(parent_id) > 0 and int(parent_id) != self.run_id:
                self._target_run_id = int(parent_id)
                self._step_run_id = self.run_id
        except Exception:
            pass

    def emit(self, events: list[dict[str, Any]]) -> int:
        if not events:
            return 0
        fresh: list[dict[str, str]] = []
        with self._lock:
            for raw in events:
                norm = normalize_action_event(raw)
                if norm is None:
                    continue
                sig = (
                    norm["type"],
                    norm["title"],
                    norm["subtitle"],
                    norm["status"],
                    norm["detail"],
                )
                if self._seen.get(norm["id"]) == sig:
                    continue
                self._seen[norm["id"]] = sig
                fresh.append(norm)
        if not fresh:
            return 0
        if self.db_path is not None and self.run_id > 0 and self.db_path.exists():
            with self._lock:
                self._resolve_target()
                target_run_id = self._target_run_id
                step_run_id = self._step_run_id
            try:
                from . import store_sqlite as _sq
                rows = [
                    {
                        "stream": "action",
                        "kind": "action",
                        "payload": json.dumps(ev, ensure_ascii=False, separators=(",", ":")),
                        "step_run_id": step_run_id,
                    }
                    for ev in fresh
                ]
                _sq.append_run_events(self.db_path, target_run_id, rows)
            except Exception:
                pass
        if self.on_event is not None:
            for ev in fresh:
                try:
                    self.on_event(ev)
                except Exception:
                    pass
        return len(fresh)


class IncrementalJsonlTailer:
    """Byte-offset incremental reader for append-only JSONL files."""

    def __init__(self, path: Path | None = None) -> None:
        self._path: Path | None = Path(path) if path else None
        self._offset: int = 0
        self._partial: bytes = b""

    @property
    def path(self) -> Path | None:
        return self._path

    def set_path(self, path: Path | None) -> None:
        new_path = Path(path) if path else None
        if new_path != self._path:
            self._path = new_path
            self._offset = 0
            self._partial = b""

    def read_new_records(self) -> list[dict[str, Any]]:
        """Read newly appended complete JSON objects from the current file."""
        if self._path is None:
            return []
        try:
            st = self._path.stat()
        except OSError:
            return []
        if st.st_size < self._offset:
            # File truncated or replaced; restart from beginning.
            self._offset = 0
            self._partial = b""
        if st.st_size == self._offset:
            return []
        try:
            with self._path.open("rb") as fh:
                fh.seek(self._offset)
                chunk = fh.read()
        except OSError:
            return []
        if not chunk:
            return []
        self._offset += len(chunk)
        buf = self._partial + chunk
        lines = buf.split(b"\n")
        if buf.endswith(b"\n"):
            self._partial = b""
            complete = lines[:-1]
        else:
            self._partial = lines[-1]
            complete = lines[:-1]
        out: list[dict[str, Any]] = []
        for raw in complete:
            text = raw.decode("utf-8", errors="replace").strip()
            if not text:
                continue
            try:
                obj = json.loads(text)
            except ValueError:
                continue
            if isinstance(obj, dict):
                out.append(obj)
        return out


class AgyActionParser:
    """Parse ``agy`` brain ``transcript.jsonl`` (and ``stream-json``) records into actions."""

    def __init__(self) -> None:
        self._seq = 0
        self._pending_tools: collections.deque[dict[str, str]] = collections.deque()

    def parse(self, rec: dict[str, Any]) -> list[dict[str, Any]]:
        self._seq += 1
        out: list[dict[str, Any]] = []
        ts = str(rec.get("created_at") or rec.get("ts") or "").strip() or utc_now_iso()
        step_idx = rec.get("step_index")
        step_key = str(step_idx) if step_idx is not None else str(self._seq)
        rtype = str(rec.get("type") or "").strip()

        if rtype == "PLANNER_RESPONSE":
            thinking = rec.get("thinking")
            if isinstance(thinking, str) and thinking.strip():
                out.append({
                    "id": f"agy-think-{step_key}",
                    "type": "thinking",
                    "title": _first_line(thinking) or "Thinking",
                    "subtitle": "",
                    "status": "done",
                    "detail": _truncate(thinking, MAX_DETAIL_CHARS),
                    "ts": ts,
                })
            tool_calls = rec.get("tool_calls")
            if isinstance(tool_calls, list):
                for idx, tc in enumerate(tool_calls):
                    if not isinstance(tc, dict):
                        continue
                    name = str(tc.get("name") or "tool").strip()
                    args = tc.get("args") if "args" in tc else tc.get("arguments")
                    atype = _classify_tool_type(name, args)
                    tid = str(tc.get("id") or f"agy-tc-{step_key}-{idx}")
                    subtitle = _summarize_args(args)
                    detail = _format_json_detail(args)
                    ev = {
                        "id": tid,
                        "type": atype,
                        "title": name,
                        "subtitle": subtitle,
                        "status": "running",
                        "detail": detail,
                        "ts": ts,
                    }
                    self._pending_tools.append(ev)
                    out.append(ev)
            content = rec.get("content")
            if isinstance(content, str) and content.strip():
                out.append({
                    "id": f"agy-resp-{step_key}",
                    "type": "response",
                    "title": "Response ready",
                    "subtitle": f"{len(content)} chars",
                    "status": "done",
                    "detail": content,
                    "ts": ts,
                })
            return out

        if rtype == "GENERIC":
            raw_status = str(rec.get("status") or "").strip().upper()
            exit_code = rec.get("exit_code")
            is_err = raw_status in ("ERROR", "FAILED", "FAILURE") or (
                isinstance(exit_code, int) and exit_code != 0
            )
            status = "error" if is_err else "done"
            content = str(rec.get("content") or "")
            if self._pending_tools:
                req_tid = str(rec.get("tool_call_id") or rec.get("call_id") or "").strip()
                prev: dict[str, str] | None = None
                if req_tid:
                    for item in list(self._pending_tools):
                        if item.get("id") == req_tid:
                            self._pending_tools.remove(item)
                            prev = item
                            break
                if prev is None:
                    prev = self._pending_tools.popleft()
                combined_detail = prev["detail"]
                if content.strip():
                    combined_detail = (
                        f"{combined_detail}\n\n--- output ---\n{content}"
                        if combined_detail
                        else content
                    )
                out.append({
                    "id": prev["id"],
                    "type": prev["type"],
                    "title": prev["title"],
                    "subtitle": prev["subtitle"],
                    "status": status,
                    "detail": _truncate(combined_detail, MAX_DETAIL_CHARS),
                    "ts": ts,
                })
            else:
                out.append({
                    "id": f"agy-gen-{step_key}",
                    "type": "tool_call",
                    "title": "Tool result",
                    "subtitle": f"exit {exit_code}" if isinstance(exit_code, int) else "",
                    "status": status,
                    "detail": _truncate(content, MAX_DETAIL_CHARS),
                    "ts": ts,
                })
            return out

        # Fallback: stream-json events if encountered directly
        etype = str(rec.get("event") or "").strip()
        if etype == "tool_call":
            tc = rec.get("tool_call") if isinstance(rec.get("tool_call"), dict) else rec
            name = str(tc.get("name") or "tool").strip()
            args = tc.get("args") if "args" in tc else tc.get("arguments")
            st = str(tc.get("status") or "running").strip().lower()
            out.append({
                "id": str(tc.get("id") or f"agy-stc-{self._seq}"),
                "type": _classify_tool_type(name, args),
                "title": name,
                "subtitle": _summarize_args(args),
                "status": "error" if st in ("error", "failed", "failure") else (
                    "done" if st in ("done", "completed", "success", "ok") else "running"
                ),
                "detail": _format_json_detail(args),
                "ts": ts,
            })
        elif etype == "tool_result":
            tr = rec.get("tool_result") if isinstance(rec.get("tool_result"), dict) else rec
            is_err = bool(tr.get("is_error") or tr.get("isError") or str(tr.get("status") or "").lower() in ("error", "failed"))
            out.append({
                "id": str(tr.get("tool_call_id") or tr.get("id") or f"agy-str-{self._seq}"),
                "type": "tool_call",
                "title": str(tr.get("name") or "Tool result"),
                "subtitle": "",
                "status": "error" if is_err else "done",
                "detail": _truncate(str(tr.get("output") or tr.get("content") or ""), MAX_DETAIL_CHARS),
                "ts": ts,
            })
        elif etype == "result":
            res = rec.get("result") if isinstance(rec.get("result"), dict) else rec
            resp = str(res.get("response") or "").strip()
            if resp:
                out.append({
                    "id": f"agy-result-{self._seq}",
                    "type": "response",
                    "title": "Response ready",
                    "subtitle": f"{len(resp)} chars",
                    "status": "done",
                    "detail": resp,
                    "ts": ts,
                })
        return out


class OmpActionParser:
    """Parse ``omp`` session ``.jsonl`` records into normalized action events."""

    def __init__(self) -> None:
        self._seq = 0
        self._tools: dict[str, dict[str, str]] = {}

    def parse(self, rec: dict[str, Any]) -> list[dict[str, Any]]:
        self._seq += 1
        out: list[dict[str, Any]] = []
        msg = rec.get("message")
        if not isinstance(msg, dict):
            return out
        role = str(msg.get("role") or "").strip()
        ts_raw = rec.get("timestamp") or msg.get("timestamp")
        ts = _format_timestamp(ts_raw)
        content = msg.get("content")

        if role == "assistant" and isinstance(content, list):
            text_parts: list[str] = []
            for idx, part in enumerate(content):
                if not isinstance(part, dict):
                    continue
                ptype = str(part.get("type") or "").strip()
                if ptype == "thinking":
                    think_text = str(part.get("thinking") or part.get("text") or "").strip()
                    if think_text:
                        out.append({
                            "id": f"omp-think-{self._seq}-{idx}",
                            "type": "thinking",
                            "title": _first_line(think_text) or "Thinking",
                            "subtitle": "",
                            "status": "done",
                            "detail": _truncate(think_text, MAX_DETAIL_CHARS),
                            "ts": ts,
                        })
                elif ptype == "toolCall":
                    tid = str(part.get("id") or f"omp-tc-{self._seq}-{idx}")
                    name = str(part.get("name") or "tool").strip()
                    args = part.get("arguments") if "arguments" in part else part.get("args")
                    atype = _classify_tool_type(name, args)
                    subtitle = _summarize_args(args)
                    detail = _format_json_detail(args)
                    ev = {
                        "id": tid,
                        "type": atype,
                        "title": name,
                        "subtitle": subtitle,
                        "status": "running",
                        "detail": detail,
                        "ts": ts,
                    }
                    self._tools[tid] = ev
                    out.append(ev)
                elif ptype == "text":
                    t = str(part.get("text") or "").strip()
                    if t:
                        text_parts.append(t)
            if text_parts:
                full = "\n".join(text_parts)
                out.append({
                    "id": f"omp-resp-{self._seq}",
                    "type": "response",
                    "title": "Response ready",
                    "subtitle": f"{len(full)} chars",
                    "status": "done",
                    "detail": full,
                    "ts": ts,
                })
            return out

        if role == "toolResult":
            tid = str(msg.get("toolCallId") or f"omp-tr-{self._seq}")
            prev = self._tools.get(tid)
            is_err = bool(msg.get("isError") or msg.get("is_error"))
            result_text = _extract_content_text(content)
            title = (prev["title"] if prev else str(msg.get("toolName") or "tool").strip())
            atype = prev["type"] if prev else _classify_tool_type(title)
            subtitle = prev["subtitle"] if prev else ""
            args_detail = prev["detail"] if prev else ""
            combined = args_detail
            if result_text:
                combined = (
                    f"{args_detail}\n\n--- output ---\n{result_text}"
                    if args_detail
                    else result_text
                )
            out.append({
                "id": tid,
                "type": atype,
                "title": title,
                "subtitle": subtitle,
                "status": "error" if is_err else "done",
                "detail": _truncate(combined, MAX_DETAIL_CHARS),
                "ts": ts,
            })
        return out


class GmdActionParser:
    """Parse ``gmd`` action events from both ``--events-file`` and ``--stream --json`` NDJSON."""

    _DELTA_EMIT_STEP_CHARS = 256

    def __init__(self) -> None:
        self._seq = 0
        self._progress_count = 0
        self._active_statuses: dict[str, dict[str, str]] = {}
        self._delta_parts: list[str] = []
        self._delta_emitted_len = 0

    def _finish_active(
        self,
        keys: list[str],
        *,
        status: str,
        ts: str,
    ) -> list[dict[str, str]]:
        done_evs: list[dict[str, str]] = []
        for k in keys:
            prev = self._active_statuses.pop(k, None)
            if prev is None:
                continue
            done_evs.append({
                "id": prev["id"],
                "type": prev["type"],
                "title": prev["title"],
                "subtitle": prev["subtitle"],
                "status": status,
                "detail": prev["detail"],
                "ts": ts,
            })
        return done_evs

    def _record_active(self, ev: dict[str, str]) -> None:
        self._active_statuses[ev["id"]] = ev

    def parse(self, rec: dict[str, Any]) -> list[dict[str, Any]]:
        if not isinstance(rec, dict):
            return []
        self._seq += 1
        rtype = str(rec.get("type") or "").strip().lower()

        # 1. Pre-normalized action events (from gemdelegate --events-file or inline).
        if rtype in VALID_ACTION_TYPES:
            norm = normalize_action_event(rec, fallback_id=f"gmd-{self._seq}")
            return [norm] if norm is not None else []

        if rtype == "action":
            inner = rec.get("action") if isinstance(rec.get("action"), dict) else rec
            if isinstance(inner, dict):
                candidate = dict(inner)
                if str(candidate.get("type") or "").strip().lower() == "action":
                    candidate["type"] = candidate.get("action_type") or "status"
                norm = normalize_action_event(candidate, fallback_id=f"gmd-{self._seq}")
                return [norm] if norm is not None else []
            return []

        # 2. gmd ask --stream --json NDJSON stream events (from session_file .jsonl).
        handler = {
            "start": self._parse_start,
            "task": self._parse_task,
            "session": self._parse_session,
            "progress": self._parse_progress,
            "delta": self._parse_delta,
            "done": self._parse_done,
            "gmd_error": self._parse_gmd_error,
        }.get(rtype)
        if handler is not None:
            return handler(rec)

        # 3. Fallback: accept any other dict that already carries action fields (title/detail).
        norm = normalize_action_event(rec, fallback_id=f"gmd-{self._seq}")
        return [norm] if norm is not None else []

    def _parse_start(self, rec: dict[str, Any]) -> list[dict[str, Any]]:
        ts = _format_timestamp(rec.get("started_at") or rec.get("ts"))
        profile = str(rec.get("profile") or "").strip()
        model = str(rec.get("model") or "").strip()
        task_id = str(rec.get("task_id") or "").strip()
        repo_path = str(rec.get("repo_path") or "").strip()
        subtitle = " · ".join(p for p in (profile, model) if p)
        detail_lines = [
            f"{k}: {v}"
            for k, v in (
                ("profile", profile),
                ("model", model),
                ("task_id", task_id),
                ("repo_path", repo_path),
            )
            if v
        ]
        self._delta_parts.clear()
        self._delta_emitted_len = 0
        ev = {
            "id": "gmd-start",
            "type": "status",
            "title": "Gemini Web session started",
            "subtitle": _truncate(subtitle, MAX_SUBTITLE_CHARS),
            "status": "running",
            "detail": "\n".join(detail_lines),
            "ts": ts,
        }
        self._record_active(ev)
        return [ev]

    def _parse_task(self, rec: dict[str, Any]) -> list[dict[str, Any]]:
        ts = _format_timestamp(rec.get("ts"))
        task_id = str(rec.get("task_id") or "").strip()
        attempt = rec.get("attempt")
        is_retry = isinstance(attempt, int) and not isinstance(attempt, bool) and attempt > 1
        to_finish = [
            k for k in list(self._active_statuses)
            if k.startswith(("gmd-task", "gmd-progress-"))
        ]
        out = self._finish_active(to_finish, status="done", ts=ts)
        ev_id = f"gmd-task-{attempt}" if is_retry else "gmd-task"
        title = f"Task attempt {attempt}" if is_retry else "Task delegated"
        subtitle = f"task {task_id}" if task_id else ""
        ev = {
            "id": ev_id,
            "type": "status",
            "title": title,
            "subtitle": _truncate(subtitle, MAX_SUBTITLE_CHARS),
            "status": "running",
            "detail": f"task_id: {task_id}" if task_id else "",
            "ts": ts,
        }
        self._record_active(ev)
        out.append(ev)
        return out

    def _parse_session(self, rec: dict[str, Any]) -> list[dict[str, Any]]:
        ts = _format_timestamp(rec.get("observed_at") or rec.get("ts"))
        chat_url = str(rec.get("chat_url") or "").strip()
        out = self._finish_active(["gmd-start"], status="done", ts=ts)
        out.append({
            "id": "gmd-session",
            "type": "status",
            "title": "Connected to Gemini Web chat",
            "subtitle": _truncate(chat_url, MAX_SUBTITLE_CHARS),
            "status": "done",
            "detail": chat_url,
            "ts": ts,
        })
        return out

    def _parse_progress(self, rec: dict[str, Any]) -> list[dict[str, Any]]:
        ts = _format_timestamp(rec.get("ts"))
        pct = rec.get("progress_percent")
        summary = str(rec.get("status_summary") or "").strip()
        eta = rec.get("estimated_remaining_seconds")
        to_finish = [
            k for k in list(self._active_statuses)
            if k == "gmd-start" or k.startswith(("gmd-task", "gmd-progress-"))
        ]
        out = self._finish_active(to_finish, status="done", ts=ts)
        sub_parts: list[str] = []
        if isinstance(pct, (int, float)) and not isinstance(pct, bool):
            sub_parts.append(f"{pct:g}%")
        if isinstance(eta, (int, float)) and not isinstance(eta, bool) and eta >= 0:
            sub_parts.append(f"ETA {int(eta)}s")
        self._progress_count += 1
        ev_id = f"gmd-progress-{self._progress_count}"
        title = (
            _first_line(summary, MAX_TITLE_CHARS)
            if summary
            else (f"Progress {sub_parts[0]}" if sub_parts else f"Progress update {self._progress_count}")
        )
        ev = {
            "id": ev_id,
            "type": "status",
            "title": title,
            "subtitle": " · ".join(sub_parts),
            "status": "running",
            "detail": _truncate(summary, MAX_DETAIL_CHARS),
            "ts": ts,
        }
        self._record_active(ev)
        out.append(ev)
        return out

    def _parse_delta(self, rec: dict[str, Any]) -> list[dict[str, Any]]:
        chunk = rec.get("text")
        if not isinstance(chunk, str) or not chunk:
            return []
        self._delta_parts.append(chunk)
        full = "".join(self._delta_parts)
        if self._delta_emitted_len == 0 or (len(full) - self._delta_emitted_len) >= self._DELTA_EMIT_STEP_CHARS:
            self._delta_emitted_len = len(full)
            ts = _format_timestamp(rec.get("ts"))
            ev = {
                "id": "gmd-response",
                "type": "response",
                "title": "Generating response",
                "subtitle": f"{len(full)} chars",
                "status": "running",
                "detail": _truncate(full, MAX_RESPONSE_DETAIL_CHARS),
                "ts": ts,
            }
            self._record_active(ev)
            return [ev]
        return []

    def _parse_done(self, rec: dict[str, Any]) -> list[dict[str, Any]]:
        ts = _format_timestamp(rec.get("completed_at") or rec.get("ts"))
        outcome = str(rec.get("outcome") or "").strip().lower()
        raw_status = str(rec.get("status") or "").strip().lower()
        is_err = outcome in ("failed", "blocked") or raw_status in ("error", "failed")
        final_status = "error" if is_err else "done"

        summary = str(rec.get("summary") or "").strip()
        response_text = str(rec.get("response") or "").strip()
        body = summary or response_text or "".join(self._delta_parts).strip()
        if body:
            self._active_statuses.pop("gmd-response", None)

        out = self._finish_active(list(self._active_statuses), status=final_status, ts=ts)

        commands_run = rec.get("commands_run")
        if isinstance(commands_run, list):
            for idx, cmd in enumerate(commands_run):
                cmd_s = str(cmd or "").strip()
                if not cmd_s:
                    continue
                out.append({
                    "id": f"gmd-cmd-{idx}",
                    "type": "tool_call",
                    "title": "shell",
                    "subtitle": _first_line(cmd_s, MAX_SUBTITLE_CHARS),
                    "status": "done",
                    "detail": _truncate(cmd_s, MAX_DETAIL_CHARS),
                    "ts": ts,
                })

        changed_files = rec.get("changed_files")
        if isinstance(changed_files, list):
            files = [str(f).strip() for f in changed_files if str(f or "").strip()]
            if files:
                noun = "file" if len(files) == 1 else "files"
                out.append({
                    "id": "gmd-changed-files",
                    "type": "tool_call",
                    "title": f"Modified {len(files)} {noun}",
                    "subtitle": _truncate(", ".join(files[:3]), MAX_SUBTITLE_CHARS),
                    "status": "done",
                    "detail": _truncate("\n".join(files), MAX_DETAIL_CHARS),
                    "ts": ts,
                })

        done_sub_parts: list[str] = []
        if outcome:
            done_sub_parts.append(outcome)
        elapsed_ms = rec.get("elapsed_ms")
        if isinstance(elapsed_ms, (int, float)) and not isinstance(elapsed_ms, bool) and elapsed_ms >= 0:
            done_sub_parts.append(f"{round(elapsed_ms / 1000.0)}s")
        done_title = (
            "Task blocked"
            if outcome == "blocked"
            else ("Task failed" if is_err else "Task completed")
        )
        out.append({
            "id": "gmd-done",
            "type": "status",
            "title": done_title,
            "subtitle": " · ".join(done_sub_parts),
            "status": final_status,
            "detail": _truncate(summary or response_text, MAX_DETAIL_CHARS) if is_err else "",
            "ts": ts,
        })

        if body:
            out.append({
                "id": "gmd-response",
                "type": "response",
                "title": "Response ready",
                "subtitle": f"{len(body)} chars",
                "status": final_status,
                "detail": _truncate(body, MAX_RESPONSE_DETAIL_CHARS),
                "ts": ts,
            })
        return out

    def _parse_gmd_error(self, rec: dict[str, Any]) -> list[dict[str, Any]]:
        ts = _format_timestamp(rec.get("ts"))
        out = self._finish_active(list(self._active_statuses), status="error", ts=ts)
        exit_code = rec.get("exit_code")
        stderr = str(rec.get("stderr") or "").strip()
        title = f"gmd failed (exit {exit_code})" if exit_code is not None else "gmd failed"
        out.append({
            "id": f"gmd-error-{self._seq}",
            "type": "status",
            "title": title,
            "subtitle": _first_line(stderr, MAX_SUBTITLE_CHARS),
            "status": "error",
            "detail": _truncate(stderr, MAX_DETAIL_CHARS),
            "ts": ts,
        })
        return out


def extract_gmd_action_events(
    session_file: str = "",
    events_file: str = "",
) -> list[dict[str, str]]:
    """Read-only extraction of deduplicated normalized action events for a ``gmd`` run.

    Combines records from ``session_file`` (``gmd ask --stream --json`` NDJSON) and
    ``events_file`` (or the sibling ``.actions.jsonl`` file if omitted).
    """
    ef = events_file or (actions_file_for_session(session_file) if session_file else "")
    sources: list[Path] = []
    if session_file:
        sp = Path(session_file)
        if sp.is_file():
            sources.append(sp)
    if ef:
        ep = Path(ef)
        if ep.is_file() and ep not in sources:
            sources.append(ep)
    if not sources:
        return []

    seen: dict[str, tuple[str, str, str, str, str]] = {}
    out: list[dict[str, str]] = []
    for src in sources:
        parser = GmdActionParser()
        try:
            raw_lines = src.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for raw in raw_lines:
            text = raw.strip()
            if not text:
                continue
            try:
                rec = json.loads(text)
            except ValueError:
                continue
            if not isinstance(rec, dict):
                continue
            for ev in parser.parse(rec):
                norm = normalize_action_event(ev)
                if norm is None:
                    continue
                sig = (
                    norm["type"],
                    norm["title"],
                    norm["subtitle"],
                    norm["status"],
                    norm["detail"],
                )
                if seen.get(norm["id"]) == sig:
                    continue
                seen[norm["id"]] = sig
                out.append(norm)
    return out


def _format_timestamp(raw: Any) -> str:
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    if isinstance(raw, (int, float)) and raw > 0:
        # Handle ms epoch timestamps (like omp's 13-digit ms timestamps)
        secs = raw / 1000.0 if raw > 1e12 else float(raw)
        try:
            dt = datetime.datetime.fromtimestamp(secs, tz=datetime.timezone.utc)
            return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")
        except (OSError, OverflowError, ValueError):
            pass
    return utc_now_iso()


def _extract_content_text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                t = item.get("text") or item.get("content") or item.get("output")
                if isinstance(t, str) and t.strip():
                    parts.append(t.strip())
            elif isinstance(item, str) and item.strip():
                parts.append(item.strip())
        return "\n".join(parts)
    return ""


class ActionStreamTailer:
    """Background ~500ms read-only file tailer for ``agy``, ``omp``, and ``gmd``.

    Tails the harness's native live file by byte offset and forwards normalized
    action events into SQLite ``run_events`` (and an optional CLI callback).
    """

    def __init__(
        self,
        harness_name: str,
        *,
        db_path: Path | None = None,
        run_id: int | None = None,
        workdir: str = "",
        session_file: str = "",
        scope_dir: Path | None = None,
        before: Path | None = None,
        events_file: str = "",
        metadata: dict[str, Any] | None = None,
        launched_at: float = 0.0,
        poll_interval: float = DEFAULT_POLL_INTERVAL_S,
        on_event: Callable[[dict[str, str]], None] | None = None,
    ) -> None:
        self.harness_name = (harness_name or "").strip().lower()
        self.workdir = workdir
        self.session_file = session_file
        self.scope_dir = Path(scope_dir) if scope_dir else None
        self.before = Path(before) if before else None
        self.events_file = events_file
        self.metadata = dict(metadata) if isinstance(metadata, dict) else {}
        self.launched_at = launched_at or time.time()
        self.poll_interval = max(0.05, float(poll_interval))

        self._emitter = ActionEventEmitter(db_path, run_id, on_event=on_event)
        self._tailer = IncrementalJsonlTailer()
        self._secondary_tailer: IncrementalJsonlTailer | None = None
        self._secondary_parser: Any = None
        self._lock = threading.Lock()
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None
        self._cid: str = ""
        self._agy_excluded_ids: set[str] | None = None

        from .acp_harness import OmpAcpHarness
        from .agy_harness import AgyAcpHarness
        from .gmd_harness import GmdHarness

        if self.harness_name == AgyAcpHarness.name:
            self._parser: Any = AgyActionParser()
            self._init_agy_state()
        elif self.harness_name == OmpAcpHarness.name:
            self._parser = OmpActionParser()
            if self.session_file and Path(self.session_file).is_file():
                self._tailer.set_path(Path(self.session_file))
        elif self.harness_name == GmdHarness.name:
            self._parser = GmdActionParser()
            if not self.events_file and self.session_file:
                self.events_file = actions_file_for_session(self.session_file)
            if self.events_file:
                self._tailer.set_path(Path(self.events_file))
            self._secondary_tailer = IncrementalJsonlTailer()
            self._secondary_parser = GmdActionParser()
            if self.session_file:
                self._secondary_tailer.set_path(Path(self.session_file))
        else:
            self._parser = None

    def _init_agy_state(self) -> None:
        from . import agy_harness as _agy
        cid = _agy.resolve_conversation_id(self.session_file, self.metadata)
        brain = _agy.antigravity_home() / "brain"
        try:
            existing = {d.name for d in brain.iterdir() if d.is_dir()} if brain.is_dir() else set()
        except OSError:
            existing = set()
        if cid:
            existing.discard(cid)
            self._cid = cid
            self._tailer.set_path(_agy._brain_transcript_path(cid))
        self._agy_excluded_ids = existing

    def set_conversation_id(self, cid: str) -> None:
        """Notify the tailer of a live conversation_id (e.g. from ``agy`` init event)."""
        from . import agy_harness as _agy
        cid = str(cid or "").strip()
        if not cid or self.harness_name != _agy.AgyAcpHarness.name:
            return
        with self._lock:
            if cid != self._cid:
                self._cid = cid
                self._tailer.set_path(_agy._brain_transcript_path(cid))

    def set_session_file(self, path: str) -> None:
        """Notify the tailer of a resolved session file path."""
        from .acp_harness import OmpAcpHarness
        from .gmd_harness import GmdHarness
        path = str(path or "").strip()
        if not path:
            return
        with self._lock:
            prev_session = self.session_file
            self.session_file = path
            if self.harness_name == OmpAcpHarness.name:
                self._tailer.set_path(Path(path))
            elif self.harness_name == GmdHarness.name:
                if self._secondary_tailer is not None:
                    self._secondary_tailer.set_path(Path(path))
                derived_prev = actions_file_for_session(prev_session) if prev_session else ""
                if not self.events_file or (derived_prev and self.events_file == derived_prev):
                    self.events_file = actions_file_for_session(path)
                if self.events_file:
                    self._tailer.set_path(Path(self.events_file))

    def _discover_target(self) -> None:
        from . import agy_harness as _agy
        from .acp_harness import OmpAcpHarness
        from .gmd_harness import GmdHarness
        with self._lock:
            if self.harness_name == GmdHarness.name:
                if self.events_file and self._tailer.path is None:
                    self._tailer.set_path(Path(self.events_file))
                if self.session_file and self._secondary_tailer is not None and self._secondary_tailer.path is None:
                    self._secondary_tailer.set_path(Path(self.session_file))
                return
            if self._tailer.path is not None and self._tailer.path.is_file():
                return
            if self.harness_name == _agy.AgyAcpHarness.name:
                cid = self._cid or _agy.resolve_conversation_id(self.session_file, self.metadata)
                if not cid and self.workdir:
                    cid = _agy.find_conversation_for_workspace(
                        self.workdir,
                        self.launched_at,
                        exclude_ids=self._agy_excluded_ids,
                    )
                if cid:
                    self._cid = cid
                    self._tailer.set_path(_agy._brain_transcript_path(cid))
            elif self.harness_name == OmpAcpHarness.name:
                if self.session_file and Path(self.session_file).is_file():
                    self._tailer.set_path(Path(self.session_file))
                    return
                if self.scope_dir is not None and self.scope_dir.is_dir():
                    try:
                        from . import store_sqlite as _sq
                        minted = _sq.newest_transcript(self.scope_dir)
                        if minted is not None and minted != self.before:
                            self._tailer.set_path(minted)
                    except Exception:
                        pass

    def poll_once(self) -> int:
        """Run one non-blocking discovery + incremental read + emit cycle."""
        if self._parser is None:
            return 0
        self._discover_target()
        with self._lock:
            sec_records = (
                self._secondary_tailer.read_new_records()
                if self._secondary_tailer is not None
                else []
            )
            records = self._tailer.read_new_records()
        if not records and not sec_records:
            return 0
        batch: list[dict[str, Any]] = []
        if sec_records and self._secondary_parser is not None:
            for rec in sec_records:
                try:
                    parsed = self._secondary_parser.parse(rec)
                    if parsed:
                        batch.extend(parsed)
                except Exception:
                    continue
        for rec in records:
            try:
                parsed = self._parser.parse(rec)
                if parsed:
                    batch.extend(parsed)
            except Exception:
                continue
        if not batch:
            return 0
        return self._emitter.emit(batch)

    def _loop(self) -> None:
        while not self._stop_evt.is_set():
            try:
                self.poll_once()
            except Exception:
                pass
            if self._stop_evt.wait(self.poll_interval):
                break
        # Final drain poll on shutdown so trailing events aren't missed.
        try:
            self.poll_once()
        except Exception:
            pass

    def start(self) -> ActionStreamTailer:
        if self._parser is None or self._thread is not None:
            return self
        self._thread = threading.Thread(
            target=self._loop,
            name=f"action-stream-{self.harness_name}",
            daemon=True,
        )
        self._thread.start()
        return self

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_evt.set()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=timeout)
        else:
            # Even if thread wasn't started or already exited, do a final drain.
            try:
                self.poll_once()
            except Exception:
                pass
