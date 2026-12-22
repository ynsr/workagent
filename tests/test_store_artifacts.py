"""Tests for src/workagent/store_artifacts.py."""

from __future__ import annotations

import concurrent.futures
import re
from pathlib import Path

import pytest

from workagent import store_artifacts as sa
from workagent import store_sqlite as sq


def test_add_read_update_delete_roundtrip(tmp_path):
    art = sa.add_artifact(
        "prodtest-plan.md",
        b"# Plan v1\n",
        worktree_ref="github:ynsr/workagent#300",
        prodtest_ref="github:ynsr/workagent#300",
        note="initial",
    )
    assert re.fullmatch(r"art_[0-9a-f]{8}", art["id"])
    assert art["kind"] == "prodtest"
    assert art["mime_type"] == "text/markdown"
    assert art["current_version"] == 1
    assert art["size_bytes"] == len(b"# Plan v1\n")

    snap_v1 = sa.artifacts_root() / art["id"] / ".versions" / "v1"
    assert snap_v1.read_bytes() == b"# Plan v1\n"

    updated, ver2 = sa.update_artifact(
        art["id"],
        b"# Plan v2\n",
        note="revised",
    )
    assert updated["current_version"] == 2
    assert ver2["version"] == 2
    assert snap_v1.read_bytes() == b"# Plan v1\n"  # append-only

    _, v_latest, raw_latest = sa.read_artifact_content(art["id"])
    assert v_latest["version"] == 2
    assert raw_latest == b"# Plan v2\n"

    _, v1, raw_v1 = sa.read_artifact_content(art["id"], version=1)
    assert v1["version"] == 1
    assert raw_v1 == b"# Plan v1\n"

    versions = sa.list_artifact_versions(art["id"])
    assert [v["version"] for v in versions] == [2, 1]

    assert sa.delete_artifact(art["id"]) is True
    assert sa.get_artifact(art["id"]) is None
    assert not (sa.artifacts_root() / art["id"]).exists()
    assert sa.delete_artifact(art["id"]) is False


def test_concurrent_updates_preserve_all_versions(tmp_path):
    art = sa.add_artifact("log.txt", b"v1")
    art_id = art["id"]

    def _do_update(idx: int) -> int:
        _, ver = sa.update_artifact(art_id, f"payload-{idx}".encode(), note=str(idx))
        return ver["version"]

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        results = sorted(pool.map(_do_update, range(8)))

    assert results == list(range(2, 10))
    versions = sa.list_artifact_versions(art_id)
    assert len(versions) == 9
    for v in versions:
        snap = sa.artifacts_root() / art_id / v["rel_path"]
        assert snap.is_file()


def test_size_cap_enforced(tmp_path):
    oversized = b"x" * (sa.MAX_ARTIFACT_BYTES + 1)
    with pytest.raises(sa.ArtifactTooLargeError):
        sa.add_artifact("big.bin", oversized)

    art = sa.add_artifact("ok.bin", b"small")
    with pytest.raises(sa.ArtifactTooLargeError):
        sa.update_artifact(art["id"], oversized)
    assert sa.get_artifact(art["id"])["current_version"] == 1


@pytest.mark.parametrize(
    "bad_name",
    ["", ".", "..", "a/b.md", r"a\b.md", "bad\x00.md", "bad\n.md", "a" * 256],
)
def test_validate_filename_rejects_invalid(bad_name):
    with pytest.raises(sa.ArtifactValidationError):
        sa.validate_filename(bad_name)


def test_validate_filename_allows_double_dots_inside_name():
    assert sa.validate_filename("v1..v2.md") == "v1..v2.md"


def test_kind_defaults_and_validation():
    assert sa.normalize_kind(None, "") == "doc"
    assert sa.normalize_kind("", "jira:IPG-1") == "prodtest"
    assert sa.normalize_kind("SPEC", "") == "spec"
    with pytest.raises(sa.ArtifactValidationError):
        sa.normalize_kind("unknown", "")


