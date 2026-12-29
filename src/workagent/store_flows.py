"""Flow templates + flow runs store (flow_templates / flows tables)."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .store_custom_actions import normalize_label, validate_label

EXECUTION_MODES = ("sequential", "parallel")

#: Steps whose side effects cannot be parallelized across worktrees
#: (teardown/creation ordering, branch races). Forced to sequential.
SEQUENTIAL_ONLY_STEPS = ("cleanup", "release", "prodtest_run", "rollback", "install")


def default_execution_mode(kind: str) -> str:
    """Default execution mode for a step kind ('parallel' for start, else 'sequential')."""
    return "parallel" if kind == "start" else "sequential"

STEP_KINDS = ("start", "review", "fix_comments", "sync", "action",
              "prodtest_plan", "fix_ci", "cleanup", "release", "prodtest_run", "rollback", "install")
#: Step kinds that support harness/model/effort configuration.
HARNESS_STEP_KINDS = ("start", "review", "fix_comments", "sync", "action",
                      "prodtest_plan", "fix_ci", "prodtest_run")
#: Composite/multi-phase step kinds where a harness invocation (if any) is only
#: an internal sub-phase rather than the entire step. Resuming these via
#: ``resume_session_mode`` would short-circuit their remaining deterministic
#: phases (e.g. cleanup test verification, PR merge, issue close, and worktree
#: removal; release orchestration; or multi-plan prodtest_run rollup), so
#: ``flow run --resume`` must re-run the step itself (#409).
COMPOSITE_STEP_KINDS = ("cleanup", "release", "prodtest_run", "rollback", "install")


def is_flow_default_step(config: dict | None) -> bool:
    """True when a step inherits harness/model/effort from the flow level.

    Explicit ``use_flow_default`` wins (True -> inherit, False -> keep step's
    own selection). When omitted, a step with none of harness/model/effort
    explicitly set inherits from the flow level.
    """
    cfg = config if isinstance(config, dict) else {}
    if "use_flow_default" in cfg:
        return bool(cfg.get("use_flow_default"))
    return not any(str(cfg.get(k) or "").strip() for k in ("harness", "model", "effort"))
FLOW_STATUSES = ("pending", "running", "paused", "failed", "done")
IN_PROGRESS_FLOW_STATUSES = ("running", "paused")
_IN_PROGRESS_FLOW_SQL = ", ".join(f"'{s}'" for s in IN_PROGRESS_FLOW_STATUSES)
_FLOW_ACTIVE_OR_NOT_DELETED = (
    f"(f.status IN ({_IN_PROGRESS_FLOW_SQL})"
    " OR f.worktree_ref = '' OR w.ref_key IS NULL"
    " OR (w.deleted_at IS NULL OR w.deleted_at = ''))"
)

#: Banned substrings in any step config (none currently; then_fix_comments is allowed on review steps).
_BANNED_STEP_FLAGS: tuple[str, ...] = ()
#: Valid scopes for category — worktree templates surface on the Dashboard,
#: message templates on the Messages page.
CATEGORIES = ("worktree", "message")

#: Banned substrings in cleanup step config (fixed squash + soft-delete).
_BANNED_CLEANUP_FLAGS = ("hard_delete", "hard-delete",
                         "no_squash", "no-squash")


def _connect(db: Path):
    from .store_sqlite import connect
    from . import store_sqlite as _sq
    _sq.init_db(db)
    return connect(db)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _config_has_banned(config: object, banned: tuple[str, ...]) -> str | None:
    """Scan config keys + string values for banned substrings."""
    found: list[str] = []

    def walk(node: object) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                for b in banned:
                    if b in str(k):
                        found.append(b)
                walk(v)
        elif isinstance(node, (list, tuple)):
            for v in node:
                walk(v)
        elif isinstance(node, str):
            for b in banned:
                if b in node:
                    found.append(b)

    walk(config)
    return found[0] if found else None


def validate_template(steps: list[dict] | str,
                      get_action=None) -> list[dict]:
    """Validate a flow step chain; return normalized steps.

    Raises HarnessError (exit 2) on any ordering/flag/label violation.
    """
    from .errors import HarnessError
    if isinstance(steps, str):
        try:
            steps = json.loads(steps) if steps.strip() else []
        except json.JSONDecodeError as e:
            raise HarnessError(f"steps is not valid JSON: {e}",
                               exit_code=2) from e
    steps = list(steps or [])
    if not steps:
        raise HarnessError("flow template must have at least one step",
                           exit_code=2)
    if not all(isinstance(s, dict) for s in steps):
        raise HarnessError("each flow step must be an object",
                           exit_code=2)
    kinds = [str(s.get("kind", "")) for s in steps]
    for k in kinds:
        if k not in STEP_KINDS:
            raise HarnessError(
                f"unknown step kind {k!r} (expected one of "
                f"{', '.join(STEP_KINDS)})", exit_code=2)
    releases = [i for i, k in enumerate(kinds) if k == "release"]
    prodtest_runs = [i for i, k in enumerate(kinds) if k == "prodtest_run"]
    rollbacks = [i for i, k in enumerate(kinds) if k == "rollback"]
    installs = [i for i, k in enumerate(kinds) if k == "install"]
    if len(releases) > 1:
        raise HarnessError("flow template must have at most one "
                           "'release' step", exit_code=2)
    if len(prodtest_runs) > 1:
        raise HarnessError("flow template must have at most one "
                           "'prodtest_run' step", exit_code=2)
    if len(rollbacks) > 1:
        raise HarnessError("flow template must have at most one "
                           "'rollback' step", exit_code=2)
    if len(installs) > 1:
        raise HarnessError("flow template must have at most one "
                           "'install' step", exit_code=2)
    if installs and installs[0] != len(kinds) - 1:
        raise HarnessError("'install' must be the last step", exit_code=2)
    rb_trigger = ""
    if rollbacks:
        rb_idx = rollbacks[0]
        rb_cfg = steps[rb_idx].get("config") or {}
        rb_trigger = str(rb_cfg.get("trigger") or "on_failure")
        if rb_trigger not in ("on_failure", "always"):
            raise HarnessError(
                f"invalid 'rollback' trigger {rb_trigger!r} (expected 'on_failure' or 'always')",
                exit_code=2)
        if rb_trigger == "on_failure":
            if rb_idx != len(kinds) - 1:
                raise HarnessError(
                    "'rollback' with trigger 'on_failure' must be the last step",
                    exit_code=2)
            if rb_idx == 0 or kinds[rb_idx - 1] not in ("release", "prodtest_run"):
                raise HarnessError(
                    "'rollback' with trigger 'on_failure' must immediately follow 'release' or 'prodtest_run'",
                    exit_code=2)
    trailing_on_fail_rb = bool(rollbacks and rb_trigger == "on_failure")
    if prodtest_runs:
        if not releases or prodtest_runs[0] != releases[0] + 1:
            raise HarnessError("'prodtest_run' must immediately follow 'release'",
                               exit_code=2)
        allowed_pt_idx = len(kinds) - 2 if trailing_on_fail_rb else len(kinds) - 1
        if prodtest_runs[0] != allowed_pt_idx:
            raise HarnessError("'prodtest_run' must be the last step (or followed only by 'rollback')",
                               exit_code=2)
    elif releases:
        allowed_rel_idx = len(kinds) - 2 if trailing_on_fail_rb else len(kinds) - 1
        if releases[0] != allowed_rel_idx:
            raise HarnessError("'release' must be the last step (or followed only by 'prodtest_run'/'rollback')",
                               exit_code=2)
    cleanups = [i for i, k in enumerate(kinds) if k == "cleanup"]
    if releases and not cleanups:
        raise HarnessError("'release' requires a prior 'cleanup' step",
                           exit_code=2)
    if releases and cleanups and max(cleanups) > releases[0]:
        raise HarnessError("'release' requires a prior 'cleanup' step",
                           exit_code=2)
    # Start steps may repeat and sit anywhere before teardown, but a start
    # after cleanup would re-fetch the closed issue, mint a fresh worktree
    # and launch a second harness for work the flow already finished.
    for i, k in enumerate(kinds):
        if k == "start" and cleanups and i >= min(cleanups):
            raise HarnessError("'start' steps must come before 'cleanup'",
                               exit_code=2)
    for i, k in enumerate(kinds):
        if k != "review":
            continue
        cfg = steps[i].get("config") or {}
        then_fix = cfg.get("then_fix_comments", True)
        if then_fix is None:
            then_fix = True
        elif not isinstance(then_fix, bool):
            raise HarnessError(
                f"'then_fix_comments' must be a boolean, got {then_fix!r}",
                exit_code=2)
        rest = kinds[i + 1:]
        if "cleanup" not in rest:
            continue
        span = kinds[i + 1:i + 1 + rest.index("cleanup")]
        if not then_fix and "fix_comments" not in span:
            raise HarnessError(
                "review…cleanup requires 'fix_comments' between them "
                "(or enable 'then_fix_comments' on the review step)",
                exit_code=2)
    for i, (step, k) in enumerate(zip(steps, kinds)):
        if k != "action":
            continue
        if cleanups and i >= min(cleanups):
            raise HarnessError("'action' steps must come before 'cleanup'",
                               exit_code=2)
        label = str(step.get("action_label", "") or "")
        if not label:
            raise HarnessError("'action' step is missing 'action_label'",
                               exit_code=2)
        try:
            validate_label(label)
        except ValueError:
            raise HarnessError(
                f"invalid action_label {label!r}", exit_code=2) from None
        if get_action is not None and get_action(label) is None:
            raise HarnessError(f"unknown action_label {label!r}",
                               exit_code=2)
    for i, k in enumerate(kinds):
        if k != "prodtest_plan":
            continue
        if cleanups and i >= min(cleanups):
            raise HarnessError("'prodtest_plan' steps must come before 'cleanup'",
                               exit_code=2)
    for i, k in enumerate(kinds):
        if k == "fix_ci" and cleanups and i >= min(cleanups):
            raise HarnessError("'fix_ci' steps must come before 'cleanup'",
                               exit_code=2)
    for step, k in zip(steps, kinds):
        config = step.get("config", {})
        banned = _config_has_banned(config, _BANNED_STEP_FLAGS)
        if banned:
            raise HarnessError(
                f"{banned!r} is rejected inside flows — use an explicit "
                f"'fix_comments' step", exit_code=2)
        if k == "cleanup":
            cfg = dict(config or {})
            # merge_only selects merge-PR-only mode (no teardown); all
            # other hard-delete/no-squash overrides stay banned.
            cfg.pop("merge_only", None)
            banned = _config_has_banned(cfg, _BANNED_CLEANUP_FLAGS)
            if banned:
                raise HarnessError(
                    f"{banned!r} is rejected in cleanup steps — cleanup "
                    f"is fixed to squash + soft-delete", exit_code=2)
        if k == "install":
            cfg = config if isinstance(config, dict) else {}
            if "skip_if_unconfigured" in cfg and not isinstance(cfg["skip_if_unconfigured"], bool):
                raise HarnessError(
                    f"'skip_if_unconfigured' must be a boolean, got {cfg['skip_if_unconfigured']!r}",
                    exit_code=2)
            if "skip_release" in cfg and not isinstance(cfg["skip_release"], bool):
                raise HarnessError(
                    f"'skip_release' must be a boolean, got {cfg['skip_release']!r}",
                    exit_code=2)
        if k == "release":
            cfg = config if isinstance(config, dict) else {}
            if "checks" in cfg and cfg["checks"] not in ("ci", "local", "both", "none"):
                raise HarnessError(
                    f"invalid release checks {cfg['checks']!r} (expected ci|local|both|none)",
                    exit_code=2)
            if "diff" in cfg and cfg["diff"] not in ("remote", "local"):
                raise HarnessError(
                    f"invalid release diff {cfg['diff']!r} (expected remote|local)",
                    exit_code=2)
    modes = [
        str(s.get("execution_mode", "") or default_execution_mode(k)).lower()
        for s, k in zip(steps, kinds)
    ]
    for i, m in enumerate(modes):
        if m not in EXECUTION_MODES:
            raise HarnessError(
                f"step {i + 1}: invalid execution_mode {m!r} (expected "
                f"{' | '.join(EXECUTION_MODES)})", exit_code=2)
        if m == "parallel" and kinds[i] in SEQUENTIAL_ONLY_STEPS:
            raise HarnessError(
                f"step {i + 1} ({kinds[i]}): parallel execution is not "
                f"allowed — {', '.join(SEQUENTIAL_ONLY_STEPS)} steps run "
                f"sequentially across worktrees", exit_code=2)
    out = []
    for step, k, m in zip(steps, kinds, modes):
        norm = {"kind": k, "execution_mode": m,
                "config": step.get("config", {}) or {}}
        if k == "action":
            norm["action_label"] = step["action_label"]
        out.append(norm)
    return out

def compose_chains(sources: list[tuple[str, list[dict]]]) -> tuple[list[dict], list[str]]:
    """Concatenate (label, steps) pairs; index-mapped errors."""
    from .errors import HarnessError
    merged: list[dict] = []
    origin: list[str] = []
    for label, steps in sources:
        for j, s in enumerate(steps or []):
            origin.append(f"{label}:{j + 1}")
            merged.append(dict(s))
    try:
        norm = validate_template(merged)
    except HarnessError as e:
        raise HarnessError(
            f"compose: {e} (sources: {', '.join(origin)})",
            exit_code=2) from None
    return norm, [label for label, _ in sources]


def _validate_icon(icon: str) -> str:
    """Lucide icon identifier (mirrors custom_actions: [A-Za-z0-9_-]+, default Zap)."""
    import re as _re
    from .errors import HarnessError
    icon = (icon or "").strip() or "Zap"
    if not _re.fullmatch(r"[A-Za-z0-9_-]+", icon):
        raise HarnessError(f"icon must be an identifier (got {icon!r})",
                           exit_code=2)
    return icon


def _row(r: sqlite3.Row | tuple) -> dict:
    if isinstance(r, sqlite3.Row):
        d = dict(r)
    else:
        keys = ("id", "label", "name", "icon", "steps", "pre_execution",
                "post_execution", "parent_labels", "created_at", "modified_at",
                "protected", "sort_order", "dedicated_top_bar",
                "dedicated_overlay")
    try:
        d["steps"] = json.loads(d.get("steps") or "[]")
    except (json.JSONDecodeError, TypeError):
        d["steps"] = []
    try:
        parents = json.loads(d.get("parent_labels") or "[]")
        d["parent_labels"] = parents if isinstance(parents, list) else []
    except (json.JSONDecodeError, TypeError):
        d["parent_labels"] = []
    d.setdefault("icon", "Zap")
    d["protected"] = bool(d.get("protected", 0))
    try:
        d["sort_order"] = int(d.get("sort_order", 0) or 0)
    except (TypeError, ValueError):
        d["sort_order"] = 0
    d["dedicated_top_bar"] = bool(d.get("dedicated_top_bar", 0))
    d["dedicated_overlay"] = bool(d.get("dedicated_overlay", 0))
    d["run_immediately"] = bool(d.get("run_immediately", 0))
    d["default_harness"] = str(d.get("default_harness") or "")
    d["default_model"] = str(d.get("default_model") or "")
    d["default_effort"] = str(d.get("default_effort") or "")
    return d


def _flow_row(r: sqlite3.Row | tuple) -> dict:
    if isinstance(r, sqlite3.Row):
        d = dict(r)
    else:
        keys = ("id", "template_label", "worktree_ref", "repo_snapshot",
                "status", "current_step", "step_results", "created_at",
                "modified_at")
        d = dict(zip(keys, r))
    for key, default in (("repo_snapshot", "{}"), ("step_results", "[]")):
        try:
            d[key] = json.loads(d.get(key) or default)
        except (json.JSONDecodeError, TypeError):
            d[key] = json.loads(default)
    raw = d.get("effective_steps") or ""
    try:
        eff = json.loads(raw) if str(raw).strip() else None
        d["effective_steps"] = eff if isinstance(eff, list) else None
    except (json.JSONDecodeError, TypeError):
        d["effective_steps"] = None
    d["origin"] = str(d.get("origin") or "")
    d["source_bug_id"] = str(d.get("source_bug_id") or "")
    return d


def list_templates(db: Path) -> list[dict]:
    """All flow templates ordered by sort_order, id."""
    with _connect(db) as conn:
        conn.row_factory = sqlite3.Row
        return [_row(r) for r in conn.execute(
            "SELECT * FROM flow_templates ORDER BY sort_order, id")]


def get_template(db: Path, label: str) -> dict | None:
    """One flow template by label; None when unknown."""
    with _connect(db) as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute("SELECT * FROM flow_templates WHERE label = ?",
                         (label,)).fetchone()
        return _row(r) if r is not None else None


def create_template(db: Path, *, name: str, label: str = "",
                    icon: str = "",
                    steps: str | list = "[]",
                    pre_execution: str = "",
                    post_execution: str = "",
                    parent_labels: list[str] | None = None,
                    protected: bool = False, sort_order: int = 0,
                    dedicated_top_bar: bool = False,
                    dedicated_overlay: bool = False,
                    category: str = "worktree",
                    run_immediately: bool = False,
                    default_harness: str = "",
                    default_model: str = "",
                    default_effort: str = "") -> dict:
    """Insert a flow template; label defaults to the normalized name."""
    from .errors import HarnessError
    if (category or "worktree") not in CATEGORIES:
        raise HarnessError(
            f"category must be one of {', '.join(CATEGORIES)} (got {category!r})",
            exit_code=2)
    if not (name or "").strip():
        raise HarnessError("template name is required", exit_code=2)
    key = validate_label(label) if (label or "").strip() \
        else validate_label(normalize_label(name))
    if not key:
        raise HarnessError(
            f"name {name!r} normalizes to an empty label — pass label",
            exit_code=2)
    norm = validate_template(steps)
    icon = _validate_icon(icon)
    parents = list(parent_labels or [])
    if not all(isinstance(p, str) and p for p in parents):
        raise HarnessError("parent_labels must be a list of label strings",
                           exit_code=2)
    now = _now_iso()
    with _connect(db) as conn:
        try:
            cur = conn.execute(
                "INSERT INTO flow_templates (label, name, icon, steps,"
                " pre_execution, post_execution, parent_labels,"
                " protected, sort_order, dedicated_top_bar,"
                " dedicated_overlay, category, run_immediately,"
                " default_harness, default_model, default_effort,"
                " created_at, modified_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (key, name.strip(), icon, json.dumps(norm), pre_execution or "",
                 post_execution or "", json.dumps(parents), int(bool(protected)),
                 int(sort_order or 0), int(bool(dedicated_top_bar)),
                 int(bool(dedicated_overlay)), category or "worktree",
                 int(bool(run_immediately)),
                 (default_harness or "").strip(),
                 (default_model or "").strip(),
                 (default_effort or "").strip(),
                 now, now))
        except sqlite3.IntegrityError:
            raise HarnessError(
                f"template label {key!r} already exists",
                exit_code=2) from None
        row_id = cur.lastrowid
        conn.row_factory = sqlite3.Row
        r = conn.execute("SELECT * FROM flow_templates WHERE id = ?",
                         (row_id,)).fetchone()
        return _row(r)


def update_template(db: Path, label: str, **fields) -> dict:
    """Update mutable fields (name/steps/pre/post); bumps modified_at.

    Pass ``new_label`` to rename the template (``^[a-z0-9_]+$``; collisions
    rejected with HarnessError exit 2). ``flows.template_label`` history
    rows are retargeted to the new label in the same connection.
    """
    from .errors import HarnessError
    allowed = {"name", "icon", "steps", "pre_execution", "post_execution",
               "parent_labels", "new_label", "protected", "sort_order",
               "dedicated_top_bar", "dedicated_overlay", "category",
               "run_immediately", "default_harness", "default_model",
               "default_effort"}
    unknown = set(fields) - allowed
    if unknown:
        raise HarnessError(f"unknown fields: {sorted(unknown)}",
                           exit_code=2)
    for _str_col in ("default_harness", "default_model", "default_effort"):
        if _str_col in fields:
            fields[_str_col] = str(fields[_str_col] or "").strip()
    if "name" in fields and not (fields["name"] or "").strip():
        raise HarnessError("template name must not be blank", exit_code=2)
    if "icon" in fields:
        fields["icon"] = _validate_icon(str(fields["icon"] or ""))
    if "steps" in fields:
        norm = validate_template(fields["steps"])
        fields["steps"] = json.dumps(norm)
    if "parent_labels" in fields:
        parents = fields["parent_labels"]
        if isinstance(parents, str):
            try:
                parents = json.loads(parents)
            except json.JSONDecodeError:
                parents = None
        if not isinstance(parents, list) or not all(isinstance(p, str) for p in parents):
            raise HarnessError("parent_labels must be a list of label strings",
                               exit_code=2)
        fields["parent_labels"] = json.dumps(list(parents))
    for _flag in ("protected", "dedicated_top_bar", "dedicated_overlay",
                  "run_immediately"):
        if _flag in fields:
            fields[_flag] = int(bool(fields[_flag]))
    if "category" in fields and (fields["category"] or "") not in CATEGORIES:
        raise HarnessError(
            f"category must be one of {', '.join(CATEGORIES)} (got {fields['category']!r})",
            exit_code=2)
    if "sort_order" in fields:
        try:
            fields["sort_order"] = int(fields["sort_order"] or 0)
        except (TypeError, ValueError):
            raise HarnessError("sort_order must be an integer", exit_code=2) from None
    new_label = fields.pop("new_label", None)
    with _connect(db) as conn:
        conn.row_factory = sqlite3.Row
        existing = conn.execute(
            "SELECT * FROM flow_templates WHERE label = ?",
            (label,)).fetchone()
        if existing is None:
            raise HarnessError(f"unknown template label: {label!r}",
                               exit_code=2)
        target = label
        if new_label is not None and new_label != label:
            try:
                validate_label(new_label)
            except ValueError as e:
                raise HarnessError(str(e), exit_code=2) from None
            clash = conn.execute(
                "SELECT 1 FROM flow_templates WHERE label = ?",
                (new_label,)).fetchone()
            if clash is not None:
                raise HarnessError(
                    f"template label {new_label!r} already exists",
                    exit_code=2)
            fields["label"] = new_label
            target = new_label
        if "name" in fields:
            fields["name"] = fields["name"].strip()
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields) + ", modified_at = ?"
            conn.execute(f"UPDATE flow_templates SET {sets} WHERE label = ?",
                         (*fields.values(), _now_iso(), label))
        else:
            conn.execute("UPDATE flow_templates SET modified_at = ? WHERE label = ?",
                         (_now_iso(), label))
        if target != label:
            conn.execute("UPDATE flows SET template_label = ? WHERE template_label = ?",
                         (target, label))
        r = conn.execute("SELECT * FROM flow_templates WHERE label = ?",
                         (target,)).fetchone()
        return _row(r)


def delete_template(db: Path, label: str) -> None:
    """Delete one template; unknown label → HarnessError exit 2."""
    from .errors import HarnessError
    with _connect(db) as conn:
        cur = conn.execute("DELETE FROM flow_templates WHERE label = ?",
                           (label,))
        if not cur.rowcount:
            raise HarnessError(f"unknown template label: {label!r}",
                               exit_code=2)


def create_flow(db: Path, *, template_label: str, worktree_ref: str = "",
                repo_snapshot: dict | str | None = None,
                effective_steps: list | str | None = None,
                origin: str = "",
                source_bug_id: str = "") -> dict:
    """Insert a flow run (status=pending, current_step=0)."""
    from .errors import HarnessError
    if not (template_label or "").strip():
        raise HarnessError("template_label is required", exit_code=2)
    snap = repo_snapshot if isinstance(repo_snapshot, str) \
        else json.dumps(repo_snapshot or {})
    eff = (effective_steps if isinstance(effective_steps, str)
           else json.dumps(effective_steps) if effective_steps is not None else "")
    now = _now_iso()
    with _connect(db) as conn:
        cur = conn.execute(
            "INSERT INTO flows (template_label, worktree_ref,"
            " repo_snapshot, status, current_step, step_results,"
            " effective_steps, origin, source_bug_id, created_at, modified_at)"
            " VALUES (?, ?, ?, 'pending', 0, '[]', ?, ?, ?, ?, ?)",
            (template_label, worktree_ref or "", snap, eff,
             str(origin or ""), str(source_bug_id or ""), now, now))
        row_id = cur.lastrowid
        conn.row_factory = sqlite3.Row
        r = conn.execute("SELECT * FROM flows WHERE id = ?",
                         (row_id,)).fetchone()
        return _flow_row(r)


def get_flow(db: Path, flow_id: int,
             include_deleted_worktrees: bool = False) -> dict | None:
    """One flow by id; None when unknown (or terminal on a soft-deleted worktree).

    In-progress (``running`` / ``paused``) flows stay visible even when their
    worktree is soft-deleted; terminal flows follow normal soft-delete filtering.
    """
    with _connect(db) as conn:
        conn.row_factory = sqlite3.Row
        q = ("SELECT f.* FROM flows f"
             " LEFT JOIN worktrees w ON w.ref_key = f.worktree_ref"
             " WHERE f.id = ?")
        params: list = [flow_id]
        if not include_deleted_worktrees:
            q += " AND " + _FLOW_ACTIVE_OR_NOT_DELETED
        r = conn.execute(q, params).fetchone()
        return _flow_row(r) if r is not None else None


def list_flows(db: Path, worktree: str = "",
               include_deleted_worktrees: bool = False) -> list[dict]:
    """All flows (optionally scoped to one worktree).

    Terminal flows on soft-deleted worktrees are hidden unless
    *include_deleted_worktrees*; in-progress (``running`` / ``paused``) flows
    and flows with an empty worktree_ref (pre-Start) are always listed.
    """
    with _connect(db) as conn:
        conn.row_factory = sqlite3.Row
        q = ("SELECT f.* FROM flows f"
             " LEFT JOIN worktrees w ON w.ref_key = f.worktree_ref")
        where = []
        params: list = []
        if worktree:
            where.append("f.worktree_ref = ?")
            params.append(worktree)
        if not include_deleted_worktrees:
            where.append(_FLOW_ACTIVE_OR_NOT_DELETED)
        if where:
            q += " WHERE " + " AND ".join(where)
        q += " ORDER BY f.id"
        return [_flow_row(r) for r in conn.execute(q, params)]


def update_flow(db: Path, flow_id: int, **fields) -> dict:
    """Update mutable flow fields; bumps modified_at."""
    from .errors import HarnessError
    allowed = {"worktree_ref", "repo_snapshot", "status", "current_step",
               "step_results", "effective_steps"}
    unknown = set(fields) - allowed
    if unknown:
        raise HarnessError(f"unknown fields: {sorted(unknown)}",
                           exit_code=2)
    if "status" in fields and fields["status"] not in FLOW_STATUSES:
        raise HarnessError(
            f"status must be one of {', '.join(FLOW_STATUSES)}"
            f" (got {fields['status']!r})", exit_code=2)
    for key in ("repo_snapshot", "step_results", "effective_steps"):
        if key in fields and not isinstance(fields[key], str):
            fields[key] = "" if fields[key] is None else json.dumps(fields[key])
    with _connect(db) as conn:
        conn.row_factory = sqlite3.Row
        existing = conn.execute("SELECT * FROM flows WHERE id = ?",
                                (flow_id,)).fetchone()
        if existing is None:
            raise HarnessError(f"unknown flow id: {flow_id!r}",
                               exit_code=2)
        sets = ", ".join(f"{k} = ?" for k in fields) + ", modified_at = ?"
        conn.execute(f"UPDATE flows SET {sets} WHERE id = ?",
                     (*fields.values(), _now_iso(), flow_id))
        r = conn.execute("SELECT * FROM flows WHERE id = ?",
                         (flow_id,)).fetchone()
        return _flow_row(r)


def has_resumable_session(run_row: dict | None) -> bool:
    """True when *run_row* carries a resumable harness transcript or session id."""
    if not isinstance(run_row, dict):
        return False
    fp = str(run_row.get("file_path") or "").strip()
    if fp:
        p = Path(fp)
        try:
            if p.is_file() and p.stat().st_size > 0:
                return True
        except OSError:
            pass
    meta = run_row.get("metadata")
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except Exception:
            meta = {}
    if isinstance(meta, dict):
        for key in ("conversation_id", "chat_url", "acp_session_id"):
            if str(meta.get(key) or "").strip():
                return True
    return False


def _step_kind_at(flow: dict, step_index: int, raw_results: list) -> str:
    """Resolve the step kind at *step_index* from effective_steps or step_results."""
    if step_index < 0:
        return ""
    eff = flow.get("effective_steps")
    if isinstance(eff, str):
        try:
            eff = json.loads(eff)
        except Exception:
            eff = None
    if isinstance(eff, list) and step_index < len(eff) and isinstance(eff[step_index], dict):
        kind = str(eff[step_index].get("kind") or "")
        if kind:
            return kind
    if isinstance(raw_results, list):
        non_hook = [
            r for r in raw_results
            if isinstance(r, dict) and r.get("kind") not in ("pre_execution", "post_execution")
        ]
        if step_index < len(non_hook):
            return str(non_hook[step_index].get("kind") or "")
    return ""


def _derive_flow_recovery(flow: dict, attempts: dict[str, list[dict]]) -> dict | None:
    """Derive the recommended recovery action for a failed or paused flow."""
    status = str(flow.get("status") or "")
    if status not in ("failed", "paused"):
        return None
    raw_results = flow.get("step_results") or []
    if isinstance(raw_results, str):
        try:
            raw_results = json.loads(raw_results)
        except Exception:
            raw_results = []
    if isinstance(raw_results, list) and raw_results:
        last_res = raw_results[-1]
        if isinstance(last_res, dict) and last_res.get("kind") in ("pre_execution", "post_execution") and last_res.get("status") == "failed":
            phase = str(last_res["kind"])
            hook_list = attempts.get(phase) or []
            failed_run_id = hook_list[-1]["run_id"] if hook_list else None
            return {
                "mode": "retry_step",
                "step_index": None,
                "phase": phase,
                "failed_run_id": failed_run_id,
                "can_fresh_retry": False,
            }
    cur_step = int(flow.get("current_step") or 0)
    step_list = attempts.get(str(cur_step)) or []
    if not step_list:
        return {
            "mode": "retry_step",
            "step_index": cur_step,
            "phase": "",
            "failed_run_id": None,
            "can_fresh_retry": False,
        }
    last = step_list[-1]
    phase = str(last.get("failure_phase") or "")
    resumable = bool(last.get("resumable"))
    step_kind = _step_kind_at(flow, cur_step, raw_results)
    can_resume = (
        resumable
        and step_kind not in COMPOSITE_STEP_KINDS
        and (
            (status == "failed" and phase == "harness")
            or (status == "paused" and phase in ("", "harness"))
        )
    )
    mode = "resume_session" if can_resume else "retry_step"
    return {
        "mode": mode,
        "step_index": cur_step,
        "phase": phase,
        "failed_run_id": last["run_id"],
        "can_fresh_retry": can_resume,
    }


def _flow_orchestrator_fields(
    flow: dict,
    *,
    parent_pipeline_id: str | None = None,
    parent_uri: str = "",
) -> dict[str, Any]:
    from .orchestrator_uri import describe_orchestrator_uri

    snap = flow.get("repo_snapshot")
    own_uri = str(snap.get("notify_orchestrator_uri") or "").strip() if isinstance(snap, dict) else ""
    uri = (parent_uri or "").strip() or own_uri
    return {
        "pipeline_id": parent_pipeline_id or None,
        "notify_orchestrator_uri": uri,
        "orchestrator": describe_orchestrator_uri(uri),
    }


def enrich_flows_with_runs(db: Path, flows: list[dict]) -> list[dict]:
    """Attach ``step_run_ids``, ``step_attempts``, ``recovery``, ``latest_run_id``, ``latest_run_at``,
    ``pipeline_id``, ``notify_orchestrator_uri``, and ``orchestrator``.

    Does not mutate *flows* in place; returns a shallow-copied list.
    """
    if not flows or not db.exists():
        return [
            {**f, "step_run_ids": {}, "step_attempts": {}, "recovery": _derive_flow_recovery(f, {}),
             "latest_run_id": None, "latest_run_at": None, **_flow_orchestrator_fields(f)}
            for f in flows
        ]
    flow_ids = [int(f["id"]) for f in flows if f.get("id") is not None]
    if not flow_ids:
        return [
            {**f, "step_run_ids": {}, "step_attempts": {}, "recovery": _derive_flow_recovery(f, {}),
             "latest_run_id": None, "latest_run_at": None, **_flow_orchestrator_fields(f)}
            for f in flows
        ]
    placeholders = ", ".join("?" for _ in flow_ids)
    step_map: dict[int, dict[str, str]] = {}
    attempts_map: dict[int, dict[str, list[dict]]] = {}
    latest_map: dict[int, tuple[str, str]] = {}
    pipeline_map: dict[int, tuple[str, str]] = {}
    with _connect(db) as conn:
        for row in conn.execute(
            f"SELECT id, flow_id, step_index, session_type, state, exit_code,"
            f" attempt_number, retry_of_run_id, continued_from_run_id,"
            f" failure_phase, file_path, metadata, created_at, finished_at"
            f" FROM runs WHERE flow_id IN ({placeholders}) ORDER BY id ASC",
            flow_ids,
        ):
            (rid, fid, step_idx, stype, state, exit_code,
             attempt_num, retry_of, cont_from, fphase, fpath, meta,
             created_at, finished_at) = row
            if fid is None or rid is None:
                continue
            fid_i = int(fid)
            rid_s = f"db-{int(rid)}"
            latest_map[fid_i] = (rid_s, str(created_at or ""))
            bucket: str | None = None
            if step_idx is not None:
                bucket = str(int(step_idx))
                step_map.setdefault(fid_i, {})[bucket] = rid_s
            elif stype == "flow_pre_execution":
                bucket = "pre_execution"
            elif stype == "flow_post_execution":
                bucket = "post_execution"
            if bucket is None:
                continue
            attempts_map.setdefault(fid_i, {}).setdefault(bucket, []).append({
                "run_id": rid_s,
                "state": str(state or ""),
                "exit_code": exit_code,
                "attempt_number": int(attempt_num or 1),
                "retry_of_run_id": f"db-{int(retry_of)}" if retry_of is not None else None,
                "continued_from_run_id": f"db-{int(cont_from)}" if cont_from is not None else None,
                "failure_phase": str(fphase or ""),
                "created_at": str(created_at or ""),
                "finished_at": str(finished_at or ""),
                "resumable": has_resumable_session({"file_path": fpath, "metadata": meta}),
            })
        try:
            for prow in conn.execute(
                f"SELECT pi.flow_id, pi.pipeline_id, p.notify_orchestrator_uri"
                f" FROM pipeline_items pi"
                f" LEFT JOIN pipelines p ON p.id = pi.pipeline_id"
                f" WHERE pi.flow_id IN ({placeholders}) ORDER BY pi.id ASC",
                flow_ids,
            ):
                pfid, ppid, puri = prow
                if pfid is not None and ppid:
                    pipeline_map[int(pfid)] = (str(ppid).strip(), str(puri or "").strip())
        except sqlite3.OperationalError:
            pass
    out: list[dict] = []
    for f in flows:
        copy = dict(f)
        fid = int(f["id"]) if f.get("id") is not None else None
        f_attempts = dict(attempts_map.get(fid, {})) if fid is not None else {}
        copy["step_run_ids"] = dict(step_map.get(fid, {})) if fid is not None else {}
        copy["step_attempts"] = f_attempts
        copy["recovery"] = _derive_flow_recovery(copy, f_attempts)
        latest = latest_map.get(fid) if fid is not None else None
        copy["latest_run_id"] = latest[0] if latest else None
        copy["latest_run_at"] = latest[1] if (latest and latest[1]) else None
        p_info = pipeline_map.get(fid) if fid is not None else None
        copy.update(
            _flow_orchestrator_fields(
                copy,
                parent_pipeline_id=p_info[0] if p_info else None,
                parent_uri=p_info[1] if p_info else "",
            )
        )
        out.append(copy)
    return out
