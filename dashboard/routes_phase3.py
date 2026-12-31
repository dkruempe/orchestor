"""Phase 3 workflow, task-detail and reviews routes for the read-only dashboard.

Contract: ``docs/dashboard-api.md`` sections 4.3, 6.11, 6.12 and 6.13.

``register_phase3_routes(registry)`` registers exactly the three
``PHASE3_ROUTE_PATTERNS`` from ``dashboard/config.py`` as phase-tagged
``GET``/``HEAD`` JSON routes.  Handlers delegate to the read-only response
builders in :mod:`dashboard.workflow`, which perform query/parameter
validation, canonical snapshot reads, redaction and envelope/revision
construction.  The HTTP layer supplies security headers, ``no-store``,
ETag/304 and empty-body HEAD handling.

This module performs no file I/O and no state mutation; malformed/extra/
duplicate route registration fails visibly through :class:`RouteRegistryError`.
"""
from __future__ import annotations

from typing import Any

from . import workflow
from .config import (
    ALLOWED_HTTP_METHODS,
    PHASE3,
    PHASE3_ROUTE_PATTERNS,
    REVIEW_QUERY_PARAMS,
)
from .routes import RouteContext, RouteRegistry, RouteSpec, RouteRegistryError

WORKFLOW_PATTERN = "/api/projects/{projectId}/workflow"
TASK_DETAIL_PATTERN = "/api/projects/{projectId}/tasks/{taskId}"
REVIEWS_PATTERN = "/api/projects/{projectId}/reviews"

METHODS = tuple(ALLOWED_HTTP_METHODS)


def _project_param(ctx: RouteContext) -> str:
    value = ctx.params.get("projectId")
    return value if isinstance(value, str) else ""


def _task_param(ctx: RouteContext) -> str:
    value = ctx.params.get("taskId")
    return value if isinstance(value, str) else ""


def handle_workflow(ctx: RouteContext) -> dict[str, Any]:
    """``GET /api/projects/{projectId}/workflow`` response envelope."""
    return workflow.build_workflow_response(
        ctx.config,
        _project_param(ctx),
        query=ctx.query,
        clock=ctx.clock,
    )


def handle_task_detail(ctx: RouteContext) -> dict[str, Any]:
    """``GET /api/projects/{projectId}/tasks/{taskId}`` response envelope."""
    return workflow.build_task_detail_response(
        ctx.config,
        _project_param(ctx),
        _task_param(ctx),
        query=ctx.query,
        clock=ctx.clock,
    )


def handle_reviews(ctx: RouteContext) -> dict[str, Any]:
    """``GET /api/projects/{projectId}/reviews`` response envelope."""
    return workflow.build_reviews_response(
        ctx.config,
        _project_param(ctx),
        query=ctx.query,
        clock=ctx.clock,
    )


def _phase3_spec(
    pattern: str,
    handler: Any,
    *,
    query_params: tuple[str, ...],
) -> RouteSpec:
    return RouteSpec(
        phase=PHASE3,
        pattern=pattern,
        handler=handler,
        methods=METHODS,
        name=pattern,
        query_params=query_params,
        kind="json",
    )


PHASE3_ROUTE_SPECS: tuple[RouteSpec, ...] = (
    _phase3_spec(WORKFLOW_PATTERN, handle_workflow, query_params=()),
    _phase3_spec(TASK_DETAIL_PATTERN, handle_task_detail, query_params=()),
    _phase3_spec(
        REVIEWS_PATTERN,
        handle_reviews,
        query_params=tuple(REVIEW_QUERY_PARAMS),
    ),
)


def register_phase3_routes(registry: RouteRegistry) -> None:
    """Register the Phase 3 route specs on ``registry``.

    The configured Phase 3 allowlist must match this module's specs exactly in
    contents and order; any drift raises a structured
    :class:`RouteRegistryError` rather than exposing partial/extra routes.
    """
    patterns = tuple(spec.pattern for spec in PHASE3_ROUTE_SPECS)
    expected = tuple(PHASE3_ROUTE_PATTERNS)
    if patterns != expected:
        raise RouteRegistryError(
            "phase3 route specs do not match the configured Phase 3 allowlist"
        )
    if not isinstance(registry, RouteRegistry):
        raise RouteRegistryError("phase3 routes require a RouteRegistry")
    for spec in PHASE3_ROUTE_SPECS:
        if not isinstance(spec, RouteSpec) or spec.phase != PHASE3:
            raise RouteRegistryError("phase3 route spec is malformed")
        if spec.methods != METHODS or spec.kind != "json":
            raise RouteRegistryError("phase3 route spec has unsupported method/kind")
        registry.register(spec)


__all__ = [
    "METHODS",
    "PHASE3_ROUTE_SPECS",
    "REVIEWS_PATTERN",
    "TASK_DETAIL_PATTERN",
    "WORKFLOW_PATTERN",
    "handle_reviews",
    "handle_task_detail",
    "handle_workflow",
    "register_phase3_routes",
]
