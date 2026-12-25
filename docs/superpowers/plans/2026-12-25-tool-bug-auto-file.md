# Tool-Bug Auto-Filing & Guarded Auto-Fix Flow Implementation Plan

> **For agentic workers:** Follow TDD (write failing test -> verify failure -> implement minimal code -> verify pass -> commit per task). Keep every new source file `<=500` lines. Zero new npm dependencies.

**Goal:** Implement `github:ynsr/workagent#367` per `docs/superpowers/specs/2026-12-25-tool-bug-auto-file-design.md`.

**Architecture:** Deterministic Python `tool_bug` service (`store_tool_bugs.py`, `tool_bug_registry.py`, `tool_bug_service.py`) invoked by AI orchestrators via `workagent tool-bug report`, backed by SQLite `tool_bugs` table + CDC triggers, `create-github-issue` masking/template integration, REST API endpoints, `PipelineBuilder`/`PipelineDetail` UI hooks, and `workagent-orchestrate/SKILL.md` instructions.

---

## Task 1: SQLite Schema, Migrations, Config Defaults, and `store_tool_bugs.py`
**Files:**
- Modify: `src/workagent/store_sqlite.py` (add `tool_bugs` table + indexes + CDC trigger registration; additive `flows.origin`, `flows.source_bug_id`, `pipelines.auto_fix_tool_bugs` migrations)
- Modify: `src/workagent/store.py` (add `tool_bug_config()` helper returning merged defaults for `auto_fix_enabled`, `auto_fix_allowlist`, `auto_fix_template`, `max_issues_per_24h`, `max_concurrent_auto_fix`, `tool_repos`, `skill_dir`)
- Modify: `src/workagent/store_flows.py` (accept optional `origin=""` and `source_bug_id=""` in `create_flow()` and expose in flow row dict)
- Modify: `src/workagent/store_pipelines.py` (persist & return `auto_fix_tool_bugs` boolean on pipeline create/get/list)
- Create: `src/workagent/store_tool_bugs.py` (CRUD, `list_tool_bugs_for_pipeline`, `count_filed_last_24h`, `count_active_auto_fix_flows`, `find_active_auto_fix_for_issue`, `is_auto_fix_origin`)
- Create: `tests/test_store_tool_bugs.py`

**Verification:** `uv run pytest tests/test_store_tool_bugs.py tests/test_store_pipelines.py -q`

---

## Task 2: Tool-to-Repo Registry & `create-github-issue` Masking Wrapper (`tool_bug_registry.py`)
**Files:**
- Create: `src/workagent/tool_bug_registry.py`
  - `find_create_github_issue_skill_dir()` (checks `config.tool_bug.skill_dir`, `~/projects/personal/ynsr-skills/skills/create-github-issue`, `~/.agents/skills/create-github-issue`, `~/.gemini/skills/create-github-issue`, `~/.claude/skills/create-github-issue`)
  - `load_skill_config()` (parses `config.yaml` via PyYAML with built-in default fallback map)
  - `resolve_tool_repo(tool_name)` (3-layer precedence: `config.tool_bug.tool_repos` -> registered repo in `workagent repo list` -> `create-github-issue/config.yaml` -> built-in defaults)
  - `resolve_registered_repo_for_slug(owner_repo)`
  - `mask_text_with_skill(text, skill_dir)` (invokes `scripts/mask.py` on temp file + built-in regex fallback)
  - `format_bug_issue_body(...)` (formats per `create-github-issue/references/templates.md`)
- Create: `tests/test_tool_bug_registry.py`

**Verification:** `uv run pytest tests/test_tool_bug_registry.py -q`

---

## Task 3: Core Filing, Dedup, Rate-Limit & Guarded Auto-Fix Service (`tool_bug_service.py`)
**Files:**
- Create: `src/workagent/tool_bug_service.py`
  - `report_tool_bug(...)`: recursion check -> evidence/category/confidence gate (`high` files, `medium`/`low` escalates) -> repo resolution -> 24h rate limit -> format & mask -> `--dry-run` short-circuit -> `gh issue list` strong-match dedup (`gh issue comment` vs `gh issue create` with label intersection, or `--issue-url` record) -> SQLite `tool_bugs` persistence -> optional `trigger_auto_fix(...)`
  - `trigger_auto_fix(bug_id, template=None, dry_run=False)`: enforces recursion block, local repo registration, `auto_fix_allowlist`, duplicate active flow/worktree/PR check, `max_concurrent_auto_fix`, and no-`release` template validation; spawns detached `workagent flow run` with `origin="auto_fix_tool_bug"`, `source_bug_id=bug_id`, and `WORKAGENT_AUTO_FIX_BUG_ID` env var
