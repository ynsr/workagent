# Multi-Wave Pipeline Orchestration Engine Design

> Issue: [#365](https://github.com/ynsr/workagent/issues/365)
> Date: 2026-12-25
> Status: Proposed (Spec Review)

## 1. Intent, Goals & Hierarchy

`workagent flow` orchestrates steps inside a **single** worktree, issue, or PR. `SequentialStepLock` (`src/workagent/flow_lock.py`) only serializes contiguous `sequential` steps (`sync` → `cleanup` → `release`) across already-running flows on the same repo. There is no native mechanism to queue, parallelize, or DAG-chain waves of flows and bare actions across **multiple** worktrees, PRs/MRs, tracker issues (Jira, GitHub, GitLab), and repositories.

This design introduces the native **`workagent pipeline`** subcommand, persistent execution engine, and REST API:

- **Hierarchy:** `Pipeline` → `Wave` (parallel stage) → `Item` (`flow` or bare `action`) → `Step` → `Run`
- **Dependencies:**
  - Builds on `#364` (GitLab-style retried step runs & interactive harness-session resume, merged in `9e3b43d`).
  - Builds on `#300` (persistent versioned artifact registry `art_<8hex>`, `src/workagent/store_artifacts.py`).
- **Downstream Consumer:** Unblocks `#370` (Pipeline Web UI control plane) via `/api/pipelines*`, `/api/pipeline-templates*`, and SQLite CDC → SSE events on `GET /api/events`.

### Goals

1. Chain both **flows** (named templates or inline `steps`) and **bare actions** (`start`, `review`, `fix-comments`, `sync`, `cleanup`, `release`, `prodtest`, custom `action`, etc.) across heterogeneous refs and multiple repos.
2. Organize work into ordered parallel **waves** with optional item-level DAG `depends_on` edges, global/per-repo concurrency caps, and optional `pre_wave` / `post_wave` hooks.
3. Provide full wave control (`pause`, `resume`, `retry`, `skip`, `cancel`) and optional inter-wave manual **`approval_gate`** pauses.
4. Survive `workagent service restart` and terminal disconnects via a detached coordinator subprocess with SQLite PID/heartbeat tracking and crash reconciliation.
5. Validate specs, refs, harnesses, intra-wave duplicates, and cross-pipeline active target collisions during pre-flight (`validate` / `--dry-run` / before Wave 1).
6. Propagate upstream outputs (`pr_url`, `merged_sha`, `branch`, `worktree_ref`, `artifact_ids`, `flow_id`, `run_id`, `status`) into downstream items via template interpolation, env vars, and compact prompt context injection.
7. Emit a terminal Markdown summary artifact registered via `store_artifacts` on `done`, `failed`, or `cancelled`.
8. Integrate cleanly with `workagent orchestrate` (`pipeline run --detach --json` and `WORKAGENT_PARENT_RUN_ID` propagation), update `skills/using-workagent/SKILL.md`, and wire `opening-pull-requests` into `workagent start` prompts.

## 2. Module Architecture

Each new backend module stays focused and `<= 500` lines:

| Module | Responsibility |
|---|---|
| `src/workagent/pipeline_spec.py` | Load and normalize pipeline definitions from JSON, YAML (`pyyaml`), or repeatable CLI `--wave` flags; validate schema, unique IDs, DAG acyclicity, wave ordering, and upstream-only `{{items.<id>.<field>}}` interpolation references; render interpolated values and compact upstream context blocks. |
| `src/workagent/pipeline_preflight.py` | Run pre-flight checks: repo registration, `refs.parse_ref`, optional remote issue/PR existence check (skipped with `--skip-remote-check`), harness/model/effort validation, flow template/action existence, intra-wave duplicate canonical target guard, and cross-pipeline active target collision guard (`--force` override). |
| `src/workagent/store_pipelines.py` | SQLite CRUD for `pipeline_templates`, `pipelines`, `pipeline_waves`, `pipeline_items`, `pipeline_edges`; enriched read projections (waves, items, edges, parsed outputs, recovery hints); active target collision queries; re-exported through `src/workagent/store.py`. |
| `src/workagent/pipeline_engine.py` | Detached coordinator (`python -m workagent pipeline _exec <pipeline_id>`): heartbeat writer, wave/DAG scheduler enforcing `max_concurrency` and `max_per_repo`, child subprocess launcher (`start_new_session=True`), `WORKAGENT_PARENT_RUN_ID` and `WORKAGENT_PIPELINE_*` env propagation, `SequentialStepLock` wrapping for bare sequential actions, `pre_wave`/`post_wave` hooks, `approval_gate` pause/exit, output collection (`outputs_json`), PID/flow crash reconciliation and reattachment, `#364` retry delegation, `SIGTERM`/`SIGKILL` process-group cancellation, and terminal summary artifact registration via `store_artifacts`. |
| `src/workagent/cli_pipeline.py` | Typer command group `pipeline_app` (`validate`, `run`, `list`, `show`, `pause`, `resume`, `retry`, `skip`, `cancel`, `approve-gate`, `delete`, hidden `_exec`) and nested `template_app` (`add`, `list`, `show`, `update`, `delete`), registered on `cli.app`. |
| `src/workagent/web_pipelines_routes.py` | Dedicated FastAPI routes for `/api/pipelines*` and `/api/pipeline-templates*`, mounted inside `webapp.create_app()` following the `web_artifacts_routes.py` pattern. |

### Dependency Update (`pyproject.toml`)

Add `pyyaml>=6.0` to `[project].dependencies` so YAML pipeline files parse natively without optional extras.

## 3. Pipeline Definition Schema (JSON / YAML / `--wave`)

### 3.1 File Schema (JSON or YAML)

Accepted via `--file <path>` or `--file -` (stdin). Format is detected by file extension (`.yaml`/`.yml` → YAML, `.json` → JSON) or by attempting JSON first then YAML for stdin.

```yaml
name: "Wave 2 Architecture & Impl"
on_failure: continue-independent   # continue-independent (default) | fail-fast
max_concurrency: 4                 # global concurrent items (default: 4; 0 = unlimited)
max_per_repo: 2                    # concurrent items per canonical repo (default: 2; 0 = unlimited)

waves:
  - name: "spec-wave"
    on_failure: continue-independent   # optional wave-level override
    pre_wave:
      - cmd: "git pull --ff-only"      # repo omitted -> runs once per distinct target repo in wave
    post_wave:
      - cmd: "git fetch --prune"
        repo: "workagent"              # explicit registered repo name or path
    items:
      - id: "spec_365"
        kind: flow                     # flow | action
        template: "plan_and_pr"        # flow template label (mutually exclusive with steps)
        # steps: [{"kind": "start", "plan_mode": true}, {"kind": "release"}]
        ref: "ynsr/workagent#365"
        repo: "workagent"              # optional override when ref is ambiguous
        harness: "agy"                 # optional override
        model: "gemini-2.5-pro"        # optional override
        effort: "medium"               # optional override
        run_mode: "headless"           # optional: headless | acp | terminal
        extra_prompt: "Focus on CLI + REST parity."
        inject_upstream_context: true  # default: true

  - name: "impl-wave"
    approval_gate:
      message: "Review and approve merged Wave 1 specs before starting implementation."
    items:
      - id: "impl_365"
        kind: flow
        template: "start_review_release"
        ref: "ynsr/workagent#365"
        depends_on: ["spec_365"]       # optional; defaults to all items in previous wave
        extra_prompt: "Implement approved spec from {{items.spec_365.pr_url}} (sha {{items.spec_365.merged_sha}})."

      - id: "sync_docs"
        kind: action
        action: "sync"                 # bare workagent subcommand (start, review, sync, cleanup, release, prodtest, action, ...)
        ref: "ynsr/workagent#365"
        args: ["--yes"]                # optional extra CLI args (validated against disallowed flags)
        depends_on: ["impl_365"]       # intra-wave dependency supported
```

Equivalent JSON is accepted verbatim.

#### Field Rules

- `name`: non-empty string (optional for `--wave`, defaults to `"cli-pipeline"`).
- `on_failure`: `"continue-independent"` (default) or `"fail-fast"`. Wave-level `on_failure` overrides pipeline-level for that wave.
- `max_concurrency`: integer `>= 0` (default `4`; `0` = unlimited).
- `max_per_repo`: integer `>= 0` (default `2`; `0` = unlimited).
- `approval_gate`: omitted/`false`, `true` (default message `"Approve gate before starting wave <index> (<name>)."`), or `{"message": "<text>"}`.
- `pre_wave` / `post_wave`: omitted, a shell command string (runs once per distinct target repo in the wave), or a list of `{"cmd": "<shell>", "repo": "<optional name|path>"}`.
- `items[].id`: required unique identifier matching `^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$`.
- `items[].kind`: `"flow"` or `"action"`.
  - When `kind == "flow"`: exactly one of `template` (non-empty template label) or `steps` (non-empty JSON list of step dicts).
  - When `kind == "action"`: `action` is required (e.g. `start`, `review`, `fix-comments`, `sync`, `cleanup`, `release`, `rollback`, `fix-ci`, `prodtest`, `action`). When `action == "action"`, `args` specifies the custom action label (e.g. `["<label>"]`).
- `items[].ref`: required non-empty issue/PR/worktree/branch ref string (or `{{items.<id>.<field>}}` interpolation referencing an upstream item).
- `items[].inject_upstream_context`: boolean, default `true`.
- `items[].required`: boolean, default `false`. When `true` on an upstream item, referencing a skipped item's field via `{{items.<id>.<field>}}` fails the downstream item instead of resolving to `""`.

### 3.2 CLI Shorthand (`--wave`)

For quick ad-hoc pipelines without authoring a file, `--wave` is repeatable (one flag per wave, ordered as passed):

```bash
workagent pipeline run \
  --name "quick-batch" \
  --wave "flow:plan_and_pr:ynsr/workagent#365,flow:plan_and_pr:ynsr/workagent#366" \
  --wave "action:review:https://github.com/ynsr/workagent/pull/380;action:sync:ynsr/workagent#365"
```

Item spec grammar inside `--wave`:
- Separator between items in a wave: `,` or `;` (whitespace trimmed).
- Each item token: `<kind>:<name>:<ref>`, where:
  - `flow:<template_label>:<ref>` → `kind="flow"`, `template=<template_label>`, `ref=<ref>`
  - `action:<subcommand>:<ref>` → `kind="action"`, `action=<subcommand>`, `ref=<ref>`
- Note: `<ref>` may contain `:` (e.g., `https://...`, `github:owner/repo#42`), so split on `:` with `maxsplit=2`.
- Auto-generated item IDs: `w<wave_idx>_i<item_idx>` (e.g., `w0_i0`, `w0_i1`, `w1_i0`).
- `--file`, `--template`, and `--wave` are mutually exclusive (exit `2` if zero or more than one source is provided).

### 3.3 Ordered Waves + Optional DAG Edges Semantics

- Ordered `waves[]` are the primary grouping mechanism (wave `0`, wave `1`, …, wave `N-1`).
- **Default edges (when `depends_on` is omitted on an item):**
  - Wave `0` items have no implicit dependencies.
  - Wave `k` (`k > 0`) items implicitly depend on **all** items in wave `k - 1`.
- **Explicit `depends_on`:**
  - Replaces the implicit previous-wave dependency with the exact list of listed item IDs (must exist and form a DAG with no cycles).
  - Supports fine-grained cross-wave fan-in/fan-out and **intra-wave** dependencies (e.g., item B depends on item A in the same wave).
  - An explicit `depends_on: []` declares zero item dependencies (item is only gated by its own wave's `pre_wave` hook and `approval_gate`).
- **Wave barrier:** `pre_wave` and `approval_gate` for wave `k` are evaluated only after wave `k - 1` reaches a terminal/completed state and wave `k - 1`'s `post_wave` hook succeeds.

## 4. SQLite Schema, Migrations & CDC (`src/workagent/store_sqlite.py`)

Add an idempotent `_migrate_pipelines(conn)` invoked from `init_db()` **before** `_migrate_change_log(conn)` so CDC triggers attach cleanly on both fresh and pre-existing `state.db` files.

### 4.1 DDL

```sql
CREATE TABLE IF NOT EXISTS pipeline_templates (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  label TEXT UNIQUE NOT NULL,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  spec_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  modified_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pipelines (
  id TEXT PRIMARY KEY NOT NULL,                 -- pipe_<8hex>
  name TEXT NOT NULL,
  template_label TEXT NOT NULL DEFAULT '',
  spec_json TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',       -- pending|running|pausing|paused|waiting_approval|done|failed|cancelled
  control_state TEXT NOT NULL DEFAULT '',       -- ''|pausing|cancelling
  on_failure TEXT NOT NULL DEFAULT 'continue-independent',
  max_concurrency INTEGER NOT NULL DEFAULT 4,
  max_per_repo INTEGER NOT NULL DEFAULT 2,
  coordinator_pid INTEGER,
  heartbeat_at TEXT NOT NULL DEFAULT '',
  parent_run_id INTEGER,
  waiting_gate_wave INTEGER,
  summary_artifact_id TEXT NOT NULL DEFAULT '',
  error TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  started_at TEXT NOT NULL DEFAULT '',
  finished_at TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pipelines_status ON pipelines(status);
CREATE INDEX IF NOT EXISTS idx_pipelines_updated ON pipelines(updated_at DESC);

CREATE TABLE IF NOT EXISTS pipeline_waves (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  pipeline_id TEXT NOT NULL REFERENCES pipelines(id) ON DELETE CASCADE,
  wave_index INTEGER NOT NULL,
  name TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending',       -- pending|running|waiting_approval|done|failed|cancelled
  on_failure TEXT NOT NULL DEFAULT '',          -- '' inherits pipeline default
  approval_gate_json TEXT NOT NULL DEFAULT '',
  approved_at TEXT NOT NULL DEFAULT '',
  pre_wave_json TEXT NOT NULL DEFAULT '[]',
  post_wave_json TEXT NOT NULL DEFAULT '[]',
  hook_status TEXT NOT NULL DEFAULT '',         -- ''|running|done|failed
  hook_phase TEXT NOT NULL DEFAULT '',          -- ''|pre_wave|post_wave
  hook_error TEXT NOT NULL DEFAULT '',
  started_at TEXT NOT NULL DEFAULT '',
  finished_at TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL,
  UNIQUE (pipeline_id, wave_index)
);
CREATE INDEX IF NOT EXISTS idx_pipeline_waves_pipeline ON pipeline_waves(pipeline_id, wave_index);

CREATE TABLE IF NOT EXISTS pipeline_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  pipeline_id TEXT NOT NULL REFERENCES pipelines(id) ON DELETE CASCADE,
  item_id TEXT NOT NULL,
  wave_index INTEGER NOT NULL,
  kind TEXT NOT NULL,                           -- flow|action
  ref TEXT NOT NULL,
  canonical_target TEXT NOT NULL DEFAULT '',
  repo_key TEXT NOT NULL DEFAULT '',
  spec_json TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',       -- pending|running|done|failed|paused|skipped|cancelled
  attempt_number INTEGER NOT NULL DEFAULT 0,
  child_pid INTEGER,
  flow_id INTEGER,
  run_id INTEGER,
  outputs_json TEXT NOT NULL DEFAULT '{}',
  error TEXT NOT NULL DEFAULT '',
  skip_reason TEXT NOT NULL DEFAULT '',
  started_at TEXT NOT NULL DEFAULT '',
  finished_at TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL,
  UNIQUE (pipeline_id, item_id)
);
CREATE INDEX IF NOT EXISTS idx_pipeline_items_pipeline ON pipeline_items(pipeline_id, wave_index);
CREATE INDEX IF NOT EXISTS idx_pipeline_items_target ON pipeline_items(canonical_target)
  WHERE canonical_target != '';

CREATE TABLE IF NOT EXISTS pipeline_edges (
  pipeline_id TEXT NOT NULL REFERENCES pipelines(id) ON DELETE CASCADE,
  from_item_id TEXT NOT NULL,
  to_item_id TEXT NOT NULL,
  PRIMARY KEY (pipeline_id, from_item_id, to_item_id)
);
CREATE INDEX IF NOT EXISTS idx_pipeline_edges_to ON pipeline_edges(pipeline_id, to_item_id);
```

- Single-column `id` primary keys on `pipeline_waves` and `pipeline_items` ensure compatibility with `CDC_TABLES`.
- Pipeline IDs use `pipe_<8hex>` generated with `secrets.token_hex(4)`, retried on PK collision (matching `art_<8hex>`).
- `pipeline_templates.label` follows the same `^[a-z0-9_]+$` normalization rule as `flow_templates`.

### 4.2 CDC Integration

Add to `CDC_TABLES` in `src/workagent/store_sqlite.py`:

```python
("pipeline_templates", "id"),
("pipelines", "id"),
("pipeline_waves", "id"),
("pipeline_items", "id"),
```

All inserts, updates, and deletes automatically emit `change_log` events pushed over `GET /api/events` (SSE) for `#370`.

### 4.3 Status Enums & Transitions

- **Pipeline status:** `pending` → `running` → (`pausing` → `paused` → `running` | `waiting_approval` → `running` | `done` | `failed` | `cancelled`).
  - Active statuses (used for collision guard): `('running', 'pausing', 'paused', 'waiting_approval')`.
  - Terminal statuses (eligible for `DELETE` and summary artifact emission): `('done', 'failed', 'cancelled')`.
- **Wave status:** `pending` → (`waiting_approval` →) `running` → (`done` | `failed` | `cancelled`).
- **Item status:** `pending` → `running` → (`done` | `failed` | `paused` | `skipped` | `cancelled`). Items can also transition `pending` → `skipped` or `failed`/`paused` → `skipped`, and `failed`/`paused` → `running` on retry.

## 5. Pre-Flight Validation & Collision Guards (`src/workagent/pipeline_preflight.py`)

Pre-flight executes on `workagent pipeline validate`, `workagent pipeline run --dry-run`, `POST /api/pipelines` with `dry_run: true`, and **before** persisting/starting Wave 1 on every live run.

1. **Schema & DAG integrity:** Valid YAML/JSON syntax, unique item IDs, valid wave indices, acyclic `depends_on` graph, valid `kind`/`template`/`steps`/`action` fields, and `{{items.<id>.<field>}}` references pointing strictly to topological ancestors (never self, sibling without edge, or downstream item).
2. **Repo & ref validation:** Target repos resolve to registered repos (or valid paths); every non-interpolated `ref` parses via `refs.parse_ref`. On live runs (and `validate` unless `--skip-remote-check`), verify remote issue/PR existence via tracker/host CLI and soft-fail with a clear error message referencing the item ID and ref.
3. **Harness / model / effort validation:** Validate `harness` against `backend.HARNESSES` and validate `run_mode` in `("headless", "acp", "terminal")`.
4. **Intra-wave duplicate target guard:** Compute `canonical_target` for each item (canonical issue/PR key or resolved worktree ref). If two items in the same parallel wave without a `depends_on` ordering edge share the same `canonical_target`, fail with exit `2` (HTTP `409`). Overridable with `--force` (emits a warning to stderr and records the warning in JSON output).
5. **Cross-pipeline active collision guard:** Query `pipeline_items JOIN pipelines` for any other pipeline with `status IN ('running', 'pausing', 'paused', 'waiting_approval')` that has a non-terminal item (`status NOT IN ('done', 'skipped', 'cancelled')`) claiming the same `canonical_target`. Fail with exit `2` (HTTP `409`) naming the colliding pipeline ID and item ID. Overridable with `--force`.

Pre-flight JSON result shape:

```json
{
  "ok": true,
  "errors": [],
  "warnings": [],
  "waves": [
    {
      "wave_index": 0,
      "name": "spec-wave",
      "item_count": 1,
      "approval_gate": false,
      "items": [
        {
          "item_id": "spec_365",
          "kind": "flow",
          "ref": "ynsr/workagent#365",
          "canonical_target": "github:ynsr/workagent#365",
          "repo_key": "workagent",
          "depends_on": []
        }
      ]
    }
  ]
}
```

## 6. Execution Engine, Concurrency, Locking & Crash Recovery (`src/workagent/pipeline_engine.py`)

### 6.1 Detached Coordinator Subprocess

Both CLI (`pipeline run`) and REST API (`POST /api/pipelines`) persist the pipeline rows in SQLite and spawn:

```text
<sys.executable> -m workagent pipeline _exec <pipeline_id>
```

with `start_new_session=True`, stdin `DEVNULL`, and stdout/stderr redirected to `<config_dir>/pipelines/<pipeline_id>.log`.

- With `--detach --json`, the CLI returns immediately once the coordinator PID is recorded:
  `{"pipeline_id": "pipe_...", "status": "running", "coordinator_pid": 12345, "parent_run_id": 99}`.
- Without `--detach`, the CLI polls pipeline status until terminal or `paused`/`waiting_approval` and exits with `0` (`done`), `2` (`paused`/`waiting_approval`), or `1` (`failed`/`cancelled`).
- **Heartbeat:** While running, the coordinator updates `pipelines.heartbeat_at` every `5` seconds (ISO-8601 UTC). Staleness threshold is controlled by `WORKAGENT_PIPELINE_HEARTBEAT_STALE_SECONDS` (default `30`).

### 6.2 Concurrency Caps & `SequentialStepLock`

- The coordinator maintains an in-flight set of running items per wave.
- An item is eligible to launch when:
  1. Pipeline `control_state` is `""` (not `pausing`/`cancelling`).
  2. Its wave is the active wave and `pre_wave` + `approval_gate` are satisfied.
  3. All its `depends_on` edges point to items with `status IN ('done', 'skipped')`.
  4. Active global count `< max_concurrency` (or `max_concurrency == 0`).
  5. Active count for `item.repo_key` `< max_per_repo` (or `max_per_repo == 0`).
- **Locking:**
  - Child `workagent flow run` processes continue acquiring `SequentialStepLock` (`flow_lock.py`) internally for contiguous sequential steps (`sync` → `cleanup` → `release`).
  - Bare sequential actions (`sync`, `cleanup`, `release`) run through a coordinator wrapper that acquires `SequentialStepLock` scoped to the canonical repo path before invoking the child command and releases it when the child exits — allowing parallel `start`/`review` items on the same repo while strictly serializing merge/cleanup/release operations.

### 6.3 `pre_wave` / `post_wave` Hooks & `approval_gate`

- **Hooks (`pre_wave` / `post_wave`):**
  - If a hook entry specifies `repo`, execute in that repo's resolved root directory.
  - If `repo` is omitted, execute once per distinct resolved `repo_key` among items in that wave (sorted deterministically).
  - Run with `shell=True` via subprocess, capturing stdout/stderr into the pipeline log.
  - On non-zero exit: record `hook_status='failed'`, `hook_phase='pre_wave'|'post_wave'`, `hook_error=<tail>`, set wave and pipeline status to `'failed'`, and exit the coordinator cleanly. Calling `pipeline resume <id>` retries only the failed hook phase before advancing.
- **Manual Approval Gate (`approval_gate`):**
  - Evaluated **before** wave `k` starts (after wave `k - 1` completes and wave `k - 1`'s `post_wave` hook succeeds).
  - If wave `k` has an unapproved gate (`approval_gate_json != ''` and `approved_at == ''`): set wave status `'waiting_approval'`, pipeline status `'waiting_approval'`, `waiting_gate_wave = k`, and exit the coordinator cleanly (zero idle processes).
  - `workagent pipeline approve-gate <id>` (or `POST /api/pipelines/{id}/approve-gate`) stamps `approved_at`, clears `waiting_gate_wave`, sets status `'running'`, and spawns the coordinator to execute wave `k`.

### 6.4 `workagent orchestrate` Integration

- When `WORKAGENT_PARENT_RUN_ID` is set in the environment at `pipeline run` time (or passed explicitly via API `parent_run_id`), store it in `pipelines.parent_run_id`.
- When spawning every child item (`flow` or bare `action`), export `WORKAGENT_PARENT_RUN_ID=<pipeline.parent_run_id>` (if non-null) so all spawned child flows and runs remain linked to the originating orchestrator run.
- `workagent pipeline run --detach --json` emits `pipeline_id` immediately so an orchestrator can sleep until nudged or poll status cleanly.

### 6.5 Crash Reconciliation & Reattachment

Runs automatically on `workagent pipeline resume <id>` and as part of `workagent serve` startup reconciliation (`run_startup_maintenance`):

1. Find pipelines with `status IN ('running', 'pausing')` where `coordinator_pid` is dead (`os.kill(pid, 0)` fails with `ProcessLookupError`) or `heartbeat_at` is older than `WORKAGENT_PIPELINE_HEARTBEAT_STALE_SECONDS`.
2. For each `pipeline_items` row in `status == 'running'`:
   - If `flow_id` is set, inspect `flows` table: if `done`, collect outputs and mark item `done`; if `failed`/`paused`, mark item matching flow state.
   - If `child_pid` is alive (and matches expected process), leave item `running` so the newly spawned coordinator reattaches and monitors it via PID polling + DB status without launching a duplicate process.
   - If `child_pid` is dead and neither `flows` nor `runs` reports a terminal success, mark item `failed` with `error='coordinator_crash'` so the user can `retry` or `skip`.
3. Never delete or lose `flow_id`, `run_id`, or `outputs_json` during reconciliation.

## 7. Control Primitives & `#364` Retry Delegation

| Command / Endpoint | Semantics |
|---|---|
| `pause <id>` | Sets `control_state='pausing'`. Coordinator stops launching new items or advancing waves, waits for currently in-flight child processes to finish, collects their outputs, sets `status='paused'`, clears `control_state`, and exits cleanly. |
| `resume <id>` | Runs crash reconciliation, reattaches to any still-running children, clears `paused` / `pausing` / `failed` hook state, sets `status='running'`, and spawns the coordinator subprocess. |
| `retry <id> [--item <item_id>] [--fresh-retry] [--prompt <text>]` | For **`flow`** items with a `flow_id`, delegates directly to `#364` by spawning `workagent flow run --resume <flow_id> [--fresh-retry] [--prompt <text>]` (harness failures resume in place by default; deterministic/hook failures or `--fresh-retry` create a linked retry run). For bare **`action`** items (or `flow` items that failed before obtaining a `flow_id`), increments `attempt_number` and spawns a fresh child command. Omitting `--item` retries all `failed` items in the current wave, then resumes the pipeline. |
| `skip <id> --item <item_id> [--reason <text>]` | Marks a `pending`, `failed`, or `paused` item as `skipped` (storing `skip_reason`), unblocking downstream dependents and wave advancement. Interpolation `{{items.<skipped_id>.*}}` resolves to `""` unless `required: true` is set on the upstream item. |
| `cancel <id>` | Sets `control_state='cancelling'`. Sends `SIGTERM` to every active child process group (`os.killpg(child_pid, SIGTERM)`) and coordinator PID, waits up to `CANCEL_GRACE` (reusing `web_runs.CANCEL_GRACE`), sends `SIGKILL` to survivors, marks running/pending items `cancelled`, marks pipeline/wave `cancelled`, and emits the summary artifact. |
| `approve-gate <id>` | Only valid when `status == 'waiting_approval'`. Records `approved_at` on `waiting_gate_wave`, clears `waiting_gate_wave`, sets `status='running'`, and spawns the coordinator. |

## 8. Inter-Wave Output Propagation & Post-Pipeline Summary Artifact

### 8.1 Item Outputs Schema (`outputs_json`)

On item completion (`done`), the coordinator populates `pipeline_items.outputs_json`:

```json
{
  "status": "done",
  "flow_id": 42,
  "run_id": 108,
  "worktree_ref": "github:ynsr/workagent#365",
  "branch": "365--add-native-multi-wave-pipeline-orchestration-engin",
  "pr_url": "https://github.com/ynsr/workagent/pull/390",
  "merged_sha": "abc1234def5678",
  "artifact_ids": ["art_a1b2c3d4"]
}
```

How fields are collected:
- `flow_id` / `run_id`: parsed from child JSON output or queried from `runs`/`flows` filtered by `parent_run_id` / `WORKAGENT_PIPELINE_ITEM_ID` and item start time.
- `worktree_ref` / `branch` / `pr_url`: read from `worktrees` and `pr_cache` for `canonical_target`.
- `merged_sha`: read from `pr_cache` / git merge commit when available (empty string if not merged).
- `artifact_ids`: queried from `artifacts` where `worktree_ref` matches and `updated_at >= item.started_at`.

### 8.2 Propagation Channels

1. **Explicit template interpolation (`{{items.<id>.<field>}}`):**
   - Supported in downstream `ref`, `extra_prompt`, `args`, and `pre_wave`/`post_wave` hook commands.
   - List fields (`artifact_ids`) interpolate as comma-separated IDs.
   - Skipped upstream items resolve to `""` (or fail the downstream item if the upstream item sets `required: true`).
2. **Automatic upstream context (when `inject_upstream_context` is `true`, the default):**
   - Export environment variables to every child process:
     - `WORKAGENT_PIPELINE_ID=<pipeline_id>`
     - `WORKAGENT_PIPELINE_WAVE=<wave_index>`
     - `WORKAGENT_PIPELINE_ITEM_ID=<item_id>`
     - `WORKAGENT_PIPELINE_UPSTREAM_JSON=<path to snapshot file under <config_dir>/pipelines/<pipeline_id>/upstream-<item_id>.json>`
   - For harness-bearing items (`flow` or harness actions like `start`/`review`/`fix-comments`/`prodtest`/`action`), append a compact upstream-outputs summary block to `extra_prompt` listing each upstream dependency's `item_id`, `status`, `pr_url`, `merged_sha`, `branch`, and `artifact_ids`.

### 8.3 Post-Pipeline Summary Artifact

When a pipeline enters a terminal state (`done`, `failed`, or `cancelled`), the coordinator generates a compact Markdown summary containing:
- Pipeline metadata (`id`, `name`, `status`, `started_at`, `finished_at`, wall-clock duration).
- Per-wave summary table (`item_id`, `kind`, `ref`, `status`, `attempts`, `flow_id`, `run_id`, `pr_url`, `merged_sha`, `artifact_ids`, `error`/`skip_reason`).
- Totals: merged PR count, closed issues count (where tracked), total retries across items, produced artifact IDs.

The summary is registered via `store_artifacts.add_artifact(filename=f"pipeline-{pipeline_id}-summary.md", data=md_bytes, kind="doc", note=f"Pipeline summary ({status})")` and its `art_<8hex>` ID is saved in `pipelines.summary_artifact_id`.

## 9. CLI Surface, Help Contract & Web Parity

### 9.1 Commands (`src/workagent/cli_pipeline.py`)

| Command | Flags / Args | Safety Tag |
|---|---|---|
| `pipeline validate` | `--file <path\|-> \| --template <label> \| --wave ...`, `--force`, `--skip-remote-check`, `--json` | `read-only` |
| `pipeline run` | `--file <path\|-> \| --template <label> \| --wave ...`, `--name`, `--on-failure`, `--max-concurrency`, `--max-per-repo`, `--detach`, `--dry-run`, `--force`, `--skip-remote-check`, `--yes`, `--json` | `invokes-harness` |
| `pipeline list` | `--status`, `--limit`, `--json`, `--csv` | `read-only` |
| `pipeline show <id>` | `--json` | `read-only` |
| `pipeline pause <id>` | `--json` | `mutates-local` |
| `pipeline resume <id>` | `--detach`, `--json` | `invokes-harness` |
| `pipeline retry <id>` | `--item <item_id>`, `--fresh-retry`, `--prompt <text>`, `--detach`, `--json` | `invokes-harness` |
| `pipeline skip <id>` | `--item <item_id>`, `--reason <text>`, `--json` | `mutates-local` |
| `pipeline cancel <id>` | `--yes`, `--json` | `destructive` |
| `pipeline approve-gate <id>` | `--detach`, `--json` | `mutates-local` |
| `pipeline delete <id>` | `--yes`, `--json` (terminal pipelines only) | `destructive` |
| `pipeline _exec <id>` | Hidden internal coordinator entrypoint (`hidden=True`) | internal |
| `pipeline template add` | `--name`, `--label`, `--description`, `--file <path\|->`, `--json` | `mutates-local` |
| `pipeline template list` | `--json`, `--csv` | `read-only` |
| `pipeline template show <label>` | `--json` | `read-only` |
| `pipeline template update <label>` | `--name`, `--description`, `--file <path\|->`, `--new-label`, `--json` | `mutates-local` |
| `pipeline template delete <label>` | `--yes`, `--json` | `destructive` |

Exit codes follow standard `workagent` conventions: `0` ok, `1` execution error, `2` usage/validation/collision/waiting-approval/paused, `130` interrupted.

### 9.2 Help Catalog & Parity Gate

- Register `pipeline` group, `pipeline template` subgroup, and all public subcommands in `src/workagent/cli_help_catalog.py` and `src/workagent/cli_help_subcommands*.py` within existing line/char budgets using closed safety tags (`tests/test_cli_help.py`).
- Add `path == "pipeline" or path.startswith("pipeline ")` to the intentional skip list in `tests/test_webapp_data.py::test_specs_mirror_cli_flags` (matching `service` and `artifact`), since pipelines use dedicated `/api/pipelines*` REST endpoints.

## 10. REST API Contract for `#370` (`src/workagent/web_pipelines_routes.py`)

All mutating endpoints accept JSON bodies (compatible with `webapp.py`'s CSRF JSON-only middleware). Error responses use the standard shape `{"error": {"code": "<str>", "message": "<str>"}}`.

### 10.1 Pipelines Endpoints

| Method | Path | Query / Body | Response |
|---|---|---|---|
| `GET` | `/api/pipelines` | `?status=&limit=50` | `200 {"pipelines": [PipelineSummary, ...]}` |
| `POST` | `/api/pipelines` | JSON `{spec\|template_label, name?, on_failure?, max_concurrency?, max_per_repo?, dry_run?, force?, skip_remote_check?, parent_run_id?}` | `200` (if `dry_run: true`) preflight report; `201 {"pipeline": PipelineDetail}` (launched detached); `400` validation error; `409` target collision |
| `GET` | `/api/pipelines/{pipeline_id}` | — | `200 {"pipeline": PipelineDetail}` (includes `waves[]`, `items[]`, `edges[]`, `outputs`, `summary_artifact_id`) |
| `DELETE` | `/api/pipelines/{pipeline_id}` | — | `200 {"deleted": "<pipeline_id>"}` (`409` if non-terminal) |
| `POST` | `/api/pipelines/{pipeline_id}/pause` | JSON `{}` | `200 {"pipeline": PipelineDetail}` (`409` if not running) |
| `POST` | `/api/pipelines/{pipeline_id}/resume` | JSON `{}` | `200 {"pipeline": PipelineDetail}` |
| `POST` | `/api/pipelines/{pipeline_id}/retry` | JSON `{item_id?, fresh_retry?, prompt?}` | `200 {"pipeline": PipelineDetail}` |
| `POST` | `/api/pipelines/{pipeline_id}/skip` | JSON `{item_id, reason?}` | `200 {"pipeline": PipelineDetail}` |
| `POST` | `/api/pipelines/{pipeline_id}/cancel` | JSON `{}` | `200 {"pipeline": PipelineDetail}` |
| `POST` | `/api/pipelines/{pipeline_id}/approve-gate` | JSON `{}` | `200 {"pipeline": PipelineDetail}` (`409` if not `waiting_approval`) |

### 10.2 Pipeline Templates Endpoints

| Method | Path | Query / Body | Response |
|---|---|---|---|
| `GET` | `/api/pipeline-templates` | — | `200 {"templates": [PipelineTemplate, ...]}` |
| `POST` | `/api/pipeline-templates` | JSON `{name, label?, description?, spec}` | `201 {"template": PipelineTemplate}` |
| `GET` | `/api/pipeline-templates/{label}` | — | `200 {"template": PipelineTemplate}` (`404` if missing) |
| `PUT` | `/api/pipeline-templates/{label}` | JSON `{name?, description?, spec?, new_label?}` | `200 {"template": PipelineTemplate}` |
| `DELETE` | `/api/pipeline-templates/{label}` | — | `200 {"deleted": "<label>"}` |

Document all endpoints in `web/API_CONTRACT.md` and `web/FEATURE_INVENTORY.md` during implementation.

## 11. Skill & Prompt Updates

1. **`skills/using-workagent/SKILL.md`:** Add a concise `Pipelines (workagent pipeline)` section covering:
   - Authoring YAML/JSON specs and `--wave` shorthand.
   - `validate`, `run --dry-run`, `run --detach --json` (for `workagent orchestrate`), `list`, `show`, `pause`, `resume`, `retry [--fresh-retry] [--prompt]`, `skip`, `cancel`, `approve-gate`, and `pipeline template` CRUD.
   - Output propagation (`{{items.<id>.<field>}}` and `WORKAGENT_PIPELINE_UPSTREAM_JSON`) and `summary_artifact_id`.
2. **`src/workagent/backend.py::prompt_for_issue`:** Wire `opening-pull-requests` unconditionally (both normal implementation and `plan_mode: true`):
   ```python
   pr_skill = _prompts.skill_ref("opening-pull-requests", harness)
   parts.append(f"When opening or updating a PR/MR, use the {pr_skill} skill.")
   ```

## 12. Testing & Verification Matrix

| Test File | Coverage |
|---|---|
| `tests/test_pipeline_spec.py` | JSON + YAML loading, `--wave` shorthand parsing (including `:` inside URLs/refs), unique IDs, cycle detection, default vs explicit `depends_on` edges, upstream-only `{{items.*}}` validation & interpolation, skipped item `""` vs `required: true` failure, upstream context formatting. |
| `tests/test_pipeline_preflight.py` | Repo resolution, `refs.parse_ref`, mocked remote checks + `--skip-remote-check`, harness/run_mode validation, intra-wave duplicate target guard (`exit 2` / `--force`), cross-pipeline active collision guard (`exit 2` / `--force`), ignoring terminal pipelines. |
| `tests/test_store_pipelines.py` | Fresh DDL + idempotent `_migrate_pipelines`, CDC trigger registration (`pipelines`, `pipeline_waves`, `pipeline_items`, `pipeline_templates`), template CRUD, pipeline/wave/item/edge CRUD, enriched projections, collision queries. |
| `tests/test_pipeline_engine.py` | Concurrency caps (global + per-repo), `SequentialStepLock` wrapping for bare sequential actions, `continue-independent` vs `fail-fast`, `pre_wave`/`post_wave` hooks (explicit repo & per-wave-repo, failure + resume retry), `approval_gate` pause/exit + `approve-gate`, output collection & env/prompt propagation, crash reconciliation & reattachment (dead coordinator, live child vs dead child), `#364` retry delegation (`--fresh-retry` / `--prompt`), graceful `pause`, `skip`, `cancel` process-group teardown, terminal summary artifact registration. |
| `tests/test_cli_pipeline.py` | All `workagent pipeline` and `pipeline template` commands with `--json`, `--detach --json` returning `pipeline_id` immediately, `WORKAGENT_PARENT_RUN_ID` propagation, exit codes `0/1/2`. |
| `tests/test_webapp_pipelines.py` | All `/api/pipelines*` and `/api/pipeline-templates*` endpoints, `dry_run: true`, `400`/`404`/`409` error shapes, non-terminal delete rejection. |
| `tests/test_backend.py` | `prompt_for_issue` includes `opening-pull-requests` (and `@opening-pull-requests` for `gmd`) in both normal and `plan_mode: true` modes. |
| Existing gates | `tests/test_cli_help.py`, `tests/test_webapp_data.py`, `tests/test_store_sqlite.py`, full `uv run pytest -q`. |
