# tests/test_notify_service.py
from __future__ import annotations

import json
import subprocess

from workagent import store
from workagent.notify_service import (
    build_engine_notification_payload,
    check_worker_rate_limit,
    compute_failure_fingerprint,
    deliver_notification,
    dispatch_notification_async,
)


def test_failure_fingerprint_normalizes_volatile_tokens():
    fp1 = compute_failure_fingerprint(
        "impl_366",
        "2026-12-25T07:00:00Z pid=1234 timeout 905s sha abc123456 line 12:3",
        timeout_kind="idle",
    )
    fp2 = compute_failure_fingerprint(
        "impl_366",
        "2026-12-26T08:11:22Z pid=9999 timeout 912s sha deadbeef99 line 45:8",
        timeout_kind="idle",
    )
    assert fp1 == fp2
    assert fp1.startswith("idle:impl_366:")
    assert len(fp1.split(":")[2]) == 12


def test_build_engine_payload_contains_markdown_and_json_block():
    text, data = build_engine_notification_payload(
        event="timeout",
        pipeline_id="pipe_1234",
        wave_index=1,
        wave_name="impl",
        item_id="impl_366",
        flow_id=42,
        run_id=118,
        worker_session_uri="agy://conversation/abc",
        timeout_kind="idle",
        error="watchdog timeout (idle)",
        failure_fingerprint="idle:impl_366:a1b2c3d4e5f6",
        attempt_count=1,
        max_recovery_attempts=3,
        consecutive_same_fingerprint=1,
        circuit_open=False,
    )
    assert "pipe_1234" in text and "```json" in text
    block = text.split("```json\n", 1)[1].split("\n```", 1)[0]
    parsed = json.loads(block)
    assert parsed["remaining_nudge_budget"] == 2
    assert parsed["source"] == "engine"
    assert parsed == data


def test_deliver_notification_retries_transient_then_succeeds():
    n = store.create_notification(source="engine", event="done", uri="omp://session/s1", harness="omp")
    calls = []

    def flaky_runner(argv, **k):
        calls.append(1)
        if len(calls) == 1:
            return subprocess.CompletedProcess(argv, returncode=1, stdout="", stderr="503 Service Unavailable")
        return subprocess.CompletedProcess(argv, returncode=0, stdout="ok", stderr="")

    out = deliver_notification(n["id"], "done", runner=flaky_runner, backoffs=(0.0, 0.0), sleep_fn=lambda _: None)
    assert out["status"] == "sent" and out["attempts"] == 2
    assert len(calls) == 2


def test_worker_rate_limit_enforces_max_and_cooldown(monkeypatch):
    monkeypatch.setenv("WORKAGENT_WORKER_NOTIFY_MAX", "2")
    monkeypatch.setenv("WORKAGENT_WORKER_NOTIFY_COOLDOWN_S", "0")
    ok, _ = check_worker_rate_limit("omp://session/s1", pipeline_id="pipe_rl")
    assert ok is True
    store.create_notification(
        source="worker", event="worker_escalation", uri="omp://session/s1", pipeline_id="pipe_rl", status="sent"
    )
    store.create_notification(
        source="worker", event="worker_escalation", uri="omp://session/s1", pipeline_id="pipe_rl", status="sent"
    )
    ok2, reason = check_worker_rate_limit("omp://session/s1", pipeline_id="pipe_rl")
    assert ok2 is False and "cap" in reason.lower()

    # Cooldown check on fresh scope
    monkeypatch.setenv("WORKAGENT_WORKER_NOTIFY_MAX", "10")
    monkeypatch.setenv("WORKAGENT_WORKER_NOTIFY_COOLDOWN_S", "60")
    store.create_notification(
        source="worker", event="worker_escalation", uri="omp://session/s2", pipeline_id="pipe_cd", status="sent"
    )
    ok3, reason3 = check_worker_rate_limit("omp://session/s2", pipeline_id="pipe_cd")
    assert ok3 is False and "cooldown" in reason3.lower()


def test_dispatch_notification_async_creates_row_and_delivers():
    done_ev = []

    def ok_runner(argv, **k):
        done_ev.append(1)
        return subprocess.CompletedProcess(argv, returncode=0, stdout="ok", stderr="")

    row = dispatch_notification_async(
        uri="omp://session/s9",
        event="done",
        message="all done",
        pipeline_id="pipe_async",
        runner=ok_runner,
    )
    assert row["id"] > 0 and row["uri"] == "omp://session/s9"
    # Wait briefly for background daemon thread
    import time
    for _ in range(50):
        cur = store.get_notification(row["id"])
        if cur and cur["status"] == "sent":
            break
        time.sleep(0.02)
    cur = store.get_notification(row["id"])
    assert cur is not None and cur["status"] == "sent" and done_ev == [1]


