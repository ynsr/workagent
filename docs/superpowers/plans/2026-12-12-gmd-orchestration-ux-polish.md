# Adopt `gemdelegate` Orchestration Improvements & Gemini Web UX Polish — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Adopt `ynsr/gemdelegate#5` hooks in `workagent`'s `GmdHarness` (mid-flight `task` event + `SIGTERM` cancellation, `--chat-url --continue`, 30-minute default timeout, `--strict-outcome` exit `9`/`10`, dynamic `gmd models --json` discovery with fallback) and surface Gemini Web chat links + structured `done` summaries in `RunDetail`.

**Architecture:** Backend harness orchestration updates stay isolated in `gmd_helpers.py` and `gmd_harness.py`; `GET /api/runs/{run_id}` in `web_runs_routes.py` enriches only `gmd` detail responses with `chat_url` and `gmd_result`; frontend renders a new focused `GmdSummaryCard` component and an `"Open in Gemini Web"` button in `RunDetail.tsx`.

**Tech Stack:** Python 3.11+, FastAPI, pytest, React 18, TypeScript, TanStack Query, Vitest, Testing Library.

**Spec:** `docs/superpowers/specs/2026-12-12-gmd-orchestration-ux-polish-design.md`

## Global Constraints

- Maintain backward compatibility with older `gmd` binaries (exit `2` on `gmd models --json` falls back to `gmd profile list --json`; exit `0` + `done.outcome` still classifies `blocked`/`failed`).
- Never send `chat_url` or `gmd_result` on `GET /api/runs` list responses (detail endpoint only, to keep polling lightweight).
- Only render external `"Open in Gemini Web"` links for validated `http://` or `https://` URLs with `target="_blank" rel="noopener noreferrer"`.
- Never install `SIGTERM` handlers when `GmdHarness.launch()` is called from a non-main thread.
- `CHANGELOG.md` is append-only (one line <=150 chars ending with `[269]`).

## Review Focus

- Calling `GmdHarness.launch()` from a background worker thread must skip `signal.signal(SIGTERM, ...)` installation cleanly without raising `ValueError`.
- `gmd models --json` returning exit `2` (older `gmd`) must transparently fall back to `gmd profile list --json`, honoring the `"default": true` field when `WORKAGENT_GMD_PROFILE` is unset.
- `session_file_flag()` / `resume_argv()` passing `["--chat-url", url, "--continue"]` must not duplicate `--continue` when `command_argv()` assembles `extra_args`.
- Persisted or live `gmd` runs with a malicious or empty `chat_url` (e.g. `javascript:alert(1)`) must be rejected by `is_http_url()` in both backend and frontend so no unsafe link renders.
- Live `gmd` run transitioning to a terminal SSE state in `RunDetail.tsx` must invalidate `queryKeys.run(runId)` so `chat_url` and `gmd_result` appear immediately without reloading the page.

---

## File Structure

- Modify: `src/workagent/gmd_helpers.py` — raise `DEFAULT_GMD_TIMEOUT_S = 1800`; add `extract_gmd_run_details()`.
- Modify: `src/workagent/gmd_harness.py` — track `task` event `task_id` & scoped `SIGTERM` cleanup; add `--continue` to `session_file_flag()`/`resume_argv()`; pass `--strict-outcome` in `command_argv(no_tty=True)`; classify exit `9`/`10`; query `gmd models --json` in `discover_options()` with `profile list` fallback.
- Modify: `src/workagent/web_runs_routes.py` — enrich `GET /api/runs/{run_id}` with `chat_url` and `gmd_result` for `gmd` runs.
- Modify: `web/src/lib/api.ts` — add `GmdResult` interface and optional `chat_url`/`gmd_result` fields on `RunDetail`.
- Create: `web/src/components/GmdSummaryCard.tsx` — compact Gemini Web result card (`outcome`, `status`, `summary`, `changed_files`, `commands_run`, `task_id`).
- Modify: `web/src/pages/RunDetail.tsx` — render `"Open in Gemini Web"` button, `<GmdSummaryCard />`, and invalidate `queryKeys.run(runId)` on terminal SSE state.
- Modify: `docs/API_CONTRACT.md`, `docs/FEATURE_INVENTORY.md`, `CHANGELOG.md`.
- Tests: `tests/test_gmd_harness.py`, `tests/test_web_runs_gmd.py`, `web/src/components/GmdSummaryCard.test.tsx`, `web/src/pages/RunDetail.test.tsx`.

