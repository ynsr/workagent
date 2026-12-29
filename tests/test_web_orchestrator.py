"""Tests for POST /api/orchestrator/start (#426)."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from workagent import notify_service, store
from workagent.orchestrator_uri import resolve_orchestrator_uri_from_run
from workagent.webapp import create_app


def _make_app(tmp_path: Path):
    static = tmp_path / "dist"
    static.mkdir(parents=True, exist_ok=True)
    (static / "index.html").write_text("<html></html>", encoding="utf-8")
    return create_app(
        static,
        "127.0.0.1",
        0,
        [],
        enable_watcher=False,
        enable_cache_scheduler=False,
    )


def test_start_orchestrator_defaults_to_gmd_and_persists_activity(
    tmp_path: Path, monkeypatch
) -> None:
    captured: dict = {}

    def _fake_mint(
        harness_name: str,
        *,
        scope: str,
        bootstrap_prompt: str = "",
        repo_entries=None,
        workspace: str = "",
        goal: str = "",
        model: str = "",
        effort: str = "",
        runner=None,
    ) -> str:
        captured.update(
            harness_name=harness_name,
            scope=scope,
            bootstrap_prompt=bootstrap_prompt,
            repo_entries=repo_entries,
            workspace=workspace,
            goal=goal,
            model=model,
            effort=effort,
        )
        return "gmd://chat/https://gemini.google.com/app/test-chat-123"

    monkeypatch.setattr(notify_service, "mint_orchestrator_uri", _fake_mint)

    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://localhost") as client:
        resp = client.post("/api/orchestrator/start", json={})
        assert resp.status_code == 200, resp.text
        data = resp.json()

        assert data["uri"] == "gmd://chat/https://gemini.google.com/app/test-chat-123"
        assert data["orchestrator"]["mode"] == "web"
        assert data["orchestrator"]["harness"] == "gmd"
        assert data["orchestrator"]["url"] == "https://gemini.google.com/app/test-chat-123"
        assert "pty_id" not in data
        assert data["run_id"].startswith("db-")

        assert captured["harness_name"] == "gmd"
        assert "@Gembridge" in captured["bootstrap_prompt"]
        assert "workagent-orchestrate" in captured["bootstrap_prompt"]
        assert "Standby only" in captured["bootstrap_prompt"]

        db_id = int(data["run_id"].removeprefix("db-"))
        assert resolve_orchestrator_uri_from_run(db_id) == data["uri"]

        act = client.get("/api/activity?scope=global")
        assert act.status_code == 200
        items = act.json()["items"]
        assert any(
            it.get("kind") == "run" and it.get("id") == data["run_id"]
            for it in items
        )


def test_start_orchestrator_with_goal_repos_and_agy_spawns_pty(
    tmp_path: Path, monkeypatch
) -> None:
    repo_dir = tmp_path / "repo-alpha"
    repo_dir.mkdir()
    cfg = store.load_config()
    cfg["auto_orchestrator_harness"] = "agy"
    cfg["repos"] = {"alpha": {"path": str(repo_dir)}}
    store.save_config(cfg)

    captured: dict = {}

    def _fake_mint(
        harness_name: str,
        *,
        scope: str,
        bootstrap_prompt: str = "",
        repo_entries=None,
        workspace: str = "",
        goal: str = "",
        model: str = "",
        effort: str = "",
        runner=None,
    ) -> str:
        captured.update(
            harness_name=harness_name,
            bootstrap_prompt=bootstrap_prompt,
            repo_entries=repo_entries,
            workspace=workspace,
            goal=goal,
            model=model,
            effort=effort,
        )
        return "agy://conversation/conv-426-abc"

    monkeypatch.setattr(notify_service, "mint_orchestrator_uri", _fake_mint)

    spawned: dict = {}
    app = _make_app(tmp_path)

    def _fake_create_session(**kwargs):
        spawned.update(kwargs)
        return SimpleNamespace(pty_id="pty-agy-1")

    monkeypatch.setattr(app.state.pty_manager, "create_session", _fake_create_session)

    with TestClient(app, base_url="http://localhost") as client:
        resp = client.post(
            "/api/orchestrator/start",
            json={
                "goal": "Coordinate #426 across alpha",
                "repos": ["alpha"],
                "model": "claude-sonnet-4-6",
                "effort": "high",
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()

        assert data["uri"] == "agy://conversation/conv-426-abc"
        assert data["orchestrator"]["mode"] == "pty"
        assert data["orchestrator"]["harness"] == "agy"
        assert data["pty_id"] == "pty-agy-1"
        assert data["run_id"].startswith("db-")

        assert captured["harness_name"] == "agy"
        assert captured["model"] == "claude-sonnet-4-6"
        assert captured["effort"] == "high"
        assert "Goal:\nCoordinate #426 across alpha" in captured["bootstrap_prompt"]
        assert f"- alpha: {repo_dir}" in captured["bootstrap_prompt"]

        assert spawned["harness"] == "agy"
        assert spawned["orchestrator_uri"] == "agy://conversation/conv-426-abc"
        assert spawned["cwd"] == str(repo_dir)
        assert "--conversation conv-426-abc" in spawned["command"]

        db_id = int(data["run_id"].removeprefix("db-"))
        assert resolve_orchestrator_uri_from_run(db_id) == "agy://conversation/conv-426-abc"


def test_start_orchestrator_omp_spawns_pty(tmp_path: Path, monkeypatch) -> None:
    app = _make_app(tmp_path)
    spawned: dict = {}

    def _fake_create_session(**kwargs):
        spawned.update(kwargs)
        return SimpleNamespace(pty_id="pty-omp-1")

    monkeypatch.setattr(app.state.pty_manager, "create_session", _fake_create_session)

    with TestClient(app, base_url="http://localhost") as client:
        resp = client.post(
            "/api/orchestrator/start",
            json={
                "harness": "omp",
                "goal": "Triage open PRs",
                "model": "claude-sonnet-4-6",
                "effort": "high",
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()

        assert data["uri"].startswith("omp://file/")
        assert data["orchestrator"]["mode"] == "pty"
        assert data["orchestrator"]["harness"] == "omp"
        assert data["pty_id"] == "pty-omp-1"
        assert spawned["harness"] == "omp"
        assert "--resume" in spawned["command"]
        assert "--model=claude-sonnet-4-6" in spawned["command"]
        assert "--thinking=high" in spawned["command"]
        assert "Triage open PRs" in spawned["command"]
        assert "workagent-orchestrate" in spawned["command"]

        db_id = int(data["run_id"].removeprefix("db-"))
        assert resolve_orchestrator_uri_from_run(db_id) == data["uri"]


def test_start_orchestrator_validation_and_mint_failure(
    tmp_path: Path, monkeypatch
) -> None:
    app = _make_app(tmp_path)
    with TestClient(app, base_url="http://localhost") as client:
        r_bad_harness = client.post("/api/orchestrator/start", json={"harness": "invalid"})
        assert r_bad_harness.status_code == 400

        r_bad_repo = client.post("/api/orchestrator/start", json={"repos": ["nonexistent-repo"]})
        assert r_bad_repo.status_code == 400

        # Arbitrary local filesystem paths must not bypass registered repos.
        r_unregistered_dir = client.post("/api/orchestrator/start", json={"repos": [str(tmp_path)]})
        assert r_unregistered_dir.status_code == 400

        r_bad_repos_type = client.post("/api/orchestrator/start", json={"repos": "alpha"})
        assert r_bad_repos_type.status_code == 400

        monkeypatch.setattr(notify_service, "mint_orchestrator_uri", lambda *a, **kw: "")
        r_fail = client.post("/api/orchestrator/start", json={"harness": "gmd"})
        assert r_fail.status_code == 500
        assert r_fail.json()["error"]["code"] == "orchestrator_start_failed"

        seen_kwargs: list[dict] = []

        def _fake_mint_raises(*args, **kwargs):
            seen_kwargs.append(kwargs)
            raise notify_service.OrchestratorMintError("timed out after 60s waiting for gmd session URI")

        monkeypatch.setattr(notify_service, "mint_orchestrator_uri", _fake_mint_raises)
        r_mint_err = client.post("/api/orchestrator/start", json={"harness": "gmd"})
        assert r_mint_err.status_code == 500
        assert r_mint_err.json()["error"]["code"] == "orchestrator_start_failed"
        assert "timed out after 60s" in r_mint_err.json()["error"]["message"]
        assert seen_kwargs and seen_kwargs[0].get("raise_on_error") is True


def test_start_orchestrator_marks_run_failed_on_pty_spawn_error(
    tmp_path: Path, monkeypatch
) -> None:
    from workagent import store_sqlite as sq

    app = _make_app(tmp_path)

    def _boom(**kwargs):
        raise OSError("pty unavailable")

    monkeypatch.setattr(app.state.pty_manager, "create_session", _boom)

    with TestClient(app, base_url="http://localhost") as client:
        resp = client.post("/api/orchestrator/start", json={"harness": "omp"})
        assert resp.status_code == 500
        assert resp.json()["error"]["code"] == "spawn_failed"

    runs = sq.list_runs(sq.db_path(), limit=5)
    assert runs
    assert runs[0]["command"] == "orchestrate"
    assert runs[0]["state"] == "failed"
    assert runs[0]["exit_code"] == 1


def test_orchestrator_endpoints_content_type_guard(tmp_path: Path, monkeypatch) -> None:
    app = _make_app(tmp_path)
    monkeypatch.setattr(
        notify_service,
        "mint_orchestrator_uri",
        lambda *a, **kw: "gmd://chat/https://gemini.google.com/app/ct-test",
    )
    with TestClient(app, base_url="http://localhost") as client:
        r_bad_start = client.post(
            "/api/orchestrator/start",
            content='{"harness":"gmd"}',
            headers={"Content-Type": "text/plain;charset=UTF-8"},
        )
        assert r_bad_start.status_code == 403
        assert r_bad_start.json()["error"]["code"] == "bad_content_type"

        r_bad_attach = client.post(
            "/api/orchestrator/attach",
            content='{"owner_type":"run","owner_id":"db-1"}',
            headers={"Content-Type": "text/plain;charset=UTF-8"},
        )
        assert r_bad_attach.status_code == 403
        assert r_bad_attach.json()["error"]["code"] == "bad_content_type"

        r_ok_start = client.post(
            "/api/orchestrator/start",
            json={"harness": "gmd"},
        )
        assert r_ok_start.status_code == 200
