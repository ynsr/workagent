# Resume Existing Gemini Web Sessions, Watch-First Recovery & 2h Streaming Watcher

**Issue:** https://github.com/ynsr/workagent/issues/334
**Repositories:** `workagent` (`334--fix-workagent-to-resume-existing-gemini-web-sessio`), `gemdelegate` (`334--fix-workagent-to-resume-existing-gemini-web-sessio`)
**Date:** 2026-12-20

## Problem Statement

When `workagent` runs a headless step using the `gmd` (Gemini Web) harness and the first `gmd ask` invocation fails mid-run (for example, `INTERNAL_ERROR: Locator.count: Target page, context or browser has been closed`), `workagent`'s retry loop launches a brand-new Gemini Web session instead of resuming the existing one. Additionally:

1. `gmd ask --stream --json` only emits `chat_url` inside the terminal `{"type": "done"}` event, never during execution. When `gmd` exits abnormally before `done`, `workagent` never learns the `chat_url`, so `GmdHarness.session_file_flag()` returns `[]` and the retry omits `--chat-url` and `--continue`.
2. `PlaywrightBackend.ask()` in `gemdelegate` does not recover in-process when the browser tab/page closes mid-watch, and when invoked with `--chat-url <url> --continue`, it immediately types and submits the prompt into the composer without checking whether Gemini Web is already streaming a response.
3. `gemdelegate` defaults `limits.timeout_s` and `mcp.task_ttl_s` to `900s` (15 minutes), and `workagent` explicitly passes `--timeout 900` and enforces a `900 + 60s` subprocess watchdog.
4. In `gemdelegate`'s default polling loop, active streaming (`stop_button` / `tool_activity_indicator`) does not touch the MCP task TTL, finishing a turn with empty response text (e.g., tool-only turn) never triggers the `gmd__report_task_done` nudge, and timeout reload recovery does not resume watching if the reloaded page is still busy.

## Goals & Non-Goals

### Goals
- **Zero duplicate Gemini Web sessions on retry:** Stream `chat_url` immediately from `gemdelegate` and persist it immediately in `workagent` so every retry targets the existing conversation via `--chat-url <url> --continue`.
- **Watch-first session recovery (both in-process and external retry):** Reopen the existing `chat_url` in a fresh tab, detect if Gemini Web is still streaming, and watch for completion without sending a duplicate/nagging prompt; only send the nudge/continue prompt if streaming has ended without a `gmd__report_task_done` report.
- **Original `task_id` continuity:** When watching an already-running session after an external retry, poll the original `task_id` so the in-flight Gemini Web agent's eventual `gmd__report_task_done(task_id="<old>")` call is recognized.
- **2-hour default timeout across both repos:** Raise `gemdelegate` defaults to `7200s` (2h), drop `--timeout 900` from `workagent`'s default `gmd ask` command, and align `workagent`'s default subprocess watchdog to `7200s` (+60s buffer).
- **Consistent default streaming watcher:** Track active streaming (`stop_button`, `tool_activity_indicator`, `approval_card`, growing text, and DOM activity fingerprints) by default, keep task TTL alive while streaming, and nudge whenever streaming finishes without `gmd__report_task_done` (even if no text was emitted).

### Non-Goals
- Changing `limits.max_task_duration_s` default (remains `0` / disabled unless configured by the user).
- Altering behavior for normal user follow-up prompts (`gmd ask --chat-url <url> --continue "new follow-up"`) sent to an idle, already-completed session without `--resume-task-id`.
- Adding new third-party dependencies to either repository.

---

## Architecture & Design

### 1. Early `chat_url` Stream Protocol (`gemdelegate` + `workagent`)

#### `gemdelegate`
- **`output.py`**: Add `emit_stream_session(chat_url: str, *, fmt: str, stdout: TextIO | None = None) -> None` emitting:
  ```json
  {"type": "session", "chat_url": "https://gemini.google.com/app/<id>", "observed_at": "...Z"}
  ```
  when `fmt == "jsonl"`.
