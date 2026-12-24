# Rollback Action and Flow Step Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a `rollback` action (gitsmith wrapper, CLI command group, REST API, Web UI modal + entry points) and a `rollback` flow step (`on_failure` and `always` modes) for release-able repositories.

**Architecture:** Extend `src/workagent/gitsmith.py` with JSON-parsing wrappers around `gitsmith rollback refs|apply|status` and share `.release.lock` between `release` and `rollback apply`. Store optional per-repo defaults (`rollback_var`, `rollback_workflow`, `rollback_ref_kind`) in SQLite `repos`. Expose `workagent rollback apply|refs|status` in `src/workagent/cli_rollback.py`, integrate `"rollback"` as a deterministic sequential-only flow step in `store_flows.py`/`cli_flow_steps.py`/`cli_flow_run.py`, mirror flags in `web_args.py` with two read-only endpoints in `webapp.py`, and add `RollbackDialog.tsx` plus entry points in `ReleaseCard.tsx`, `Repos.tsx`, and the Flow UI.

**Tech Stack:** Python >=3.10, Typer, SQLite (WAL), FastAPI, pytest, React 18, TypeScript (strict), Vitest, Testing Library, ESLint, Vite (`npm`).

**Spec:** `docs/superpowers/specs/2026-12-25-rollback-action-and-flow-step-design.md`

## Global Constraints

- Python `>=3.10` via `uv`; stdout = data only, all logs/prompts/errors → stderr; exit codes `0` ok, `1` error, `2` usage/needs-human, `130` interrupted.
- New source files stay `<=~500` lines (`src/workagent/cli_rollback.py`, `web/src/components/RollbackDialog.tsx`).
- `tests/test_webapp_data.py::test_specs_mirror_cli_flags` must pass with zero drift between Typer flags and `src/workagent/web_args.py`.
- `tests/test_cli_help.py` must pass (root `<=120` lines / `<=12000` chars; group `<=80` lines / `<=6500` chars; leaf `<=55` lines / `<=4500` chars; closed safety tags).
- Test isolation mandatory: `tests/conftest.py` redirects `WORKAGENT_CONFIG_DIR` to `tmp_path`; never touch real `~/.config/workagent/`.
- Frontend uses `npm` only (`npm test`, `npm run lint`, `npm run build`), TS strict (`noUnusedLocals`/`noUnusedParams`).
- `CHANGELOG.md` is append-only under `## Unreleased`: `- Add rollback action and flow step for release-able repos via gitsmith [362]`.

## Review Focus

1. `gitsmith rollback` returning non-JSON or unexpected JSON shape (dict instead of list for `refs`/`status`, or list instead of dict for `apply`) → raises clean `HarnessError`, never `AttributeError`/`KeyError`. *(Pinned in Task 1)*
2. `workagent rollback apply` called on a repo without `release_branch` or non-TTY without `--yes`/`--dry-run` → exits 2 before touching `.release.lock` or `gitsmith`. *(Pinned in Task 3)*
3. `--wait` polling when `pipeline_id` is empty/missing or when `gitsmith rollback status` transiently returns an empty list before the new pipeline appears → keeps polling until timeout, handles `passed`/`success` → 0 and `failed`/`canceled`/`cancelled`/timeout → 1, and always updates the `runs` row. *(Pinned in Task 3)*
4. `on_failure` rollback flow step when `release` fails BEFORE producing `last_release.old_tip` (and no explicit `config.ref` is configured) → fails cleanly with actionable exit-2 message without crashing the flow engine, keeping flow `failed`. *(Pinned in Task 4)*
5. Web UI `RollbackDialog` when a repo has no tags yet (empty `refs` list) or `GET .../rollback/status` fails → still allows switching to Commits or `--raw` mode and shows inline error feedback without crashing the dialog. *(Pinned in Task 6)*

---

### Task 1: `gitsmith` rollback wrappers & shared `.release.lock`

**Files:**
- Modify: `src/workagent/gitsmith.py` (append after `cleanup_worktree`)
- Modify: `src/workagent/release_lock.py:36`
- Test: `tests/test_gitsmith_rollback.py`

**Interfaces:**
- Consumes: `gitsmith.require_gitsmith()`, `errors.run_cmd`, `errors.HarnessError`
- Produces:
  - `gitsmith.rollback_refs(repo: Path, *, kind: str = "tags", limit: int = 20, provider: str | None = None) -> list[dict]`
  - `gitsmith.rollback_apply(repo: Path, ref: str, *, branch: str, var: str | None = None, remote: str | None = None, provider: str | None = None, workflow: str | None = None, raw: bool = False, dry_run: bool = False, yes: bool = False) -> dict`
  - `gitsmith.rollback_status(repo: Path, *, branch: str, var: str | None = None, limit: int = 5, remote: str | None = None, provider: str | None = None) -> list[dict]`
  - `release_lock.held_lock(path: Path)` raises `HarnessError(f"release/rollback already running for {name}", exit_code=1)`

- [ ] **Step 1: Write the failing test**

Create `tests/test_gitsmith_rollback.py`:

```python
from __future__ import annotations

import json
from pathlib import Path
import pytest

from workagent import gitsmith, release_lock
from workagent.errors import HarnessError


def test_rollback_refs_builds_args_and_parses_list(monkeypatch, tmp_path):
    seen: list[tuple[tuple, dict]] = []
    payload = [{"kind": "tags", "ref": "v1.2.3", "sha": "abc123", "date": "2026-12-01", "subject": "rel"}]

    monkeypatch.setattr(gitsmith, "require_gitsmith", lambda: "gitsmith")

    def fake_run_cmd(*args, **kwargs):
        seen.append((args, kwargs))
        return json.dumps(payload)

    monkeypatch.setattr(gitsmith, "run_cmd", fake_run_cmd)
    out = gitsmith.rollback_refs(tmp_path, kind="tags", limit=10, provider="gitlab")
    assert out == payload
    assert seen[0][0] == (
        "gitsmith", "rollback", "refs",
        "--repo", str(tmp_path),
        "--kind", "tags",
        "--limit", "10",
        "--provider", "gitlab",
        "--json",
    )
    assert seen[0][1]["cwd"] == tmp_path


def test_rollback_apply_builds_args_and_parses_dict(monkeypatch, tmp_path):
    seen: list[tuple[tuple, dict]] = []
    payload = {"status": "triggered", "dry_run": False, "pipeline_id": 42, "target_ref": "v1.0.0"}

    monkeypatch.setattr(gitsmith, "require_gitsmith", lambda: "gitsmith")

    def fake_run_cmd(*args, **kwargs):
        seen.append((args, kwargs))
        return json.dumps(payload)

    monkeypatch.setattr(gitsmith, "run_cmd", fake_run_cmd)
    out = gitsmith.rollback_apply(
        tmp_path, "v1.0.0", branch="master", var="CUSTOM_VER",
        remote="origin", provider="github", workflow="rollback.yml",
        raw=True, dry_run=True, yes=False,
    )
    assert out == payload
    assert seen[0][0] == (
        "gitsmith", "rollback", "apply", "v1.0.0",
        "--repo", str(tmp_path),
        "--branch", "master",
        "--var", "CUSTOM_VER",
        "--remote", "origin",
        "--provider", "github",
        "--workflow", "rollback.yml",
        "--raw",
        "--dry-run",
        "--json",
    )


def test_rollback_status_builds_args_and_parses_list(monkeypatch, tmp_path):
    seen: list[tuple[tuple, dict]] = []
    payload = [{"pipeline_id": 42, "status": "success", "branch": "master", "rollback_version": "v1.0.0"}]

    monkeypatch.setattr(gitsmith, "require_gitsmith", lambda: "gitsmith")

    def fake_run_cmd(*args, **kwargs):
        seen.append((args, kwargs))
        return json.dumps(payload)

    monkeypatch.setattr(gitsmith, "run_cmd", fake_run_cmd)
    out = gitsmith.rollback_status(tmp_path, branch="master", var="ROLLBACK_VERSION", limit=5)
    assert out == payload
    assert "--branch" in seen[0][0] and "master" in seen[0][0]
    assert "--var" in seen[0][0] and "ROLLBACK_VERSION" in seen[0][0]


@pytest.mark.parametrize("raw_out", ["not-json", json.dumps({"unexpected": True})])
def test_rollback_refs_rejects_bad_json_or_shape(monkeypatch, tmp_path, raw_out):
    monkeypatch.setattr(gitsmith, "require_gitsmith", lambda: "gitsmith")
    monkeypatch.setattr(gitsmith, "run_cmd", lambda *a, **kw: raw_out)
    with pytest.raises(HarnessError, match="gitsmith"):
        gitsmith.rollback_refs(tmp_path)


@pytest.mark.parametrize("raw_out", ["not-json", json.dumps([{"bad": True}])])
def test_rollback_apply_rejects_bad_json_or_shape(monkeypatch, tmp_path, raw_out):
    monkeypatch.setattr(gitsmith, "require_gitsmith", lambda: "gitsmith")
    monkeypatch.setattr(gitsmith, "run_cmd", lambda *a, **kw: raw_out)
    with pytest.raises(HarnessError, match="gitsmith"):
        gitsmith.rollback_apply(tmp_path, "v1.0.0", branch="master", dry_run=True)


def test_rollback_status_rejects_dict_shape(monkeypatch, tmp_path):
    monkeypatch.setattr(gitsmith, "require_gitsmith", lambda: "gitsmith")
    monkeypatch.setattr(gitsmith, "run_cmd", lambda *a, **kw: json.dumps({"status": "ok"}))
    with pytest.raises(HarnessError, match="gitsmith"):
        gitsmith.rollback_status(tmp_path, branch="master")


def test_release_lock_contention_message_mentions_rollback(tmp_path):
    lp = release_lock.lock_path(str(tmp_path), "my-svc")
    with release_lock.held_lock(lp):
        with pytest.raises(HarnessError, match="release/rollback already running for my-svc"):
            with release_lock.held_lock(lp):
                pass
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_gitsmith_rollback.py -v`
Expected: FAIL (`AttributeError: module 'workagent.gitsmith' has no attribute 'rollback_refs'`).

