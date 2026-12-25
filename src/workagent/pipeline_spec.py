"""Pipeline spec loader (JSON/YAML/--wave), DAG validator, and template interpolation."""
from __future__ import annotations

import json
import re
import sys
from collections import deque
from pathlib import Path
from typing import Any, Callable

import yaml

ITEM_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
INTERP_RE = re.compile(r"\{\{items\.([a-zA-Z0-9_-]+)\.([a-zA-Z0-9_]+)\}\}")

VALID_ON_FAILURE = frozenset({"continue-independent", "fail-fast"})
VALID_KINDS = frozenset({"flow", "action"})
VALID_RUN_MODES = frozenset({"headless", "acp", "terminal"})
VALID_OUTPUT_FIELDS = frozenset({
    "status", "flow_id", "run_id", "worktree_ref", "branch",
    "pr_url", "merged_sha", "artifact_ids",
})


class PipelineSpecError(ValueError):
    """Raised when a pipeline spec fails parsing or structural/DAG validation."""


def parse_spec_text(raw_text: str, *, ext: str = "") -> dict[str, Any]:
    """Parse a raw JSON or YAML pipeline spec string into a mapping."""
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise PipelineSpecError("pipeline spec is empty")

    data: Any
    if ext == ".json":
        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise PipelineSpecError(f"invalid JSON spec: {exc}") from exc
    elif ext in (".yaml", ".yml"):
        try:
            data = yaml.safe_load(raw_text)
        except yaml.YAMLError as exc:
            raise PipelineSpecError(f"invalid YAML spec: {exc}") from exc
    else:
        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError:
            try:
                data = yaml.safe_load(raw_text)
            except yaml.YAMLError as exc:
                raise PipelineSpecError(f"invalid JSON/YAML spec: {exc}") from exc

    if not isinstance(data, dict):
        raise PipelineSpecError("pipeline spec root must be a mapping/object")
    return data


def load_spec_from_file(path: str) -> dict[str, Any]:
    """Load a pipeline spec dict from a JSON/YAML file path (or '-' for stdin)."""
    if path == "-":
        raw_text = sys.stdin.read()
        ext = ""
    else:
        p = Path(path)
        if not p.is_file():
            raise PipelineSpecError(f"pipeline spec file not found: {path}")
        raw_text = p.read_text(encoding="utf-8")
        ext = p.suffix.lower()

    return parse_spec_text(raw_text, ext=ext)


def parse_wave_shorthand(waves: list[str], *, name: str = "cli-pipeline") -> dict[str, Any]:
    """Parse repeatable ``--wave`` strings into a raw pipeline spec dict.

    Grammar per wave: comma/semicolon-separated ``<kind>:<name>:<ref>`` tokens.
    Uses ``split(':', 2)`` so colons inside URLs or canonical refs stay intact.
    """
    if not waves:
        raise PipelineSpecError("at least one --wave is required")
    parsed_waves: list[dict[str, Any]] = []
    for wi, raw_wave in enumerate(waves):
        tokens = [t.strip() for t in re.split(r"[,;]", raw_wave or "") if t.strip()]
        if not tokens:
            raise PipelineSpecError(f"--wave {wi} has no items")
        items: list[dict[str, Any]] = []
        for ii, tok in enumerate(tokens):
            parts = tok.split(":", 2)
            if len(parts) != 3:
                raise PipelineSpecError(
                    f"invalid --wave item {tok!r}: expected <flow|action>:<name>:<ref>"
                )
            kind, target_name, ref = parts[0].strip().lower(), parts[1].strip(), parts[2].strip()
            if kind not in VALID_KINDS or not target_name or not ref:
                raise PipelineSpecError(
                    f"invalid --wave item {tok!r}: expected <flow|action>:<name>:<ref>"
                )
            item_id = f"w{wi}_i{ii}"
            if kind == "flow":
                items.append({"id": item_id, "kind": "flow", "template": target_name, "ref": ref})
            else:
                items.append({"id": item_id, "kind": "action", "action": target_name, "ref": ref})
        parsed_waves.append({"name": f"wave-{wi}", "items": items})
    return {"name": name or "cli-pipeline", "waves": parsed_waves}


