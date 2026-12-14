"""Tests for env-file sourcing (env.py + launch wiring)."""
from __future__ import annotations

from workagent import env


def test_default_content_has_required_exports():
    assert 'VISUAL' in env.DEFAULT_ENV_CONTENT
    assert 'EDITOR' in env.DEFAULT_ENV_CONTENT
    assert 'NO_PROXY' in env.DEFAULT_ENV_CONTENT
    assert 'chat.jibit.cloud' in env.DEFAULT_ENV_CONTENT
    assert 'PI_EDIT_VARIANT=hashline' in env.DEFAULT_ENV_CONTENT


def test_ensure_creates_default_once(isolated_config, monkeypatch):
    from workagent import store
    target = store.config_dir() / "env.sh"
    assert not target.exists()
    got = env.ensure_env_file()
    assert got == target
    assert target.read_text() == env.DEFAULT_ENV_CONTENT
    # Second call preserves user edits (never overwrites).
    target.write_text("export FOO=bar\n")
    assert env.ensure_env_file() == target
    assert target.read_text() == "export FOO=bar\n"


def test_ensure_explicit_path(isolated_config, tmp_path):
    custom = tmp_path / "custom.sh"
    assert env.ensure_env_file(str(custom)) == custom
    assert custom.read_text() == env.DEFAULT_ENV_CONTENT


def test_parse_expands_defaults_against_environ(tmp_path, monkeypatch):
    f = tmp_path / "e.sh"
    f.write_text('export VISUAL="${VISUAL:-code --wait}"\n'
                 'export PI_EDIT_VARIANT=hashline\n'
                 '# comment\n\nexport NO_PROXY="a,b"\n')
    monkeypatch.delenv("VISUAL", raising=False)
    out = env.parse_env_file(f)
    assert out["VISUAL"] == "code --wait"
    assert out["PI_EDIT_VARIANT"] == "hashline"
    assert out["NO_PROXY"] == "a,b"
    monkeypatch.setenv("VISUAL", "vim")
    assert env.parse_env_file(f)["VISUAL"] == "vim"


def test_wrap_command_prefixes_source(tmp_path):
    f = tmp_path / "e.sh"
    f.write_text("export A=1\n")
    wrapped = env.wrap_command("cd /wt && omp foo", str(f))
    assert wrapped == f"source {f} && cd /wt && omp foo"
    assert env.wrap_command("cd /wt && omp foo", None) == "cd /wt && omp foo"


def test_resume_shell_command_sources_env(tmp_path, isolated_config, monkeypatch):
    from workagent import store
    from workagent.web_runs import _resume_shell_command
    env_file = store.config_dir() / "env.sh"
    env_file.write_text("export A=1\n")
    real = tmp_path / "r.jsonl"
    real.write_text("{}\n")
    cmd = _resume_shell_command("/wt", str(real), harness_name="omp")
    assert cmd.startswith(f"source {env_file} && cd /wt && omp --approval-mode=yolo --resume")
    fresh = _resume_shell_command("/wt", str(tmp_path / "missing.jsonl"), harness_name="omp")
    assert fresh.startswith(f"source {env_file} && cd /wt && omp --approval-mode=yolo --session-dir")
    cmd_agy = _resume_shell_command("/wt", str(real))
    assert cmd_agy.startswith(f"source {env_file} && cd /wt && agy-guard --dangerously-skip-permissions")


def test_headless_launch_gets_parsed_env(tmp_path, isolated_config, monkeypatch):
    from workagent import backend, store
    env_file = store.config_dir() / "env.sh"
    env_file.write_text("export TEST_WA_ENV=hello123\n")
    monkeypatch.setattr(backend.shutil, "which", lambda n: f"/usr/bin/{n}")
    seen = {}

    def fake_run(argv, cwd, **kw):
        seen.update(kw)
        class Proc:
            returncode = 0
        return Proc()

    monkeypatch.setattr(backend.subprocess, "run", fake_run)
    backend.launch("omp", "p", str(tmp_path), no_tty=True,
                   env_file=str(env_file))
    assert seen["env"]["TEST_WA_ENV"] == "hello123"

def test_tty_launch_applies_overlay_before_exec(tmp_path, isolated_config, monkeypatch):
    from workagent import backend, store
    env_file = store.config_dir() / "env.sh"
    env_file.write_text("export TEST_WA_ENV=tty123\n")
    monkeypatch.delenv("TEST_WA_ENV", raising=False)
    monkeypatch.setattr(backend.shutil, "which", lambda n: f"/usr/bin/{n}")
    seen = {}

    def fake_execvp(path, argv):
        seen["environ"] = dict(backend.os.environ)
        raise RuntimeError("stop after exec")

    monkeypatch.setattr(backend.os, "execvp", fake_execvp)
    monkeypatch.setattr(backend, "cd_worktree", lambda d: None)
    import pytest as _pytest
    with _pytest.raises(RuntimeError, match="stop after exec"):
        backend.get_harness("omp").launch("p", str(tmp_path), False,
                                          env_file=str(env_file))
    assert seen["environ"].get("TEST_WA_ENV") == "tty123"


