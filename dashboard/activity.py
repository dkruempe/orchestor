"""Read-only activity timeline read model (Phase 2, contract section 6.8).

The endpoint is a pure pagination view over the canonical ``state.history``
list.  It never invents events, never writes and never keeps a second event
store: newest-first ordering is derived from canonical history ordinals, and
payloads are bounded by the documented ``limit`` ranges and body budgets.

Design constraints
------------------
* ``limit`` defaults to ``ACTIVITY_DEFAULT_LIMIT`` (100), is capped at
  ``ACTIVITY_MAX_LIMIT`` (500) and is strictly parsed as a decimal integer.
* ``before`` is an exclusive upper-bound cursor ``h:<ordinal>`` in canonical
  history index order (``0 <= ordinal <= total_history``).
* ``type`` is an exact event-name filter matching ``^[a-z][a-z0-9_-]{0,63}$``.
* Unknown or duplicate query parameters are rejected with ``400
  invalid_request``; invalid filters map to ``invalid_filter``; invalid
  cursors map to ``invalid_cursor``.
* Pagination is one reverse single pass over canonical history: no duplicates
  and no gaps while history is unchanged (append-only).  Only the selected
  page is redacted and projected, so a full state copy never enters the
  payload.
* Event details are recursively redacted (sessions, tokens, absolute paths)
  through :mod:`dashboard.redaction` with the injected data root.
* Project validation/loading is reused from :mod:`dashboard.projects_api`, so
  unknown, path-like and symlinked projects map consistently to ``404`` and
  corrupt/unreadable states keep their structured ``503`` codes.
"""
from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from typing import Any, Callable
from urllib.parse import parse_qsl

from . import errors, freshness, paths, projects_api, redaction
from .config import (
    ACTIVITY_DEFAULT_LIMIT,
    ACTIVITY_EVENT_FIELDS,
    ACTIVITY_MAX_LIMIT,
    ACTIVITY_QUERY_PARAMS,
    DashboardConfig,
)
from .errors import DashboardError, status_for_error

# --------------------------------------------------------------------------- contract constants

ACTIVITY_ORDER = "newest_first"
_EVENT_TYPE_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_DECIMAL_RE = re.compile(r"^[0-9]+$")
_CURSOR_RE = re.compile(r"^h:([0-9]+)$")
_QUERY_PARAM_NAMES = frozenset(ACTIVITY_QUERY_PARAMS)

_UNSET = object()


# --------------------------------------------------------------------------- errors / helpers


def _invalid(
    code: str,
    message: str,
    *,
    field: str,
    data_root: Any,
    revision: str | None,
    details: Mapping[str, Any] | None = None,
) -> DashboardError:
    err_details: dict[str, Any] = {"field": field}
    if details:
        err_details.update(details)
    return DashboardError(
        code,
        message,
        status=status_for_error(code) if code in errors.ERROR_STATUS else 400,
        details=err_details,
        revision=revision,
        data_root=data_root,
    )


def _normalize_timestamp(value: Any) -> Any:
    if not isinstance(value, str) or not value:
        return value
    parsed = freshness.parse_utc_timestamp(value)
    if parsed is None:
        return value
    return parsed.isoformat()


# --------------------------------------------------------------------------- query parsing


def _iter_source_pairs(source: Any) -> list[tuple[str, Any]]:
    """Normalize one query-parameter source into ordered ``(key, value)`` pairs."""
    if source is None:
        return []
    if isinstance(source, str):
        text = source[1:] if source.startswith("?") else source
        if not text:
            return []
        return list(parse_qsl(text, keep_blank_values=True))
    if isinstance(source, Mapping):
        pairs: list[tuple[str, Any]] = []
        for key, value in source.items():
            if isinstance(value, (list, tuple)):
                for item in value:
                    pairs.append((key, item))
            else:
                pairs.append((key, value))
        return pairs
    if isinstance(source, Sequence) and not isinstance(source, (bytes, bytearray)):
        pairs = []
        for item in source:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                raise ValueError("query parameter pairs must be (name, value) 2-tuples")
            pairs.append((item[0], item[1]))
        return pairs
    raise ValueError("query parameters must be a query string, mapping or pair sequence")


def _collect_pairs(
    sources: Sequence[Any],
    explicit: Sequence[tuple[str, Any, bool]],
) -> list[tuple[Any, Any]]:
    pairs: list[tuple[Any, Any]] = []
    for source in sources:
        if source is None:
            continue
        try:
            pairs.extend(_iter_source_pairs(source))
        except ValueError as exc:
            raise DashboardError(
                "invalid_request",
                str(exc),
                status=400,
            ) from None
    for name, value, present in explicit:
        if present and value is not None:
            pairs.append((name, value))
    return pairs


