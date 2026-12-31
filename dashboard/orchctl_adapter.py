"""Read-only ``orchctl`` subprocess adapter with caching and scrubbing.

This module is the only sanctioned bridge between the dashboard and the
authoritative engine ``orchestration/orchctl.py``.  It can run exactly the
read-only subcommands ``validate``, ``recover`` and ``status`` for a validated
project id, with a fixed argv, ``shell=False``, a minimal sanitized environment,
a combined process deadline and bounded stdout/stderr.

Safety and lifecycle properties
-------------------------------
* Lock usability pre-check (zero spawn/creation/modification): ``.autonomous``
  must be a real directory and ``.autonomous/.lock`` must be an existing regular
  non-symlink file that is usable read/write for ``orchctl``'s ``open(a+)``.
  Mode bits are checked in addition to ``os.access`` so a mode-``0444`` lock is
  rejected even when the process runs as root.  The adapter never creates or
  modifies the lock.
* Input-fingerprint cache: only ``state.json`` content (for the canonical
  revision) is read; validation inputs are fingerprinted from lstat/no-follow
  metadata only (project/root config, catalog, ``.opencode/agents`` definitions,
  non-secret ``.opencode/plugins/model-lock.ts`` and ``opencode.json``).  Secret,
  token and symlink paths are rejected before any filesystem access and the
  runtime-token path is never opened or statted.  Cache TTL is short and
  degraded/transient/timeout/STATE.md-sync/validation errors are never stored in
  the TTL cache.
* Post-invocation verification: after every engine subprocess returns, the
  current state revision and validation-input fingerprint are re-read with the
  same helpers and compared with the pre-invocation observation.  A payload is
  parsed, returned and cached only when both still match the cache key (so
  ``meta.revision``/``meta.fingerprint`` always describe the verified inputs).
  If either changed during the invocation, the stale payload is discarded and
  the invocation retries once under the newly observed key (at most two
  subprocesses, each bounded by the combined deadline and the global
  semaphore).  If the second attempt is still unstable, a sanitized structured
  503 ``engine_degraded`` transient result is returned with no payload and
  nothing cached or debounced.
* Concurrency: a process-global semaphore caps concurrent engine subprocesses
  at ``ORCHCTL_SEMAPHORE_MAX`` (structured 503 ``service_unavailable`` on
  saturation), requests for the same cache key are single-flight, and a
  per-project/input-key debounce window prevents spawn storms for successful,
  non-degraded canonical results.  Degraded/transient/failed results are never
  TTL-cached and never debounce-reused, so a repaired result is observed on the
  next request; a changed state revision or input fingerprint is never
  debounced, so invalidation is immediate.
* Scrubbing: every stdout/stderr/error field is recursively redacted and
  scrubbed with the pure helpers in ``dashboard.redaction`` / ``dashboard.errors``
  before it is returned or logged (token path/hash/value, absolute paths,
  tracebacks/raw stderr, session identifiers).  Raw stderr is never returned.

Downstream read-model tasks (T-009/T-010) reuse :class:`OrchctlAdapter` and
must not duplicate ``model_consistency`` logic: the adapter returns the
canonical engine output unchanged apart from normalization and redaction.
"""
from __future__ import annotations

import hashlib
import json
import os
import selectors
import stat
import subprocess
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from . import errors, paths, redaction, store
from .config import (
    DashboardConfig,
    MAX_STATE_FILE_BYTES,
    ORCHCTL_CACHE_MAX_ENTRIES,
    ORCHCTL_CACHE_TTL_SECONDS,
    ORCHCTL_COMBINED_DEADLINE_SECONDS,
    ORCHCTL_DEBOUNCE_SECONDS,
    ORCHCTL_MAX_OUTPUT_BYTES,
    ORCHCTL_READONLY_SUBCOMMANDS,
    ORCHCTL_SEMAPHORE_MAX,
    utc_now,
)

# --------------------------------------------------------------------------- constants

ORCHCTL_SCRIPT_REL = "orchestration/orchctl.py"
PYTHON_EXECUTABLE = "python3"
CATALOG_REL = "orchestration/agent-catalog.json"
PLUGIN_TS_REL = ".opencode/plugins/model-lock.ts"
AGENTS_DIR_REL = ".opencode/agents"
OPENCODE_JSON_REL = "opencode.json"

CODE_LOCK_UNAVAILABLE = "lock_unavailable"
CODE_ENGINE_TIMEOUT = "engine_timeout"
CODE_ENGINE_DEGRADED = "engine_degraded"
CODE_SERVICE_UNAVAILABLE = "service_unavailable"
CODE_INVALID_REQUEST = "invalid_request"

LOCK_UNAVAILABLE_MESSAGE = "engine lock is unavailable"
TIMEOUT_MESSAGE = "engine invocation timed out"
ENGINE_OUTPUT_OVERFLOW_MESSAGE = "engine output exceeded limit"
ENGINE_SATURATED_MESSAGE = "engine concurrency limit reached"
ENGINE_INVALID_OUTPUT_MESSAGE = "engine returned invalid output"
ENGINE_MALFORMED_OUTPUT_MESSAGE = "engine returned malformed output"
ENGINE_FAILED_TEMPLATE = "engine command failed with exit code {code}"
ENGINE_SPAWN_FAILED_MESSAGE = "engine invocation failed"
ENGINE_INPUT_REJECTED_TEMPLATE = "engine input rejected: {reason}"
ENGINE_INPUT_CHANGED_MESSAGE = "engine input changed during invocation"
ENGINE_INPUT_REVERIFY_FAILED_MESSAGE = "engine input could not be re-verified after invocation"

# Initial invocation plus at most one bounded retry when the state revision or
# validation-input fingerprint changes while the engine subprocess runs.
MAX_INPUT_VERIFY_ATTEMPTS = 2

ALLOWED_ENV_KEYS = frozenset({"PATH", "LANG", "LC_ALL"})
_FINGERPRINT_FIELDS = ("type", "size", "mtime_ns", "ctime_ns", "mode", "inode", "device")
_VALIDATED_FINGERPRINT_FILES = (
    paths.ROOT_CONFIG_REL,
    CATALOG_REL,
    PLUGIN_TS_REL,
    OPENCODE_JSON_REL,
)

# Process-global cap shared by every adapter instance in this process.
_GLOBAL_SEMAPHORE = threading.BoundedSemaphore(ORCHCTL_SEMAPHORE_MAX)