---

### Task 1: 30-Minute Default Timeout, `--strict-outcome`, `--chat-url --continue`, and Exit `9`/`10` Classification

**Files:**
- Modify: `src/workagent/gmd_helpers.py:11-15`
- Modify: `src/workagent/gmd_harness.py:89-108, 260-273, 328-407`
- Test: `tests/test_gmd_harness.py`

**Interfaces:**
- Produces in `workagent.gmd_helpers`: `DEFAULT_GMD_TIMEOUT_S = 1800`.
- Produces in `workagent.gmd_harness.GmdHarness`:
  - `command_argv(..., no_tty=True)` includes `--timeout 1800` and `--strict-outcome`.
  - `session_file_flag()` returns `["--chat-url", chat_url, "--continue"]`.
  - `resume_argv()` returns `[binary, "ask", "--chat-url", chat_url, "--continue", *model_args]`.
  - `classify_headless_result()` maps exit `9` -> `WAITING_USER_RESPONSE` (`retryable=False`) and exit `10` -> `INCOMPLETE_OR_FAILED_JOB` (`retryable=False`).

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_gmd_harness.py`:
```python
def test_default_timeout_is_1800_and_strict_outcome_in_headless_argv(monkeypatch):
    from workagent.gmd_helpers import DEFAULT_GMD_TIMEOUT_S

    monkeypatch.delenv("WORKAGENT_GMD_TIMEOUT_S", raising=False)
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gmd" if name == "gmd" else None)
    assert DEFAULT_GMD_TIMEOUT_S == 1800

    h = GmdHarness()
    argv = h.command_argv("hello", no_tty=True)
    assert "--timeout" in argv and argv[argv.index("--timeout") + 1] == "1800"
    assert "--strict-outcome" in argv

    tty_argv = h.command_argv("hello", no_tty=False)
    assert "--strict-outcome" not in tty_argv