- **`runner.py` & `cli.py`**:
  - Add `on_session: Callable[[str], None] | None = None` parameter to `execute_ask()` and `_TurnContext`.
  - Inside `_TurnContext` / `_run_turn`'s `_on_chat_url(url)` callback, after validating `is_continuable_chat_url(url)` and saving the session to disk, invoke `ctx.on_session(url)` (deduplicated per turn so the same URL is not emitted repeatedly).
  - In `cli.py`'s `ask_cmd`, wire `_on_session` to `emit_stream_session(url, fmt=fmt)` when `stream` is enabled.

#### `workagent`
- **`gmd_harness.py`**:
  - In `GmdHarness.launch()` stdout NDJSON loop, handle `ev_type == "session"`: extract `chat_url`, call `on_conversation_id(chat_url)` immediately, and print `[gmd] chat_url=<url>` to stderr (once per unique URL).
  - Keep existing `ev_type == "done"` handling as a fallback.
- **`gmd_helpers.py`**:
  - Update `resolve_chat_url()` so transcript scanning recognizes both `data.get("type") in ("done", "session")` when reading `data.get("chat_url")`.
  - Add helper `resolve_unfinished_task_id(path: str | None) -> str`: scans the `.jsonl` transcript and returns the latest `task_id` from `start`/`task` events **only if** no subsequent `done` event exists for that `task_id` (or after the last `start`/`task` event). If a `done` event was already recorded (normal completion, `WAITING_USER_RESPONSE`, dirty-gate follow-up, or manual user follow-up), returns `""`.
- **`gmd_harness.py` (`session_file_flag`)**:
  - When `chat_url` is resolved, return `["--chat-url", chat_url, "--continue"]`, and if `resolve_unfinished_task_id(path)` is non-empty, also append `["--resume-task-id", task_id]`.
  - When `chat_url` is already present in `extra_args` or `--resume-task-id` is already present, avoid duplicating flags.

### 2. Watch-First Recovery & `task_id` Continuity (`gemdelegate`)

#### A. CLI & Runner (`cli.py`, `runner.py`, `task_queue.py`)
- Add `--resume-task-id TEXT` option to `gmd ask` (hidden/advanced or standard option, documented in `cli_catalog.py` & `cli_help.py`).
- In `execute_ask()` / `_run_turn()`:
  - Validate that `--resume-task-id` (if passed) is a valid task ID and check `get_task(resume_task_id)`.
  - If the referenced `TaskRecord` exists:
    - If `record.status == "reported"` and `record.report is not None`: **short-circuit immediately** and return `AskResult` with the existing report (no browser open needed!).
    - If `record.status in ("pending", "failed")` (e.g. a previous run crashed or timed out before reporting): **re-open/re-activate** the task record (resetting `status = "pending"`, extending `expires_at` by `task_ttl_s`, clearing `fail_reason`) via a new atomic helper `reopen_task(task_id, ttl_s=...)` in `task_queue.py`, and watch that *same* `task_id` instead of enqueuing a brand-new one!
    - If the record does not exist (or was cancelled), fall back to enqueuing a new task normally.
  - Pass `watch_existing: bool = (resume_task_id is not None and is_continuation)` (and also allow watch-first whenever `is_continuation and chat_url is not None` detects active streaming — see below) into `backend.ask()`.

#### B. Watch-First Probe on Existing Session (`backend.py`)
When `PlaywrightBackend.ask()` opens an existing `chat_url` (`is_continuation=True` and `chat_url is not None`):
1. Complete page load, identity check, dialog dismissal, and composer visibility check.
2. **Probe live streaming state BEFORE touching the composer**:
   - Check `generating` (`stop_button`), `tool_active` (`tool_activity_indicator`), and `card_visible` (`approval_card`), plus sample the current last response container once across a short probe window (e.g., 2 polls ~500ms apart) to catch active text growth even if `stop_button` flickers.