- [ ] **Step 3: Write minimal implementation**

In `src/workagent/gitsmith.py`, append:

```python
def _parse_gitsmith_json(out: str | None, expected_type: type, cmd_label: str):
    try:
        parsed = json.loads(out or "")
    except json.JSONDecodeError:
        raise HarnessError(f"cannot parse gitsmith {cmd_label} output: {out!r}")
    if not isinstance(parsed, expected_type):
        raise HarnessError(
            f"unexpected gitsmith {cmd_label} output type "
            f"(expected {expected_type.__name__}, got {type(parsed).__name__})"
        )
    return parsed


def rollback_refs(repo: Path, *, kind: str = "tags", limit: int = 20,
                  provider: str | None = None) -> list[dict]:
    """List rollback candidate refs via `gitsmith rollback refs --json`."""
    require_gitsmith()
    args = ["gitsmith", "rollback", "refs", "--repo", str(repo),
            "--kind", kind, "--limit", str(limit)]
    if provider:
        args += ["--provider", provider]
    args.append("--json")
    out = run_cmd(*args, cwd=repo)
    return _parse_gitsmith_json(out, list, "rollback refs")


def rollback_apply(repo: Path, ref: str, *, branch: str,
                   var: str | None = None, remote: str | None = None,
                   provider: str | None = None, workflow: str | None = None,
                   raw: bool = False, dry_run: bool = False,
                   yes: bool = False) -> dict:
    """Trigger (or preview) a branchless rollback via `gitsmith rollback apply --json`."""
    require_gitsmith()
    args = ["gitsmith", "rollback", "apply", ref,
            "--repo", str(repo), "--branch", branch]
    if var:
        args += ["--var", var]
    if remote:
        args += ["--remote", remote]
    if provider:
        args += ["--provider", provider]
    if workflow:
        args += ["--workflow", workflow]
    if raw:
        args.append("--raw")
    if dry_run:
        args.append("--dry-run")
    if yes:
        args.append("--yes")
    args.append("--json")
    out = run_cmd(*args, cwd=repo)
    return _parse_gitsmith_json(out, dict, "rollback apply")


def rollback_status(repo: Path, *, branch: str, var: str | None = None,
                    limit: int = 5, remote: str | None = None,
                    provider: str | None = None) -> list[dict]:
    """Inspect recent rollback pipelines via `gitsmith rollback status --json`."""
    require_gitsmith()
    args = ["gitsmith", "rollback", "status",
            "--repo", str(repo), "--branch", branch]
    if var:
        args += ["--var", var]
    args += ["--limit", str(limit)]
    if remote:
        args += ["--remote", remote]
    if provider:
        args += ["--provider", provider]
    args.append("--json")
    out = run_cmd(*args, cwd=repo)
    return _parse_gitsmith_json(out, list, "rollback status")
```

In `src/workagent/release_lock.py`, change:
```python
raise HarnessError(f"release already running for {name}", exit_code=1)
```
to:
```python
raise HarnessError(f"release/rollback already running for {name}", exit_code=1)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_gitsmith_rollback.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/workagent/gitsmith.py src/workagent/release_lock.py tests/test_gitsmith_rollback.py
git commit -m "[362] Add gitsmith rollback wrappers and shared lock message"
```

---

### Task 2: Per-repo rollback defaults (`store_sqlite.py`, `cli_manage.py`, `web_args.py`)

**Files:**
- Modify: `src/workagent/store_sqlite.py` (DDL `repos` table, idempotent migration `migrate_repos_rollback_defaults`, call from `init_db`, include in `load_repos` dict output)
- Modify: `src/workagent/cli_manage.py:112-220` (`repo_update` flags `--rollback-var`, `--rollback-workflow`, `--rollback-ref-kind`)
- Modify: `src/workagent/web_args.py` (`VAL_FLAGS["repo update"]`)
- Test: `tests/test_cli_repo_rollback_defaults.py`

**Interfaces:**
- Consumes: `store_sqlite.init_db`, `store.load_repos()`
- Produces:
  - `repos` table columns: `rollback_var TEXT NOT NULL DEFAULT ''`, `rollback_workflow TEXT NOT NULL DEFAULT ''`, `rollback_ref_kind TEXT NOT NULL DEFAULT 'tags'`
  - `store.load_repos()[name]` dict keys: `"rollback_var"`, `"rollback_workflow"`, `"rollback_ref_kind"`
  - CLI: `workagent repo update NAME --rollback-var X --rollback-workflow Y --rollback-ref-kind tags|commits`

- [ ] **Step 1: Write the failing test**

Create `tests/test_cli_repo_rollback_defaults.py`:

```python
from __future__ import annotations

import json
from typer.testing import CliRunner

from workagent import cli, store

runner = CliRunner()


def _seed_repo(tmp_path):
    repo_dir = tmp_path / "svc"
    repo_dir.mkdir()
    r = runner.invoke(
        cli.app,
        ["repo", "add", "--name", "svc", "--path", str(repo_dir),
         "--tracker", "github:acme/svc", "--no-fetch", "--release-branch", "master"],
    )
    assert r.exit_code == 0, r.output


def test_repo_update_sets_and_reads_rollback_defaults(isolated_config, tmp_path):
    _seed_repo(tmp_path)
    r = runner.invoke(
        cli.app,
        ["repo", "update", "svc",
         "--rollback-var", "DEPLOY_TAG",
         "--rollback-workflow", "rollback.yml",
         "--rollback-ref-kind", "commits",
         "--json"],
    )
    assert r.exit_code == 0, r.output
    data = json.loads(r.stdout)
    assert data["rollback_var"] == "DEPLOY_TAG"
    assert data["rollback_workflow"] == "rollback.yml"
    assert data["rollback_ref_kind"] == "commits"

    loaded = store.load_repos()["svc"]
    assert loaded["rollback_var"] == "DEPLOY_TAG"
    assert loaded["rollback_workflow"] == "rollback.yml"
    assert loaded["rollback_ref_kind"] == "commits"


def test_repo_update_rejects_invalid_rollback_ref_kind(isolated_config, tmp_path):
    _seed_repo(tmp_path)
    r = runner.invoke(
        cli.app,
        ["repo", "update", "svc", "--rollback-ref-kind", "branches"],
    )
    assert r.exit_code == 2
    assert "tags" in r.output and "commits" in r.output
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_cli_repo_rollback_defaults.py -v`
Expected: FAIL (`No such option: --rollback-var`).

