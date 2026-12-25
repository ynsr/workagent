"""Bundle construction helpers for `workagent quick-review`.

Handles rubrics, read-only `git diff` capture, Markdown section extraction,
dynamic fencing, and UTF-8-safe proportional truncation within `max_bytes`.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

from .errors import HarnessError

VALID_REVIEW_TYPES = ("spec-plan", "task")
DEFAULT_MAX_BYTES = 100_000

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

_BACKTICK_RUN_RE = re.compile(r"`+")


def _positive_int(raw: Any, default: int) -> int:
    try:
        val = int(raw)
        if val > 0:
            return val
    except (TypeError, ValueError):
        pass
    return default


def _fence_for(body: str) -> str:
    """Return a backtick fence strictly longer than any backtick run in *body*."""
    longest = max((len(m.group(0)) for m in _BACKTICK_RUN_RE.finditer(body)), default=0)
    return "`" * max(3, longest + 1)


def _resolve_input_path(path: Path, workdir: str | None) -> Path:
    """Resolve relative *path* against explicit *workdir* first, then cwd."""
    if workdir and not path.is_absolute():
        candidate = Path(workdir) / path
        if candidate.is_file():
            return candidate
    return path


def read_git_diff(diff_spec: str, workdir: str) -> str:
    """Run read-only `git diff` for *diff_spec* inside *workdir*."""
    spec = (diff_spec or "").strip()
    if not spec:
        raise HarnessError("empty --diff specification", exit_code=2)
    if spec in ("staged", "--staged", "cached", "--cached"):
        cmd = ["git", "diff", "--staged", "--"]
    elif spec.startswith("-"):
        raise HarnessError(
            f"invalid --diff value {spec!r}: flags are not allowed (use a range like HEAD~1..HEAD or 'staged')",
            exit_code=2,
        )
    else:
        cmd = ["git", "diff", spec, "--"]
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
    if budget_bytes <= 0:
        return "", True
    probe = f"\n...[TRUNCATED: showing {budget_bytes} of {len(raw)} bytes]...\n"
    probe_bytes = len(probe.encode("utf-8"))
    if budget_bytes <= probe_bytes:
        return raw[:budget_bytes].decode("utf-8", errors="ignore"), True
    keep = budget_bytes - probe_bytes
    clipped = raw[:keep].decode("utf-8", errors="ignore")
    kept_bytes = len(clipped.encode("utf-8"))
    marker = f"\n...[TRUNCATED: showing {kept_bytes} of {len(raw)} bytes]...\n"
    if kept_bytes + len(marker.encode("utf-8")) > budget_bytes:
        keep = max(0, budget_bytes - len(marker.encode("utf-8")))
        clipped = raw[:keep].decode("utf-8", errors="ignore")
        kept_bytes = len(clipped.encode("utf-8"))
        marker = f"\n...[TRUNCATED: showing {kept_bytes} of {len(raw)} bytes]...\n"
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
    workdir: str | None = None,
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
        resolved = _resolve_input_path(sf, workdir)
        content = _read_text_file(resolved)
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
        resolved = _resolve_input_path(fp, workdir)
        content = _read_text_file(resolved)
        sections.append((f"FILE ({fp})", content))
        targets.append(str(fp))

    if not sections:
        raise HarnessError("nothing to review: pass --files and/or --diff", exit_code=2)

    fences = [_fence_for(body) for _, body in sections]
    overhead = len(header.encode("utf-8")) + sum(
        len(f"\n---\n## {lbl}\n{fence}\n\n{fence}\n".encode("utf-8"))
        for (lbl, _), fence in zip(sections, fences)
    )
    remaining = max(0, budget - overhead)
    sizes = [len(body.encode("utf-8", errors="replace")) for _, body in sections]
    total_body = sum(sizes)
    truncated = False

    rendered_sections: list[str] = []
    if total_body <= remaining:
        for (lbl, body), fence in zip(sections, fences):
            rendered_sections.append(f"\n---\n## {lbl}\n{fence}\n{body}\n{fence}\n")
    else:
        floor = min(512, remaining // len(sections))
        alloc = [min(sz, floor) for sz in sizes]
        leftover = remaining - sum(alloc)
        excess = [max(0, sz - a) for sz, a in zip(sizes, alloc)]
        total_excess = sum(excess)
        if leftover > 0 and total_excess > 0:
            extra = [min(ex, int(leftover * (ex / total_excess))) for ex in excess]
            alloc = [a + e for a, e in zip(alloc, extra)]
        for (lbl, body), fence, share in zip(sections, fences, alloc):
            clipped, did_clip = _truncate_utf8(body, share)
            truncated = truncated or did_clip
            rendered_sections.append(f"\n---\n## {lbl}\n{fence}\n{clipped}\n{fence}\n")

    bundle = header + "".join(rendered_sections)
    meta = {
        "bundle_bytes": len(bundle.encode("utf-8")),
        "max_bytes": budget,
        "truncated": truncated,
        "targets": targets,
    }
    return bundle, meta
