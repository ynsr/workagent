"""Draft-reply prompt: references the compact `workagent-draft-reply` skill (issue #102, #336)."""

from __future__ import annotations


def build_draft_reply_prompt(harness: str | None = None) -> str:
    """Build the compact draft-reply prompt using `@workagent-draft-reply` for gmd."""
    from . import prompts as _prompts

    skill = _prompts.skill_ref("workagent-draft-reply", harness)
    return f"Use {skill} to draft a Persian reply to the chat message above."


DRAFT_REPLY_PROMPT = "Use workagent-draft-reply to draft a Persian reply to the chat message above."