- [ ] **Step 3: Write minimal implementation**

1. In `src/workagent/store_sqlite.py`:
   - Add to the `CREATE TABLE IF NOT EXISTS repos (...)` DDL:
     `rollback_var TEXT NOT NULL DEFAULT '', rollback_workflow TEXT NOT NULL DEFAULT '', rollback_ref_kind TEXT NOT NULL DEFAULT 'tags',`
   - Add an idempotent helper following the `migrate_repos_*` pattern (checking `PRAGMA table_info(repos)` and calling `ALTER TABLE repos ADD COLUMN ...` for each missing column) and call it inside `init_db` where existing `repos` column migrations run.
   - Include `rollback_var`, `rollback_workflow`, `rollback_ref_kind` (defaulting to `""`, `""`, `"tags"`) in the `repos` `SELECT` / dict conversion used by `store.load_repos()`.
2. In `src/workagent/cli_manage.py` (`repo_update`):
   - Add options:
     ```python
     rollback_var: Optional[str] = typer.Option(None, "--rollback-var", help="Default CI variable name for rollback (empty string clears to gitsmith default)."),
     rollback_workflow: Optional[str] = typer.Option(None, "--rollback-workflow", help="Default GitHub workflow file/id for rollback (empty string clears)."),
     rollback_ref_kind: Optional[str] = typer.Option(None, "--rollback-ref-kind", help="Default rollback ref picker kind: tags or commits."),
     ```
   - Validate `rollback_ref_kind is None or rollback_ref_kind in ("tags", "commits")` (else `_fail("invalid --rollback-ref-kind (use tags or commits)", EXIT_USAGE)`).
   - Include all three in the empty-update guard, the JSON-fallback branch, the SQLite `UPDATE repos SET ...` statements, and the `_print_result(...)` dict.
3. In `src/workagent/web_args.py`:
   - Add `"--rollback-var"`, `"--rollback-workflow"`, `"--rollback-ref-kind"` to `VAL_FLAGS["repo update"]`.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_cli_repo_rollback_defaults.py tests/test_webapp_data.py::test_specs_mirror_cli_flags -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/workagent/store_sqlite.py src/workagent/cli_manage.py src/workagent/web_args.py tests/test_cli_repo_rollback_defaults.py
git commit -m "[362] Add per-repo rollback defaults to repos schema and CLI"
```

---

### Task 3: `workagent rollback` CLI (`apply`, `refs`, `status`) + audit `runs` + `--wait` + help catalog

**Files:**
- Create: `src/workagent/cli_rollback.py`
- Modify: `src/workagent/cli.py` (register `cli_rollback`)
- Modify: `src/workagent/cli_help_catalog.py` (add `"rollback"` to `GROUP_META`)
- Modify: `src/workagent/cli_help_subcommands.py` (add `"rollback apply"`, `"rollback refs"`, `"rollback status"`)
- Test: `tests/test_cli_rollback.py`

**Interfaces:**
- Consumes: `gitsmith.rollback_refs`, `gitsmith.rollback_apply`, `gitsmith.rollback_status`, `release_lock.lock_path`, `release_lock.held_lock`, `repos.resolve_repo`, `store.load_repos`, `store_sqlite.insert_run`, `store_sqlite.update_run`, `store_sqlite.finish_run`, `pick.pick_one`
- Produces:
  - `rollback_app = typer.Typer(...)` registered as `"rollback"` on `cli_core.app`
  - `run_rollback_apply(repo: str, ref: str | None = None, *, var: str | None = None, workflow: str | None = None, raw: bool = False, remote: str | None = None, provider: str | None = None, kind: str | None = None, wait: bool = False, timeout: str = "15m", dry_run: bool = False, yes: bool = False, json_output: bool = False, allow_prompt: bool = True, flow_id: int | None = None, parent_run_id: int | None = None, step_index: int | None = None) -> dict`
  - Test seams: `cli_rollback._now = time.monotonic`, `cli_rollback._sleep = time.sleep`, `cli_rollback._POLL_INTERVAL_S = 5.0`

- [ ] **Step 1: Write the failing test**

Create `tests/test_cli_rollback.py`:

```python
from __future__ import annotations

import json
from pathlib import Path
from typer.testing import CliRunner

from workagent import cli, cli_rollback, gitsmith, release_lock, store, store_sqlite
from workagent.errors import HarnessError

runner = CliRunner()


def _seed_repo(tmp_path: Path, name: str = "svc", release_branch: str = "master", **extra) -> Path:
    repo_dir = tmp_path / name
    repo_dir.mkdir(exist_ok=True)
    args = [
        "repo", "add", "--name", name, "--path", str(repo_dir),
        "--tracker", f"github:acme/{name}", "--no-fetch",
        "--release-branch", release_branch,
    ]
    r = runner.invoke(cli.app, args)
    assert r.exit_code == 0, r.output
    if extra:
        upd = ["repo", "update", name]
        for k, v in extra.items():
            upd += [f"--{k.replace('_', '-')}", str(v)]
        r2 = runner.invoke(cli.app, upd)
        assert r2.exit_code == 0, r2.output
    return repo_dir


