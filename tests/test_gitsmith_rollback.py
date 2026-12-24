from __future__ import annotations

import json
from pathlib import Path
import pytest

from workagent import gitsmith, release_lock
from workagent.errors import HarnessError


def test_rollback_refs_builds_args_and_parses_list(monkeypatch, tmp_path):
    seen: list[tuple[tuple, dict]] = []
    payload = [{"kind": "tags", "ref": "v1.2.3", "sha": "abc123", "date": "2026-12-01", "subject": "rel"}]

    monkeypatch.setattr(gitsmith, "require_gitsmith", lambda: "gitsmith")

    def fake_run_cmd(*args, **kwargs):
        seen.append((args, kwargs))
        return json.dumps(payload)

    monkeypatch.setattr(gitsmith, "run_cmd", fake_run_cmd)
    out = gitsmith.rollback_refs(tmp_path, kind="tags", limit=10, provider="gitlab")
    assert out == payload
    assert seen[0][0] == (
        "gitsmith", "rollback", "refs",
        "--repo", str(tmp_path),
        "--kind", "tags",
        "--limit", "10",
        "--provider", "gitlab",
        "--json",
    )
    assert seen[0][1]["cwd"] == tmp_path


def test_rollback_apply_builds_args_and_parses_dict(monkeypatch, tmp_path):
    seen: list[tuple[tuple, dict]] = []
    payload = {"status": "triggered", "dry_run": False, "pipeline_id": 42, "target_ref": "v1.0.0"}

    monkeypatch.setattr(gitsmith, "require_gitsmith", lambda: "gitsmith")

    def fake_run_cmd(*args, **kwargs):
        seen.append((args, kwargs))
        return json.dumps(payload)

    monkeypatch.setattr(gitsmith, "run_cmd", fake_run_cmd)
    out = gitsmith.rollback_apply(
        tmp_path, "v1.0.0", branch="master", var="CUSTOM_VER",
        remote="origin", provider="github", workflow="rollback.yml",
        raw=True, dry_run=True, yes=False,
    )
    assert out == payload
    assert seen[0][0] == (
        "gitsmith", "rollback", "apply", "v1.0.0",
        "--repo", str(tmp_path),
        "--branch", "master",
        "--var", "CUSTOM_VER",
        "--remote", "origin",
        "--provider", "github",
        "--workflow", "rollback.yml",
        "--raw",
        "--dry-run",
        "--json",
    )


def test_rollback_status_builds_args_and_parses_list(monkeypatch, tmp_path):
    seen: list[tuple[tuple, dict]] = []
    payload = [{"pipeline_id": 42, "status": "success", "branch": "master", "rollback_version": "v1.0.0"}]

    monkeypatch.setattr(gitsmith, "require_gitsmith", lambda: "gitsmith")

    def fake_run_cmd(*args, **kwargs):
        seen.append((args, kwargs))
        return json.dumps(payload)

    monkeypatch.setattr(gitsmith, "run_cmd", fake_run_cmd)
    out = gitsmith.rollback_status(tmp_path, branch="master", var="ROLLBACK_VERSION", limit=5)
    assert out == payload
    assert "--branch" in seen[0][0] and "master" in seen[0][0]
    assert "--var" in seen[0][0] and "ROLLBACK_VERSION" in seen[0][0]


@pytest.mark.parametrize("raw_out", ["not-json", json.dumps({"unexpected": True})])
def test_rollback_refs_rejects_bad_json_or_shape(monkeypatch, tmp_path, raw_out):
    monkeypatch.setattr(gitsmith, "require_gitsmith", lambda: "gitsmith")
    monkeypatch.setattr(gitsmith, "run_cmd", lambda *a, **kw: raw_out)
    with pytest.raises(HarnessError, match="gitsmith"):
        gitsmith.rollback_refs(tmp_path)


@pytest.mark.parametrize("raw_out", ["not-json", json.dumps([{"bad": True}])])
def test_rollback_apply_rejects_bad_json_or_shape(monkeypatch, tmp_path, raw_out):
    monkeypatch.setattr(gitsmith, "require_gitsmith", lambda: "gitsmith")
    monkeypatch.setattr(gitsmith, "run_cmd", lambda *a, **kw: raw_out)
    with pytest.raises(HarnessError, match="gitsmith"):
        gitsmith.rollback_apply(tmp_path, "v1.0.0", branch="master", dry_run=True)


def test_rollback_status_rejects_dict_shape(monkeypatch, tmp_path):
    monkeypatch.setattr(gitsmith, "require_gitsmith", lambda: "gitsmith")
    monkeypatch.setattr(gitsmith, "run_cmd", lambda *a, **kw: json.dumps({"status": "ok"}))
    with pytest.raises(HarnessError, match="gitsmith"):
        gitsmith.rollback_status(tmp_path, branch="master")


def test_release_lock_contention_message_mentions_rollback(tmp_path):
    lp = release_lock.lock_path(str(tmp_path), "my-svc")
    with release_lock.held_lock(lp):
        with pytest.raises(HarnessError, match="release/rollback already running for my-svc"):
            with release_lock.held_lock(lp):
                pass
