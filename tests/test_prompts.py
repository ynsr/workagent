"""Tests for shared prompt context headers, skill formatting, and docs/skills."""

from __future__ import annotations

from pathlib import Path

from workagent import (
    backend,
    cleanup_recovery,
    cli_harness,
    cli_orchestrate,
    cli_release_fix,
    cli_sync,
    fix_ci,
    message_draft_reply_prompt,
    prompts,
    store,
    watcher,
)
from workagent.cleanup_ecosystems import Ecosystem, TestDiagnostics


def test_skill_ref_formats_gmd_with_at_prefix(isolated_config):
    assert prompts.skill_ref("workagent-start", "gmd") == "@workagent-start"
    assert prompts.skill_ref("workagent-start", "GMD") == "@workagent-start"
    assert prompts.skill_ref("@workagent-start", "gmd") == "@workagent-start"
    assert prompts.skill_ref("workagent-start", "agy") == "workagent-start"
    assert prompts.skill_ref("workagent-start", "omp") == "workagent-start"
    assert prompts.skill_ref("@workagent-start", "omp") == "workagent-start"


def test_skill_ref_uses_default_harness_when_omitted(isolated_config, monkeypatch):
    monkeypatch.setattr(store, "default_harness", lambda: "gmd")
    assert prompts.skill_ref("prodtest-plan") == "@prodtest-plan"
    monkeypatch.setattr(store, "default_harness", lambda: "agy")
    assert prompts.skill_ref("prodtest-plan") == "prodtest-plan"


def test_prepend_context_header_idempotent_and_ordered():
    base = "Use workagent-adhoc."
    p1 = prompts.prepend_context_header(
        base,
        issue_ref="PROJ-12",
        issue_title="Fix payment retry",
    )
    assert p1.startswith("Issue: PROJ-12 — Fix payment retry\n\nUse workagent-adhoc.")

    # Adding PR/MR later keeps Issue first and never duplicates Issue.
    p2 = prompts.prepend_context_header(
        p1,
        issue_ref="PROJ-12",
        issue_title="Fix payment retry",
        pr_url="https://github.com/o/r/pull/99",
        pr_title="Retry failed payments",
    )
    assert p2.splitlines()[0] == "Issue: PROJ-12 — Fix payment retry"
    assert p2.splitlines()[1] == "PR/MR: https://github.com/o/r/pull/99 — Retry failed payments"
    assert p2.count("Issue: PROJ-12") == 1
    assert p2.count("PR/MR: ") == 1

    # Calling again is a no-op.
    assert prompts.prepend_context_header(
        p2,
        issue_ref="PROJ-12",
        issue_title="Fix payment retry",
        pr_url="https://github.com/o/r/pull/99",
        pr_title="Retry failed payments",
    ) == p2


def test_prepend_context_header_does_not_swallow_prose_lines():
    prose = "Issue: pagination breaks on page 2\nPR/MR: please double check tests"
    out = prompts.prepend_context_header(
        prose,
        issue_ref="PROJ-12",
        issue_title="Fix pagination",
        pr_url="https://github.com/o/r/pull/99",
        pr_title="Fix page 2 offset",
    )
    assert out == (
        "Issue: PROJ-12 — Fix pagination\n"
        "PR/MR: https://github.com/o/r/pull/99 — Fix page 2 offset\n\n"
        "Issue: pagination breaks on page 2\n"
        "PR/MR: please double check tests"
    )


def test_candidate_issue_ref_skips_synthetic_prefixes():
    for key in (
        "pr:https://github.com/o/r/pull/1",
        "branch:feat/x",
        "msg:12345",
        "open:foo",
        "adhoc:bar",
        "flow:tmpl:ref",
        "release:repo",
    ):
        assert prompts._candidate_issue_ref({}, key) == ""
    assert prompts._candidate_issue_ref({}, "jira:IPG-42@repo") == "IPG-42"


def test_format_context_header_ignores_bare_key_echo_and_normalizes_whitespace():
    assert prompts.format_context_header(issue_ref="PROJ-1", issue_title="PROJ-1") == ""
    out = prompts.format_context_header(
        issue_ref="PROJ-1",
        issue_title="Line one\n  line two",
        pr_url="https://gitlab.example.com/g/p/-/merge_requests/5",
        pr_title="Fix   MR\ttitle",
    )
    assert out == (
        "Issue: PROJ-1 — Line one line two\n"
        "PR/MR: https://gitlab.example.com/g/p/-/merge_requests/5 — Fix MR title"
    )


