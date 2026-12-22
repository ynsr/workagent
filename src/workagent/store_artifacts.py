"""File-backed versioned artifact registry indexed in SQLite.

Snapshots live under ``<config_dir>/artifacts/<art_id>/.versions/v<N>`` and
are indexed in ``artifacts`` + ``artifact_versions``. Neither ``worktree_ref``
nor ``prodtest_ref`` carries a foreign key so artifacts survive worktree
cleanup, hard-delete, and prodtest deletion until explicitly removed.
"""

from __future__ import annotations

import fnmatch
import hashlib
import mimetypes
import os
import re
import secrets
import shutil
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import store_sqlite as sq

MAX_ARTIFACT_BYTES = 10 * 1024 * 1024  # 10 MiB hard cap per snapshot version
VALID_KINDS: tuple[str, ...] = ("spec", "plan", "prodtest", "doc", "other")

_ARTIFACT_ID_RE = re.compile(r"^art_[0-9a-f]{8}$")
_MIME_TYPE_RE = re.compile(
    r"^[a-zA-Z0-9][a-zA-Z0-9!#$&^_.+-]*/[a-zA-Z0-9][a-zA-Z0-9!#$&^_.+-]*$"
)
_MIME_OVERRIDES: dict[str, str] = {
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".yaml": "application/yaml",
    ".yml": "application/yaml",
    ".json": "application/json",
    ".toml": "application/toml",
}
_ARTIFACT_COLS = (
    "id",
    "filename",
    "worktree_ref",
    "prodtest_ref",
    "kind",
    "mime_type",
    "size_bytes",
    "current_version",
    "sha256",
    "created_at",
    "updated_at",
)
_VERSION_COLS = (
    "artifact_id",
    "version",
    "filename",
    "mime_type",
    "size_bytes",
    "sha256",
    "rel_path",
    "note",
    "created_at",
)


class ArtifactError(Exception):
    """Base error for artifact registry operations."""


class ArtifactValidationError(ArtifactError, ValueError):
    """Invalid filename, kind, mime_type, or version."""


class ArtifactTooLargeError(ArtifactValidationError):
    """Snapshot payload exceeds MAX_ARTIFACT_BYTES."""


class ArtifactNotFoundError(ArtifactError, LookupError):
    """Requested artifact or version does not exist."""


class ArtifactAmbiguousError(ArtifactError):
    """Filename lookup matched multiple artifacts."""

    def __init__(self, name: str, matches: list[dict[str, Any]]) -> None:
        self.name = name
        self.matches = matches
        ids = ", ".join(m["id"] for m in matches)
        super().__init__(
            f"ambiguous artifact filename {name!r}; matches: {ids}"
        )


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def artifacts_root() -> Path:
    """Return ``<config_dir>/artifacts``."""
    from . import store

    return store.config_dir() / "artifacts"


def _db_path() -> Path:
    return sq.db_path()


def generate_artifact_id() -> str:
    """Generate a lowercase ``art_<8hex>`` identifier."""
    return f"art_{secrets.token_hex(4)}"


def is_artifact_id(value: str) -> bool:
    return bool(_ARTIFACT_ID_RE.fullmatch((value or "").strip()))


def validate_filename(name: str) -> str:
    """Validate basename-only artifact filename (max 255 chars)."""
    if not isinstance(name, str) or not name:
        raise ArtifactValidationError("filename must not be empty")
    if len(name) > 255:
        raise ArtifactValidationError("filename must be at most 255 characters")
    if name in (".", ".."):
        raise ArtifactValidationError(f"invalid filename {name!r}")
    if "/" in name or "\\" in name:
        raise ArtifactValidationError(
            f"filename must be a basename without path separators: {name!r}"
        )
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in name):
        raise ArtifactValidationError("filename contains control characters")
    return name