def _parse_pairs(
    pairs: Sequence[tuple[Any, Any]],
    *,
    total_history: int | None,
    data_root: Any,
    revision: str | None,
) -> dict[str, Any]:
    # Unknown and duplicate names are request-shape errors and take precedence
    # over value validation (contract 6.8 / 5.3).
    seen: set[str] = set()
    values: dict[str, Any] = {}
    for raw_key, raw_value in pairs:
        key = raw_key if isinstance(raw_key, str) else str(raw_key)
        if key not in _QUERY_PARAM_NAMES:
            raise _invalid(
                "invalid_request",
                "unknown query parameter",
                field=key,
                data_root=data_root,
                revision=revision,
            )
        if key in seen:
            raise _invalid(
                "invalid_request",
                "duplicate query parameter",
                field=key,
                data_root=data_root,
                revision=revision,
            )
        seen.add(key)
        values[key] = raw_value

    limit = ACTIVITY_DEFAULT_LIMIT
    if "limit" in values:
        raw_limit = values["limit"]
        if isinstance(raw_limit, bool):
            parsed_limit: int | None = None
        elif isinstance(raw_limit, int):
            parsed_limit = raw_limit
        elif isinstance(raw_limit, str) and _DECIMAL_RE.fullmatch(raw_limit):
            parsed_limit = int(raw_limit)
        else:
            parsed_limit = None
        if parsed_limit is None or not (1 <= parsed_limit <= ACTIVITY_MAX_LIMIT):
            raise _invalid(
                "invalid_filter",
                f"limit must be an integer between 1 and {ACTIVITY_MAX_LIMIT}",
                field="limit",
                data_root=data_root,
                revision=revision,
            )
        limit = parsed_limit

    event_type: str | None = None
    if "type" in values:
        raw_type = values["type"]
        if not isinstance(raw_type, str) or _EVENT_TYPE_RE.fullmatch(raw_type) is None:
            raise _invalid(
                "invalid_filter",
                "type must match ^[a-z][a-z0-9_-]{0,63}$",
                field="type",
                data_root=data_root,
                revision=revision,
            )
        event_type = raw_type

    before_ordinal: int | None = None
    before_cursor: str | None = None
    if "before" in values:
        raw_before = values["before"]
        match = _CURSOR_RE.fullmatch(raw_before) if isinstance(raw_before, str) else None
        if match is None:
            raise _invalid(
                "invalid_cursor",
                "before must be a cursor of the form h:<ordinal>",
                field="before",
                data_root=data_root,
                revision=revision,
            )
        before_ordinal = int(match.group(1))
        if total_history is not None and before_ordinal > total_history:
            raise _invalid(
                "invalid_cursor",
                "before cursor is out of range",
                field="before",
                data_root=data_root,
                revision=revision,
                details={"total_history": total_history},
            )
        before_cursor = f"h:{before_ordinal}"

    return {
        "limit": limit,
        "type": event_type,
        "before": before_ordinal,
        "before_cursor": before_cursor,
    }


def validate_activity_query(
    query: Any = None,
    *,
    total_history: int | None = None,
    params: Any = None,
    query_params: Any = None,
    limit: Any = _UNSET,
    before: Any = _UNSET,
    type: Any = _UNSET,
    event_type: Any = _UNSET,
    data_root: Any = None,
    revision: str | None = None,
) -> dict[str, Any]:
    """Validate activity query parameters without touching the filesystem.

    ``query``/``params``/``query_params`` may be a raw query string, a mapping
    or a sequence of ``(name, value)`` pairs.  When ``total_history`` is
    supplied the ``before`` upper bound is checked as well.  Returns the
    normalized ``{"limit", "type", "before", "before_cursor"}`` mapping.
    """
    type_aliases = [(name, value) for name, value in (("type", type), ("type", event_type)) if value is not _UNSET]
    pairs = _collect_pairs(
        (query, params, query_params),
        [
            ("limit", limit, limit is not _UNSET),
            ("before", before, before is not _UNSET),
        ]
        + [(name, value, True) for name, value in type_aliases],
    )
    return _parse_pairs(
        pairs,
        total_history=total_history,
        data_root=data_root,
        revision=revision,
    )


# --------------------------------------------------------------------------- projection / pagination


def _project_event(
    event: Mapping[str, Any],
    ordinal: int,
    data_root: Any,
) -> dict[str, Any]:
    raw_details = event.get("details")
    if isinstance(raw_details, Mapping):
        details: Any = dict(raw_details)
    else:
        details = {}
    raw = {
        "at": _normalize_timestamp(event.get("at")),
        "event": event.get("event"),
        "details": details,
        "cursor": f"h:{ordinal}",
        "ordinal": ordinal,
    }
    redacted = redaction.redact(raw, data_root=data_root)
    if not isinstance(redacted, Mapping):
        redacted = {}
    return {field: redacted.get(field) for field in ACTIVITY_EVENT_FIELDS}