def test_rollback_apply_refuses_repo_without_release_branch(isolated_config, tmp_path, monkeypatch):
    _seed_repo(tmp_path, release_branch="")
    called = False
    monkeypatch.setattr(gitsmith, "rollback_apply", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should not call")))
    r = runner.invoke(cli.app, ["rollback", "apply", "svc", "v1.0.0", "--yes"])
    assert r.exit_code == 2
    assert "release_branch" in r.output or "release-branch" in r.output
    assert not called


def test_rollback_apply_non_tty_requires_yes_or_dry_run(isolated_config, tmp_path, monkeypatch):
    _seed_repo(tmp_path)
    monkeypatch.setattr(gitsmith, "rollback_apply", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should not call")))
    r = runner.invoke(cli.app, ["rollback", "apply", "svc", "v1.0.0"])
    assert r.exit_code == 2
    assert "--yes" in r.output and "--dry-run" in r.output


def test_rollback_apply_dry_run_skips_lock_and_runs_row(isolated_config, tmp_path, monkeypatch):
    _seed_repo(tmp_path)
    monkeypatch.setattr(
        gitsmith, "rollback_apply",
        lambda repo, ref, **kw: {
            "status": "dry_run", "dry_run": True, "provider": "gitlab",
            "repo": str(repo), "release_branch": kw["branch"], "target_ref": ref,
            "target_sha": "abc", "var_name": "ROLLBACK_VERSION", "raw": False,
        },
    )
    r = runner.invoke(cli.app, ["rollback", "apply", "svc", "v1.0.0", "--dry-run", "--json"])
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["dry_run"] is True
    db = store_sqlite.db_path()
    if db.exists():
        rows = store_sqlite.list_runs(db)
        assert [row for row in rows if row.get("session_type") == "rollback"] == []


def test_rollback_apply_records_repo_scoped_run_and_inherits_defaults(isolated_config, tmp_path, monkeypatch):
    _seed_repo(tmp_path, rollback_var="APP_ROLLBACK_VER", rollback_workflow="rb.yml")
    seen: dict = {}

    def fake_apply(repo, ref, **kw):
        seen.update(ref=ref, **kw)
        return {
            "status": "triggered", "dry_run": False, "provider": "github",
            "repo": str(repo), "release_branch": kw["branch"], "target_ref": ref,
            "target_sha": "deadbeef", "var_name": kw["var"], "raw": False,
            "pipeline_id": 99, "pipeline_status": "pending",
            "web_url": "https://example.com/runs/99",
        }

    monkeypatch.setattr(gitsmith, "rollback_apply", fake_apply)
    r = runner.invoke(cli.app, ["rollback", "apply", "svc", "v1.4.0", "--yes", "--json"])
    assert r.exit_code == 0, r.output
    assert seen["var"] == "APP_ROLLBACK_VER"
    assert seen["workflow"] == "rb.yml"
    assert seen["branch"] == "master"

    rows = [row for row in store_sqlite.list_runs(store_sqlite.db_path()) if row.get("session_type") == "rollback"]
    assert len(rows) == 1
    meta = rows[0]["metadata"]
    assert meta["pipeline_id"] == 99
    assert meta["target_ref"] == "v1.4.0"
    assert meta["web_url"] == "https://example.com/runs/99"
    assert rows[0]["state"] == "finished"
    assert rows[0]["exit_code"] == 0


def test_rollback_apply_respects_release_lock(isolated_config, tmp_path, monkeypatch):
    _seed_repo(tmp_path)
    from workagent import release_util
    lp = release_lock.lock_path(str(release_util.worktree_base()), "svc")
    monkeypatch.setattr(gitsmith, "rollback_apply", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("should not call")))
    with release_lock.held_lock(lp):
        r = runner.invoke(cli.app, ["rollback", "apply", "svc", "v1.0.0", "--yes"])
    assert r.exit_code == 1
    assert "release/rollback already running" in r.output


def test_rollback_apply_wait_handles_transient_empty_status_then_success(isolated_config, tmp_path, monkeypatch):
    _seed_repo(tmp_path)
    monkeypatch.setattr(
        gitsmith, "rollback_apply",
        lambda repo, ref, **kw: {
            "status": "triggered", "dry_run": False, "pipeline_id": "",
            "pipeline_status": "pending", "target_ref": ref, "target_sha": "abc",
            "release_branch": kw["branch"], "var_name": "ROLLBACK_VERSION", "raw": False,
        },
    )
    seq = iter([
        [],
        [{"pipeline_id": 77, "status": "running", "web_url": "https://ex/77"}],
        [{"pipeline_id": 77, "status": "passed", "web_url": "https://ex/77"}],
    ])
    monkeypatch.setattr(gitsmith, "rollback_status", lambda *a, **kw: next(seq))
    clock = {"t": 0.0}
    monkeypatch.setattr(cli_rollback, "_now", lambda: clock["t"])
    monkeypatch.setattr(cli_rollback, "_sleep", lambda s: clock.__setitem__("t", clock["t"] + s))

    r = runner.invoke(cli.app, ["rollback", "apply", "svc", "v1.0.0", "--yes", "--wait", "--timeout", "1m", "--json"])
    assert r.exit_code == 0, r.output
    data = json.loads(r.stdout)
    assert data["pipeline_status"] == "passed"
    assert data["pipeline_id"] == 77


def test_rollback_apply_wait_fails_on_canceled_and_updates_run_row(isolated_config, tmp_path, monkeypatch):
    _seed_repo(tmp_path)
    monkeypatch.setattr(
        gitsmith, "rollback_apply",
        lambda repo, ref, **kw: {
            "status": "triggered", "dry_run": False, "pipeline_id": 88,
            "pipeline_status": "running", "target_ref": ref, "target_sha": "abc",
            "release_branch": kw["branch"], "var_name": "ROLLBACK_VERSION", "raw": False,
        },
    )
    monkeypatch.setattr(
        gitsmith, "rollback_status",
        lambda *a, **kw: [{"pipeline_id": 88, "status": "canceled", "web_url": "https://ex/88"}],
    )
    monkeypatch.setattr(cli_rollback, "_sleep", lambda s: None)

    r = runner.invoke(cli.app, ["rollback", "apply", "svc", "v1.0.0", "--yes", "--wait", "--json"])
    assert r.exit_code == 1
    rows = [row for row in store_sqlite.list_runs(store_sqlite.db_path()) if row.get("session_type") == "rollback"]
    assert len(rows) == 1
    assert rows[0]["state"] == "failed"
    assert rows[0]["metadata"]["pipeline_status"] == "canceled"


def test_rollback_refs_and_status_commands(isolated_config, tmp_path, monkeypatch):
    _seed_repo(tmp_path, rollback_ref_kind="commits")
    monkeypatch.setattr(
        gitsmith, "rollback_refs",
        lambda repo, **kw: [{"kind": kw["kind"], "ref": "abc123", "sha": "abc123", "date": "2026-12-01", "subject": "fix"}],
    )
    monkeypatch.setattr(
        gitsmith, "rollback_status",
        lambda repo, **kw: [{"pipeline_id": 5, "status": "success", "branch": kw["branch"], "rollback_version": "v1.0.0", "web_url": "https://ex/5"}],
    )
    r_refs = runner.invoke(cli.app, ["rollback", "refs", "svc", "--json"])
    assert r_refs.exit_code == 0, r_refs.output
    assert json.loads(r_refs.stdout)[0]["kind"] == "commits"

    r_status = runner.invoke(cli.app, ["rollback", "status", "svc", "--json"])
    assert r_status.exit_code == 0, r_status.output
    assert json.loads(r_status.stdout)[0]["pipeline_id"] == 5
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_cli_rollback.py -v`
Expected: FAIL (`No such command 'rollback'`).

- [ ] **Step 3: Write minimal implementation**

Create `src/workagent/cli_rollback.py`:

```python
"""`rollback` command group: branchless release rollback via `gitsmith rollback`."""
from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Optional

import typer

from . import gitsmith, release_lock, release_util, repos, store
from .cli_core import (
    EXIT_GENERAL,
    EXIT_USAGE,
    _catch_harness_errors,
    _print_result,
    _print_rows,
    app,
    eprint,
)
from .errors import HarnessError

rollback_app = typer.Typer(help="Trigger and inspect branchless release rollbacks via gitsmith.")
app.add_typer(rollback_app, name="rollback")

_now = time.monotonic
_sleep = time.sleep
_POLL_INTERVAL_S = 5.0
_TERMINAL_OK = {"success", "passed", "succeeded"}
_TERMINAL_FAIL = {"failed", "failure", "canceled", "cancelled", "error"}


def _parse_timeout_s(raw: str) -> float:
    from .release_gates import parse_duration
    return float(parse_duration(raw or "15m"))


def _resolve_release_repo(repo_arg: str, *, require_release_branch: bool = True) -> tuple[str, Path, dict]:
    registry = store.load_repos()
    if repo_arg in registry:
        entry = registry[repo_arg]
        repo_path = Path(str(entry.get("path", "")))
        name = repo_arg
    else:
        repo_path = repos.resolve_repo(repo_arg, Path.cwd())
        name = repo_path.name
        entry = registry.get(name, {})
        for k, v in registry.items():
            try:
                if Path(str(v.get("path", ""))).resolve() == repo_path.resolve():
                    name, entry = k, v
                    break
            except OSError:
                continue
    release_branch = str(entry.get("release_branch", "") or "")
    if require_release_branch and not release_branch:
        raise HarnessError(
            f"repo {name!r} has no release_branch configured — run: "
            f"workagent repo update {name} --release-branch <branch>",
            exit_code=EXIT_USAGE,
        )
    return name, repo_path, entry


def _run_meta(name: str, release_branch: str, result: dict, target_ref: str,
              var_name: str, raw: bool) -> dict:
    return {
        "repo": name,
        "release_branch": release_branch,
        "target_ref": str(result.get("target_ref") or target_ref),
        "target_sha": str(result.get("target_sha") or ""),
        "var_name": str(result.get("var_name") or var_name),
        "raw": bool(result.get("raw", raw)),
        "pipeline_id": result.get("pipeline_id"),
        "pipeline_status": str(result.get("pipeline_status") or result.get("status") or ""),
        "web_url": str(result.get("web_url") or ""),
    }


def _poll_rollback_pipeline(
    repo_path: Path,
    release_branch: str,
    pipeline_id: object,
    *,
    var: str | None,
    remote: str | None,
    provider: str | None,
    timeout_s: float,
) -> dict:
    deadline = _now() + max(timeout_s, 0.0)
    want_id = str(pipeline_id) if pipeline_id not in (None, "") else ""
    while True:
        statuses = gitsmith.rollback_status(
            repo_path, branch=release_branch, var=var,
            limit=10, remote=remote, provider=provider,
        )
        matched = None
        if want_id:
            matched = next((s for s in statuses if str(s.get("pipeline_id", "")) == want_id), None)
        elif statuses:
            matched = statuses[0]
        if matched is not None:
            st = str(matched.get("status") or "").lower()
            if st in _TERMINAL_OK or st in _TERMINAL_FAIL:
                return matched
        if _now() >= deadline:
            return {"status": "timeout", "pipeline_id": pipeline_id or ""}
        _sleep(_POLL_INTERVAL_S)


def run_rollback_apply(
    repo: str,
    ref: str | None = None,
    *,
    var: str | None = None,
    workflow: str | None = None,
    raw: bool = False,
    remote: str | None = None,
    provider: str | None = None,
    kind: str | None = None,
    wait: bool = False,
    timeout: str = "15m",
    dry_run: bool = False,
    yes: bool = False,
    json_output: bool = False,
    allow_prompt: bool = True,
    flow_id: int | None = None,
    parent_run_id: int | None = None,
    step_index: int | None = None,
    skip_run_insert: bool = False,
) -> dict:
    """Apply (or dry-run preview) a branchless rollback for *repo*."""
    name, repo_path, entry = _resolve_release_repo(repo, require_release_branch=True)
    release_branch = str(entry.get("release_branch", "") or "")
    eff_var = var if var is not None else (str(entry.get("rollback_var") or "") or None)
    eff_workflow = workflow if workflow is not None else (str(entry.get("rollback_workflow") or "") or None)
    eff_kind = kind if kind is not None else (str(entry.get("rollback_ref_kind") or "tags"))
    if eff_kind not in ("tags", "commits"):
        raise HarnessError(f"invalid --kind {eff_kind!r}: use tags or commits", exit_code=EXIT_USAGE)

    target = (ref or "").strip()
    is_tty = allow_prompt and sys.stdin.isatty() and not json_output
    if not target:
        if not is_tty:
            raise HarnessError(
                "rollback apply requires <ref> in non-interactive mode",
                exit_code=EXIT_USAGE,
            )
        candidates = gitsmith.rollback_refs(repo_path, kind=eff_kind, provider=provider)
        if not candidates:
            raise HarnessError(f"no {eff_kind} found for {name}", exit_code=EXIT_USAGE)
        from . import pick
        labels = [f"{c.get('ref', '')}  {str(c.get('sha', ''))[:8]}  {c.get('subject', '')}" for c in candidates]
        idx = pick.pick_index(labels, prompt=f"Select rollback target ({eff_kind}) for {name}:")
        if idx is None:
            raise HarnessError("no rollback target selected", exit_code=EXIT_USAGE)
        target = str(candidates[idx].get("ref") or "")

    if dry_run:
        return gitsmith.rollback_apply(
            repo_path, target, branch=release_branch,
            var=eff_var, remote=remote, provider=provider,
            workflow=eff_workflow, raw=raw, dry_run=True, yes=False,
        )

    if not yes:
        if not is_tty:
            raise HarnessError(
                "non-interactive rollback requires --yes or --dry-run",
                exit_code=EXIT_USAGE,
            )
        confirm_msg = (
            f"Rollback {name} (branch={release_branch}) to {target!r}"
            f"{' [raw]' if raw else ''}"
            f"{f' via {eff_var}' if eff_var else ''}?"
        )
        if not typer.confirm(confirm_msg, err=True):
            raise HarnessError("rollback cancelled", exit_code=EXIT_USAGE)

    lock_p = release_lock.lock_path(str(release_util.worktree_base()), name)
    with release_lock.held_lock(lock_p):
        from . import store_sqlite as _sq
        rid = 0
        db = _sq.db_path()
        if not skip_run_insert:
            _sq.init_db(db)
            rid = _sq.insert_run(
                db, "rollback", ["apply", name, target], None,
                state="running", worktree_ref=None,
                initiator_command="rollback", session_type="rollback",
                metadata={
                    "repo": name, "release_branch": release_branch,
                    "target_ref": target, "var_name": eff_var or "ROLLBACK_VERSION",
                    "raw": raw,
                },
                flow_id=flow_id, parent_run_id=parent_run_id, step_index=step_index,
            )
        try:
            result = gitsmith.rollback_apply(
                repo_path, target, branch=release_branch,
                var=eff_var, remote=remote, provider=provider,
                workflow=eff_workflow, raw=raw, dry_run=False, yes=True,
            )
            meta = _run_meta(name, release_branch, result, target, eff_var or "ROLLBACK_VERSION", raw)
            if wait:
                timeout_s = _parse_timeout_s(timeout)
                final = _poll_rollback_pipeline(
                    repo_path, release_branch, result.get("pipeline_id"),
                    var=eff_var, remote=remote, provider=provider, timeout_s=timeout_s,
                )
                final_st = str(final.get("status") or "").lower()
                result["pipeline_status"] = final_st
                if final.get("pipeline_id"):
                    result["pipeline_id"] = final["pipeline_id"]
                if final.get("web_url"):
                    result["web_url"] = final["web_url"]
                meta = _run_meta(name, release_branch, result, target, eff_var or "ROLLBACK_VERSION", raw)
                if rid:
                    _sq.update_run(db, rid, metadata=meta)
                if final_st not in _TERMINAL_OK:
                    if rid:
                        _sq.finish_run(db, rid, "failed", exit_code=EXIT_GENERAL)
                    raise HarnessError(
                        f"rollback pipeline for {name} ended with status {final_st!r}",
                        exit_code=EXIT_GENERAL,
                    )
            if rid:
                _sq.update_run(db, rid, metadata=meta)
                _sq.finish_run(db, rid, "finished", exit_code=0)
            return result
        except BaseException:
            if rid:
                row = _sq.get_run(db, rid, include_deleted_worktrees=True)
                if row and row.get("state") == "running":
                    _sq.finish_run(db, rid, "failed", exit_code=EXIT_GENERAL)
            raise


@rollback_app.command("apply")
@_catch_harness_errors
def rollback_apply_cmd(
    repo: str = typer.Argument(..., help="Registered repo name or path."),
    ref: Optional[str] = typer.Argument(None, help="Target tag, commit SHA, or raw image tag."),
    var: Optional[str] = typer.Option(None, "--var", help="CI variable name override."),
    workflow: Optional[str] = typer.Option(None, "--workflow", help="GitHub workflow file/id override."),
    raw: bool = typer.Option(False, "--raw", help="Pass ref verbatim as a raw image/version tag."),
    remote: Optional[str] = typer.Option(None, "--remote", help="Git remote name."),
    provider: Optional[str] = typer.Option(None, "--provider", help="Provider override: github or gitlab."),
    kind: Optional[str] = typer.Option(None, "--kind", help="Ref kind for interactive picker: tags or commits."),
    wait: bool = typer.Option(False, "--wait/--no-wait", help="Poll rollback status until pipeline completes."),
    timeout: str = typer.Option("15m", "--timeout", help="Max wait duration when --wait is enabled."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Preview rollback payload without triggering."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation prompt."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Trigger a branchless rollback pipeline on the repo's release branch."""
    result = run_rollback_apply(
        repo, ref, var=var, workflow=workflow, raw=raw, remote=remote,
        provider=provider, kind=kind, wait=wait, timeout=timeout,
        dry_run=dry_run, yes=yes, json_output=json_output,
    )
    _print_result(result, json_output)


@rollback_app.command("refs")
@_catch_harness_errors
def rollback_refs_cmd(
    repo: str = typer.Argument(..., help="Registered repo name or path."),
    kind: Optional[str] = typer.Option(None, "--kind", help="Ref kind: tags or commits (defaults to repo config)."),
    limit: int = typer.Option(20, "--limit", help="Maximum number of refs to return."),
    provider: Optional[str] = typer.Option(None, "--provider", help="Provider override: github or gitlab."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """List tags or commits available as rollback targets."""
    _, repo_path, entry = _resolve_release_repo(repo, require_release_branch=False)
    eff_kind = kind if kind is not None else str(entry.get("rollback_ref_kind") or "tags")
    if eff_kind not in ("tags", "commits"):
        raise HarnessError(f"invalid --kind {eff_kind!r}: use tags or commits", exit_code=EXIT_USAGE)
    rows = gitsmith.rollback_refs(repo_path, kind=eff_kind, limit=limit, provider=provider)
    _print_rows(rows, json_output, False, ["kind", "ref", "sha", "date", "subject"], "Rollback refs", "(no refs)")


@rollback_app.command("status")
@_catch_harness_errors
def rollback_status_cmd(
    repo: str = typer.Argument(..., help="Registered repo name or path."),
    var: Optional[str] = typer.Option(None, "--var", help="CI variable name override."),
    limit: int = typer.Option(5, "--limit", help="Maximum number of pipeline rows to return."),
    remote: Optional[str] = typer.Option(None, "--remote", help="Git remote name."),
    provider: Optional[str] = typer.Option(None, "--provider", help="Provider override: github or gitlab."),
    json_output: bool = typer.Option(False, "--json", help="Output as JSON (stdout; logs go to stderr)."),
) -> None:
    """Inspect recent rollback pipelines on the repo's release branch."""
    _, repo_path, entry = _resolve_release_repo(repo, require_release_branch=True)
    release_branch = str(entry.get("release_branch", "") or "")
    eff_var = var if var is not None else (str(entry.get("rollback_var") or "") or None)
    rows = gitsmith.rollback_status(
        repo_path, branch=release_branch, var=eff_var,
        limit=limit, remote=remote, provider=provider,
    )
    _print_rows(
        rows, json_output, False,
        ["pipeline_id", "status", "source", "branch", "rollback_version", "created_at", "web_url"],
        "Rollback status", "(no rollback pipelines)",
    )
```

Note on `pick.py`: before writing `cli_rollback.py`, check the exact picker function name in `src/workagent/pick.py` and call it directly.

Then:
- Import `from . import cli_rollback  # noqa: F401  (registers `rollback`)` in `src/workagent/cli.py`.
- Add `"rollback": GroupMeta("Trigger and inspect branchless release rollbacks via gitsmith.", "rollback refs <repo> -> rollback apply <repo> <ref> --dry-run -> rollback status <repo>")` to `GROUP_META` in `src/workagent/cli_help_catalog.py`.
- Add `"rollback apply"` (`mutates-remote`), `"rollback refs"` (`read-only`), and `"rollback status"` (`read-only`) to `src/workagent/cli_help_subcommands.py`.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_cli_rollback.py tests/test_cli_help.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/workagent/cli_rollback.py src/workagent/cli.py src/workagent/cli_help_catalog.py src/workagent/cli_help_subcommands.py tests/test_cli_rollback.py
git commit -m "[362] Add workagent rollback CLI with lock, audit runs, wait, and help"
```

---

### Task 4: `rollback` flow step (`store_flows.py`, `cli_flow_util.py`, `cli_flow_steps.py`, `cli_flow_run.py`, `cli_flow.py`)

**Files:**
- Modify: `src/workagent/store_flows.py:15-135`
- Modify: `src/workagent/cli_flow_util.py` (add `ROLLBACK_FLAGS`)
- Modify: `src/workagent/cli_flow_steps.py` (add `run_rollback_step`)
- Modify: `src/workagent/cli_flow.py` (export `_run_rollback_step` seam)
- Modify: `src/workagent/cli_flow_run.py` (`_run_rollback_step` forwarder, `_step_command_info`, `on_failure` skip/trigger dispatch)
- Test: `tests/test_flow_rollback.py`

**Interfaces:**
- Consumes: `cli_rollback.run_rollback_apply`, `release_lock.lock_path`, `release_lock.locked`, `release_util.worktree_base`
- Produces:
  - `store_flows.STEP_KINDS` includes `"rollback"`
  - `store_flows.SEQUENTIAL_ONLY_STEPS` includes `"rollback"`
  - `store_flows.HARNESS_STEP_KINDS` does NOT include `"rollback"`
  - `cli_flow_steps.run_rollback_step(repo_snapshot: dict, config: dict, json_output: bool, spawn, manual) -> dict`

- [ ] **Step 1: Write the failing test**

Create `tests/test_flow_rollback.py`:

```python
from __future__ import annotations

import pytest
from workagent import cli_flow_steps, store_flows
from workagent.errors import HarnessError


def test_validate_template_allows_release_rollback_and_prodtest_rollback():
    store_flows.validate_template([
        {"kind": "cleanup", "config": {}},
        {"kind": "release", "config": {}},
        {"kind": "rollback", "config": {"trigger": "on_failure"}},
    ])
    store_flows.validate_template([
        {"kind": "cleanup", "config": {}},
        {"kind": "release", "config": {}},
        {"kind": "prodtest_run", "config": {}},
        {"kind": "rollback", "config": {"trigger": "on_failure"}},
    ])
    store_flows.validate_template([
        {"kind": "rollback", "config": {"trigger": "always", "ref": "v1.0.0"}},
    ])


def test_validate_template_rejects_invalid_rollback_placement_and_duplicates():
    with pytest.raises(HarnessError, match="at most one 'rollback'"):
        store_flows.validate_template([
            {"kind": "rollback", "config": {"trigger": "always"}},
            {"kind": "rollback", "config": {"trigger": "always"}},
        ])
    with pytest.raises(HarnessError, match="immediately follow"):
        store_flows.validate_template([
            {"kind": "sync", "config": {}},
            {"kind": "rollback", "config": {"trigger": "on_failure"}},
        ])
    with pytest.raises(HarnessError, match="last step"):
        store_flows.validate_template([
            {"kind": "cleanup", "config": {}},
            {"kind": "release", "config": {}},
            {"kind": "rollback", "config": {"trigger": "on_failure"}},
            {"kind": "sync", "config": {}},
        ])


def test_rollback_is_sequential_only_and_not_harness_step():
    assert "rollback" in store_flows.STEP_KINDS
    assert "rollback" in store_flows.SEQUENTIAL_ONLY_STEPS
    assert "rollback" not in store_flows.HARNESS_STEP_KINDS


def test_run_rollback_step_uses_old_tip_fallback(monkeypatch):
    seen: dict = {}
    from workagent import cli_rollback, release_lock

    monkeypatch.setattr(release_lock, "locked", lambda path: False)

    def fake_apply(repo, ref, **kw):
        seen.update(repo=repo, ref=ref, **kw)
        return {"status": "success", "pipeline_id": 12, "web_url": "https://ex/12"}

    monkeypatch.setattr(cli_rollback, "run_rollback_apply", fake_apply)
    snap = {"repo": "svc", "last_release": {"old_tip": "abc1234", "pinned_sha": "def5678"}}
    out = cli_flow_steps.run_rollback_step(snap, {"trigger": "on_failure"}, True, lambda *a, **k: {}, lambda *a, **k: {})
    assert seen["ref"] == "abc1234"
    assert seen["wait"] is True
    assert out["pipeline_id"] == 12


def test_run_rollback_step_missing_ref_and_old_tip_raises_exit_2(monkeypatch):
    from workagent import release_lock
    monkeypatch.setattr(release_lock, "locked", lambda path: False)
    with pytest.raises(HarnessError) as exc:
        cli_flow_steps.run_rollback_step({"repo": "svc"}, {"trigger": "on_failure"}, True, lambda *a, **k: {}, lambda *a, **k: {})
    assert exc.value.exit_code == 2
    assert "old_tip" in str(exc.value)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_flow_rollback.py -v`
Expected: FAIL (`unknown step kind 'rollback'`).

- [ ] **Step 3: Write minimal implementation**

1. In `src/workagent/store_flows.py`:
   - Add `"rollback"` to `SEQUENTIAL_ONLY_STEPS` and `STEP_KINDS` (NOT `HARNESS_STEP_KINDS`).
   - In `validate_template`:
     - Extract `rollbacks = [i for i, k in enumerate(kinds) if k == "rollback"]`.
     - Reject `len(rollbacks) > 1` with `"flow template must have at most one 'rollback' step"`.
     - If `rollbacks`:
       - `r_idx = rollbacks[0]`
       - `trigger = str((steps[r_idx].get("config") or {}).get("trigger") or "on_failure")`
       - Reject invalid `trigger` (must be `"on_failure"` or `"always"`).
       - If `trigger == "on_failure"`:
         - Require `r_idx == len(kinds) - 1` (`"'rollback' with trigger 'on_failure' must be the last step"`).
         - Require `r_idx > 0 and kinds[r_idx - 1] in ("release", "prodtest_run")` (`"'rollback' with trigger 'on_failure' must immediately follow 'release' or 'prodtest_run'"`).
     - Update the `prodtest_runs` and `releases` trailing checks so a single trailing `rollback` step after them is allowed.
2. In `src/workagent/cli_flow_util.py`:
   - Add `ROLLBACK_FLAGS = (("var", "--var", "str"), ("workflow", "--workflow", "str"), ("raw", "--raw", "bool"), ("wait", "--wait", "bool"), ("timeout", "--timeout", "str"))`.
3. In `src/workagent/cli_flow_steps.py`:
   - Add `run_rollback_step(repo_snapshot, config, json_output, spawn, manual)`:
     - Require `repo` in `repo_snapshot`.
     - Resolve `target = str(config.get("ref") or "").strip()` or `str((repo_snapshot.get("last_release") or {}).get("old_tip") or "").strip()`.
     - If empty, raise `HarnessError("rollback step has no target ref and no last_release.old_tip", exit_code=2)`.
     - Check `release_lock.locked(lock_path)` → return `{"skipped": "release-locked", "repo": repo}`.
     - Call `cli_rollback.run_rollback_apply(repo, target, var=..., workflow=..., raw=bool(config.get("raw", False)), wait=bool(config.get("wait", True)), timeout=str(config.get("timeout") or "15m"), yes=True, dry_run=False, json_output=json_output, allow_prompt=False, skip_run_insert=True)`.
4. In `src/workagent/cli_flow.py` & `src/workagent/cli_flow_run.py`:
   - Add `_run_rollback_step` seam.
   - In `_step_command_info`: `if kind == "rollback": return "rollback", (["apply", flow_key] if flow_key else ["apply"]), "rollback"`.
   - In the flow step execution loop:
     - When `release` or `prodtest_run` raises `HarnessError` (or exits non-zero) and the **immediately following step** is `rollback` with `trigger == "on_failure"`: record the failed preceding step, do NOT abort the flow yet, execute the `rollback` step with `repo_snapshot`, record the `rollback` step as `done`/`failed` (with `pipeline_id`/`web_url`), and set the overall flow status to `"failed"` before exiting with the original failure code.
     - When `rollback` with `trigger == "on_failure"` is reached after a succeeded preceding step: mark it `skipped` with detail `"preceding step succeeded"` and continue to `done`.
     - When `rollback` with `trigger == "always"` runs: flow finishes `done` on success, `failed` on failure.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_flow_rollback.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/workagent/store_flows.py src/workagent/cli_flow_util.py src/workagent/cli_flow_steps.py src/workagent/cli_flow.py src/workagent/cli_flow_run.py tests/test_flow_rollback.py
git commit -m "[362] Add rollback flow step with on_failure and always modes"
```

---

### Task 5: Web backend parity & REST endpoints (`web_args.py`, `webapp.py`, docs)

**Files:**
- Modify: `src/workagent/web_args.py` (`SPECS`, `BOOL_FLAGS`, `VAL_FLAGS`)
- Modify: `src/workagent/webapp.py` (add `GET /api/repos/{name}/rollback/refs` and `GET /api/repos/{name}/rollback/status`)
- Modify: `web/API_CONTRACT.md`
- Modify: `web/FEATURE_INVENTORY.md`
- Test: `tests/test_webapp_rollback.py`

**Interfaces:**
- Consumes: `gitsmith.rollback_refs`, `gitsmith.rollback_status`, `store.load_repos`
- Produces:
  - `GET /api/repos/{name}/rollback/refs?kind=tags|commits&limit=20` → `200 {"repo", "kind", "refs": [...]}`
  - `GET /api/repos/{name}/rollback/status?limit=5` → `200 {"repo", "release_branch", "statuses": [...]}`
  - `POST /api/runs` accepts `command="rollback"`, `args=["apply", "<repo>", "<ref>", ...]`, `confirm=true`

- [ ] **Step 1: Write the failing test**

Create `tests/test_webapp_rollback.py`:

```python
from __future__ import annotations

from fastapi.testclient import TestClient

from workagent import gitsmith, webapp
from workagent.cli_manage import app as _unused  # noqa: F401
from typer.testing import CliRunner
from workagent import cli

runner = CliRunner()


def _setup_app(isolated_config, tmp_path):
    repo_dir = tmp_path / "svc"
    repo_dir.mkdir(exist_ok=True)
    r = runner.invoke(
        cli.app,
        ["repo", "add", "--name", "svc", "--path", str(repo_dir),
         "--tracker", "github:acme/svc", "--no-fetch", "--release-branch", "master"],
    )
    assert r.exit_code == 0, r.output
    return TestClient(webapp.create_app())


def test_rollback_refs_endpoint(isolated_config, tmp_path, monkeypatch):
    client = _setup_app(isolated_config, tmp_path)
    monkeypatch.setattr(
        gitsmith, "rollback_refs",
        lambda repo, **kw: [{"kind": kw["kind"], "ref": "v1.0.0", "sha": "abc", "date": "2026-12-01", "subject": "rel"}],
    )
    resp = client.get("/api/repos/svc/rollback/refs?kind=tags&limit=10")
    assert resp.status_code == 200
    body = resp.json()
    assert body["repo"] == "svc"
    assert body["kind"] == "tags"
    assert body["refs"][0]["ref"] == "v1.0.0"

    bad = client.get("/api/repos/svc/rollback/refs?kind=invalid")
    assert bad.status_code == 400

    missing = client.get("/api/repos/nope/rollback/refs")
    assert missing.status_code == 404


def test_rollback_status_endpoint(isolated_config, tmp_path, monkeypatch):
    client = _setup_app(isolated_config, tmp_path)
    monkeypatch.setattr(
        gitsmith, "rollback_status",
        lambda repo, **kw: [{"pipeline_id": 10, "status": "success", "branch": kw["branch"], "rollback_version": "v1.0.0", "web_url": "https://ex/10"}],
    )
    resp = client.get("/api/repos/svc/rollback/status?limit=5")
    assert resp.status_code == 200
    body = resp.json()
    assert body["repo"] == "svc"
    assert body["release_branch"] == "master"
    assert body["statuses"][0]["pipeline_id"] == 10
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_webapp_rollback.py tests/test_webapp_data.py::test_specs_mirror_cli_flags -v`
Expected: FAIL (`404 Not Found` and `specs` drift for `rollback`).

- [ ] **Step 3: Write minimal implementation**

1. In `src/workagent/web_args.py`:
   - Add to `SPECS`:
     ```python
     "rollback": {
         "confirm": False,
         "force": False,
         "confirm_subs": ("apply",),
         "key": lambda args: (
             f"rollback:{_first_positional(args[1:], VAL_FLAGS['rollback apply'])}"
             if args[:1] == ["apply"] else "rollback:read"
         ),
     },
     ```
   - Add to `BOOL_FLAGS`:
     - `"rollback apply": ("--raw", "--wait", "--no-wait", "--dry-run", "--yes", "-y", "--json")`
     - `"rollback refs": ("--json",)`
     - `"rollback status": ("--json",)`
   - Add to `VAL_FLAGS`:
     - `"rollback apply": ("--var", "--workflow", "--remote", "--provider", "--kind", "--timeout")`
     - `"rollback refs": ("--kind", "--limit", "--provider")`
     - `"rollback status": ("--var", "--limit", "--remote", "--provider")`
2. In `src/workagent/webapp.py`:
   - Add `GET /api/repos/{name}/rollback/refs` (validates repo exists → 404, `kind` in `("tags", "commits")` → 400, `1 <= limit <= 100` → 400, returns `{"repo", "kind", "refs"}`).
   - Add `GET /api/repos/{name}/rollback/status` (validates repo exists → 404, `release_branch` set → 400, `1 <= limit <= 50` → 400, returns `{"repo", "release_branch", "statuses"}`).
3. Document the new routes and `rollback` command in `web/API_CONTRACT.md` and `web/FEATURE_INVENTORY.md`.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_webapp_rollback.py tests/test_webapp_data.py::test_specs_mirror_cli_flags -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/workagent/web_args.py src/workagent/webapp.py web/API_CONTRACT.md web/FEATURE_INVENTORY.md tests/test_webapp_rollback.py
git commit -m "[362] Add rollback web API endpoints and CLI flag parity"
```

---

### Task 6: Web frontend — API/queries + `RollbackDialog` + `ReleaseCard` + `Repos`

**Files:**
- Modify: `web/src/lib/api.ts` (add `RollbackRef`, `RollbackStatusEntry`, `rollback_var`/`rollback_workflow`/`rollback_ref_kind` on `RepoInfo`, `api.rollbackRefs`, `api.rollbackStatus`)
- Modify: `web/src/lib/queries.ts` (add `useRollbackRefs`, `useRollbackStatus`, query keys)
- Modify: `web/src/lib/runs.ts` (add `rollback: "Rollback"`)
- Create: `web/src/components/RollbackDialog.tsx`
- Create: `web/src/components/RollbackDialog.test.tsx`
- Modify: `web/src/components/ReleaseCard.tsx` (show release-branched repos with Rollback button even when `!data?.releasable`)
- Modify: `web/src/pages/Repos.tsx` (add Rollback button for release-branched repos + edit inputs for `rollback_var`, `rollback_workflow`, `rollback_ref_kind`)
- Modify: `web/src/components/ReleaseCard.test.tsx` and `web/src/lib/runs.test.ts`

**Interfaces:**
- Consumes: `GET /api/repos/{name}/rollback/refs`, `GET /api/repos/{name}/rollback/status`, `POST /api/runs`
- Produces: `<RollbackDialog repo={name} releaseBranch={branch} open={bool} onOpenChange={fn} defaultVar?={str} defaultWorkflow?={str} defaultRefKind?={"tags"|"commits"} />`

- [ ] **Step 1: Write the failing test**

Create `web/src/components/RollbackDialog.test.tsx` verifying:
- Renders Tags/Commits toggle, loads refs from `useRollbackRefs`, and allows `--raw` input when refs list is empty.
- Renders inline error feedback when `useRollbackStatus` errors without crashing the dialog.
- Clicking **Dry-run preview** calls `POST /api/runs` with `["apply", repo, ref, "--dry-run", ...]`.
- Clicking **Rollback** calls `POST /api/runs` with `confirm: true`.

Update `web/src/lib/runs.test.ts` asserting `runKind("rollback", ["apply", "svc", "v1.0.0"], "rollback")` returns `"Rollback"`.

Update `web/src/components/ReleaseCard.test.tsx` asserting a repo with `release_branch` and `releasable: false` still renders a **Rollback** button while `ReleaseReadyCount` excludes it.

- [ ] **Step 2: Run test to verify it fails**

Run: `cd web && npm test -- RollbackDialog ReleaseCard runs`
Expected: FAIL (missing `RollbackDialog` and `rollback` label).

- [ ] **Step 3: Write minimal implementation**

- Add `RollbackRef`, `RollbackStatusEntry`, `api.rollbackRefs`, `api.rollbackStatus`, and optional `rollback_var`/`rollback_workflow`/`rollback_ref_kind` fields to `RepoInfo` in `web/src/lib/api.ts`.
- Add `useRollbackRefs(repo, kind, enabled)` and `useRollbackStatus(repo, enabled)` in `web/src/lib/queries.ts`.
- Add `rollback: "Rollback"` in `web/src/lib/runs.ts`.
- Create `web/src/components/RollbackDialog.tsx` (`<=500` lines) with:
  - Tags/Commits toggle + ref dropdown (gracefully handles empty list with hint to switch to Commits or Raw).
  - `--raw` toggle switching to free-text input.
  - Collapsible advanced options (`--var`, `--workflow`, `--wait`).
  - Inline **Dry-run preview** button (`useCreateRun`).
  - **Recent rollbacks** list with status badges and external `web_url` links (graceful inline error state on fetch failure).
  - Destructive **Rollback** button (`confirm: true`).
- Update `web/src/components/ReleaseCard.tsx` to render release-branched repos with a **Rollback** button even when `!data?.releasable` (leaving `ReleaseReadyCount` unchanged).
- Update `web/src/pages/Repos.tsx` to add a **Rollback** button on release-branched repos and edit fields for `rollback_var`, `rollback_workflow`, `rollback_ref_kind`.

- [ ] **Step 4: Run test to verify it passes**

Run: `cd web && npm test -- RollbackDialog ReleaseCard runs`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/src/lib/api.ts web/src/lib/queries.ts web/src/lib/runs.ts web/src/lib/runs.test.ts web/src/components/RollbackDialog.tsx web/src/components/RollbackDialog.test.tsx web/src/components/ReleaseCard.tsx web/src/components/ReleaseCard.test.tsx web/src/pages/Repos.tsx
git commit -m "[362] Add RollbackDialog and entry points in ReleaseCard and Repos"
```

---

### Task 7: Web frontend — Flow UI + `CHANGELOG.md` + full verification gates

**Files:**
- Modify: `web/src/lib/flowExecution.ts` (add `"rollback"` to `SEQUENTIAL_ONLY_STEPS`)
- Modify: `web/src/components/ChainEditor.tsx` (add `"rollback"` to `STEP_KINDS`, mirror `validateChain` rules, add rollback step config fields)
- Modify: `web/src/components/FlowStepper.tsx` (`rollback: "Rollback"`)
- Modify: `web/src/components/FlowTemplateForm.tsx`
- Modify: `web/src/components/FlowWizard.tsx`
- Modify: `web/src/components/ChainEditor.test.tsx`
- Modify: `web/src/lib/flowExecution.test.ts`
- Modify: `CHANGELOG.md` (append one line under `## Unreleased`)

**Interfaces:**
- Consumes: `store_flows.py` `STEP_KINDS` and `validate_template` contract
- Produces: Complete flow template editing and validation for `"rollback"` steps matching backend rules.

- [ ] **Step 1: Write the failing test**

In `web/src/lib/flowExecution.test.ts`:
- Verify `validateChain` accepts `cleanup -> release -> rollback (on_failure)`, `cleanup -> release -> prodtest_run -> rollback (on_failure)`, and standalone `rollback (always)`.
- Verify `validateChain` rejects duplicate `rollback`, `on_failure` not following `release`/`prodtest_run`, and `on_failure` not last.
- Verify `"rollback"` is in `SEQUENTIAL_ONLY_STEPS`.

- [ ] **Step 2: Run test to verify it fails**

Run: `cd web && npm test -- flowExecution ChainEditor`
Expected: FAIL (`Unknown step kind "rollback"`).

- [ ] **Step 3: Write minimal implementation**

- Add `"rollback"` to `SEQUENTIAL_ONLY_STEPS` in `web/src/lib/flowExecution.ts`.
- Add `"rollback"` to `STEP_KINDS`, mirror backend `validate_template` rollback rules in `validateChain`, and render rollback step config fields (`trigger`, `ref`, `raw`, `var`, `workflow`, `wait`, `timeout`) in `web/src/components/ChainEditor.tsx`.
- Add `rollback: "Rollback"` to `web/src/components/FlowStepper.tsx`.
- Ensure `FlowTemplateForm.tsx` and `FlowWizard.tsx` handle `rollback` steps consistently.
- Append `- Add rollback action and flow step for release-able repos via gitsmith [362]` under `## Unreleased` in `CHANGELOG.md`.

- [ ] **Step 4: Run full verification gates**

Run: `uv run pytest -q && cd web && npm test && npm run lint && npm run build`
Expected: All backend tests, frontend tests, eslint, and production build PASS with zero errors.

- [ ] **Step 5: Commit**

```bash
git add web/src/lib/flowExecution.ts web/src/lib/flowExecution.test.ts web/src/components/ChainEditor.tsx web/src/components/ChainEditor.test.tsx web/src/components/FlowStepper.tsx web/src/components/FlowTemplateForm.tsx web/src/components/FlowWizard.tsx CHANGELOG.md
git commit -m "[362] Add rollback step to Flow UI and update changelog"
```
