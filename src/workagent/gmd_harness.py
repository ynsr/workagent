"""Gemini Web harness backed by the `gmd` / `gemdelegate` CLI."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from .backend import HARNESSES, Harness
from .errors import HarnessError


class GmdHarness(Harness):
    """Gemini Web (`gmd` / `gemdelegate`) single-shot MCP delegation harness."""

    name: str = "gmd"
    label: str = "Gemini Web"
    binary: str = "gmd"
    supports_acp: bool = False
    supports_model_options: bool = True
    supports_bare_terminal: bool = False
    judge_argv: list[str] = ["--no-prefix"]
    watches_headless: bool = False

    def need_judgment(self) -> bool:
        return False

    def command_argv(self, prompt: str, no_tty: bool,
                     extra_args: list[str] | None = None,
                     model: str | None = None,
                     effort: str | None = None) -> list[str]:
        return [self.binary, "ask", prompt]

    def launch(self, prompt: str, workdir: str, no_tty: bool,
               extra_args: list[str] | None = None,
               env_file: str | None = None,
               timeout_s: int | None = None,
               session_file: str | None = None,
               on_conversation_id: Callable[[str], None] | None = None,
               model: str | None = None,
               effort: str | None = None) -> int:
        raise NotImplementedError

    def session_file_flag(self, path: str, metadata: dict | None = None) -> list[str]:
        return []

    def resume_argv(self, session_file: str, metadata: dict | None = None,
                    model: str | None = None,
                    effort: str | None = None) -> list[str]:
        return [self.binary, "ask", "--continue"]

    def bare_terminal_argv(self, scope_dir: str = "",
                           model: str | None = None,
                           effort: str | None = None) -> list[str]:
        raise HarnessError(
            "Gemini Web (gmd) is non-interactive and does not support bare terminal launch.",
            exit_code=2,
        )

    def watch_transcript(self, workdir: str, scope_dir: Path | None,
                         before: Path | None, run_id: int | None,
                         db: Path, result: dict | None = None,
                         session_file: str = "", launched_at: float = 0.0,
                         stop_event=None) -> None:
        return None

    def extract_last_assistant_text(self, transcript_path: str,
                                    max_chars: int | None = 4000) -> str:
        return ""

    def tool_error_rate(self, transcript_path: str,
                        since_line: int = 0) -> tuple[int, int] | None:
        return None


if GmdHarness.name not in HARNESSES:
    HARNESSES[GmdHarness.name] = GmdHarness()
