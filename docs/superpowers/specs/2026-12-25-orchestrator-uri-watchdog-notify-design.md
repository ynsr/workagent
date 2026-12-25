# Generalized Multi-Harness Orchestrator URI, Watchdog Timeouts, Auto-Notify & `workagent notify` CLI Design

> Issue: [#366](https://github.com/ynsr/workagent/issues/366)
> Date: 2026-12-25
> Status: Proposed (Wave 3 Spec & Plan PR — Approved Design Decisions)

## 1. Intent, Goals & Hybrid Architecture

`workagent pipeline` (`#365`) runs detached multi-wave orchestrations of flows and bare actions, and `workagent flow run` runs single-worktree multi-step flows. Previously, neither subsystem had a generalized way to wake up a calling AI orchestrator session across harnesses (`omp`, `agy`, `gmd`) on completion, approval gates, blocking failures, or hung/stalled workers. Orchestrators had to poll `pipeline show` / `flow show` or rely on worker harnesses reporting their own completion—which fails silently whenever a worker crashes, loses auth, or hangs.

This design adopts a **hybrid notification architecture**:

1. **Deterministic engine-owned auto-notify (primary backbone):** `workagent` itself emits lifecycle notifications (`source=engine`) on completion, approval-gate wait, blocking failure, or watchdog timeout—never relying on a potentially crashed or timed-out worker harness to report its own failure. Shared between `workagent pipeline` and standalone `workagent flow run` with strict **single-owner suppression**: whenever `WORKAGENT_PIPELINE_ID` is set in the environment, child `flow run` processes suppress their own auto-notify so the parent pipeline coordinator is the sole emitter.
2. **Thin `workagent notify` CLI subcommand (shared transport primitive):** Exposes the exact same URI parser and pluggable harness adapters for manual CLI smoke-testing and optional mid-run semantic worker escalations (tagged `source=worker`, e.g., ambiguous spec or missing secret), never duplicating engine lifecycle notifications.

### Dependencies & Parallel Work

- **Builds on:** `#364` (GitLab-style retried step runs & interactive harness-session resume, merged in `9e3b43d`).
- **Builds on:** `#365` (native `workagent pipeline` multi-wave engine & REST API, merged in `0de5ff2`).
- **Parallel-safe with:** `#370` (Pipeline Web UI control plane) — all new pipeline notification columns and `GET /api/pipelines/{id}/notifications` are additive.

### Goals

1. Support a canonical, extensible **multi-harness orchestrator URI** addressing an exact session/chat across `omp`, `agy`, and `gmd` (with raw `https://gemini.google.com/...` shorthand).
2. Add **per-item idle-output, per-item wall-clock, and per-wave wall-clock watchdog timeouts** that cleanly terminate hung child process groups (`SIGTERM` → grace → `SIGKILL`) before notifying the orchestrator so worktree locks are freed for recovery.
3. Deliver engine notifications **async fire-and-forget** via a detached child worker subprocess (`python -m workagent notify _deliver <notification_id>`, `start_new_session=True`) so delivery survives coordinator and flow process exit, with bounded transient retries (`2` retries, `2s`/`6s` backoff, `120s` per-attempt timeout) and a durable SQLite audit trail (`notifications` table + CDC triggers) so delivery errors never block or alter pipeline/flow state.
4. Provide a thin **`workagent notify` CLI** (synchronous by default with `--detach` opt-in, stdin/`--file`/`--message`, `--dry-run`, `--json`) sharing the same URI parser, adapters, and worker rate limiter.
5. Track **per-item recovery budget** (`max_recovery_attempts = 3`) and a **failure-fingerprint circuit breaker** (`2` consecutive identical normalized fingerprints open the circuit) in SQLite, paired with explicit orchestrator safe-action vs. human-escalation boundaries.
6. Auto-wire **`WORKAGENT_ORCHESTRATOR_URI`** alongside `WORKAGENT_PARENT_RUN_ID` in `workagent orchestrate`, with a dynamic DB fallback (`resolve_orchestrator_uri_from_run`) for brand-new `agy`/`gmd` sessions whose ID is minted after process spawn.
7. Update `skills/using-workagent/SKILL.md` and `docs/skills/workagent-orchestrate/SKILL.md`.

### Settled Design Decisions

| Topic | Decision |
|---|---|
| Scope | Shared between `workagent pipeline` and standalone `workagent flow run`, with strict single-owner suppression via `WORKAGENT_PIPELINE_ID`. |
| URI syntax | Canonical `omp://session/<id>`, `omp://file/<abs-path>`, `agy://conversation/<id>`, `gmd://chat/<https-url>`; raw `https://gemini.google.com/...` accepted as shorthand and normalized to `gmd://chat/<url>`. |
| Delivery model | Engine: async fire-and-forget detached subprocess (`python -m workagent notify _deliver <id>`, `start_new_session=True`), `120s` timeout, `2` transient retries (`2s`, `6s`), SQLite audit row. CLI: synchronous by default returning exit code + `--json`, optional `--detach`. |
| Watchdog mode & expiry | Both idle-output (`15m` default) and wall-clock (`60m` item, `180m` wave defaults; `0` disables). Automatically skipped (`0`) on interactive `run_mode: terminal` items unless explicitly overridden at item level. Terminate hung process group (`SIGTERM` → `5s` → `SIGKILL`), mark `failed` with `timeout_kind=idle\|wall`, then notify. |
| Default triggers | `done`, `waiting_approval`, and blocking `failed`/`timeout`. Opt-in via `--notify-on` / `notify_on`: `wave_done`, `item_failed`. |
| Recovery budget & circuit breaker | Engine-persisted in SQLite: `max_recovery_attempts = 3` total failed executions per item (1 initial failure + 2 retries); circuit opens after `2` consecutive identical `failure_fingerprint` values or budget exhaustion. `--fresh-retry` resets `recovery_attempts`, `consecutive_same_fingerprint`, and `circuit_open`. |

## 2. Module Architecture

Every new Python module has a single clear responsibility and stays `<= 500` lines:

| Module | Responsibility |
|---|---|
| `src/workagent/orchestrator_uri.py` | `OrchestratorUri` frozen dataclass, `parse_orchestrator_uri()`, `format_orchestrator_uri()`, `resolve_orchestrator_uri_from_run(run_id)`, `resolve_worker_session_uri(item_or_run)`. |
| `src/workagent/notify_adapters.py` | `NotifyAdapter` protocol, `NotifyDeliveryResult` dataclass, `NOTIFY_ADAPTERS` registry (`omp`, `agy`, `gmd`), `register_notify_adapter()`, `get_notify_adapter()`, exact CLI command builders and subprocess runner. |
| `src/workagent/store_notifications.py` | SQLite CRUD for `notifications`, worker rate-limit query helpers, and `pipeline_items` recovery/fingerprint update helpers. Re-exported through `src/workagent/store.py`. |
| `src/workagent/notify_service.py` | Engine notification payload builder (Markdown summary + compact JSON block), `compute_failure_fingerprint()`, worker rate limiter (`WORKAGENT_WORKER_NOTIFY_MAX=5`, `WORKAGENT_WORKER_NOTIFY_COOLDOWN_S=30`), synchronous retry delivery (`deliver_notification`), and detached subprocess async dispatcher (`dispatch_notification_async` spawning `python -m workagent notify _deliver <id>` with `start_new_session=True`, plus injectable `spawner`/`runner` seams for unit tests). |
| `src/workagent/pipeline_watchdog.py` | Duration parser (`15m`, `1h`, `900s`, `0`, int seconds), precedence resolver (item > wave > pipeline > env > default), activity mtime probe (item stdout + child run transcript `.jsonl` + flow log), timeout evaluation, and process-group termination helper (`terminate_process_group`). |
| `src/workagent/cli_notify.py` | Typer leaf command `workagent notify`, registered on `cli.app`, `cli_help_catalog.py`, and `cli_help_subcommands.py`. |

### Existing Files Modified

- `src/workagent/store_sqlite.py` — add `("notifications", "id")` to `CDC_TABLES`, add `_migrate_notifications(conn)` called before `_migrate_change_log(conn)` in `init_db`, add additive `ALTER TABLE` columns to `pipelines` and `pipeline_items`, and update schema readiness checks.
- `src/workagent/store_pipelines.py` — include new notification/watchdog/recovery columns in `_PIPELINE_UPDATE_COLS`, `_ITEM_UPDATE_COLS`, `_pipeline_summary()`, `_item_dict()`, and `create_pipeline()`.
- `src/workagent/store.py` — re-export notification CRUD helpers from `store_notifications.py`.
- `src/workagent/pipeline_spec.py` — parse and normalize optional `notify_orchestrator`, `notify_on`, `idle_timeout`, `step_timeout`, `wave_timeout`, `max_recovery_attempts` at pipeline/wave/item scope.
- `src/workagent/pipeline_preflight.py` — validate `notify_orchestrator` URI syntax/adapter existence and timeout duration strings during pre-flight (exit `2` on invalid URI or duration).
- `src/workagent/pipeline_engine.py` — integrate `pipeline_watchdog` into the coordinator polling loop, update recovery/fingerprint state on failure/timeout, emit `source=engine` notifications on configured triggers, and expose `WORKAGENT_ORCHESTRATOR_URI` in `_item_env` when configured.
- `src/workagent/pipeline_controls.py` — reset `recovery_attempts = 0`, `consecutive_same_fingerprint = 0`, and `circuit_open = 0` inside `retry_pipeline()` when `fresh_retry=True` (covering both CLI and REST API retry paths for a clean slate on a fresh session).
- `src/workagent/cli_pipeline.py` — add `--notify-orchestrator`, `--notify-on`, `--idle-timeout`, `--step-timeout`, `--wave-timeout`, `--max-recovery-attempts` to `pipeline run` (and `--notify-orchestrator` validation in `pipeline validate`), merging CLI flags into `raw_spec` before resolving env/defaults and defaulting `--notify-orchestrator` from `WORKAGENT_ORCHESTRATOR_URI` / `resolve_orchestrator_uri_from_run()`.
- `src/workagent/cli_flow_run.py` — add `--notify-orchestrator`, `--notify-on`, `--step-timeout` to standalone `flow run` (wiring `--step-timeout` directly to `_run_harness(..., timeout_s=...)`; `--idle-timeout` stays strictly in `pipeline_engine.py`); enforce single-owner suppression when `WORKAGENT_PIPELINE_ID` is set.
- `src/workagent/cli_harness.py` — export `WORKAGENT_ORCHESTRATOR_URI` alongside `WORKAGENT_PARENT_RUN_ID` when the orchestrator session URI is known pre-launch (`omp://file/<session_path>`, resumed `omp://session/<resume_session_id>`, resumed `agy://conversation/<cid>`, resumed `gmd://chat/<url>`). (`cli_orchestrate.py` already sets `propagate_parent_run_id: True` and requires no code change.)
- `src/workagent/web_pipelines_routes.py` — accept notification/watchdog fields on `POST /api/pipelines`, expose `GET /api/pipelines/{pipeline_id}/notifications`, and include recovery/timeout fields in pipeline detail responses.
- `src/workagent/cli.py`, `src/workagent/cli_help_catalog.py`, `src/workagent/cli_help_subcommands.py` — register `workagent notify` in `_TOP_HELP_META` (`cli_help_catalog.py`) and document new `pipeline` / `flow run` flags (`cli_help_subcommands.py`) per the CLI Help Contract.
- `src/workagent/web_args.py` & `tests/test_webapp_data.py` — mirror any new `flow run` CLI flags in `VAL_FLAGS["flow run"]` and skip CLI-only `notify` (including hidden `notify _deliver`) in `test_specs_mirror_cli_flags` (keeping parity gate green).
- `web/API_CONTRACT.md`, `web/FEATURE_INVENTORY.md`, `skills/using-workagent/SKILL.md`, `docs/skills/workagent-orchestrate/SKILL.md`, `CHANGELOG.md`.

## 3. Generalized Multi-Harness Orchestrator URI & Adapters

### 3.1 Canonical URI Grammar (`src/workagent/orchestrator_uri.py`)

```python
@dataclass(frozen=True)
class OrchestratorUri:
    raw: str          # original caller input
    scheme: str       # "omp" | "agy" | "gmd" | future registered scheme
    kind: str         # "session" | "file" | "conversation" | "chat"
    target: str       # session ID, absolute path, conversation ID, or HTTPS chat URL
    canonical: str    # normalized canonical URI string
```

| Harness | Accepted Inputs | Canonical Form | Validation Rules |
|---|---|---|---|
| `omp` | `omp://session/<id>` | `omp://session/<id>` | `<id>` non-empty, no whitespace, matches `^[A-Za-z0-9._:-]+$`. |
| `omp` | `omp://file/<abs-path>` | `omp://file/<abs-path>` | Path starts with `/` (accepts `omp://file:///abs/path` normalized to single leading `/`); rejects relative paths or `..` traversal components. |
| `agy` | `agy://conversation/<id>` | `agy://conversation/<id>` | `<id>` non-empty, no whitespace, matches `^[A-Za-z0-9._:-]+$`. |
| `gmd` | `gmd://chat/<https-url>` | `gmd://chat/<https-url>` | Target must be `https://gemini.google.com/...` (or any valid `https://` URL when scheme is explicitly `gmd://chat/`). |
| `gmd` (shorthand) | `https://gemini.google.com/...` | `gmd://chat/https://gemini.google.com/...` | Automatically normalized when host is `gemini.google.com`. |

Any unrecognized scheme, missing target, empty string (when explicitly supplied), or unsupported `kind` for a scheme raises `OrchestratorUriError(ValueError)` and surfaces as exit code `2` (or HTTP `400` on REST API).

### 3.2 Dynamic Fallback & Worker Session URI Resolution

- **`resolve_orchestrator_uri_from_run(run_id: int | None) -> str`:** Looks up the run row in SQLite (`store_sqlite.get_run(db, run_id, include_deleted_worktrees=True)`). Derives canonical URI in priority order:
  1. `harness == "gmd"` (or `metadata.chat_url` starts with `https://`) → `gmd://chat/<chat_url>`.
  2. `harness == "agy"` and `metadata.conversation_id` non-empty → `agy://conversation/<conversation_id>`.
  3. `harness == "omp"` and `metadata.acp_session_id` non-empty → `omp://session/<acp_session_id>`.
  4. `harness == "omp"` and `file_path` is an absolute path → `omp://file/<file_path>`.
  5. Otherwise returns `""`.
- **`resolve_worker_session_uri(item: dict) -> str`:** Uses `item["run_id"]` (or the latest run linked to `item["flow_id"]` via SQLite) and delegates to `resolve_orchestrator_uri_from_run()` so every failure/timeout notification includes the exact worker session URI for the orchestrator to nudge or resume.

### 3.3 Pluggable Harness Adapters (`src/workagent/notify_adapters.py`)

```python
class NotifyAdapter(Protocol):
    scheme: str
    def build_command(
        self,
        uri: OrchestratorUri,
        message: str,
        *,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[list[str], str | None]:
        """Return (argv, stdin_text) to deliver message to uri."""
```

Built-in adapters registered in `NOTIFY_ADAPTERS`:

1. **`OmpNotifyAdapter` (`scheme="omp"`):**
   - `omp://session/<id>` → `([omp_bin, "-p", f"--resume={uri.target}", message], None)`
   - `omp://file/<abs-path>` → `([omp_bin, "-p", f"--resume={uri.target}", message], None)`
   - Uses `shutil.which("omp") or "omp"` so tests and custom PATHs work cleanly.
2. **`AgyNotifyAdapter` (`scheme="agy"`):**
   - `agy://conversation/<id>` → `([binary, "--dangerously-skip-permissions", "--conversation", uri.target, f"-p={message}"], None)`
   - Matches `agy_harness.py:command_argv` so nudged headless orchestrator sessions do not hang on their first tool permission prompt.
   - Resolves `binary` via `backend.get_harness("agy").binary` (respecting `agy-guard` default wrapper in `agy_harness.py`).
3. **`GmdNotifyAdapter` (`scheme="gmd"`):**
   - `gmd://chat/<url>` → `(["gmd", "notify", "--chat-url", uri.target, "--json", ...optional flags...], message)`
   - Maps optional metadata fields onto `gmd notify` flags when present:
     - `status` (`done|failed|blocked` only — mapped from lifecycle event when compatible) → `--status <val>`
     - `task_id` (or `pipeline_id` / `item_id`) → `--task-id <val>`
     - `summary` → `--summary <val>`
     - `url` (PR/issue URL) → `--url <val>`
   - Sends `message` on stdin so shell argument limits never truncate rich payloads.

`run_adapter_once(uri, message, *, metadata=None, timeout_s=120.0, cwd=None, runner=None)` forwards `cwd` to `subprocess.run(..., cwd=cwd)` when provided. `notify_service.py` resolves `cwd` from `metadata.get("cwd")` or the orchestrator parent run's workdir (via `WORKAGENT_PARENT_RUN_ID` / `runs` metadata) when known, falling back to `os.getcwd()`.

`register_notify_adapter(adapter: NotifyAdapter) -> None` allows future harnesses to plug in without modifying `notify_service.py` or `cli_notify.py`.

Delivery retries treat **non-zero exit codes from transient failures** (subprocess timeout, exit code `>= 128` signal, or stderr matching transient network/lock patterns such as `timeout`, `connection`, `temporarily unavailable`, `locked`, `502`, `503`, `429`) as retryable up to `max_retries = 2` with backoff `[2.0, 6.0]` seconds. Permanent errors (`FileNotFoundError` missing binary, invalid URI, usage exit `2`) fail immediately without retrying.

## 4. Database Schema & Migrations

### 4.1 `notifications` Table & CDC

In `src/workagent/store_sqlite.py`:
- Register `("notifications", "id")` in `CDC_TABLES` so the Web UI / SSE subscribers receive live notification updates.
- Add `_migrate_notifications(conn)` and invoke it **before** `_migrate_change_log(conn)` inside `init_db`.

```sql
CREATE TABLE IF NOT EXISTS notifications (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source TEXT NOT NULL DEFAULT 'engine',        -- 'engine' | 'worker' | 'manual'
  event TEXT NOT NULL,                          -- 'done' | 'wave_done' | 'waiting_approval' | 'failed' | 'timeout' | 'item_failed' | 'worker_escalation' | 'manual'
  uri TEXT NOT NULL,                            -- canonical orchestrator URI
  harness TEXT NOT NULL DEFAULT '',             -- 'omp' | 'agy' | 'gmd' | future
  pipeline_id TEXT NOT NULL DEFAULT '',
  wave_index INTEGER,
  item_id TEXT NOT NULL DEFAULT '',
  flow_id INTEGER,
  run_id INTEGER,
  status TEXT NOT NULL DEFAULT 'pending',       -- 'pending' | 'sent' | 'failed' | 'suppressed' | 'rate_limited'
  attempts INTEGER NOT NULL DEFAULT 0,
  exit_code INTEGER,
  error TEXT NOT NULL DEFAULT '',
  payload_json TEXT NOT NULL DEFAULT '{}',
  fingerprint TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  delivered_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_notifications_pipeline ON notifications(pipeline_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_notifications_source_uri ON notifications(source, uri, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_notifications_flow ON notifications(flow_id, created_at DESC);
```

### 4.2 Additive Columns on `pipelines` and `pipeline_items`

In `_migrate_pipelines(conn)` (using `PRAGMA table_info(...)` idempotent guards matching existing `retry_fresh`/`retry_prompt` migrations):

- **`pipelines`:**
  - `notify_orchestrator_uri TEXT NOT NULL DEFAULT ''`
  - `notify_on_json TEXT NOT NULL DEFAULT '["done","waiting_approval","failed","timeout"]'`
  - `step_timeout_s INTEGER NOT NULL DEFAULT 3600` (`0` = disabled)
  - `idle_timeout_s INTEGER NOT NULL DEFAULT 900` (`0` = disabled)
  - `wave_timeout_s INTEGER NOT NULL DEFAULT 10800` (`0` = disabled)
  - `max_recovery_attempts INTEGER NOT NULL DEFAULT 3`
- **`pipeline_items`:**
  - `recovery_attempts INTEGER NOT NULL DEFAULT 0`
  - `max_recovery_attempts INTEGER NOT NULL DEFAULT 3`
  - `last_failure_fingerprint TEXT NOT NULL DEFAULT ''`
  - `consecutive_same_fingerprint INTEGER NOT NULL DEFAULT 0`
  - `circuit_open INTEGER NOT NULL DEFAULT 0`
  - `timeout_kind TEXT NOT NULL DEFAULT ''` (`'' | 'idle' | 'wall' | 'wave_wall'`)

Update `_schema_current(path)` in `src/workagent/store_sqlite.py` (used by `init_db()` fast-path) to verify `"notifications" in tables` plus the 6 new `pipelines` columns and 6 new `pipeline_items` columns (`_CDC_TRIGGER_NAMES` automatically includes `notifications` triggers once registered in `CDC_TABLES`).

## 5. Watchdog Timeouts & Termination (`src/workagent/pipeline_watchdog.py`)

### 5.1 Duration Parsing & Defaults

`parse_duration_seconds(raw: str | int | float | None) -> int`:
- `0`, `"0"`, `"0s"`, `"off"`, `"none"` → `0` (disabled).
- Supports integer/float seconds (`900`, `"900"`) and suffixed strings (`"45s"`, `"15m"`, `"2h"`, `"1h30m"`).
- Negative values or malformed strings raise `ValueError`.

Defaults (override via `WORKAGENT_STEP_TIMEOUT_S`, `WORKAGENT_IDLE_TIMEOUT_S`, `WORKAGENT_WAVE_TIMEOUT_S` env vars):
- `idle_timeout_s`: **`900`** (15 minutes)
- `step_timeout_s`: **`3600`** (60 minutes per item/flow step)
- `wave_timeout_s`: **`10800`** (180 minutes per wave)

Precedence (highest wins):
1. Item-level spec (`items[].idle_timeout`, `items[].step_timeout`)
2. Wave-level spec (`waves[].idle_timeout`, `waves[].step_timeout`, `waves[].wave_timeout`)
3. Pipeline CLI flag (merged into `raw_spec` before resolution, matching `on_failure`/`max_concurrency`)
4. Pipeline spec top-level (`idle_timeout`, `step_timeout`, `wave_timeout`)
5. Environment variable (`WORKAGENT_IDLE_TIMEOUT_S`, `WORKAGENT_STEP_TIMEOUT_S`, `WORKAGENT_WAVE_TIMEOUT_S`)
6. Hardcoded defaults above

To prevent eagerly materialized column defaults on `pipelines` from shadowing env vars, `pipeline_spec.normalize_and_validate_spec()` preserves omitted timeout fields as `None` (not hardcoded ints); `cli_pipeline.py` / `web_pipelines_routes.py` resolve `spec -> env -> default` once at persistence time and persist the effective integer values.

Interactive `terminal` item safeguard: `resolve_timeout_settings()` automatically disables `idle_timeout_s` (`0`) and `step_timeout_s` (`0`) for items with `run_mode == "terminal"` unless explicitly overridden on that item's own spec (`items[].idle_timeout` / `items[].step_timeout`). Wave wall-clock timeout still applies if configured on the wave/pipeline, and `headless`/`acp` items keep full default watchdogs.

### 5.2 Activity Probe (Idle Detection)

To avoid false-positive idle kills while a child harness is actively writing transcripts or logs, `latest_activity_epoch(paths)` inspects the maximum `st_mtime` across:
- Item stdout capture file (`item_stdout_path(pipeline_id, item_id)`).
- Item-scoped files only: `item_stdout_path`, linked child run transcript `runs.file_path` if known, and `start_epoch` as floor. Never use the shared coordinator log (`pipeline_log_path(pipeline_id)`) for item idle detection, because another item's output would mask a hung sibling.
- Standalone `flow run` omits `--idle-timeout` and keeps idle-output detection strictly in `pipeline_engine.py`; it supports `--step-timeout` wired directly to `_run_harness(..., timeout_s=...)`.

### 5.3 Evaluation & Termination Order

On each coordinator poll tick:
1. **Wave wall-clock check:** If `wave_timeout_s > 0` and `(now - wave_started_at) >= wave_timeout_s`, mark the timeout trigger as `timeout_kind="wave_wall"` and terminate all active child process groups in the wave.
2. **Per-item wall-clock check:** If `step_timeout_s > 0` and `(now - item_started_at) >= step_timeout_s`, trigger `timeout_kind="wall"`.
3. **Per-item idle check:** If `idle_timeout_s > 0` and `(now - latest_activity) >= idle_timeout_s`, trigger `timeout_kind="idle"`.
4. **Termination (`terminate_process_group(proc, grace_s=5.0)`):** Send `SIGTERM` to `os.killpg(proc.pid, signal.SIGTERM)`, wait up to `grace_s` for exit, then escalate to `SIGKILL` if still alive. Reap the process so worktree/harness locks are released **before** emitting the orchestrator notification.
5. Persist `status="failed"`, `timeout_kind=<kind>`, `error="watchdog timeout (<kind>): elapsed <X>s > limit <Y>s"`, update failure fingerprint & circuit breaker, then dispatch the `source=engine` notification asynchronously.

## 6. Triggers, Payload Schema, Circuit Breaker & Guardrails

### 6.1 Notification Triggers

Allowed event names (`VALID_NOTIFY_EVENTS`):
- **Default set:** `done`, `waiting_approval`, `failed`, `timeout`
  - `done`: whole pipeline (or standalone flow) reached `done`.
  - `waiting_approval`: wave paused at `approval_gate` awaiting human/orchestrator approval.
  - `failed`: blocking failure stopping continuation (`fail-fast` abort or wave/pipeline stall in `continue-independent`).
  - `timeout`: watchdog terminated a timed-out item or wave.
- **Opt-in only:** `wave_done`, `item_failed` (non-blocking mid-wave item failure when `on_failure=continue-independent`).

Single-owner suppression rule:
- When `cli_flow_run.py` runs with non-empty `WORKAGENT_PIPELINE_ID`, it **never** emits `source=engine` notifications—even if `WORKAGENT_ORCHESTRATOR_URI` is present in its environment. It logs a single debug line to stderr noting suppression.

### 6.2 Structured Notification Payload (`source=engine`)

Each engine notification renders a concise Markdown body ending with a single fenced JSON block so any harness LLM can parse exact IDs reliably:

```markdown
[workagent] pipeline `pipe_a1b2c3d4` — **timeout** (source=engine)
Wave 1 (`impl-wave`), item `impl_366` (flow #42, run #118) timed out (idle: 905s > 900s).
Worker session: `agy://conversation/abc-123`
Failure fingerprint: `idle:impl_366:a1b2c3d4e5f6` (repeat 1/2)
Recovery attempts: 1/3 (remaining budget: 2, circuit_open: false)

```json
{"source":"engine","event":"timeout","pipeline_id":"pipe_a1b2c3d4","wave_index":1,"item_id":"impl_366","flow_id":42,"run_id":118,"worker_session_uri":"agy://conversation/abc-123","timeout_kind":"idle","error":"watchdog timeout (idle): elapsed 905s > limit 900s","failure_fingerprint":"idle:impl_366:a1b2c3d4e5f6","attempt_count":1,"max_recovery_attempts":3,"remaining_nudge_budget":2,"circuit_open":false}
```
```

### 6.3 Failure Fingerprinting & Circuit Breaker

`compute_failure_fingerprint(item_id, error, timeout_kind="") -> str`:
1. Normalizes volatile tokens out of `error`: ISO timestamps, hex IDs/SHAs (`>= 7` chars), PIDs (`pid=1234`), elapsed durations (`905s`), and line/column numbers.
2. Formats `"{timeout_kind or 'error'}:{item_id}:{sha256(normalized)[:12]}"`.

On every failed or timed-out item execution:
- Increment `recovery_attempts` by `1` — `max_recovery_attempts = 3` counts **3 total failed executions** (1 initial failure + 2 retries).
- If `fp == last_failure_fingerprint`: increment `consecutive_same_fingerprint`; else set `consecutive_same_fingerprint = 1` and `last_failure_fingerprint = fp`.
- Set `circuit_open = 1` if `consecutive_same_fingerprint >= 2` **or** `recovery_attempts >= max_recovery_attempts`.
- Compute `remaining_nudge_budget = max(0, max_recovery_attempts - recovery_attempts)`.

When a user or orchestrator runs `workagent pipeline retry <id> --item <item_id> --fresh-retry`:
- Reset `recovery_attempts = 0`, `consecutive_same_fingerprint = 0`, and `circuit_open = 0` to give a clean slate on the fresh session.

### 6.4 Worker Escalation Rate Limiter (`source=worker`)

To prevent a confused worker harness from spamming its orchestrator:
- Default cap: `WORKAGENT_WORKER_NOTIFY_MAX=5` notifications per `(uri, pipeline_id or flow_id or run_id)` scope (falling back to per-`uri` when all three scope IDs are empty).
- Only rows with `status IN ('pending', 'sent')` count toward the cap (so `rate_limited` and `failed` delivery attempts do not consume the worker's escalation budget).
- Default cooldown: `WORKAGENT_WORKER_NOTIFY_COOLDOWN_S=30` seconds between consecutive `source=worker` sends (`status IN ('pending', 'sent')`) to the same `uri`.
- Exceeding cap or cooldown records a `notifications` row with `status='rate_limited'`, prints a clear error to stderr, and exits `2` unless `--force` is passed.
- Engine notifications (`source=engine`) are **never** throttled by the worker rate limiter.

### 6.5 Autonomous Orchestrator Recovery Boundaries

Documented in `docs/skills/workagent-orchestrate/SKILL.md`:

- **Safe unattended actions** (allowed when `circuit_open == false` and `remaining_nudge_budget > 0`):
  - Diagnose failure via `pipeline show`, `flow show`, run logs/transcripts, and `git status`/`git diff`.
  - Nudge a stalled worker session (`workagent notify <worker_session_uri> --message ...`) to commit, push, open a PR, post review comments, or fix PR findings.
  - Retry a timed-out or transiently failed item via `workagent pipeline retry <id> --item <item> --prompt "..."` (or `--fresh-retry` when session context is poisoned), then `workagent pipeline resume <id>`.
- **Mandatory human escalation** (stop retrying and report to the user immediately):
  - `circuit_open == true` or `remaining_nudge_budget == 0`.
  - Missing secrets, tokens, auth expiry, CAPTCHA, or permission denials.
  - Ambiguous/conflicting requirements or spec decisions.
  - Destructive/irreversible operations, production DB/data mutations, or out-of-scope merge conflicts.

## 7. `workagent notify` CLI Contract (`src/workagent/cli_notify.py`)

```
workagent notify [URI] [--uri <uri>] [--message/-m <text>] [--file/-f <path>]
                 [--source engine|worker|manual] [--event <event>]
                 [--pipeline-id <id>] [--wave <int>] [--item-id <id>]
                 [--flow-id <int>] [--run-id <int>]
                 [--status <done|failed|blocked>] [--summary <text>] [--url <url>]
                 [--timeout <duration>] [--detach] [--force] [--dry-run] [--json]
```

Resolution rules:
1. **URI precedence:** positional `URI` → `--uri` → `WORKAGENT_ORCHESTRATOR_URI` → `resolve_orchestrator_uri_from_run(WORKAGENT_PARENT_RUN_ID)`. Missing URI exits `2`.
2. **Message precedence:** `--message/-m` → `--file/-f` → non-TTY `stdin`. Empty message exits `2`.
3. **Source default:** `worker` if any of `WORKAGENT_PIPELINE_ID`, `WORKAGENT_PARENT_RUN_ID`, or `WORKAGENT_RUN_ID` is set; otherwise `manual`.
4. **Execution mode:** synchronous by default (returns exit `0` on delivery, `1` on delivery failure, `2` on validation/rate-limit error). With `--detach`, spawns a detached background worker subprocess (`python -m workagent notify _deliver <notification_id>`, `start_new_session=True`, `stdin/stdout/stderr=DEVNULL`) and immediately prints `{"notification_id": ..., "status": "pending", "uri": ...}` with exit `0`. Engine async auto-notify (`dispatch_notification_async`) persists the `pending` row (storing rendered message/metadata in `payload_json`) and spawns this exact same detached `_deliver` worker so delivery survives coordinator and flow process exit.
5. **Dry-run:** `--dry-run` validates URI, adapter command, and rate limit without executing the harness CLI or mutating state; with `--json`, emits `{"ok": true, "dry_run": true, "uri": ..., "harness": ..., "argv": ..., "stdin_chars": ...}`.

## 8. `workagent orchestrate` Auto-Wiring

In `src/workagent/cli_harness.py` (when `result.get("propagate_parent_run_id")` is truthy, right alongside `WORKAGENT_PARENT_RUN_ID`):
- Derive `orch_uri` using `resolve_orchestrator_uri_from_run(run_id)` or pre-launch known session path (`omp://file/<session_path>` for `omp`, `agy://conversation/<resume_cid>` for resumed `agy`, `gmd://chat/<resume_url>` for resumed `gmd`).
- When non-empty, set `os.environ["WORKAGENT_ORCHESTRATOR_URI"] = orch_uri` for the child process lifetime and restore previous value in `finally`.
- For brand-new `agy`/`gmd` sessions whose conversation ID / chat URL is minted **after** spawn, `WORKAGENT_PARENT_RUN_ID` is already exported; `cli_pipeline.py`, `cli_flow_run.py`, and `cli_notify.py` dynamically call `resolve_orchestrator_uri_from_run(parent_run_id)` to pick up the minted URI from `runs.metadata` with zero manual flags.

## 9. REST API & Testing Strategy

### 9.1 REST API (`src/workagent/web_pipelines_routes.py`)

- `POST /api/pipelines`: accepts optional top-level overrides `notify_orchestrator`, `notify_on`, `idle_timeout`, `step_timeout`, `wave_timeout`, `max_recovery_attempts`; invalid URI or duration returns HTTP `400` (`preflight_failed`).
- `GET /api/pipelines/{pipeline_id}/notifications?limit=50`: returns `{"notifications": [...]}` ordered newest-first (`404` if pipeline does not exist).
- Pipeline detail responses include `notify_orchestrator_uri`, `notify_on`, `idle_timeout_s`, `step_timeout_s`, `wave_timeout_s`, `max_recovery_attempts`, and per-item `recovery_attempts`, `max_recovery_attempts`, `last_failure_fingerprint`, `consecutive_same_fingerprint`, `circuit_open`, `timeout_kind`.

### 9.2 Testing Strategy

All tests run isolated via `tests/conftest.py` (redirecting `WORKAGENT_CONFIG_DIR` and mocking external CLIs):
- `tests/test_orchestrator_uri.py` — parsing, shorthand normalization, traversal/malformed rejection, dynamic `WORKAGENT_PARENT_RUN_ID` DB fallback, worker session URI resolution.
- `tests/test_notify_adapters.py` — exact argv/stdin construction for `omp`, `agy`, `gmd`, custom adapter registration, transient vs. permanent failure classification.
- `tests/test_store_notifications.py` — schema migration idempotency, CDC trigger presence, CRUD, rate-limit window counting, additive `pipelines`/`pipeline_items` columns.
- `tests/test_notify_service.py` — payload Markdown + JSON structure, failure fingerprint normalization, worker rate-limit & cooldown enforcement, retry/backoff loop, async dispatcher non-blocking behavior.
- `tests/test_cli_notify.py` — CLI URI/message precedence, `--file`/stdin, `--dry-run --json`, `--detach`, exit codes (`0`/`1`/`2`), CLI help contract (`tests/test_cli_help.py`).
- `tests/test_pipeline_watchdog.py` — duration parser, precedence order, idle mtime probe isolation (sibling activity does not mask hung item), wall-clock expiry, `SIGTERM` → `SIGKILL` escalation.
- `tests/test_pipeline_notify_watchdog.py` — end-to-end coordinator integration: watchdog timeout kills hung child & notifies, blocking failure vs. opt-in `item_failed`, `waiting_approval`, `done`, circuit breaker trip after 2 identical fingerprints, REST `GET /api/pipelines/{id}/notifications`.
- `tests/test_flow_notify_and_orchestrate_uri.py` — standalone `flow run` notifies on completion/failure, child flow with `WORKAGENT_PIPELINE_ID` suppresses auto-notify, `cli_harness` exports and restores `WORKAGENT_ORCHESTRATOR_URI`.
