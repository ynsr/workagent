# Gemini Web Harness (`gmd` CLI Delegation) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `subagent-driven-development` (recommended) or `executing-plans` to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement the **Gemini Web** AI harness (`name = "gmd"`, `label = "Gemini Web"`) backed by the `gmd` / `gemdelegate` CLI (MCP `gmd__report_task_done` delegation), disable ACP cleanly in CLI, API, and all web UI run-mode selectors whenever the effective harness lacks ACP support, and respect `gmd`'s structured outcomes and safety exit codes.

**Architecture:**
- Add explicit capability attributes (`supports_acp`, `supports_model_options`, `supports_bare_terminal`) and optional headless result classification hooks (`classify_headless_result`, `max_headless_retries`) to `Harness` in `src/workagent/backend.py`.
- Implement `GmdHarness` in `src/workagent/gmd_harness.py` streaming `gmd ask --stream --json`, persisting `chat_url` via `on_conversation_id` for `--chat-url` continuations, spilling prompts > 32 KB via `--file`, and classifying `gmd` outcomes & exit codes without blind retries on `NEEDS_HUMAN` (5) / `RATE_LIMITED` (6) / permanent exits (`2, 3, 7, 8, 13`).
- Expose `supports_acp` and `supports_bare_terminal` in `GET /api/config`, decouple `GET /api/harnesses/{name}/options` from `supports_acp`, and guard `POST /api/runs/{id}/follow-up` against non-ACP harnesses.
- Remove hardcoded `omp`/`agy` filtering in `HarnessPicker.tsx` and centralize effective-harness ACP capability checking across `SegmentedControl`, `RunModeSelect`, `ActionForm`, `ChainEditor`, and all 8 `RunModeSelect` consumers with automatic `acp -> headless` fallback.

**Tech Stack:** Python >= 3.10 (`uv`, `pytest`, Typer, FastAPI/Starlette), TypeScript ~5.9 / React 18 / Vite 7 / Vitest 3 / Testing Library / ESLint 9.

**Spec:** `docs/superpowers/specs/2026-12-12-gemini-web-harness-design.md`  
**Issue:** `ynsr/workagent#267`

## Global Constraints
- Keep `src/workagent/gmd_harness.py` <= 500 lines and cleanly modular.
- Never touch real `~/.config/workagent/` or invoke real `gmd` browser automation in tests — mock subprocess / `shutil.which` and use `tmp_path` / `isolated_config`.
- Never log secrets, proxy credentials, or cookies.
- Respect `gemdelegate`'s safety contract: NEVER blind-retry or switch profiles on exit `5` (`NEEDS_HUMAN`) or exit `6` (`RATE_LIMITED`).
- Keep `cli_help_catalog.py` within line/char budgets (`tests/test_cli_help.py`) and keep `web_args.py` flag parity green (`tests/test_webapp_data.py::test_specs_mirror_cli_flags`).
- Append-only edit to `CHANGELOG.md` under `## Unreleased` (zero `-` lines in `git diff CHANGELOG.md`).

## Review Focus
- `GmdHarness.classify_headless_result()` covers every documented `gmd` exit code (`0, 1, 2, 3, 4, 5, 6, 7, 8, 13`) and `outcome` (`completed`, `blocked`, `failed`, `completed_unreported`).
- `resume_argv()` never raises (safe for unconditional `GET /api/runs/{id}` serialization).
- Every frontend run-mode control (8 `RunModeSelect` consumers + `ActionForm` + `ChainEditor`) resolves the *effective* harness (explicit → template default → `cfg.default_harness`), disables ACP with tooltip, and auto-falls back from `"acp"` to `"headless"`.
- `POST /api/runs/{id}/follow-up` defaults omitted `run_mode` to `"headless"` (not `"acp"`) for non-ACP harnesses and returns `400` on explicit `run_mode="acp"`.

---

## Task 1: Base `Harness` Capability Hooks, `store.py` & `doctor.py`

- **Files:**
  - Modify: `src/workagent/backend.py`
  - Modify: `src/workagent/acp_harness.py`
  - Modify: `src/workagent/store.py`
  - Modify: `src/workagent/doctor.py`
  - Create: `src/workagent/gmd_harness.py` (skeleton, completed in Task 2)
  - Create: `tests/test_gmd_harness.py`
  - Modify: `tests/test_backend.py` (doctor check + `OWNERS` in `test_no_bare_harness_names_outside_owning_class`)

- [ ] **Step 1: Write failing tests for base `Harness` capabilities & `doctor` `gmd` check**

Add doctor test in `tests/test_backend.py` (checking `tools["gmd"]` is `True` when either `gmd` or `gemdelegate` is found via `shutil.which`) and create `tests/test_gmd_harness.py` (checking `backend.HARNESSES` contains `"gmd"`, `store.SUPPORTED_HARNESSES` contains `"gmd"`, `AgyAcpHarness.supports_acp is True`, `OmpAcpHarness.supports_acp is True`, `GmdHarness.supports_acp is False`, `GmdHarness.supports_model_options is True`, `GmdHarness.supports_bare_terminal is False`, `GmdHarness.need_judgment() is False`). Also register `"gmd": "GmdHarness"` in `OWNERS` in `tests/test_backend.py` if enforcing bare harness name ownership.

