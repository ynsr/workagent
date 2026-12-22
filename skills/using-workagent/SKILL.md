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
