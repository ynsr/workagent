# Gemini Web Harness (`gmd` CLI Delegation) — Design Spec

**Issue:** `ynsr/workagent#267`  
**Date:** 2026-12-12  
**Status:** Approved (plan ready for implementation)

---

## 1. Goal & Scope

Add a third AI harness to `workagent` — **Gemini Web** (`name = "gmd"`, `label = "Gemini Web"`) — that delegates prompts to the Gemini Web app via the `gmd` / `gemdelegate` CLI and relies on `gmd`'s MCP completion contract (`gmd__report_task_done`).

Because Gemini Web / `gmd` does **not** speak ACP (JSON-RPC stdio) and is strictly single-shot (no interactive TUI/REPL):
- ACP (`--acp` / `--run-mode acp`) must be rejected by the CLI/API and disabled (with automatic fallback to `headless`) across every web UI run-mode selector whenever the **effective** harness (explicit selection, template default, or global `default_harness`) lacks ACP support.
- Headless validation must honor `gmd`'s structured completion (`outcome`, `status`, `chat_url`) and safety exit codes (`5` `NEEDS_HUMAN`, `6` `RATE_LIMITED` — never blind-retry or switch profiles).

### Scope Boundary
- **In scope (v1):** `workagent` backend, validation hooks, web API config/options/follow-up, frontend `HarnessPicker` + all run-mode selectors, `doctor`, CLI help catalog, docs (`API_CONTRACT.md`, `FEATURE_INVENTORY.md`, `CHANGELOG.md`), and unit/integration tests.
- **Out of scope for v1 (tracked as Section 6 follow-up issues):** CLI enhancements in `ynsr/gemdelegate` and the counterpart `workagent` follow-up issue to adopt them.

---

## 2. Backend Design — `GmdHarness`

### 2.1 Harness Capabilities & Registration

Extend `Harness` base class in `src/workagent/backend.py` with explicit capability attributes and optional headless classification hooks (preserving existing `agy` and `omp` behavior by default):

```python
class Harness(abc.ABC):
    name: str = ""
    label: str = ""
    binary: str = ""
    supports_acp: bool = False
    supports_model_options: bool = False
    supports_bare_terminal: bool = True
    judge_argv: list[str] = []
    watches_headless: bool = True

    def classify_headless_result(
        self,
        exit_code: int,
        transcript_path: str | None,
        stderr_tail: str = "",
    ) -> dict | None:
        """Optional harness-specific verdict/retry classification.

        Returns None to use generic parse_verdict + exit-code handling, or:
        {
            "verdict": str,        # JOB_DONE | WAITING_USER_RESPONSE | INCOMPLETE_OR_FAILED_JOB
            "retryable": bool,     # False short-circuits validate_headless immediately
            "reason": str,         # human-readable trace/log reason
            "summary": str,        # optional display summary override
        }
        """
        return None

    def max_headless_retries(self) -> int | None:
        """Optional per-harness retry cap override (None = use global default)."""
        return None
```

- `AcpHarness` (`src/workagent/acp_harness.py`) sets `supports_acp = True`, `supports_model_options = True`, `supports_bare_terminal = True`.
- New module `src/workagent/gmd_harness.py` defines `GmdHarness(Harness)`:
  - `name = "gmd"`
  - `label = "Gemini Web"`
  - `binary = "gmd"` (helper `resolve_gmd_binary()` checks `shutil.which("gmd")` first, then `shutil.which("gemdelegate")`, returning `"gmd"` if neither exists so `check_binary` reports a clear error).
  - `supports_acp = False`
  - `supports_model_options = True`
  - `supports_bare_terminal = False`
  - `watches_headless = False`
  - `judge_argv = ["--no-prefix"]`
  - `need_judgment() -> False` (skips `VERDICT_SUFFIX` and LLM judge step; `gmd` already uses `gmd__report_task_done`).
- Registration & discovery updates:
  - `src/workagent/backend.py`: load `GmdHarness` in `_load_harnesses()`.
  - `src/workagent/store.py`: `SUPPORTED_HARNESSES = ("agy", "omp", "gmd")`.
  - `src/workagent/doctor.py`: check `gmd` (treating either `gmd` or `gemdelegate` on `PATH` as found; report under key `"gmd"`).

