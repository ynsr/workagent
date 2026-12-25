"""REST API routes for tool-bug audit records and guarded auto-fix triggers (#367)."""
from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Query, Request
from starlette.concurrency import run_in_threadpool

from . import store_tool_bugs
from .tool_bug_autofix import trigger_auto_fix
from .web_args import ApiError


def _err(status_code: int, code: str, message: str) -> ApiError:
    return ApiError(code, message, status_code)


async def _json_body(request: Request) -> dict[str, Any]:
    raw = await request.body()
    if not raw or not raw.strip():
        return {}
    try:
        data = await request.json()
    except Exception as exc:
        raise _err(400, "invalid_json", f"invalid JSON body: {exc}") from exc
    if not isinstance(data, dict):
        raise _err(400, "invalid_body", "JSON body must be an object")
    return data


def register_tool_bugs_routes(app: FastAPI) -> None:
    """Mount ``/api/tool-bugs*`` endpoints on *app*."""

    @app.get("/api/tool-bugs")
    async def api_list_tool_bugs(
        pipeline_id: str | None = Query(None),
        tool_name: str | None = Query(None),
        status: str | None = Query(None),
        limit: int = Query(50, ge=1, le=500),
    ):
        rows = await run_in_threadpool(
            store_tool_bugs.list_tool_bugs,
            pipeline_id=pipeline_id,
            tool_name=tool_name,
            status=status,
            limit=limit,
        )
        return {"tool_bugs": rows, "count": len(rows)}

    @app.get("/api/tool-bugs/{bug_id}")
    async def api_get_tool_bug(bug_id: str):
        bug = await run_in_threadpool(store_tool_bugs.get_tool_bug, bug_id)
        if bug is None:
            raise _err(404, "not_found", f"unknown tool bug id: {bug_id!r}")
        return {"tool_bug": bug}

    @app.post("/api/tool-bugs/{bug_id}/auto-fix")
    async def api_trigger_tool_bug_auto_fix(bug_id: str, request: Request):
        body = await _json_body(request)
        existing = await run_in_threadpool(store_tool_bugs.get_tool_bug, bug_id)
        if existing is None:
            raise _err(404, "not_found", f"unknown tool bug id: {bug_id!r}")
        template = body.get("template")
        if template is not None and not isinstance(template, str):
            raise _err(400, "invalid_template", "'template' must be a string")
        res = await run_in_threadpool(
            trigger_auto_fix,
            bug_id,
            template=template.strip() if isinstance(template, str) and template.strip() else None,
        )
        if not res.get("launched"):
            code = str(res.get("status") or "auto_fix_rejected")
            msg = str(res.get("reason") or "auto-fix flow rejected by guardrails")
            raise _err(409, code, msg)
        return {
            "tool_bug": res["tool_bug"],
            "flow_id": res["flow_id"],
            "status": res["status"],
        }
