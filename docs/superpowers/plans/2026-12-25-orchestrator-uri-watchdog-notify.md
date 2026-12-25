# Generalized Multi-Harness Orchestrator URI, Watchdog Timeouts, Auto-Notify & `workagent notify` CLI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans (Native) to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add generalized multi-harness orchestrator URIs (`omp://`, `agy://`, `gmd://`), pluggable notify adapters, SQLite-audited engine auto-notify with watchdog timeouts and failure-fingerprint circuit breakers on `workagent pipeline` and standalone `workagent flow run`, the thin `workagent notify` CLI, and `workagent orchestrate` auto-wiring.

**Architecture:** `orchestrator_uri.py` parses/resolves session URIs and `notify_adapters.py` maps each scheme to its harness CLI (`omp -p --resume=<id>`, `<agy> --dangerously-skip-permissions --conversation <id> -p=<msg>`, `gmd notify --chat-url`). `notify_service.py` layers payload formatting, failure fingerprinting, worker rate-limiting, bounded transient retries, and detached-subprocess async dispatch (`python -m workagent notify _deliver <id>`) over `store_notifications.py` (SQLite + CDC). `pipeline_watchdog.py` evaluates idle-output and wall-clock timeouts (skipping defaults on `run_mode: terminal` items) and terminates hung process groups before notifying; `cli_notify.py` exposes the shared transport primitive.

**Tech Stack:** Python 3.10+, Typer, Rich, SQLite (WAL + CDC), FastAPI, pytest.

**Spec:** `docs/superpowers/specs/2026-12-25-orchestrator-uri-watchdog-notify-design.md`

## Global Constraints

- Python `>= 3.10`; no new third-party dependencies required.
- Every new source file `<= 500` lines; split cleanly by responsibility.
- `stdout` emits data only; logs, progress, and errors go to `stderr`; exit codes: `0` ok, `1` delivery/execution error, `2` usage/validation/rate-limit error, `130` interrupted.
- `_migrate_notifications(conn)` must run **before** `_migrate_change_log(conn)` in `store_sqlite.init_db`; single-column `id` PK on `notifications` ensures `CDC_TABLES` trigger compatibility.
- Strict single-owner suppression: whenever `WORKAGENT_PIPELINE_ID` is non-empty, standalone `flow run` never emits `source=engine` notifications.
- Delivery failures in engine mode must **never** crash, block, or alter pipeline/flow terminal state.
- Any new CLI command/flag MUST update `cli_help_catalog.py` / `cli_help_subcommands.py` (and `web_args.py` for web-exposed commands like `flow run`) and pass `tests/test_cli_help.py` and `tests/test_webapp_data.py::test_specs_mirror_cli_flags`.
- Tests must stay isolated (`tests/conftest.py` autouse `WORKAGENT_CONFIG_DIR` redirect); never touch real `~/.config/workagent/`.

## Review Focus

1. **`omp://file/...` path normalization and traversal rejection** (`omp://file:///tmp/s.jsonl` must normalize to `/tmp/s.jsonl`; `omp://file/relative.jsonl` and `omp://file//tmp/../etc/passwd` must raise `OrchestratorUriError`, pinned in Task 1: `test_omp_file_normalization_and_traversal_rejected`).
2. **Dynamic `WORKAGENT_PARENT_RUN_ID` fallback for brand-new AGY/GMD orchestrator sessions** whose `conversation_id` / `chat_url` is minted after spawn must resolve from `runs.metadata` when `WORKAGENT_ORCHESTRATOR_URI` is unset (pinned in Task 1: `test_resolve_orchestrator_uri_from_run`).
3. **Item-scoped idle watchdog isolation** must never use the shared pipeline coordinator log; active output from a sibling item must not mask a hung item (pinned in Task 6: `test_idle_probe_ignores_sibling_output`).
4. **Circuit breaker reset & budget semantics:** `max_recovery_attempts = 3` counts 3 total failed executions (1 initial + 2 retries); two consecutive identical failure fingerprints set `circuit_open=True`; `pipeline retry --fresh-retry` resets `recovery_attempts=0`, `consecutive_same_fingerprint=0`, and `circuit_open=False` for a clean slate on a fresh session (pinned in Task 7: `test_circuit_breaker_trips_and_fresh_retry_resets`).
5. **Single-owner suppression:** a child `flow run` executing with `WORKAGENT_PIPELINE_ID` set must suppress engine auto-notify even when `WORKAGENT_ORCHESTRATOR_URI` is set in its environment (pinned in Task 8: `test_flow_run_suppresses_notify_inside_pipeline`).

---

### Task 1: `orchestrator_uri.py` (Parser, Normalizer & Run Resolver)

**Files:**
- Create: `src/workagent/orchestrator_uri.py`
- Test: `tests/test_orchestrator_uri.py`

**Interfaces:**
- Consumes: `store_sqlite.db_path()`, `store_sqlite.get_run(db, run_id, include_deleted_worktrees=True)`
- Produces:
  - `class OrchestratorUriError(ValueError)`
  - `@dataclass(frozen=True) class OrchestratorUri(raw: str, scheme: str, kind: str, target: str, canonical: str)`
  - `parse_orchestrator_uri(raw: str) -> OrchestratorUri`
  - `format_orchestrator_uri(scheme: str, kind: str, target: str) -> str`
  - `resolve_orchestrator_uri_from_run(run_id: int | None) -> str`
  - `resolve_worker_session_uri(item: dict[str, Any]) -> str`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_orchestrator_uri.py
from __future__ import annotations

import pytest

from workagent import store_sqlite as sq
from workagent.orchestrator_uri import (
    OrchestratorUriError,
    parse_orchestrator_uri,
    resolve_orchestrator_uri_from_run,
    resolve_worker_session_uri,
)


def test_parse_valid_uris_and_gmd_shorthand():
    omp_s = parse_orchestrator_uri("omp://session/abc-123")
    assert omp_s.scheme == "omp" and omp_s.kind == "session" and omp_s.target == "abc-123"
    assert omp_s.canonical == "omp://session/abc-123"

    agy = parse_orchestrator_uri("agy://conversation/conv_99")
    assert agy.scheme == "agy" and agy.kind == "conversation" and agy.target == "conv_99"

    gmd_short = parse_orchestrator_uri("https://gemini.google.com/app/deadbeef")
    assert gmd_short.scheme == "gmd" and gmd_short.kind == "chat"
    assert gmd_short.canonical == "gmd://chat/https://gemini.google.com/app/deadbeef"

    gmd_full = parse_orchestrator_uri("gmd://chat/https://gemini.google.com/app/deadbeef")
    assert gmd_full.target == "https://gemini.google.com/app/deadbeef"


