---
name: workagent-review
description: Use when reviewing a PR/MR in a workagent-managed worktree.
---

# Workagent Review

## Inputs

- `PR_URL` (required): Pull Request or Merge Request URL to review.
- `WORKTREE` (optional): Target git worktree path.
- `BRANCH` (optional): Source branch of the PR/MR.
- `POST_COMMENTS` (optional, default `false`): Auto-post all comments without waiting for user approval.
- `AUTO_FIX` (optional, default `false`): Auto-fix identified issues after yielding without waiting for user approval.
- `PRODTEST_PLAN_CHANGED` (optional, default `false`): True when the PR/MR touches `.workagent/prodtest/plans/`.

## Instructions

Review `{{PR_URL}}` using the `reviewing-prs-unattended` skill.

- If `{{POST_COMMENTS}}` is `true`: at the end of the session, auto-post all PR/MR review comments and inline notes for every issue identified without waiting for user approval.
- Otherwise (`{{POST_COMMENTS}}` is `false`): present the proposed review comments and inline notes for user approval before posting.
- If `{{AUTO_FIX}}` is `true`: auto-fix all identified issues after yielding and do not wait for user approval.
- If `{{PRODTEST_PLAN_CHANGED}}` is `true`:
  - Confirm the plan under `.workagent/prodtest/plans/` covers the PR/MR diff (subjects, risks, version gate).
  - Flag missing subjects, stale diff hashes, or `[HUMAN]` placeholders.
- Branch contract: if committing fixes, commit in `{{WORKTREE}}` and push only to `origin/{{BRANCH}}`. Never create or push a different branch.
