"""Watchdog duration parsing, activity mtime probe, evaluation, and termination."""
from __future__ import annotations

import os
import re
import signal
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_IDLE_TIMEOUT_S = 900
DEFAULT_STEP_TIMEOUT_S = 3600
DEFAULT_WAVE_TIMEOUT_S = 10800

_DUR_TOKEN_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(h|m|s)", re.IGNORECASE)
_PURE_NUM_RE = re.compile(r"^\d+(?:\.\d+)?$")


def parse_duration_seconds(raw: str | int | float | None) -> int:
    """Parse a duration (``'15m'``, ``'1h30m'``, ``'900s'``, ``900``, ``'0'``, ``'off'``) to seconds."""
    if raw is None:
        raise ValueError("duration cannot be None")
    if isinstance(raw, bool):
        raise ValueError(f"invalid duration: {raw!r}")
    if isinstance(raw, (int, float)):
        val = int(round(float(raw)))
        if val < 0:
            raise ValueError(f"duration must be >= 0: {raw!r}")
        return val
    text = str(raw).strip().lower()
    if not text:
        raise ValueError("duration must not be empty")
    if text in ("0", "0s", "0m", "0h", "off", "none", "disabled"):
        return 0
    if text.startswith("-"):
        raise ValueError(f"duration must be >= 0: {raw!r}")
    if _PURE_NUM_RE.match(text):
        return int(round(float(text)))
    tokens = list(_DUR_TOKEN_RE.finditer(text))
    if not tokens:
        raise ValueError(f"invalid duration: {raw!r}")
    consumed = "".join(m.group(0) for m in tokens).replace(" ", "")
    if consumed.lower() != text.replace(" ", ""):
        raise ValueError(f"invalid duration: {raw!r}")
    total = 0.0
    for m in tokens:
        num = float(m.group(1))
        unit = m.group(2).lower()
        mult = 3600.0 if unit == "h" else (60.0 if unit == "m" else 1.0)
        total += num * mult
    return int(round(total))


