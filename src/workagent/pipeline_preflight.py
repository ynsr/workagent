"""Pre-flight validator for multi-wave pipelines (schema, refs, collisions)."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from . import backend, refs, store
from . import pipeline_spec as ps
from . import pipeline_watchdog as pw
from .notify_service import VALID_NOTIFY_EVENTS
from .orchestrator_uri import OrchestratorUriError, parse_orchestrator_uri


def _resolve_repo_key(raw_repo: str, parsed_ref: dict[str, Any] | None, reg: dict[str, Any]) -> tuple[str, str]:
    """Return ``(repo_key, error)`` for an item's target repo."""
    if raw_repo:
        if raw_repo in reg:
            return raw_repo, ""
        p = Path(raw_repo).expanduser()
        if p.is_dir():
            resolved = str(p.resolve())
            for k, info in reg.items():
                if isinstance(info, dict) and info.get("path"):
                    try:
                        if str(Path(str(info["path"])).expanduser().resolve()) == resolved:
                            return k, ""
                    except OSError:
                        continue
            return resolved, ""
        return "", f"unknown or missing repo {raw_repo!r}"
    if parsed_ref:
        repo_hint = str(parsed_ref.get("repo") or "").strip()
        if repo_hint:
            # Match owner/repo or repo tail against registered repo keys
            tail = repo_hint.rsplit("/", 1)[-1]
            if repo_hint in reg:
                return repo_hint, ""
            if tail in reg:
                return tail, ""
            return repo_hint, ""
    return "", ""


def _canonical_target(ref: str, repo_key: str, parsed_ref: dict[str, Any] | None) -> str:
    """Compute a canonical target key for collision detection."""
    if ps.has_interpolation(ref):
        return ""
    if parsed_ref:
        try:
            key = refs.issue_key(parsed_ref, repo=repo_key)
            if key:
                return key
        except Exception:
            pass
    return ref.strip()


def _is_ancestor(ancestors: dict[str, list[str]], a: str, b: str) -> bool:
    return a in ancestors.get(b, []) or b in ancestors.get(a, [])


def _default_remote_checker(ref: str, parsed: dict[str, Any], cwd: str | None = None) -> tuple[bool, str]:
    """Verify remote issue/PR existence via refs.fetch_issue / refs.fetch_pr_info."""
    try:
        kind = str(parsed.get("kind") or "").lower()
        if kind in ("pr", "mr", "github_pr", "gitlab_mr"):
            info = refs.fetch_pr_info(parsed, cwd=cwd)
            if info:
                return True, ""
            return False, f"PR/MR not found: {ref}"
        if kind in ("issue", "jira", "github_issue", "gitlab_issue"):
            info = refs.fetch_issue(parsed)
            if info:
                return True, ""
            return False, f"issue not found: {ref}"
        return True, ""
    except Exception as exc:
        return False, f"remote check failed for {ref}: {exc}"


