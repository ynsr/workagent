# Adopt `gemdelegate` Orchestration Improvements & Gemini Web UX Polish — Design Spec

**Issue:** `ynsr/workagent#269`  
**Upstream Dependency:** `ynsr/gemdelegate#5`  
**Base Implementation:** `ynsr/workagent#267`  
**Date:** 2026-12-12  
**Status:** Draft (pending user review before implementation plan)

---

## 1. Goal & Scope

Adopt the upstream `gemdelegate` (`gmd`) CLI ergonomics and orchestration hooks from `ynsr/gemdelegate#5` in `workagent`, raise the default Gemini Web task timeout to 20 minutes, and polish the `RunDetail` web UI to surface Gemini Web chat links and structured MCP completion summaries.

### Deliverables (5 Enhancements)
1. **Mid-flight MCP task cancellation:** Track `task_id` from both `start` and `task` NDJSON events in `GmdHarness.launch()` and cancel active tasks on timeout, interrupt, or `SIGTERM` (complementing `gemdelegate`'s own `SIGTERM` cleanup).
2. **Clean `--chat-url` continuations:** Pass `--continue` alongside `--chat-url <url>` in `GmdHarness.session_file_flag()` and `GmdHarness.resume_argv()` so follow-up turns do not re-prefix `@Gembridge`.
3. **20-minute default timeout & `--strict-outcome` adoption:** Raise `DEFAULT_GMD_TIMEOUT_S` from `900` to `1200` (relying on `gemdelegate`'s automatic TTL alignment), pass `--strict-outcome` on headless runs, and classify exit codes `9` (`TASK_BLOCKED`) and `10` (`TASK_FAILED`) while preserving exit-`0` + `outcome` fallback for older `gmd` versions.
4. **Dynamic model discovery:** Query `gmd models --json` in `GmdHarness.discover_options()`, with graceful fallback to `gmd profile list --json` when running against an older `gmd` binary that lacks `models`.
5. **RunDetail Gemini Web UX polish:** Expose `chat_url` and structured `gmd_result` metadata (`outcome`, `status`, `summary`, `changed_files`, `commands_run`, `task_id`) on `GET /api/runs/{run_id}` and render an **"Open in Gemini Web"** link + compact **Gemini Web Summary** card in `web/src/pages/RunDetail.tsx`.

### Backward Compatibility Guarantee
Every change in `workagent` must degrade gracefully if the user has not yet upgraded `gmd` (or is viewing pre-#269 persisted runs):
- `gmd models --json` failing with exit `2` (unknown command) falls back to the existing `gmd profile list --json` parser.
- `classify_headless_result()` handles both exit `9`/`10` (strict outcome) and exit `0` with `done.outcome` (`"blocked"` / `"failed"`).
- `RunDetail` renders the Gemini Web link / summary card only when `chat_url` or `gmd_result` is present.

---

## 2. Detailed Design

### 2.1 Mid-Flight MCP Task Cancellation (`src/workagent/gmd_harness.py`)

**Current state:**
- `GmdHarness.launch()` already reads `ev.get("task_id")` from `type == "start"` events and calls `_cancel_task_best_effort(binary, task_id, merged)` on `TimeoutExpired` and `KeyboardInterrupt`.
- It does not update `task_id` on `type == "task"` events (emitted on `gemdelegate` acceptance retries).
- When `workagent` cancels a run via `POST /api/runs/{id}/cancel`, the parent sends `SIGTERM` to the run's process group. `gmd` itself now cancels its active task on `SIGTERM`, and `GmdHarness.launch()` should also catch `SIGTERM` (when running in the main thread) to ensure `_kill_process_group(proc)` + `_cancel_task_best_effort(binary, task_id, merged)` run as defense-in-depth before exiting `143`.

**Design:**
1. In `GmdHarness.launch()` event loop (`src/workagent/gmd_harness.py`):
   - Handle `ev_type == "task"` alongside `ev_type == "start"`:
     ```python
     elif ev_type == "task":
         tid = ev.get("task_id")
         if isinstance(tid, str) and tid.strip():
             task_id = tid.strip()
     ```
2. Install a scoped `SIGTERM` handler inside `GmdHarness.launch()` (only when `threading.current_thread() is threading.main_thread()` and `hasattr(signal, "SIGTERM")`, restored in `finally:`):
   - Raises an internal `_SigTerm(BaseException)` caught alongside `KeyboardInterrupt`.
   - In the `except _SigTerm:` block: `_kill_process_group(proc)`, `_cancel_task_best_effort(binary, task_id, merged)`, and `raise SystemExit(143)`.

---

### 2.2 Clean `--chat-url` Continuations (`src/workagent/gmd_harness.py`)

**Current state:**
- `session_file_flag(path, metadata)` returns `["--chat-url", chat_url]`.
- `resume_argv(session_file, metadata, model, effort)` returns `[binary, "ask", "--chat-url", chat_url, *model_args]`.

**Design:**
1. Update `GmdHarness.session_file_flag()`:
   ```python
   def session_file_flag(self, path: str, metadata: dict | None = None) -> list[str]:
       chat_url = resolve_chat_url(path, metadata)
       return ["--chat-url", chat_url, "--continue"] if chat_url else []
   ```
2. Update `GmdHarness.resume_argv()`:
   ```python
   if chat_url:
       return [binary, "ask", "--chat-url", chat_url, "--continue", *model_args]
   return [binary, "ask", "--continue", *model_args]
   ```
3. Ensure `command_argv()` does not duplicate `--continue` if callers already pass it in `extra_args`.

---

### 2.3 20-Minute Default Timeout & `--strict-outcome` Adoption

**Current state:**
- `DEFAULT_GMD_TIMEOUT_S = 900` in `src/workagent/gmd_helpers.py`.
- `command_argv()` passes `--stream --json` in headless mode (`no_tty=True`), without `--strict-outcome`.
- `classify_headless_result()` only checks `outcome` on `exit_code == 0` and treats exit `9`/`10` as transient retryable errors.

**Design:**
1. Raise `DEFAULT_GMD_TIMEOUT_S = 1200` (20 minutes) in `src/workagent/gmd_helpers.py`.
   - `gmd` automatically clamps effective task TTL to `max(1200, ceil(timeout_s) + 60)` = `1260`s, so `workagent` does not need to pass `--task-ttl` unless a user explicitly supplies it via `extra_args`.
2. In `GmdHarness.command_argv()` (`src/workagent/gmd_harness.py`):
   - When `no_tty=True` and `--strict-outcome` is not already in `extras`, append `"--strict-outcome"`.
3. In `GmdHarness.classify_headless_result()`:
   - Handle exit `9` (`TASK_BLOCKED`) before `_NON_RETRYABLE_EXITS`:
     ```python
     if exit_code == 9:
         summary = _format_done_text(last_done) if last_done else _err_reason("gmd reported outcome=blocked")
         return {
             "verdict": "WAITING_USER_RESPONSE",
             "retryable": False,
             "reason": "gmd exited 9 (outcome=blocked)",
             "summary": summary,
         }
     ```
   - Handle exit `10` (`TASK_FAILED`):
     ```python
     if exit_code == 10:
         summary = _format_done_text(last_done) if last_done else _err_reason("gmd reported outcome=failed")
         return {
             "verdict": "INCOMPLETE_OR_FAILED_JOB",
             "retryable": False,
             "reason": "gmd exited 10 (outcome=failed)",
             "summary": summary,
         }
     ```
   - Keep the existing `exit_code == 0` check for `outcome == "blocked"` / `"failed"` intact as backward-compatible fallback.

---

### 2.4 Dynamic Model Discovery (`GmdHarness.discover_options`)

**Current state:**
- `GmdHarness.discover_options()` invokes `gmd profile list --json`, parses `default_model` across profiles, and appends `CURATED_GMD_MODELS = ("Hydrogen", "Neon")`.

**Design:**
1. In `GmdHarness.discover_options()` (`src/workagent/gmd_harness.py`):
   - Build command `[binary, "models", "--json"]`; if `_gmd_profile()` is non-empty, append `["--profile", target_profile]`.
   - Run with `timeout=probe_timeout` and `env=_env.merged_env(env_file)`.
   - If `proc.returncode == 0`:
     - Parse JSON payload: extract `models` list (`[{"id": ..., "name": ...}]`) and `default_model` (prefer `payload["default_model"]` or first `models` entry with `default: true`, falling back to `models[0]["id"]`).
     - Return `HarnessOptions(models=models, efforts=[], current_model=current_model, current_effort="", model_efforts={m["id"]: [] for m in models})`.
   - If `proc.returncode == 2` (older `gmd` without `models` subcommand):
     - Fall back to `_discover_options_from_profiles(binary, env, probe_timeout)` (the existing `gmd profile list --json` logic, also honoring the new `"default": true` boolean field when `WORKAGENT_GMD_PROFILE` is unset!).
   - Any other non-zero exit code or timeout raises `HarnessError` as before (which the web API handles via `fallback_options()`).

---

### 2.5 RunDetail Gemini Web UX Polish (Backend API + Frontend)

#### Backend (`src/workagent/gmd_helpers.py`, `src/workagent/web_runs.py`, `src/workagent/web_runs_routes.py`)

1. Add helper `extract_gmd_run_details(session_file: str | None, metadata: dict | None = None) -> tuple[str, dict | None]` in `src/workagent/gmd_helpers.py`:
   - Resolves `chat_url = resolve_chat_url(session_file, metadata)` (only valid `http://` or `https://` URLs; empty string otherwise).
   - Reads the last `done` event from `session_file` via `read_last_gmd_events(session_file)`.
   - If `last_done` exists, builds a clean, bounded `gmd_result` dict:
     ```python
     {
         "outcome": str(last_done.get("outcome") or ""),
         "status": str(last_done.get("status") or ""),
         "summary": str(last_done.get("summary") or last_done.get("response") or ""),
         "changed_files": [str(x) for x in (last_done.get("changed_files") or []) if str(x).strip()],
         "commands_run": [str(x) for x in (last_done.get("commands_run") or []) if str(x).strip()],
         "task_id": str(last_done.get("task_id") or ""),
     }
     ```
   - Returns `(chat_url, gmd_result)`.
2. Enrich `GET /api/runs/{run_id}` in `src/workagent/web_runs_routes.py` (only on the detail endpoint, not the list endpoint, to keep `GET /api/runs` fast and lightweight):
   - When `out.get("harness_name") == "gmd"`:
     - Look up `metadata` from the persisted DB row (or `_sq.run_by_id(db, db_id)` for live runs with `db_id`).
     - Call `chat_url, gmd_result = extract_gmd_run_details(out.get("session_file"), metadata)`.
     - Set `out["chat_url"] = chat_url or None` and `out["gmd_result"] = gmd_result`.
   - For non-`gmd` runs, omit or leave `chat_url` / `gmd_result` unset (backwards-compatible optional fields).

#### Frontend (`web/src/lib/api.ts`, `web/src/components/GmdSummaryCard.tsx`, `web/src/pages/RunDetail.tsx`)

1. Extend `RunDetail` interface in `web/src/lib/api.ts`:
   ```ts
   export interface GmdResult {
     outcome: string
     status: string
     summary: string
     changed_files: string[]
     commands_run: string[]
     task_id: string
   }

   export interface RunDetail extends Run {
     lines: RunLine[]
     spawned_runs?: SpawnedRunSummary[]
     chat_url?: string | null
     gmd_result?: GmdResult | null
   }
   ```
2. Create focused component `web/src/components/GmdSummaryCard.tsx`:
   - Props: `{ result: GmdResult; chatUrl?: string | null }`.
   - Renders a compact `Card` with:
     - Header: title `"Gemini Web Result"`, outcome `Badge` (`completed` -> green/secondary, `blocked` -> amber/outline, `failed` -> destructive, plus `status` badge if `status !== "ok"` such as `completed_unreported`), and optional `task_id` mono tag.
     - Body:
       - Summary text (preserving line breaks cleanly, omitted if empty).
       - `Changed files` section (only if `changed_files.length > 0`): compact mono list/badges.
       - `Commands run` section (only if `commands_run.length > 0`): compact mono code list.
3. Update `web/src/pages/RunDetail.tsx`:
   - In `PageHeader` `actions` (when `run.chat_url` starts with `https://` or `http://`):
     - Render an outline `sm` `Button` (`asChild`) wrapping `<a href={run.chat_url} target="_blank" rel="noopener noreferrer">` with `ExternalLink` icon and label `"Open in Gemini Web"`.
   - Above the log viewer (when `run.gmd_result` is present):
     - Render `<GmdSummaryCard result={run.gmd_result} chatUrl={run.chat_url} />`.
   - When SSE transitions a live `gmd` run to a terminal state, invalidate `queryKeys.run(runId)` (in addition to `queryKeys.runs`) so `chat_url` and `gmd_result` populate immediately without a manual page refresh.

---

## 3. Docs & Changelog Updates

- Update `docs/API_CONTRACT.md` (document optional `chat_url` and `gmd_result` on `GET /api/runs/{run_id}`).
- Update `docs/FEATURE_INVENTORY.md` (mention dynamic `gmd models` discovery, `--strict-outcome`, `--chat-url --continue`, and `RunDetail` Gemini Web summary card).
- Update `CHANGELOG.md` (append-only, one line <=150 chars ending with `[269]`).

---

## 4. Verification & Testing Strategy

### Backend (`tests/test_gmd_harness.py` & `tests/test_web_runs_gmd.py`)
1. `task` NDJSON event updates tracked `task_id` and is passed to `gmd task cancel` on timeout / interrupt / `SIGTERM`.
2. `session_file_flag()` and `resume_argv()` include `--continue` alongside `--chat-url <url>`.
3. `DEFAULT_GMD_TIMEOUT_S == 1200`; `command_argv(no_tty=True)` includes `--strict-outcome` and `--timeout 1200`.
4. `classify_headless_result()` maps exit `9` -> `WAITING_USER_RESPONSE` (`retryable=False`) and exit `10` -> `INCOMPLETE_OR_FAILED_JOB` (`retryable=False`), while retaining exit `0` + `outcome` fallback.
5. `discover_options()` parses `gmd models --json`, forwards `--profile` when `WORKAGENT_GMD_PROFILE` is set, and falls back to `gmd profile list --json` (honoring `"default": true`) when `gmd models` exits `2`.
6. `GET /api/runs/{run_id}` returns `chat_url` and `gmd_result` for persisted and finished live `gmd` runs, and omits them for non-`gmd` runs or invalid (non-http) URLs.

### Frontend (`web/src/pages/RunDetail.test.tsx` & `web/src/components/GmdSummaryCard.test.tsx`)
1. Renders `"Open in Gemini Web"` anchor with `href={chat_url}`, `target="_blank"`, `rel="noopener noreferrer"` when `run.chat_url` is a valid `https://` URL; omits it when missing or non-http(s).
2. Renders `GmdSummaryCard` with outcome badge (`completed` / `blocked` / `failed`), summary, `changed_files`, and `commands_run`; hides empty lists cleanly.
3. Full test suites: `pytest` (backend) and `npm test` / `npm run build` (frontend).
