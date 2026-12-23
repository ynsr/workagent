---
name: workagent-design-system
description: "Use for any workagent webapp UI, layout, theme, component, motion, or copy change. Read before proposing or implementing visual work. Derived from Agent Orchestrator's design language; start here, then follow the links."
---

# Design system — workagent

workagent is a place to **delegate work to coding agents and supervise it**: issues, worktrees, MRs/PRs, reviews, releases, production tests. Its UI borrows the design language of Orchestrator.inc's *Agent Orchestrator* (AO), which solves the same problem: keeping many parallel agent sessions legible.

This is a product UI, not a marketing site. It should feel calm under all-day use, reward scanning, and make "what is running, what needs me, what is safe to ship" obvious in seconds.

## How these files fit together

| File | Layer | Read it when |
| --- | --- | --- |
| [design/01-foundations.md](design/01-foundations.md) | **Global / public** — stack and conventions shared with the wider ecosystem (shadcn/ui, Radix, Tailwind, MynaUI icons, variable fonts, OKLCH, 4px grid, WCAG) | You need the "boring correct" baseline, or want to swap framework |
| [design/02-ao-signature.md](design/02-ao-signature.md) | **AO-specific** — the opinions that make AO feel like AO | You are deciding how something should look/behave |
| [design/03-workagent-application.md](design/03-workagent-application.md) | **workagent** — what to adopt, adapt, or skip; state→visual mapping | You are touching StatusTable, the action buttons, Ask-tool questions, notifications |
| [design/04-minimalism.md](design/04-minimalism.md) | **Minimalism** — content and interaction rules (what to show, hide, and say) behind AO's calm feel | You are adding a field, a form or a screen |
| [design/05-dependency-audit.md](design/05-dependency-audit.md) | **Dependencies** — AO packages workagent lacks, purpose/impact, and what is not needed | You are deciding whether to add or remove a UI library |
| [design/tokens.css](design/tokens.css) | **Machine-readable** — drop-in CSS variables (dark + light) and a few primitives | You are writing CSS or a component |

**Precedence when rules conflict:** the non-negotiable hierarchy below beats every other rule. Then: the experience rules in this file and `04` apply alongside `02`; `03` (workagent decisions) > `02` (AO signature) > `01` (global baseline). A workagent decision may only override an AO rule with a one-line entry in the decisions log below.

## One-paragraph summary

A **near-neutral, token-led precision instrument**. Light by default with `dark` and `system` options (AO itself is dark-first). Dark surfaces are charcoal (never pure black), 1px translucent hairlines used sparingly, modest radius, compact density (13–14px text, 28–32px controls), **color reserved for meaning** (status, focus, the one primary action), sentence case everywhere, no decoration, and motion that is functional, short (120–150ms) and only on `transform`/`opacity`. Status is shown with a fixed glyph slot, never a rainbow of badges. Actions appear on hover/focus without moving layout. Truthful state beats polish.

## Non-negotiable hierarchy

When requirements compete, keep them in this order:

1. Truthful operational state and safe actions.
2. The user's active task and next useful action.
3. Context for the active item (logs, diff, MR/PR, review, agent question).
4. Fast scanning across many items.
5. A coherent visual system and refined motion.

Never use polish to obscure a state change, a destructive action, a failure, or uncertainty.

## Provenance and licensing

- **Source:** `OrchestratorInc/agent-orchestrator`, branch `dev`, commit `faa1f18019176165a3119ff190edd4de7fc72bac` (verified 2026-11-23; the earlier draft cited a hash that does not exist in the repo). The repo ships nightlies; re-diff before trusting this after a few weeks:
  ```sh
  git diff faa1f180..origin/dev -- DESIGN.md frontend/src/styles/tokens.css \
    frontend/src/renderer/components/ui/button.tsx frontend/src/renderer/components/ui/button.css
  ```
- **What was read:** AO's own `DESIGN.md`, `frontend/src/styles/tokens.css`, `ui/button.tsx` + `button.css`, the shimmer/glass utilities in `renderer/styles.css`. **Not** run or screenshotted. Visual feel that is not in code or its docs is interpretation, and is marked as such.
- **Code license:** Apache-2.0. Design *tokens and patterns* are fine to reuse; this directory paraphrases them with attribution.
- **Do not copy:** AO's name, logo, the "Ruto" mascot, app icon, or any `assets/brand` files. Apache-2.0 §6 grants no trademark rights. Fonts (Inter, JetBrains Mono), icons (`@mynaui/icons-react`) and primitives (shadcn/ui, Radix) have their own permissive licenses, so check them when you bundle.
- AO itself states it is mid-migration. Only rules from its *approved reference surfaces* were extracted; legacy surfaces were ignored.

## Experience rules

Only what `design/` does not already cover. Visual rules, motion timing, progressive disclosure and copy basics live in [02](design/02-ao-signature.md) and [04](design/04-minimalism.md).

A UI that misleads, blocks or confuses is a bug. File it like any defect. Pure taste issues are follow-ups.

- Acknowledge every action within 100ms (pressed, pending or done). Past 1s, show progress. Past 10s, show the current step and elapsed time, and let the user leave; offer cancel only if it really cancels.
- Never show success before the server confirms it for merge, delete, release or production actions.
- Never tuck away errors, partial or unknown results, or pending agent questions.
- When a confirmation is required (see the action table in [03](design/03-workagent-application.md)), name the target and state the consequence.
- One idea per sentence. No requirements-document or consultant tone. Keep the user's Git and tracker terms (branch, worktree, MR/PR, pipeline).
- The word count test in `04` never removes accessible names, recovery steps or consequences.
- Demos use the real components with sample data and never trigger real side effects.
- First-run and empty states are real screens: design, review and iterate on them.
- AI implements. A person makes the product and visual calls by trying the running UI.

