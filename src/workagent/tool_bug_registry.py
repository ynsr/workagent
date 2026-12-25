"""Tool-to-repo registry resolution and create-github-issue masking/formatting helpers."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from . import store
from .errors import HarnessError
from .gmd_harness import GmdHarness

_DEFAULT_SKILL_SEARCH_DIRS: tuple[Path, ...] = (
    Path("~/projects/personal/ynsr-skills/skills/create-github-issue"),
    Path("~/.agents/skills/create-github-issue"),
    Path("~/.gemini/skills/create-github-issue"),
    Path("~/.claude/skills/create-github-issue"),
)

_BUILTIN_TOOL_REPOS: dict[str, str] = {
    "workagent": "ynsr/workagent",
    "gitsmith": "ynsr/gitsmith",
    "gemdelegate": "ynsr/gemdelegate",
    GmdHarness.name: "ynsr/gemdelegate",
    "lokiq": "ynsr/lokiq",
    "mm": "ynsr/mattermost-client-cli",
    "mattermost-client-cli": "ynsr/mattermost-client-cli",
    "agy-guard": "ynsr/agy-guard",
    "jira-cli": "ynsr/jira-cli",
    "envctl": "ynsr/envctl",
    "ynsr-skills": "ynsr/ynsr-skills",
}

_BUILTIN_DEFAULT_LABELS: list[str] = ["ai-created"]
_BUILTIN_LABEL_MAP: dict[str, str] = {"bug": "bug"}

_GITHUB_REMOTE_RE = re.compile(
    r"(?:github\.com[:/])([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?$"
)

_FALLBACK_MASK_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "private_key",
        re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----", re.S),
        "[REDACTED_PRIVATE_KEY]",
    ),
    (
        "github_token",
        re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{16,}\b|\bgithub_pat_[A-Za-z0-9_]{16,}\b"),
        "[REDACTED_GITHUB_TOKEN]",
    ),
    (
        "gitlab_token",
        re.compile(r"\bglpat-[A-Za-z0-9_\-]{16,}\b"),
        "[REDACTED_GITLAB_TOKEN]",
    ),
    (
        "slack_token",
        re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b"),
        "[REDACTED_SLACK_TOKEN]",
    ),
    (
        "aws_access_key",
        re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
        "[REDACTED_AWS_KEY]",
    ),
    (
        "url_credentials",
        re.compile(r"(https?://)[^/\s:@]+:[^/\s@]+@"),
        r"\1[REDACTED]@",
    ),
    (
        "bearer",
        re.compile(r"(?i)(authorization\s*:\s*bearer\s+|bearer\s+)[A-Za-z0-9._\-]{12,}"),
        r"\1[REDACTED_TOKEN]",
    ),
    (
        "secret_kv",
        re.compile(r"(?i)\b(api[_-]?key|token|secret|password|passwd|cookie)\s*([=:])\s*['\"]?[^\s'\",;]{4,}['\"]?"),
        r"\1\2[REDACTED]",
    ),
    (
        "email",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[REDACTED_EMAIL]",
    ),
)


class ToolRepoResolutionError(HarnessError):
    """Raised when a tool name cannot be mapped to a GitHub owner/repo slug."""

    def __init__(self, message: str) -> None:
        super().__init__(message, exit_code=2)


def _normalize_tool_name(tool_name: str) -> str:
    return (tool_name or "").strip().lower()


def _normalize_slug(slug: str) -> str:
    raw = (slug or "").strip()
    if raw.startswith("github:"):
        raw = raw[len("github:"):]
    return raw.strip().strip("/")


def _is_valid_slug(slug: str) -> bool:
    parts = slug.split("/")
    return len(parts) == 2 and bool(parts[0]) and bool(parts[1]) and " " not in slug


def find_create_github_issue_skill_dir(
    search_dirs: tuple[Path, ...] | list[Path] | None = None,
) -> Path | None:
    """Locate the create-github-issue skill directory if present."""
    cfg_dir = str(store.tool_bug_config().get("skill_dir") or "").strip()
    if cfg_dir:
        candidate = Path(cfg_dir).expanduser()
        if candidate.is_dir():
            return candidate
    dirs = _DEFAULT_SKILL_SEARCH_DIRS if search_dirs is None else search_dirs
    for raw in dirs:
        candidate = Path(raw).expanduser()
        if candidate.is_dir():
            return candidate
    return None


def load_skill_config(
    skill_dir: Path | None = None,
    *,
    search_dirs: tuple[Path, ...] | list[Path] | None = None,
) -> dict[str, Any]:
    """Load create-github-issue/config.yaml merged over built-in defaults."""
    merged: dict[str, Any] = {
        "default_labels": list(_BUILTIN_DEFAULT_LABELS),
        "label_map": dict(_BUILTIN_LABEL_MAP),
        "tool_repos": dict(_BUILTIN_TOOL_REPOS),
    }
    root = skill_dir if skill_dir is not None else find_create_github_issue_skill_dir(search_dirs=search_dirs)
    if root is None:
        return merged
    cfg_path = root / "config.yaml"
    if not cfg_path.is_file():
        return merged
    try:
        import yaml

        loaded = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    except Exception:
        return merged
    if not isinstance(loaded, dict):
        return merged
    if isinstance(loaded.get("default_labels"), list):
        merged["default_labels"] = [str(x).strip() for x in loaded["default_labels"] if str(x).strip()]
    if isinstance(loaded.get("label_map"), dict):
        lm = dict(_BUILTIN_LABEL_MAP)
        for k, v in loaded["label_map"].items():
            if str(k).strip() and str(v).strip():
                lm[str(k).strip().lower()] = str(v).strip()
        merged["label_map"] = lm
    if isinstance(loaded.get("tool_repos"), dict):
        tr = dict(_BUILTIN_TOOL_REPOS)
        for k, v in loaded["tool_repos"].items():
            norm_k = _normalize_tool_name(str(k))
            norm_v = _normalize_slug(str(v))
            if norm_k and _is_valid_slug(norm_v):
                tr[norm_k] = norm_v
        merged["tool_repos"] = tr
    return merged


def _slug_from_repo_entry(entry: dict[str, Any]) -> str:
    """Extract a GitHub owner/repo slug from a registered repo dict."""
    for key in ("tracker", "tracker_key"):
        val = str(entry.get(key) or "").strip()
        if val.startswith("github:"):
            slug = _normalize_slug(val)
            if _is_valid_slug(slug):
                return slug
    trackers = entry.get("trackers")
    if isinstance(trackers, list):
        for t in trackers:
            val = str(t or "").strip()
            if val.startswith("github:"):
                slug = _normalize_slug(val)
                if _is_valid_slug(slug):
                    return slug
    remote = str(entry.get("remote") or "").strip()
    if remote:
        m = _GITHUB_REMOTE_RE.search(remote)
        if m:
            slug = _normalize_slug(m.group(1))
            if _is_valid_slug(slug):
                return slug
    return ""


def _repo_aliases(name: str, entry: dict[str, Any]) -> set[str]:
    aliases = {_normalize_tool_name(name)}
    raw_aliases = entry.get("aliases")
    if isinstance(raw_aliases, list):
        for a in raw_aliases:
            norm = _normalize_tool_name(str(a))
            if norm:
                aliases.add(norm)
    return aliases


def _load_registered_repos_with_trackers() -> dict[str, dict[str, Any]]:
    repos = store.load_repos()
    out: dict[str, dict[str, Any]] = {}
    for name, info in repos.items():
        if not isinstance(info, dict):
            continue
        merged = dict(info)
        try:
            tlist = store.trackers_for_repo(name)
            if tlist:
                merged["trackers"] = list(tlist)
        except Exception:
            pass
        out[name] = merged
    return out


def resolve_tool_repo(
    tool_name: str,
    *,
    skill_dir: Path | None = None,
    search_dirs: tuple[Path, ...] | list[Path] | None = None,
) -> tuple[str, str]:
    """Resolve *tool_name* to ``(owner_repo, source)`` using 3-layer precedence.

    Precedence:
      1. ``config.tool_bug.tool_repos`` override
      2. Registered repo in ``workagent repo list`` with a ``github:`` tracker/remote
      3. ``create-github-issue/config.yaml`` ``tool_repos``
      4. Built-in default map
    """
    norm = _normalize_tool_name(tool_name)
    if not norm:
        raise ToolRepoResolutionError("tool name is required")
    # Layer 1: explicit config override
    cfg_repos = store.tool_bug_config().get("tool_repos") or {}
    for k, v in cfg_repos.items():
        if _normalize_tool_name(str(k)) == norm:
            slug = _normalize_slug(str(v))
            if _is_valid_slug(slug):
                return slug, "config"
            raise ToolRepoResolutionError(
                f"invalid GitHub repo slug {v!r} in tool_bug.tool_repos for {tool_name!r}"
            )
    # Layer 2: registered workagent repo
    for name, entry in _load_registered_repos_with_trackers().items():
        if norm in _repo_aliases(name, entry):
            slug = _slug_from_repo_entry(entry)
            if slug:
                return slug, "registered_repo"
    # Layer 3: create-github-issue/config.yaml (if present)
    skill_root = (
        skill_dir
        if skill_dir is not None
        else find_create_github_issue_skill_dir(search_dirs=search_dirs)
    )
    if skill_root is not None and (skill_root / "config.yaml").is_file():
        skill_cfg = load_skill_config(skill_root, search_dirs=search_dirs)
        raw_slug = (skill_cfg.get("tool_repos") or {}).get(norm)
        if raw_slug:
            slug = _normalize_slug(str(raw_slug))
            if _is_valid_slug(slug):
                if norm in _BUILTIN_TOOL_REPOS and _BUILTIN_TOOL_REPOS[norm] == slug:
                    # Distinguish skill_config when the YAML explicitly declares it.
                    try:
                        import yaml

                        loaded = yaml.safe_load((skill_root / "config.yaml").read_text(encoding="utf-8")) or {}
                        yaml_map = loaded.get("tool_repos") if isinstance(loaded, dict) else {}
                        if isinstance(yaml_map, dict) and any(
                            _normalize_tool_name(str(k)) == norm for k in yaml_map
                        ):
                            return slug, "skill_config"
                    except Exception:
                        pass
                    return slug, "builtin_default"
                return slug, "skill_config"
    # Layer 4: built-in defaults
    if norm in _BUILTIN_TOOL_REPOS:
        return _BUILTIN_TOOL_REPOS[norm], "builtin_default"
    raise ToolRepoResolutionError(
        f"cannot resolve GitHub repo for tool {tool_name!r}; "
        f"configure tool_bug.tool_repos.{norm} or register the repo in workagent"
    )


def resolve_registered_repo_for_slug(owner_repo: str) -> dict[str, Any] | None:
    """Return ``{"name": name, **entry}`` for the registered repo matching *owner_repo*."""
    target = _normalize_slug(owner_repo).lower()
    if not target:
        return None
    for name, entry in _load_registered_repos_with_trackers().items():
        slug = _slug_from_repo_entry(entry).lower()
        if slug == target:
            return {"name": name, **entry}
    return None


def _fallback_mask(text: str) -> tuple[str, str]:
    masked = text
    counts: list[str] = []
    for label, pattern, replacement in _FALLBACK_MASK_PATTERNS:
        masked, n = pattern.subn(replacement, masked)
        if n:
            counts.append(f"{label}={n}")
    return masked, (", ".join(counts) if counts else "clean")


def mask_text_with_skill(
    text: str,
    skill_dir: Path | None = None,
    *,
    search_dirs: tuple[Path, ...] | list[Path] | None = None,
) -> tuple[str, str]:
    """Mask secrets/PII in *text* using create-github-issue/scripts/mask.py with regex fallback."""
    if not text:
        return "", "empty"
    root = (
        skill_dir
        if skill_dir is not None
        else find_create_github_issue_skill_dir(search_dirs=search_dirs)
    )
    mask_py = (root / "scripts" / "mask.py") if root is not None else None
    if mask_py is not None and mask_py.is_file():
        tmp_path: Path | None = None
        try:
            fd, tmp_name = tempfile.mkstemp(prefix="wa-mask-", suffix=".txt")
            tmp_path = Path(tmp_name)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
            proc = subprocess.run(
                [sys.executable, str(mask_py), str(tmp_path)],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if proc.returncode == 0:
                masked = tmp_path.read_text(encoding="utf-8")
                summary = (proc.stdout or proc.stderr or "skill:mask.py").strip().splitlines()
                return masked, (summary[0][:200] if summary else "skill:mask.py")
            print(
                f"workagent: mask.py exited {proc.returncode}; falling back to built-in redaction",
                file=sys.stderr,
            )
        except Exception as exc:
            print(
                f"workagent: mask.py failed ({exc}); falling back to built-in redaction",
                file=sys.stderr,
            )
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
    return _fallback_mask(text)


def format_bug_issue_body(
    *,
    tool_name: str,
    fingerprint: str,
    root_cause: str,
    command: str = "",
    exit_code: int | None = None,
    expected: str = "",
    actual: str = "",
    workaround: str = "",
    log_excerpt: str = "",
    environment: str = "",
) -> str:
    """Format a GitHub bug issue body following create-github-issue/references/templates.md."""
    exp_text = expected.strip() or f"`{tool_name}` succeeds without error."
    act_text = actual.strip() or (
        f"Command exited with code {exit_code}." if exit_code is not None else "Unexpected failure."
    )
    wa_text = workaround.strip() or "None reported yet."
    env_text = environment.strip() or f"tool: `{tool_name}`"
    repro_cmd = command.strip() or f"{tool_name} <failing-invocation>"
    excerpt = log_excerpt.strip() or "(no log excerpt provided)"
    return (
        "## Summary\n\n"
        f"- **Expected:** {exp_text}\n"
        f"- **Actual:** {act_text}\n"
        "- **Since / frequency:** Detected during automated pipeline/flow failure triage.\n"
        f"- **Workaround:** {wa_text}\n"
        f"- **Environment:** {env_text}\n"
        f"- **Fingerprint:** `{fingerprint}`\n\n"
        "## Steps to reproduce\n\n"
        "1. Run:\n\n"
        "```bash\n"
        f"{repro_cmd}\n"
        "```\n\n"
        "## Analysis & hypothesis\n\n"
        f"{root_cause.strip()}\n\n"
        "<details>\n"
        "<summary>Logs & evidence (redacted)</summary>\n\n"
        "```text\n"
        f"{excerpt}\n"
        "```\n\n"
        "</details>\n\n"
        "## Acceptance criteria\n\n"
        f"- [ ] Root cause for `{fingerprint}` is fixed with a regression test.\n"
        f"- [ ] `{tool_name}` no longer fails on the reproduced command.\n"
    )