# --------------------------------------------------------------------------- result types


@dataclass(frozen=True)
class SpawnOutcome:
    """Outcome of one bounded engine subprocess execution."""

    exit_code: int | None = None
    stdout: bytes = b""
    stderr: bytes = b""
    timed_out: bool = False
    overflow: bool = False
    spawn_error: str | None = None


@dataclass(frozen=True)
class LockCheck:
    """Result of the read-only lock usability pre-check."""

    usable: bool
    reason: str | None = None


@dataclass(frozen=True)
class AdapterResult:
    """Structured result of an adapter invocation.

    ``ok`` is True when the engine returned a valid canonical payload, including
    ``orchctl validate`` exit 1 with canonical ``ok:false`` validation errors
    (``degraded`` True, ``error_code`` None, HTTP-style status 200).  Engine,
    lock, timeout, saturation and input failures set ``ok`` False, a stable
    ``error_code`` and a documented HTTP-style ``status_code`` (503/400).
    """

    ok: bool
    degraded: bool
    error_code: str | None
    error_message: str | None
    status_code: int
    data: dict[str, Any] | None
    meta: dict[str, Any]
    details: dict[str, Any] | None = None

    @property
    def validation(self) -> dict[str, Any] | None:
        validation = self.data.get("validation") if isinstance(self.data, dict) else None
        return validation if isinstance(validation, dict) else None

    @property
    def model_lock(self) -> dict[str, Any] | None:
        lock = self.data.get("model_lock") if isinstance(self.data, dict) else None
        return lock if isinstance(lock, dict) else None

    @property
    def model_consistency(self) -> dict[str, Any] | None:
        consistency = self.data.get("model_consistency") if isinstance(self.data, dict) else None
        return consistency if isinstance(consistency, dict) else None

    @property
    def next_actions(self) -> list[Any]:
        actions = self.data.get("next_actions") if isinstance(self.data, dict) else None
        return list(actions) if isinstance(actions, list) else []

    @property
    def cached_at(self) -> str | None:
        return self.meta.get("cached_at")

    @property
    def fingerprint(self) -> str | None:
        return self.meta.get("fingerprint")

    @property
    def revision(self) -> str | None:
        return self.meta.get("revision")

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "degraded": self.degraded,
            "error_code": self.error_code,
            "error_message": self.error_message,
            "status_code": self.status_code,
            "data": self.data,
            "meta": dict(self.meta),
            "details": dict(self.details) if isinstance(self.details, dict) else None,
        }


@dataclass
class _CacheEntry:
    result: AdapterResult
    cached_at_dt: datetime


@dataclass
class _LastAttempt:
    at: datetime
    result: AdapterResult


class _Flight:
    def __init__(self) -> None:
        self.event = threading.Event()
        self.result: AdapterResult | None = None


# --------------------------------------------------------------------------- clock helpers


def _coerce_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    return utc_now()


def _coerce_config(
    config_or_root: DashboardConfig | str | os.PathLike[str],
) -> tuple[Path, Callable[[], datetime]]:
    if isinstance(config_or_root, DashboardConfig):
        return Path(config_or_root.data_root), config_or_root.clock
    return paths.resolve_root(config_or_root), utc_now


# --------------------------------------------------------------------------- lock pre-check


def _lock_reason_from_path_error(exc: paths.PathValidationError, *, kind: str) -> str:
    code = getattr(exc, "code", "invalid_path")
    if kind == "autonomous":
        if code == "not_found":
            return "autonomous_dir_missing"
        if code == "symlink_rejected":
            return "autonomous_dir_symlink"
        if code == "not_regular_file":
            return "autonomous_dir_not_directory"
        return "autonomous_dir_unusable"
    if code == "not_found":
        return "lock_missing"
    if code == "symlink_rejected":
        return "lock_symlink"
    if code == "not_regular_file":
        return "lock_not_regular"
    if code == "secret_path_rejected":
        return "lock_unusable"
    return "lock_unusable"


def check_lock_usability(data_root: str | os.PathLike[str]) -> LockCheck:
    """Verify ``.autonomous/.lock`` is usable without spawning or creating it.

    Relies on ``lstat``/no-follow metadata plus mode bits and ``os.access``.  It
    never opens the lock for write, never chmods, never creates ``.autonomous``
    or ``.lock`` and never follows a symlink.
    """
    try:
        auto_meta = paths.lstat_no_follow(data_root, paths.AUTONOMOUS_DIR, allow_directory=True)
    except paths.PathValidationError as exc:
        return LockCheck(False, _lock_reason_from_path_error(exc, kind="autonomous"))
    except OSError:
        return LockCheck(False, "autonomous_dir_unusable")
    if auto_meta.get("type") != "directory":
        return LockCheck(False, "autonomous_dir_not_directory")

    try:
        lock_meta = paths.lstat_no_follow(data_root, paths.STATE_LOCK_REL)
    except paths.PathValidationError as exc:
        return LockCheck(False, _lock_reason_from_path_error(exc, kind="lock"))
    except OSError:
        return LockCheck(False, "lock_unusable")

    if lock_meta.get("type") != "file":
        return LockCheck(False, "lock_not_regular")
    mode = int(lock_meta.get("mode", 0))
    # ``orchctl`` opens the lock with "a+" (read+write).  Check permission bits
    # directly so mode 0444 is rejected even for root where os.access may allow.
    if (mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)) == 0:
        return LockCheck(False, "lock_not_writable")
    if (mode & (stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)) == 0:
        return LockCheck(False, "lock_not_readable")

    root = paths.resolve_root(data_root)
    lock_path = root / paths.AUTONOMOUS_DIR / ".lock"
    try:
        if not os.access(lock_path, os.R_OK | os.W_OK):
            return LockCheck(False, "lock_not_accessible")
    except OSError:
        return LockCheck(False, "lock_unusable")
    return LockCheck(True, None)


# --------------------------------------------------------------------------- fingerprints


def _meta_digest(meta: Mapping[str, Any]) -> dict[str, Any]:
    return {key: meta.get(key) for key in _FINGERPRINT_FIELDS if key in meta}


