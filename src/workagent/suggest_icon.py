"""AI-suggested MynaUI registry icons (issue #62; updated #84, #308): shared prompt + parsing + validation.

Runs ONE bare judge-style harness session (cheap model, no skills/tools/
rules/context — ``harness.judge_argv``) in a temp dir (no repo worktree
needed), parses the model answer down to a single icon name, and validates
it against the curated MynaUI icon list mirrored from
``web/src/components/ui/action-icons.ts`` (``ACTION_ICON_REGISTRY``).
The suggestion contract accepts only names in ``SUGGEST_ICON_CHOICES`` so
every suggested icon renders cleanly without falling back to ``Zap``.
"""
from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path

#: Curated MynaUI icon names matching ``ACTION_ICON_REGISTRY`` in
#: ``web/src/components/ui/action-icons.ts``.
SUGGEST_ICON_CHOICES = (
    'Activity', 'Archive', 'Award', 'BadgeCheck', 'Bell', 'BookOpen', 'Bot', 'Boxes',
    'Braces', 'Brain', 'Bug', 'Calendar', 'CheckCheck', 'CircleCheck', 'ClipboardCheck', 'ClipboardList',
    'Clock', 'Command', 'Compass', 'Copy', 'Cpu', 'Database', 'Diff', 'Eye',
    'FilePlus', 'FileSearch', 'FileText', 'Files', 'Flag', 'FlaskConical', 'Folder', 'Gauge',
    'Gem', 'Ghost', 'Gift', 'GitBranch', 'GitMerge', 'GitPullRequest', 'Globe', 'Hammer',
    'History', 'Image', 'Inbox', 'Kanban', 'KeyRound', 'Layers', 'Lightbulb', 'Link',
    'ListChecks', 'Lock', 'MessageSquare', 'Network', 'Package', 'Palette', 'PenLine', 'Play',
    'Radar', 'Repeat', 'Rocket', 'ScrollText', 'Search', 'Send', 'Settings', 'Shield',
    'ShieldCheck', 'SlidersHorizontal', 'Smile', 'Sparkles', 'Split', 'Star', 'Swords', 'Tag',
    'Target', 'Terminal', 'TestTube', 'TestTubes', 'ThumbsUp', 'Timer', 'Trophy', 'WandSparkles',
    'Workflow', 'Wrench', 'Zap',
)

_FALLBACK_ICON = "Zap"

#: Pre-#84 curated names missing from the current registry: lowercased alias ->
#: canonical registry name.
_LEGACY_ICON_ALIASES = {
    "wand2": "WandSparkles",
}


def used_icons(*, exclude_label: str = "", exclude_kind: str = "") -> list[str]:
    """Icons already used by other custom actions / flow templates.

    Sorted unique non-blank icons from the store, excluding the row being
    edited (``exclude_label`` + ``exclude_kind``: ``"action"`` / ``"flow"``
    / ``""``). Never raises: store failures yield ``[]`` so suggestion
    still works on a fresh/erroring DB.
    """
    try:
        from . import store as _store
        seen: list[str] = []
        seen_lower: set[str] = set()

        def _collect(rows: list[dict] | None, kind: str) -> None:
            for row in rows or []:
                if not isinstance(row, dict):
                    continue
                if (exclude_kind == kind and
                        str(row.get("label") or "") == (exclude_label or "")):
                    continue
                icon = str(row.get("icon") or "").strip()
                if icon and icon.lower() not in seen_lower:
                    seen_lower.add(icon.lower())
                    seen.append(icon)

        _collect(_store.list_actions(), "action")
        _collect(_store.list_templates(), "flow")
        return sorted(seen, key=str.lower)
    except Exception:
        return []

def union_used_icons(explicit: list[str] | tuple[str, ...] | None, *,
                     exclude_label: str = "",
                     exclude_kind: str = "") -> list[str]:
    """Union explicit ``--used-icons`` with the store-collected fallback.

    The current-row exclusion still applies to the store half; explicit
    entries are kept verbatim. Case-insensitive dedup, sorted output.
    """
    seen_lower: set[str] = set()
    merged: list[str] = []
    for u in list(explicit or []) + used_icons(exclude_label=exclude_label,
                                               exclude_kind=exclude_kind):
        name_u = str(u or "").strip()
        if name_u and name_u.lower() not in seen_lower:
            seen_lower.add(name_u.lower())
            merged.append(name_u)
    return sorted(merged, key=str.lower)