def test_omp_file_normalization_and_traversal_rejected():
    parsed = parse_orchestrator_uri("omp://file:///tmp/sessions/a.jsonl")
    assert parsed.target == "/tmp/sessions/a.jsonl"
    assert parsed.canonical == "omp://file//tmp/sessions/a.jsonl"

    for bad in (
        "omp://file/relative/path.jsonl",
        "omp://file//tmp/../etc/passwd",
        "omp://session/has spaces",
        "agy://session/wrong-kind",
        "unknown://foo/bar",
        "",
    ):
        with pytest.raises(OrchestratorUriError):
            parse_orchestrator_uri(bad)


def test_resolve_orchestrator_uri_from_run():
    db = sq.db_path()
    sq.init_db(db)
    r_agy = sq.insert_run(
        db, "orchestrate", [], None, harness_name="agy",
        metadata={"conversation_id": "conv-42"}, state="running",
    )
    assert resolve_orchestrator_uri_from_run(r_agy) == "agy://conversation/conv-42"

    r_gmd = sq.insert_run(
        db, "orchestrate", [], None, harness_name="gmd",
        metadata={"chat_url": "https://gemini.google.com/app/xyz"}, state="running",
    )
    assert resolve_orchestrator_uri_from_run(r_gmd) == "gmd://chat/https://gemini.google.com/app/xyz"

    r_omp = sq.insert_run(
        db, "orchestrate", [], None, harness_name="omp",
        file_path="/tmp/omp-run.jsonl", metadata={}, state="running",
    )
    assert resolve_orchestrator_uri_from_run(r_omp) == "omp://file//tmp/omp-run.jsonl"

    assert resolve_worker_session_uri({"run_id": r_agy}) == "agy://conversation/conv-42"
    assert resolve_orchestrator_uri_from_run(None) == ""
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_orchestrator_uri.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'workagent.orchestrator_uri'`

- [ ] **Step 3: Write minimal implementation**

Create `src/workagent/orchestrator_uri.py`:

```python
"""Canonical multi-harness orchestrator URI parser and run-metadata resolver."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import urlparse

_TOKEN_RE = re.compile(r"^[A-Za-z0-9._:-]+$")
_VALID_SCHEME_KINDS: dict[str, frozenset[str]] = {
    "omp": frozenset({"session", "file"}),
    "agy": frozenset({"conversation"}),
    "gmd": frozenset({"chat"}),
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
                scheme="gmd",
                kind="chat",
                target=text,
                canonical=format_orchestrator_uri("gmd", "chat", text),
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
    kind, target = rest.split("/", 1)
    kind = kind.lower().strip()
    if kind not in _VALID_SCHEME_KINDS[scheme]:
        raise OrchestratorUriError(f"invalid kind {kind!r} for scheme {scheme!r}")
    if not target:
        raise OrchestratorUriError(f"empty target in orchestrator URI: {text!r}")

    if scheme == "omp" and kind == "file":
        norm = target
        while norm.startswith("//"):
            norm = norm[1:]
        if not norm.startswith("/"):
            raise OrchestratorUriError(f"omp://file path must be absolute: {text!r}")
        if ".." in PurePosixPath(norm).parts:
            raise OrchestratorUriError(f"omp://file path must not contain '..': {text!r}")
        target = norm
    elif scheme == "gmd" and kind == "chat":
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
    if (harness == "gmd" or chat_url.startswith("https://")) and chat_url.startswith("https://"):
        return format_orchestrator_uri("gmd", "chat", chat_url)
    cid = str(meta.get("conversation_id") or "").strip()
    if harness == "agy" and cid:
        return format_orchestrator_uri("agy", "conversation", cid)
    acp_sid = str(meta.get("acp_session_id") or "").strip()
    if harness == "omp" and acp_sid:
        return format_orchestrator_uri("omp", "session", acp_sid)
    fp = str(row.get("file_path") or "").strip()
    if harness == "omp" and fp.startswith("/"):
        return format_orchestrator_uri("omp", "file", fp)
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_orchestrator_uri.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/workagent/orchestrator_uri.py tests/test_orchestrator_uri.py
git commit -m "[366] Add canonical multi-harness orchestrator URI parser and resolver"
```

---

### Task 2: `notify_adapters.py` (Pluggable `omp`/`agy`/`gmd` Adapters)

**Files:**
- Create: `src/workagent/notify_adapters.py`
- Test: `tests/test_notify_adapters.py`

**Interfaces:**
- Consumes: `orchestrator_uri.OrchestratorUri`, `backend.get_harness("agy").binary`
- Produces:
  - `@dataclass(frozen=True) class NotifyDeliveryResult(ok: bool, exit_code: int | None, retryable: bool, stdout: str, stderr: str, error: str)`
  - `class NotifyAdapter(Protocol)` (`scheme: str`, `build_command(uri, message, *, metadata=None) -> tuple[list[str], str | None]`)
  - `NOTIFY_ADAPTERS: dict[str, NotifyAdapter]`
  - `register_notify_adapter(adapter: NotifyAdapter) -> None`
  - `get_notify_adapter(scheme: str) -> NotifyAdapter`
  - `is_transient_failure(exit_code: int | None, stderr: str) -> bool`
  - `run_adapter_once(uri: OrchestratorUri, message: str, *, metadata=None, timeout_s: float = 120.0, cwd: str | None = None, runner=None) -> NotifyDeliveryResult`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_notify_adapters.py
from __future__ import annotations

import subprocess

from workagent.notify_adapters import (
    get_notify_adapter,
    is_transient_failure,
    register_notify_adapter,
    run_adapter_once,
)
from workagent.orchestrator_uri import parse_orchestrator_uri


def test_omp_agy_gmd_commands(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
    omp_u = parse_orchestrator_uri("omp://session/s-1")
    argv, stdin = get_notify_adapter("omp").build_command(omp_u, "hello")
    assert argv == ["/usr/bin/omp", "-p", "--resume=s-1", "hello"]
    assert stdin is None

    agy_u = parse_orchestrator_uri("agy://conversation/c-1")
    argv, stdin = get_notify_adapter("agy").build_command(agy_u, "wake")
    assert argv[1:] == ["--dangerously-skip-permissions", "--conversation", "c-1", "-p=wake"]
    assert stdin is None

    gmd_u = parse_orchestrator_uri("https://gemini.google.com/app/abc")
    argv, stdin = get_notify_adapter("gmd").build_command(
        gmd_u,
        "body text",
        metadata={"status": "failed", "task_id": "pipe_1", "summary": "boom", "url": "https://example.com/pr/1"},
    )
    assert argv[:4] == ["/usr/bin/gmd", "notify", "--chat-url", "https://gemini.google.com/app/abc"]
    assert "--status" in argv and "failed" in argv
    assert "--task-id" in argv and "pipe_1" in argv
    assert "--summary" in argv and "boom" in argv
    assert "--url" in argv and "https://example.com/pr/1" in argv
    assert stdin == "body text"


def test_transient_vs_permanent_classification():
    assert is_transient_failure(1, "503 Service Temporarily Unavailable") is True
    assert is_transient_failure(137, "") is True
    assert is_transient_failure(2, "invalid option") is False
    assert is_transient_failure(1, "auth token revoked") is False


def test_custom_adapter_registration_and_missing_binary():
    class DummyAdapter:
        scheme = "dummy"
        def build_command(self, uri, message, *, metadata=None):
            return (["dummy-cli", uri.target, message], None)

    register_notify_adapter(DummyAdapter())
    assert get_notify_adapter("dummy").scheme == "dummy"

    def raise_missing(*a, **k):
        raise FileNotFoundError("omp not found")

    res = run_adapter_once(parse_orchestrator_uri("omp://session/x"), "hi", runner=raise_missing)
    assert res.ok is False and res.retryable is False
    assert "omp not found" in res.error

    def raise_timeout(*a, **k):
        raise subprocess.TimeoutExpired(cmd=["omp"], timeout=5)

    res_t = run_adapter_once(parse_orchestrator_uri("omp://session/x"), "hi", timeout_s=5, runner=raise_timeout)
    assert res_t.ok is False and res_t.retryable is True


def test_run_adapter_once_forwards_cwd(tmp_path):
    seen = {}

    def fake_runner(argv, **kwargs):
        seen["argv"] = argv
        seen["cwd"] = kwargs.get("cwd")
        return subprocess.CompletedProcess(argv, 0, stdout="ok", stderr="")

    res = run_adapter_once(
        parse_orchestrator_uri("omp://session/s-cwd"),
        "ping",
        cwd=str(tmp_path),
        runner=fake_runner,
    )
    assert res.ok is True
    assert seen["cwd"] == str(tmp_path)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_notify_adapters.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'workagent.notify_adapters'`

- [ ] **Step 3: Write minimal implementation**

Create `src/workagent/notify_adapters.py` implementing `OmpNotifyAdapter` (`[omp_bin, "-p", f"--resume={uri.target}", message]`), `AgyNotifyAdapter` (`[binary, "--dangerously-skip-permissions", "--conversation", uri.target, f"-p={message}"]`), `GmdNotifyAdapter`, `NOTIFY_ADAPTERS`, `register_notify_adapter`, `get_notify_adapter`, `is_transient_failure`, and `run_adapter_once` (using `subprocess.run(..., input=stdin_text, text=True, capture_output=True, timeout=timeout_s, cwd=cwd)` by default). Keep `<= 160` lines.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_notify_adapters.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/workagent/notify_adapters.py tests/test_notify_adapters.py
git commit -m "[366] Add pluggable omp, agy, and gmd notify adapters"
```

---

### Task 3: SQLite Schema Migrations, `store_notifications.py` & `store_pipelines.py` Updates

**Files:**
- Modify: `src/workagent/store_sqlite.py` (`CDC_TABLES`, `_migrate_notifications`, `_migrate_pipelines`, `init_db`)
- Create: `src/workagent/store_notifications.py`
- Modify: `src/workagent/store_pipelines.py`
- Modify: `src/workagent/store.py`
- Test: `tests/test_store_notifications.py`

**Interfaces:**
- Consumes: `store_sqlite.db_path()`, `store_sqlite.connect(path)`, `store_sqlite.init_db(path)`
- Produces (re-exported via `src/workagent/store.py`):
  - `create_notification(*, source, event, uri, harness="", pipeline_id="", wave_index=None, item_id="", flow_id=None, run_id=None, status="pending", payload=None, fingerprint="") -> dict`
  - `update_notification(notification_id: int, **fields) -> dict | None`
  - `get_notification(notification_id: int) -> dict | None`
  - `list_notifications(*, pipeline_id="", flow_id=None, source="", uri="", limit=50) -> list[dict]`
  - `count_recent_worker_notifications(*, uri: str, pipeline_id: str = "", flow_id: int | None = None, run_id: int | None = None) -> tuple[int, str]` (counts `status IN ('pending','sent')` within scope, falling back to per-`uri` when all scope IDs are empty; returns `(count, latest_created_at_iso)`)
  - Updated `store_pipelines.create_pipeline(...)` optional kwargs: `notify_orchestrator_uri: str = ""`, `notify_on: list[str] | tuple[str, ...] | None = None`, `step_timeout_s: int = 3600`, `idle_timeout_s: int = 900`, `wave_timeout_s: int = 10800`, `max_recovery_attempts: int = 3`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_store_notifications.py
from __future__ import annotations

from workagent import store
from workagent import store_sqlite as sq


def test_notifications_table_cdc_and_pipeline_columns():
    db = sq.db_path()
    sq.init_db(db)
    conn = sq.connect(db)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "notifications" in tables
        # Idempotent re-run
        sq._migrate_notifications(conn)
        sq._migrate_pipelines(conn)
        triggers = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
        assert "trg_cdc_notifications_insert" in triggers
        p_cols = {r[1] for r in conn.execute("PRAGMA table_info(pipelines)")}
        for col in ("notify_orchestrator_uri", "notify_on_json", "step_timeout_s", "idle_timeout_s", "wave_timeout_s", "max_recovery_attempts"):
            assert col in p_cols
        pi_cols = {r[1] for r in conn.execute("PRAGMA table_info(pipeline_items)")}
        for col in ("recovery_attempts", "max_recovery_attempts", "last_failure_fingerprint", "consecutive_same_fingerprint", "circuit_open", "timeout_kind"):
            assert col in pi_cols
    finally:
        conn.close()


def test_notification_crud_and_worker_rate_query():
    n1 = store.create_notification(
        source="worker", event="worker_escalation", uri="omp://session/s1",
        harness="omp", pipeline_id="pipe_1", payload={"msg": "need secret"},
    )
    assert n1["status"] == "pending"
    updated = store.update_notification(n1["id"], status="sent", attempts=1, exit_code=0, delivered_at="2026-12-25T00:00:00+00:00")
    assert updated["status"] == "sent" and updated["attempts"] == 1
    rows = store.list_notifications(pipeline_id="pipe_1")
    assert len(rows) == 1 and rows[0]["id"] == n1["id"]
    cnt, latest = store.count_recent_worker_notifications(uri="omp://session/s1", pipeline_id="pipe_1")
    assert cnt == 1 and latest
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_store_notifications.py -v`
Expected: FAIL with missing `notifications` table / `store.create_notification`

- [ ] **Step 3: Write minimal implementation**

1. In `src/workagent/store_sqlite.py`:
   - Add `("notifications", "id")` to `CDC_TABLES`.
   - Add `_migrate_notifications(conn)` creating `notifications` and its 3 indexes (`idx_notifications_pipeline`, `idx_notifications_source_uri`, `idx_notifications_flow`).
   - Add the 6 `ALTER TABLE pipelines ADD COLUMN ...` and 6 `ALTER TABLE pipeline_items ADD COLUMN ...` idempotent guards to `_migrate_pipelines(conn)`.
   - Call `_migrate_notifications(conn)` before `_migrate_change_log(conn)` in `init_db()` and update `_schema_current(path)` in `src/workagent/store_sqlite.py` to require `"notifications" in tables` plus the 6 new `pipelines` columns and 6 new `pipeline_items` columns (`_CDC_TRIGGER_NAMES` auto-includes `notifications` triggers via `CDC_TABLES`).
2. Create `src/workagent/store_notifications.py` with the CRUD and rate-limit query helpers.
3. Update `src/workagent/store_pipelines.py` (`_PIPELINE_UPDATE_COLS`, `_ITEM_UPDATE_COLS`, `_pipeline_summary`, `_item_dict`, `create_pipeline`).
4. Re-export `store_notifications` functions in `src/workagent/store.py`.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_store_notifications.py tests/test_store_pipelines.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/workagent/store_sqlite.py src/workagent/store_notifications.py src/workagent/store_pipelines.py src/workagent/store.py tests/test_store_notifications.py
git commit -m "[366] Add notifications table, CDC triggers, and pipeline watchdog/recovery columns"
```

---

### Task 4: `notify_service.py` (Payloads, Fingerprinting, Rate Limiting & Retry Delivery)

**Files:**
- Create: `src/workagent/notify_service.py`
- Test: `tests/test_notify_service.py`

**Interfaces:**
- Consumes: `orchestrator_uri.parse_orchestrator_uri`, `notify_adapters.run_adapter_once`, `store_notifications.*`
- Produces:
  - `DEFAULT_NOTIFY_ON: tuple[str, ...] = ("done", "waiting_approval", "failed", "timeout")`
  - `VALID_NOTIFY_EVENTS: frozenset[str]`
  - `compute_failure_fingerprint(item_id: str, error: str, timeout_kind: str = "") -> str`
  - `build_engine_notification_payload(*, event: str, pipeline_id: str = "", wave_index: int | None = None, wave_name: str = "", item_id: str = "", flow_id: int | None = None, run_id: int | None = None, worker_session_uri: str = "", timeout_kind: str = "", error: str = "", failure_fingerprint: str = "", attempt_count: int = 0, max_recovery_attempts: int = 3, consecutive_same_fingerprint: int = 0, circuit_open: bool = False, summary: str = "") -> tuple[str, dict[str, Any]]`
  - `check_worker_rate_limit(uri: str, *, pipeline_id: str = "", flow_id: int | None = None, run_id: int | None = None) -> tuple[bool, str]`
  - `deliver_notification(notification_id: int, message: str, *, metadata: dict[str, Any] | None = None, timeout_s: float = 120.0, max_retries: int = 2, backoffs: tuple[float, ...] = (2.0, 6.0), cwd: str | None = None, runner=None, sleep_fn=time.sleep) -> dict[str, Any]`
  - `dispatch_notification_async(*, uri: str, event: str, message: str, metadata: dict[str, Any] | None = None, source: str = "engine", pipeline_id: str = "", wave_index: int | None = None, item_id: str = "", flow_id: int | None = None, run_id: int | None = None, fingerprint: str = "", timeout_s: float = 120.0, cwd: str | None = None, spawner=None, runner=None) -> dict[str, Any]`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_notify_service.py
from __future__ import annotations

import json

from workagent.notify_adapters import NotifyDeliveryResult
from workagent.notify_service import (
    build_engine_notification_payload,
    check_worker_rate_limit,
    compute_failure_fingerprint,
    deliver_notification,
)
from workagent import store


def test_failure_fingerprint_normalizes_volatile_tokens():
    fp1 = compute_failure_fingerprint("impl_366", "2026-12-25T07:00:00Z pid=1234 timeout 905s sha abc123456", timeout_kind="idle")
    fp2 = compute_failure_fingerprint("impl_366", "2026-12-26T08:11:22Z pid=9999 timeout 912s sha deadbeef99", timeout_kind="idle")
    assert fp1 == fp2
    assert fp1.startswith("idle:impl_366:")


def test_build_engine_payload_contains_markdown_and_json_block():
    text, data = build_engine_notification_payload(
        event="timeout", pipeline_id="pipe_1234", wave_index=1, wave_name="impl",
        item_id="impl_366", flow_id=42, run_id=118, worker_session_uri="agy://conversation/abc",
        timeout_kind="idle", error="watchdog timeout (idle)", failure_fingerprint="idle:impl_366:abc",
        attempt_count=1, max_recovery_attempts=3, consecutive_same_fingerprint=1, circuit_open=False,
    )
    assert "pipe_1234" in text and "```json" in text
    block = text.split("```json\n", 1)[1].split("\n```", 1)[0]
    parsed = json.loads(block)
    assert parsed["remaining_nudge_budget"] == 2
    assert parsed["source"] == "engine"
    assert parsed == data


def test_deliver_notification_retries_transient_then_succeeds():
    n = store.create_notification(source="engine", event="done", uri="omp://session/s1", harness="omp")
    calls = []

    def flaky_runner(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            return NotifyDeliveryResult(ok=False, exit_code=1, retryable=True, stdout="", stderr="503", error="503")
        return NotifyDeliveryResult(ok=True, exit_code=0, retryable=False, stdout="ok", stderr="", error="")

    out = deliver_notification(n["id"], "done", runner=flaky_runner, backoffs=(0.0, 0.0), sleep_fn=lambda _: None)
    assert out["status"] == "sent" and out["attempts"] == 2
    assert len(calls) == 2


def test_worker_rate_limit_enforces_max_and_cooldown(monkeypatch):
    monkeypatch.setenv("WORKAGENT_WORKER_NOTIFY_MAX", "2")
    monkeypatch.setenv("WORKAGENT_WORKER_NOTIFY_COOLDOWN_S", "0")
    ok, _ = check_worker_rate_limit("omp://session/s1", pipeline_id="pipe_rl")
    assert ok is True
    store.create_notification(source="worker", event="worker_escalation", uri="omp://session/s1", pipeline_id="pipe_rl", status="sent")
    store.create_notification(source="worker", event="worker_escalation", uri="omp://session/s1", pipeline_id="pipe_rl", status="sent")
    ok2, reason = check_worker_rate_limit("omp://session/s1", pipeline_id="pipe_rl")
    assert ok2 is False and "cap" in reason.lower()


def test_dispatch_notification_async_spawns_detached_worker():
    calls = []

    def fake_spawner(argv, **kwargs):
        calls.append((argv, kwargs))
        return type("P", (), {"pid": 9999})()

    row = dispatch_notification_async(
        uri="omp://session/s1",
        event="done",
        message="all done",
        pipeline_id="pipe_det",
        spawner=fake_spawner,
    )
    assert row["status"] == "pending" and row["id"] > 0
    assert len(calls) == 1
    argv, kwargs = calls[0]
    assert argv[-3:] == ["notify", "_deliver", str(row["id"])]
    assert kwargs.get("start_new_session") is True
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_notify_service.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'workagent.notify_service'`

- [ ] **Step 3: Write minimal implementation**

Create `src/workagent/notify_service.py` implementing all functions in `Interfaces`. Also resolve `cwd` from `metadata.get("cwd")` or the orchestrator parent run's workdir (via `WORKAGENT_PARENT_RUN_ID` / `runs` metadata, falling back to `os.getcwd()`) and forward it through `deliver_notification` → `run_adapter_once`. `dispatch_notification_async` inserts the `notifications` row synchronously (storing rendered message/metadata in `payload_json`) and spawns a detached child worker subprocess `[sys.executable, "-m", "workagent", "notify", "_deliver", str(nid)]` with `start_new_session=True`, `stdin=DEVNULL`, `stdout=DEVNULL`, `stderr=DEVNULL` via injectable `spawner` (or calls `deliver_notification` directly when `runner` is supplied in tests). Catch all exceptions so delivery never propagates into the coordinator loop.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_notify_service.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/workagent/notify_service.py tests/test_notify_service.py
git commit -m "[366] Add notify service with payload builder, fingerprinting, rate limiter, and retry delivery"
```

---

### Task 5: `cli_notify.py` (`workagent notify` CLI & Help Catalog)

**Files:**
- Create: `src/workagent/cli_notify.py`
- Modify: `src/workagent/cli.py`
- Modify: `src/workagent/cli_help_catalog.py`
- Modify: `tests/test_webapp_data.py` (skip CLI-only `notify` / `notify _deliver` in `test_specs_mirror_cli_flags`)
- Test: `tests/test_cli_notify.py`

**Interfaces:**
- Consumes: `orchestrator_uri.parse_orchestrator_uri`, `orchestrator_uri.resolve_orchestrator_uri_from_run`, `notify_adapters.get_notify_adapter`, `notify_service.check_worker_rate_limit`, `notify_service.deliver_notification`, `store.create_notification`
- Produces: Typer command `workagent notify [URI] ...` + hidden `workagent notify _deliver <id>` helper (for `--detach`).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_cli_notify.py
from __future__ import annotations

import json
from typer.testing import CliRunner

from workagent.cli import app
from workagent.notify_adapters import NotifyDeliveryResult

runner = CliRunner()


def test_cli_notify_dry_run_and_env_uri(monkeypatch):
    monkeypatch.setenv("WORKAGENT_ORCHESTRATOR_URI", "omp://session/env-s1")
    res = runner.invoke(app, ["notify", "--message", "ping", "--dry-run", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["dry_run"] is True and data["uri"] == "omp://session/env-s1" and data["harness"] == "omp"


def test_cli_notify_missing_uri_or_message_exits_2(monkeypatch):
    monkeypatch.delenv("WORKAGENT_ORCHESTRATOR_URI", raising=False)
    monkeypatch.delenv("WORKAGENT_PARENT_RUN_ID", raising=False)
    r1 = runner.invoke(app, ["notify", "--message", "hi"])
    assert r1.exit_code == 2
    r2 = runner.invoke(app, ["notify", "omp://session/s1"])
    assert r2.exit_code == 2


def test_cli_notify_sync_delivery_and_stdin(monkeypatch):
    monkeypatch.setattr(
        "workagent.notify_adapters.run_adapter_once",
        lambda *a, **k: NotifyDeliveryResult(ok=True, exit_code=0, retryable=False, stdout="sent", stderr="", error=""),
    )
    res = runner.invoke(app, ["notify", "agy://conversation/c1", "--json"], input="from stdin")
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["status"] == "sent" and data["uri"] == "agy://conversation/c1"


def test_cli_notify_detach_and_rate_limit(monkeypatch):
    monkeypatch.setattr("subprocess.Popen", lambda *a, **k: type("P", (), {"pid": 4242})())
    res = runner.invoke(app, ["notify", "omp://session/s1", "--message", "async", "--detach", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["status"] == "pending" and data["notification_id"] > 0

    monkeypatch.setenv("WORKAGENT_WORKER_NOTIFY_MAX", "1")
    monkeypatch.setenv("WORKAGENT_WORKER_NOTIFY_COOLDOWN_S", "0")
    monkeypatch.setenv("WORKAGENT_PIPELINE_ID", "pipe_rl_cli")
    from workagent import store
    store.create_notification(source="worker", event="worker_escalation", uri="omp://session/s1", pipeline_id="pipe_rl_cli", status="sent")
    rl = runner.invoke(app, ["notify", "omp://session/s1", "--message", "spam"])
    assert rl.exit_code == 2
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_cli_notify.py -v`
Expected: FAIL (unknown command `notify`)

- [ ] **Step 3: Write minimal implementation**

Create `src/workagent/cli_notify.py`, import it in `src/workagent/cli.py`, add `HelpMeta` for `notify` in `src/workagent/cli_help_catalog.py` (`_TOP_HELP_META`, verifying root help stays `<= 120` lines / `<= 12000` chars), and skip `notify` (and `notify _deliver`) in `tests/test_webapp_data.py::test_specs_mirror_cli_flags`.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_cli_notify.py tests/test_cli_help.py tests/test_webapp_data.py::test_specs_mirror_cli_flags -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/workagent/cli_notify.py src/workagent/cli.py src/workagent/cli_help_catalog.py tests/test_webapp_data.py tests/test_cli_notify.py
git commit -m "[366] Add workagent notify CLI subcommand and help metadata"
```

---

### Task 6: `pipeline_watchdog.py` (Duration Parser, Precedence, Activity Probe & Termination)

**Files:**
- Create: `src/workagent/pipeline_watchdog.py`
- Test: `tests/test_pipeline_watchdog.py`

**Interfaces:**
- Produces:
  - `DEFAULT_IDLE_TIMEOUT_S = 900`
  - `DEFAULT_STEP_TIMEOUT_S = 3600`
  - `DEFAULT_WAVE_TIMEOUT_S = 10800`
  - `parse_duration_seconds(raw: str | int | float | None) -> int`
  - `resolve_timeout_settings(*, item_spec=None, wave_spec=None, pipeline_cfg=None) -> dict[str, int]` (keys: `idle_timeout_s`, `step_timeout_s`, `wave_timeout_s`)
  - `latest_activity_epoch(paths: list[Path], *, floor_epoch: float) -> float`
  - `evaluate_item_timeout(*, started_epoch: float, activity_epoch: float, now_epoch: float, step_timeout_s: int, idle_timeout_s: int) -> tuple[str, float, int] | None` (returns `(timeout_kind, elapsed_s, limit_s)` or `None`)
  - `evaluate_wave_timeout(*, started_epoch: float, now_epoch: float, wave_timeout_s: int) -> tuple[str, float, int] | None`
  - `terminate_process_group(proc: Any, *, grace_s: float = 5.0) -> None`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_pipeline_watchdog.py
from __future__ import annotations

import os
import time
import pytest

from workagent.pipeline_watchdog import (
    evaluate_item_timeout,
    evaluate_wave_timeout,
    latest_activity_epoch,
    parse_duration_seconds,
    resolve_timeout_settings,
)


def test_parse_duration_seconds():
    assert parse_duration_seconds("0") == 0
    assert parse_duration_seconds("off") == 0
    assert parse_duration_seconds(120) == 120
    assert parse_duration_seconds("45s") == 45
    assert parse_duration_seconds("15m") == 900
    assert parse_duration_seconds("2h") == 7200
    assert parse_duration_seconds("1h30m") == 5400
    with pytest.raises(ValueError):
        parse_duration_seconds("-5m")
    with pytest.raises(ValueError):
        parse_duration_seconds("banana")


def test_timeout_precedence(monkeypatch):
    monkeypatch.setenv("WORKAGENT_IDLE_TIMEOUT_S", "600")
    s = resolve_timeout_settings(
        item_spec={"step_timeout": "20m"},
        wave_spec={"idle_timeout": "5m", "wave_timeout": "1h"},
        pipeline_cfg={"idle_timeout_s": 900},
    )
    assert s["step_timeout_s"] == 1200
    assert s["idle_timeout_s"] == 300
    assert s["wave_timeout_s"] == 3600


def test_idle_probe_ignores_sibling_output(tmp_path):
    item_out = tmp_path / "item_a.stdout.log"
    item_out.write_text("old")
    old = time.time() - 1000
    os.utime(item_out, (old, old))
    # Only pass item-scoped paths; sibling activity never enters the probe.
    act = latest_activity_epoch([item_out], floor_epoch=old)
    assert act == old
    hit = evaluate_item_timeout(
        started_epoch=old, activity_epoch=act, now_epoch=old + 950,
        step_timeout_s=3600, idle_timeout_s=900,
    )
    assert hit is not None and hit[0] == "idle"
    assert evaluate_wave_timeout(started_epoch=old, now_epoch=old + 11000, wave_timeout_s=10800)[0] == "wave_wall"


def test_terminal_item_skips_default_watchdogs_unless_overridden():
    s_default = resolve_timeout_settings(
        item_spec={"run_mode": "terminal"},
        wave_spec={"idle_timeout": "5m", "step_timeout": "30m", "wave_timeout": "1h"},
        pipeline_cfg={"idle_timeout_s": 900, "step_timeout_s": 3600},
    )
    assert s_default["idle_timeout_s"] == 0
    assert s_default["step_timeout_s"] == 0
    assert s_default["wave_timeout_s"] == 3600

    s_override = resolve_timeout_settings(
        item_spec={"run_mode": "terminal", "idle_timeout": "10m", "step_timeout": "45m"},
        wave_spec={"wave_timeout": "1h"},
    )
    assert s_override["idle_timeout_s"] == 600
    assert s_override["step_timeout_s"] == 2700
    assert s_override["wave_timeout_s"] == 3600
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_pipeline_watchdog.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'workagent.pipeline_watchdog'`

- [ ] **Step 3: Write minimal implementation**

Create `src/workagent/pipeline_watchdog.py` implementing all functions in `Interfaces`. `resolve_timeout_settings` automatically disables `idle_timeout_s` (`0`) and `step_timeout_s` (`0`) when `(item_spec or {}).get("run_mode") == "terminal"` unless explicitly set in `item_spec`; `headless`/`acp` items keep full default watchdogs and wave wall-clock timeout still applies. `terminate_process_group` sends `SIGTERM` to `os.killpg(proc.pid, signal.SIGTERM)`, waits `grace_s`, then sends `SIGKILL` if still alive (safely handling `ProcessLookupError`/`PermissionError` and non-POSIX fake proc objects in unit tests).

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_pipeline_watchdog.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/workagent/pipeline_watchdog.py tests/test_pipeline_watchdog.py
git commit -m "[366] Add pipeline watchdog duration parser, activity probe, and timeout evaluator"
```

---

### Task 7: Pipeline Engine, Spec, Preflight, CLI & REST API Integration

**Files:**
- Modify: `src/workagent/pipeline_spec.py`
- Modify: `src/workagent/pipeline_preflight.py`
- Modify: `src/workagent/pipeline_engine.py`
- Modify: `src/workagent/pipeline_controls.py` (`retry_pipeline()` resets `recovery_attempts`, `consecutive_same_fingerprint`, and `circuit_open` on `fresh_retry=True`)
- Modify: `src/workagent/cli_pipeline.py`
- Modify: `src/workagent/web_pipelines_routes.py`
- Modify: `src/workagent/cli_help_subcommands.py`
- Test: `tests/test_pipeline_notify_watchdog.py`

**Interfaces:**
- Consumes: `orchestrator_uri.parse_orchestrator_uri`, `orchestrator_uri.resolve_orchestrator_uri_from_run`, `orchestrator_uri.resolve_worker_session_uri`, `notify_service.*`, `pipeline_watchdog.*`, `store.list_notifications`
- Produces:
  - Spec fields: `notify_orchestrator`, `notify_on`, `idle_timeout`, `step_timeout`, `wave_timeout`, `max_recovery_attempts`
  - CLI flags on `pipeline run` (and `--notify-orchestrator` on `pipeline validate`): `--notify-orchestrator`, `--notify-on`, `--idle-timeout`, `--step-timeout`, `--wave-timeout`, `--max-recovery-attempts`
  - Engine watchdog termination + fingerprint/circuit-breaker updates + async `source=engine` auto-notify on `done`, `waiting_approval`, blocking `failed`/`timeout`, and opt-in `wave_done`/`item_failed`
  - REST endpoint: `GET /api/pipelines/{pipeline_id}/notifications?limit=50`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_pipeline_notify_watchdog.py
from __future__ import annotations

from workagent import pipeline_engine as pe
from workagent import pipeline_preflight as pf
from workagent import store


def test_preflight_rejects_invalid_notify_uri_and_timeout():
    raw = {
        "name": "bad",
        "notify_orchestrator": "bogus://nope",
        "idle_timeout": "not-a-duration",
        "waves": [{"name": "w0", "items": [{"id": "a", "kind": "action", "action": "sync", "ref": "o/r#1"}]}],
    }
    report = pf.run_preflight(raw, skip_remote_check=True)
    assert report["ok"] is False
    assert any("uri" in e.lower() or "bogus" in e.lower() for e in report["errors"])


def test_circuit_breaker_trips_and_fresh_retry_resets(monkeypatch):
    events = []
    monkeypatch.setattr(
        "workagent.notify_service.dispatch_notification_async",
        lambda **kw: events.append(kw) or {"id": len(events), "status": "pending"},
    )
    p = store.create_pipeline(
        name="cb",
        spec={"name": "cb", "waves": []},
        waves=[{"wave_index": 0, "name": "w0"}],
        items=[{"item_id": "a", "wave_index": 0, "kind": "action", "ref": "o/r#1", "canonical_target": "github:o/r#1", "repo_key": "", "spec": {"id": "a", "kind": "action", "action": "sync", "ref": "o/r#1"}}],
        edges=[],
        notify_orchestrator_uri="omp://session/orch-1",
    )

    class FailProc:
        pid = 12345
        def poll(self):
            return 1

    # First failure
    pe.run_coordinator(p["id"], spawner=lambda *a, **k: FailProc(), poll_interval=0)
    d1 = store.get_pipeline(p["id"])
    i1 = d1["items"][0]
    assert i1["recovery_attempts"] == 1 and i1["consecutive_same_fingerprint"] == 1 and i1["circuit_open"] is False
    assert any(e["event"] == "failed" for e in events)

    # Second identical failure trips circuit breaker
    store.update_pipeline(p["id"], status="running")
    store.update_pipeline_wave(p["id"], 0, status="running")
    store.update_pipeline_item(p["id"], "a", status="pending")
    pe.run_coordinator(p["id"], spawner=lambda *a, **k: FailProc(), poll_interval=0)
    i2 = store.get_pipeline(p["id"])["items"][0]
    assert i2["recovery_attempts"] == 2 and i2["consecutive_same_fingerprint"] == 2 and i2["circuit_open"] is True

    # --fresh-retry resets recovery_attempts and circuit breaker for a clean slate
    from workagent import pipeline_controls as pc
    pc.retry_pipeline(p["id"], item_id="a", fresh_retry=True, spawn=False)
    i3 = store.get_pipeline(p["id"])["items"][0]
    assert i3["consecutive_same_fingerprint"] == 0 and i3["circuit_open"] is False and i3["recovery_attempts"] == 0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_pipeline_notify_watchdog.py -v`
Expected: FAIL (unexpected keyword `notify_orchestrator_uri` / preflight does not validate URI)

- [ ] **Step 3: Write minimal implementation**

Update `pipeline_spec.py` (keep omitted timeout fields as `None` so env vars are never shadowed), `pipeline_preflight.py`, `pipeline_engine.py` (watchdog check per poll tick, fingerprint + circuit breaker update helper, `_emit_pipeline_event`), `pipeline_controls.py` (reset `recovery_attempts=0`, `consecutive_same_fingerprint=0`, and `circuit_open=0` in `retry_pipeline()` when `fresh_retry=True`), `cli_pipeline.py` (merge CLI flags into `raw_spec`, resolve `WORKAGENT_ORCHESTRATOR_URI` / `WORKAGENT_PARENT_RUN_ID`, and resolve `spec -> env -> default` timeouts at persistence time), `web_pipelines_routes.py` (`GET /api/pipelines/{pipeline_id}/notifications` + POST overrides + env-aware timeout resolution), and `cli_help_subcommands.py`.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_pipeline_notify_watchdog.py tests/test_cli_help.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/workagent/pipeline_spec.py src/workagent/pipeline_preflight.py src/workagent/pipeline_engine.py src/workagent/pipeline_controls.py src/workagent/cli_pipeline.py src/workagent/web_pipelines_routes.py src/workagent/cli_help_subcommands.py tests/test_pipeline_notify_watchdog.py
git commit -m "[366] Integrate watchdogs, circuit breaker, and auto-notify into pipeline engine and REST API"
```

---

### Task 8: Standalone `flow run` Auto-Notify & `workagent orchestrate` URI Auto-Wiring

**Files:**
- Modify: `src/workagent/cli_flow_run.py`
- Modify: `src/workagent/cli_harness.py`
- Modify: `src/workagent/web_args.py` (mirror new `flow run` flags in `VAL_FLAGS["flow run"]`)
- Test: `tests/test_flow_notify_and_orchestrate_uri.py`

**Interfaces:**
- Consumes: `orchestrator_uri.parse_orchestrator_uri`, `orchestrator_uri.resolve_orchestrator_uri_from_run`, `notify_service.dispatch_notification_async`, `pipeline_watchdog.parse_duration_seconds`
- Produces:
  - `flow run` flags: `--notify-orchestrator`, `--notify-on`, `--step-timeout` (wired directly to `_run_harness(..., timeout_s=...)`; `--idle-timeout` stays strictly in `pipeline_engine.py`)
  - Single-owner suppression when `WORKAGENT_PIPELINE_ID` is non-empty
  - `cli_harness.py` exports `WORKAGENT_ORCHESTRATOR_URI` alongside `WORKAGENT_PARENT_RUN_ID` when `result.get("propagate_parent_run_id")` is truthy and restores it in `finally`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_flow_notify_and_orchestrate_uri.py
from __future__ import annotations

import os

from workagent.cli_flow_run import _maybe_emit_flow_notification


def test_flow_run_suppresses_notify_inside_pipeline(monkeypatch):
    sent = []
    monkeypatch.setenv("WORKAGENT_PIPELINE_ID", "pipe_abc")
    monkeypatch.setenv("WORKAGENT_ORCHESTRATOR_URI", "omp://session/s1")
    monkeypatch.setattr(
        "workagent.notify_service.dispatch_notification_async",
        lambda **kw: sent.append(kw),
    )
    _maybe_emit_flow_notification(
        flow_id=10, event="done", notify_uri="omp://session/s1", notify_on=("done", "failed", "timeout"),
    )
    assert sent == []


def test_standalone_flow_emits_notification(monkeypatch):
    sent = []
    monkeypatch.delenv("WORKAGENT_PIPELINE_ID", raising=False)
    monkeypatch.setattr(
        "workagent.notify_service.dispatch_notification_async",
        lambda **kw: sent.append(kw),
    )
    _maybe_emit_flow_notification(
        flow_id=10, event="done", notify_uri="omp://session/s1", notify_on=("done", "failed", "timeout"),
    )
    assert len(sent) == 1 and sent[0]["flow_id"] == 10 and sent[0]["event"] == "done"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_flow_notify_and_orchestrate_uri.py -v`
Expected: FAIL (`ImportError: cannot import name '_maybe_emit_flow_notification'`)

- [ ] **Step 3: Write minimal implementation**

1. Add `_maybe_emit_flow_notification(...)` and optional `--notify-orchestrator`, `--notify-on`, `--step-timeout` (wired directly to `_run_harness(..., timeout_s=...)`) to `flow run` in `src/workagent/cli_flow_run.py`, calling it on terminal completion/failure/timeout only when `WORKAGENT_PIPELINE_ID` is empty.
2. In `src/workagent/cli_harness.py`, when `result.get("propagate_parent_run_id")` is truthy, compute `orch_uri` (checking `resolve_orchestrator_uri_from_run(run_id)` first, then pre-launch `session_path` as `omp://file/<session_path>` / `resume_session_id` as `omp://session/<id>` for `omp`, or resumed `agy`/`gmd` metadata when `file_path` is not yet stored in DB), export `os.environ["WORKAGENT_ORCHESTRATOR_URI"]`, and restore in `finally`.
3. Mirror the 3 new `flow run` flags (`--notify-orchestrator`, `--notify-on`, `--step-timeout`) in `src/workagent/web_args.py` `VAL_FLAGS["flow run"]`.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_flow_notify_and_orchestrate_uri.py tests/test_webapp_data.py::test_specs_mirror_cli_flags -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/workagent/cli_flow_run.py src/workagent/cli_harness.py src/workagent/web_args.py tests/test_flow_notify_and_orchestrate_uri.py
git commit -m "[366] Add standalone flow auto-notify with single-owner suppression and orchestrate URI auto-wiring"
```

---

### Task 9: Documentation, Skills, Parity & Full Verification

**Files:**
- Modify: `skills/using-workagent/SKILL.md`
- Modify: `docs/skills/workagent-orchestrate/SKILL.md`
- Modify: `web/API_CONTRACT.md`
- Modify: `web/FEATURE_INVENTORY.md`
- Modify: `CHANGELOG.md`

- [ ] **Step 1: Update skills and contract docs**

- Document `workagent notify` (`source=worker` mid-run escalations), `WORKAGENT_ORCHESTRATOR_URI`, and `--notify-orchestrator` in `skills/using-workagent/SKILL.md`.
- Document the safe unattended recovery allowlist vs. mandatory human-escalation boundaries, `circuit_open` / `remaining_nudge_budget` handling, and zero-polling wakeup flow in `docs/skills/workagent-orchestrate/SKILL.md`.
- Document `GET /api/pipelines/{pipeline_id}/notifications` and the new `POST /api/pipelines` fields in `web/API_CONTRACT.md` and `web/FEATURE_INVENTORY.md`.
- Append one line under `## Unreleased` in `CHANGELOG.md`:
  `- Add multi-harness orchestrator URIs, watchdog timeouts, auto-notify, and workagent notify CLI [366]`

- [ ] **Step 2: Run full test suite and help/parity gates**

Run: `uv run pytest -q`
Expected: PASS (0 failures).

- [ ] **Step 3: Commit**

```bash
git add skills/using-workagent/SKILL.md docs/skills/workagent-orchestrate/SKILL.md web/API_CONTRACT.md web/FEATURE_INVENTORY.md CHANGELOG.md
git commit -m "[366] Document notify CLI, orchestrator URI auto-wiring, and watchdog recovery rules"
```