def _stat_digest(st: os.stat_result, *, reject_symlink: bool = True) -> dict[str, Any]:
    if stat.S_ISLNK(st.st_mode):
        if reject_symlink:
            raise paths.PathValidationError("symlink_rejected", "symlink path rejected")
        return {"type": "symlink"}
    if stat.S_ISREG(st.st_mode):
        kind = "file"
    elif stat.S_ISDIR(st.st_mode):
        kind = "directory"
    else:
        kind = "other"
    return {
        "type": kind,
        "size": st.st_size,
        "mtime_ns": st.st_mtime_ns,
        "ctime_ns": st.st_ctime_ns,
        "mode": st.st_mode,
        "inode": st.st_ino,
        "device": st.st_dev,
    }


def _list_agents_metadata(data_root: str | Path, agents_rel: str) -> dict[str, Any]:
    """List agent definition metadata without reading content or statting secrets."""
    open_nofollow = getattr(paths, "_open_nofollow")
    fd = open_nofollow(data_root, agents_rel, directory=True)
    try:
        entries: dict[str, Any] = {}
        for name in sorted(os.listdir(fd)):
            rel = f"{agents_rel}/{name}"
            # Reject secret/token-like names before any per-entry stat.
            if paths.is_secret_path(rel):
                raise paths.PathValidationError(
                    "secret_path_rejected",
                    "secret, env or token paths are not allowed",
                )
            try:
                st = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except OSError:
                raise paths.PathValidationError(
                    "invalid_path", "agent definition metadata unavailable"
                ) from None
            digest = _stat_digest(st)
            if digest.get("type") not in ("file", "directory"):
                raise paths.PathValidationError(
                    "not_regular_file", "agent definition is not a regular file"
                )
            if digest.get("type") == "directory":
                raise paths.PathValidationError(
                    "not_regular_file", "agent definition is not a regular file"
                )
            entries[name] = digest
        return entries
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def compute_input_fingerprint(
    data_root: str | os.PathLike[str], project_id: str
) -> str:
    """Return the metadata-only fingerprint of validation inputs.

    Raises :class:`dashboard.paths.PathValidationError` for symlink, secret or
    otherwise unsafe inputs.  Only lstat/no-follow metadata is collected; no
    file contents are read and the runtime-token path is never touched.
    """
    pid = paths.validate_project_id(project_id)
    files: list[str] = [
        paths.project_config_relpath(pid),
        *_VALIDATED_FINGERPRINT_FILES,
    ]
    record: dict[str, Any] = {}
    for rel in files:
        if paths.is_secret_path(rel):
            raise paths.PathValidationError(
                "secret_path_rejected", "secret, env or token paths are not allowed"
            )
        try:
            meta = paths.lstat_no_follow(data_root, rel)
        except paths.PathNotFoundError:
            record[rel] = {"missing": True}
            continue
        except paths.PathValidationError:
            raise
        except OSError:
            raise paths.PathValidationError("unreadable", "input metadata unavailable") from None
        record[rel] = _meta_digest(meta)

    agents_rel = AGENTS_DIR_REL
    try:
        dir_meta = paths.lstat_no_follow(data_root, agents_rel, allow_directory=True)
    except paths.PathNotFoundError:
        record[agents_rel] = {"missing": True}
    except paths.PathValidationError:
        raise
    except OSError:
        raise paths.PathValidationError("unreadable", "agent directory metadata unavailable") from None
    else:
        if dir_meta.get("type") != "directory":
            raise paths.PathValidationError("not_regular_file", "agent directory is not a directory")
        record[agents_rel] = _meta_digest(dir_meta)
        record[f"{agents_rel}/"] = _list_agents_metadata(data_root, agents_rel)

    canonical = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _current_state_revision(data_root: str | Path, project_id: str) -> str:
    with store.shared_state_lock(data_root):
        state_bytes = paths.safe_read_state_bytes(
            data_root, project_id, max_bytes=MAX_STATE_FILE_BYTES
        )
    return store.compute_revision(state_bytes)


# --------------------------------------------------------------------------- process invocation


def build_orchctl_argv(project_id: str, subcommand: str) -> list[str]:
    """Validate and return the fixed read-only engine argv."""
    pid = paths.validate_project_id(project_id)
    if not isinstance(subcommand, str) or subcommand not in ORCHCTL_READONLY_SUBCOMMANDS:
        raise ValueError("unsupported orchctl subcommand")
    return [PYTHON_EXECUTABLE, "-B", ORCHCTL_SCRIPT_REL, "--project", pid, subcommand]


