# Issue #182 (PR 2): `@mynaui/icons-react` Icon Migration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Standardize all working web UI iconography on `@mynaui/icons-react` via a thin `web/src/components/ui/icon.tsx` wrapper with uniform stroke weight (`1.5`) and optical sizing, migrate all 61 files currently importing `lucide-react`, preserve backward compatibility for persisted custom-action icon names, and remove `lucide-react` from `web/package.json` (closes #182).

**Architecture:** `web/src/components/ui/icon.tsx` is the single icon entry point for `web/src/`. It normalizes MynaUI's stroke weight and size tokens (`xs`/`sm`/`default`/`lg`), enforces `aria-hidden` by default when unlabeled, and exports both semantic icon components and a backward-compatible lookup map for `ActionIcon.tsx` / `IconPicker.tsx` (eliminating `import * as icons from "lucide-react"`).

**Tech Stack:** React 18.3.1, TypeScript 5.9, Vite 7, `@mynaui/icons-react`, Vitest 3, Testing Library.

**Spec:** [`docs/superpowers/specs/2026-12-05-issue-182-web-ui-migration-design.md`](../specs/2026-12-05-issue-182-web-ui-migration-design.md)

**Prerequisite:** PR 1 (`docs/superpowers/plans/2026-12-05-issue-182-pr1-primitives-and-deverbosing.md`) is merged.

## Global Constraints

- **Single icon style across working UI (`web/design/02-ao-signature.md`):** Uniform `1.5` stroke weight; no mixing `lucide-react` and `@mynaui/icons-react` in working UI surfaces.
- **Zero broken custom-action icons:** Every one of the 82 curated names in `ACTION_ICONS` (`IconPicker.tsx`) plus lowercase variants (e.g. `"zap"`) must resolve to a valid icon in `ActionIcon.tsx` without any backend/SQLite migration.
- **No direct `@mynaui/icons-react` imports scattered across pages/components:** Import icons via `@/components/ui/icon` so stroke/size conventions stay enforced in one place.
- **Zero `lucide-react` imports remaining** at the end of PR 2 (or, if any strictly necessary fallback is kept inside `ui/icon.tsx`, document it explicitly in `web/DESIGN.md` — prefer clean inline 1.5px SVG inside `ui/icon.tsx` for any missing specialized git glyph so `lucide-react` can be fully uninstalled).

---

### Task 1: Install `@mynaui/icons-react` & Verify Symbol Coverage

**Files:**
- Modify: `web/package.json`
- Modify: `web/package-lock.json`

**Steps:**
- [ ] Install `@mynaui/icons-react` in `web/`:
  ```bash
  cd web && npm install @mynaui/icons-react
  ```
- [ ] Inspect `web/node_modules/@mynaui/icons-react` type definitions (`index.d.ts`) to confirm:
  1. Exact prop name for stroke width (`stroke` vs `strokeWidth`).
  2. Exact exported component names matching all 84 currently imported `lucide-react` symbols:
     - Navigation & chrome: `ArrowLeft`, `ChevronDown`, `ChevronRight`, `ChevronUp`, `ChevronsLeft`, `ChevronsRight`, `ChevronsUpDown`, `Compass`, `ExternalLink`, `LayoutDashboard`, `PanelRightClose`, `PanelRightOpen`, `Search`, `SearchX`, `Settings2`, `X`
     - Actions & editing: `Copy`, `Download`, `Edit2`, `GripVertical`, `Link2`, `Pencil`, `Play`, `Pause`, `Plus`, `Redo`, `RefreshCw`, `RotateCcw`, `Send`, `Square`, `Trash2`, `Undo2`, `Unlink`, `Wrench`
     - Status & feedback: `AlertCircle`, `AlertTriangle`, `Ban`, `Check`, `CheckCircle2`, `Circle`, `CircleAlert`, `CircleHelp`, `Clock`, `Info`, `Loader2`, `LoaderCircle`, `ShieldAlert`, `TriangleAlert`, `XCircle`
     - Git, code, & domain: `Bot`, `CalendarClock`, `ClipboardList`, `Cpu`, `FileCheck`, `FileCode2`, `FlaskConical`, `FolderGit2`, `FolderOpen`, `GitBranch`, `GitMerge`, `GitPullRequest`, `History`, `Kanban`, `Layers`, `Library`, `ListChecks`, `MessageSquare`, `MessagesSquare`, `Monitor`, `Moon`, `Rocket`, `Sparkles`, `SquareTerminal`, `Stethoscope`, `Sun`, `Table2`, `Tags`, `Terminal`, `Ticket`, `UserPlus`, `Workflow`, `Zap`
  3. Exact exported component names covering all 82 curated entries in `ACTION_ICONS` (`web/src/components/IconPicker.tsx`).
