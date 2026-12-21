---
name: workagent-sync
description: Use when resolving merge conflicts or rebasing a branch onto its base branch in workagent sync.
---

# Workagent Sync

## Inputs

- `MODE` (required): `merge` or `rebase`.
- `BRANCH` (required): Target branch to sync and push.
- `BASE_BRANCH` (required): Base branch to merge from or rebase onto.
- `CONFLICTS` (optional): Conflicting file list (for `merge` mode).

## Instructions

Sync `{{BRANCH}}` with `{{BASE_BRANCH}}`:

- `merge` mode: resolve conflicts in `{{CONFLICTS}}`, complete the merge, commit, push to `origin/{{BRANCH}}`, and stop.
- `rebase` mode: rebase `{{BRANCH}}` onto `origin/{{BASE_BRANCH}}` (fetch origin first if needed, resolve conflicts and run `git rebase --continue`), push with `git push --force-with-lease origin {{BRANCH}}` (do not create merge commits), and stop.
- `CHANGELOG.md` conflict rule: keep every not-yet-released entry under `## Unreleased` — never move or rewrite one under a versioned `## vX` heading. Union both sides' Unreleased bullets (deduped) and leave already-released sections byte-identical.
- Push proof: show `git status` clean and `git log origin/{{BRANCH}}..HEAD` empty as proof the push landed — never stop on committed-but-unpushed state.
