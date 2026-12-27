"""Shared fixtures: isolated config dir, sys.path for src layout."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parent.parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

NETWORK_CLIS = ("gh", "glab", "jira")


def pytest_addoption(parser):
    parser.addoption(
        "--mock-network",
        action="store_true",
        default=True,
        help="fail fast on network CLIs (gh/glab/jira) instead of spawning them (default: on)",
    )
    parser.addoption(
        "--allow-network",
        action="store_false",
        dest="mock_network",
        help="opt out of the network-CLI guard (real gh/glab/jira calls allowed; may hang offline)",
    )


def network_guard(real_run):
    """Wrap subprocess.run: network CLIs fail fast, rest passes through.

    gh/glab/jira raise FileNotFoundError instantly (run_cmd converts to
    HarnessError "command not found"); every other argv — including git —
    delegates to the real run untouched.
    """

    def _guard(*args, **kwargs):
        argv = args[0] if args else kwargs.get("args", [])
        cmd = argv[0] if argv else ""
        if isinstance(cmd, str) and Path(cmd).name in NETWORK_CLIS:
            raise FileNotFoundError(f"mocked offline: {cmd}")
        return real_run(*args, **kwargs)

    return _guard


@pytest.fixture(autouse=True)
def _mock_network_clis(request, monkeypatch):
    # Default-on: gh/glab/jira spawn → FileNotFoundError instantly
    # a specific CLI stub monkeypatch subprocess.run again — later patches
    # compose over this one. --allow-network opts out for live-CLI runs.
    if not request.config.getoption("mock_network"):
        return
    import subprocess

    monkeypatch.setattr(subprocess, "run", network_guard(subprocess.run))


@pytest.fixture(autouse=True)
def _isolate_workagent_env(tmp_path, monkeypatch):
    """Isolate config/DB and Antigravity home for every test so prod DB is never touched."""
    import os
    cfg = tmp_path / "workagent-config"
    cfg.mkdir(exist_ok=True)
    agy = tmp_path / "antigravity-home"
    agy.mkdir(exist_ok=True)
    gmd_cfg = tmp_path / "gemdelegate-config"
    gmd_cfg.mkdir(exist_ok=True)
    # Clear all inherited WORKAGENT_* env vars (e.g. WORKAGENT_RUN_ID,
    # WORKAGENT_RUN_DIR, WORKAGENT_SERVICE when pytest runs inside a workagent
    # session) so host run/service state never leaks into tests.
    for key in list(os.environ):
        if key.startswith("WORKAGENT_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("WORKAGENT_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("ANTIGRAVITY_HOME", str(agy))
    monkeypatch.setenv("GEMDELEGATE_CONFIG_DIR", str(gmd_cfg))
    monkeypatch.setenv("WORKAGENT_DISABLE_SYSTEMD_ENV", "1")
    monkeypatch.setenv("WORKAGENT_CACHE_SCHEDULER", "0")
    from workagent import cache_scheduler as _cs, cli_core as _cc, swr as _swr
    _cc._CLI_ARGV.clear()
    _swr.set_background_enabled(False)
    _cs.set_active_scheduler(None)
    try:
        yield cfg
    finally:
        _cc._CLI_ARGV.clear()
        _swr.set_background_enabled(False)
        _cs.set_active_scheduler(None)
        os.environ.pop("WORKAGENT_SERVICE", None)


@pytest.fixture
def isolated_config(_isolate_workagent_env):
    return _isolate_workagent_env