def test_mime_detection_and_validation():
    assert sa.detect_mime_type("notes.md", b"# hi") == "text/markdown"
    assert sa.detect_mime_type("cfg.yaml", b"a: 1") == "application/yaml"
    assert sa.detect_mime_type("data.json", b"{}") == "application/json"
    assert sa.detect_mime_type("pyproject.toml", b"[a]") == "application/toml"
    assert sa.detect_mime_type("README", b"hello") == "text/plain"
    assert sa.detect_mime_type("blob", b"\xff\xfe\x00") == "application/octet-stream"

    assert sa.validate_mime_type("text/markdown") == "text/markdown"
    for bad in ("text/plain; charset=utf-8", "text/plain\r\nX-Bad: 1", "notamime", ""):
        with pytest.raises(sa.ArtifactValidationError):
            sa.validate_mime_type(bad)


def test_list_and_resolve_filters_and_ambiguity():
    a1 = sa.add_artifact("plan.md", b"1", worktree_ref="wt:a", kind="plan")
    a2 = sa.add_artifact("plan.md", b"2", worktree_ref="wt:b", kind="plan")
    sa.add_artifact("notes.txt", b"3", worktree_ref="wt:a", kind="doc")

    assert [a["id"] for a in sa.list_artifacts(worktree_ref="wt:a", name_pattern="PLAN")] == [a1["id"]]
    assert [a["id"] for a in sa.list_artifacts(name_pattern="*.txt")] == [
        sa.list_artifacts(kind="doc")[0]["id"]
    ]
    assert sa.resolve_artifact(a1["id"])["id"] == a1["id"]
    assert sa.resolve_artifact("plan.md", worktree_ref="wt:b")["id"] == a2["id"]
    with pytest.raises(sa.ArtifactAmbiguousError) as exc:
        sa.resolve_artifact("plan.md")
    assert a1["id"] in str(exc.value) and a2["id"] in str(exc.value)


def test_detect_worktree_ref_path_boundary_and_soft_deleted(tmp_path):
    db = sq.db_path()
    sq.init_db(db)
    wt_a = tmp_path / "wt" / "foo"
    wt_b = tmp_path / "wt" / "foo-bar"
    wt_nested = tmp_path / "wt" / "foo" / "sub"
    wt_del = tmp_path / "wt" / "deleted"
    for p in (wt_a, wt_b, wt_nested, wt_del):
        p.mkdir(parents=True)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, added_at, deleted_at) "
            "VALUES (?, ?, ?, '2026-01-01T00:00:00Z', '')",
            ("wt:foo", str(wt_a), "feat/foo"),
        )
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, added_at, deleted_at) "
            "VALUES (?, ?, ?, '2026-01-01T00:00:00Z', '')",
            ("wt:foo-bar", str(wt_b), "feat/foo-bar"),
        )
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, added_at, deleted_at) "
            "VALUES (?, ?, ?, '2026-01-01T00:00:00Z', '2026-01-02T00:00:00Z')",
            ("wt:deleted", str(wt_del), "feat/del"),
        )
    assert sa.detect_worktree_ref(wt_a) == "wt:foo"
    assert sa.detect_worktree_ref(wt_nested) == "wt:foo"
    assert sa.detect_worktree_ref(wt_b) == "wt:foo-bar"
    assert sa.detect_worktree_ref(wt_del) == ""


def test_update_db_failure_cleans_only_temp_file(tmp_path, monkeypatch):
    art = sa.add_artifact("spec.md", b"original")
    vdir = sa.artifacts_root() / art["id"] / ".versions"
    assert (vdir / "v1").read_bytes() == b"original"

    real_conn = sa._conn

    class _BoomConn:
        def __init__(self, inner):
            self._inner = inner

        def execute(self, sql, *args):
            if sql.startswith("UPDATE artifacts"):
                raise RuntimeError("simulated db failure")
            return self._inner.execute(sql, *args)

        def __getattr__(self, name):
            return getattr(self._inner, name)

    monkeypatch.setattr(sa, "_conn", lambda db=None: _BoomConn(real_conn(db)))
    with pytest.raises(RuntimeError, match="simulated db failure"):
        sa.update_artifact(art["id"], b"broken")
    monkeypatch.setattr(sa, "_conn", real_conn)

    assert (vdir / "v1").read_bytes() == b"original"
    assert not list(vdir.glob(".tmp-*"))
    assert sa.get_artifact(art["id"])["current_version"] == 1


def test_update_missing_id_creates_no_orphan_dir(tmp_path):
    missing_id = "art_00000000"
    with pytest.raises(sa.ArtifactNotFoundError):
        sa.update_artifact(missing_id, b"nope")
    assert not (sa.artifacts_root() / missing_id).exists()
