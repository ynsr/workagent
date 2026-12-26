"""Arg specs + validation/argv builders (from webapp.py).

Leaf module: stdlib + pydantic only. Imported by webapp (endpoints) and
web_runs (registry summaries).
"""
from __future__ import annotations

import sys
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

# ── command inventory (mirrors web/FEATURE_INVENTORY.md) ──────────────
# subcommand → {confirm: destructive?, force flag?, target key builder}
def _message_key(args: list[str]) -> str:
    """Target key for `message` runs: per-(subcommand, ref) so concurrent

    message runs never collide on "config" (registry 409s on duplicate
    target). Plain row CRUD (add/list) keeps the shared "config" key;
    agent-spawning runs + show/update/remove key on the message ref
    (`message:<ref>`, `message:action:<ref>`, `message:flow:<ref>` — the
    API_CONTRACT §messages shape, one live run per message).
    """
    if not args:
        return "config"
    sub = args[0]
    if sub in ("action", "flow"):
        return f"message:{sub}:{_nth_positional(args[1:], 2, VAL_FLAGS['message ' + sub + ' run'])}"
    vals = {"custom-prompt": VAL_FLAGS["message custom-prompt"],
            "verify-jira": VAL_FLAGS["message verify-jira"],
            "draft-reply": VAL_FLAGS["message draft-reply"],
            "resume": VAL_FLAGS["message resume"],
            "show": (), "update": VAL_FLAGS["message update"],
            "remove": ()}.get(sub)
    if vals is None:
        return "config"
    return f"message:{_first_positional(args[1:], vals)}"


def _orchestrate_key(args: list[str]) -> str:
    """Target key for `orchestrate` runs: per (repo set, prompt hash).

    A constant key would 409 a second orchestrator even for disjoint repo
    sets; like `adhoc:<prompt>` this keys concurrent runs by their actual
    target so disjoint orchestrators don't serialize. The prompt hash is
    truncated to keep the 409 message readable.
    """
    repos: list[str] = []
    for i, a in enumerate(args):
        if a == "--repo" and i + 1 < len(args):
            repos.append(args[i + 1])
        elif a.startswith("--repo="):
            repos.append(a.split("=", 1)[1])
    prompt = ""
    for i, a in enumerate(args):
        if a == "--prompt" and i + 1 < len(args):
            prompt = args[i + 1]
            break
        if a.startswith("--prompt="):
            prompt = a.split("=", 1)[1]
            break
    import hashlib as _hashlib
    scope = ",".join(sorted(r for r in repos if r)) or "all"
    digest = _hashlib.sha1(prompt.encode()).hexdigest()[:12] if prompt else "noprompt"
    return f"orchestrate:{scope}:{digest}"