def _normalize_hooks(raw_hooks: Any, label: str) -> list[dict[str, str]]:
    if raw_hooks is None:
        return []
    if isinstance(raw_hooks, str):
        cmd = raw_hooks.strip()
        return [{"cmd": cmd, "repo": ""}] if cmd else []
    if not isinstance(raw_hooks, list):
        raise PipelineSpecError(f"{label} must be a string or list of {{cmd, repo?}}")
    out: list[dict[str, str]] = []
    for idx, entry in enumerate(raw_hooks):
        if isinstance(entry, str):
            cmd = entry.strip()
            if cmd:
                out.append({"cmd": cmd, "repo": ""})
        elif isinstance(entry, dict):
            cmd = str(entry.get("cmd") or "").strip()
            if not cmd:
                raise PipelineSpecError(f"{label}[{idx}] missing non-empty 'cmd'")
            repo = str(entry.get("repo") or "").strip()
            out.append({"cmd": cmd, "repo": repo})
        else:
            raise PipelineSpecError(f"{label}[{idx}] must be a string or object")
    return out


def _normalize_gate(raw_gate: Any, wave_index: int, wave_name: str) -> dict[str, str] | None:
    if raw_gate is None or raw_gate is False:
        return None
    if raw_gate is True:
        return {"message": f"Approve gate before starting wave {wave_index} ({wave_name})."}
    if isinstance(raw_gate, dict):
        msg = str(raw_gate.get("message") or "").strip()
        return {
            "message": msg or f"Approve gate before starting wave {wave_index} ({wave_name})."
        }
    raise PipelineSpecError(f"wave {wave_index} approval_gate must be bool or object")


def _extract_interp_pairs(texts: list[str]) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for txt in texts:
        for m in INTERP_RE.finditer(txt):
            pairs.append((m.group(1), m.group(2)))
    return pairs