def test_mint_orchestrator_uri_omp_agy_gmd_and_unknown(isolated_config):
    from workagent.notify_service import mint_orchestrator_uri

    omp_uri = mint_orchestrator_uri("omp", scope="pipeline-pipe_1")
    assert omp_uri.startswith("omp://file/")
    assert "omp/orchestrator/pipeline-pipe_1.jsonl" in omp_uri

    agy_calls: list[list[str]] = []

    def _agy_ok(argv, **kwargs):
        agy_calls.append(list(argv))
        out = (
            json.dumps({"event": "init", "conversation_id": "real-conv-123"}) + "\n"
            + json.dumps({"event": "result", "result": {"status": "SUCCESS"}}) + "\n"
        )
        return subprocess.CompletedProcess(argv, returncode=0, stdout=out, stderr="")

    agy_uri = mint_orchestrator_uri("agy", scope="pipeline-pipe_2", runner=_agy_ok)
    assert agy_uri == "agy://conversation/real-conv-123"
    assert len(agy_calls) == 1
    assert "--dangerously-skip-permissions" in agy_calls[0]
    assert "--output-format" in agy_calls[0] and "stream-json" in agy_calls[0]
    assert any(a.startswith("-p=") for a in agy_calls[0])
    assert "--resume" not in agy_calls[0]
    assert "--conversation" not in agy_calls[0]

    def _agy_nested(argv, **kwargs):
        out = json.dumps({"event": "result", "result": {"conversation_id": "nested-conv-456"}}) + "\n"
        return subprocess.CompletedProcess(argv, returncode=0, stdout=out, stderr="")

    assert mint_orchestrator_uri("agy", scope="pipeline-pipe_2", runner=_agy_nested) == "agy://conversation/nested-conv-456"

    def _agy_nonzero(argv, **kwargs):
        out = json.dumps({"event": "init", "conversation_id": "should-ignore"}) + "\n"
        return subprocess.CompletedProcess(argv, returncode=1, stdout=out, stderr="boom")

    assert mint_orchestrator_uri("agy", scope="pipeline-pipe_2", runner=_agy_nonzero) == ""

    def _agy_empty(argv, **kwargs):
        return subprocess.CompletedProcess(argv, returncode=0, stdout="not json\n{}\n", stderr="")

    assert mint_orchestrator_uri("agy", scope="pipeline-pipe_2", runner=_agy_empty) == ""

    def _agy_timeout(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, timeout=60)

    assert mint_orchestrator_uri("agy", scope="pipeline-pipe_2", runner=_agy_timeout) == ""

    def _agy_oserror(argv, **kwargs):
        raise OSError("missing binary")

    assert mint_orchestrator_uri("agy", scope="pipeline-pipe_2", runner=_agy_oserror) == ""

    def _gmd_ok(argv, **kwargs):
        out = (
            json.dumps({"type": "start", "chat_url": "https://gemini.google.com/app/prelim1"}) + "\n"
            + json.dumps({"type": "session", "chat_url": "https://gemini.google.com/app/minted42"}) + "\n"
        )
        return subprocess.CompletedProcess(argv, returncode=0, stdout=out, stderr="")

    gmd_uri = mint_orchestrator_uri("gmd", scope="pipeline-pipe_3", runner=_gmd_ok)
    assert gmd_uri == "gmd://chat/https://gemini.google.com/app/minted42"

    def _gmd_fail(argv, **kwargs):
        return subprocess.CompletedProcess(argv, returncode=1, stdout="", stderr="boom")

    assert mint_orchestrator_uri("gmd", scope="pipeline-pipe_3", runner=_gmd_fail) == ""
    assert mint_orchestrator_uri("unknown", scope="pipeline-pipe_4") == ""


def test_mint_orchestrator_uri_agy_falls_back_to_agy_binary(isolated_config, monkeypatch):
    from workagent.notify_service import mint_orchestrator_uri

    monkeypatch.setattr(
        "workagent.notify_service.shutil.which",
        lambda name: "/usr/bin/agy" if name == "agy" else None,
    )
    seen: list[list[str]] = []

    def _runner(argv, **kwargs):
        seen.append(list(argv))
        out = json.dumps({"event": "init", "conversation_id": "fallback-conv-789"}) + "\n"
        return subprocess.CompletedProcess(argv, returncode=0, stdout=out, stderr="")

    assert mint_orchestrator_uri("agy", scope="pipeline-pipe_fb", runner=_runner) == "agy://conversation/fallback-conv-789"
    assert len(seen) == 1
    assert seen[0][0] == "/usr/bin/agy"