SPECS: dict[str, dict[str, Any]] = {
    "start": {"confirm": False, "force": False, "key": "start"},
    "review": {"confirm": False, "force": False,
               "key": lambda args: f"review:{_first_positional(args, VAL_FLAGS['review'])}"},
    "cleanup": {"confirm": True, "force": True,
                "key": lambda args: "cleanup:all" if "--merged" in args
                else f"cleanup:{_first_positional(args)}"},
    "release": {"confirm": True, "force": True,
                "key": lambda args: f"release:{_first_positional(args, VAL_FLAGS['release'])}"},
    "install": {"confirm": True, "force": False,
                "key": lambda args: f"install:{_first_positional(args, VAL_FLAGS['install'])}"},
    "rollback": {
        "confirm": False,
        "force": False,
        "confirm_subs": ("apply",),
        "key": lambda args: (
            f"rollback:{_first_positional(args[1:], VAL_FLAGS['rollback apply'])}"
            if args[:1] == ["apply"] else "rollback:read"
        ),
    },
    "sync": {"confirm": True, "force": False,
             "key": lambda args: f"sync:{_first_positional(args, VAL_FLAGS['sync'])}"},
    "open": {"confirm": False, "force": False,
             "key": lambda args: f"open:{_first_positional(args)}"},
    "register": {"confirm": False, "force": True,
                 "key": lambda args: f"register:{_first_positional(args, VAL_FLAGS['register'])}"},
    "repo": {"confirm": False, "force": True,
             "key": lambda args: (f"repo:pull:{_first_positional(args[1:])}"
                                  if args[:1] == ["pull"] else "config")},
    "link": {"confirm": False, "force": False, "confirm_subs": ("destroy-deleted", "prune-worktrees"),
             "key": lambda args: ("link:" + args[0]
                                  if args[:1] in (["destroy-deleted"], ["purge-orphans"], ["prune-worktrees"])
                                  else "config")},
    "tracker": {"confirm": False, "force": False, "key": "config"},
    "action": {"confirm": False, "force": False, "confirm_subs": ("run", "delete"),
               "key": lambda args: "suggest-icon:action" if args[:1] == ["suggest-icon"] else (f"action:{_first_positional(args, VAL_FLAGS['action run'])}:{_first_positional(args[1:], VAL_FLAGS['action run'])}" if args[:1] == ["run"] else "config")},
    "flow": {"confirm": False, "force": False, "confirm_subs": ("run", "delete"),
             "key": lambda args: "suggest-icon:flow" if args[:2] == ["template", "suggest-icon"] else (_flow_run_key(args) if args[:1] == ["run"] else "config")},
    "message": {"confirm": False, "force": False, "confirm_subs": ("remove", "custom-prompt", "verify-jira", "draft-reply", "resume", "run"),
                "key": _message_key},
    "backup": {"confirm": False, "force": False, "confirm_subs": ("import",),
               "key": "config"},
    "prodtest": {"confirm": False, "force": False,
                 "confirm_subs": ("delete", "cleanup"),
                 "key": lambda args: "prodtest:cleanup" if args[:1] == ["cleanup"]
                 else ("prodtest:sync" if args[:1] == ["sync"]
                 else (f"prodtest:{_first_positional(args[1:], VAL_FLAGS['prodtest plan'])}" if args[:1] == ["plan"]
                       else (f"prodtest:release:{_flag_value(args[1:], '--repo')}" if args[:1] == ["run"] and _flag_value(args[1:], "--repo")
                             else (f"prodtest:{_first_positional(args[1:], VAL_FLAGS['prodtest run'])}" if args[:1] == ["run"] else "config"))))},
    "adhoc": {"confirm": True, "force": False,
              "key": lambda args: f"adhoc:{_first_positional(args, VAL_FLAGS['adhoc'])}"},
    "fix-ci": {"confirm": True, "force": False,
               "key": lambda args: f"fix-ci:{_first_positional(args, VAL_FLAGS['fix-ci'])}"},
    "orchestrate": {"confirm": True, "force": False, "key": _orchestrate_key},
    "config": {"confirm": False, "force": False, "key": "config"},
    "watch": {"confirm": False, "force": False, "key": "watch"},
    "schedule": {"confirm": False, "force": False, "confirm_subs": ("run-due",),
                 "key": lambda args: "schedule:run-due" if args[:1] == ["run-due"] else "config"},
}

