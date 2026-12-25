"""Fast, stateless, read-only single-turn reviewer (`workagent quick-review`).

Bundles a focused rubric plus target files / git diff into a single inline
prompt and invokes a configured harness (`omp`, `agy`, or `gmd`) with tool
and MCP loops disabled so the reviewer finishes in one turn.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from .errors import HarnessError

VALID_REVIEW_TYPES = ("spec-plan", "task")
DEFAULT_MAX_BYTES = 100_000
DEFAULT_TIMEOUT_S = 120
DEFAULT_AGY_FAST_MODEL = "gemini-3.8-flash-low"
DEFAULT_GMD_MODE = "fast"

SPEC_PLAN_RUBRIC = """You are a fast, strict technical reviewer performing a SINGLE-TURN combined review of a design spec and its implementation plan TOGETHER.

Check ALL of the following in one pass:
1. Cross-document contradictions (goals, scope, behavior, data models, error handling, or CLI/API contracts that conflict between the spec and plan).
2. Missing acceptance criteria (requirements in the spec not covered by plan steps or verification checks).
3. Mismatched file paths, module names, symbols, flags, or API shapes between the spec and plan.
4. Drifted guardrails (safety rules, read-only invariants, backwards compatibility, size/budget limits, or test isolation requirements violated or omitted).
5. Ambiguous or unactionable plan steps that would force an implementer to guess."""

TASK_RUBRIC = """You are a fast, strict technical reviewer performing a SINGLE-TURN review of a single task's diff or target files.

