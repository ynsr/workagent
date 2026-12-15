"""parse_verdict: tolerant last-line token parse + priority."""
from workagent import cli_validate as cv


def test_job_done_exact():
    token, mode = cv.parse_verdict("did the work\nJOB_DONE")
    assert (token, mode) == ("JOB_DONE", "exact")


def test_tolerant_quotes_and_case():
    token, mode = cv.parse_verdict('done!\n"job_done"')
    assert token == "JOB_DONE" and mode == "tolerant"


def test_fenced_token():
    token, _ = cv.parse_verdict("finishing\n```\nINCOMPLETE_OR_FAILED_JOB\n```")
    assert token == "INCOMPLETE_OR_FAILED_JOB"


def test_mid_transcript_token_ignored():
    token, mode = cv.parse_verdict("JOB_DONE\nthen I broke it again")
    assert (token, mode) == (None, "none")


def test_priority_waiting_over_done():
    assert cv.pick_verdict(["JOB_DONE", "WAITING_USER_RESPONSE"]) == "WAITING_USER_RESPONSE"


def test_all_five_tokens_known():
    assert set(cv.VERDICT_TOKENS) == {"JOB_DONE", "INCOMPLETE_OR_FAILED_JOB",
        "INTENTIONALLY_UNCOMMITTED_CHANGES", "WAITING_USER_RESPONSE",
        "MAX_RETRIES_EXCEEDED"}

def test_gates_pass_clean_pushed(tmp_path, monkeypatch):
    import subprocess
    from workagent import cli_validate as cv
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / "f.txt").write_text("x")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _ok(""),
                        raising=False)
    # stub git helpers via monkeypatched subprocess not needed: gates call
    # cv._git() seam; patch it directly.
    monkeypatch.setattr(cv, "_git", lambda *args, cwd="": (0, ""))
    monkeypatch.setattr(cv, "_git_porcelain", lambda wt: "")
    monkeypatch.setattr(cv, "_git_diff_stat", lambda wt: " f.txt | 1 +")
    monkeypatch.setattr(cv, "_branch_pushed", lambda wt, branch="": (True, "in sync"))
    res = cv.run_deterministic_gates(str(wt), 0, "work summary", True)
    assert res["passed"] is True
    assert res["reasons"] == []


def _ok(out=""):
    class R:
        returncode = 0
        stdout = out
        stderr = ""
    return R()


def test_gates_fail_dirty_when_changes_unexpected(tmp_path, monkeypatch):
    from workagent import cli_validate as cv
    monkeypatch.setattr(cv, "_git", lambda *a, **k: (0, ""))
    monkeypatch.setattr(cv, "_git_porcelain", lambda wt: " M f.txt")
    monkeypatch.setattr(cv, "_git_diff_stat", lambda wt: " f.txt | 1 +")
    monkeypatch.setattr(cv, "_branch_pushed", lambda wt, branch="": (False, "ahead by 1"))
    res = cv.run_deterministic_gates(str(tmp_path), 0, "summary", True)
    assert res["passed"] is False
    assert any("push" in r.lower() for r in res["reasons"])


def test_gates_fail_empty_transcript(tmp_path, monkeypatch):
    from workagent import cli_validate as cv
    monkeypatch.setattr(cv, "_git", lambda *a, **k: (0, ""))
    monkeypatch.setattr(cv, "_git_porcelain", lambda wt: "")
    monkeypatch.setattr(cv, "_git_diff_stat", lambda wt: "")
    monkeypatch.setattr(cv, "_branch_pushed", lambda wt, branch="": (True, "no upstream, clean"))
    res = cv.run_deterministic_gates(str(tmp_path), 0, "", False)
    assert res["passed"] is False


def test_dirty_gate_clean(tmp_path, monkeypatch):
    from workagent import cli_validate as cv
    monkeypatch.setattr(cv, "_git_porcelain", lambda wt: "")
    assert cv.dirty_gate(str(tmp_path), "feat/x") == {"dirty": False, "porcelain": ""}


def test_dirty_gate_dirty_lists_files(tmp_path, monkeypatch):
    from workagent import cli_validate as cv
    monkeypatch.setattr(cv, "_git_porcelain", lambda wt: " M a.txt\n?? b.txt")
    res = cv.dirty_gate(str(tmp_path), "feat/x")
    assert res["dirty"] is True and "a.txt" in res["porcelain"]


def test_continue_prompt_carries_token_rule():
    from workagent import cli_validate as cv
    p = cv.continue_prompt(" M a.txt", "feat/x")
    assert "INTENTIONALLY_UNCOMMITTED_CHANGES" in p and "feat/x" in p and "a.txt" in p


def test_judge_prompt_caps_context():
    from workagent import cli_validate as cv
    big = "x" * 20000
    p = cv.judge_prompt(big, big, {"passed": True, "checks": {}, "reasons": []}, "")
    assert len(p) < 16000 and "JOB_DONE" in p and "INCOMPLETE_OR_FAILED_JOB" in p


