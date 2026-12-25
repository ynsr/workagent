"""Notification payload builder, failure fingerprinting, rate limiter, and delivery."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable

from . import notify_adapters as adapters
from . import store
from .orchestrator_uri import OrchestratorUriError, parse_orchestrator_uri

DEFAULT_NOTIFY_ON: tuple[str, ...] = ("done", "waiting_approval", "failed", "timeout")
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

    target_label = f"pipeline `{pipeline_id}`" if pipeline_id else f"flow #{flow_id}"
    lines = [f"[workagent] {target_label} — **{event}** (source=engine)"]
    if summary:
        lines.append(summary)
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
) -> dict[str, Any] | None:
    """Emit an async engine notification if the pipeline has a URI and enables *event*."""
    uri = str(detail.get("notify_orchestrator_uri") or "").strip()
    if not uri:
        return None
    raw_on = detail.get("notify_on")
    if isinstance(raw_on, list) and raw_on:
        enabled = {str(x).strip() for x in raw_on if str(x).strip()}
    else:
        enabled = set(DEFAULT_NOTIFY_ON)
    if event not in enabled:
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
        pipeline_id=str(detail.get("id") or ""),
        wave_index=wave_index,
        wave_name=wave_name,
        item_id=str(item.get("item_id") or ""),
        flow_id=int(flow_id) if flow_id else None,
        run_id=int(run_id) if run_id else None,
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
        pipeline_id=str(detail.get("id") or ""),
        wave_index=wave_index,
        item_id=str(item.get("item_id") or ""),
        flow_id=int(flow_id) if flow_id else None,
        run_id=int(run_id) if run_id else None,
        fingerprint=fp,
    )
