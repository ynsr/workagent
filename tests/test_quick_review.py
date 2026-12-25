"""Unit tests for workagent.quick_review."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from workagent import quick_review as qr
from workagent import store
from workagent.errors import HarnessError


def _init_git_repo(path: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=path, check=True, capture_output=True)


def test_build_bundle_spec_plan_combines_both_files(tmp_path: Path):
    spec = tmp_path / "spec.md"
    plan = tmp_path / "plan.md"
    spec.write_text("# Spec\nMust support JSON output.\n", encoding="utf-8")
    plan.write_text("# Plan\nStep 1: Add --json flag.\n", encoding="utf-8")

    bundle, meta = qr.build_bundle("spec-plan", files=[spec, plan], max_bytes=20_000)
    assert "Cross-document contradictions" in bundle
    assert "Must support JSON output." in bundle
    assert "Step 1: Add --json flag." in bundle
    assert meta["truncated"] is False
    assert meta["targets"] == [str(spec), str(plan)]
    assert meta["bundle_bytes"] == len(bundle.encode("utf-8"))


def test_build_bundle_truncates_oversized_files(tmp_path: Path):
    big = tmp_path / "big.md"
    big.write_text("A" * 10_000, encoding="utf-8")

    bundle, meta = qr.build_bundle("spec-plan", files=[big], max_bytes=3_000)
    assert meta["truncated"] is True
    assert "[TRUNCATED:" in bundle
    assert meta["bundle_bytes"] <= 3_000


def test_build_bundle_multisection_budget_and_dynamic_fence(tmp_path: Path):
    small = tmp_path / "small.md"
    big = tmp_path / "big.md"
    small.write_text("tiny\n", encoding="utf-8")
    big.write_text("```python\nprint('hi')\n```\n" + ("B" * 8_000), encoding="utf-8")

    bundle, meta = qr.build_bundle("spec-plan", files=[small, big], max_bytes=3_000)
    assert meta["truncated"] is True
    assert meta["bundle_bytes"] <= 3_000
    assert "````" in bundle

    # Small section with fenced code block stays intact and gets a 4-backtick outer fence
    bundle_ok, meta_ok = qr.build_bundle("spec-plan", files=[small, tmp_path / "big.md"], max_bytes=20_000)
    assert meta_ok["truncated"] is False
    assert "````\n```python" in bundle_ok


def test_truncate_utf8_reports_actual_kept_bytes():
    text = "X" * 5_000
    clipped, did_clip = qr._truncate_utf8(text, 200)
    assert did_clip is True
    assert len(clipped.encode("utf-8")) <= 200
    assert "[TRUNCATED: showing " in clipped
    # Tiny budget smaller than marker still respects budget
    tiny, did_tiny = qr._truncate_utf8(text, 10)
    assert did_tiny is True
    assert len(tiny.encode("utf-8")) <= 10


def test_build_bundle_missing_file_raises_usage(tmp_path: Path):
    missing = tmp_path / "nope.md"
    with pytest.raises(HarnessError) as exc:
        qr.build_bundle("spec-plan", files=[missing])
    assert exc.value.exit_code == 2


def test_extract_markdown_section():
    doc = (
        "# Plan\n"
        "Intro text\n\n"
        "## Task 1: Parser\n"
        "Implement parse_verdict.\n\n"
        "### Edge cases\n"
        "Handle fenced JSON.\n\n"
        "## Task 2: CLI\n"
        "Wire typer command.\n"
    )
    sec = qr.extract_markdown_section(doc, "Task 1")
    assert "Implement parse_verdict." in sec
    assert "Handle fenced JSON." in sec
    assert "Task 2: CLI" not in sec
    # Missing heading returns full document unchanged
    assert qr.extract_markdown_section(doc, "Nonexistent") == doc


def test_read_git_diff_and_staged_and_flag_rejection(tmp_path: Path):
    _init_git_repo(tmp_path)
    f = tmp_path / "app.py"
    f.write_text("print('v1')\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True)

    f.write_text("print('v2')\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=tmp_path, check=True)
    staged = qr.read_git_diff("staged", str(tmp_path))
    assert "-print('v1')" in staged
    assert "+print('v2')" in staged

    subprocess.run(["git", "commit", "-m", "v2"], cwd=tmp_path, check=True, capture_output=True)
    rng = qr.read_git_diff("HEAD~1..HEAD", str(tmp_path))
    assert "+print('v2')" in rng

    with pytest.raises(HarnessError) as exc:
        qr.read_git_diff("--output=/tmp/evil", str(tmp_path))
    assert exc.value.exit_code == 2


def test_quick_review_config_defaults_and_normalization(isolated_config: Path):
    assert store.quick_review_config() == {
        "harness": "",
        "model": "",
        "effort": "",
        "gmd_mode": "chat",
        "timeout_s": 120,
        "max_bytes": 100_000,
    }
    cfg = store.load_config()
    cfg["quick_review"] = {
        "harness": "gmd",
        "model": "Hydrogen",
        "gmd_mode": "fast",
        "timeout_s": "not-a-number",
        "max_bytes": 50_000,
    }
    store.save_config(cfg)
    loaded = store.quick_review_config()
    assert loaded["harness"] == "gmd"
    assert loaded["model"] == "Hydrogen"
    assert loaded["gmd_mode"] == "chat"
    assert loaded["timeout_s"] == 120
    assert loaded["max_bytes"] == 50_000


def test_resolve_quick_harness_precedence(monkeypatch, isolated_config: Path):
    # Auto-detect prefers omp over agy-guard over gmd
    monkeypatch.setattr(qr.shutil, "which", lambda name: f"/bin/{name}" if name in ("omp", "agy-guard", "gmd") else None)
    assert qr.resolve_quick_harness() == "omp"

    monkeypatch.setattr(qr.shutil, "which", lambda name: f"/bin/{name}" if name in ("agy-guard", "gmd") else None)
    assert qr.resolve_quick_harness() == "agy"

    # Config overrides auto-detect
    cfg = store.load_config()
    cfg["quick_review"] = {"harness": "gmd"}
    store.save_config(cfg)
    assert qr.resolve_quick_harness() == "gmd"

    # Env overrides config
    monkeypatch.setenv("WORKAGENT_QUICK_REVIEW_HARNESS", "agy")
    assert qr.resolve_quick_harness() == "agy"

    # Explicit overrides env
    assert qr.resolve_quick_harness("omp") == "omp"

    with pytest.raises(HarnessError) as exc:
        qr.resolve_quick_harness("bogus-harness")
    assert exc.value.exit_code == 2


def test_build_quick_argv_all_harnesses(monkeypatch):
    monkeypatch.setattr("workagent.gmd_harness.resolve_gmd_binary", lambda: "gmd")

    omp_argv = qr.build_quick_argv(
        "omp", prompt_text="hello world", bundle_path="/tmp/b.md", model="", effort="low", dry_run=False
    )
    assert omp_argv[:4] == ["omp", "-p", "--approval-mode=yolo", "--auto-approve"]
    assert "--smol" in omp_argv
    assert "--no-tools" in omp_argv
    assert "--no-skills" in omp_argv
    assert "--no-rules" in omp_argv
    assert "--thinking=low" in omp_argv
    assert omp_argv[-1] == "hello world"

    agy_argv = qr.build_quick_argv(
        "agy", prompt_text="hello", bundle_path="/tmp/b.md", model="gemini-3.8-flash-low", effort="low", dry_run=True
    )
    assert agy_argv[0] == "agy-guard"
    assert "--disable-slash-commands" in agy_argv
    assert "--output-format" in agy_argv
    assert "--model" in agy_argv and "gemini-3.8-flash-low" in agy_argv
    assert "-p=<bundle:5B>" in agy_argv

    gmd_argv = qr.build_quick_argv(
        "gmd", prompt_text="hello", bundle_path="/tmp/b.md", model="Hydrogen", effort="low",
        gmd_mode="fast", timeout_s=90, dry_run=False,
    )
    assert gmd_argv[:8] == ["gmd", "ask", "--headless", "--no-prefix", "--mode", "chat", "--file", "/tmp/b.md"]
    assert "--json" in gmd_argv
    assert "--timeout" in gmd_argv and "90" in gmd_argv
    assert "--model" in gmd_argv and "Hydrogen" in gmd_argv
    assert "--thinking-level" in gmd_argv and "low" in gmd_argv

    gmd_task_argv = qr.build_quick_argv(
        "gmd", prompt_text="hello", bundle_path="/tmp/b.md", model="Hydrogen", effort="low",
        gmd_mode="task", timeout_s=90, dry_run=False,
    )
    assert "--mode" in gmd_task_argv and "task" in gmd_task_argv
    assert "--thinking-level" not in gmd_task_argv

    with pytest.raises(HarnessError) as bad_mode:
        qr.build_quick_argv(
            "gmd", prompt_text="hello", bundle_path="/tmp/b.md", gmd_mode="bogus"
        )
    assert bad_mode.value.exit_code == 2


def test_extract_response_text_formats():
    agy_out = "\n".join([
        json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": '{"verdict":'}}),
        json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": '"approved"}'}}),
        json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": '{"verdict":"approved"}'}}),
    ])
    assert qr.extract_response_text("agy", agy_out) == '{"verdict":"approved"}'

    gmd_json = json.dumps({"status": "completed", "response": '{"verdict":"changes_requested"}'})
    assert qr.extract_response_text("gmd", gmd_json) == '{"verdict":"changes_requested"}'

    # Raw verdict JSON without an envelope must be preserved intact
    gmd_raw_verdict = json.dumps({"verdict": "approved", "summary": "Looks good.", "blockers": []})
    assert qr.extract_response_text("gmd", gmd_raw_verdict) == gmd_raw_verdict

    gmd_ndjson = "\n".join([
        json.dumps({"type": "delta", "text": "part1 "}),
        json.dumps({"type": "done", "summary": '{"verdict":"approved"}'}),
    ])
    assert qr.extract_response_text("gmd", gmd_ndjson) == '{"verdict":"approved"}'

    assert qr.extract_response_text("omp", "  hello  ") == "hello"


def test_parse_verdict_variants():
    plain = json.dumps({
        "verdict": "approved",
        "summary": "Looks solid.",
        "contradictions": [],
        "blockers": [],
        "suggestions": ["Minor naming tweak"],
    })
    out = qr.parse_verdict(plain)
    assert out["verdict"] == "approved"
    assert out["suggestions"] == ["Minor naming tweak"]

    fenced = f"Here is my review:\n```json\n{plain}\n```\n"
    assert qr.parse_verdict(fenced)["verdict"] == "approved"

    changes = qr.parse_verdict(json.dumps({
        "verdict": "changes_requested",
        "contradictions": ["Spec says exit 2, plan says exit 1"],
        "blockers": ["Missing timeout handling"],
        "suggestions": [],
    }))
    assert changes["verdict"] == "changes_requested"
    assert len(changes["contradictions"]) == 1
    assert len(changes["blockers"]) == 1

    with pytest.raises(HarnessError) as exc:
        qr.parse_verdict("not json at all")
    assert exc.value.exit_code == 1

    with pytest.raises(HarnessError) as exc2:
        qr.parse_verdict('{"verdict": "maybe"}')
    assert exc2.value.exit_code == 1

    # Blank strings, None, and False in list fields should normalize out
    blank = qr.parse_verdict('{"contradictions": "", "blockers": ["   ", null, false], "suggestions": false}')
    assert blank["verdict"] == "approved"
    assert blank["contradictions"] == []
    assert blank["blockers"] == []
    assert blank["suggestions"] == []

    # Earlier non-verdict JSON fenced block must be skipped in favor of the verdict object
    prefixed = (
        "Example payload:\n```json\n{\"foo\": \"bar\"}\n```\n"
        "Actual review:\n```json\n"
        "{\"verdict\": \"approved\", \"summary\": \"Clean.\", \"contradictions\": [], \"blockers\": [], \"suggestions\": []}\n"
        "```\n"
    )
    assert qr.parse_verdict(prefixed)["verdict"] == "approved"


def test_run_quick_review_timeout_and_nonzero_exit(tmp_path: Path, monkeypatch):
    spec = tmp_path / "spec.md"
    spec.write_text("# Spec\n", encoding="utf-8")
    monkeypatch.setattr("workagent.backend.check_binary", lambda _b: None)

    class _FakeProc:
        def __init__(self, *, returncode=0, stdout="", stderr="", timeout=False):
            self.pid = 999999
            self.returncode = returncode
            self._stdout = stdout
            self._stderr = stderr
            self._timeout = timeout

        def communicate(self, timeout=None):
            if self._timeout:
                raise subprocess.TimeoutExpired(cmd=["omp"], timeout=timeout or 5)
            return self._stdout, self._stderr

        def wait(self, timeout=None):
            return self.returncode

    monkeypatch.setattr(qr.subprocess, "Popen", lambda *_a, **_kw: _FakeProc(timeout=True))
    with pytest.raises(HarnessError) as exc:
        qr.run_quick_review("spec-plan", files=[spec], harness="omp", timeout_s=5)
    assert exc.value.exit_code == 1
    assert "timed out" in str(exc.value)

    monkeypatch.setattr(qr.subprocess, "Popen", lambda *_a, **_kw: _FakeProc(returncode=2, stdout="", stderr="boom"))
    with pytest.raises(HarnessError) as exc2:
        qr.run_quick_review("spec-plan", files=[spec], harness="omp")
    assert exc2.value.exit_code == 1
    assert "boom" in str(exc2.value)


def test_run_quick_review_keyboard_interrupt_kills_pg_and_closes_pipes(tmp_path: Path, monkeypatch):
    spec = tmp_path / "spec.md"
    spec.write_text("# Spec\n", encoding="utf-8")
    monkeypatch.setattr("workagent.backend.check_binary", lambda _b: None)

    killed: list[int] = []
    closed: list[str] = []

    class _Pipe:
        def __init__(self, name: str):
            self._name = name

        def close(self) -> None:
            closed.append(self._name)

    class _InterruptProc:
        def __init__(self):
            self.pid = 424242
            self.returncode = None
            self.stdout = _Pipe("stdout")
            self.stderr = _Pipe("stderr")

        def communicate(self, timeout=None):
            raise KeyboardInterrupt()

        def wait(self, timeout=None):
            return -15

    monkeypatch.setattr(qr.os, "killpg", lambda pid, _sig: killed.append(pid))
    monkeypatch.setattr(qr.subprocess, "Popen", lambda *_a, **_kw: _InterruptProc())

    with pytest.raises(KeyboardInterrupt):
        qr.run_quick_review("spec-plan", files=[spec], harness="omp", timeout_s=5)
    assert killed == [424242]
    assert set(closed) == {"stdout", "stderr"}
