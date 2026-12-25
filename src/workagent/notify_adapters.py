"""Pluggable harness adapters for delivering orchestrator/worker notifications."""
from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass
from typing import Any, Callable, Protocol

from .orchestrator_uri import OrchestratorUri, OrchestratorUriError

_TRANSIENT_STDERR_RE = re.compile(
    r"(timeout|timed out|connection|temporarily unavailable|locked|502|503|504|429|rate.?limit|econnreset)",
    re.IGNORECASE,
)
_GMD_VALID_STATUSES = frozenset({"done", "failed", "blocked"})
_GMD_STATUS_MAP = {
    "done": "done",
    "wave_done": "done",
    "failed": "failed",
    "item_failed": "failed",
    "timeout": "failed",
    "waiting_approval": "blocked",
    "blocked": "blocked",
    "worker_escalation": "blocked",
}


@dataclass(frozen=True)
class NotifyDeliveryResult:
    ok: bool
    exit_code: int | None
    retryable: bool
    stdout: str
    stderr: str
    error: str


class NotifyAdapter(Protocol):
    scheme: str

    def build_command(
        self,
        uri: OrchestratorUri,
        message: str,
        *,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[list[str], str | None]:
        """Return ``(argv, stdin_text)`` to deliver *message* to *uri*."""


class OmpNotifyAdapter:
    scheme = "omp"

    def build_command(
        self,
        uri: OrchestratorUri,
        message: str,
        *,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[list[str], str | None]:
        binary = shutil.which("omp") or "omp"
        return ([binary, "-p", "--resume", uri.target, message], None)


class AgyNotifyAdapter:
    scheme = "agy"

    def build_command(
        self,
        uri: OrchestratorUri,
        message: str,
        *,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[list[str], str | None]:
        binary = "agy-guard"
        try:
            from . import backend

            h = backend.get_harness("agy")
            candidate = getattr(h, "binary", "") or "agy-guard"
            binary = shutil.which(candidate) or candidate
        except Exception:
            binary = shutil.which("agy-guard") or shutil.which("agy") or "agy-guard"
        return ([binary, "-p", "--conversation", uri.target, message], None)


class GmdNotifyAdapter:
    scheme = "gmd"

    def build_command(
        self,
        uri: OrchestratorUri,
        message: str,
        *,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[list[str], str | None]:
        binary = shutil.which("gmd") or shutil.which("gemdelegate") or "gmd"
        argv = [binary, "notify", "--chat-url", uri.target, "--json"]
        meta = metadata or {}
        raw_status = str(meta.get("status") or meta.get("event") or "").strip().lower()
        mapped_status = raw_status if raw_status in _GMD_VALID_STATUSES else _GMD_STATUS_MAP.get(raw_status, "")
        if mapped_status:
            argv.extend(["--status", mapped_status])
        task_id = str(meta.get("task_id") or meta.get("pipeline_id") or meta.get("item_id") or "").strip()
        if task_id:
            argv.extend(["--task-id", task_id])
        summary = str(meta.get("summary") or "").strip()
        if summary:
            argv.extend(["--summary", summary])
        url = str(meta.get("url") or "").strip()
        if url:
            argv.extend(["--url", url])
        return (argv, message)


NOTIFY_ADAPTERS: dict[str, NotifyAdapter] = {}


def register_notify_adapter(adapter: NotifyAdapter) -> None:
    NOTIFY_ADAPTERS[str(adapter.scheme).lower().strip()] = adapter


def get_notify_adapter(scheme: str) -> NotifyAdapter:
    key = (scheme or "").lower().strip()
    adapter = NOTIFY_ADAPTERS.get(key)
    if adapter is None:
        raise OrchestratorUriError(f"no notify adapter registered for scheme: {scheme!r}")
    return adapter


def is_transient_failure(exit_code: int | None, stderr: str) -> bool:
    if exit_code is None:
        return True
    if exit_code >= 128:
        return True
    if exit_code == 2:
        return False
    return bool(_TRANSIENT_STDERR_RE.search(stderr or ""))


def run_adapter_once(
    uri: OrchestratorUri,
    message: str,
    *,
    metadata: dict[str, Any] | None = None,
    timeout_s: float = 120.0,
    runner: Callable[..., Any] | None = None,
) -> NotifyDeliveryResult:
    adapter = get_notify_adapter(uri.scheme)
    argv, stdin_text = adapter.build_command(uri, message, metadata=metadata)
    run_fn = runner or subprocess.run
    try:
        proc = run_fn(
            argv,
            input=stdin_text,
            text=True,
            capture_output=True,
            timeout=timeout_s,
            check=False,
        )
    except FileNotFoundError as exc:
        return NotifyDeliveryResult(
            ok=False, exit_code=None, retryable=False, stdout="", stderr="", error=str(exc)
        )
    except subprocess.TimeoutExpired as exc:
        return NotifyDeliveryResult(
            ok=False,
            exit_code=None,
            retryable=True,
            stdout=str(getattr(exc, "stdout", "") or ""),
            stderr=str(getattr(exc, "stderr", "") or ""),
            error=f"notify delivery timed out after {timeout_s}s",
        )
    except OSError as exc:
        return NotifyDeliveryResult(
            ok=False, exit_code=None, retryable=False, stdout="", stderr="", error=str(exc)
        )

    rc = int(getattr(proc, "returncode", 1))
    stdout = str(getattr(proc, "stdout", "") or "")
    stderr = str(getattr(proc, "stderr", "") or "")
    if rc == 0:
        return NotifyDeliveryResult(
            ok=True, exit_code=0, retryable=False, stdout=stdout, stderr=stderr, error=""
        )
    err = (stderr or stdout or f"exit code {rc}").strip()
    return NotifyDeliveryResult(
        ok=False,
        exit_code=rc,
        retryable=is_transient_failure(rc, stderr),
        stdout=stdout,
        stderr=stderr,
        error=err,
    )


register_notify_adapter(OmpNotifyAdapter())
register_notify_adapter(AgyNotifyAdapter())
register_notify_adapter(GmdNotifyAdapter())