- [ ] **Step 2: Run tests to verify failure**

Run: `uv run pytest tests/test_gmd_harness.py tests/test_backend.py -q`  
Expected: FAIL (`ModuleNotFoundError: workagent.gmd_harness`, `KeyError: 'gmd'`).

- [ ] **Step 3: Update `Harness` base class, `AcpHarness`, `store.py`, and `doctor.py`**

1. In `src/workagent/backend.py`:
   - Add class attributes on `Harness`:
     ```python
     supports_acp: bool = False
     supports_model_options: bool = False
     supports_bare_terminal: bool = True
     ```
   - Add default methods on `Harness`:
     ```python
     def classify_headless_result(
         self,
         exit_code: int,
         transcript_path: str | None,
         stderr_tail: str = "",
     ) -> dict | None:
         return None

     def max_headless_retries(self) -> int | None:
         return None
     ```
   - In `_load_harnesses()`, load `GmdHarness` from `.gmd_harness`:
     ```python
     try:
         from .gmd_harness import GmdHarness as _Gmd
         if _Gmd.name not in HARNESSES:
             HARNESSES[_Gmd.name] = _Gmd()
     except ImportError:
         pass
     ```
2. In `src/workagent/acp_harness.py`:
   - On `AcpHarness`, explicitly set `supports_model_options: bool = True` and `supports_bare_terminal: bool = True` alongside `supports_acp: bool = True`.
3. In `src/workagent/store.py`:
   - Update `SUPPORTED_HARNESSES = ("agy", "omp", "gmd")`.
4. In `src/workagent/doctor.py`:
   - Update `tools` check in `check()`:
     ```python
     tools = {t: shutil.which(t) is not None for t in ("git-wt", "agy-guard", "omp", "gh", "glab", "jira")}
     tools["gmd"] = (shutil.which("gmd") is not None) or (shutil.which("gemdelegate") is not None)
     ```
5. Create minimal `src/workagent/gmd_harness.py` skeleton (completed in Task 2).

- [ ] **Step 4: Run tests to verify pass**