BOOL_FLAGS: dict[str, tuple[str, ...]] = {
    "start": ("-L", "--no-tty", "--launch", "--terminal", "--acp", "--dry-run",
              "--yes", "--json", "--no-status", "--no-review", "--plan", "--register-only"),
    "review": ("-L", "--no-tty", "--launch", "--terminal", "--acp", "--dry-run",
               "--yes", "--json", "--fix-comments", "--then-fix-comments", "--use-review-session", "--no-status"),
    "cleanup": ("--force", "--yes", "--dry-run", "--json", "--merged", "--released", "--no-squash", "--hard-delete", "--merge-only", "--create-prodtest", "--run-tests", "--no-run-tests", "--auto-sync", "--no-auto-sync", "--auto-fix-tests", "--no-auto-fix-tests", "--acp"),
    "release": ("--yes", "--dry-run", "--json", "--no-status", "--acp", "--run-prodtest", "--no-run-prodtest", "--skip-version-gate"),
    "install": ("--no-pull", "--dry-run", "--yes", "-y", "--json"),
    "rollback": (),
    "rollback apply": ("--raw", "--wait", "--no-wait", "--dry-run", "--yes", "-y", "--json"),
    "rollback refs": ("--json",),
    "rollback status": ("--json",),
    "open": (),
    "sync": ("-m", "--merge", "--rebase", "--yes", "--force",
             "-y", "--dry-run", "--json", "--acp", "--no-auto-register"),
    "register": ("--yes", "-y", "--force", "--json"),
    "repo add": ("--json", "--fetch", "--no-fetch"),
    "repo list": ("--json", "--csv"),
    "repo pull": ("--json",),
    "repo remove": ("--json", "--force"),
    "repo update": ("--json", "--auto-fix-ci", "--no-auto-fix-ci", "--auto-fix-reviews", "--no-auto-fix-reviews"),
    "link set": ("--json",),
    "link remove": ("--json", "--hard-delete"),
    "link deactivate": ("--json",),
    "link reactivate": ("--json",),
    "link undelete": ("--json",),
    "link gc": ("--dry-run", "--json"),
    "link purge-orphans": ("--dry-run", "--json"),
    "link prune-worktrees": ("--dry-run", "--force", "--yes", "--json"),
    "link destroy-deleted": ("--all", "--dry-run", "--json", "--yes"),
    "link list": ("--worktree", "--refresh-pr", "--json", "--csv", "--include-deleted"),
    "tracker add": ("--json", "--fetch", "--no-fetch"),
    "tracker update": ("--json", "--fetch", "--no-fetch", "--enable", "--disable"),
    "tracker remove": ("--json",),
    "tracker list": ("--json", "--csv"),
    "action add": ("--json", "--yes", "--protected", "--no-protected",
                   "--dedicated-top-bar", "--no-dedicated-top-bar",
                   "--dedicated-overlay", "--no-dedicated-overlay",
                   "--run-immediately", "--no-run-immediately"),
    "action list": ("--json", "--csv"),
    "action show": ("--json",),
    "action run": ("--launch", "--terminal", "--acp", "--dry-run", "--yes", "--json", "--no-auto-register"),
    "action suggest-icon": ("--yes", "--json"),
    "action update": ("--json", "--yes", "--protected", "--no-protected",
                      "--dedicated-top-bar", "--no-dedicated-top-bar",
                      "--dedicated-overlay", "--no-dedicated-overlay",
                      "--run-immediately", "--no-run-immediately"),
    "action delete": ("--yes", "--json"),
    "flow": (),
    "flow template": (),
    "flow template add": ("--json", "--yes", "--protected", "--no-protected",
                          "--dedicated-top-bar", "--no-dedicated-top-bar",
                          "--dedicated-overlay", "--no-dedicated-overlay",
                          "--run-immediately", "--no-run-immediately"),
    "flow template list": ("--json", "--csv"),
    "flow template show": ("--json",),
    "flow template update": ("--json", "--yes", "--protected", "--no-protected",
                             "--dedicated-top-bar", "--no-dedicated-top-bar",
                             "--dedicated-overlay", "--no-dedicated-overlay",
                             "--run-immediately", "--no-run-immediately"),
    "flow template clone": ("--json", "--yes"),
    "flow template compose": ("--json", "--yes"),
    "flow template delete": ("--yes", "--json"),
    "flow template suggest-icon": ("--yes", "--json"),
    "flow list": ("--json", "--csv"),
    "flow show": ("--json",),
    "flow schema": ("--json",),
    "flow run": ("--dry-run", "--json", "--acp", "--no-auto-register", "--fresh-retry", "--mark-step-done"),
    "backup export": ("--json",),
    "backup import": ("--yes", "--json"),
    "backup run-scheduled": ("--json",),
    "prodtest": (),
    "prodtest plan": ("--update", "-L", "--launch", "--terminal", "--acp", "--no-tty", "--dry-run", "--yes", "--json"),
    "prodtest run": ("--skip-version-gate", "-L", "--launch", "--terminal", "--acp", "--no-tty", "--dry-run", "--yes", "--json"),
    "prodtest list": ("--json",),
    "prodtest status": ("--json",),
    "prodtest delete": ("--json",),
    "prodtest cleanup": ("--json", "--yes", "--dry-run"),
    "prodtest sync": ("--local-only", "--json"),
    "fix-ci": ("--launch", "-L", "--terminal", "--acp", "--dry-run", "--yes", "--json"),
    "adhoc": ("--launch", "--terminal", "--acp", "--follow-up", "--dry-run", "--yes", "--json", "--no-auto-register"),
    "orchestrate": ("--acp", "--launch", "--terminal", "--dry-run", "--yes", "--json"),
    "message add": ("--fetch", "--json",),
    "message list": ("--json", "--csv"),
    "message show": ("--json",),
    "message update": ("--json",),
    "message remove": ("--yes", "--json"),
    "message custom-prompt": ("--launch", "--terminal", "--acp", "--dry-run", "--yes", "--json"),
    "message verify-jira": ("--launch", "--terminal", "--acp", "--dry-run", "--yes", "--json"),
    "message draft-reply": ("--launch", "--terminal", "--acp", "--dry-run", "--yes", "--json"),
    "message resume": ("--launch", "--terminal", "--acp", "--dry-run", "--yes", "--json"),
    "message action run": ("--launch", "--terminal", "--acp", "--dry-run", "--yes", "--json"),
    "message flow run": ("--dry-run", "--yes", "--json", "--acp"),
    "message": (),
    "message action": (),
    "message flow": (),
    "config": (),
    "config show": ("--json",),
    "config set": ("--json",),
    "watch": ("--once", "--dry-run", "--json"),
    "schedule": (),
    "schedule list": ("--json", "--csv"),
    "schedule add": ("--enabled", "--disabled", "--json"),
    "schedule update": ("--enabled", "--disabled", "--json"),
    "schedule remove": ("--json",),
    "schedule run-due": ("--dry-run", "--json"),
}
VAL_FLAGS: dict[str, tuple[str, ...]] = {
    "adhoc": ("--prompt", "--harness", "--run-mode", "--model", "--effort", "--extra-prompt", "--session-file", "--env-file", "--continue-run"),
    "cleanup": ("--test-timeout", "--max-sync-retries", "--max-fix-retries", "--ci-timeout", "--harness", "--model", "--effort", "--run-mode", "--env-file", "--extra-prompt"),
    "fix-ci": ("--ci-timeout", "--harness", "--run-mode", "--model", "--effort", "--extra-prompt", "--session-file", "--env-file"),
    "orchestrate": ("--repo", "--prompt", "--harness", "--run-mode", "--model", "--effort", "--extra-prompt", "--env-file", "--session-file", "--continue-run"),
    "prodtest": (),
    "prodtest plan": ("--harness", "--run-mode", "--model", "--effort", "--session-file", "--env-file", "--extra-prompt"),
    "prodtest run": ("--repo", "--release-sha", "--old-tip", "--mr-url", "--deploy-timeout", "--fix-mode", "--run-dir", "--harness", "--run-mode", "--model", "--effort", "--session-file", "--env-file", "--extra-prompt"),
    "prodtest sync": ("--repo",),
    "start": ("--repo", "--depth", "--base", "--harness", "--run-mode", "--model", "--effort", "--session-file", "--env-file", "--extra-prompt", "--related-repo"),
    "review": ("--repo", "--depth", "--harness", "--run-mode", "--model", "--effort", "--session-file", "--env-file", "--extra-prompt"),
    "sync": ("--session-file", "--env-file", "--extra-prompt", "--harness", "--run-mode", "--model", "--effort"),
    "register": ("--key", "--issue", "--repo"),
    "release": ("--checks", "--diff", "--pre-release-timeout", "--ci-timeout", "--env-file", "--action", "--run-mode", "--extra-prompt", "--harness", "--model", "--effort", "--prodtest-fix-mode", "--deploy-timeout"),
    "install": ("--timeout", "--env-file"),
    "rollback": (),
    "rollback apply": ("--var", "--workflow", "--remote", "--provider", "--kind", "--timeout"),
    "rollback refs": ("--kind", "--limit", "--provider"),
    "rollback status": ("--var", "--limit", "--remote", "--provider"),
    "repo add": ("--name", "--path", "--tracker", "--release-branch", "--pre-release", "--install-cmd"),
    "repo pull": (),
    "repo update": ("--default-branch", "--release-branch", "--pre-release", "--install-cmd", "--overlay-buttons", "--ci-ignore", "--rollback-var", "--rollback-workflow", "--rollback-ref-kind"),
    "link remove": ("--repo",),
    "link prune-worktrees": ("--repo", "--min-age-days"),
    "tracker add": ("--vendor", "--remote-url"),
    "tracker update": ("--vendor", "--remote-url"),
    "action add": ("--name", "--label", "--icon", "--prompt", "--pre-execution", "--post-execution", "--default-options", "--sort-order", "--category"),
    "action update": ("--name", "--icon", "--prompt", "--pre-execution", "--post-execution", "--default-options", "--new-label", "--sort-order", "--category"),
    "action run": ("--harness", "--run-mode", "--model", "--effort", "--extra-prompt", "--env-file", "--session-file"),
    "action suggest-icon": ("--name", "--label", "--prompt", "--pre-execution", "--post-execution", "--used-icons", "--harness"),
    "flow template add": ("--name", "--label", "--icon", "--steps", "--pre-execution", "--post-execution", "--sort-order", "--category", "--harness", "--model", "--effort"),
    "flow template update": ("--name", "--icon", "--steps", "--pre-execution", "--post-execution", "--new-label", "--sort-order", "--category", "--harness", "--model", "--effort"),
    "flow template clone": ("--name", "--label"),
    "flow template compose": ("--from", "--name"),
    "flow template suggest-icon": ("--name", "--label", "--steps", "--pre-execution", "--post-execution", "--used-icons", "--harness"),
    "flow list": ("--worktree",),
    "flow run": ("--resume", "--from-step", "--steps", "--harness", "--run-mode", "--model", "--effort", "--prompt", "--notify-orchestrator", "--notify-on", "--step-timeout"),
    "backup export": ("--path",),
    "backup import": (),
    "backup run-scheduled": ("--keep",),
    "message add": ("--message-id", "--thread-id", "--app", "--sender", "--content", "--ts", "--repo", "--related-repo", "--worktree"),
    "message list": ("--thread",),
    "message custom-prompt": ("--prompt", "--ref", "--repo", "--harness", "--run-mode", "--model", "--effort", "--extra-prompt", "--env-file", "--session-file", "--continue-run"),
    "message verify-jira": ("--prompt", "--ref", "--repo", "--harness", "--run-mode", "--model", "--effort", "--continue-run"),
    "message draft-reply": ("--ref", "--repo", "--harness", "--run-mode", "--model", "--effort", "--extra-prompt", "--env-file", "--session-file", "--continue-run"),
    "message resume": ("--run", "--prompt", "--run-mode", "--harness", "--model", "--effort"),
    "message update": ("--thread-id", "--sender", "--content", "--ts", "--repo", "--related-repo", "--worktree"),
    "message action run": ("--ref", "--repo", "--harness", "--run-mode", "--model", "--effort", "--extra-prompt", "--env-file", "--session-file"),
    "message flow run": ("--ref", "--repo", "--harness", "--run-mode", "--model", "--effort"),
    "message": (),
    "config": (),
    "config show": (),
    "config set": (),
    "watch": ("--interval", "--repo"),
    "schedule": (),
    "schedule list": (),
    "schedule add": ("--name", "--cron", "--target-kind", "--target-label", "--timezone", "--args"),
    "schedule update": ("--name", "--cron", "--target-kind", "--target-label", "--timezone", "--args"),
    "schedule remove": (),
    "schedule run-due": (),
}
SUBCOMMANDS: dict[str, set[str]] = {"repo": {"add", "list", "pull", "remove", "update"},
                                    "link": {"list", "set", "remove", "deactivate", "reactivate", "undelete", "destroy-deleted", "prune-worktrees"},
                                    "tracker": {"add", "list", "remove", "update"},
                                    "action": {"add", "list", "show", "run", "update", "delete", "suggest-icon"},
                                    "flow": {"template", "list", "show", "run"},
                                    "backup": {"export", "import", "run-scheduled"},
                                    "message": {"add", "list", "show", "update", "remove", "custom-prompt", "verify-jira", "draft-reply", "resume", "action", "flow"},
                                    "prodtest": {"plan", "run", "list", "status", "delete", "cleanup"},
                                    "config": {"show", "set"},
                                    "schedule": {"add", "list", "update", "remove", "run-due"},
                                    "rollback": {"apply", "refs", "status"}}
