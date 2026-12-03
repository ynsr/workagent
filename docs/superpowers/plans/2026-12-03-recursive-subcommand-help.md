# Recursive Root-Deduped Strict `--help` Implementation Plan

## Objective
Expand the strict dense plain-text `--help` / `-h` contract recursively to **every** group, nested group, and leaf subcommand across `cli-app-generator` (`ynsr-skills`) and all 6 CLI repos (`workagent`, `ftpctl`, `lokiq`, `solr-cli`, `metabase-api-cli`, `agy-guard`), while **deduplicating root-level information** (root `EXIT CODES:`, root `CONTRACT & GOTCHAS`, `-h/--help`, and root global options already listed in root `USAGE: ... (global: ...)`).

## Latest Commits Verified (Baseline)
| Repo | Branch / HEAD | Remote Status | Working Tree |
|---|---|---|---|
| `workagent` | `main` @ `bc2d42c` | `== origin/main` | clean |
| `ynsr-skills` | `main` @ `82e7150` | `== origin/main` | clean |
| `ftpctl` | `main` @ `a5fb8d3` | `== origin/main` | clean |
| `lokiq` | `main` @ `9720095` | `== origin/main` | clean |
| `solr-cli` | `main` @ `2c3febb` | `== origin/main` | clean |
| `metabase-api-cli` | `main` @ `fe27b6d` | `== origin/main` | clean |
| `agy-guard` | `main` @ `3a76e43` | `== origin/main` | clean |

## Strict Recursive Root-Deduped `--help-full` Contract
1. **Root `--help-full`** (owns global context):
   - `NAME: <prog> — <summary>`
   - `USAGE: <prog> [GLOBAL OPTIONS] COMMAND [ARGS]...  (global: <global flags>)`
   - `WORKFLOWS` (1 line each)
   - `COMMANDS` (leaves as 2–3 line dense blocks; groups as 2-line stubs `<group> (group) — <summary>  (details: <prog> <group> --help-full)` + `subs: ... | flow: ...`)
   - `CONTRACT & GOTCHAS` (ending with `Exit codes: ...`)
2. **Group `--help-full`** (at ANY depth — top-level or nested sub-group):
   - `NAME: <command_path> — <summary>`
   - `USAGE: <command_path> SUBCOMMAND [ARGS]...` (append ` | WORKFLOW: <flow>` if present)
   - `SUBCOMMANDS`
     - Direct child **groups**: 2-line group stub (`<full> (group) — <summary>  (details: <prog> <full> --help-full)` + `subs: <leaves> | flow: <flow>`), never flattened and never undecorated.
     - Direct child **leaves**: dense 2–3 line command block (`<full> [<safety>] — <summary>`, `req: ... | flags: ... | note: ...` omitting `none`, `ex: ... ; ...`).
   - **Dedup**: OMIT `EXIT CODES:` (and `CONTRACT & GOTCHAS` / global options) unless this group defines group-specific exit codes beyond root (`EXIT CODES: (see root; + <code>=<meaning>)`).
3. **Leaf `--help-full`** (at ANY depth):
   - `NAME: <command_path> — <summary>`
   - `USAGE: <command_path> [OPTIONS] [<args>...]`
   - `SAFETY: [<tags>]` (append ` | CONSTRAINTS: <text>` ONLY when constraints is non-empty and `!= "none"`)
   - `ARGUMENTS` (only if leaf has positional args)
   - `OPTIONS` (only if leaf has **command-specific** options; MUST exclude `-h/--help`, `--help-full`, `--help-compact`, and root-level global options already listed in root `USAGE: ... (global: ...)`)
   - `EXAMPLES: <ex1> ; <ex2>` (only if examples exist; sanitized only)
   - **Dedup**: OMIT `EXIT CODES:` unless this leaf defines command-specific exit codes beyond root (`EXIT CODES: (see root; + <code>=<meaning>)`).
4. **Compact mode** at ANY depth: framework compact help + 1-line `Tip: pass --help-full (or pipe) for full agent/man-page reference.`
5. **Zero ANSI escapes and zero box-drawing chars (`╭╰│├└`)** in `full` mode at every depth.

---

## Per-Repo Audit & Change Plan

