"""Tests for multi-ecosystem detection, pre-release commands, and structured test diagnostics."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from workagent.cleanup_ecosystems import (
    Ecosystem,
    build_fix_tests_ecosystem_hints,
    build_sync_ecosystem_hints,
    detect_ecosystems,
    detect_prerelease_command,
    extract_test_diagnostics,
)


@pytest.mark.parametrize(
    "name,files,expected_cmd,expected_tools",
    [
        ("maven", {"pom.xml": "<project/>"},
         "mvn clean; rc=0; mvn verify || rc=$?; command -v ft >/dev/null 2>&1 && ft || true; exit $rc",
         ["java:maven"]),
        ("gradle", {"build.gradle": ""}, "gradle clean test", ["java:gradle"]),
        ("gradle-kts", {"build.gradle.kts": ""}, "gradle clean test", ["java:gradle"]),
        ("gradle-wrapper", {"build.gradle": "", "gradlew": "#!/bin/sh"}, "./gradlew clean test", ["java:gradle"]),
        ("python-uv", {"pyproject.toml": "[project]", "uv.lock": ""}, "uv sync --frozen; uv run pytest", ["python:uv"]),
        ("python-poetry", {"pyproject.toml": "[tool.poetry]", "poetry.lock": ""}, "poetry install --no-interaction && poetry run pytest", ["python:poetry"]),
        ("python-pyproject", {"pyproject.toml": "[project]"}, "pip install -e .; python -m pytest", ["python:pip"]),
        ("python-reqs", {"requirements.txt": "pytest\n"}, "pip install -r requirements.txt; python -m pytest", ["python:pip"]),
        ("node-bare-test", {"package.json": json.dumps({"scripts": {"test": "vitest"}})}, "npm test", ["node:npm"]),
        ("node-bare-build", {"package.json": json.dumps({"scripts": {"build": "tsc"}})}, "npm run build", ["node:npm"]),
        ("node-bare-empty", {"package.json": json.dumps({"name": "x"})}, None, ["node:npm"]),
        ("node-npm-lock", {"package.json": json.dumps({"scripts": {"test": "vitest"}}), "package-lock.json": "{}"}, "npm ci && npm test", ["node:npm"]),
        ("node-pnpm", {"package.json": json.dumps({"scripts": {"test": "vitest"}}), "pnpm-lock.yaml": ""}, "pnpm install --frozen-lockfile && pnpm test", ["node:pnpm"]),
        ("node-yarn", {"package.json": json.dumps({"scripts": {"test": "jest"}}), "yarn.lock": ""}, "yarn install --frozen-lockfile && yarn test", ["node:yarn"]),
        ("node-bun", {"package.json": json.dumps({"scripts": {"test": "bun test"}}), "bun.lock": ""}, "bun install --frozen-lockfile && bun test", ["node:bun"]),
        ("go", {"go.mod": "module example.com/app\n"}, "go test ./...", ["go:go"]),
        ("rust", {"Cargo.toml": "[package]\nname='x'\n"}, "cargo test", ["rust:cargo"]),
        ("empty", {}, None, []),
    ],
)
def test_detect_single_ecosystem(tmp_path: Path, name: str, files: dict[str, str], expected_cmd: str | None, expected_tools: list[str]) -> None:
    d = tmp_path / name
    d.mkdir()
    for fname, content in files.items():
        (d / fname).write_text(content)
    if "gradlew" in files:
        os.chmod(d / "gradlew", 0o755)
    ecos = detect_ecosystems(d)
    assert [e.label for e in ecos] == expected_tools
    assert detect_prerelease_command(d) == expected_cmd


def test_detect_polyglot_python_and_web_node(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\n")
    (tmp_path / "uv.lock").write_text("")
    web = tmp_path / "web"
    web.mkdir()
    (web / "package.json").write_text(json.dumps({"scripts": {"test": "vitest"}}))
    (web / "package-lock.json").write_text("{}")

    ecos = detect_ecosystems(tmp_path)
    assert [e.label for e in ecos] == ["python:uv", "node:npm(web/)"]
    assert detect_prerelease_command(tmp_path) == "(uv sync --frozen; uv run pytest) && (cd web && npm ci && npm test)"


def test_detect_unreadable_path() -> None:
    assert detect_ecosystems(Path("/nonexistent-path-xyz-294")) == []
    assert detect_prerelease_command("/nonexistent-path-xyz-294") is None


def test_extract_diagnostics_maven_surefire_multimodule(tmp_path: Path) -> None:
    report_dir = tmp_path / "service-a" / "target" / "surefire-reports"
    report_dir.mkdir(parents=True)
    (report_dir / "com.acme.OrderTest.txt").write_text(
        "Test set: com.acme.OrderTest\n"
        "Tests run: 2, Failures: 1, Errors: 0, Skipped: 0\n"
        "com.acme.OrderTest.testCreate -- Time elapsed: 0.1 s <<< FAILURE!\n"
        "org.opentest4j.AssertionFailedError: expected: <200> but was: <500>\n"
    )
    ecos = [Ecosystem(kind="java", tool="maven", root=tmp_path)]
    diag = extract_test_diagnostics(tmp_path, ecos, stdout="[ERROR] Failures: 1\n", stderr="")
    assert "com.acme.OrderTest" in diag.summary
    assert any("com.acme.OrderTest.testCreate" in t for t in diag.failed_tests)
    assert len(diag.signature) == 64


def test_extract_diagnostics_gradle_xml(tmp_path: Path) -> None:
    xml_dir = tmp_path / "build" / "test-results" / "test"
    xml_dir.mkdir(parents=True)
    (xml_dir / "TEST-com.acme.CalcTest.xml").write_text(
        '<testsuite name="com.acme.CalcTest" tests="2" failures="1">'
        '<testcase classname="com.acme.CalcTest" name="testAdd"/>'
        '<testcase classname="com.acme.CalcTest" name="testDiv">'
        '<failure message="div by zero">ArithmeticException</failure>'
        '</testcase></testsuite>'
    )
    ecos = [Ecosystem(kind="java", tool="gradle", root=tmp_path)]
    diag = extract_test_diagnostics(tmp_path, ecos, stdout="", stderr="")
    assert "com.acme.CalcTest.testDiv" in diag.failed_tests
    assert "div by zero" in diag.summary


def test_extract_diagnostics_pytest_vitest_go_rust_and_ansi_bounding(tmp_path: Path) -> None:
    pytest_out = (
        "\x1b[31m=========================== short test summary info ============================\x1b[0m\n"
        "FAILED tests/test_app.py::test_alpha - AssertionError: 1 != 2\n"
        "FAILED tests/test_app.py::test_beta - ValueError: bad\n"
    )
    d1 = extract_test_diagnostics(tmp_path, [Ecosystem("python", "uv", tmp_path)], pytest_out, "")
    d2 = extract_test_diagnostics(tmp_path, [Ecosystem("python", "uv", tmp_path)], pytest_out, "")
    assert "\x1b[" not in d1.summary
    assert "tests/test_app.py::test_alpha" in d1.failed_tests
    assert d1.signature == d2.signature

    d_go = extract_test_diagnostics(tmp_path, [Ecosystem("go", "go", tmp_path)], "--- FAIL: TestServe (0.01s)\n    boom\n", "")
    assert "TestServe" in d_go.failed_tests
    assert d_go.signature != d1.signature

    d_rust = extract_test_diagnostics(tmp_path, [Ecosystem("rust", "cargo", tmp_path)], "test parser::tests::bad_token ... FAILED\n", "")
    assert "parser::tests::bad_token" in d_rust.failed_tests

    d_node = extract_test_diagnostics(tmp_path, [Ecosystem("node", "npm", tmp_path)], "FAIL src/App.test.tsx\n  × renders title\n", "")
    assert any("App.test.tsx" in t for t in d_node.failed_tests)

    huge = "\n".join(f"line {i} " + ("x" * 200) for i in range(400))
    bounded = extract_test_diagnostics(tmp_path, [], huge, "", max_bytes=2048, max_lines=30)
    assert len(bounded.summary.encode("utf-8")) <= 2048
    assert len(bounded.summary.splitlines()) <= 31


def test_ecosystem_prompt_hints(tmp_path: Path) -> None:
    ecos = [
        Ecosystem("python", "uv", tmp_path),
        Ecosystem("node", "pnpm", tmp_path / "web", subdir="web"),
        Ecosystem("java", "maven", tmp_path),
    ]
    sync_hints = build_sync_ecosystem_hints(ecos)
    assert "uv lock" in sync_hints
    assert "pnpm install --lockfile-only" in sync_hints
    assert "mvn validate" in sync_hints

    fix_hints = build_fix_tests_ecosystem_hints(ecos)
    assert "pytest" in fix_hints
    assert "mvn test -Dtest=" in fix_hints
