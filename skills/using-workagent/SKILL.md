---
name: using-workagent
description: Use when registering, listing, reading, updating, or deleting persistent task artifacts (specs, plans, prodtest plans, docs) with the workagent CLI, or when following core workagent CLI conventions.
---

# Using Workagent

Store specs, implementation plans, prodtest plans, reports, and other side/middle-task files in the persistent `workagent` artifact registry so they remain inspectable in the CLI and Web UI even after worktrees are cleaned up.

## Artifact Registry (`workagent artifact`)

- Artifacts get a stable `art_<8hex>` ID, append-only version history (`v1`, `v2`, …), and a **10 MiB** cap per snapshot.
- Registered artifacts **persist across `workagent cleanup`**, `link remove --hard-delete`, and `prodtest delete`. Only `workagent artifact delete <id>` removes them.
- Auto-detection when flags are omitted on `add` (and filename scoping on `read`):
  - `--worktree`: explicit flag → `WORKAGENT_WORKTREE_REF` → longest matching registered worktree from `cwd` → `""` (unscoped).
  - `--prodtest`: explicit flag → `WORKAGENT_PRODTEST_REF` → `""`.
- Kinds: `spec | plan | prodtest | doc | other` (defaults to `prodtest` when `--prodtest` is set, else `doc`).

### CRUD Commands

```bash
# Register a new artifact (returns art_<8hex>; pass --json for full metadata)
workagent artifact add docs/spec.md --kind spec --note "initial draft" --json
workagent artifact add prodtest-plan.md --prodtest github:OWNER/REPO#42 --json

# Register from stdin ('-' requires --name)
printf '# Summary\n' | workagent artifact add - --name summary.md --kind doc --json

# List artifacts (filter by --worktree, --prodtest, --kind, --name substring/glob)
workagent artifact list --worktree github:OWNER/REPO#42 --json
workagent artifact list --prodtest github:OWNER/REPO#42 --kind prodtest --json
workagent artifact list --name "*.md" --json

# Read latest version (or --version N) by ID or scoped filename
workagent artifact read art_a1b2c3d4
workagent artifact read art_a1b2c3d4 --version 1 --json
workagent artifact read prodtest-plan.md --worktree github:OWNER/REPO#42 --output /tmp/plan.md

# Append a new snapshot version (v2, v3, ...)
workagent artifact update art_a1b2c3d4 docs/spec-v2.md --note "addressed review" --json

# Delete permanently (non-TTY requires --yes)
workagent artifact delete art_a1b2c3d4 --yes --json
```

### Naming Conventions
- Use descriptive lowercase kebab-case basenames with proper extensions (e.g. `spec.md`, `implementation-plan.md`, `prodtest-plan.md`, `release-report.md`, `schema-diff.json`).
- Update an existing artifact with `workagent artifact update <art_id> <file>` instead of creating duplicate entries for revisions of the same deliverable.

## Core `workagent` CLI Conventions

- **Streams:** `stdout` emits command data only; logs, prompts, and errors go to `stderr`.
- **Machine output:** Pass `--json` on any command you parse (never scrape Rich tables).
- **Exit codes:** `0` ok, `1` error (check `stderr`), `2` usage/validation/ambiguity or `WAITING_USER_RESPONSE`, `130` interrupted.
- **Refs:** Accept full issue/PR URL, `OWNER/REPO#NUM`, Jira key (`PROJ-123`), branch, or worktree substring.
- **Safety:** Preview destructive commands with `--dry-run`; pass `--yes` in non-interactive shells.
- **Help:** `-h` / `--help` prints full agent-friendly help; `-hc` / `--help-compact` prints compact human help; `--help-json` emits structured JSON.

## Pipelines (`workagent pipeline`)

Orchestrate parallel waves (and optional DAG `depends_on` edges) of **flows** and bare **actions** across multiple worktrees, PRs/MRs, and issues via a detached SQLite-backed coordinator.

```bash
# Pre-flight validation (refs, DAG, intra-wave duplicates, active target collisions)
workagent pipeline validate --file pipe.yaml --json

# Launch from JSON/YAML spec, saved template, or repeatable --wave shorthand
workagent pipeline run --file pipe.yaml --detach --json
workagent pipeline run --template nightly --name release-wave --detach --json
workagent pipeline run --wave "action:start:o/r#1,action:start:o/r#2" --wave "action:review:o/r#1" --dry-run --json

# Inspect & control
workagent pipeline list --status running --json
workagent pipeline show pipe_a1b2c3d4 --json
workagent pipeline pause pipe_a1b2c3d4 --json
workagent pipeline resume pipe_a1b2c3d4 --json
workagent pipeline retry pipe_a1b2c3d4 --item a --json   # --fresh-retry and --prompt are mutually exclusive
workagent pipeline skip pipe_a1b2c3d4 --item a --reason "flaky" --json
workagent pipeline approve-gate pipe_a1b2c3d4 --json
workagent pipeline cancel pipe_a1b2c3d4 --yes --json
workagent pipeline delete pipe_a1b2c3d4 --yes --json      # terminal pipelines only

# Reusable templates
workagent pipeline template add --name "Nightly" --file pipe.yaml --label nightly --json
workagent pipeline template list --json
workagent pipeline template show nightly --json
workagent pipeline template update nightly --file pipe-v2.yaml --json
workagent pipeline template delete nightly --yes --json
```

- **Orchestrator linkage:** When `WORKAGENT_PARENT_RUN_ID` is set, `pipeline run` records it on the pipeline and child flows; use `--detach --json` to return `pipeline_id` immediately.
- **Collision guard:** Pre-flight refuses (exit `2` / HTTP `409`) if another active pipeline claims the same target; pass `--force` only when intentional.
- **Output propagation:** Downstream items receive upstream `{{items.<id>.<field>}}` interpolation, `WORKAGENT_PIPELINE_*` env vars, and a compact prompt context block (opt out with `inject_upstream_context: false`).

## Orchestrator Notifications (`workagent notify`)

Send a targeted nudge to an AI orchestrator session using canonical multi-harness URIs:
- `omp://session/<id>` or `omp://file/<abs-path>`
- `agy://conversation/<id>`
- `gmd://chat/<https-url>` (raw `https://gemini.google.com/...` is normalized automatically)

```bash
# Worker escalation (defaults to WORKAGENT_ORCHESTRATOR_URI when URI arg is omitted)
workagent notify --source worker --event worker_escalation --message "Spec is ambiguous on auth flow" --json

# Explicit target URI + stdin body + detached delivery
echo "Smoke check" | workagent notify agy://conversation/<id> --file - --detach --json
```

- **Engine owns lifecycle notifications:** `pipeline run` (and standalone `flow run`, suppressed when `WORKAGENT_PIPELINE_ID` is set) automatically emits `source=engine` notifications on `done`, `waiting_approval`, `failed`, `timeout`, and `item_failed` (plus opt-in `wave_done`; override via `--notify-on` / `notify_on`).
- **Worker escalations:** Use `source=worker` only for mid-run semantic escalations (e.g. ambiguous spec, missing secret). Never duplicate engine completion/failure notifications.
- **Rate limiting:** Worker sends are bounded per `(uri, pipeline_id|flow_id|run_id)` by `WORKAGENT_WORKER_NOTIFY_MAX` (default `5`) and `WORKAGENT_WORKER_NOTIFY_COOLDOWN_S` (default `30`).
