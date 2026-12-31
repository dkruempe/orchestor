"""Read-only, symlink-safe path validation and containment helpers.

Security model
--------------
* User-controlled identifiers and relative paths are rejected before any filesystem
  call: traversal, absolute paths, backslashes, NUL/control characters, duplicate
  slashes, percent-encoded paths, secret/env/token paths and invalid ids fail fast.
* Project ids use a canonical bounded charset (letters/digits/dots/underscores/
  hyphens, max 128 chars) distinct from the engine task/wave id pattern
  ``[A-Za-z0-9][A-Za-z0-9_-]{0,63}`` (no dots, max 64 chars).
* Safe reads traverse components with ``O_NOFOLLOW`` directory file descriptors
  and verify the final regular file with ``fstat(O_RDONLY)``.  Secret/env/token
  paths and ``.opencode`` contents are never opened by read helpers.
* Metadata fingerprinting uses ``lstat``/``stat(..., follow_symlinks=False)`` on
  non-secret validation inputs and rejects symlink components; it never reads
  file contents.
* Residual TOCTOU: a hostile process running as the same OS user can race a
  path between validation and a later operation or modify a file in place after
  the descriptor is opened.  Opening descriptors and ``O_NOFOLLOW`` component
  walks remove symlink-redirection races; same-user in-place tampering and the
  shared-write boundary remain OS permission responsibilities (documented
  limitation).
"""
from __future__ import annotations

import errno
import os
import re
import stat
from pathlib import Path
from typing import Any, Iterable

from .config import (
    DOCUMENT_SIZE_CAP_BYTES,
    FIXED_PROJECT_DOCUMENTS,
    MAX_STATE_FILE_BYTES,
    PROJECT_DOCUMENT_ALLOWLIST,
    QUALITY_DOCUMENT_PREFIX,
    TASKS_DOCUMENT_PREFIX,
)
from .errors import DashboardError

RESIDUAL_TOCTOU_NOTE = (
    "O_NOFOLLOW/fstat containment removes symlink races; same-UID in-place "
    "mutation remains a documented OS permission boundary."
)

PROJECT_ID_MAX_LENGTH = 128
PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
TASK_ID_MAX_LENGTH = 64
TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
WAVE_ID_RE = TASK_ID_RE
QUALITY_DOCUMENT_RE = re.compile(r"^QUALITY/[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.md$")
MAX_RELATIVE_PATH_LENGTH = 512
MAX_DOCUMENT_ID_LENGTH = 256

AUTONOMOUS_DIR = ".autonomous"
PROJECTS_REL = ".autonomous/projects"
STATE_FILE_REL = "state.json"
PROJECT_CONFIG_REL = "config.json"
STATE_LOCK_REL = ".autonomous/.lock"
ROOT_CONFIG_REL = "orchestration/config.json"

_SECRET_BASENAMES = frozenset(
    {
        ".netrc",
        ".npmrc",
        "secrets.yaml",
        "secrets.yml",
        "credentials.json",
    }
)
_SECRET_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".p8", ".jks")
_SECRET_PREFIXES = ("id_rsa", "id_ed25519", "id_ecdsa", "id_dsa")


class PathValidationError(DashboardError):
    """Base class for rejected paths/identifiers/containment failures."""


class PathNotFoundError(PathValidationError):
    """A safe path component or file does not exist."""

    def __init__(self, message: str = "path not found", *, code: str = "not_found") -> None:
        super().__init__(code, message)


class PathUnreadableError(PathValidationError):
    """A safe path exists but cannot be read by this process."""

    def __init__(self, message: str = "path unreadable", *, code: str = "unreadable") -> None:
        super().__init__(code, message)


def resolve_root(base: str | os.PathLike[str]) -> Path:
    """Anchor a trusted root path without requiring it to exist yet."""
    root = Path(base).expanduser()
    try:
        return root.resolve(strict=False)
    except OSError:
        return root.absolute()


