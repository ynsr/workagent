"""Multi-ecosystem detection, pre-release command generation, and test failure diagnostics."""
from __future__ import annotations

import hashlib
import json
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")
_MAVEN_CMD = (
    "mvn clean; rc=0; mvn verify || rc=$?; "
    "command -v ft >/dev/null 2>&1 && ft || true; exit $rc"
)


@dataclass(frozen=True)
class Ecosystem:
    """One detected toolchain in a repository/worktree."""

    kind: str
    tool: str
    root: Path
    subdir: str = ""

    @property
    def label(self) -> str:
        base = f"{self.kind}:{self.tool}"
        return f"{base}({self.subdir}/)" if self.subdir else base


@dataclass(frozen=True)
class TestDiagnostics:
    """ANSI-stripped, bounded failure summary + deterministic signature."""

    __test__ = False

    summary: str
    failed_tests: tuple[str, ...]
    signature: str


def _detect_node_tool(directory: Path) -> str:
    if (directory / "pnpm-lock.yaml").is_file():
        return "pnpm"
    if (directory / "yarn.lock").is_file():
        return "yarn"
    if (directory / "bun.lock").is_file() or (directory / "bun.lockb").is_file():
        return "bun"
    return "npm"


def _node_command(directory: Path, tool: str) -> str | None:
    pkg = directory / "package.json"
    if not pkg.is_file():
        return None
    try:
        scripts = (json.loads(pkg.read_text(encoding="utf-8")) or {}).get("scripts") or {}
    except Exception:
        scripts = {}
    has_test = bool(scripts.get("test"))
    has_build = bool(scripts.get("build"))
    if not has_test and not has_build:
        return None
    if tool == "pnpm":
        return f"pnpm install --frozen-lockfile && pnpm {'test' if has_test else 'run build'}"
    if tool == "yarn":
        return f"yarn install --frozen-lockfile && yarn {'test' if has_test else 'run build'}"
    if tool == "bun":
        return f"bun install --frozen-lockfile && bun {'test' if has_test else 'run build'}"
    if (directory / "package-lock.json").is_file():
        return f"npm ci && npm {'test' if has_test else 'run build'}"
    return "npm test" if has_test else "npm run build"


def _detect_root_ecosystems(root: Path) -> list[Ecosystem]:
    ecos: list[Ecosystem] = []
    if (root / "package.json").is_file():
        ecos.append(Ecosystem("node", _detect_node_tool(root), root))
    if (root / "pom.xml").is_file():
        ecos.append(Ecosystem("java", "maven", root))
    if any(
        (root / f).is_file()
        for f in ("build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts", "gradlew")
    ):
        ecos.append(Ecosystem("java", "gradle", root))
    if (root / "uv.lock").is_file():
        ecos.append(Ecosystem("python", "uv", root))
    elif (root / "poetry.lock").is_file():
        ecos.append(Ecosystem("python", "poetry", root))
    elif (root / "pyproject.toml").is_file() or (root / "requirements.txt").is_file():
        ecos.append(Ecosystem("python", "pip", root))
    if (root / "go.mod").is_file():
        ecos.append(Ecosystem("go", "go", root))
    if (root / "Cargo.toml").is_file():
        ecos.append(Ecosystem("rust", "cargo", root))
    return ecos


def detect_ecosystems(path: str | Path) -> list[Ecosystem]:
    """Detect all active toolchains in *path* (including nested `web/package.json`)."""
    try:
        root = Path(str(path)).expanduser()
        if not root.is_dir():
            return []
        ecos = _detect_root_ecosystems(root)
        web_dir = root / "web"
        if web_dir.is_dir() and (web_dir / "package.json").is_file():
            ecos.append(Ecosystem("node", _detect_node_tool(web_dir), web_dir, subdir="web"))
        return ecos
    except Exception:
        return []


def _command_for_ecosystem(eco: Ecosystem) -> str | None:
    d = eco.root
    if eco.kind == "node":
        return _node_command(d, eco.tool)
    if eco.kind == "java" and eco.tool == "maven":
        return _MAVEN_CMD
    if eco.kind == "java" and eco.tool == "gradle":
        gw = d / "gradlew"
        try:
            if gw.is_file() and os.access(gw, os.X_OK):
                return "./gradlew clean test"
        except Exception:
            pass
        return "gradle clean test"
    if eco.kind == "python":
        if eco.tool == "uv":
            return "uv sync --frozen; uv run pytest"
        if eco.tool == "poetry":
            return "poetry install --no-interaction && poetry run pytest"
        if (d / "pyproject.toml").is_file():
            return "pip install -e .; python -m pytest"
        return "pip install -r requirements.txt; python -m pytest"
    if eco.kind == "go":
        return "go test ./..."
    if eco.kind == "rust":
        return "cargo test"
    return None