TEMPLATE_SUBCOMMANDS: set[str] = {"add", "list", "show", "update", "clone", "compose", "delete", "suggest-icon"}
def _needs_confirm(command: str, args: list[str]) -> bool:
    """True when the (sub)command needs confirm:true (destructive only).

    Plain SPECS confirm covers whole commands (cleanup/sync/start/review);
    action/flow narrow it via confirm_subs to run/delete (add/update/list/
    show are plain row writes — the inventory marks them
    non-destructive). Nested flow template CRUD nests two deep
    (["template", "add", ...]) so the second token decides. Message
    action/flow runs nest two deep (["action", "run", ...]); the bare
    "run" token in confirm_subs matches them. Message adhoc/validate run an
    agent, so they need confirm (message add/list/show/update/remove stay
    non-destructive reads/plain row writes).
    """
    spec = SPECS[command]
    if "--dry-run" in args:
        return False
    subs = spec.get("confirm_subs")
    if not subs:
        return bool(spec.get("confirm"))
    if command == "message":
        _legacy_msg = {"adhoc": "custom-prompt", "validate": "verify-jira"}
        for idx, tok in enumerate(args):
            if tok not in ("-v", "--verbose"):
                if tok in _legacy_msg:
                    args[idx] = _legacy_msg[tok]
                break
    rest = [a for a in args if a not in ("-v", "--verbose")]
    if command == "flow" and rest[:1] == ["template"]:
        sub = rest[1] if len(rest) > 1 else ""
        return sub in ("delete", "run")
    if command == "message" and rest[:1] in (["action"], ["flow"]):
        sub = rest[1] if len(rest) > 1 else ""
        return sub in subs
    sub = rest[0] if rest else ""
    return sub in subs



