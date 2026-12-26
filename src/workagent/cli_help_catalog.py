"""Structured help catalog for workagent (workflows, panels, top-level commands)."""
from __future__ import annotations

from .cli_help import GroupMeta, HelpMeta, register_help_catalog
from .cli_help_subcommands import SUBCOMMAND_HELP_META

WORKFLOWS: tuple[tuple[str, str], ...] = (
    (
        "Issue to Release",
        "candidates --json -> start <ref> --launch --no-tty --yes -> status <ref> --json "
        "-> review <ref> --launch --no-tty -> sync <ref> --yes -> cleanup <ref> --yes -> release <repo> --yes",
    ),
    (
        "Automated Flow",
        "flow template list --json -> flow run <template> <ref> --dry-run --json "
        "-> flow run <template> <ref> --json -> flow show <flow_id> --json",
    ),
    (
        "Adopt Existing Worktree",
        "register <path> --issue <KEY> -> status <ref> --json -> adhoc <ref> --prompt \"...\" --launch",
    ),
    (
        "Watch & Fix CI / Review Comments",
        "watch --once --json -> review <ref> --launch --no-tty / sync <ref> --yes",
    ),
    (
        "Post-Release Prodtest",
        "prodtest plan <ref> --launch -> release <repo> --yes -> prodtest run <ref> --launch",
    ),
    (
        "First-Time Repo & Tracker Setup",
        "repo add --name <n> --path <p> -> tracker add <t> -> link set <t> <n> -> doctor --json",
    ),
    (
        "Chat Message Triage",
        "message add --message-id <id> ... -> message verify-jira <msg> / message draft-reply <msg>",
    ),
)

PANEL_ORDER: tuple[str, ...] = (
    "Core Lifecycle",
    "Inspection & Navigation",
    "Automation & Flows",
    "Configuration & Admin",
)

CONTRACT_GOTCHAS: tuple[tuple[str, str], ...] = (
    ("Output:", "stdout=data only; logs/errors->stderr. Pass --json or --csv to parse."),
    ("Inputs:", "Refs: issue/PR URL, OWNER/REPO#NUM, Jira key, branch, or worktree."),
    ("Precedence:", "CLI flag > WORKAGENT_* env > config.json > default."),
    ("Harness:", "Raw harness args after `--` (e.g. start PROJ-123 -- --model ...)."),
    ("Safety:", "Preview destructive ops (cleanup, release, link destroy-deleted) with --dry-run."),
    ("Help mode:", "-h/--help full; -hc/--help-compact compact (--help-json / WORKAGENT_HELP)."),
    ("Exit codes:", "0=ok | 1=error | 2=usage / WAITING_USER_RESPONSE | 130=interrupted."),
)

GROUP_META: dict[str, GroupMeta] = {
    "message": GroupMeta("Manage registered chat messages and message-grounded AI actions.", "message add -> message verify-jira / message draft-reply"),
    "message action": GroupMeta("Run message-scoped custom actions.", "message list -> message action run <label> <msg>"),
    "message flow": GroupMeta("Run message-scoped flow templates.", "message list -> message flow run <label> <msg>"),
    "artifact": GroupMeta("Store, list, read, update, and delete persistent artifacts.", "artifact add <file> -> artifact list -> artifact read <id>"),
    "schedule": GroupMeta("Manage recurring Cron/RRULE schedules.", "schedule add -> schedule list -> schedule run-due --dry-run"),
    "repo": GroupMeta("Manage registered offline repos.", "repo add -> repo list -> repo update / repo pull"),
    "tracker": GroupMeta("Manage issue trackers.", "tracker add -> link set -> tracker list"),
    "link": GroupMeta("View and manage tracker↔repo relations and worktree links.", "link list -> link set / link deactivate / link gc --dry-run"),
    "service": GroupMeta("Run the web UI as a user systemd service.", "service install -> service status -> service logs"),
    "action": GroupMeta("Manage and run custom actions.", "action list -> action run <label> <ref>"),
    "prodtest": GroupMeta("Generate and run post-release production test plans.", "prodtest plan <ref> -> release <repo> -> prodtest run <ref>"),
    "rollback": GroupMeta("Trigger and inspect branchless release rollbacks via gitsmith.", "rollback refs <repo> -> rollback apply <repo> <ref> --dry-run -> rollback status <repo>"),
    "flow": GroupMeta("Chain actions Start -> ... -> Cleanup -> Release.", "flow template list -> flow run <template> <ref> -> flow show <id>"),
    "flow template": GroupMeta("Manage flow templates.", "flow template list -> flow template add / clone / compose"),
    "pipeline": GroupMeta("Orchestrate multi-wave flows and actions across repos.", "pipeline validate -> pipeline run --detach -> pipeline show <id>"),
    "pipeline template": GroupMeta("Manage reusable pipeline templates.", "pipeline template list -> pipeline template add / update / delete"),
    "tool-bug": GroupMeta("File/auto-fix tool bugs.", "tool-bug report -> list -> auto-fix"),
    "backup": GroupMeta("Backup and restore actions + flow templates.", "backup export -> backup import --yes"),
    "config": GroupMeta("Show or update workagent configuration.", "config show --json -> config set <key> <value>"),
    "completions": GroupMeta("Print or install shell completion scripts.", "completions show bash | completions install --yes"),
}

