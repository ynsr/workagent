# Tool-Bug Auto-Filing & Guarded Auto-Fix Flow Design

- **Issue:** `github:ynsr/workagent#367`
- **Depends on:** `#366` (Orchestrator URI, watchdog timeouts, auto-notify, and `workagent notify`)
- **Part of:** Multi-worktree pipeline orchestration & self-healing suite (`#364 -> #365 -> #366 -> #367`)
- **Date:** 2026-12-25
- **Status:** Draft for review

---

## 1. Problem & Goal

When an AI orchestrator investigates a `workagent pipeline` or `workagent flow` failure (triggered by `#366` engine notifications), the root cause is sometimes a bug in **`workagent` itself or a companion CLI tool** it invokes (`gitsmith`, `gemdelegate`/`gmd`, `lokiq`, `mm`/`mattermost-client-cli`, `agy-guard`, `jira-cli`, `envctl`, `ynsr-skills`, etc.) rather than a defect in the target repository or a transient outage.

Today, the orchestrator has no deterministic mechanism to:
1. Resolve a companion tool name to its authoritative GitHub `owner/repo` slug.
2. File a masked, deduplicated GitHub issue following the `create-github-issue` skill contract while recording an audit trail in SQLite and enforcing rate limits.
3. Optionally launch a bounded, non-recursive, non-releasing `workagent` auto-fix flow against the newly filed `<owner>/<repo>#<num>` issue when the repository is registered locally.
4. Surface linked tool-bug issues and auto-fix flows back on the originating pipeline item in CLI, REST API, notifications, and the `#370` Pipeline Web UI.

This spec defines the `tool_bugs` subsystem (`workagent tool-bug` CLI, Python service layer, SQLite persistence, REST endpoints, `PipelineBuilder` / `PipelineDetail` UI hooks, and `workagent-orchestrate` skill instructions).

---

## 2. Settled Architecture & Design Decisions

All design decisions were settled via brainstorming & grilling rounds:

1. **Detection & filing boundary:** AI orchestrators perform root-cause judgment during failure triage and invoke a single deterministic, idempotent Python command (`workagent tool-bug report`) that enforces evidence/confidence validation, tool-to-repo resolution, `create-github-issue` formatting & masking (`scripts/mask.py`), GitHub deduplication (`gh issue list` -> `create` or `comment`), SQLite audit persistence, rate limiting, recursion guards, and optional auto-fix flow dispatch.
2. **Tool-to-repo registry precedence:**
   1. Explicit user overrides in `workagent` config (`tool_bug.tool_repos`).
   2. Matching registered repository in `workagent repo list` (by repo name or alias, resolving its `github:` tracker slug).
   3. Fallback to `create-github-issue/config.yaml` (`tool_repos` map — resolved from `~/projects/personal/ynsr-skills/skills/create-github-issue/config.yaml`, `~/.agents/skills/create-github-issue/config.yaml`, `~/.gemini/skills/create-github-issue/config.yaml`, `~/.claude/skills/create-github-issue/config.yaml`, plus a built-in default fallback map if the skill directory is absent).
3. **Evidence & confidence gate:** Filing requires structured evidence (`tool`, `title`, `command`, `exit_code`, `fingerprint`, `log_excerpt`, `root_cause`, `category`) and `confidence` (`high | medium | low`).
   - Only `confidence == "high"` and a valid tool-bug category (excluding `target_repo_error` and `transient_external`) is eligible to auto-file on GitHub.
   - `medium` or `low` confidence records a `status="escalated"` diagnostic row in SQLite without calling `gh`, and instructs the orchestrator to escalate to the user.
4. **Auto-fix opt-in, allowlist & non-releasing template:**
   - Default **off** (`tool_bug.auto_fix_enabled: false`, pipeline spec `auto_fix_tool_bugs: false`, CLI `--auto-fix-tool-bugs` opt-in).
   - Optional allowlist (`tool_bug.auto_fix_allowlist: list[str]`): when empty/unset, defaults to any registered repo in `workagent repo list` whose tracker is `github:*`.
   - Configurable template (`tool_bug.auto_fix_template`), validated at config/launch time to **forbid `release`, `prodtest_run`, `rollback`, and `cleanup`** steps by default (hard-blocking `release` always). Default built-in step chain when no custom template is configured: `start -> review -> fix_comments` (PR-producing only; human reviews and merges).