def _flow_run_key(args: list[str]) -> str:
    """Concurrency key for `flow run` (resumes key by flow id, fresh by template:ref)."""
    vals = VAL_FLAGS["flow run"]
    for i, a in enumerate(args):
        if a == "--resume" and i + 1 < len(args):
            return f"flow:resume:{args[i + 1]}"
        if a.startswith("--resume="):
            return f"flow:resume:{a.split('=', 1)[1]}"
    return f"flow:{_nth_positional(args, 1, vals)}:{_nth_positional(args, 2, vals)}"


def _flag_value(args: list[str], flag: str) -> str:
    for i, a in enumerate(args):
        if a == flag and i + 1 < len(args):
            return args[i + 1]
        if a.startswith(flag + "="):
            return a.split("=", 1)[1]
    return ""


def _first_positional(args: list[str], vals: tuple[str, ...] = ()) -> str:
    skip_next = False
    for a in args:
        if skip_next:
            skip_next = False
            continue
        if a in vals:
            skip_next = True
            continue
        if a.startswith("--") and "=" in a:
            name = a.split("=", 1)[0]
            if name in vals:
                continue
        if not a.startswith("-"):
            return a
    return ""


def _nth_positional(args: list[str], n: int, vals: tuple[str, ...] = ()) -> str:
    """nth positional of *args* skipping val-flag values (0-based)."""
    skip_next = False
    found = 0
    for a in args:
        if skip_next:
            skip_next = False
            continue
        if a in vals:
            skip_next = True
            continue
        if a.startswith("--") and "=" in a:
            name = a.split("=", 1)[0]
            if name in vals:
                continue
        if not a.startswith("-"):
            if found == n:
                return a
            found += 1
    return ""