def normalize_and_validate_spec(raw: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize a raw pipeline spec dict, including DAG acyclicity."""
    if not isinstance(raw, dict):
        raise PipelineSpecError("pipeline spec must be a mapping/object")
    name = str(raw.get("name") or "").strip()
    if not name:
        raise PipelineSpecError("pipeline 'name' is required")

    on_failure = str(raw.get("on_failure") or "continue-independent").strip()
    if on_failure not in VALID_ON_FAILURE:
        raise PipelineSpecError(f"invalid on_failure {on_failure!r}")

    raw_mc = raw.get("max_concurrency", 4)
    raw_mpr = raw.get("max_per_repo", 2)
    if isinstance(raw_mc, bool) or isinstance(raw_mpr, bool):
        raise PipelineSpecError("max_concurrency and max_per_repo must be integers")
    try:
        max_concurrency = int(raw_mc)
        max_per_repo = int(raw_mpr)
    except (TypeError, ValueError) as exc:
        raise PipelineSpecError("max_concurrency and max_per_repo must be integers") from exc
    if max_concurrency < 0 or max_per_repo < 0:
        raise PipelineSpecError("max_concurrency and max_per_repo must be >= 0")

    raw_waves = raw.get("waves")
    if not isinstance(raw_waves, list) or not raw_waves:
        raise PipelineSpecError("pipeline must define at least one wave in 'waves'")

    notify_orchestrator = str(raw.get("notify_orchestrator") or "").strip()
    raw_notify_on = raw.get("notify_on")
    if raw_notify_on is None or raw_notify_on == "":
        notify_on: list[str] | None = None
    elif isinstance(raw_notify_on, str):
        notify_on = [t.strip() for t in raw_notify_on.split(",") if t.strip()]
    elif isinstance(raw_notify_on, list):
        notify_on = [str(t).strip() for t in raw_notify_on if str(t).strip()]
    else:
        raise PipelineSpecError("notify_on must be a list of event names or comma-separated string")

    raw_max_rec = raw.get("max_recovery_attempts", 3)
    if isinstance(raw_max_rec, bool):
        raise PipelineSpecError("max_recovery_attempts must be an integer")
    try:
        max_recovery_attempts = int(raw_max_rec)
    except (TypeError, ValueError) as exc:
        raise PipelineSpecError("max_recovery_attempts must be an integer") from exc
    if max_recovery_attempts < 0:
        raise PipelineSpecError("max_recovery_attempts must be >= 0")

    raw_auto_fix = raw.get("auto_fix_tool_bugs", False)
    if not isinstance(raw_auto_fix, bool):
        raise PipelineSpecError("auto_fix_tool_bugs must be a boolean")
    auto_fix_tool_bugs = raw_auto_fix

    idle_timeout = raw.get("idle_timeout") if raw.get("idle_timeout") not in (None, "") else None
    step_timeout = raw.get("step_timeout") if raw.get("step_timeout") not in (None, "") else None
    wave_timeout = raw.get("wave_timeout") if raw.get("wave_timeout") not in (None, "") else None

    waves: list[dict[str, Any]] = []
    items_by_id: dict[str, dict[str, Any]] = {}
    wave_item_ids: list[list[str]] = []
    explicit_deps: dict[str, list[str] | None] = {}

    for wi, rw in enumerate(raw_waves):
        if not isinstance(rw, dict):
            raise PipelineSpecError(f"wave {wi} must be an object")
        wname = str(rw.get("name") or f"wave-{wi}").strip()
        w_on_fail = str(rw.get("on_failure") or "").strip()
        if w_on_fail and w_on_fail not in VALID_ON_FAILURE:
            raise PipelineSpecError(f"wave {wi} invalid on_failure {w_on_fail!r}")
        gate = _normalize_gate(rw.get("approval_gate"), wi, wname)
        pre_hooks = _normalize_hooks(rw.get("pre_wave"), f"wave[{wi}].pre_wave")
        post_hooks = _normalize_hooks(rw.get("post_wave"), f"wave[{wi}].post_wave")
        raw_items = rw.get("items")
        if not isinstance(raw_items, list) or not raw_items:
            raise PipelineSpecError(f"wave {wi} ({wname}) must contain at least one item")

        w_ids: list[str] = []
        for ii, ri in enumerate(raw_items):
            if not isinstance(ri, dict):
                raise PipelineSpecError(f"wave {wi} item {ii} must be an object")
            item_id = str(ri.get("id") or "").strip()
            if not ITEM_ID_RE.match(item_id):
                raise PipelineSpecError(f"invalid item id {item_id!r}")
            if item_id in items_by_id:
                raise PipelineSpecError(f"duplicate item id {item_id!r}")
            kind = str(ri.get("kind") or "").strip().lower()
            if kind not in VALID_KINDS:
                raise PipelineSpecError(f"item {item_id!r} invalid kind {kind!r}")
            ref = str(ri.get("ref") or "").strip()
            if not ref:
                raise PipelineSpecError(f"item {item_id!r} missing non-empty 'ref'")

            spec_entry: dict[str, Any] = {
                "id": item_id,
                "kind": kind,
                "ref": ref,
                "repo": str(ri.get("repo") or "").strip(),
                "harness": str(ri.get("harness") or "").strip(),
                "model": str(ri.get("model") or "").strip(),
                "effort": str(ri.get("effort") or "").strip(),
                "run_mode": str(ri.get("run_mode") or "").strip().lower(),
                "extra_prompt": str(ri.get("extra_prompt") or ""),
                "inject_upstream_context": bool(ri.get("inject_upstream_context", True)),
                "required": bool(ri.get("required", False)),
                "args": [str(a) for a in (ri.get("args") or [])],
                "idle_timeout": ri.get("idle_timeout") if ri.get("idle_timeout") not in (None, "") else None,
                "step_timeout": ri.get("step_timeout") if ri.get("step_timeout") not in (None, "") else None,
            }
            if spec_entry["run_mode"] and spec_entry["run_mode"] not in VALID_RUN_MODES:
                raise PipelineSpecError(
                    f"item {item_id!r} invalid run_mode {spec_entry['run_mode']!r}"
                )
            if kind == "flow":
                tpl = str(ri.get("template") or "").strip()
                steps = ri.get("steps")
                has_tpl = bool(tpl)
                has_steps = isinstance(steps, list) and len(steps) > 0
                if has_tpl == has_steps:
                    raise PipelineSpecError(
                        f"flow item {item_id!r} must specify exactly one of 'template' or non-empty 'steps'"
                    )
                spec_entry["template"] = tpl
                spec_entry["steps"] = steps if has_steps else None
            else:
                act = str(ri.get("action") or "").strip()
                if not act:
                    raise PipelineSpecError(f"action item {item_id!r} missing 'action'")
                spec_entry["action"] = act

            if "depends_on" in ri:
                dep_raw = ri["depends_on"]
                if not isinstance(dep_raw, list):
                    raise PipelineSpecError(f"item {item_id!r} depends_on must be a list")
                explicit_deps[item_id] = [str(d).strip() for d in dep_raw if str(d).strip()]
            else:
                explicit_deps[item_id] = None

            spec_entry["wave_index"] = wi
            items_by_id[item_id] = spec_entry
            w_ids.append(item_id)

        wave_item_ids.append(w_ids)
        waves.append({
            "wave_index": wi,
            "name": wname,
            "on_failure": w_on_fail,
            "approval_gate": gate,
            "pre_wave": pre_hooks,
            "post_wave": post_hooks,
            "idle_timeout": rw.get("idle_timeout") if rw.get("idle_timeout") not in (None, "") else None,
            "step_timeout": rw.get("step_timeout") if rw.get("step_timeout") not in (None, "") else None,
            "wave_timeout": rw.get("wave_timeout") if rw.get("wave_timeout") not in (None, "") else None,
            "item_ids": w_ids,
        })

    # Build DAG edges (implicit previous wave when depends_on omitted)
    edges_set: set[tuple[str, str]] = set()
    deps_by_item: dict[str, list[str]] = {iid: [] for iid in items_by_id}
    for wi, w_ids in enumerate(wave_item_ids):
        prev_ids = wave_item_ids[wi - 1] if wi > 0 else []
        for iid in w_ids:
            exp = explicit_deps[iid]
            deps = prev_ids if exp is None else exp
            for d in deps:
                if d not in items_by_id:
                    raise PipelineSpecError(f"item {iid!r} depends_on unknown item {d!r}")
                if d == iid:
                    raise PipelineSpecError(f"item {iid!r} cannot depend on itself (cycle)")
                if items_by_id[d]["wave_index"] > wi:
                    raise PipelineSpecError(
                        f"item {iid!r} (wave {wi}) cannot depend on later-wave item {d!r} "
                        f"(wave {items_by_id[d]['wave_index']})"
                    )
                edges_set.add((d, iid))
                if d not in deps_by_item[iid]:
                    deps_by_item[iid].append(d)

    edges = sorted(edges_set)
    # Kahn's topological sort for cycle detection + ancestor computation
    indeg: dict[str, int] = {iid: 0 for iid in items_by_id}
    adj: dict[str, list[str]] = {iid: [] for iid in items_by_id}
    for src, dst in edges:
        adj[src].append(dst)
        indeg[dst] += 1
    q = deque(iid for iid, deg in indeg.items() if deg == 0)
    topo: list[str] = []
    while q:
        cur = q.popleft()
        topo.append(cur)
        for nxt in adj[cur]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                q.append(nxt)
    if len(topo) != len(items_by_id):
        raise PipelineSpecError("pipeline dependency graph contains a cycle")

    ancestors: dict[str, set[str]] = {iid: set() for iid in items_by_id}
    for node in topo:
        for nxt in adj[node]:
            ancestors[nxt].add(node)
            ancestors[nxt].update(ancestors[node])

    # Validate upstream-only {{items.<id>.<field>}} references and output field names
    for iid, item in items_by_id.items():
        item_texts = [
            str(item.get("ref") or ""),
            str(item.get("extra_prompt") or ""),
            *(str(a) for a in (item.get("args") or [])),
        ]
        for ref_id, field in _extract_interp_pairs(item_texts):
            if ref_id not in items_by_id:
                raise PipelineSpecError(f"item {iid!r} references unknown item {ref_id!r}")
            if ref_id not in ancestors[iid]:
                raise PipelineSpecError(
                    f"item {iid!r} interpolation {{{{items.{ref_id}.*}}}} must reference an upstream ancestor"
                )
            if field not in VALID_OUTPUT_FIELDS:
                raise PipelineSpecError(
                    f"item {iid!r} references unknown output field {field!r}"
                )
        item["depends_on"] = deps_by_item[iid]

    for w in waves:
        wi = w["wave_index"]
        for ref_id, field in _extract_interp_pairs([str(h.get("cmd") or "") for h in w["pre_wave"]]):
            if ref_id not in items_by_id:
                raise PipelineSpecError(f"wave {wi} pre_wave hook references unknown item {ref_id!r}")
            if items_by_id[ref_id]["wave_index"] >= wi:
                raise PipelineSpecError(
                    f"wave {wi} pre_wave hook interpolation {{{{items.{ref_id}.*}}}} must reference an earlier wave"
                )
            if field not in VALID_OUTPUT_FIELDS:
                raise PipelineSpecError(
                    f"wave {wi} pre_wave hook references unknown output field {field!r}"
                )
        for ref_id, field in _extract_interp_pairs([str(h.get("cmd") or "") for h in w["post_wave"]]):
            if ref_id not in items_by_id:
                raise PipelineSpecError(f"wave {wi} post_wave hook references unknown item {ref_id!r}")
            if items_by_id[ref_id]["wave_index"] > wi:
                raise PipelineSpecError(
                    f"wave {wi} post_wave hook interpolation {{{{items.{ref_id}.*}}}} cannot reference a later wave"
                )
            if field not in VALID_OUTPUT_FIELDS:
                raise PipelineSpecError(
                    f"wave {wi} post_wave hook references unknown output field {field!r}"
                )

    return {
        "name": name,
        "on_failure": on_failure,
        "max_concurrency": max_concurrency,
        "max_per_repo": max_per_repo,
        "notify_orchestrator": notify_orchestrator,
        "notify_on": notify_on,
        "idle_timeout": idle_timeout,
        "step_timeout": step_timeout,
        "wave_timeout": wave_timeout,
        "max_recovery_attempts": max_recovery_attempts,
        "auto_fix_tool_bugs": auto_fix_tool_bugs,
        "waves": waves,
        "items_by_id": items_by_id,
        "edges": edges,
        "topo_order": topo,
        "ancestors": {k: sorted(v) for k, v in ancestors.items()},
    }


def has_interpolation(text: str) -> bool:
    return bool(INTERP_RE.search(text or ""))


def render_template_string(
    template: str,
    outputs_by_item: dict[str, dict[str, Any]],
    *,
    item_meta: dict[str, dict[str, Any]] | None = None,
    quote_fn: Callable[[str], str] | None = None,
) -> str:
    """Replace ``{{items.<id>.<field>}}`` placeholders with upstream output values."""
    if not template or "{{" not in template:
        return template
    meta = item_meta or {}

    def _replace(match: re.Match[str]) -> str:
        item_id, field = match.group(1), match.group(2)
        out = outputs_by_item.get(item_id) or {}
        if out.get("status") == "skipped":
            if meta.get(item_id, {}).get("required"):
                raise PipelineSpecError(
                    f"required upstream item {item_id!r} was skipped; cannot resolve {{{{items.{item_id}.{field}}}}}"
                )
            return quote_fn("") if quote_fn is not None else ""
        val = out.get(field, "")
        if val is None:
            rendered = ""
        elif isinstance(val, list):
            rendered = ",".join(str(x) for x in val)
        else:
            rendered = str(val)
        return quote_fn(rendered) if quote_fn is not None else rendered

    return INTERP_RE.sub(_replace, template)


def format_upstream_context(
    dep_ids: list[str],
    outputs_by_item: dict[str, dict[str, Any]],
) -> str:
    """Build a compact Markdown upstream-outputs summary block for harness prompts."""
    lines: list[str] = []
    for dep_id in dep_ids:
        out = outputs_by_item.get(dep_id) or {}
        status = str(out.get("status") or "unknown")
        parts = [f"- `{dep_id}` (status={status})"]
        for key in ("pr_url", "merged_sha", "branch"):
            val = str(out.get(key) or "").strip()
            if val:
                parts.append(f"{key}={val}")
        arts = out.get("artifact_ids") or []
        if arts:
            parts.append(f"artifacts={','.join(str(a) for a in arts)}")
        lines.append(" | ".join(parts))
    if not lines:
        return ""
    return "Upstream pipeline outputs:\n" + "\n".join(lines)