def is_secret_path(value: str | os.PathLike[str]) -> bool:
    """True for secret/env/key/runtime-token paths (never used as readable inputs)."""
    try:
        text = os.fspath(value)
    except TypeError:
        return True
    if not isinstance(text, str):
        return True
    normalized = text.replace("\\", "/")
    parts = [p for p in normalized.split("/") if p not in ("", ".")]
    if not parts:
        return False
    lowered = [p.lower() for p in parts]
    joined = "/".join(lowered)
    name = lowered[-1]
    if name == ".runtime-token" or ".opencode/plugins/.runtime-token" in joined:
        return True
    if name == ".env.example":
        return False
    if name == ".env" or name.startswith(".env.") or name.endswith(".env"):
        return True
    if ".env." in name:
        return True
    if name in _SECRET_BASENAMES or "credentials.json" in name:
        return True
    if "/.aws/credentials" in "/" + joined:
        return True
    if name.startswith(_SECRET_PREFIXES) or name.endswith(_SECRET_SUFFIXES):
        return True
    return False


def _reject_secret_path(rel: str) -> None:
    if is_secret_path(rel):
        raise PathValidationError("secret_path_rejected", "secret, env or token paths are not allowed")


def _reject_forbidden_content_path(rel: str) -> None:
    _reject_secret_path(rel)
    parts = rel.split("/")
    if any(part in (".opencode", ".git") for part in parts):
        raise PathValidationError("secret_path_rejected", "control-plane content paths are not readable")


def validate_project_id(project_id: str) -> str:
    """Validate a canonical project id (bounded letters/digits/dots/_/-)."""
    if not isinstance(project_id, str) or not project_id:
        raise PathValidationError("invalid_project_id", "invalid project id")
    if len(project_id) > PROJECT_ID_MAX_LENGTH:
        raise PathValidationError("invalid_project_id", "invalid project id")
    if not PROJECT_ID_RE.fullmatch(project_id):
        raise PathValidationError("invalid_project_id", "invalid project id")
    if is_secret_path(project_id):
        raise PathValidationError("secret_path_rejected", "secret, env or token paths are not allowed")
    return project_id


def validate_task_id(task_id: str) -> str:
    """Validate a task id using the engine pattern (no dots; max 64 chars)."""
    if not isinstance(task_id, str) or not task_id or len(task_id) > TASK_ID_MAX_LENGTH:
        raise PathValidationError("invalid_task_id", "invalid task id")
    if not TASK_ID_RE.fullmatch(task_id):
        raise PathValidationError("invalid_task_id", "invalid task id")
    return task_id


def validate_wave_id(wave_id: str) -> str:
    """Validate a wave id using the engine pattern (no dots; max 64 chars)."""
    if not isinstance(wave_id, str) or not wave_id or len(wave_id) > TASK_ID_MAX_LENGTH:
        raise PathValidationError("invalid_wave_id", "invalid wave id")
    if not WAVE_ID_RE.fullmatch(wave_id):
        raise PathValidationError("invalid_wave_id", "invalid wave id")
    return wave_id


def validate_relative_path(raw: str, *, max_length: int = MAX_RELATIVE_PATH_LENGTH) -> str:
    """Validate a canonical relative path with no traversal/encoding tricks."""
    if not isinstance(raw, str) or not raw:
        raise PathValidationError("invalid_path", "path must be a non-empty string")
    if len(raw) > max_length:
        raise PathValidationError("path_too_long", "path is too long")
    if "\x00" in raw:
        raise PathValidationError("nul_byte", "NUL bytes are not allowed")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise PathValidationError("invalid_path", "control characters are not allowed")
    if "%" in raw:
        raise PathValidationError("encoded_path", "percent-encoded paths are not allowed")
    if "\\" in raw:
        raise PathValidationError("backslash_path", "backslashes are not allowed")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise PathValidationError("path_traversal", "absolute paths are not allowed")
    if "//" in raw:
        raise PathValidationError("duplicate_slash", "duplicate slashes are not allowed")
    if raw.endswith("/") or raw.startswith("./") or raw == "." or raw == "..":
        raise PathValidationError("path_traversal", "path traversal is not allowed")
    parts = raw.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise PathValidationError("path_traversal", "path traversal is not allowed")
    return "/".join(parts)


