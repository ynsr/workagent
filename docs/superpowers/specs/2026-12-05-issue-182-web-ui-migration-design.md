# Issue #182: Web UI Interaction Primitives, De-Verbosing, and MynaUI Icon Migration

**Issue:** `ynsr/workagent#182`  
**Date:** 2026-12-05  
**Design references:** `web/DESIGN.md`, `web/design/02-ao-signature.md`, `web/design/04-minimalism.md`, `web/design/05-dependency-audit.md`

---

## 1. Problem & Goal

Workagent's web UI already shares its base stack (React 18.3, Vite 7, Tailwind CSS v4, shadcn/ui on Radix, `sonner`, `tw-animate-css`) and semantic status tokens with Agent Orchestrator (AO), but several interaction surfaces still rely on hand-rolled primitives, verbose plumbing copy, heavy bordered cards, and mixed ergonomics:

- `CommandPalette.tsx` hand-rolls combobox state, keyboard navigation, and filtering instead of using `cmdk`, uses ALL CAPS group headers, and lacks quick actions (theme toggle, new task, settings).
- `TabbedPage.tsx`, `RepoTabs.tsx`, and the mode switcher in `Launch.tsx` hand-roll tablists without roving arrow-key focus and use oversized 36–44px buttons instead of compact 28–32px controls.
- `ChainEditor.tsx` relies on native HTML5 `draggable` / `onDrop`, which is inaccessible to keyboard users and brittle on touch/pointer interactions.
- Primary screens expose verbose CLI-subcommand and HTTP-plumbing subtitles in `PageHeader`, show secondary form fields at the same visual loudness as required inputs (`StartForm.tsx`, `Launch.tsx`, `FlowWizard.tsx`), stack four bordered `Card` containers in `Settings.tsx`, and still contain raw `<details>` folds and `uppercase` headings.
- Iconography uses `lucide-react` across 61 files (84 unique symbols plus dynamic `ActionIcon` lookup), diverging from AO's `@mynaui/icons-react` set and lacking a single stroke/size wrapper.

**Goal:** Deliver the full #182 migration and a calm, minimalist de-verbosing pass in **two sequential, reviewable PRs**, strictly adhering to `web/DESIGN.md` precedence (`03 > 02 > 01`, with `04` alongside `02`):