3. **Branch on probe result**:
   - **Case 1: Session is actively streaming (`busy` or growing text)**:
     - Do **NOT** type or submit `prompt` (no duplicate/nagging prompt).
     - Set `before_count` to `max(0, existing_count - 1)` (so the currently streaming response container is read and streamed to `on_delta`), set `saw_busy = True`, and enter the main watch loop directly!
     - If streaming later finishes without `gmd__report_task_done`, the standard nudge logic in the watch loop sends `nudge_prompt` (which already carries the active `task_id`).
   - **Case 2: Session is NOT streaming AND `watch_existing=True` (resuming an interrupted unfinished task)**:
     - Check `on_poll()` first (in case `gmd__report_task_done` landed while navigating). If reported, return immediately.
     - Otherwise, Gemini Web finished without calling `gmd__report_task_done`. Instead of sending a generic error continuation prompt, send `nudge_prompt` (if nudging is enabled, or `prompt` if `--no-nudge`), mark `nudged = True` (if `nudge_prompt` was sent), and enter the watch loop!
   - **Case 3: Session is NOT streaming AND `watch_existing=False` (normal `--continue "follow-up"` on an idle chat)**:
     - Existing behavior preserved: snapshot `before_count` and submit `prompt` normally.

#### C. In-Process Tab/Page-Loss Recovery (`backend.py`)
- Add `_is_target_closed_error(exc: BaseException) -> bool` matching Playwright `TargetClosedError` / `"Target page, context or browser has been closed"` / `"Browser has been closed"`.
- Inside `PlaywrightBackend.ask()`'s polling loop (and post-submit phase), wrap DOM interactions in a recovery handler when `locked_chat_url` is known:
  - Allow up to `max_tab_recoveries = 2` in-process recoveries per turn.
  - On target/page/browser closed:
    1. Check `on_poll()` first — if `gmd__report_task_done` already arrived, return immediately.
    2. Re-acquire a fresh page (reconnecting CDP / calling `ensure_cdp_browser` if the browser itself closed).
    3. Navigate to `locked_chat_url`, wait for hydration/composer, and run the **exact same Watch-First Probe** (if still streaming, continue watching the same `task_id` without sending a prompt; if idle without `report_task_done`, trigger the nudge if not yet nudged).
  - If recovery fails or exceeds `max_tab_recoveries`, raise a structured `GemdelegateError("TRANSIENT_UI_ERROR", ...)` (instead of an unhandled `INTERNAL_ERROR`), so `runner.py` / `workagent` can still retry cleanly with the already-emitted `chat_url` and `task_id`.

### 3. Default Streaming Watcher Improvements (`gemdelegate`)

In `PlaywrightBackend.ask()`'s default polling loop (`backend.py:1155-1333`):
1. **Busy liveness & task TTL**:
   - Track `saw_busy: bool = False`. Whenever `busy` (`generating or tool_active or card_visible`) is `True`, set `saw_busy = True` and call `on_dom_activity()` (throttled to 30s in `runner.py`) so the on-disk MCP task TTL never expires during long thinking or tool-execution phases.
   - Keep `deadline` sliding on real progress (growing text, changing `act_fp`, approval card interaction, MCP `report_task_progress`), while the 2-hour `timeout_s` ensures a silently streaming/thinking turn has a full 2 hours before timing out (and prevents infinite hangs on a frozen UI spinner).
2. **End-of-stream nudge even on empty text**:
   - In MCP mode (`on_poll is not None`), if `saw_busy` is `True` and `busy` becomes `False` with `emitted == ""` (e.g., Gemini finished a tool-only turn or stopped without writing text to `response_container`), allow `ReplyStability` (via a sentinel or `allow_empty=saw_busy`) to settle after the quiet window (~4s) and fire the `on_poll()` check + `nudge_prompt` instead of idling until timeout.
3. **Reload recovery when `still_busy`**:
   - When `_reload_and_recover` runs (on transient UI error or post-timeout check) and `still_busy` is `True` and `not hard_exceeded`: if triggered by a transient UI error or tab recovery, resume watching instead of aborting.

### 4. 2-Hour Default Timeout & Dropping `--timeout 900` (`gemdelegate` + `workagent`)

#### `gemdelegate`
- **`config.py`**:
  - `LimitsConfig.timeout_s: int = 7200` (was `900`).
  - `McpConfig.task_ttl_s: int = 7200` (was `900`).
