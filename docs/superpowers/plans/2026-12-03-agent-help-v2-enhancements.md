# Agent-Grade `--help-full` v2 Enhancements Plan

## Baseline (All 7 Repos Clean & Synced on `origin/main`)
| Repo | Branch / HEAD | Remote Status |
|---|---|---|
| `ynsr-skills` | `main` @ `f1889c5` | `== origin/main` |
| `workagent` | `main` @ `49102ea` | `== origin/main` |
| `ftpctl` | `main` @ `6109be4` | `== origin/main` |
| `lokiq` | `main` @ `14d6f73` | `== origin/main` |
| `solr-cli` | `main` @ `5a9f38e` | `== origin/main` |
| `metabase-api-cli` | `main` @ `904e8c0` | `== origin/main` |
| `agy-guard` | `main` @ `1edfe55` | `== origin/main` |

## The 6 New Hard Rules (Additive to Existing Recursive Root-Deduped Contract)

### 1. `OUTPUT:` 1-Line Shape on Read/List/Status/Query Leaves
- **Leaf-only** (`format_leaf_full`); NOT added to root/group 2–3 line command stubs.
- `HelpMeta` gains `output_shape: str = ""`.
- Leaf `--help-full` renders `OUTPUT: <shape>` on its own line immediately after `SAFETY:` when non-empty (e.g. `OUTPUT: json=[{id,name}] | csv=id,name`).
- Required on read-only data-producing leaves (`list`, `show`, `status`, `doctor`, `ls`, `stat`, `query`, `tail`, `select`, `get`, `whoami`, `verify`, etc.); omitted on pure side-effect leaves.

### 2. Actionable Recovery Hints on Non-Zero Exit Codes
- Root `CONTRACT & GOTCHAS` `Exit codes:` pairs recoverable non-zero exit codes with inline recovery commands in parentheses:
  - Example (`lokiq`): `12=login required (lokiq login <target>)`
  - Example (`ftpctl`): `5=hostkey (ssh-keyscan -p <port> <host> >> ~/.config/ftpctl/known_hosts)`
  - Example (`metabase-api-cli`): `5=auth required (mbapi login)`
  - Example (`agy-guard` / `agy-accounts`): `4=account condition (agy-guard accounts use next)` / `5=rotation halted (agy-guard accounts mark <name> ok --ack)`

### 3. Explicit `ENV:` + Precedence Line (Only Where Applicable)
- **Leaf-only** (`format_leaf_full`); NOT added to root/group 2–3 line command stubs.
- `HelpMeta` gains `env_vars: str = ""` (storing var names, e.g. `SOLR_PROFILE, SOLR_AUTH_COOKIE`).
- Leaf `--help-full` renders `ENV: <vars> (precedence: flag > env > default)` (appending `(precedence: flag > env > default)` automatically unless `env_vars` already contains `precedence:`) immediately after `SAFETY:`/`OUTPUT:` ONLY when the command reads command-specific env vars.

### 4. Idempotency Tag (`idempotent`) in Closed `SAFETY` Tag Set
- Closed 6-tag set: `{"read-only", "mutates-local", "mutates-remote", "destructive", "invokes-harness", "idempotent"}`.
- Safe-to-retry mutating commands include `idempotent` (e.g. `[mutates-local, idempotent]`). `read-only` and `idempotent` are mutually exclusive (read-only commands are implicitly idempotent and omit `idempotent`).

### 5. Hard Line & Char Budget Gates
- Root `--help-full`: `<= 120` lines, `<= 12,000` chars.
- Group `--help-full`: `<= 80` lines, `<= 6,500` chars.
- Leaf `--help-full`: `<= 55` lines, `<= 4,500` chars.
- Enforced in `verify-cli` (root `<= 120` lines, subcommand `<= 80` lines) AND in every repo's `tests/test_cli_help.py` across all visible commands.

### 6. Structured `--help-json` Introspection from the Same Catalog
- `<cli> --help-json` and `<cli> <subcmd...> --help-json` emit valid JSON on stdout (exit 0, zero ANSI escapes) from the exact same `HelpMeta`/`GroupMeta` + command tree:
  - Root: `{"name", "usage", "workflows", "commands", "contract"}`
  - Group: `{"name", "kind": "group", "summary", "usage", "workflow", "subcommands"}`
  - Leaf: `{"name", "kind": "leaf", "summary", "usage", "safety", "constraints", "output", "env", "arguments", "options", "examples"}`
