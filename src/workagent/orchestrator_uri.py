"""Canonical multi-harness orchestrator URI parser and run-metadata resolver."""
from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import urlparse

from .acp_harness import OmpAcpHarness
from .agy_harness import AgyAcpHarness
from .gmd_harness import GmdHarness

_OMP = OmpAcpHarness.name
_AGY = AgyAcpHarness.name
_GMD = GmdHarness.name

_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
_VALID_SCHEME_KINDS: dict[str, frozenset[str]] = {
    _OMP: frozenset({"session", "file"}),
    _AGY: frozenset({"conversation"}),
    _GMD: frozenset({"chat"}),
}


class OrchestratorUriError(ValueError):
    """Raised when an orchestrator URI is empty, unknown, or malformed."""


@dataclass(frozen=True)
class OrchestratorUri:
    raw: str
    scheme: str
    kind: str
    target: str
    canonical: str


def format_orchestrator_uri(scheme: str, kind: str, target: str) -> str:
    return f"{scheme}://{kind}/{target}"


def parse_orchestrator_uri(raw: str) -> OrchestratorUri:
    text = (raw or "").strip()
    if not text:
        raise OrchestratorUriError("orchestrator URI must not be empty")

    if text.startswith("https://"):
        parsed_url = urlparse(text)
        if parsed_url.hostname == "gemini.google.com":
            return OrchestratorUri(
                raw=text,
                scheme=_GMD,
                kind="chat",
                target=text,
                canonical=format_orchestrator_uri(_GMD, "chat", text),
            )
        raise OrchestratorUriError(f"unsupported bare URL orchestrator URI: {text!r}")

    if "://" not in text:
        raise OrchestratorUriError(f"missing scheme in orchestrator URI: {text!r}")
    scheme, rest = text.split("://", 1)
    scheme = scheme.lower().strip()
    if scheme not in _VALID_SCHEME_KINDS:
        raise OrchestratorUriError(f"unsupported orchestrator URI scheme: {scheme!r}")
    if "/" not in rest:
        raise OrchestratorUriError(f"missing kind/target in orchestrator URI: {text!r}")
    if scheme == _OMP and rest.lower().startswith("file:///"):
        kind, target = "file", rest[len("file://"):]
    else:
        kind, target = rest.split("/", 1)
    kind = kind.lower().strip()
    if kind not in _VALID_SCHEME_KINDS[scheme]:
        raise OrchestratorUriError(f"invalid kind {kind!r} for scheme {scheme!r}")
    if not target:
        raise OrchestratorUriError(f"empty target in orchestrator URI: {text!r}")

    if scheme == _OMP and kind == "file":
        if "\x00" in target or "\r" in target or "\n" in target:
            raise OrchestratorUriError(f"omp://file path contains control characters: {text!r}")
        norm = target
        while norm.startswith("//"):
            norm = norm[1:]
        if not norm.startswith("/"):
            raise OrchestratorUriError(f"omp://file path must be absolute: {text!r}")
        if ".." in PurePosixPath(norm).parts:
            raise OrchestratorUriError(f"omp://file path must not contain '..': {text!r}")
        target = norm
    elif scheme == _GMD and kind == "chat":
        u = urlparse(target)
        if u.scheme != "https" or not u.netloc:
            raise OrchestratorUriError(f"gmd://chat target must be an https:// URL: {text!r}")
    else:
        if not _TOKEN_RE.match(target):
            raise OrchestratorUriError(f"invalid {scheme}://{kind} identifier: {target!r}")

    return OrchestratorUri(
        raw=text,
        scheme=scheme,
        kind=kind,
        target=target,
        canonical=format_orchestrator_uri(scheme, kind, target),
    )


def build_orchestrator_resume_argv(parsed: OrchestratorUri) -> list[str]:
    """Return interactive CLI argv to resume a TUI orchestrator URI in a PTY."""
    if parsed.scheme == _AGY and parsed.kind == "conversation":
        binary = AgyAcpHarness.binary
        try:
            from . import backend

            h = backend.get_harness(_AGY)
            binary = getattr(h, "binary", "") or AgyAcpHarness.binary
        except Exception:
            binary = AgyAcpHarness.binary
        return [binary, "--dangerously-skip-permissions", "--conversation", parsed.target]
    if parsed.scheme == _OMP and parsed.kind in ("session", "file"):
        return [_OMP, "--approval-mode=yolo", "--resume", parsed.target]
    raise OrchestratorUriError(
        f"orchestrator URI {parsed.canonical!r} is not resumable in a terminal"
    )