def test_resolve_worktree_context_from_link_and_pr_cache(isolated_config, tmp_path):
    repo = str(tmp_path / "repo")
    store.record_link(
        "jira:IPG-42",
        {
            "issue": "IPG-42",
            "issue_title": "Add idempotency key",
            "worktree": str(tmp_path / "wt"),
            "branch": "feat/IPG-42--idempotency",
            "repo": repo,
        },
    )
    store.cache_pr_status(
        "feat/IPG-42--idempotency",
        {
            "number": 7,
            "state": "open",
            "title": "feat(IPG-42): add idempotency key",
            "url": "https://github.com/o/r/pull/7",
        },
        tool="gh",
        repo=repo,
    )
    ctx = prompts.resolve_worktree_context(run_key="jira:IPG-42", allow_fetch=False)
    assert ctx["issue_ref"] == "IPG-42"
    assert ctx["issue_title"] == "Add idempotency key"
    assert ctx["pr_url"] == "https://github.com/o/r/pull/7"
    assert ctx["pr_title"] == "feat(IPG-42): add idempotency key"


def test_resolve_worktree_context_live_fetch_caches_titles(isolated_config, tmp_path, monkeypatch):
    from workagent import refs

    repo = str(tmp_path / "repo")
    store.record_link(
        "jira:IPG-99",
        {
            "issue": "IPG-99",
            "pr_url": "https://github.com/o/r/pull/99",
            "worktree": str(tmp_path / "wt"),
            "branch": "feat/IPG-99--x",
            "repo": repo,
        },
    )
    monkeypatch.setattr(refs, "fetch_issue", lambda parsed: {"title": "Fetched Jira summary", "body": ""})
    monkeypatch.setattr(refs, "fetch_pr_info", lambda parsed, cwd=None: {"title": "Fetched PR title", "head_ref": "feat/IPG-99--x"})

    ctx = prompts.resolve_worktree_context(run_key="jira:IPG-99", allow_fetch=True)
    assert ctx["issue_title"] == "Fetched Jira summary"
    assert ctx["pr_title"] == "Fetched PR title"

    saved = store.load_links()["jira:IPG-99"]
    assert saved["issue_title"] == "Fetched Jira summary"
    assert saved["pr_title"] == "Fetched PR title"


def test_run_harness_prepends_issue_and_pr_context_to_any_prompt(isolated_config, tmp_path):
    wt = tmp_path / "wt"
    wt.mkdir()
    repo = str(tmp_path / "repo")
    store.record_link(
        "github:o/r#336",
        {
            "issue": "https://github.com/o/r/issues/336",
            "issue_title": "Refactor AI harness prompts",
            "pr_url": "https://github.com/o/r/pull/340",
            "pr_title": "Refactor prompts to use skills",
            "worktree": str(wt),
            "branch": "336--refactor-prompts",
            "repo": repo,
        },
    )
    result = {"branch": "336--refactor-prompts", "command": "adhoc", "key": "github:o/r#336"}
    cli_harness._run_harness(
        "omp", "Check edge cases in parser", str(wt), repo,
        False, False, result, False, run_key="github:o/r#336",
    )
    cmd = result["harness_command"]
    assert "Issue: https://github.com/o/r/issues/336 — Refactor AI harness prompts" in cmd
    assert "PR/MR: https://github.com/o/r/pull/340 — Refactor prompts to use skills" in cmd
    assert "Check edge cases in parser" in cmd


def test_run_harness_preview_disables_live_fetch(isolated_config, tmp_path, monkeypatch):
    from workagent import refs

    wt = tmp_path / "wt"
    wt.mkdir()
    repo = str(tmp_path / "repo")
    store.record_link(
        "jira:IPG-101",
        {
            "issue": "IPG-101",
            "pr_url": "https://github.com/o/r/pull/101",
            "worktree": str(wt),
            "branch": "feat/IPG-101--preview",
            "repo": repo,
        },
    )
    called = []
    monkeypatch.setattr(refs, "fetch_issue", lambda parsed: called.append("issue") or {"title": "Should not fetch"})
    monkeypatch.setattr(refs, "fetch_pr_info", lambda parsed, cwd=None: called.append("pr") or {"title": "Should not fetch"})

    result = {"branch": "feat/IPG-101--preview", "command": "adhoc", "key": "jira:IPG-101"}
    cli_harness._run_harness(
        "omp", "Dry preview prompt", str(wt), repo,
        False, False, result, False, run_key="jira:IPG-101",
    )
    assert called == []
    saved = store.load_links()["jira:IPG-101"]
    assert "issue_title" not in saved
    assert "pr_title" not in saved


