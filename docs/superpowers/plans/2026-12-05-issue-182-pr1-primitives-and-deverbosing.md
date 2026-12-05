# Issue #182 (PR 1): Interaction Primitives & De-Verbosing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Adopt `@radix-ui/react-accordion`, `@radix-ui/react-tabs`, `cmdk`, `motion`, and `@dnd-kit/{core,sortable,utilities}` behind thin `web/src/components/ui/` wrappers, migrate `CommandPalette`, `TabbedPage`, `RepoTabs`, `Launch` tabs, `ChainEditor`, and `LaunchDrawer`, and execute the web UI de-verbosing and minimalism pass.

**Architecture:** Each new UI library is wrapped once in `web/src/components/ui/` following `web/DESIGN.md` and `web/design/02-ao-signature.md`. `<MotionConfig reducedMotion="user">` is mounted once at the app root in `web/src/main.tsx`. `WorktreeBoard` stays strictly state-derived (no DnD), and `StatusTable` rows remain static.

**Tech Stack:** React 18.3.1, TypeScript 5.9, Vite 7, Tailwind CSS v4, Vitest 3, Testing Library.

**Spec:** [`docs/superpowers/specs/2026-12-05-issue-182-web-ui-migration-design.md`](../specs/2026-12-05-issue-182-web-ui-migration-design.md)

## Global Constraints

- **No icon library changes in PR 1:** Keep `lucide-react` in PR 1; `@mynaui/icons-react` is strictly PR 2.
- **React 18.3.1 compatibility:** Do not upgrade `react`, `react-dom`, `vite`, or `tailwindcss`.
- **Compositor-only motion `<=150ms`:** Only animate `transform` and `opacity`; never slide dialogs sideways; never animate `StatusTable` rows.
- **`WorktreeBoard.tsx` stays read-only / state-derived:** Zero drag-and-drop on board cards or lanes.
- **Preserve `AcpTranscript.tsx` native `<details>`:** `AcpTranscript.test.tsx` explicitly tests native `<details open>` tool call disclosure.
- **Verification command after every major milestone:** `cd web && npm run typecheck && npm test && npm run build`.

---

### Task 1: Install PR 1 Dependencies & Add Glass Surface Utility

**Files:**
- Modify: `web/package.json`
- Modify: `web/package-lock.json`
- Modify: `web/src/index.css`

**Steps:**
- [ ] Install the 7 PR 1 packages in `web/`:
  ```bash
  cd web && npm install @radix-ui/react-accordion @radix-ui/react-tabs cmdk motion @dnd-kit/core @dnd-kit/sortable @dnd-kit/utilities
  ```
- [ ] Verify peer dependency resolution with React 18.3.1 (`npm ls react`).
- [ ] Add `.surface-glass` utility to `web/src/index.css` implementing AO's transient glass rule (`web/design/02-ao-signature.md` §2.12): solid `var(--popover)` fallback by default, translucent `color-mix(in oklch, var(--popover) 60%, transparent)` + `backdrop-filter: blur(28px) saturate(1.6)` inside `@supports (backdrop-filter: blur(1px))`, and solid fallback under `@media (prefers-reduced-transparency: reduce)`.
- [ ] Run `cd web && npm run typecheck && npm run build` to confirm clean install.

---

### Task 2: Create Thin UI Wrappers (`motion`, `accordion`, `tabs`, `command`, `sortable`)

**Files:**
- Create: `web/src/components/ui/motion.tsx`
- Create: `web/src/components/ui/accordion.tsx`
- Create: `web/src/components/ui/tabs.tsx`
- Create: `web/src/components/ui/command.tsx`
- Create: `web/src/components/ui/sortable.tsx`
- Modify: `web/src/main.tsx`
- Create: `web/src/components/ui/Primitives.test.tsx`

**Interfaces:**
- `web/src/components/ui/motion.tsx`:
  - `MOTION_DURATION_FAST = 0.12`, `MOTION_DURATION_NORMAL = 0.15`, `MOTION_EASE_OUT = [0.23, 1, 0.32, 1] as const`
  - `MotionRoot({ children }: { children: ReactNode })` wrapping `<MotionConfig reducedMotion="user">`
  - `QuietReveal({ children, className }: { children: ReactNode; className?: string })`
  - `CrossFade({ activeKey, children, className }: { activeKey: string; children: ReactNode; className?: string })`
  - `SlideOverPanel` (backdrop + right panel `AnimatePresence` helper for `LaunchDrawer`)
