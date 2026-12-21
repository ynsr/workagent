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
- Validate each comment against the code and PR/MR description independently, without blindly trusting the original comment; apply only findings that hold up and briefly note any skipped with reasons.
- Resolve/close every comment you fixed or verified as already addressed.
- Top-level bot comments (`# Code Review`): count as resolved when natively resolved OR reacted with a rocket emoji. Skip already-resolved bot comments; when resolving a top-level bot comment, resolve it natively (where supported) and react with a rocket emoji. Do NOT react with emojis on inline comments — resolve inline threads natively only.
- Commit in `{{WORKTREE}}` and push only to `origin/{{BRANCH}}`. Never create or push a different branch.
- At the end, report per comment (fixed, already-addressed, or skipped with reason) and confirm every thread is resolved or closed.