- `agy-guard` uses `--guard-help-json` (preserving `-h`/`--help` pass-through to `$REAL` and `"Exit codes: 0 success"` in `--guard-help*`); `agy-accounts` supports `--help-json` at root and all 15 subcommands.
- Note on flag collision: `--help-json` is intercepted before `--` in `preprocess_help_args` / argv pre-scan so it never collides with `--json` (which controls runtime command output format).

---

## Per-Repo Implementation & Verification

### Phase 1: `ynsr-skills` (`cli-app-generator`) — Main Agent First
- `skills/cli-app-generator/SKILL.md`: add the 6 hard rules to Step 3 item 13.
- `skills/cli-app-generator/templates/verify-cli` & `templates/python-project/scripts/verify-cli`: enforce root `<= 120` lines, subcommand `<= 80` lines, check `1j` (`<cmd> --help-json` and `<cmd> "${PROBE_READ%% *}" --help-json` exit 0 + `jq -e .` + zero ANSI), update `--self-test` toy CLI.
- `templates/python-project/src/{{ name }}/cli_help.py.jinja`, `tests/unit/test_cli.py.jinja`, & `AGENTS.md.jinja`: add `idempotent`, `output_shape`, `env_vars`, `_is_group` (`click.Group | typer.core.TyperGroup`), `--help-json` renderers (`format_root_json`, `format_group_json`, `format_leaf_json`), update `AGENTS.md.jinja` and `test_cli.py.jinja`.
- `templates/python-single-file/tool.py.jinja`: add `OUTPUT:`, `ENV:`, `idempotent`, and `--help-json`.
- `templates/go/main.go.jinja` & `AGENTS.md.jinja`: add `OUTPUT:`, `ENV:`, `idempotent`, and `--help-json` at root and subcommands; update `AGENTS.md.jinja`.
- `templates/bash/src/initialize.sh`: add `OUTPUT:`, `ENV:`, `idempotent`, and `--help-json` at root and `show`/`delete`.
- Verify `bash skills/cli-app-generator/templates/verify-cli --self-test` -> 0 failures; review via existing reviewer `bc453469-b975-45fd-ab6f-bbd8340f7c06`; commit & push to `origin/main`.

### Phase 2: All 6 CLI Repos (Reuse Existing Idle Workers via `send_message`)
1. `workagent` (`0e8e1938-7687-42bb-b153-cefe338556c8`):
   - `cli_help.py` + `cli_help_catalog.py` + `cli_help_subcommands*.py` + `AGENTS.md` (<=12k chars) + `CHANGELOG.md` (+1 line) + `tests/test_cli_help.py`.
   - Verify: `uv run pytest tests/test_cli_help.py tests/test_ai_rules.py tests/test_webapp_data.py::test_specs_mirror_cli_flags -v` + `uv run pytest -q`.
2. `ftpctl` (`375cc7dd-a822-47ea-8214-70f57dd6295b`):
   - `cli_help.py` + `scripts/verify-cli` + `AGENTS.md` + `tests/test_cli_help.py`. Verify: `make check`.
3. `lokiq` (`d173263e-6a29-4536-9cf9-0b45c95cc590`):
   - `cli_help.py` + `scripts/verify-cli` + `AGENTS.md` + `tests/test_cli_help.py`. Verify: `uv run ruff check src tests`, `uv run mypy src`, `uv run pytest -q`, `scripts/verify-cli`.
4. `solr-cli` (`ea558ddd-ceda-4c68-a434-c47fc84045ef`):
   - `cli_help.py` + `AGENTS.md` + `tests/test_cli_help.py`. Verify: `uv run pytest -q`.
5. `metabase-api-cli` (`0dbe2ad0-6991-466d-b8cd-472f7cb33165`):
   - `mbapi` + `AGENTS.md` + `tests/test_cli_help.py`. Verify: `setsid python3 -m pytest -q -k 'not e2e' </dev/null`.
6. `agy-guard` (`fbd270eb-08e9-4d37-8e23-b175d1a2d57f`):
   - `agy-guard` (`--guard-help-json`) + `agy-accounts` (`--help-json` + all 15 subcommands) + `AGENTS.md` + `tests/test_cli_help.py`. Verify: `pytest -q tests/test_cli_help.py` + `bats tests/guard.bats`.

### Phase 3: Parallel Review (Reuse Existing 6 Reviewers via `send_message`), Fix, and Push
- Review each repo's `HEAD`, fix any findings, re-verify, and push `main` to `origin/main`.