def test_resolve_or_auto_mint_orchestrator_uri_policy(isolated_config):
    from workagent import store_sqlite as sq
    from workagent.notify_service import resolve_or_auto_mint_orchestrator_uri

    persisted: list[str] = []
    mint_calls: list[tuple[str, str]] = []

    def _fake_mint(harness, *, scope):
        mint_calls.append((harness, scope))
        return f"omp://session/minted-{scope}"

    # Existing URI always wins
    uri = resolve_or_auto_mint_orchestrator_uri(
        existing_uri="omp://session/existing",
        event="failed",
        enabled_events={"failed", "done"},
        scope="pipe-1",
        auto_harness="omp",
        persist_fn=persisted.append,
        mint_fn=_fake_mint,
    )
    assert uri == "omp://session/existing"
    assert mint_calls == [] and persisted == []

    # Never mint on done / wave_done
    for ev in ("done", "wave_done"):
        assert (
            resolve_or_auto_mint_orchestrator_uri(
                event=ev,
                enabled_events={"done", "wave_done", "failed"},
                scope="pipe-1",
                auto_harness="omp",
                persist_fn=persisted.append,
                mint_fn=_fake_mint,
            )
            == ""
        )
    assert mint_calls == []

    # No-op when auto_harness is disabled
    assert (
        resolve_or_auto_mint_orchestrator_uri(
            event="failed",
            enabled_events={"failed"},
            scope="pipe-1",
            auto_harness="",
            persist_fn=persisted.append,
            mint_fn=_fake_mint,
        )
        == ""
    )
    assert mint_calls == []

    # Prefers parent_run_id URI before minting
    db = sq.db_path()
    sq.init_db(db)
    parent_rid = sq.insert_run(
        db, "orchestrate", [], None, harness_name="gmd",
        metadata={"chat_url": "https://gemini.google.com/app/parent123"}, state="running",
    )
    uri_from_parent = resolve_or_auto_mint_orchestrator_uri(
        parent_run_id=parent_rid,
        event="failed",
        enabled_events={"failed"},
        scope="pipe-1",
        auto_harness="omp",
        persist_fn=persisted.append,
        mint_fn=_fake_mint,
    )
    assert uri_from_parent == "gmd://chat/https://gemini.google.com/app/parent123"
    assert persisted == ["gmd://chat/https://gemini.google.com/app/parent123"]
    assert mint_calls == []

    # Mints lazily on failure/timeout/waiting_approval and persists
    persisted.clear()
    for ev in ("failed", "timeout", "waiting_approval"):
        minted = resolve_or_auto_mint_orchestrator_uri(
            event=ev,
            enabled_events={ev},
            scope="pipe-2",
            auto_harness="omp",
            persist_fn=persisted.append,
            mint_fn=_fake_mint,
        )
        assert minted == "omp://session/minted-pipe-2"
    assert len(mint_calls) == 3
    assert len(persisted) == 3


def test_build_orchestrator_bootstrap_prompt_gmd_and_others(isolated_config):
    from workagent.notify_service import build_orchestrator_bootstrap_prompt

    repos = [("api", "/repos/api"), ("web", "/repos/web"), ("api", "/repos/api")]

    gmd_prompt = build_orchestrator_bootstrap_prompt(
        "gmd",
        scope="pipeline-pipe_42",
        repo_entries=repos,
        workspace="/wt/api-42",
    )
    assert gmd_prompt.startswith("@Gembridge Use @workagent-orchestrate and @running-gembridge-tasks.")
    assert "Initialize an orchestrator thread for pipeline-pipe_42." in gmd_prompt
    assert "Workspace: /wt/api-42" in gmd_prompt
    assert "Target repositories:\n- api: /repos/api\n- web: /repos/web" in gmd_prompt
    assert "gmd__report_task_done" in gmd_prompt
    assert "READY" in gmd_prompt

    for h in ("agy", "omp"):
        p = build_orchestrator_bootstrap_prompt(
            h,
            scope="flow-7",
            repo_entries=[("api", "/repos/api")],
        )
        assert p.startswith("Use workagent-orchestrate.")
        assert "Initialize an orchestrator thread for flow-7." in p
        assert "Workspace: /repos/api" in p
        assert "Target repositories:\n- api: /repos/api" in p
        assert "READY" in p
        assert "@Gembridge" not in p
        assert "@running-gembridge-tasks" not in p
        assert "gmd__report_task_done" not in p