def normalize_kind(kind: str | None, prodtest_ref: str = "") -> str:
    """Validate or default artifact kind against VALID_KINDS."""
    raw = (kind or "").strip().lower()
    if not raw:
        return "prodtest" if (prodtest_ref or "").strip() else "doc"
    if raw not in VALID_KINDS:
        raise ArtifactValidationError(
            f"kind must be one of {', '.join(VALID_KINDS)} (got {kind!r})"
        )
    return raw


def validate_mime_type(mime_type: str) -> str:
    """Validate an explicit MIME type override (no CRLF/parameters)."""
    raw = (mime_type or "").strip()
    if not _MIME_TYPE_RE.fullmatch(raw):
        raise ArtifactValidationError(f"invalid mime_type: {mime_type!r}")
    return raw.lower()


def detect_mime_type(filename: str, data: bytes) -> str:
    """Detect MIME type from extension overrides, mimetypes, or UTF-8 sniff."""
    ext = Path(filename).suffix.lower()
    if ext in _MIME_OVERRIDES:
        return _MIME_OVERRIDES[ext]
    guessed, _ = mimetypes.guess_type(filename)
    if guessed:
        return guessed
    try:
        data[:8192].decode("utf-8")
    except UnicodeDecodeError:
        return "application/octet-stream"
    return "text/plain"


def _check_size(data: bytes) -> None:
    if len(data) > MAX_ARTIFACT_BYTES:
        raise ArtifactTooLargeError(
            f"artifact size {len(data)} bytes exceeds limit of "
            f"{MAX_ARTIFACT_BYTES} bytes (10 MiB)"
        )


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _versions_dir(art_id: str) -> Path:
    if not is_artifact_id(art_id):
        raise ArtifactValidationError(f"invalid artifact id: {art_id!r}")
    root = artifacts_root().resolve()
    target = (root / art_id / ".versions").resolve()
    if not target.is_relative_to(root):
        raise ArtifactValidationError(f"invalid artifact path for {art_id!r}")
    return target


def _safe_snapshot_path(art_id: str, rel_path: str) -> Path:
    versions_dir = _versions_dir(art_id)
    if not rel_path or "\\" in rel_path:
        raise ArtifactValidationError(f"invalid snapshot path: {rel_path!r}")
    candidate = (artifacts_root().resolve() / art_id / rel_path).resolve()
    if not candidate.is_relative_to(versions_dir):
        raise ArtifactValidationError(f"snapshot path escapes artifact dir: {rel_path!r}")
    return candidate


