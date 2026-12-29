"""Owner-aware orchestrator resolution, triage prompt building, and attach service."""
from __future__ import annotations

import inspect
import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Callable

from . import notify_service
from . import prompts as _prompts
from . import store
from . import store_flows
from . import store_pipelines
from . import store_sqlite as sq
from .acp_harness import OmpAcpHarness
from .agy_harness import AgyAcpHarness
from .gmd_harness import GmdHarness
from .orchestrator_uri import (
    OrchestratorUriError,
    describe_orchestrator_uri,
    parse_orchestrator_uri,
)

VALID_OWNER_TYPES: frozenset[str] = frozenset({"pipeline", "flow", "run"})
VALID_ORCHESTRATOR_HARNESSES: frozenset[str] = frozenset(
    {GmdHarness.name, AgyAcpHarness.name, OmpAcpHarness.name}
)

_OWNER_LOCKS_GUARD = threading.Lock()
_OWNER_LOCKS: dict[tuple[str, str], threading.Lock] = {}


def _owner_lock(owner_type: str, owner_id: str) -> threading.Lock:
    key = (owner_type, owner_id)
    with _OWNER_LOCKS_GUARD:
        lock = _OWNER_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _OWNER_LOCKS[key] = lock
        return lock

_MAX_TAIL_LINES = 25
_MAX_TAIL_CHARS = 1500