def canonical_document_id(doc_id: str) -> str:
    """Validate and canonicalize a document id against the fixed allowlist."""
    if not isinstance(doc_id, str) or not doc_id:
        raise PathValidationError("invalid_document_id", "invalid document id")
    normalized = validate_relative_path(doc_id, max_length=MAX_DOCUMENT_ID_LENGTH)
    if is_secret_path(normalized):
        raise PathValidationError("secret_path_rejected", "secret, env or token paths are not allowed")
    if normalized in PROJECT_DOCUMENT_ALLOWLIST:
        return normalized
    if normalized.startswith(QUALITY_DOCUMENT_PREFIX):
        if QUALITY_DOCUMENT_RE.fullmatch(normalized) is None:
            raise PathValidationError("document_not_allowed", "document is not allowlisted")
        return normalized
    if normalized.startswith(TASKS_DOCUMENT_PREFIX):
        remainder = normalized[len(TASKS_DOCUMENT_PREFIX):]
        if not remainder.endswith(".md"):
            raise PathValidationError("document_not_allowed", "document is not allowlisted")
        try:
            validate_task_id(remainder[:-3])
        except PathValidationError:
            raise PathValidationError("document_not_allowed", "document is not allowlisted") from None
        return normalized
    raise PathValidationError("document_not_allowed", "document is not allowlisted")


# Backwards-friendly alias used by later dashboard modules/tests.
validate_document_id = canonical_document_id


def project_directory(data_root: str | os.PathLike[str], project_id: str) -> Path:
    """Return the validated project directory path (without requiring existence)."""
    pid = validate_project_id(project_id)
    return resolve_root(data_root) / AUTONOMOUS_DIR / "projects" / pid


def projects_directory(data_root: str | os.PathLike[str]) -> Path:
    return resolve_root(data_root) / AUTONOMOUS_DIR / "projects"


def project_document_relpath(project_id: str, doc_id: str) -> str:
    """Return the data-root relative path for an allowlisted project document."""
    pid = validate_project_id(project_id)
    canonical = canonical_document_id(doc_id)
    return f"{PROJECTS_REL}/{pid}/{canonical}"


def project_config_relpath(project_id: str) -> str:
    pid = validate_project_id(project_id)
    return f"{PROJECTS_REL}/{pid}/{PROJECT_CONFIG_REL}"


def project_state_relpath(project_id: str) -> str:
    pid = validate_project_id(project_id)
    return f"{PROJECTS_REL}/{pid}/{STATE_FILE_REL}"


# --------------------------------------------------------------------------- O_NOFOLLOW helpers

_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_DIRECTORY = getattr(os, "O_DIRECTORY", 0)


def _map_oserror(exc: OSError) -> PathValidationError:
    err = exc.errno
    if err == errno.ELOOP:
        return PathValidationError("symlink_rejected", "symlink path rejected")
    if err in (errno.ENOENT, errno.ENOTDIR):
        return PathNotFoundError()
    if err in (errno.EACCES, errno.EPERM):
        return PathUnreadableError()
    if err == errno.ENAMETOOLONG:
        return PathValidationError("path_too_long", "path is too long")
    return PathValidationError("invalid_path", "path could not be accessed safely")


def _require_existing_directory(data_root: str | os.PathLike[str], rel: str) -> None:
    normalized = validate_relative_path(rel)
    fd = _open_nofollow(data_root, normalized, directory=True)
    try:
        st = os.fstat(fd)
        if not stat.S_ISDIR(st.st_mode):
            raise PathValidationError("not_found", "directory not found")
    finally:
        os.close(fd)


def _lstat_at(dir_fd: int, name: str) -> os.stat_result:
    try:
        return os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except OSError as exc:
        raise _map_oserror(exc) from None


def _open_nofollow(
    base: str | os.PathLike[str],
    rel: str,
    *,
    directory: bool = False,
) -> int:
    """Open a data-root relative path traversing components with O_NOFOLLOW."""
    normalized = validate_relative_path(rel)
    _reject_secret_path(normalized)
    root = resolve_root(base)
    flags_base = os.O_RDONLY | _O_DIRECTORY | _O_CLOEXEC
    flags_dir = os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW | _O_CLOEXEC
    flags_file = os.O_RDONLY | _O_NOFOLLOW | _O_CLOEXEC
    flags_final = flags_dir if directory else flags_file
    cur_fd: int | None = None
    try:
        cur_fd = os.open(str(root), flags_base)
        parts = normalized.split("/")
        for part in parts[:-1]:
            st = _lstat_at(cur_fd, part)
            if stat.S_ISLNK(st.st_mode):
                raise PathValidationError("symlink_rejected", "symlink path rejected")
            if not stat.S_ISDIR(st.st_mode):
                raise PathNotFoundError()
            next_fd = os.open(part, flags_dir, dir_fd=cur_fd)
            os.close(cur_fd)
            cur_fd = next_fd
        final_st = _lstat_at(cur_fd, parts[-1])
        if stat.S_ISLNK(final_st.st_mode):
            raise PathValidationError("symlink_rejected", "symlink path rejected")
        if directory and not stat.S_ISDIR(final_st.st_mode):
            raise PathNotFoundError()
        final_fd = os.open(parts[-1], flags_final, dir_fd=cur_fd)
        os.close(cur_fd)
        cur_fd = None
        return final_fd
    except OSError as exc:
        raise _map_oserror(exc) from None
    finally:
        if cur_fd is not None:
            try:
                os.close(cur_fd)
            except OSError:
                pass