- `web/src/components/ui/accordion.tsx`:
  - `Accordion`, `AccordionItem`, `AccordionTrigger` (with optional `summary?: ReactNode` prop), `AccordionContent`
- `web/src/components/ui/tabs.tsx`:
  - `Tabs`, `TabsList` (`variant?: "segmented" | "pills"`), `TabsTrigger` (`variant?: "segmented" | "pills"`), `TabsContent`
- `web/src/components/ui/command.tsx`:
  - `Command`, `CommandDialog` (applies `.surface-glass`), `CommandInput`, `CommandList`, `CommandEmpty`, `CommandGroup` (sentence-case headings), `CommandItem`, `CommandSeparator`, `CommandShortcut`
- `web/src/components/ui/sortable.tsx`:
  - `SortableList<T>({ items, getId, onReorder, children })`
  - `SortableItem({ id, className, children })`
  - `SortableDragHandle({ label, className, children })`

**Steps:**
- [ ] Implement `web/src/components/ui/motion.tsx` and wrap `<App />` (inside `<ThemeProvider>`) with `<MotionRoot>` in `web/src/main.tsx`.
- [ ] Implement `web/src/components/ui/accordion.tsx` using `@radix-ui/react-accordion`, `ChevronDown` from `lucide-react`, hairline dividers, `summary` slot, and `QuietReveal`.
- [ ] Implement `web/src/components/ui/tabs.tsx` using `@radix-ui/react-tabs` at compact 28–32px height (`h-8` list, `h-7` trigger) with `segmented` and `pills` variants.
- [ ] Implement `web/src/components/ui/command.tsx` using `cmdk` + `@radix-ui/react-dialog` with `.surface-glass`, sentence-case group headers, and compact 32px item rows.
- [ ] Implement `web/src/components/ui/sortable.tsx` using `@dnd-kit/core`, `@dnd-kit/sortable`, `@dnd-kit/utilities` with `PointerSensor({ activationConstraint: { distance: 5 } })`, `KeyboardSensor({ coordinateGetter: sortableKeyboardCoordinates })`, `closestCenter`, `verticalListSortingStrategy`, and screen-reader announcements.
- [ ] Write `web/src/components/ui/Primitives.test.tsx` covering:
  - `Accordion`: toggles via click and `Enter`/`Space`, updates `aria-expanded`, renders `summary` slot.
  - `Tabs`: roving keyboard focus (`ArrowRight`, `ArrowLeft`, `Home`, `End`) updates `aria-selected` and active panel.
  - `SortableList`: renders focusable `SortableDragHandle` with `aria-label` and `aria-roledescription="sortable"`.
  - `MotionRoot`: renders children cleanly without error under jsdom.
- [ ] Run `cd web && npm run typecheck && npx vitest run src/components/ui/Primitives.test.tsx`.

---

### Task 3: Migrate `CommandPalette.tsx` to `cmdk`

**Files:**
- Modify: `web/src/components/CommandPalette.tsx`
- Modify: `web/src/components/CommandPalette.test.tsx`

**Steps:**
- [ ] Refactor `CommandPaletteContent` in `web/src/components/CommandPalette.tsx` to use `CommandDialog`, `CommandInput`, `CommandList`, `CommandEmpty`, `CommandGroup`, `CommandItem`, `CommandSeparator` from `@/components/ui/command`.
- [ ] Preserve lazy mounting in `CommandPalette` (`if (!open) return null`) and `Mod+K` `useHotkeys` toggle.
- [ ] Add `"Quick actions"` group at the top of the palette:
  - Theme toggle (`Switch to dark theme` / `Switch to light theme` via `useTheme()` — guard gracefully if rendered outside `ThemeProvider` in isolated tests, or wrap `CommandPalette.test.tsx` in `ThemeProvider`).
  - `New task` → `/launch`.
  - `Open settings` → `/settings`.
