"""Read-only canonical state snapshots, stable revisions and single-pass indexes.

The store never writes, creates locks or mutates canonical state.  Each project
snapshot reads ``state.json`` bytes once (and optionally project/root config),
computes a content-derived revision and builds an O(T+H+R) index keyed by task,
wave and session for history, observations, delegation checks, reviews and
findings.  A pre-existing regular ``.autonomous/.lock`` is opened read-only and
shared-locked with ``flock(LOCK_SH)``; absent, symlinked or unusable lock files
are simply not used and are never created or modified.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import stat
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Mapping

from .config import (
    DashboardConfig,
    MAX_CONFIG_FILE_BYTES,
    MAX_STATE_FILE_BYTES,
    SESSION_IDENTITY_KEYS,
    SESSION_LIST_KEYS,
    utc_now,
)
from .errors import DashboardError, sanitize_error_text, utc_iso
from .paths import (
    PROJECTS_REL,
    ROOT_CONFIG_REL,
    STATE_LOCK_REL,
    PathValidationError,
    list_directory_no_follow,
    open_regular_fd_no_follow,
    project_config_relpath,
    project_state_relpath,
    safe_read_bytes,
    validate_project_id,
)

REVISION_PREFIX = "sha256:"
_TASK_REF_RE = re.compile(r"\bT-[A-Za-z0-9][A-Za-z0-9_-]*\b")
_SESSION_KEYS = SESSION_IDENTITY_KEYS | SESSION_LIST_KEYS


class StoreError(DashboardError):
    """A project snapshot/listing failed safely and is isolated as degraded."""

    def __init__(
        self,
        code: str,
        message: str | None = None,
        *,
        project_id: str | None = None,
        status: int | None = None,
    ) -> None:
        super().__init__(code, message or code.replace("_", " "))
        if status is not None:
            self.status = status
        self.project_id = project_id
        self.degraded = True


@dataclass(frozen=True)
class SnapshotIndex:
    """Single-pass lookup tables for one canonical state snapshot."""

    history_by_task: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    history_by_wave: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    history_by_session: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    observations_by_task: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    observations_by_wave: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    observations_by_session: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    delegation_checks_by_task: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    delegation_checks_by_wave: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    delegation_checks_by_session: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    reviews_by_task: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    reviews_by_wave: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    reviews_by_session: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    findings_by_task: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    findings_by_wave: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    findings_by_session: dict[str, list[dict[str, Any]]] = field(default_factory=dict)

    @property
    def delegations_by_task(self) -> dict[str, list[dict[str, Any]]]:
        return self.delegation_checks_by_task

    @property
    def delegations_by_wave(self) -> dict[str, list[dict[str, Any]]]:
        return self.delegation_checks_by_wave

    @property
    def delegations_by_session(self) -> dict[str, list[dict[str, Any]]]:
        return self.delegation_checks_by_session


@dataclass(frozen=True)
class Snapshot:
    """Immutable-enough read-only snapshot of a single project."""

    project_id: str
    data_root: Path
    state: dict[str, Any]
    config: dict[str, Any]
    revision: str
    state_sha256: str
    config_revision: str | None
    loaded_at: str
    lock_acquired: bool
    index: SnapshotIndex
    tasks: dict[str, Any]
    waves: dict[str, Any]
    history: list[dict[str, Any]]
    reviews: list[dict[str, Any]]
    findings: list[dict[str, Any]]
    observations: list[dict[str, Any]]
    delegation_checks: list[dict[str, Any]]


@dataclass(frozen=True)
class ProjectEntry:
    """Deterministic project listing entry; degraded entries isolate failures."""

    project_id: str
    snapshot: Snapshot | None = None
    degraded: bool = False
    error_code: str | None = None
    error_message: str | None = None
    revision: str | None = None
    lock_acquired: bool = False


def compute_revision(state_bytes: bytes) -> str:
    """Stable content revision from canonical state bytes."""
    return REVISION_PREFIX + hashlib.sha256(state_bytes).hexdigest()


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _coerce_root(config_or_root: DashboardConfig | str | os.PathLike[str]) -> tuple[Path, Any]:
    if isinstance(config_or_root, DashboardConfig):
        return Path(config_or_root.data_root), config_or_root.clock
    return Path(config_or_root), None


def _store_error_from_path(exc: PathValidationError, project_id: str, *, kind: str = "state") -> StoreError:
    code = getattr(exc, "code", "invalid_path")
    if code == "not_found":
        return StoreError("project_not_found", "project state not found", project_id=project_id)
    if code == "unreadable":
        mapped = "state_unreadable" if kind == "state" else "config_unreadable"
        return StoreError(mapped, f"project {kind} is unreadable", project_id=project_id)
    if code == "symlink_rejected":
        return StoreError("symlink_rejected", "symlink path rejected", project_id=project_id)
    if code == "secret_path_rejected":
        return StoreError("secret_path_rejected", "secret or control-plane path rejected", project_id=project_id)
    if code == "not_regular_file":
        return StoreError("corrupt_state" if kind == "state" else "corrupt_config",
                          f"project {kind} is not a regular file", project_id=project_id)
    return StoreError(code if code in ("payload_too_large",) else f"{kind}_unreadable",
                      f"project {kind} could not be read safely", project_id=project_id)


@contextmanager
def shared_state_lock(data_root: str | os.PathLike[str]) -> Iterator[bool]:
    """Optionally acquire a shared flock on a pre-existing regular ``.autonomous/.lock``.

    The lock file is opened read-only with O_NOFOLLOW.  If it is absent, a
    symlink, non-regular, unreadable or otherwise unusable it is skipped without
    creating or modifying anything.
    """
    fd: int | None = None
    acquired = False
    try:
        try:
            fd = open_regular_fd_no_follow(data_root, STATE_LOCK_REL)
        except PathValidationError:
            fd = None
        if fd is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_SH)
                acquired = True
            except OSError:
                try:
                    os.close(fd)
                except OSError:
                    pass
                fd = None
                acquired = False
        yield acquired
    finally:
        if fd is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(fd)
            except OSError:
                pass


# --------------------------------------------------------------------------- index extraction

def _add(mapping: dict[str, list[dict[str, Any]]], key: Any, item: dict[str, Any]) -> None:
    if isinstance(key, str) and key:
        mapping.setdefault(key, []).append(item)


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _iter_tasks(state: Mapping[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    tasks = state.get("tasks")
    result: list[tuple[str, dict[str, Any]]] = []
    if isinstance(tasks, dict):
        for tid, task in tasks.items():
            if isinstance(tid, str) and isinstance(task, dict):
                result.append((tid, task))
    elif isinstance(tasks, list):
        for task in tasks:
            if isinstance(task, dict) and isinstance(task.get("id"), str):
                result.append((task["id"], task))
    return result


def _lock_section(state: Mapping[str, Any], key: str) -> list[dict[str, Any]]:
    project = state.get("project")
    lock = project.get("model_lock") if isinstance(project, dict) else None
    values = lock.get(key) if isinstance(lock, dict) else None
    if not isinstance(values, list):
        values = state.get(key)
    if not isinstance(values, list):
        return []
    return [item for item in values if isinstance(item, dict)]


def _extract_session_ids(value: Any, *, depth: int = 0) -> list[str]:
    """Collect session identifiers under canonical session-like keys (bounded recursion)."""
    if depth > 4:
        return []
    found: list[str] = []
    seen: set[str] = set()

    def add(item: Any) -> None:
        if isinstance(item, str) and item and item not in seen:
            seen.add(item)
            found.append(item)

    if isinstance(value, dict):
        for key, item in value.items():
            if key in _SESSION_KEYS:
                if isinstance(item, str):
                    add(item)
                elif isinstance(item, list):
                    for entry in item:
                        add(entry)
            elif isinstance(item, (dict, list)):
                for nested in _extract_session_ids(item, depth=depth + 1):
                    add(nested)
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, (dict, list)):
                for nested in _extract_session_ids(item, depth=depth + 1):
                    add(nested)
    return found


def _extract_task_ids(obj: Mapping[str, Any], *, include_component: bool = True) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()

    def add(value: Any) -> None:
        if isinstance(value, str) and value and value not in seen:
            seen.add(value)
            found.append(value)

    for key in ("task_id", "task"):
        add(obj.get(key))
    task_ids = obj.get("task_ids")
    if isinstance(task_ids, list):
        for value in task_ids:
            add(value)
    if include_component:
        component = obj.get("component")
        if isinstance(component, str):
            for match in _TASK_REF_RE.findall(component):
                add(match)
    return found


def _extract_wave_ids(obj: Mapping[str, Any]) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()

    def add(value: Any) -> None:
        if isinstance(value, str) and value and value not in seen:
            seen.add(value)
            found.append(value)

    for key in ("wave", "wave_id"):
        add(obj.get(key))
    waves = obj.get("waves")
    if isinstance(waves, list):
        for value in waves:
            add(value)
    return found


def _add_item_to_indexes(
    mapping: dict[str, list[dict[str, Any]]],
    keys: set[str],
    item: dict[str, Any],
) -> None:
    for key in sorted(keys):
        _add(mapping, key, item)


def _index_history(
    history: list[Any],
    task_wave: Mapping[str, str],
    index: SnapshotIndex,
) -> None:
    for event in history:
        if not isinstance(event, dict):
            continue
        details = event.get("details") if isinstance(event.get("details"), dict) else {}
        task_ids = set(_extract_task_ids(details, include_component=False))
        wave_ids = set(_extract_wave_ids(details))
        for tid in list(task_ids):
            wave = task_wave.get(tid)
            if wave:
                wave_ids.add(wave)
        session_ids = set(_extract_session_ids(details))
        _add_item_to_indexes(index.history_by_task, task_ids, event)
        _add_item_to_indexes(index.history_by_wave, wave_ids, event)
        _add_item_to_indexes(index.history_by_session, session_ids, event)


def _index_observations(
    observations: list[dict[str, Any]],
    task_wave: Mapping[str, str],
    index: SnapshotIndex,
) -> None:
    for obs in observations:
        task_ids = set(_extract_task_ids(obs, include_component=False))
        wave_ids = {task_wave[tid] for tid in task_ids if tid in task_wave}
        session_ids = set(_extract_session_ids(obs))
        _add_item_to_indexes(index.observations_by_task, task_ids, obs)
        _add_item_to_indexes(index.observations_by_wave, wave_ids, obs)
        _add_item_to_indexes(index.observations_by_session, session_ids, obs)


def _index_delegation_checks(
    checks: list[dict[str, Any]],
    task_wave: Mapping[str, str],
    index: SnapshotIndex,
) -> None:
    for check in checks:
        task_ids = set(_extract_task_ids(check, include_component=False))
        wave_ids = {task_wave[tid] for tid in task_ids if tid in task_wave}
        session_ids = set(_extract_session_ids(check))
        _add_item_to_indexes(index.delegation_checks_by_task, task_ids, check)
        _add_item_to_indexes(index.delegation_checks_by_wave, wave_ids, check)
        _add_item_to_indexes(index.delegation_checks_by_session, session_ids, check)


def _index_reviews_and_findings(
    reviews: list[Any],
    task_wave: Mapping[str, str],
    index: SnapshotIndex,
) -> None:
    for review in reviews:
        if not isinstance(review, dict):
            continue
        review_task_ids = set(_extract_task_ids(review, include_component=False))
        review_wave_ids = set(_extract_wave_ids(review))
        review_session_ids = set(_extract_session_ids(review))

        findings = [f for f in _as_list(review.get("findings")) if isinstance(f, dict)]
        for finding in findings:
            task_ids = set(_extract_task_ids(finding, include_component=True))
            review_task_ids.update(task_ids)
        for tid in review_task_ids:
            wave = task_wave.get(tid)
            if wave:
                review_wave_ids.add(wave)

        _add_item_to_indexes(index.reviews_by_task, review_task_ids, review)
        _add_item_to_indexes(index.reviews_by_wave, review_wave_ids, review)
        _add_item_to_indexes(index.reviews_by_session, review_session_ids, review)

        for finding in findings:
            task_ids = set(_extract_task_ids(finding, include_component=True))
            if not task_ids and review.get("task_id"):
                # A review finding without a component still belongs to a direct task scope.
                task_ids = set(_extract_task_ids(review, include_component=False))
            wave_ids = set(_extract_wave_ids(finding)) | review_wave_ids
            for tid in task_ids:
                wave = task_wave.get(tid)
                if wave:
                    wave_ids.add(wave)
            session_ids = set(_extract_session_ids(finding)) | review_session_ids
            _add_item_to_indexes(index.findings_by_task, task_ids, finding)
            _add_item_to_indexes(index.findings_by_wave, wave_ids, finding)
            _add_item_to_indexes(index.findings_by_session, session_ids, finding)


def build_index(state: Mapping[str, Any]) -> SnapshotIndex:
    """Build the task/wave/session index in O(T + H + F) passes."""
    index = SnapshotIndex()
    task_wave: dict[str, str] = {}
    for tid, task in _iter_tasks(state):
        wave = task.get("wave")
        if isinstance(wave, str) and wave:
            task_wave[tid] = wave
    history = [item for item in _as_list(state.get("history")) if isinstance(item, dict)]
    observations = _lock_section(state, "runtime_observations")
    delegation_checks = _lock_section(state, "delegation_checks")
    reviews = [item for item in _as_list(state.get("reviews")) if isinstance(item, dict)]
    _index_history(history, task_wave, index)
    _index_observations(observations, task_wave, index)
    _index_delegation_checks(delegation_checks, task_wave, index)
    _index_reviews_and_findings(reviews, task_wave, index)
    return index


def _flatten_findings(reviews: list[dict[str, Any]]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for review in reviews:
        for finding in _as_list(review.get("findings")):
            if isinstance(finding, dict):
                findings.append(finding)
    return findings


# --------------------------------------------------------------------------- loading

def _validate_state_shape(state: Any, project_id: str) -> dict[str, Any]:
    if not isinstance(state, dict):
        raise StoreError("corrupt_state", "project state is corrupt", project_id=project_id)
    if state.get("schema_version") != 1:
        raise StoreError("corrupt_state", "project state schema is unsupported", project_id=project_id)
    if state.get("project_id") != project_id:
        raise StoreError("corrupt_state", "project state id mismatch", project_id=project_id)
    stage = state.get("stage")
    if not isinstance(stage, str) or not stage:
        raise StoreError("corrupt_state", "project state is missing required fields", project_id=project_id)
    checks = (
        ("tasks", dict),
        ("waves", dict),
        ("history", list),
        ("reviews", list),
    )
    for field_name, expected_type in checks:
        if field_name not in state or not isinstance(state[field_name], expected_type):
            raise StoreError("corrupt_state", "project state is missing required fields", project_id=project_id)
    return state


def _parse_json_bytes(data: bytes) -> Any:
    return json.loads(data.decode("utf-8"))


def _load_config_bytes(data_root: Path, project_id: str) -> tuple[bytes | None, str | None]:
    project_rel = project_config_relpath(project_id)
    try:
        return safe_read_bytes(data_root, project_rel, max_bytes=MAX_CONFIG_FILE_BYTES), project_rel
    except PathValidationError as exc:
        if exc.code != "not_found":
            raise _store_error_from_path(exc, project_id, kind="config") from None
    try:
        return safe_read_bytes(data_root, ROOT_CONFIG_REL, max_bytes=MAX_CONFIG_FILE_BYTES), ROOT_CONFIG_REL
    except PathValidationError as exc:
        if exc.code == "not_found":
            return None, None
        raise _store_error_from_path(exc, project_id, kind="config") from None


def load_snapshot(
    config_or_root: DashboardConfig | str | os.PathLike[str],
    project_id: str,
) -> Snapshot:
    """Load one project's canonical state/config atomically and read-only."""
    data_root, clock = _coerce_root(config_or_root)
    try:
        pid = validate_project_id(project_id)
    except PathValidationError as exc:
        raise StoreError(exc.code, exc.message, project_id=project_id) from None

    try:
        with shared_state_lock(data_root) as lock_acquired:
            state_bytes = safe_read_bytes(
                data_root,
                project_state_relpath(pid),
                max_bytes=MAX_STATE_FILE_BYTES,
            )
            config_bytes, _config_rel = _load_config_bytes(data_root, pid)
    except PathValidationError as exc:
        raise _store_error_from_path(exc, pid, kind="state") from None

    try:
        parsed_state = _parse_json_bytes(state_bytes)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise StoreError("corrupt_state", "project state is corrupt", project_id=pid) from None
    state = _validate_state_shape(parsed_state, pid)

    if config_bytes is None:
        config: dict[str, Any] = {}
        config_revision: str | None = None
    else:
        try:
            parsed_config = _parse_json_bytes(config_bytes)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise StoreError("corrupt_config", "project config is corrupt", project_id=pid) from None
        if not isinstance(parsed_config, dict):
            raise StoreError("corrupt_config", "project config is corrupt", project_id=pid)
        config = parsed_config
        config_revision = compute_revision(config_bytes)

    index = build_index(state)
    tasks = _as_dict(state.get("tasks"))
    waves = _as_dict(state.get("waves"))
    history = [item for item in _as_list(state.get("history")) if isinstance(item, dict)]
    reviews = [item for item in _as_list(state.get("reviews")) if isinstance(item, dict)]
    findings = _flatten_findings(reviews)
    observations = _lock_section(state, "runtime_observations")
    delegation_checks = _lock_section(state, "delegation_checks")
    state_sha256 = _sha256_hex(state_bytes)
    clock_fn = clock if callable(clock) else utc_now
    loaded_at = utc_iso(clock=clock_fn)
    return Snapshot(
        project_id=pid,
        data_root=data_root,
        state=state,
        config=config,
        revision=REVISION_PREFIX + state_sha256,
        state_sha256=state_sha256,
        config_revision=config_revision,
        loaded_at=loaded_at,
        lock_acquired=lock_acquired,
        index=index,
        tasks=tasks,
        waves=waves,
        history=history,
        reviews=reviews,
        findings=findings,
        observations=observations,
        delegation_checks=delegation_checks,
    )


