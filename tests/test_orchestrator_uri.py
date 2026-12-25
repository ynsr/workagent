# tests/test_orchestrator_uri.py
from __future__ import annotations

import pytest

from workagent import store_sqlite as sq
from workagent.orchestrator_uri import (
    OrchestratorUriError,
    parse_orchestrator_uri,
    resolve_orchestrator_uri_from_run,
    resolve_worker_session_uri,
)


def test_parse_valid_uris_and_gmd_shorthand():
    omp_s = parse_orchestrator_uri("omp://session/abc-123")
    assert omp_s.scheme == "omp" and omp_s.kind == "session" and omp_s.target == "abc-123"
    assert omp_s.canonical == "omp://session/abc-123"

    agy = parse_orchestrator_uri("agy://conversation/conv_99")
    assert agy.scheme == "agy" and agy.kind == "conversation" and agy.target == "conv_99"

    gmd_short = parse_orchestrator_uri("https://gemini.google.com/app/deadbeef")
    assert gmd_short.scheme == "gmd" and gmd_short.kind == "chat"
    assert gmd_short.canonical == "gmd://chat/https://gemini.google.com/app/deadbeef"

    gmd_full = parse_orchestrator_uri("gmd://chat/https://gemini.google.com/app/deadbeef")
    assert gmd_full.target == "https://gemini.google.com/app/deadbeef"


def test_omp_file_normalization_and_traversal_rejected():
    parsed = parse_orchestrator_uri("omp://file:///tmp/sessions/a.jsonl")
    assert parsed.target == "/tmp/sessions/a.jsonl"
    assert parsed.canonical == "omp://file//tmp/sessions/a.jsonl"

    for bad in (
        "omp://file/relative/path.jsonl",
        "omp://file//tmp/../etc/passwd",
        "omp://session/has spaces",
        "agy://session/wrong-kind",
        "unknown://foo/bar",
        "https://example.com/not-gemini",
        "",
    ):
        with pytest.raises(OrchestratorUriError):
            parse_orchestrator_uri(bad)


def test_resolve_orchestrator_uri_from_run():
    db = sq.db_path()
    sq.init_db(db)
    r_agy = sq.insert_run(
        db, "orchestrate", [], None, harness_name="agy",
        metadata={"conversation_id": "conv-42"}, state="running",
    )
    assert resolve_orchestrator_uri_from_run(r_agy) == "agy://conversation/conv-42"

    r_gmd = sq.insert_run(
        db, "orchestrate", [], None, harness_name="gmd",
        metadata={"chat_url": "https://gemini.google.com/app/xyz"}, state="running",
    )
    assert resolve_orchestrator_uri_from_run(r_gmd) == "gmd://chat/https://gemini.google.com/app/xyz"

    r_omp = sq.insert_run(
        db, "orchestrate", [], None, harness_name="omp",
        file_path="/tmp/omp-run.jsonl", metadata={}, state="running",
    )
    assert resolve_orchestrator_uri_from_run(r_omp) == "omp://file//tmp/omp-run.jsonl"

    assert resolve_worker_session_uri({"run_id": r_agy}) == "agy://conversation/conv-42"
    assert resolve_orchestrator_uri_from_run(None) == ""