def paginate_history(
    history: Sequence[Any],
    *,
    limit: int = ACTIVITY_DEFAULT_LIMIT,
    before: int | None = None,
    event_type: str | None = None,
    data_root: Any = None,
) -> tuple[list[dict[str, Any]], bool, int | None]:
    """Select one newest-first page in a single reverse pass over history.

    Returns ``(events, has_more, last_returned_ordinal)``.  ``before`` is an
    exclusive upper bound; matching events are emitted strictly in descending
    ordinal order, so unchanged history paginates with no duplicates or gaps.
    """
    total = len(history)
    upper = total if before is None else before
    upper = max(0, min(upper, total))
    events: list[dict[str, Any]] = []
    has_more = False
    last_ordinal: int | None = None
    for ordinal in range(upper - 1, -1, -1):
        raw_event = history[ordinal]
        if not isinstance(raw_event, Mapping):
            continue
        if event_type is not None and raw_event.get("event") != event_type:
            continue
        if len(events) < limit:
            events.append(_project_event(raw_event, ordinal, data_root))
            last_ordinal = ordinal
        else:
            has_more = True
            break
    return events, has_more, last_ordinal


# --------------------------------------------------------------------------- public builders


def _build_activity(
    config_or_root: DashboardConfig | str | os.PathLike[str],
    project_id: str,
    *,
    query: Any = None,
    params: Any = None,
    query_params: Any = None,
    limit: Any = _UNSET,
    before: Any = _UNSET,
    type: Any = _UNSET,
    event_type: Any = _UNSET,
    clock: Callable[[], Any] | None = None,
) -> tuple[dict[str, Any], str, Callable[[], Any], Any]:
    data_root, clock_fn = projects_api.resolve_context(config_or_root, clock)
    # Project validation/loading is the canonical gate: unknown/path-like/
    # symlinked projects map to 404 and corrupt/unreadable state to 503.
    snapshot = projects_api.load_project_snapshot(
        config_or_root,
        project_id,
        data_root=data_root,
    )
    state = snapshot.state if isinstance(snapshot.state, Mapping) else {}
    raw_history = state.get("history")
    history = raw_history if isinstance(raw_history, list) else []
    total_history = len(history)

    parsed = validate_activity_query(
        query,
        total_history=total_history,
        params=params,
        query_params=query_params,
        limit=limit,
        before=before,
        type=type,
        event_type=event_type,
        data_root=data_root,
        revision=snapshot.revision,
    )
    events, has_more, last_ordinal = paginate_history(
        history,
        limit=parsed["limit"],
        before=parsed["before"],
        event_type=parsed["type"],
        data_root=data_root,
    )
    next_before = f"h:{last_ordinal}" if (has_more and last_ordinal is not None) else None
    data = {
        "project_id": snapshot.project_id,
        "events": events,
        "count": len(events),
        "limit": parsed["limit"],
        "before": parsed["before_cursor"],
        "next_before": next_before,
        "has_more": has_more,
        "total_history": total_history,
        "order": ACTIVITY_ORDER,
    }
    return data, snapshot.revision, clock_fn, data_root


def build_activity_data(
    config_or_root: DashboardConfig | str | os.PathLike[str],
    project_id: str,
    *,
    query: Any = None,
    params: Any = None,
    query_params: Any = None,
    limit: Any = _UNSET,
    before: Any = _UNSET,
    type: Any = _UNSET,
    event_type: Any = _UNSET,
    clock: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Return the ``data`` object for ``GET /api/projects/{projectId}/activity``."""
    data, _revision, _clock_fn, _root = _build_activity(
        config_or_root,
        project_id,
        query=query,
        params=params,
        query_params=query_params,
        limit=limit,
        before=before,
        type=type,
        event_type=event_type,
        clock=clock,
    )
    return data


def build_activity_response(
    config_or_root: DashboardConfig | str | os.PathLike[str],
    project_id: str,
    *,
    query: Any = None,
    params: Any = None,
    query_params: Any = None,
    limit: Any = _UNSET,
    before: Any = _UNSET,
    type: Any = _UNSET,
    event_type: Any = _UNSET,
    clock: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Build the full success/error-usable envelope for ``/activity`` (revision set)."""
    data, revision, clock_fn, _root = _build_activity(
        config_or_root,
        project_id,
        query=query,
        params=params,
        query_params=query_params,
        limit=limit,
        before=before,
        type=type,
        event_type=event_type,
        clock=clock,
    )
    return errors.success_envelope(data, revision=revision, clock=clock_fn)


def clear_default_adapters() -> None:  # pragma: no cover - compatibility shim
    """Compatibility no-op; activity never creates adapters or spawns engines."""
    return None


# Friendly aliases used by route/integration tasks.
activity_data = build_activity_data
activity_response = build_activity_response
build_activity = build_activity_response
activity_envelope = build_activity_response
list_activity_data = build_activity_data
activity_list_response = build_activity_response


__all__ = [
    "ACTIVITY_ORDER",
    "build_activity",
    "build_activity_data",
    "build_activity_response",
    "activity_data",
    "activity_envelope",
    "activity_list_response",
    "activity_response",
    "clear_default_adapters",
    "list_activity_data",
    "paginate_history",
    "validate_activity_query",
]
