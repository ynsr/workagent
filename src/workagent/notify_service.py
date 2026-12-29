"""Notification payload builder, failure fingerprinting, rate limiter, and delivery."""
from __future__ import annotations

import hashlib
import inspect
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import notify_adapters as adapters
from . import store
from .acp_harness import OmpAcpHarness
from .agy_harness import AgyAcpHarness
from .gmd_harness import GmdHarness, resolve_gmd_binary
from .orchestrator_uri import (
    OrchestratorUriError,
    format_orchestrator_uri,
    parse_orchestrator_uri,
    resolve_orchestrator_uri_from_run,
)

DEFAULT_NOTIFY_ON: tuple[str, ...] = ("done", "waiting_approval", "failed", "timeout")
AUTO_MINT_EVENTS: frozenset[str] = frozenset({"failed", "timeout", "item_failed", "waiting_approval"})
VALID_NOTIFY_EVENTS: frozenset[str] = frozenset({
    "done",
    "wave_done",
    "waiting_approval",
    "failed",
    "timeout",
    "item_failed",
    "worker_escalation",
    "manual",
})

_ISO_TS_RE = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?", re.IGNORECASE)
_HEX_RE = re.compile(r"\b[0-9a-fA-F]{7,64}\b")
_PID_RE = re.compile(r"\bpid[=: ]+\d+\b", re.IGNORECASE)
_DUR_RE = re.compile(r"\b\d+(?:\.\d+)?(?:ms|s|m|h)\b")
_LINE_COL_RE = re.compile(r"\b(?:line\s+)?\d+:\d+\b", re.IGNORECASE)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(0, int(raw))
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(0.0, float(raw))
    except ValueError:
        return default


def compute_failure_fingerprint(item_id: str, error: str, timeout_kind: str = "") -> str:
    """Compute a stable normalized failure fingerprint for circuit-breaker tracking."""
    norm = (error or "").strip().lower()
    norm = _ISO_TS_RE.sub("<ts>", norm)
    norm = _PID_RE.sub("pid=<pid>", norm)
    norm = _DUR_RE.sub("<dur>", norm)
    norm = _LINE_COL_RE.sub("<loc>", norm)
    norm = _HEX_RE.sub("<hex>", norm)
    norm = re.sub(r"\s+", " ", norm).strip()
    digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12]
    prefix = (timeout_kind or "error").strip().lower()
    return f"{prefix}:{item_id}:{digest}"


def build_engine_notification_payload(
    *,
    event: str,
    pipeline_id: str = "",
    wave_index: int | None = None,
    wave_name: str = "",
    item_id: str = "",
    flow_id: int | None = None,
    run_id: int | None = None,
    worktree_ref: str = "",
    step: str = "",
    exit_code: int | None = None,
    url: str = "",
    worker_session_uri: str = "",
    timeout_kind: str = "",
    error: str = "",
    failure_fingerprint: str = "",
    attempt_count: int = 0,
    max_recovery_attempts: int = 3,
    consecutive_same_fingerprint: int = 0,
    circuit_open: bool = False,
    auto_fix_tool_bugs: bool = False,
    summary: str = "",
) -> tuple[str, dict[str, Any]]:
    """Build ``(markdown_message, structured_dict)`` for engine lifecycle notifications."""
    remaining = max(0, int(max_recovery_attempts) - int(attempt_count))
    data: dict[str, Any] = {
        "source": "engine",
        "event": event,
        "pipeline_id": pipeline_id,
        "wave_index": wave_index,
        "item_id": item_id,
        "flow_id": flow_id,
        "run_id": run_id,
        "worker_session_uri": worker_session_uri,
        "timeout_kind": timeout_kind,
        "error": error,
        "failure_fingerprint": failure_fingerprint,
        "attempt_count": int(attempt_count),
        "max_recovery_attempts": int(max_recovery_attempts),
        "remaining_nudge_budget": remaining,
        "circuit_open": bool(circuit_open),
        "auto_fix_tool_bugs": bool(auto_fix_tool_bugs),
    }
    if worktree_ref:
        data["worktree_ref"] = worktree_ref
    if step:
        data["step"] = step
    if exit_code is not None:
        data["exit_code"] = int(exit_code)
    if url:
        data["url"] = url
    if summary:
        data["summary"] = summary

    if pipeline_id:
        target_label = f"pipeline `{pipeline_id}`"
    elif worktree_ref:
        target_label = f"flow #{flow_id} (`{worktree_ref}`)"
    else:
        target_label = f"flow #{flow_id}"
    lines = [f"[workagent] {target_label} — **{event}** (source=engine)"]
    if summary:
        lines.append(summary)
        if error and error.strip() and error not in summary:
            lines.append(f"Error: {error}")
    elif wave_index is not None or item_id:
        wlabel = f"Wave {wave_index}" + (f" (`{wave_name}`)" if wave_name else "") if wave_index is not None else ""
        parts = [p for p in (wlabel, f"item `{item_id}`" if item_id else "") if p]
        id_bits = [b for b in (f"flow #{flow_id}" if flow_id else "", f"run #{run_id}" if run_id else "") if b]
        detail = ", ".join(parts) + (f" ({', '.join(id_bits)})" if id_bits else "")
        if error:
            lines.append(f"{detail}: {error}")
        elif detail:
            lines.append(detail)
    elif error:
        lines.append(error)

    ctx_bits = [
        b
        for b in (
            f"worktree `{worktree_ref}`" if worktree_ref else "",
            f"step `{step}`" if step else "",
            f"run #{run_id}" if (run_id and not pipeline_id) else "",
            f"exit_code={int(exit_code)}" if exit_code is not None else "",
        )
        if b
    ]
    if ctx_bits:
        lines.append("Context: " + ", ".join(ctx_bits))
    if url:
        lines.append(f"PR/MR: {url}")

    if worker_session_uri:
        lines.append(f"Worker session: `{worker_session_uri}`")
    if failure_fingerprint:
        lines.append(
            f"Failure fingerprint: `{failure_fingerprint}` (repeat {consecutive_same_fingerprint}/2)"
        )
    if event in ("failed", "timeout", "item_failed"):
        lines.append(
            f"Recovery attempts: {attempt_count}/{max_recovery_attempts} "
            f"(remaining budget: {remaining}, circuit_open: {str(bool(circuit_open)).lower()})"
        )

    lines.append("")
    lines.append("```json")
    lines.append(json.dumps(data, separators=(",", ":")))
    lines.append("```")
    return "\n".join(lines), data


