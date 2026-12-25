import json
from tests.cli_helpers import _invoke


def test_config_show_and_set_default_harness(isolated_config):
    r1 = _invoke("config", "show", "--json")
    assert r1.exit_code == 0
    assert json.loads(r1.stdout)["default_harness"] == "agy"

    r2 = _invoke("config", "set", "default-harness", "omp", "--json")
    assert r2.exit_code == 0
    assert json.loads(r2.stdout)["default_harness"] == "omp"

    r3 = _invoke("config", "set", "default-harness", "claude")
    assert r3.exit_code == 2


def test_config_set_underscore_key(isolated_config):
    r = _invoke("config", "set", "default_harness", "omp", "--json")
    assert r.exit_code == 0
    assert json.loads(r.stdout)["default_harness"] == "omp"


def test_config_set_invalid_key(isolated_config):
    r = _invoke("config", "set", "invalid-key", "omp")
    assert r.exit_code == 2
    assert "unknown config key" in r.stderr


def test_config_show_human_readable(isolated_config):
    r = _invoke("config", "show")
    assert r.exit_code == 0
    assert "default_harness: agy" in r.stdout
    assert "supported_harnesses:" in r.stdout


def test_config_set_human_readable(isolated_config):
    r = _invoke("config", "set", "default-harness", "omp")
    assert r.exit_code == 0
    assert "default_harness: omp" in r.stdout
    assert "default_harness = omp" in r.stderr


def test_config_set_default_model_and_effort(isolated_config):
    r1 = _invoke("config", "set", "default-model", "gemini-pro", "--json")
    assert r1.exit_code == 0
    assert json.loads(r1.stdout)["default_model"] == "gemini-pro"

    r2 = _invoke("config", "set", "default-effort", "high", "--json")
    assert r2.exit_code == 0
    assert json.loads(r2.stdout)["default_effort"] == "high"

    r3 = _invoke("config", "show", "--json")
    assert r3.exit_code == 0
    data = json.loads(r3.stdout)
    assert data["default_model"] == "gemini-pro"
    assert data["default_effort"] == "high"

    # Clearing back to empty string works
    r4 = _invoke("config", "set", "default-model", "", "--json")
    assert r4.exit_code == 0
    assert json.loads(r4.stdout)["default_model"] == ""


def test_config_auto_orchestrator_harness_and_env_override(isolated_config, monkeypatch):
    from workagent import store

    monkeypatch.delenv("WORKAGENT_AUTO_ORCHESTRATOR_HARNESS", raising=False)
    r0 = _invoke("config", "show", "--json")
    assert r0.exit_code == 0
    assert json.loads(r0.stdout)["auto_orchestrator_harness"] == ""
    assert store.auto_orchestrator_harness() == ""

    r1 = _invoke("config", "set", "auto-orchestrator-harness", "omp", "--json")
    assert r1.exit_code == 0
    assert json.loads(r1.stdout)["auto_orchestrator_harness"] == "omp"
    assert store.auto_orchestrator_harness() == "omp"

    r2 = _invoke("config", "set", "auto_orchestrator_harness", "gmd", "--json")
    assert r2.exit_code == 0
    assert json.loads(r2.stdout)["auto_orchestrator_harness"] == "gmd"
    assert store.auto_orchestrator_harness() == "gmd"

    # Env override wins and supports disabling
    monkeypatch.setenv("WORKAGENT_AUTO_ORCHESTRATOR_HARNESS", "agy")
    assert store.auto_orchestrator_harness() == "agy"
    monkeypatch.setenv("WORKAGENT_AUTO_ORCHESTRATOR_HARNESS", "none")
    assert store.auto_orchestrator_harness() == ""
    monkeypatch.delenv("WORKAGENT_AUTO_ORCHESTRATOR_HARNESS", raising=False)

    # Invalid harness rejected with exit 2
    r_bad = _invoke("config", "set", "auto-orchestrator-harness", "invalid-h")
    assert r_bad.exit_code == 2

    # Clearing back to empty string or disabling aliases disables
    for alias in ("", "none", "off"):
        r_clear = _invoke("config", "set", "auto-orchestrator-harness", alias, "--json")
        assert r_clear.exit_code == 0
        assert json.loads(r_clear.stdout)["auto_orchestrator_harness"] == ""
        assert store.auto_orchestrator_harness() == ""