def _validate_project_directories(data_root: Path) -> list[str]:
    """Return sorted valid project-directory ids using only symlink-safe lstat listing.

    This is the shared lightweight discovery step for :func:`list_projects` and
    :func:`list_project_ids`: it never opens state/config files even for
    corrupt/degraded projects and never builds snapshot indexes.
    """
    try:
        dir_entries = list_directory_no_follow(data_root, PROJECTS_REL)
    except PathValidationError as exc:
        if exc.code == "not_found":
            return []
        if exc.code == "symlink_rejected":
            raise StoreError("unsafe_root", "projects root is a symlink or unsafe path") from None
        if exc.code == "unreadable":
            raise StoreError("unsafe_root", "projects root is unreadable") from None
        raise StoreError("unsafe_root", "projects root cannot be read safely") from None

    project_ids: list[str] = []
    for name, st in sorted(dir_entries, key=lambda item: item[0]):
        if not stat.S_ISDIR(st.st_mode) or stat.S_ISLNK(st.st_mode):
            continue
        try:
            validate_project_id(name)
        except PathValidationError:
            continue
        project_ids.append(name)
    return project_ids


def list_project_ids(
    config_or_root: DashboardConfig | str | os.PathLike[str],
) -> list[str]:
    """List valid project ids without reading state/config contents.

    Counts/semantics match :func:`list_projects` for healthy, degraded,
    corrupt, missing and symlinked entries: one id per valid project-id
    directory regardless of state load success, while symlinked project
    directories, non-directories and invalid ids are skipped.  No
    ``state.json`` content, ``SnapshotIndex`` or config is read or built.
    """
    data_root, _clock = _coerce_root(config_or_root)
    return _validate_project_directories(data_root)