Run: `uv run pytest tests/test_gmd_harness.py tests/test_backend.py -q`  
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/workagent/backend.py src/workagent/acp_harness.py src/workagent/store.py src/workagent/doctor.py src/workagent/gmd_harness.py tests/test_gmd_harness.py tests/test_backend.py
git commit -m "[267] Add Harness capability hooks and register gmd harness"
```

---

## Task 2: Implement `GmdHarness` & Transcript Summary Support

**Files:**
- Modify: `src/workagent/gmd_harness.py`
- Modify: `src/workagent/harness_summary.py`
- Test: `tests/test_gmd_harness.py`
- Test: `tests/test_harness_summary.py`

- [ ] **Step 1: Write comprehensive failing unit tests in `tests/test_gmd_harness.py` and `tests/test_harness_summary.py`**

Cover:
1. `resolve_gmd_binary()`: prefers `gmd`, falls back to `gemdelegate`, returns `"gmd"` when neither exists.
2. `command_argv()`:
   - Headless (`no_tty=True`): includes `ask --stream --json --timeout 900`, `--model <m>` when set, `--profile <p>` from `WORKAGENT_GMD_PROFILE`, ignores `--effort` (and warns once to stderr).
   - Preview/TTY (`no_tty=False`): omits `--stream --json`.
   - Respects `WORKAGENT_GMD_TIMEOUT_S` override and does not duplicate `--profile` if already in `extra_args`.
3. `launch(no_tty=True)`:
   - Injects `--repo <workdir>` unless `--repo` or `--no-prefix` already in `extra_args`.
   - Prompts > 32 KB spill to temp file passed via `--file <tmp>` and temp file is deleted after return.
   - Streams `start` / `delta` / `done` NDJSON lines into `session_file`, forwards readable output to stderr, and calls `on_conversation_id(chat_url)` with `done.chat_url`.
   - On non-zero exit code, appends `{"type": "gmd_error", "exit_code": rc, "stderr": ...}` to `session_file`.
   - On `TimeoutExpired` / `KeyboardInterrupt`, kills process group and if `start` event carried a `task_id` (forward-compatible), invokes `[bin, "task", "cancel", task_id, "--reason", "workagent run cancelled", "--json"]` best-effort.
4. `resolve_chat_url()` & `session_file_flag()`:
   - Resolves `chat_url` from `metadata["chat_url"]`, `metadata["conversation_id"]`, or last `done` line in `.jsonl`.
   - Returns `["--chat-url", url]` when present, `[]` when absent.
5. `resume_argv()` & `bare_terminal_argv()`:
   - `resume_argv` returns `[bin, "ask", "--chat-url", url, ...]` when `chat_url` is known, or `[bin, "ask", "--continue", ...]` otherwise (never raises).
   - `bare_terminal_argv` raises `HarnessError` with `exit_code=2`.
6. `extract_last_assistant_text()` & `harness_summary.last_assistant_text()`:
   - Prefers `done.summary` + `done.response` / `done.reply_excerpt`; appends `Chat: <chat_url>` for `completed_unreported` / `blocked`; falls back to joined `delta.text` when no `done` line exists.
7. `tool_error_rate()` returns `None`.
8. `classify_headless_result()` matrix:
   - `rc=0, outcome="completed"` → `JOB_DONE`
   - `rc=0, no outcome (--no-prefix)` → `JOB_DONE`
   - `rc=0, outcome="blocked"` → `WAITING_USER_RESPONSE`, `retryable=False`
   - `rc=0, outcome="failed"` → `INCOMPLETE_OR_FAILED_JOB`, `retryable=False`
   - `rc=5` (`NEEDS_HUMAN` + stderr JSON error) → `WAITING_USER_RESPONSE`, `retryable=False` (reason contains error message & hint)
   - `rc=7` (`completed_unreported`) → `WAITING_USER_RESPONSE`, `retryable=False` (summary includes `reply_excerpt` + `chat_url`)
   - `rc in (2, 3, 6, 8, 13)` → `INCOMPLETE_OR_FAILED_JOB`, `retryable=False`
   - `rc in (1, 4)` → `INCOMPLETE_OR_FAILED_JOB`, `retryable=True`
9. `max_headless_retries()`: default `1`, respects `WORKAGENT_GMD_RETRIES=0` or custom int.
10. `discover_options()` & `fallback_options()`:
    - Parses `gmd profile list --json` (`[{name, type, default_model, enabled, ...}]` — no `"default"` boolean), merges profile `default_model` values with `["Hydrogen", "Neon"]`, deduplicates, picks `current_model` from the profile matching `WORKAGENT_GMD_PROFILE` (if set) else the first `enabled` profile with a non-empty `default_model` else `"Hydrogen"`, and sets `efforts=[]` and `model_efforts={id: []}`.
    - Raises/falls back cleanly when `gmd` fails or times out; `fallback_options()` returns `Hydrogen`, `Neon`, empty `efforts`.

- [ ] **Step 2: Run tests to verify failure**

Run: `uv run pytest tests/test_gmd_harness.py tests/test_harness_summary.py -q`  
Expected: FAIL.

- [ ] **Step 3: Implement `src/workagent/gmd_harness.py` and update `src/workagent/harness_summary.py`**

Key implementation details in `src/workagent/gmd_harness.py`:
- Constants: `DEFAULT_GMD_TIMEOUT_S = 900`, `DEFAULT_GMD_RETRIES = 1`, `LARGE_PROMPT_BYTES = 32_768`, `CURATED_GMD_MODELS = ("Hydrogen", "Neon")`.
- Helpers: `resolve_gmd_binary()`, `_gmd_timeout_s()`, `_gmd_profile()`, `_gmd_retries()`, `resolve_chat_url(path, metadata)`, `_read_last_gmd_events(path)` (returns `(last_done_dict, last_error_dict)`), `_parse_stderr_error(stderr_text)`.
- `GmdHarness(Harness)`:
  - `name = "gmd"`, `label = "Gemini Web"`, `binary = "gmd"`
  - `supports_acp = False`, `supports_model_options = True`, `supports_bare_terminal = False`, `watches_headless = False`
  - `judge_argv = ["--no-prefix"]`
  - `need_judgment() -> False`
  - Clean implementation of all methods matching spec §§2–3.
- In `src/workagent/harness_summary.py:last_assistant_text()`:
  - Recognize `data.get("type") == "start"` (clear `stream_deltas`), `data.get("type") == "delta"` (append `data.get("text")`), and `data.get("type") == "done"` (set `last` from `summary`/`response`/`reply_excerpt`, clear `stream_deltas`).

- [ ] **Step 4: Run tests to verify pass**

Run: `uv run pytest tests/test_gmd_harness.py tests/test_harness_summary.py -q`  
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/workagent/gmd_harness.py src/workagent/harness_summary.py tests/test_gmd_harness.py tests/test_harness_summary.py
git commit -m "[267] Implement GmdHarness streaming, verdict classification, and options"
```

---

## Task 3: Wire Harness Verdict Hooks & `chat_url` Follow-Up into `cli_validate.py`, `cli_harness.py`, `cli_adhoc.py`

**Files:**
- Modify: `src/workagent/cli_validate.py`
- Modify: `src/workagent/cli_harness.py`
- Modify: `src/workagent/cli_adhoc.py`
- Test: `tests/test_cli_validate.py`
- Test: `tests/test_cli_adhoc.py` (or `tests/test_gmd_harness.py`)

- [ ] **Step 1: Write failing integration tests**