def build_orchestrator_resume_command(parsed: OrchestratorUri, *, cwd: str = "") -> str:
    """Return shell-quoted CLI command to resume a TUI orchestrator URI."""
    cmd = shlex.join(build_orchestrator_resume_argv(parsed))
    clean_cwd = (cwd or "").strip()
    if clean_cwd:
        return f"cd {shlex.quote(clean_cwd)} && {cmd}"
    return cmd


def describe_orchestrator_uri(raw: str, *, cwd: str = "") -> dict[str, Any] | None:
    """Return UI/API metadata for *raw* orchestrator URI, or None if empty/invalid."""
    text = (raw or "").strip()
    if not text:
        return None
    try:
        parsed = parse_orchestrator_uri(text)
    except OrchestratorUriError:
        return None
    if parsed.scheme == _GMD and parsed.kind == "chat":
        u = urlparse(parsed.target)
        if u.scheme != "https" or not u.netloc:
            return None
        return {
            "uri": parsed.canonical,
            "harness": parsed.scheme,
            "kind": parsed.kind,
            "mode": "web",
            "url": parsed.target,
            "resume_command": "",
        }
    if parsed.scheme in (_AGY, _OMP):
        return {
            "uri": parsed.canonical,
            "harness": parsed.scheme,
            "kind": parsed.kind,
            "mode": "pty",
            "url": "",
            "resume_command": build_orchestrator_resume_command(parsed, cwd=cwd),
        }
    return None


def resolve_orchestrator_uri_from_run(run_id: int | None) -> str:
    if not run_id or int(run_id) <= 0:
        return ""
    from . import store_sqlite as sq

    db = sq.db_path()
    if not db.exists():
        return ""
    row = sq.get_run(db, int(run_id), include_deleted_worktrees=True)
    if not row:
        return ""
    meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    harness = str(row.get("harness_name") or "").strip().lower()
    chat_url = str(meta.get("chat_url") or "").strip()
    if not chat_url.startswith("https://"):
        alt_cid = str(meta.get("conversation_id") or "").strip()
        if alt_cid.startswith("https://"):
            chat_url = alt_cid
    if not chat_url.startswith("https://") and harness == _GMD:
        fp_gmd = str(row.get("file_path") or "").strip()
        if fp_gmd:
            from .gmd_helpers import resolve_chat_url

            resolved_url = resolve_chat_url(fp_gmd, meta)
            if resolved_url.startswith("https://"):
                chat_url = resolved_url
    if (harness == _GMD or chat_url.startswith("https://")) and chat_url.startswith("https://"):
        return format_orchestrator_uri(_GMD, "chat", chat_url)
    cid = str(meta.get("conversation_id") or "").strip()
    if harness == _AGY and cid:
        return format_orchestrator_uri(_AGY, "conversation", cid)
    acp_sid = str(meta.get("acp_session_id") or "").strip()
    if harness == _OMP and acp_sid:
        return format_orchestrator_uri(_OMP, "session", acp_sid)
    fp = str(row.get("file_path") or "").strip()
    if harness == _OMP and fp.startswith("/"):
        return format_orchestrator_uri(_OMP, "file", fp)
    return ""


def resolve_worker_session_uri(item: dict[str, Any]) -> str:
    rid = item.get("run_id")
    if rid:
        uri = resolve_orchestrator_uri_from_run(int(rid))
        if uri:
            return uri
    fid = item.get("flow_id")
    if fid:
        from . import store_sqlite as sq

        db = sq.db_path()
        if db.exists():
            conn = sq.connect(db)
            try:
                row = conn.execute(
                    "SELECT id FROM runs WHERE flow_id = ? ORDER BY id DESC LIMIT 1",
                    (int(fid),),
                ).fetchone()
            finally:
                conn.close()
            if row:
                return resolve_orchestrator_uri_from_run(int(row[0]))
    return ""