Check ALL of the following in one pass:
1. Correctness and logic bugs (wrong conditions, off-by-one errors, unhandled None/empty cases, broken state transitions).
2. Edge cases and error handling (invalid inputs, timeouts, subprocess failures, missing files, exit codes).
3. Contract alignment (matches the provided spec/plan section, CLI/API flags, JSON shapes, and read-only/safety invariants).
4. Test coverage (critical paths and failure modes covered without hiding bugs).
5. Unintended side effects or scope creep."""

VERDICT_CONTRACT_INSTRUCTIONS = """IMPORTANT EXECUTION RULES:
- Everything you need is included inline below. Do NOT call any tools, read external files, run commands, or make MCP round-trips.
- Finish in ONE turn.
- Respond with ONLY a single raw JSON object (no surrounding prose) matching this exact schema:
{
  "verdict": "approved" | "changes_requested",
  "summary": "1-2 sentence overall assessment",
  "contradictions": ["cross-document or spec-vs-code mismatches (empty list if none)"],
  "blockers": ["must-fix correctness, safety, or contract issues (empty list if none)"],
  "suggestions": ["optional non-blocking improvements (empty list if none)"]
}"""

_FENCE_RE = re.compile(r"```(?:json)?\s*\n?(.*?)\n?```", re.DOTALL | re.IGNORECASE)


def _positive_int(raw: Any, default: int) -> int:
    try:
        val = int(raw)
        if val > 0:
            return val
    except (TypeError, ValueError):
        pass
    return default


def read_git_diff(diff_spec: str, workdir: str) -> str:
    """Run read-only `git diff` for *diff_spec* inside *workdir*."""
    spec = (diff_spec or "").strip()
    if not spec:
        raise HarnessError("empty --diff specification", exit_code=2)
    if spec in ("staged", "--staged", "cached", "--cached"):
        cmd = ["git", "diff", "--staged"]
    elif spec.startswith("-"):
        raise HarnessError(
            f"invalid --diff value {spec!r}: flags are not allowed (use a range like HEAD~1..HEAD or 'staged')",
            exit_code=2,
        )
    else:
        cmd = ["git", "diff", spec]
    try:
        proc = subprocess.run(
            cmd,
            cwd=workdir or None,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except OSError as exc:
        raise HarnessError(f"failed to run git diff: {exc}", exit_code=2) from exc
    except subprocess.TimeoutExpired as exc:
        raise HarnessError("git diff timed out after 30s", exit_code=2) from exc
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise HarnessError(
            f"git diff failed (exit {proc.returncode}): {err or 'unknown error'}",
            exit_code=2,
        )
    return proc.stdout


def extract_markdown_section(text: str, heading: str) -> str:
    """Extract the first Markdown section whose heading matches *heading*.

    Returns *text* unchanged when *heading* is empty or no matching heading exists.
    """
    needle = (heading or "").strip().lower()
    if not needle:
        return text
    lines = text.splitlines(keepends=True)
    start_idx: int | None = None
    start_level = 0
    for idx, line in enumerate(lines):
        m = re.match(r"^(#{1,6})\s+(.*)$", line.rstrip("\r\n"))
        if not m:
            continue
        level = len(m.group(1))
        title = m.group(2).strip().lower()
        if start_idx is None:
            if needle in title:
                start_idx = idx
                start_level = level
        elif level <= start_level:
            return "".join(lines[start_idx:idx]).strip()
    if start_idx is not None:
        return "".join(lines[start_idx:]).strip()
    return text


def _truncate_utf8(text: str, budget_bytes: int) -> tuple[str, bool]:
    raw = text.encode("utf-8", errors="replace")
    if len(raw) <= budget_bytes:
        return text, False
    marker = f"\n...[TRUNCATED: showing {budget_bytes} of {len(raw)} bytes]...\n"
    keep = max(0, budget_bytes - len(marker.encode("utf-8")))
    clipped = raw[:keep].decode("utf-8", errors="ignore")
    return f"{clipped}{marker}", True


def _read_text_file(path: Path) -> str:
    if not path.is_file():
        raise HarnessError(f"file not found: {path}", exit_code=2)
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise HarnessError(f"cannot read {path}: {exc}", exit_code=2) from exc


def build_bundle(
    review_type: str,
    *,
    files: list[Path],
    diff_text: str | None = None,
    diff_label: str = "",
    spec_files: list[Path] | None = None,
    task_section: str = "",
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> tuple[str, dict[str, Any]]:
    """Bundle rubric + target files/diff into a single inline prompt string."""
    if review_type not in VALID_REVIEW_TYPES:
        raise HarnessError(
            f"invalid review type {review_type!r} (expected: {', '.join(VALID_REVIEW_TYPES)})",
            exit_code=2,
        )
    budget = _positive_int(max_bytes, DEFAULT_MAX_BYTES)
    rubric = SPEC_PLAN_RUBRIC if review_type == "spec-plan" else TASK_RUBRIC
    header = f"{rubric}\n\n{VERDICT_CONTRACT_INSTRUCTIONS}\n"

    sections: list[tuple[str, str]] = []
    targets: list[str] = []

    for sf in spec_files or []:
        content = _read_text_file(sf)
        if task_section:
            content = extract_markdown_section(content, task_section)
            label = f"SPEC/PLAN ({sf}, section: {task_section})"
        else:
            label = f"SPEC/PLAN ({sf})"
        sections.append((label, content))
        targets.append(str(sf))

    if diff_text is not None:
        label = f"DIFF ({diff_label or 'git diff'})"
        body = diff_text if diff_text.strip() else "(empty diff)"
        sections.append((label, body))
        targets.append(f"diff:{diff_label or 'git diff'}")

    for fp in files:
        content = _read_text_file(fp)
        sections.append((f"FILE ({fp})", content))
        targets.append(str(fp))

    if not sections:
        raise HarnessError("nothing to review: pass --files and/or --diff", exit_code=2)

    overhead = len(header.encode("utf-8")) + sum(
        len(f"\n---\n## {lbl}\n```\n\n```\n".encode("utf-8")) for lbl, _ in sections
    )
    remaining = max(256, budget - overhead)
    sizes = [len(body.encode("utf-8", errors="replace")) for _, body in sections]
    total_body = sum(sizes)
    truncated = False

    rendered_sections: list[str] = []
    if total_body <= remaining:
        for lbl, body in sections:
            rendered_sections.append(f"\n---\n## {lbl}\n```\n{body}\n```\n")
    else:
        # Allocate proportionally, guaranteeing a small floor per section.
        floor = min(512, remaining // len(sections))
        for (lbl, body), sz in zip(sections, sizes):
            share = max(floor, int(remaining * (sz / total_body))) if total_body > 0 else floor
            clipped, did_clip = _truncate_utf8(body, share)
            truncated = truncated or did_clip
            rendered_sections.append(f"\n---\n## {lbl}\n```\n{clipped}\n```\n")

    bundle = header + "".join(rendered_sections)
    meta = {
        "bundle_bytes": len(bundle.encode("utf-8")),
        "max_bytes": budget,
        "truncated": truncated,
        "targets": targets,
    }
    return bundle, meta


def resolve_quick_harness(explicit: str | None = None, cfg: dict | None = None) -> str:
    """Resolve the harness for quick-review, preferring fast CLI harnesses."""
    from . import backend, store
    from .acp_harness import OmpAcpHarness
    from .agy_harness import AgyAcpHarness
    from .gmd_harness import GmdHarness, resolve_gmd_binary

    backend._load_harnesses()
    qr_cfg = cfg if cfg is not None else store.quick_review_config()
    chosen = (
        (explicit or "").strip()
        or os.environ.get("WORKAGENT_QUICK_REVIEW_HARNESS", "").strip()
        or str(qr_cfg.get("harness") or "").strip()
    )
    if not chosen:
        if shutil.which(OmpAcpHarness.binary) is not None:
            chosen = OmpAcpHarness.name
        elif shutil.which(AgyAcpHarness.binary) is not None:
            chosen = AgyAcpHarness.name
        else:
            default_h = store.default_harness()
            if default_h in backend.HARNESSES:
                chosen = default_h
            elif shutil.which(resolve_gmd_binary()) is not None:
                chosen = GmdHarness.name
            else:
                chosen = default_h
    if chosen not in backend.HARNESSES:
        raise HarnessError(
            f"unknown harness {chosen!r} (supported: {', '.join(sorted(backend.HARNESSES))})",
            exit_code=2,
        )
    return chosen


def resolve_quick_options(
    harness: str,
    *,
    model: str | None = None,
    effort: str | None = None,
    gmd_mode: str | None = None,
    timeout_s: int | None = None,
    max_bytes: int | None = None,
    cfg: dict | None = None,
) -> dict[str, Any]:
    """Merge CLI flags > env vars > config.json[quick_review] > fast defaults."""
    from . import store
    from .agy_harness import AgyAcpHarness

    qr_cfg = cfg if cfg is not None else store.quick_review_config()
    eff_model = (
        (model if model is not None else "").strip()
        or os.environ.get("WORKAGENT_QUICK_REVIEW_MODEL", "").strip()
        or str(qr_cfg.get("model") or "").strip()
    )
    if not eff_model and harness == AgyAcpHarness.name:
        eff_model = DEFAULT_AGY_FAST_MODEL
    eff_effort = (
        (effort if effort is not None else "").strip()
        or os.environ.get("WORKAGENT_QUICK_REVIEW_EFFORT", "").strip()
        or str(qr_cfg.get("effort") or "").strip()
    )
    eff_mode = (
        (gmd_mode if gmd_mode is not None else "").strip().lower()
        or os.environ.get("WORKAGENT_QUICK_REVIEW_GMD_MODE", "").strip().lower()
        or str(qr_cfg.get("gmd_mode") or DEFAULT_GMD_MODE).strip().lower()
        or DEFAULT_GMD_MODE
    )
    raw_timeout = (
        timeout_s
        if timeout_s is not None
        else os.environ.get("WORKAGENT_QUICK_REVIEW_TIMEOUT_S") or qr_cfg.get("timeout_s")
    )
    raw_max_bytes = (
        max_bytes
        if max_bytes is not None
        else os.environ.get("WORKAGENT_QUICK_REVIEW_MAX_BYTES") or qr_cfg.get("max_bytes")
    )
    return {
        "model": eff_model,
        "effort": eff_effort,
        "gmd_mode": eff_mode,
        "timeout_s": _positive_int(raw_timeout, DEFAULT_TIMEOUT_S),
        "max_bytes": _positive_int(raw_max_bytes, DEFAULT_MAX_BYTES),
    }


def build_quick_argv(
    harness: str,
    *,
    prompt_text: str,
    bundle_path: str,
    model: str = "",
    effort: str = "",
    gmd_mode: str = DEFAULT_GMD_MODE,
    timeout_s: int = DEFAULT_TIMEOUT_S,
    dry_run: bool = False,
) -> list[str]:
    """Build single-turn, tool/MCP-disabled argv for *harness*."""
    from . import backend
    from .acp_harness import OmpAcpHarness
    from .agy_harness import AgyAcpHarness
    from .gmd_harness import GmdHarness, resolve_gmd_binary
    from .gmd_helpers import VALID_GMD_THINKING_LEVELS, gmd_profile

    backend._load_harnesses()
    prompt_bytes = len(prompt_text.encode("utf-8"))
    display_prompt = f"<bundle:{prompt_bytes}B>" if dry_run else prompt_text
    display_file = "<bundle>" if dry_run else bundle_path

    if harness == OmpAcpHarness.name:
        argv = [
            OmpAcpHarness.binary, "-p",
            "--approval-mode=yolo", "--auto-approve",
            *(["--smol"] if not model else []),
            "--no-skills", "--no-tools", "--no-rules",
            "--no-context-files", "--no-lsp", "--no-extensions", "--no-pty",
        ]
        if model and model.lower() != backend.NO_MODEL:
            argv.append(f"--model={model}")
        if effort and effort.lower() != backend.NO_EFFORT:
            argv.append(f"--thinking={effort}")
        argv.append(display_prompt)
        return argv

    if harness == AgyAcpHarness.name:
        argv = [
            AgyAcpHarness.binary,
            "--dangerously-skip-permissions",
            "--disable-slash-commands",
            "--output-format", "stream-json",
        ]
        if model and model.lower() != backend.NO_MODEL:
            argv.extend(["--model", model])
        if effort and effort.lower() != backend.NO_EFFORT:
            argv.extend(["--effort", effort])
        argv.append(f"-p={display_prompt}")
        return argv

    if harness == GmdHarness.name:
        argv = [
            resolve_gmd_binary(),
            "ask",
            "--headless",
            "--no-prefix",
            "--mode", gmd_mode or DEFAULT_GMD_MODE,
            "--file", display_file,
            "--json",
            "--timeout", str(_positive_int(timeout_s, DEFAULT_TIMEOUT_S)),
        ]
        profile = gmd_profile()
        if profile:
            argv.extend(["--profile", profile])
        if model and model.lower() != backend.NO_MODEL:
            argv.extend(["--model", model])
        if effort and effort.lower() in VALID_GMD_THINKING_LEVELS:
            argv.extend(["--thinking-level", effort.lower()])
        return argv

    raise HarnessError(f"unsupported quick-review harness: {harness!r}", exit_code=2)


def extract_response_text(harness: str, stdout: str) -> str:
    """Extract assistant reply text from *harness* raw stdout."""
    from .acp_harness import OmpAcpHarness
    from .agy_harness import AgyAcpHarness
    from .gmd_harness import GmdHarness

    raw = stdout or ""
    if harness == OmpAcpHarness.name:
        return raw.strip()

    if harness == AgyAcpHarness.name:
        deltas: list[str] = []
        final_resp = ""
        saw_event = False
        for line in raw.splitlines():
            s = line.strip()
            if not s or not s.startswith("{"):
                continue
            try:
                obj = json.loads(s)
            except ValueError:
                continue
            if not isinstance(obj, dict):
                continue
            ev = obj.get("event")
            if ev == "step_update":
                saw_event = True
                su = obj.get("step_update") or {}
                if su.get("step_type") == "agent_response":
                    d = su.get("text_delta")
                    if isinstance(d, str):
                        deltas.append(d)
            elif ev == "result":
                saw_event = True
                res = obj.get("result") or {}
                r = res.get("response")
                if isinstance(r, str) and r.strip():
                    final_resp = r
            elif "response" in obj and isinstance(obj.get("response"), str):
                final_resp = obj["response"]
        if final_resp.strip():
            return final_resp.strip()
        if deltas:
            return "".join(deltas).strip()
        if saw_event:
            return ""
        return raw.strip()

    if harness == GmdHarness.name:
        stripped = raw.strip()
        if stripped.startswith("{"):
            try:
                obj = json.loads(stripped)
                if isinstance(obj, dict) and "type" not in obj and "verdict" not in obj:
                    for key in ("response", "summary", "reply_excerpt", "text"):
                        val = obj.get(key)
                        if isinstance(val, str) and val.strip():
                            return val.strip()
            except ValueError:
                pass
        deltas = []
        done_text = ""
        for line in raw.splitlines():
            s = line.strip()
            if not s or not s.startswith("{"):
                continue
            try:
                obj = json.loads(s)
            except ValueError:
                continue
            if not isinstance(obj, dict):
                continue
            t = obj.get("type")
            if t == "delta" and isinstance(obj.get("text"), str):
                deltas.append(obj["text"])
            elif t == "done":
                for key in ("response", "summary", "reply_excerpt"):
                    val = obj.get(key)
                    if isinstance(val, str) and val.strip():
                        done_text = val.strip()
                        break
        if done_text:
            return done_text
        if deltas:
            return "".join(deltas).strip()
        return stripped

    return raw.strip()


def _as_list(val: Any) -> list[Any]:
    if val is None or val is False:
        return []
    if isinstance(val, str):
        return [val] if val.strip() else []
    if isinstance(val, list):
        return [item for item in val if not (isinstance(item, str) and not item.strip())]
    return [val]


def parse_verdict(raw_text: str) -> dict[str, Any]:
    """Parse structured quick-review JSON verdict from assistant reply text."""
    text = (raw_text or "").strip()
    if not text:
        raise HarnessError("reviewer returned empty response", exit_code=1)

    candidates: list[str] = []
    for m in _FENCE_RE.finditer(text):
        candidates.append(m.group(1).strip())
    candidates.append(text)
    brace_start = text.find("{")
    brace_end = text.rfind("}")
    if brace_start != -1 and brace_end > brace_start:
        candidates.append(text[brace_start : brace_end + 1])

    parsed: dict[str, Any] | None = None
    for cand in candidates:
        try:
            obj = json.loads(cand)
        except ValueError:
            continue
        if isinstance(obj, dict):
            parsed = obj
            break

    if parsed is None:
        raise HarnessError("reviewer returned invalid verdict payload (expected JSON object)", exit_code=1)

    verdict_raw = str(parsed.get("verdict") or "").strip().lower().replace("-", "_").replace(" ", "_")
    contradictions = _as_list(parsed.get("contradictions"))
    blockers = _as_list(parsed.get("blockers"))
    suggestions = _as_list(parsed.get("suggestions"))

    if verdict_raw in ("approved", "approve", "pass", "ok", "lgtm"):
        verdict = "approved"
    elif verdict_raw in ("changes_requested", "request_changes", "reject", "fail", "needs_changes"):
        verdict = "changes_requested"
    elif "verdict" not in parsed and any(k in parsed for k in ("blockers", "contradictions")):
        verdict = "changes_requested" if (blockers or contradictions) else "approved"
    else:
        raise HarnessError(
            f"reviewer returned invalid verdict value: {parsed.get('verdict')!r}",
            exit_code=1,
        )

    return {
        "verdict": verdict,
        "summary": str(parsed.get("summary") or "").strip(),
        "contradictions": contradictions,
        "blockers": blockers,
        "suggestions": suggestions,
    }


def run_quick_review(
    review_type: str,
    *,
    files: list[Path],
    diff_spec: str | None = None,
    spec_files: list[Path] | None = None,
    task_section: str = "",
    workdir: str | None = None,
    harness: str | None = None,
    model: str | None = None,
    effort: str | None = None,
    gmd_mode: str | None = None,
    timeout_s: int | None = None,
    max_bytes: int | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Execute (or dry-run) a single-turn quick-review and return structured result."""
    from . import backend, env as _env

    eff_workdir = workdir or os.getcwd()
    eff_harness = resolve_quick_harness(harness)
    opts = resolve_quick_options(
        eff_harness,
        model=model,
        effort=effort,
        gmd_mode=gmd_mode,
        timeout_s=timeout_s,
        max_bytes=max_bytes,
    )

    diff_text: str | None = None
    if diff_spec:
        diff_text = read_git_diff(diff_spec, eff_workdir)

    bundle_text, meta = build_bundle(
        review_type,
        files=files,
        diff_text=diff_text,
        diff_label=diff_spec or "",
        spec_files=spec_files,
        task_section=task_section,
        max_bytes=opts["max_bytes"],
    )

    if dry_run:
        from .gmd_harness import GmdHarness

        preview_argv = build_quick_argv(
            eff_harness,
            prompt_text=bundle_text,
            bundle_path="<bundle>",
            model=opts["model"],
            effort=opts["effort"],
            gmd_mode=opts["gmd_mode"],
            timeout_s=opts["timeout_s"],
            dry_run=True,
        )
        return {
            "dry_run": True,
            "review_type": review_type,
            "harness": eff_harness,
            "model": opts["model"],
            "effort": opts["effort"],
            "gmd_mode": opts["gmd_mode"] if eff_harness == GmdHarness.name else "",
            "timeout_s": opts["timeout_s"],
            "command": preview_argv,
            "command_str": shlex.join(preview_argv),
            "bundle_bytes": meta["bundle_bytes"],
            "max_bytes": meta["max_bytes"],
            "truncated": meta["truncated"],
            "targets": meta["targets"],
        }

    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="workagent-quick-review-") as tmpdir:
        bundle_path = str(Path(tmpdir) / "bundle.md")
        Path(bundle_path).write_text(bundle_text, encoding="utf-8")
        argv = build_quick_argv(
            eff_harness,
            prompt_text=bundle_text,
            bundle_path=bundle_path,
            model=opts["model"],
            effort=opts["effort"],
            gmd_mode=opts["gmd_mode"],
            timeout_s=opts["timeout_s"],
            dry_run=False,
        )
        backend.check_binary(argv[0])
        merged_env = _env.merged_env(None)
        try:
            proc = subprocess.Popen(
                argv,
                cwd=tmpdir,
                env=merged_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                start_new_session=True,
            )
            try:
                stdout_text, stderr_text = proc.communicate(timeout=opts["timeout_s"])
            except subprocess.TimeoutExpired as exc:
                import signal
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except OSError:
                    pass
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except OSError:
                        pass
                    proc.wait(timeout=5)
                raise HarnessError(
                    f"quick-review timed out after {opts['timeout_s']}s ({eff_harness})",
                    exit_code=1,
                ) from exc
            rc = proc.returncode
        except OSError as exc:
            raise HarnessError(f"failed to run {argv[0]}: {exc}", exit_code=1) from exc

    elapsed_ms = int((time.monotonic() - t0) * 1000)
    if rc != 0:
        err_tail = (stderr_text or stdout_text or "").strip()[-500:]
        raise HarnessError(
            f"quick-review failed (harness={eff_harness}, exit={rc}): "
            f"{err_tail or 'no error output'}",
            exit_code=1,
        )

    reply = extract_response_text(eff_harness, stdout_text or "")
    verdict = parse_verdict(reply)
    return {
        **verdict,
        "review_type": review_type,
        "harness": eff_harness,
        "model": opts["model"],
        "elapsed_ms": elapsed_ms,
        "bundle_bytes": meta["bundle_bytes"],
        "truncated": meta["truncated"],
        "targets": meta["targets"],
    }