class OrchestratorAttachError(ValueError):
    """Raised when an attach request has invalid input or fails to mint."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _db_path(db: Path | None = None) -> Path:
    return db if db is not None else sq.db_path()


def _parse_flow_id(raw: Any) -> int:
    text = str(raw or "").strip()
    if text.startswith("flow-"):
        text = text[5:].strip()
    try:
        val = int(text)
    except (TypeError, ValueError) as exc:
        raise OrchestratorAttachError("bad_arg", f"invalid flow owner_id: {raw!r}", 400) from exc
    if val <= 0:
        raise OrchestratorAttachError("bad_arg", f"invalid flow owner_id: {raw!r}", 400)
    return val


def _parse_run_id(raw: Any) -> int:
    text = str(raw or "").strip()
    if text.startswith("db-"):
        text = text[3:].strip()
    try:
        val = int(text)
    except (TypeError, ValueError) as exc:
        raise OrchestratorAttachError("bad_arg", f"invalid run owner_id: {raw!r}", 400) from exc
    if val <= 0:
        raise OrchestratorAttachError("bad_arg", f"invalid run owner_id: {raw!r}", 400)
    return val


def _parse_json_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except (ValueError, TypeError):
            pass
    return {}


def _find_pipeline_for_flow(conn: sqlite3.Connection, flow_id: int) -> tuple[str, str] | None:
    try:
        row = conn.execute(
            "SELECT pipeline_id, item_id FROM pipeline_items "
            "WHERE flow_id = ? ORDER BY id DESC LIMIT 1",
            (int(flow_id),),
        ).fetchone()
    except sqlite3.OperationalError:
        return None
    if row is None:
        return None
    return (str(row[0] or "").strip(), str(row[1] or "").strip())


def _find_pipeline_for_run(conn: sqlite3.Connection, run_id: int) -> tuple[str, str] | None:
    try:
        row = conn.execute(
            "SELECT pipeline_id, item_id FROM pipeline_items "
            "WHERE run_id = ? ORDER BY id DESC LIMIT 1",
            (int(run_id),),
        ).fetchone()
    except sqlite3.OperationalError:
        return None
    if row is None:
        return None
    return (str(row[0] or "").strip(), str(row[1] or "").strip())


def resolve_runs_orchestrator_context(
    db: Path,
    rows: list[dict[str, Any]],
) -> dict[int, dict[str, Any]]:
    """Batch-resolve parent ``pipeline_id``, ``notify_orchestrator_uri``, and ``orchestrator`` for runs."""
    if not rows:
        return {}
    run_ids: list[int] = []
    flow_ids: set[int] = set()
    for r in rows:
        rid = r.get("id")
        if rid is None:
            continue
        try:
            run_ids.append(int(rid))
        except (TypeError, ValueError):
            continue
        fid = r.get("flow_id")
        if fid is not None:
            try:
                flow_ids.add(int(fid))
            except (TypeError, ValueError):
                pass
    if not run_ids:
        return {}

    flow_uri_by_id: dict[int, str] = {}
    pipeline_by_flow_id: dict[int, tuple[str, str]] = {}
    pipeline_by_run_id: dict[int, tuple[str, str]] = {}

    if db.exists():
        with sq.connect(db) as conn:
            if flow_ids:
                f_list = sorted(flow_ids)
                f_ph = ", ".join("?" for _ in f_list)
                try:
                    for fid_val, raw_snap in conn.execute(
                        f"SELECT id, repo_snapshot FROM flows WHERE id IN ({f_ph})",
                        f_list,
                    ):
                        snap = _parse_json_dict(raw_snap)
                        uri = str(snap.get("notify_orchestrator_uri") or "").strip()
                        if uri:
                            flow_uri_by_id[int(fid_val)] = uri
                except sqlite3.OperationalError:
                    pass
                try:
                    for fid_val, pid_val, p_uri in conn.execute(
                        f"SELECT pi.flow_id, pi.pipeline_id, p.notify_orchestrator_uri "
                        f"FROM pipeline_items pi "
                        f"LEFT JOIN pipelines p ON p.id = pi.pipeline_id "
                        f"WHERE pi.flow_id IN ({f_ph}) ORDER BY pi.id ASC",
                        f_list,
                    ):
                        if fid_val is not None and pid_val:
                            pipeline_by_flow_id[int(fid_val)] = (
                                str(pid_val).strip(),
                                str(p_uri or "").strip(),
                            )
                except sqlite3.OperationalError:
                    pass

            r_list = sorted(set(run_ids))
            r_ph = ", ".join("?" for _ in r_list)
            try:
                for rid_val, pid_val, p_uri in conn.execute(
                    f"SELECT pi.run_id, pi.pipeline_id, p.notify_orchestrator_uri "
                    f"FROM pipeline_items pi "
                    f"LEFT JOIN pipelines p ON p.id = pi.pipeline_id "
                    f"WHERE pi.run_id IN ({r_ph}) ORDER BY pi.id ASC",
                    r_list,
                ):
                    if rid_val is not None and pid_val:
                        pipeline_by_run_id[int(rid_val)] = (
                            str(pid_val).strip(),
                            str(p_uri or "").strip(),
                        )
            except sqlite3.OperationalError:
                pass

    out: dict[int, dict[str, Any]] = {}
    for r in rows:
        rid_raw = r.get("id")
        if rid_raw is None:
            continue
        try:
            rid = int(rid_raw)
        except (TypeError, ValueError):
            continue
        fid_raw = r.get("flow_id")
        fid: int | None = None
        if fid_raw is not None:
            try:
                fid = int(fid_raw)
            except (TypeError, ValueError):
                fid = None

        pipeline_id: str | None = None
        pipeline_uri = ""
        if fid is not None and fid in pipeline_by_flow_id:
            pipeline_id, pipeline_uri = pipeline_by_flow_id[fid]
        elif rid in pipeline_by_run_id:
            pipeline_id, pipeline_uri = pipeline_by_run_id[rid]

        flow_uri = flow_uri_by_id.get(fid, "") if fid is not None else ""
        meta = _parse_json_dict(r.get("metadata"))
        run_uri = str(meta.get("notify_orchestrator_uri") or "").strip()

        effective_uri = pipeline_uri or flow_uri or run_uri
        out[rid] = {
            "pipeline_id": pipeline_id or None,
            "notify_orchestrator_uri": effective_uri,
            "orchestrator": describe_orchestrator_uri(effective_uri),
        }
    return out


def resolve_biggest_owner(
    owner_type: str,
    owner_id: str | int,
    *,
    db: Path | None = None,
) -> dict[str, Any]:
    """Walk upward ``run -> flow -> pipeline`` and return the resolved biggest owner."""
    otype = str(owner_type or "").strip().lower()
    if otype not in VALID_OWNER_TYPES:
        raise OrchestratorAttachError(
            "bad_arg",
            f"owner_type must be one of {sorted(VALID_OWNER_TYPES)} (got {owner_type!r})",
            400,
        )
    if not str(owner_id or "").strip():
        raise OrchestratorAttachError("bad_arg", "owner_id is required", 400)

    path = _db_path(db)
    sq.init_db(path)

    target_run: dict[str, Any] | None = None
    target_flow: dict[str, Any] | None = None
    target_pipeline: dict[str, Any] | None = None
    target_item_id: str = ""

    if otype == "pipeline":
        pid = str(owner_id).strip()
        target_pipeline = store_pipelines.get_pipeline(pid, db=path)
        if target_pipeline is None:
            raise OrchestratorAttachError("not_found", f"unknown pipeline: {pid}", 404)
        return {
            "resolved_owner_type": "pipeline",
            "resolved_owner_id": str(target_pipeline["id"]),
            "resolved_numeric_id": None,
            "existing_uri": str(target_pipeline.get("notify_orchestrator_uri") or "").strip(),
            "pipeline": target_pipeline,
            "flow": None,
            "run": None,
            "target_item_id": "",
        }

    if otype == "flow":
        fid = _parse_flow_id(owner_id)
        target_flow = store_flows.get_flow(path, fid, include_deleted_worktrees=True)
        if target_flow is None:
            raise OrchestratorAttachError("not_found", f"unknown flow: {fid}", 404)
        with sq.connect(path) as conn:
            found = _find_pipeline_for_flow(conn, fid)
        if found and found[0]:
            pid, item_id = found
            target_pipeline = store_pipelines.get_pipeline(pid, db=path)
            if target_pipeline is not None:
                return {
                    "resolved_owner_type": "pipeline",
                    "resolved_owner_id": str(target_pipeline["id"]),
                    "resolved_numeric_id": None,
                    "existing_uri": str(target_pipeline.get("notify_orchestrator_uri") or "").strip(),
                    "pipeline": target_pipeline,
                    "flow": target_flow,
                    "run": None,
                    "target_item_id": item_id,
                }
        snap = _parse_json_dict(target_flow.get("repo_snapshot"))
        return {
            "resolved_owner_type": "flow",
            "resolved_owner_id": str(fid),
            "resolved_numeric_id": fid,
            "existing_uri": str(snap.get("notify_orchestrator_uri") or "").strip(),
            "pipeline": None,
            "flow": target_flow,
            "run": None,
            "target_item_id": "",
        }

    # otype == "run"
    rid = _parse_run_id(owner_id)
    target_run = sq.get_run(path, rid, include_deleted_worktrees=True)
    if target_run is None:
        raise OrchestratorAttachError("not_found", f"unknown run: {owner_id}", 404)

    fid_val = target_run.get("flow_id")
    if fid_val is not None:
        try:
            fid = int(fid_val)
        except (TypeError, ValueError):
            fid = 0
        if fid > 0:
            target_flow = store_flows.get_flow(path, fid, include_deleted_worktrees=True)
            if target_flow is not None:
                with sq.connect(path) as conn:
                    found = _find_pipeline_for_flow(conn, fid)
                if found and found[0]:
                    pid, item_id = found
                    target_pipeline = store_pipelines.get_pipeline(pid, db=path)
                    if target_pipeline is not None:
                        return {
                            "resolved_owner_type": "pipeline",
                            "resolved_owner_id": str(target_pipeline["id"]),
                            "resolved_numeric_id": None,
                            "existing_uri": str(target_pipeline.get("notify_orchestrator_uri") or "").strip(),
                            "pipeline": target_pipeline,
                            "flow": target_flow,
                            "run": target_run,
                            "target_item_id": item_id,
                        }
                snap = _parse_json_dict(target_flow.get("repo_snapshot"))
                return {
                    "resolved_owner_type": "flow",
                    "resolved_owner_id": str(fid),
                    "resolved_numeric_id": fid,
                    "existing_uri": str(snap.get("notify_orchestrator_uri") or "").strip(),
                    "pipeline": None,
                    "flow": target_flow,
                    "run": target_run,
                    "target_item_id": "",
                }

    # Direct run -> pipeline_items linkage (e.g. action pipeline item)
    with sq.connect(path) as conn:
        found = _find_pipeline_for_run(conn, rid)
    if found and found[0]:
        pid, item_id = found
        target_pipeline = store_pipelines.get_pipeline(pid, db=path)
        if target_pipeline is not None:
            return {
                "resolved_owner_type": "pipeline",
                "resolved_owner_id": str(target_pipeline["id"]),
                "resolved_numeric_id": None,
                "existing_uri": str(target_pipeline.get("notify_orchestrator_uri") or "").strip(),
                "pipeline": target_pipeline,
                "flow": None,
                "run": target_run,
                "target_item_id": item_id,
            }

    meta = _parse_json_dict(target_run.get("metadata"))
    return {
        "resolved_owner_type": "run",
        "resolved_owner_id": f"db-{rid}",
        "resolved_numeric_id": rid,
        "existing_uri": str(meta.get("notify_orchestrator_uri") or "").strip(),
        "pipeline": None,
        "flow": None,
        "run": target_run,
        "target_item_id": "",
    }


def _concise_output_tail(db: Path, run_row: dict[str, Any] | None) -> str:
    if not isinstance(run_row, dict):
        return ""
    lines: list[str] = []
    rid = run_row.get("id")
    if rid is not None and db.exists():
        try:
            evs = sq.list_run_events(db, int(rid), limit=200)
            lines = [str(ev.get("payload") or "") for ev in evs if str(ev.get("payload") or "").strip()]
        except Exception:
            lines = []
    if not lines:
        raw_output = str(run_row.get("output") or "").strip()
        if raw_output:
            lines = [ln for ln in raw_output.splitlines() if ln.strip()]
    if not lines:
        return ""
    tail = "\n".join(lines[-_MAX_TAIL_LINES:])
    if len(tail) > _MAX_TAIL_CHARS:
        tail = "…\n" + tail[-_MAX_TAIL_CHARS:]
    return tail


def _resolve_repo_and_workspace(
    resolved: dict[str, Any],
) -> tuple[list[tuple[str, str]], str]:
    pipeline = resolved.get("pipeline")
    flow = resolved.get("flow")
    run = resolved.get("run")

    if isinstance(pipeline, dict):
        item = None
        target_item_id = str(resolved.get("target_item_id") or "")
        if target_item_id:
            item = next(
                (it for it in (pipeline.get("items") or []) if str(it.get("item_id") or "") == target_item_id),
                None,
            )
        return notify_service._pipeline_repo_context(pipeline, item=item)

    repos: list[tuple[str, str]] = []
    ws = ""
    wt_ref = ""
    repo_key = ""

    if isinstance(flow, dict):
        wt_ref = str(flow.get("worktree_ref") or "").strip()
        snap = _parse_json_dict(flow.get("repo_snapshot"))
        repo_key = str(snap.get("repo") or "").strip()
    if isinstance(run, dict):
        if not wt_ref:
            wt_ref = str(run.get("worktree_ref") or "").strip()
        meta = _parse_json_dict(run.get("metadata"))
        if not ws:
            ws = str(meta.get("workdir") or "").strip()
        if not repo_key:
            repo_key = str(meta.get("repo") or "").strip()

    if wt_ref:
        try:
            link = (store.load_links(include_deleted=True) or {}).get(wt_ref)
            if isinstance(link, dict):
                if not ws:
                    ws = str(link.get("worktree") or "").strip()
                if not repo_key:
                    repo_key = str(link.get("repo") or "").strip()
        except Exception:
            pass

    if repo_key:
        rpath = notify_service._repo_path_from_registry(repo_key)
        repos.append((repo_key, rpath))
        if not ws and rpath:
            ws = rpath

    return repos, ws


def build_owner_triage_prompt(
    harness_name: str,
    resolved: dict[str, Any],
    *,
    db: Path,
    repo_entries: list[tuple[str, str]] | None = None,
    workspace: str = "",
) -> str:
    """Build a structured triage prompt seeded with owner + failed/stopped target context."""
    orch_skill = _prompts.skill_ref("workagent-orchestrate", harness_name)
    entries = notify_service._normalize_repo_entries(repo_entries)
    ws = (workspace or "").strip() or next((p for _, p in entries if p), "")

    owner_type = str(resolved["resolved_owner_type"])
    owner_id = str(resolved["resolved_owner_id"])
    pipeline = resolved.get("pipeline")
    flow = resolved.get("flow")
    run = resolved.get("run")
    target_item_id = str(resolved.get("target_item_id") or "")

    if _prompts.is_gmd_harness(harness_name):
        gb_tasks_skill = _prompts.skill_ref("running-gembridge-tasks", harness_name)
        lines = [f"@Gembridge Use {orch_skill} and {gb_tasks_skill}."]
    else:
        lines = [f"Use {orch_skill}."]

    lines.append("")
    if owner_type == "pipeline":
        pname = str((pipeline or {}).get("name") or "").strip()
        pstatus = str((pipeline or {}).get("status") or "").strip()
        header = f"Triage and orchestrate recovery for pipeline `{owner_id}`"
        if pname:
            header += f" ({pname})"
        if pstatus:
            header += f" [status: {pstatus}]"
        lines.append(header + ".")
    elif owner_type == "flow":
        tpl = str((flow or {}).get("template_label") or "").strip()
        fstatus = str((flow or {}).get("status") or "").strip()
        header = f"Triage and orchestrate recovery for flow `#{owner_id}`"
        if tpl:
            header += f" ({tpl})"
        if fstatus:
            header += f" [status: {fstatus}]"
        lines.append(header + ".")
    else:
        cmd = str((run or {}).get("command") or "").strip()
        rstate = str((run or {}).get("state") or "").strip()
        header = f"Triage and orchestrate recovery for run `{owner_id}`"
        if cmd:
            header += f" (`{cmd}`)"
        if rstate:
            header += f" [status: {rstate}]"
        lines.append(header + ".")

    lines.append(f"Owner: {owner_type} `{owner_id}`")
    if ws:
        lines.append(f"Workspace: {ws}")
    if entries:
        lines.append("Target repositories:")
        for name, rpath in entries:
            lines.append(f"- {name}: {rpath}" if (name and rpath) else f"- {name or rpath}")

    # Failed / stopped target context
    context_lines: list[str] = []
    if isinstance(pipeline, dict):
        items = list(pipeline.get("items") or [])
        focus_item = None
        if target_item_id:
            focus_item = next((it for it in items if str(it.get("item_id") or "") == target_item_id), None)
        if focus_item is None:
            focus_item = next(
                (it for it in items if str(it.get("status") or "") in ("failed", "stopped", "cancelled")),
                None,
            )
        if isinstance(focus_item, dict):
            context_lines.append(
                f"- Pipeline item: `{focus_item.get('item_id')}` "
                f"(status={focus_item.get('status')}, kind={focus_item.get('kind')}, ref={focus_item.get('ref')})"
            )
            item_err = str(focus_item.get("error") or "").strip()
            if item_err:
                context_lines.append(f"- Item error: {item_err}")
            if run is None and focus_item.get("run_id"):
                try:
                    run = sq.get_run(db, int(focus_item["run_id"]), include_deleted_worktrees=True)
                except Exception:
                    pass
        p_err = str(pipeline.get("error") or "").strip()
        if p_err:
            context_lines.append(f"- Pipeline error: {p_err}")

    if isinstance(flow, dict):
        wt_ref = str(flow.get("worktree_ref") or "").strip()
        cur_step = flow.get("current_step")
        context_lines.append(
            f"- Flow: #{flow.get('id')} (`{flow.get('template_label')}`, status={flow.get('status')}, step={cur_step})"
            + (f", worktree=`{wt_ref}`" if wt_ref else "")
        )
        if run is None and db.exists():
            try:
                with sq.connect(db) as conn:
                    rrow = conn.execute(
                        "SELECT id FROM runs WHERE flow_id = ? ORDER BY id DESC LIMIT 1",
                        (int(flow["id"]),),
                    ).fetchone()
                if rrow:
                    run = sq.get_run(db, int(rrow[0]), include_deleted_worktrees=True)
            except Exception:
                pass

    if isinstance(run, dict):
        cmd = str(run.get("command") or "").strip()
        step_idx = run.get("step_index")
        exit_code = run.get("exit_code")
        wt_ref = str(run.get("worktree_ref") or "").strip()
        bits = [f"run `db-{run.get('id')}`"]
        if cmd:
            bits.append(f"command=`{cmd}`")
        if step_idx is not None:
            bits.append(f"step_index={step_idx}")
        if run.get("state"):
            bits.append(f"state={run.get('state')}")
        if exit_code is not None:
            bits.append(f"exit_code={exit_code}")
        if wt_ref:
            bits.append(f"worktree=`{wt_ref}`")
        context_lines.append("- Target run: " + ", ".join(bits))

    if context_lines:
        lines.append("")
        lines.append("Failure / stopped context:")
        lines.extend(context_lines)

    tail = _concise_output_tail(db, run)
    if tail:
        lines.append("")
        lines.append("Recent error / output tail:")
        lines.append("```")
        lines.append(tail)
        lines.append("```")

    lines.append("")
    lines.append(
        "Inspect the failure context above, diagnose the root cause, and either recover/resume the owner "
        "or report clear next steps. Future retries/resumes will notify this orchestrator."
    )
    return "\n".join(lines)


def _persist_owner_uri(
    resolved: dict[str, Any],
    canonical_uri: str,
    *,
    db: Path,
) -> None:
    otype = str(resolved["resolved_owner_type"])
    oid = str(resolved["resolved_owner_id"])
    if otype == "pipeline":
        store_pipelines.update_pipeline(oid, db=db, notify_orchestrator_uri=canonical_uri)
        return
    if otype == "flow":
        fid = int(resolved["resolved_numeric_id"])
        flow = store_flows.get_flow(db, fid, include_deleted_worktrees=True) or resolved.get("flow") or {}
        snap = _parse_json_dict(flow.get("repo_snapshot"))
        snap["notify_orchestrator_uri"] = canonical_uri
        store_flows.update_flow(db, fid, repo_snapshot=snap)
        return
    if otype == "run":
        rid = int(resolved["resolved_numeric_id"])
        sq.set_run_metadata(db, rid, {"notify_orchestrator_uri": canonical_uri})
        return


def initiate_and_attach_orchestrator(
    owner_type: str,
    owner_id: str | int,
    *,
    harness: str | None = None,
    db: Path | None = None,
    mint_fn: Callable[..., str] | None = None,
) -> dict[str, Any]:
    """Resolve biggest owner, return existing orchestrator URI if present, else mint and persist."""
    path = _db_path(db)
    resolved = resolve_biggest_owner(owner_type, owner_id, db=path)

    existing_uri = str(resolved.get("existing_uri") or "").strip()
    if existing_uri:
        existing_desc = describe_orchestrator_uri(existing_uri)
        if existing_desc is not None:
            return {
                "uri": existing_desc["uri"],
                "orchestrator": existing_desc,
                "resolved_owner_type": resolved["resolved_owner_type"],
                "resolved_owner_id": resolved["resolved_owner_id"],
                "already_existed": True,
            }

    otype = str(resolved["resolved_owner_type"])
    oid = str(resolved["resolved_owner_id"])
    with _owner_lock(otype, oid):
        # Re-read inside the per-owner lock so concurrent callers do not double-mint.
        resolved = resolve_biggest_owner(owner_type, owner_id, db=path)
        existing_uri = str(resolved.get("existing_uri") or "").strip()
        if existing_uri:
            existing_desc = describe_orchestrator_uri(existing_uri)
            if existing_desc is not None:
                return {
                    "uri": existing_desc["uri"],
                    "orchestrator": existing_desc,
                    "resolved_owner_type": resolved["resolved_owner_type"],
                    "resolved_owner_id": resolved["resolved_owner_id"],
                    "already_existed": True,
                }

        eff_harness = str(harness or "").strip().lower()
        if eff_harness:
            if eff_harness not in VALID_ORCHESTRATOR_HARNESSES:
                raise OrchestratorAttachError(
                    "bad_arg",
                    f"harness must be one of {sorted(VALID_ORCHESTRATOR_HARNESSES)} (got {harness!r})",
                    400,
                )
        else:
            eff_harness = (store.auto_orchestrator_harness() or "").strip().lower() or GmdHarness.name
            if eff_harness not in VALID_ORCHESTRATOR_HARNESSES:
                eff_harness = GmdHarness.name

        repo_entries, workspace = _resolve_repo_and_workspace(resolved)
        triage_prompt = build_owner_triage_prompt(
            eff_harness,
            resolved,
            db=path,
            repo_entries=repo_entries,
            workspace=workspace,
        )

        otype = str(resolved["resolved_owner_type"])
        oid = str(resolved["resolved_owner_id"])
        scope = f"{otype}-{oid}"

        fn = mint_fn or notify_service.mint_orchestrator_uri
        mint_kwargs: dict[str, Any] = {
            "scope": scope,
            "bootstrap_prompt": triage_prompt,
            "repo_entries": repo_entries,
            "workspace": workspace,
        }
        try:
            if "raise_on_error" in inspect.signature(fn).parameters:
                mint_kwargs["raise_on_error"] = True
        except (TypeError, ValueError):
            pass
        try:
            raw_uri = fn(eff_harness, **mint_kwargs)
        except notify_service.OrchestratorMintError as exc:
            raise OrchestratorAttachError(
                "mint_failed",
                f"failed to initiate {eff_harness} orchestrator for {otype} {oid}: {exc}",
                502,
            ) from exc
        if not raw_uri or not str(raw_uri).strip():
            raise OrchestratorAttachError(
                "mint_failed",
                f"failed to initiate {eff_harness} orchestrator for {otype} {oid}",
                502,
            )
        try:
            canonical = parse_orchestrator_uri(str(raw_uri)).canonical
        except OrchestratorUriError as exc:
            raise OrchestratorAttachError("mint_failed", f"invalid minted URI: {exc}", 502) from exc

        desc = describe_orchestrator_uri(canonical)
        if desc is None:
            raise OrchestratorAttachError(
                "mint_failed",
                f"unsupported minted orchestrator URI: {canonical}",
                502,
            )

        _persist_owner_uri(resolved, canonical, db=path)
        return {
            "uri": canonical,
            "orchestrator": desc,
            "resolved_owner_type": otype,
            "resolved_owner_id": oid,
            "already_existed": False,
        }