def _write_temp_snapshot(versions_dir: Path, data: bytes) -> Path:
    versions_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = versions_dir / f".tmp-{uuid.uuid4().hex}"
    with open(tmp_path, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    return tmp_path


def _row_to_dict(cols: tuple[str, ...], row: tuple[Any, ...]) -> dict[str, Any]:
    return dict(zip(cols, row))


def _conn(db: Path | None = None) -> sqlite3.Connection:
    path = db if db is not None else _db_path()
    sq.init_db(path)
    return sq.connect(path)


def add_artifact(
    filename: str,
    data: bytes,
    *,
    kind: str | None = None,
    worktree_ref: str = "",
    prodtest_ref: str = "",
    mime_type: str | None = None,
    note: str = "",
    db: Path | None = None,
) -> dict[str, Any]:
    """Create a new artifact at version 1 and return its summary dict."""
    _check_size(data)
    clean_name = validate_filename(filename)
    wt_ref = (worktree_ref or "").strip()
    pt_ref = (prodtest_ref or "").strip()
    clean_kind = normalize_kind(kind, pt_ref)
    clean_mime = (
        validate_mime_type(mime_type)
        if mime_type is not None and mime_type.strip()
        else detect_mime_type(clean_name, data)
    )
    digest = _sha256_hex(data)
    size = len(data)
    now = _now_iso()
    rel_path = ".versions/v1"

    conn = _conn(db)
    art_id = ""
    art_dir: Path | None = None
    tmp_path: Path | None = None
    final_path: Path | None = None
    try:
        for _ in range(8):
            candidate_id = generate_artifact_id()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    f"INSERT INTO artifacts ({', '.join(_ARTIFACT_COLS)}) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        candidate_id,
                        clean_name,
                        wt_ref,
                        pt_ref,
                        clean_kind,
                        clean_mime,
                        size,
                        1,
                        digest,
                        now,
                        now,
                    ),
                )
                conn.execute(
                    f"INSERT INTO artifact_versions ({', '.join(_VERSION_COLS)}) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        candidate_id,
                        1,
                        clean_name,
                        clean_mime,
                        size,
                        digest,
                        rel_path,
                        note or "",
                        now,
                    ),
                )
                art_id = candidate_id
                vdir = _versions_dir(art_id)
                art_dir = vdir.parent
                tmp_path = _write_temp_snapshot(vdir, data)
                final_path = vdir / "v1"
                os.replace(tmp_path, final_path)
                tmp_path = None
                conn.commit()
                final_path = None
                break
            except sqlite3.IntegrityError:
                conn.rollback()
                continue
            except BaseException:
                conn.rollback()
                if tmp_path is not None:
                    tmp_path.unlink(missing_ok=True)
                    tmp_path = None
                if final_path is not None:
                    final_path.unlink(missing_ok=True)
                    final_path = None
                if art_dir is not None and art_dir.exists():
                    shutil.rmtree(art_dir, ignore_errors=True)
                raise
        else:
            raise ArtifactError("failed to allocate unique artifact id")
    finally:
        conn.close()

    return {
        "id": art_id,
        "filename": clean_name,
        "worktree_ref": wt_ref,
        "prodtest_ref": pt_ref,
        "kind": clean_kind,
        "mime_type": clean_mime,
        "size_bytes": size,
        "current_version": 1,
        "sha256": digest,
        "created_at": now,
        "updated_at": now,
    }


def list_artifacts(
    *,
    worktree_ref: str = "",
    prodtest_ref: str = "",
    kind: str = "",
    name_pattern: str = "",
    db: Path | None = None,
) -> list[dict[str, Any]]:
    """List artifacts matching filters, ordered by ``updated_at DESC``."""
    clauses: list[str] = []
    params: list[Any] = []
    if worktree_ref:
        clauses.append("worktree_ref = ?")
        params.append(worktree_ref)
    if prodtest_ref:
        clauses.append("prodtest_ref = ?")
        params.append(prodtest_ref)
    if kind:
        clean_kind = normalize_kind(kind)
        clauses.append("kind = ?")
        params.append(clean_kind)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"SELECT {', '.join(_ARTIFACT_COLS)} FROM artifacts {where} ORDER BY updated_at DESC, id DESC"
    with _conn(db) as conn:
        rows = [
            _row_to_dict(_ARTIFACT_COLS, row)
            for row in conn.execute(sql, params).fetchall()
        ]
    if name_pattern:
        pat = name_pattern.lower()
        has_glob = any(ch in pat for ch in "*?[")
        rows = [
            r
            for r in rows
            if (
                fnmatch.fnmatch(r["filename"].lower(), pat)
                if has_glob
                else pat in r["filename"].lower()
            )
        ]
    return rows


def get_artifact(art_id: str, *, db: Path | None = None) -> dict[str, Any] | None:
    """Fetch a single artifact summary by ID, or None if missing."""
    with _conn(db) as conn:
        row = conn.execute(
            f"SELECT {', '.join(_ARTIFACT_COLS)} FROM artifacts WHERE id = ?",
            (art_id,),
        ).fetchone()
    return _row_to_dict(_ARTIFACT_COLS, row) if row else None


def list_artifact_versions(art_id: str, *, db: Path | None = None) -> list[dict[str, Any]]:
    """List all versions of *art_id*, ordered newest first."""
    with _conn(db) as conn:
        rows = conn.execute(
            f"SELECT {', '.join(_VERSION_COLS)} FROM artifact_versions "
            "WHERE artifact_id = ? ORDER BY version DESC",
            (art_id,),
        ).fetchall()
    return [_row_to_dict(_VERSION_COLS, row) for row in rows]