def run_preflight(
    raw_spec: dict[str, Any],
    *,
    force: bool = False,
    skip_remote_check: bool = False,
    exclude_pipeline_id: str = "",
    remote_checker: Callable[[str, dict[str, Any]], tuple[bool, str]] | None = None,
) -> dict[str, Any]:
    """Run all 5 pre-flight validation checks and return a structured report."""
    errors: list[str] = []
    warnings: list[str] = []
    collision = False

    try:
        norm = ps.normalize_and_validate_spec(raw_spec)
    except ps.PipelineSpecError as exc:
        return {
            "ok": False,
            "collision": False,
            "errors": [str(exc)],
            "warnings": [],
            "normalized": None,
            "waves": [],
            "items": [],
        }

    try:
        reg = store.load_repos()
    except Exception:
        reg = {}
    if not isinstance(reg, dict):
        reg = {}

    try:
        backend._load_harnesses()
    except Exception:
        pass
    known_harnesses = set(backend.HARNESSES.keys()) if isinstance(backend.HARNESSES, dict) else set()

    # Validate orchestrator URI, notify_on events, and watchdog durations
    raw_uri = str(norm.get("notify_orchestrator") or "").strip()
    if raw_uri:
        try:
            parsed_uri = parse_orchestrator_uri(raw_uri)
            norm["notify_orchestrator"] = parsed_uri.canonical
        except OrchestratorUriError as exc:
            errors.append(f"invalid notify_orchestrator URI {raw_uri!r}: {exc}")

    notify_on = norm.get("notify_on")
    if notify_on is not None:
        bad_events = [e for e in notify_on if e not in VALID_NOTIFY_EVENTS]
        if bad_events:
            errors.append(f"invalid notify_on event(s): {', '.join(bad_events)}")

    for key in ("idle_timeout", "step_timeout", "wave_timeout"):
        val = norm.get(key)
        if val is not None and val != "":
            try:
                pw.parse_duration_seconds(val)
            except ValueError as exc:
                errors.append(f"invalid {key} {val!r}: {exc}")

    for w in norm["waves"]:
        for key in ("idle_timeout", "step_timeout", "wave_timeout"):
            val = w.get(key)
            if val is not None and val != "":
                try:
                    pw.parse_duration_seconds(val)
                except ValueError as exc:
                    errors.append(f"wave {w['wave_index']}: invalid {key} {val!r}: {exc}")

    for iid, it in norm["items_by_id"].items():
        for key in ("idle_timeout", "step_timeout"):
            val = it.get(key)
            if val is not None and val != "":
                try:
                    pw.parse_duration_seconds(val)
                except ValueError as exc:
                    errors.append(f"item {iid!r}: invalid {key} {val!r}: {exc}")

    item_summaries: list[dict[str, Any]] = []
    targets_to_check: list[str] = []
    wave_targets: dict[int, list[tuple[str, str]]] = {}

    for item_id in norm["topo_order"]:
        item = norm["items_by_id"][item_id]
        ref = item["ref"]
        parsed: dict[str, Any] | None = None
        if not ps.has_interpolation(ref):
            try:
                parsed = refs.parse_ref(ref)
            except Exception as exc:
                errors.append(f"item {item_id!r}: invalid ref {ref!r} ({exc})")

        repo_key, repo_err = _resolve_repo_key(item.get("repo") or "", parsed, reg)
        if repo_err:
            errors.append(f"item {item_id!r}: {repo_err}")

        if item["kind"] == "flow" and item.get("template"):
            tpl = store.get_template(item["template"])
            if tpl is None:
                errors.append(f"item {item_id!r}: unknown flow template {item['template']!r}")

        if item.get("harness") and item["harness"] not in known_harnesses:
            errors.append(
                f"item {item_id!r}: unknown harness {item['harness']!r} "
                f"(available: {', '.join(sorted(known_harnesses)) or 'none'})"
            )

        if not skip_remote_check and parsed is not None:
            cwd = None
            if repo_key in reg and isinstance(reg[repo_key], dict):
                cwd = str(reg[repo_key].get("path") or "") or None
            if remote_checker is not None:
                ok_rem, msg_rem = remote_checker(ref, parsed)
            else:
                ok_rem, msg_rem = _default_remote_checker(ref, parsed, cwd=cwd)
            if not ok_rem:
                errors.append(f"item {item_id!r}: {msg_rem}")

        canonical = _canonical_target(ref, repo_key, parsed)
        item["canonical_target"] = canonical
        item["repo_key"] = repo_key
        if canonical:
            targets_to_check.append(canonical)
            wave_targets.setdefault(item["wave_index"], []).append((item_id, canonical))

        item_summaries.append({
            "item_id": item_id,
            "wave_index": item["wave_index"],
            "kind": item["kind"],
            "ref": ref,
            "canonical_target": canonical,
            "repo_key": repo_key,
            "depends_on": item.get("depends_on") or [],
        })

    # 4. Intra-wave duplicate target guard (skip pairs ordered by depends_on)
    ancestors = norm["ancestors"]
    for wi, pairs in wave_targets.items():
        seen: dict[str, list[str]] = {}
        for iid, target in pairs:
            for prev_id in seen.get(target, []):
                if not _is_ancestor(ancestors, prev_id, iid):
                    msg = (
                        f"wave {wi}: duplicate parallel target {target!r} "
                        f"claimed by items {prev_id!r} and {iid!r}"
                    )
                    if force:
                        warnings.append(f"{msg} (overridden by --force)")
                    else:
                        collision = True
                        errors.append(msg)
            seen.setdefault(target, []).append(iid)

    # 5. Cross-pipeline active target collision guard
    active_hits = store.find_active_target_collisions(
        targets_to_check, exclude_pipeline_id=exclude_pipeline_id
    )
    for hit in active_hits:
        msg = (
            f"target {hit['canonical_target']!r} is already claimed by active pipeline "
            f"{hit['pipeline_id']} (item {hit['item_id']!r}, status={hit['pipeline_status']})"
        )
        if force:
            warnings.append(f"{msg} (overridden by --force)")
        else:
            collision = True
            errors.append(msg)

    wave_out: list[dict[str, Any]] = []
    for w in norm["waves"]:
        wi = w["wave_index"]
        wave_out.append({
            "wave_index": wi,
            "name": w["name"],
            "item_count": len(w["item_ids"]),
            "approval_gate": bool(w.get("approval_gate")),
            "items": [it for it in item_summaries if it["wave_index"] == wi],
        })

    return {
        "ok": not errors,
        "collision": collision,
        "errors": errors,
        "warnings": warnings,
        "normalized": norm,
        "waves": wave_out,
        "items": item_summaries,
    }
