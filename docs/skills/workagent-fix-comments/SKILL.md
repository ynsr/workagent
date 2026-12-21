---
name: workagent-fix-comments
description: Use when addressing open review comments on a PR/MR in a workagent-managed worktree.
---

# Workagent Fix Comments

## Inputs

- `PR_URL` (required): Pull Request or Merge Request URL.
- `WORKTREE` (optional): Target git worktree path.
- `BRANCH` (optional): Branch to commit and push fixes to.
- `PRODTEST_WARNING` (optional): Stale/invalid prodtest plan warning when the PR/MR touches `.workagent/prodtest/plans/`.

## Instructions

Fix all open (unresolved) review comments on `{{PR_URL}}`.

- Use the `receiving-code-review` skill before implementing any feedback.
- If `{{PRODTEST_WARNING}}` is present, obey it before fixing review comments against a stale or invalid prodtest plan.
- Fetch every open/unresolved thread and every plain PR/MR comment not marked resolved.
- Validate each comment against the code and PR/MR description; apply only findings that hold up and briefly note any skipped with reasons.
- Resolve/close every comment you fixed or verified as already addressed.
- Bot comments (`# Code Review`): count as resolved when natively resolved OR when the second non-empty line matches `Status:\s+RESOLVED` (case-insensitive). Skip already-resolved bot comments; when resolving one, both resolve it natively (where supported) and insert `Status: RESOLVED` as the new second line.
- Commit in `{{WORKTREE}}` and push only to `origin/{{BRANCH}}`. Never create or push a different branch.
- At the end, report per comment (fixed, already-addressed, or skipped with reason) and confirm every thread is resolved or closed.