def check_worker_rate_limit(
    uri: str,
    *,
    pipeline_id: str = "",
    flow_id: int | None = None,
    run_id: int | None = None,
) -> tuple[bool, str]:
    """Enforce ``WORKAGENT_WORKER_NOTIFY_MAX`` and ``WORKAGENT_WORKER_NOTIFY_COOLDOWN_S``."""
    max_cap = _env_int("WORKAGENT_WORKER_NOTIFY_MAX", 5)
    cooldown_s = _env_float("WORKAGENT_WORKER_NOTIFY_COOLDOWN_S", 30.0)
    count, latest_iso = store.count_recent_worker_notifications(
        uri=uri,
        pipeline_id=pipeline_id,
        flow_id=flow_id,
        run_id=run_id,
    )
    if max_cap > 0 and count >= max_cap:
        return (False, f"worker notification cap reached ({count}/{max_cap}) for {uri}")
    if cooldown_s > 0 and latest_iso:
        try:
            latest_dt = datetime.fromisoformat(latest_iso.replace("Z", "+00:00"))
            elapsed = (datetime.now(timezone.utc) - latest_dt).total_seconds()
            if elapsed < cooldown_s:
                return (
                    False,
                    f"worker notification cooldown active ({elapsed:.1f}s < {cooldown_s:.0f}s) for {uri}",
                )
        except ValueError:
            pass
    return (True, "")


