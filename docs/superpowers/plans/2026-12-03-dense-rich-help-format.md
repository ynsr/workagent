# Dense Agent-Grade `--help-full` Format Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans or subagent-driven-development to implement this plan task-by-task.

**Goal:** Collapse multi-line `--help-full` property blocks into a dense, single-line-per-property strict format (~55–60% fewer lines) across `workagent`, `cli-app-generator`, and all 5 fleet CLIs so AI harnesses never truncate `--help-full` output.

**Architecture:** Keep the same TTY-aware mode resolution (`--help-full` / `--help-compact` / `--help --compact` / `<APP>_HELP` / `CLI_HELP_MODE` / TTY), closed `Safety:` tag vocabulary, and plain-text purity, while updating each CLI's renderer/help strings and strict-format tests to the dense grammar below.

**Tech Stack:** Python (Typer/Click, argparse), Bash (bashly, agy-guard), Go (cobra/fang), pytest, bats, ruff, mypy, `verify-cli`.

## Line Count Targets (Before → After)

| CLI | Current `--help-full` | Target Dense Format |
|---|---:|---:|
| `workagent` | 227 lines | ≤120 lines (~95) |
| `lokiq` | 149 lines | ≤80 lines (~60) |
| `solr-cli` | 108 lines | ≤65 lines (~48) |
| `mbapi` | 96 lines | ≤60 lines (~42) |
| `ftpctl` | 91 lines | ≤60 lines (~40) |
| `agy-guard` (`--guard-help-full`) | 77 lines | ≤55 lines (~38) |

---

## Revised Strict `--help-full` Format Specification

### 1. Root `full` Grammar (fixed section order)
1. **Header (2 lines)**:
   - `NAME: <prog> — <one-line purpose>`
   - `USAGE: <prog> [GLOBAL OPTIONS] COMMAND [ARGS]...  (global: ...)`
2. **`WORKFLOWS`** (1 line per workflow):
   - `  N. <Title>: <cmd1> -> <cmd2> -> ...`
3. **`COMMANDS`** (grouped under `[<Panel>]`, 1 blank line between panels, 0 blank lines between commands):
   - **Leaf command (2–3 lines total)**:
     - Line 1: `  <cmd> [<safety-tags>] — <summary>`
     - Line 2: `    req: <required> | flags: <key_flags> | note: <constraints>` *(omit any segment whose value is `none`)*
     - Line 3: `    ex: <example 1> ; <example 2>`
   - **Group (2 lines total)**:
     - Line 1: `  <group> (group) — <summary>  (details: <prog> <group> --help-full)`
     - Line 2: `    subs: <sub1, sub2, ...> | flow: <group workflow>` *(omit `| flow:` if empty)*
4. **`CONTRACT & GOTCHAS`** (1 line per rule, ending with `Exit codes:`):
   - `  <Key>: <value>`

### 2. Group `full` Grammar
- `NAME: <prog> <group> — <summary>`
- `USAGE: <prog> <group> SUBCOMMAND [ARGS]...` *(+ ` | WORKFLOW: ...` when present)*
- `SUBCOMMANDS` *(same 2–3 line leaf format above)*
- `EXIT CODES: ...`

### 3. Leaf `full` Grammar
- `NAME: <prog> <cmd> — <summary>`
- `USAGE: <prog> <cmd> [OPTIONS] <args...>`
- `SAFETY: [<tags>] | CONSTRAINTS: <constraints>`
- `ARGUMENTS` *(when present)*
- `OPTIONS` *(when present)*
- `EXAMPLES: <ex1> ; <ex2>`
- `EXIT CODES: ...`

### 4. Unchanged Invariants
- Closed `Safety:` tag vocabulary: `read-only`, `mutates-local`, `mutates-remote`, `destructive`, `invokes-harness`.
- Pure plain text in `full` mode: zero ANSI escapes (`\x1b[...m`) and zero Rich box-drawing chars (`╭╰│├└`).
- Mode precedence: explicit flag (`--help-full`, `--help-compact`, `--help --compact`, `--help --concise`, `-h --full`) > `<APP>_HELP` / `CLI_HELP_MODE` > TTY (`compact` with tip footer) / non-TTY (`full`).
- Sanitized examples only: never commit private domains, hostnames, internal keys, or secrets.

### Concrete Preview (`workagent --help-full`)

