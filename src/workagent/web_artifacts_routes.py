"""REST API routes for the persistent artifact registry (``/api/artifacts*``).

``webapp.py`` enforces JSON-only bodies on non-GET requests (CSRF guard), so
``POST /api/artifacts`` and ``PUT /api/artifacts/{art_id}`` accept exactly one
of ``content`` (UTF-8 string) or ``content_base64`` (strict base64).
"""

from __future__ import annotations

import base64
import binascii
import math
import re
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, Query, Request
from fastapi.responses import Response

from . import store
from .store_artifacts import (
    ArtifactNotFoundError,
    ArtifactTooLargeError,
    ArtifactValidationError,
)
from .web_args import ApiError

_MAX_BASE64_LEN = math.ceil(store.MAX_ARTIFACT_BYTES / 3) * 4
_INLINE_SAFE_MIME_PREFIXES = ("image/", "audio/", "video/")
_INLINE_SAFE_MIMES = frozenset(
    {
        "text/plain",
        "text/markdown",
        "text/csv",
        "text/tab-separated-values",
        "application/json",
        "application/yaml",
        "application/toml",
        "application/pdf",
        "image/svg+xml",
    }
)
_FORCE_ATTACHMENT_MIMES = frozenset({"text/html", "application/xhtml+xml"})


def _is_inline_safe(mime_type: str) -> bool:
    base = (mime_type or "").split(";", 1)[0].strip().lower()
    if base in _FORCE_ATTACHMENT_MIMES:
        return False
    if base in _INLINE_SAFE_MIMES:
        return True
    return any(base.startswith(p) for p in _INLINE_SAFE_MIME_PREFIXES)


def _content_disposition(filename: str, mime_type: str, *, force_download: bool) -> str:
    mode = "attachment" if (force_download or not _is_inline_safe(mime_type)) else "inline"
    ascii_fallback = re.sub(r'[^\x20-\x7e]', "_", filename).replace("\\", "_").replace('"', "_")
    ascii_fallback = ascii_fallback or "artifact"
    header = f'{mode}; filename="{ascii_fallback}"'
    if ascii_fallback != filename:
        header += f"; filename*=UTF-8''{quote(filename, safe='')}"
    return header


