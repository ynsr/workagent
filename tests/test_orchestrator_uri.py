# tests/test_orchestrator_uri.py
from __future__ import annotations

import pytest

from workagent import store_sqlite as sq
from workagent.orchestrator_uri import (
    OrchestratorUriError,
    build_orchestrator_resume_argv,
    build_orchestrator_resume_command,
    describe_orchestrator_uri,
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
        "omp://file//tmp/bad\x00path.jsonl",
        "omp://file//tmp/bad\npath.jsonl",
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


def test_describe_and_build_orchestrator_resume_command():
    gmd = describe_orchestrator_uri("gmd://chat/https://gemini.google.com/app/abc123")
    assert gmd == {
        "uri": "gmd://chat/https://gemini.google.com/app/abc123",
        "harness": "gmd",
        "kind": "chat",
        "mode": "web",
        "url": "https://gemini.google.com/app/abc123",
        "resume_command": "",
    }

    agy = describe_orchestrator_uri("agy://conversation/conv-42")
    assert agy is not None
    assert agy["mode"] == "pty"
    assert agy["harness"] == "agy"
    assert "--conversation conv-42" in agy["resume_command"]
    assert build_orchestrator_resume_argv(parse_orchestrator_uri("agy://conversation/conv-42"))[-2:] == [
        "--conversation",
        "conv-42",
    ]

    omp_s = describe_orchestrator_uri("omp://session/sess-7")
    assert omp_s == {
        "uri": "omp://session/sess-7",
        "harness": "omp",
        "kind": "session",
        "mode": "pty",
        "url": "",
        "resume_command": "omp --approval-mode=yolo --resume sess-7",
    }

    omp_f = describe_orchestrator_uri("omp://file//tmp/my dir/orch.jsonl")
    assert omp_f is not None
    assert omp_f["mode"] == "pty"
    assert omp_f["resume_command"] == "omp --approval-mode=yolo --resume '/tmp/my dir/orch.jsonl'"

    # Non-https gmd URLs and invalid URIs return None
    assert describe_orchestrator_uri("") is None
    assert describe_orchestrator_uri("gmd://chat/http://gemini.google.com/app/1") is None
    assert describe_orchestrator_uri("gmd://chat/javascript:alert(1)") is None
    assert describe_orchestrator_uri("http://example.com") is None
    assert describe_orchestrator_uri("unknown://foo/bar") is None

    with pytest.raises(OrchestratorUriError):
        build_orchestrator_resume_command(
            parse_orchestrator_uri("gmd://chat/https://gemini.google.com/app/abc123")
        )


def test_flow_and_pipeline_enrichment_expose_orchestrator_metadata():
    from workagent import pipeline_read, store_flows

    db = sq.db_path()
    sq.init_db(db)
    flows = store_flows.enrich_flows_with_runs(
        db,
        [
            {
                "id": 1,
                "template_label": "ship",
                "worktree_ref": "wt1",
                "repo_snapshot": {
                    "repo": "ynsr/workagent",
                    "notify_orchestrator_uri": "gmd://chat/https://gemini.google.com/app/f1",
                },
                "status": "running",
                "current_step": 0,
                "step_results": [],
            },
            {
                "id": 2,
                "template_label": "ship",
                "worktree_ref": "wt2",
                "repo_snapshot": {"repo": "ynsr/workagent"},
                "status": "done",
                "current_step": 0,
                "step_results": [],
            },
        ],
    )
    assert flows[0]["notify_orchestrator_uri"] == "gmd://chat/https://gemini.google.com/app/f1"
    assert flows[0]["orchestrator"]["mode"] == "web"
    assert flows[0]["orchestrator"]["url"] == "https://gemini.google.com/app/f1"
    assert flows[1]["notify_orchestrator_uri"] == ""
    assert flows[1]["orchestrator"] is None

    p_detail = pipeline_read.enrich_pipeline_detail(
        {
            "id": "pipe_1",
            "name": "Wave",
            "notify_orchestrator_uri": "omp://session/orch-9",
            "items": [],
        },
        db=db,
    )
    assert p_detail["notify_orchestrator_uri"] == "omp://session/orch-9"
    assert p_detail["orchestrator"]["mode"] == "pty"
    assert p_detail["orchestrator"]["harness"] == "omp"
    assert p_detail["orchestrator"]["resume_command"] == "omp --approval-mode=yolo --resume orch-9"
