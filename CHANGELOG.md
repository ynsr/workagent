# Changelog
## Unreleased
- Run `commands["release"]` (auto-detected `./release.sh` on `repo add` or executable `./release.sh` fallback) before `commands["install"]` in `workagent install` and the `install` flow step, with `--no-release` / `skip_release: true` opt-out [438]
- Deterministically auto-resolve `CHANGELOG.md` `## Unreleased` conflicts during local `git rebase` (single- and multi-commit branches) before escalating to an AI harness [439]
- Resolve `repo_snapshot["repo"]` by `key_ref` or canonical filesystem `path` in `run_install_step` and sibling repo-scoped flow steps (`release`, `prodtest_run`, `rollback`) and flow snapshot seeding so post-cleanup install steps run instead of skipping as `install-unconfigured` [437]
- Extract and persist structured `kind="action"` events from `gmd` `--stream --json` NDJSON sessions into `run_events` (with post-run fallback for historical `gmd` runs) so the Web UI Actions feed populates live and post-run [441]
- Keep in-progress (`running` / `paused`) flows and runs visible in Activity, `/api/flows`, and `/api/runs` even when their worktree is soft-deleted [436]
- Add Skip step & continue and Resume from step (`--from-step`) controls for failed and paused flows in Web UI (`ActivityList`, `Flows`, and `FlowStepper`) [432]
- Include `item_failed` in the default pipeline `notify_on` event set (`done`, `waiting_approval`, `failed`, `timeout`, `item_failed`) so mid-wave item failures immediately notify the bound orchestrator while still allowing explicit opt-out via `--notify-on` / `notify_on` [444]
- Issue lifecycle statuses: start/review/release transition tracker issues (`in progress`→`code review`→`ready to release`→`released`; Jira discover-then-transition, gh/glab `status:*` labels; `--no-status` opts out; `cleanup --released` + Dashboard Close-released closes branch-contained issues as `done`) [no-issue]
- Flow wizard: custom-action dropdown lists saved actions; fix-comments same-session checkbox toggles [no-issue]
- Status queries use a short timeout so Dashboard rows never stall on slow host CLIs [no-issue]
- Shell commands inherit proxy/NO_PROXY from env.sh so gh/glab work behind the egress proxy [no-issue]
- Close-released also closes deactivated/release-branch-less rows whose Jira issue is already Released [no-issue]
- Start prompt: push and open a PR/MR only for production-affecting changes [no-issue]
- Session transcripts scope to `sessions/omp/<branch>/<action>/` in preview/headless/interactive for start/review/fix-comments/sync.
- Release flow per-repo flock lock; `/api/release/status` exposes `releasing`, ReleaseCard/Repos dot + disabled button. [no-issue]
- Fix #22: `start` passes full GitHub issue URLs to `git-wt --link`
  (shorthand `OWNER/REPO#N` built `github:OWNER/REPO#N`, which git-wt
  rejects); `register --issue` records the full URL likewise. `review`
  rejects ambiguous shorthand refs with a PR/MR-URL hint instead of
  recording a non-URL `pr_url`.
- Fix #23: `start --yes` (incl. web Launch runs) no longer adopts an
  unlinked cwd repo when linked repos exist — the serve cwd is unrelated
  to the issue, so the established link wins instead of silently filing
  e.g. a personal-checkout path under `jira:IPG`.
- Fix #24: Launch Start/Review default to `--no-runtime` (print the
  runtime command for manual execution); `--no-runtime` previews are
  `cd <worktree> && …` copy-paste runnable with a `--resume` session path
  (server injects `--session-file` even for `--no-runtime`, creating
  nothing) and the Run page gains a Copy-runtime-command button; finished
  start runs resolve their worktree from links for resume/copy.
- Fix #17: dashboard PR/MR label links to the absolute URL; row actions
  hidden until hover (touch/keyboard unaffected) with a history button
  deep-linking the Sessions page (`?worktree=` filter); remote-call/TTL
  cost panel under the dashboard table.
- Fix #18: Sessions page gains a Title column (humanized branch, 50 chars),
  a searchable worktree filter dropdown (+ text filter), and a Kind column
  (Start (task)/Review/Sync from the initiator command).
- Fix #20: Dashboard/Links/Runs/Sessions gain per-repo tabs (`?repo=`,
  repo name = tab title) grouped by registered repo path; sessions resolve
  worktree refs via links, non-matching items under `(other)`.
- Fix #17 (follow-up): PR-status cache TTL extended 3h → 3d; no-PR
  negative cache stays 30min. `_merge_pr` tolerates already-merged/closed
  (cached OPEN state can lag up to 3d); Sessions `?q=` also matches Title.
- Fix cleanup on merged MRs: `glab mr close` fails with "already been
  merged" (not "already closed"), which aborted cleanup before tearing
  down the worktree — now treated like an already-closed MR. Cleanup also
  skips the remote close entirely when cached PR state is already
  merged/closed, and `gh issue close` tolerates already-closed/missing
  issues instead of aborting.
- Fix #16: `parse_ref` accepts the `jira:KEY` form `issue_key()` emits, so
  web Start runs launched from issue dropdown keys (`jira:IPG-984`) parse.
- Fix #15: stale `--no-harness` (renamed to `--no-runtime` in #14) is
  rejected by `/api/runs` validation with a hint naming `--no-runtime`;
  current `--no-runtime`/`-N` already validated (reporter's serve predated
  the rename — reinstall/rebuild after pulling).
- Fix #19: `repo add` no longer requires `--tracker` when the origin remote
  reveals it — GitHub remotes map to `github:OWNER/REPO`, GitLab remotes to
  `gitlab:<host>/<group>/<repo>`; unknowable remotes still exit 2 with no
  half-registered repo left behind.
- Runtime session resume: every real `start`/`review` launch carries a
  transcript path (`--session-file`, routed to omp as `--resume`; the web
  server injects one per run). Runs expose `session_file`/`worktree` and
  resume buttons (terminal + copy `cd <worktree> && omp --resume <file>`)
  appear on Sessions rows/detail always and on run rows/Run log page only
  when the run executed a runtime session. New `POST
  /api/runs/{id}/resume` and `POST /api/sessions/{id}/resume` spawn the OS
  default terminal detached (`$TERMINAL` → `xdg-terminal-exec` →
  gnome-terminal/konsole/xfce4-terminal/xterm). `--session-file` is
  rejected with `--all` (one transcript per worktree — omit it and each
  launch gets its own file). Rename `--no-harness`
  (`-N`) → `--no-runtime` everywhere (flag, `runtime_command` result key,
  messages, docs).
- `review` reuses a tracked worktree's row instead of inserting a
  `pr:<url>` alias that collides on the `worktrees.branch` UNIQUE key
  (crashed re-reviewing tracked worktrees); the row matcher keys on
  branch identity + normalized path (`worktrees.recorded_key`). The
  regression test now runs on a real `state.db`.
- Issue cache + mandatory repo tracker + candidate actions: `issue_cache`
  table (per-source rows, 1h TTL) behind `trackers.list_my_issues(force)`;
  `candidates --reset-cache` clears and re-fetches; `GET /api/issues` and
  `GET /api/candidates` accept `?force=true`. `repo add` requires
  `--tracker` (exit 2) and `repo list`/`GET /api/repos` show a resolved
  `tracker` column. LinkSet tracker dropdown with URL auto-ref. Candidate
  rows gain Start/Review/Register actions via the run pipeline; `register`
  runs are keyed per path (`register:<path>`).