def detect_prerelease_command(path: str | Path) -> str | None:
    """Auto-detect a lockfile-preserving pre-release command for *path*; None when unknown.

    Pure function, never raises. Root collision priority: Node > Maven > Gradle >
    Python > Go > Rust. Composes nested `web/package.json` for polyglot repos.
    """
    try:
        ecos = detect_ecosystems(path)
        if not ecos:
            return None
        root_ecos = [e for e in ecos if not e.subdir]
        web_ecos = [e for e in ecos if e.subdir == "web"]
        root_cmd: str | None = None
        for eco in root_ecos:
            # Preserve node-bare returning None when package.json has no test/build.
            cmd = _command_for_ecosystem(eco)
            if eco.kind == "node" and cmd is None and len(root_ecos) == 1:
                return None
            if cmd:
                root_cmd = cmd
                break
        web_cmd = _command_for_ecosystem(web_ecos[0]) if web_ecos else None
        if root_cmd and web_cmd:
            return f"({root_cmd}) && (cd web && {web_cmd})"
        if root_cmd:
            return root_cmd
        if web_cmd:
            return f"cd web && {web_cmd}"
        return None
    except Exception:
        return None


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text or "")


def _bound_text(text: str, max_bytes: int, max_lines: int) -> str:
    lines = text.splitlines()
    if len(lines) > max_lines:
        lines = lines[-max_lines:]
    out = "\n".join(lines)
    encoded = out.encode("utf-8")
    if len(encoded) > max_bytes:
        out = encoded[-max_bytes:].decode("utf-8", errors="ignore")
    return out.strip()


def _extract_maven_reports(root: Path) -> tuple[list[str], list[str]]:
    failed: list[str] = []
    excerpts: list[str] = []
    for pattern in ("**/target/surefire-reports/*.txt", "**/target/failsafe-reports/*.txt"):
        for rpt in sorted(root.glob(pattern))[:20]:
            try:
                txt = rpt.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if "<<< FAILURE!" not in txt and "<<< ERROR!" not in txt:
                continue
            excerpts.append(f"--- {rpt.relative_to(root)} ---\n{txt.strip()[:1500]}")
            for line in txt.splitlines():
                if "<<< FAILURE!" in line or "<<< ERROR!" in line:
                    ident = line.split("--", 1)[0].strip()
                    if ident:
                        failed.append(ident)
    return failed, excerpts


def _extract_gradle_reports(root: Path) -> tuple[list[str], list[str]]:
    failed: list[str] = []
    excerpts: list[str] = []
    for rpt in sorted(root.glob("**/build/test-results/**/*.xml"))[:20]:
        try:
            tree = ET.parse(rpt)
        except Exception:
            continue
        for tc in tree.findall(".//testcase"):
            node = tc.find("failure")
            if node is None:
                node = tc.find("error")
            if node is None:
                continue
            cls = tc.attrib.get("classname", "")
            name = tc.attrib.get("name", "")
            ident = f"{cls}.{name}" if cls else name
            if ident:
                failed.append(ident)
            msg = node.attrib.get("message", "") or (node.text or "").strip()[:400]
            excerpts.append(f"FAIL {ident}: {msg}")
    return failed, excerpts