def safe_project_directory(data_root: str | os.PathLike[str], project_id: str) -> Path:
    """Validate and return a project directory; rejects any symlink component."""
    pid = validate_project_id(project_id)
    rel = f"{PROJECTS_REL}/{pid}"
    _require_existing_directory(data_root, rel)
    return resolve_root(data_root) / AUTONOMOUS_DIR / "projects" / pid


def open_regular_fd_no_follow(data_root: str | os.PathLike[str], rel: str) -> int:
    """Open a regular file read-only with component symlink rejection.

    The caller owns and must close the returned descriptor.  Never creates or
    writes files and never opens secret/env/token paths or ``.opencode`` content.
    """
    normalized = validate_relative_path(rel)
    _reject_forbidden_content_path(normalized)
    fd = _open_nofollow(data_root, normalized, directory=False)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise PathValidationError("not_regular_file", "path is not a regular file")
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        raise
    return fd


def safe_read_bytes(
    data_root: str | os.PathLike[str],
    rel: str,
    *,
    max_bytes: int | None = None,
) -> bytes:
    """Read a regular file once, read-only, with O_NOFOLLOW/fstat containment."""
    normalized = validate_relative_path(rel)
    _reject_forbidden_content_path(normalized)
    fd = open_regular_fd_no_follow(data_root, normalized)
    try:
        st = os.fstat(fd)
        if max_bytes is not None and st.st_size > max_bytes:
            raise PathValidationError("payload_too_large", "file exceeds size limit")
        with os.fdopen(fd, "rb", closefd=True) as handle:
            fd = -1
            data = handle.read() if max_bytes is None else handle.read(max_bytes + 1)
        if max_bytes is not None and len(data) > max_bytes:
            raise PathValidationError("payload_too_large", "file exceeds size limit")
        return data
    finally:
        if fd != -1:
            try:
                os.close(fd)
            except OSError:
                pass


# Friendly aliases used by later read-model tasks.
read_regular_file_no_follow = safe_read_bytes
read_bytes_no_follow = safe_read_bytes


def safe_read_project_file(
    data_root: str | os.PathLike[str],
    project_id: str,
    rel_under_project: str,
    *,
    max_bytes: int | None = None,
) -> bytes:
    """Read a validated relative file within a validated project directory."""
    pid = validate_project_id(project_id)
    normalized = validate_relative_path(rel_under_project)
    return safe_read_bytes(data_root, f"{PROJECTS_REL}/{pid}/{normalized}", max_bytes=max_bytes)


def safe_read_state_bytes(
    data_root: str | os.PathLike[str],
    project_id: str,
    *,
    max_bytes: int | None = MAX_STATE_FILE_BYTES,
) -> bytes:
    return safe_read_bytes(data_root, project_state_relpath(project_id), max_bytes=max_bytes)


def read_project_document(
    data_root: str | os.PathLike[str],
    project_id: str,
    doc_id: str,
    *,
    max_bytes: int | None = DOCUMENT_SIZE_CAP_BYTES,
) -> bytes:
    """Read an allowlisted project Markdown document with containment/size cap."""
    return safe_read_bytes(
        data_root,
        project_document_relpath(project_id, doc_id),
        max_bytes=max_bytes,
    )


def list_directory_no_follow(
    data_root: str | os.PathLike[str],
    rel: str,
) -> list[tuple[str, os.stat_result]]:
    """List a directory's immediate entries using lstat (never following symlinks).

    Returns sorted ``(name, lstat_result)`` pairs; unreadable individual entries
    are skipped, while missing/symlinked directory paths raise PathValidationError.
    """
    normalized = validate_relative_path(rel)
    fd = _open_nofollow(data_root, normalized, directory=True)
    entries: list[tuple[str, os.stat_result]] = []
    try:
        names = sorted(os.listdir(fd))
        for name in names:
            try:
                st = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except OSError:
                continue
            entries.append((name, st))
        return entries
    finally:
        os.close(fd)