def count_projects(
    config_or_root: DashboardConfig | str | os.PathLike[str],
) -> int:
    """Lightweight project count for liveness/health endpoints."""
    return len(list_project_ids(config_or_root))


def list_projects(
    config_or_root: DashboardConfig | str | os.PathLike[str],
) -> list[ProjectEntry]:
    """List projects deterministically, ignoring symlinks and isolating failures."""
    entries: list[ProjectEntry] = []
    for name in list_project_ids(config_or_root):
        try:
            snapshot = load_snapshot(config_or_root, name)
        except StoreError as exc:
            entries.append(
                ProjectEntry(
                    project_id=name,
                    snapshot=None,
                    degraded=True,
                    error_code=exc.code,
                    error_message=sanitize_error_text(exc.message),
                    revision=None,
                    lock_acquired=False,
                )
            )
        except PathValidationError as exc:
            entries.append(
                ProjectEntry(
                    project_id=name,
                    snapshot=None,
                    degraded=True,
                    error_code=exc.code,
                    error_message=sanitize_error_text(exc.message),
                    revision=None,
                    lock_acquired=False,
                )
            )
        else:
            entries.append(
                ProjectEntry(
                    project_id=name,
                    snapshot=snapshot,
                    degraded=False,
                    error_code=None,
                    error_message=None,
                    revision=snapshot.revision,
                    lock_acquired=snapshot.lock_acquired,
                )
            )
    return entries


__all__ = [
    "ProjectEntry",
    "REVISION_PREFIX",
    "Snapshot",
    "SnapshotIndex",
    "StoreError",
    "build_index",
    "compute_revision",
    "count_projects",
    "list_project_ids",
    "list_projects",
    "load_snapshot",
    "shared_state_lock",
]
