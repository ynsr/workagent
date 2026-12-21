---
name: workagent-fix-ci
description: Use when diagnosing and fixing failing CI checks on a branch or PR/MR.
---

# Workagent Fix CI

## Inputs

- `BRANCH` (optional): Branch whose CI checks failed.
- `CI_URL` (optional): Failing CI pipeline or job URL.
- `FAILING_CHECKS` (optional): Failing check names, statuses, URLs, and terminal log tails.

## Instructions

Investigate and fix the failing CI checks listed in `{{FAILING_CHECKS}}` (or at `{{CI_URL}}`).

- Diagnose the root cause from the failure logs and code.
- Fix the code, tests, or configuration — never delete, skip, xfail, or weaken tests just to turn CI green.
- Re-run the relevant checks/tests locally to verify the fix.
- Leave `git status` clean, commit your fix, and push to `origin/{{BRANCH}}` (never create or push a different branch).