def test_merged_env_overlay(tmp_path, isolated_config, monkeypatch):
    from workagent import store
    env_file = store.config_dir() / "env.sh"
    env_file.write_text("export TEST_WA_MERGED=yes456\n")
    monkeypatch.delenv("TEST_WA_MERGED", raising=False)
    assert env.merged_env(str(env_file))["TEST_WA_MERGED"] == "yes456"


def test_pre_release_gate_sources_env(tmp_path, isolated_config):
    import subprocess
    from workagent import release_gates as g
    from workagent import store
    src = tmp_path / "src"
    src.mkdir()
    for a in (["init", "-q", str(src)],
              ["-C", str(src), "config", "user.email", "t@t"],
              ["-C", str(src), "config", "user.name", "t"]):
        subprocess.run(["git", *a], check=True)
    (src / "f.txt").write_text("x")
    subprocess.run(["git", "-C", str(src), "add", "."], check=True)
    subprocess.run(["git", "-C", str(src), "commit", "-qm", "init"], check=True)
    sha = subprocess.run(["git", "-C", str(src), "rev-parse", "HEAD"],
                         capture_output=True, text=True, check=True).stdout.strip()
    env_file = store.config_dir() / "env.sh"
    env_file.write_text("export TEST_WA_GATE=gate789\n")
    g.run_local_gate(str(src), "proj", sha,
                     "test \"$TEST_WA_GATE\" = gate789", 60)

def test_ensure_proxy_env_sets_when_listener_up(monkeypatch):
    monkeypatch.setattr(env, "_proxy_listener_up", lambda port: True)
    d: dict[str, str] = {}
    env.ensure_proxy_env(d)
    assert d["http_proxy"] == env.PROXY_ADDR
    assert d["https_proxy"] == env.PROXY_ADDR
    assert d["HTTP_PROXY"] == env.PROXY_ADDR
    assert d["HTTPS_PROXY"] == env.PROXY_ADDR


def test_ensure_proxy_env_respects_existing(monkeypatch):
    monkeypatch.setattr(env, "_proxy_listener_up", lambda port: True)
    d = {"http_proxy": "http://custom:9999"}
    env.ensure_proxy_env(d)
    assert d["http_proxy"] == "http://custom:9999"
    assert "https_proxy" not in d


def test_ensure_proxy_env_skips_when_listener_down(monkeypatch):
    monkeypatch.setattr(env, "_proxy_listener_up", lambda port: False)
    d: dict[str, str] = {}
    env.ensure_proxy_env(d)
    assert d == {}


def test_run_cmd_ensures_proxy(monkeypatch):
    import subprocess

    from workagent import errors as E

    for v in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setattr(env, "_proxy_listener_up", lambda port: True)
    seen = {}

    def _fake(argv, **kw):
        seen["proxy"] = __import__("os").environ.get("http_proxy")

        class _P:
            returncode = 0
            stdout = "ok"
            stderr = ""

        return _P()

    monkeypatch.setattr(subprocess, "run", _fake)
    E.run_cmd("gh", "pr", "view", "1", echo=False)
    assert seen["proxy"] == env.PROXY_ADDR

def test_merged_env_and_launch_env_auto_create_default(isolated_config):
    from workagent import env, store
    target = store.config_dir() / "env.sh"
    assert not target.exists()
    out = env.merged_env(None)
    assert target.is_file()
    assert out.get("PI_EDIT_VARIANT") == "hashline"


def test_prodtest_scripts_env_uses_merged_env(isolated_config, monkeypatch):
    from workagent import prodtest_scripts, store
    ef = store.config_dir() / "env.sh"
    ef.write_text("export PT_SCRIPT_VAR=from_env_sh\n")
    monkeypatch.delenv("PT_SCRIPT_VAR", raising=False)
    got = prodtest_scripts._env()
    assert got.get("PT_SCRIPT_VAR") == "from_env_sh"


def test_spawn_terminal_step_wraps_with_env_sh(isolated_config, monkeypatch):
    from workagent import cli_flow_util, cli_harness, store
    seen = {}
    monkeypatch.setattr(cli_harness, "spawn_in_terminal", lambda cmd, cwd="": (seen.setdefault("cmd", cmd), 42)[1])
    cli_flow_util.spawn_terminal_step("start", ["github:o/r#1"], cwd="/tmp")
    ef = store.config_dir() / "env.sh"
    assert seen["cmd"].startswith(f"source {ef} && ")