def _env_timeout(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return parse_duration_seconds(raw)
    except ValueError:
        return default


def _pick_timeout(
    candidates: list[Any],
    env_var: str,
    default: int,
) -> int:
    for val in candidates:
        if val is None or val == "":
            continue
        return parse_duration_seconds(val)
    return _env_timeout(env_var, default)


def resolve_timeout_settings(
    *,
    item_spec: dict[str, Any] | None = None,
    wave_spec: dict[str, Any] | None = None,
    pipeline_cfg: dict[str, Any] | None = None,
) -> dict[str, int]:
    """Resolve effective timeout seconds: item > wave > pipeline > env > default.

    Interactive ``run_mode == "terminal"`` items are exempt from default/inherited
    item watchdogs (returning ``0``) unless explicitly overridden on ``item_spec``.
    """
    i_spec = item_spec or {}
    w_spec = wave_spec or {}
    p_cfg = pipeline_cfg or {}
    is_terminal = str(i_spec.get("run_mode") or "").strip().lower() == "terminal"
    item_idle = i_spec.get("idle_timeout") if i_spec.get("idle_timeout") not in (None, "") else i_spec.get("idle_timeout_s")
    item_step = i_spec.get("step_timeout") if i_spec.get("step_timeout") not in (None, "") else i_spec.get("step_timeout_s")
    return {
        "idle_timeout_s": (
            parse_duration_seconds(item_idle)
            if item_idle not in (None, "")
            else (
                0
                if is_terminal
                else _pick_timeout(
                    [
                        w_spec.get("idle_timeout"),
                        w_spec.get("idle_timeout_s"),
                        p_cfg.get("idle_timeout"),
                        p_cfg.get("idle_timeout_s"),
                    ],
                    "WORKAGENT_IDLE_TIMEOUT_S",
                    DEFAULT_IDLE_TIMEOUT_S,
                )
            )
        ),
        "step_timeout_s": (
            parse_duration_seconds(item_step)
            if item_step not in (None, "")
            else (
                0
                if is_terminal
                else _pick_timeout(
                    [
                        w_spec.get("step_timeout"),
                        w_spec.get("step_timeout_s"),
                        p_cfg.get("step_timeout"),
                        p_cfg.get("step_timeout_s"),
                    ],
                    "WORKAGENT_STEP_TIMEOUT_S",
                    DEFAULT_STEP_TIMEOUT_S,
                )
            )
        ),
        "wave_timeout_s": _pick_timeout(
            [
                w_spec.get("wave_timeout"),
                w_spec.get("wave_timeout_s"),
                p_cfg.get("wave_timeout"),
                p_cfg.get("wave_timeout_s"),
            ],
            "WORKAGENT_WAVE_TIMEOUT_S",
            DEFAULT_WAVE_TIMEOUT_S,
        ),
    }


def _parse_iso_epoch(raw: Any) -> float | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return float(dt.timestamp())
    except ValueError:
        return None


def latest_activity_epoch(paths: list[Path], *, floor_epoch: float) -> float:
    """Return max ``st_mtime`` across item-scoped *paths*, floored at *floor_epoch*."""
    latest = float(floor_epoch)
    for p in paths:
        try:
            if p and p.is_file():
                mt = float(p.stat().st_mtime)
                if mt > latest:
                    latest = mt
        except OSError:
            continue
    return latest


def probe_item_activity_epoch(
    paths: list[Path],
    *,
    floor_epoch: float,
    flow_id: int | None = None,
    run_id: int | None = None,
    db_path: Path | None = None,
) -> float:
    """Return max activity epoch across item files, child transcripts, and DB rows."""
    latest = float(floor_epoch)
    probe_paths: list[Path] = [Path(p) for p in paths if p is not None]

    def _bump_iso(val: Any) -> None:
        nonlocal latest
        ep = _parse_iso_epoch(val)
        if ep is not None and ep > latest:
            latest = ep

    if flow_id or run_id:
        try:
            from . import store_sqlite as _sq

            db = db_path if db_path is not None else _sq.db_path()
            if db.exists():
                conn = _sq.connect(db)
                conn.row_factory = sqlite3.Row
                try:
                    item_run_ids: set[int] = set()
                    if flow_id:
                        fid = int(flow_id)
                        frow = conn.execute(
                            "SELECT created_at, modified_at FROM flows WHERE id = ?",
                            (fid,),
                        ).fetchone()
                        if frow is not None:
                            _bump_iso(frow["created_at"])
                            _bump_iso(frow["modified_at"])
                        rrows = conn.execute(
                            "SELECT id, file_path, created_at, finished_at FROM runs "
                            "WHERE flow_id = ? AND command != 'orchestrate'",
                            (fid,),
                        ).fetchall()
                        for rrow in rrows:
                            item_run_ids.add(int(rrow["id"]))
                            fp = str(rrow["file_path"] or "").strip()
                            if fp:
                                probe_paths.append(Path(fp))
                            _bump_iso(rrow["created_at"])
                            _bump_iso(rrow["finished_at"])
                    if run_id:
                        rid = int(run_id)
                        rrows = conn.execute(
                            "SELECT id, file_path, created_at, finished_at FROM runs "
                            "WHERE (id = ? OR parent_run_id = ?) AND command != 'orchestrate'",
                            (rid, rid),
                        ).fetchall()
                        for rrow in rrows:
                            item_run_ids.add(int(rrow["id"]))
                            fp = str(rrow["file_path"] or "").strip()
                            if fp:
                                probe_paths.append(Path(fp))
                            _bump_iso(rrow["created_at"])
                            _bump_iso(rrow["finished_at"])
                    if item_run_ids:
                        ids_list = sorted(item_run_ids)
                        ph = ",".join("?" for _ in ids_list)
                        ev_row = conn.execute(
                            f"SELECT MAX(created_at) AS max_ts FROM run_events "
                            f"WHERE run_id IN ({ph}) OR step_run_id IN ({ph})",
                            ids_list + ids_list,
                        ).fetchone()
                        if ev_row is not None and ev_row["max_ts"] is not None:
                            ev_ep = float(ev_row["max_ts"])
                            if ev_ep > latest:
                                latest = ev_ep
                finally:
                    conn.close()
        except Exception:
            pass

    seen: set[Path] = set()
    unique_paths: list[Path] = []
    for p in probe_paths:
        if p not in seen:
            seen.add(p)
            unique_paths.append(p)
    return latest_activity_epoch(unique_paths, floor_epoch=latest)


def evaluate_item_timeout(
    *,
    started_epoch: float,
    activity_epoch: float,
    now_epoch: float,
    step_timeout_s: int,
    idle_timeout_s: int,
) -> tuple[str, float, int] | None:
    """Return ``(timeout_kind, elapsed_s, limit_s)`` or ``None`` if within limits."""
    wall_elapsed = max(0.0, float(now_epoch) - float(started_epoch))
    if step_timeout_s > 0 and wall_elapsed >= step_timeout_s:
        return ("wall", wall_elapsed, int(step_timeout_s))
    idle_elapsed = max(0.0, float(now_epoch) - float(activity_epoch))
    if idle_timeout_s > 0 and idle_elapsed >= idle_timeout_s:
        return ("idle", idle_elapsed, int(idle_timeout_s))
    return None


def evaluate_wave_timeout(
    *,
    started_epoch: float,
    now_epoch: float,
    wave_timeout_s: int,
) -> tuple[str, float, int] | None:
    """Return ``('wave_wall', elapsed_s, limit_s)`` or ``None`` if within limit."""
    elapsed = max(0.0, float(now_epoch) - float(started_epoch))
    if wave_timeout_s > 0 and elapsed >= wave_timeout_s:
        return ("wave_wall", elapsed, int(wave_timeout_s))
    return None


def terminate_process_group(proc: Any, *, grace_s: float = 5.0) -> None:
    """Send ``SIGTERM`` to *proc*'s process group, wait *grace_s*, then ``SIGKILL``."""
    pid = getattr(proc, "pid", None)
    if not pid or int(pid) <= 0:
        return
    try:
        os.killpg(int(pid), signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.terminate()
        except Exception:
            pass
    deadline = time.monotonic() + max(0.0, float(grace_s))
    while time.monotonic() < deadline:
        try:
            if proc.poll() is not None:
                return
        except Exception:
            return
        time.sleep(0.05)
    try:
        if proc.poll() is None:
            try:
                os.killpg(int(pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                proc.kill()
    except Exception:
        pass