def suggest_prompt(*, kind: str, name: str, label: str, prompt: str,
                   steps: str, pre: str, post: str,
                   used: list[str] | tuple[str, ...] | None = None) -> str:
    """Single inline prompt for the bare judge-style icon session.

    Everything the model needs travels inline (no repo context) — this is
    what keeps the call cheap. The contract: answer with exactly one icon
    name on the last line. ``used`` names icons already taken by other
    actions/templates — the model must avoid them so every button keeps a
    distinct icon.
    """
    seen_lower: set[str] = set()
    taken: list[str] = []
    for u in (used or []):
        name_u = str(u or "").strip()
        if name_u and name_u.lower() not in seen_lower:
            seen_lower.add(name_u.lower())
            taken.append(name_u)
    taken.sort(key=str.lower)
    parts = [
        "Pick the single best icon name from the curated MynaUI registry for this workagent "
        f"{kind} (custom action / flow template button).\n",
        f"Name: {(name or '').strip()[:200]}\n",
        f"Label: {(label or '').strip()[:200]}\n",
        f"Prompt: {(prompt or '').strip()[:2000]}\n",
        f"Steps: {(steps or '').strip()[:4000]}\n",
        f"Pre-execution script: {(pre or '').strip()[:2000]}\n",
        f"Post-execution script: {(post or '').strip()[:2000]}\n",
    ]
    if taken:
        parts.append(
            "\nThese icons are already used by other actions/templates — "
            "do NOT suggest any of them (pick something visually distinct):\n"
            + ", ".join(taken) + "\n")
    parts.append(
        "\nValid choices (pick exactly one, prefer a specific match over "
        "a generic one; every name below is a supported MynaUI registry icon):\n"
        + ", ".join(SUGGEST_ICON_CHOICES)
        + "\n\nReply with exactly the icon name on the last line, e.g.:\n"
        "Rocket")
    return "".join(parts)


def parse_suggested_icon(text: str) -> str | None:
    """Parse the model answer down to one icon name (None when unusable).

    Accepts a bare trailing token (``Rocket``) or a trailing JSON line
    (``{"icon": "Rocket"}`` — the ``extract_append_prompt`` convention);
    matching is case-insensitive but the returned value keeps the canonical
    full-list casing.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    last = ""
    for line in text.strip().splitlines():
        line = line.strip().strip("\"'`")
        if line:
            last = line
    if not last:
        return None
    try:
        obj = json.loads(last)
        if isinstance(obj, dict):
            cand = str(obj.get("icon", "") or "").strip()
            if cand:
                last = cand
    except (json.JSONDecodeError, ValueError):
        pass
    token = re.sub(r"[^A-Za-z0-9_-]", "", last.split()[-1] if last.split() else "")
    if not token:
        return None
    lowered = {c.lower(): c for c in SUGGEST_ICON_CHOICES}
    hit = lowered.get(token.lower())
    if hit is not None:
        return hit
    # Legacy aliases from the pre-#84 curated list: map to their canonical
    # successor so stored/typed values keep working.
    return _LEGACY_ICON_ALIASES.get(token.lower())


def validate_suggested_icon(icon: str | None) -> str:
    """Validated icon name; raises HarnessError (exit 2) when unusable."""
    from .errors import HarnessError
    if not icon:
        raise HarnessError(
            "the AI session returned no usable icon — try again or pick one manually",
            exit_code=2)
    return icon


def run_suggest_icon(prompt_text: str, *, harness: str | None = None,
                     timeout_s: float = 120) -> str:
    """Run ONE bare judge-style harness session and return its last text.

    Cheap by construction: ``judge_argv`` (cheap model, no skills/tools/
    rules/context/LSP/extensions/pty) in a fresh temp dir — the prompt
    carries everything inline, no repo checkout needed. Raises
    HarnessError when the harness is missing, times out, exits non-zero,
    or mints no transcript.
    """
    from . import backend, store
    from . import store_sqlite as _sq
    from .errors import HarnessError
    harness_name = harness or store.default_harness()
    try:
        harness_obj = backend.get_harness(harness_name)
    except HarnessError:
        raise HarnessError(
            f"unsupported harness: {harness_name!r}", exit_code=2) from None
    with tempfile.TemporaryDirectory(prefix="workagent-suggest-icon-") as directory:
        judge_path = str(Path(directory) / "judge.jsonl")
        flags = harness_obj.session_file_flag(judge_path)
        try:
            argv_extra = [*harness_obj.judge_argv, *flags]
            code = backend.launch(
                harness_name, prompt_text, directory, True, argv_extra,
                env_file=None, watch=None, timeout_s=timeout_s,
                session_file=judge_path)
        except HarnessError:
            raise
        except Exception as e:
            raise HarnessError(f"icon suggestion failed: {e}", exit_code=1) from e
        target = (Path(judge_path)
                  if (Path(judge_path).is_file() and Path(judge_path).stat().st_size > 0)
                  else (_sq.newest_transcript(Path(directory)) if Path(directory).is_dir() else None))
        if code != 0 or target is None:
            raise HarnessError(
                f"icon suggestion failed (exit {code}) — "
                "the AI session produced no answer", exit_code=1)
        text = harness_obj.extract_last_assistant_text(str(target), max_chars=None)
        if not (text or "").strip():
            raise HarnessError(
                "icon suggestion produced an empty answer — try again",
                exit_code=1)
        return text