1. In `tests/test_cli_validate.py`:
   - `validate_headless` with `harness_name="gmd"` and `exit_code=5` (`NEEDS_HUMAN`) returns `verdict="WAITING_USER_RESPONSE"`, `waiting=True`, `attempts=0`, invokes `run_once` **exactly once** (zero retries).
   - `validate_headless` with `harness_name="gmd"` and `exit_code=6` (`RATE_LIMITED`) or `exit_code=0` + `done.outcome="failed"` returns `verdict="INCOMPLETE_OR_FAILED_JOB"`, invokes `run_once` **exactly once** (zero retries).
   - `validate_headless` with `harness_name="gmd"` and `exit_code=0` + `done.outcome="blocked"` returns `verdict="WAITING_USER_RESPONSE"`, `waiting=True`, invokes `run_once` **exactly once** (does not run dirty gate).
   - `validate_headless` with `harness_name="gmd"` and `exit_code=7` (`completed_unreported`) returns `verdict="WAITING_USER_RESPONSE"`, `waiting=True`, zero retries.
   - `validate_headless` with `harness_name="gmd"` and `exit_code=1` retries at most once (when `max_retries=1`), returning `MAX_RETRIES_EXCEEDED` after attempt 2.
   - `validate_headless` with `harness_name="gmd"` and `exit_code=0` + `done.outcome="completed"` passes through normal `dirty_gate` + `run_deterministic_gates` and skips LLM judge (`run_judge` not called) — even if Gemini's prose response happens to end in a verdict-like token (structured `classified` takes precedence over `parse_verdict`).
2. In `tests/test_gmd_harness.py` / `tests/test_backend.py`:
   - `workagent start ... --harness gmd --acp` exits `2` (`EXIT_USAGE`).
   - `workagent adhoc <ref> --continue-run <id> --harness gmd --prompt "..." --launch` (and `--run-mode preview`) passes `--chat-url <prev_chat_url>` resolved from previous run's `metadata.conversation_id` / `chat_url`.
   - `suggest_icon.suggest_icon(..., harness="gmd")` passes `--no-prefix` via `judge_argv` and parses Lucide icon from `done.response`.

- [ ] **Step 2: Run tests to verify failure**

Run: `uv run pytest tests/test_cli_validate.py tests/test_gmd_harness.py -q`  
Expected: FAIL.

- [ ] **Step 3: Implement wiring in `cli_validate.py`, `cli_harness.py`, `cli_adhoc.py`**

1. In `src/workagent/cli_validate.py`:
   - Add helper `_classify_harness_result(harness_name, code, transcript_path) -> dict | None` that looks up `backend.get_harness(harness_name)` and calls `harness.classify_headless_result(code, transcript_path)` (wrapping safely so unknown/test harnesses return `None`).
   - In `validate_headless()`, right after `_run()` (both main turn at lines 567–578 and dirty-gate continuation turn at lines 599–610):
     - Call `classified = _classify_harness_result(harness_name, code, runs[-1].get("transcript_path"))`.
     - If `classified` is not `None`, **it takes precedence over `parse_verdict(transcript)`**:
       - `verdict = classified.get("verdict")`
       - `reason = classified.get("reason") or ""`
       - `summary = classified.get("summary") or transcript`
       - If `verdict == "WAITING_USER_RESPONSE"`: `_decide(phase, verdict, "harness", summary, [reason] if reason else None)` and `return _unfinish_waiting(verdict)`.
       - If `verdict == "INCOMPLETE_OR_FAILED_JOB"` and `not classified.get("retryable", True)`: `_decide("gates", verdict, "harness", summary, [reason] if reason else None)` and `return _finish(verdict)`.
       - If `verdict == "INCOMPLETE_OR_FAILED_JOB"` and `classified.get("retryable", True)`: run `done = _retry("gates", "harness", summary, [reason] if reason else [f"harness exit code {code}"])`; if `done is not None`: `return done`; else `current_prompt = _exit_prompt(code, summary); continue`.
       - If `verdict == "JOB_DONE"`: set `token, mode = "JOB_DONE", "harness"` (suppressing any prose `parse_verdict` override) and proceed to dirty gate & deterministic gates.
2. In `src/workagent/cli_harness.py`:
   - When calling `validate_headless(...)`: resolve `h_max_retries = harness.max_headless_retries()` and pass `max_retries=h_max_retries` when not explicitly overridden.
   - Pass `metadata=result.get("session_metadata")` at **all three** `harness.session_file_flag(...)` call sites (line 316 preview, line 571 TTY/setup, and line 616 `run_once`) so an explicit `chat_url` propagated from `--continue-run` is included across preview, terminal, and headless modes.
   - In `on_cid(cid)`: store `{"conversation_id": cid}` (plus `"chat_url": cid` when `cid.startswith(("http://", "https://"))`) in both DB metadata (`_sq.set_run_metadata`) AND in-memory `result.setdefault("session_metadata", {})`.
3. In `src/workagent/cli_adhoc.py`:
   - When `continue_run` resolves `prev`, also extract `prev_chat = str(prev_meta.get("chat_url") or prev_meta.get("conversation_id") or "")` (and if empty and `prev_path`, try `resolve_chat_url` for `gmd`); when it's an `http(s)://` URL, store `run_meta["chat_url"] = prev_chat`.

