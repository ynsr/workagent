---
name: workagent-cleanup-fix-tests
description: Use when auto-fixing failing pre-release tests during workagent cleanup.
---

# Workagent Cleanup Fix Tests

## Inputs

- `REPO` (required): Repository name or path.
- `BRANCH` (required): Branch under test.
- `FAILED_CMD` (required): Test command that failed.
- `ATTEMPT` (required): Current attempt ratio (e.g. `1/2`).
- `DIAGNOSTICS` (required): Failure summary and output.
- `ECOSYSTEM_HINTS` (optional): Language/build-tool-specific hints.

## Instructions

Fix the pre-release test failure reported in `{{DIAGNOSTICS}}` for `{{REPO}}` on `{{BRANCH}}` (failed command: `{{FAILED_CMD}}`, attempt `{{ATTEMPT}}`).

- Diagnose the root cause and fix the code, tests, or dependencies (apply `{{ECOSYSTEM_HINTS}}` when relevant).
- You are FORBIDDEN from deleting, skipping, xfailing, or weakening tests just to make the suite pass.
- Re-run the relevant tests locally to verify your fix.
- Leave `git status` clean; if you changed repo files, commit your fix and push to `origin/{{BRANCH}}` (verify `git log origin/{{BRANCH}}..HEAD` is empty).
