"""Read-only delegation flat list and parent/child tree read model (Phase 2).

Contract: ``docs/dashboard-api.md`` section 6.7.

The endpoint derives exclusively from the canonical project snapshot loaded via
:mod:`dashboard.store` / :mod:`dashboard.projects_api`; it never writes files,
never spawns a process and never opens token/secret paths.  Session identifiers
are converted to opaque redacted labels before serialization:

* values starting with ``ses_`` become ``ses_<redacted>``;
* other non-empty session-like values become ``<redacted-session>``;
* empty strings and ``None`` are preserved.

``review_id`` is derived only for checks without a task association when the
raw child session matches a canonical review session indexed by
``SnapshotIndex.reviews_by_session``.  The tree is built from checks carrying
both parent and child labels; cycles are broken by first-seen (chronological)
order.
"""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Callable

from . import errors, freshness, projects_api, redaction
from .config import DashboardConfig

# --------------------------------------------------------------------------- contract strings / fields

DELEGATION_NOTE = (
    "Session parentage is protocol-recorded evidence from canonical state; "
    "session labels are opaque redacted labels and are not reversible."
)
DELEGATION_AUTHORITATIVE_SOURCE = "state.json project.model_lock.delegation_checks"
DELEGATION_FIELDS = (
    "id",
    "at",
    "stage",
    "agent",
    "task_id",
    "review_id",
    "delegation_depth",
    "parent_session",
    "child_session",
    "parent_model_id",
    "configured_model_id",
    "resolved_model_id",
    "runtime_model_id",
    "verification_level",
    "result",
    "source",
    "lock_version",
    "verified_at",
)
TREE_NODE_FIELDS = (
    "session",
    "delegation_depth",
    "first_seen_at",
    "children",
    "check_ids",
)
DELEGATIONS_TOP_FIELDS = (
    "project_id",
    "delegations",
    "tree",
    "count",
    "note",
    "authoritative_source",
)


# --------------------------------------------------------------------------- helpers


def _normalize_iso(value: Any) -> Any:
    if value is None:
        return None
    if not isinstance(value, str):
        return None
    if not value:
        return value
    parsed = freshness.parse_utc_timestamp(value)
    if parsed is None:
        return value
    return parsed.isoformat()