class ApiError(Exception):
    def __init__(self, code: str, message: str, status: int):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


class RunIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    command: str
    args: list[str] = Field(default_factory=list)
    confirm: bool = False
    force: bool = False


def _sub_of(command: str, args: list[str]) -> str:
    if command in SUBCOMMANDS and args:
        if command == "flow" and args[:1] == ["template"] and len(args) > 1:
            return f"flow template {args[1]}"
        if command == "message" and args[:1] in (["action"], ["flow"]) and len(args) > 1:
            return f"message {args[0]} {args[1]}"
        return f"{command} {args[0]}"
    return command


def _validate_args(command: str, args: list[str], body_force: bool = False) -> None:
    from . import store  # lazy: avoids import cycle at module load
    if command not in SPECS:
        raise ApiError("bad_command", f"command not allowed: {command!r}", 400)
    if command == "message":
        _legacy_msg = {"adhoc": "custom-prompt", "validate": "verify-jira"}
        for idx, tok in enumerate(args):
            if tok not in ("-v", "--verbose"):
                if tok in _legacy_msg:
                    args[idx] = _legacy_msg[tok]
                break
    rest = [a for a in args if a not in ("-v", "--verbose")]
    if command in SUBCOMMANDS and (
            not rest or rest[0] not in SUBCOMMANDS[command]):
        raise ApiError("bad_subcommand",
                       f"{command} needs one of: "
                       f"{', '.join(sorted(SUBCOMMANDS[command]))}", 400)
    if command == "flow" and rest[:1] == ["template"] and (
            len(rest) < 2 or rest[1] not in TEMPLATE_SUBCOMMANDS):
        raise ApiError("bad_subcommand",
                       "flow template needs one of: "
                       f"{', '.join(sorted(TEMPLATE_SUBCOMMANDS))}", 400)
    sub = _sub_of(command, rest) if command in SUBCOMMANDS else command
    bools = set(BOOL_FLAGS.get(sub, ()))
    vals = set(VAL_FLAGS.get(sub, ()))
    i = 0
    while i < len(rest):
        a = rest[i]
        name = a.split("=", 1)[0] if a.startswith("--") and "=" in a else a
        if a in bools:
            i += 1
        elif name in vals:
            if "=" not in a:
                if i + 1 >= len(rest):
                    raise ApiError("bad_arg", f"{a} needs a value", 400)
                value = rest[i + 1]
                # Free-text prompts may start with '-'; the = form is required
                # so the value can't be mistaken for the next flag. Same for
                # --overlay-buttons: hide-only values (`-adhoc`) and the empty
                # reset (`""`) are legal CLI values.
                if value.startswith("-") and a not in ("--prompt", "--extra-prompt", "--overlay-buttons", "--ci-ignore"):
                    raise ApiError(
                        "bad_arg",
                        f"value for {a} must not start with '-': {value!r}", 400)
                i += 2
            else:
                i += 1
        elif a.startswith("-"):
            hint = " (renamed to '--launch'; old '--no-harness'/-N removed)" if a in ("--no-harness", "-N") else ""
            raise ApiError("bad_arg", f"unknown option for {sub}: {a!r}{hint}", 400)
        else:
            i += 1
    if "--acp" in rest and ("--launch" in rest or "-L" in rest or "--terminal" in rest):
        raise ApiError("bad_arg",
                       "--acp cannot be used with --launch/-L/--terminal "
                       "(it selects the ACP run mode itself)", 400)
    _run_mode = ""
    for _i, _a in enumerate(rest):
        if _a == "--run-mode" and _i + 1 < len(rest):
            _run_mode = rest[_i + 1]
        elif _a.startswith("--run-mode="):
            _run_mode = _a.split("=", 1)[1]
    if _run_mode and _run_mode not in ("preview", "headless", "acp", "terminal"):
        raise ApiError("bad_arg",
                       f"bad --run-mode {_run_mode!r}: use preview, headless, acp, or terminal", 400)
    if "--acp" in rest and _run_mode and _run_mode != "acp":
        raise ApiError("bad_arg",
                       f"--acp conflicts with --run-mode {_run_mode!r}", 400)
    if "--acp" in rest or _run_mode == "acp":
        _harness_arg = ""
        for _i, _a in enumerate(rest):
            if _a in ("--harness", "-H") and _i + 1 < len(rest):
                _harness_arg = rest[_i + 1]
            elif _a.startswith("--harness="):
                _harness_arg = _a.split("=", 1)[1]
        from . import backend as _backend, store as _store
        _eff_h_name = _harness_arg or _store.default_harness()
        try:
            _eff_h = _backend.get_harness(_eff_h_name)
            if not getattr(_eff_h, "supports_acp", False):
                raise ApiError("bad_arg", f"harness {_eff_h_name!r} does not support ACP", 400)
        except ApiError:
            raise
        except Exception:
            pass
    if sub == "flow run":
        has_resume = has_prompt = has_fresh = False
        _fi = 0
        while _fi < len(rest):
            _tok = rest[_fi]
            _name = _tok.split("=", 1)[0]
            if _name == "--resume":
                has_resume = True
            elif _name == "--prompt":
                has_prompt = True
            elif _tok == "--fresh-retry":
                has_fresh = True
            _fi += 2 if (_name in vals and "=" not in _tok) else 1
        if has_prompt and not has_resume:
            raise ApiError("bad_arg", "--prompt requires --resume <flow_id>", 400)
        if has_fresh and not has_resume:
            raise ApiError("bad_arg", "--fresh-retry requires --resume <flow_id>", 400)
        if has_prompt and has_fresh:
            raise ApiError("bad_arg", "--prompt cannot be combined with --fresh-retry", 400)
    if sub == "tracker add":
        try:
            uidx = rest.index("add")
        except ValueError:
            uidx = -1
        tail = rest[uidx + 1:] if uidx >= 0 else rest
        if "--remote-url" not in tail:
            raise ApiError("bad_arg", "tracker add requires --remote-url", 400)
        try:
            u = tail[tail.index("--remote-url") + 1]
        except IndexError:
            raise ApiError("bad_arg", "--remote-url needs a value", 400)
        if not u.strip():
            raise ApiError("bad_arg", "--remote-url must be a real tracker web URL", 400)
    if command in ("start", "review"):
        from . import refs as _refs
        from . import trackers as _trackers
        from . import worktrees as _worktrees
        ref = _first_positional(rest, VAL_FLAGS.get(command, ()))
        repo = ""
        for i, a in enumerate(rest):
            if a == "--repo" and i + 1 < len(rest):
                repo = rest[i + 1]
            elif a.startswith("--repo="):
                repo = a.split("=", 1)[1]
        if ref and not repo:
            try:
                parsed = _refs.parse_ref(ref)
                tid = _trackers.tracker_id(parsed)
            except Exception:
                parsed, tid = None, ""
            pinned = False
            if parsed is not None:
                links = store.load_links()
                if command == "start":
                    try:
                        key = _refs.issue_key(parsed)
                    except Exception:
                        key = ""
                    pinned = bool(key and any(
                        str((links.get(k) or {}).get("repo", ""))
                        for k in _refs.matching_issue_keys(key, links)))
                else:
                    pinned = isinstance(_worktrees.resolve_worktree(ref, links), str)
            if tid and not pinned:
                known = _trackers.linked_repos(tid)
                if len(known) > 1:
                    raise ApiError(
                        "repo_ambiguous",
                        f"tracker {tid} is linked to multiple repos: "
                        f"{', '.join(known)}. Re-run with --repo <name|path> to pick one.",
                        400)
    if sub == "repo remove" and not (body_force or "--force" in rest):
        name = next((a for a in rest[1:] if not a.startswith("-")), "")
        if name and store._sqlite_path() is not None:
            from . import store_sqlite as _sq
            n = _sq.worktree_count_for_repo(_sq.db_path(), name)
            if n:
                raise ApiError(
                    "worktrees_exist",
                    f"repo {name} still has {n} linked worktree(s) — "
                    "pass force: true to remove them with the repo", 400)