- Modify: `src/workagent/cli_flow_run.py` (accept `--origin` and `--source-bug-id` hidden/internal options, pass into `create_flow()`, export `WORKAGENT_AUTO_FIX_BUG_ID` into child harness env when set)
- Create: `tests/test_tool_bug_service.py`

**Verification:** `uv run pytest tests/test_tool_bug_service.py -q`

---

## Task 4: CLI Surface (`workagent tool-bug`), Pipeline Flag, Notifications & Skill Docs
**Files:**
- Create: `src/workagent/cli_tool_bug.py` (`report`, `list`, `show`, `auto-fix` subcommands with `--json`, `--dry-run`)
- Modify: `src/workagent/cli.py` (import `cli_tool_bug` to register `tool-bug`)
- Modify: `src/workagent/cli_help_catalog.py` & `src/workagent/cli_help_subcommands.py` (register `tool-bug` help metadata)
- Modify: `src/workagent/pipeline_spec.py` & `src/workagent/cli_pipeline.py` (accept `auto_fix_tool_bugs` in spec and `--auto-fix-tool-bugs` flag on `pipeline run`)
- Modify: `src/workagent/notify_service.py` (include `auto_fix_tool_bugs` in pipeline failure notification payload)
- Modify: `docs/skills/workagent-orchestrate/SKILL.md` (add Tool-Bug Filing & Optional Auto-Fix `#367` instructions)
- Create: `tests/test_cli_tool_bug.py`

**Verification:** `uv run pytest tests/test_cli_tool_bug.py tests/test_webapp_data.py::test_specs_mirror_cli_flags -q`

---

## Task 5: REST API Routes & Pipeline Read-Enrichment
**Files:**
- Create: `src/workagent/web_tool_bugs_routes.py` (`GET /api/tool-bugs`, `GET /api/tool-bugs/{bug_id}`, `POST /api/tool-bugs/{bug_id}/auto-fix` with `409` on guardrail rejections)
- Modify: `src/workagent/webapp.py` (register `register_tool_bugs_routes(app)`)
- Modify: `src/workagent/web_pipelines_routes.py` (accept `auto_fix_tool_bugs` on `POST /api/pipelines`)
- Modify: `src/workagent/pipeline_read.py` (batch-attach `tool_bugs` summaries onto `PipelineDetail` and matching `PipelineItem` rows)
- Modify: `web/API_CONTRACT.md` & `web/FEATURE_INVENTORY.md`
- Create: `tests/test_webapp_tool_bugs.py`

**Verification:** `uv run pytest tests/test_webapp_tool_bugs.py tests/test_webapp_pipelines.py -q`

---

## Task 6: Web UI Integration (`PipelineBuilder`, `PipelineItemRow`, CDC SSE)
**Files:**
- Modify: `web/src/lib/api.ts` (add `ToolBugSummary`, `auto_fix_tool_bugs` on pipeline types, `api.toolBugs()`, `api.triggerToolBugAutoFix()`)
- Modify: `web/src/lib/queries.ts` (add `queryKeys.toolBugs`, `useToolBugs()`, `useTriggerToolBugAutoFix()`)
- Modify: `web/src/hooks/useServerEvents.ts` & `web/src/hooks/useServerEvents.test.tsx` (invalidate `toolBugs` + `pipelines` on `tool_bugs` CDC events)
- Modify: `web/src/lib/pipelineBuilderSpec.ts` & `web/src/pages/PipelineBuilder.tsx` (add opt-in `"Auto-fix detected tool bugs"` checkbox defaulting to `false`, serialized to `auto_fix_tool_bugs`)
- Modify: `web/src/components/PipelineItemRow.tsx` (render compact linked tool-bug GitHub issue chip + auto-fix flow link or manual `"Auto-fix"` trigger button)
- Modify: `web/src/pages/PipelineBuilder.test.tsx` & `web/src/pages/PipelineDetail.test.tsx`

**Verification:** `cd web && npx vitest run src/pages/PipelineBuilder.test.tsx src/pages/PipelineDetail.test.tsx src/hooks/useServerEvents.test.tsx`

---

## Task 7: Changelog, Full Verification Gates & PR
**Files:**
- Modify: `CHANGELOG.md` (add `- Add tool-bug auto-filing CLI/service, create-github-issue integration, guarded auto-fix flows, REST API, and Pipeline UI links [367]` under `## Unreleased`)

**Verification Gates:**
- `uv run pytest -q` (full backend suite)
- `cd web && npm test && npm run typecheck && npm run build`
- `cd web && npx eslint <all modified web files>` (0 errors, 0 warnings)
- `rg -n "<button|#[0-9a-fA-F]{3,8}|\buppercase\b" web/src/pages/Pipeline*.tsx web/src/components/Pipeline*.tsx`
- File line-count check: every new source file `<=500` lines
- Push branch `367--auto-file-github-issues-for-detected-bugs-in-worka` and open PR via `@opening-pull-requests` skill (`Closes #367`).
