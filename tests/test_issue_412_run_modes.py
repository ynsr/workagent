"""Regression tests for issue #412: drop --acp from CLI, retain CLI preview,
keep acp_harness.py deprecated, and default Web AI harnesses to headless."""
from __future__ import annotations

import pytest
from typer.testing import CliRunner

from workagent import acp_harness, backend, cli, cli_action, cli_harness, web_args

runner = CliRunner()


def test_acp_harness_module_remains_and_is_deprecated():
    assert acp_harness.__doc__ and "deprecated" in acp_harness.__doc__.lower()
    assert hasattr(acp_harness, "OmpAcpHarness")
    assert hasattr(acp_harness, "HarnessOptions")


@pytest.mark.parametrize(
    "argv",
    [
        ["start", "github:o/r#1", "--acp"],
        ["review", "https://github.com/o/r/pull/1", "--acp"],
        ["sync", "github:o/r#1", "--acp"],
        ["adhoc", "github:o/r#1", "--prompt", "hi", "--acp"],
        ["action", "run", "my-act", "github:o/r#1", "--acp"],
        ["orchestrate", "--repo", "r", "--prompt", "hi", "--acp"],
        ["cleanup", "github:o/r#1", "--acp"],
        ["fix-ci", "github:o/r#1", "--acp"],
        ["flow", "run", "t1", "github:o/r#1", "--acp"],
        ["release", "fix-default", "proj", "--acp"],
        ["prodtest", "plan", "proj", "--acp"],
        ["prodtest", "run", "proj", "--acp"],
    ],
)
def test_cli_rejects_acp_flag(argv):
    res = runner.invoke(cli.app, argv)
    assert res.exit_code == 2
    assert "--acp" in res.output


def test_cli_help_omits_acp_flag():
    for argv in (["start", "--help"], ["review", "--help"], ["adhoc", "--help"],
                 ["orchestrate", "--help"], ["flow", "run", "--help"], ["--help-compact"]):
        res = runner.invoke(cli.app, argv)
        assert res.exit_code == 0, res.output
        assert "--acp" not in res.output


def test_web_args_rejects_acp_and_run_mode_acp():
    with pytest.raises(web_args.ApiError) as e1:
        web_args._validate_args("start", ["github:o/r#1", "--acp"])
    assert e1.value.status == 400
    with pytest.raises(web_args.ApiError) as e2:
        web_args._validate_args("start", ["github:o/r#1", "--run-mode", "acp"])
    assert e2.value.status == 400
    # CLI preview remains allowed via web_args validation if passed explicitly
    assert web_args._validate_args("start", ["github:o/r#1", "--run-mode", "preview"]) is None


def test_web_ai_harness_defaults_to_headless(monkeypatch):
    assert cli_harness.default_run_mode_for_harness("gmd") == "headless"
    assert cli_harness.default_run_mode_for_harness("omp") == "preview"
    assert cli_harness.is_exec_mode(False, harness="gmd") is True
    assert cli_harness.is_exec_mode(False, run_mode="preview", harness="gmd") is False
    assert cli_action._resolve_mode({}, launch=False, terminal=False, harness_name="gmd") == "headless"

    # Future Web AI harness with supports_bare_terminal = False
    class _FutureWebAI:
        name = "future-web"
        supports_bare_terminal = False

    orig_get = backend.get_harness
    monkeypatch.setattr(
        backend,
        "get_harness",
        lambda name: _FutureWebAI() if name == "future-web" else orig_get(name),
    )
    assert cli_harness.default_run_mode_for_harness("future-web") == "headless"
    assert cli_harness.is_exec_mode(False, harness="future-web") is True
    assert cli_action._resolve_mode({}, launch=False, terminal=False, harness_name="future-web") == "headless"


def test_watcher_does_not_use_acp():
    import inspect
    from workagent import watcher
    src = inspect.getsource(watcher)
    assert '"--acp"' not in src
    assert "'--acp'" not in src
