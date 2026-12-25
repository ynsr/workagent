"""Tests for pipeline spec loader, --wave parser, DAG validator, and interpolation."""
from __future__ import annotations

import pytest

from workagent import pipeline_spec as ps


def test_parse_wave_shorthand_preserves_colons_in_ref():
    raw = ps.parse_wave_shorthand(
        [
            "flow:plan_and_pr:github:ynsr/workagent#365,flow:plan_and_pr:https://github.com/ynsr/workagent/issues/366",
            "action:review:https://github.com/ynsr/workagent/pull/380;action:sync:ynsr/workagent#365",
        ],
        name="colons-test",
    )
    assert raw["name"] == "colons-test"
    assert len(raw["waves"]) == 2
    assert raw["waves"][0]["items"][0]["ref"] == "github:ynsr/workagent#365"
    assert (
        raw["waves"][0]["items"][1]["ref"]
        == "https://github.com/ynsr/workagent/issues/366"
    )
    assert (
        raw["waves"][1]["items"][0]["ref"]
        == "https://github.com/ynsr/workagent/pull/380"
    )
    assert raw["waves"][1]["items"][1]["action"] == "sync"


def test_load_yaml_and_json_spec(tmp_path):
    yml = tmp_path / "pipe.yaml"
    yml.write_text(
        "name: demo\n"
        "waves:\n"
        "  - name: w0\n"
        "    items:\n"
        "      - id: a\n"
        "        kind: flow\n"
        "        template: start_pr\n"
        "        ref: org/repo#1\n"
        "  - name: w1\n"
        "    items:\n"
        "      - id: b\n"
        "        kind: action\n"
        "        action: review\n"
        "        ref: '{{items.a.pr_url}}'\n",
        encoding="utf-8",
    )
    norm = ps.normalize_and_validate_spec(ps.load_spec_from_file(str(yml)))
    assert norm["on_failure"] == "continue-independent"
    assert norm["max_concurrency"] == 4
    assert norm["max_per_repo"] == 2
    assert ("a", "b") in norm["edges"]


def test_cycle_detection_rejects_cyclic_depends_on():
    raw = {
        "name": "cyc",
        "waves": [
            {
                "name": "w0",
                "items": [
                    {
                        "id": "a",
                        "kind": "action",
                        "action": "sync",
                        "ref": "r#1",
                        "depends_on": ["b"],
                    },
                    {
                        "id": "b",
                        "kind": "action",
                        "action": "sync",
                        "ref": "r#2",
                        "depends_on": ["a"],
                    },
                ],
            }
        ],
    }
    with pytest.raises(ps.PipelineSpecError, match="cycle"):
        ps.normalize_and_validate_spec(raw)


def test_interpolation_upstream_only_and_skipped_required():
    raw_bad = {
        "name": "bad-ref",
        "waves": [
            {
                "name": "w0",
                "items": [
                    {"id": "a", "kind": "action", "action": "sync", "ref": "r#1"},
                    {
                        "id": "b",
                        "kind": "action",
                        "action": "sync",
                        "ref": "r#2",
                        "depends_on": [],
                        "extra_prompt": "{{items.a.pr_url}}",
                    },
                ],
            }
        ],
    }
    with pytest.raises(ps.PipelineSpecError, match="upstream"):
        ps.normalize_and_validate_spec(raw_bad)

    outputs = {"a": {"status": "skipped", "pr_url": "", "artifact_ids": []}}
    assert (
        ps.render_template_string(
            "url={{items.a.pr_url}}", outputs, item_meta={"a": {"required": False}}
        )
        == "url="
    )
    with pytest.raises(ps.PipelineSpecError, match="required"):
        ps.render_template_string(
            "url={{items.a.pr_url}}", outputs, item_meta={"a": {"required": True}}
        )


def test_format_upstream_context_and_list_interpolation():
    outputs = {
        "a": {
            "status": "done",
            "pr_url": "https://github.com/o/r/pull/10",
            "merged_sha": "abc1234",
            "branch": "feat/10",
            "artifact_ids": ["art_11111111", "art_22222222"],
        }
    }
    rendered = ps.render_template_string(
        "arts={{items.a.artifact_ids}}", outputs, item_meta={"a": {}}
    )
    assert rendered == "arts=art_11111111,art_22222222"
    ctx = ps.format_upstream_context(["a"], outputs)
    assert "a" in ctx and "abc1234" in ctx and "art_11111111" in ctx


def test_cross_wave_forward_depends_on_and_bad_concurrency_rejected():
    raw_fwd = {
        "name": "fwd-dep",
        "waves": [
            {"name": "w0", "items": [{"id": "a", "kind": "action", "action": "sync", "ref": "r#1", "depends_on": ["b"]}]},
            {"name": "w1", "items": [{"id": "b", "kind": "action", "action": "sync", "ref": "r#2", "depends_on": []}]},
        ],
    }
    with pytest.raises(ps.PipelineSpecError, match="later-wave"):
        ps.normalize_and_validate_spec(raw_fwd)

    raw_bad_int = {
        "name": "bad-int",
        "max_concurrency": "not-an-int",
        "waves": [{"name": "w0", "items": [{"id": "a", "kind": "action", "action": "sync", "ref": "r#1"}]}],
    }
    with pytest.raises(ps.PipelineSpecError, match="integers"):
        ps.normalize_and_validate_spec(raw_bad_int)


def test_wave_hook_interpolation_scopes_and_field_and_bool_validation():
    # post_wave referencing same-wave item and pre_wave referencing prior-wave item (even with depends_on: [])
    raw_ok = {
        "name": "hooks-ok",
        "waves": [
            {
                "name": "w0",
                "post_wave": ["echo {{items.a.branch}}"],
                "items": [{"id": "a", "kind": "action", "action": "sync", "ref": "r#1"}],
            },
            {
                "name": "w1",
                "pre_wave": ["echo {{items.a.pr_url}}"],
                "items": [
                    {
                        "id": "b",
                        "kind": "action",
                        "action": "sync",
                        "ref": "r#2",
                        "depends_on": [],
                    }
                ],
            },
        ],
    }
    norm = ps.normalize_and_validate_spec(raw_ok)
    assert norm["name"] == "hooks-ok"

    # pre_wave referencing same-wave item rejected
    raw_pre_same = {
        "name": "pre-same",
        "waves": [
            {
                "name": "w0",
                "pre_wave": ["echo {{items.a.branch}}"],
                "items": [{"id": "a", "kind": "action", "action": "sync", "ref": "r#1"}],
            }
        ],
    }
    with pytest.raises(ps.PipelineSpecError, match="earlier wave"):
        ps.normalize_and_validate_spec(raw_pre_same)

    # Boolean max_concurrency / max_per_repo rejected
    for key in ("max_concurrency", "max_per_repo"):
        raw_bool = {
            "name": "bool-cap",
            key: True,
            "waves": [{"name": "w0", "items": [{"id": "a", "kind": "action", "action": "sync", "ref": "r#1"}]}],
        }
        with pytest.raises(ps.PipelineSpecError, match="integers"):
            ps.normalize_and_validate_spec(raw_bool)

    # Unknown output field rejected
    raw_bad_field = {
        "name": "bad-field",
        "waves": [
            {"name": "w0", "items": [{"id": "a", "kind": "action", "action": "sync", "ref": "r#1"}]},
            {"name": "w1", "items": [{"id": "b", "kind": "action", "action": "review", "ref": "{{items.a.pr_uri}}"}]},
        ],
    }
    with pytest.raises(ps.PipelineSpecError, match="unknown output field"):
        ps.normalize_and_validate_spec(raw_bad_field)