- SQLite sessions + cutover: `workagent migrate` one-shots
  `links.json`/`pr_cache.json`/`harnesses.json` into `state.db`
  (counts verified, files deleted, `config.json` kept; idempotent re-run
  is a no-op) and all link/PR-cache reads+writes delegate to SQLite
  afterwards. Every real harness launch records a session row (timestamp
  id `…Z-<4-digit>`, runtime, initiator command, prompt, `.jsonl` path;
  `finished`/`failed` on completion) with `GET /api/sessions` +
  `GET /api/sessions/{id}` and a web Sessions page. `cleanup`
  squash-merges open PR/MRs first (`--no-squash` opts out; remote branch
  harness-name conditionals for launch argv.
- `candidates` now also lists unregistered on-disk worktrees under the
  scan root (default `~/dev/worktrees`, overridable via the `scan_root`
  config key): both `<repo>/<branch>` and `<repo>/<issue-type>/<branch>`
  shapes, validated via `git worktree list`, linked paths excluded. Third
  Rich table, `worktrees` key in `--json` and `GET /api/candidates`, and a
  "Worktrees" tab in the web Candidates card (copy-path per row,
  read-only — no auto-register).
- Picker raw-mode fix: option/label lines now end `\r\n` (plus `\r`
  before erase cycles), so arrow-key prompts render without the staircase
  effect on real ptys; `j`/`k` also move the selection.
- Recorded-PR fallback: when the cache and the live query yield no PR but
  the link records a `pr_url`, the recorded URL fills the PR cell (state
  unknown). Negative (no-PR) cache entries expire after 30 min instead of
  3 h; GitLab MRs render `MR #N`.
- CI status: `status`/`link list` tables, the `status <ref>` detail panel
  (`--json` included), and the web table/detail gain a `ci` column —
  `success`/`failure`/`running`/`not_started` via `gh`/`glab`
  (`refs.fetch_ci_status`; soft-fails to null with a stderr warning),
  cached 10 min per branch tip (`store.cache_ci_status` in
  `pr_cache.json`); Rich tables render ✓/✗/●, `-` otherwise.
- New `workagent open <ref>`: open the linked worktree in the OS file
  manager (`xdg-open`/`open`/`explorer`, detached); prints the path on
  stdout, refuses missing/invalid worktrees. Also runnable from the web
  UI (Status table row action) via `POST /api/runs`.
- `cleanup --merged --yes`: clean every linked worktree whose PR/MR is
  merged/closed (anything else, live-harness, and invalid entries become
  `skipped:<reason>` rows — never torn down; `--dry-run` previews;
  `--json` prints `{"results": [...]}`). The web UI offers it as a
  "Cleanup merged" bulk button next to "Review all" (`review --all`) and
  "Sync all".
- **BREAKING**: `GET /api/links` renames the `sessions` key to
  `worktrees`, and `workagent link list --json` renames its `sessions` key
  to `worktrees` — same shape, new key. Stored link state is unchanged.
- Web UX wave: `?q=` search over the status table (URL-synced), first-seen
  `added_at` column (stamped by `store.record_link`, never bumped; default
  sort newest-first), CI badge, per-row `open` action, bulk
  Review-all/Sync-all/Cleanup-merged buttons with confirm dialogs,
  dropdown selects for repo/launch pickers, a Candidates card backed by
  `GET /api/candidates`, and an invalid-worktree banner + row highlight
  (`wt_valid: false` from `/api/status` — missing path or not a live git
  worktree; remove via the Delete action).
- `candidates`: lists unlinked open PR/MRs across registered repos
  ("Unlinked PR/MRs" table; linked URLs excluded) and my recent issues
  ("Recent issues (reported by me, last 7 days)" — jira To Do/In
  Progress reported by me in the last two months + GitHub issues
  `--json` prints `{"prs": […], "issues": […]}`;
  `--csv` renders the PR/MR table as CSV with raw (unescaped) titles;
  CSV/JSON carry raw user content either way, Rich tables escape it.
  CLI failures become stderr warnings, never a non-zero exit. My-issues
  JQL is `status in ("To Do", "In Progress") AND created >= -60d`
  (Jira has no month unit; "To-Do" with a hyphen does not exist). glab
  installs lacking `--state` on `mr list` fall back to its stateless
  open-MR listing. Read-only web endpoints `GET /api/issues` (my issues
  + `warning`) and `GET /api/candidates` (same data server-side).
  `store.record_link` stamps `added_at` on first link (never bumped by
  updates).
- One live AI harness per worktree: `start`/`review` (and `sync`'s
  conflict-harness runs) record the running harness in a locked
  `harnesses.json` (pid-liveness sweep; dead entries self-heal on the
  next read) and refuse a second launch on the same worktree with
  exit 1 — `worktree <path> already has a live harness (<name>, pid
  <pid>) — wait for it to finish or kill it`. `--no-harness` is never
  guarded and never records.
- `status`/`link list` tables, the `status <ref>` detail panel
  (`--json` included), and the web table/detail gain a `harness`
  column: `<name> <pid>` while a harness is live on the worktree,
  `—`/empty otherwise (present in `--csv`, `--json`, and `/api/status`).
- `review --all`: reviews the PR/MR of every not-reviewed worktree in
  parallel `python -m harness review` children (`--sequential` spawns
  and waits one at a time; `--fix` appends an auto-fix prompt segment;
  `--post-comments` appends an auto-comment segment). Skips
  reviewed-at-tip, no-PR, missing-worktree, and live-harness entries
  with a stderr note; prints a key/PR/exit-code summary and exits 0
  with "nothing to review" when nothing is reviewable. Bare `review`
  without a ref is now a usage error (exit 2) suggesting `--all`.
- Reviewed flag: a successfully launched review records `reviewed`/
  `reviewed_at` (the worktree's branch tip) on the PR link; `review
  --all` skips it until the tip moves — a new commit resets the flag
  automatically so the worktree becomes reviewable again.
- Session→Worktree terminology: prompts, errors, and table titles now say
  "worktree" ("Linked worktrees", "multiple worktrees match"); `cleanup`,
  `cd`, `link remove`, `status`, `sync`, and the web `/api/status` +
  `/api/path` endpoints resolve refs via the shared
  `worktrees.resolve_worktree`/`pick_worktree`. JSON keys and stored
  link state are unchanged.
- Web UI: `harness serve` — local FastAPI server + React/Vite/TypeScript
  frontend (`web/`, built to `web/dist`) with CLI feature parity: session
  dashboard (branch, commits behind|ahead, PR), launch `start`/`review`,
  repos, tracker↔repo links, sync, cleanup, register, run logs over SSE
  with cancel, doctor. Read endpoints reuse the in-process CLI helpers;
  mutating commands run as `python -m harness` children with per-target
  concurrency (409), confirm/force gating, and ≤10k-line buffers. New
  optional dependency group: `web` (fastapi, uvicorn). The server is
  unauthenticated: loopback-only bind by default, Host/Origin allow-list;
  existing command help output is unchanged.
- `harness serve` default static dir now falls back to the install
  receipt's `source_dir` when running from a site-packages install, so a
  built `web/dist` in the source repo is found without `--static-dir`.
- `install.sh` installs the `web` extra (fastapi, uvicorn) and builds the
  web UI (`npm ci && npm run build`) automatically; graceful warnings when
  npm is missing or the build fails.
- Jira support: `KEY-123` / `<host>/browse/KEY-123` refs via `jira-cli`.
- Resilient `start`: existing branch/worktree resumes instead of failing;
  upstream verified to point at the feature branch, never the base.
- `start` from inside a linked worktree on a non-protected branch continues
  on that branch — no new issue-named branch is created (same rule when
  `--base` names a non-protected branch).
- AI-harness prompts now pin the push target: exact worktree and
  `push to origin/<branch>` — never create or push a different branch.
- Running `start`/`review` from a linked worktree resolves the repo to the
  main checkout (links and repo registry point at the main repo, not the
  worktree).
- `start`/`review` accept extra harness args after `--`; `doctor` checks `jira-cli`.
- Fix `start` in TTY mode: the harness now runs inside the new worktree
  (cwd changed before `execvp`) instead of staying in the launch directory.
- `-N` shorthand for `--no-harness` on `start` and `review`.
- `--base` completes local and remote-only git branches of the current
  directory (offline: reads the origin mirror, never the network; filtered
  by prefix; empty outside a repo).
- `--base <remote-only branch>` works: `start`/`review` materialize a local
  branch tracking `origin/<branch>` (fetch-free) before git-wt sees it;
  a branch missing locally and on the mirror fails with a `git fetch` hint.
- `start --no-harness`: skip launching the harness — print the exact harness
  command and replace the process with an interactive shell inside the
  worktree (non-TTY: print and exit). Same for `review --no-harness`.
- `start --base <branch>` naming a non-default branch (not `main`/`master`/
  `develop`/repo default) runs on that existing branch: worktree created for
  it via git-wt (naming unchanged), upstream `origin/<branch>`, no new branch.
  Default-base `--base` still creates a new feature branch as before.
- Tracker↔repo guard: `start`/`review` persist the tracker→repo mapping
  (`jira:PREFIX`, `github:OWNER/REPO`, `gitlab:host/group/repo`) on first use
  and require confirmation (`--yes` non-interactive) before using a different
  repo; manage via `harness link list|set|remove`.
- `cleanup` accepts fuzzy refs (session key, issue number, branch/worktree
  substring; interactive pick on ambiguity) and treats an already-closed
  PR/MR as success, continuing with local cleanup.
- Repo-picker flow for `start`/`review` (no `--repo`): cwd linked → use it;
  cwd unlinked → y/N (No falls through); outside any repo → single linked
  repo wins, multiple → interactive pick, none → type a repo (or abort
  non-interactively). Selected repo is linked to the tracker project.
- Shared ref resolution: `status`, `sync`, `review`, and `cleanup` accept
  fuzzy refs (session key, issue number, branch/worktree substring) with
  shell completion over session keys, branches, and worktree names.
- `status` and `link list` enrichment: `commits` column `B|A` = B commits
  behind, A ahead of the remote-tracking base branch (`gone` for missing
  worktrees; legend on stderr), latest PR/MR per branch with bright state
  colors, `--worktree` toggles the path column, `status <ref>` shows a
  detail panel (PR title/author/URL, counts; `--json` too).
- Status cache: per-branch entries in `pr_cache.json` (PR, host tool, base
  branch, branch/base tips, counts) are reused while both tips are
  unchanged and the entry is <3d old — repeat `status` runs skip host-CLI
  detection and PR/MR API calls entirely; `--refresh-pr` re-queries the
  PR/MR. gh↔glab mis-detection self-heals (the other CLI is tried and the
  working one is remembered). PR titles with `[` no longer crash Rich
  (markup is escaped).
- New `register <path>` subcommand: adopt an existing (unregistered)
  git worktree as a session link. Session key defaults to `jira:<KEY>`
  derived from the branch name, else `branch:<branch>`; `--issue`/
  `--key`/`--repo` overrides; `--force` overwrites an existing link for
  the key. Registered worktrees resolve for `status`/`sync`/`cd`/
  `cleanup` like `start`-created ones.
- The default `sync` remote rebase now pulls the rebased branch into the
  local worktree afterwards: fast-forward when possible, otherwise a
  hard reset guarded by `git cherry` (only when every local commit's
  patch-id exists on the rebased branch; genuinely new local commits
  leave the worktree untouched). If the server rebase fails (e.g.
  conflicts), sync falls back to the `--merge` flow automatically.
- `sync` pushes the session branch to origin after every successful local
  merge (`--merge`, including after harness-resolved conflicts) — the old
  `--push` flag is gone because push is now the default. `--yes`/`--force`
  also auto-launches the coding harness on unresolvable conflicts in
  non-interactive mode (`omp -p --auto-approve`), and `--all` continues
  with the remaining sessions even when one fails.
- `status <ref>` detail shows how to open a missing PR/MR: a web
  create-PR URL for GitHub remotes, otherwise a ready-to-run
  `glab mr create --repo <host>/<path> --source-branch <branch>` command
  (also present as `create_hint` in `--json`).
- New `harness cd <ref>` prints the session's worktree root
  (`cd "$(harness cd IPG-959)"`); `completions show|install` now also
  provides a `harness-cd` shell function so `harness-cd <ref>` changes
  directory directly.
- PR/MR lookups pick the host CLI from the repo's origin URL: the remote
  host is matched against gh's known hosts (`~/.config/gh/hosts.yml`) and
  glab's (`~/.config/glab-cli/config.yml`) — GitHub hosts query `gh`,
  everything else `glab`; unknown hosts fall back to the old auth-status
  probe. The choice is persisted per registered repo (`repos.<name>.tool`,
  validated against the stored remote URL — a changed remote re-detects),
  so GitLab repos never trigger a failing `gh pr list` (and its warning
  spam) and repeated runs skip detection entirely.
- `status <ref>` detail panel (and `--json`) reports the full issue URL —
  `<jira site>/browse/KEY` from jira-cli's config (previously the bare key;
  also replaces a hardcoded Jira site in `start`'s worktree link), or the
  GitHub issues URL derived from the session key; a stored URL wins.
  `start` records the URL as `issue_url` in links.json.
- Interactive multi-choice prompts (ambiguous session refs, multi-repo
  tracker pick) now use a shared arrow-key picker (`harness/pick.py`):
  ↑/↓ selection with a `❯` marker, optional dim description per item,
  Enter selects, q/Esc/Ctrl-C aborts; non-TTY runs keep the actionable
  error instead of prompting.
- New `harness sync [ref]`: default remote rebase (`gh pr update-branch
  --rebase` / `glab mr rebase`); `-m/--merge` merges origin/<default> into
  the session branch locally (push only with `--push`), no PR falls back to
  local merge; sole-conflict `CHANGELOG.md` auto-resolves when every hunk
  stays inside `## Unreleased` (bullet union); other conflicts prompt on a
  TTY, `--harness` launches the coding agent to resolve, non-TTY exits 2;
  dirty worktrees abort; `--all`/`--dry-run`/`--json` supported.

## 0.4.0 — 2026-12-29
- Fix JSON Content-Type on orchestrator API requests and enable orchestrator mode by default for message and prodtest run sessions [430]
- Update `workagent-orchestrate` skill with pre-dispatch `gmd active-chat --json` URI discovery and CLI sync (drop `--acp`, document `run watch`/`flow watch` and `prodtest run --skip-plan-binding`) [425]
- Extend OrchestratorLinkButton to initiate and attach orchestrators across pipelines, flows, and runs with biggest-owner resolution [424]
- Simplify Flow/Run entities to a 2-level model (`flows` → step `runs` + standalone `runs`, `run_events.flow_id`, idempotent migration), add `/api/activity` and flow events/cancel endpoints, and replace the global `Runs & Flows` page with shared contextual `<ActivityList />` and a compact sidebar Activity drawer [413]
- Add opt-in `--skip-plan-binding` flag to `prodtest run` across CLI, help catalog, web allowlist, and ProdtestLaunch UI [421]
- Add cross-harness read-only action streaming (`agy`/`omp`/`gmd`) into SQLite `run_events`, Gemini-style collapsible `ActionStreamFeed` UI with opt-in Raw log toggle, and `workagent run watch` / `flow watch` CLI observers [415]
- Gate invalid prodtest plans in `prodtest plan` before commit/push/upsert and normalize relative vs. absolute `plan_path` in `_plan_stored_divergence` [418]
- Add harness-aware Open / Resume Orchestrator button to Flow and Pipeline details with Web PTY resume endpoint [414]
- Prevent `flow run --resume` from short-circuiting composite steps (`cleanup`, `release`, `prodtest_run`, `rollback`, `install`) via session resume and restore `reviewed` markers after resumed review/fix-comments steps [409]
- Preserve repo_snapshot keys on flow resume/start backfill and discover existing orchestrator URIs before auto-minting [408]
- Track detached `--terminal` run lifecycle (`running` → `finished`/`failed`), detect immediate terminal-emulator spawn failures, and capture harness failure exit codes and output tails in `watch-and-exec` [406]
- Persist full executed command/args, model_id, and effort on sub-runs and capture gmd terminal/preview chat_url and session_file for Open in Gemini Web and Resume buttons [404]
- Include @Gembridge mention in gmd notify prompts so Gemini Web orchestrators wake with local tools attached [402]
- Add per-repo local install command, `workagent install` CLI, sequential `install` flow step, and Dashboard/Repos UI controls [400]
- Fix CLI flow steps launched under WORKAGENT_PARENT_RUN_ID falsely flipping to cancelled while running [395]
- Link, display, and resume message-related AI harness sessions across CLI, REST API, and Web UI [394]
- Enable cleanup test/recovery options (run-tests, auto-fix-tests, auto-sync) by default (opt-out) and default release checks to local [396]
- Fix install.sh web build failing when NODE_ENV=production skips dev dependencies [no-issue]
- Pass stdin dash argument and standalone flow identity, PR URL, and error details in gmd notifications [392]
- Enrich auto-minted orchestrator bootstrap prompt with skills, @Gembridge, and repo/workspace context [390]
- Fix auto-minted agy orchestrator URIs to use real conversation IDs and emit standalone flow notifications on exit-2 failures [388]
- Auto-mint per-pipeline orchestrator URIs on failure or approval gate and fix gmd orchestrate chat URL and parent run propagation [385]
- Fix pipeline idle watchdog eagerly linking flow/run IDs and probing active child-step transcripts and DB activity [383]
- Fix parallel start and pipeline runs deleting each other's worktree and run records during concurrent link updates [379]
- Add server-managed PTY and embedded xterm.js Web UI terminal drawer for interactive flow steps [373]
- Add workagent quick-review for fast single-turn spec+plan and task diff reviews across harnesses [378]
- Support automatic flow continuation after interactive terminal steps with wrapper shim, sentinel, tmux option, and --mark-step-done [372]
- Add tool-bug auto-filing CLI/service, create-github-issue integration, guarded auto-fix flows, REST API, and Pipeline UI links [367]
- Add Pipeline Web UI control plane with Pipelines list, wave/DAG detail inspector, visual builder, Pipeline Templates tab, and RunDetail links [370]
- Add multi-harness orchestrator URIs, watchdog timeouts, auto-notify, and workagent notify CLI [366]
- Add native multi-wave pipeline orchestration engine, CLI, templates, and REST API [365]
- Add GitLab-style retried flow step runs and interactive harness-session resume with attempt history and recovery UI [364]
- Move active repo selector into sidebar and scope non-admin pages [363]
- Add rollback action and flow step for release-able repos via gitsmith [362]
- Add persistent versioned artifact registry (CLI, REST API, Worktree/Prodtests Markdown viewer UI, and using-workagent skill) [300]
- Align AI icon suggestions with the MynaUI registry, replace custom release menu and browser prompts, and fix run timing display [308]
- Surface prod-test failures, StatusTable status glyphs, board needs-you status, unknown run states, and distinct status icons [307]
- Require confirmation for timeline Cleanup, fix premature release toast, focus Cancel in destructive dialogs, and fix Dashboard toast copy [306]
- Add release-scoped `prodtest run --repo` validation with deployment pipeline and version gates, per-feature and overall reports, `release --run-prodtest` / Release card toggle, `prodtest_run` flow step, and Prodtests release runs UI [316]
- Refactor external data caches into persistent SQLite read tables with a background CacheScheduler, /api/caches status and control API, and Cache Status dialog [315]
- Remove bulk --all flags from review, sync, and prodtest run across CLI, web API, scheduler, and UI (keeping link destroy-deleted --all) [347]
- Overhaul flow run resume semantics (--resume, --from-step) and add command copy/paste in FlowWizard [317]
- Remove dead then-fix helpers, validate then_fix_comments booleans, tighten use-review-session, and finish gitsmith cleanup [no-issue]
- Auto-post review comments (remove --post-comments) and resolve top-level # Code Review bot comments via rocket emoji [no-issue]
- Append fix-comments prompt for review then-fix-comments, enable it by default in Launch and flow review steps, and add insert-between step buttons [341]
- Migrate worktree commands from vendored git-wt to standalone gitsmith CLI [321]
- Pass --headless to gmd ask in headless mode unless --headed or --headless is explicitly set [320]
- Add issue summary and PR/MR title headers to all AI harness prompts and replace fixed prompts with compact skills in docs/skills [336]
- Re-run tests before aborting cleanup auto-fix on unchanged HEAD so environment and cache fixes succeed [337]
- Check both default and release branch CI in release status and show Fix CI in Release table when branch CI fails [332]
- Reconcile stale failed flow runs and orphaned flow step runs on supervisor exit, server rehydrate, and flow listing [330]
- Fix WorktreeDetails flow stepper showing mixed or duplicated steps on retried flows and prioritize active running flows [328]
- Redesign the Run detail page UI, link parent runs to worktrees, and add worktree filtering to Runs and Flows [314]
- Fix cleanup and release flow steps showing succeeded on the Run page when the step actually failed [326]
- Prevent flow runs with an explicit start-step repo from hijacking another repo's worktree for the same Jira issue [324]
- Allow starting tasks on worktrees registered via merge request or pull request using their branch-keyed ref [322]
- Fix flow runs failing to detect the target repository for GitHub/GitLab issues by scoping worktree ref matching, supporting issue/SSH remote repo detection, overriding mismatched template repos, and auto-detecting repo in FlowWizard [312]
- Adopt gemdelegate #7: 15m sliding progress watchdog, progress stream events, Chat mode, and thinking-level mapping [303]
- Support registering, reviewing, and tracking PRs from forked repositories and multi-remote checkouts [301]
- Pass --no-tty in web UI and append it server-side for headless prodtest, start, and review runs to prevent bubbletea TTY errors [297]
- Expand the Dashboard repository filter to all page sections and redesign it as a prominent top scope bar with searchable overflow [284]
- Add auto-sync, auto-fix test failures, and redesigned cleanup dialog options [294]
- Sync prodtest plan validator and redaction rules with updated prodtest-plan and prodtest-run skills [292]
- Detect and display production test plans from PRs, MRs, and releases in the Prodtests table, plan viewer, and prodtest actions [290]
- Fix loading production test plans from worktrees, repos, or release commits when stored path is missing [281]
- Stop reporting cancelled CI jobs and pipelines as failures [283]
- Release keeps failing closed on a cancelled CI pipeline, while fix-ci skips it [283]
- Skip AI validation judgment when the agent already ended with an explicit verdict token such as JOB_DONE [288]
- Cancel running flow steps and persisted runs instead of 404ing in the web UI [285]
- Show failed CI status immediately when a required GitLab job fails mid-pipeline and poll running CI faster in the web UI [279]
- Hydrate desktop display and clipboard session environment variables for subprocesses and spawned terminals [277]
- Adopt gemdelegate hooks (30m timeout, strict outcomes, dynamic models) and add Gemini Web link and summary card to RunDetail [269]
- Fix registered worktrees disappearing from Dashboard StatusTable when parent reference points to itself or forms a cycle [274]
- Show registered PRs in Worktrees StatusTable when PR title is missing and invalidate stale PR cache [271]
- Fix start passing the main repo worktree path instead of creating a distinct child worktree for related repos on GitHub and GitLab issues [268]
- Add Gemini Web harness using gmd CLI delegation and disable ACP when unsupported [267]
- Add a Fix CI flow step and an option to run repo tests during cleanup [265]
- Fix follow-up runs failing with no_worktree error for adhoc, flow step, and other worktree-scoped runs [261]
- Accelerate PR, CI, review, and issue cache expiry during active AI runs and invalidate immediately on exit [258]
- Add single-user Login page with config-stored username/password and 60-day session tokens for the web UI [256]
- Mark failed or terminated flows as failed instead of leaving them stuck in running status [255]
- Add per-worktree refresh, PR title in details, latest flow stepper, and WorktreeBoard selection/reload [253]
- Refresh in-progress CI statuses after 30s instead of 10m in StatusTable and ReleaseCard, and log background CI/review refresh errors [251]
- Standardize all web UI icons on MynaUI 1.5px strokes via a shared icon wrapper and remove lucide-react [182]
- Simplify web UI pages, forms, settings, command palette, tabs, and flow step reordering with accessible disclosure and keyboard controls [182]
- Show active flow steps and populate Runs and Flows lists on WorktreeDetail while a new worktree flow is still in its start step [246]
- Avoid duplicating AI harness session output in run logs by suppressing redundant summary stdout printing [245]
- Fix Jira start failures by passing resolved issue/slug to git-wt instead of --link, and print flow step errors to stderr [243]
- Preserve recent log lines and error messages by dropping oldest lines when run logs exceed the cap [241]

## 0.3.0 — 2026-12-04
- Add No model and No effort picker options to omit --model/--effort flags [239]
- Add configurable ACP options probe timeout and predefined fallback models/efforts for harnesses [239]
- Add `workagent flow schema --json` and `INPUT:` help sections documenting `--steps`, `--step-config`, and dynamic field discovery [no-issue]
- Guard one-block-per-command and group stub `subs:` alignment across all CLI levels in help tests [no-issue]
- Omit validation and judge log entries from run output whenever no AI judgment step ran [no-issue]
- Clean up stale git worktrees during Destroy, on a 24-hour schedule, and via `link prune-worktrees` and the web UI button [236]
- Add v2 agent help rules (`OUTPUT:`, `ENV:`, `idempotent` safety tag, line/char budgets, and `--help-json` introspection) [no-issue]
- Expand --help-full recursively across all subcommand groups and leaves while deduplicating root-level options and exit codes [no-issue]
- Add TTY-aware agent-grade --help/-h with strict man-page format and compact mode [no-issue]
- Scope agent rules per directory with automatic links and size checks [no-issue]
- Avoid duplicate sync run rows in flows, unify parent and child run log coloring, and fix unreadable text in light theme [197]
- Separate validation judge output, quote generated commands, default to Flows sorted by recent run, and link flow steps in a compact layout [197]
- Fix duplicate flow step rows and persist live run logs to the database so they stream and survive server restarts [229]
- `serve` and `service install` now bind `0.0.0.0` by default (all interfaces); use `--host 127.0.0.1` for loopback-only [no-issue]
- Fix web `serve` losing `gh`/`glab` by always including tool folders in its startup path [no-issue]
- Add surrounding-context & untrusted-data rule to message actions; rename adhoc/validate to custom-prompt/verify-jira [230]
- Show message content with muted sender, ID, and timestamp in the Run on Message dropdown and filter across all fields [230]
- Skip AI judgment for Agy harness (keep for OMP) and run AI rebase directly without git merge when Sync method is Rebase [223]
- Request a rebase instead of a merge in the Sync conflict prompt when the selected Sync method is Rebase [221]
- Fix headless validation retrying successful `fix_comments` and `start` runs when a branch is pushed without a local upstream tracking ref [217]
- Append repo name to worktree keys when starting or registering worktrees from PR or MR links [213]
- Cleanup commands and subcommands now return a compact report of removed items, cascades, and transcripts across soft and hard deletes [211]
- Automatically retry AI runs without `--effort` when the selected model does not support effort levels [204]
- Drop the in-app diff viewer feature from the web UI and API [200]
- Fix web runs staying stuck in Running state after a serve restart by persisting their database ID and reconciling orphaned rows [207]
- Support default AI model and effort in Settings, keep model chooser open until both are picked, and persist flow template harness defaults [203]
- Support selecting Rebase (default) or Merge locally for Sync in the Launch Sync tab and flow step editor, plus `--rebase` CLI flag [196]
- Fix high idle CPU caused by full-table PR cache rewrites, missing-worktree cache misses, and status enrichment errors
- Re-run button on the web run page now adds `--fresh` automatically when a flow run fails with a `--steps` chain-change error [183]
- Replace separate harness, model, and effort selectors with a single combined popover picker across the web UI [181]
- Flows given an MR or PR URL now resolve to their linked worktree and fail fast when none exists [188]
- Auto-register and link worktrees for fresh PR/MR URLs in flow, action, adhoc, and sync commands with `--no-auto-register` opt-out [189]
- Fix CI prompt now includes the failing GitHub or GitLab job URL and the last 50 lines of its terminal log [186]
- CI status now reports the main pipeline instead of a later side-CI, with per-repo ignore globs (`repo update --ci-ignore`) [184]
- Fix web UI build and restore release status cache invalidation after repo pull [178]
- Auto-recover repo pull from stale or multi-branch tracking errors and hide the Pull button when local matches remote [178]
- Repo pull names the previous branch in the success notice when it auto-switches to the default, and keeps tracking remotes pointed at non-origin hosts [178]
- Add web design language docs derived from Agent Orchestrator (web/DESIGN.md, web/design/) [177]
- Web UI: minimal status glyphs, quiet icon buttons with tooltips, list-style agent questions, calmer selects [177]
- Web UI: replace native browser tooltips on form help icons with styled tooltips and remove unused alert component [177]
- Prevent main repo folders from being deleted during hard cleanup or destroy, and ensure scoped AI session directories are fully removed [169]
- Fix GitHub PR cleanup failing in linked worktrees after merge [168]
- Cleanup deletes merged feature branches from the remote, including external merges and soft-deletes; long-lived branches are kept [124]
- New Task Start form sticks base branch, Implement/Plan action, and run mode per repo; related repos hide the selected repo [114]
- Add conversational multi-worktree orchestrator mode (`workagent orchestrate`) with `spawned_runs` API and live `SpawnedWorkersCard` UI [157]
- Skip the LLM validation judge when the harness self-attests JOB_DONE or INTENTIONALLY_UNCOMMITTED_CHANGES and gates pass [162]
- Add opt-in background PR & CI auto-watchers (auto_fix_ci, auto_fix_reviews) with signature deduplication, watch CLI, and web toggles [154]
- Refresh watcher snapshots each pass, harden dispatch errors, and guard rapid watcher toggles [154]
- Add built-in recurring Cron/RRULE schedules for flows, actions, and maintenance commands with CLI, REST API, and Automation Library tab [156]
- Persist run duration, model, effort, token, and cost telemetry in state.db and display badges, pills, and a Usage summary bar on Runs [155]
- Store normalized PR checks, review threads, and worktree feedback timeline events with inline Fix CI, Fix comments, and Cleanup actions [146]
- Nest child runs under parent flow and batch runs in RunsTable and add a visual FlowStepper with inline Resume and Skip step controls [143]
- Stream live database updates to the web UI over SSE via SQLite change-log triggers and relax background polling when connected [147]
- Consolidate web sidebar from 15 links to 7 destinations and convert Launch pages into slide-over drawers with backward-compatible routes [135]
- Add derived delivery stage (kanban_column, display_status, attention_reason) and Dashboard Kanban Board view with Board/Table toggle [134]
- Add global Command Palette (Cmd+K / Ctrl+K) and keyboard navigation shortcuts across Dashboard, Runs, Messages, and Prodtests [136]
- Add agent-orchestrator vs. Workagent UI/UX comparison report and 14-issue improvement roadmap [126]
- Fix ACP harness runtime bugs (supervised Q&A, stderr tail, validation, env.sh, options refresh, transcript UI) [128]
- Harden ACP follow-ups: sync stderr drain on init failure, own block for unknown events, explicit transcript styling with sticky user toggles, shared run-mode flags [128]
- Re-running a flow after a step-0 failure now starts a fresh run instead of failing when step configs differ [132]
- Generic ACP harness layer (`--acp`/`--run-mode acp/terminal` + `--model/--effort`) with options API, run input, and question cards [112]
- Starting or reviewing a PR worktree no longer crashes when reusing a path from a cancelled or deleted worktree [119]
- Failing CI links now point at the failed job instead of a newer successful one [116]
- Add Antigravity (agy-guard) as the default AI harness, with a default harness setting and per-run harness pickers across CLI and web [113]
- Destroying a worktree deletes its runs, flows, message links, and harness transcripts; startup sweeps leftovers [108]
- Flow templates accept multiple Start steps anywhere in the chain, including a Plan-mode start; compose keeps every start [109]
- Flow chains reject a Start step after cleanup, so teardown never revives the closed issue in a fresh worktree [109]
- Dashboard Close released also covers deleted-table picks and Destroy deletes every selected row sequentially [105]
- Dashboard repo tabs stay visible with the shared filter; destroyed rows no longer ghost the Close-released scope; Destroy refreshes per row [105]
- Flow Re-run from the run detail page works again: it shows the confirm dialog and passes confirm for flow runs like other destructive runs [99]
- Run history is one list now: transcripts live on runs and the Sessions view is gone [104]
- Suggest-icon prompt covers all Lucide icons and avoids already used icons on flows/actions [84]
- Messages page gains a Register button and Message Launch auto-registers unknown permalinks, pinned by repo or worktree [94]
- Restarting serve is faster: DB migrations stay synchronous while cleanup and branch backfill run in the background [81]
- Message runs auto-register unlinked Mattermost permalinks on first use: fetch via mm and register, still fails with a clear --repo hint otherwise [79]
- Flow run with a cross-tracker issue URL no longer dies ambiguous: start hands downstream steps the link key and URL refs prefer the stored row [71]
- Flow run with a different --steps chain no longer silently skips steps: resume keeps the stored chain and the override fails fast, use --fresh for a new run [77]
- Repos gain per-repo StatusTable overlay buttons: fixed + dedicated toggles via the Repos page dialog or repo update --overlay-buttons [59]
- Flow templates and actions gain an AI-suggested Lucide icon: IconPicker on both forms, Suggest-icon button via a cheap judge-style harness run, split-button run-mode/category controls [62]
- Fix-default from the web no longer fails with needs --yes: confirmed release runs now append --yes like other destructive runs [68]
- Flow template steps gain Parallel/Sequential mode for multi-worktree runs: all-parallel chains fan out at once, any sequential step runs worktrees one by one [61]
- Flow editor gains All-parallel/All-sequential buttons, a fan-out summary, and per-step badges on templates, wizard, and run detail [72]
- Flow editor buttons and execution hints now reflect which steps can run in parallel [72]
- Serve restarts no longer kill running flows: detached runs survive shutdown and are re-adopted on boot [66]
- StatusTable no longer blocks on issues without status labels: unknown issue states are cached like other cells [55]
- Cache TTL docs now describe what each timeout covers [no-issue]
- Repo names are now unique: reusing a name for another repo fails with a clear error instead of silently taking over [54]
- Review accepts GitHub shorthand refs (OWNER/REPO#NUM resolves via gh; issue numbers fail with a start-first hint) [49]
- Message runs fixed: per-message run keys, live Run buttons with confirm, repo-path fail-fast with --ref hint, plus rename guards [44]
- Message launch pins repos with repo checkboxes (one run per repo) and messages track linked worktrees via --worktree [46]
- Message actions pin one repo (--repo is prompt context) with Start-style related repos recorded via --related-repo and paths appended to run prompts [46]
- Run resume finds rescoped review transcripts and headless review chains the fix run [no-issue]
- Shell completion works on every Tab press, and duplicate dev-tag warnings in the web build are fixed [no-issue]
- Maven pre-release runs failed-tests report but still fails the gate when `mvn verify` fails [no-issue]
- Sidebar groups Dashboard/Launch, Flows/Sessions/Runs, templates/actions, with Repos/Trackers/Links and Doctor/Settings pinned below [no-issue]
- Runs page persists every run with live logs; flow steps print separators and keep per-step child records [42]
- Launch gains Adhoc Prompt tab (multi-ref, headless/terminal) plus bulk/detail shortcuts; tables refresh right after add/edit [no-issue]
- Flow templates gain prodtest-plan steps and merge-PR-only cleanup, plus a Judgement preset usable as flow action and custom action [no-issue]
- Headless runs now double-check finished work and retry on their own until the job is done [no-issue]
- Cleanup no longer crashes on start: missing link key passed to the status lookup [no-issue]
- Every command now picks up shell settings and secrets automatically, so saved tokens and proxy work everywhere [no-issue]
- Cleanup gains Merge PR only: squash-merge the open PR/MR with no teardown via --merge-only and the dialog button [no-issue]
- Dashboard top bar collapses Sync/Review/Fix-all/Cleanup/JSON/CSV into one Bulk actions menu; StatusTable gains PR-status, issue-presence, author filters [no-issue]
- StatusTable gains linked-issue status column/filter/badge (jira/gh, 10-min cache, Refresh PR refetches) replacing presence-only filter [no-issue]
- Close released now sweeps soft-deleted worktrees: Jira Released closes them, else skipped:deleted [no-issue]
- Doctor test isolates web-dist freshness so receipt ok/stale stays deterministic [no-issue]
- Prodtest run threads stored plan revision through the lock, warns on store/disk divergence, owns checkout teardown once, drops racy pre-check [no-issue]
- `prodtest run --all` runs every released plan sequentially in-process with skipped rows, continuing past failures; Dashboard + Launch use it [no-issue]
- Prodtest follow-up reports are capped before posting and results cases are validated against the plan [no-issue]
- Prodtest checks releases automatically: generates a test plan with the fix, then verifies it live after release [no-issue]
- Release marks every shipped issue as released, not just the first one found [no-issue]
- Jira variants per request: code review→[Review, R2R], ready to release→[..., Review], released→[Released, Done]; Code Review dropped; transitions logged in AGENTS.md [IPG-1066]
- Jira move variants now match the IPG workflow (Review first for code review; no Code Review/Closed phantoms; no Ready to Release→Done fallback) + verdict settle accepts bare Review [IPG-1066]
- `jira` invocations inherit JIRA_API_TOKEN from ~/.secrets/.env when not already exported (fixes status-transition auth failures; token never logged) [IPG-1066]
- Removed row-only `link purge-deleted` and the Deleted-table Clear button; Deleted cleanup now goes through Destroy (worktree dir + local branch + row) [no-issue]
- Lifecycle statuses: start/review settle issues to code review (no-review work to done), approved reviews to ready to release, changes-requested to in progress; `cleanup --released` closes contained issues [no-issue]
- Cleanup fails closed on host merge blocks (unresolved discussions→405) pre-merge; fix glab JSON flag + matcher shadowing [IPG-1052]
- Release merge waits out MR `checking` mergeability, retries one transient 405, hints `--checks ci` only on a real pipeline gate [no-issue]
- `start --related-repo` no longer fails "branch not found" in the sibling repo: fan-out skips the pre-existing-branch check (the fresh main-repo branch is created there via `worktree add -b`) [no-issue]
- Flow `--skip-steps 0` after a terminal Start adopts the terminal-made worktree (re-resolves the ref) so the review step runs seamlessly instead of failing "Needs input" [no-issue]
- `jira issue move` drops the unsupported `--no-input` flag (move takes only KEY STATE) and narrows retries from the valid-states list on failure [no-issue]
- Replaced deprecated `jira-cli` with the `jira` CLI: `issue view --raw`, `issue list -q --paginate --raw` (100/page), `issue comment add`, `issue move` with legacy config fallback [no-issue]
- Flow terminal steps mint the transcript scope dir pre-spawn and backfill the detached .jsonl on resume (adopt_skipped_start_key + newest-transcript fallback); cli_flow split into cli_flow/cli_flow_run/cli_flow_steps [no-issue]
- Flow terminal steps append `--terminal` to the spawned command (start/review/action) so the child really launches the harness in the new terminal instead of printing; sync/cleanup/release degrade to manual pause [no-issue]
- Flow run card: Start step Repository is mandatory — Run flow stays disabled until a repo is set; template Add/Edit form keeps it optional [no-issue]
- `review --new-fix-session` renamed to `--use-review-session` with inverted default: fix-comments starts a fresh session (linked via fixed_from_session_id) unless reuse is requested; old flag removed [no-issue]
- Flow templates: clone any template as an editable copy with lineage (`flow template clone`) [no-issue]
- Flow templates: compose several templates into one chain (`flow template compose --from a,b`) [no-issue]
- Flows: tweak steps at launch time in the wizard; runs remember the exact chain executed [no-issue]
- Flow terminal/manual steps forward step-config flags (--repo/--related-repo/depth/harness/session/env/prompt; review +sync/action/release too) so spawned `workagent start` no longer hits ambiguous-tracker errors [no-issue]
- Flows without a start step (cleanup_release) seed repo_snapshot at creation so release finds its repo; resume after a cleanup soft-delete sees the deleted link/flow rows [no-issue]
- Flow resume gains `--skip-steps 0[,N]` + UI `Skip step N`: marks the paused resume step done-without-running (already finished by hand in the spawned terminal) and continues from the next step [no-issue]
- Save-all runs: every worktree-attached attempt persists a session + runs row with full output (headless finish, action skips, review-all previews, cleanup, flow manual steps; 10k-line cap); unattached attempts write nothing (worktree FK restored); soft-deleted worktree rows hide their sessions/runs/flows from queries until restored or hard-deleted (CASCADE) [no-issue]
- Review no longer reuses a worktree whose recorded branch differs from the MR head (bare-ticket fuzzy hit across repos, e.g. IPG-1054 in ipg-commons vs projectx) [no-issue]
- Open MR preset gate fixed: `glab mr list` has no `--state` flag (it defaults to open) — the unknown-flag error was hidden by `2>/dev/null` so the gate never skipped; now checks `-F json` non-empty and fails closed when glab errors [no-issue]
- Actions + flow templates: edit forms gain an editable Label (auto-slug, rename via `--new-label` cascading to flow steps / flow history), compact multi-line pre/post textareas, details show shebang-detected (bash/python/powershell) highlighted scripts [no-issue]
- Scheduled backups: `workagent-backup.timer` runs `backup run-scheduled` every 6h (timestamped files, keeps 7); coupled to `service install/uninstall` with `--no-backup` opt-out [no-issue]
- Pre-exec exit-0 may print `{"append_prompt": "..."}` on stdout (last JSON line wins); appended between base prompt and --extra-prompt in action run + flows; Open MR preset reports resolved base branch via it [no-issue]
- `backup export/import`: JSON snapshot of custom actions + flow templates in config dir; import replaces tables (confirm-gated, --yes), validates every row [no-issue]
- Preset actions: `Start from preset` dropdown pre-fills the Actions form (first: Open MR with base-resolving pre-exec); pre/post exit 10 = skipped with SKIP: reason, flows continue past skipped action steps [no-issue]
- Web `action add/update` + `flow template add/update` no longer need `confirm: true` (plain row writes); only run/delete stay confirm-gated [no-issue]
- Flows: templates + runs chain Start → … → Cleanup → Release via wizard, dry-run/resume, CLI + web parity [no-issue]
- `start --related-repo` fans out child worktrees per repo (same branch), prompt lists child paths + conditional MR suffix, cleanup cascades, web multi-select + StatusTable grouping [no-issue]
- Dashboard Deleted table filters on `deleted_at` so deactivated rows no longer ghost into it; Deactivated excludes soft-deleted [no-issue]
- Maven pre-release default falls back to `ft` when `mvn verify` fails (`mvn clean; mvn verify || ft`) [no-issue]
- `release` no longer false-fails on queued auto-merges: local/none merges immediately (`--auto-merge=false`), ci/both waits for the host `merged` state (bounded by `--ci-timeout`) before SHA verification [no-issue]
- Preview harness commands wrap env.sh like every other launch path (launch/terminal-gated sourcing dropped) [no-issue]
- Session-resume terminal spawns reuse the originating run's `--env-file`, else the configured default [no-issue]
- Web resume/start-terminal endpoints pre-spawn 409 on a live harness lock, then claim the terminal lock with the spawned pid [no-issue]
- Candidates Review rows deep-link to Launch review prefill with the repo pre-selected; rows carry a repo-name badge [no-issue]
- Candidates drop normalized-URL/path linked rows and default→release MR plumbing; rows carry `repo_name` + `target_branch` [no-issue]
- Shared repo tabs hide zero-count repos; stale `?repo=` falls back to All [no-issue]
- Launch persists per-tab prefs (`launch.prefs.v1`: start/review/sync slices; URL params win, never persist) [no-issue]
- Launch page restores dropped `FieldHelp`/`StartForm` imports (build `tsc -b` failed while plain `tsc` passed) [no-issue]
- GitLab bot review threads resolve on native resolved OR `Status: RESOLVED` second line (MR 1766 shape); fix-comments prompt matches; ReleaseCard polls the diff every 30 s with background revalidation [no-issue]
- Interactive (`execvp`) harness launches and the pre-release gate now source `~/.config/workagent/env.sh` first like headless/terminal launches (direct-exec parsed overlay; `sourcing env:` logged) [no-issue]
- `release` verify fetches the branch first and retries (host-side MR merges left a stale local ref, falsely failing successful merges); merge-commit heads accepted via containment check; merged repos drop their cached diff so the ReleaseCard converges to 0 immediately [no-issue]
- `release` takes `--env-file <script>` (override for the pre-release gate env sourcing); all `repos.commands` executions route through the shared `run_repo_command` helper so future keys inherit sourcing automatically [no-issue]
- Repos gain a `pre-release` gate (auto-detected per project type, editable in Repos page) run before release MR-open; failure aborts [no-issue]
- Dashboard StatusTable row actions resume the latest non-running session of any type (start/review/sync/fix_comments) via a terminal+copy split button; previously only review/fix-comments sessions enabled the copy button so start-session worktrees showed a dead button [no-issue]
- New `workagent release REPO`: opens a default→release MR with fast-forward-only auto-merge (one host-side rebase retry on conflict; never squash/merge commit/force-push), gated on a real default-vs-release diff; repos persist `default_branch`/`release_branch` (`repo add/update`, Jibit auto-detects `master`), SWR diff cache (1h fresh / 1d stale), Dashboard "Ready to release" card with release-branch CI badge, per-repo Release button in the Repos page [no-issue]
- Dashboard StatusTable and Candidates Unlinked PR/MRs no longer block on expired caches: stale rows render instantly with the refresh overlay while one background thread revalidates (new `pr_candidates_cache` table, `swr.serve_stale_or_refresh` primitive, frontend `gcTime` matching the SWR window so idle tabs keep their rows); Recent issues filter persists in localStorage across tabs and restarts [no-issue]
- Review chains a fix via `--then-fix-comments`: headless runs the fix child automatically after review exit 0 in the same session (exit-code gate; comment triage stays inside the fix prompt), preview/terminal print the manual follow-up; Launch Review tab gains a Review|Fix segmented control with per-action flags, and pasted MR/PR URLs auto-select the repo by exact (host, path) remote match [no-issue]
- Launch cleanup: clone-depth inputs hidden (default 7 still passed), mode tabs + Refresh issues moved into the Launch card [no-issue]
- Recent issues tab badge now shows the filtered count (what the persisted filter displays), not the unfiltered total [no-issue]
- Recent issues scopes now split correctly: `Assigned to me` (assignee-me query) vs `Created by me` (reporter/author query), relabeled from the misleading `My Issues`/`My Created Issues`; rows carry their query origin (`assigned_to_me`/`created_by_me`) so no login comparison is needed; GitLab stays MR-only by design (Jira covers work tracking) [no-issue]
- Recent issues no longer blank when one tracker is disabled: the issue-source gate is any-usable per vendor (disabling `jira:PAN` keeps `jira:IPG` rows), and a fully-disabled vendor reports `skipped disabled issue source(s)` above the table instead of silently emptying it [no-issue]
- Run/session resume prefers the DB-recorded transcript path over the pinned path and the web mirror syncs the live run to it, closing the branch-less vs branch-scoped rescope gap [no-issue]
- Fix-comments resumes the review transcript in all modes: session lookup is by exact transcript path (`session_by_file_path`) instead of filename stem — omp-minted `.jsonl` names never matched their session id, so `--resume` silently started fresh; covers preview, headless launch, and terminal spawn plus the web run mirror [no-issue]
- Recent issues now fetch the assigned-or-created-by-me 90-day superset and requery per selection: `candidates --issues-days 1..365 --issues-scope mine|all`, `/api/issues?days=&mine=`, Launch `Last year` + `All` requery under variant server-cache keys (one remote round max) while common filters stay client-side instant [no-issue]
- Worktrees `Added` + Candidates rows show relative dates (`5 min ago`, `Yesterday`, `3 weeks ago`) with the exact date on hover [no-issue]
- Release flow overhaul: pinned-SHA gated flow (--checks/--diff), detached worktree gate, lock guard, strategy merge [no-issue]
- Candidates issues widen to the max client-filterable scope: jira `reporter=me` all statuses last year, gh authored-by-me last year any state (server-side 30-day cutoff dropped) [no-issue]
- Dashboard tables are stale-while-revalidate: cached PR/CI/issue rows render instantly and refresh in the background — cache windows are now max(fresh TTL * 10, 1 day) (PR 30d, no-PR/CI/issues 1d), tips-unchanged still gates reuse [no-issue]
- Recent issues window widened 7d → 30d (JQL `created >= -30d` + server-side cutoff; CLI/web copy updated) [no-issue]
- Fix-comments resumes the saved review transcript verbatim: an explicit `--session-file` naming the latest finished review session adopts the reuse (no more rescope to `fix_comments/<id>.jsonl`), and preview reruns adopt the existing session row instead of failing with `UNIQUE constraint failed: sessions.id` [no-issue]
- First run keeps its session link: preview pins the web `--session-file` as session id + `file_path` (same id on headless reruns, no PK-collision warn), resume adopts the omp-minted `.jsonl` and persists it, mirror skips self-recorded preview runs [no-issue]
- Review rescopes the web-minted `--session-file` under `sessions/omp/<branch-slug>/` once the MR head branch is known (same session id) — transcripts land branch-scoped like Start [no-issue]
- `cleanup` verifies host MR/PR state is merged after `glab mr merge` exit-0 before deleting the remote branch — a queued auto-merge (IPG-1017: still `opened`, `detailed_merge_status commits_status`) now fails loud with the branch kept instead of orphaning the work [no-issue]
- Interactive launches exec through a `watch-and-exec` shim that records the harness-minted .jsonl in the DB seconds after start, then execs the harness (same UX, native signal semantics) [no-issue]
- Generated session paths are branch-scoped (`sessions/<harness>/<branch-slug>/`, e.g. `feature-new-feature`); headless launches watch the scope dir and record the harness-minted .jsonl ASAP instead of waiting for exit [no-issue]
- `start <issue> --repo <same-path>` reuses a bare legacy row instead of crashing on UNIQUE(repo_key, branch) after git-wt --resume [no-issue]
- Terminal/headless launches source `<config_dir>/env.sh` first (`--env-file` overrides; auto-created with VISUAL/EDITOR/NO_PROXY/PI_EDIT_VARIANT defaults) [no-issue]
- Fresh `start`/`review`/`sync` use `--session-dir` (omp v18 rejects `--resume` on empty/missing transcripts); only real ones resume [no-issue]
- Fetch gating: `repo add`/`tracker add` take `--fetch/--no-fetch`; `fetch_enabled` (schema v8, GitHub/gh off by default, others on) skips slow host-CLI scans in Candidates PR/issues tabs [no-issue]
- Candidates split into per-tab endpoints (`/api/candidates/prs|issues|worktrees`) and moved onto the Dashboard under the deactivated table; each tab loads independently with its own skeleton so the slow PR fetch never blocks issues/worktrees [no-issue]
- Deactivated worktrees survive link writes: `record_link`/`_clear_reviewed`/`cleanup` rewrote an active-only snapshot, purging inactive rows (looked like restart loss). All three now merge with inactive rows; regression tests cover it [no-issue]
- Web: Reviews cell is a pill badge `<reviews> · <resolved> of <total>` with comments icon (resolved count green), tooltip `<n> completed review passes, <r> of <t> threads resolved` [no-issue]
- Launch Preview/Headless/Terminal run modes (`--terminal` opens the agent in the OS terminal, stoppable from the Dashboard) [no-issue]
- Launch runs persist a preview session (full prompt + runs row) in state.db even without "Run headless"; PR-shaped refs auto-switch Start→Review.
- install.sh restarts the running user service after reinstall so the daemon picks up new routes (stale daemons 405).
- Run page terminal/copy pairs are single split buttons (`Resume in terminal | Copy`, `Start in terminal | Copy`) sharing state with exact-command tooltips.
- Launch Start/Review/Sync forms take an extra prompt box (`--extra-prompt`) appended to the agent prompt.
- Web: Run page has a "Start in terminal" button running the same command as "Copy harness command" (disabled together; `POST /api/runs/{id}/start-terminal`).
- Start `--no-tty` prompt now tells the agent: when done, commit, push to this branch, and create an MR/PR to the default branch.
- Serve daemon now inherits the install-time PATH in its systemd unit, so `omp` and other user-bin tools resolve (`omp not found on PATH` fixed).
- Jira link keys now carry the repo: `start`/`register` record `jira:IPG-1011@saman-ipg` (slugged checkout name after `@`), so one issue fans out to one worktree per repo instead of reusing a single row. Bare `jira:KEY` refs dual-resolve to their suffixed kin (legacy rows keep working); two live variants for one issue require `--repo` on `start`. Scripts/agents: `key.rsplit("@", 1)` → `(jira:KEY, repo)`; see `refs.split_issue_key()`.
- Issue #36: CHANGELOG contradiction resolution no longer files branch entries under a released `## vX` heading (broke auto-versioning — entry rode the release). Root causes: (1) the union splice stopped the Unreleased block only at non-`- ` lines, so with an empty-Unreleased `theirs` template (release added `## v3.2.191` + `### date` + entries) the branch bullets glued onto the `## vX` heading with no blank line; (2) git itself can clean-merge the entry under the new versioned heading with no conflict, and wrapped (indented-continuation) entries broke the parse → harness fallback. Fixes: shared `_splice_unreleased` writer (block ends at blank/heading/EOF, continuation-aware, blank line kept before next section); `repair_misplaced_unreleased` + `verify_changelog_placement` post-merge guard (moves branch-owned Unreleased bullets out of theirs-new versioned sections, amends; never steals a line theirs deliberately released — that's the prune case); guard runs after clean `local_merge`/`pull_branch` merges (reports `changelog_repaired`) and inside `auto_resolve_changelog`; sync conflict-harness prompt now carries the explicit Unreleased invariant.
- Sync `local-merge` no longer drops a pull-created merge commit: when `pull origin/<branch>` merges (new commit) but the base merge is a no-op, sync keeps `result=merged` and pushes — previously the up-to-date overwrite skipped the push gate and the remote never moved. The dirty-worktree abort now names an in-progress merge (`MERGE_HEAD` present) with the resolve→commit→push step (the IPG-1001 case: harness launch failed, merge left staged, rerun only listed files).
- `workagent service install|uninstall|start|stop|restart|status|logs`: user-scoped systemd unit for `serve` (auto-start on login via `WantedBy=default.target` + `loginctl enable-linger`; `Restart=on-failure`/`RestartSec=5` with `StartLimitBurst=3` for up to 3 retries). Unit at `~/.config/systemd/user/workagent.service` (`serve --host 127.0.0.1 --port 3344`, `$PORT` wins). Lifecycle is CLI-only (skipped in web run passthrough); `GET /api/service` is a read-only `{"installed", "active", "state"}` readout (always 200); `./uninstall.sh` runs `service uninstall --yes` first; uninstall leaves linger enabled.
- CI links: GitLab job-URL resolution walks back to earlier MR pipelines when the newest pipeline has no jobs, and falls back to the newest pipeline page (never a bare empty `ci_url`); GitHub prefers the worst check's details URL but accepts any check URL when that one is missing.
- Web: `data-component` tags now ship in the installed `web/dist` by default (serve + build, 90+ component names for devtools inspection). Opt out with `./install.sh --no-component-tags` (aliases `--production`, `--clean`) or `WORKAGENT_NO_COMPONENT_TAGS=1 npm run build`.
- Web: CI badge is always a link again — the latest CI job page (`ci_url`, e.g. `.../-/jobs/194493`) when the backend knows it, else the PR/MR checks page derived from the PR URL (`.../pull/N/checks`, GitLab `.../-/pipelines`). Stale caches with status-but-no-URL (pre-refresh rows) now fall back to the checks page instead of rendering a dead badge.
- Web dev-only: `data-component` attribute on component root elements (Vue-style `data-vue-component` equivalent) via a `vite serve`-only transform — inspect any element in devtools to see its React component name. Zero trace in `vite build` output.
- Issue #35: StatusTable rows hide Runs/Sessions actions (still in the details dialog) and gain a copy-resume-command button (latest non-running review/fix-comments session, title `Copy Resume Command: <cmd>`, disabled when none). WorktreeDetails shows RowActions as an `Actions` row, and the footer uses short labels — `Open` (worktree folder), `Path` (copy), `Runs`, `Sessions`, `Close`.
- Issue #34: CI badge now links to the latest CI pipeline *job* (e.g. `.../-/jobs/194493`), not the pipelines page — backend `fetch_ci()` returns `(status, job_url)` (GitLab: latest job of the latest pipeline via `pipelines/<id>/jobs`; GitHub: worst check's details URL), cached per branch as `ci_url` (10-min/tip TTL, preserved across `cache_pr_status` merges) and surfaced in `status --json`, `/api/status`, and the web `WorktreeEntry.ci_url` field. Table overlay trimmed (Details + Copy-path icons removed — row click still toggles details; copy lives in the dialog header); "Open runs" + "Worktree sessions" moved into the details dialog footer.
- Issue #34: worktree details dialog header no longer overflows on long branch names (title truncates with ellipsis, full name in tooltip, action buttons pinned via `shrink-0`). CI badge in the worktree table, mobile cards, and details dialog is now a link to the CI page (`…/pull/N/checks` on GitHub, `…/-/pipelines` on GitLab, via `checksUrl()`); tooltip shows CI status plus the link, "No CI status" when none; badge clicks don't toggle the details row.
- Issue #34: `Worktree paths` switch (Dashboard + Links) now persists across sessions via localStorage (`workagent.showWorktree`), shared by both pages.
- Issue #34: Path column (Dashboard + Links, via `Worktree paths` switch) now displays worktree paths with the default `$HOME/dev/worktrees/` prefix stripped; the CopyCell overlay copies the full path (new optional `copyText` prop; tooltip/aria-label also use the full path; custom `scan_root` paths outside the root display unchanged).
- Issue #34 round 3: worktree table — `Open Worktree folder` overlay moved into the details dialog (overlay keeps Details/Sync/Review/Fix/Cleanup/Reactivate/Runs/Sessions + new `Copy Worktree Path` icon); row click toggles details (anchors/buttons/checkbox excluded, click again closes); `Worktree paths` switch swaps the Branch column for the Path column in place (no extra column); Harness column dropped — live harness shows as a blinking green dot at the right of the Worktree cell with name+pid tooltip. Sidebar collapses to icons via a toggle button, persisted in localStorage across pages.
- Candidates CLI tests: fixtures used a hardcoded `2026-09-20` `created` stamp that aged out of the 7-day recency filter (time-bomb — failed once wall-clock passed 2026-09-27). New `recent_created()` helper in `tests/cli_helpers.py` emits N-days-ago stamps so the window never expires.
- Sync aborts with a `workagent cleanup <key>` hint when the PR/MR is merged/closed and `git ls-remote` shows the branch gone on the remote — no more cryptic fetch/cherry failures on deleted branches. No new flags: the web `sync` run surfaces the same error text.
- `review --fix-comments` (continue mode) reuses the latest finished review transcript: the server used to mint a fresh `--session-file` for preview runs, and since explicit `--session-file` wins in the CLI the fresh empty file shadowed the real review session — omp resumed a new session instead of `2026-09-27T11-11-07-844Z-1472` (the IPG-984 case). `--new-fix-session` still mints a fresh path (linked back via `fixed_from_session_id`).
- Sync pulls `origin/<branch>` (fast-forward or merge) before merging `origin/<default>` — a stale local tip no longer conflicts spuriously or fails the final push with "fetch first". A pull conflict routes to the same harness/prompt resolution as a base-merge conflict. Review pulls the reused worktree's branch the same way before launching the harness (pull conflict aborts, exit 1); preview (no `--launch`)/`--dry-run` touch nothing.
- Candidates: PR/MR rows whose URL or source branch already has a linked
  worktree are filtered out, and recent-issue rows whose key/URL is already
  linked are filtered out — every tab dedups against the worktrees table.
  Issue rows carry `repo_hint` (the Launch default repo for that ref),
  shown in the Link page and CLI table. Candidate PR and issue titles link
  out to their URLs in new tabs.
- Launch: typing/selecting a linked worktree (key, branch, or path) in the
  Review field auto-fills its repo via `GET /api/default-repo` (backend
  resolves the worktree first). Sync takes no `--repo` — the linked
  worktree already pins it.
- Sessions: `serve` run completions for session-linked runs (those with a
  session file) are mirrored into the `runs` table against the child-owned
  session row, so `GET /api/sessions/{id}` keeps per-session run history
  across server restarts. Other runs stay ephemeral in the in-memory
  registry (live logs/SSE only).
- Dashboard review counts on GitLab: only resolvable review threads count
  toward unresolved/resolved — system/activity discussions ("added N
  commits", "marked as draft", individual notes) are excluded, matching
  GitLab's own UI counter.
- cleanup: GitHub merges pass an explicit `--squash` strategy (`gh pr merge`
  requires one non-interactively); `--no-squash` maps to `gh --merge`.
- start/review/sync: a new PR/MR (not already registered) creates a git
  worktree on the fetched source branch and records it under the branch
  name (pr_url kept on the row). `start` accepts PR/MR refs directly;
  `sync` creates the worktree first, then syncs it. `_ensure_local_branch`
  fetches from origin before materializing a remote-only branch so a
  freshly-pushed source branch is found even with a stale local mirror.
- Cleanup remote-branch rules: the remote branch is deleted only when the
  branch's PR/MR merged with it as source (latest open PR/MR wins,
  else latest overall; head_ref verified). 404/conflicted PRs stay open —
  nothing is torn down and the user is told to resolve the conflict first.
  `--force` merges first; when merge is impossible the PR is left open and
  the remote branch kept while everything else is cleaned up (notified).
- Remove-worktree modal: new live Cleanup-vs---force comparison table (mergeable / conflicted / merged / 404 rows) that follows the --force checkbox; all modal shells widened to 2xl with scroll caps to stop text overflow.
- Issue #32: Reviews detection now counts plain (non-inline)
  `# Code Review` bot comments as resolved only when their second non-empty
  line (below the header) matches `Status:\\s+RESOLVED` (case-insensitive) — on both GitHub and
  GitLab (native flags are ignored for bot comments; non-bot threads keep
  them). New `review --fix-comments` (per-worktree and `--all`,
  exclusive with `--fix`/`--post-comments`) launches a fix agent that
  validates each open comment against code + PR/MR description, applies,
  resolves/closes (appending the marker line), then commits and
  pushes. Dashboard gains a per-row Fix action (wrench icon) and a
  "Fix all PR comments" top-bar button, both routed via Launch review
  mode (`fixComments=1` prefill) + `--fix-comments` checkbox.
- Issue #28: Dashboard worktree table gains a Reviews R|U|R column (done
  `# Code Review` comments | unresolved threads | resolved threads, cached
  10 min by branch tip like CI) in the table, mobile cards, worktree
  detail, and `status --json/--csv`; `review --all` skips worktrees without
  a PR/MR, with a live harness, or with unresolved PR comments — new
  `--force-all` re-includes already-reviewed and unresolved worktrees.
- Cleanup merged: the glab branch query now passes `--all` so merged/closed
  MRs are found (previously only open MRs listed, so a merged MR like #1720
  reported `skipped:no-pr`); the merged/closed state compare is
  case-insensitive (`merged` from the normalizer now matches `MERGED`).
- Issue #29: `start`/`review` with no `--repo` when the ref's tracker is
  linked to multiple repos now errors (exit 2 CLI, 400 `repo_ambiguous`
  via `/api/runs` — never a Run-logs surprise); the Launch form blocks
  submit and disables Launch until a repo is picked when no default
  resolves. Single-repo and linked-worktree defaults are unchanged.
  per distinct repo before recomputing, so Behind/Ahead and PR lookups see
- Web `repo remove`: pre-run 400 `{code: "worktrees_exist"}` when the repo
  still has linked worktrees; `force: true` appends `--force` and cascades
  them. Repos page remove dialog gains a `--force` checkbox.
- Status Behind/Ahead now uses the MR/PR target branch as the base: a
  cached base that disagrees with the PR's `target_branch` is treated as
  stale and recomputed, and fresh queries prefer the target branch over
  repo default-branch detection (fixes `0|0` for GitLab MRs targeting
  e.g. `develop`). Status rows served from a healed cache stay stable.
- Fix `repo remove` AttributeError: missing `store_sqlite.remove_repo_row`
  (lost in the SQLite cutover) restored; `register_repo_row_unlinked` no
  longer deletes the repo row via a spliced-in stray body.
- `repo remove` refuses while linked worktrees exist (exit 2, names the
  count); `--force` cascades them. Web passes `--force` on forced runs.
- Rename project to workagent (Fix #25): package `src/harness` →
  `src/workagent`, binary `harness` → `workagent`, config
  `~/.config/harness` → `~/.config/workagent` (one-shot auto-migration of
  the legacy dir on first run), receipt `~/.local/share/workagent/`,
  `_HARNESS_COMPLETE` → `_WORKAGENT_COMPLETE`, `HARNESS_CONFIG_DIR` →
  `WORKAGENT_CONFIG_DIR`. Completions install strips pre-rename marker
  blocks. No `harness` shim (hard cutover).
- Fix web arg inventory drift found during the rename: `review
  --post-comments`, `sync --force/-y`, `register -y` added; `sync
  --harness` corrected from value flag to bool. New parity test
  `test_specs_mirror_cli_flags` introspects the real Typer app and fails
  on future drift.
- Drop the Actions column from the Dashboard/Links worktree tables:
  action buttons now render as a right-anchored overlay on the last
  column (hover/focus reveal on fine pointers, always visible on touch).
- Fix PR/MR links pointing at the dev-server origin (e.g.
  `http://127.0.0.1:3344/MR%20#1695%20(open)`): the backend `pr` cell is a
  display label, not a URL — the table, mobile cards, and worktree detail
  now link `pr_detail.url` via a shared `prUrl()` helper.
- Animate worktree row detail open/close (~160ms grid-rows + fade/slide;
  `motion-reduce` skips it).
- Make `trackers.remote_url` mandatory with a real value: every required
  column across all state.db tables is now `NOT NULL` with no DEFAULT
  (legacy `DEFAULT ''` tables are rebuilt in place; legacy blank values
  are backfilled with derived URLs / timestamps), and
  `tracker add --remote-url` is required — no key-derived fallback.
- Make `trackers.vendor` a closed enum: `jira` | `github` (`--vendor`
  outside the enum is a usage error; legacy `gitlab`/`unknown`/blank
  vendors migrate to an enum member — gitlab maps to the
  github-compatible vendor). The web Add-Tracker Vendor field is now a
  searchable dropdown with those two options.
- Promote the trackers table (schema v2): `trackers` gains mandatory
  `vendor` + `remote_url` (NOT NULL, derived from the key when blank —
  jira:PREFIX → jira site/browse URL, github:O/R → github.com URL,
  gitlab:host/g/r → host URL), `repos.tracker_key` is dropped (mapping
  lives only in `tracker_repos.tracker_key → trackers.key_ref`), and
  legacy DBs migrate in place on `init_db`. New CLI `tracker
  add/list/remove` (+ web Trackers page `GET /api/trackers`, nav, run
  types) with full CRUD parity; `repo list` shows joined `trackers`,
  `link list` shows vendor/remote_url.
- Ignore the CWD as default repo (Fix #26): trackers + repos now live in
  `state.db` (`trackers`/`repos`/`tracker_repos`, migrated from
  `config.json` with `tracker_key` backfilled from the origin remote);
  `start`/`review` reuse the linked-worktree repo, else the single linked
  repo, else prompt (no CWD default; headless aborts with `--repo` usage);
  Launch prefills the repo default via `GET /api/default-repo?ref=`.
- `cleanup` squash-merges into default/protected branches unless the source is long-lived (`dev/develop/main/master` keep history via merge commit); explicit `--no-squash` on other sources fails (exit 2); glab path now passes `--squash` explicitly [no-issue]
- Web cleanup follows the CLI squash rule (non-long-lived sources squash-merge; `dev/develop/main/master` merge with a merge commit) — the Cleanup dialog shows the effective strategy for the row's branch; the UI never sends `--no-squash` [no-issue]
- Dashboard never blocks on refetch: every table/tab keeps stale rows with an inline Updating indicator (skeletons only on first load; stale+error shows an inline retry) — StatusTable, Candidates tabs, Links, Runs, Sessions, Repos, Trackers, Doctor [no-issue]
- Candidates Recent issues tab gains a client-side filter form: My Issues / All Issues / My Created Issues toggles (independent, All wins; My Created on by default), Created-after date (default 30d ago), title/description search, status dropdown (Open/In Progress/Closed); issue rows now carry reporter/author + description [no-issue]
- Recent-issues filter fixed (My Created Issues shows jira + github rows again), Created-after is now a Last 7/30/90 days / Last year dropdown (default 30), Status defaults to Not Done (open or in progress); reload indicators overlay the content instead of shifting layout [no-issue]
- Issue trackers gain enable/disable (`tracker update KEY --enable/--disable`, per-row toggle in the Trackers page) plus an editable disabled-domains list (config + Trackers page card) that skips matching tracker hosts during fetching [no-issue]
- `cleanup` MR merge passes `--auto-merge=false` to glab so a running pipeline can't silently queue the merge and strand the follow-up branch delete [no-issue]
- `release` prints the default→release commit subjects to stderr before the pre-release gate runs (local `git log`, no extra fetch) [no-issue]
- Headless Start/Review/Fix-Comments/Sync prints the session's last assistant message (stdout, `summary` field with `--json`) and posts it to the worktree's linked issue (jira/gh/glab, best-effort stderr warning) [no-issue]
- Custom actions: `action add/list/show/run/delete` (label auto-normalized, Zap default icon, prompt/scripts + run_mode default) with per-worktree headless fan-out, pre/post shell gates, child-worktree paths in the prompt; Actions page + Dashboard Actions dropdown (selection-gated) [no-issue]
- Dashboard empty state keeps deactivated/deleted tables, candidates and release visible below it [no-issue]
- Deleted worktrees gain a cleanup (trash) overlay opening a deleted-mode card: restore or hard-delete purge; `link remove` resolves soft-deleted rows [no-issue]
- `release fix-default REPO` rebases default onto release + fixes its CI via harness (noop exit 0 when in sync) [no-issue]
- ReleaseCard fix-default modal: action/run-mode/extra-prompt → createRun release fix-default [no-issue]
- Detached runs: web/terminal runs survive serve restarts (supervisor + log file + rehydrate; KillMode=process) [no-issue]
- Issue lifecycle statuses: start/review/release transition tracker issues (`in progress`→`code review`→`ready to release`→`released`; Jira discover-then-transition, gh/glab `status:*` labels; `--no-status` opts out; `cleanup --released` + Dashboard Close-released closes branch-contained issues as `done`) [no-issue]
- Flow wizard: custom-action dropdown lists saved actions; fix-comments same-session checkbox toggles [no-issue]
- Status queries use a short timeout so Dashboard rows never stall on slow host CLIs [no-issue]
- Shell commands inherit proxy/NO_PROXY from env.sh so gh/glab work behind the egress proxy [no-issue]
- Close-released also closes deactivated/release-branch-less rows whose Jira issue is already Released [no-issue]
- Start prompt: push and open a PR/MR only for production-affecting changes [no-issue]
- Session transcripts scope to `sessions/omp/<branch>/<action>/` in preview/headless/interactive for start/review/fix-comments/sync.
- Release flow per-repo flock lock; `/api/release/status` exposes `releasing`, ReleaseCard/Repos dot + disabled button. [no-issue]
- Fix #22: `start` passes full GitHub issue URLs to `git-wt --link`
  (shorthand `OWNER/REPO#N` built `github:OWNER/REPO#N`, which git-wt
  rejects); `register --issue` records the full URL likewise. `review`
  rejects ambiguous shorthand refs with a PR/MR-URL hint instead of
  recording a non-URL `pr_url`.
- Fix #23: `start --yes` (incl. web Launch runs) no longer adopts an
  unlinked cwd repo when linked repos exist — the serve cwd is unrelated
  to the issue, so the established link wins instead of silently filing
  e.g. a personal-checkout path under `jira:IPG`.
- Fix #24: Launch Start/Review default to `--no-runtime` (print the
  runtime command for manual execution); `--no-runtime` previews are
  `cd <worktree> && …` copy-paste runnable with a `--resume` session path
  (server injects `--session-file` even for `--no-runtime`, creating
  nothing) and the Run page gains a Copy-runtime-command button; finished
  start runs resolve their worktree from links for resume/copy.
- Fix #17: dashboard PR/MR label links to the absolute URL; row actions
  hidden until hover (touch/keyboard unaffected) with a history button
  deep-linking the Sessions page (`?worktree=` filter); remote-call/TTL
  cost panel under the dashboard table.
- Fix #18: Sessions page gains a Title column (humanized branch, 50 chars),
  a searchable worktree filter dropdown (+ text filter), and a Kind column
  (Start (task)/Review/Sync from the initiator command).
- Fix #20: Dashboard/Links/Runs/Sessions gain per-repo tabs (`?repo=`,
  repo name = tab title) grouped by registered repo path; sessions resolve
  worktree refs via links, non-matching items under `(other)`.
- Fix #17 (follow-up): PR-status cache TTL extended 3h → 3d; no-PR
  negative cache stays 30min. `_merge_pr` tolerates already-merged/closed
  (cached OPEN state can lag up to 3d); Sessions `?q=` also matches Title.
- Fix cleanup on merged MRs: `glab mr close` fails with "already been
  merged" (not "already closed"), which aborted cleanup before tearing
  down the worktree — now treated like an already-closed MR. Cleanup also
  skips the remote close entirely when cached PR state is already
  merged/closed, and `gh issue close` tolerates already-closed/missing
  issues instead of aborting.
- Fix #16: `parse_ref` accepts the `jira:KEY` form `issue_key()` emits, so
  web Start runs launched from issue dropdown keys (`jira:IPG-984`) parse.
- Fix #15: stale `--no-harness` (renamed to `--no-runtime` in #14) is
  rejected by `/api/runs` validation with a hint naming `--no-runtime`;
  current `--no-runtime`/`-N` already validated (reporter's serve predated
  the rename — reinstall/rebuild after pulling).
- Fix #19: `repo add` no longer requires `--tracker` when the origin remote
  reveals it — GitHub remotes map to `github:OWNER/REPO`, GitLab remotes to
  `gitlab:<host>/<group>/<repo>`; unknowable remotes still exit 2 with no
  half-registered repo left behind.
- Runtime session resume: every real `start`/`review` launch carries a
  transcript path (`--session-file`, routed to omp as `--resume`; the web
  server injects one per run). Runs expose `session_file`/`worktree` and
  resume buttons (terminal + copy `cd <worktree> && omp --resume <file>`)
  appear on Sessions rows/detail always and on run rows/Run log page only
  when the run executed a runtime session. New `POST
  /api/runs/{id}/resume` and `POST /api/sessions/{id}/resume` spawn the OS
  default terminal detached (`$TERMINAL` → `xdg-terminal-exec` →
  gnome-terminal/konsole/xfce4-terminal/xterm). `--session-file` is
  rejected with `--all` (one transcript per worktree — omit it and each
  launch gets its own file). Rename `--no-harness`
  (`-N`) → `--no-runtime` everywhere (flag, `runtime_command` result key,
  messages, docs).
- `review` reuses a tracked worktree's row instead of inserting a
  `pr:<url>` alias that collides on the `worktrees.branch` UNIQUE key
  (crashed re-reviewing tracked worktrees); the row matcher keys on
  branch identity + normalized path (`worktrees.recorded_key`). The
  regression test now runs on a real `state.db`.
- Issue cache + mandatory repo tracker + candidate actions: `issue_cache`
  table (per-source rows, 1h TTL) behind `trackers.list_my_issues(force)`;
  `candidates --reset-cache` clears and re-fetches; `GET /api/issues` and
  `GET /api/candidates` accept `?force=true`. `repo add` requires
  `--tracker` (exit 2) and `repo list`/`GET /api/repos` show a resolved
  `tracker` column. LinkSet tracker dropdown with URL auto-ref. Candidate
  rows gain Start/Review/Register actions via the run pipeline; `register`
  runs are keyed per path (`register:<path>`).
- SQLite sessions + cutover: `workagent migrate` one-shots
  `links.json`/`pr_cache.json`/`harnesses.json` into `state.db`
  (counts verified, files deleted, `config.json` kept; idempotent re-run
  is a no-op) and all link/PR-cache reads+writes delegate to SQLite
  afterwards. Every real harness launch records a session row (timestamp
  id `…Z-<4-digit>`, runtime, initiator command, prompt, `.jsonl` path;
  `finished`/`failed` on completion) with `GET /api/sessions` +
  `GET /api/sessions/{id}` and a web Sessions page. `cleanup`
  squash-merges open PR/MRs first (`--no-squash` opts out; remote branch
  harness-name conditionals for launch argv.
- `candidates` now also lists unregistered on-disk worktrees under the
  scan root (default `~/dev/worktrees`, overridable via the `scan_root`
  config key): both `<repo>/<branch>` and `<repo>/<issue-type>/<branch>`
  shapes, validated via `git worktree list`, linked paths excluded. Third
  Rich table, `worktrees` key in `--json` and `GET /api/candidates`, and a
  "Worktrees" tab in the web Candidates card (copy-path per row,
  read-only — no auto-register).
- Picker raw-mode fix: option/label lines now end `\r\n` (plus `\r`
  before erase cycles), so arrow-key prompts render without the staircase
  effect on real ptys; `j`/`k` also move the selection.
- Recorded-PR fallback: when the cache and the live query yield no PR but
  the link records a `pr_url`, the recorded URL fills the PR cell (state
  unknown). Negative (no-PR) cache entries expire after 30 min instead of
  3 h; GitLab MRs render `MR #N`.
- CI status: `status`/`link list` tables, the `status <ref>` detail panel
  (`--json` included), and the web table/detail gain a `ci` column —
  `success`/`failure`/`running`/`not_started` via `gh`/`glab`
  (`refs.fetch_ci_status`; soft-fails to null with a stderr warning),
  cached 10 min per branch tip (`store.cache_ci_status` in
  `pr_cache.json`); Rich tables render ✓/✗/●, `-` otherwise.
- New `workagent open <ref>`: open the linked worktree in the OS file
  manager (`xdg-open`/`open`/`explorer`, detached); prints the path on
  stdout, refuses missing/invalid worktrees. Also runnable from the web
  UI (Status table row action) via `POST /api/runs`.
- `cleanup --merged --yes`: clean every linked worktree whose PR/MR is
  merged/closed (anything else, live-harness, and invalid entries become
  `skipped:<reason>` rows — never torn down; `--dry-run` previews;
  `--json` prints `{"results": [...]}`). The web UI offers it as a
  "Cleanup merged" bulk button next to "Review all" (`review --all`) and
  "Sync all".
- **BREAKING**: `GET /api/links` renames the `sessions` key to
  `worktrees`, and `workagent link list --json` renames its `sessions` key
  to `worktrees` — same shape, new key. Stored link state is unchanged.
- Web UX wave: `?q=` search over the status table (URL-synced), first-seen
  `added_at` column (stamped by `store.record_link`, never bumped; default
  sort newest-first), CI badge, per-row `open` action, bulk
  Review-all/Sync-all/Cleanup-merged buttons with confirm dialogs,
  dropdown selects for repo/launch pickers, a Candidates card backed by
  `GET /api/candidates`, and an invalid-worktree banner + row highlight
  (`wt_valid: false` from `/api/status` — missing path or not a live git
  worktree; remove via the Delete action).
- `candidates`: lists unlinked open PR/MRs across registered repos
  ("Unlinked PR/MRs" table; linked URLs excluded) and my recent issues
  ("Recent issues (reported by me, last 7 days)" — jira To Do/In
  Progress reported by me in the last two months + GitHub issues
  `--json` prints `{"prs": […], "issues": […]}`;
  `--csv` renders the PR/MR table as CSV with raw (unescaped) titles;
  CSV/JSON carry raw user content either way, Rich tables escape it.
  CLI failures become stderr warnings, never a non-zero exit. My-issues
  JQL is `status in ("To Do", "In Progress") AND created >= -60d`
  (Jira has no month unit; "To-Do" with a hyphen does not exist). glab
  installs lacking `--state` on `mr list` fall back to its stateless
  open-MR listing. Read-only web endpoints `GET /api/issues` (my issues
  + `warning`) and `GET /api/candidates` (same data server-side).
  `store.record_link` stamps `added_at` on first link (never bumped by
  updates).
- One live AI harness per worktree: `start`/`review` (and `sync`'s
  conflict-harness runs) record the running harness in a locked
  `harnesses.json` (pid-liveness sweep; dead entries self-heal on the
  next read) and refuse a second launch on the same worktree with
  exit 1 — `worktree <path> already has a live harness (<name>, pid
  <pid>) — wait for it to finish or kill it`. `--no-harness` is never
  guarded and never records.
- `status`/`link list` tables, the `status <ref>` detail panel
  (`--json` included), and the web table/detail gain a `harness`
  column: `<name> <pid>` while a harness is live on the worktree,
  `—`/empty otherwise (present in `--csv`, `--json`, and `/api/status`).
- `review --all`: reviews the PR/MR of every not-reviewed worktree in
  parallel `python -m harness review` children (`--sequential` spawns
  and waits one at a time; `--fix` appends an auto-fix prompt segment;
  `--post-comments` appends an auto-comment segment). Skips
  reviewed-at-tip, no-PR, missing-worktree, and live-harness entries
  with a stderr note; prints a key/PR/exit-code summary and exits 0
  with "nothing to review" when nothing is reviewable. Bare `review`
  without a ref is now a usage error (exit 2) suggesting `--all`.
- Reviewed flag: a successfully launched review records `reviewed`/
  `reviewed_at` (the worktree's branch tip) on the PR link; `review
  --all` skips it until the tip moves — a new commit resets the flag
  automatically so the worktree becomes reviewable again.
- Session→Worktree terminology: prompts, errors, and table titles now say
  "worktree" ("Linked worktrees", "multiple worktrees match"); `cleanup`,
  `cd`, `link remove`, `status`, `sync`, and the web `/api/status` +
  `/api/path` endpoints resolve refs via the shared
  `worktrees.resolve_worktree`/`pick_worktree`. JSON keys and stored
  link state are unchanged.
- Web UI: `harness serve` — local FastAPI server + React/Vite/TypeScript
  frontend (`web/`, built to `web/dist`) with CLI feature parity: session
  dashboard (branch, commits behind|ahead, PR), launch `start`/`review`,
  repos, tracker↔repo links, sync, cleanup, register, run logs over SSE
  with cancel, doctor. Read endpoints reuse the in-process CLI helpers;
  mutating commands run as `python -m harness` children with per-target
  concurrency (409), confirm/force gating, and ≤10k-line buffers. New
  optional dependency group: `web` (fastapi, uvicorn). The server is
  unauthenticated: loopback-only bind by default, Host/Origin allow-list;
  existing command help output is unchanged.
- `harness serve` default static dir now falls back to the install
  receipt's `source_dir` when running from a site-packages install, so a
  built `web/dist` in the source repo is found without `--static-dir`.
- `install.sh` installs the `web` extra (fastapi, uvicorn) and builds the
  web UI (`npm ci && npm run build`) automatically; graceful warnings when
  npm is missing or the build fails.
- Jira support: `KEY-123` / `<host>/browse/KEY-123` refs via `jira-cli`.
- Resilient `start`: existing branch/worktree resumes instead of failing;
  upstream verified to point at the feature branch, never the base.
- `start` from inside a linked worktree on a non-protected branch continues
  on that branch — no new issue-named branch is created (same rule when
  `--base` names a non-protected branch).
- AI-harness prompts now pin the push target: exact worktree and
  `push to origin/<branch>` — never create or push a different branch.
- Running `start`/`review` from a linked worktree resolves the repo to the
  main checkout (links and repo registry point at the main repo, not the
  worktree).
- `start`/`review` accept extra harness args after `--`; `doctor` checks `jira-cli`.
- Fix `start` in TTY mode: the harness now runs inside the new worktree
  (cwd changed before `execvp`) instead of staying in the launch directory.
- `-N` shorthand for `--no-harness` on `start` and `review`.
- `--base` completes local and remote-only git branches of the current
  directory (offline: reads the origin mirror, never the network; filtered
  by prefix; empty outside a repo).
- `--base <remote-only branch>` works: `start`/`review` materialize a local
  branch tracking `origin/<branch>` (fetch-free) before git-wt sees it;
  a branch missing locally and on the mirror fails with a `git fetch` hint.
- `start --no-harness`: skip launching the harness — print the exact harness
  command and replace the process with an interactive shell inside the
  worktree (non-TTY: print and exit). Same for `review --no-harness`.
- `start --base <branch>` naming a non-default branch (not `main`/`master`/
  `develop`/repo default) runs on that existing branch: worktree created for
  it via git-wt (naming unchanged), upstream `origin/<branch>`, no new branch.
  Default-base `--base` still creates a new feature branch as before.
- Tracker↔repo guard: `start`/`review` persist the tracker→repo mapping
  (`jira:PREFIX`, `github:OWNER/REPO`, `gitlab:host/group/repo`) on first use
  and require confirmation (`--yes` non-interactive) before using a different
  repo; manage via `harness link list|set|remove`.
- `cleanup` accepts fuzzy refs (session key, issue number, branch/worktree
  substring; interactive pick on ambiguity) and treats an already-closed
  PR/MR as success, continuing with local cleanup.
- Repo-picker flow for `start`/`review` (no `--repo`): cwd linked → use it;
  cwd unlinked → y/N (No falls through); outside any repo → single linked
  repo wins, multiple → interactive pick, none → type a repo (or abort
  non-interactively). Selected repo is linked to the tracker project.
- Shared ref resolution: `status`, `sync`, `review`, and `cleanup` accept
  fuzzy refs (session key, issue number, branch/worktree substring) with
  shell completion over session keys, branches, and worktree names.
- `status` and `link list` enrichment: `commits` column `B|A` = B commits
  behind, A ahead of the remote-tracking base branch (`gone` for missing
  worktrees; legend on stderr), latest PR/MR per branch with bright state
  colors, `--worktree` toggles the path column, `status <ref>` shows a
  detail panel (PR title/author/URL, counts; `--json` too).
- Status cache: per-branch entries in `pr_cache.json` (PR, host tool, base
  branch, branch/base tips, counts) are reused while both tips are
  unchanged and the entry is <3d old — repeat `status` runs skip host-CLI
  detection and PR/MR API calls entirely; `--refresh-pr` re-queries the
  PR/MR. gh↔glab mis-detection self-heals (the other CLI is tried and the
  working one is remembered). PR titles with `[` no longer crash Rich
  (markup is escaped).
- New `register <path>` subcommand: adopt an existing (unregistered)
  git worktree as a session link. Session key defaults to `jira:<KEY>`
  derived from the branch name, else `branch:<branch>`; `--issue`/
  `--key`/`--repo` overrides; `--force` overwrites an existing link for
  the key. Registered worktrees resolve for `status`/`sync`/`cd`/
  `cleanup` like `start`-created ones.
- The default `sync` remote rebase now pulls the rebased branch into the
  local worktree afterwards: fast-forward when possible, otherwise a
  hard reset guarded by `git cherry` (only when every local commit's
  patch-id exists on the rebased branch; genuinely new local commits
  leave the worktree untouched). If the server rebase fails (e.g.
  conflicts), sync falls back to the `--merge` flow automatically.
- `sync` pushes the session branch to origin after every successful local
  merge (`--merge`, including after harness-resolved conflicts) — the old
  `--push` flag is gone because push is now the default. `--yes`/`--force`
  also auto-launches the coding harness on unresolvable conflicts in
  non-interactive mode (`omp -p --auto-approve`), and `--all` continues
  with the remaining sessions even when one fails.
- `status <ref>` detail shows how to open a missing PR/MR: a web
  create-PR URL for GitHub remotes, otherwise a ready-to-run
  `glab mr create --repo <host>/<path> --source-branch <branch>` command
  (also present as `create_hint` in `--json`).
- New `harness cd <ref>` prints the session's worktree root
  (`cd "$(harness cd IPG-959)"`); `completions show|install` now also
  provides a `harness-cd` shell function so `harness-cd <ref>` changes
  directory directly.
- PR/MR lookups pick the host CLI from the repo's origin URL: the remote
  host is matched against gh's known hosts (`~/.config/gh/hosts.yml`) and
  glab's (`~/.config/glab-cli/config.yml`) — GitHub hosts query `gh`,
  everything else `glab`; unknown hosts fall back to the old auth-status
  probe. The choice is persisted per registered repo (`repos.<name>.tool`,
  validated against the stored remote URL — a changed remote re-detects),
  so GitLab repos never trigger a failing `gh pr list` (and its warning
  spam) and repeated runs skip detection entirely.
- `status <ref>` detail panel (and `--json`) reports the full issue URL —
  `<jira site>/browse/KEY` from jira-cli's config (previously the bare key;
  also replaces a hardcoded Jira site in `start`'s worktree link), or the
  GitHub issues URL derived from the session key; a stored URL wins.
  `start` records the URL as `issue_url` in links.json.
- Interactive multi-choice prompts (ambiguous session refs, multi-repo
  tracker pick) now use a shared arrow-key picker (`harness/pick.py`):
  ↑/↓ selection with a `❯` marker, optional dim description per item,
  Enter selects, q/Esc/Ctrl-C aborts; non-TTY runs keep the actionable
  error instead of prompting.
- New `harness sync [ref]`: default remote rebase (`gh pr update-branch
  --rebase` / `glab mr rebase`); `-m/--merge` merges origin/<default> into
  the session branch locally (push only with `--push`), no PR falls back to
  local merge; sole-conflict `CHANGELOG.md` auto-resolves when every hunk
  stays inside `## Unreleased` (bullet union); other conflicts prompt on a
  TTY, `--harness` launches the coding agent to resolve, non-TTY exits 2;
  dirty worktrees abort; `--all`/`--dry-run`/`--json` supported.
- Deleted Jira statuses map to survivors: Code Review moves to Review, Ready to Release and Released move to Product Test [48]
- Fix-default checks the release branch CI too, so a red release pipeline no longer reports a false success [52]
- Fix-default hands both failing branches to the harness and names the failing branch in dry-run plans and noops [52]
- Retry live PR lookup in review/flow instead of failing on transient gh errors [60]
- Run Flow dialog closes on click and queues sequential worktree runs in the background with toast progress instead of stalling on Starting [69]
- Fixed flow review steps pinning an unrelated repo on PR-number/branch collisions: only rows owning the PR pin the repo [91]
- Message adhoc on an already-registered message no longer fails asking for --repo: local lookup runs before the mm fetch [85]
- Fixed message adhoc/validate runs failing with a missing-argument error: prompt runs now reach the harness in every mode [83]
- Start gains plan mode: --plan constrains the agent to spec+plan only (no implementation), with an Implement/Plan toggle on the Launch form and a plan checkbox on flow start steps [88]
- Start with an already-linked worktree accepts a registered --repo name pointing at the same path instead of failing [95]
- Prodtests table shows what each status means on hover, Prodtest Launch explains its buttons and offers worktrees in the ref field, and Run-all moved to the Prodtests page [97]
- Agy (agy-guard) terminals launched by Workagent show colors again, like OMP [120]
- Hide raw API subtitles unless Verbose is on, compact Prodtests/FlowTemplates/Actions tables, and add screen-reader and reduced-motion polish [137]
- Fold exploratory tool calls into ActivityRun bars, extract failed calls unfolded, and add settled turn headers in ACP transcripts [142]
- Add in-app Git diff viewer with inline line annotations, prodtest YAML plan viewer, and read-only diff/plan API endpoints [145]
- Add dedicated Worktree Workspace view (/worktrees/:ref) with collapsible inspector, ACP session/load resume, and multi-turn follow-up composer [144]
- Serialize sequential flow steps per repo with a cross-process lock held across contiguous steps to prevent PR merge conflicts [163]
- Retry live PR/MR branch lookups on transient EOF and transport errors so flow review steps do not fail prematurely [215]
- Use each flow template's configured icon for Dashboard top bar and StatusTable row overlay buttons [218]

- Rename project to workagent (Fix #25): package `src/harness` →
  `src/workagent`, binary `harness` → `workagent`, config
  `~/.config/harness` → `~/.config/workagent` (one-shot auto-migration of
  the legacy dir on first run), receipt `~/.local/share/workagent/`,
  `_HARNESS_COMPLETE` → `_WORKAGENT_COMPLETE`, `HARNESS_CONFIG_DIR` →
  `WORKAGENT_CONFIG_DIR`. Completions install strips pre-rename marker
  blocks. No `harness` shim (hard cutover).
- Fix web arg inventory drift found during the rename: `review
  --post-comments`, `sync --force/-y`, `register -y` added; `sync
  --harness` corrected from value flag to bool. New parity test
  `test_specs_mirror_cli_flags` introspects the real Typer app and fails
  on future drift.
- Drop the Actions column from the Dashboard/Links worktree tables:
  action buttons now render as a right-anchored overlay on the last
  column (hover/focus reveal on fine pointers, always visible on touch).
- Fix PR/MR links pointing at the dev-server origin (e.g.
  `http://127.0.0.1:3344/MR%20#1695%20(open)`): the backend `pr` cell is a
  display label, not a URL — the table, mobile cards, and worktree detail
  now link `pr_detail.url` via a shared `prUrl()` helper.
- Animate worktree row detail open/close (~160ms grid-rows + fade/slide;
  `motion-reduce` skips it).
- Make `trackers.remote_url` mandatory with a real value: every required
  column across all state.db tables is now `NOT NULL` with no DEFAULT
  (legacy `DEFAULT ''` tables are rebuilt in place; legacy blank values
  are backfilled with derived URLs / timestamps), and
  `tracker add --remote-url` is required — no key-derived fallback.
- Make `trackers.vendor` a closed enum: `jira` | `github` (`--vendor`
  outside the enum is a usage error; legacy `gitlab`/`unknown`/blank
  vendors migrate to an enum member — gitlab maps to the
  github-compatible vendor). The web Add-Tracker Vendor field is now a
  searchable dropdown with those two options.
- Promote the trackers table (schema v2): `trackers` gains mandatory
  `vendor` + `remote_url` (NOT NULL, derived from the key when blank —
  jira:PREFIX → jira site/browse URL, github:O/R → github.com URL,
  gitlab:host/g/r → host URL), `repos.tracker_key` is dropped (mapping
  lives only in `tracker_repos.tracker_key → trackers.key_ref`), and
  legacy DBs migrate in place on `init_db`. New CLI `tracker
  add/list/remove` (+ web Trackers page `GET /api/trackers`, nav, run
  types) with full CRUD parity; `repo list` shows joined `trackers`,
  `link list` shows vendor/remote_url.
- Ignore the CWD as default repo (Fix #26): trackers + repos now live in
  `state.db` (`trackers`/`repos`/`tracker_repos`, migrated from
  `config.json` with `tracker_key` backfilled from the origin remote);
  `start`/`review` reuse the linked-worktree repo, else the single linked
  repo, else prompt (no CWD default; headless aborts with `--repo` usage);
  Launch prefills the repo default via `GET /api/default-repo?ref=`.
- `cleanup` squash-merges into default/protected branches unless the source is long-lived (`dev/develop/main/master` keep history via merge commit); explicit `--no-squash` on other sources fails (exit 2); glab path now passes `--squash` explicitly [no-issue]
- Web cleanup follows the CLI squash rule (non-long-lived sources squash-merge; `dev/develop/main/master` merge with a merge commit) — the Cleanup dialog shows the effective strategy for the row's branch; the UI never sends `--no-squash` [no-issue]
- Dashboard never blocks on refetch: every table/tab keeps stale rows with an inline Updating indicator (skeletons only on first load; stale+error shows an inline retry) — StatusTable, Candidates tabs, Links, Runs, Sessions, Repos, Trackers, Doctor [no-issue]
- Candidates Recent issues tab gains a client-side filter form: My Issues / All Issues / My Created Issues toggles (independent, All wins; My Created on by default), Created-after date (default 30d ago), title/description search, status dropdown (Open/In Progress/Closed); issue rows now carry reporter/author + description [no-issue]
- Recent-issues filter fixed (My Created Issues shows jira + github rows again), Created-after is now a Last 7/30/90 days / Last year dropdown (default 30), Status defaults to Not Done (open or in progress); reload indicators overlay the content instead of shifting layout [no-issue]
- Issue trackers gain enable/disable (`tracker update KEY --enable/--disable`, per-row toggle in the Trackers page) plus an editable disabled-domains list (config + Trackers page card) that skips matching tracker hosts during fetching [no-issue]
- `cleanup` MR merge passes `--auto-merge=false` to glab so a running pipeline can't silently queue the merge and strand the follow-up branch delete [no-issue]
- `release` prints the default→release commit subjects to stderr before the pre-release gate runs (local `git log`, no extra fetch) [no-issue]
- Headless Start/Review/Fix-Comments/Sync prints the session's last assistant message (stdout, `summary` field with `--json`) and posts it to the worktree's linked issue (jira/gh/glab, best-effort stderr warning) [no-issue]
- Custom actions: `action add/list/show/run/delete` (label auto-normalized, Zap default icon, prompt/scripts + run_mode default) with per-worktree headless fan-out, pre/post shell gates, child-worktree paths in the prompt; Actions page + Dashboard Actions dropdown (selection-gated) [no-issue]
- Dashboard empty state keeps deactivated/deleted tables, candidates and release visible below it [no-issue]
- Deleted worktrees gain a cleanup (trash) overlay opening a deleted-mode card: restore or hard-delete purge; `link remove` resolves soft-deleted rows [no-issue]
- `release fix-default REPO` rebases default onto release + fixes its CI via harness (noop exit 0 when in sync) [no-issue]
- ReleaseCard fix-default modal: action/run-mode/extra-prompt → createRun release fix-default [no-issue]
- Detached runs: web/terminal runs survive serve restarts (supervisor + log file + rehydrate; KillMode=process) [no-issue]
## 0.2.1 — 2026-09-18

- Fix Tab completion: typer 0.27 never registers its shell completion
  classes for the env-var server path, so every completion attempt died
  with `Shell bash not supported.` — cli.main() now registers them.
- Silence completion-server stderr inside the sourced eval line; a failing
  server degrades to no candidates instead of printing into the shell.
- Add a subprocess regression test covering the real completion protocol.

## 0.2.0 — 2026-09-18

- Typer + Rich migration: `--help` with real examples and documented exit
  codes; Rich tables for `status`/`repo list` with `--csv`/`--json` opt-in.
- One completion system: `completions show <bash|zsh|fish>` (Click-generated)
  + `completions install [shell] [--rcfile] [--yes]` (idempotent marker block,
  atomic write, .bak, stale-block replace); replaces `completion`/
  `completion-install`. Repo names complete on `--repo` and `repo remove`.
- `install.sh` installs workagent itself (uv preferred, pipx fallback) and
  derives the cli-hub `--version` from `pyproject.toml`.
- Fixed `review` reading `--dry-run` without defining the flag.

- Web UI: `harness serve` — local FastAPI server + React/Vite/TypeScript
  frontend (`web/`, built to `web/dist`) with CLI feature parity: session
  dashboard (branch, commits behind|ahead, PR), launch `start`/`review`,
  repos, tracker↔repo links, sync, cleanup, register, run logs over SSE
  with cancel, doctor. Read endpoints reuse the in-process CLI helpers;
  mutating commands run as `python -m harness` children with per-target
  concurrency (409), confirm/force gating, and ≤10k-line buffers. New
  optional dependency group: `web` (fastapi, uvicorn). The server is
  unauthenticated: loopback-only bind by default, Host/Origin allow-list;
  existing command help output is unchanged.
- `harness serve` default static dir now falls back to the install
  receipt's `source_dir` when running from a site-packages install, so a
  built `web/dist` in the source repo is found without `--static-dir`.
- `install.sh` installs the `web` extra (fastapi, uvicorn) and builds the
  web UI (`npm ci && npm run build`) automatically; graceful warnings when
  npm is missing or the build fails.
- Jira support: `KEY-123` / `<host>/browse/KEY-123` refs via `jira-cli`.
- Resilient `start`: existing branch/worktree resumes instead of failing;
  upstream verified to point at the feature branch, never the base.
- `start` from inside a linked worktree on a non-protected branch continues
  on that branch — no new issue-named branch is created (same rule when
  `--base` names a non-protected branch).
- AI-harness prompts now pin the push target: exact worktree and
  `push to origin/<branch>` — never create or push a different branch.
- Running `start`/`review` from a linked worktree resolves the repo to the
  main checkout (links and repo registry point at the main repo, not the
  worktree).
- `start`/`review` accept extra harness args after `--`; `doctor` checks `jira-cli`.
- Fix `start` in TTY mode: the harness now runs inside the new worktree
  (cwd changed before `execvp`) instead of staying in the launch directory.
- `-N` shorthand for `--no-harness` on `start` and `review`.
- `--base` completes local and remote-only git branches of the current
  directory (offline: reads the origin mirror, never the network; filtered
  by prefix; empty outside a repo).
- `--base <remote-only branch>` works: `start`/`review` materialize a local
  branch tracking `origin/<branch>` (fetch-free) before git-wt sees it;
  a branch missing locally and on the mirror fails with a `git fetch` hint.
- `start --no-harness`: skip launching the harness — print the exact harness
  command and replace the process with an interactive shell inside the
  worktree (non-TTY: print and exit). Same for `review --no-harness`.
- `start --base <branch>` naming a non-default branch (not `main`/`master`/
  `develop`/repo default) runs on that existing branch: worktree created for
  it via git-wt (naming unchanged), upstream `origin/<branch>`, no new branch.
  Default-base `--base` still creates a new feature branch as before.
- Tracker↔repo guard: `start`/`review` persist the tracker→repo mapping
  (`jira:PREFIX`, `github:OWNER/REPO`, `gitlab:host/group/repo`) on first use
  and require confirmation (`--yes` non-interactive) before using a different
  repo; manage via `harness link list|set|remove`.
- `cleanup` accepts fuzzy refs (session key, issue number, branch/worktree
  substring; interactive pick on ambiguity) and treats an already-closed
  PR/MR as success, continuing with local cleanup.
- Repo-picker flow for `start`/`review` (no `--repo`): cwd linked → use it;
  cwd unlinked → y/N (No falls through); outside any repo → single linked
  repo wins, multiple → interactive pick, none → type a repo (or abort
  non-interactively). Selected repo is linked to the tracker project.
- Shared ref resolution: `status`, `sync`, `review`, and `cleanup` accept
  fuzzy refs (session key, issue number, branch/worktree substring) with
  shell completion over session keys, branches, and worktree names.
- `status` and `link list` enrichment: `commits` column `B|A` = B commits
  behind, A ahead of the remote-tracking base branch (`gone` for missing
  worktrees; legend on stderr), latest PR/MR per branch with bright state
  colors, `--worktree` toggles the path column, `status <ref>` shows a
  detail panel (PR title/author/URL, counts; `--json` too).
- Status cache: per-branch entries in `pr_cache.json` (PR, host tool, base
  branch, branch/base tips, counts) are reused while both tips are
  unchanged and the entry is <3d old — repeat `status` runs skip host-CLI
  detection and PR/MR API calls entirely; `--refresh-pr` re-queries the
  PR/MR. gh↔glab mis-detection self-heals (the other CLI is tried and the
  working one is remembered). PR titles with `[` no longer crash Rich
  (markup is escaped).
- New `register <path>` subcommand: adopt an existing (unregistered)
  git worktree as a session link. Session key defaults to `jira:<KEY>`
  derived from the branch name, else `branch:<branch>`; `--issue`/
  `--key`/`--repo` overrides; `--force` overwrites an existing link for
  the key. Registered worktrees resolve for `status`/`sync`/`cd`/
  `cleanup` like `start`-created ones.
- The default `sync` remote rebase now pulls the rebased branch into the
  local worktree afterwards: fast-forward when possible, otherwise a
  hard reset guarded by `git cherry` (only when every local commit's
  patch-id exists on the rebased branch; genuinely new local commits
  leave the worktree untouched). If the server rebase fails (e.g.
  conflicts), sync falls back to the `--merge` flow automatically.
- `sync` pushes the session branch to origin after every successful local
  merge (`--merge`, including after harness-resolved conflicts) — the old
  `--push` flag is gone because push is now the default. `--yes`/`--force`
  also auto-launches the coding harness on unresolvable conflicts in
  non-interactive mode (`omp -p --auto-approve`), and `--all` continues
  with the remaining sessions even when one fails.
- `status <ref>` detail shows how to open a missing PR/MR: a web
  create-PR URL for GitHub remotes, otherwise a ready-to-run
  `glab mr create --repo <host>/<path> --source-branch <branch>` command
  (also present as `create_hint` in `--json`).
- New `harness cd <ref>` prints the session's worktree root
  (`cd "$(harness cd IPG-959)"`); `completions show|install` now also
  provides a `harness-cd` shell function so `harness-cd <ref>` changes
  directory directly.
- PR/MR lookups pick the host CLI from the repo's origin URL: the remote
  host is matched against gh's known hosts (`~/.config/gh/hosts.yml`) and
  glab's (`~/.config/glab-cli/config.yml`) — GitHub hosts query `gh`,
  everything else `glab`; unknown hosts fall back to the old auth-status
  probe. The choice is persisted per registered repo (`repos.<name>.tool`,
  validated against the stored remote URL — a changed remote re-detects),
  so GitLab repos never trigger a failing `gh pr list` (and its warning
  spam) and repeated runs skip detection entirely.
- `status <ref>` detail panel (and `--json`) reports the full issue URL —
  `<jira site>/browse/KEY` from jira-cli's config (previously the bare key;
  also replaces a hardcoded Jira site in `start`'s worktree link), or the
  GitHub issues URL derived from the session key; a stored URL wins.
  `start` records the URL as `issue_url` in links.json.
- Interactive multi-choice prompts (ambiguous session refs, multi-repo
  tracker pick) now use a shared arrow-key picker (`harness/pick.py`):
  ↑/↓ selection with a `❯` marker, optional dim description per item,
  Enter selects, q/Esc/Ctrl-C aborts; non-TTY runs keep the actionable
  error instead of prompting.
- New `harness sync [ref]`: default remote rebase (`gh pr update-branch
  --rebase` / `glab mr rebase`); `-m/--merge` merges origin/<default> into
  the session branch locally (push only with `--push`), no PR falls back to
  local merge; sole-conflict `CHANGELOG.md` auto-resolves when every hunk
  stays inside `## Unreleased` (bullet union); other conflicts prompt on a
  TTY, `--harness` launches the coding agent to resolve, non-TTY exits 2;
  dirty worktrees abort; `--all`/`--dry-run`/`--json` supported.

## 0.1.0 — 2026-09-17

- Initial release: `start`, `review`, `cleanup`, `repo add/list/remove`,
  `status`, `doctor`, `completion`/`completion-install`.
- GitHub (`gh`) + GitLab (`glab`) issue/PR fetching; `omp` harness (v1 only).
- State in `~/.config/harness/`; `git-wt` via subprocess.
- Cleanup/link-remove soft-delete by default (7-day `link undelete` window; `serve` GCs expired; `--hard-delete` skips) [no-issue]
- Fix `watch-and-exec` shim argv stripped by `--` harness-args split [no-issue]
- Fix web `link undelete` rejected by subcommand allowlist [no-issue]
- Fix flow headless steps execing interactively: force `no_tty` in seams [no-issue]
- Fix flow start step passing worktree key instead of issue ref [no-issue]
- New Message Launch page with per-message agent, draft, action, and flow runs plus sidebar reorder [no-issue]