def _pass_gates(monkeypatch):
    from workagent import cli_validate as cv
    monkeypatch.setattr(cv, "dirty_gate",
                        lambda wt, br: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(cv, "run_deterministic_gates",
                        lambda wt, code, tx, exp: {"passed": True, "checks": {},
                                                  "reasons": []})


def test_loop_passes_first_try(monkeypatch):
    from workagent import cli_validate as cv
    _pass_gates(monkeypatch)
    calls = []
    res = cv.validate_headless(
        worktree="/wt", branch="feat/x", prompt="do it",
        session_type="sync",
        run_once=lambda p: {"exit_code": 0, "transcript": "all good\nJOB_DONE"},
        run_judge=lambda p: "looks complete\nJOB_DONE")
    assert res["verdict"] == "JOB_DONE" and res["attempts"] == 1


def test_loop_retries_then_succeeds(monkeypatch):
    from workagent import cli_validate as cv
    _pass_gates(monkeypatch)
    outputs = [{"exit_code": 0, "transcript": "half done"},
               {"exit_code": 0, "transcript": "finished now\nJOB_DONE"}]
    judge_calls = []
    res = cv.validate_headless(
        worktree="/wt", branch="feat/x", prompt="do it",
        session_type="sync",
        run_once=lambda p: outputs.pop(0),
        run_judge=lambda p: (judge_calls.append(p) or "still broken\nINCOMPLETE_OR_FAILED_JOB")
        if not judge_calls else "fixed\nJOB_DONE")
    assert res["verdict"] == "JOB_DONE" and res["attempts"] >= 2


def test_loop_terminal_after_cap(monkeypatch):
    from workagent import cli_validate as cv
    _pass_gates(monkeypatch)
    res = cv.validate_headless(
        worktree="/wt", branch="feat/x", prompt="do it",
        session_type="sync", max_retries=3,
        run_once=lambda p: {"exit_code": 0, "transcript": "broken"},
        run_judge=lambda p: "nope\nINCOMPLETE_OR_FAILED_JOB")
    assert res["verdict"] == "MAX_RETRIES_EXCEEDED" and res["attempts"] == 4
    assert len(res["runs"]) == res["attempts"] == 4
    assert [("terminal" in r["trace"]) for r in res["runs"]] == [False, False, False, True]


def test_waiting_exits_without_retry(monkeypatch):
    from workagent import cli_validate as cv
    _pass_gates(monkeypatch)
    seen = []
    res = cv.validate_headless(
        worktree="/wt", branch="feat/x", prompt="do it",
        session_type="sync",
        run_once=lambda p: (seen.append(p) or {"exit_code": 0, "transcript": "need input\nWAITING_USER_RESPONSE"}),
        run_judge=lambda p: "unreachable")
    assert res["verdict"] == "WAITING_USER_RESPONSE" and res["waiting"] is True
    assert len(seen) == 1


def test_nonzero_exit_skips_judge(monkeypatch):
    from workagent import cli_validate as cv
    _pass_gates(monkeypatch)
    judge_calls = []
    once = [{"exit_code": 2, "transcript": "boom\nstderr tail"},
            {"exit_code": 0, "transcript": "recovered\nJOB_DONE"}]
    res = cv.validate_headless(
        worktree="/wt", branch="feat/x", prompt="do it",
        session_type="sync", max_retries=3,
        run_once=lambda p: once.pop(0),
        run_judge=lambda p: (judge_calls.append(p) or "ok\nJOB_DONE"))
    assert res["verdict"] == "JOB_DONE" and res["attempts"] == 2
    # Recovered attempt self-attests exact JOB_DONE with gates passing:
    # cost-cap skips the judge (phase recorded, not run).
    assert judge_calls == []
    assert res["runs"][0]["trace"]["phase"] == "gates"
    assert "exit code 2" in res["runs"][0]["trace"]["reasons"][0]
    assert len(res["runs"]) == 2 and res["runs"][1]["trace"]["terminal"] == "JOB_DONE"
    assert res["runs"][1]["trace"]["phase"] == "judge-skipped"


def test_dirty_tree_triggers_continuation(monkeypatch):
    from workagent import cli_validate as cv
    states = [{"dirty": True, "porcelain": " M a.txt"},
              {"dirty": False, "porcelain": ""}]
    monkeypatch.setattr(cv, "dirty_gate", lambda wt, br: states.pop(0))
    monkeypatch.setattr(cv, "run_deterministic_gates",
                        lambda wt, code, tx, exp: {"passed": True, "checks": {},
                                                  "reasons": []})
    seen = []

    def fake_once(p):
        seen.append(p)
        if len(seen) == 1:
            return {"exit_code": 0, "transcript": "work in progress"}
        return {"exit_code": 0, "transcript": "committed\nJOB_DONE"}

    res = cv.validate_headless(
        worktree="/wt", branch="feat/x", prompt="do it",
        session_type="start", max_retries=3,
        run_once=fake_once,
        run_judge=lambda p: "ok\nJOB_DONE")
    assert res["verdict"] == "JOB_DONE" and res["attempts"] == 1
    assert len(seen) == 2
    assert "a.txt" in seen[1] and "origin/feat/x" in seen[1]
    assert [r["output"] for r in res["runs"]] == ["work in progress", "committed\nJOB_DONE"]
    assert [r["trace"]["phase"] for r in res["runs"]] == ["dirty-gate", "judge-skipped"]
    assert len(res["runs"]) == len(seen)


def test_dirty_continuation_intentional_accepts(monkeypatch):
    from workagent import cli_validate as cv
    monkeypatch.setattr(cv, "dirty_gate",
                        lambda wt, br: {"dirty": True, "porcelain": " M a.txt"})
    judge_calls = []
    res = cv.validate_headless(
        worktree="/wt", branch="feat/x", prompt="do it",
        session_type="fix_comments",
        run_once=lambda p: {"exit_code": 0,
                            "transcript": ("keeping local\n"
                                           "INTENTIONALLY_UNCOMMITTED_CHANGES")}
        if "uncommitted" in p else {"exit_code": 0,
                                    "transcript": "work in progress"},
        run_judge=lambda p: (judge_calls.append(p) or "unreachable"))
    assert res["verdict"] == "INTENTIONALLY_UNCOMMITTED_CHANGES"
    assert judge_calls == []
    assert [r["trace"].get("terminal") for r in res["runs"]] == [None, "INTENTIONALLY_UNCOMMITTED_CHANGES"]


def test_gate_fail_retries_without_judge(monkeypatch):
    from workagent import cli_validate as cv
    monkeypatch.setattr(cv, "dirty_gate",
                        lambda wt, br: {"dirty": False, "porcelain": ""})
    gate_calls = []

    def fake_gates(wt, code, tx, exp):
        gate_calls.append((code, tx, exp))
        if len(gate_calls) == 1:
            return {"passed": False, "checks": {},
                    "reasons": ["not pushed: ahead by 1"]}
        return {"passed": True, "checks": {}, "reasons": []}

    monkeypatch.setattr(cv, "run_deterministic_gates", fake_gates)
    judge_calls = []
    once = [{"exit_code": 0, "transcript": "first try"},
            {"exit_code": 0, "transcript": "second try\nJOB_DONE"}]
    res = cv.validate_headless(
        worktree="/wt", branch="feat/x", prompt="do it",
        session_type="sync", max_retries=3,
        run_once=lambda p: once.pop(0),
        run_judge=lambda p: (judge_calls.append(p) or "ok\nJOB_DONE"))
    assert res["verdict"] == "JOB_DONE" and res["attempts"] == 2
    # Second attempt self-attests exact JOB_DONE with gates passing:
    # cost-cap skips the (mechanics-verified) judge.
    assert len(judge_calls) == 0
    assert res["runs"][0]["trace"]["phase"] == "gates"
    assert gate_calls[0][2] is False

def test_runs_validation_column_roundtrip(isolated_config, monkeypatch):
    from workagent import store_sqlite as sq
    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute(
            "INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
            " VALUES (?, ?, ?, NULL, '2026-01-01', '{}')", ("k", "/tmp/wt", "b"))
    rid = sq.insert_run(db, "start", ["k"], 0, worktree_ref="k",
                        harness_name="omp", initiator_command="start",
                        prompt="p", file_path="/tmp/x.jsonl",
                        output=["hi"],
                        validation={"attempt": 1, "verdict": "JOB_DONE"})
    rows = sq.list_runs(db)
    row = next(r for r in rows if r["id"] == rid)
    assert row["validation"] == {"attempt": 1, "verdict": "JOB_DONE"}


def test_run_harness_headless_validates(monkeypatch, tmp_path, isolated_config, capsys):
    import json
    import pytest
    from workagent import backend, cli_harness as hh, errors, store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
                     " VALUES (?, ?, 'b', NULL, '2026-01-01', '{}')", ("k", str(tmp_path)))
    monkeypatch.setattr(hh.store, "record_harness_run", lambda *a: None)
    monkeypatch.setattr(hh.store, "clear_harness_run", lambda *a: None)
    launched = []

    def launch(name, prompt, workdir, no_tty, extra_args=None, **kwargs):
        launched.append(prompt)
        directory = extra_args[extra_args.index("--session-dir") + 1]
        from pathlib import Path
        Path(directory, "minted.jsonl").write_text(json.dumps({"message": {
            "role": "assistant", "content": [{"type": "text", "text":
                "Need a decision\nWAITING_USER_RESPONSE"}]}}) + "\n")
        return 0

    monkeypatch.setattr(backend, "launch", launch)
    result = {"command": "start", "branch": "b", "key": "k"}
    with pytest.raises(errors.HarnessError) as exc:
        hh._run_harness("omp", "do it", str(tmp_path), str(tmp_path), True, True,
                        result, True, run_key="k")
    assert exc.value.exit_code == 2
    assert len(launched) == 1 and launched[0].endswith(backend.VERDICT_SUFFIX)
    assert str(tmp_path) in capsys.readouterr().err
    rows = sq.list_runs(db)
    assert rows[0]["validation"]["verdict"] == "WAITING_USER_RESPONSE"
    assert result["session_file"].endswith("minted.jsonl")