5. **Hard recursion guard & rate/concurrency caps:**
   - Auto-fix flows are stamped in SQLite (`flows.origin = "auto_fix_tool_bug"`, `flows.source_bug_id = <tool_bug_id>`) and export `WORKAGENT_AUTO_FIX_BUG_ID=<tool_bug_id>` into their child environment.
   - Any attempt to file a tool bug or spawn an auto-fix flow from an originating flow/run/env tagged as an auto-fix flow is **hard-blocked** (recorded as `status="blocked_recursion"` with exit code `2` and structured JSON reason).
   - Configurable caps persisted and queried via SQLite:
     - `tool_bug.max_issues_per_24h` (default `5`)
     - `tool_bug.max_concurrent_auto_fix` (default `2`)
6. **Duplicate issue handling:** When `gh issue list` finds a strong open match (matching `fingerprint` in body/title or exact normalized title/component match), `workagent tool-bug report` posts a masked update comment (`gh issue comment`), records `action="commented"` in SQLite, and **skips** launching a new auto-fix flow if an active auto-fix flow or existing linked worktree/PR already exists for that `<owner>/<repo>#<num>` issue.
7. **Post-fix pipeline resumption:** The originating blocked pipeline/flow stays `paused` or `failed` until the human merges the auto-fix PR, upgrades/reinstalls the fixed tool if required, and explicitly clicks Resume/Retry. The filed issue URL and auto-fix flow ID are linked in SQLite and surfaced on the pipeline item.
8. **REST API & Web UI scope:** Expose `GET /api/tool-bugs` and `POST /api/tool-bugs/{id}/auto-fix`, add the opt-in `auto_fix_tool_bugs` toggle in `PipelineBuilder`, and render compact linked tool-bug / auto-fix chips on `PipelineDetail` items (no standalone full-page dashboard in v1).

---

## 3. Data Model & SQLite Schema

### 3.1 New Table: `tool_bugs`
Added to `SCHEMA` and idempotent migration in `src/workagent/store_sqlite.py` (with CDC triggers for `tool_bugs` so SSE pushes live updates to the Web UI):

```sql
CREATE TABLE IF NOT EXISTS tool_bugs (
  id TEXT PRIMARY KEY NOT NULL,              -- e.g. "bug_<12-hex>"
  tool_name TEXT NOT NULL,                   -- normalized tool key (e.g. "gitsmith", "workagent")
  target_repo TEXT NOT NULL DEFAULT '',      -- resolved "owner/repo" slug
  title TEXT NOT NULL,
  fingerprint TEXT NOT NULL,                 -- "<tool>:<component>:<error_key>"
  category TEXT NOT NULL DEFAULT 'tool_bug', -- tool_bug | target_repo_error | transient_external
  confidence TEXT NOT NULL DEFAULT 'medium', -- high | medium | low
  status TEXT NOT NULL DEFAULT 'recorded',   -- filed | commented | escalated | rate_limited | blocked_recursion | dry_run | failed
  issue_url TEXT NOT NULL DEFAULT '',
  issue_number INTEGER,
  issue_ref TEXT NOT NULL DEFAULT '',        -- "github:<owner>/<repo>#<num>"
  command TEXT NOT NULL DEFAULT '',
  exit_code INTEGER,
  root_cause TEXT NOT NULL DEFAULT '',
  expected TEXT NOT NULL DEFAULT '',
  actual TEXT NOT NULL DEFAULT '',
  workaround TEXT NOT NULL DEFAULT '',
  log_excerpt TEXT NOT NULL DEFAULT '',      -- always masked before storage & filing
  pipeline_id TEXT NOT NULL DEFAULT '',
  wave_index INTEGER,
  pipeline_item_id TEXT NOT NULL DEFAULT '',
  source_flow_id INTEGER,
  source_run_id INTEGER,
  auto_fix_requested INTEGER NOT NULL DEFAULT 0,
  auto_fix_status TEXT NOT NULL DEFAULT '',  -- '' | launched | skipped_disabled | skipped_not_allowed | skipped_duplicate | skipped_concurrency | blocked_recursion | failed
  auto_fix_flow_id INTEGER,
  auto_fix_error TEXT NOT NULL DEFAULT '',
  mask_summary TEXT NOT NULL DEFAULT '',
  error TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tool_bugs_fingerprint ON tool_bugs(fingerprint);
CREATE INDEX IF NOT EXISTS idx_tool_bugs_pipeline ON tool_bugs(pipeline_id, pipeline_item_id);
CREATE INDEX IF NOT EXISTS idx_tool_bugs_created ON tool_bugs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_tool_bugs_issue_ref ON tool_bugs(issue_ref);
```

