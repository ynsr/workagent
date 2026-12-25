"""REST API routes for multi-wave pipelines and templates (``/api/pipelines*``)."""
from __future__ import annotations

from collections import deque
from typing import Any

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from . import pipeline_controls as pc
from . import pipeline_engine as pe
from . import pipeline_outputs as po
from . import pipeline_preflight as pf
from . import pipeline_read as pr
from . import pipeline_spec as ps
from . import pipeline_watchdog as pw
from . import store
from .orchestrator_uri import resolve_orchestrator_uri_from_run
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


def _persist_pipeline(
    report: dict[str, Any],
    *,
    raw_spec: dict[str, Any],
    template_label: str = "",
    parent_run_id: int | None = None,
) -> dict[str, Any]:
    norm = report["normalized"]
    waves_rows = [
        {
            "wave_index": w["wave_index"],
            "name": w["name"],
            "on_failure": w.get("on_failure") or "",
            "approval_gate": w.get("approval_gate"),
            "pre_wave": w.get("pre_wave") or [],
            "post_wave": w.get("post_wave") or [],
        }
        for w in norm["waves"]
    ]
    items_rows = [
        {
            "item_id": item["id"],
            "wave_index": item["wave_index"],
            "kind": item["kind"],
            "ref": item["ref"],
            "canonical_target": item.get("canonical_target") or "",
            "repo_key": item.get("repo_key") or "",
            "spec": item,
        }
        for item in norm["items_by_id"].values()
    ]
    to_cfg = pw.resolve_timeout_settings(pipeline_cfg=norm)
    return store.create_pipeline(
        name=norm["name"],
        spec=raw_spec,
        waves=waves_rows,
        items=items_rows,
        edges=norm["edges"],
        template_label=template_label,
        on_failure=norm["on_failure"],
        max_concurrency=norm["max_concurrency"],
        max_per_repo=norm["max_per_repo"],
        parent_run_id=parent_run_id,
        notify_orchestrator_uri=str(norm.get("notify_orchestrator") or ""),
        notify_on=norm.get("notify_on"),
        step_timeout_s=to_cfg["step_timeout_s"],
        idle_timeout_s=to_cfg["idle_timeout_s"],
        wave_timeout_s=to_cfg["wave_timeout_s"],
        max_recovery_attempts=int(norm.get("max_recovery_attempts", 3)),
        auto_fix_tool_bugs=bool(norm.get("auto_fix_tool_bugs", False)),
    )


