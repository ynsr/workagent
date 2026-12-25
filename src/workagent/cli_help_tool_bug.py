"""Help catalog entries for `workagent tool-bug` subcommands (#367)."""
from __future__ import annotations

from .cli_help import HelpMeta

TOOL_BUG_SUBCOMMAND_HELP_META: dict[str, HelpMeta] = {
    "tool-bug report": HelpMeta(
        summary="Validate, mask, deduplicate, file, and optionally auto-fix a tool bug.",
        panel="Automation",
        safety=("mutates-local", "mutates-remote", "invokes-harness"),
        required="--tool, --title, --fingerprint, --root-cause",
        key_flags="--category, --confidence, --command, --exit-code, --log-file, --pipeline-id, --item-id, --issue-url, --auto-fix/--no-auto-fix, --dry-run, --json",
        constraints="Only high-confidence tool_bug reports file to GitHub; auto-fix blocks recursion and forbids release steps.",
        examples=(
            "workagent tool-bug report --tool gitsmith --title 'Crash' --fingerprint gitsmith:wt:err --root-cause 'Bad ref' --dry-run --json",
        ),
        env_vars="WORKAGENT_AUTO_FIX_BUG_ID, WORKAGENT_PARENT_RUN_ID",
    ),
    "tool-bug list": HelpMeta(
        summary="List recorded tool-bug reports.",
        panel="Automation",
        safety=("read-only",),
        required="",
        key_flags="--pipeline-id, --tool, --status, --limit, --json",
        examples=("workagent tool-bug list --pipeline-id pipe_abcd --json",),
        output_shape="json={tool_bugs:[...],count:N}",
    ),
    "tool-bug show": HelpMeta(
        summary="Show details for a single tool-bug report.",
        panel="Automation",
        safety=("read-only",),
        required="<bug_id>",
        key_flags="--json",
        examples=("workagent tool-bug show bug_abc123def456 --json",),
        output_shape="json={tool_bug:{...}}",
    ),
    "tool-bug auto-fix": HelpMeta(
        summary="Trigger a guarded, PR-only auto-fix flow for a tool bug.",
        panel="Automation",
        safety=("mutates-local", "invokes-harness"),
        required="<bug_id>",
        key_flags="--template, --dry-run, --json",
        constraints="Enforces recursion block, allowlist, duplicate check, concurrency cap, and forbids release steps.",
        examples=("workagent tool-bug auto-fix bug_abc123def456 --dry-run --json",),
    ),
}
