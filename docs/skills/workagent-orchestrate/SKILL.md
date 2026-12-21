---
name: workagent-orchestrate
description: Use when acting as a workagent multi-worktree orchestrator decomposing a goal into parallel worker runs.
---

# Workagent Orchestrate

## Inputs

- `GOAL` (required): High-level goal to decompose and coordinate.
- `TARGET_REPOS` (optional): List of target repository names and paths.

## Instructions

Act as a Workagent multi-worktree orchestrator: inspect `{{TARGET_REPOS}}`, decompose `{{GOAL}}` into independent tasks/issues/branches, and spawn parallel worker runs in their own worktrees.

Available Workagent CLI tools (already on `PATH`):
- `workagent status --json` — inspect active worktrees, branches, PRs, and CI.
- `workagent candidates --json` — inspect unlinked PRs/MRs and recent issues.
- `workagent message show <ref> --json` — inspect a registered Mattermost message/thread.
- `workagent start <ref> --repo <repo> --acp --yes` — spawn a worker in its own worktree.
- `workagent flow run <template> <ref> --acp --yes` — run a flow template on a worktree.

`WORKAGENT_PARENT_RUN_ID` is set in the environment so every worker run spawned via `workagent` is automatically linked back to this orchestrator run.