def test_mint_orchestrator_uri_enriches_prompt_and_preserves_override(isolated_config):
    from workagent.notify_service import mint_orchestrator_uri

    seen_gmd: list[list[str]] = []

    def _gmd_ok(argv, **kwargs):
        seen_gmd.append(list(argv))
        return subprocess.CompletedProcess(
            argv,
            returncode=0,
            stdout=json.dumps({"type": "session", "chat_url": "https://gemini.google.com/app/ok1"}) + "\n",
            stderr="",
        )

    assert (
        mint_orchestrator_uri(
            "gmd",
            scope="pipeline-p9",
            repo_entries=[("workagent", "/repos/workagent")],
            workspace="/wt/p9",
            runner=_gmd_ok,
        )
        == "gmd://chat/https://gemini.google.com/app/ok1"
    )
    gmd_prompt = seen_gmd[0][-1]
    assert "@Gembridge" in gmd_prompt
    assert "@workagent-orchestrate" in gmd_prompt
    assert "@running-gembridge-tasks" in gmd_prompt
    assert "Workspace: /wt/p9" in gmd_prompt
    assert "- workagent: /repos/workagent" in gmd_prompt
    assert "gmd__report_task_done" in gmd_prompt
    assert "READY" in gmd_prompt

    # Explicit bootstrap_prompt overrides builder verbatim
    assert (
        mint_orchestrator_uri(
            "gmd",
            scope="pipeline-p9",
            bootstrap_prompt="Custom GMD prompt",
            repo_entries=[("workagent", "/repos/workagent")],
            workspace="/wt/p9",
            runner=_gmd_ok,
        )
        == "gmd://chat/https://gemini.google.com/app/ok1"
    )
    assert seen_gmd[1][-1] == "Custom GMD prompt"

    seen_agy: list[list[str]] = []

    def _agy_ok(argv, **kwargs):
        seen_agy.append(list(argv))
        return subprocess.CompletedProcess(
            argv,
            returncode=0,
            stdout=json.dumps({"event": "init", "conversation_id": "conv-99"}) + "\n",
            stderr="",
        )

    assert (
        mint_orchestrator_uri(
            "agy",
            scope="flow-12",
            repo_entries=[("workagent", "/repos/workagent")],
            workspace="/wt/flow-12",
            runner=_agy_ok,
        )
        == "agy://conversation/conv-99"
    )
    agy_flag = next(a for a in seen_agy[0] if a.startswith("-p="))
    assert "Use workagent-orchestrate." in agy_flag
    assert "Workspace: /wt/flow-12" in agy_flag
    assert "- workagent: /repos/workagent" in agy_flag
    assert "READY" in agy_flag
    assert "@Gembridge" not in agy_flag

    assert (
        mint_orchestrator_uri(
            "agy",
            scope="flow-12",
            bootstrap_prompt="Custom AGY prompt",
            repo_entries=[("workagent", "/repos/workagent")],
            workspace="/wt/flow-12",
            runner=_agy_ok,
        )
        == "agy://conversation/conv-99"
    )
    assert "-p=Custom AGY prompt" in seen_agy[1]


def test_resolve_or_auto_mint_forwards_context_when_supported(isolated_config):
    from workagent.notify_service import resolve_or_auto_mint_orchestrator_uri

    captured: list[dict] = []

    def _rich_mint(harness, *, scope, repo_entries=None, workspace="", bootstrap_prompt=""):
        captured.append({
            "harness": harness,
            "scope": scope,
            "repo_entries": repo_entries,
            "workspace": workspace,
            "bootstrap_prompt": bootstrap_prompt,
        })
        return f"omp://session/rich-{scope}"

    uri = resolve_or_auto_mint_orchestrator_uri(
        event="failed",
        enabled_events={"failed"},
        scope="pipe-ctx",
        auto_harness="omp",
        repo_entries=[("r1", "/repos/r1")],
        workspace="/wt/r1",
        bootstrap_prompt="override text",
        mint_fn=_rich_mint,
    )
    assert uri == "omp://session/rich-pipe-ctx"
    assert captured == [{
        "harness": "omp",
        "scope": "pipe-ctx",
        "repo_entries": [("r1", "/repos/r1")],
        "workspace": "/wt/r1",
        "bootstrap_prompt": "override text",
    }]