### 3.2 Additive Columns on Existing Tables
- `flows`:
  - `origin TEXT NOT NULL DEFAULT ''` (`""` for normal flows, `"auto_fix_tool_bug"` for auto-fix flows)
  - `source_bug_id TEXT NOT NULL DEFAULT ''` (references `tool_bugs.id`)
- `pipelines`:
  - `auto_fix_tool_bugs INTEGER NOT NULL DEFAULT 0` (also accepted in pipeline YAML/JSON spec as `auto_fix_tool_bugs: true|false`, default `false`)

All additive columns use `ALTER TABLE ... ADD COLUMN` idempotent migrations in `store_sqlite.py`.

---

## 4. Configuration Schema

Stored under `"tool_bug"` in `config.json` (`src/workagent/store.py` helpers with defaults):

```json
{
  "tool_bug": {
    "auto_fix_enabled": false,
    "auto_fix_allowlist": [],
    "auto_fix_template": "",
    "max_issues_per_24h": 5,
    "max_concurrent_auto_fix": 2,
    "tool_repos": {},
    "skill_dir": ""
  }
}
```

- `auto_fix_enabled`: Global default (`false`). Overridden per pipeline via `auto_fix_tool_bugs: true` or per CLI call via `--auto-fix-tool-bugs` / `--no-auto-fix-tool-bugs`.
- `auto_fix_allowlist`: List of tool names or `owner/repo` slugs permitted for auto-fix. Empty list means "any registered repo in `workagent repo list` with a `github:` tracker".
- `auto_fix_template`: Named flow template label to use for auto-fix. When empty, uses the built-in 3-step PR chain `[{"kind": "start"}, {"kind": "review", "then_fix_comments": true}]` (or `start -> review -> fix_comments`). Any template containing a `release` step is rejected with a validation error.
- `max_issues_per_24h`: Max newly created GitHub issues (`status == "filed"`) across a rolling 24-hour window (default `5`; comments on existing issues do not consume the new-issue quota).
- `max_concurrent_auto_fix`: Max active (`pending | running | pausing | paused`) flows with `origin == "auto_fix_tool_bug"` (default `2`).
- `tool_repos`: Explicit `{tool_name: "owner/repo"}` overrides checked first.
- `skill_dir`: Optional override path to the `create-github-issue` skill directory.

---

## 5. Backend Modules & Service Design

### 5.1 `src/workagent/store_tool_bugs.py`
Pure SQLite CRUD and guardrail queries:
- `create_tool_bug(...) -> dict`
- `update_tool_bug(bug_id, **fields) -> dict | None`
- `get_tool_bug(bug_id) -> dict | None`
- `list_tool_bugs(pipeline_id=None, tool_name=None, status=None, limit=50) -> list[dict]`
- `list_tool_bugs_for_pipeline(pipeline_id) -> list[dict]` (for batch read-enrichment in `pipeline_read.py`)
- `count_filed_last_24h() -> int`
- `count_active_auto_fix_flows() -> int`
- `find_active_auto_fix_for_issue(issue_ref: str) -> dict | None` (checks active flows + existing open linked worktrees/PRs for `issue_ref`)
- `is_auto_fix_origin(flow_id=None, run_id=None) -> str | None` (checks `WORKAGENT_AUTO_FIX_BUG_ID` env var, `flows.origin`, and parent `runs.flow_id` chain)