- [ ] Note any symbol without a direct MynaUI export (typically `GitPullRequest`, `GitMerge`, `GitBranch`, or `Stethoscope` if absent) so Task 2 provides either the verified MynaUI equivalent or a crisp 24×24 `strokeWidth={1.5}` SVG fallback inside `ui/icon.tsx`.

---

### Task 2: Build `web/src/components/ui/icon.tsx`, `ActionIcon.tsx`, and `IconPicker.tsx`

**Files:**
- Create: `web/src/components/ui/icon.tsx`
- Create: `web/src/components/ui/Icon.test.tsx`
- Modify: `web/src/components/ActionIcon.tsx`
- Modify: `web/src/components/IconPicker.tsx`

**Interfaces:**
- `web/src/components/ui/icon.tsx`:
  - `IconSize = "xs" | "sm" | "default" | "lg"` (`size-3`, `size-3.5`, `size-4`, `size-5`)
  - `IconProps`: `className?: string; size?: IconSize; strokeWidth?: number; "aria-label"?: string; "aria-hidden"?: boolean | "true" | "false"`
  - `wrapIcon(Component, displayName)` helper applying default `stroke={1.5}` (verified in Task 1), `shrink-0`, size class when no `size-*` class is passed, and `aria-hidden="true"` when `aria-label` is absent.
  - Exported wrapped icon components covering all 84 needed icons.
  - Exported `ACTION_ICON_REGISTRY: Record<string, IconComponent>` and `resolveActionIcon(name?: string | null): IconComponent` supporting all 82 `ACTION_ICONS` names (exact + case-insensitive) with fallback to the default `Zap` icon.
- `web/src/components/ActionIcon.tsx`:
  - Uses `resolveActionIcon(name)` from `@/components/ui/icon` (removes `import * as icons from "lucide-react"`).
- `web/src/components/IconPicker.tsx`:
  - Replaces `ChevronsUpDown` import from `lucide-react` with `@/components/ui/icon`.
  - Preserves `ACTION_ICONS` export (all 82 names verified to resolve to distinct, valid icons in `ACTION_ICON_REGISTRY`).

**Steps:**
- [ ] Implement `web/src/components/ui/icon.tsx` with `wrapIcon`, all 84 required icon exports, and `ACTION_ICON_REGISTRY` / `resolveActionIcon`.
- [ ] Update `web/src/components/ActionIcon.tsx` and `web/src/components/IconPicker.tsx`.
- [ ] Create `web/src/components/ui/Icon.test.tsx` verifying:
  - Default `aria-hidden="true"` when unlabeled, and `aria-label` preserved when supplied.
  - Every name in `ACTION_ICONS` resolves via `resolveActionIcon` without throwing and renders an `<svg>`.
  - Lowercase/trimmed stored names (e.g. `"zap"`, `"  Rocket  "`) resolve cleanly; unknown/empty names fall back to the default `Zap` icon.
- [ ] Run `cd web && npm run typecheck && npx vitest run src/components/ui/Icon.test.tsx`.

---

### Task 3: Migrate UI Primitives, Layout, and Core Status Components (Batch 1 — 13 files)

**Files:**
- Modify: `web/src/components/ui/accordion.tsx`
- Modify: `web/src/components/ui/checkbox.tsx`
- Modify: `web/src/components/ui/command.tsx`
- Modify: `web/src/components/ui/select.tsx`
- Modify: `web/src/components/StatusGlyph.tsx`
- Modify: `web/src/components/StatusFeedback.tsx`
- Modify: `web/src/components/StatusCells.tsx`
- Modify: `web/src/components/layout/AppLayout.tsx`
- Modify: `web/src/components/CommandPalette.tsx`
- Modify: `web/src/components/LaunchDrawer.tsx`
- Modify: `web/src/components/FieldHelp.tsx`
- Modify: `web/src/components/FormControls.tsx`
- Modify: `web/src/components/CopyCell.tsx`

**Steps:**
- [ ] Replace `lucide-react` imports with `@/components/ui/icon` across all 13 files.
- [ ] Verify `StatusGlyph.tsx` keeps exact 14px (`size-3.5`) fixed slot, `animate-spin motion-reduce:animate-none` on `working`, and distinct glyph shapes per `StatusTone`.
- [ ] Run `cd web && npm run typecheck && npx vitest run src/components/StatusCells.test.tsx src/components/CommandPalette.test.tsx src/components/LaunchDrawer.test.tsx src/components/FieldHelp.test.tsx src/components/FormControls.test.tsx`.

---

### Task 4: Migrate Form, Picker, Workflow, and Worktree Components (Batch 2 — 30 files)