_TOP_HELP_META: dict[str, HelpMeta] = {
    "start": HelpMeta(
        summary="Create/reuse a gitsmith worktree from an issue and launch harness.",
        panel="Core Lifecycle",
        safety=("mutates-local", "invokes-harness"),
        required="<ref> (key, URL, OWNER/REPO#NUM, or number)",
        key_flags="--repo, --base, --launch/-L, --terminal, --no-tty, --dry-run, --yes, --json, --plan",
        constraints="--launch and --terminal are mutually exclusive; non-default --base reuses branch.",
        examples=(
            "workagent start PROJ-123 --repo svc --launch --no-tty --yes",
            "workagent start OWNER/REPO#22 --dry-run --json",
        ),
        env_vars="WORKAGENT_ALWAYS_JUDGE, WORKAGENT_MAX_RETRIES, WORKAGENT_GMD_TIMEOUT_S, WORKAGENT_GMD_PROFILE, WORKAGENT_GMD_RETRIES, WORKAGENT_CONFIG_DIR",
    ),
    "review": HelpMeta(
        summary="Create/reuse a worktree from a PR/MR and launch review.",
        panel="Core Lifecycle",
        safety=("mutates-local", "invokes-harness"),
        required="none (optional <ref>; pick if omitted on TTY)",
        key_flags="--repo, --launch/-L, --terminal, --no-tty, --dry-run, --yes, --json, --harness, --acp",
        constraints="--launch and --terminal mutually exclusive; non-TTY needs <ref>.",
        examples=(
            "workagent review https://github.com/OWNER/REPO/pull/33 --launch --no-tty",
            "workagent review PROJ-123 --dry-run --json",
        ),
        env_vars="WORKAGENT_ALWAYS_JUDGE, WORKAGENT_MAX_RETRIES, WORKAGENT_GMD_TIMEOUT_S, WORKAGENT_GMD_PROFILE, WORKAGENT_GMD_RETRIES, WORKAGENT_CONFIG_DIR",
    ),
    "quick-review": HelpMeta(
        summary="Fast single-turn read-only review of spec+plan or task diff.",
        panel="Core Lifecycle",
        safety=("read-only", "invokes-harness"),
        key_flags="--type, --files, --diff, --spec, --harness, --model, --mode, --fail-on-changes, --dry-run, --json",
        constraints="Inline bundle with tool/MCP loops disabled; spec-plan needs --files, task needs --diff or --files.",
        examples=(
            "workagent quick-review --type spec-plan --files spec.md plan.md --json",
            "workagent quick-review --type task --diff HEAD~1..HEAD --spec plan.md --json",
        ),
        output_shape="json={verdict,summary,contradictions,blockers,suggestions,harness,elapsed_ms}",
        env_vars="WORKAGENT_QUICK_REVIEW_HARNESS, WORKAGENT_QUICK_REVIEW_MODEL, WORKAGENT_QUICK_REVIEW_EFFORT, WORKAGENT_QUICK_REVIEW_GMD_MODE, WORKAGENT_QUICK_REVIEW_TIMEOUT_S, WORKAGENT_QUICK_REVIEW_MAX_BYTES",
    ),
    "sync": HelpMeta(
        summary="Bring a worktree branch up to date with its base branch.",
        panel="Core Lifecycle",
        safety=("mutates-local", "mutates-remote", "idempotent"),
        required="none (optional <ref>; interactive pick on TTY)",
        key_flags="-m/--merge, --rebase, --harness, --yes, --dry-run, --json",
        constraints="-m/--merge and --rebase are mutually exclusive; dirty worktrees abort with exit 1.",
        examples=(
            "workagent sync PROJ-123 --yes --json",
            "workagent sync PROJ-123 --merge --dry-run --json",
        ),
        env_vars="WORKAGENT_ALWAYS_JUDGE, WORKAGENT_MAX_RETRIES, WORKAGENT_GMD_TIMEOUT_S, WORKAGENT_GMD_PROFILE, WORKAGENT_GMD_RETRIES, WORKAGENT_CONFIG_DIR",
    ),
    "cleanup": HelpMeta(
        summary="Close issue and remove worktree, local branch, and PR/MR.",
        panel="Core Lifecycle",
        safety=("destructive", "mutates-local", "mutates-remote", "invokes-harness"),
        required="none (optional <ref>; pick on TTY)",
        key_flags="--force, --yes, --dry-run, --json, --merged, --released, --hard-delete, --no-run-tests, --no-auto-sync, --no-auto-fix-tests",
        constraints="Irreversible; preview with --dry-run. Recovery options default on for single-worktree runs (opt-out with --no-*).",
        examples=(
            "workagent cleanup PROJ-123 --dry-run --json",
            "workagent cleanup OWNER/REPO#22 --no-run-tests --yes",
        ),
    ),
    "release": HelpMeta(
        summary="Ship default branch to release via pinned-SHA FF-only MR merge.",
        panel="Core Lifecycle",
        safety=("mutates-remote",),
        required="<repo>",
        key_flags="--yes, --dry-run, --json, --checks, --diff, --ci-timeout, --run-prodtest, --deploy-timeout, --no-status",
        constraints="FF-only (never squash); preview with --dry-run or --checks/--diff before --yes.",
        examples=(
            "workagent release my-service --dry-run --json",
            "workagent release my-service --yes --json",
        ),
    ),
    "watch": HelpMeta(
        summary="Watch active worktrees for failing CI or unresolved PR review comments.",
        panel="Core Lifecycle",
        safety=("read-only", "invokes-harness"),
        key_flags="--once, --dry-run, --interval, --repo, --json",
        constraints="Use --once --json in scripts/agents so it exits instead of polling forever.",
        examples=("workagent watch --once --json", "workagent watch --once --dry-run"),
    ),
    "orchestrate": HelpMeta(
        summary="Launch a conversational multi-worktree orchestrator session.",
        panel="Core Lifecycle",
        safety=("invokes-harness",),
        key_flags="--repo, --prompt, --launch, --terminal, --harness, --acp, --run-mode",
        constraints="--launch and --terminal are mutually exclusive.",
        examples=("workagent orchestrate --repo my-service --prompt 'Triage open PRs' --launch",),
    ),
    "status": HelpMeta(
        summary="Show linked issue↔PR↔worktree state.",
        panel="Inspection & Navigation",
        safety=("read-only",),
        key_flags="<ref>, --worktree, --refresh-pr, --json, --csv",
        constraints="Uses cached PR state unless --refresh-pr is set; pass --json or --csv for parsing.",
        examples=("workagent status --json", "workagent status PROJ-123 --refresh-pr --json"),
        output_shape="json=[{key,branch,worktree,pr_url,ci_status}] | csv=key,branch,...",
        env_vars="WORKAGENT_STATUS_TTL_SECONDS, WORKAGENT_STATUS_OPEN_TTL_SECONDS, WORKAGENT_CI_TTL_SECONDS, WORKAGENT_CI_RUNNING_TTL_SECONDS, WORKAGENT_CONFIG_DIR",
    ),
    "candidates": HelpMeta(
        summary="List unlinked open PR/MRs and my recent issues.",
        panel="Inspection & Navigation",
        safety=("read-only",),
        key_flags="--json, --csv, --reset-cache, --issues-days, --issues-scope",
        constraints="Pass --json or --csv for machine parsing.",
        examples=("workagent candidates --json", "workagent candidates --issues-days 30 --csv"),
        output_shape="json={prs:[...],issues:[...]} | csv=kind,key,title,...",
        env_vars="WORKAGENT_PRS_CACHE_TTL_SECONDS, WORKAGENT_PRS_CACHE_SWR_SECONDS, WORKAGENT_CONFIG_DIR",
    ),
    "cd": HelpMeta(
        summary="Print the linked worktree root path for a ref.",
        panel="Inspection & Navigation",
        safety=("read-only",),
        required="<ref>",
        key_flags="--json",
        constraints="Stdout contains only the path (or JSON).",
        examples=("workagent cd PROJ-123", "workagent cd PROJ-123 --json"),
        output_shape="stdout=<worktree_path> | json={path}",
    ),
    "open": HelpMeta(
        summary="Open the linked worktree directory in the OS file manager.",
        panel="Inspection & Navigation",
        safety=("read-only",),
        required="<ref>",
        constraints="Requires a desktop session.",
        examples=("workagent open PROJ-123",),
    ),
    "register": HelpMeta(
        summary="Adopt an existing unregistered git worktree as a workagent link.",
        panel="Inspection & Navigation",
        safety=("mutates-local", "idempotent"),
        required="<path>",
        key_flags="--key, --issue, --repo, --yes, --json",
        constraints="Path must be a linked git worktree, not the main checkout.",
        examples=("workagent register ~/worktrees/my-service/feat/PROJ-123--fix --issue PROJ-123 --yes --json",),
    ),
    "fix-ci": HelpMeta(
        summary="Wait for CI on the worktree's PR/MR and run the Fix CI prompt if it failed.",
        panel="Core Lifecycle",
        safety=("mutates-local", "invokes-harness"),
        required="<ref>",
        key_flags="--ci-timeout, --launch, --terminal, --acp, --harness, --dry-run",
        constraints="Skips (exit 0) when CI is green, absent, or no PR; exit 1 on CI timeout.",
        examples=("workagent fix-ci PROJ-123 --launch --ci-timeout 15m",),
    ),
    "adhoc": HelpMeta(
        summary="Run an adhoc prompt on one or more linked worktrees sequentially.",
        panel="Automation & Flows",
        safety=("mutates-local", "invokes-harness"),
        required="<refs>",
        key_flags="--prompt, --launch, --terminal, --harness, --acp, --run-mode, --continue-run",
        constraints="--launch and --terminal are mutually exclusive.",
        examples=("workagent adhoc PROJ-123 --prompt 'Run pytest and summarize failures' --launch",),
    ),
    "notify": HelpMeta(
        summary="Send a notification to an orchestrator or worker harness session URI.",
        panel="Automation & Flows",
        safety=("mutates-local", "invokes-harness"),
        required="none (URI or WORKAGENT_ORCHESTRATOR_URI; --message/--file/stdin)",
        key_flags="--uri, --message/-m, --file/-f, --source, --event, --detach, --dry-run, --json",
        examples=("workagent notify omp://session/s1 --message 'Need review' --json",),
        env_vars="WORKAGENT_ORCHESTRATOR_URI, WORKAGENT_WORKER_NOTIFY_MAX, WORKAGENT_WORKER_NOTIFY_COOLDOWN_S",
    ),
    "doctor": HelpMeta(
        summary="Check install sync and external tool availability.",
        panel="Inspection & Navigation",
        safety=("read-only",),
        key_flags="--json",
        constraints="Exits 1 if install receipt is stale or missing.",
        examples=("workagent doctor", "workagent doctor --json"),
        output_shape="json={ok,install_sync,tools:{...}}",
    ),
    "migrate": HelpMeta(
        summary="One-shot idempotent migration from legacy JSON files to state.db.",
        panel="Configuration & Admin",
        safety=("mutates-local", "idempotent"),
        key_flags="--json",
        constraints="Safe to re-run (no-op once migrated).",
        examples=("workagent migrate --json",),
        env_vars="WORKAGENT_CONFIG_DIR",
    ),
    "serve": HelpMeta(
        summary="Start the local web UI server.",
        panel="Configuration & Admin",
        safety=("read-only",),
        key_flags="--host, --port, --static-dir, --allowed-host",
        constraints="Requires web extra + built web/dist; non-loopback --host is unauthenticated.",
        examples=("workagent serve --host 127.0.0.1 --port 3344",),
    ),
}

HELP_META: dict[str, HelpMeta] = {**_TOP_HELP_META, **SUBCOMMAND_HELP_META}


def init_catalog() -> None:
    """Register workagent's complete help catalog with cli_help."""
    register_help_catalog(
        workflows=WORKFLOWS,
        panel_order=PANEL_ORDER,
        contract_gotchas=CONTRACT_GOTCHAS,
        group_meta=GROUP_META,
        help_meta=HELP_META,
    )