### 5.2 `src/workagent/tool_bug_registry.py`
Tool-to-repo resolution & `create-github-issue` skill asset loader:
- `find_create_github_issue_skill_dir() -> Path | None`
- `load_skill_config(skill_dir) -> dict` (reads `default_labels`, `label_map`, `tool_repos` from `config.yaml`)
- `resolve_tool_repo(tool_name: str) -> tuple[str, str]` returning `(owner_repo, source)` where `source` is `"config" | "registered_repo" | "skill_config" | "builtin_default"` (raises `ToolRepoResolutionError` if unresolved).
- `resolve_registered_repo_for_slug(owner_repo: str) -> dict | None` (checks `workagent repo list` for a repo whose tracker matches `github:<owner_repo>` — required to launch an auto-fix flow).
- `mask_text_with_skill(text: str, skill_dir: Path | None) -> tuple[str, str]`: writes temp file, runs `python3 <skill_dir>/scripts/mask.py <tmp>` (falling back to built-in regex masking for tokens/keys/emails/passwords if `mask.py` is unavailable), returns `(masked_text, summary)`, removes temp file.

### 5.3 `src/workagent/tool_bug_service.py`
Core orchestration logic for reporting & auto-fixing:
1. **Recursion check:** If `is_auto_fix_origin(source_flow_id, source_run_id)` is truthy -> record `status="blocked_recursion"`, `auto_fix_status="blocked_recursion"`, return structured error without calling `gh` or spawning any flow.
2. **Evidence & category/confidence validation:**
   - Reject missing required fields (`tool_name`, `title`, `fingerprint`, `root_cause`).
   - If `category != "tool_bug"` or `confidence != "high"` -> mask excerpt, record `status="escalated"`, return structured result telling the orchestrator to escalate to the user.
3. **Repo resolution:** Resolve `target_repo` via `resolve_tool_repo(tool_name)`.
4. **Rate-limit check (for new issues):** Check `count_filed_last_24h() >= max_issues_per_24h`. If exceeded (and not `--issue-url` and no existing open match), record `status="rate_limited"` and return without creating an issue.
5. **Formatting & masking:** Build Markdown body matching `create-github-issue/references/templates.md` (`## Summary` with `Expected`, `Actual`, `Since / frequency`, `Workaround`, `Environment`, `Fingerprint`, `## Steps to reproduce`, `## Analysis & hypothesis`, collapsible `<details><summary>Logs & evidence (redacted)</summary>`, `## Acceptance criteria`) and mask via `mask_text_with_skill()`.
6. **Dry-run short-circuit:** If `dry_run=True`, return the resolved `target_repo`, masked body, planned action (`create` vs `comment` if dedup match found), and auto-fix eligibility without mutating GitHub or launching flows.
7. **GitHub dedup & filing (unless `--issue-url` supplied):**
   - Query `gh issue list --repo <owner/repo> --state open --search "<fingerprint>" --json number,title,url,body --limit 10` (plus fallback search on normalized title keywords).
   - **Strong match** (fingerprint substring match in title/body or exact normalized title match): post masked update comment via `gh issue comment <num> --repo <owner/repo> --body-file <tmp>`, set `status="commented"`.
   - **No strong match**: intersect desired labels (`ai-created`, `bug`) with `gh label list --repo <owner/repo> --json name`, run `gh issue create --repo <owner/repo> --title <title> --body-file <tmp> [--label ...]`, parse URL & number, set `status="filed"`.