- [ ] **Step 4: Run tests to verify pass**

Run: `uv run pytest tests/test_cli_validate.py tests/test_backend.py tests/test_gmd_harness.py -q`  
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/workagent/cli_validate.py src/workagent/cli_harness.py src/workagent/cli_adhoc.py tests/test_cli_validate.py tests/test_gmd_harness.py
git commit -m "[267] Wire gmd verdict classification and chat_url continuation"
```

---

## Task 4: Web API (`GET /api/config`, `GET /api/harnesses/{name}/options`, `POST /api/runs`, `POST /api/runs/{id}/follow-up`, `POST /api/worktrees/{ref_key}/terminal`)

**Files:**
- Modify: `src/workagent/webapp.py`
- Modify: `src/workagent/web_runs_routes.py`
- Modify: `src/workagent/web_args.py`
- Test: `tests/test_webapp_data.py`
- Test: `tests/test_webapp_runs.py` (or existing web runs test file)

- [ ] **Step 1: Write failing backend web API tests**

Cover:
1. `GET /api/config`:
   - `supported_harnesses` includes `"gmd"`.
   - `harnesses` includes `{"name": "gmd", "label": "Gemini Web", "binary": "gmd", "available": <bool>, "supports_acp": False, "supports_bare_terminal": False}`.
   - `agy` and `omp` entries include `"supports_acp": True, "supports_bare_terminal": True`.
   - `available` is `True` for `gmd` when `gemdelegate` is on `PATH` even if `gmd` is absent.
2. `GET /api/harnesses/gmd/options`:
   - Returns HTTP 200 with `supported: True`, curated + profile `models`, `efforts: []`, `model_efforts: {...}`.
   - When `gmd profile list --json` fails, returns `fallback: True`, `warning: ...`, `models: [Hydrogen, Neon]`, `efforts: []`.
   - A custom non-ACP harness with `supports_model_options = False` still returns `supported: False`.
3. `POST /api/runs`:
   - Rejects `--acp` or `--run-mode acp` synchronously with HTTP `400` (`bad_arg`) when `--harness gmd` is passed OR `default_harness` is `"gmd"` and `--harness` is omitted.
4. `POST /api/runs/{id}/follow-up`:
   - When effective harness is `"gmd"` (explicit or inherited from parent run / default harness) and `run_mode` is omitted: spawns `adhoc` with `--run-mode headless` (NOT `acp`).
   - When effective harness is `"gmd"` and caller explicitly sends `{"prompt": "...", "run_mode": "acp"}`: returns HTTP `400` (`bad_arg`, `"does not support ACP"`).
   - Existing `agy`/`omp` follow-up behavior (defaults to `"acp"`) unchanged.
5. `POST /api/worktrees/{ref_key}/terminal`:
   - When effective harness is `"gmd"` (`supports_bare_terminal = False`): returns HTTP `400` (`bad_arg`) BEFORE claiming the terminal lock or inserting a DB run row.

- [ ] **Step 2: Run tests to verify failure**

Run: `uv run pytest tests/test_webapp_data.py -k "config or options or follow_up or gmd or terminal" -q`  
Expected: FAIL.

- [ ] **Step 3: Implement Web API updates**

1. In `src/workagent/webapp.py` (`GET /api/config`, ~lines 668–686):
   - Use harness binary availability helper (`h.is_available()` or `shutil.which` checking `gmd`/`gemdelegate` for `GmdHarness`).
   - Add `"supports_acp": bool(getattr(h, "supports_acp", False))` and `"supports_bare_terminal": bool(getattr(h, "supports_bare_terminal", True))` to each harness dict.
2. In `src/workagent/web_args.py` (`_validate_args`, ~lines 439–454):
   - When args request ACP (`"--acp"` in args or `--run-mode acp`), resolve the effective harness (`--harness` value or `store.default_harness()`) and check `getattr(backend.get_harness(eff), "supports_acp", False)`; if `False`, raise `ApiError` / `ValueError` mapped to HTTP `400` (`bad_arg`).
3. In `src/workagent/web_runs_routes.py`:
   - In `_cached_harness_options(name, refresh=False)` (line 514):
     ```python
     if not (getattr(harness, "supports_model_options", False) or getattr(harness, "supports_acp", False)):
         return ({"harness": name, "supported": False, ...}, False, None)
     ```
   - In `POST /api/worktrees/{ref_key}/terminal` (~lines 1025–1034, immediately after resolving `harness_name` and BEFORE claiming lock / inserting DB row):
     ```python
     if not getattr(_backend.get_harness(harness_name), "supports_bare_terminal", True):
         raise ApiError("bad_arg", f"harness {harness_name!r} does not support bare terminal launch", 400)
     ```
   - In `POST /api/runs/{run_id}/follow-up` (lines 1233–1238):
     ```python
     harness = str(raw_body.get("harness") or default_harness or "").strip()
     eff_harness_name = harness or _store.default_harness()
     try:
         eff_harness = _backend.get_harness(eff_harness_name)
         acp_ok = bool(getattr(eff_harness, "supports_acp", False))
     except Exception:
         acp_ok = True
     raw_mode = str(raw_body.get("run_mode") or "").strip().lower()
     run_mode = raw_mode or ("acp" if acp_ok else "headless")
     if run_mode not in ("preview", "headless", "acp", "terminal"):
         raise ApiError("bad_arg", f"bad run_mode {run_mode!r}: use preview, headless, acp, or terminal", 400)
     if run_mode == "acp" and not acp_ok:
         raise ApiError("bad_arg", f"harness {eff_harness_name!r} does not support ACP", 400)
     ```

- [ ] **Step 4: Run tests to verify pass**

Run: `uv run pytest tests/test_webapp_data.py -q`  
Expected: PASS (including `test_specs_mirror_cli_flags`).

- [ ] **Step 5: Commit**

```bash
git add src/workagent/webapp.py src/workagent/web_runs_routes.py src/workagent/web_args.py tests/test_webapp_data.py
git commit -m "[267] Expose harness capabilities in API and guard non-ACP/bare-terminal routes"
```

---

## Task 5: Frontend Core — `api.ts`, `harness.ts`, `useHarnessOptions.ts`, `format.ts`, `HarnessPicker.tsx`, `FormControls.tsx`, `StartForm.tsx`

**Files:**
- Modify: `web/src/lib/api.ts`
- Modify: `web/src/lib/harness.ts`
- Modify: `web/src/lib/format.ts`
- Modify: `web/src/hooks/useHarnessOptions.ts`
- Modify: `web/src/components/HarnessPicker.tsx`
- Modify: `web/src/components/FormControls.tsx`
- Modify: `web/src/components/StartForm.tsx`
- Create: `web/src/lib/harness.test.ts` (or extend existing lib tests)
- Modify: `web/src/components/HarnessPicker.test.tsx`
- Modify: `web/src/components/AcpSelectors.test.tsx`

- [ ] **Step 1: Write failing Vitest tests**

Cover:
1. `isAcpSupported(cfg, harness)` & `isBareTerminalSupported(cfg, harness)` (typed against `ConfigInfo` from `api.ts`):
   - Returns `false` when `harness="gmd"` (`supports_acp: false`).
   - Returns `false` when `harness=""` ("Default") and `cfg.default_harness === "gmd"`.
   - Returns `true` when `harness="agy"` or `harness="omp"` or while `cfg` is `undefined`.
2. `useHarnessOptions("")`: when `cfg.default_harness === "gmd"`, queries `/api/harnesses/gmd/options` instead of hardcoded `"agy"`.
3. `resumeCommand` in `web/src/lib/format.ts`: returns `gmd ask --continue` (or `--chat-url ...`) when `harnessName === "gmd"` instead of falling through to `agy-guard`.
4. `HarnessPicker`:
   - Renders `Gemini Web` (`gmd`) alongside `agy` and `omp` (no hardcoded `omp`/`agy` filter).
   - Shows Gemini Web models (`Hydrogen`, `Neon`) and keeps Effort disabled/empty when `efforts: []` (both when `"gmd"` is explicitly selected AND when `"Default"` is selected with `default_harness === "gmd"`).
5. `SegmentedControl`:
   - Option with `disabled: true` renders `disabled` attribute + `title` tooltip and does not invoke `onChange` when clicked.
6. `RunModeSelect` (in `AcpSelectors.test.tsx`):
   - When `harness="gmd"` (or `harness=""` with `default_harness="gmd"`): the ACP button is disabled with tooltip `"ACP is not supported by Gemini Web"`.
   - If `value === "acp"` when effective harness switches to `"gmd"`, `onChange("headless")` is automatically invoked.

- [ ] **Step 2: Run Vitest to verify failure**

Run: `cd web && npm test -- --run src/components/HarnessPicker.test.tsx src/components/AcpSelectors.test.tsx`  
Expected: FAIL.

- [ ] **Step 3: Implement core frontend helpers & primitives**

1. `web/src/lib/api.ts`: add `supports_acp?: boolean` and `supports_bare_terminal?: boolean` to `HarnessInfo`.
2. `web/src/lib/harness.ts`: add `resolveEffectiveHarness(cfg: ConfigInfo | undefined, harness?: string)`, `getHarnessInfo`, `isAcpSupported`, `isBareTerminalSupported`.
3. `web/src/hooks/useHarnessOptions.ts`: call `useConfig()` and compute `const name = resolveEffectiveHarness(cfg, harness)` instead of `harness.trim() || "agy"`.
4. `web/src/lib/format.ts:120-130`: add `"gmd"` branch in `resumeCommand`.
5. `web/src/components/HarnessPicker.tsx`: remove hardcoded `raw.filter((h) => h.name === "omp" || h.name === "agy")` at line 94; use `raw` directly (falling back to defaults only if `raw` is empty).
6. `web/src/components/FormControls.tsx`: extend `SegmentedControl` option type with `disabled?: boolean` and `title?: string`; render `disabled={opt.disabled}`, `title={opt.title ?? opt.hint}`, disabled styling (`disabled:cursor-not-allowed disabled:opacity-40`), and guard `onClick={() => { if (!opt.disabled) onChange(opt.value) }}`.
7. `web/src/components/StartForm.tsx`:
   - Add `harness?: string` prop to `RunModeSelect`.
   - Use `useConfig()`, compute `acpSupported = isAcpSupported(cfg, harness)` and `harnessLabel = getHarnessInfo(cfg, harness)?.label || resolveEffectiveHarness(cfg, harness)`.
   - Disable `"acp"` button with tooltip `ACP is not supported by ${harnessLabel}` and disabled styling when `!acpSupported`.
   - Add `useEffect`: `if (!acpSupported && value === "acp") onChange("headless")`.
   - Pass `harness={form.harness}` inside `StartFormFields`.

- [ ] **Step 4: Run Vitest to verify pass**

Run: `cd web && npm test -- --run`  
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/src/lib/api.ts web/src/lib/harness.ts web/src/lib/format.ts web/src/hooks/useHarnessOptions.ts web/src/components/HarnessPicker.tsx web/src/components/FormControls.tsx web/src/components/StartForm.tsx web/src/components/*.test.tsx web/src/lib/*.test.ts
git commit -m "[267] Show gmd in HarnessPicker, resolve default options, and disable ACP in RunModeSelect"
```