def test_chat_url_continuation_passes_continue_flag(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gmd" if name == "gmd" else None)
    h = GmdHarness()
    url = "https://gemini.google.com/app/abc123"
    assert h.session_file_flag("", metadata={"chat_url": url}) == ["--chat-url", url, "--continue"]
    assert h.resume_argv("", metadata={"chat_url": url}, model="Neon") == [
        "gmd", "ask", "--chat-url", url, "--continue", "--model", "Neon",
    ]
    dedup_argv = h.command_argv("follow up", no_tty=True, extra_args=["--chat-url", url, "--continue", "--continue"])
    assert dedup_argv.count("--continue") == 1


def test_classify_headless_result_exit_9_and_10(tmp_path):
    h = GmdHarness()
    t_blocked = tmp_path / "blocked.jsonl"
    t_blocked.write_text(json.dumps({"type": "done", "outcome": "blocked", "summary": "need API key"}) + "\n")
    res9 = h.classify_headless_result(9, str(t_blocked))
    assert res9["verdict"] == "WAITING_USER_RESPONSE"
    assert res9["retryable"] is False
    assert "need API key" in res9["summary"]

    t_failed = tmp_path / "failed.jsonl"
    t_failed.write_text(json.dumps({"type": "done", "outcome": "failed", "summary": "tests failed"}) + "\n")
    res10 = h.classify_headless_result(10, str(t_failed))
    assert res10["verdict"] == "INCOMPLETE_OR_FAILED_JOB"
    assert res10["retryable"] is False
    assert "tests failed" in res10["summary"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_gmd_harness.py -k "1800 or continuation or exit_9" -q`
Expected: FAIL.

- [ ] **Step 3: Implement changes in `gmd_helpers.py` and `gmd_harness.py`**

In `src/workagent/gmd_helpers.py`:
```python
DEFAULT_GMD_TIMEOUT_S = 1800
```

In `src/workagent/gmd_harness.py`:
- In `command_argv()`:
  ```python
  if no_tty:
      argv.extend(["--stream", "--json"])
      if not _has_flag(extras, "--strict-outcome"):
          argv.append("--strict-outcome")
  ```
  and deduplicate repeated `--continue` flags when building `extras`:
  ```python
  dedup_extras: list[str] = []
  seen_continue = False
  for arg in extras:
      if arg == "--continue":
          if seen_continue:
              continue
          seen_continue = True
      dedup_extras.append(arg)
  extras = dedup_extras
  ```
- In `session_file_flag()`:
  ```python
  chat_url = resolve_chat_url(path, metadata)
  return ["--chat-url", chat_url, "--continue"] if chat_url else []
  ```
- In `resume_argv()`:
  ```python
  if chat_url:
      return [binary, "ask", "--chat-url", chat_url, "--continue", *model_args]
  return [binary, "ask", "--continue", *model_args]
  ```
- In `classify_headless_result()`, add before `if exit_code in _NON_RETRYABLE_EXITS:`:
  ```python
  if exit_code == 9:
      summary = _format_done_text(last_done) if last_done else _err_reason("gmd reported outcome=blocked")
      return {
          "verdict": "WAITING_USER_RESPONSE",
          "retryable": False,
          "reason": "gmd exited 9 (outcome=blocked)",
          "summary": summary,
      }

  if exit_code == 10:
      summary = _format_done_text(last_done) if last_done else _err_reason("gmd reported outcome=failed")
      return {
          "verdict": "INCOMPLETE_OR_FAILED_JOB",
          "retryable": False,
          "reason": "gmd exited 10 (outcome=failed)",
          "summary": summary,
      }
  ```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_gmd_harness.py -q`
Expected: PASS (update any existing test in `tests/test_gmd_harness.py` asserting `900` or old `session_file_flag` without `--continue`).

- [ ] **Step 5: Commit**

```bash
git add src/workagent/gmd_helpers.py src/workagent/gmd_harness.py tests/test_gmd_harness.py
git commit -m "[269] Adopt 1800s default timeout, --strict-outcome, and --chat-url --continue"
```

---

### Task 2: Mid-Flight `task` Event Tracking & `SIGTERM` Cancel Defense-in-Depth

**Files:**
- Modify: `src/workagent/gmd_harness.py:165-253`
- Test: `tests/test_gmd_harness.py`

**Interfaces:**
- Consumes: `start` and `task` NDJSON events from `gmd ask --stream --json`.
- Produces: updated `task_id` tracking on `task` events + main-thread-only `SIGTERM` handler cancelling active `task_id` before exiting `143`.

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_gmd_harness.py`:
```python
def test_launch_tracks_retry_task_event_and_cancels_latest_task_on_interrupt(monkeypatch, tmp_path):
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gmd" if name == "gmd" else None)
    cancelled: list[str] = []
    monkeypatch.setattr(
        "workagent.gmd_harness._cancel_task_best_effort",
        lambda binary, tid, env: cancelled.append(tid),
    )
    monkeypatch.setattr("workagent.gmd_harness._kill_process_group", lambda proc: None)

    class _StreamInterrupt:
        def __iter__(self):
            yield json.dumps({"type": "start", "profile": "work", "model": "Neon", "task_id": "t-first"}) + "\n"
            yield json.dumps({"type": "task", "task_id": "t-retry", "attempt": 1}) + "\n"
            raise KeyboardInterrupt()

    class _FakeProc:
        pid = 12345
        stdout = _StreamInterrupt()
        stderr = io.StringIO("")
        def wait(self, timeout=None): return 130

    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: _FakeProc())
    h = GmdHarness()
    with pytest.raises(KeyboardInterrupt):
        h.launch("hi", str(tmp_path), no_tty=True)
    assert cancelled == ["t-retry"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_gmd_harness.py -k "tracks_retry_task_event" -q`
Expected: FAIL (`cancelled == ['t-first']` instead of `['t-retry']`).

- [ ] **Step 3: Implement `task` event handling and scoped `SIGTERM` handler in `gmd_harness.py`**

In `src/workagent/gmd_harness.py`:
- Add `import signal` and internal `class _SigTerm(BaseException): pass`.
- In `launch()` event loop, add:
  ```python
  elif ev_type == "task":
      tid = ev.get("task_id")
      if isinstance(tid, str) and tid.strip():
          task_id = tid.strip()
  ```
- Around the `proc` read/wait `try:` block, install a main-thread-only `SIGTERM` handler raising `_SigTerm()`, restore it in `finally:`, and catch `_SigTerm`:
  ```python
  except _SigTerm:
      _kill_process_group(proc)
      _cancel_task_best_effort(binary, task_id, merged)
      raise SystemExit(143)
  ```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_gmd_harness.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/workagent/gmd_harness.py tests/test_gmd_harness.py
git commit -m "[269] Track retry task events and cancel active task on SIGTERM"
```

---

### Task 3: Dynamic Model Discovery via `gmd models --json` (with `profile list` Fallback)

**Files:**
- Modify: `src/workagent/gmd_harness.py:419-488`
- Test: `tests/test_gmd_harness.py`

**Interfaces:**
- Consumes: `gmd models --json [--profile NAME]` and fallback `gmd profile list --json`.
- Produces: `GmdHarness.discover_options(env_file=None) -> HarnessOptions`.

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_gmd_harness.py`:
```python
def test_discover_options_prefers_gmd_models_json(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gmd" if name == "gmd" else None)
    monkeypatch.setenv("WORKAGENT_GMD_PROFILE", "work")
    calls: list[list[str]] = []

    def _fake_run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(
            argv,
            0,
            stdout=json.dumps({
                "profile": "work",
                "default_model": "Pro",
                "models": [
                    {"id": "Pro", "name": "Pro", "default": True, "source": "profile"},
                    {"id": "Neon", "name": "Neon", "default": False, "source": "builtin"},
                ],
            }),
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", _fake_run)
    opts = GmdHarness().discover_options()
    assert calls == [["gmd", "models", "--json", "--profile", "work"]]
    assert opts.current_model == "Pro"
    assert [m["id"] for m in opts.models] == ["Pro", "Neon"]


def test_discover_options_falls_back_to_profile_list_on_exit_2(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/gmd" if name == "gmd" else None)
    monkeypatch.delenv("WORKAGENT_GMD_PROFILE", raising=False)

    def _fake_run(argv, **kwargs):
        if argv[1] == "models":
            return subprocess.CompletedProcess(argv, 2, stdout="", stderr="No such command 'models'")
        return subprocess.CompletedProcess(
            argv,
            0,
            stdout=json.dumps([
                {"name": "free1", "default": False, "enabled": True, "default_model": "Flash"},
                {"name": "work", "default": True, "enabled": True, "default_model": "Pro"},
            ]),
            stderr="",
        )

    monkeypatch.setattr(subprocess, "run", _fake_run)
    opts = GmdHarness().discover_options()
    assert opts.current_model == "Pro"
    assert any(m["id"] == "Flash" for m in opts.models)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_gmd_harness.py -k "discover_options_prefers or falls_back_to_profile_list" -q`
Expected: FAIL.

- [ ] **Step 3: Implement `discover_options()` with `gmd models --json` + fallback**

In `src/workagent/gmd_harness.py`:
- Refactor existing `profile list --json` logic into `_discover_options_from_profiles(binary, merged_env, probe_timeout)` and also check `prof.get("default") is True` to pick `current_model` when `WORKAGENT_GMD_PROFILE` is unset.
- In `discover_options()`, run `[binary, "models", "--json", *(["--profile", target_profile] if target_profile else [])]`:
  - On `returncode == 0`: parse `payload.get("models")` and `payload.get("default_model")`, build `HarnessOptions`.
  - On `returncode == 2`: call `_discover_options_from_profiles(...)`.
  - Otherwise raise `HarnessError(...)`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_gmd_harness.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/workagent/gmd_harness.py tests/test_gmd_harness.py
git commit -m "[269] Query gmd models --json in discover_options with profile list fallback"
```

---

### Task 4: Backend `GET /api/runs/{run_id}` `chat_url` & `gmd_result` Enrichment

**Files:**
- Modify: `src/workagent/gmd_helpers.py`
- Modify: `src/workagent/web_runs_routes.py:662-705`
- Create: `tests/test_web_runs_gmd.py`

**Interfaces:**
- Produces in `workagent.gmd_helpers`: `extract_gmd_run_details(session_file: str | None, metadata: dict | None = None) -> tuple[str, dict | None]`.
- Produces on `GET /api/runs/{run_id}` (when `harness_name == "gmd"`): `chat_url: str | None`, `gmd_result: dict | None`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_web_runs_gmd.py`:
```python
"""Tests for Gemini Web `chat_url` and `gmd_result` enrichment on GET /api/runs/{id}."""

from __future__ import annotations

import json
from pathlib import Path

from workagent.gmd_helpers import extract_gmd_run_details


def test_extract_gmd_run_details_parses_done_event_and_validates_url(tmp_path: Path) -> None:
    transcript = tmp_path / "run.jsonl"
    transcript.write_text(
        json.dumps({"type": "start", "task_id": "t1"}) + "\n"
        + json.dumps({
            "type": "done",
            "status": "ok",
            "outcome": "completed",
            "summary": "Updated parser",
            "changed_files": ["src/a.py", "tests/test_a.py"],
            "commands_run": ["pytest -q"],
            "chat_url": "https://gemini.google.com/app/xyz",
            "task_id": "t1",
        }) + "\n",
        encoding="utf-8",
    )
    url, res = extract_gmd_run_details(str(transcript), metadata={})
    assert url == "https://gemini.google.com/app/xyz"
    assert res == {
        "outcome": "completed",
        "status": "ok",
        "summary": "Updated parser",
        "changed_files": ["src/a.py", "tests/test_a.py"],
        "commands_run": ["pytest -q"],
        "task_id": "t1",
    }


def test_extract_gmd_run_details_rejects_non_http_url() -> None:
    url, res = extract_gmd_run_details(None, metadata={"chat_url": "javascript:alert(1)"})
    assert url == ""
    assert res is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_web_runs_gmd.py -q`
Expected: FAIL (`ImportError: cannot import name 'extract_gmd_run_details'`).

- [ ] **Step 3: Implement `extract_gmd_run_details()` and wire into `get_run()`**

In `src/workagent/gmd_helpers.py`:
```python
def extract_gmd_run_details(
    session_file: str | None,
    metadata: dict | None = None,
) -> tuple[str, dict | None]:
    """Return `(chat_url, gmd_result)` for a Gemini Web run."""
    chat_url = resolve_chat_url(session_file, metadata)
    last_done, _ = read_last_gmd_events(session_file)
    if not isinstance(last_done, dict):
        return chat_url, None
    gmd_result = {
        "outcome": str(last_done.get("outcome") or ""),
        "status": str(last_done.get("status") or ""),
        "summary": str(last_done.get("summary") or last_done.get("response") or ""),
        "changed_files": [str(x) for x in (last_done.get("changed_files") or []) if str(x).strip()],
        "commands_run": [str(x) for x in (last_done.get("commands_run") or []) if str(x).strip()],
        "task_id": str(last_done.get("task_id") or ""),
    }
    return chat_url, gmd_result
```

In `src/workagent/web_runs_routes.py`, add helper `_attach_gmd_details(out: dict, metadata: dict | None) -> None`:
```python
def _attach_gmd_details(out: dict, metadata: dict | None) -> None:
    if out.get("harness_name") != "gmd":
        return
    from .gmd_helpers import extract_gmd_run_details

    chat_url, gmd_result = extract_gmd_run_details(str(out.get("session_file") or ""), metadata)
    out["chat_url"] = chat_url or None
    out["gmd_result"] = gmd_result
```
Call `_attach_gmd_details(out, row.get("metadata"))` on the persisted branch of `get_run()`, and on the live branch look up `meta = (_sq.get_run(db, db_id, include_deleted_worktrees=True) or {}).get("metadata")` when `db_id` is set and call `_attach_gmd_details(out, meta)`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_web_runs_gmd.py tests/test_webapp_runs.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/workagent/gmd_helpers.py src/workagent/web_runs_routes.py tests/test_web_runs_gmd.py
git commit -m "[269] Expose chat_url and gmd_result on GET /api/runs/{run_id}"
```

---

### Task 5: Frontend `GmdSummaryCard` & `RunDetail` Gemini Web UX Polish

**Files:**
- Modify: `web/src/lib/api.ts:520-527`
- Create: `web/src/components/GmdSummaryCard.tsx`
- Modify: `web/src/pages/RunDetail.tsx:5, 203-222, 303-350, 428-474`
- Create: `web/src/components/GmdSummaryCard.test.tsx`
- Modify: `web/src/pages/RunDetail.test.tsx`

**Interfaces:**
- Produces in `web/src/lib/api.ts`: `GmdResult` interface, `RunDetail.chat_url?: string | null`, `RunDetail.gmd_result?: GmdResult | null`.
- Produces in `web/src/components/GmdSummaryCard.tsx`: `GmdSummaryCard({ result }: { result: GmdResult })`.

- [ ] **Step 1: Write the failing tests**

Create `web/src/components/GmdSummaryCard.test.tsx`:
```tsx
import { cleanup, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it } from "vitest"
import { GmdSummaryCard } from "./GmdSummaryCard"

describe("GmdSummaryCard", () => {
  afterEach(() => cleanup())

  it("renders outcome, summary, changed_files, and commands_run", () => {
    render(
      <GmdSummaryCard
        result={{
          outcome: "completed",
          status: "ok",
          summary: "Fixed the timeout handling.",
          changed_files: ["src/a.py", "tests/test_a.py"],
          commands_run: ["pytest -q"],
          task_id: "task-42",
        }}
      />,
    )
    expect(screen.getByText("Gemini Web Result")).toBeInTheDocument()
    expect(screen.getByText("completed")).toBeInTheDocument()
    expect(screen.getByText("Fixed the timeout handling.")).toBeInTheDocument()
    expect(screen.getByText("src/a.py")).toBeInTheDocument()
    expect(screen.getByText("pytest -q")).toBeInTheDocument()
    expect(screen.getByText("task-42")).toBeInTheDocument()
  })

  it("hides empty changed_files and commands_run sections", () => {
    render(
      <GmdSummaryCard
        result={{
          outcome: "blocked",
          status: "ok",
          summary: "Need credentials",
          changed_files: [],
          commands_run: [],
          task_id: "",
        }}
      />,
    )
    expect(screen.getByText("blocked")).toBeInTheDocument()
    expect(screen.queryByText(/Changed files/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/Commands run/i)).not.toBeInTheDocument()
  })
})
```

Add to `web/src/pages/RunDetail.test.tsx`:
```tsx
describe("RunDetail Gemini Web UX polish (issue #269)", () => {
  afterEach(() => cleanup())

  it("renders Open in Gemini Web link and GmdSummaryCard for valid https chat_url", () => {
    mockRunData.current = {
      id: "run-269",
      command: "start",
      args: ["269"],
      state: "succeeded",
      exit_code: 0,
      truncated: false,
      created: 1_760_000_000,
      target: "start:269",
      session_file: "/tmp/run.jsonl",
      transcript_ready: true,
      session_type: "start",
      worktree: "/tmp/wt",
      harness_name: "gmd",
      last_seq: 1,
      lines: [],
      chat_url: "https://gemini.google.com/app/abc",
      gmd_result: {
        outcome: "completed",
        status: "ok",
        summary: "All checks passed",
        changed_files: ["src/a.py"],
        commands_run: ["pytest -q"],
        task_id: "t-1",
      },
    }
    renderRunDetail()
    const link = screen.getByRole("link", { name: /Open in Gemini Web/i })
    expect(link).toHaveAttribute("href", "https://gemini.google.com/app/abc")
    expect(link).toHaveAttribute("target", "_blank")
    expect(link).toHaveAttribute("rel", "noopener noreferrer")
    expect(screen.getByText("Gemini Web Result")).toBeInTheDocument()
    expect(screen.getByText("All checks passed")).toBeInTheDocument()
  })

  it("omits Open in Gemini Web link for non-http chat_url", () => {
    mockRunData.current = {
      id: "run-269-bad",
      command: "start",
      args: ["269"],
      state: "succeeded",
      exit_code: 0,
      truncated: false,
      created: 1_760_000_000,
      target: "start:269",
      session_file: "",
      transcript_ready: false,
      session_type: "start",
      worktree: "/tmp/wt",
      harness_name: "gmd",
      last_seq: 0,
      lines: [],
      chat_url: "javascript:alert(1)",
      gmd_result: null,
    }
    renderRunDetail()
    expect(screen.queryByRole("link", { name: /Open in Gemini Web/i })).not.toBeInTheDocument()
  })
})
```

- [ ] **Step 2: Run frontend tests to verify they fail**

Run: `cd web && npm test -- --run src/components/GmdSummaryCard.test.tsx src/pages/RunDetail.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Implement `api.ts`, `GmdSummaryCard.tsx`, and `RunDetail.tsx` updates**

In `web/src/lib/api.ts`:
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
  /** Child worker run summaries spawned by this run (e.g. orchestrator runs). */
  spawned_runs?: SpawnedRunSummary[]
  /** Gemini Web chat URL (when harness_name === "gmd"). */
  chat_url?: string | null
  /** Structured Gemini Web completion report (when harness_name === "gmd"). */
  gmd_result?: GmdResult | null
}
```

Create `web/src/components/GmdSummaryCard.tsx`:
```tsx
import type { GmdResult } from "@/lib/api"
import { Badge } from "@/components/ui/badge"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"

function outcomeVariant(outcome: string): "secondary" | "outline" | "destructive" {
  const norm = outcome.trim().toLowerCase()
  if (norm === "failed") return "destructive"
  if (norm === "blocked") return "outline"
  return "secondary"
}

export function GmdSummaryCard({ result }: { result: GmdResult }) {
  return (
    <Card className="mb-4">
      <CardHeader className="pb-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <CardTitle className="text-base">Gemini Web Result</CardTitle>
            {result.outcome ? (
              <Badge variant={outcomeVariant(result.outcome)}>{result.outcome}</Badge>
            ) : null}
            {result.status && result.status !== "ok" ? (
              <Badge variant="outline">{result.status}</Badge>
            ) : null}
          </div>
          {result.task_id ? (
            <span className="font-mono text-xs text-muted-foreground">{result.task_id}</span>
          ) : null}
        </div>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        {result.summary ? (
          <p className="whitespace-pre-wrap text-foreground">{result.summary}</p>
        ) : null}
        {result.changed_files.length > 0 ? (
          <div>
            <div className="mb-1 text-xs font-medium text-muted-foreground">Changed files</div>
            <div className="flex flex-wrap gap-1.5">
              {result.changed_files.map((file) => (
                <Badge key={file} variant="outline" className="font-mono text-xs">
                  {file}
                </Badge>
              ))}
            </div>
          </div>
        ) : null}
        {result.commands_run.length > 0 ? (
          <div>
            <div className="mb-1 text-xs font-medium text-muted-foreground">Commands run</div>
            <ul className="space-y-1 font-mono text-xs text-muted-foreground">
              {result.commands_run.map((cmd, idx) => (
                <li key={`${idx}-${cmd}`} className="rounded bg-muted/50 px-2 py-1">
                  {cmd}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </CardContent>
    </Card>
  )
}
```

In `web/src/pages/RunDetail.tsx`:
- Import `ExternalLink` from `@/components/ui/icon` and `GmdSummaryCard` from `@/components/GmdSummaryCard`.
- Helper `const safeChatUrl = run.chat_url && /^https?:\/\//i.test(run.chat_url) ? run.chat_url : null`.
- In `PageHeader` `actions`, render:
  ```tsx
  {safeChatUrl ? (
    <Button variant="outline" size="sm" asChild>
      <a href={safeChatUrl} target="_blank" rel="noopener noreferrer">
        <ExternalLink aria-hidden /> Open in Gemini Web
      </a>
    </Button>
  ) : null}
  ```
- Above the log viewer, render `{run.gmd_result ? <GmdSummaryCard result={run.gmd_result} /> : null}`.
- In the SSE state-change `useEffect`, when `sse.state !== "running"`, also call `void qc.invalidateQueries({ queryKey: queryKeys.run(runId) })`.

- [ ] **Step 4: Run frontend tests and build**

Run: `cd web && npm test -- --run src/components/GmdSummaryCard.test.tsx src/pages/RunDetail.test.tsx && npm run build`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/src/lib/api.ts web/src/components/GmdSummaryCard.tsx web/src/components/GmdSummaryCard.test.tsx web/src/pages/RunDetail.tsx web/src/pages/RunDetail.test.tsx
git commit -m "[269] Render Gemini Web chat link and structured result summary in RunDetail"
```

---

### Task 6: Docs, Changelog, and Full Verification

**Files:**
- Modify: `docs/API_CONTRACT.md`
- Modify: `docs/FEATURE_INVENTORY.md`
- Modify: `CHANGELOG.md`

- [ ] **Step 1: Update docs and changelog**
  - Document `chat_url` and `gmd_result` optional fields on `GET /api/runs/{run_id}` in `docs/API_CONTRACT.md`.
  - Update `docs/FEATURE_INVENTORY.md` with dynamic `gmd models` discovery, `--strict-outcome`, `--chat-url --continue`, and `RunDetail` Gemini Web summary card.
  - Append one line to `CHANGELOG.md` (<=150 chars, ending with `[269]`):
    `- Adopt gemdelegate orchestration hooks (30m timeout, strict outcomes, dynamic models) and add Gemini Web link/summary to RunDetail [269]`

- [ ] **Step 2: Run full backend and frontend verification**

Run: `pytest -q && (cd web && npm test -- --run && npm run build)`
Expected: PASS.

- [ ] **Step 3: Commit**

```bash
git add docs/API_CONTRACT.md docs/FEATURE_INVENTORY.md CHANGELOG.md
git commit -m "[269] Update API contract, feature inventory, and CHANGELOG"
```