8. **Optional auto-fix flow trigger (`trigger_auto_fix`):**
   - Evaluates: (a) `auto_fix_requested` (CLI flag / pipeline setting / config default), (b) recursion guard, (c) repo registered locally in `workagent repo list`, (d) repo/tool passes `auto_fix_allowlist`, (e) no active auto-fix flow or existing linked worktree/PR for `issue_ref` (`skipped_duplicate`), (f) `count_active_auto_fix_flows() < max_concurrent_auto_fix` (`skipped_concurrency`), (g) template has no `release` step.
   - When all checks pass: spawns a detached `workagent flow run` targeting `github:<owner>/<repo>#<num>` with `origin="auto_fix_tool_bug"`, `source_bug_id=<bug_id>`, `--yes --json`, and updates `tool_bugs.auto_fix_flow_id` + `auto_fix_status="launched"`.
   - Never mutates the originating pipeline's state (original pipeline remains paused/failed for manual resume after merge/reinstall).

### 5.4 Pipeline Read-Enrichment (`src/workagent/pipeline_read.py`)
- Extend `enrich_pipeline_detail()` to batch-attach `tool_bugs: list[dict]` (compact summaries: `id`, `tool_name`, `target_repo`, `status`, `issue_url`, `issue_ref`, `auto_fix_status`, `auto_fix_flow_id`) onto each matching `PipelineItem` (matched by `pipeline_item_id`) and top-level `tool_bugs` on `PipelineDetail`.

---

## 6. CLI Surface (`src/workagent/cli_tool_bug.py`)

Registered as `workagent tool-bug` in `src/workagent/cli.py` (with full help metadata in `cli_help_catalog.py` & `cli_help_subcommands.py`):

- `workagent tool-bug report`:
  - `--tool <name>` (required)
  - `--title <text>` (required)
  - `--fingerprint <tool:component:key>` (required)
  - `--root-cause <text>` (required)
  - `--command <cmd>` / `--exit-code <int>` / `--expected <text>` / `--actual <text>` / `--workaround <text>`
  - `--log-file <path>` or `--log-excerpt <text>`
  - `--category <tool_bug|target_repo_error|transient_external>` (default `tool_bug`)
  - `--confidence <high|medium|low>` (default `high`)
  - `--pipeline-id <id>` / `--wave-index <int>` / `--item-id <id>` / `--flow-id <int>` / `--run-id <int>` (auto-reads `WORKAGENT_PARENT_RUN_ID` when omitted)
  - `--issue-url <url>` (record/auto-fix an issue already filed via `create-github-issue`)
  - `--auto-fix / --no-auto-fix` (overrides config/pipeline default)
  - `--dry-run`, `--json`
- `workagent tool-bug list [--pipeline-id <id>] [--tool <name>] [--status <status>] [--limit 50] [--json]`
- `workagent tool-bug show <bug_id> [--json]`
- `workagent tool-bug auto-fix <bug_id> [--template <label>] [--dry-run] [--json]` (manually trigger auto-fix for a previously filed/escalated bug, still enforcing recursion, allowlist, duplicate, and concurrency guardrails).
- `workagent pipeline run` also accepts `--auto-fix-tool-bugs` (persisted to `pipelines.auto_fix_tool_bugs` and surfaced in orchestrator notifications).

---

## 7. REST API & Web UI Integration

### 7.1 REST Endpoints (`src/workagent/web_tool_bugs_routes.py`)
- `GET /api/tool-bugs?pipeline_id=&tool_name=&status=&limit=` -> `{"tool_bugs": [...], "count": N}`
- `GET /api/tool-bugs/{bug_id}` -> `{"tool_bug": {...}}`
- `POST /api/tool-bugs/{bug_id}/auto-fix` (optional body `{"template": "..."}`) -> triggers guarded auto-fix flow; returns `200 {"tool_bug": {...}, "flow_id": ...}` or `409` on recursion/concurrency/duplicate/not-allowed guardrails.
- `POST /api/pipelines` accepts optional `auto_fix_tool_bugs: bool` (forwarded from spec or payload).
- `GET /api/pipelines/{pipeline_id}` includes `auto_fix_tool_bugs` and enriched `tool_bugs` per item & top-level.
- Update `web/API_CONTRACT.md` and `web/FEATURE_INVENTORY.md`.