### Phase 1: `ynsr-skills` (`cli-app-generator`) — Main Agent First
- `skills/cli-app-generator/SKILL.md`: update Step 3 item 13 with recursive subcommand coverage and root-dedup rules.
- `skills/cli-app-generator/templates/verify-cli` & `templates/python-project/scripts/verify-cli`: add check `1s` verifying `$PROBE_READ --help-full` exits 0, matches `^NAME:`, `^USAGE:`, `^SAFETY:`, and emits zero ANSI/box-drawing; update `--self-test` stub CLI.
- `templates/python-project/src/{{ name }}/cli_help.py.jinja` & `AGENTS.md.jinja`: recursive group stubs in `format_group_full`, `global_options` filtering + `CONSTRAINTS` / `EXIT CODES` dedup in `format_leaf_full`/`format_group_full`, `extra_exit_codes` support.
- `templates/python-single-file/tool.py.jinja`: strict dense leaf `--help-full` in `_RichHelpCmd` with root dedup.
- `templates/go/main.go.jinja` & `AGENTS.md.jinja`: handle subcommand `--help-full` via `root.Find(...)` with strict dense output & root dedup.
- `templates/bash/src/initialize.sh`: handle subcommand `--help-full` (`show`, `delete`, etc.) with strict dense output & root dedup.
- Verify: `bash skills/cli-app-generator/templates/verify-cli --self-test` -> 0 failures; parallel diff review -> PASS; commit & push to `origin/main`.

### Phase 2: 6 Parallel CLI Workers (`invoke_subagent`)
1. **`workagent`**:
   - `format_group_full`: render direct child groups (e.g. `flow template`) as 2-line stubs; dedup `EXIT CODES:`, `-h/--help`, root global flags (`--version`, `-v`, `-q`), and empty/`none` `CONSTRAINTS:`.
   - Ensure `flow template` and all nested subcommands have complete catalog entries.
   - Update `AGENTS.md` (≤12k chars) & `CHANGELOG.md` (append-only).
   - Add recursive Click-tree walk test in `tests/test_cli_help.py`.
   - Verify: `uv run pytest tests/test_cli_help.py tests/test_ai_rules.py tests/test_webapp_data.py::test_specs_mirror_cli_flags -v` and `uv run pytest -q`.
2. **`ftpctl`**:
   - Fix multi-token subcommand resolution (`profiles add`, `profiles`, `check`, `ls`, `stat`, `get`, `put`) in `handle_help`.
   - Render dense group help for `profiles` and dense leaf help with auto-extracted `ARGUMENTS`/`OPTIONS` (filtered against `-h/--help` and `--version`, `--config`, `-o/--output`, `--json`) and deduped `EXIT CODES:`/`CONSTRAINTS:`.
   - Sync `scripts/verify-cli`, update `AGENTS.md` and `tests/test_cli_help.py`.
   - Verify: `make check`.
3. **`lokiq`**:
   - Populate `HELP_META` / `GROUP_META` for all groups & leaves (`target *`, `browser *`, `daemon *`, `session *`, etc.).
   - Render nested group stubs cleanly; dedup root `EXIT CODES:`, `-h/--help`, root global flags, and empty/`none` `CONSTRAINTS:`.
   - Sync `scripts/verify-cli`, update `AGENTS.md` and `tests/test_cli_help.py`.
   - Verify: `uv run ruff check src tests`, `uv run mypy src`, `uv run pytest -q`, `scripts/verify-cli`.
4. **`solr-cli`**:
   - Audit all Click commands/subcommands (`select`, `update`, `delete`, `schema`, `ping`, `profile *`).
   - Dedup root `EXIT CODES:`, `-h/--help`, root global flags, and empty/`none` `CONSTRAINTS:`.
   - Update `AGENTS.md` and `tests/test_cli_help.py`.
   - Verify: `uv run pytest -q`.
5. **`metabase-api-cli`**:
   - Render strict dense leaf `--help-full` for all `mbapi` subcommands (`login`, `logout`, `status`, `whoami`, `get`, `post`, `api`, `completions`) with auto-extracted `ARGUMENTS`/`OPTIONS` filtered against `-h/--help` and all 7 root global options (`--url`, `--json`, `-v/--verbose`, `-q/--quiet`, `--timeout`, `--retries`, `--retry-delay`), sanitized examples only, and deduped `EXIT CODES:`/`CONSTRAINTS:`.
   - Update `AGENTS.md` and `tests/test_cli_help.py`.
   - Verify: `setsid python3 -m pytest -q -k 'not e2e' </dev/null`.
6. **`agy-guard`**:
   - Render strict dense leaf `--help-full` for all 15 `agy-accounts` subcommands with auto-extracted `ARGUMENTS`/`OPTIONS` filtered against `-h/--help` and root global options (`-q/--quiet`, `--json`, `--dry-run`, `--force`), deduped `EXIT CODES:`/`CONSTRAINTS:`.
   - Preserve `agy-guard -h`/`--help` pass-through to `$REAL` and `"Exit codes: 0 success"` in `--guard-help*`.
   - Update `AGENTS.md` and `tests/test_cli_help.py`.
   - Verify: `pytest -q tests/test_cli_help.py` and `bats tests/guard.bats`.

### Phase 3: Parallel Review, Fix, and Push
- Spawn 6 parallel `research` subagents to review each repo's diff against the recursive root-deduped contract.
- Fix any findings, re-run tests, and push `main` to `origin/main`.