---

## Task 6: Wire ACP & Bare-Terminal Disablement Across All Remaining Frontend Pages & Forms

**Files:**
- Modify: `web/src/pages/Launch.tsx`
- Modify: `web/src/pages/WorktreeWorkspace.tsx`
- Modify: `web/src/pages/ProdtestLaunch.tsx`
- Modify: `web/src/pages/MessageLaunch.tsx`
- Modify: `web/src/components/MessageRowActions.tsx`
- Modify: `web/src/components/ImmediateRunForm.tsx`
- Modify: `web/src/components/ReleaseCard.tsx`
- Modify: `web/src/components/ActionForm.tsx`
- Modify: `web/src/components/ChainEditor.tsx`
- Modify: `web/src/components/FlowTemplateForm.tsx`
- Modify: `web/src/components/FlowWizard.tsx`
- Modify: `web/src/components/WorktreeDetail.tsx`
- Test: `web/src/components/ActionForm.test.tsx`, `web/src/components/ChainEditor.test.tsx`, `web/src/pages/WorktreeWorkspace.test.tsx`, `web/src/components/WorktreeDetail.test.tsx` (extend existing or create focused tests)

- [ ] **Step 1: Write failing Vitest tests**

Cover:
1. `WorktreeWorkspace` follow-up composer: defaults to `"acp"` for `agy`, automatically switches to `"headless"` and disables ACP when `gmd` is selected, configured as `default_harness`, OR inherited from `activeRunId`'s `runQ.data.harness_name === "gmd"`.
2. `ActionForm`: selecting `gmd` disables the ACP option in `SegmentedControl` and falls back from `"acp"` to `"headless"` (including when applying an ACP preset while `gmd` is selected).
3. `ChainEditor` + `FlowTemplateForm` / `FlowWizard`:
   - Respects `use_flow_default` (`useFlowDefault ? flowDefaults?.harness : stepHarness || hintHarness`) when resolving effective harness.
   - Disables `<option value="acp">` (`acp (unsupported)`) and falls back step `run_mode` from `"acp"` to `"headless"` when switching step harness to `gmd`.
   - `validateChain(steps, { flowDefaults, cfg })` flags any persisted `"acp"` step whose effective harness lacks ACP support.
