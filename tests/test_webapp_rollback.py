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

    bad_limit = client.get("/api/repos/svc/rollback/status?limit=51")
    assert bad_limit.status_code == 400


def test_rollback_refs_and_status_validation_and_gitsmith_502(isolated_config, tmp_path, monkeypatch):
    from workagent.errors import HarnessError

    client = _setup_app(isolated_config, tmp_path)
    repo_dir = tmp_path / "no_rb"
    repo_dir.mkdir(exist_ok=True)
    r = runner.invoke(
        cli.app,
        ["repo", "add", "--name", "no_rb", "--path", str(repo_dir),
         "--tracker", "github:acme/no_rb", "--no-fetch", "--release-branch", ""],
    )
    assert r.exit_code == 0, r.output

    assert client.get("/api/repos/svc/rollback/refs?limit=101").status_code == 400
    assert client.get("/api/repos/svc/rollback/refs?limit=0").status_code == 400
    assert client.get("/api/repos/no_rb/rollback/status").status_code == 400

    monkeypatch.setattr(gitsmith, "rollback_refs", lambda *a, **kw: (_ for _ in ()).throw(HarnessError("boom refs", 1)))
    r502_refs = client.get("/api/repos/svc/rollback/refs")
    assert r502_refs.status_code == 502
    assert r502_refs.json()["error"]["code"] == "gitsmith_error"

    monkeypatch.setattr(gitsmith, "rollback_status", lambda *a, **kw: (_ for _ in ()).throw(HarnessError("boom status", 1)))
    r502_status = client.get("/api/repos/svc/rollback/status")
    assert r502_status.status_code == 502
    assert r502_status.json()["error"]["code"] == "gitsmith_error"


def test_post_runs_rollback_apply_confirm_appends_yes(isolated_config, tmp_path, monkeypatch):
    from workagent import web_runs_routes

    seen: dict = {}

    def fake_spawn(run, registry):
        seen["argv"] = list(run.argv)

    monkeypatch.setattr(web_runs_routes, "_spawn", fake_spawn)
    client = _setup_app(isolated_config, tmp_path)
    resp = client.post(
        "/api/runs",
        json={"command": "rollback", "args": ["apply", "svc", "v1.0.0"], "confirm": True},
    )
    assert resp.status_code in (200, 201, 202), resp.text
    assert "--yes" in seen["argv"]

    seen.clear()
    resp2 = client.post(
        "/api/runs",
        json={"command": "rollback", "args": ["apply", "other-svc", "v1.0.0", "-y"], "confirm": True},
    )
    assert resp2.status_code in (200, 201, 202), resp2.text
    assert "--yes" not in seen["argv"]
