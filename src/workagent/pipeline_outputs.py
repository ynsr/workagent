"""Pipeline filesystem paths, child stdout ID extraction, and output collection."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import store


def pipelines_dir() -> Path:
    p = store.config_dir() / "pipelines"
    p.mkdir(parents=True, exist_ok=True)
    return p


def pipeline_log_path(pipeline_id: str) -> Path:
    return pipelines_dir() / f"{pipeline_id}.log"


def upstream_snapshot_path(pipeline_id: str, item_id: str) -> Path:
    d = pipelines_dir() / pipeline_id
    d.mkdir(parents=True, exist_ok=True)
    return d / f"upstream-{item_id}.json"


def item_stdout_path(pipeline_id: str, item_id: str) -> Path:
    d = pipelines_dir() / pipeline_id
    d.mkdir(parents=True, exist_ok=True)
    return d / f"item-{item_id}.stdout.json"


def item_stderr_path(pipeline_id: str, item_id: str) -> Path:
    d = pipelines_dir() / pipeline_id
    d.mkdir(parents=True, exist_ok=True)
    return d / f"item-{item_id}.stderr.log"


def extract_child_ids(stdout_path: Path | None, kind: str) -> tuple[int | None, int | None]:
    """Extract ``(flow_id, run_id)`` from the last JSON object in a child's stdout file."""
    if stdout_path is None or not stdout_path.is_file():
        return None, None
    try:
        text = stdout_path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None, None
    if not text:
        return None, None
    payload: dict[str, Any] | None = None
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            payload = parsed
    except ValueError:
        for line in reversed(text.splitlines()):
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                parsed = json.loads(line)
                if isinstance(parsed, dict):
                    payload = parsed
                    break
            except ValueError:
                continue
    if payload is None:
        return None, None

    def _as_int(val: Any) -> int | None:
        if val is None or isinstance(val, bool):
            return None
        try:
            return int(val)
        except (TypeError, ValueError):
            return None

    flow_id = _as_int(payload.get("flow_id"))
    if flow_id is None and kind == "flow":
        flow_id = _as_int(payload.get("flow"))
    if flow_id is None and kind == "flow":
        flow_id = _as_int(payload.get("id"))
    run_id = _as_int(payload.get("run_id"))
    if run_id is None:
        run_id = _as_int(payload.get("db_run_id"))
    return flow_id, run_id


def collect_item_outputs(item: dict[str, Any]) -> dict[str, Any]:
    """Collect structured outputs for a completed pipeline item."""
    out: dict[str, Any] = {
        "status": str(item.get("status") or "done"),
        "flow_id": item.get("flow_id"),
        "run_id": item.get("run_id"),
        "worktree_ref": "",
        "branch": "",
        "pr_url": "",
        "merged_sha": "",
        "artifact_ids": [],
    }
    target = str(item.get("canonical_target") or "").strip()
    try:
        links = store.load_links(include_inactive=True, include_deleted=True)
        entry = links.get(target) if target else None
        if isinstance(entry, dict):
            out["worktree_ref"] = target
            out["branch"] = str(entry.get("branch") or "")
            out["pr_url"] = str(entry.get("pr_url") or "")
            out["merged_sha"] = str(entry.get("merged_sha") or "")
    except Exception:
        pass
    if out["worktree_ref"]:
        try:
            arts = store.list_artifacts(worktree_ref=out["worktree_ref"])
            started = str(item.get("started_at") or "")
            out["artifact_ids"] = [
                str(a["id"])
                for a in arts
                if not started or str(a.get("updated_at") or "") >= started
            ]
        except Exception:
            pass
    return out