def test_build_orchestrator_bootstrap_prompt_empty_context_and_name_only(isolated_config):
    from workagent.notify_service import build_orchestrator_bootstrap_prompt

    empty = build_orchestrator_bootstrap_prompt("gmd", scope="pipeline-empty")
    assert "Workspace:" not in empty
    assert "Target repositories:" not in empty
    assert "READY" in empty

    name_only = build_orchestrator_bootstrap_prompt(
        "omp",
        scope="flow-empty-path",
        repo_entries=[("repo-only", "")],
    )
    assert "Workspace:" not in name_only
    assert "Target repositories:\n- repo-only" in name_only
    assert "- repo-only:" not in name_only


def test_mint_orchestrator_uri_whitespace_override_falls_back_to_builder(isolated_config):
    from workagent.notify_service import mint_orchestrator_uri

    seen_gmd: list[list[str]] = []

    def _gmd_ok(argv, **kwargs):
        seen_gmd.append(list(argv))
        return subprocess.CompletedProcess(
            argv,
            returncode=0,
            stdout=json.dumps({"type": "session", "chat_url": "https://gemini.google.com/app/ws1"}) + "\n",
            stderr="",
        )

    assert (
        mint_orchestrator_uri(
            "gmd",
            scope="pipe-ws",
            bootstrap_prompt="   ",
            repo_entries=[("api", "/repos/api")],
            runner=_gmd_ok,
        )
        == "gmd://chat/https://gemini.google.com/app/ws1"
    )
    assert seen_gmd[0][-1].startswith("@Gembridge Use @workagent-orchestrate and @running-gembridge-tasks.")

    seen_agy: list[list[str]] = []

    def _agy_ok(argv, **kwargs):
        seen_agy.append(list(argv))
        return subprocess.CompletedProcess(
            argv,
            returncode=0,
            stdout=json.dumps({"event": "init", "conversation_id": "conv-ws"}) + "\n",
            stderr="",
        )

    assert (
        mint_orchestrator_uri(
            "agy",
            scope="flow-ws",
            bootstrap_prompt="  \n\t  ",
            repo_entries=[("api", "/repos/api")],
            runner=_agy_ok,
        )
        == "agy://conversation/conv-ws"
    )
    agy_flag = next(a for a in seen_agy[0] if a.startswith("-p="))
    assert "Use workagent-orchestrate." in agy_flag


def test_resolve_or_auto_mint_supports_narrow_mint_fn(isolated_config):
    from workagent.notify_service import resolve_or_auto_mint_orchestrator_uri

    seen: list[tuple[str, str]] = []

    def _narrow_mint(harness, *, scope):
        seen.append((harness, scope))
        return f"omp://session/narrow-{scope}"

    uri = resolve_or_auto_mint_orchestrator_uri(
        event="failed",
        enabled_events={"failed"},
        scope="pipe-narrow",
        auto_harness="omp",
        repo_entries=[("r1", "/repos/r1")],
        workspace="/wt/r1",
        bootstrap_prompt="ignored by narrow",
        mint_fn=_narrow_mint,
    )
    assert uri == "omp://session/narrow-pipe-narrow"
    assert seen == [("omp", "pipe-narrow")]


def test_pipeline_repo_context_unregistered_and_local_dir(isolated_config, monkeypatch, tmp_path):
    from workagent import store
    from workagent.notify_service import _pipeline_repo_context

    monkeypatch.setattr(store, "load_repos", lambda: {})
    entries, ws = _pipeline_repo_context({"items": [{"repo_key": "unregistered"}]})
    assert entries == [("unregistered", "")]
    assert ws == ""

    local_dir = tmp_path / "local-repo"
    local_dir.mkdir()
    entries_dir, ws_dir = _pipeline_repo_context({"items": [{"repo_key": str(local_dir)}]})
    assert entries_dir == [(str(local_dir), str(local_dir.resolve()))]
    assert ws_dir == str(local_dir.resolve())


