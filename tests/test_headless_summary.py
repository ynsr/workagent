"""_publish_headless_summary: stdout/JSON/comment wiring."""
import json

from workagent import cli_harness as hh


def _transcript(tmp_path, text="assistant final words"):
    p = tmp_path / "s.jsonl"
    p.write_text(json.dumps({"type": "message", "message": {"role": "assistant",
        "content": [{"type": "text", "text": text}]}}) + "\n")
    return str(p)


def test_human_prints_stdout_and_posts_to_issue(tmp_path, monkeypatch, capsys):
    from workagent import store as _store
    monkeypatch.setattr(_store, "lookup_link",
                        lambda k: {"issue_url": "https://github.com/o/r/issues/7"})
    posted = []
    monkeypatch.setattr("workagent.issue_comments.post_issue_comment",
                        lambda url, body: posted.append((url, body)) or True)
    result = {"command": "start", "branch": "feat/x", "key": "github:o/r#7",
              "session_file": _transcript(tmp_path)}
    hh._publish_headless_summary(result, json_output=False)
    out = capsys.readouterr()
    assert "assistant final words" in out.out
    assert posted == [("https://github.com/o/r/issues/7", "assistant final words")]


def test_json_mode_carries_summary_field(tmp_path, monkeypatch, capsys):
    from workagent import store as _store
    monkeypatch.setattr(_store, "lookup_link", lambda k: {})
    result = {"command": "sync", "branch": "feat/y", "key": "k",
              "session_file": _transcript(tmp_path, "sync done")}
    hh._publish_headless_summary(result, json_output=True)
    out = capsys.readouterr()
    assert out.out == ""
    assert result["summary"] == "sync done"


def test_no_issue_link_prints_fallback_but_skips_post(tmp_path, monkeypatch, capsys):
    from workagent import store as _store
    monkeypatch.setattr(_store, "lookup_link", lambda k: {})
    posted = []
    monkeypatch.setattr("workagent.issue_comments.post_issue_comment",
                        lambda url, body: posted.append((url, body)) or True)
    result = {"command": "review", "branch": "feat/z", "key": "k",
              "session_file": str(tmp_path / "missing.jsonl")}
    hh._publish_headless_summary(result, json_output=False)
    out = capsys.readouterr()
    assert "no transcript summary" in out.out
    assert posted == []


def test_suppress_stdout_posts_to_issue_without_printing(tmp_path, monkeypatch, capsys):
    from workagent import store as _store
    monkeypatch.setattr(_store, "lookup_link",
                        lambda k: {"issue_url": "https://github.com/o/r/issues/7"})
    posted = []
    monkeypatch.setattr("workagent.issue_comments.post_issue_comment",
                        lambda url, body: posted.append((url, body)) or True)
    result = {"command": "start", "branch": "feat/x", "key": "github:o/r#7",
              "session_file": _transcript(tmp_path)}
    hh._publish_headless_summary(result, json_output=False, suppress_stdout=True)
    out = capsys.readouterr()
    assert out.out == ""
    assert posted == [("https://github.com/o/r/issues/7", "assistant final words")]


def test_headless_run_harness_does_not_duplicate_streamed_output(
    isolated_config, tmp_path, monkeypatch, capsys,
):
    """Issue #245: headless _run_harness must not re-print streamed output."""
    import sys
    from workagent import backend, store as _store, store_sqlite as _sq

    wt = tmp_path / "wt"
    wt.mkdir()
    transcript = _transcript(tmp_path, "UNIQUE_SESSION_OUTPUT_LINE")

    monkeypatch.setattr(_store, "lookup_link", lambda k: {})
    monkeypatch.setattr(_store, "record_harness_run", lambda *a, **k: None)
    monkeypatch.setattr(_store, "clear_harness_run", lambda *a, **k: None)

    class _FakeHarness:
        name = "agy"
        watches_headless = False

        def command_argv(self, prompt, no_tty, extra_args=None, model=None, effort=None):
            return ["agy-guard", "-p=" + prompt]

        def session_file_flag(self, path, metadata=None):
            return ["--session-file", path]

        def extract_last_assistant_text(self, path, max_chars=None):
            return "UNIQUE_SESSION_OUTPUT_LINE"

    monkeypatch.setattr(backend, "get_harness", lambda name=None: _FakeHarness())
    monkeypatch.setattr(backend, "resolve_model_effort", lambda h, m, e: (m, e))

    def fake_launch(harness_name, prompt, workdir, no_tty, extra_args=None, **kw):
        # Simulate agy_harness streaming the response to stderr once.
        print("UNIQUE_SESSION_OUTPUT_LINE", file=sys.stderr, flush=True)
        sf = kw.get("session_file")
        if sf:
            from pathlib import Path
            Path(sf).parent.mkdir(parents=True, exist_ok=True)
            Path(sf).write_text(
                json.dumps({"type": "message", "message": {"role": "assistant",
                    "content": [{"type": "text", "text": "UNIQUE_SESSION_OUTPUT_LINE"}]}}) + "\n"
            )
        return 0

    monkeypatch.setattr(backend, "launch", fake_launch)
    monkeypatch.setattr(
        "workagent.cli_validate.validate_headless",
        lambda **kw: {
            "verdict": "JOB_DONE",
            "attempts": 1,
            "runs": [{"exit_code": r["exit_code"], "output": r["transcript"], "trace": {}}
                     for r in [kw["run_once"]("go")]],
        },
    )
    # Seed >50 system events before stdout so limit=50 would miss stdout.
    db = _sq.db_path()
    _sq.init_db(db)
    parent_rid = _sq.insert_run(db, "flow", ["run"], state="running")
    step_rid = _sq.insert_run(db, "review", ["k"], parent_run_id=parent_rid, state="running")
    _sq.append_run_events(
        db, parent_rid,
        [{"stream": "system", "kind": "step", "payload": f"setup {i}", "step_run_id": step_rid}
         for i in range(55)]
        + [{"stream": "stdout", "kind": "log", "payload": "UNIQUE_SESSION_OUTPUT_LINE", "step_run_id": step_rid}],
    )
    monkeypatch.setenv("WORKAGENT_PARENT_RUN_ID", str(parent_rid))
    monkeypatch.setenv("WORKAGENT_STEP_RUN_ID", str(step_rid))

    result = {"command": "review", "branch": "feat/x", "key": "github:o/r#7",
              "session_file": transcript}
    hh._run_harness(
        "agy", "do review", str(wt), str(wt), no_tty=True, launch=True,
        result=result, json_output=False, run_key="github:o/r#7",
        session_file=transcript,
    )
    captured = capsys.readouterr()
    assert captured.out.count("UNIQUE_SESSION_OUTPUT_LINE") == 0
    assert captured.err.count("UNIQUE_SESSION_OUTPUT_LINE") == 1
    evs = _sq.list_run_events(db, step_rid, limit=500)
    matches = [ev for ev in evs if "UNIQUE_SESSION_OUTPUT_LINE" in str(ev.get("payload") or "")]
    assert len(matches) == 1

