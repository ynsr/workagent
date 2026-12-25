---
name: workagent-start
description: Use when starting or resuming work on an issue or PR/MR in a workagent-managed worktree.
---

# Workagent Start

## Inputs

- `ISSUE_REF` (required): Issue key/URL or PR/MR URL to work on.
- `WORKTREE` (optional): Target git worktree path.
- `BRANCH` (optional): Existing branch to commit and push to.
- `PLAN_MODE` (optional, default `false`): When `true`, plan only — do not implement.
- `RELATED_WORKTREES` (optional): Additional repo worktrees for cross-repo changes.

## Instructions

Work on `{{ISSUE_REF}}` inside `{{WORKTREE}}` (and any `{{RELATED_WORKTREES}}` when cross-repo changes apply).

- If `{{PLAN_MODE}}` is `true`:
  - No implementation. Use the `brainstorming` and `grilling` skills against the request/prompt.
  - Write the spec and plan Markdown files, commit, push to `origin/{{BRANCH}}`, open a PR/MR to the default branch, and stop.
- Otherwise:
  - If any spec/plan files exist in the worktree or repo, read and use them before implementing.
- Fast single-turn self-review (especially on harnesses without in-process subagents like `gmd`):
  - Before implementing from a new spec + plan, run:
    `workagent quick-review --type spec-plan --files <spec.md> <plan.md> --json`
    (checks both documents together in one fresh-context turn for contradictions, missing acceptance criteria, and mismatched paths/APIs).
  - After a focused task commit, run:
    `workagent quick-review --type task --diff HEAD~1..HEAD [--spec <plan.md>] [--task-section "<heading>"] --json`
    (add `--fail-on-changes` to gate scripts on exit code `1`).
  - Pass `--dry-run --json` to preview the resolved harness, command, and bundled prompt size without invoking the harness.
- At the end of the session:
  - If there are production-affecting code changes (prod source, docs, or config), commit, push to `origin/{{BRANCH}}`, and open a PR/MR to the default branch. Opening PR/MR to the default branch IS MANDATORY and is a **MUST HAVE** for prod-affecting changes.
  - If there are no code changes, do not commit — report that.
  - For non-prod work (testing released features/bugs, reports, analysis, ops tasks), do not push or open a PR/MR.
- Branch contract: commit in `{{WORKTREE}}` and push only to `origin/{{BRANCH}}`. Never create or push a different branch.