### 7.2 Web UI (`web/src/...`)
Follows `web/DESIGN.md` strictly (zero new npm dependencies, semantic tokens, sentence case, zero raw `<button>`):
- **CDC SSE (`web/src/hooks/useServerEvents.ts`):** Invalidate `toolBugs` and `pipelines` queries when `tool_bugs` table changes.
- **API & Queries (`web/src/lib/api.ts`, `web/src/lib/queries.ts`):** Add `ToolBugSummary`, `api.toolBugs()`, `api.triggerToolBugAutoFix()`, `useToolBugs()`, `useTriggerToolBugAutoFix()`.
- **`PipelineBuilder` (`web/src/pages/PipelineBuilder.tsx` & `pipelineBuilderSpec.ts`):** Add an opt-in checkbox/toggle `"Auto-fix detected tool bugs"` (`auto_fix_tool_bugs`, default off) with helper copy noting PR-only non-releasing guardrails.
- **`PipelineItemRow` (`web/src/components/PipelineItemRow.tsx`):** When `item.tool_bugs` is non-empty, render compact linked chips showing:
  - GitHub issue link (`<owner>/<repo>#<num>`) with status icon
  - Linked auto-fix flow link (`/runs?tab=flows&flow=<id>`) if launched, or a subtle `"Auto-fix"` trigger button (`size="xs" variant="quiet"`) if filed with no auto-fix flow yet.

---

## 8. Orchestrator Skill & Notifications Integration

- **`src/workagent/notify_service.py`:** Include `auto_fix_tool_bugs: bool` in pipeline failure notification payloads so the orchestrator knows whether opt-in auto-fix is enabled for that pipeline.
- **`docs/skills/workagent-orchestrate/SKILL.md`:** Add a dedicated **"Tool-Bug Filing & Optional Auto-Fix (#367)"** section under Autonomous Recovery instructing the orchestrator:
  1. Distinguish `workagent`/companion-tool defects from target-repo test/build errors and transient external outages.
  2. When confident (`high`), call `workagent tool-bug report --tool <name> --title ... --fingerprint ... --root-cause ... --pipeline-id ... --item-id ... [--auto-fix] --json` (which handles `create-github-issue` masking, deduplication, rate limits, and recursion guards).
  3. On `escalated`, `rate_limited`, or `blocked_recursion`, stop and report the redacted diagnostic summary to the user without retrying filing.

---

## 9. Testing & Verification Plan

- **Backend unit & integration tests (`pytest`):**
  - `tests/test_store_tool_bugs.py`: SQLite schema migration, CRUD, 24h window counting, active auto-fix concurrency counting, recursion origin detection (`flows.origin`, `WORKAGENT_AUTO_FIX_BUG_ID`), duplicate active-flow/worktree detection.
  - `tests/test_tool_bug_registry.py`: 3-layer tool-to-repo precedence (config override > registered repo > `create-github-issue/config.yaml` > built-in fallback), `mask.py` invocation & fallback redaction.
  - `tests/test_tool_bug_service.py`: confidence/category gating (`high` vs `medium`/`low` escalation), strong-match dedup commenting vs new issue creation, label intersection, 24h rate limit, recursion hard-block, auto-fix opt-in/allowlist/concurrency/duplicate/no-release-template guardrails, `--dry-run`, `--issue-url`.
  - `tests/test_cli_tool_bug.py` & `tests/test_webapp_tool_bugs.py`: CLI subcommands (`--json`), REST endpoints (`GET /api/tool-bugs`, `POST /api/tool-bugs/{id}/auto-fix`, `409` guardrail errors), and `pipeline_read` enrichment.
- **Frontend tests (`vitest`):**
  - `PipelineBuilder.test.tsx`: `auto_fix_tool_bugs` toggle defaults off and serializes into spec.
  - `PipelineDetail.test.tsx`: renders linked tool-bug issue chip, auto-fix flow link, and manual auto-fix trigger button.
  - `useServerEvents.test.tsx`: `tool_bugs` CDC event invalidates `toolBugs` and `pipelines` queries.
- **Verification gates:** `uv run pytest -q`, `cd web && npm test && npm run typecheck && npm run build`, `npx eslint` on all touched web files, and `DESIGN.md` token audit.