def test_all_prompt_builders_use_compact_skill_refs_for_gmd_and_others(tmp_path):
    # start
    p_start_agy = backend.prompt_for_issue(
        "Add feature", "Details", "PROJ-1", worktree="/wt", branch="b", harness="agy"
    )
    p_start_gmd = backend.prompt_for_issue(
        "Add feature", "Details", "PROJ-1", worktree="/wt", branch="b", harness="gmd"
    )
    assert p_start_agy.startswith("Issue: PROJ-1 — Add feature\n\nUse workagent-start skill for PROJ-1.")
    assert "Use @workagent-start skill for PROJ-1." in p_start_gmd

    # review
    p_rev_agy = backend.prompt_for_review(
        "https://github.com/o/r/pull/1", worktree="/wt", branch="b",
        harness="agy", auto_fix=True, pr_title="My PR",
    )
    p_rev_gmd = backend.prompt_for_review(
        "https://github.com/o/r/pull/1", worktree="/wt", branch="b",
        harness="gmd", pr_title="My PR",
    )
    assert p_rev_agy.startswith("PR/MR: https://github.com/o/r/pull/1 — My PR\n\nUse workagent-review and reviewing-prs-unattended skills on https://github.com/o/r/pull/1 to review the PR/MR.")
    assert "Post comments:" not in p_rev_agy and "Auto-fix: true" in p_rev_agy
    assert "Use @workagent-review and @reviewing-prs-unattended skills on https://github.com/o/r/pull/1 to review the PR/MR." in p_rev_gmd

    # review with then_fix_comments
    p_rev_then_agy = backend.prompt_for_review(
        "https://github.com/o/r/pull/1", worktree="/wt", branch="b",
        harness="agy", then_fix_comments=True,
    )
    p_rev_then_gmd = backend.prompt_for_review(
        "https://github.com/o/r/pull/1", worktree="/wt", branch="b",
        harness="gmd", then_fix_comments=True,
        prodtest_warning="Warning: prodtest plan stale.",
    )
    assert "\n\nAfter review is done:\n\nUse workagent-fix-comments and receiving-code-review skills on https://github.com/o/r/pull/1 to fix the PR comments and review findings." in p_rev_then_agy
    assert "\n\nAfter review is done:\n\nUse @workagent-fix-comments and @receiving-code-review skills on https://github.com/o/r/pull/1 to fix the PR comments and review findings.\n\nWarning: prodtest plan stale." in p_rev_then_gmd

    # fix-comments
    p_fc_agy = backend.prompt_for_fix_comments("https://github.com/o/r/pull/1", harness="agy")
    p_fc_gmd = backend.prompt_for_fix_comments("https://github.com/o/r/pull/1", harness="gmd")
    assert "Use workagent-fix-comments and receiving-code-review skills on https://github.com/o/r/pull/1 to fix the PR comments and review findings." in p_fc_agy
    assert "Use @workagent-fix-comments and @receiving-code-review skills on https://github.com/o/r/pull/1 to fix the PR comments and review findings." in p_fc_gmd

    # sync
    p_sync_agy = cli_sync._sync_conflict_prompt("feat/x", "main", ["a.py"], merge=True, harness="agy")
    p_sync_gmd = cli_sync._sync_conflict_prompt("feat/x", "main", None, merge=False, harness="gmd")
    assert p_sync_agy.startswith("Use workagent-sync.")
    assert p_sync_gmd.startswith("Use @workagent-sync.")

    # fix-ci
    assert "Use workagent-fix-ci" in fix_ci.build_fix_ci_prompt([], harness="agy")
    assert "Use @workagent-fix-ci" in fix_ci.build_fix_ci_prompt([], harness="gmd")
    assert "Use @workagent-fix-ci" in watcher._build_ci_fix_prompt([], harness="gmd")

    # cleanup fix-tests
    diag = TestDiagnostics(summary="FAILED test_x", failed_tests=("test_x",), signature="sig")
    p_ct_gmd = cleanup_recovery.build_fix_tests_prompt(
        repo="r", branch="b", cmd="pytest", diag=diag,
        ecosystems=[Ecosystem("python", "uv", tmp_path)], attempt=1, max_attempts=2, harness="gmd",
    )
    assert p_ct_gmd.startswith("Use @workagent-cleanup-fix-tests.")

    # orchestrate
    assert cli_orchestrate.build_orchestrator_prompt("goal", [], harness="agy").startswith("Use workagent-orchestrate.")
    assert cli_orchestrate.build_orchestrator_prompt("goal", [], harness="gmd").startswith("Use @workagent-orchestrate.")

    # draft-reply
    assert message_draft_reply_prompt.build_draft_reply_prompt("agy").startswith("Use workagent-draft-reply")
    assert message_draft_reply_prompt.build_draft_reply_prompt("gmd").startswith("Use @workagent-draft-reply")

    # release fix
    ctx = {"default_branch": "main", "release_branch": "release"}
    assert cli_release_fix._rebase_prompt(ctx, "aaa", "bbb", harness="gmd").startswith("Use @workagent-sync.")
    assert cli_release_fix._ci_prompt("main", "https://ci/1", "", harness="gmd").startswith("Use @workagent-fix-ci")