def register_pipelines_routes(app: FastAPI) -> None:
    """Mount ``/api/pipelines*`` and ``/api/pipeline-templates*`` on *app*."""

    @app.get("/api/pipelines")
    async def api_list_pipelines(
        status: str | None = Query(None),
        parent_run_id: int | None = Query(None),
        limit: int = Query(50, ge=1, le=500),
    ):
        rows = await run_in_threadpool(
            store.list_pipelines, status=status, parent_run_id=parent_run_id, limit=limit
        )
        enriched = await run_in_threadpool(pr.enrich_pipeline_list, rows)
        return {"pipelines": enriched}

    @app.post("/api/pipelines/parse-spec")
    async def api_parse_pipeline_spec(request: Request):
        body = await _json_body(request)
        raw_text = body.get("text")
        if not isinstance(raw_text, str) or not raw_text.strip():
            raise _err(400, "invalid_spec", "'text' must be a non-empty JSON or YAML string")
        try:
            data = ps.parse_spec_text(raw_text)
            norm = ps.normalize_and_validate_spec(data)
        except ps.PipelineSpecError as exc:
            raise _err(400, "invalid_spec", str(exc)) from exc
        return {
            "spec": data,
            "normalized": {
                "name": norm["name"],
                "on_failure": norm["on_failure"],
                "max_concurrency": norm["max_concurrency"],
                "max_per_repo": norm["max_per_repo"],
                "waves": norm["waves"],
                "edges": [{"from": a, "to": b} for a, b in norm["edges"]],
            },
        }

    @app.post("/api/pipelines")
    async def api_create_pipeline(request: Request):
        body = await _json_body(request)
        raw_spec = body.get("spec")
        tpl_label = str(body.get("template_label") or "").strip()
        if raw_spec is not None and tpl_label:
            raise _err(400, "invalid_request", "provide only one of 'spec' or 'template_label'")
        if tpl_label:
            tpl = await run_in_threadpool(store.get_pipeline_template, tpl_label)
            if tpl is None:
                raise _err(404, "not_found", f"unknown pipeline template: {tpl_label!r}")
            raw_spec = dict(tpl["spec"])
        if not isinstance(raw_spec, dict):
            raise _err(400, "invalid_spec", "'spec' object or 'template_label' is required")

        for field in (
            "name",
            "on_failure",
            "max_concurrency",
            "max_per_repo",
            "notify_orchestrator",
            "notify_on",
            "idle_timeout",
            "step_timeout",
            "wave_timeout",
            "max_recovery_attempts",
            "auto_fix_tool_bugs",
        ):
            if body.get(field) is not None:
                raw_spec[field] = body[field]

        parent_run_id = body.get("parent_run_id")
        if parent_run_id is not None:
            try:
                parent_run_id = int(parent_run_id)
            except (TypeError, ValueError):
                raise _err(400, "invalid_parent_run_id", "parent_run_id must be an integer")
        if not raw_spec.get("notify_orchestrator") and parent_run_id:
            resolved_uri = await run_in_threadpool(resolve_orchestrator_uri_from_run, parent_run_id)
            if resolved_uri:
                raw_spec["notify_orchestrator"] = resolved_uri

        force = bool(body.get("force", False))
        skip_remote = bool(body.get("skip_remote_check", False))
        dry_run = bool(body.get("dry_run", False))
        report = await run_in_threadpool(
            pf.run_preflight, raw_spec, force=force, skip_remote_check=skip_remote
        )
        if not report["ok"]:
            if report["collision"]:
                raise _err(409, "target_collision", "; ".join(report["errors"]))
            raise _err(400, "preflight_failed", "; ".join(report["errors"]))
        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "warnings": report["warnings"],
                "waves": report["waves"],
            }

        p = await run_in_threadpool(
            _persist_pipeline,
            report,
            raw_spec=raw_spec,
            template_label=tpl_label,
            parent_run_id=parent_run_id,
        )
        await run_in_threadpool(pe.spawn_coordinator, p["id"])
        detail = await run_in_threadpool(store.get_pipeline, p["id"])
        return JSONResponse(status_code=201, content={"pipeline": detail})

    @app.get("/api/pipelines/{pipeline_id}")
    async def api_get_pipeline(pipeline_id: str):
        detail = await run_in_threadpool(store.get_pipeline, pipeline_id)
        if detail is None:
            raise _err(404, "not_found", f"unknown pipeline: {pipeline_id}")
        enriched = await run_in_threadpool(pr.enrich_pipeline_detail, detail)
        return {"pipeline": enriched}

    @app.get("/api/pipelines/{pipeline_id}/log")
    async def api_get_pipeline_log(
        pipeline_id: str,
        tail: int = Query(200, ge=1, le=2000),
    ):
        detail = await run_in_threadpool(store.get_pipeline, pipeline_id)
        if detail is None:
            raise _err(404, "not_found", f"unknown pipeline: {pipeline_id}")

        def _read_tail() -> dict[str, Any]:
            log_path = po.pipeline_log_path(pipeline_id)
            if not log_path.is_file():
                return {
                    "pipeline_id": pipeline_id,
                    "lines": [],
                    "truncated": False,
                    "exists": False,
                }
            buf: deque[str] = deque(maxlen=tail)
            line_count = 0
            with log_path.open("r", encoding="utf-8", errors="replace") as fh:
                for raw_line in fh:
                    buf.append(raw_line.rstrip("\r\n"))
                    line_count += 1
            truncated = line_count > tail
            return {
                "pipeline_id": pipeline_id,
                "lines": list(buf),
                "truncated": truncated,
                "exists": True,
            }

        return await run_in_threadpool(_read_tail)

    @app.get("/api/pipelines/{pipeline_id}/notifications")
    async def api_list_pipeline_notifications(
        pipeline_id: str,
        limit: int = Query(50, ge=1, le=500),
    ):
        detail = await run_in_threadpool(store.get_pipeline, pipeline_id)
        if detail is None:
            raise _err(404, "not_found", f"unknown pipeline: {pipeline_id}")
        rows = await run_in_threadpool(store.list_notifications, pipeline_id=pipeline_id, limit=limit)
        return {"notifications": rows}

    @app.delete("/api/pipelines/{pipeline_id}")
    async def api_delete_pipeline(pipeline_id: str):
        try:
            deleted = await run_in_threadpool(store.delete_pipeline, pipeline_id)
        except store.PipelineConflictError as exc:
            raise _err(409, "conflict", str(exc)) from exc
        if not deleted:
            raise _err(404, "not_found", f"unknown pipeline: {pipeline_id}")
        return {"deleted": pipeline_id}

    @app.post("/api/pipelines/{pipeline_id}/pause")
    async def api_pause_pipeline(pipeline_id: str):
        try:
            return {"pipeline": await run_in_threadpool(pc.pause_pipeline, pipeline_id)}
        except store.PipelineNotFoundError as exc:
            raise _err(404, "not_found", str(exc)) from exc
        except store.PipelineConflictError as exc:
            raise _err(409, "conflict", str(exc)) from exc

    @app.post("/api/pipelines/{pipeline_id}/resume")
    async def api_resume_pipeline(pipeline_id: str):
        try:
            return {"pipeline": await run_in_threadpool(pc.resume_pipeline, pipeline_id, spawn=True)}
        except store.PipelineNotFoundError as exc:
            raise _err(404, "not_found", str(exc)) from exc
        except store.PipelineConflictError as exc:
            raise _err(409, "conflict", str(exc)) from exc

    @app.post("/api/pipelines/{pipeline_id}/retry")
    async def api_retry_pipeline(pipeline_id: str, request: Request):
        body = await _json_body(request)
        try:
            out = await run_in_threadpool(
                pc.retry_pipeline,
                pipeline_id,
                item_id=str(body.get("item_id")).strip() if body.get("item_id") else None,
                fresh_retry=bool(body.get("fresh_retry", False)),
                prompt=str(body.get("prompt") or ""),
                spawn=True,
            )
            return {"pipeline": out}
        except store.PipelineValidationError as exc:
            raise _err(400, "invalid_request", str(exc)) from exc
        except store.PipelineNotFoundError as exc:
            raise _err(404, "not_found", str(exc)) from exc
        except store.PipelineConflictError as exc:
            raise _err(409, "conflict", str(exc)) from exc

    @app.post("/api/pipelines/{pipeline_id}/skip")
    async def api_skip_pipeline_item(pipeline_id: str, request: Request):
        body = await _json_body(request)
        item_id = str(body.get("item_id") or "").strip()
        if not item_id:
            raise _err(400, "missing_item_id", "'item_id' is required")
        try:
            return {
                "pipeline": await run_in_threadpool(
                    pc.skip_pipeline_item,
                    pipeline_id,
                    item_id,
                    reason=str(body.get("reason") or ""),
                )
            }
        except store.PipelineNotFoundError as exc:
            raise _err(404, "not_found", str(exc)) from exc
        except store.PipelineConflictError as exc:
            raise _err(409, "conflict", str(exc)) from exc

    @app.post("/api/pipelines/{pipeline_id}/cancel")
    async def api_cancel_pipeline(pipeline_id: str):
        try:
            return {"pipeline": await run_in_threadpool(pc.cancel_pipeline, pipeline_id)}
        except store.PipelineNotFoundError as exc:
            raise _err(404, "not_found", str(exc)) from exc

    @app.post("/api/pipelines/{pipeline_id}/approve-gate")
    async def api_approve_gate(pipeline_id: str):
        try:
            return {"pipeline": await run_in_threadpool(pc.approve_pipeline_gate, pipeline_id, spawn=True)}
        except store.PipelineNotFoundError as exc:
            raise _err(404, "not_found", str(exc)) from exc
        except store.PipelineConflictError as exc:
            raise _err(409, "conflict", str(exc)) from exc

    # ── Templates ────────────────────────────────────────────────────────

    @app.get("/api/pipeline-templates")
    async def api_list_pipeline_templates():
        return {"templates": await run_in_threadpool(store.list_pipeline_templates)}

    @app.post("/api/pipeline-templates")
    async def api_create_pipeline_template(request: Request):
        body = await _json_body(request)
        spec = body.get("spec")
        if not isinstance(spec, dict):
            raise _err(400, "invalid_spec", "'spec' object is required")
        try:
            ps.normalize_and_validate_spec(spec)
            tpl = await run_in_threadpool(
                store.create_pipeline_template,
                name=str(body.get("name") or ""),
                spec=spec,
                label=str(body.get("label") or ""),
                description=str(body.get("description") or ""),
            )
            return JSONResponse(status_code=201, content={"template": tpl})
        except (ps.PipelineSpecError, store.PipelineValidationError) as exc:
            raise _err(400, "validation_error", str(exc)) from exc
        except store.PipelineConflictError as exc:
            raise _err(409, "conflict", str(exc)) from exc

    @app.get("/api/pipeline-templates/{label}")
    async def api_get_pipeline_template(label: str):
        tpl = await run_in_threadpool(store.get_pipeline_template, label)
        if tpl is None:
            raise _err(404, "not_found", f"unknown pipeline template: {label!r}")
        return {"template": tpl}

    @app.put("/api/pipeline-templates/{label}")
    async def api_update_pipeline_template(label: str, request: Request):
        body = await _json_body(request)
        spec = body.get("spec")
        if spec is not None:
            if not isinstance(spec, dict):
                raise _err(400, "invalid_spec", "'spec' must be an object")
            try:
                ps.normalize_and_validate_spec(spec)
            except ps.PipelineSpecError as exc:
                raise _err(400, "validation_error", str(exc)) from exc
        try:
            tpl = await run_in_threadpool(
                store.update_pipeline_template,
                label,
                name=body.get("name"),
                description=body.get("description"),
                spec=spec,
                new_label=body.get("new_label"),
            )
            return {"template": tpl}
        except store.PipelineNotFoundError as exc:
            raise _err(404, "not_found", str(exc)) from exc
        except store.PipelineValidationError as exc:
            raise _err(400, "validation_error", str(exc)) from exc
        except store.PipelineConflictError as exc:
            raise _err(409, "conflict", str(exc)) from exc

    @app.delete("/api/pipeline-templates/{label}")
    async def api_delete_pipeline_template(label: str):
        deleted = await run_in_threadpool(store.delete_pipeline_template, label)
        if not deleted:
            raise _err(404, "not_found", f"unknown pipeline template: {label!r}")
        return {"deleted": label}