def extract_test_diagnostics(
    worktree_path: Path,
    ecosystems: list[Ecosystem],
    stdout: str,
    stderr: str,
    max_bytes: int = 12288,
    max_lines: int = 150,
) -> TestDiagnostics:
    """Extract ANSI-stripped, bounded failure diagnostics and a deterministic signature."""
    clean_out = _strip_ansi(stdout)
    clean_err = _strip_ansi(stderr)
    combined = "\n".join(p for p in (clean_out, clean_err) if p.strip())
    failed: list[str] = []
    sections: list[str] = []
    kinds = {(e.kind, e.tool) for e in ecosystems}

    if ("java", "maven") in kinds:
        f_mvn, ex_mvn = _extract_maven_reports(worktree_path)
        failed.extend(f_mvn)
        sections.extend(ex_mvn)
    if ("java", "gradle") in kinds:
        f_grd, ex_grd = _extract_gradle_reports(worktree_path)
        failed.extend(f_grd)
        sections.extend(ex_grd)

    for line in combined.splitlines():
        s = line.strip()
        if s.startswith("FAILED "):
            failed.append(s.split(" ", 1)[1].split(" - ", 1)[0].strip())
        elif s.startswith("--- FAIL: "):
            failed.append(s.removeprefix("--- FAIL: ").split(" ", 1)[0].strip())
        elif s.startswith("test ") and s.endswith("... FAILED"):
            failed.append(s.removeprefix("test ").removesuffix("... FAILED").strip())
        elif s.startswith("FAIL ") and (".test." in s or ".spec." in s):
            failed.append(s.removeprefix("FAIL ").strip())

    if combined:
        sections.append("--- Command output tail ---\n" + combined)
    raw_summary = "\n\n".join(s for s in sections if s.strip()) or "(no output captured)"
    summary = _bound_text(raw_summary, max_bytes=max_bytes, max_lines=max_lines)
    unique_failed = tuple(dict.fromkeys(f for f in failed if f))
    sig_basis = "\n".join(sorted(unique_failed)) if unique_failed else "\n".join(summary.splitlines()[-20:])
    signature = hashlib.sha256(sig_basis.encode("utf-8")).hexdigest()
    return TestDiagnostics(summary=summary, failed_tests=unique_failed, signature=signature)


def build_sync_ecosystem_hints(ecosystems: list[Ecosystem]) -> str:
    """Lockfile-regeneration and conflict-resolution hints for auto-sync."""
    if not ecosystems:
        return ""
    rules: list[str] = []
    tools = {(e.kind, e.tool) for e in ecosystems}
    if ("python", "uv") in tools:
        rules.append("- `uv.lock`: never hand-edit conflict markers; regenerate with `uv lock`.")
    if ("python", "poetry") in tools:
        rules.append("- `poetry.lock`: regenerate with `poetry lock --no-update`.")
    if ("node", "npm") in tools:
        rules.append("- `package-lock.json`: regenerate with `npm install --package-lock-only`.")
    if ("node", "pnpm") in tools:
        rules.append("- `pnpm-lock.yaml`: regenerate with `pnpm install --lockfile-only`.")
    if ("node", "yarn") in tools:
        rules.append("- `yarn.lock`: regenerate with `yarn install`.")
    if ("rust", "cargo") in tools:
        rules.append("- `Cargo.lock`: regenerate with `cargo generate-lockfile`.")
    if ("java", "gradle") in tools:
        rules.append("- `gradle.lockfile`: regenerate with `./gradlew dependencies --write-locks`.")
    if ("java", "maven") in tools:
        rules.append("- `pom.xml`: resolve XML cleanly and verify with `mvn validate`.")
    if not rules:
        return ""
    return "Ecosystem lockfile rules:\n" + "\n".join(rules)


def build_fix_tests_ecosystem_hints(ecosystems: list[Ecosystem]) -> str:
    """Targeted test re-run and dependency-sync guidance for auto-fix-tests."""
    if not ecosystems:
        return ""
    hints: list[str] = []
    tools = {(e.kind, e.tool) for e in ecosystems}
    if any(k == "python" for k, _ in tools):
        hints.append("- Python: re-run targeted tests with `pytest <nodeid>` (or `uv run pytest <nodeid>`).")
    if ("java", "maven") in tools:
        hints.append("- Maven: re-run targeted tests with `mvn test -Dtest=<ClassName>`.")
    if ("java", "gradle") in tools:
        hints.append("- Gradle: re-run targeted tests with `./gradlew test --tests <ClassName>`.")
    if any(k == "node" for k, _ in tools):
        hints.append("- Node: re-run targeted tests with `npx vitest run <file>` or `npm test -- <file>`.")
    if ("go", "go") in tools:
        hints.append("- Go: re-run targeted tests with `go test -run <TestName> ./...`.")
    if ("rust", "cargo") in tools:
        hints.append("- Rust: re-run targeted tests with `cargo test <test_name>`.")
    if not hints:
        return ""
    return "Ecosystem guidance:\n" + "\n".join(hints)