- [ ] Convert all group headings to sentence case (`Quick actions`, `Worktrees`, `Repos`, `Flow templates`, `Actions`, `Recent runs`, `Navigation`) and remove the `uppercase tracking-wider` div.
- [ ] Wire `cmdk` item `value` + `keywords` so filtering by label, subtitle, badge, or keywords works seamlessly, and ensure `Ctrl+N`/`Ctrl+P` in addition to `ArrowDown`/`ArrowUp` navigate items.
- [ ] Update `web/src/components/CommandPalette.test.tsx`:
  - Wrap test harness in `ThemeProvider` (with `window.matchMedia` mock).
  - Verify all existing assertions pass (lazy query hook gating, `Ctrl+K` / `Cmd+K`, entity indexing, filtering + `Enter` dispatch, sequential `ArrowDown`).
  - Add tests for Quick actions (theme toggle, `New task`) and sentence-case group headings (no `uppercase` class).
- [ ] Run `cd web && npx vitest run src/components/CommandPalette.test.tsx`.

---

### Task 4: Migrate `TabbedPage.tsx`, `RepoTabs.tsx`, and `Launch.tsx` Tabs to `@radix-ui/react-tabs`

**Files:**
- Modify: `web/src/components/TabbedPage.tsx`
- Modify: `web/src/components/RepoTabs.tsx`
- Modify: `web/src/pages/Launch.tsx` (mode tablist at lines 646–667)
- Create: `web/src/components/TabbedPage.test.tsx`

**Steps:**
- [ ] Refactor `web/src/components/TabbedPage.tsx` to use `Tabs`, `TabsList`, `TabsTrigger`, `TabsContent` (`variant="segmented"`), keeping `TabbedPageProps<T>` and URL `?tab=` sync (`replace: true`) identical. Only render `t.content()` for the active tab.
- [ ] Refactor `web/src/components/RepoTabs.tsx` (`RepoTabsRow`) to use `Tabs`, `TabsList` (`variant="pills"`, `aria-label="Filter by repo"`), and `TabsTrigger` at compact 28px (`h-7`) height, mapping `""` <-> `"__all__"`.
- [ ] Refactor the `Launch mode` tablist in `web/src/pages/Launch.tsx` to use `Tabs`, `TabsList` (`variant="segmented"`, `aria-label="Launch mode"`), and `TabsTrigger` wired to `switchMode`.
- [ ] Create `web/src/components/TabbedPage.test.tsx` testing URL `?tab=` sync, keyboard `ArrowRight`/`ArrowLeft` roving focus on `TabbedPage` and `RepoTabsRow`, and compact tab semantics (`role="tablist"`, `role="tab"`, `aria-selected`).
- [ ] Run `cd web && npx vitest run src/components/TabbedPage.test.tsx src/pages/Launch.test.tsx src/pages/Runs.test.tsx`.

---

### Task 5: Migrate `ChainEditor.tsx` to `@dnd-kit/sortable` & Document `WorktreeBoard.tsx` Invariant

**Files:**
- Modify: `web/src/components/ChainEditor.tsx`
- Modify: `web/src/components/ChainEditor.test.tsx`
- Modify: `web/src/components/WorktreeBoard.tsx` (doc comment only)

**Steps:**
- [ ] In `web/src/components/ChainEditor.tsx`:
  - Remove `dragIndex` state and HTML5 `draggable` / `onDragStart` / `onDragOver` / `onDrop` handlers.
  - Add a `useRef<WeakMap<FlowStep, string>>` + counter helper (`getStepId`) to provide stable sortable IDs without mutating `FlowStep`.
  - Wrap the edit-mode `<ol>` in `<SortableList>` and each `<li>` in `<SortableItem>`, using `<SortableDragHandle label={`Reorder step ${i + 1}`}>` around `<GripVertical />`.
  - On reorder, call `onChange(arrayMove(steps, oldIndex, newIndex))`.
  - Keep `mode="launch"` strictly read-only without DnD wrappers.