### 2.2 Environment Knobs

| Env Var | Default | Purpose |
|---|---|---|
| `WORKAGENT_GMD_TIMEOUT_S` | `900` | Passed to `gmd ask --timeout <N>` (overrides `gmd`'s 300s default). Note: if raised above `gemdelegate`'s `mcp.task_ttl_s` (default `600` in `~/.config/gemdelegate/config.toml`), users should raise `mcp.task_ttl_s` to match until `gemdelegate` aligns them automatically. |
| `WORKAGENT_GMD_PROFILE` | `""` (unset) | Optional `--profile <name>` passed to `gmd ask`; when unset, uses `gmd`'s configured default profile. |
| `WORKAGENT_GMD_RETRIES` | `1` | Max headless retries for transient `gmd` exit codes (`1`, `4`). Set `0` to disable retries completely. |

### 2.3 Invocation, Streaming & Prompt Delivery

- **`model_effort_cli_args(model, effort)`**:
  - If `model` is non-empty (and not `no-model`): returns `["--model", model]`.
  - If `effort` is non-empty (and not `no-effort`): ignored (never passed to `gmd`, which has no `--effort` flag); emit a single stderr warning (`warning: Gemini Web (gmd) does not support --effort ...; ignoring`).
- **`command_argv(prompt, no_tty, extra_args=None, model=None, effort=None)`**:
  - Resolves binary via `resolve_gmd_binary()`.
  - Common flags: optional `["--profile", profile]` (from `WORKAGENT_GMD_PROFILE` if not already in `extra_args`), `*self.model_effort_cli_args(model, effort)`, `*(extra_args or [])`.
  - **Headless (`no_tty=True`)**: `[bin, "ask", "--stream", "--json", "--timeout", str(timeout_s), *common, prompt]`.
    - When `prompt` is empty (e.g., error guard), still constructs valid argv.
  - **Preview / Terminal (`no_tty=False`)**: `[bin, "ask", "--timeout", str(timeout_s), *common, prompt]` (omits `--stream --json` so terminal runs show human output and preview prints copy-pasteable commands).
- **`launch(prompt, workdir, no_tty, extra_args, env_file, timeout_s, session_file, on_conversation_id, model, effort)`**:
  - **TTY (`no_tty=False`)**: checks binary, injects `["--repo", workdir]` if `--repo` not in `extra_args` and `--no-prefix` not in `extra_args`, and calls `exec_tty(argv, workdir, env_file=env_file)`.
  - **Headless (`no_tty=True`)**:
    1. Checks binary.
    2. Injects `["--repo", workdir]` when `workdir` is set and neither `--repo` nor `--no-prefix` is present in `extra_args`.
    3. **Large-prompt safety**: if `len(prompt.encode("utf-8")) > 32_768`, writes `prompt` to a `NamedTemporaryFile(prefix="workagent-gmd-", suffix=".md", delete=False)` and passes `["--file", tmp_path]` instead of positional `prompt`, removing the temp file in `finally`.
    4. Spawns `subprocess.Popen(argv, cwd=workdir, env=merged_env, stdout=PIPE, stderr=PIPE, text=True, bufsize=1, start_new_session=True)`.
    5. Uses `start_stderr_tee` for stderr (forwarding to `sys.stderr` while keeping the last 64 lines so JSON error envelopes `{"error": {"code", "message", "hint"}}` are available for classification).
    6. Streams `stdout` NDJSON line by line:
       - Opens `session_file` (parent dirs created, append mode) when provided and writes every raw NDJSON line verbatim (`start`, `delta`, `done`).
       - For `type == "start"`: logs concise progress to stderr (`[gmd] profile=... model=...`).
       - For `type == "delta"`: writes `text` delta to stderr for live run-log visibility.
       - For `type == "done"`: extracts `chat_url`; if non-empty, invokes `on_conversation_id(chat_url)` so `runs.metadata.conversation_id` stores the Gemini thread URL. Also emits a concise summary line to stderr (`[gmd] status=... outcome=... chat_url=...`).
    7. **Timeout & cancellation**: enforces effective wall-clock timeout (`timeout_s` if passed by caller, else `gmd_timeout_s + 60` grace so `gmd` finishes its own timeout cleanly first). On `TimeoutExpired` or `KeyboardInterrupt`: kills the process group (`SIGTERM`, 10s grace, `SIGKILL`). Note: because `gmd`'s `start` event does not currently emit `task_id`, active MCP task cancellation on mid-flight abort is tracked in Section 6; if a `start` event *does* include `task_id` (forward-compatible), `launch()` runs best-effort `[bin, "task", "cancel", task_id, "--reason", "workagent run cancelled", "--json"]` with a 5s timeout.
    8. Returns subprocess exit code (`int`).

### 2.4 Session Continuation, Transcript Parsing & Special Modes

- **`resolve_chat_url(path, metadata)`**:
  1. Check `metadata.get("chat_url")` then `metadata.get("conversation_id")` (accepts strings starting with `http://` or `https://`).
  2. Scan `path` (`.jsonl`) in reverse for the last `{"type": "done", ...}` object with a non-empty `chat_url`.
  3. Fallback: look up `store_sqlite.run_by_file_path(db, path)` metadata.
- **`session_file_flag(path, metadata=None)`**:
  - Resolves `chat_url = resolve_chat_url(path, metadata)`.
  - Returns `["--chat-url", chat_url]` if found, else `[]`.
  - Note: in `cli_harness.py`, `run_once()` calls `session_file_flag(current_path)` before each attempt — so on attempt 1 (no transcript yet) it returns `[]`, and on a dirty-gate continuation or retry after a `chat_url` was saved it automatically passes `["--chat-url", chat_url]`.
- **Follow-ups (`cli_adhoc.py` `--continue-run`)**:
  - In `src/workagent/cli_adhoc.py` (lines 120–134), in addition to `acp_session_id`, inspect `prev_meta.get("chat_url") or prev_meta.get("conversation_id")` (and fallback to `resolve_chat_url(prev_path, prev_meta)` for `gmd`) and pass it through `run_result["session_metadata"]["chat_url"]` (and `extra_args` / `session_file_flag` resolution in `cli_harness.py`) so `workagent adhoc --continue-run <id>` targets the exact Gemini Web conversation via `--chat-url`.
- **`extract_last_assistant_text(transcript_path, max_chars=4000)`**:
  - Scans `transcript_path` (`.jsonl`):
    - Tracks concatenated `delta.text` chunks per turn (cleared on `start`).
    - On `type == "done"`: prefers `summary` (if non-empty) + `response` / `reply_excerpt` (deduplicated if identical), appending `Chat: <chat_url>` when `status == "completed_unreported"` or `outcome == "blocked"`.
    - Falls back to joined `delta` chunks if no `done` line was written (e.g., crash/timeout mid-stream).
  - Also register `gmd` `delta`/`done` handling in `src/workagent/harness_summary.py:last_assistant_text` so generic callers without a harness object still summarize `gmd` transcripts cleanly.
- **`tool_error_rate(transcript_path, since_line=0)`**:
  - Returns `None` (`gmd` NDJSON carries Gemini web prose + `done` summary, not per-tool `toolResult` records).
- **`resume_argv(session_file, metadata=None, model=None, effort=None)`**:
  - Never raises (called unconditionally by `web_runs._resume_shell_command` when serializing `GET /api/runs/{id}`).
  - Returns `[bin, "ask", "--chat-url", chat_url, *model_args]` when `chat_url` is resolved, else `[bin, "ask", "--continue", *model_args]` — producing a clean copy-pasteable shell prefix where the user appends their prompt (or uses the UI Follow-up composer).
- **`bare_terminal_argv(...)`**:
  - Raises `HarnessError("Gemini Web (gmd) is non-interactive and does not support bare terminal launch.", exit_code=2)`.
- **`suggest_icon.py` compatibility**:
  - `GmdHarness.judge_argv = ["--no-prefix"]`. When `suggest-icon` runs `backend.launch("gmd", prompt, tmpdir, True, harness.judge_argv + flags, session_file=judge_path)`, `--no-prefix` disables MCP mode in `gmd` so Gemini replies directly in the `done.response` field without needing a workspace repo or `gmd__report_task_done`.

---

## 3. Structured Verdict, Exit-Code Mapping & Retry Contract

### 3.1 `GmdHarness.classify_headless_result(...)`

Parses:
1. Last `{"type": "done", ...}` JSON object from `transcript_path` (if present).
2. Last JSON error object `{"error": {"code": ..., "message": ..., "hint": ...}}` from `stderr_tail` (if present).

Mapping table:

| `gmd` Exit Code | `done.status` / `done.outcome` | Workagent Verdict | Workagent Exit | Retryable? | Notes |
|---|---|---|---|---|---|
| `0` | `outcome == "completed"` or omitted (`--no-prefix`) | `JOB_DONE` | `0` (after gates) | — | Proceeds to normal `dirty_gate` + `run_deterministic_gates` |
| `0` | `outcome == "blocked"` | `WAITING_USER_RESPONSE` | `2` | **No** | Short-circuits before dirty/deterministic gates; preserves retry budget |
| `0` | `outcome == "failed"` | `INCOMPLETE_OR_FAILED_JOB` | `1` | **No** | Explicit agent-reported failure; surfaces `summary` |
| `5` | `NEEDS_HUMAN` (login/captcha/ToS/dialog/profile halted) | `WAITING_USER_RESPONSE` | `2` | **No** | **Safety rule:** never retry or switch profile; surfaces error `message` + `hint` |
| `7` | `status == "completed_unreported"` | `WAITING_USER_RESPONSE` | `2` | **No** | Gemini replied in DOM without calling `gmd__report_task_done`; surfaces `reply_excerpt` + `chat_url` |
| `2` | Usage / config error | `INCOMPLETE_OR_FAILED_JOB` | `1` | **No** | Permanent error |
| `3` | Network / proxy / `MCP_UNAVAILABLE` / `PROFILE_BUSY` | `INCOMPLETE_OR_FAILED_JOB` | `1` | **No** | `PROFILE_BUSY` already waited `lock_wait_s` inside `gmd` |
| `6` | `RATE_LIMITED` (profile halted) | `INCOMPLETE_OR_FAILED_JOB` | `1` | **No** | **Safety rule:** never retry or switch profile; surfaces `hint` |
| `8` | `acceptance_failed` | `INCOMPLETE_OR_FAILED_JOB` | `1` | **No** | `gmd` already exhausted its own acceptance attempts |
| `13` | `gate_mismatch` | `INCOMPLETE_OR_FAILED_JOB` | `1` | **No** | Profile/model gate mismatch |
| `1`, `4` | Transient error / timeout / UI selector / partial | `INCOMPLETE_OR_FAILED_JOB` | `1` (after cap) | **Yes** | Retried up to `WORKAGENT_GMD_RETRIES` (default `1`) |

### 3.2 Changes to `cli_validate.py` & `cli_harness.py`

- `cli_harness.py`:
  - `run_once()` captures `stderr_tail` (or `GmdHarness` stores last launch stderr tail / returns structured result via a lightweight hook or transcript error line; cleanest: `GmdHarness.launch()` writes a `{"type": "gmd_error", "exit_code": rc, "stderr": stderr_tail}` line into `session_file` when `rc != 0` so `classify_headless_result(exit_code, transcript_path)` is pure and stateless with zero extra return-type plumbing!).
  - When `harness.max_headless_retries()` returns an `int`, pass it as `max_retries` to `validate_headless()` unless caller explicitly overrode `max_retries`.
- **`cli_validate.py`**:
  - After `_run()` in both the main attempt and dirty-gate continuation, call `classified = _classify_harness_result(harness_name, code, runs[-1].get("transcript_path"))`.
  - **Precedence rule:** When `classified` is not `None`, it takes precedence over `parse_verdict(transcript)` (preventing accidental prose lines containing `WAITING_USER_RESPONSE` / `INCOMPLETE_OR_FAILED_JOB` from overriding a structured `gmd__report_task_done` `outcome == "completed"`):
    - `verdict == "WAITING_USER_RESPONSE"` → `_decide(phase, "WAITING_USER_RESPONSE", "harness", summary, [reason])` and `return _unfinish_waiting("WAITING_USER_RESPONSE")` (exit 2, no retry budget consumed).
    - `verdict == "INCOMPLETE_OR_FAILED_JOB"` and `not classified["retryable"]` → `_decide("gates", "INCOMPLETE_OR_FAILED_JOB", "harness", summary, [reason])` and `return _finish("INCOMPLETE_OR_FAILED_JOB")` immediately (exit 1, zero retries).
    - `verdict == "INCOMPLETE_OR_FAILED_JOB"` and `classified["retryable"]` → runs `_retry("gates", "harness", summary, [reason])`; if not capped, sets `current_prompt = _exit_prompt(code, summary)` and `continue`s (both in the main loop and in the dirty-gate continuation).
    - `verdict == "JOB_DONE"` → clears prose-token override (`token = "JOB_DONE"; mode = "harness"`) and proceeds directly to `dirty_gate` + `run_deterministic_gates` (and skips LLM judge because `need_judgment()` is `False`).
- **`cli_harness.py`**:
  - Pass `metadata=result.get("session_metadata")` at **all three** `harness.session_file_flag(...)` call sites (lines 316 preview, 571 TTY/setup, and 616 `run_once`) so `--continue-run` propagates `--chat-url` across preview, terminal, and headless modes.
  - In `on_cid(cid)`, persist `{"conversation_id": cid}` (plus `"chat_url": cid` when `cid.startswith(("http://", "https://"))`) both in DB metadata AND in-memory `result.setdefault("session_metadata", {})` so retries or DB-less test runs see it immediately.

---

## 4. Web API & Options Discovery

### 4.1 `GET /api/config` (`src/workagent/webapp.py`)

Add `supports_acp` and `supports_bare_terminal` to each harness object:

```json
{
  "default_harness": "agy",
  "default_model": "",
  "default_effort": "",
  "supported_harnesses": ["agy", "gmd", "omp"],
  "harnesses": [
    {"name": "agy", "label": "Antigravity (agy-guard)", "binary": "agy-guard", "available": true, "supports_acp": true, "supports_bare_terminal": true},
    {"name": "gmd", "label": "Gemini Web", "binary": "gmd", "available": true, "supports_acp": false, "supports_bare_terminal": false},
    {"name": "omp", "label": "OMP (omp)", "binary": "omp", "available": true, "supports_acp": true, "supports_bare_terminal": true}
  ]
}
```
Note: `available` for `gmd` uses `resolve_gmd_binary()` (`shutil.which("gmd") or shutil.which("gemdelegate")`).

### 4.2 `GET /api/harnesses/{name}/options` (`src/workagent/web_runs_routes.py`)

- Change the capability gate in `_cached_harness_options(name)` from `getattr(harness, "supports_acp", False)` to `getattr(harness, "supports_model_options", False) or getattr(harness, "supports_acp", False)`.
- `GmdHarness.fallback_options()` returns `HarnessOptions(models=[{"id": "Hydrogen", "name": "Hydrogen"}, {"id": "Neon", "name": "Neon"}], efforts=[], model_efforts={"Hydrogen": [], "Neon": []}, current_model="Hydrogen", current_effort="")`.
- `GmdHarness.discover_options(env_file=None)`:
  - Runs `[bin, "profile", "list", "--json"]` with a 5s timeout (using `merged_env(env_file)`). Note: `profile list --json` returns `{name, type, default_model, enabled, ...}` without a `"default"` boolean.
  - Extracts any non-empty `default_model` values from configured profiles (splitting comma/pipe-separated fallback strings if present), merges them in order with curated defaults `["Hydrogen", "Neon"]` (deduplicated, preserving order), and selects `current_model` from the profile matching `WORKAGENT_GMD_PROFILE` (if set), else the first `enabled` profile with a non-empty `default_model`, else `"Hydrogen"`.
  - Returns `efforts=[]` and `model_efforts={m["id"]: [] for m in models}`.
  - On missing binary, timeout, or invalid JSON: falls back cleanly via `_cached_harness_options`'s existing fallback path (`fallback: true`, `warning: ...`).

### 4.3 `POST /api/runs/{id}/follow-up`, `POST /api/runs` & `POST /api/worktrees/{ref_key}/terminal`

- **`POST /api/runs/{id}/follow-up`** (`src/workagent/web_runs_routes.py:1233-1238`):
  - Resolve `effective_harness = raw_body.get("harness") or default_harness or store.default_harness()`.
  - Check `acp_ok = bool(getattr(backend.get_harness(effective_harness), "supports_acp", False))`.
  - If `run_mode` is omitted in `raw_body`: default to `"acp"` when `acp_ok` else `"headless"`.
  - If `run_mode == "acp"` and `not acp_ok`: raise `ApiError("bad_arg", f"harness {effective_harness!r} does not support ACP", 400)`.
- **`POST /api/runs`** (`src/workagent/web_args.py:_validate_args`, ~lines 439-454):
  - When args include `--acp` or `--run-mode acp`, resolve the effective harness (`--harness` arg or `store.default_harness()`) and if `not getattr(harness, "supports_acp", False)`, raise a `400 bad_arg` error synchronously instead of returning `202 Accepted` and failing asynchronously.
- **`POST /api/worktrees/{ref_key}/terminal`** (`src/workagent/web_runs_routes.py:1025-1034`):
  - Immediately after resolving `h = backend.get_harness(harness_name)` (BEFORE claiming the terminal lock or inserting a DB run row), check `if not getattr(h, "supports_bare_terminal", True): raise ApiError("bad_arg", f"harness {harness_name!r} does not support bare terminal launch", 400)`.

### 4.4 CLI Parity (`cli_harness.py` / `cli_flow_run.py`)

- `cli_harness.py:389` already enforces `if mode == "acp" and not getattr(harness, "supports_acp", False): _fail(..., EXIT_USAGE)`.
- Ensure `cli_flow_run.py` also surfaces a clear exit `2` error when a step resolves to a non-ACP harness with `run_mode="acp"` (already delegated to `cli_harness._run_harness`, verified by integration test).

---

## 5. Frontend Design — HarnessPicker & ACP Disablement

### 5.1 Shared Capability Helpers (`web/src/lib/api.ts`, `web/src/lib/harness.ts`)

- Extend `HarnessInfo` in `web/src/lib/api.ts`:
  ```ts
  export interface HarnessInfo {
    name: string
    label: string
    binary: string
    available: boolean
    supports_acp?: boolean
    supports_bare_terminal?: boolean
  }
  ```
- Add helpers in `web/src/lib/harness.ts` (using `ConfigInfo` exported from `web/src/lib/api.ts:404`):
  - `resolveEffectiveHarness(cfg: ConfigInfo | undefined, harness?: string): string` — returns explicit `harness` if non-empty, else `cfg?.default_harness || "agy"`.
  - `getHarnessInfo(cfg: ConfigInfo | undefined, harness?: string): HarnessInfo | undefined`.
  - `isAcpSupported(cfg: ConfigInfo | undefined, harness?: string): boolean` — returns `info.supports_acp !== false` (defaults `true` while config is loading to avoid flicker, `false` when `supports_acp === false`).
  - `isBareTerminalSupported(cfg: ConfigInfo | undefined, harness?: string): boolean` — returns `info.supports_bare_terminal !== false`.
- Update `web/src/hooks/useHarnessOptions.ts` (`useHarnessOptions`): resolve empty `harness` through `useConfig()` (`resolveEffectiveHarness(cfg, harness)`) instead of hardcoding `harness.trim() || "agy"`, so setting `default_harness = "gmd"` fetches `/api/harnesses/gmd/options` when a picker is on `Default`.
- Update `web/src/lib/format.ts:120-130` (`resumeCommand`): add a `harnessName === "gmd"` branch (`gmd ask --continue` / `--chat-url`) so client fallback doesn't emit `agy-guard` for `gmd` runs.

### 5.2 `HarnessPicker.tsx`

- Remove the hardcoded filter `raw.filter((h) => h.name === "omp" || h.name === "agy")` at line 94; render all entries returned by `cfg.harnesses` (preserving backend order).
- Effort select stays disabled/hidden when `options.efforts.length === 0` (already supported by `HarnessPicker`; verify tooltip/label says `"No effort levels"` / disabled cleanly).

### 5.3 Disabling ACP & Bare-Terminal Across All UI Surfaces

1. **`SegmentedControl` (`web/src/components/FormControls.tsx`)**:
   - Extend option item type with `disabled?: boolean` and `title?: string`.
   - Render `disabled={opt.disabled}` and `title={opt.title}` on the radio `<button>`, with disabled opacity/cursor styling and ignoring clicks when disabled.
2. **`RunModeSelect` (`web/src/components/StartForm.tsx`)**:
   - Accept optional `harness?: string` prop (default `""`, meaning global default harness).
   - Reads `useConfig()` and computes `acpSupported = isAcpSupported(cfg, harness)` and `harnessLabel = getHarnessInfo(cfg, harness)?.label || resolveEffectiveHarness(cfg, harness)`.
   - Marks the `"acp"` option `disabled: !acpSupported` with `title: !acpSupported ? \`ACP is not supported by ${harnessLabel}\` : undefined`.
   - Includes a `useEffect`: when `!acpSupported && value === "acp"`, automatically invokes `onChange("headless")` so stale localStorage prefs, `WorktreeWorkspace`'s `"acp"` default, or switching harness to `gmd` never leaves `"acp"` selected.
3. **Wire `harness` into every `RunModeSelect` consumer (8 files)**:
   - `web/src/pages/Launch.tsx` (`harness={form.harness}`)
   - `web/src/components/StartForm.tsx` (`StartFormFields`: `harness={form.harness}`)
   - `web/src/pages/WorktreeWorkspace.tsx` (Follow-up composer: `harness={harness || (activeRunId ? (runQ.data?.harness_name ?? "") : "")}`, matching backend parent-run inheritance)
   - `web/src/pages/ProdtestLaunch.tsx` (`harness={form.harness}`)
   - `web/src/pages/MessageLaunch.tsx` (`harness={form.harness}`)
   - `web/src/components/MessageRowActions.tsx` (`harness={harness}`)
   - `web/src/components/ImmediateRunForm.tsx` (`harness={harness}`)
   - `web/src/components/ReleaseCard.tsx` (`FixDefaultDialog`: `harness={harness}` — uses its existing `harness` state from `<HarnessPicker>`)
4. **Non-`RunModeSelect` run-mode controls (2 files + 2 callers)**:
   - `web/src/components/ActionForm.tsx`: pass `disabled: m === "acp" && !acpSupported` + tooltip on its `SegmentedControl` and auto-fallback `"acp" → "headless"` when `!acpSupported`.
   - `web/src/components/ChainEditor.tsx`: resolve effective step harness honoring `use_flow_default` (`useFlowDefault ? (flowDefaults?.harness || "") : (stepHarness || hintHarness)`); disable `<option value="acp" disabled={!acpSupported}>` (`"acp (unsupported)"` label when disabled), auto-fallback step `run_mode` from `"acp"` to `"headless"` when changing step harness to a non-ACP harness, and extend `validateChain(steps, opts?: { flowDefaults?: FlowDefaults; cfg?: ConfigInfo })` (wired in `web/src/components/FlowTemplateForm.tsx` and `web/src/components/FlowWizard.tsx`) to flag persisted `"acp"` steps whose effective harness lacks ACP support.
5. **Bare terminal action (`web/src/components/WorktreeDetail.tsx:83, 400-431`)**:
   - Disable the bare-terminal `"Harness"` and `"ProdTest"` launch buttons when `!isBareTerminalSupported(cfg, terminalHarness)` with tooltip `"Not supported by Gemini Web"` (backed by the HTTP `400` guard in `POST /api/worktrees/{ref_key}/terminal`).

---

## 6. Follow-Up Improvements (Tracked as Separate GitHub Issues)

These improvements are **out of scope for v1** and will be filed as paired GitHub issues once this spec/plan is finalized:

### 6.1 `ynsr/gemdelegate` Follow-Up Issue
1. **Emit `task_id` in `start` NDJSON stream event** (`output.py:emit_stream_start`): currently only `done` includes `task_id`, preventing callers from cancelling an active MCP task mid-flight via `gmd task cancel <task_id>`.
2. **Graceful `SIGTERM`/`SIGINT` task cleanup**: install a signal handler in `gmd ask` so terminating `gmd` automatically cancels the queued/claimed MCP task (`cancel_task`) and releases the profile lock cleanly instead of waiting for `task_ttl_s`.
3. **Align `mcp.task_ttl_s` with `--timeout` (or add `--task-ttl`)**: when a caller passes `--timeout 900`, the default `mcp.task_ttl_s=600` can expire the task before `--timeout` elapses. Clamp effective TTL to `max(cfg.mcp.task_ttl_s, timeout_s + 60)` or add `--task-ttl`.
4. **Continuation mode for `--chat-url` (e.g. `--continue-chat` or `--no-mention`)**: currently `--continue` sets `is_continuation=True` (skips re-prefixing `@Gemdelegate` / configured `mcp.app_mention`), while `--chat-url <url>` forces `is_continuation=False` and re-sends the app mention on every follow-up turn.
5. **Distinct non-zero exit codes / `--strict-outcome` for `outcome="blocked"|"failed"`**: currently `gmd ask` exits `0` even when `gmd__report_task_done` reports `outcome="blocked"` or `"failed"`.
6. **Model discovery CLI (`gmd models --json`)**: expose available Gemini Web models / profile defaults programmatically so external harnesses don't hardcode `Hydrogen`/`Neon`.

### 6.2 `ynsr/workagent` Counterpart Issue (Depends on `gemdelegate` issue above)
1. Capture `task_id` from `gmd`'s `start` stream event and call `gmd task cancel <task_id>` on run abort/timeout.
2. Pass `--continue-chat` (or equivalent) with `--chat-url` on follow-up turns so `@Gembridge` isn't re-prefixed.
3. Pass `--task-ttl` (or adopt `gemdelegate`'s automatic TTL alignment) and `--strict-outcome` if added.
4. Query `gmd models --json` in `GmdHarness.discover_options()` instead of static `Hydrogen`/`Neon` defaults.
5. UI enhancement on `RunDetail`: show a clickable **"Open in Gemini Web"** link from persisted `runs.metadata.chat_url` and render structured `gmd` `done` summary fields (`outcome`, `changed_files`, `commands_run`).

---

## 7. Documentation, Help Catalog & Verification

- Update `src/workagent/cli_help_catalog.py` (mention `gmd` / `WORKAGENT_GMD_TIMEOUT_S`, `WORKAGENT_GMD_PROFILE`, `WORKAGENT_GMD_RETRIES` where relevant) and verify `tests/test_cli_help.py` passes within line/char budgets.
- Update `web/API_CONTRACT.md` (`GET /api/config`, `GET /api/harnesses/{name}/options`, `POST /api/runs/{id}/follow-up`) and `web/FEATURE_INVENTORY.md`.
- Append one non-technical bullet to `CHANGELOG.md` under `## Unreleased` referencing `[267]`.
- Test suites:
  - Backend: `tests/test_gmd_harness.py` (new; binary resolution, argv building, `--file` spill for >32KB prompts, NDJSON streaming + `chat_url` callback, `classify_headless_result` across all exit codes & outcomes, `discover_options` + fallback, `suggest-icon` `--no-prefix`), plus updates to `tests/test_backend.py` (doctor check, `OWNERS`, `cli_harness`), `tests/test_cli_validate.py`, `tests/test_webapp_data.py`, and `tests/test_cli_help.py`.
  - Frontend: unit/component tests for `useHarnessOptions` / `HarnessPicker` (shows `gmd`, resolves `default_harness`, disables effort), `RunModeSelect` (`AcpSelectors.test.tsx`), `ActionForm`, `ChainEditor`, `WorktreeWorkspace`, `WorktreeDetail` (bare-terminal disable), and `format.ts` (`resumeCommand`).
- Full gates: `uv run pytest -q`, `cd web && npm test && npx eslint . && npm run build`.