def resolve_artifact(
    id_or_name: str,
    *,
    worktree_ref: str = "",
    prodtest_ref: str = "",
    db: Path | None = None,
) -> dict[str, Any]:
    """Resolve an exact ``art_<8hex>`` ID or scoped filename."""
    token = (id_or_name or "").strip()
    if not token:
        raise ArtifactValidationError("artifact id or filename must not be empty")
    if is_artifact_id(token):
        art = get_artifact(token, db=db)
        if art is None:
            raise ArtifactNotFoundError(f"artifact not found: {token}")
        return art

    clauses = ["filename = ?"]
    params: list[Any] = [token]
    if worktree_ref:
        clauses.append("worktree_ref = ?")
        params.append(worktree_ref)
    if prodtest_ref:
        clauses.append("prodtest_ref = ?")
        params.append(prodtest_ref)
    sql = (
        f"SELECT {', '.join(_ARTIFACT_COLS)} FROM artifacts "
        f"WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC, id DESC"
    )
    with _conn(db) as conn:
        matches = [
            _row_to_dict(_ARTIFACT_COLS, row)
            for row in conn.execute(sql, params).fetchall()
        ]
    if not matches:
        raise ArtifactNotFoundError(f"artifact not found: {token}")
    if len(matches) > 1:
        raise ArtifactAmbiguousError(token, matches)
    return matches[0]


def read_artifact_content(
    art_id: str,
    version: int | None = None,
    *,
    db: Path | None = None,
) -> tuple[dict[str, Any], dict[str, Any], bytes]:
    """Return ``(artifact_summary, version_row, raw_bytes)``."""
    art = get_artifact(art_id, db=db)
    if art is None:
        raise ArtifactNotFoundError(f"artifact not found: {art_id}")
    if version is not None and (isinstance(version, bool) or version < 1):
        raise ArtifactValidationError(f"version must be a positive integer (got {version!r})")
    target_ver = art["current_version"] if version is None else int(version)
    with _conn(db) as conn:
        row = conn.execute(
            f"SELECT {', '.join(_VERSION_COLS)} FROM artifact_versions "
            "WHERE artifact_id = ? AND version = ?",
            (art_id, target_ver),
        ).fetchone()
    if row is None:
        raise ArtifactNotFoundError(
            f"artifact {art_id} version {target_ver} not found"
        )
    ver = _row_to_dict(_VERSION_COLS, row)
    snap_path = _safe_snapshot_path(art_id, ver["rel_path"])
    if not snap_path.is_file():
        raise ArtifactNotFoundError(
            f"snapshot file missing for {art_id} v{target_ver}"
        )
    return art, ver, snap_path.read_bytes()