def test_resolve_or_auto_mint_discovers_prior_notification_uri_for_flow_and_pipeline(isolated_config):
    from workagent import store
    from workagent.notify_service import resolve_or_auto_mint_orchestrator_uri

    mint_calls: list[tuple[str, str]] = []

    def _forbid_mint(harness, *, scope):
        mint_calls.append((harness, scope))
        return f"gmd://chat/https://gemini.google.com/app/unexpected-{scope}"

    # Seed an invalid notification (newest) and a valid prior notification (older) for flow 492
    store.create_notification(
        source="engine",
        event="failed",
        uri="gmd://chat/https://gemini.google.com/app/prior-flow-492",
        harness="gmd",
        flow_id=492,
        status="sent",
    )
    store.create_notification(
        source="engine",
        event="failed",
        uri="bogus://not-valid",
        harness="gmd",
        flow_id=492,
        status="failed",
    )

    persisted_flow: list[str] = []
    for ev in ("failed", "done"):
        uri = resolve_or_auto_mint_orchestrator_uri(
            flow_id=492,
            event=ev,
            enabled_events={"failed", "done"},
            scope="flow-492",
            auto_harness="gmd",
            persist_fn=persisted_flow.append,
            mint_fn=_forbid_mint,
        )
        assert uri == "gmd://chat/https://gemini.google.com/app/prior-flow-492"
    assert persisted_flow == [
        "gmd://chat/https://gemini.google.com/app/prior-flow-492",
        "gmd://chat/https://gemini.google.com/app/prior-flow-492",
    ]
    assert mint_calls == []

    # Same for pipeline_id
    store.create_notification(
        source="engine",
        event="item_failed",
        uri="agy://conversation/prior-pipe-7",
        harness="agy",
        pipeline_id="pipe_7",
        status="sent",
    )
    persisted_pipe: list[str] = []
    uri_pipe = resolve_or_auto_mint_orchestrator_uri(
        pipeline_id="pipe_7",
        event="failed",
        enabled_events={"failed"},
        scope="pipeline-pipe_7",
        auto_harness="gmd",
        persist_fn=persisted_pipe.append,
        mint_fn=_forbid_mint,
    )
    assert uri_pipe == "agy://conversation/prior-pipe-7"
    assert persisted_pipe == ["agy://conversation/prior-pipe-7"]
    assert mint_calls == []


def test_resolve_or_auto_mint_discovers_recent_orchestrate_run_uri_before_minting(isolated_config):
    from workagent import store_sqlite as sq
    from workagent.notify_service import resolve_or_auto_mint_orchestrator_uri

    db = sq.db_path()
    sq.init_db(db)

    # Older orchestrate run scoped to workagent
    sq.insert_run(
        db,
        "orchestrate",
        [],
        None,
        harness_name="gmd",
        metadata={"chat_url": "https://gemini.google.com/app/orch-workagent", "repos": ["workagent"]},
        state="finished",
    )
    # Newer orchestrate run scoped to a different repo
    sq.insert_run(
        db,
        "orchestrate",
        [],
        None,
        harness_name="gmd",
        metadata={"chat_url": "https://gemini.google.com/app/orch-other", "repos": ["other-repo"]},
        state="running",
    )
    # Newest orchestrate run is preview-only — must be ignored
    sq.insert_run(
        db,
        "orchestrate",
        [],
        None,
        harness_name="gmd",
        metadata={"chat_url": "https://gemini.google.com/app/orch-preview", "repos": ["workagent"]},
        state="preview",
    )

    mint_calls: list[tuple[str, str]] = []

    def _fake_mint(harness, *, scope):
        mint_calls.append((harness, scope))
        return f"omp://session/minted-{scope}"

    # Prefers repo-matching orchestrate run over newer unrelated-repo run, skips preview, and persists
    persisted: list[str] = []
    uri = resolve_or_auto_mint_orchestrator_uri(
        event="failed",
        enabled_events={"failed", "done"},
        scope="flow-501",
        auto_harness="gmd",
        repo_entries=[("workagent", "/repos/workagent")],
        persist_fn=persisted.append,
        mint_fn=_fake_mint,
    )
    assert uri == "gmd://chat/https://gemini.google.com/app/orch-workagent"
    assert persisted == ["gmd://chat/https://gemini.google.com/app/orch-workagent"]
    assert mint_calls == []

    # Without repo filter, picks the newest non-preview matching-harness orchestrate run
    uri_any = resolve_or_auto_mint_orchestrator_uri(
        event="failed",
        enabled_events={"failed"},
        scope="flow-502",
        auto_harness="gmd",
        mint_fn=_fake_mint,
    )
    assert uri_any == "gmd://chat/https://gemini.google.com/app/orch-other"
    assert mint_calls == []

    # Never attaches an unrelated orchestrate run on done events
    assert (
        resolve_or_auto_mint_orchestrator_uri(
            event="done",
            enabled_events={"done", "failed"},
            scope="flow-503",
            auto_harness="gmd",
            mint_fn=_fake_mint,
        )
        == ""
    )

    # Disjoint repo_entries must not reuse another repo's orchestrate run; falls through to mint_fn
    minted_disjoint = resolve_or_auto_mint_orchestrator_uri(
        event="failed",
        enabled_events={"failed"},
        scope="flow-505",
        auto_harness="gmd",
        repo_entries=[("unrelated-repo", "/repos/unrelated-repo")],
        mint_fn=_fake_mint,
    )
    assert minted_disjoint == "omp://session/minted-flow-505"
    assert mint_calls == [("gmd", "flow-505")]

    # Mismatched harness falls back to mint_fn
    minted = resolve_or_auto_mint_orchestrator_uri(
        event="failed",
        enabled_events={"failed"},
        scope="flow-504",
        auto_harness="omp",
        mint_fn=_fake_mint,
    )
    assert minted == "omp://session/minted-flow-504"
    assert mint_calls == [("gmd", "flow-505"), ("omp", "flow-504")]


