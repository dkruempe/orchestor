"""Read-only Server-Sent Events broker and framing helpers (Phase 2, FR-009).

Contract summary (``docs/dashboard-api.md`` §8)
-----------------------------------------------
* One per-server **epoch** is generated when the broker/server instance starts.
  Per-project **sequences** are monotonic integers starting at 0 and incremented
  by 1 for every ``state_changed`` event emitted for that project in the epoch.
* While at least one subscriber exists for a project, exactly one shared poller
  per project reads the project metadata (revision, compact per-domain digests
  and history length) once per ``SSE_POLL_INTERVAL_SECONDS`` and fans out to
  all subscribers.  Additional subscribers reuse the shared metadata; N
  subscribers cause at most one read per interval.  After the last subscriber
  unsubscribes the poller stops and cached metadata is released.  Only the
  per-project sequence counter (needed for same-epoch monotonicity and
  ``Last-Event-ID`` semantics) is retained until the broker restarts.
* Every new subscription always receives a ``connected`` event with the
  current epoch, revision, sequence, timestamp and ``retry: 2000`` guidance.
  ``state_changed`` is emitted only when the canonical state revision changes;
  duplicate revisions are never re-emitted.
* ``Last-Event-ID`` has the form ``<epoch>:<sequence>``.  For the current epoch,
  ``state_changed`` events with a sequence ``<=`` the supplied sequence are
  suppressed for that subscriber; a different epoch is ignored for dedup.
* No missed-event replay: no event log/history is kept.  On reconnect the
  client compares ``connected.revision``/``epoch`` with its last known values
  and refetches canonical endpoints when needed.
* Idle subscribers receive ``: heartbeat <utc-iso>`` comment frames every
  ``SSE_HEARTBEAT_SECONDS``.  Per-project connections are capped at
  ``SSE_MAX_CONNECTIONS_PER_PROJECT`` (32); over-cap connects raise a structured
  ``503 service_unavailable`` :class:`SseCapacityError` before stream headers.
* Subscriber fan-out queues are bounded.  When a subscriber cannot accept a
  frame (queue overflow) or its socket write times out, the broker evicts it
  without blocking other subscribers and invokes an optional eviction hook so
  the HTTP layer can close the socket.
* The broker is purely in-memory: it never writes files, creates locks or keeps
  a persistent event store.  Canonical reads reuse :mod:`dashboard.store` via
  an injectable metadata adapter.  Event payloads are built from an explicit
  safe field whitelist (no raw state, session IDs, token paths/hashes or
  secrets) and passed through :mod:`dashboard.redaction` as defense in depth.

Server integration (T-013)
--------------------------
1. Construct one :class:`SseBroker` per server with ``DashboardConfig``.
2. On ``GET /api/projects/{projectId}/events`` call :meth:`SseBroker.subscribe`
   *before* writing SSE headers; invalid/unknown projects propagate
   ``DashboardError`` (400/404/503) and an over-cap project raises
   :class:`SseCapacityError` (503) for a structured JSON error envelope.
3. Send :func:`sse_response_headers` (includes the six ``SECURITY_HEADERS``),
   then loop on :meth:`SseSubscription.get_frame`, writing each returned frame
   to the socket with ``SSE_WRITE_TIMEOUT_SECONDS``.  On socket write timeout
   call :meth:`SseSubscription.mark_write_timeout`; on client disconnect call
   :meth:`SseSubscription.unsubscribe` (idempotent).
4. Call :meth:`SseBroker.close` on server shutdown to stop all pollers and wake
   all blocked subscribers.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping

from . import paths, redaction, store
from .config import (
    DashboardConfig,
    SECURITY_HEADERS,
    SSE_HEARTBEAT_SECONDS,
    SSE_MAX_CONNECTIONS_PER_PROJECT,
    SSE_POLL_INTERVAL_SECONDS,
    SSE_RETRY_MS,
    SSE_WRITE_TIMEOUT_SECONDS,
)
from .errors import DashboardError, utc_iso

# --------------------------------------------------------------------------- public constants

SSE_CONTENT_TYPE = "text/event-stream; charset=utf-8"
SSE_CACHE_CONTROL = "no-store"
SSE_HEADERS: dict[str, str] = {
    "Content-Type": SSE_CONTENT_TYPE,
    "Cache-Control": SSE_CACHE_CONTROL,
}
SSE_DEFAULT_QUEUE_SIZE = 64
ALLOWED_DOMAIN_TAGS: tuple[str, ...] = (
    "project",
    "stage",
    "tasks",
    "waves",
    "reviews",
    "history",
    "model_lock",
    "approvals",
    "blockers",
    "decisions",
    "failures",
)
EVICTION_REASONS = frozenset({"slow_subscriber", "write_timeout"})

NO_REPLAY_NOTE = (
    "SSE streams keep no event history and never replay missed state_changed events. "
    "On every reconnect, compare connected.revision and epoch with the last known values "
    "and refetch canonical endpoints when the revision or epoch differs or the stream was down."
)
RECONNECT_GUIDANCE = NO_REPLAY_NOTE

_KNOWN_STATE_DOMAINS = frozenset(
    {"stage", "tasks", "waves", "reviews", "history", "approvals", "blockers", "decisions", "failures"}
)
_STATE_SECTION_DOMAIN_KEYS = _KNOWN_STATE_DOMAINS | {"project"}
_SEQUENCE_RE = re.compile(r"^[0-9]+$")
_METADATA_MAX_DIGEST_CHARS = 128


# --------------------------------------------------------------------------- helpers


def generate_epoch() -> str:
    """Return a fresh opaque per-server epoch token."""
    return secrets.token_hex(8)


def _validate_epoch(epoch: Any) -> str:
    if not isinstance(epoch, str) or not epoch or any(ch in epoch for ch in "\r\n"):
        raise ValueError("epoch must be a non-empty single-line string")
    return epoch


def sse_response_headers() -> dict[str, str]:
    """Return SSE headers plus all mandatory dashboard security headers."""
    headers = dict(SECURITY_HEADERS)
    headers.update(SSE_HEADERS)
    return headers


def parse_last_event_id(value: Any) -> tuple[str, int] | None:
    """Parse an SSE ``Last-Event-ID`` value of the form ``<epoch>:<sequence>``.

    Returns ``(epoch, sequence)`` for a well-formed value and ``None`` for
    absent/malformed input (which callers treat as no dedup hint).
    """
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or ":" not in text:
        return None
    epoch, _sep, sequence_text = text.rpartition(":")
    if not epoch or not sequence_text:
        return None
    if "\r" in epoch or "\n" in epoch:
        return None
    if _SEQUENCE_RE.fullmatch(sequence_text) is None:
        return None
    try:
        sequence = int(sequence_text)
    except ValueError:
        return None
    return epoch, sequence


def _canonical_json(value: Any) -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
    except (TypeError, ValueError):
        return json.dumps(str(value), ensure_ascii=False, separators=(",", ":"))


def _domain_digest(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _domain_values_from_state(state: Any) -> dict[str, Any]:
    if not isinstance(state, Mapping):
        state = {}
    project_obj = state.get("project")
    project_map = project_obj if isinstance(project_obj, Mapping) else {}
    if "model_lock" in project_map:
        model_lock = project_map.get("model_lock")
        project_without_lock = {key: value for key, value in project_map.items() if key != "model_lock"}
    else:
        model_lock = state.get("model_lock")
        project_without_lock = dict(project_map)
    remaining_state = {
        key: value for key, value in state.items() if key not in _STATE_SECTION_DOMAIN_KEYS
    }
    project_value: dict[str, Any] = {"state": remaining_state}
    if project_map:
        project_value["project"] = project_without_lock
    return {
        "project": project_value,
        "stage": state.get("stage"),
        "tasks": state.get("tasks"),
        "waves": state.get("waves"),
        "reviews": state.get("reviews"),
        "history": state.get("history"),
        "model_lock": model_lock,
        "approvals": state.get("approvals"),
        "blockers": state.get("blockers"),
        "decisions": state.get("decisions"),
        "failures": state.get("failures"),
    }


@dataclass(frozen=True)
class ProjectMetadata:
    """Compact, non-sensitive metadata observed for one canonical project."""

    revision: str | None
    history_length: int = 0
    domain_digests: Mapping[str, str] = field(default_factory=dict)


def metadata_from_state(
    state: Any,
    revision: str | None,
    *,
    history_length: int | None = None,
) -> ProjectMetadata:
    """Build compact metadata (revision + per-domain digests + history length)."""
    values = _domain_values_from_state(state)
    digests = {tag: _domain_digest(values[tag]) for tag in ALLOWED_DOMAIN_TAGS}
    if history_length is None:
        history = state.get("history") if isinstance(state, Mapping) else None
        history_length = len(history) if isinstance(history, list) else 0
    return ProjectMetadata(
        revision=revision,
        history_length=max(0, int(history_length)),
        domain_digests=digests,
    )


def diff_domain_hints(
    previous: Mapping[str, str] | None,
    current: Mapping[str, str] | None,
) -> list[str]:
    """Return sorted allowed domain tags whose compact digest changed.

    Unknown/first changes (absent previous metadata) deliberately yield ``[]``
    as specified by the contract: hints are advisory and clients may refetch all
    affected endpoints conservatively.
    """
    if not isinstance(previous, Mapping) or not isinstance(current, Mapping) or not previous:
        return []
    changed: list[str] = []
    for tag in ALLOWED_DOMAIN_TAGS:
        if tag in previous or tag in current:
            if previous.get(tag) != current.get(tag):
                changed.append(tag)
    return sorted(changed)


class ProjectStateAdapter:
    """Default read-only metadata adapter backed by :func:`dashboard.store.load_snapshot`."""

    def __init__(self, config: DashboardConfig | str | os.PathLike[str]) -> None:
        self.config = config

    def read_metadata(self, project_id: str) -> ProjectMetadata:
        snapshot = store.load_snapshot(self.config, project_id)
        return metadata_from_state(
            snapshot.state,
            snapshot.revision,
            history_length=len(snapshot.history),
        )

    def __call__(self, project_id: str) -> ProjectMetadata:
        return self.read_metadata(project_id)


def read_project_metadata(
    config: DashboardConfig | str | os.PathLike[str],
    project_id: str,
) -> ProjectMetadata:
    """Read one project's compact SSE metadata through the canonical store."""
    return ProjectStateAdapter(config).read_metadata(project_id)