**Files:**
- Modify: `web/src/components/ActionForm.tsx`
- Modify: `web/src/components/ActionsMenu.tsx`
- Modify: `web/src/components/CandidatesCard.tsx`
- Modify: `web/src/components/ChainEditor.tsx`
- Modify: `web/src/components/DashboardBulkMenu.tsx`
- Modify: `web/src/components/DeactivatedTable.tsx`
- Modify: `web/src/components/DeletedTable.tsx`
- Modify: `web/src/components/FlowTemplateForm.tsx`
- Modify: `web/src/components/FlowsMenu.tsx`
- Modify: `web/src/components/HarnessPicker.tsx`
- Modify: `web/src/components/ImmediateRunForm.tsx`
- Modify: `web/src/components/IssuesFilter.tsx`
- Modify: `web/src/components/LinkCards.tsx`
- Modify: `web/src/components/MessageRowActions.tsx`
- Modify: `web/src/components/ProdtestPlanViewer.tsx`
- Modify: `web/src/components/QuestionCard.tsx`
- Modify: `web/src/components/RelatedReposSelect.tsx`
- Modify: `web/src/components/ReleaseButton.tsx`
- Modify: `web/src/components/ReleaseCard.tsx`
- Modify: `web/src/components/RunActions.tsx`
- Modify: `web/src/components/RunsTable.tsx`
- Modify: `web/src/components/SearchableSelect.tsx`
- Modify: `web/src/components/SpawnedWorkersCard.tsx`
- Modify: `web/src/components/StatusActions.tsx`
- Modify: `web/src/components/StatusTableMain.tsx`
- Modify: `web/src/components/WorktreeBoardCard.tsx`
- Modify: `web/src/components/WorktreeDetail.tsx`
- Modify: `web/src/components/WorktreeFeedbackTimeline.tsx`
- Modify: `web/src/components/WorktreeFilterForm.tsx`
- Modify: `web/src/components/WorktreeWatcherOverrides.tsx`

**Steps:**
- [ ] Replace `lucide-react` imports with `@/components/ui/icon` across all 30 files.
- [ ] Ensure every icon-only button still carries `aria-label` and `Tooltip` where appropriate, and decorative icons remain `aria-hidden`.
- [ ] Run `cd web && npm run typecheck && npm test`.

---

### Task 5: Migrate All Page Components (Batch 3 — 18 files)

**Files:**
- Modify: `web/src/pages/Actions.tsx`
- Modify: `web/src/pages/Dashboard.tsx`
- Modify: `web/src/pages/Doctor.tsx`
- Modify: `web/src/pages/FlowTemplates.tsx`
- Modify: `web/src/pages/Flows.tsx`
- Modify: `web/src/pages/Launch.tsx`
- Modify: `web/src/pages/Links.tsx`
- Modify: `web/src/pages/MessageLaunch.tsx`
- Modify: `web/src/pages/Messages.tsx`
- Modify: `web/src/pages/NotFound.tsx`
- Modify: `web/src/pages/Prodtests.tsx`
- Modify: `web/src/pages/Repos.tsx`
- Modify: `web/src/pages/RunDetail.tsx`
- Modify: `web/src/pages/Runs.tsx`
- Modify: `web/src/pages/Schedules.tsx`
- Modify: `web/src/pages/Settings.tsx`
- Modify: `web/src/pages/Trackers.tsx`
- Modify: `web/src/pages/WorktreeWorkspace.tsx`

**Steps:**
- [ ] Replace `lucide-react` imports with `@/components/ui/icon` across all 18 page files.
- [ ] Verify zero remaining `lucide-react` imports anywhere in `web/src/`:
  ```bash
  grep -rn "lucide-react" web/src/ || true
  ```
  Expected output: empty.
- [ ] Run `cd web && npm run typecheck && npm test`.

---

### Task 6: Uninstall `lucide-react`, Update Docs, and Final Verification (Closes #182)

**Files:**
- Modify: `web/package.json`
- Modify: `web/package-lock.json`
- Modify: `web/DESIGN.md`
- Modify: `web/design/05-dependency-audit.md`

**Steps:**
- [ ] Uninstall `lucide-react`:
  ```bash
  cd web && npm uninstall lucide-react
  ```
- [ ] Update `web/DESIGN.md` (Decisions log) and `web/design/05-dependency-audit.md` to record `@mynaui/icons-react` adoption via `web/src/components/ui/icon.tsx` and removal of `lucide-react`.
- [ ] Run full verification suite:
  ```bash
  cd web && npm run typecheck && npm test && npm run build
  ```
- [ ] Confirm production bundle size in `vite build` output (removing `import * as icons from "lucide-react"` in `ActionIcon.tsx` should noticeably reduce bundle size).
- [ ] Verify dark + light theme optical consistency across `Dashboard`, `StatusTable`, `WorktreeBoard`, `CommandPalette`, `Settings`, `FlowTemplates`, and `Actions` (`IconPicker`).
