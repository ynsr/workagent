"""Tests for tool_bug_registry resolution precedence, masking, and formatting."""
from __future__ import annotations

import pytest

from workagent import store, tool_bug_registry as reg


def test_resolve_tool_repo_precedence(isolated_config, tmp_path):
    skill_dir = tmp_path / "skill"
    skill_dir.mkdir()
    (skill_dir / "config.yaml").write_text(
        "tool_repos:\n"
        "  gitsmith: skillorg/gitsmith\n"
        "  customtool: skillorg/customtool\n",
        encoding="utf-8",
    )

    # Layer 3: skill config
    assert reg.resolve_tool_repo("customtool", search_dirs=[skill_dir]) == (
        "skillorg/customtool",
        "skill_config",
    )

    # Layer 4: built-in default when absent from skill config
    assert reg.resolve_tool_repo("lokiq", search_dirs=[tmp_path / "missing"]) == (
        "ynsr/lokiq",
        "builtin_default",
    )

    # Layer 2: registered repo beats skill config
    from workagent import store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO trackers (key_ref, remote_url, vendor) VALUES (?, ?, ?)",
            ("github:regorg/gitsmith", "https://github.com/regorg/gitsmith", "github"),
        )
        conn.execute(
            "INSERT INTO repos (key_ref, path, name, remote, tool) VALUES (?, ?, ?, ?, ?)",
            ("github:regorg/gitsmith", str(tmp_path / "gs"), "gitsmith",
             "https://github.com/regorg/gitsmith.git", "gh"),
        )
        conn.execute(
            "INSERT INTO tracker_repos (tracker_key, repo_key) VALUES (?, ?)",
            ("github:regorg/gitsmith", "github:regorg/gitsmith"),
        )
    assert reg.resolve_tool_repo("gitsmith", search_dirs=[skill_dir]) == (
        "regorg/gitsmith",
        "registered_repo",
    )
    matched = reg.resolve_registered_repo_for_slug("regorg/gitsmith")
    assert matched is not None
    assert matched["name"] == "gitsmith"

    # Layer 1: explicit config override beats registered repo
    cfg = store.load_config()
    cfg["tool_bug"] = {"tool_repos": {"gitsmith": "overrideorg/gitsmith"}}
    store.save_config(cfg)
    assert reg.resolve_tool_repo("gitsmith", search_dirs=[skill_dir]) == (
        "overrideorg/gitsmith",
        "config",
    )


def test_resolve_tool_repo_unknown_raises(isolated_config, tmp_path):
    with pytest.raises(reg.ToolRepoResolutionError):
        reg.resolve_tool_repo("totally-unknown-cli", search_dirs=[tmp_path / "missing"])


def test_mask_text_with_skill_and_fallback(isolated_config, tmp_path):
    # Fallback regex masking when skill script is absent
    raw = "Authorization: Bearer abcdefghijkl123456 email=dev@example.com token=ghp_1234567890abcdef123456"
    masked, summary = reg.mask_text_with_skill(raw, search_dirs=[tmp_path / "missing"])
    assert "abcdefghijkl123456" not in masked
    assert "dev@example.com" not in masked
    assert "ghp_1234567890abcdef123456" not in masked
    assert summary

    # Skill scripts/mask.py invocation via sys.executable
    skill_dir = tmp_path / "skill"
    scripts = skill_dir / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "mask.py").write_text(
        "import sys, pathlib\n"
        "p = pathlib.Path(sys.argv[1])\n"
        "p.write_text(p.read_text().replace('SECRET_VAL', '[SKILL_MASKED]'))\n"
        "print('masked 1 secret')\n",
        encoding="utf-8",
    )
    masked2, summary2 = reg.mask_text_with_skill("hello SECRET_VAL world", search_dirs=[skill_dir])
    assert masked2 == "hello [SKILL_MASKED] world"
    assert "masked 1 secret" in summary2


def test_format_bug_issue_body_contains_required_sections():
    body = reg.format_bug_issue_body(
        tool_name="gitsmith",
        fingerprint="gitsmith:wt:bad_ref",
        root_cause="Empty ref was not rejected.",
        command="gitsmith wt start ''",
        exit_code=1,
        log_excerpt="Traceback: ...",
    )
    for marker in (
        "## Summary",
        "**Fingerprint:** `gitsmith:wt:bad_ref`",
        "## Steps to reproduce",
        "## Analysis & hypothesis",
        "<summary>Logs & evidence (redacted)</summary>",
        "## Acceptance criteria",
    ):
        assert marker in body