def _normalize_metadata(value: Any) -> ProjectMetadata:
    if isinstance(value, ProjectMetadata):
        revision = value.revision
        history_length = value.history_length
        domain_digests = value.domain_digests
    elif isinstance(value, Mapping):
        revision = value.get("revision")
        history_length = value.get("history_length", 0)
        domain_digests = value.get("domain_digests", {})
    else:
        raise TypeError("metadata reader must return ProjectMetadata")
    if revision is not None and not isinstance(revision, str):
        raise TypeError("metadata revision must be a string or None")
    if isinstance(history_length, bool) or not isinstance(history_length, int) or history_length < 0:
        raise TypeError("metadata history_length must be a non-negative integer")
    if not isinstance(domain_digests, Mapping):
        raise TypeError("metadata domain_digests must be a mapping")
    normalized_digests: dict[str, str] = {}
    for key, digest in domain_digests.items():
        if not isinstance(key, str) or not isinstance(digest, str):
            raise TypeError("metadata domain_digests entries must be strings")
        normalized_digests[key] = digest[: _METADATA_MAX_DIGEST_CHARS]
    return ProjectMetadata(
        revision=revision,
        history_length=history_length,
        domain_digests=normalized_digests,
    )


# --------------------------------------------------------------------------- SSE framing


def _safe_event_data(payload: Mapping[str, Any], *, project_id: str, data_root: Any = None) -> dict[str, Any]:
    redacted = redaction.redact(dict(payload), data_root=data_root)
    if not isinstance(redacted, dict):
        redacted = dict(payload)
    # The canonical project id is a validated identifier and is required verbatim
    # by the event contract; only data derived from state passes through redaction.
    redacted["project_id"] = project_id
    return redacted