def update_artifact(
    art_id: str,
    data: bytes,
    *,
    filename: str | None = None,
    kind: str | None = None,
    worktree_ref: str | None = None,
    prodtest_ref: str | None = None,
    mime_type: str | None = None,
    note: str = "",
    db: Path | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Append a new snapshot version for *art_id* under ``BEGIN IMMEDIATE``."""
    _check_size(data)
    if not is_artifact_id(art_id):
        raise ArtifactValidationError(f"invalid artifact id: {art_id!r}")
    if filename is not None:
        validate_filename(filename)
    if mime_type is not None and mime_type.strip():
        clean_mime_override = validate_mime_type(mime_type)
    else:
        clean_mime_override = None

    vdir = _versions_dir(art_id)
    tmp_path: Path | None = None
    final_path: Path | None = None
    digest = _sha256_hex(data)
    size = len(data)
    now = _now_iso()

    conn = _conn(db)
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            f"SELECT {', '.join(_ARTIFACT_COLS)} FROM artifacts WHERE id = ?",
            (art_id,),
        ).fetchone()
        if row is None:
            raise ArtifactNotFoundError(f"artifact not found: {art_id}")
        cur = _row_to_dict(_ARTIFACT_COLS, row)

        next_ver = int(cur["current_version"]) + 1
        new_name = filename if filename is not None else cur["filename"]
        new_wt = worktree_ref.strip() if worktree_ref is not None else cur["worktree_ref"]
        new_pt = prodtest_ref.strip() if prodtest_ref is not None else cur["prodtest_ref"]
        new_kind = normalize_kind(kind, new_pt) if kind is not None else cur["kind"]
        new_mime = (
            clean_mime_override
            if clean_mime_override is not None
            else detect_mime_type(new_name, data)
        )
        rel_path = f".versions/v{next_ver}"

        conn.execute(
            f"INSERT INTO artifact_versions ({', '.join(_VERSION_COLS)}) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                art_id,
                next_ver,
                new_name,
                new_mime,
                size,
                digest,
                rel_path,
                note or "",
                now,
            ),
        )
        conn.execute(
            "UPDATE artifacts SET filename = ?, worktree_ref = ?, prodtest_ref = ?, "
            "kind = ?, mime_type = ?, size_bytes = ?, current_version = ?, "
            "sha256 = ?, updated_at = ? WHERE id = ?",
            (
                new_name,
                new_wt,
                new_pt,
                new_kind,
                new_mime,
                size,
                next_ver,
                digest,
                now,
                art_id,
            ),
        )
        tmp_path = _write_temp_snapshot(vdir, data)
        final_path = vdir / f"v{next_ver}"
        os.replace(tmp_path, final_path)
        tmp_path = None
        conn.commit()
        final_path = None
    except BaseException:
        conn.rollback()
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        if final_path is not None:
            final_path.unlink(missing_ok=True)
        raise
    finally:
        conn.close()

    updated = {
        **cur,
        "filename": new_name,
        "worktree_ref": new_wt,
        "prodtest_ref": new_pt,
        "kind": new_kind,
        "mime_type": new_mime,
        "size_bytes": size,
        "current_version": next_ver,
        "sha256": digest,
        "updated_at": now,
    }
    ver_row = {
        "artifact_id": art_id,
        "version": next_ver,
        "filename": new_name,
        "mime_type": new_mime,
        "size_bytes": size,
        "sha256": digest,
        "rel_path": rel_path,
        "note": note or "",
        "created_at": now,
    }
    return updated, ver_row


def delete_artifact(art_id: str, *, db: Path | None = None) -> bool:
    """Delete an artifact row (cascades versions) and remove its directory."""
    if not is_artifact_id(art_id):
        raise ArtifactValidationError(f"invalid artifact id: {art_id!r}")
    with _conn(db) as conn:
        cur = conn.execute("DELETE FROM artifacts WHERE id = ?", (art_id,))
        deleted = cur.rowcount > 0
        conn.commit()
    if deleted:
        art_dir = _versions_dir(art_id).parent
        shutil.rmtree(art_dir, ignore_errors=True)
    return deleted


def detect_worktree_ref(cwd: str | Path | None = None, *, db: Path | None = None) -> str:
    """Return ``worktrees.ref_key`` for the longest path-boundary match of *cwd*."""
    target = Path(cwd) if cwd is not None else Path.cwd()
    try:
        resolved_cwd = target.resolve()
    except OSError:
        return ""
    path = db if db is not None else _db_path()
    if not path.exists():
        return ""
    sq.init_db(path)
    best_ref = ""
    best_len = -1
    with sq.connect(path) as conn:
        rows = conn.execute(
            "SELECT ref_key, path FROM worktrees WHERE deleted_at = '' AND path != ''"
        ).fetchall()
    for ref_key, wt_path_raw in rows:
        try:
            wt_path = Path(wt_path_raw).resolve()
        except OSError:
            continue
        if resolved_cwd == wt_path or resolved_cwd.is_relative_to(wt_path):
            depth = len(wt_path.parts)
            if depth > best_len:
                best_len = depth
                best_ref = str(ref_key)
    return best_ref