class _StreamingFakeProc:
    """Fake Popen process with controllable blocking stdout/stderr streams."""

    def __init__(
        self,
        *,
        pre_lines: list[str],
        post_lines: list[str] | None = None,
        stderr_lines: list[str] | None = None,
        block_after_pre: bool = False,
        returncode: int = 0,
    ) -> None:
        import threading

        self._release = threading.Event()
        if not block_after_pre:
            self._release.set()
        self.terminated = False
        self.killed = False
        self.waited = threading.Event()
        self.post_drained = threading.Event()
        self.returncode: int | None = None if block_after_pre else returncode
        self._final_rc = returncode
        self.pid = None  # Avoid os.killpg in tests; exercises proc.terminate/kill

        proc = self

        class _OutStream:
            def __iter__(self_s):
                for line in pre_lines:
                    yield line
                proc._release.wait(timeout=5.0)
                for line in (post_lines or []):
                    yield line
                proc.post_drained.set()

            def close(self_s):
                pass

        class _ErrStream:
            def __iter__(self_s):
                for line in (stderr_lines or []):
                    yield line

            def close(self_s):
                pass

        self.stdout = _OutStream()
        self.stderr = _ErrStream()

    def release(self) -> None:
        self._release.set()

    def poll(self):
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        self._final_rc = -15
        self._release.set()

    def kill(self) -> None:
        self.killed = True
        self._final_rc = -9
        self._release.set()

    def wait(self, timeout: float | None = None):
        self._release.wait(timeout=timeout if timeout is not None else 5.0)
        self.returncode = self._final_rc
        self.waited.set()
        return self.returncode


def test_mint_orchestrator_uri_streaming_early_capture_gmd_and_agy(isolated_config):
    import time
    from workagent.notify_service import mint_orchestrator_uri

    # gmd emits session chat_url early and keeps running its triage turn past timeout_s
    gmd_proc = _StreamingFakeProc(
        pre_lines=[
            json.dumps({"type": "start", "model": "gemini-2.5-pro"}) + "\n",
            json.dumps({"type": "session", "chat_url": "https://gemini.google.com/app/early-gmd-1"}) + "\n",
        ],
        post_lines=[
            json.dumps({"type": "delta", "text": "Inspecting logs..."}) + "\n",
            json.dumps({"type": "done", "chat_url": "https://gemini.google.com/app/early-gmd-1"}) + "\n",
        ],
        block_after_pre=True,
        returncode=0,
    )
    t0 = time.monotonic()
    uri = mint_orchestrator_uri(
        "gmd",
        scope="flow-518",
        timeout_s=0.5,
        popen=lambda argv, **kw: gmd_proc,
        raise_on_error=True,
    )
    elapsed = time.monotonic() - t0
    assert uri == "gmd://chat/https://gemini.google.com/app/early-gmd-1"
    assert elapsed < 0.4
    assert not gmd_proc.terminated
    assert not gmd_proc.killed
    assert gmd_proc.poll() is None

    # Releasing the background process lets the drain thread finish and reap it
    gmd_proc.release()
    assert gmd_proc.post_drained.wait(timeout=2.0)
    assert gmd_proc.waited.wait(timeout=2.0)

    # agy emits init conversation_id early and keeps running in the background
    agy_proc = _StreamingFakeProc(
        pre_lines=[
            json.dumps({"event": "init", "conversation_id": "conv-early-42"}) + "\n",
        ],
        post_lines=[
            json.dumps({"event": "result", "result": {"status": "SUCCESS"}}) + "\n",
        ],
        block_after_pre=True,
        returncode=0,
    )
    agy_uri = mint_orchestrator_uri(
        "agy",
        scope="flow-519",
        timeout_s=0.5,
        popen=lambda argv, **kw: agy_proc,
        raise_on_error=True,
    )
    assert agy_uri == "agy://conversation/conv-early-42"
    assert not agy_proc.terminated
    agy_proc.release()
    assert agy_proc.waited.wait(timeout=2.0)


