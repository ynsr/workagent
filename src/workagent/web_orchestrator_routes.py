"""HTTP routes for starting interactive orchestrator sessions from the Web UI (#426)."""
from __future__ import annotations

import asyncio
import inspect
import shlex
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI

from . import notify_service, store
from . import store_sqlite as sq
from .acp_harness import OmpAcpHarness
from .agy_harness import AgyAcpHarness
from .gmd_harness import GmdHarness
from .orchestrator_uri import (
    OrchestratorUriError,
    build_orchestrator_resume_command,
    describe_orchestrator_uri,
    parse_orchestrator_uri,
)
from .web_args import ApiError
from .web_pty import PtyManager


def _resolve_requested_repos(raw_repos: Any) -> list[tuple[str, str]]:
    """Validate and resolve optional target repos into ``(name, path)`` pairs."""
    if raw_repos is None:
        return []
    if not isinstance(raw_repos, list):
        raise ApiError("bad_arg", "repos must be a list of repository names", 400)
    try:
        loaded = store.load_repos()
        reg = loaded if isinstance(loaded, dict) else {}
    except Exception:
        reg = {}
    resolved: list[tuple[str, str]] = []
    seen: set[str] = set()
    for item in raw_repos:
        name = str(item or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        info = reg.get(name)
        if isinstance(info, dict):
            path_str = str(info.get("path") or "").strip()
            resolved.append((name, path_str))
            continue
        raise ApiError("bad_arg", f"unknown repository: {name!r}", 400)
    return resolved


def register_orchestrator_routes(
    app: FastAPI,
    pty_manager: PtyManager,
) -> None:
    """Mount `/api/orchestrator/*` endpoints on *app*."""

    @app.post("/api/orchestrator/start")
    async def start_orchestrator(body: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = body if isinstance(body, dict) else {}
        goal = str(payload.get("goal") or "").strip()
        raw_harness = str(payload.get("harness") or "").strip().lower()
        harness = raw_harness or store.auto_orchestrator_harness() or GmdHarness.name
        if harness not in store.SUPPORTED_HARNESSES:
            allowed = ", ".join(store.SUPPORTED_HARNESSES)
            raise ApiError(
                "bad_arg",
                f"unsupported orchestrator harness {harness!r} (supported: {allowed})",
                400,
            )

        model = str(payload.get("model") or "").strip()
        if model.lower() == "no-model":
            model = ""
        effort = str(payload.get("effort") or "").strip()
        if effort.lower() == "no-effort":
            effort = ""

        cols_raw = payload.get("cols", 120)
        rows_raw = payload.get("rows", 36)
        try:
            cols = int(cols_raw)
            rows = int(rows_raw)
        except (TypeError, ValueError):
            raise ApiError("bad_arg", "cols and rows must be integers", 400)

        repo_entries = _resolve_requested_repos(payload.get("repos"))
        repo_names = [name for name, _ in repo_entries]
        workspace = next((path for _, path in repo_entries if path and Path(path).is_dir()), "")
        scope = f"web-{uuid.uuid4().hex[:8]}"

        bootstrap_prompt = notify_service.build_orchestrator_bootstrap_prompt(
            harness,
            scope=scope,
            repo_entries=repo_entries,
            workspace=workspace,
            goal=goal,
        )

        mint_fn = notify_service.mint_orchestrator_uri
        mint_kwargs: dict[str, Any] = {
            "scope": scope,
            "bootstrap_prompt": bootstrap_prompt,
            "repo_entries": repo_entries,
            "workspace": workspace,
            "goal": goal,
            "model": model,
            "effort": effort,
        }
        try:
            if "raise_on_error" in inspect.signature(mint_fn).parameters:
                mint_kwargs["raise_on_error"] = True
        except (TypeError, ValueError):
            pass
        try:
            raw_uri = await asyncio.to_thread(mint_fn, harness, **mint_kwargs)
        except notify_service.OrchestratorMintError as exc:
            raise ApiError(
                "orchestrator_start_failed",
                f"failed to start {harness} orchestrator session: {exc}",
                500,
            ) from exc
        if not raw_uri:
            raise ApiError(
                "orchestrator_start_failed",
                f"failed to start {harness} orchestrator session",
                500,
            )

        try:
            parsed = parse_orchestrator_uri(raw_uri)
        except OrchestratorUriError as exc:
            raise ApiError("orchestrator_start_failed", str(exc), 500) from exc

        orch_meta = describe_orchestrator_uri(parsed.canonical, cwd=workspace)
        if orch_meta is None:
            raise ApiError(
                "orchestrator_start_failed",
                f"unable to describe orchestrator URI: {parsed.canonical!r}",
                500,
            )

        run_args: list[str] = ["--harness", harness]
        for repo_name in repo_names:
            run_args.extend(["--repo", repo_name])
        if model:
            run_args.extend(["--model", model])
        if effort:
            run_args.extend(["--effort", effort])
        if goal:
            run_args.extend(["--prompt", goal])

        run_meta: dict[str, Any] = {
            "action": "orchestrate",
            "mode": orch_meta["mode"],
            "repos": repo_names,
            "orchestrator_uri": parsed.canonical,
            "scope": scope,
        }
        if goal:
            run_meta["goal"] = goal
        if parsed.scheme == GmdHarness.name and parsed.kind == "chat":
            run_meta["chat_url"] = parsed.target
        elif parsed.scheme == AgyAcpHarness.name and parsed.kind == "conversation":
            run_meta["conversation_id"] = parsed.target
        elif parsed.scheme == OmpAcpHarness.name and parsed.kind == "session":
            run_meta["acp_session_id"] = parsed.target

        file_path = parsed.target if (parsed.scheme == OmpAcpHarness.name and parsed.kind == "file") else ""
        now_iso = datetime.now(timezone.utc).isoformat()
        db_run_id = sq.insert_run(
            sq.db_path(),
            "orchestrate",
            run_args,
            exit_code=0,
            worktree_ref=None,
            harness_name=harness,
            initiator_command="web",
            prompt=bootstrap_prompt,
            file_path=file_path,
            session_type=None,
            metadata=run_meta,
            state="finished",
            finished_at=now_iso,
            model_id=model,
            effort=effort,
        )

        pty_id: str | None = None
        if orch_meta["mode"] == "pty":
            existing = pty_manager.find_running_by_orchestrator_uri(parsed.canonical)
            if existing is not None:
                pty_id = existing.pty_id
            else:
                try:
                    if parsed.scheme == OmpAcpHarness.name:
                        command = shlex.join(
                            OmpAcpHarness().command_argv(
                                bootstrap_prompt,
                                no_tty=False,
                                extra_args=["--resume", parsed.target],
                                model=model or None,
                                effort=effort or None,
                            )
                        )
                    else:
                        command = build_orchestrator_resume_command(parsed)
                    session = pty_manager.create_session(
                        command=command,
                        cwd=workspace,
                        cols=cols,
                        rows=rows,
                        run_id=db_run_id,
                        harness=parsed.scheme,
                        orchestrator_uri=parsed.canonical,
                    )
                    pty_id = session.pty_id
                except (OrchestratorUriError, OSError) as exc:
                    sq.finish_run(
                        sq.db_path(),
                        db_run_id,
                        "failed",
                        exit_code=1,
                        failure_phase="harness",
                    )
                    raise ApiError("spawn_failed", f"failed to open PTY: {exc}", 500) from exc

        result: dict[str, Any] = {
            "uri": parsed.canonical,
            "orchestrator": orch_meta,
            "run_id": f"db-{db_run_id}",
        }
        if pty_id is not None:
            result["pty_id"] = pty_id
        return result