def format_sse_frame(
    *,
    event: str,
    data: Mapping[str, Any],
    event_id: str | None = None,
    retry_ms: int | None = None,
) -> str:
    """Format one LF-terminated SSE frame with single-line JSON data."""
    if not isinstance(event, str) or not event or "\r" in event or "\n" in event:
        raise ValueError("SSE event name must be a single-line non-empty string")
    lines: list[str] = []
    if event_id is not None:
        if "\r" in event_id or "\n" in event_id:
            raise ValueError("SSE event id must be single-line")
        lines.append(f"id: {event_id}")
    lines.append(f"event: {event}")
    if retry_ms is not None:
        lines.append(f"retry: {int(retry_ms)}")
    lines.append("data: " + _canonical_json(dict(data) if isinstance(data, Mapping) else data))
    return "\n".join(lines) + "\n\n"


def format_heartbeat_comment(
    timestamp: str | None = None,
    *,
    clock: Callable[[], datetime] | None = None,
) -> str:
    """Return an SSE comment heartbeat frame."""
    if timestamp is None:
        timestamp = utc_iso(clock=clock)
    return f": heartbeat {timestamp}\n\n"


def build_connected_data(
    project_id: str,
    *,
    epoch: str,
    sequence: int,
    revision: str | None,
    timestamp: str,
    retry_ms: int = SSE_RETRY_MS,
    data_root: Any = None,
) -> dict[str, Any]:
    payload = {
        "project_id": project_id,
        "epoch": epoch,
        "sequence": int(sequence),
        "revision": revision,
        "timestamp": timestamp,
        "retry_ms": int(retry_ms),
    }
    return _safe_event_data(payload, project_id=project_id, data_root=data_root)


def format_connected_frame(
    project_id: str,
    *,
    epoch: str,
    sequence: int,
    revision: str | None,
    timestamp: str | None = None,
    clock: Callable[[], datetime] | None = None,
    retry_ms: int = SSE_RETRY_MS,
    data_root: Any = None,
) -> str:
    if timestamp is None:
        timestamp = utc_iso(clock=clock)
    data = build_connected_data(
        project_id,
        epoch=epoch,
        sequence=sequence,
        revision=revision,
        timestamp=timestamp,
        retry_ms=retry_ms,
        data_root=data_root,
    )
    return format_sse_frame(
        event="connected",
        data=data,
        event_id=f"{epoch}:{int(sequence)}",
        retry_ms=retry_ms,
    )


def build_state_changed_data(
    project_id: str,
    *,
    epoch: str,
    sequence: int,
    revision: str | None,
    changed_domains: list[str] | tuple[str, ...],
    history_length: int,
    timestamp: str,
    data_root: Any = None,
) -> dict[str, Any]:
    allowed = {tag for tag in changed_domains if tag in ALLOWED_DOMAIN_TAGS}
    payload = {
        "project_id": project_id,
        "epoch": epoch,
        "sequence": int(sequence),
        "revision": revision,
        "changed_domains": sorted(allowed),
        "history_length": max(0, int(history_length)),
        "timestamp": timestamp,
    }
    return _safe_event_data(payload, project_id=project_id, data_root=data_root)


