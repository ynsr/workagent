from __future__ import annotations

import json
from typer.testing import CliRunner

from workagent import cli, store

runner = CliRunner()


def _seed_repo(tmp_path):
    repo_dir = tmp_path / "svc"
    repo_dir.mkdir()
    r = runner.invoke(
        cli.app,
        ["repo", "add", "--name", "svc", "--path", str(repo_dir),
         "--tracker", "github:acme/svc", "--no-fetch", "--release-branch", "master"],
    )
    assert r.exit_code == 0, r.output


def test_repo_update_sets_and_reads_rollback_defaults(isolated_config, tmp_path):
    _seed_repo(tmp_path)
    r = runner.invoke(
        cli.app,
        ["repo", "update", "svc",
         "--rollback-var", "DEPLOY_TAG",
         "--rollback-workflow", "rollback.yml",
         "--rollback-ref-kind", "commits",
         "--json"],
    )
    assert r.exit_code == 0, r.output
    data = json.loads(r.stdout)
    assert data["rollback_var"] == "DEPLOY_TAG"
    assert data["rollback_workflow"] == "rollback.yml"
    assert data["rollback_ref_kind"] == "commits"

    loaded = store.load_repos()["svc"]
    assert loaded["rollback_var"] == "DEPLOY_TAG"
    assert loaded["rollback_workflow"] == "rollback.yml"
    assert loaded["rollback_ref_kind"] == "commits"


def test_repo_update_rejects_invalid_rollback_ref_kind(isolated_config, tmp_path):
    _seed_repo(tmp_path)
    r = runner.invoke(
        cli.app,
        ["repo", "update", "svc", "--rollback-ref-kind", "branches"],
    )
    assert r.exit_code == 2
    assert "tags" in r.output and "commits" in r.output