## Design QA checklist (before calling a UI change done)

1. Does the reader see the active task and the next useful action before secondary metadata?
2. Is every color semantic and every status truthful?
3. Did we reuse existing tokens and primitives (no one-off hex, radius, spacing)?
4. Is every word sentence case, necessary, and non-duplicated?
5. Did we start with no borders/shadows and add back only structural ones?
6. Are peer items a shared list with dividers rather than spaced, individually outlined cards?
7. Does focus work without hover? Is reduced motion coherent? Do icon-only buttons have a label and tooltip?
8. Does it hold in dark and light, narrow width, long branch/issue names, and loading/error/empty states?
9. Does anything shift layout on hover or when data refreshes? (It must not.)
10. Does every action respond at once, and do slow or failed ones say so?
11. Are destructive and production actions clear about target and consequence?
12. Has a person tried it in the running app, including keyboard only and reduced motion?

**Review outcomes:** *Blocker* (misleading state, inaccessible/unsafe action, new one-off primitive) · *Must fix* (explicit rule broken: heavy borders, gradient, permanent shadow, ALL CAPS, duplicated copy) · *Follow-up* (legacy surface to migrate later).

## Where this lives

`web/DESIGN.md` (this file) and `web/design/` sit next to the frontend they govern, beside `web/API_CONTRACT.md` and `web/FEATURE_INVENTORY.md`. `web/design/tokens.css` is a **reference** and is not imported by the app; the live theme is `web/src/index.css`. Migration steps are in [design/03-workagent-application.md](design/03-workagent-application.md).

## Decisions log (workagent)

| Date | Decision | Rationale |
| --- | --- | --- |
| 2026-11-23 | Adopt AO's design language as the base; keep its token names for diffability | Same problem domain (supervising parallel agent work); renaming would make upstream diffs unreadable |
| 2026-11-23 | Brand accent is **not** adopted | AO's blue is Orchestrator branding; workagent uses the neutral `primary` as its accent and needs its own brand color if it wants one |
| 2026-11-23 | `tokens.css` is a reference, not imported; the live theme stays in `web/src/index.css` until migration | workagent already ships its own shadcn palette (indigo slate), `.dark` class toggling and Inter/JetBrains Mono; swapping wholesale is a separate, reviewable change |
| 2026-11-23 | Docs live in `web/DESIGN.md` + `web/design/` | Colocated with frontend contract docs |
| 2026-11-23 | Keep the indigo-slate palette, Inter/JetBrains Mono, light default with `system` option | Reversible and low-risk; palette swap is cosmetic and can follow separately. Hue is still limited to status and focus per `04` |
| 2026-11-23 | Added `quiet`, `destructive-ghost`, `accent`, `xs` button variants/sizes; `icon-sm` is now 28px; ghost uses the growing pill; `Tooltip` (new dependency `@radix-ui/react-tooltip`) and `Pressable` added | Parity checklist step 3; 44px row icons and native `title` tooltips replaced |
| 2026-11-23 | Status badges replaced by `StatusGlyph`/`StatusLabel` with `--status-*` tokens | One glyph, no tinted pills, no raw Tailwind palette colors |
| 2026-12-05 | Adopted `@radix-ui/react-accordion`, `@radix-ui/react-tabs`, `cmdk`, `motion`, and `@dnd-kit/*` behind `web/src/components/ui/` wrappers; kept `WorktreeBoard` strictly state-derived (no DnD) | Issue #182 PR 1: accessible tabs/accordions/command palette/reorderable flow steps, compositor-only `<=150ms` motion with `reducedMotion="user"`, and de-verbosed forms/settings |
| 2026-12-05 | Adopted `@mynaui/icons-react` behind `web/src/components/ui/icon.tsx` (`strokeWidth={1.5}` default, `ACTION_ICON_REGISTRY` backward-compatible lookup) and removed `lucide-react` | Issue #182 PR 2: single uniform 1.5px icon style across all working UI surfaces and elimination of wildcard `lucide-react` bundle bloat |
| 2026-12-16 | Added experience rules (feedback timing, confirmation, copy, judgement), limited to what `design/` does not cover | Adapted from a general UI quality prompt; quotas and "invisible background work" were not adopted because they conflict with truthful state |
| 2026-12-23 | Confirmation matrix (`F-23`): strict server + UI confirm with `"Don't ask again"` opt-out **disabled** on `Cleanup`, `Release`, and bulk runs; no confirmation dialogs on single-item `Start`, `Review`, `Fix comments`, and `Prodtest plan/run` | Issue #311: aligns `web_args.py`, `API_CONTRACT.md`, `FEATURE_INVENTORY.md`, and UI to `03-workagent-application.md` |
| 2026-12-23 | Focus ring (`F-27`): standardize on `3px` (`ring-[3px]`, `tokens.css` / shadcn v4) | Issue #311: reconciles `01-foundations.md` with live `tokens.css` / Tailwind v4 ring width |
| 2026-12-23 | `QuestionCard` draft persistence (`F-30`): persist typed drafts in `sessionStorage` keyed by `workagent:question-draft:${runId}:${question.qid}`, cleared on submit | Issue #311: preserves user work on interruption per `03-workagent-application.md` |
| 2026-12-23 | Drop volatile exact importer counts from `05-dependency-audit.md` (`F-26`) | Issue #311: keep package adoption status and guardrails only; exact counts drift immediately |