```text
NAME: workagent — Launch AI agent harnesses in git-wt worktrees from issue/PR links.
USAGE: workagent [GLOBAL OPTIONS] COMMAND [ARGS]...  (global: --version, -v, -q, -h/--help, --help-full, --help-compact)

WORKFLOWS
  1. Issue to Release: candidates --json -> start <ref> --launch --no-tty --yes -> status <ref> --json -> review <ref> --launch --no-tty -> sync <ref> --yes -> cleanup <ref> --yes -> release <repo> --yes
  2. Automated Flow: flow template list --json -> flow run <template> <ref> --dry-run --json -> flow run <template> <ref> --yes --json -> flow show <flow_id> --json
  ...

COMMANDS
  [Core Lifecycle]
  start [mutates-local, invokes-harness] — Create/reuse a git-wt worktree from an issue and launch the harness.
    req: <ref> | flags: --repo, --base, --launch/-L, --terminal, --no-tty, --dry-run, --yes, --json, --plan, --extra-prompt | note: --launch and --terminal are mutually exclusive; non-default --base reuses branch; non-TTY needs --repo/--yes if cwd is unlinked
    ex: workagent start PROJ-123 --repo my-service --launch --no-tty --yes ; workagent start OWNER/REPO#22 --dry-run --json
  ...

CONTRACT & GOTCHAS
  Output:     stdout = data only; logs/prompts/errors -> stderr. Always pass --json (or --csv) when parsing.
  Exit codes: 0=ok | 1=error | 2=usage or WAITING_USER_RESPONSE (stop and ask user) | 130=interrupted.
```

---

## Tasks

### Task 1: `workagent` (`/home/bs/projects/personal/workagent`)
- Update `docs/superpowers/specs/2026-12-03-agent-rich-help-design.md` with the revised dense format grammar.
- Update `src/workagent/cli_help.py` (`_render_command_block`, `format_root_full`, `format_group_full`, `format_leaf_full`) to emit the dense format.
- Update `AGENTS.md` (`## CLI Help Contract`) and `tests/test_cli_help.py` to assert the revised section markers, single-line property format, and root line count ≤120.
- Verify: `uv run pytest tests/test_cli_help.py tests/test_ai_rules.py tests/test_webapp_data.py::test_specs_mirror_cli_flags -v` and `uv run workagent --help-full | wc -l`.

### Task 2: `cli-app-generator` (`/home/bs/projects/personal/ynsr-skills`)
- Update `skills/cli-app-generator/SKILL.md` Step 3 rule 13 with the revised dense strict format.
- Update `templates/verify-cli` and `templates/python-project/scripts/verify-cli` (`check_help_version` + `write_toy` checking `^NAME:`, `^USAGE:`, `^WORKFLOWS`, `^COMMANDS`, `^CONTRACT & GOTCHAS`, `Exit codes:`).
- Update all 4 tier templates (`python-project/src/{{ name }}/cli_help.py.jinja`, `python-project/AGENTS.md.jinja`, `python-project/tests/unit/test_cli.py.jinja`, `python-single-file/tool.py.jinja`, `go/main.go.jinja`, `go/AGENTS.md.jinja`, `bash/src/initialize.sh`).
- Verify: `bash skills/cli-app-generator/templates/verify-cli --self-test`.

### Task 3: `ftpctl` (`/home/bs/projects/personal/ftpctl`)
- Update `src/ftpctl/cli_help.py` (`_ROOT_FULL` and `_SUB_HELP`), `AGENTS.md`, `tests/test_cli_help.py`, and sync `scripts/verify-cli`.
- Verify: `make check` (`ruff`, `mypy --strict`, `pytest`, `verify-cli`) and `ftpctl --help-full | wc -l` ≤60.

### Task 4: `lokiq` (`/home/bs/projects/personal/lokiq`)
- Update `src/lokiq/cli/cli_help.py`, `AGENTS.md`, `tests/test_cli_help.py`, and sync `scripts/verify-cli`.
- Verify: `uv run ruff check src tests`, `uv run mypy src`, `uv run pytest -q`, `verify-cli`, and `lokiq --help-full | wc -l` ≤80.

### Task 5: `solr-cli` (`/home/bs/projects/personal/solr-cli`)
- Update `src/solr_cli/cli_help.py`, `AGENTS.md`, and `tests/test_cli_help.py`.
- Verify: `uv run pytest -q` and `solr-cli --help-full | wc -l` ≤65.

### Task 6: `metabase-api-cli` (`/home/bs/projects/personal/metabase-api-cli`)
- Update `_ROOT_FULL_HELP` in `mbapi`, `AGENTS.md`, and `tests/test_cli_help.py`.
- Verify: `setsid python3 -m pytest -q -k 'not e2e' </dev/null` and `./mbapi --help-full | wc -l` ≤60.

### Task 7: `agy-guard` (`/home/bs/projects/personal/agy-guard`)
- Update `usage_full` in `agy-guard`, `_ACCOUNTS_FULL_HELP` in `agy-accounts`, `AGENTS.md`, and `tests/test_cli_help.py` (preserving `-h`/`--help` pass-through on `agy` / `agy-guard` and `Exit codes: 0 success` for `tests/guard.bats`).
- Verify: `bash -n agy-guard install.sh`, `python3 -m pytest -q tests/test_cli_help.py`, `bats tests/guard.bats`, and `./agy-guard --guard-help-full | wc -l` ≤55.

### Task 8: Parallel Review & Push to `main`
- Run 7 parallel `research` subagent reviews (one per repo), fix any issues found, re-verify tests, and `--ff-only` merge + push `main` across all 7 repos.