- [ ] Add a top-level comment in `web/src/components/WorktreeBoard.tsx` stating that lanes and order are strictly state-derived (`kanban_column` + `ATTENTION_PRIORITY`) and must not use manual drag-and-drop.
- [ ] Update `web/src/components/ChainEditor.test.tsx`:
  - Verify edit-mode renders focusable drag handle buttons (`Reorder step 1`, `Reorder step 2`) and no `draggable="true"` attribute.
  - Verify keyboard reorder (`Space` → `ArrowDown` → `Space`) invokes `onChange` with swapped step order.
  - Verify clicking `<select>` / `<input>` inside a step still works without triggering drag.
  - Verify launch-mode renders no drag handles.
- [ ] Run `cd web && npx vitest run src/components/ChainEditor.test.tsx src/components/FlowWizard.test.tsx`.

---

### Task 6: De-Verbosing Pass — `PageHeader` Subtitles, Uppercase Headings, and Raw `<details>`

**Files:**
- Modify: `web/src/components/PageHeader.tsx`
- Modify: `web/src/pages/Dashboard.tsx`
- Modify: `web/src/pages/Launch.tsx`
- Modify: `web/src/pages/Messages.tsx`
- Modify: `web/src/pages/MessageLaunch.tsx`
- Modify: `web/src/pages/Repos.tsx`
- Modify: `web/src/pages/Trackers.tsx`
- Modify: `web/src/pages/Links.tsx`
- Modify: `web/src/pages/Prodtests.tsx`
- Modify: `web/src/pages/ProdtestLaunch.tsx`
- Modify: `web/src/pages/Flows.tsx`
- Modify: `web/src/pages/FlowTemplates.tsx`
- Modify: `web/src/pages/Actions.tsx`
- Modify: `web/src/pages/Runs.tsx`
- Modify: `web/src/pages/Settings.tsx`
- Modify: `web/src/pages/Doctor.tsx`
- Modify: `web/src/components/ProdtestPlanViewer.tsx`
- Modify: `web/src/components/WorktreeFeedbackTimeline.tsx`

**Steps:**
- [ ] Tighten `web/src/components/PageHeader.tsx` heading to `text-[22px] font-semibold tracking-tight` and use compact spacing (`mb-4` when `description` is omitted, `mb-5` when present).
- [ ] Apply the exact `PageHeader` subtitle audit table from Spec §3.4.A across all 15 pages.
- [ ] Replace raw `<details>` in `web/src/pages/Dashboard.tsx` (`Remote calls & cache TTLs`) and `web/src/pages/FlowTemplates.tsx` (`Raw JSON`) with `Accordion` (`type="single" collapsible`). Remove the plumbing footer `<p>Sync, Review and Cleanup run as child processes — follow them under Runs.</p>` from `Dashboard.tsx`.
- [ ] Remove `uppercase tracking-wide` from `web/src/components/ProdtestPlanViewer.tsx` (`Preconditions`) and `web/src/components/WorktreeFeedbackTimeline.tsx` (also change `"Feedback Timeline"` → `"Feedback timeline"`).
- [ ] Verify with grep:
  ```bash
  grep -rn "uppercase" web/src/ --exclude="*.test.tsx" || true
  grep -rn "<details" web/src/ --exclude="*.test.tsx"
  ```
  Confirm zero `uppercase` matches and only `AcpTranscript.tsx` for `<details>`.
- [ ] Run `cd web && npm test`.

---

### Task 7: Progressive Disclosure (`More options` Accordion) in `StartForm`, `Launch`, and `FlowWizard`

**Files:**
- Modify: `web/src/components/StartForm.tsx`
- Modify: `web/src/pages/Launch.tsx`
- Modify: `web/src/components/FlowWizard.tsx`
- Modify: `web/src/pages/Launch.test.tsx`
- Modify: `web/src/components/FlowWizard.test.tsx`

**Steps:**
- [ ] In `web/src/components/StartForm.tsx` (`StartFormFields`):
  - Keep `Issue ref`, `Repository`, and (unless `registerOnly`) `StartActionSelect`, `RunModeSelect`, `HarnessPicker` always visible.
  - Remove the redundant `"Pick a recent issue or type any ref; free text is kept."` helper text.
  - Fold `RelatedReposSelect`, `Base branch`, `Skip status updates`, and `Extra prompt` into an `Accordion` (`type="single" collapsible`) titled `"More options"` with a quiet summary string listing active non-default overrides (e.g., `base: release · +1 related · skip status · extra prompt`, or `Defaults` when none).
