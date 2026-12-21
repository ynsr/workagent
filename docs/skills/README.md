# Workagent Harness Skills

Compact skill definitions referenced by `workagent` AI harness prompts instead of repeating bulky fixed instructions on every run.

When `workagent` builds a prompt:
- For the `gmd` (Gemini Web) harness, skills are referenced as `@<skill_name>`.
- For all other harnesses (`agy`, `omp`, etc.), skills are referenced as `<skill_name>`.

| Skill | Used by |
|---|---|
| `workagent-start` | `workagent start` (issue/PR start, worktree re-launch, `--plan`) |
| `workagent-review` | `workagent review` |
| `workagent-fix-comments` | `workagent review --fix-comments` |
| `workagent-sync` | `workagent sync` (merge conflict & rebase), `workagent release fix` rebase fallback |
| `workagent-fix-ci` | `workagent fix-ci`, `watcher` CI fix, `workagent release fix` CI step |
| `workagent-cleanup-fix-tests` | `workagent cleanup` auto-fix pre-release tests |
| `workagent-orchestrate` | `workagent orchestrate` |
| `workagent-draft-reply` | `workagent message draft-reply` |