4. `WorktreeDetail`: bare-terminal `"Harness"` and `"ProdTest"` buttons are disabled with tooltip when `!isBareTerminalSupported(cfg, terminalHarness)`.

- [ ] **Step 2: Run Vitest to verify failure**

Run: `cd web && npm test -- --run src/components/ActionForm.test.tsx src/components/ChainEditor.test.tsx`  
Expected: FAIL.

- [ ] **Step 3: Wire `harness` & ACP / bare-terminal guards across all 12 files**

1. Pass `harness={...}` to `<RunModeSelect>` in:
   - `Launch.tsx` (`harness={form.harness}` on both adhoc and start/review/sync `RunModeSelect` instances)
   - `WorktreeWorkspace.tsx` (`harness={harness || (activeRunId ? (runQ.data?.harness_name ?? "") : "")}`)
   - `ProdtestLaunch.tsx` (`harness={form.harness}`)
   - `MessageLaunch.tsx` (`harness={form.harness}`)
   - `MessageRowActions.tsx` (`harness={harness}`)
   - `ImmediateRunForm.tsx` (`harness={harness}`)
   - `ReleaseCard.tsx` (`FixDefaultDialog`: `harness={harness}`, using its existing `harness` state from `<HarnessPicker>`)
2. `ActionForm.tsx`:
   - Read `useConfig()`, compute `acpSupported = isAcpSupported(cfg, harness)` and tooltip.
   - Pass `disabled: m === "acp" && !acpSupported` + `title` to `SegmentedControl` options.
   - Add `useEffect`: when `!acpSupported && mode === "acp"`, call `setMode("headless")`.