def _session_label(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
    if not isinstance(value, str):
        value = str(value)
    if value == "":
        return ""
    if value in (
        redaction.REDACTED_SESSION_LABEL,
        redaction.REDACTED_OPAQUE_SESSION_LABEL,
    ):
        return value
    if value.startswith("ses_"):
        return redaction.REDACTED_SESSION_LABEL
    return redaction.REDACTED_OPAQUE_SESSION_LABEL


def _state_lock(state: Any) -> Mapping[str, Any] | None:
    if not isinstance(state, Mapping):
        return None
    project = state.get("project")
    if not isinstance(project, Mapping):
        return None
    lock = project.get("model_lock")
    return lock if isinstance(lock, Mapping) else None


def _raw_parent_session(check: Mapping[str, Any]) -> Any:
    value = check.get("parent_session_id")
    if value is None:
        value = check.get("parent_session")
    return value


def _raw_child_session(check: Mapping[str, Any]) -> Any:
    value = check.get("child_session_id")
    if value is None:
        value = check.get("child_session")
    return value


def _canonical_checks(snapshot: Any) -> list[Mapping[str, Any]]:
    """Return canonical delegation check records; missing lock yields empty."""
    if _state_lock(getattr(snapshot, "state", None)) is None:
        return []
    checks = getattr(snapshot, "delegation_checks", None)
    if not isinstance(checks, list):
        return []
    return [check for check in checks if isinstance(check, Mapping)]


def _review_id_for_child(snapshot: Any, raw_child: Any) -> str | None:
    if not isinstance(raw_child, str) or not raw_child:
        return None
    index = getattr(snapshot, "index", None)
    reviews_by_session = getattr(index, "reviews_by_session", None)
    if not isinstance(reviews_by_session, Mapping):
        return None
    candidates = reviews_by_session.get(raw_child)
    if not isinstance(candidates, list) or not candidates:
        return None
    ordered = sorted(
        (review for review in candidates if isinstance(review, Mapping)),
        key=lambda review: (
            str(review.get("created_at") or ""),
            str(review.get("id") or ""),
        ),
    )
    if not ordered:
        return None
    review_id = ordered[0].get("id")
    return review_id if isinstance(review_id, str) else None


def _project_check_raw(
    check: Mapping[str, Any],
    snapshot: Any,
) -> dict[str, Any]:
    task_id = check.get("task_id")
    raw_child = _raw_child_session(check)
    review_id = None if task_id is not None else _review_id_for_child(snapshot, raw_child)
    return {
        "id": check.get("id"),
        "at": _normalize_iso(check.get("at")),
        "stage": check.get("stage"),
        "agent": check.get("agent"),
        "task_id": task_id,
        "review_id": review_id,
        "delegation_depth": check.get("delegation_depth"),
        "parent_session": _session_label(_raw_parent_session(check)),
        "child_session": _session_label(raw_child),
        "parent_model_id": check.get("parent_model_id"),
        "configured_model_id": check.get("configured_model_id"),
        "resolved_model_id": check.get("resolved_model_id"),
        "runtime_model_id": check.get("runtime_model_id"),
        "verification_level": check.get("verification_level"),
        "result": check.get("result"),
        "source": check.get("source"),
        "lock_version": check.get("lock_version"),
        "verified_at": _normalize_iso(check.get("verified_at")),
    }


def _delegation_sort_key(item: Mapping[str, Any]) -> tuple[str, str]:
    return (str(item.get("at") or ""), str(item.get("id") or ""))


def _project_records(
    records: list[Mapping[str, Any]],
    fields: tuple[str, ...],
    *,
    data_root: Path | str,
) -> list[dict[str, Any]]:
    redacted = redaction.redact(list(records), data_root=data_root)
    if not isinstance(redacted, list):
        redacted = []
    projected: list[dict[str, Any]] = []
    for item in redacted:
        if not isinstance(item, Mapping):
            continue
        projected.append({field: item.get(field) for field in fields})
    return projected


def project_delegation_checks(snapshot: Any, data_root: Path | str) -> list[dict[str, Any]]:
    """Projected, redacted canonical delegation checks sorted ``(at, id)``."""
    raw_items = [
        _project_check_raw(check, snapshot)
        for check in _canonical_checks(snapshot)
    ]
    raw_items.sort(key=_delegation_sort_key)
    return _project_records(raw_items, DELEGATION_FIELDS, data_root=data_root)


# --------------------------------------------------------------------------- tree


def _node_sort_key(node: Mapping[str, Any]) -> tuple[str, str]:
    return (str(node.get("first_seen_at") or ""), str(node.get("session") or ""))


def _update_node(
    nodes: dict[str, dict[str, Any]],
    check_ids: dict[str, set[str]],
    label: str,
    *,
    at: Any,
    depth: Any,
    check_id: Any,
) -> None:
    node = nodes.get(label)
    if node is None:
        node = {"session": label, "first_seen_at": at}
        nodes[label] = node
        check_ids[label] = set()
    elif at is not None:
        current = node.get("first_seen_at")
        if current is None or str(at) < str(current):
            node["first_seen_at"] = at
    if isinstance(depth, int) and not isinstance(depth, bool):
        current_depth = node.get("delegation_depth")
        if current_depth is None or depth < current_depth:
            node["delegation_depth"] = depth
    if isinstance(check_id, str) and check_id:
        check_ids[label].add(check_id)


def _would_cycle(parent: str, child: str, parent_of: Mapping[str, str]) -> bool:
    current: str | None = parent
    seen: set[str] = set()
    while current is not None and current not in seen:
        if current == child:
            return True
        seen.add(current)
        current = parent_of.get(current)
    return False


def build_delegation_tree(delegations: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Build deterministic parent/child tree from redacted delegation projections."""
    nodes: dict[str, dict[str, Any]] = {}
    check_ids: dict[str, set[str]] = {}
    parent_of: dict[str, str] = {}
    children_of: dict[str, list[str]] = {}

    for item in delegations:
        parent = item.get("parent_session")
        child = item.get("child_session")
        if not isinstance(parent, str) or not parent:
            continue
        if not isinstance(child, str) or not child:
            continue
        at = item.get("at")
        depth = item.get("delegation_depth")
        check_id = item.get("id")
        _update_node(nodes, check_ids, parent, at=at, depth=depth, check_id=check_id)
        _update_node(nodes, check_ids, child, at=at, depth=depth, check_id=check_id)
        if parent == child:
            # Self-reference: an edge would be a cycle; keep the evidence node.
            continue
        if child in parent_of:
            # First-seen parent wins; later edges never detach or duplicate a node.
            continue
        if _would_cycle(parent, child, parent_of):
            continue
        parent_of[child] = parent
        children_of.setdefault(parent, []).append(child)

    def build_node(label: str) -> dict[str, Any]:
        node = nodes[label]
        child_labels = sorted(
            children_of.get(label, []),
            key=lambda child_label: _node_sort_key(nodes[child_label]),
        )
        children = [build_node(child_label) for child_label in child_labels]
        sorted_ids = sorted(check_ids.get(label, set()))
        return {
            "session": label,
            "delegation_depth": node.get("delegation_depth"),
            "first_seen_at": node.get("first_seen_at"),
            "children": children,
            "check_ids": sorted_ids,
        }

    roots = [label for label in nodes if label not in parent_of]
    roots.sort(key=lambda label: _node_sort_key(nodes[label]))
    return [build_node(label) for label in roots]


# --------------------------------------------------------------------------- data / envelope


def _delegations_data(snapshot: Any, data_root: Path | str) -> dict[str, Any]:
    delegations = project_delegation_checks(snapshot, data_root)
    tree = build_delegation_tree(delegations)
    raw = {
        "project_id": snapshot.project_id,
        "delegations": delegations,
        "tree": tree,
        "count": len(delegations),
        "note": DELEGATION_NOTE,
        "authoritative_source": DELEGATION_AUTHORITATIVE_SOURCE,
    }
    redacted = redaction.redact(raw, data_root=data_root)
    if not isinstance(redacted, Mapping):
        redacted = {}
    result = {field: redacted.get(field) for field in DELEGATIONS_TOP_FIELDS}
    result["note"] = DELEGATION_NOTE
    result["authoritative_source"] = DELEGATION_AUTHORITATIVE_SOURCE
    if not isinstance(result.get("delegations"), list):
        result["delegations"] = []
    if not isinstance(result.get("tree"), list):
        result["tree"] = []
    result["count"] = len(result["delegations"])
    return result


def _delegations_result(
    config_or_root: DashboardConfig | str | Path,
    project_id: str,
    *,
    clock_fn: Callable[[], Any],
    data_root: Path,
) -> tuple[dict[str, Any], str]:
    snapshot = projects_api.load_project_snapshot(
        config_or_root, project_id, data_root=data_root
    )
    data = _delegations_data(snapshot, data_root)
    return data, snapshot.revision


def build_project_delegations(
    config_or_root: DashboardConfig | str | Path,
    project_id: str,
    *,
    clock: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Build the ``data`` payload for ``GET /api/projects/{projectId}/delegations``."""
    data_root, clock_fn = projects_api.resolve_context(config_or_root, clock)
    data, _revision = _delegations_result(
        config_or_root,
        project_id,
        clock_fn=clock_fn,
        data_root=data_root,
    )
    return data


def build_project_delegations_response(
    config_or_root: DashboardConfig | str | Path,
    project_id: str,
    *,
    clock: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Build the full success envelope for the delegations endpoint."""
    data_root, clock_fn = projects_api.resolve_context(config_or_root, clock)
    data, revision = _delegations_result(
        config_or_root,
        project_id,
        clock_fn=clock_fn,
        data_root=data_root,
    )
    return errors.success_envelope(data, revision=revision, clock=clock_fn)


# Friendly aliases used by routes/integration tasks.
build_delegations = build_project_delegations
build_delegations_response = build_project_delegations_response
delegations_data = build_project_delegations
project_delegations_data = build_project_delegations
delegations_response = build_project_delegations_response
project_delegations_response = build_project_delegations_response


__all__ = [
    "DELEGATION_AUTHORITATIVE_SOURCE",
    "DELEGATION_FIELDS",
    "DELEGATION_NOTE",
    "DELEGATIONS_TOP_FIELDS",
    "TREE_NODE_FIELDS",
    "build_delegation_tree",
    "build_delegations",
    "build_delegations_response",
    "build_project_delegations",
    "build_project_delegations_response",
    "delegations_data",
    "delegations_response",
    "project_delegation_checks",
    "project_delegations_data",
    "project_delegations_response",
]