def sanitized_subprocess_env(base_env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return a minimal PATH/locale-only environment for the engine subprocess."""
    source = os.environ if base_env is None else base_env
    path_value = source.get("PATH") or "/usr/local/bin:/usr/bin:/bin"
    return {
        "PATH": path_value,
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    }


def default_process_runner(
    argv: list[str],
    *,
    cwd: str | os.PathLike[str],
    env: Mapping[str, str],
    deadline_seconds: float,
    max_output_bytes: int,
) -> SpawnOutcome:
    """Run one engine subprocess with shell=False, deadline and bounded output."""
    try:
        proc = subprocess.Popen(
            list(argv),
            cwd=str(cwd),
            env=dict(env),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
            close_fds=True,
            bufsize=0,
        )
    except OSError as exc:
        return SpawnOutcome(spawn_error=str(exc))

    stdout_handle = proc.stdout
    stderr_handle = proc.stderr
    if stdout_handle is None or stderr_handle is None:  # pragma: no cover - PIPE always returns handles
        try:
            proc.kill()
        except OSError:
            pass
        return SpawnOutcome(spawn_error="engine output pipes unavailable")

    stdout_fd = stdout_handle.fileno()
    stderr_fd = stderr_handle.fileno()
    try:
        os.set_blocking(stdout_fd, False)
        os.set_blocking(stderr_fd, False)
    except (AttributeError, OSError):  # pragma: no cover - platform fallback
        pass

    selector = selectors.DefaultSelector()
    selector.register(stdout_fd, selectors.EVENT_READ, "stdout")
    selector.register(stderr_fd, selectors.EVENT_READ, "stderr")

    stdout_buf = bytearray()
    stderr_buf = bytearray()
    deadline = time.monotonic() + max(0.0, float(deadline_seconds))
    timed_out = False
    overflow = False
    open_streams = 2

    def _append(target: bytearray, chunk: bytes) -> bool:
        total_used = len(stdout_buf) + len(stderr_buf)
        remaining_capacity = max_output_bytes - total_used
        if remaining_capacity < 0:
            return False
        if len(chunk) > remaining_capacity:
            if remaining_capacity > 0:
                target.extend(chunk[:remaining_capacity])
            return True
        target.extend(chunk)
        return False

    try:
        while open_streams > 0:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                break
            events = selector.select(remaining)
            if not events:
                if time.monotonic() >= deadline:
                    timed_out = True
                    break
                continue
            for key, _mask in events:
                fd = key.fd
                tag = key.data
                try:
                    chunk = os.read(fd, 65536)
                except BlockingIOError:
                    continue
                except OSError:
                    chunk = b""
                if not chunk:
                    try:
                        selector.unregister(fd)
                    except KeyError:
                        pass
                    open_streams -= 1
                    continue
                target = stdout_buf if tag == "stdout" else stderr_buf
                if _append(target, chunk):
                    overflow = True
                    break
            if overflow:
                break

        if not timed_out and not overflow:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
            else:
                try:
                    proc.wait(timeout=remaining)
                except subprocess.TimeoutExpired:
                    timed_out = True

        if timed_out or overflow:
            if proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass
            try:
                proc.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                pass

        return SpawnOutcome(
            exit_code=proc.returncode,
            stdout=bytes(stdout_buf),
            stderr=bytes(stderr_buf),
            timed_out=timed_out,
            overflow=overflow,
        )
    finally:
        try:
            selector.close()
        except Exception:
            pass
        for handle in (stdout_handle, stderr_handle):
            try:
                handle.close()
            except Exception:
                pass
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(timeout=0.5)
            except Exception:
                pass


# --------------------------------------------------------------------------- scrubbing / parsing


def _safe_error_message(value: Any, data_root: str | Path) -> str:
    raw = redaction.scrub_engine_text(value, data_root=data_root)
    cleaned = errors.sanitize_error_text(raw, data_root=data_root, max_length=500)
    return cleaned or "error"


def _scrub_strings(value: Any, data_root: str | Path) -> Any:
    if isinstance(value, str):
        return redaction.scrub_engine_text(value, data_root=data_root)
    if isinstance(value, list):
        return [_scrub_strings(item, data_root=data_root) for item in value]
    if isinstance(value, tuple):
        return [_scrub_strings(item, data_root=data_root) for item in value]
    if isinstance(value, dict):
        return {
            key: _scrub_strings(item, data_root=data_root)
            for key, item in value.items()
        }
    return value


def _sanitize_engine_payload(payload: Any, data_root: str | Path) -> Any:
    redacted = redaction.redact(payload, data_root=data_root)
    return _scrub_strings(redacted, data_root=data_root)


def _extract_engine_error(
    stderr_text: str,
    stdout_text: str,
    *,
    exit_code: int | None,
    data_root: str | Path,
) -> str:
    """Extract only a structured sanitized error; never return raw stderr."""
    for text in (stderr_text.strip(), stdout_text.strip()):
        if not text or not text.startswith("{"):
            continue
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict) and isinstance(parsed.get("error"), str) and parsed["error"].strip():
            return _safe_error_message(parsed["error"], data_root)
    code = exit_code if isinstance(exit_code, int) else "unknown"
    return _safe_error_message(ENGINE_FAILED_TEMPLATE.format(code=code), data_root)


def _normalize_payload(
    subcommand: str, sanitized: Mapping[str, Any]
) -> dict[str, Any] | None:
    if not isinstance(sanitized, dict):
        return None
    model_lock = sanitized.get("model_lock")
    model_consistency = sanitized.get("model_consistency")
    if not isinstance(model_lock, dict) or not isinstance(model_consistency, dict):
        return None
    out: dict[str, Any] = dict(sanitized)
    if subcommand == "validate":
        ok = sanitized.get("ok")
        errors_list = sanitized.get("errors")
        warnings_list = sanitized.get("warnings")
        if not isinstance(ok, bool) or not isinstance(errors_list, list) or not isinstance(warnings_list, list):
            return None
        counts = sanitized.get("counts")
        if not isinstance(counts, dict):
            counts = {"errors": len(errors_list), "warnings": len(warnings_list)}
        out["validation"] = {
            "ok": ok,
            "errors": list(errors_list),
            "warnings": list(warnings_list),
            "counts": dict(counts),
        }
    elif subcommand == "recover":
        errors_list = sanitized.get("validation_errors")
        warnings_list = sanitized.get("warnings")
        actions = sanitized.get("next_actions")
        if not isinstance(errors_list, list) or not isinstance(warnings_list, list) or not isinstance(actions, list):
            return None
        out["validation"] = {
            "ok": not errors_list,
            "errors": list(errors_list),
            "warnings": list(warnings_list),
            "counts": {"errors": len(errors_list), "warnings": len(warnings_list)},
        }
    elif subcommand == "status":
        if not isinstance(sanitized.get("next_actions"), list):
            return None
    return out


def _is_canonical_degraded(
    subcommand: str, data: Mapping[str, Any]
) -> bool:
    if subcommand == "validate":
        validation = data.get("validation")
        return not (isinstance(validation, dict) and validation.get("ok") is True)
    if subcommand == "recover":
        validation = data.get("validation")
        return not (isinstance(validation, dict) and validation.get("ok") is True)
    # status: a failing model-consistency summary is unhealthy/degraded.
    consistency = data.get("model_consistency")
    if not isinstance(consistency, dict):
        return True
    if consistency.get("pass") is not True:
        return True
    overall = consistency.get("overall")
    return overall not in ("VERIFIED", "CONFIGURATION_VERIFIED")


# --------------------------------------------------------------------------- adapter


class OrchctlAdapter:
    """Read-only bridge to ``orchestration/orchctl.py`` with bounded caching."""

    def __init__(
        self,
        config_or_root: DashboardConfig | str | os.PathLike[str],
        *,
        runner: Callable[..., SpawnOutcome] | None = None,
        clock: Callable[[], datetime] | None = None,
        deadline_seconds: float = ORCHCTL_COMBINED_DEADLINE_SECONDS,
        debounce_seconds: float = ORCHCTL_DEBOUNCE_SECONDS,
        cache_ttl_seconds: float = ORCHCTL_CACHE_TTL_SECONDS,
        cache_max_entries: int = ORCHCTL_CACHE_MAX_ENTRIES,
        max_output_bytes: int = ORCHCTL_MAX_OUTPUT_BYTES,
        semaphore: threading.BoundedSemaphore | None = None,
    ) -> None:
        data_root, config_clock = _coerce_config(config_or_root)
        self.data_root: Path = data_root
        self.clock: Callable[[], datetime] = clock or config_clock
        self.runner: Callable[..., SpawnOutcome] = runner or default_process_runner
        self.deadline_seconds: float = float(deadline_seconds)
        self.debounce_seconds: float = float(debounce_seconds)
        self.cache_ttl_seconds: float = float(cache_ttl_seconds)
        self.cache_max_entries: int = max(1, int(cache_max_entries))
        self.max_output_bytes: int = max(1, int(max_output_bytes))
        self.semaphore: threading.BoundedSemaphore = semaphore or _GLOBAL_SEMAPHORE

        self._lock = threading.RLock()
        self._cache: "OrderedDict[tuple[str, str, str, str], _CacheEntry]" = OrderedDict()
        self._inflight: dict[tuple[str, str, str, str], _Flight] = {}
        self._last_attempts: dict[tuple[str, str, str, str], _LastAttempt] = {}
        self._spawn_count = 0

    # ------------------------------------------------------------------ public properties

    @property
    def spawn_count(self) -> int:
        with self._lock:
            return self._spawn_count

    def clear_cache(self) -> None:
        """Clear in-memory cache/debounce state (no filesystem effects)."""
        with self._lock:
            self._cache.clear()
            self._last_attempts.clear()

    # ------------------------------------------------------------------ metadata

    def _now(self) -> datetime:
        return _coerce_datetime(self.clock())

    def _base_meta(
        self,
        *,
        subcommand: str,
        cache_status: str,
        cached_at: str | None = None,
        fingerprint: str | None = None,
        revision: str | None = None,
        refreshing: bool = False,
        spawned: bool = False,
        debounced: bool = False,
        single_flight: bool = False,
        cached: bool = False,
        cacheable: bool = False,
        exit_code: int | None = None,
        duration_ms: float | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            spawn_count = self._spawn_count
        return {
            "cached_at": cached_at,
            "fingerprint": fingerprint,
            "revision": revision,
            "refreshing": refreshing,
            "cache_status": cache_status,
            "cache_ttl_seconds": self.cache_ttl_seconds,
            "debounce_seconds": self.debounce_seconds,
            "combined_deadline_seconds": self.deadline_seconds,
            "semaphore_max": ORCHCTL_SEMAPHORE_MAX,
            "max_output_bytes": self.max_output_bytes,
            "subcommand": subcommand,
            "spawned": spawned,
            "spawn_count": spawn_count,
            "debounced": debounced,
            "single_flight": single_flight,
            "cached": cached,
            "cacheable": cacheable,
            "exit_code": exit_code,
            "duration_ms": duration_ms,
            "requested_revision": revision,
            "requested_fingerprint": fingerprint,
        }

    def _failure(
        self,
        code: str,
        message: str,
        *,
        status_code: int,
        degraded: bool,
        meta: dict[str, Any],
        details: Mapping[str, Any] | None = None,
    ) -> AdapterResult:
        return AdapterResult(
            ok=False,
            degraded=degraded,
            error_code=code,
            error_message=_safe_error_message(message, self.data_root),
            status_code=status_code,
            data=None,
            meta=meta,
            details=dict(details) if details is not None else None,
        )

    # ------------------------------------------------------------------ invoke

    def invoke(self, project_id: str, subcommand: str) -> AdapterResult:
        """Run one allowed read-only subcommand for a validated project id."""
        if not isinstance(subcommand, str) or subcommand not in ORCHCTL_READONLY_SUBCOMMANDS:
            meta = self._base_meta(subcommand="invalid", cache_status="unavailable")
            return self._failure(
                CODE_INVALID_REQUEST,
                "unsupported orchctl subcommand",
                status_code=400,
                degraded=False,
                meta=meta,
            )
        try:
            pid = paths.validate_project_id(project_id)
        except paths.PathValidationError as exc:
            meta = self._base_meta(subcommand=subcommand, cache_status="unavailable")
            return self._failure(
                exc.code,
                exc.message,
                status_code=errors.status_for_error(exc.code),
                degraded=False,
                meta=meta,
            )

        lock_check = check_lock_usability(self.data_root)
        if not lock_check.usable:
            meta = self._base_meta(subcommand=subcommand, cache_status="unavailable")
            return self._failure(
                CODE_LOCK_UNAVAILABLE,
                LOCK_UNAVAILABLE_MESSAGE,
                status_code=503,
                degraded=True,
                meta=meta,
                details={
                    "reason": lock_check.reason or "lock_unusable",
                    "cache_ttl_seconds": self.cache_ttl_seconds,
                    "debounce_seconds": self.debounce_seconds,
                },
            )

        revision: str | None = None
        fingerprint: str | None = None
        try:
            revision = _current_state_revision(self.data_root, pid)
            fingerprint = compute_input_fingerprint(self.data_root, pid)
        except paths.PathValidationError as exc:
            reason = exc.code or "invalid_input"
            meta = self._base_meta(
                subcommand=subcommand,
                cache_status="unavailable",
                fingerprint=None,
                revision=revision,
            )
            return self._failure(
                CODE_ENGINE_DEGRADED,
                ENGINE_INPUT_REJECTED_TEMPLATE.format(reason=reason),
                status_code=503,
                degraded=True,
                meta=meta,
                details={
                    "reason": reason,
                    "cache_ttl_seconds": self.cache_ttl_seconds,
                    "debounce_seconds": self.debounce_seconds,
                },
            )
        except OSError:
            meta = self._base_meta(
                subcommand=subcommand,
                cache_status="unavailable",
                fingerprint=None,
                revision=revision,
            )
            return self._failure(
                CODE_ENGINE_DEGRADED,
                "engine input unavailable",
                status_code=503,
                degraded=True,
                meta=meta,
                details={
                    "reason": "input_unavailable",
                    "cache_ttl_seconds": self.cache_ttl_seconds,
                    "debounce_seconds": self.debounce_seconds,
                },
            )

        assert revision is not None and fingerprint is not None
        cache_key = (pid, subcommand, revision, fingerprint)

        now_dt = self._now()
        waiter_flight: _Flight | None = None
        leader_flight: _Flight | None = None
        with self._lock:
            entry = self._cache.get(cache_key)
            if entry is not None:
                age = (now_dt - entry.cached_at_dt).total_seconds()
                # Defensive alignment: only serve a cache hit whose stored meta
                # still names the exact key revision/fingerprint.
                if (
                    0.0 <= age < self.cache_ttl_seconds
                    and entry.result.meta.get("revision") == revision
                    and entry.result.meta.get("fingerprint") == fingerprint
                ):
                    self._cache.move_to_end(cache_key)
                    meta = dict(entry.result.meta)
                    meta.update(
                        {
                            "cache_status": "hit",
                            "spawned": False,
                            "cached": True,
                            "debounced": False,
                            "single_flight": False,
                            "refreshing": False,
                            "spawn_count": self._spawn_count,
                        }
                    )
                    return replace(entry.result, meta=meta)
                self._cache.pop(cache_key, None)
            flight = self._inflight.get(cache_key)
            if flight is not None:
                waiter_flight = flight
            else:
                flight = _Flight()
                self._inflight[cache_key] = flight
                leader_flight = flight

        if waiter_flight is not None:
            completed = waiter_flight.event.wait(
                timeout=max(5.0, self.deadline_seconds + 2.0)
            )
            if not completed or waiter_flight.result is None:
                meta = self._base_meta(
                    subcommand=subcommand,
                    cache_status="saturated",
                    fingerprint=fingerprint,
                    revision=revision,
                )
                return self._failure(
                    CODE_SERVICE_UNAVAILABLE,
                    "engine invocation wait timed out",
                    status_code=503,
                    degraded=True,
                    meta=meta,
                    details={"reason": "inflight_wait_timeout"},
                )
            leader_result = waiter_flight.result
            # A leader may have retried under a newer revision/fingerprint after
            # concurrent mutation.  Never hand its payload to a waiter that keyed
            # a different pre-invocation observation; return a non-cached transient
            # failure instead (the caller may re-read and retry).
            if (
                leader_result.meta.get("revision") != revision
                or leader_result.meta.get("fingerprint") != fingerprint
            ):
                meta = self._base_meta(
                    subcommand=subcommand,
                    cache_status="miss",
                    fingerprint=None,
                    revision=None,
                )
                return self._failure(
                    CODE_ENGINE_DEGRADED,
                    ENGINE_INPUT_CHANGED_MESSAGE,
                    status_code=503,
                    degraded=True,
                    meta=meta,
                    details={
                        "reason": "input_changed_during_invocation",
                        "cache_ttl_seconds": self.cache_ttl_seconds,
                        "debounce_seconds": self.debounce_seconds,
                    },
                )
            meta = dict(leader_result.meta)
            meta.update(
                {
                    "cache_status": "single_flight",
                    "spawned": False,
                    "cached": False,
                    "debounced": False,
                    "single_flight": True,
                    "refreshing": False,
                    "spawn_count": self.spawn_count,
                }
            )
            return replace(leader_result, meta=meta)

        assert leader_flight is not None
        return self._leader_execute(
            pid=pid,
            subcommand=subcommand,
            revision=revision,
            fingerprint=fingerprint,
            cache_key=cache_key,
            flight=leader_flight,
        )

    def validate(self, project_id: str) -> AdapterResult:
        return self.invoke(project_id, "validate")

    def recover(self, project_id: str) -> AdapterResult:
        return self.invoke(project_id, "recover")

    def status(self, project_id: str) -> AdapterResult:
        return self.invoke(project_id, "status")

    # ------------------------------------------------------------------ leader path

    def _leader_execute(
        self,
        *,
        pid: str,
        subcommand: str,
        revision: str,
        fingerprint: str,
        cache_key: tuple[str, str, str, str],
        flight: _Flight,
    ) -> AdapterResult:
        try:
            result = self._leader_body(
                pid=pid,
                subcommand=subcommand,
                revision=revision,
                fingerprint=fingerprint,
                cache_key=cache_key,
            )
        except Exception as exc:  # noqa: BLE001 - sanitized boundary
            meta = self._base_meta(
                subcommand=subcommand,
                cache_status="miss",
                fingerprint=fingerprint,
                revision=revision,
            )
            result = self._failure(
                CODE_ENGINE_DEGRADED,
                f"engine invocation error: {type(exc).__name__}",
                status_code=503,
                degraded=True,
                meta=meta,
                details={
                    "reason": "internal_adapter_error",
                    "cache_ttl_seconds": self.cache_ttl_seconds,
                    "debounce_seconds": self.debounce_seconds,
                },
            )
        flight.result = result
        with self._lock:
            if self._inflight.get(cache_key) is flight:
                self._inflight.pop(cache_key, None)
        flight.event.set()
        return result

    def _leader_body(
        self,
        *,
        pid: str,
        subcommand: str,
        revision: str,
        fingerprint: str,
        cache_key: tuple[str, str, str, str],
    ) -> AdapterResult:
        # Per-project/input-key debounce: suppress repeated spawns for the same
        # project and exact input state within the debounce window, but ONLY for
        # successful, non-degraded canonical results.  Degraded/transient/
        # timeout/STATE.md-sync/validation errors are never stored for debounce
        # reuse (or TTL-cached), so a repaired result is observed on the very next
        # request.  A changed revision/fingerprint has a different cache key and is
        # never debounced either.
        now_dt = self._now()
        with self._lock:
            last = self._last_attempts.get(cache_key)
            if (
                last is not None
                and last.result.ok
                and not last.result.degraded
                and last.result.error_code is None
                and last.result.data is not None
                and last.result.meta.get("revision") == revision
                and last.result.meta.get("fingerprint") == fingerprint
            ):
                age = (now_dt - last.at).total_seconds()
                if 0.0 <= age < self.debounce_seconds:
                    meta = dict(last.result.meta)
                    meta.update(
                        {
                            "cache_status": "debounced",
                            "spawned": False,
                            "cached": False,
                            "debounced": True,
                            "single_flight": False,
                            "refreshing": False,
                            "spawn_count": self._spawn_count,
                        }
                    )
                    return replace(last.result, meta=meta)

        argv = build_orchctl_argv(pid, subcommand)
        if not self.semaphore.acquire(blocking=False):
            meta = self._base_meta(
                subcommand=subcommand,
                cache_status="saturated",
                fingerprint=fingerprint,
                revision=revision,
            )
            return self._failure(
                CODE_SERVICE_UNAVAILABLE,
                ENGINE_SATURATED_MESSAGE,
                status_code=503,
                degraded=True,
                meta=meta,
                details={
                    "reason": "semaphore_saturated",
                    "cache_ttl_seconds": self.cache_ttl_seconds,
                    "debounce_seconds": self.debounce_seconds,
                },
            )
        try:
            return self._spawn_verified(
                pid=pid,
                subcommand=subcommand,
                argv=argv,
                revision=revision,
                fingerprint=fingerprint,
                cache_key=cache_key,
            )
        finally:
            self.semaphore.release()

    def _spawn_verified(
        self,
        *,
        pid: str,
        subcommand: str,
        argv: list[str],
        revision: str,
        fingerprint: str,
        cache_key: tuple[str, str, str, str],
    ) -> AdapterResult:
        """Run the engine and verify the inputs did not change underneath it.

        After each subprocess returns, the current state revision and validation
        input fingerprint are re-read with the same helpers used before spawning
        and compared with the key.  Only a stable observation is parsed, returned
        and cached.  If either changed, the stale payload is discarded and the
        invocation retries once under the newly observed key; if the retry is
        still unstable, a sanitized structured transient 503 is returned with no
        payload and no cache/debounce entry.  The caller holds the global
        semaphore across both bounded attempts and each subprocess receives the
        configured combined deadline/output bound.
        """
        target_revision = revision
        target_fingerprint = fingerprint
        target_key = cache_key
        for attempt in range(MAX_INPUT_VERIFY_ATTEMPTS):
            with self._lock:
                self._spawn_count += 1
            env = sanitized_subprocess_env()
            started = time.monotonic()
            try:
                outcome = self.runner(
                    argv,
                    cwd=self.data_root,
                    env=env,
                    deadline_seconds=self.deadline_seconds,
                    max_output_bytes=self.max_output_bytes,
                )
            except Exception as exc:  # noqa: BLE001 - sanitized boundary
                duration_ms = round((time.monotonic() - started) * 1000.0, 3)
                meta = self._base_meta(
                    subcommand=subcommand,
                    cache_status="miss",
                    fingerprint=target_fingerprint,
                    revision=target_revision,
                    spawned=True,
                    exit_code=None,
                    duration_ms=duration_ms,
                )
                result = self._failure(
                    CODE_ENGINE_DEGRADED,
                    ENGINE_SPAWN_FAILED_MESSAGE,
                    status_code=503,
                    degraded=True,
                    meta=meta,
                    details={
                        "reason": "spawn_error",
                        "cache_ttl_seconds": self.cache_ttl_seconds,
                        "debounce_seconds": self.debounce_seconds,
                    },
                )
                return self._finalize_result(
                    cache_key=target_key,
                    result=result,
                    revision=target_revision,
                    fingerprint=target_fingerprint,
                )
            duration_ms = round((time.monotonic() - started) * 1000.0, 3)

            # Post-subprocess verification: same revision/fingerprint helpers as
            # the pre-invocation observation.
            try:
                observed_revision = _current_state_revision(self.data_root, pid)
                observed_fingerprint = compute_input_fingerprint(self.data_root, pid)
            except paths.PathValidationError as exc:
                reason = exc.code or "invalid_input"
                return self._finalize_transient_failure(
                    subcommand=subcommand,
                    target_key=target_key,
                    reason=reason,
                    message=ENGINE_INPUT_REVERIFY_FAILED_MESSAGE,
                    exit_code=outcome.exit_code,
                    duration_ms=duration_ms,
                )
            except OSError:
                return self._finalize_transient_failure(
                    subcommand=subcommand,
                    target_key=target_key,
                    reason="input_unavailable",
                    message=ENGINE_INPUT_REVERIFY_FAILED_MESSAGE,
                    exit_code=outcome.exit_code,
                    duration_ms=duration_ms,
                )

            if (
                observed_revision == target_revision
                and observed_fingerprint == target_fingerprint
            ):
                result = self._interpret_outcome(
                    subcommand=subcommand,
                    outcome=outcome,
                    revision=target_revision,
                    fingerprint=target_fingerprint,
                    duration_ms=duration_ms,
                )
                return self._finalize_result(
                    cache_key=target_key,
                    result=result,
                    revision=target_revision,
                    fingerprint=target_fingerprint,
                )

            # Inputs changed during the subprocess: discard this payload entirely.
            # Retry once under the newly observed key; a second change fails closed.
            if attempt + 1 < MAX_INPUT_VERIFY_ATTEMPTS:
                target_revision = observed_revision
                target_fingerprint = observed_fingerprint
                target_key = (pid, subcommand, target_revision, target_fingerprint)
                continue
            return self._finalize_transient_failure(
                subcommand=subcommand,
                target_key=target_key,
                reason="input_changed_during_invocation",
                message=ENGINE_INPUT_CHANGED_MESSAGE,
                exit_code=outcome.exit_code,
                duration_ms=duration_ms,
            )
        raise AssertionError("unreachable")  # pragma: no cover

    def _finalize_transient_failure(
        self,
        *,
        subcommand: str,
        target_key: tuple[str, str, str, str],
        reason: str,
        message: str,
        exit_code: int | None,
        duration_ms: float,
    ) -> AdapterResult:
        """Return a sanitized, non-cached transient failure without payload meta."""
        meta = self._base_meta(
            subcommand=subcommand,
            cache_status="miss",
            fingerprint=None,
            revision=None,
            spawned=True,
            exit_code=exit_code,
            duration_ms=duration_ms,
        )
        result = self._failure(
            CODE_ENGINE_DEGRADED,
            message,
            status_code=503,
            degraded=True,
            meta=meta,
            details={
                "reason": reason,
                "cache_ttl_seconds": self.cache_ttl_seconds,
                "debounce_seconds": self.debounce_seconds,
            },
        )
        return self._finalize_result(
            cache_key=target_key,
            result=result,
            revision=None,
            fingerprint=None,
        )

    def _interpret_outcome(
        self,
        *,
        subcommand: str,
        outcome: SpawnOutcome,
        revision: str,
        fingerprint: str,
        duration_ms: float,
    ) -> AdapterResult:
        base_kwargs: dict[str, Any] = {
            "subcommand": subcommand,
            "cache_status": "miss",
            "fingerprint": fingerprint,
            "revision": revision,
            "spawned": True,
            "exit_code": outcome.exit_code,
            "duration_ms": duration_ms,
        }
        if outcome.spawn_error is not None:
            meta = self._base_meta(**base_kwargs, cached_at=None)
            return self._failure(
                CODE_ENGINE_DEGRADED,
                ENGINE_SPAWN_FAILED_MESSAGE,
                status_code=503,
                degraded=True,
                meta=meta,
                details={
                    "reason": "spawn_error",
                    "cache_ttl_seconds": self.cache_ttl_seconds,
                    "debounce_seconds": self.debounce_seconds,
                },
            )
        if outcome.timed_out:
            meta = self._base_meta(**base_kwargs, cached_at=None)
            return self._failure(
                CODE_ENGINE_TIMEOUT,
                TIMEOUT_MESSAGE,
                status_code=503,
                degraded=True,
                meta=meta,
                details={
                    "reason": "timeout",
                    "cache_ttl_seconds": self.cache_ttl_seconds,
                    "debounce_seconds": self.debounce_seconds,
                },
            )
        if outcome.overflow:
            meta = self._base_meta(**base_kwargs, cached_at=None)
            return self._failure(
                CODE_ENGINE_DEGRADED,
                ENGINE_OUTPUT_OVERFLOW_MESSAGE,
                status_code=503,
                degraded=True,
                meta=meta,
                details={
                    "reason": "output_limit_exceeded",
                    "cache_ttl_seconds": self.cache_ttl_seconds,
                    "debounce_seconds": self.debounce_seconds,
                },
            )

        stdout_text = outcome.stdout.decode("utf-8", "replace")
        stderr_text = outcome.stderr.decode("utf-8", "replace")
        exit_code = outcome.exit_code
        parsed_stdout: Any = None
        if stdout_text.strip():
            try:
                parsed_stdout = json.loads(stdout_text)
            except json.JSONDecodeError:
                parsed_stdout = None

        canonical: dict[str, Any] | None = None
        if exit_code == 0 and isinstance(parsed_stdout, dict):
            canonical = parsed_stdout
        elif (
            subcommand == "validate"
            and exit_code == 1
            and isinstance(parsed_stdout, dict)
            and parsed_stdout.get("ok") is False
            and isinstance(parsed_stdout.get("errors"), list)
        ):
            canonical = parsed_stdout

        if canonical is None:
            message = _extract_engine_error(
                stderr_text,
                stdout_text,
                exit_code=exit_code,
                data_root=self.data_root,
            )
            meta = self._base_meta(**base_kwargs, cached_at=None)
            return self._failure(
                CODE_ENGINE_DEGRADED,
                message,
                status_code=503,
                degraded=True,
                meta=meta,
                details={
                    "reason": "engine_error",
                    "cache_ttl_seconds": self.cache_ttl_seconds,
                    "debounce_seconds": self.debounce_seconds,
                },
            )

        sanitized = _sanitize_engine_payload(canonical, self.data_root)
        normalized = _normalize_payload(subcommand, sanitized)
        if normalized is None:
            meta = self._base_meta(**base_kwargs, cached_at=None)
            return self._failure(
                CODE_ENGINE_DEGRADED,
                ENGINE_MALFORMED_OUTPUT_MESSAGE,
                status_code=503,
                degraded=True,
                meta=meta,
                details={
                    "reason": "malformed_output",
                    "cache_ttl_seconds": self.cache_ttl_seconds,
                    "debounce_seconds": self.debounce_seconds,
                },
            )

        degraded = _is_canonical_degraded(subcommand, normalized)
        cacheable = (not degraded) and exit_code == 0
        completion_iso = errors.utc_iso(self._now())
        meta = self._base_meta(
            **base_kwargs,
            cached_at=completion_iso,
            cacheable=cacheable,
        )
        return AdapterResult(
            ok=True,
            degraded=degraded,
            error_code=None,
            error_message=None,
            status_code=200,
            data=normalized,
            meta=meta,
            details=None,
        )

    def _finalize_result(
        self,
        *,
        cache_key: tuple[str, str, str, str],
        result: AdapterResult,
        revision: str | None,
        fingerprint: str | None,
    ) -> AdapterResult:
        now_dt = self._now()
        meta = dict(result.meta)
        # Cache/debounce only verified-successful canonical payloads whose meta
        # revision/fingerprint and cache-key revision/fingerprint all agree.
        cacheable = bool(
            result.ok
            and not result.degraded
            and result.error_code is None
            and result.data is not None
            and revision is not None
            and fingerprint is not None
            and cache_key[2] == revision
            and cache_key[3] == fingerprint
            and meta.get("revision") == revision
            and meta.get("fingerprint") == fingerprint
        )
        meta["cacheable"] = cacheable
        if result.data is not None and meta.get("cached_at") is None:
            meta["cached_at"] = errors.utc_iso(now_dt)
        result = replace(result, meta=meta)
        with self._lock:
            if cacheable:
                self._last_attempts[cache_key] = _LastAttempt(at=now_dt, result=result)
                if len(self._last_attempts) > max(self.cache_max_entries * 2, 32):
                    self._prune_last_attempts(now_dt)
                self._cache[cache_key] = _CacheEntry(result=result, cached_at_dt=now_dt)
                self._cache.move_to_end(cache_key)
                while len(self._cache) > self.cache_max_entries:
                    self._cache.popitem(last=False)
            else:
                # Degraded/transient/failed results are never debounce-reused and
                # never TTL-cached; also drop any older debounce entry for this key
                # so a stale transient failure can never displace a repaired view.
                self._last_attempts.pop(cache_key, None)
        return result

    def _prune_last_attempts(self, now_dt: datetime) -> None:
        expire_before = max(self.debounce_seconds * 4.0, 30.0)
        stale = [
            key
            for key, attempt in self._last_attempts.items()
            if (now_dt - attempt.at).total_seconds() > expire_before
        ]
        for key in stale:
            self._last_attempts.pop(key, None)


__all__ = [
    "AGENTS_DIR_REL",
    "ALLOWED_ENV_KEYS",
    "CATALOG_REL",
    "CODE_ENGINE_DEGRADED",
    "CODE_ENGINE_TIMEOUT",
    "CODE_INVALID_REQUEST",
    "CODE_LOCK_UNAVAILABLE",
    "CODE_SERVICE_UNAVAILABLE",
    "OPENCODE_JSON_REL",
    "ORCHCTL_SCRIPT_REL",
    "PLUGIN_TS_REL",
    "PYTHON_EXECUTABLE",
    "AdapterResult",
    "LockCheck",
    "OrchctlAdapter",
    "SpawnOutcome",
    "build_orchctl_argv",
    "check_lock_usability",
    "compute_input_fingerprint",
    "default_process_runner",
    "sanitized_subprocess_env",
]