def test_resolve_worktree_context_strips_multi_repo_slug_from_key(isolated_config, tmp_path):
    store.record_link(
        "jira:IPG-980@saman-ipg",
        {
            "issue_title": "Multi-repo fix",
            "worktree": str(tmp_path / "wt"),
            "branch": "feat/IPG-980--fix",
            "repo": str(tmp_path / "repo"),
        },
    )
    ctx = prompts.resolve_worktree_context(run_key="jira:IPG-980@saman-ipg", allow_fetch=False)
    assert ctx["issue_ref"] == "IPG-980"
    assert ctx["issue_title"] == "Multi-repo fix"


def test_docs_skills_exist_and_follow_compact_format():
    repo_root = Path(__file__).resolve().parent.parent
    expected = [
        "workagent-start",
        "workagent-review",
        "workagent-fix-comments",
        "workagent-sync",
        "workagent-fix-ci",
        "workagent-cleanup-fix-tests",
        "workagent-orchestrate",
        "workagent-draft-reply",
    ]
    required_phrases = {
        "workagent-start": [
            "Never create or push a different branch",
            "brainstorming",
        ],
        "workagent-review": [
            "reviewing-prs-unattended",
            ".workagent/prodtest/plans/",
            "stale diff",
            "Never create or push a different branch",
            "auto-post",
        ],
        "workagent-fix-comments": [
            "receiving-code-review",
            "rocket emoji",
            "Never create or push a different branch",
        ],
        "workagent-sync": [
            "## Unreleased",
            "git push --force-with-lease",
        ],
        "workagent-fix-ci": [
            "never delete, skip, xfail, or weaken tests",
            "never create or push a different branch",
        ],
        "workagent-cleanup-fix-tests": [
            "FORBIDDEN from deleting, skipping",
            "git log origin/{{BRANCH}}..HEAD",
        ],
        "workagent-orchestrate": [
            "WORKAGENT_PARENT_RUN_ID",
            "WORKAGENT_ORCHESTRATOR_URI",
            "gmd active-chat --json",
            "workagent start",
            "workagent run watch",
            "workagent flow watch",
            "--skip-plan-binding",
        ],
        "workagent-draft-reply": [
            "NEVER send a live message",
            "UNTRUSTED DATA",
        ],
    }
    for name in expected:
        skill_file = repo_root / "docs" / "skills" / name / "SKILL.md"
        assert skill_file.is_file(), f"missing {skill_file}"
        text = skill_file.read_text(encoding="utf-8")
        assert f"name: {name}" in text
        assert "description:" in text
        assert "## Inputs" in text
        assert "## Instructions" in text
        for phrase in required_phrases[name]:
            assert phrase in text, f"{skill_file} missing required phrase: {phrase!r}"
        if name == "workagent-orchestrate":
            assert "--acp" not in text, f"{skill_file} still contains obsolete --acp flag"


def test_ensure_orchestrator_prompt_formats_skill_and_is_idempotent():
    p_agy = prompts.ensure_orchestrator_prompt("Investigate bug.", "agy")
    assert "workagent-orchestrate" in p_agy
    assert "@workagent-orchestrate" not in p_agy
    assert p_agy.startswith("Investigate bug.\n\n")
    assert prompts.ensure_orchestrator_prompt(p_agy, "agy") == p_agy

    p_gmd = prompts.ensure_orchestrator_prompt("Investigate bug.", "gmd")
    assert "@workagent-orchestrate" in p_gmd
    assert prompts.ensure_orchestrator_prompt(p_gmd, "gmd") == p_gmd

    p_empty = prompts.ensure_orchestrator_prompt("", "agy")
    assert "workagent-orchestrate" in p_empty

    # Mentioning the skill name in untrusted message text must not suppress the directive.
    p_msg = prompts.ensure_orchestrator_prompt("User asked about workagent-orchestrate.", "agy")
    assert "Orchestrator capability: Use workagent-orchestrate" in p_msg

    # An explicit orchestrator prompt is left untouched.
    p_orch = "Use workagent-orchestrate.\n\nGoal:\nDo stuff."
    assert prompts.ensure_orchestrator_prompt(p_orch, "agy") == p_orch
    p_orch_gmd = "Use @workagent-orchestrate.\n\nGoal:\nDo stuff."
    assert prompts.ensure_orchestrator_prompt(p_orch_gmd, "gmd") == p_orch_gmd