def _decode_content_payload(body: dict[str, Any]) -> bytes:
    has_text = "content" in body and body["content"] is not None
    has_b64 = "content_base64" in body and body["content_base64"] is not None
    if has_text == has_b64:
        raise ApiError(
            "bad_content",
            "provide exactly one of 'content' or 'content_base64'",
            400,
        )
    if has_text:
        val = body["content"]
        if not isinstance(val, str):
            raise ApiError("bad_content", "'content' must be a string", 400)
        data = val.encode("utf-8")
        if len(data) > store.MAX_ARTIFACT_BYTES:
            raise ApiError(
                "too_large",
                f"artifact exceeds maximum size of {store.MAX_ARTIFACT_BYTES} bytes (10 MiB)",
                413,
            )
        return data

    b64_val = body["content_base64"]
    if not isinstance(b64_val, str):
        raise ApiError("bad_content", "'content_base64' must be a string", 400)
    compact = "".join(b64_val.split())
    if len(compact) > _MAX_BASE64_LEN:
        raise ApiError(
            "too_large",
            f"artifact exceeds maximum size of {store.MAX_ARTIFACT_BYTES} bytes (10 MiB)",
            413,
        )
    try:
        data = base64.b64decode(compact, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ApiError("bad_base64", f"invalid base64 payload: {exc}", 400) from exc
    if len(data) > store.MAX_ARTIFACT_BYTES:
        raise ApiError(
            "too_large",
            f"artifact exceeds maximum size of {store.MAX_ARTIFACT_BYTES} bytes (10 MiB)",
            413,
        )
    return data


def _map_artifact_error(exc: Exception) -> ApiError:
    if isinstance(exc, ArtifactTooLargeError):
        return ApiError("too_large", str(exc), 413)
    if isinstance(exc, ArtifactValidationError):
        return ApiError("bad_arg", str(exc), 400)
    if isinstance(exc, ArtifactNotFoundError):
        return ApiError("not_found", str(exc), 404)
    raise exc


def _optional_str(body: dict[str, Any], key: str) -> str | None:
    if key not in body or body[key] is None:
        return None
    val = body[key]
    if not isinstance(val, str):
        raise ApiError("bad_arg", f"'{key}' must be a string", 400)
    return val


async def _parse_json_dict(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception as exc:
        raise ApiError("bad_json", f"invalid JSON body: {exc}", 400) from exc
    if not isinstance(body, dict):
        raise ApiError("bad_json", "JSON body must be an object", 400)
    return body


def register_artifacts_routes(app: FastAPI) -> None:
    """Mount ``/api/artifacts*`` routes onto *app*."""

    @app.get("/api/artifacts")
    def api_list_artifacts(
        worktree_ref: str = Query(""),
        prodtest_ref: str = Query(""),
        kind: str = Query(""),
        name: str = Query(""),
    ) -> dict[str, Any]:
        try:
            rows = store.list_artifacts(
                worktree_ref=worktree_ref.strip(),
                prodtest_ref=prodtest_ref.strip(),
                kind=kind.strip(),
                name_pattern=name.strip(),
            )
        except (ArtifactTooLargeError, ArtifactValidationError, ArtifactNotFoundError) as exc:
            raise _map_artifact_error(exc) from exc
        return {"artifacts": rows}

    @app.post("/api/artifacts", status_code=201)
    async def api_create_artifact(request: Request) -> dict[str, Any]:
        body = await _parse_json_dict(request)
        filename = body.get("filename")
        if not isinstance(filename, str):
            raise ApiError("bad_arg", "'filename' is required", 400)
        data = _decode_content_payload(body)
        raw_mime = _optional_str(body, "mime_type")
        kind = _optional_str(body, "kind")
        worktree_ref = _optional_str(body, "worktree_ref") or ""
        prodtest_ref = _optional_str(body, "prodtest_ref") or ""
        note = _optional_str(body, "note") or ""
        try:
            art = store.add_artifact(
                filename,
                data,
                kind=kind,
                worktree_ref=worktree_ref,
                prodtest_ref=prodtest_ref,
                mime_type=raw_mime,
                note=note,
            )
        except (ArtifactTooLargeError, ArtifactValidationError, ArtifactNotFoundError) as exc:
            raise _map_artifact_error(exc) from exc
        return {"artifact": art}

    @app.get("/api/artifacts/{art_id}")
    def api_get_artifact(art_id: str) -> dict[str, Any]:
        if not store.is_artifact_id(art_id):
            raise ApiError("bad_arg", f"invalid artifact id: {art_id!r}", 400)
        art = store.get_artifact(art_id)
        if art is None:
            raise ApiError("not_found", f"artifact not found: {art_id}", 404)
        versions = store.list_artifact_versions(art_id)
        return {"artifact": art, "versions": versions}

    @app.get("/api/artifacts/{art_id}/content")
    def api_get_artifact_content(
        art_id: str,
        version: str | None = Query(None),
        download: str = Query("0"),
    ) -> Response:
        if not store.is_artifact_id(art_id):
            raise ApiError("bad_arg", f"invalid artifact id: {art_id!r}", 400)
        parsed_ver: int | None = None
        if version is not None and version != "":
            try:
                parsed_ver = int(version)
            except ValueError as exc:
                raise ApiError("bad_version", f"invalid version: {version!r}", 400) from exc
            if parsed_ver < 1:
                raise ApiError("bad_version", f"version must be >= 1 (got {parsed_ver})", 400)
        try:
            _art, ver, raw = store.read_artifact_content(art_id, version=parsed_ver)
        except (ArtifactTooLargeError, ArtifactValidationError, ArtifactNotFoundError) as exc:
            raise _map_artifact_error(exc) from exc

        force_dl = download.strip().lower() in ("1", "true", "yes")
        mime_type = str(ver.get("mime_type") or "application/octet-stream")
        filename = str(ver.get("filename") or "artifact")
        headers = {
            "Content-Disposition": _content_disposition(
                filename, mime_type, force_download=force_dl
            ),
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        }
        return Response(content=raw, media_type=mime_type, headers=headers)

    @app.put("/api/artifacts/{art_id}")
    async def api_update_artifact(art_id: str, request: Request) -> dict[str, Any]:
        if not store.is_artifact_id(art_id):
            raise ApiError("bad_arg", f"invalid artifact id: {art_id!r}", 400)
        body = await _parse_json_dict(request)
        data = _decode_content_payload(body)
        raw_mime = _optional_str(body, "mime_type")
        filename = _optional_str(body, "filename")
        kind = _optional_str(body, "kind")
        if kind is not None and not kind.strip():
            raise ApiError("bad_arg", "'kind' must not be empty", 400)
        worktree_ref = _optional_str(body, "worktree_ref")
        prodtest_ref = _optional_str(body, "prodtest_ref")
        note = _optional_str(body, "note") or ""
        try:
            art, ver = store.update_artifact(
                art_id,
                data,
                filename=filename,
                kind=kind,
                worktree_ref=worktree_ref,
                prodtest_ref=prodtest_ref,
                mime_type=raw_mime,
                note=note,
            )
        except (ArtifactTooLargeError, ArtifactValidationError, ArtifactNotFoundError) as exc:
            raise _map_artifact_error(exc) from exc
        return {"artifact": art, "version": ver}

    @app.delete("/api/artifacts/{art_id}")
    def api_delete_artifact(art_id: str) -> dict[str, Any]:
        if not store.is_artifact_id(art_id):
            raise ApiError("bad_arg", f"invalid artifact id: {art_id!r}", 400)
        deleted = store.delete_artifact(art_id)
        if not deleted:
            raise ApiError("not_found", f"artifact not found: {art_id}", 404)
        return {"deleted": art_id}