def deliver_notification(
    notification_id: int,
    message: str,
    *,
    metadata: dict[str, Any] | None = None,
    timeout_s: float = 120.0,
    max_retries: int = 2,
    backoffs: tuple[float, ...] = (2.0, 6.0),
    runner: Callable[..., Any] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Deliver a persisted notification synchronously with bounded transient retries."""
    row = store.get_notification(notification_id)
    if row is None:
        return {"id": notification_id, "status": "failed", "attempts": 0, "error": "notification not found"}

    try:
        parsed = parse_orchestrator_uri(row["uri"])
    except OrchestratorUriError as exc:
        updated = store.update_notification(
            notification_id, status="failed", attempts=1, error=str(exc)
        )
        return updated or {"id": notification_id, "status": "failed", "attempts": 1, "error": str(exc)}

    attempts = 0
    last_res: adapters.NotifyDeliveryResult | None = None
    for attempt in range(max_retries + 1):
        attempts += 1
        last_res = adapters.run_adapter_once(
            parsed,
            message,
            metadata=metadata,
            timeout_s=timeout_s,
            runner=runner,
        )
        if last_res.ok:
            updated = store.update_notification(
                notification_id,
                status="sent",
                attempts=attempts,
                exit_code=0,
                error="",
                delivered_at=_now_iso(),
            )
            return updated or {"id": notification_id, "status": "sent", "attempts": attempts}
        if not last_res.retryable or attempt >= max_retries:
            break
        wait_s = backoffs[attempt] if attempt < len(backoffs) else backoffs[-1] if backoffs else 0.0
        if wait_s > 0:
            sleep_fn(wait_s)

    err = last_res.error if last_res else "delivery failed"
    rc = last_res.exit_code if last_res else None
    updated = store.update_notification(
        notification_id,
        status="failed",
        attempts=attempts,
        exit_code=rc,
        error=err,
    )
    return updated or {"id": notification_id, "status": "failed", "attempts": attempts, "error": err}


def dispatch_notification_async(
    *,
    uri: str,
    event: str,
    message: str,
    metadata: dict[str, Any] | None = None,
    source: str = "engine",
    pipeline_id: str = "",
    wave_index: int | None = None,
    item_id: str = "",
    flow_id: int | None = None,
    run_id: int | None = None,
    fingerprint: str = "",
    timeout_s: float = 120.0,
    runner: Callable[..., Any] | None = None,
    spawner: Callable[[list[str]], Any] | None = None,
) -> dict[str, Any]:
    """Persist a notification row and dispatch delivery asynchronously (never raises).

    Production calls (``runner is None``) spawn a detached child worker
    (``python -m workagent _notify-deliver <id>`` with ``start_new_session=True``)
    so terminal notifications survive coordinator/flow exit. Tests passing an
    in-process ``runner`` run on a daemon thread.
    """
    try:
        try:
            parsed = parse_orchestrator_uri(uri)
        except OrchestratorUriError as exc:
            row = store.create_notification(
                source=source,
                event=event,
                uri=str(uri or ""),
                harness="",
                pipeline_id=pipeline_id,
                wave_index=wave_index,
                item_id=item_id,
                flow_id=flow_id,
                run_id=run_id,
                status="failed",
                payload={"message": message, **(metadata or {})},
                fingerprint=fingerprint,
            )
            updated = store.update_notification(
                int(row["id"]), status="failed", attempts=0, error=str(exc)
            )
            return updated or (row | {"error": str(exc)})

        eff_timeout = _env_float("WORKAGENT_NOTIFY_TIMEOUT_S", timeout_s)
        row = store.create_notification(
            source=source,
            event=event,
            uri=parsed.canonical,
            harness=parsed.scheme,
            pipeline_id=pipeline_id,
            wave_index=wave_index,
            item_id=item_id,
            flow_id=flow_id,
            run_id=run_id,
            status="pending",
            payload={"message": message, **(metadata or {})},
            fingerprint=fingerprint,
        )
        nid = int(row["id"])

        if runner is not None:
            def _worker() -> None:
                try:
                    deliver_notification(
                        nid,
                        message,
                        metadata=metadata,
                        timeout_s=eff_timeout,
                        runner=runner,
                    )
                except Exception:
                    pass

            t = threading.Thread(target=_worker, name=f"workagent-notify-{nid}", daemon=True)
            t.start()
            return row

        cmd = [sys.executable, "-m", "workagent", "_notify-deliver", str(nid), "--timeout", str(eff_timeout)]
        if spawner is not None:
            spawner(cmd)
        else:
            subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
            )
        return row
    except Exception as exc:
        return {"id": None, "status": "failed", "error": str(exc)}


def record_item_failure_state(
    pipeline_id: str,
    item: dict[str, Any],
    error: str,
    *,
    timeout_kind: str = "",
    max_recovery_attempts: int = 3,
    extra_updates: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute fingerprint, update recovery/circuit-breaker counters, and persist."""
    item_id = str(item["item_id"])
    fp = compute_failure_fingerprint(item_id, error, timeout_kind=timeout_kind)
    prev_fp = str(item.get("last_failure_fingerprint") or "")
    prev_consec = int(item.get("consecutive_same_fingerprint") or 0)
    consec = prev_consec + 1 if fp == prev_fp else 1
    recovery_attempts = int(item.get("recovery_attempts") or 0) + 1
    max_rec = int(max_recovery_attempts)
    circuit_open = consec >= 2 or (max_rec > 0 and recovery_attempts >= max_rec)
    updates: dict[str, Any] = {
        "recovery_attempts": recovery_attempts,
        "last_failure_fingerprint": fp,
        "consecutive_same_fingerprint": consec,
        "circuit_open": int(circuit_open),
        "timeout_kind": timeout_kind,
        **(extra_updates or {}),
    }
    store.update_pipeline_item(pipeline_id, item_id, **updates)
    return {
        "recovery_attempts": recovery_attempts,
        "last_failure_fingerprint": fp,
        "consecutive_same_fingerprint": consec,
        "circuit_open": circuit_open,
        "timeout_kind": timeout_kind,
    }


def _resolve_worker_session_uri(item: dict[str, Any]) -> str:
    try:
        from .orchestrator_uri import resolve_worker_session_uri

        return resolve_worker_session_uri(item) or ""
    except Exception:
        return ""


def _normalize_repo_entries(repo_entries: list[tuple[str, str]] | None) -> list[tuple[str, str]]:
    seen: set[tuple[str, str]] = set()
    out: list[tuple[str, str]] = []
    for pair in repo_entries or []:
        if not pair or len(pair) < 2:
            continue
        name = str(pair[0] or "").strip()
        path = str(pair[1] or "").strip()
        if not name and not path:
            continue
        key = (name, path)
        if key not in seen:
            seen.add(key)
            out.append(key)
    return out


def _repo_path_from_registry(repo_key: str, *, reg: dict[str, Any] | None = None) -> str:
    if not repo_key:
        return ""
    if reg is None:
        try:
            loaded = store.load_repos()
            reg = loaded if isinstance(loaded, dict) else {}
        except Exception:
            reg = {}
    info = reg.get(repo_key)
    if isinstance(info, dict) and info.get("path"):
        return str(info["path"]).strip()
    p = Path(repo_key).expanduser()
    return str(p.resolve()) if p.is_dir() else ""


def _pipeline_repo_context(
    detail: dict[str, Any],
    item: dict[str, Any] | None = None,
) -> tuple[list[tuple[str, str]], str]:
    keys: set[str] = set()
    for it in detail.get("items") or []:
        if isinstance(it, dict):
            rk = str(it.get("repo_key") or "").strip()
            if rk:
                keys.add(rk)
    if isinstance(item, dict):
        rk = str(item.get("repo_key") or "").strip()
        if rk:
            keys.add(rk)
    try:
        loaded = store.load_repos()
        reg = loaded if isinstance(loaded, dict) else {}
    except Exception:
        reg = {}
    entries = [(rk, _repo_path_from_registry(rk, reg=reg)) for rk in sorted(keys)]
    ws = ""
    if isinstance(item, dict):
        wt_ref = str(item.get("worktree_ref") or "").strip()
        if wt_ref:
            try:
                link = store.load_links(include_deleted=True).get(wt_ref, {})
                if isinstance(link, dict):
                    ws = str(link.get("worktree") or "").strip()
            except Exception:
                ws = ""
        if not ws:
            item_rk = str(item.get("repo_key") or "").strip()
            if item_rk:
                ws = _repo_path_from_registry(item_rk, reg=reg)
    if not ws:
        ws = next((p for _, p in entries if p), "")
    return entries, ws


def build_orchestrator_bootstrap_prompt(
    harness_name: str,
    *,
    scope: str,
    repo_entries: list[tuple[str, str]] | None = None,
    workspace: str = "",
    goal: str = "",
) -> str:
    """Build a harness-aware bootstrap prompt for minted orchestrators."""
    from . import prompts as _prompts

    safe_scope = re.sub(r"[^A-Za-z0-9._-]+", "-", (scope or "orchestrator").strip()).strip("-") or "orchestrator"
    entries = _normalize_repo_entries(repo_entries)
    ws = (workspace or "").strip() or next((p for _, p in entries if p), "")
    clean_goal = (goal or "").strip()
    orch_skill = _prompts.skill_ref("workagent-orchestrate", harness_name)

    if _prompts.is_gmd_harness(harness_name):
        gb_tasks_skill = _prompts.skill_ref("running-gembridge-tasks", harness_name)
        lines = [
            f"@Gembridge Use {orch_skill} and {gb_tasks_skill}.",
            "",
            f"Initialize an orchestrator thread for {safe_scope}.",
        ]
        if ws:
            lines.append(f"Workspace: {ws}")
        if entries:
            lines.append("Target repositories:")
            for name, path in entries:
                lines.append(f"- {name}: {path}" if (name and path) else f"- {name or path}")
        if clean_goal:
            lines.extend([
                "",
                "Goal:",
                clean_goal,
                "",
                "Interactive orchestrator session: do not call/wait on gmd__report_task_done.",
            ])
        else:
            lines.extend([
                "",
                "Standby only: do not start work or call/wait on gmd__report_task_done. Reply READY and wait for notifications.",
            ])
        return "\n".join(lines)

    lines = [
        f"Use {orch_skill}.",
        "",
        f"Initialize an orchestrator thread for {safe_scope}.",
    ]
    if ws:
        lines.append(f"Workspace: {ws}")
    if entries:
        lines.append("Target repositories:")
        for name, path in entries:
            lines.append(f"- {name}: {path}" if (name and path) else f"- {name or path}")
    if clean_goal:
        lines.extend([
            "",
            "Goal:",
            clean_goal,
        ])
    else:
        lines.extend([
            "",
            "Standby only: reply READY and wait for notifications.",
        ])
    return "\n".join(lines)


def callable_accepts_kwarg(fn: Callable[..., Any], name: str) -> bool:
    """Return True if *fn* accepts keyword argument *name* (explicitly or via ``**kwargs``)."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return True
    param = params.get(name)
    return param is not None and param.kind in (
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
        inspect.Parameter.KEYWORD_ONLY,
    )


def _mint_call_kwargs(
    fn: Callable[..., str],
    *,
    scope: str,
    repo_entries: list[tuple[str, str]] | None = None,
    workspace: str = "",
    bootstrap_prompt: str = "",
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {"scope": scope}
    extras: dict[str, Any] = {
        "repo_entries": repo_entries,
        "workspace": workspace,
        "bootstrap_prompt": bootstrap_prompt,
    }
    try:
        params = inspect.signature(fn).parameters
        accepts_varkw = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError):
        return kwargs
    for key, val in extras.items():
        if val is None or val == "":
            continue
        param = params.get(key)
        if accepts_varkw or (
            param is not None
            and param.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
        ):
            kwargs[key] = val
    return kwargs


class OrchestratorMintError(RuntimeError):
    """Raised when minting an orchestrator session URI fails and raise_on_error=True."""


def _summarize_stderr(stderr_text: str, *, max_chars: int = 300) -> str:
    """Return a concise single-line summary of the tail of *stderr_text*."""
    lines = [line.strip() for line in (stderr_text or "").splitlines() if line.strip()]
    if not lines:
        return ""
    joined = " | ".join(lines[-4:])
    if len(joined) > max_chars:
        return joined[: max_chars - 3].rstrip() + "..."
    return joined


def _terminate_process(proc: Any) -> None:
    """Best-effort terminate then kill *proc* (and its process group if available)."""
    pid = getattr(proc, "pid", None)
    use_pg = isinstance(pid, int) and pid > 0 and hasattr(os, "killpg")
    term_sent = False
    if use_pg:
        try:
            os.killpg(pid, signal.SIGTERM)
            term_sent = True
        except OSError:
            term_sent = False
    if not term_sent:
        term = getattr(proc, "terminate", None)
        if callable(term):
            try:
                term()
            except OSError:
                pass
    poll = getattr(proc, "poll", None)
    try:
        wait_fn = getattr(proc, "wait", None)
        if callable(wait_fn):
            wait_fn(timeout=0.5)
            if not callable(poll) or poll() is not None:
                return
    except Exception:
        pass
    if not callable(poll) or poll() is None:
        kill_sent = False
        if use_pg:
            try:
                os.killpg(pid, signal.SIGKILL)
                kill_sent = True
            except OSError:
                kill_sent = False
        if not kill_sent:
            kill_fn = getattr(proc, "kill", None)
            if callable(kill_fn):
                try:
                    kill_fn()
                except OSError:
                    pass


def _extract_agy_uri_from_line(line: str) -> str:
    try:
        ev = json.loads(line)
    except (ValueError, TypeError):
        return ""
    if not isinstance(ev, dict):
        return ""
    cid = str(ev.get("conversation_id") or "").strip()
    if not cid and isinstance(ev.get("result"), dict):
        cid = str(ev["result"].get("conversation_id") or "").strip()
    if cid:
        return format_orchestrator_uri(AgyAcpHarness.name, "conversation", cid)
    return ""


def _extract_gmd_uri_from_line(line: str) -> str:
    try:
        ev = json.loads(line)
    except (ValueError, TypeError):
        return ""
    if not isinstance(ev, dict):
        return ""
    chat_url = str(ev.get("chat_url") or "").strip()
    if chat_url.startswith("https://"):
        return format_orchestrator_uri(GmdHarness.name, "chat", chat_url)
    return ""


def _mint_via_streaming_popen(
    argv: list[str],
    *,
    harness: str,
    extract_uri: Callable[[str], str],
    timeout_s: float = 60.0,
    popen: Callable[..., Any] | None = None,
) -> tuple[str, str]:
    """Stream stdout from *argv* and return as soon as a session URI is emitted.

    Once a URI is captured, background daemon threads continue draining stdout
    and stderr and reap the child process with ``wait()`` so the initial turn
    can finish undisturbed without blocking the caller or hitting SIGPIPE.
    """
    popen_fn = popen or subprocess.Popen
    try:
        proc = popen_fn(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            start_new_session=True,
        )
    except Exception as exc:
        return "", f"failed to launch {harness}: {exc}"

    found_event = threading.Event()
    done_event = threading.Event()
    lock = threading.Lock()
    captured_uri = ""
    stderr_lines: deque[str] = deque(maxlen=32)

    def _drain_stderr() -> None:
        err_stream = getattr(proc, "stderr", None)
        if err_stream is None:
            return
        try:
            for raw in err_stream:
                line = str(raw).strip()
                if line:
                    with lock:
                        stderr_lines.append(line)
        except Exception:
            pass
        finally:
            try:
                err_stream.close()
            except Exception:
                pass

    def _read_and_drain_stdout() -> None:
        nonlocal captured_uri
        out_stream = getattr(proc, "stdout", None)
        try:
            if out_stream is not None:
                for raw in out_stream:
                    if not found_event.is_set():
                        line = str(raw).strip()
                        if line:
                            uri = extract_uri(line)
                            if uri:
                                with lock:
                                    captured_uri = uri
                                found_event.set()
        except Exception:
            pass
        finally:
            if out_stream is not None:
                try:
                    out_stream.close()
                except Exception:
                    pass
            try:
                wait_fn = getattr(proc, "wait", None)
                if callable(wait_fn):
                    wait_fn()
            except Exception:
                pass
            done_event.set()
            found_event.set()

    t_err = threading.Thread(target=_drain_stderr, name=f"mint-{harness}-stderr", daemon=True)
    t_out = threading.Thread(target=_read_and_drain_stdout, name=f"mint-{harness}-stdout", daemon=True)
    t_err.start()
    t_out.start()

    signaled = found_event.wait(timeout=timeout_s)
    with lock:
        uri = captured_uri

    if uri:
        if harness == AgyAcpHarness.name:
            poll_fn = getattr(proc, "poll", None)
            rc = poll_fn() if callable(poll_fn) else getattr(proc, "returncode", None)
            if rc not in (None, 0):
                done_event.wait(timeout=0.5)
                t_err.join(timeout=0.5)
                with lock:
                    err_summary = _summarize_stderr("\n".join(stderr_lines))
                detail = f"{harness} exited with code {rc}"
                if err_summary:
                    detail = f"{detail}: {err_summary}"
                return "", detail
        return uri, ""

    if not signaled:
        _terminate_process(proc)
        done_event.wait(timeout=2.0)
        t_err.join(timeout=0.5)
        with lock:
            err_summary = _summarize_stderr("\n".join(stderr_lines))
        detail = f"timed out after {timeout_s:g}s waiting for {harness} session URI"
        if err_summary:
            detail = f"{detail} (stderr: {err_summary})"
        return "", detail

    done_event.wait(timeout=1.0)
    t_err.join(timeout=0.5)
    rc = getattr(proc, "returncode", None)
    with lock:
        err_summary = _summarize_stderr("\n".join(stderr_lines))
    detail = f"{harness} returned no session URI (exit={rc})"
    if err_summary:
        detail = f"{detail}: {err_summary}"
    return "", detail


def mint_orchestrator_uri(
    harness_name: str,
    *,
    scope: str,
    bootstrap_prompt: str = "",
    repo_entries: list[tuple[str, str]] | None = None,
    workspace: str = "",
    goal: str = "",
    model: str = "",
    effort: str = "",
    runner: Callable[..., Any] | None = None,
    popen: Callable[..., Any] | None = None,
    timeout_s: float = 60.0,
    raise_on_error: bool = False,
) -> str:
    """Mint a dedicated orchestrator session URI for *harness_name* and *scope*."""
    harness = (harness_name or "").strip().lower()
    safe_scope = re.sub(r"[^A-Za-z0-9._-]+", "-", (scope or "orchestrator").strip()).strip("-") or "orchestrator"
    clean_model = (model or "").strip()
    if clean_model.lower() == "no-model":
        clean_model = ""
    clean_effort = (effort or "").strip()
    if clean_effort.lower() == "no-effort":
        clean_effort = ""

    def _fail(reason: str) -> str:
        print(
            f"warning: failed to auto-mint {harness or harness_name} orchestrator URI for {safe_scope}: {reason}",
            file=sys.stderr,
            flush=True,
        )
        if raise_on_error:
            raise OrchestratorMintError(reason)
        return ""

    if harness == OmpAcpHarness.name:
        from . import store_sqlite as sq

        path = sq.runs_dir() / OmpAcpHarness.name / "orchestrator" / f"{safe_scope}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        return format_orchestrator_uri(OmpAcpHarness.name, "file", str(path.resolve()))
    if harness == AgyAcpHarness.name:
        binary = AgyAcpHarness.binary
        try:
            from . import backend

            h = backend.get_harness(AgyAcpHarness.name)
            candidate = getattr(h, "binary", "") or AgyAcpHarness.binary
            binary = shutil.which(candidate) or shutil.which(AgyAcpHarness.name) or candidate
        except Exception:
            binary = shutil.which(AgyAcpHarness.binary) or shutil.which(AgyAcpHarness.name) or AgyAcpHarness.binary
        prompt = bootstrap_prompt if bootstrap_prompt.strip() else build_orchestrator_bootstrap_prompt(
            harness,
            scope=safe_scope,
            repo_entries=repo_entries,
            workspace=workspace,
            goal=goal,
        )
        argv = [binary, "--dangerously-skip-permissions", "--output-format", "stream-json"]
        if clean_model:
            argv.extend(["--model", clean_model])
        if clean_effort:
            argv.extend(["--effort", clean_effort])
        argv.append(f"-p={prompt}")
        if runner is not None:
            try:
                proc = runner(
                    argv,
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                    check=False,
                )
            except Exception as exc:
                return _fail(str(exc))
            rc = getattr(proc, "returncode", None)
            stdout = str(getattr(proc, "stdout", "") or "")
            stderr = str(getattr(proc, "stderr", "") or "")
            if rc == 0:
                for line in stdout.splitlines():
                    s = line.strip()
                    if not s:
                        continue
                    uri = _extract_agy_uri_from_line(s)
                    if uri:
                        return uri
            err_summary = _summarize_stderr(stderr)
            detail = f"{AgyAcpHarness.name} returned no conversation_id (exit={rc})"
            if err_summary:
                detail = f"{detail}: {err_summary}"
            return _fail(detail)
        uri, err = _mint_via_streaming_popen(
            argv,
            harness=AgyAcpHarness.name,
            extract_uri=_extract_agy_uri_from_line,
            timeout_s=timeout_s,
            popen=popen,
        )
        if uri:
            return uri
        return _fail(err)
    if harness == GmdHarness.name:
        binary = resolve_gmd_binary()
        prompt = bootstrap_prompt if bootstrap_prompt.strip() else build_orchestrator_bootstrap_prompt(
            harness,
            scope=safe_scope,
            repo_entries=repo_entries,
            workspace=workspace,
            goal=goal,
        )
        argv = [binary, "ask", "--stream", "--json", "--headless", "--no-prefix"]
        if clean_model:
            argv.extend(["--model", clean_model])
        argv.append(prompt)
        if runner is not None:
            try:
                proc = runner(
                    argv,
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                    check=False,
                )
            except Exception as exc:
                return _fail(str(exc))
            stdout = str(getattr(proc, "stdout", "") or "")
            stderr = str(getattr(proc, "stderr", "") or "")
            for line in reversed(stdout.splitlines()):
                s = line.strip()
                if not s:
                    continue
                uri = _extract_gmd_uri_from_line(s)
                if uri:
                    return uri
            rc = getattr(proc, "returncode", None)
            err_summary = _summarize_stderr(stderr)
            detail = f"{GmdHarness.name} returned no https chat_url (exit={rc})"
            if err_summary:
                detail = f"{detail}: {err_summary}"
            return _fail(detail)
        uri, err = _mint_via_streaming_popen(
            argv,
            harness=GmdHarness.name,
            extract_uri=_extract_gmd_uri_from_line,
            timeout_s=timeout_s,
            popen=popen,
        )
        if uri:
            return uri
        return _fail(err)
    return _fail(f"unsupported orchestrator harness {harness_name!r}")


def _discover_prior_notification_uri(
    *,
    flow_id: int | None = None,
    pipeline_id: str = "",
) -> str:
    """Find the most recent valid orchestrator URI already recorded for this flow/pipeline."""
    pid = (pipeline_id or "").strip()
    fid = int(flow_id) if flow_id and int(flow_id) > 0 else None
    if not pid and fid is None:
        return ""
    try:
        rows = (
            store.list_notifications(pipeline_id=pid, limit=20)
            if pid
            else store.list_notifications(flow_id=fid, limit=20)
        )
    except Exception:
        return ""
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        raw = str(row.get("uri") or "").strip()
        if not raw:
            continue
        try:
            return parse_orchestrator_uri(raw).canonical
        except OrchestratorUriError:
            continue
    return ""


def _discover_recent_orchestrate_run_uri(
    *,
    harness: str = "",
    repo_entries: list[tuple[str, str]] | None = None,
    limit: int = 20,
) -> str:
    """Find the latest matching-harness `orchestrate` run with a valid orchestrator URI."""
    from . import store_sqlite as sq

    db = sq.db_path()
    if not db.exists():
        return ""
    norm_harness = (harness or "").strip().lower()
    clauses = ["command = 'orchestrate'", "COALESCE(state, '') != 'preview'"]
    params: list[Any] = []
    if norm_harness:
        clauses.append("LOWER(COALESCE(harness_name, '')) = ?")
        params.append(norm_harness)
    params.append(max(1, int(limit)))
    try:
        conn = sq.connect(db)
        try:
            rows = conn.execute(
                f"SELECT id, metadata FROM runs WHERE {' AND '.join(clauses)} ORDER BY id DESC LIMIT ?",
                params,
            ).fetchall()
        finally:
            conn.close()
    except Exception:
        return ""
    if not rows:
        return ""

    target_repos = {name for name, _ in _normalize_repo_entries(repo_entries) if name}
    candidates: list[int] = []
    for row in rows:
        rid = int(row[0])
        raw_meta = row[1]
        meta: dict[str, Any] = {}
        if isinstance(raw_meta, str) and raw_meta.strip():
            try:
                parsed = json.loads(raw_meta)
                if isinstance(parsed, dict):
                    meta = parsed
            except (ValueError, TypeError):
                meta = {}
        elif isinstance(raw_meta, dict):
            meta = raw_meta
        run_repos = meta.get("repos")
        run_repo_set = (
            {str(r).strip() for r in run_repos if str(r).strip()}
            if isinstance(run_repos, list)
            else set()
        )
        if not target_repos or not run_repo_set or (target_repos & run_repo_set):
            candidates.append(rid)

    for rid in candidates:
        try:
            resolved = resolve_orchestrator_uri_from_run(rid) or ""
        except Exception:
            resolved = ""
        if not resolved:
            continue
        try:
            return parse_orchestrator_uri(resolved).canonical
        except OrchestratorUriError:
            continue
    return ""


def resolve_or_auto_mint_orchestrator_uri(
    *,
    existing_uri: str = "",
    parent_run_id: int | None = None,
    flow_id: int | None = None,
    pipeline_id: str = "",
    event: str,
    enabled_events: set[str] | frozenset[str],
    scope: str,
    auto_harness: str | None = None,
    repo_entries: list[tuple[str, str]] | None = None,
    workspace: str = "",
    bootstrap_prompt: str = "",
    persist_fn: Callable[[str], None] | None = None,
    mint_fn: Callable[..., str] | None = None,
) -> str:
    """Resolve an existing/parent/prior orchestrator URI or lazily mint one on failure/gate."""
    if event not in enabled_events:
        return ""
    cur = (existing_uri or "").strip()
    if cur:
        return cur

    def _persist_and_return(resolved_uri: str) -> str:
        if persist_fn is not None:
            try:
                persist_fn(resolved_uri)
            except Exception:
                pass
        return resolved_uri

    if parent_run_id:
        try:
            resolved = resolve_orchestrator_uri_from_run(int(parent_run_id)) or ""
        except Exception:
            resolved = ""
        if resolved:
            return _persist_and_return(resolved)

    prior_uri = _discover_prior_notification_uri(flow_id=flow_id, pipeline_id=pipeline_id)
    if prior_uri:
        return _persist_and_return(prior_uri)

    if event not in AUTO_MINT_EVENTS:
        return ""
    harness = (auto_harness if auto_harness is not None else store.auto_orchestrator_harness()).strip().lower()
    if not harness:
        return ""

    recent_orch_uri = _discover_recent_orchestrate_run_uri(
        harness=harness,
        repo_entries=repo_entries,
    )
    if recent_orch_uri:
        return _persist_and_return(recent_orch_uri)

    fn = mint_fn or mint_orchestrator_uri
    mint_kwargs = _mint_call_kwargs(
        fn,
        scope=scope,
        repo_entries=repo_entries,
        workspace=workspace,
        bootstrap_prompt=bootstrap_prompt,
    )
    try:
        raw = fn(harness, **mint_kwargs)
    except Exception:
        return ""
    if not raw:
        return ""
    try:
        canonical = parse_orchestrator_uri(raw).canonical
    except OrchestratorUriError:
        return ""
    return _persist_and_return(canonical)


def emit_pipeline_notification(
    detail: dict[str, Any],
    *,
    event: str,
    wave_index: int | None = None,
    wave_name: str = "",
    item: dict[str, Any] | None = None,
    error: str = "",
    timeout_kind: str = "",
    summary: str = "",
    repo_entries: list[tuple[str, str]] | None = None,
    workspace: str = "",
) -> dict[str, Any] | None:
    """Emit an async engine notification if the pipeline has a URI and enables *event*."""
    raw_on = detail.get("notify_on")
    if isinstance(raw_on, list) and raw_on:
        enabled = {str(x).strip() for x in raw_on if str(x).strip()}
    else:
        enabled = set(DEFAULT_NOTIFY_ON)
    if event not in enabled:
        return None

    pipeline_id = str(detail.get("id") or "")

    def _persist(new_uri: str) -> None:
        detail["notify_orchestrator_uri"] = new_uri
        if pipeline_id:
            store.update_pipeline(pipeline_id, notify_orchestrator_uri=new_uri)

    resolved_repos, resolved_workspace = repo_entries, workspace
    if resolved_repos is None or not resolved_workspace:
        fallback_repos, fallback_ws = _pipeline_repo_context(detail, item=item)
        if resolved_repos is None:
            resolved_repos = fallback_repos
        if not resolved_workspace:
            resolved_workspace = fallback_ws

    raw_parent = detail.get("parent_run_id")
    parent_rid = int(raw_parent) if raw_parent else None
    uri = resolve_or_auto_mint_orchestrator_uri(
        existing_uri=str(detail.get("notify_orchestrator_uri") or ""),
        parent_run_id=parent_rid,
        pipeline_id=pipeline_id,
        event=event,
        enabled_events=enabled,
        scope=f"pipeline-{pipeline_id or 'unknown'}",
        repo_entries=resolved_repos,
        workspace=resolved_workspace,
        persist_fn=_persist,
    )
    if not uri:
        return None

    item = item or {}
    run_id = item.get("run_id")
    flow_id = item.get("flow_id")
    worker_uri = _resolve_worker_session_uri(item)
    fp = str(item.get("last_failure_fingerprint") or "")
    attempt_count = int(item.get("recovery_attempts") or 0)
    max_rec = int(detail.get("max_recovery_attempts") if detail.get("max_recovery_attempts") is not None else 3)
    consec = int(item.get("consecutive_same_fingerprint") or 0)
    circuit_open = bool(item.get("circuit_open"))

    msg, payload = build_engine_notification_payload(
        event=event,
        pipeline_id=pipeline_id,
        wave_index=wave_index,
        wave_name=wave_name,
        item_id=str(item.get("item_id") or ""),
        flow_id=int(flow_id) if flow_id else None,
        run_id=int(run_id) if run_id else None,
        worktree_ref=str(item.get("worktree_ref") or ""),
        worker_session_uri=worker_uri,
        timeout_kind=timeout_kind or str(item.get("timeout_kind") or ""),
        error=error,
        failure_fingerprint=fp,
        attempt_count=attempt_count,
        max_recovery_attempts=max_rec,
        consecutive_same_fingerprint=consec,
        circuit_open=circuit_open,
        auto_fix_tool_bugs=bool(detail.get("auto_fix_tool_bugs", False)),
        summary=summary,
    )
    return dispatch_notification_async(
        uri=uri,
        event=event,
        message=msg,
        metadata=payload,
        source="engine",
        pipeline_id=pipeline_id,
        wave_index=wave_index,
        item_id=str(item.get("item_id") or ""),
        flow_id=int(flow_id) if flow_id else None,
        run_id=int(run_id) if run_id else None,
        fingerprint=fp,
    )