def _build_argv(command: str, args: list[str]) -> list[str]:
    """Same-code child invocation: this interpreter, `python -m workagent`.

    Global flags (only -v is exposed) precede the subcommand.
    """
    argv = [sys.executable, "-m", "workagent"]
    verbose = any(a in ("-v", "--verbose") for a in args)
    if verbose:
        argv.append("-v")
    argv.append(command)
    out: list[str] = []
    i = 0
    if command == "message":
        _legacy_msg = {"adhoc": "custom-prompt", "validate": "verify-jira"}
        for idx, tok in enumerate(args):
            if tok not in ("-v", "--verbose"):
                if tok in _legacy_msg:
                    args[idx] = _legacy_msg[tok]
                break
    rest = [a for a in args if a not in ("-v", "--verbose")]
    while i < len(rest):
        # Click parses `--extra-prompt value` fine, but a value starting
        # with '-' would be read as the next flag — always use the = form.
        # Same for --overlay-buttons and --ci-ignore: hide-only values
        # (`-adhoc`) and the empty reset (`""`) must survive as one token.
        if i + 1 < len(rest) and (
            rest[i] in ("--extra-prompt", "--overlay-buttons", "--ci-ignore")
            or (rest[i] == "--prompt" and rest[i + 1].startswith("-"))
        ):
            out.append(f"{rest[i]}={rest[i + 1]}")
            i += 2
        else:
            out.append(rest[i])
            i += 1
    argv.extend(out)
    return argv


