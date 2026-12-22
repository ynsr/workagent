"""Tests for /api/artifacts* REST routes."""

from __future__ import annotations

import base64
import math

import pytest
from fastapi.testclient import TestClient

from workagent import store, webapp


@pytest.fixture()
def client():
    dist = store.config_dir() / "dist"
    app = webapp.create_app(dist, "127.0.0.1", 3344, ["testserver"])
    with TestClient(app) as c:
        yield c


def test_artifacts_crud_and_headers(client):
    res = client.post(
        "/api/artifacts",
        json={
            "filename": "spec.md",
            "content": "# Hello\n\n| a | b |\n|---|---|\n| 1 | 2 |\n",
            "kind": "spec",
            "worktree_ref": "github:ynsr/workagent#300",
            "prodtest_ref": "github:ynsr/workagent#300",
            "note": "initial",
        },
    )
    assert res.status_code == 201, res.text
    art = res.json()["artifact"]
    art_id = art["id"]
    assert art_id.startswith("art_")

    # list filtered
    r_list = client.get("/api/artifacts", params={"worktree_ref": "github:ynsr/workagent#300"})
    assert r_list.status_code == 200
    assert [a["id"] for a in r_list.json()["artifacts"]] == [art_id]

    # get detail
    r_get = client.get(f"/api/artifacts/{art_id}")
    assert r_get.status_code == 200
    assert len(r_get.json()["versions"]) == 1

    # content inline + security headers
    r_cnt = client.get(f"/api/artifacts/{art_id}/content")
    assert r_cnt.status_code == 200
    assert r_cnt.headers["content-type"].startswith("text/markdown")
    assert r_cnt.headers["x-content-type-options"] == "nosniff"
    assert r_cnt.headers["content-security-policy"] == "default-src 'none'; sandbox"
    assert r_cnt.headers["content-disposition"].startswith("inline;")

    # download=1 forces attachment
    r_dl = client.get(f"/api/artifacts/{art_id}/content", params={"download": "1"})
    assert r_dl.status_code == 200
    assert r_dl.headers["content-disposition"].startswith("attachment;")

    # update appends v2
    r_upd = client.put(
        f"/api/artifacts/{art_id}",
        json={"content": "# Updated v2\n", "note": "v2"},
    )
    assert r_upd.status_code == 200
    assert r_upd.json()["artifact"]["current_version"] == 2
    assert r_upd.json()["version"]["version"] == 2

    # version=1 returns old snapshot
    r_v1 = client.get(f"/api/artifacts/{art_id}/content", params={"version": "1"})
    assert r_v1.status_code == 200
    assert "# Hello" in r_v1.text

    # invalid / missing version
    assert client.get(f"/api/artifacts/{art_id}/content", params={"version": "abc"}).status_code == 400
    assert client.get(f"/api/artifacts/{art_id}/content", params={"version": "0"}).status_code == 400
    assert client.get(f"/api/artifacts/{art_id}/content", params={"version": "99"}).status_code == 404

    # delete
    r_del = client.delete(f"/api/artifacts/{art_id}")
    assert r_del.status_code == 200
    assert r_del.json()["deleted"] == art_id
    assert client.get(f"/api/artifacts/{art_id}").status_code == 404


def test_artifacts_binary_base64_and_validation(client):
    raw = b"\x89PNG\r\n\x1a\n\x00\x01\x02"
    b64 = base64.b64encode(raw).decode("ascii")
    res = client.post(
        "/api/artifacts",
        json={"filename": "shot.png", "content_base64": b64},
    )
    assert res.status_code == 201, res.text
    art_id = res.json()["artifact"]["id"]
    r_cnt = client.get(f"/api/artifacts/{art_id}/content")
    assert r_cnt.status_code == 200
    assert r_cnt.content == raw

    # exclusivity: neither or both -> 400
    assert client.post("/api/artifacts", json={"filename": "x.txt"}).status_code == 400
    assert (
        client.post(
            "/api/artifacts",
            json={"filename": "x.txt", "content": "a", "content_base64": b64},
        ).status_code
        == 400
    )

    # invalid base64 -> 400
    assert (
        client.post(
            "/api/artifacts",
            json={"filename": "x.bin", "content_base64": "!!!not-base64!!!"},
        ).status_code
        == 400
    )

    # oversized base64 rejected pre-decode with 413
    too_big_b64 = "A" * (math.ceil(store.MAX_ARTIFACT_BYTES / 3) * 4 + 4)
    r_big = client.post(
        "/api/artifacts",
        json={"filename": "big.bin", "content_base64": too_big_b64},
    )
    assert r_big.status_code == 413
    assert r_big.json()["error"]["code"] == "too_large"


def test_html_forced_attachment_and_rfc5987_filename(client):
    res = client.post(
        "/api/artifacts",
        json={"filename": "café-report.html", "content": "<h1>hi</h1>"},
    )
    assert res.status_code == 201
    art_id = res.json()["artifact"]["id"]
    r_cnt = client.get(f"/api/artifacts/{art_id}/content")
    assert r_cnt.status_code == 200
    cd = r_cnt.headers["content-disposition"]
    assert cd.startswith("attachment;")
    assert "filename*=UTF-8''" in cd
    assert r_cnt.headers["content-security-policy"] == "default-src 'none'; sandbox"
    assert r_cnt.headers["x-content-type-options"] == "nosniff"


def test_mime_override_validation(client):
    res = client.post(
        "/api/artifacts",
        json={
            "filename": "notes.txt",
            "content": "hi",
            "mime_type": "text/plain\r\nX-Inject: 1",
        },
    )
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "bad_arg"


def test_metadata_type_validation_and_put_empty_kind(client):
    # POST rejects non-string metadata fields
    for field, bad_val in (
        ("kind", 123),
        ("worktree_ref", ["wt"]),
        ("prodtest_ref", {"a": 1}),
        ("note", 42),
    ):
        res = client.post(
            "/api/artifacts",
            json={"filename": "notes.txt", "content": "hi", field: bad_val},
        )
        assert res.status_code == 400, (field, res.text)
        assert res.json()["error"]["code"] == "bad_arg"

    created = client.post(
        "/api/artifacts",
        json={"filename": "spec.md", "content": "# v1\n", "kind": "spec"},
    )
    assert created.status_code == 201
    art_id = created.json()["artifact"]["id"]

    # PUT rejects non-string filename/kind/worktree_ref and empty kind
    for payload in (
        {"content": "# v2\n", "filename": 123},
        {"content": "# v2\n", "kind": 123},
        {"content": "# v2\n", "worktree_ref": 999},
        {"content": "# v2\n", "kind": ""},
        {"content": "# v2\n", "kind": "   "},
    ):
        res = client.put(f"/api/artifacts/{art_id}", json=payload)
        assert res.status_code == 400, (payload, res.text)
        assert res.json()["error"]["code"] == "bad_arg"