3. `ChainEditor.tsx`, `FlowTemplateForm.tsx`, `FlowWizard.tsx`:
   - Read `useConfig()`, compute effective harness per step honoring `use_flow_default`: `const effHarness = useFlowDefault ? (flowDefaults?.harness || "") : (stepHarness || hintHarness)` → `const acpSupported = isAcpSupported(cfg, effHarness)`.
   - On `<select id={`${idPrefix}-run-mode`}>`, mark `<option value="acp" disabled={!acpSupported}>{acpSupported ? "acp" : "acp (unsupported)"}</option>`.
   - When changing a step's harness to a non-ACP harness while `config.run_mode === "acp"`, automatically update `next.run_mode = "headless"`.
   - Extend `validateChain(steps, opts?: { flowDefaults?: FlowDefaults; cfg?: ConfigInfo })` to return a clear validation error if any step has `run_mode === "acp"` and `!isAcpSupported(opts.cfg, effHarness)`; pass `{ flowDefaults: { harness, model, effort }, cfg }` from `FlowTemplateForm.tsx` and `FlowWizard.tsx`.
4. `WorktreeDetail.tsx` (~lines 400–431):
   - Compute `bareTerminalSupported = isBareTerminalSupported(cfg, terminalHarness)` and disable the `"Harness"` / `"ProdTest"` bare-terminal buttons with tooltip `"Not supported by Gemini Web"` when `false`.

- [ ] **Step 4: Run Vitest + ESLint + TypeScript build**

Run: `cd web && npm test -- --run && npx eslint . && npm run build`  
Expected: All tests PASS, 0 lint errors, clean Vite build.

- [ ] **Step 5: Commit**

```bash
git add web/src/pages/ web/src/components/
git commit -m "[267] Disable ACP and bare-terminal options across all forms for non-ACP harnesses"
```

---

## Task 7: CLI Help Catalog, Docs (`API_CONTRACT.md`, `FEATURE_INVENTORY.md`, `CHANGELOG.md`) & Final Verification

**Files:**
- Modify: `src/workagent/cli_help_catalog.py` (and `cli_help_subcommands*.py` if needed)
- Modify: `web/API_CONTRACT.md`
- Modify: `web/FEATURE_INVENTORY.md`
- Modify: `CHANGELOG.md`

- [ ] **Step 1: Update docs & help catalog**

1. `src/workagent/cli_help_catalog.py`:
   - Mention `WORKAGENT_GMD_TIMEOUT_S`, `WORKAGENT_GMD_PROFILE`, `WORKAGENT_GMD_RETRIES` where harness env vars are listed (keeping strictly within line/char budgets verified by `tests/test_cli_help.py`).
2. `web/API_CONTRACT.md`:
   - Update `GET /api/config` example & notes (`supported_harnesses: ["agy", "gmd", "omp"]`, `supports_acp`, `supports_bare_terminal`).
   - Update `GET /api/harnesses/{name}/options` section (decoupled from `supports_acp`; `gmd` returns profile-discovered + curated Gemini Web models with empty `efforts`).
   - Update `POST /api/runs/{id}/follow-up` section (default `run_mode` is `"headless"` for non-ACP harnesses; `400` when explicit `run_mode="acp"` on non-ACP harness).
3. `web/FEATURE_INVENTORY.md`:
   - Update AI harnesses section (`agy-guard`, `omp`, `gmd` / Gemini Web) noting non-ACP capability, ACP option disablement in UI, and `gmd__report_task_done` delegation.
4. `CHANGELOG.md`:
   - Append-only edit under `## Unreleased` (check `git diff CHANGELOG.md` shows ONLY `+` lines, zero `-` lines, <= 150 chars, non-technical wording):
     `- Add Gemini Web harness using gmd CLI delegation and disable ACP when unsupported [267]`

- [ ] **Step 2: Run full backend + frontend verification gates**

Run:
```bash
uv run pytest -q && (cd web && npm test -- --run && npx eslint . && npm run build)
```
Expected: All backend tests (including `test_cli_help.py`, `test_webapp_data.py::test_specs_mirror_cli_flags`, `test_ai_rules.py`, `test_gmd_harness.py`) PASS; all frontend tests, ESLint, and Vite production build PASS.

- [ ] **Step 3: Check `git diff CHANGELOG.md` and commit**

```bash
git diff CHANGELOG.md
git add src/workagent/cli_help_catalog.py web/API_CONTRACT.md web/FEATURE_INVENTORY.md CHANGELOG.md
git commit -m "[267] Update help catalog, API contract, feature inventory, and changelog"
```