- [ ] In `web/src/pages/Launch.tsx`:
  - Fold `Skip status updates` (in `review` mode) and `Extra prompt` (in `sync` mode) into `"More options"` `Accordion` with quiet override summary.
- [ ] In `web/src/components/FlowWizard.tsx`:
  - Fold flow-level `HarnessPicker` + `"Edits apply to this run unless saved."` into `"More options"` `Accordion` with quiet summary showing active override (`[harness, model, effort].filter(Boolean).join(" · ") || "Template default"`).
  - Wrap modal body in `QuietReveal` (`<=150ms`).
- [ ] Update/extend `web/src/pages/Launch.test.tsx` and `web/src/components/FlowWizard.test.tsx` to verify collapsed-by-default `"More options"` triggers, quiet override summaries, and expanding to edit folded fields.
- [ ] Run `cd web && npx vitest run src/pages/Launch.test.tsx src/components/FlowWizard.test.tsx`.

---

### Task 8: Redesign `Settings.tsx` as One Divided List + Collapsible Opt-Outs & Polish `LaunchDrawer` Motion

**Files:**
- Modify: `web/src/pages/Settings.tsx`
- Modify: `web/src/pages/Settings.test.tsx`
- Modify: `web/src/components/LaunchDrawer.tsx`
- Modify: `web/src/components/LaunchDrawer.test.tsx`

**Steps:**
- [ ] Redesign `web/src/pages/Settings.tsx`:
  - Remove the 4 separate `<Card>` imports/blocks.
  - Render one clean borderless surface (`rounded-lg bg-card divide-y divide-border/70`) with 10px vertical padding rows (`px-4 py-2.5`):
    - `Theme` (compact 28–32px segmented radiogroup)
    - `Default AI Harness` (exact label preserved for `Settings.test.tsx`; `HarnessPicker` on right)
    - `Verbose runs` (label + quiet `-v` mono hint on left, `Switch` on right)
    - `Confirmation opt-outs` (`Accordion` with quiet summary `{count} active` / `None`; expanded body shows hairline-divided `OPTOUT_ACTIONS` switches + `Reset all` button).
- [ ] Update `web/src/pages/Settings.test.tsx` to add coverage for the collapsible `Confirmation opt-outs` accordion (collapsed summary, expand, toggle switch, `Reset all`).
- [ ] Migrate `web/src/components/LaunchDrawer.tsx` transition from `requestAnimationFrame` + `entered` state to `SlideOverPanel` from `@/components/ui/motion` (`<=150ms`, `x` / `opacity` only), preserving focus trap, `Escape` close, trigger focus restoration, body scroll lock, and `motion-reduce:transition-none` class checked by `LaunchDrawer.test.tsx`.
- [ ] Run `cd web && npx vitest run src/pages/Settings.test.tsx src/components/LaunchDrawer.test.tsx`.

---

### Task 9: Update Design Docs & Final PR 1 Verification

**Files:**
- Modify: `web/DESIGN.md`
- Modify: `web/design/05-dependency-audit.md`

**Steps:**
- [ ] Append a Decisions log entry in `web/DESIGN.md` recording PR 1 adoption of `@radix-ui/react-accordion`, `@radix-ui/react-tabs`, `cmdk`, `motion`, and `@dnd-kit/*`, plus the `WorktreeBoard` no-DnD invariant.
- [ ] Update `web/design/05-dependency-audit.md` to reflect the newly adopted PR 1 libraries (marking PR 2 `@mynaui/icons-react` as next).
- [ ] Run full verification suite:
  ```bash
  cd web && npm run typecheck && npm test && npm run build
  ```
- [ ] Manual/browser sanity checks (when dev server is available): dark & light themes, `prefers-reduced-motion: reduce`, keyboard navigation across `CommandPalette`, `TabbedPage`, `RepoTabsRow`, `Accordion`, and `ChainEditor`.