- **`task_queue.py`**:
  - `TaskRecord.ttl_s: int = 7200` and `enqueue_task(..., ttl_s: int = 7200)` (was `900`).
- **`docs/timeouts.md`** & **`AGENTS.md`**:
  - Update documented defaults from `900s` (15m) to `7200s` (2h) and document the new in-process tab recovery & watch-first behavior.

#### `workagent`
- **`gmd_helpers.py`**:
  - `DEFAULT_GMD_TIMEOUT_S = 7200` (was `900`).
  - Add `explicit_gmd_timeout_s() -> int | None`: returns parsed positive `int` from `WORKAGENT_GMD_TIMEOUT_S` if explicitly set, else `None`.
  - Keep `gmd_timeout_s() -> int` returning `explicit_gmd_timeout_s() or DEFAULT_GMD_TIMEOUT_S` (for the subprocess watchdog in `launch()`).
- **`gmd_harness.py`**:
  - In `command_argv()`: **do NOT append `--timeout 900` (or any `--timeout`) by default**. Only append `["--timeout", str(explicit)]` when `explicit_gmd_timeout_s()` is explicitly set by the user and `--timeout` is not already in `extras`.
  - In `launch()`: `eff_timeout = timeout_s if timeout_s is not None else (_gmd_timeout_s() + 60)` now defaults to `7260s` (2h + 60s buffer), matching `gemdelegate`'s 2h default.

---

## Testing Strategy

### `gemdelegate` (unit tests, offline/mocked, `make check` ≥75% coverage)
- `test_stream_session_event`: `gmd ask --stream --json` emits `{"type": "session", "chat_url": "..."}` as soon as `on_chat_url` fires, even if the run subsequently fails with an error before `done`.
- `test_watch_first_streaming_skips_prompt`: Opening `--chat-url <url> --continue --resume-task-id <id>` when `stop_button` or `tool_activity_indicator` is visible does **not** type/submit a prompt, watches the original `task_id`, and returns when `report_task_done` arrives.
- `test_watch_first_idle_sends_nudge`: Opening `--chat-url <url> --continue --resume-task-id <id>` when the session is already idle without `report_task_done` sends `nudge_prompt` (not the raw retry prompt).
- `test_resume_task_id_already_reported`: Short-circuits immediately if the referenced `task_id` already has a `TaskReport`.
- `test_in_process_target_closed_recovery`: Simulated `TargetClosedError` during polling reopens `locked_chat_url` in a fresh tab, continues watching if still streaming, or nudges if idle; respects `max_tab_recoveries` cap and raises `TRANSIENT_UI_ERROR` on exhaustion.
- `test_default_watcher_busy_touches_ttl_and_nudges_empty`: Active `busy` touches task TTL; transitioning `busy -> idle` with empty text triggers nudge after stability window.
- `test_default_timeouts_7200`: Verify `LimitsConfig().timeout_s == 7200`, `McpConfig().task_ttl_s == 7200`, `enqueue_task().ttl_s == 7200`.

### `workagent` (unit tests, `uv run pytest -q`)
- `test_gmd_command_argv_omits_default_timeout`: `GmdHarness.command_argv()` does not include `--timeout` by default, but forwards `--timeout <N>` when `WORKAGENT_GMD_TIMEOUT_S` is set or `--timeout` is in `extra_args`.
- `test_gmd_launch_captures_early_session_chat_url`: `{"type": "session", "chat_url": "..."}` triggers `on_conversation_id(chat_url)` even when `gmd` subsequently exits with code 1 and no `done` event.
- `test_gmd_retry_passes_chat_url_continue_and_resume_task_id`: Simulated `validate_headless` retry after attempt 1 crashes with `INTERNAL_ERROR` (after emitting `start` + `session` events) passes `--chat-url <url> --continue --resume-task-id <tid>` on attempt 2.
- `test_gmd_completed_run_followup_omits_resume_task_id`: After a `done` event, `session_file_flag` passes `--chat-url <url> --continue` without `--resume-task-id`.
- `test_gmd_default_watchdog_timeout_7200`: `DEFAULT_GMD_TIMEOUT_S == 7200` and `launch()` uses `7260s` by default.