def format_state_changed_frame(
    project_id: str,
    *,
    epoch: str,
    sequence: int,
    revision: str | None,
    changed_domains: list[str] | tuple[str, ...],
    history_length: int,
    timestamp: str | None = None,
    clock: Callable[[], datetime] | None = None,
    data_root: Any = None,
) -> str:
    if timestamp is None:
        timestamp = utc_iso(clock=clock)
    data = build_state_changed_data(
        project_id,
        epoch=epoch,
        sequence=sequence,
        revision=revision,
        changed_domains=changed_domains,
        history_length=history_length,
        timestamp=timestamp,
        data_root=data_root,
    )
    return format_sse_frame(
        event="state_changed",
        data=data,
        event_id=f"{epoch}:{int(sequence)}",
    )


# --------------------------------------------------------------------------- errors / events


class SseCapacityError(DashboardError):
    """Structured ``503 service_unavailable`` refusal for an over-cap SSE project."""

    def __init__(self, project_id: str, *, cap: int) -> None:
        super().__init__(
            "service_unavailable",
            "SSE connection limit reached for project",
            status=503,
            details={"reason": "sse_connection_cap", "cap": int(cap)},
        )
        self.project_id = project_id
        self.cap = int(cap)


class SseBrokerClosedError(DashboardError):
    """Structured ``503 service_unavailable`` raised after broker shutdown."""

    def __init__(self) -> None:
        super().__init__(
            "service_unavailable",
            "SSE broker is closed",
            status=503,
            details={"reason": "sse_broker_closed"},
        )


@dataclass(frozen=True)
class SseEvent:
    """One emitted ``state_changed`` event (also useful for tests/integration)."""

    event: str
    event_id: str
    sequence: int
    data: Mapping[str, Any]
    frame: str


# --------------------------------------------------------------------------- subscription


class SseSubscription:
    """Bounded per-connection SSE frame queue with explicit cleanup/eviction hooks."""

    def __init__(
        self,
        broker: "SseBroker",
        subscription_id: int,
        project_id: str,
        *,
        epoch: str,
        max_queue_size: int,
    ) -> None:
        self._broker = broker
        self.subscription_id = subscription_id
        self.project_id = project_id
        self.epoch = epoch
        self.suppress_sequence: int | None = None
        self.created_at: datetime | None = None
        self.last_frame_at: datetime | None = None
        self._max_queue_size = max(1, int(max_queue_size))
        self._frames: deque[str] = deque()
        self._cond = threading.Condition()
        self._closed = False
        self._close_reason: str | None = None
        self._eviction_reason: str | None = None

    @property
    def closed(self) -> bool:
        with self._cond:
            return self._closed

    @property
    def close_reason(self) -> str | None:
        with self._cond:
            return self._close_reason

    @property
    def eviction_reason(self) -> str | None:
        with self._cond:
            return self._eviction_reason

    @property
    def evicted(self) -> bool:
        return self.eviction_reason is not None

    @property
    def pending_count(self) -> int:
        with self._cond:
            return len(self._frames)

    def _try_enqueue(self, frame: str) -> str:
        with self._cond:
            if self._closed:
                return "closed"
            if len(self._frames) >= self._max_queue_size:
                return "full"
            self._frames.append(frame)
            self._cond.notify()
            return "ok"

    def _mark_closed(self, reason: str, *, eviction: bool = False) -> bool:
        with self._cond:
            if self._closed:
                return False
            self._closed = True
            self._close_reason = reason
            if eviction:
                self._eviction_reason = reason
            self._frames.clear()
            self._cond.notify_all()
            return True

    def drain_available(self) -> list[str]:
        """Remove and return all currently queued frames without blocking."""
        with self._cond:
            frames = list(self._frames)
            self._frames.clear()
            return frames

    def get_frame(self, timeout: float | None = None) -> str | None:
        """Return the next queued frame, ``None`` on timeout or when closed."""
        deadline = None if timeout is None else time.monotonic() + max(0.0, float(timeout))
        with self._cond:
            while True:
                if self._closed:
                    return None
                if self._frames:
                    return self._frames.popleft()
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return None
                    self._cond.wait(remaining)
                else:
                    self._cond.wait(0.5)

    def iter_frames(self, *, poll_timeout: float = 0.5) -> Iterator[str]:
        """Yield frames until this subscription closes/evicts."""
        while not self.closed:
            frame = self.get_frame(poll_timeout)
            if frame is None:
                if self.closed:
                    break
                continue
            yield frame

    def unsubscribe(self) -> bool:
        """Remove this subscription from the broker and stop its poller if last."""
        return self._broker.unsubscribe(self)

    close = unsubscribe

    def mark_write_timeout(self) -> bool:
        """Eviction hook for a socket write that exceeded ``SSE_WRITE_TIMEOUT_SECONDS``."""
        return self._broker.evict_subscriber(self, reason="write_timeout")

    def __enter__(self) -> "SseSubscription":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        self.unsubscribe()
        return False