def _target_for(command: str, args: list[str]) -> str:
    key = SPECS[command]["key"]
    if command == "message":
        _legacy_msg = {"adhoc": "custom-prompt", "validate": "verify-jira"}
        for idx, tok in enumerate(args):
            if tok not in ("-v", "--verbose"):
                if tok in _legacy_msg:
                    args[idx] = _legacy_msg[tok]
                break
    rest = [a for a in args if a not in ("-v", "--verbose")]
    return key(rest) if callable(key) else key


def _has_session_file(command: str, args: list[str]) -> bool:
    return _session_file_arg(command, args) != ""


def _session_file_arg(command: str, args: list[str]) -> str:
    for i, a in enumerate(args):
        if a == "--session-file" and i + 1 < len(args):
            return args[i + 1]
        if a.startswith("--session-file="):
            return a.split("=", 1)[1]
    return ""


def _session_file_for(sid: str, command: str = "", args: list[str] | None = None) -> str:
    from . import store as _store
    from . import store_sqlite as _sq
    action: str | None = None
    try:
        fix = bool(args) and "--fix-comments" in list(args)
        action = _sq.derive_session_type(command, fix)
    except Exception:
        action = None
    hname = ""
    if args:
        for i, a in enumerate(args):
            if a == "--harness" and i + 1 < len(args):
                hname = args[i + 1]
                break
            if a.startswith("--harness="):
                hname = a.split("=", 1)[1]
                break
    if not hname:
        try:
            hname = _store.default_harness()
        except Exception:
            hname = _store.DEFAULT_HARNESS
    try:
        return str(_sq.session_file_path(sid, hname, session_type=action))
    except Exception:
        base = _sq.runs_dir() / hname
        if action:
            base = base / action
        base.mkdir(parents=True, exist_ok=True)
        return str(base / f"{sid}.jsonl")
