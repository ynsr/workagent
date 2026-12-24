from __future__ import annotations

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from workagent import cli, gitsmith, webapp

runner = CliRunner()


def _setup_app(isolated_config, tmp_path):
    repo_dir = tmp_path / "svc"
    repo_dir.mkdir(exist_ok=True)
    r = runner.invoke(
        cli.app,
        ["repo", "add", "--name", "svc", "--path", str(repo_dir),
         "--tracker", "github:acme/svc", "--no-fetch", "--release-branch", "master"],
    )
    assert r.exit_code == 0, r.output
    dist = tmp_path / "dist"
    dist.mkdir(exist_ok=True)
    dist.joinpath("index.html").write_text("<html>index</html>")
    return TestClient(webapp.create_app(dist, "127.0.0.1", 3344, ["devbox.local"]), base_url="http://localhost:3344")


def test_rollback_refs_endpoint(isolated_config, tmp_path, monkeypatch):
    client = _setup_app(isolated_config, tmp_path)
    monkeypatch.setattr(
        gitsmith, "rollback_refs",
        lambda repo, **kw: [{"kind": kw["kind"], "ref": "v1.0.0", "sha": "abc", "date": "2026-12-01", "subject": "rel"}],
    )
    resp = client.get("/api/repos/svc/rollback/refs?kind=tags&limit=10")
    assert resp.status_code == 200
    body = resp.json()
    assert body["repo"] == "svc"
    assert body["kind"] == "tags"
    assert body["refs"][0]["ref"] == "v1.0.0"

    bad = client.get("/api/repos/svc/rollback/refs?kind=invalid")
    assert bad.status_code == 400

    missing = client.get("/api/repos/nope/rollback/refs")
    assert missing.status_code == 404


def test_rollback_status_endpoint(isolated_config, tmp_path, monkeypatch):
    client = _setup_app(isolated_config, tmp_path)
    monkeypatch.setattr(
        gitsmith, "rollback_status",
        lambda repo, **kw: [{"pipeline_id": 10, "status": "success", "branch": kw["branch"], "rollback_version": "v1.0.0", "web_url": "https://ex/10"}],
    )
    resp = client.get("/api/repos/svc/rollback/status?limit=5")
    assert resp.status_code == 200
    body = resp.json()
    assert body["repo"] == "svc"
    assert body["release_branch"] == "master"
    assert body["statuses"][0]["pipeline_id"] == 10