def test_systemd_user_environment_parses_graphical_keys(monkeypatch):
    import subprocess
    monkeypatch.delenv("WORKAGENT_DISABLE_SYSTEMD_ENV", raising=False)
    monkeypatch.setattr(env.sys, "platform", "linux")
    monkeypatch.setattr(env.shutil, "which", lambda n: "/usr/bin/systemctl")

    class _Proc:
        returncode = 0
        stdout = (
            "DISPLAY=:0\n"
            "WAYLAND_DISPLAY=wayland-0\n"
            "XAUTHORITY=/run/user/1000/.mutter-Xwaylandauth.ABC123\n"
            "XDG_RUNTIME_DIR=/run/user/1000\n"
            "UNRELATED_SECRET=nope\n"
            "MALFORMED_LINE\n"
        )

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _Proc())
    got = env._systemd_user_environment()
    assert got == {
        "DISPLAY": ":0",
        "WAYLAND_DISPLAY": "wayland-0",
        "XAUTHORITY": "/run/user/1000/.mutter-Xwaylandauth.ABC123",
        "XDG_RUNTIME_DIR": "/run/user/1000",
    }


def test_systemd_user_environment_unquotes_shell_values(monkeypatch):
    import subprocess
    monkeypatch.delenv("WORKAGENT_DISABLE_SYSTEMD_ENV", raising=False)
    monkeypatch.setattr(env.sys, "platform", "linux")
    monkeypatch.setattr(env.shutil, "which", lambda n: "/usr/bin/systemctl")

    class _Proc:
        returncode = 0
        stdout = (
            'XAUTHORITY="/path/with space/.Xauthority"\n'
            "XDG_CURRENT_DESKTOP=$'GNOME\\x20Shell'\n"
            "DISPLAY=''\n"
        )

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _Proc())
    got = env._systemd_user_environment()
    assert got == {
        "XAUTHORITY": "/path/with space/.Xauthority",
        "XDG_CURRENT_DESKTOP": "GNOME Shell",
    }


def test_systemd_user_environment_fails_closed(monkeypatch):
    import subprocess
    monkeypatch.delenv("WORKAGENT_DISABLE_SYSTEMD_ENV", raising=False)
    monkeypatch.setattr(env.sys, "platform", "linux")
    monkeypatch.setattr(env.shutil, "which", lambda n: None)
    assert env._systemd_user_environment() == {}

    called = []
    monkeypatch.setattr(env.shutil, "which", lambda n: "/usr/bin/systemctl")
    monkeypatch.setattr(
        subprocess, "run",
        lambda *a, **k: called.append(a) or type("P", (), {"returncode": 1, "stdout": "DISPLAY=:0\n"})(),
    )
    assert env._systemd_user_environment() == {}
    assert len(called) == 1


def test_graphical_session_env_hydrates_missing_and_replaces_stale_xauth(tmp_path, monkeypatch):
    monkeypatch.setattr(env.sys, "platform", "linux")
    live_xauth = tmp_path / ".mutter-Xwaylandauth.NEW"
    live_xauth.write_text("cookie")
    stale_xauth = tmp_path / ".mutter-Xwaylandauth.OLD"

    probed = []

    def _fake_sd():
        probed.append(1)
        return {
            "DISPLAY": ":0",
            "WAYLAND_DISPLAY": "wayland-0",
            "XAUTHORITY": str(live_xauth),
            "XDG_RUNTIME_DIR": "/run/user/1000",
        }

    monkeypatch.setattr(env, "_systemd_user_environment", _fake_sd)

    # Missing display/wayland/xauth (typical systemd service env) -> hydrated.
    got = env.graphical_session_env({"WORKAGENT_SERVICE": "1", "XDG_RUNTIME_DIR": "/run/user/1000"})
    assert got == {
        "DISPLAY": ":0",
        "WAYLAND_DISPLAY": "wayland-0",
        "XAUTHORITY": str(live_xauth),
    }

    # Stale XAUTHORITY file -> replaced with live existing one; existing DISPLAY kept.
    got_stale = env.graphical_session_env({"DISPLAY": ":1", "XAUTHORITY": str(stale_xauth)})
    assert got_stale["XAUTHORITY"] == str(live_xauth)
    assert "DISPLAY" not in got_stale

    # Complete valid env outside WORKAGENT_SERVICE -> fast-path skip (no probe).
    probed.clear()
    got_complete = env.graphical_session_env({"DISPLAY": ":0", "XAUTHORITY": str(live_xauth)})
    assert got_complete == {}
    assert probed == []

    # Non-Linux -> always empty.
    monkeypatch.setattr(env.sys, "platform", "darwin")
    assert env.graphical_session_env({}) == {}


def test_merged_env_hydrates_graphical_session_env(isolated_config, monkeypatch):
    monkeypatch.setattr(env.sys, "platform", "linux")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("XAUTHORITY", raising=False)
    monkeypatch.setattr(
        env, "_systemd_user_environment",
        lambda: {"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0", "XAUTHORITY": "/tmp/xauth"},
    )
    out = env.merged_env(None)
    assert out["DISPLAY"] == ":0"
    assert out["WAYLAND_DISPLAY"] == "wayland-0"
    assert out["XAUTHORITY"] == "/tmp/xauth"