# --------------------------------------------------------------------------- broker internals


class _ProjectChannel:
    def __init__(self, project_id: str, metadata: ProjectMetadata) -> None:
        self.project_id = project_id
        self.metadata: ProjectMetadata | None = metadata
        self.last_domains: dict[str, str] | None = dict(metadata.domain_digests)
        self.subscribers: dict[int, SseSubscription] = {}
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.active = True
        self.last_poll_error: str | None = None


class SseBroker:
    """Per-server SSE epoch/sequence broker with one shared poller per project."""

    def __init__(
        self,
        config: DashboardConfig | str | os.PathLike[str],
        *,
        epoch: str | None = None,
        clock: Callable[[], datetime] | None = None,
        reader: Callable[[str], Any] | None = None,
        store_adapter: Any = None,
        poll_interval: float = SSE_POLL_INTERVAL_SECONDS,
        heartbeat_interval: float = SSE_HEARTBEAT_SECONDS,
        max_connections_per_project: int = SSE_MAX_CONNECTIONS_PER_PROJECT,
        write_timeout: float = SSE_WRITE_TIMEOUT_SECONDS,
        subscriber_queue_size: int = SSE_DEFAULT_QUEUE_SIZE,
        auto_start_pollers: bool = True,
        eviction_hook: Callable[[SseSubscription, str], None] | None = None,
    ) -> None:
        self.config = (
            config
            if isinstance(config, DashboardConfig)
            else DashboardConfig(data_root=Path(config))
        )
        self._clock = clock if clock is not None else self.config.clock
        if not callable(self._clock):
            raise TypeError("clock must be callable")
        self.data_root = Path(self.config.data_root)
        self.epoch = _validate_epoch(epoch) if epoch is not None else generate_epoch()
        if poll_interval <= 0:
            raise ValueError("poll_interval must be positive")
        if heartbeat_interval <= 0:
            raise ValueError("heartbeat_interval must be positive")
        if max_connections_per_project < 1:
            raise ValueError("max_connections_per_project must be >= 1")
        if write_timeout <= 0:
            raise ValueError("write_timeout must be positive")
        if subscriber_queue_size < 1:
            raise ValueError("subscriber_queue_size must be >= 1")
        if reader is None:
            adapter = store_adapter if store_adapter is not None else ProjectStateAdapter(self.config)
            if hasattr(adapter, "read_metadata") and callable(adapter.read_metadata):
                reader = adapter.read_metadata
            elif callable(adapter):
                reader = adapter
            else:
                raise TypeError("store_adapter must provide read_metadata or be callable")
        if not callable(reader):
            raise TypeError("reader must be callable")
        self._reader = reader
        self.poll_interval = float(poll_interval)
        self.heartbeat_interval = float(heartbeat_interval)
        self.max_connections_per_project = int(max_connections_per_project)
        self.write_timeout = float(write_timeout)
        self.subscriber_queue_size = int(subscriber_queue_size)
        self.auto_start_pollers = bool(auto_start_pollers)
        self.eviction_hook = eviction_hook
        self._lock = threading.RLock()
        self._channels: dict[str, _ProjectChannel] = {}
        self._init_locks: dict[str, threading.Lock] = {}
        self._sequences: dict[str, int] = {}
        self._subscription_counter = 0
        self._closed = False

    # ------------------------------------------------------------------ diagnostics

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed

    def set_eviction_hook(self, hook: Callable[[SseSubscription, str], None] | None) -> None:
        with self._lock:
            self.eviction_hook = hook

    def connection_count(self, project_id: str) -> int:
        with self._lock:
            channel = self._channels.get(project_id)
            if channel is None or not channel.active:
                return 0
            return len(channel.subscribers)

    def active_projects(self) -> list[str]:
        with self._lock:
            return sorted(
                channel.project_id
                for channel in self._channels.values()
                if channel.active and channel.metadata is not None
            )

    def metadata_for(self, project_id: str) -> ProjectMetadata | None:
        with self._lock:
            channel = self._channels.get(project_id)
            if channel is None or not channel.active:
                return None
            return channel.metadata

    def sequence_for(self, project_id: str) -> int:
        with self._lock:
            return self._sequences.get(project_id, 0)

    def poller_count(self) -> int:
        with self._lock:
            return sum(
                1
                for channel in self._channels.values()
                if channel.active
                and channel.thread is not None
                and channel.thread.is_alive()
            )

    def poller_thread_for(self, project_id: str) -> threading.Thread | None:
        with self._lock:
            channel = self._channels.get(project_id)
            if channel is None or not channel.active:
                return None
            return channel.thread

    # ------------------------------------------------------------------ subscribe / cleanup

    def subscribe(
        self,
        project_id: str,
        *,
        last_event_id: str | None = None,
    ) -> SseSubscription:
        """Create a subscription, queueing ``connected`` first.

        Raises the same structured project/state errors as the canonical store
        (400 invalid id / 404 unknown project / 503 corrupt/unreadable state)
        before any subscription or poller is retained.  Valid project ids whose
        project directory, ``state.json`` or an intermediate path component is a
        symlink map to ``404 project_not_found`` without reading target content,
        matching project-scoped endpoint semantics.  An over-cap project raises
        :class:`SseCapacityError` (503).
        """
        pid = paths.validate_project_id(project_id)
        parsed_last_id = parse_last_event_id(last_event_id)
        suppress_sequence = (
            parsed_last_id[1]
            if parsed_last_id is not None and parsed_last_id[0] == self.epoch
            else None
        )
        with self._lock:
            if self._closed:
                raise SseBrokerClosedError()
            init_lock = self._init_locks.setdefault(pid, threading.Lock())
        with init_lock:
            with self._lock:
                if self._closed:
                    raise SseBrokerClosedError()
                channel = self._channels.get(pid)
                if channel is not None and channel.active and channel.metadata is not None:
                    if len(channel.subscribers) >= self.max_connections_per_project:
                        raise SseCapacityError(pid, cap=self.max_connections_per_project)
                    now = self._now()
                    subscription = self._create_subscription_locked(pid, suppress_sequence, now)
                    channel.subscribers[subscription.subscription_id] = subscription
                    self._queue_connected_locked(channel, subscription, now)
                    self._ensure_poller_locked(channel)
                    return subscription
                if channel is not None and not channel.active:
                    self._channels.pop(pid, None)
            # No active shared metadata exists: perform the single initial read
            # outside the broker lock while holding the per-project init lock.
            try:
                metadata = _normalize_metadata(self._reader(pid))
            except DashboardError as exc:
                if exc.code == "symlink_rejected":
                    # Project-scoped contract: a valid id whose project
                    # directory, state.json or an intermediate path component
                    # is a symlink maps to 404 project_not_found.  The store's
                    # O_NOFOLLOW containment rejects before reading content, and
                    # no channel/poller/subscription is retained on rejection.
                    raise DashboardError(
                        "project_not_found",
                        "project not found",
                        status=404,
                        revision=None,
                        data_root=self.data_root,
                    ) from None
                raise
            except Exception:
                raise DashboardError(
                    "state_unreadable",
                    "project state is unreadable",
                    status=503,
                    revision=None,
                    data_root=self.data_root,
                ) from None
            now = self._now()
            with self._lock:
                if self._closed:
                    raise SseBrokerClosedError()
                existing = self._channels.get(pid)
                if existing is not None and existing.active and existing.metadata is not None:
                    if len(existing.subscribers) >= self.max_connections_per_project:
                        raise SseCapacityError(pid, cap=self.max_connections_per_project)
                    subscription = self._create_subscription_locked(pid, suppress_sequence, now)
                    existing.subscribers[subscription.subscription_id] = subscription
                    self._queue_connected_locked(existing, subscription, now)
                    self._ensure_poller_locked(existing)
                    return subscription
                channel = _ProjectChannel(pid, metadata)
                self._channels[pid] = channel
                subscription = self._create_subscription_locked(pid, suppress_sequence, now)
                channel.subscribers[subscription.subscription_id] = subscription
                self._queue_connected_locked(channel, subscription, now)
                self._ensure_poller_locked(channel)
                return subscription

    def _create_subscription_locked(
        self,
        project_id: str,
        suppress_sequence: int | None,
        now: datetime,
    ) -> SseSubscription:
        self._subscription_counter += 1
        subscription = SseSubscription(
            self,
            self._subscription_counter,
            project_id,
            epoch=self.epoch,
            max_queue_size=self.subscriber_queue_size,
        )
        subscription.created_at = now
        subscription.last_frame_at = now
        subscription.suppress_sequence = suppress_sequence
        return subscription

    def _queue_connected_locked(
        self,
        channel: _ProjectChannel,
        subscription: SseSubscription,
        now: datetime,
    ) -> None:
        metadata = channel.metadata
        if metadata is None:
            return
        sequence = self._sequences.get(channel.project_id, 0)
        frame = format_connected_frame(
            channel.project_id,
            epoch=self.epoch,
            sequence=sequence,
            revision=metadata.revision,
            timestamp=utc_iso(now),
            retry_ms=SSE_RETRY_MS,
            data_root=self.data_root,
        )
        status = subscription._try_enqueue(frame)
        if status == "ok":
            subscription.last_frame_at = now

    def _ensure_poller_locked(self, channel: _ProjectChannel) -> None:
        if not self.auto_start_pollers:
            return
        if channel.thread is not None and channel.thread.is_alive():
            return
        thread = threading.Thread(
            target=self._poller_loop,
            args=(channel,),
            name=f"dashboard-sse-poller-{channel.project_id}",
            daemon=True,
        )
        channel.thread = thread
        thread.start()

    def _poller_loop(self, channel: _ProjectChannel) -> None:
        while not channel.stop_event.wait(self.poll_interval):
            if not channel.active:
                break
            try:
                self.poll_once(channel.project_id)
            except Exception:
                # Resilience guard: a poll/broadcast fault must never kill the
                # shared poller or the server; reader failures are handled in
                # poll_once without emitting fabricated events.
                with self._lock:
                    if self._channels.get(channel.project_id) is channel:
                        channel.last_poll_error = "poll_failed"

    def unsubscribe(self, subscription: SseSubscription) -> bool:
        """Idempotently remove a subscriber and its poller/metadata if last."""
        if not isinstance(subscription, SseSubscription):
            return False
        return self._remove_subscription(
            subscription,
            reason="unsubscribed",
            eviction=False,
            fire_hook=False,
        )

    def evict_subscriber(
        self,
        subscription: SseSubscription,
        *,
        reason: str = "slow_subscriber",
    ) -> bool:
        """Evict a slow/timed-out subscriber, invoking the eviction hook once."""
        if not isinstance(subscription, SseSubscription):
            return False
        if not isinstance(reason, str) or not reason or "\r" in reason or "\n" in reason:
            raise ValueError("eviction reason must be a single-line non-empty string")
        return self._remove_subscription(
            subscription,
            reason=reason,
            eviction=True,
            fire_hook=True,
        )

    def _remove_subscription(
        self,
        subscription: SseSubscription,
        *,
        reason: str,
        eviction: bool,
        fire_hook: bool,
    ) -> bool:
        thread_to_join: threading.Thread | None = None
        with self._lock:
            channel = self._channels.get(subscription.project_id)
            if channel is not None:
                existing = channel.subscribers.get(subscription.subscription_id)
                if existing is subscription:
                    del channel.subscribers[subscription.subscription_id]
                if not channel.subscribers and channel.active:
                    thread_to_join = self._deactivate_channel_locked(channel)
            newly_closed = subscription._mark_closed(reason, eviction=eviction)
        if thread_to_join is not None and thread_to_join is not threading.current_thread():
            thread_to_join.join(timeout=2.0)
        if fire_hook and newly_closed:
            self._invoke_eviction_hook(subscription, reason)
        return newly_closed

    def _deactivate_channel_locked(self, channel: _ProjectChannel) -> threading.Thread | None:
        if not channel.active:
            return None
        channel.active = False
        channel.stop_event.set()
        channel.metadata = None
        channel.last_domains = None
        if self._channels.get(channel.project_id) is channel:
            self._channels.pop(channel.project_id, None)
        return channel.thread

    def _invoke_eviction_hook(self, subscription: SseSubscription, reason: str) -> None:
        with self._lock:
            hook = self.eviction_hook
        if hook is None:
            return
        try:
            hook(subscription, reason)
        except Exception:
            # A failing transport callback must not break shared fan-out or
            # poller cleanup; the subscription is already removed/closed.
            return None

    # ------------------------------------------------------------------ polling / fan-out

    def _now(self) -> datetime:
        return self._clock()

    def _deliver_locked(
        self,
        subscription: SseSubscription,
        frame: str,
        now: datetime,
        evicted: dict[int, tuple[SseSubscription, str]],
    ) -> None:
        if subscription.subscription_id in evicted or subscription.closed:
            return
        status = subscription._try_enqueue(frame)
        if status == "ok":
            subscription.last_frame_at = now
        elif status == "full":
            evicted.setdefault(subscription.subscription_id, (subscription, "slow_subscriber"))

    def _broadcast_locked(
        self,
        channel: _ProjectChannel,
        event: SseEvent,
        now: datetime,
        evicted: dict[int, tuple[SseSubscription, str]],
    ) -> None:
        for subscription in list(channel.subscribers.values()):
            if subscription.closed:
                continue
            if (
                subscription.suppress_sequence is not None
                and event.sequence <= subscription.suppress_sequence
            ):
                continue
            self._deliver_locked(subscription, event.frame, now, evicted)

    def _heartbeat_locked(
        self,
        channel: _ProjectChannel,
        now: datetime,
        evicted: dict[int, tuple[SseSubscription, str]],
    ) -> None:
        for subscription in list(channel.subscribers.values()):
            if subscription.subscription_id in evicted or subscription.closed:
                continue
            last = subscription.last_frame_at or subscription.created_at
            if last is None:
                continue
            try:
                elapsed = (now - last).total_seconds()
            except (TypeError, AttributeError):
                continue
            if elapsed >= self.heartbeat_interval:
                frame = format_heartbeat_comment(utc_iso(now))
                self._deliver_locked(subscription, frame, now, evicted)

    def _apply_evictions_locked(
        self,
        channel: _ProjectChannel,
        evicted: dict[int, tuple[SseSubscription, str]],
    ) -> tuple[list[tuple[SseSubscription, str]], threading.Thread | None]:
        records: list[tuple[SseSubscription, str]] = []
        for subscription, reason in evicted.values():
            channel.subscribers.pop(subscription.subscription_id, None)
            if subscription._mark_closed(reason, eviction=True):
                records.append((subscription, reason))
        thread_to_join: threading.Thread | None = None
        if not channel.subscribers and channel.active:
            thread_to_join = self._deactivate_channel_locked(channel)
        return records, thread_to_join

    def poll_once(self, project_id: str) -> SseEvent | None:
        """Perform one shared poll interval tick for ``project_id``.

        Reads compact metadata once, emits/broadcasts one ``state_changed`` only
        on a revision change (returned as :class:`SseEvent`), suppresses
        duplicate revisions, emits due heartbeats and applies slow-subscriber
        evictions.  Read failures retain the previous revision and emit nothing.
        """
        pid = paths.validate_project_id(project_id)
        with self._lock:
            channel = self._channels.get(pid)
            if channel is None or not channel.active:
                return None
            reader = self._reader
        current: ProjectMetadata | None = None
        read_error = False
        try:
            current = _normalize_metadata(reader(pid))
        except Exception as exc:
            read_error = True
            with self._lock:
                if self._channels.get(pid) is channel:
                    code = getattr(exc, "code", None)
                    channel.last_poll_error = code if isinstance(code, str) and code else "read_failed"
        now = self._now()
        emitted: SseEvent | None = None
        evicted_records: list[tuple[SseSubscription, str]] = []
        thread_to_join: threading.Thread | None = None
        with self._lock:
            if self._channels.get(pid) is not channel or not channel.active:
                return None
            evicted: dict[int, tuple[SseSubscription, str]] = {}
            if not read_error and current is not None:
                metadata = current
                previous = channel.metadata
                should_emit = False
                if metadata.revision is not None:
                    if previous is None or previous.revision is None:
                        should_emit = True
                    elif metadata.revision != previous.revision:
                        should_emit = True
                if should_emit:
                    if previous is None or previous.revision is None or not previous.domain_digests:
                        hints: list[str] = []
                    else:
                        hints = diff_domain_hints(previous.domain_digests, metadata.domain_digests)
                    sequence = self._sequences.get(pid, 0) + 1
                    self._sequences[pid] = sequence
                    timestamp = utc_iso(now)
                    data = build_state_changed_data(
                        pid,
                        epoch=self.epoch,
                        sequence=sequence,
                        revision=metadata.revision,
                        changed_domains=hints,
                        history_length=metadata.history_length,
                        timestamp=timestamp,
                        data_root=self.data_root,
                    )
                    event_id = f"{self.epoch}:{sequence}"
                    frame = format_sse_frame(
                        event="state_changed",
                        data=data,
                        event_id=event_id,
                    )
                    emitted = SseEvent(
                        event="state_changed",
                        event_id=event_id,
                        sequence=sequence,
                        data=dict(data),
                        frame=frame,
                    )
                    channel.metadata = metadata
                    channel.last_domains = dict(metadata.domain_digests)
                    channel.last_poll_error = None
                    self._broadcast_locked(channel, emitted, now, evicted)
                else:
                    channel.last_poll_error = None
            self._heartbeat_locked(channel, now, evicted)
            evicted_records, thread_to_join = self._apply_evictions_locked(channel, evicted)
        if thread_to_join is not None and thread_to_join is not threading.current_thread():
            thread_to_join.join(timeout=2.0)
        for subscription, reason in evicted_records:
            self._invoke_eviction_hook(subscription, reason)
        return emitted

    # ------------------------------------------------------------------ shutdown

    def close(self) -> None:
        """Stop all pollers and close all subscriptions (idempotent)."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            channels = list(self._channels.values())
            self._channels.clear()
            threads: list[threading.Thread] = []
            for channel in channels:
                channel.active = False
                channel.stop_event.set()
                channel.metadata = None
                channel.last_domains = None
                for subscription in list(channel.subscribers.values()):
                    subscription._mark_closed("broker_closed", eviction=False)
                channel.subscribers.clear()
                if channel.thread is not None:
                    threads.append(channel.thread)
        current = threading.current_thread()
        for thread in threads:
            if thread is not current and thread.is_alive():
                thread.join(timeout=2.0)

    def __enter__(self) -> "SseBroker":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        self.close()
        return False


__all__ = [
    "ALLOWED_DOMAIN_TAGS",
    "EVICTION_REASONS",
    "NO_REPLAY_NOTE",
    "ProjectMetadata",
    "ProjectStateAdapter",
    "RECONNECT_GUIDANCE",
    "SSE_CACHE_CONTROL",
    "SSE_CONTENT_TYPE",
    "SSE_DEFAULT_QUEUE_SIZE",
    "SSE_HEADERS",
    "SseBroker",
    "SseBrokerClosedError",
    "SseCapacityError",
    "SseEvent",
    "SseSubscription",
    "build_connected_data",
    "build_state_changed_data",
    "diff_domain_hints",
    "format_connected_frame",
    "format_heartbeat_comment",
    "format_sse_frame",
    "format_state_changed_frame",
    "generate_epoch",
    "metadata_from_state",
    "parse_last_event_id",
    "read_project_metadata",
    "sse_response_headers",
]