def test_mint_orchestrator_uri_streaming_timeout_and_error_details(isolated_config):
    import pytest
    from workagent.notify_service import OrchestratorMintError, mint_orchestrator_uri

    # Hanging process without emitting URI -> times out, kills proc, raises with stderr
    hanging_proc = _StreamingFakeProc(
        pre_lines=[json.dumps({"type": "start"}) + "\n"],
        stderr_lines=["waiting for browser profile lock\n"],
        block_after_pre=True,
        returncode=1,
    )
    with pytest.raises(OrchestratorMintError) as exc_info:
        mint_orchestrator_uri(
            "gmd",
            scope="flow-timeout",
            timeout_s=0.15,
            popen=lambda argv, **kw: hanging_proc,
            raise_on_error=True,
        )
    msg = str(exc_info.value)
    assert "timed out" in msg
    assert "waiting for browser profile lock" in msg
    assert hanging_proc.terminated

    # Non-zero exit without emitting URI -> surfaces exit code and stderr
    failing_proc = _StreamingFakeProc(
        pre_lines=[],
        stderr_lines=["error: profile auth expired (needs_human)\n"],
        block_after_pre=False,
        returncode=5,
    )
    with pytest.raises(OrchestratorMintError) as exc_fail:
        mint_orchestrator_uri(
            "gmd",
            scope="flow-fail",
            timeout_s=1.0,
            popen=lambda argv, **kw: failing_proc,
            raise_on_error=True,
        )
    fail_msg = str(exc_fail.value)
    assert "exit=5" in fail_msg
    assert "profile auth expired" in fail_msg

    # Default raise_on_error=False preserves backward-compatible empty string return
    failing_proc_quiet = _StreamingFakeProc(
        pre_lines=[],
        stderr_lines=["boom\n"],
        block_after_pre=False,
        returncode=1,
    )
    assert (
        mint_orchestrator_uri(
            "gmd",
            scope="flow-quiet",
            timeout_s=1.0,
            popen=lambda argv, **kw: failing_proc_quiet,
        )
        == ""
    )


def test_mint_orchestrator_uri_streaming_stdin_devnull_and_agy_nonzero_exit(isolated_config):
    import subprocess
    import pytest
    from workagent.notify_service import (
        OrchestratorMintError,
        _terminate_process,
        callable_accepts_kwarg,
        mint_orchestrator_uri,
    )

    seen_popen_kwargs: list[dict] = []

    def _capture_popen(proc):
        def _fn(argv, **kw):
            seen_popen_kwargs.append(kw)
            return proc

        return _fn

    # agy emits conversation_id then exits non-zero -> raises OrchestratorMintError
    agy_crash = _StreamingFakeProc(
        pre_lines=[json.dumps({"event": "init", "conversation_id": "conv-dead-1"}) + "\n"],
        stderr_lines=["fatal: auth token rejected\n"],
        block_after_pre=False,
        returncode=2,
    )
    with pytest.raises(OrchestratorMintError) as exc_agy:
        mint_orchestrator_uri(
            "agy",
            scope="flow-agy-crash",
            timeout_s=1.0,
            popen=_capture_popen(agy_crash),
            raise_on_error=True,
        )
    assert seen_popen_kwargs and seen_popen_kwargs[0].get("stdin") is subprocess.DEVNULL
    assert "exited with code 2" in str(exc_agy.value)
    assert "auth token rejected" in str(exc_agy.value)

    # _terminate_process falls back to terminate()/kill() when os.killpg fails and escalates on non-raising wait
    class _StubbornProc:
        pid = 99999999  # non-existent pgid -> os.killpg raises ProcessLookupError

        def __init__(self) -> None:
            self.terminated = False
            self.killed = False
            self._rc: int | None = None

        def poll(self):
            return self._rc

        def terminate(self) -> None:
            self.terminated = True

        def wait(self, timeout=None):
            return None  # still running, does not raise

        def kill(self) -> None:
            self.killed = True
            self._rc = -9

    stubborn = _StubbornProc()
    _terminate_process(stubborn)
    assert stubborn.terminated
    assert stubborn.killed

    # callable_accepts_kwarg handles explicit params, **kwargs, and fixed signatures
    assert callable_accepts_kwarg(lambda x, raise_on_error=False: x, "raise_on_error")
    assert callable_accepts_kwarg(lambda *a, **kw: "", "raise_on_error")
    assert not callable_accepts_kwarg(lambda x, scope="": x, "raise_on_error")