1. **PR 1 — Interaction primitives + de-verbosing & user-friendliness:** Adopt `@radix-ui/react-accordion`, `@radix-ui/react-tabs`, `cmdk`, `motion`, and `@dnd-kit/{core,sortable,utilities}` behind thin `web/src/components/ui/` wrappers, migrate target surfaces, and execute the de-verbosing pass.
2. **PR 2 — Icon migration (closes #182):** Adopt `@mynaui/icons-react` via a standardized `web/src/components/ui/icon.tsx` wrapper across all 61 working UI files, preserve backward compatibility for persisted custom-action icon names, and remove `lucide-react` once zero imports remain.

---

## 2. Non-Negotiable Constraints

1. **Truthful operational state first (`web/DESIGN.md`).** `WorktreeBoard.tsx` remains strictly state-derived (`kanban_column` + `sortLaneItems` by `ATTENTION_PRIORITY`). There is **no** manual card dragging or cross-lane DnD on `WorktreeBoard`.
2. **StatusTable rows stay static.** No row enter/exit/layout animations in `StatusTable.tsx` or `StatusTableMain.tsx`.
3. **Motion discipline (`web/design/02-ao-signature.md` §2.10).** All transitions are `<=150ms`, animate compositor-only properties (`transform`, `opacity`), use `--ease-out` (`[0.23, 1, 0.32, 1]`), never slide multi-step dialogs sideways, and honor `prefers-reduced-motion` via `<MotionConfig reducedMotion="user">` plus existing CSS `@media (prefers-reduced-motion: reduce)` rules in `web/src/index.css`.
4. **React 18.3.1 compatibility.** All added npm packages must support React 18 without upgrading React, Vite, or Tailwind.
5. **No new one-off primitives.** Every library is wrapped once in `web/src/components/ui/` and consumed through that wrapper.
6. **Sentence case everywhere.** Zero ALL CAPS labels or `uppercase tracking-*` decorative headings in working UI.
7. **Design docs stay truthful.** Update `web/DESIGN.md` (Decisions log) and `web/design/05-dependency-audit.md` as each PR lands.

---

## 3. PR 1 Design: Interaction Primitives + De-Verbosing

### 3.1 New Dependencies (`web/package.json`)

| Package | Target Range | Purpose |
| --- | --- | --- |
| `@radix-ui/react-accordion` | `^1.2.12` | Accessible progressive-disclosure folds (`More options`, `Confirmation opt-outs`, cache TTLs, raw JSON) |
| `@radix-ui/react-tabs` | `^1.1.13` | Accessible `tablist`/`tab`/`tabpanel` with roving arrow-key focus |
| `cmdk` | `^1.1.1` | Command palette combobox, filtering, grouping, and keyboard selection |
| `motion` | `^12.23.24` | `MotionConfig reducedMotion="user"` and compositor-only (`transform`/`opacity`) reveals `<=150ms` |
| `@dnd-kit/core` | `^6.3.1` | Accessible pointer + keyboard drag-and-drop sensor engine |
| `@dnd-kit/sortable` | `^10.0.0` | Vertical sortable list primitives for `ChainEditor` |
| `@dnd-kit/utilities` | `^3.2.2` | `CSS.Transform.toString` helper for GPU-composited drag transforms |

*(Exact resolved versions are pinned by `npm install` in `web/package-lock.json` during PR 1 implementation.)*

### 3.2 Thin UI Wrappers (`web/src/components/ui/`)

All wrappers follow existing conventions in `web/src/components/ui/` (`data-slot` attributes, `cn()` from `@/lib/utils`, `React.forwardRef` where Radix `asChild` or focus forwarding requires it, Tailwind v4 tokens from `web/src/index.css`).

#### `web/src/components/ui/accordion.tsx`
- Wraps `@radix-ui/react-accordion` (`Root`, `Item`, `Header`, `Trigger`, `Content`).
- Exports: `Accordion`, `AccordionItem`, `AccordionTrigger`, `AccordionContent`.
- Styling:
  - Hairline dividers (`divide-y divide-border/70`), zero heavy outer card borders unless composed inside a container.
  - `AccordionTrigger` renders a compact (`min-h-8 py-2 text-[13px] font-medium`) full-width row with an optional `summary?: ReactNode` slot right-aligned in `text-xs font-normal text-muted-foreground` (for showing non-default override summaries when collapsed), plus a chevron icon that rotates `180deg` via `transition-transform duration-150 motion-reduce:transition-none` on `[&[data-state=open]>svg]:rotate-180`.
  - `AccordionContent` uses `QuietReveal` (opacity `0 -> 1`, `y: -2 -> 0`, `150ms`, compositor-only) when open, honoring `MotionConfig reducedMotion="user"`.

#### `web/src/components/ui/tabs.tsx`
- Wraps `@radix-ui/react-tabs` (`Root`, `List`, `Trigger`, `Content`).
- Exports: `Tabs`, `TabsList`, `TabsTrigger`, `TabsContent`.
- Supports two visual variants on `TabsList` / `TabsTrigger`:
  - `variant="segmented"` (default, used by `TabbedPage` and `Launch` mode switcher): compact 28–32px (`h-8 p-0.5 rounded-md bg-muted/60 border border-border/60`), triggers `h-7 px-3 text-[13px] font-medium rounded-sm`, active trigger `data-[state=active]:bg-background data-[state=active]:text-foreground data-[state=active]:shadow-xs`.
  - `variant="pills"` (used by `RepoTabsRow`): borderless inline strip (`flex-wrap gap-1`), triggers `h-7 px-2.5 text-[13px] rounded-full`, active trigger `data-[state=active]:bg-primary data-[state=active]:text-primary-foreground`, inactive `text-muted-foreground hover:bg-foreground/[0.06] hover:text-foreground`.
- Roving keyboard focus (`ArrowLeft` / `ArrowRight` / `Home` / `End`) and `role="tablist"` / `role="tab"` / `aria-selected` are provided natively by `@radix-ui/react-tabs`.

#### `web/src/components/ui/command.tsx`
- Wraps `cmdk` (`Command as CommandPrimitive`) and `@radix-ui/react-dialog` (`DialogPrimitive`).
- Exports: `Command`, `CommandDialog`, `CommandInput`, `CommandList`, `CommandEmpty`, `CommandGroup`, `CommandItem`, `CommandSeparator`, `CommandShortcut`.
- Glass surface (`web/design/02-ao-signature.md` §2.12):
  - `CommandDialog` content uses AO's transient glass surface: `bg-popover/60 backdrop-blur-[28px] backdrop-saturate-[1.6] ring-1 ring-foreground/[0.06] shadow-2xl`.
  - Solid fallback: add a utility class `.surface-glass` in `web/src/index.css` that applies `background: color-mix(in oklch, var(--popover) 60%, transparent); backdrop-filter: blur(28px) saturate(1.6);` inside `@supports (backdrop-filter: blur(1px))` and falls back to `background: var(--popover); backdrop-filter: none;` when `@media (prefers-reduced-transparency: reduce)` matches or `backdrop-filter` is unsupported.
- Group headings: `text-[11px] font-medium text-muted-foreground px-2 py-1.5` — **strictly sentence case** (no `uppercase`, no `tracking-wider`).
- Item rows: compact `min-h-8 px-2.5 py-1.5 text-[13px] rounded-md`, selected state via `data-[selected=true]:bg-accent data-[selected=true]:text-accent-foreground`.

#### `web/src/components/ui/motion.tsx`
- Wraps `motion/react` (`MotionConfig`, `AnimatePresence`, `motion`).
- Exports:
  - `MOTION_DURATION_FAST = 0.12`
  - `MOTION_DURATION_NORMAL = 0.15`
  - `MOTION_EASE_OUT = [0.23, 1, 0.32, 1] as const`
  - `MotionRoot({ children })`: renders `<MotionConfig reducedMotion="user">{children}</MotionConfig>`, mounted at the root in `web/src/main.tsx` inside `ThemeProvider`.
  - `QuietReveal`: lightweight wrapper animating `opacity: 0 -> 1` and `y: 4 -> 0` over `0.15s` with `MOTION_EASE_OUT` (compositor-only).
  - `CrossFade`: keyed `AnimatePresence mode="wait"` in-place opacity cross-fade (`0.12s`, no horizontal slide) for modal/wizard content swaps.
  - `SlideOverPanel`: `AnimatePresence` + `motion.div` backdrop (`opacity: 0 -> 1`, `0.12s`) and right-hand panel (`x: "100%" -> 0`, `0.15s`, `MOTION_EASE_OUT`) for `LaunchDrawer`.

#### `web/src/components/ui/sortable.tsx`
- Wraps `@dnd-kit/core`, `@dnd-kit/sortable`, and `@dnd-kit/utilities`.
- Exports: `SortableList`, `SortableItem`, `SortableDragHandle`.
- Sensors:
  - `PointerSensor` with `activationConstraint: { distance: 5 }` so clicks on `<select>`, `<input>`, checkboxes, and buttons inside sortable items are never hijacked.
  - `KeyboardSensor` with `coordinateGetter: sortableKeyboardCoordinates`.
- Accessibility:
  - `SortableDragHandle` renders a real `<button type="button">` (keyboard focusable, `aria-label`, `aria-roledescription="sortable"`), receiving `attributes` and `listeners` from `useSortable` via React context.
  - `SortableList` supplies clean `accessibility.announcements` (drag start, drag over, drag end, drag cancel) and `collisionDetection={closestCenter}` with `verticalListSortingStrategy`.
  - During drag, `SortableItem` applies `CSS.Transform.toString(transform)` and `opacity-80 shadow-sm ring-1 ring-ring/40` — compositor-only transform, no layout jump.

---

### 3.3 Component Migrations (PR 1)

#### 1. `web/src/components/CommandPalette.tsx`
- Migrate from hand-rolled `DialogPrimitive` + manual `activeIndex`/`handleKeyDown` to `CommandDialog`, `CommandInput`, `CommandList`, `CommandEmpty`, `CommandGroup`, `CommandItem`, `CommandSeparator` from `web/src/components/ui/command.tsx`.
- Keep lazy mounting: `CommandPalette` registers `useHotkeys([{ key: "Mod+K", allowInInputs: true, handler: () => onOpenChange(!open) }])` and returns `null` when `!open`, so `useStatusAll`, `useRepos`, `useRuns`, etc. are never invoked while closed (preserves existing test).
- Add **Quick actions** group (top of palette, before `Worktrees`):
  - `Switch to dark theme` / `Switch to light theme` (calls `useTheme().setTheme(resolved === "dark" ? "light" : "dark")`, closes palette).
  - `New task` (navigates to `/launch`).
  - `Open settings` (navigates to `/settings`).
- Sentence-case group headings: `Quick actions`, `Worktrees`, `Repos`, `Flow templates`, `Actions`, `Recent runs`, `Navigation`.
- Keep `cmdk`'s native `ArrowDown`/`ArrowUp`/`Enter`/`Escape` navigation plus `Ctrl+N`/`Ctrl+P` support; pass item `value` + `keywords` so worktrees, branches, repos, flow templates, actions, runs, and routes all match reliably.
- Preserve exported `PaletteCategory`, `PaletteItem`, and `CommandPaletteProps` types (updating `PaletteCategory` to sentence-case labels and adding `"Quick actions"`).

#### 2. `web/src/components/TabbedPage.tsx` & `web/src/components/RepoTabs.tsx` & `web/src/pages/Launch.tsx`
- **`TabbedPage.tsx`**:
  - Replace manual `role="tablist"` / `<button role="tab">` / `role="tabpanel"` with `Tabs`, `TabsList`, `TabsTrigger`, `TabsContent` (`variant="segmented"`).
  - Preserve `TabbedPageProps<T>` (`label`, `tabs`, `initialTab`) and URL `?tab=` sync (`setParams(..., { replace: true })`).
  - Only render the active tab's `content()` (or mount active `TabsContent`) so inactive tabs do not fire unnecessary queries.
- **`RepoTabs.tsx` (`RepoTabsRow`)**:
  - Replace `role="group"` + `min-h-11` `<button aria-pressed>` with `Tabs` + `TabsList` (`variant="pills"`, `aria-label="Filter by repo"`) + `TabsTrigger` at compact 28px (`h-7`) height.
  - Map empty repo filter `""` to sentinel value `"__all__"` internally so Radix Tabs tracks selection cleanly; calling `repoTabs.setRepo(val === "__all__" ? "" : val)`.
  - Preserves exact labels: `All repos`, `{name} ({count})`, `(other) ({count})`.
- **`Launch.tsx` mode switcher**:
  - Replace the hand-rolled `role="tablist"` (`min-h-9`) at lines 646–667 with `Tabs` + `TabsList` (`variant="segmented"`, `aria-label="Launch mode"`) + `TabsTrigger` (`value={m}`), wiring `onValueChange={(v) => switchMode(v as Mode)}`.

#### 3. `web/src/components/ChainEditor.tsx`
- Replace native HTML5 `draggable`, `onDragStart`, `onDragOver`, `onDrop`, and `dragIndex` state (lines 615, 661–684) with `SortableList`, `SortableItem`, and `SortableDragHandle` from `web/src/components/ui/sortable.tsx`.
- Stable item identity: `FlowStep` objects from the backend have no `id` field. Maintain a `useRef<WeakMap<FlowStep, string>>` + monotonic counter helper (`getStepId(step)`) in `ChainEditor` so each step object has a stable sortable ID across renders and reorders without mutating `FlowStep` or leaking client-only fields into API payloads.
- Reorder callback uses `arrayMove(steps, oldIndex, newIndex)` from `@dnd-kit/sortable` and calls `onChange(next)`.
- `SortableDragHandle` renders a compact focusable button (`aria-label={`Reorder step ${i + 1}`}`) with `GripVertical`, enabling both pointer drag and keyboard reorder (`Space`/`Enter` → `ArrowUp`/`ArrowDown` → `Space`/`Enter`).
- `mode="launch"` (read-only) renders the plain `<ol>` without drag handles or DnD context.

#### 4. `web/src/components/WorktreeBoard.tsx` (Explicit Non-Migration)
- **No DnD.** `WorktreeBoard` continues to derive lanes strictly from `entry.kanban_column` and sort within lanes by `ATTENTION_PRIORITY` → `added_at` → key. Document this invariant in a brief comment at the top of `WorktreeBoard.tsx` and in `web/DESIGN.md`.

---

### 3.4 De-Verbosing & User-Friendliness Pass (PR 1)

#### A. `PageHeader` Subtitle Audit (15 pages)

Per `web/design/04-minimalism.md` rules 1, 3, and 5 ("Show the decision, hide the plumbing", "No helper text that restates the control", "Fewer words"), strip CLI subcommands, HTTP endpoint names, SSE/polling internals, and redundant restatements:

| Page (`web/src/pages/`) | Current `description` | New `description` |
| --- | --- | --- |
| `Dashboard.tsx` | `"Linked issue ↔ PR ↔ worktrees. Updates live over SSE with periodic fallback polling."` | *(omit `description`)* |
| `Launch.tsx` | `"Start an agent from an issue ref/URL, review a PR/MR ref/URL, run a flow template, or sync a linked worktree. Runs headless as a child process of workagent serve."` | *(omit `description`)* |
| `Messages.tsx` | `"Registered chat messages (message add / custom-prompt / verify-jira / draft-reply). Runs go through POST /api/runs."` | *(omit `description`)* |
| `MessageLaunch.tsx` | `"Run an agent grounded in a registered chat message — custom-prompt, verify-jira, draft-reply, or run a message action/flow. Runs headless as a child process of workagent serve."` | `"Run an agent on a registered chat message."` |
| `Repos.tsx` | `"Registered repositories (repo list / repo add / repo remove)."` | *(omit `description`)* |
| `Trackers.tsx` | `"Issue trackers (tracker list / tracker add / tracker remove). Repos link to these rows."` | *(omit `description`)* |
| `Links.tsx` | `"Tracker ↔ repo mappings, linked worktrees, and registering existing worktrees."` | `"Map trackers to repos and register worktrees."` |
| `Prodtests.tsx` | `"Post-release production tests, decoupled from worktree flow (prodtest plan/run). Runs go through POST /api/runs."` | *(omit `description`)* |
| `ProdtestLaunch.tsx` | `"Plan or run a production test for an issue ref — decoupled from the worktree dev flow."` | `"Plan or run a post-release production test."` |
| `Flows.tsx` | `"Flow runs (Start → … → Release), newest first. Scope to one worktree with ?worktree=."` | *(omit `description`)* |
| `FlowTemplates.tsx` | `"Step chains (Start → … → Release). Run them from the Dashboard Flows dropdown or Launch."` | *(omit `description`)* |
| `Actions.tsx` | `"Custom actions (action add / action run / action delete). Run them from the Dashboard Actions dropdown."` | *(omit `description`)* |
| `Runs.tsx` | `"Every workagent run, persisted with its live log — running, failed, and finished."` | *(omit `description`)* |
| `Settings.tsx` | `"Theme, run verbosity, and confirmation opt-outs — all stored locally in this browser."` | *(omit `description`)* |
| `Doctor.tsx` | `"Environment status, config drift, and external tool availability."` | `"Environment health and tool availability."` |

*(Also tighten `PageHeader.tsx` heading size to `text-[22px] font-semibold tracking-tight` per `02-ao-signature.md` §2.9 and reduce bottom margin when `description` is omitted so pages feel compact and calm.)*

#### B. Progressive Disclosure ("More options" Accordion) in Forms

1. **`StartForm.tsx` (`StartFormFields`)**:
   - **Always visible (primary path):** `Issue ref`, `Repository`, and (unless `registerOnly`) `StartActionSelect`, `RunModeSelect`, `HarnessPicker`.
   - **Folded into `<Accordion type="single" collapsible>` labeled `"More options"`:**
     - `RelatedReposSelect`
     - `Base branch` input
     - `Skip status updates` checkbox
     - `Extra prompt` input (when not `registerOnly`)
   - **Quiet summary on the collapsed trigger:** Computes a concise dot-separated list of non-default overrides:
     - e.g. `base: main · +2 related · skip status · extra prompt`
     - When all folded fields are at their defaults, shows `Defaults` (or nothing, keeping the trigger whisper-quiet).
   - Remove the redundant helper line `"Pick a recent issue or type any ref; free text is kept."` beneath `Issue ref` (already communicated by the combobox placeholder).

2. **`Launch.tsx`**:
   - For `mode === "review"`: keep `Ref`, `Repository`, `RunModeSelect`, `ReviewActionSelect`, `HarnessPicker`, and action-relevant checkboxes (`Then fix comments` / `Use review session`) primary; fold `Skip status updates` into `"More options"` (summary: `skip status` when checked, else `Defaults`).
   - For `mode === "sync"`: keep `Worktree ref`, `Sync method`, and `HarnessPicker` primary; fold `Extra prompt` into `"More options"` (summary: `extra prompt` when non-empty, else `Defaults`).
   - For `mode === "start"` and `mode === "register"`: inherited automatically from `StartFormFields`.
   - For `mode === "adhoc"`: keep `Worktree refs`, `Prompt`, `RunModeSelect`, and `HarnessPicker` primary (no extra fold needed since all fields are primary).

3. **`FlowWizard.tsx`**:
   - **Always visible:** `ActionDialog` header, missing-repo alert (when applicable), multi-worktree fan-out summary (when `sorted.length > 1`), `ChainEditor`, and footer (`Save`, `Save as`, `Reset`, `Fresh`, `Run flow`).
   - **Folded into `"More options"` `Accordion`:** Flow-level `HarnessPicker` (`idPrefix="flow-wizard"`) + concise note (`"Edits apply to this run unless saved."`).
   - **Quiet summary on trigger:** Shows active flow-level override when set (e.g. `omp · high`), or `Template default` when inheriting.
   - Because `ChainEditor` and the footer remain directly rendered, every existing test in `FlowWizard.test.tsx` continues to pass without hiding required controls.

#### C. `Settings.tsx` Divided-List Redesign

Per `web/design/02-ao-signature.md` §2.2 ("Settings groups: one card, no outline, filled background groups it, hairline dividers between items, rows fit content with 10px vertical padding, 16px text inset"):

- Replace the 4 separate bordered `<Card>` components with **one** borderless filled container (`rounded-lg bg-card divide-y divide-border/70`) containing compact divided rows (`px-4 py-2.5`):
  1. **Theme** — label on left, compact 28–32px segmented radiogroup (`Light` / `Dark` / `System`) on right.
  2. **Default AI Harness** — label on left (preserving exact text `"Default AI Harness"` so `Settings.test.tsx` continues to match), `HarnessPicker` (`allowDefault={false}`) on right.
  3. **Verbose runs** — label `"Verbose runs"` + quiet mono hint `-v` on left, `Switch` on right.
  4. **Confirmation opt-outs** — `Accordion` (`type="single" collapsible`) embedded as the final divided row:
     - Trigger shows `"Confirmation opt-outs"` with quiet summary: `{activeCount} active` when any opt-out is enabled, or `None` when all are off.
     - Expanded content renders a clean hairline-divided list of `OPTOUT_ACTIONS` switches (no per-row bordered boxes) plus a right-aligned `Reset all` ghost/outline button.

#### D. Raw `<details>` Replacements & Remaining Uppercase Headings

- **Replace raw `<details>` with `Accordion`:**
  - `web/src/pages/Dashboard.tsx` (lines 1060–1070): `"Remote calls & cache TTLs"` → single-item `Accordion`. Also remove the plumbing footer line `"Sync, Review and Cleanup run as child processes — follow them under Runs."` (lines 1071–1074).
  - `web/src/pages/FlowTemplates.tsx` (lines 418–423): `"Raw JSON"` → single-item `Accordion`.
  - *(Explicitly unchanged: `web/src/components/AcpTranscript.tsx` lines 70, 80, 135 remain native `<details>` because `AcpTranscript.test.tsx` verifies status-driven native `<details open>` tool-call rows.)*
- **Remove all 3 remaining `uppercase` headings:**
  - `web/src/components/CommandPalette.tsx:352` — replaced by `cmdk` sentence-case group headings.
  - `web/src/components/ProdtestPlanViewer.tsx:113` — remove `uppercase tracking-wide` on `Preconditions ({count})`.
  - `web/src/components/WorktreeFeedbackTimeline.tsx:207` — remove `uppercase tracking-wide`, change `"Feedback Timeline"` to sentence case `"Feedback timeline"`.

#### E. Restrained Motion Integration

- Mount `<MotionRoot>` (`<MotionConfig reducedMotion="user">`) in `web/src/main.tsx`.
- Apply `QuietReveal` (`<=150ms`, `opacity` + `y: 4 -> 0`) to `AccordionContent` and `FlowWizard` body.
- Migrate `LaunchDrawer.tsx` from `requestAnimationFrame` + `entered` state to `SlideOverPanel` (`AnimatePresence` + `motion.div`, `<=150ms`, compositor `x`/`opacity`, keeping `motion-reduce:transition-none` class and full focus-trap / Escape / body-scroll-lock behavior verified by `LaunchDrawer.test.tsx`).
- Keep `StatusTable.tsx` / `StatusTableMain.tsx` rows completely static.

---

## 4. PR 2 Design: Icon Migration to `@mynaui/icons-react` (Closes #182)

### 4.1 Current Inventory (Verified from `web/src/`)

- **61 files** import from `lucide-react`.
- **84 unique symbols** are imported directly.
- **1 dynamic registry**: `web/src/components/ActionIcon.tsx` (`import * as icons from "lucide-react"`) paired with `web/src/components/IconPicker.tsx` (`ACTION_ICONS` — 82 curated names persisted as strings in SQLite for custom actions).

### 4.2 Standardized Icon Wrapper (`web/src/components/ui/icon.tsx`)

Create `web/src/components/ui/icon.tsx` as the single icon abstraction layer for the web app:

- **Consistent optical weight & sizing:**
  - Default `stroke={1.5}` (MynaUI's stroke prop; verified against `@mynaui/icons-react` TypeScript types during PR 2 setup) across all working UI icons.
  - Standard size scale matching `web/DESIGN.md` density:
    - `xs`: `size-3` (12px) — tight inline indicators
    - `sm`: `size-3.5` (14px) — `StatusGlyph`, dense table cells, compact buttons
    - `default`: `size-4` (16px) — buttons, inputs, nav items, dialogs
    - `lg`: `size-5` (20px) — empty states
  - Automatically sets `aria-hidden="true"` unless `aria-label` is explicitly passed.
- **Named re-exports / semantic aliases:**
  - Re-export the mapped MynaUI icons (wrapped or with default stroke) from `@/components/ui/icon` so call sites import cleanly from `@/components/ui/icon` instead of scattering raw third-party icon imports across 61 files.
  - If any specialized git/domain icon (e.g. `GitPullRequest`, `GitMerge`, `Stethoscope`) lacks a clean equivalent in `@mynaui/icons-react`, either map to the closest MynaUI icon verified during install or define a minimal 1.5px-stroke inline SVG component inside `ui/icon.tsx` so `lucide-react` can still be completely removed from `web/package.json` with zero mixed icon libraries.

### 4.3 Backward Compatibility for `ActionIcon.tsx` & `IconPicker.tsx`

Custom actions stored in SQLite persist `icon` as a string (previously Lucide PascalCase names such as `"Zap"`, `"FlaskConical"`, `"Sparkles"`, `"GitPullRequest"`, `"Wrench"`).

- `web/src/components/ActionIcon.tsx` will resolve names through a curated `ACTION_ICON_MAP` in `ui/icon.tsx` (or `ActionIcon.tsx`) that maps:
  1. All 82 curated `ACTION_ICONS` names (preserving existing stored values with zero database migration).
  2. Case-insensitive / kebab-case normalization (e.g. `"zap"` → `"Zap"`, as seen in `CommandPalette.test.tsx`).
  3. Unknown or blank names fall back to the default lightning/zap icon (`Lightning` / `Zap` alias).
- This eliminates `import * as icons from "lucide-react"`, which also removes the entire Lucide icon namespace from the Vite bundle (significant bundle-size win!).

### 4.4 Verification & Removal of `lucide-react`

- Migrate all 61 files in logical batches:
  1. `web/src/components/ui/` (`checkbox.tsx`, `select.tsx`, `accordion.tsx`) + `StatusGlyph.tsx` + `layout/AppLayout.tsx`
  2. `ActionIcon.tsx` + `IconPicker.tsx` + core navigation/command components (`CommandPalette.tsx`, `LaunchDrawer.tsx`, `FieldHelp.tsx`, `FormControls.tsx`, `HarnessPicker.tsx`, `SearchableSelect.tsx`, `RelatedReposSelect.tsx`, `CopyCell.tsx`, `StatusFeedback.tsx`)
  3. Workflow, table, and board components (`ChainEditor.tsx`, `CandidatesCard.tsx`, `DashboardBulkMenu.tsx`, `DeactivatedTable.tsx`, `DeletedTable.tsx`, `FlowTemplateForm.tsx`, `FlowsMenu.tsx`, `ImmediateRunForm.tsx`, `IssuesFilter.tsx`, `LinkCards.tsx`, `MessageRowActions.tsx`, `ProdtestPlanViewer.tsx`, `QuestionCard.tsx`, `ReleaseButton.tsx`, `ReleaseCard.tsx`, `RunActions.tsx`, `RunsTable.tsx`, `SpawnedWorkersCard.tsx`, `StatusActions.tsx`, `StatusCells.tsx`, `StatusTableMain.tsx`, `WorktreeBoardCard.tsx`, `WorktreeDetail.tsx`, `WorktreeFeedbackTimeline.tsx`, `WorktreeFilterForm.tsx`, `WorktreeWatcherOverrides.tsx`, `ActionForm.tsx`, `ActionsMenu.tsx`)
  4. All 18 page files (`Actions.tsx`, `Dashboard.tsx`, `Doctor.tsx`, `FlowTemplates.tsx`, `Flows.tsx`, `Launch.tsx`, `Links.tsx`, `MessageLaunch.tsx`, `Messages.tsx`, `NotFound.tsx`, `Prodtests.tsx`, `Repos.tsx`, `RunDetail.tsx`, `Runs.tsx`, `Schedules.tsx`, `Settings.tsx`, `Trackers.tsx`, `WorktreeWorkspace.tsx`)
- Uninstall `lucide-react` from `web/package.json` and verify `grep -rn "lucide-react" web/src/` returns zero matches.
- Add a unit test (`web/src/components/ui/Icon.test.tsx`) verifying `ActionIcon` backward-compatibility for all 82 `ACTION_ICONS` keys + fallback behavior + `aria-hidden` default.

---

## 5. Verification Strategy (Both PRs)

Every PR must pass all checks before merge:

```bash
cd web && npm run typecheck && npm test && npm run build
```

Plus targeted verification:
- **Keyboard accessibility:**
  - `CommandPalette`: `Mod+K` open/close, `ArrowDown`/`ArrowUp`, `Enter` dispatch, `Escape` close, quick actions execution.
  - `Tabs` (`TabbedPage`, `RepoTabsRow`, `Launch` mode switcher): `ArrowLeft`/`ArrowRight`/`Home`/`End` roving focus, `role="tablist"` / `role="tab"` / `aria-selected`.
  - `Accordion` (`StartForm`, `Launch`, `FlowWizard`, `Settings`, `Dashboard`, `FlowTemplates`): `Enter`/`Space` toggle, `aria-expanded` state.
  - `ChainEditor` (`@dnd-kit/sortable`): focus drag handle button, `Space` → `ArrowDown`/`ArrowUp` → `Space` reorders steps and triggers `onChange`; clicking `<select>`/`<input>` inside a step does not start a drag.
- **`prefers-reduced-motion`:**
  - `MotionRoot` renders `<MotionConfig reducedMotion="user">`.
  - `LaunchDrawer` and `Accordion` remain coherent with `prefers-reduced-motion: reduce` (no stuck opacity/transform, `motion-reduce:transition-none` preserved).
- **Visual & copy QA (`web/DESIGN.md` checklist):**
  - Zero `uppercase` headings in working UI (`grep -rn "uppercase" web/src/ --exclude="*.test.tsx"` returns zero matches).
  - Zero raw `<details>` outside `AcpTranscript.tsx`.
  - Dark + light theme parity, narrow viewport check, and zero layout shift on hover or data refresh.