def test_headless_retry_resumes_and_judge_is_fresh(monkeypatch, tmp_path, isolated_config):
    import json
    from pathlib import Path
    from workagent import backend, cli_harness as hh, store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
                     " VALUES (?, ?, 'b', NULL, '2026-01-01', '{}')", ("k", str(tmp_path)))
    monkeypatch.setattr(hh.store, "record_harness_run", lambda *a: None)
    monkeypatch.setattr(hh.store, "clear_harness_run", lambda *a: None)
    from workagent import cli_validate as cv
    # Wiring test (resume + fresh judge), not a gate test: stub gates clean
    # and force the judge path (cost-cap would otherwise skip it here).
    monkeypatch.setenv("WORKAGENT_ALWAYS_JUDGE", "1")
    monkeypatch.setattr(cv, "dirty_gate",
                        lambda wt, br: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(cv, "run_deterministic_gates",
                        lambda wt, code, tx, exp: {"passed": True, "checks": {},
                                                  "reasons": []})
    calls = []

    def launch(name, prompt, workdir, no_tty, extra_args=None, **kwargs):
        calls.append(extra_args[:])
        if "--resume" in extra_args:
            path = Path(extra_args[extra_args.index("--resume") + 1])
        else:
            path = Path(extra_args[extra_args.index("--session-dir") + 1]) / "minted.jsonl"
        text = ("INCOMPLETE_OR_FAILED_JOB" if len(calls) == 2 else "JOB_DONE")
        path.write_text(json.dumps({"message": {"role": "assistant", "content":
                        [{"type": "text", "text": text}]}}) + "\n")
        return 0

    monkeypatch.setattr(backend, "launch", launch)
    result = {"command": "start", "branch": "b", "key": "k"}
    hh._run_harness("omp", "do it", str(tmp_path), str(tmp_path), True, True,
                    result, True, run_key="k")
    assert len(calls) == 4
    assert "--resume" in calls[2] and calls[2][-1] == result["session_file"]
    assert "--session-dir" in calls[1] and "--session-dir" in calls[3]
    assert calls[1][-1] != calls[3][-1]
    attempts = [r for r in sq.list_runs(db) if r["validation"]]
    assert len(attempts) == 1
    v_runs = attempts[0]["validation"]["runs"]
    assert [r["trace"]["attempt"] for r in v_runs] == [1, 2]


def test_dirty_continuation_crash_never_judges(monkeypatch):
    from workagent import cli_validate as cv
    monkeypatch.setattr(cv, "dirty_gate",
                        lambda wt, br: {"dirty": True, "porcelain": " M a.txt"})
    judge_calls = []
    once = [{"exit_code": 0, "transcript": "work in progress"},
            {"exit_code": 1, "transcript": "crashed\nJOB_DONE"}]
    res = cv.validate_headless(
        worktree="/wt", branch="feat/x", prompt="do it",
        session_type="start", max_retries=0,
        run_once=lambda p: once.pop(0),
        run_judge=lambda p: (judge_calls.append(p) or "ok\nJOB_DONE"))
    assert judge_calls == []
    assert res["verdict"] == "MAX_RETRIES_EXCEEDED"
    assert len(res["runs"]) == 2
    assert res["runs"][1]["exit_code"] == 1
    assert res["runs"][1]["trace"]["phase"] == "gates"


def _headless_fake(monkeypatch, tmp_path, isolated_config, cont_text, cont_exit):
    """Fake harness for _run_harness headless: main run mints a transcript,
    --resume runs are continuations (cont_text / cont_exit), judge runs use a
    workagent-judge-* session dir and are counted separately."""
    import json
    from pathlib import Path
    from workagent import backend, cli_harness as hh, store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    with sq.connect(db) as conn:
        conn.execute("INSERT INTO worktrees (ref_key, path, branch, repo_key, added_at, payload)"
                     " VALUES (?, ?, 'b', NULL, '2026-01-01', '{}')", ("k", str(tmp_path)))
    monkeypatch.setattr(hh.store, "record_harness_run", lambda *a: None)
    monkeypatch.setattr(hh.store, "clear_harness_run", lambda *a: None)
    judge_calls = []
    main_calls = []

    def _write(target, text):
        target.write_text(json.dumps({"message": {"role": "assistant", "content":
                          [{"type": "text", "text": text}]}}) + "\n")

    def launch(name, prompt, workdir, no_tty, extra_args=None, **kwargs):
        if "--resume" in extra_args:
            _write(Path(extra_args[extra_args.index("--resume") + 1]), cont_text)
            return cont_exit
        directory = extra_args[extra_args.index("--session-dir") + 1]
        if "workagent-judge-" in directory:
            judge_calls.append(prompt)
            _write(Path(directory) / "judge.jsonl", "ok\nJOB_DONE")
            return 0
        main_calls.append(prompt)
        _write(Path(directory) / "minted.jsonl", "work in progress")
        return 0

    monkeypatch.setattr(backend, "launch", launch)
    return db, judge_calls, main_calls, hh


def test_dirty_continuation_pairs_db_rows(monkeypatch, tmp_path, isolated_config):
    from workagent import cli_validate as cv, store_sqlite as sq
    db, judge_calls, main_calls, hh = _headless_fake(
        monkeypatch, tmp_path, isolated_config, "committed\nJOB_DONE", 0)
    states = [{"dirty": True, "porcelain": " M a.txt"},
              {"dirty": False, "porcelain": ""}]
    monkeypatch.setattr(cv, "dirty_gate", lambda wt, br: states.pop(0))
    monkeypatch.setattr(cv, "run_deterministic_gates",
                        lambda wt, code, tx, exp: {"passed": True, "checks": {},
                                                  "reasons": []})
    result = {"command": "start", "branch": "b", "key": "k"}
    hh._run_harness("omp", "do it", str(tmp_path), str(tmp_path), True, True,
                    result, True, run_key="k")
    rows = sorted((r for r in sq.list_runs(db) if r["validation"]),
                  key=lambda r: r["id"])
    assert len(main_calls) == 1 and len(judge_calls) == 0
    assert len(rows) == 1
    v_runs = rows[0]["validation"]["runs"]
    assert len(v_runs) == 2
    assert v_runs[0]["output"].endswith("work in progress")
    assert v_runs[1]["output"].endswith("committed\nJOB_DONE")
    assert v_runs[0]["trace"]["phase"] == "dirty-gate"
    assert v_runs[1]["trace"]["phase"] == "judge-skipped"
    assert v_runs[1]["trace"]["terminal"] == "JOB_DONE"
    assert rows[0]["exit_code"] == 0


def test_crashed_continuation_never_judges_db(monkeypatch, tmp_path, isolated_config):
    from workagent import cli_validate as cv, errors, store_sqlite as sq
    import pytest
    db, judge_calls, main_calls, hh = _headless_fake(
        monkeypatch, tmp_path, isolated_config, "crashed\nJOB_DONE", 1)
    monkeypatch.setattr(cv, "dirty_gate",
                        lambda wt, br: {"dirty": True, "porcelain": " M a.txt"})
    result = {"command": "start", "branch": "b", "key": "k"}
    with pytest.raises(errors.HarnessError) as exc:
        hh._run_harness("omp", "do it", str(tmp_path), str(tmp_path), True, True,
                        result, True, run_key="k")
    assert exc.value.exit_code == 1
    assert judge_calls == []
    rows = sorted((r for r in sq.list_runs(db) if r["validation"]),
                  key=lambda r: r["id"])
    assert len(rows) == 1
    v_runs = rows[0]["validation"]["runs"]
    assert v_runs and v_runs[-1]["trace"]["terminal"] == "MAX_RETRIES_EXCEEDED"
    assert all(r["trace"]["phase"] != "judge" for r in v_runs)
    assert rows[0]["exit_code"] == 1

def _git_seq(monkeypatch, mapping):
    """Stub cv._git by (args-tuple-prefix) -> (code, out)."""
    from workagent import cli_validate as cv

    def _fake(*args, cwd=""):
        for prefix, result in mapping.items():
            if tuple(args[:len(prefix)]) == prefix:
                return result
        raise AssertionError(f"unexpected git call: {args}")

    monkeypatch.setattr(cv, "_git", _fake)


def test_diff_gate_passes_on_unpushed_commits(tmp_path, monkeypatch):
    """Finding 1: committed-but-unpushed work must pass the diff sub-gate.

    The full gate still fails on `pushed` until the push lands (by design:
    the harness retries after pushing); what must not happen is the diff
    gate ALSO failing on the empty working tree."""
    from workagent import cli_validate as cv
    _git_seq(monkeypatch, {
        ("rev-parse", "HEAD"): (0, "aaa"),
        ("rev-parse", "@{u}"): (0, "bbb"),
        ("rev-list", "--count", "@{u}..HEAD"): (0, "2"),
        ("diff", "--stat", "HEAD"): (0, ""),
    })
    res = cv.run_deterministic_gates(str(tmp_path), 0, "did work", True)
    assert res["checks"]["diff"]["ok"] is True
    # Only the pushed gate blocks, naming the unpushed commits.
    assert res["reasons"] == ["not pushed: ahead of upstream by 2 (unpushed)"]


def test_diff_gate_passes_on_uncommitted_changes(tmp_path, monkeypatch):
    """Finding 1: uncommitted changes still pass when nothing is pushed."""
    from workagent import cli_validate as cv
    _git_seq(monkeypatch, {
        ("rev-parse", "HEAD"): (0, "aaa"),
        ("rev-parse", "@{u}"): (0, "aaa"),
        ("rev-list", "--count", "@{u}..HEAD"): (0, "0"),
        ("diff", "--stat", "HEAD"): (0, " f.txt | 1 +"),
    })
    res = cv.run_deterministic_gates(str(tmp_path), 0, "did work", True)
    assert res["passed"] is True


def test_diff_gate_passes_when_pushed_clean(tmp_path, monkeypatch):
    """Pushed+clean is delivered work: diff passes, whole gate passes."""
    from workagent import cli_validate as cv
    _git_seq(monkeypatch, {
        ("rev-parse", "HEAD"): (0, "aaa"),
        ("rev-parse", "@{u}"): (0, "aaa"),
        ("rev-list", "--count", "@{u}..HEAD"): (0, "0"),
        ("diff", "--stat", "HEAD"): (0, ""),
    })
    res = cv.run_deterministic_gates(str(tmp_path), 0, "did work", True)
    assert res["passed"] is True
    assert res["checks"]["diff"]["ok"] is True


def test_behind_upstream_reports_not_pushed(tmp_path, monkeypatch):
    """Finding 2: behind-upstream must fail the pushed gate distinctly."""
    from workagent import cli_validate as cv
    _git_seq(monkeypatch, {
        ("rev-parse", "HEAD"): (0, "aaa"),
        ("rev-parse", "@{u}"): (0, "bbb"),
        ("rev-list", "--count", "@{u}..HEAD"): (0, "0"),
        ("diff", "--stat", "HEAD"): (0, ""),
    })
    ok, detail = cv._branch_pushed(str(tmp_path))
    assert ok is False and detail == "behind upstream"
    res = cv.run_deterministic_gates(str(tmp_path), 0, "summary", False)
    assert res["passed"] is False
    assert "behind upstream" in res["reasons"][0]


def test_ahead_upstream_reports_unpushed(tmp_path, monkeypatch):
    """Finding 2: ahead-of-upstream reports the unpushed count."""
    from workagent import cli_validate as cv
    _git_seq(monkeypatch, {
        ("rev-parse", "HEAD"): (0, "aaa"),
        ("rev-parse", "@{u}"): (0, "bbb"),
        ("rev-list", "--count", "@{u}..HEAD"): (0, "3"),
        ("diff", "--stat", "HEAD"): (0, ""),
    })
    ok, detail = cv._branch_pushed(str(tmp_path))
    assert ok is False and "ahead of upstream by 3" in detail


def test_attempts_persist_across_calls(monkeypatch):
    """Finding 3: validation_attempts round-trips via the metadata seam."""
    from workagent import cli_validate as cv
    saved = {}
    monkeypatch.setattr(cv, "_attempt_store", lambda: (
        lambda db, rid, include_deleted_worktrees=False: {
            "metadata": {"validation_attempts": saved.get(rid, 0)}},
        lambda db, rid, patch: saved.update({rid: patch["validation_attempts"]})
        or patch))
    _pass_gates(monkeypatch)
    first = cv.validate_headless(
        worktree="/wt", branch="b", prompt="do it", session_type="sync",
        run_once=lambda p: {"exit_code": 0, "transcript": "broken"},
        run_judge=lambda p: "nope\nINCOMPLETE_OR_FAILED_JOB",
        max_retries=0, run_db="db", run_id=1)
    assert first["attempts"] == 1 and saved[1] == 1
    second = cv.validate_headless(
        worktree="/wt", branch="b", prompt="do it", session_type="sync",
        run_once=lambda p: {"exit_code": 0, "transcript": "fixed\nJOB_DONE"},
        run_judge=lambda p: "ok\nJOB_DONE",
        max_retries=3, run_db="db", run_id=1)
    # Prior counter (1) is preserved: the resumed loop continues at 2.
    assert second["attempts"] == 2 and saved[1] == 2


def test_suffix_carries_intentional_token():
    """Finding 4: headless prompts know the INTENTIONAL verdict token."""
    from workagent import backend
    assert "INTENTIONALLY_UNCOMMITTED_CHANGES" in backend.VERDICT_SUFFIX
    assert "WAITING_USER_RESPONSE" in backend.VERDICT_SUFFIX


def _tool_jsonl(path, results):
    import json
    lines = []
    for i, err in enumerate(results):
        content = [{"type": "text", "text": "error: boom"}] if err else [
            {"type": "text", "text": "ok"}]
        lines.append(json.dumps({"message": {"role": "toolResult",
            "toolCallId": f"c{i}", "content": content}}))
    # One unparseable line + one non-tool line: both must be skipped.
    lines += ["not json", json.dumps({"message": {"role": "assistant",
        "content": [{"type": "text", "text": "done"}]}})]
    path.write_text("\n".join(lines) + "\n")
    return str(path)


def test_error_rate_gate_trips_at_half(tmp_path, monkeypatch):
    """Finding 5: >=50% tool errors fail; empty toolResults pass."""
    from workagent import cli_validate as cv
    monkeypatch.setattr(cv, "_git", lambda *a, **k: (0, "aaa"))
    monkeypatch.setattr(cv, "_branch_pushed", lambda wt, branch="": (True, "in sync"))
    bad = _tool_jsonl(tmp_path / "bad.jsonl", [True, True, False, False])
    res = cv.run_deterministic_gates(
        str(tmp_path), 0, "summary", False, transcript_path=bad)
    assert res["passed"] is False
    assert any("tool error rate 2/4" in r for r in res["reasons"])
    good = _tool_jsonl(tmp_path / "good.jsonl", [True, False, False, False])
    res = cv.run_deterministic_gates(
        str(tmp_path), 0, "summary", False, transcript_path=good)
    assert res["passed"] is True
    empty = tmp_path / "empty.jsonl"
    empty.write_text("not json\n")
    res = cv.run_deterministic_gates(
        str(tmp_path), 0, "summary", False, transcript_path=str(empty))
    assert res["passed"] is True
    assert res["checks"]["tool_errors"]["detail"] == "no toolResults to score"


def test_skip_needs_exact_job_done(monkeypatch):
    """Cost-cap: tolerant mentions and INCOMPLETE never skip the judge."""
    from workagent import cli_validate as cv
    gates = {"passed": True, "checks": {"diff": {"detail": "pushed and clean; work delivered"}}}
    assert cv._judge_may_skip("JOB_DONE", "exact", gates, True) is True
    assert cv._judge_may_skip("JOB_DONE", "tolerant", gates, True) is False
    assert cv._judge_may_skip("INCOMPLETE_OR_FAILED_JOB", "exact", gates, True) is False
    assert cv._judge_may_skip(None, "none", gates, True) is False


def test_skip_needs_gates_and_no_upstream_bar(monkeypatch):
    """Cost-cap: failed gates or unverifiable no-upstream trees run the judge."""
    from workagent import cli_validate as cv
    failed = {"passed": False, "checks": {"diff": {"detail": "pushed and clean; work delivered"}}}
    assert cv._judge_may_skip("JOB_DONE", "exact", failed, True) is False
    no_upstream = {"passed": True, "checks": {"diff": {"detail": "no upstream; no uncommitted changes"}}}
    assert cv._judge_may_skip("JOB_DONE", "exact", no_upstream, True) is False
    # Non-code sessions have no diff bar: gates + exact token skip.
    assert cv._judge_may_skip("JOB_DONE", "exact", {"passed": True, "checks": {}}, False) is True


def test_skip_opt_out_forces_judge(monkeypatch):
    """WORKAGENT_ALWAYS_JUDGE=1 restores the old always-judge behavior."""
    from workagent import cli_validate as cv
    gates = {"passed": True, "checks": {"diff": {"detail": "pushed and clean; work delivered"}}}
    assert cv._judge_may_skip("JOB_DONE", "exact", gates, True) is True
    monkeypatch.setenv("WORKAGENT_ALWAYS_JUDGE", "1")
    assert cv._judge_may_skip("JOB_DONE", "exact", gates, True) is False


def test_skip_records_phase_and_saves_attempts(monkeypatch):
    """End-to-end: skip finishes JOB_DONE with phase judge-skipped."""
    from workagent import cli_validate as cv
    monkeypatch.setattr(cv, "dirty_gate", lambda wt, br: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(cv, "run_deterministic_gates",
                        lambda wt, code, tx, exp: {"passed": True, "checks": {},
                                                  "reasons": []})
    judge_calls = []
    res = cv.validate_headless(
        worktree="/wt", branch="feat/x", prompt="do it",
        session_type="sync", max_retries=3,
        run_once=lambda p: {"exit_code": 0, "transcript": "all good\nJOB_DONE"},
        run_judge=lambda p: (judge_calls.append(p) or "ok\nJOB_DONE"))
    assert res["verdict"] == "JOB_DONE" and res["attempts"] == 1
    assert judge_calls == []
    assert res["runs"][0]["trace"]["phase"] == "judge-skipped"
    assert res["runs"][0]["trace"]["terminal"] == "JOB_DONE"


def test_fence_parse_needs_opener_and_last_line():
    """Bot 1: stray closer is not a fence; paired fence uses last line."""
    from workagent import cli_validate as cv
    assert cv.parse_verdict("```\nsome text\nJOB_DONE\n```") == ("JOB_DONE", "exact")
    assert cv.parse_verdict("output\nJOB_DONE\n'''") == (None, "none")
    assert cv.parse_verdict("```\nJOB_DONE\nINCOMPLETE_OR_FAILED_JOB\n```") == (
        "INCOMPLETE_OR_FAILED_JOB", "exact")


def test_verdict_scans_full_text_with_tail_summary(monkeypatch):
    """Bot 2: full-tail scan for verdict, 4000-char summary for display."""
    from workagent import cli_validate as cv
    transcript = "JOB_DONE\n" + ("x\n" * 2000) + "WAITING_USER_RESPONSE"
    token, mode = cv.parse_verdict(transcript[-4000:])
    assert (token, mode) == ("WAITING_USER_RESPONSE", "exact")


def test_branch_pushed_falls_back_to_remote_tip(monkeypatch):
    """Bot 3: no-upstream `@{u}` compares against origin/<branch>."""
    from workagent import cli_validate as cv

    def fake_git(*args, cwd=""):
        if args[:2] == ("rev-parse", "HEAD"):
            return 0, "abc123\n"
        if args[:3] == ("rev-parse", "--verify", "refs/remotes/origin/mybranch"):
            return 0, "def456\n"
        if args[:2] == ("rev-parse", "@{u}"):
            return 128, "fatal: no upstream"
        if args[:2] == ("rev-list", "--count"):
            if args[2].startswith("@{u}"):
                return 128, "fatal: no upstream"
            if args[2] == "origin/mybranch..HEAD":
                return 0, "2\n"
            raise AssertionError(args)
        if args[:3] == ("ls-remote", "origin", "refs/heads/mybranch"):
            return 1, ""
        raise AssertionError(args)

    monkeypatch.setattr(cv, "_git", fake_git)
    ok, detail = cv._branch_pushed("/wt", "mybranch")
    assert ok is False and "ahead" in detail


def test_tool_error_scope_is_per_attempt(tmp_path, monkeypatch):
    """Bot 6: same-transcript resume scores only lines since attempt start."""
    import json
    from workagent import cli_validate as cv
    path = tmp_path / "t.jsonl"
    bad = {"message": {"role": "assistant",
                       "content": [{"type": "toolResult", "isError": True}]}}
    good = {"message": {"role": "assistant",
                        "content": [{"type": "toolResult",
                                     "text": "ok"}]}}
    path.write_text("\n".join(json.dumps(bad) for _ in range(4)) + "\n")
    monkeypatch.setattr(cv, "_git", lambda *a, **k: (0, "aaa"))
    monkeypatch.setattr(cv, "_branch_pushed", lambda wt, branch="": (True, "in sync"))
    failing = cv.run_deterministic_gates(
        str(tmp_path), 0, "summary", False, transcript_path=str(path),
        tool_since_line=0)
    assert failing["passed"] is False
    with path.open("a") as fh:
        fh.write("\n".join(json.dumps(good) for _ in range(4)) + "\n")
    attempt_only = cv.run_deterministic_gates(
        str(tmp_path), 0, "summary", False, transcript_path=str(path),
        tool_since_line=4)
    assert attempt_only["passed"] is True


def test_git_status_error_fails_gates(monkeypatch):
    """Bot 7: git status failure is a failed check, not clean/dirty."""
    from workagent import cli_validate as cv
    monkeypatch.setattr(cv, "_git", lambda *a, **k: (128, "fatal: not a repo"))
    gates = cv.run_deterministic_gates("/wt", 0, "tail", True,
                                       transcript_path=None)
    assert gates["passed"] is False
    assert any("git error" in r for r in gates["reasons"])
    gate = cv.dirty_gate("/wt", "b")
    assert gate.get("error")


def test_skip_bar_for_review_and_clean_sync():
    """Issue #288: exact JOB_DONE with passing gates skips the judge for review, start, and fix_comments."""
    from workagent import cli_validate as cv
    delivered = {"passed": True, "checks": {
        "pushed": {"detail": "in sync"},
        "diff": {"detail": "pushed and clean; work delivered"}}}
    assert cv._judge_may_skip("JOB_DONE", "exact", delivered, False,
                              "review") is True
    assert cv._judge_may_skip("JOB_DONE", "exact", delivered, True,
                              "start") is True
    delivered_origin = {"passed": True, "checks": {
        "pushed": {"detail": "in sync with origin/feat/x"},
        "diff": {"detail": "pushed and clean; work delivered"}}}
    assert cv._judge_may_skip("JOB_DONE", "exact", delivered_origin, True,
                              "fix_comments") is True


def test_max_retries_defaults_and_precedence(monkeypatch, isolated_config):
    """Retry cap: explicit kwarg > env > config > default 3."""
    from workagent import cli_validate as cv
    monkeypatch.delenv("WORKAGENT_MAX_RETRIES", raising=False)
    assert cv._resolve_max_retries(None) == cv.DEFAULT_MAX_RETRIES == 3
    assert cv._resolve_max_retries(0) == 0
    assert cv._resolve_max_retries(7) == 7
    # Env beats config; explicit beats env.
    monkeypatch.setenv("WORKAGENT_MAX_RETRIES", "5")
    assert cv._resolve_max_retries(None) == 5
    assert cv._resolve_max_retries(2) == 2
    # Garbage falls through to the next source, never crashes.
    monkeypatch.setenv("WORKAGENT_MAX_RETRIES", "abc")
    assert cv._resolve_max_retries(None) == cv.DEFAULT_MAX_RETRIES
    monkeypatch.setenv("WORKAGENT_MAX_RETRIES", "-4")
    assert cv._resolve_max_retries(None) == cv.DEFAULT_MAX_RETRIES


def test_max_retries_config_key(monkeypatch, isolated_config):
    """validation.max_retries in config.json is honoured without env."""
    import json
    from workagent import cli_validate as cv, store
    monkeypatch.delenv("WORKAGENT_MAX_RETRIES", raising=False)
    cfg_path = store.config_dir() / "config.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg = json.loads(cfg_path.read_text()) if cfg_path.exists() else {}
    cfg["validation"] = {"max_retries": 1}
    cfg_path.write_text(json.dumps(cfg))
    assert cv._resolve_max_retries(None) == 1


def test_retry_cap_controls_loop(monkeypatch, isolated_config):
    """A configured cap 0 fails on the first attempt; 6 allows six."""
    from workagent import cli_validate as cv
    monkeypatch.setattr(cv, "dirty_gate", lambda wt, br: {"dirty": False, "porcelain": ""})
    monkeypatch.setenv("WORKAGENT_MAX_RETRIES", "0")
    calls = []

    def run_once(prompt):
        calls.append(prompt)
        return {"exit_code": 1, "transcript": "boom"}

    res = cv.validate_headless(
        worktree="/wt", branch="feat/x", prompt="do it", session_type="sync",
        run_once=run_once, run_judge=lambda p: "ok\nJOB_DONE")
    assert res["verdict"] == "MAX_RETRIES_EXCEEDED"
    assert len(calls) == 1

    monkeypatch.setenv("WORKAGENT_MAX_RETRIES", "6")
    calls.clear()
    res = cv.validate_headless(
        worktree="/wt", branch="feat/x", prompt="do it", session_type="sync",
        run_once=run_once, run_judge=lambda p: "ok\nJOB_DONE")
    assert res["verdict"] == "MAX_RETRIES_EXCEEDED"
    assert len(calls) == 7


def test_validate_headless_uses_harness_tool_error_rate(monkeypatch):
    from workagent import cli_validate as cv

    class FakeHarness:
        def tool_error_rate(self, path, since_line=0):
            return (5, 5)  # 100% error rate

    monkeypatch.setattr("workagent.backend.get_harness", lambda name: FakeHarness())
    monkeypatch.setattr(cv, "_branch_pushed", lambda *a, **k: (True, "ok"))
    monkeypatch.setattr(cv, "_git_diff_stat", lambda *a, **k: "1 file changed")
    res = cv.run_deterministic_gates("/tmp", 0, "summary", True,
                                     transcript_path="/tmp/t.jsonl",
                                     harness_name="agy")
    assert res["passed"] is False
    assert any("tool error rate" in r for r in res["reasons"])


def test_intentional_skips_judge_for_action_session(monkeypatch):
    """Issue #162: INTENTIONALLY_UNCOMMITTED_CHANGES on a non-start
    session (e.g. flow action step) skips the judge but still runs the
    deterministic gates first — no judge spent."""
    from workagent import cli_validate as cv
    gates_calls = []
    monkeypatch.setattr(cv, "dirty_gate",
                        lambda wt, br: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(cv, "run_deterministic_gates",
                        lambda *a, **k: (gates_calls.append(True),
                                         {"passed": True, "checks": {},
                                          "reasons": []})[1])
    res = cv.validate_headless(
        worktree="/wt", branch="feat/x", prompt="do it",
        session_type="action",
        run_once=lambda p: {"exit_code": 0,
                            "transcript": "left uncommitted on purpose\nINTENTIONALLY_UNCOMMITTED_CHANGES"},
        run_judge=lambda p: (_ for _ in ()).throw(AssertionError("judge must not run")))
    assert res["verdict"] == "INTENTIONALLY_UNCOMMITTED_CHANGES" and res["attempts"] == 1
    assert gates_calls, "deterministic gates must run before the judge skip"
    assert res["runs"][0]["trace"]["phase"] == "judge-skipped"


def test_intentional_action_session_failing_gates_retries(monkeypatch):
    """Issue #162: a failing tool-error-rate gate still retries even when
    the harness self-attests INTENTIONALLY_UNCOMMITTED_CHANGES."""
    from workagent import cli_validate as cv
    monkeypatch.setattr(cv, "dirty_gate",
                        lambda wt, br: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(cv, "run_deterministic_gates",
                        lambda *a, **k: {"passed": False, "checks": {},
                                         "reasons": ["tool error rate 80%"]})
    calls = {"judge": 0}
    def _run_once(prompt):
        calls["n"] = calls.get("n", 0) + 1
        if calls["n"] == 1:
            return {"exit_code": 0,
                    "transcript": "left uncommitted on purpose\nINTENTIONALLY_UNCOMMITTED_CHANGES"}
        return {"exit_code": 0, "transcript": "fixed\nJOB_DONE"}
    def _judge(prompt):
        calls["judge"] += 1
        return "looks complete\nJOB_DONE"
    res = cv.validate_headless(
        worktree="/wt", branch="feat/x", prompt="do it",
        session_type="action", max_retries=3,
        run_once=_run_once, run_judge=_judge)
    assert calls.get("n", 0) >= 2, "failing gates must trigger a retry"
    assert res["runs"][0]["trace"]["phase"] == "gates"


def test_intentional_skips_judge_when_gates_pass(monkeypatch):
    """Issue #162: exact INTENTIONALLY_UNCOMMITTED_CHANGES with passing
    gates skips the LLM judge (judge-skipped, verdict preserved)."""
    from workagent import cli_validate as cv
    gates = {"passed": True, "checks": {}, "reasons": []}
    assert cv._judge_may_skip("INTENTIONALLY_UNCOMMITTED_CHANGES", "exact",
                              gates, False) is True
    assert cv._judge_may_skip("INTENTIONALLY_UNCOMMITTED_CHANGES", "tolerant",
                              gates, False) is False


def test_diff_gate_passes_when_pushed_to_origin_without_upstream(tmp_path, monkeypatch):
    """Issue #217: when @{u} is unset but _branch_pushed verifies HEAD matches
    origin/<branch> (e.g. via ls-remote after git push origin <branch>), the
    diff gate must treat the clean tree as delivered work instead of failing
    with 'expected code changes but none found'."""
    from workagent import cli_validate as cv
    _git_seq(monkeypatch, {
        ("rev-parse", "HEAD"): (0, "9eed84d"),
        ("rev-parse", "@{u}"): (128, "fatal: no upstream"),
        ("ls-remote", "origin", "refs/heads/feat/IPG-1083"): (
            0, "9eed84d\trefs/heads/feat/IPG-1083"),
        ("diff", "--stat", "HEAD"): (0, ""),
    })
    res = cv.run_deterministic_gates(
        str(tmp_path), 0, "fixed comments\nJOB_DONE", True,
        branch="feat/IPG-1083")
    assert res["passed"] is True, res["reasons"]
    assert res["checks"]["pushed"] == {
        "ok": True, "detail": "in sync with origin/feat/IPG-1083"}
    assert res["checks"]["diff"] == {
        "ok": True, "detail": "pushed and clean; work delivered"}


def test_diff_gate_passes_on_unpushed_commits_without_upstream(tmp_path, monkeypatch):
    """Issue #217: when @{u} is unset and HEAD is ahead of origin/<branch>,
    the diff gate must recognise the unpushed commits so only the pushed gate
    blocks."""
    from workagent import cli_validate as cv
    _git_seq(monkeypatch, {
        ("rev-parse", "HEAD"): (0, "9eed84d"),
        ("rev-parse", "@{u}"): (128, "fatal: no upstream"),
        ("ls-remote", "origin", "refs/heads/feat/x"): (0, "1111111\trefs/heads/feat/x"),
        ("rev-list", "--count", "@{u}..HEAD"): (128, "fatal: no upstream"),
        ("rev-list", "--count", "origin/feat/x..HEAD"): (0, "2"),
        ("diff", "--stat", "HEAD"): (0, ""),
    })
    res = cv.run_deterministic_gates(
        str(tmp_path), 0, "committed locally\nJOB_DONE", True,
        branch="feat/x")
    assert res["checks"]["diff"]["ok"] is True
    assert res["reasons"] == ["not pushed: ahead of origin/feat/x by 2 (unpushed)"]


def test_diff_gate_still_fails_when_never_pushed_and_clean(tmp_path, monkeypatch):
    """Issue #217: a clean branch with neither @{u} nor origin/<branch> still
    fails the diff gate because nothing verifiable was delivered."""
    from workagent import cli_validate as cv
    _git_seq(monkeypatch, {
        ("rev-parse", "HEAD"): (0, "9eed84d"),
        ("rev-parse", "@{u}"): (128, "fatal: no upstream"),
        ("ls-remote", "origin", "refs/heads/feat/new"): (0, ""),
        ("rev-parse", "--verify", "refs/remotes/origin/feat/new"): (128, "fatal"),
        ("status", "--porcelain"): (0, ""),
        ("rev-list", "--count", "@{u}..HEAD"): (128, "fatal: no upstream"),
        ("rev-list", "--count", "origin/feat/new..HEAD"): (128, "fatal"),
        ("diff", "--stat", "HEAD"): (0, ""),
    })
    res = cv.run_deterministic_gates(
        str(tmp_path), 0, "done\nJOB_DONE", True, branch="feat/new")
    assert res["passed"] is False
    assert res["checks"]["diff"]["ok"] is False
    assert "no upstream" in res["checks"]["diff"]["detail"]


def test_fix_comments_pushed_without_upstream_does_not_retry(tmp_path, monkeypatch):
    """Issue #217 end-to-end: validate_headless on fix_comments finishes in 1
    attempt (no 4x MAX_RETRIES_EXCEEDED loop) when pushed to origin/<branch>
    without @{u} configured."""
    from workagent import cli_validate as cv
    _git_seq(monkeypatch, {
        ("status", "--porcelain"): (0, ""),
        ("rev-parse", "HEAD"): (0, "9eed84d"),
        ("rev-parse", "@{u}"): (128, "fatal: no upstream"),
        ("ls-remote", "origin", "refs/heads/feat/IPG-1083"): (
            0, "9eed84d\trefs/heads/feat/IPG-1083"),
        ("diff", "--stat", "HEAD"): (0, ""),
    })
    run_calls = []
    judge_calls = []
    res = cv.validate_headless(
        worktree=str(tmp_path), branch="feat/IPG-1083",
        prompt="Fix all open review comments",
        session_type="fix_comments",
        run_once=lambda p: (run_calls.append(p) or {
            "exit_code": 0, "transcript": "Committed and pushed 9eed84d\nJOB_DONE"}),
        run_judge=lambda p: (judge_calls.append(p) or "Verified\nJOB_DONE"))
    assert res["verdict"] == "JOB_DONE"
    assert res["attempts"] == 1
    assert len(run_calls) == 1
    assert len(judge_calls) == 0
    assert res["runs"][0]["trace"]["phase"] == "judge-skipped"


def test_real_git_push_without_upstream_passes_gates(tmp_path):
    """Issue #217 integration: real git repo + bare origin where a feature
    branch is pushed via `git push origin <branch>` (no `-u` / no `@{u}`)."""
    import subprocess
    from workagent import cli_validate as cv

    origin = tmp_path / "origin.git"
    wt = tmp_path / "wt"
    subprocess.run(["git", "init", "--bare", str(origin)], check=True, capture_output=True)
    subprocess.run(["git", "clone", str(origin), str(wt)], check=True, capture_output=True)
    for cfg in (["user.email", "t@example.com"], ["user.name", "Test"]):
        subprocess.run(["git", "-C", str(wt), "config", *cfg], check=True, capture_output=True)
    (wt / "a.txt").write_text("base\n")
    subprocess.run(["git", "-C", str(wt), "add", "a.txt"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(wt), "commit", "-m", "init"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(wt), "checkout", "-b", "feat/no-u"], check=True, capture_output=True)
    (wt / "a.txt").write_text("fixed\n")
    subprocess.run(["git", "-C", str(wt), "commit", "-am", "fix"], check=True, capture_output=True)
    # Push WITHOUT -u so @{u} is unset while origin/feat/no-u matches HEAD.
    subprocess.run(["git", "-C", str(wt), "push", "origin", "feat/no-u"], check=True, capture_output=True)

    res = cv.run_deterministic_gates(
        str(wt), 0, "Committed and pushed\nJOB_DONE", True, branch="feat/no-u")
    assert res["passed"] is True, res["reasons"]
    assert res["checks"]["pushed"]["ok"] is True
    assert res["checks"]["diff"] == {
        "ok": True, "detail": "pushed and clean; work delivered"}


def test_harness_need_judgment_defaults():
    """Issue #223: Agy skips judgment, OMP requires judgment."""
    from workagent.acp_harness import OmpAcpHarness
    from workagent.agy_harness import AgyAcpHarness
    assert AgyAcpHarness().need_judgment() is False
    assert OmpAcpHarness().need_judgment() is True


def test_validate_headless_ignores_judge_when_harness_disables_it(monkeypatch):
    """Issue #223: agy (need_judgment=False) never invokes run_judge."""
    from workagent import cli_validate as cv
    monkeypatch.setenv("WORKAGENT_ALWAYS_JUDGE", "1")
    monkeypatch.setattr(cv, "dirty_gate", lambda *a, **k: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(cv, "run_deterministic_gates",
                        lambda *a, **k: {"passed": True, "checks": {}, "reasons": []})
    judge_calls = []
    res = cv.validate_headless(
        worktree="/wt", branch="feat/x", prompt="review this",
        session_type="review",
        run_once=lambda p: {"exit_code": 0, "transcript": "done"},
        run_judge=lambda p: (judge_calls.append(p) or "JOB_DONE"),
        harness_name="agy")
    assert res["verdict"] == "JOB_DONE"
    assert judge_calls == []
    assert res["runs"][0]["trace"]["phase"] == "judge-skipped"


def test_validate_headless_runs_judge_for_omp(monkeypatch):
    """Issue #223: omp (need_judgment=True) invokes run_judge when no verdict token is emitted."""
    from workagent import cli_validate as cv
    monkeypatch.setattr(cv, "dirty_gate", lambda *a, **k: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(cv, "run_deterministic_gates",
                        lambda *a, **k: {"passed": True, "checks": {}, "reasons": []})
    judge_calls = []
    res = cv.validate_headless(
        worktree="/wt", branch="feat/x", prompt="review this",
        session_type="review",
        run_once=lambda p: {"exit_code": 0, "transcript": "done"},
        run_judge=lambda p: (judge_calls.append(p) or "ok\nJOB_DONE"),
        harness_name="omp")
    assert res["verdict"] == "JOB_DONE"
    assert len(judge_calls) == 1
    assert res["runs"][0]["trace"]["phase"] == "judge"


def test_validate_headless_no_judge_retries_on_incomplete(monkeypatch):
    """Issue #223: when need_judgment=False, INCOMPLETE_OR_FAILED_JOB retries without judge."""
    from workagent import cli_validate as cv
    monkeypatch.setattr(cv, "dirty_gate", lambda *a, **k: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(cv, "run_deterministic_gates",
                        lambda *a, **k: {"passed": True, "checks": {}, "reasons": []})
    attempts = []
    judge_calls = []

    def run_once(p):
        attempts.append(p)
        if len(attempts) == 1:
            return {"exit_code": 0, "transcript": "not done\nINCOMPLETE_OR_FAILED_JOB"}
        return {"exit_code": 0, "transcript": "fixed\nJOB_DONE"}

    res = cv.validate_headless(
        worktree="/wt", branch="feat/x", prompt="do it",
        session_type="sync", run_once=run_once,
        run_judge=lambda p: (judge_calls.append(p) or "JOB_DONE"),
        harness_name="agy")
    assert res["verdict"] == "JOB_DONE"
    assert len(attempts) == 2
    assert judge_calls == []


def test_run_harness_passes_none_run_judge_when_need_judgment_false(isolated_config, tmp_path, monkeypatch):
    """Issue #223: cli_harness._run_harness passes run_judge=None when need_judgment() is False."""
    from workagent import cli_harness, cli_validate, backend
    seen = {}

    class _FakeAgy:
        name = "agy"
        watches_headless = False

        def need_judgment(self):
            return False

        def command_argv(self, *a, **k):
            return ["agy-guard", "-p=hi"]

        def session_file_flag(self, *a, **k):
            return []

        def extract_last_assistant_text(self, *a, **k):
            return "JOB_DONE"

    monkeypatch.setattr(backend, "get_harness", lambda name=None: _FakeAgy())
    monkeypatch.setattr(cli_validate, "validate_headless",
                        lambda **kw: (seen.update(kw), {"verdict": "JOB_DONE", "runs": []})[1])
    cli_harness._run_harness("agy", "hi", str(tmp_path), str(tmp_path),
                             no_tty=True, launch=True, result={},
                             json_output=False, run_mode="headless")
    assert seen["run_judge"] is None


def test_run_harness_skips_verdict_suffix_when_need_judgment_false(isolated_config, tmp_path, monkeypatch):
    """Issue #225: _run_harness omits VERDICT_SUFFIX when need_judgment() is False."""
    from workagent import cli_harness, cli_validate, backend
    seen = {}

    class _FakeAgy:
        name = "agy"
        watches_headless = False

        def need_judgment(self):
            return False

        def command_argv(self, prompt, *a, **k):
            seen["cmd_prompt"] = prompt
            return ["agy-guard", f"-p={prompt}"]

        def session_file_flag(self, *a, **k):
            return []

        def extract_last_assistant_text(self, *a, **k):
            return "done"

    monkeypatch.setattr(backend, "get_harness", lambda name=None: _FakeAgy())
    monkeypatch.setattr(cli_validate, "validate_headless",
                        lambda **kw: (seen.update(kw), {"verdict": "JOB_DONE", "runs": []})[1])
    cli_harness._run_harness("agy", "Fix the bug", str(tmp_path), str(tmp_path),
                             no_tty=True, launch=True, result={},
                             json_output=False, run_mode="headless")
    assert seen["prompt"] == "Fix the bug"
    assert backend.VERDICT_SUFFIX.strip() not in seen["prompt"]
    assert "JOB_DONE" not in seen["cmd_prompt"]


def test_run_harness_acp_skips_verdict_suffix_when_need_judgment_false(isolated_config, tmp_path, monkeypatch):
    """Issue #225: _run_harness(acp=True, no_tty=True) omits VERDICT_SUFFIX when need_judgment() is False."""
    from workagent import cli_harness, cli_validate, backend
    seen = {}
    h = backend.get_harness("agy")

    def fake_launch_acp(prompt, workdir, **kw):
        seen["acp_prompt"] = prompt
        return 0

    monkeypatch.setattr(h, "launch_acp", fake_launch_acp)
    monkeypatch.setattr(cli_validate, "validate_headless",
                        lambda **kw: (seen.update(kw),
                                      {"verdict": "JOB_DONE", "attempts": 1,
                                       "runs": [kw["run_once"](kw["prompt"])]})[1])
    cli_harness._run_harness("agy", "Fix bug", str(tmp_path), str(tmp_path),
                             no_tty=True, launch=False,
                             result={"command": "start", "branch": "feat/225", "key": "github:o/r#225"},
                             json_output=True, acp=True)
    assert seen["acp_prompt"] == "Fix bug"
    assert backend.VERDICT_SUFFIX.strip() not in seen["acp_prompt"]


def test_continue_prompt_gates_verdict_instructions():
    """Issue #225: continue_prompt omits verdict-token instructions when need_judgment=False."""
    from workagent import cli_validate as cv
    with_judge = cv.continue_prompt(" M foo.py", "feat/x")
    assert "INTENTIONALLY_UNCOMMITTED_CHANGES" in with_judge
    assert "JOB_DONE" in with_judge

    without_judge = cv.continue_prompt(" M foo.py", "feat/x", need_judgment=False)
    assert "M foo.py" in without_judge
    assert "origin/feat/x" in without_judge
    assert "INTENTIONALLY_UNCOMMITTED_CHANGES" not in without_judge
    assert "JOB_DONE" not in without_judge


def test_validate_headless_retry_prompts_omit_verdict_when_no_judgment(monkeypatch):
    """Issue #225: validate_headless retry/dirty prompts omit JOB_DONE/INTENTIONALLY_UNCOMMITTED_CHANGES when need_judgment=False."""
    from workagent import cli_validate as cv

    # 1. Dirty worktree continuation prompt
    dirty_calls = iter([{"dirty": True, "porcelain": " M a.py"}, {"dirty": False, "porcelain": ""}])
    monkeypatch.setattr(cv, "dirty_gate", lambda *a, **k: next(dirty_calls))
    monkeypatch.setattr(cv, "run_deterministic_gates",
                        lambda *a, **k: {"passed": True, "checks": {}, "reasons": []})
    prompts_dirty = []
    res = cv.validate_headless(
        worktree="/wt", branch="feat/x", prompt="do work",
        session_type="start",
        run_once=lambda p: (prompts_dirty.append(p), {"exit_code": 0, "transcript": "ok"})[1],
        run_judge=None,
        harness_name="agy")
    assert res["verdict"] == "JOB_DONE"
    assert len(prompts_dirty) == 2
    assert "JOB_DONE" not in prompts_dirty[1]
    assert "INTENTIONALLY_UNCOMMITTED_CHANGES" not in prompts_dirty[1]

    # 2. Non-zero exit code + deterministic gate failure retry prompts
    monkeypatch.setattr(cv, "dirty_gate", lambda *a, **k: {"dirty": False, "porcelain": ""})
    gate_results = iter([
        {"passed": False, "checks": {}, "reasons": ["tests failed"]},
        {"passed": True, "checks": {}, "reasons": []},
    ])
    monkeypatch.setattr(cv, "run_deterministic_gates", lambda *a, **k: next(gate_results))
    prompts_retry = []

    def run_retry(p):
        prompts_retry.append(p)
        if len(prompts_retry) == 1:
            return {"exit_code": 1, "transcript": "boom"}
        return {"exit_code": 0, "transcript": "ok"}

    res2 = cv.validate_headless(
        worktree="/wt", branch="feat/x", prompt="do work",
        session_type="start",
        run_once=run_retry,
        run_judge=None,
        harness_name="agy")
    assert res2["verdict"] == "JOB_DONE"
    assert len(prompts_retry) == 3
    assert "JOB_DONE" not in prompts_retry[1]
    assert "JOB_DONE" not in prompts_retry[2]


def _make_judge_log_harness(name: str, needs_judge: bool):
    class _FakeHarness:
        watches_headless = False
        judge_argv = ["--judge"]

        def __init__(self):
            self.name = name

        def need_judgment(self):
            return needs_judge

        def command_argv(self, prompt, *a, **k):
            return [name, "-p", prompt]

        def session_file_flag(self, path):
            return ["--session", path] if path else []

        def extract_last_assistant_text(self, path, max_chars=None):
            from pathlib import Path
            if path and Path(path).is_file():
                return Path(path).read_text(encoding="utf-8")
            return "all done\nJOB_DONE"

    return _FakeHarness()


def test_run_harness_omits_judge_logs_when_need_judgment_false(
    isolated_config, tmp_path, monkeypatch, capsys
):
    """When need_judgment() is False, no validation event or judge log block is emitted."""
    from pathlib import Path
    from workagent import backend, cli_harness, cli_validate as cv, store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    monkeypatch.setenv("WORKAGENT_ALWAYS_JUDGE", "1")
    monkeypatch.setattr(backend, "get_harness",
                        lambda name=None: _make_judge_log_harness("agy", False))
    monkeypatch.setattr(cv, "dirty_gate",
                        lambda *a, **k: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(cv, "run_deterministic_gates",
                        lambda *a, **k: {"passed": True, "checks": {}, "reasons": []})
    launch_calls = []

    def fake_launch(harness_name, prompt, cwd, no_tty, args, **kw):
        launch_calls.append(prompt)
        sf = kw.get("session_file")
        if sf:
            Path(sf).write_text("completed cleanly", encoding="utf-8")
        return 0

    monkeypatch.setattr(backend, "launch", fake_launch)
    result = {"command": "review", "branch": "feat/no-judge", "key": "github:o/r#1"}
    cli_harness._run_harness(
        "agy", "review this", str(tmp_path), str(tmp_path),
        no_tty=True, launch=True, result=result, json_output=True,
        run_key="github:o/r#1", run_mode="headless",
    )
    err = capsys.readouterr().err
    assert len(launch_calls) == 1
    assert "--- validation: judge ---" not in err
    assert "--- end validation: judge ---" not in err

    runs = sq.list_runs(db, include_deleted_worktrees=True)
    assert len(runs) == 1
    row = runs[0]
    assert row["exit_code"] == 0
    assert row["validation"]["verdict"] == "JOB_DONE"
    assert row["validation"]["runs"][0]["trace"]["phase"] == "judge-skipped"

    evs = sq.list_run_events(db, row["id"])
    assert not any(ev["kind"] == "validation" for ev in evs)
    assert not any("validation:" in ev["payload"] for ev in evs)


def test_run_harness_omits_judge_logs_when_judge_skipped(
    isolated_config, tmp_path, monkeypatch, capsys
):
    """When _judge_may_skip bypasses the judge, no validation event or judge log block is emitted."""
    from pathlib import Path
    from workagent import backend, cli_harness, cli_validate as cv, store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    monkeypatch.delenv("WORKAGENT_ALWAYS_JUDGE", raising=False)
    monkeypatch.setattr(backend, "get_harness",
                        lambda name=None: _make_judge_log_harness("omp", True))
    monkeypatch.setattr(cv, "dirty_gate",
                        lambda *a, **k: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(cv, "run_deterministic_gates",
                        lambda *a, **k: {"passed": True, "checks": {}, "reasons": []})
    launch_calls = []

    def fake_launch(harness_name, prompt, cwd, no_tty, args, **kw):
        launch_calls.append(prompt)
        sf = kw.get("session_file")
        if sf:
            Path(sf).write_text("synced\nJOB_DONE", encoding="utf-8")
        return 0

    monkeypatch.setattr(backend, "launch", fake_launch)
    result = {"command": "sync", "branch": "feat/skip-judge", "key": "github:o/r#2"}
    cli_harness._run_harness(
        "omp", "sync branch", str(tmp_path), str(tmp_path),
        no_tty=True, launch=True, result=result, json_output=True,
        run_key="github:o/r#2", run_mode="headless",
    )
    err = capsys.readouterr().err
    assert len(launch_calls) == 1
    assert "--- validation: judge ---" not in err
    assert "--- end validation: judge ---" not in err

    runs = sq.list_runs(db, include_deleted_worktrees=True)
    assert len(runs) == 1
    row = runs[0]
    assert row["exit_code"] == 0
    assert row["validation"]["verdict"] == "JOB_DONE"
    assert row["validation"]["runs"][0]["trace"]["phase"] == "judge-skipped"

    evs = sq.list_run_events(db, row["id"])
    assert not any(ev["kind"] == "validation" for ev in evs)
    assert not any("validation:" in ev["payload"] for ev in evs)


def test_run_harness_emits_judge_logs_when_judge_runs(
    isolated_config, tmp_path, monkeypatch, capsys
):
    """When run_judge actually executes, both judge log block and validation event are emitted."""
    from pathlib import Path
    from workagent import backend, cli_harness, cli_validate as cv, store_sqlite as sq

    db = sq.db_path()
    sq.init_db(db)
    monkeypatch.setattr(backend, "get_harness",
                        lambda name=None: _make_judge_log_harness("omp", True))
    monkeypatch.setattr(cv, "dirty_gate",
                        lambda *a, **k: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(cv, "run_deterministic_gates",
                        lambda *a, **k: {"passed": True, "checks": {}, "reasons": []})
    launch_calls = []

    def fake_launch(harness_name, prompt, cwd, no_tty, args, **kw):
        launch_calls.append(args)
        sf = kw.get("session_file")
        if sf:
            text = "looks good" if len(launch_calls) == 1 else "looks good\nJOB_DONE"
            Path(sf).write_text(text, encoding="utf-8")
        return 0

    monkeypatch.setattr(backend, "launch", fake_launch)
    result = {"command": "review", "branch": "feat/run-judge", "key": "github:o/r#3"}
    cli_harness._run_harness(
        "omp", "review this PR", str(tmp_path), str(tmp_path),
        no_tty=True, launch=True, result=result, json_output=True,
        run_key="github:o/r#3", run_mode="headless",
    )
    err = capsys.readouterr().err
    assert len(launch_calls) == 2
    assert "--- validation: judge ---" in err
    assert "--- end validation: judge ---" in err

    runs = sq.list_runs(db, include_deleted_worktrees=True)
    assert len(runs) == 1
    row = runs[0]
    assert row["exit_code"] == 0
    assert row["validation"]["verdict"] == "JOB_DONE"
    assert row["validation"]["runs"][0]["trace"]["phase"] == "judge"

    evs = sq.list_run_events(db, row["id"])
    val_evs = [ev for ev in evs if ev["kind"] == "validation"]
    assert len(val_evs) == 1
    assert val_evs[0]["stream"] == "system"
    assert val_evs[0]["payload"] == "validation: JOB_DONE (attempts=1)"


def test_issue_288_job_done_skips_judge_for_fix_comments_start_and_review(monkeypatch):
    """Issue #288: exact JOB_DONE with passing gates skips judge for fix_comments, start, and review."""
    from workagent import cli_validate as cv
    monkeypatch.delenv("WORKAGENT_ALWAYS_JUDGE", raising=False)
    monkeypatch.setattr(cv, "dirty_gate", lambda *a, **k: {"dirty": False, "porcelain": ""})
    delivered = {
        "passed": True,
        "checks": {
            "pushed": {"ok": True, "detail": "in sync with origin/feat/288"},
            "diff": {"ok": True, "detail": "pushed and clean; work delivered"},
        },
        "reasons": [],
    }
    monkeypatch.setattr(cv, "run_deterministic_gates", lambda *a, **k: delivered)

    for session_type in ("fix_comments", "start", "review"):
        judge_calls = []
        res = cv.validate_headless(
            worktree="/wt", branch="feat/288", prompt="do work",
            session_type=session_type,
            run_once=lambda p: {"exit_code": 0, "transcript": "all done\n\nJOB_DONE"},
            run_judge=lambda p: (judge_calls.append(p) or "ok\nJOB_DONE"),
            harness_name="omp",
        )
        assert res["verdict"] == "JOB_DONE", session_type
        assert res["attempts"] == 1, session_type
        assert judge_calls == [], f"judge must not run for {session_type}"
        assert res["runs"][0]["trace"]["phase"] == "judge-skipped", session_type


def test_issue_288_incomplete_token_retries_without_judge(monkeypatch):
    """Issue #288: exact INCOMPLETE_OR_FAILED_JOB retries directly without calling run_judge."""
    from workagent import cli_validate as cv
    monkeypatch.delenv("WORKAGENT_ALWAYS_JUDGE", raising=False)
    monkeypatch.setattr(cv, "dirty_gate", lambda *a, **k: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(cv, "run_deterministic_gates",
                        lambda *a, **k: {"passed": True, "checks": {}, "reasons": []})
    judge_calls = []
    attempts = []

    def run_once(prompt):
        attempts.append(prompt)
        if len(attempts) == 1:
            return {"exit_code": 0, "transcript": "still broken\nINCOMPLETE_OR_FAILED_JOB"}
        return {"exit_code": 0, "transcript": "fixed\nJOB_DONE"}

    res = cv.validate_headless(
        worktree="/wt", branch="feat/288", prompt="do work",
        session_type="fix_comments", max_retries=3,
        run_once=run_once,
        run_judge=lambda p: (judge_calls.append(p) or "ok\nJOB_DONE"),
        harness_name="omp",
    )
    assert res["verdict"] == "JOB_DONE"
    assert res["attempts"] == 2
    assert judge_calls == []
    assert res["runs"][0]["trace"]["phase"] == "judge-skipped"
    assert res["runs"][0]["trace"]["verdict"] == "INCOMPLETE_OR_FAILED_JOB"
    assert res["runs"][1]["trace"]["phase"] == "judge-skipped"
    assert res["runs"][1]["trace"]["terminal"] == "JOB_DONE"

    # Exhausting retries on exact INCOMPLETE_OR_FAILED_JOB ends with MAX_RETRIES_EXCEEDED without judge.
    judge_calls.clear()
    res_max = cv.validate_headless(
        worktree="/wt", branch="feat/288", prompt="do work",
        session_type="review", max_retries=1,
        run_once=lambda p: {"exit_code": 0, "transcript": "failed\nINCOMPLETE_OR_FAILED_JOB"},
        run_judge=lambda p: (judge_calls.append(p) or "nope\nINCOMPLETE_OR_FAILED_JOB"),
        harness_name="omp",
    )
    assert res_max["verdict"] == "MAX_RETRIES_EXCEEDED"
    assert res_max["attempts"] == 2
    assert judge_calls == []


def test_issue_288_intentional_on_review_skips_judge(monkeypatch):
    """Issue #288: exact INTENTIONALLY_UNCOMMITTED_CHANGES on review with passing gates skips judge."""
    from workagent import cli_validate as cv
    monkeypatch.delenv("WORKAGENT_ALWAYS_JUDGE", raising=False)
    monkeypatch.setattr(cv, "dirty_gate", lambda *a, **k: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(cv, "run_deterministic_gates",
                        lambda *a, **k: {"passed": True, "checks": {}, "reasons": []})
    judge_calls = []
    res = cv.validate_headless(
        worktree="/wt", branch="feat/288", prompt="review",
        session_type="review",
        run_once=lambda p: {"exit_code": 0, "transcript": "kept local\nINTENTIONALLY_UNCOMMITTED_CHANGES"},
        run_judge=lambda p: (judge_calls.append(p) or "ok\nJOB_DONE"),
        harness_name="omp",
    )
    assert res["verdict"] == "INTENTIONALLY_UNCOMMITTED_CHANGES"
    assert judge_calls == []
    assert res["runs"][0]["trace"]["phase"] == "judge-skipped"


def test_issue_288_missing_or_tolerant_token_and_always_judge_still_run_judge(monkeypatch):
    """Issue #288: missing/tolerant verdict tokens and WORKAGENT_ALWAYS_JUDGE=1 still invoke judge."""
    from workagent import cli_validate as cv
    monkeypatch.delenv("WORKAGENT_ALWAYS_JUDGE", raising=False)
    monkeypatch.setattr(cv, "dirty_gate", lambda *a, **k: {"dirty": False, "porcelain": ""})
    monkeypatch.setattr(cv, "run_deterministic_gates",
                        lambda *a, **k: {"passed": True, "checks": {}, "reasons": []})

    for tx in ("finished without token", "Not JOB_DONE yet"):
        judge_calls = []
        res = cv.validate_headless(
            worktree="/wt", branch="feat/288", prompt="do work",
            session_type="fix_comments",
            run_once=lambda p, _tx=tx: {"exit_code": 0, "transcript": _tx},
            run_judge=lambda p: (judge_calls.append(p) or "ok\nJOB_DONE"),
            harness_name="omp",
        )
        assert res["verdict"] == "JOB_DONE"
        assert len(judge_calls) == 1
        assert res["runs"][0]["trace"]["phase"] == "judge"

    monkeypatch.setenv("WORKAGENT_ALWAYS_JUDGE", "1")
    for tx in ("done\nJOB_DONE", "failed\nINCOMPLETE_OR_FAILED_JOB"):
        judge_calls = []
        res = cv.validate_headless(
            worktree="/wt", branch="feat/288", prompt="do work",
            session_type="fix_comments", max_retries=0,
            run_once=lambda p, _tx=tx: {"exit_code": 0, "transcript": _tx},
            run_judge=lambda p: (judge_calls.append(p) or "ok\nJOB_DONE"),
            harness_name="omp",
        )
        assert len(judge_calls) == 1
        assert res["runs"][0]["trace"]["phase"] == "judge"