def lstat_no_follow(
    data_root: str | os.PathLike[str],
    rel: str,
    *,
    allow_directory: bool = False,
) -> dict[str, Any]:
    """Return lstat metadata for a non-secret validation input without following links.

    Rejects secret/env/token paths before any filesystem call, rejects symlink
    components and symlink targets, and never opens or reads file contents.
    """
    normalized = validate_relative_path(rel)
    _reject_secret_path(normalized)
    root = resolve_root(data_root)
    flags_base = os.O_RDONLY | _O_DIRECTORY | _O_CLOEXEC
    flags_dir = os.O_RDONLY | _O_DIRECTORY | _O_NOFOLLOW | _O_CLOEXEC
    cur_fd: int | None = None
    try:
        cur_fd = os.open(str(root), flags_base)
        parts = normalized.split("/")
        for part in parts[:-1]:
            part_st = _lstat_at(cur_fd, part)
            if stat.S_ISLNK(part_st.st_mode):
                raise PathValidationError("symlink_rejected", "symlink path rejected")
            if not stat.S_ISDIR(part_st.st_mode):
                raise PathNotFoundError()
            next_fd = os.open(part, flags_dir, dir_fd=cur_fd)
            os.close(cur_fd)
            cur_fd = next_fd
        final = parts[-1]
        st = _lstat_at(cur_fd, final)
        if stat.S_ISLNK(st.st_mode):
            raise PathValidationError("symlink_rejected", "symlink path rejected")
        if stat.S_ISREG(st.st_mode):
            kind = "file"
        elif stat.S_ISDIR(st.st_mode):
            if not allow_directory:
                raise PathValidationError("not_regular_file", "path is not a regular file")
            kind = "directory"
        else:
            raise PathValidationError("not_regular_file", "path is not a regular file")
        return {
            "path": normalized,
            "type": kind,
            "size": st.st_size,
            "mtime_ns": st.st_mtime_ns,
            "ctime_ns": st.st_ctime_ns,
            "mode": st.st_mode,
            "inode": st.st_ino,
            "device": st.st_dev,
        }
    except OSError as exc:
        raise _map_oserror(exc) from None
    finally:
        if cur_fd is not None:
            try:
                os.close(cur_fd)
            except OSError:
                pass


def lstat_metadata_many(
    data_root: str | os.PathLike[str],
    rels: Iterable[str],
    *,
    allow_directory: bool = False,
) -> dict[str, dict[str, Any]]:
    """Collect lstat/no-follow metadata for a set of non-secret inputs."""
    return {
        rel: lstat_no_follow(data_root, rel, allow_directory=allow_directory)
        for rel in rels
    }


__all__ = [
    "AUTONOMOUS_DIR",
    "FIXED_PROJECT_DOCUMENTS",
    "MAX_RELATIVE_PATH_LENGTH",
    "MAX_DOCUMENT_ID_LENGTH",
    "PROJECT_CONFIG_REL",
    "PROJECT_ID_MAX_LENGTH",
    "PROJECT_ID_RE",
    "PROJECTS_REL",
    "PathNotFoundError",
    "PathUnreadableError",
    "PathValidationError",
    "QUALITY_DOCUMENT_PREFIX",
    "RESIDUAL_TOCTOU_NOTE",
    "ROOT_CONFIG_REL",
    "STATE_FILE_REL",
    "STATE_LOCK_REL",
    "TASKS_DOCUMENT_PREFIX",
    "TASK_ID_MAX_LENGTH",
    "TASK_ID_RE",
    "WAVE_ID_RE",
    "canonical_document_id",
    "is_secret_path",
    "list_directory_no_follow",
    "lstat_metadata_many",
    "lstat_no_follow",
    "open_regular_fd_no_follow",
    "project_config_relpath",
    "project_directory",
    "project_document_relpath",
    "project_state_relpath",
    "projects_directory",
    "read_bytes_no_follow",
    "read_project_document",
    "read_regular_file_no_follow",
    "resolve_root",
    "safe_project_directory",
    "safe_read_bytes",
    "safe_read_project_file",
    "safe_read_state_bytes",
    "validate_document_id",
    "validate_project_id",
    "validate_relative_path",
    "validate_task_id",
    "validate_wave_id",
]
