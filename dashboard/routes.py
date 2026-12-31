"""Single phase-tagged read-only route registry and Phase 2 handlers.

Contract: ``docs/dashboard-api.md`` sections 4 and 5.

Design
------
* ``ROUTE_SPECS`` is the single canonical list of Phase 2 route specs; each
  spec carries a phase tag (``phase2``/``phase3``), a path pattern, allowed
  methods (``GET``/``HEAD``), a handler and its allowed query-parameter names.
* ``build_registry()`` seeds a fresh :class:`RouteRegistry` from
  ``ROUTE_SPECS`` and then conditionally imports ``dashboard.routes_phase3``.
  During Phase 2 the *only* condition under which Phase 3 routes are omitted
  is the genuine absence of that module (no ``sys.modules`` entry and
  ``importlib.util.find_spec`` returns ``None``).  If the module exists but is
  broken to import (including a ``ModuleNotFoundError`` for a missing submodule
  or a present module raising ``ModuleNotFoundError`` with the phase3 name),
  lacks ``register_phase3_routes(registry)``, raises during registration,
  registers malformed/duplicate/extra specs, or leaves the Phase 3 allowlist
  incomplete, a structured :class:`RouteRegistryError` is raised - failures are
  never silently swallowed.
* Phase 2 handlers delegate to the W2 read-model builders with the server's
  shared read-only adapter and injected clock.  They raise
  :class:`dashboard.errors.DashboardError` for structured failures; the HTTP
  layer converts those to the documented sanitized error envelope/status.
* ``/`` and ``/static/{assetPath}`` return a static-resource descriptor; the
  HTTP layer performs symlink-free containment/reading and MIME/cache headers.
* ``/events`` returns an SSE descriptor; the HTTP layer subscribes to the
  shared broker *before* writing stream headers (HEAD validates without
  subscribing).

No file I/O, subprocess call or state mutation occurs in this module.
"""
from __future__ import annotations

import functools
import importlib
import importlib.util
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any, Callable

from . import (
    activity,
    agents_api,
    delegations_api,
    documents,
    errors,
    health_api,
    model_lock_api,
    paths,
    projects_api,
    store,
)
from .config import (
    ACTIVITY_QUERY_PARAMS,
    ALLOWED_HTTP_METHODS,
    ALLOWED_QUERY_PARAMS,
    API_VERSION,
    DASHBOARD_VERSION,
    DOCUMENT_QUERY_PARAMS,
    LOOPBACK_ONLY,
    PHASE2,
    PHASE3,
    PHASE3_ROUTE_PATTERNS,
    PHASE2_ROUTE_PATTERNS,
    PHASE_TAGS,
    REVIEW_QUERY_PARAMS,
    ROUTE_ALLOWLISTS,
    DashboardConfig,
)
from .errors import DashboardError, status_for_error

# --------------------------------------------------------------------------- constants

PHASE3_MODULE = "dashboard.routes_phase3"
PHASE3_REGISTER_FUNCTION = "register_phase3_routes"
MULTI_SEGMENT_PARAMS = frozenset({"assetPath", "docId"})
ROUTE_KINDS = frozenset({"json", "static", "sse"})
_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


class RouteRegistryError(DashboardError):
    """Visible, structured failure while building/validating the route registry."""

    def __init__(self, message: str) -> None:
        super().__init__(
            "route_registry_error",
            message or "route registry error",
            status=500,
        )


# --------------------------------------------------------------------------- data types


@dataclass(frozen=True)
class RouteSpec:
    """One phase-tagged route allowlist entry."""

    phase: str
    pattern: str
    handler: Callable[["RouteContext"], Any]
    methods: tuple[str, ...] = tuple(ALLOWED_HTTP_METHODS)
    name: str | None = None
    query_params: tuple[str, ...] | None = None
    kind: str = "json"

    def match(self, path: str) -> dict[str, str] | None:
        return _match_route(self, path)

    @property
    def pattern_regex(self) -> re.Pattern[str]:
        return _compile_pattern(self.pattern)


@dataclass(frozen=True)
class RouteContext:
    """Read-only per-request context passed to route handlers."""

    registry: "RouteRegistry"
    config: DashboardConfig
    method: str
    path: str
    params: Mapping[str, str]
    query: str = ""
    query_pairs: tuple[tuple[str, str], ...] = ()
    headers: Mapping[str, str] = None  # type: ignore[assignment]
    adapter: Any = None
    broker: Any = None

    def __post_init__(self) -> None:
        if self.headers is None:
            object.__setattr__(self, "headers", {})

    @property
    def clock(self) -> Callable[[], Any]:
        return self.config.clock

    @property
    def data_root(self) -> Any:
        return self.config.data_root

    @property
    def static_root(self) -> Any:
        return self.config.static_root

    def param(self, name: str) -> str | None:
        return self.params.get(name)

    @property
    def project_id(self) -> str | None:
        return self.params.get("projectId")


@dataclass(frozen=True)
class RouteResult:
    """Handler dispatch result; plain dict returns are treated as JSON envelopes."""

    kind: str = "json"
    body: Any = None
    static_path: str | None = None
    project_id: str | None = None
    last_event_id: str | None = None

    @classmethod
    def json(cls, body: Any) -> "RouteResult":
        return cls(kind="json", body=body)

    @classmethod
    def static(cls, static_path: str) -> "RouteResult":
        return cls(kind="static", static_path=static_path)

    @classmethod
    def sse(cls, project_id: str, last_event_id: str | None = None) -> "RouteResult":
        return cls(kind="sse", project_id=project_id, last_event_id=last_event_id)


class _CallableTuple(tuple):  # type: ignore[type-arg]
    """Tuple that is also callable (supports both property and method use)."""

    def __call__(self) -> "_CallableTuple":
        return self


class _CallableAllowlists(dict):  # type: ignore[type-arg]
    """Mapping phase -> expected patterns, callable to filter by phase."""

    def __call__(self, phase: str | None = None) -> Any:
        if phase is None:
            return {key: tuple(value) for key, value in self.items()}
        if phase in self:
            return tuple(self[phase])
        return ()


# --------------------------------------------------------------------------- pattern matching


def _pattern_to_regex(pattern: str) -> re.Pattern[str]:
    if not isinstance(pattern, str) or not pattern.startswith("/"):
        raise ValueError("route pattern must start with '/'")
    pieces: list[str] = ["^"]
    cursor = 0
    for match in _PLACEHOLDER_RE.finditer(pattern):
        pieces.append(re.escape(pattern[cursor : match.start()]))
        name = match.group(1)
        if name in MULTI_SEGMENT_PARAMS:
            pieces.append(f"(?P<{name}>.+)")
        else:
            pieces.append(f"(?P<{name}>[^/]+)")
        cursor = match.end()
    pieces.append(re.escape(pattern[cursor:]))
    pieces.append("$")
    return re.compile("".join(pieces))


@functools.lru_cache(maxsize=128)
def _compile_pattern_cached(pattern: str) -> re.Pattern[str]:
    return _pattern_to_regex(pattern)


def _compile_pattern(pattern: str) -> re.Pattern[str]:
    return _compile_pattern_cached(pattern)


def _match_route(spec: RouteSpec, path: str) -> dict[str, str] | None:
    if not isinstance(path, str):
        return None
    match = _compile_pattern(spec.pattern).match(path)
    if match is None:
        return None
    groups = match.groupdict()
    return {key: value for key, value in groups.items() if value is not None}


def _default_query_params(pattern: str) -> tuple[str, ...]:
    tail = pattern.rstrip("/").rsplit("/", 1)[-1]
    if tail in ALLOWED_QUERY_PARAMS:
        return tuple(ALLOWED_QUERY_PARAMS[tail])
    if tail == "documents":
        return tuple(DOCUMENT_QUERY_PARAMS)
    return ()


# --------------------------------------------------------------------------- registry


class RouteRegistry:
    """Validated, immutable-pattern phase-tagged route registry."""

    def __init__(self, specs: Any = ()) -> None:
        self._specs: list[RouteSpec] = []
        self._patterns: dict[str, str] = {}
        if specs:
            for spec in specs:
                self.register(spec)

    # -- registration -----------------------------------------------------
    def register(
        self,
        spec: RouteSpec | Mapping[str, Any] | None = None,
        *,
        phase: str | None = None,
        pattern: str | None = None,
        handler: Callable[["RouteContext"], Any] | None = None,
        methods: Any = None,
        name: str | None = None,
        query_params: Any = None,
        kind: str | None = None,
    ) -> RouteSpec:
        """Register and validate one route spec.

        Accepts either a :class:`RouteSpec` / mapping positional argument or
        keyword fields (``phase``, ``pattern``, ``handler``, ...).  Raises
        :class:`RouteRegistryError` for malformed, duplicate or extra routes.
        """
        if spec is None:
            if phase is None or pattern is None or handler is None:
                raise RouteRegistryError("route spec requires phase, pattern and handler")
            raw = {
                "phase": phase,
                "pattern": pattern,
                "handler": handler,
                "methods": tuple(ALLOWED_HTTP_METHODS) if methods is None else methods,
                "name": name,
                "query_params": query_params,
                "kind": "json" if kind is None else kind,
            }
            candidate = RouteSpec(**raw)
        elif isinstance(spec, RouteSpec):
            if any(value is not None for value in (phase, pattern, handler, methods, name, query_params, kind)):
                raise RouteRegistryError("pass either a RouteSpec or keyword fields, not both")
            candidate = spec
        elif isinstance(spec, Mapping):
            try:
                data = dict(spec)
                allowed_keys = {
                    "phase",
                    "pattern",
                    "handler",
                    "methods",
                    "name",
                    "query_params",
                    "kind",
                }
                if set(data) - allowed_keys:
                    raise RouteRegistryError("route spec contains unknown fields")
                if methods is None:
                    methods = data.pop("methods", tuple(ALLOWED_HTTP_METHODS))
                if query_params is None:
                    query_params = data.pop("query_params", None)
                if kind is None:
                    kind = data.pop("kind", "json")
                if name is None:
                    name = data.pop("name", None)
                candidate = RouteSpec(
                    phase=data.get("phase"),
                    pattern=data.get("pattern"),
                    handler=data.get("handler"),
                    methods=tuple(methods) if not isinstance(methods, str) else (methods,),
                    name=name,
                    query_params=query_params,
                    kind=kind or "json",
                )
            except TypeError:
                raise RouteRegistryError("route spec mapping is malformed") from None
        else:
            raise RouteRegistryError("route spec must be a RouteSpec or mapping")

        return self._validate_and_add(candidate)

    add = register
    add_route = register

    def _validate_and_add(self, spec: RouteSpec) -> RouteSpec:
        if spec.phase not in PHASE_TAGS:
            raise RouteRegistryError("route phase must be a known phase tag")
        allowed_patterns = ROUTE_ALLOWLISTS.get(spec.phase, ())
        if spec.pattern not in allowed_patterns:
            raise RouteRegistryError(
                f"route pattern is not in the {spec.phase} allowlist: {spec.pattern}"
            )
        if spec.pattern in self._patterns:
            raise RouteRegistryError(f"duplicate route pattern: {spec.pattern}")
        methods = spec.methods
        if isinstance(methods, str):
            methods = (methods,)
        try:
            methods_tuple = tuple(methods)
        except TypeError:
            raise RouteRegistryError("route methods must be a sequence") from None
        if not methods_tuple or any(method not in ALLOWED_HTTP_METHODS for method in methods_tuple):
            raise RouteRegistryError("route methods must be GET and/or HEAD only")
        normalized_methods = tuple(method for method in ALLOWED_HTTP_METHODS if method in methods_tuple)
        if spec.kind not in ROUTE_KINDS:
            raise RouteRegistryError("route kind must be json, static or sse")
        if not callable(spec.handler):
            raise RouteRegistryError("route handler must be callable")
        try:
            _compile_pattern(spec.pattern)
        except (re.error, ValueError):
            raise RouteRegistryError("route pattern is malformed") from None
        if spec.query_params is None:
            resolved_query_params: tuple[str, ...] = _default_query_params(spec.pattern)
        else:
            if isinstance(spec.query_params, str):
                raise RouteRegistryError("route query_params must be a sequence of names")
            try:
                resolved_query_params = tuple(str(item) for item in spec.query_params)
            except TypeError:
                raise RouteRegistryError("route query_params must be a sequence of names") from None
        resolved = replace(
            spec,
            methods=normalized_methods,
            query_params=resolved_query_params,
            name=spec.name or spec.pattern,
        )
        self._specs.append(resolved)
        self._patterns[resolved.pattern] = resolved.phase
        return resolved

    # -- inspection -------------------------------------------------------
    @property
    def specs(self) -> tuple[RouteSpec, ...]:
        return tuple(self._specs)

    @property
    def routes(self) -> tuple[RouteSpec, ...]:
        return tuple(self._specs)

    @property
    def patterns(self) -> tuple[str, ...]:
        return tuple(spec.pattern for spec in self._specs)

    @property
    def loaded_phases(self) -> _CallableTuple:
        present = {spec.phase for spec in self._specs}
        return _CallableTuple(tag for tag in PHASE_TAGS if tag in present)

    @property
    def phases(self) -> _CallableTuple:
        return self.loaded_phases

    @property
    def expected_allowlists(self) -> _CallableAllowlists:
        result = _CallableAllowlists()
        for tag in self.loaded_phases:
            result[tag] = tuple(ROUTE_ALLOWLISTS.get(tag, ()))
        return result

    @property
    def allowlists(self) -> _CallableAllowlists:
        return self.expected_allowlists

    def __getitem__(self, key: str) -> Any:
        views = {
            "specs": self.specs,
            "routes": self.routes,
            "patterns": self.patterns,
            "phases": self.phases,
            "loaded_phases": self.loaded_phases,
            "expected_allowlists": self.expected_allowlists,
            "allowlists": self.allowlists,
        }
        if key not in views:
            raise KeyError(key)
        return views[key]

    def loaded_phase_list(self) -> list[str]:
        return list(self.loaded_phases)

    def expected_patterns(self, phase: str | None = None) -> tuple[str, ...] | dict[str, tuple[str, ...]]:
        if phase is None:
            return dict(self.expected_allowlists)
        if phase not in self.loaded_phases:
            return ()
        return tuple(ROUTE_ALLOWLISTS.get(phase, ()))

    def phase_specs(self, phase: str) -> tuple[RouteSpec, ...]:
        return tuple(spec for spec in self._specs if spec.phase == phase)

    def match(self, path: str) -> tuple[RouteSpec | None, dict[str, str]]:
        for spec in self._specs:
            params = _match_route(spec, path)
            if params is not None:
                return spec, params
        return None, {}


def expected_allowlists(
    registry: RouteRegistry | None = None,
    phase: str | None = None,
) -> Any:
    """Return expected allowlists filtered by loaded phases (or one phase)."""
    target = registry if registry is not None else build_registry()
    if phase is not None:
        return target.expected_patterns(phase)
    return target.expected_allowlists()


# --------------------------------------------------------------------------- Phase 3 hook


def _safe_exception_summary(exc: BaseException, *, data_root: Any = None) -> str:
    return errors.sanitize_error_text(
        f"{type(exc).__name__}: {exc}",
        data_root=data_root,
        max_length=300,
    )


def _validate_phase3_completion(registry: RouteRegistry) -> None:
    expected = tuple(PHASE3_ROUTE_PATTERNS)
    actual = tuple(spec.pattern for spec in registry.phase_specs(PHASE3))
    missing = [pattern for pattern in expected if pattern not in actual]
    extra = [pattern for pattern in actual if pattern not in expected]
    if missing:
        raise RouteRegistryError(
            "phase3 route registration incomplete: missing " + ", ".join(missing)
        )
    if extra:
        raise RouteRegistryError(
            "phase3 route registration included extra routes: " + ", ".join(extra)
        )


def _phase3_module_truly_absent() -> bool:
    """True only when ``dashboard.routes_phase3`` is genuinely not present.

    A module already present in ``sys.modules`` (including test/synthetic
    modules) or a discoverable module spec/file makes the module present, so a
    ``ModuleNotFoundError`` raised by that module is a visible failure rather
    than an optional-route skip.  ``find_spec`` may raise ``ValueError`` when a
    synthetic in-memory module has ``__spec__ = None``; that is treated as
    present/fail-visible.
    """
    if PHASE3_MODULE in sys.modules:
        return False
    try:
        spec = importlib.util.find_spec(PHASE3_MODULE)
    except (ImportError, ValueError, AttributeError):
        return False
    return spec is None


def _load_phase3(registry: RouteRegistry) -> None:
    try:
        module = importlib.import_module(PHASE3_MODULE)
    except ModuleNotFoundError as exc:
        # Skip ONLY genuine absence of the phase3 module itself.  A missing
        # submodule/dependency inside a present phase3 module, or a present
        # module raising ModuleNotFoundError with the phase3 name, is visible.
        if (
            getattr(exc, "name", None) == PHASE3_MODULE
            and _phase3_module_truly_absent()
        ):
            return
        raise RouteRegistryError(
            "phase3 route module failed to import: " + _safe_exception_summary(exc)
        ) from None
    except Exception as exc:
        raise RouteRegistryError(
            "phase3 route module failed to import: " + _safe_exception_summary(exc)
        ) from None

    register_fn = getattr(module, PHASE3_REGISTER_FUNCTION, None)
    if not callable(register_fn):
        raise RouteRegistryError(
            "phase3 route module is missing callable register_phase3_routes"
        )
    try:
        register_fn(registry)
    except RouteRegistryError:
        raise
    except Exception as exc:
        raise RouteRegistryError(
            "phase3 route registration failed: " + _safe_exception_summary(exc)
        ) from None
    _validate_phase3_completion(registry)


def build_registry() -> RouteRegistry:
    """Build the phase-tagged route registry, failing visibly on broken phase3."""
    registry = RouteRegistry()
    for spec in ROUTE_SPECS:
        registry.register(spec)
    _load_phase3(registry)
    return registry


# --------------------------------------------------------------------------- Phase 2 handlers


def _project_param(ctx: RouteContext) -> str:
    value = ctx.params.get("projectId")
    return value if isinstance(value, str) else ""


def handle_static_index(ctx: RouteContext) -> RouteResult:
    del ctx
    return RouteResult.static("index.html")


def handle_static_asset(ctx: RouteContext) -> RouteResult:
    asset_path = ctx.params.get("assetPath")
    return RouteResult.static(asset_path if isinstance(asset_path, str) else "")


def handle_health(ctx: RouteContext) -> dict[str, Any]:
    """Server liveness/readiness summary (no engine spawn, no paths/secrets)."""
    data = {
        "service": "dashboard",
        "read_only": True,
        "version": DASHBOARD_VERSION,
        "api_version": API_VERSION,
        "loopback_only": bool(LOOPBACK_ONLY),
        "project_count": store.count_projects(ctx.config),
        "route_phases": list(ctx.registry.loaded_phases),
    }
    return errors.success_envelope(data, revision=None, clock=ctx.clock)


def handle_projects_list(ctx: RouteContext) -> dict[str, Any]:
    return projects_api.build_projects_response(ctx.config)


def handle_project_detail(ctx: RouteContext) -> dict[str, Any]:
    return projects_api.build_project_detail_response(
        ctx.config,
        _project_param(ctx),
        adapter=ctx.adapter,
        clock=ctx.clock,
    )


def handle_project_health(ctx: RouteContext) -> dict[str, Any]:
    return health_api.build_project_health_response(
        ctx.config,
        _project_param(ctx),
        adapter=ctx.adapter,
        clock=ctx.clock,
    )


def handle_project_model_lock(ctx: RouteContext) -> dict[str, Any]:
    return model_lock_api.build_project_model_lock_response(
        ctx.config,
        _project_param(ctx),
        adapter=ctx.adapter,
        clock=ctx.clock,
    )


def handle_project_agents(ctx: RouteContext) -> dict[str, Any]:
    return agents_api.build_project_agents_response(
        ctx.config,
        _project_param(ctx),
        clock=ctx.clock,
    )


def handle_project_delegations(ctx: RouteContext) -> dict[str, Any]:
    return delegations_api.build_project_delegations_response(
        ctx.config,
        _project_param(ctx),
        clock=ctx.clock,
    )


def handle_project_activity(ctx: RouteContext) -> dict[str, Any]:
    return activity.build_activity_response(
        ctx.config,
        _project_param(ctx),
        query=ctx.query,
        clock=ctx.clock,
    )


def handle_project_documents(ctx: RouteContext) -> dict[str, Any]:
    return documents.build_documents_response(
        ctx.config,
        _project_param(ctx),
        clock=ctx.clock,
    )


def handle_project_document(ctx: RouteContext) -> dict[str, Any]:
    doc_id = ctx.params.get("docId", "")
    return documents.build_document_response(
        ctx.config,
        _project_param(ctx),
        doc_id,
        clock=ctx.clock,
    )


def handle_project_events(ctx: RouteContext) -> RouteResult:
    return RouteResult.sse(
        _project_param(ctx),
        ctx.headers.get("last-event-id"),
    )


# --------------------------------------------------------------------------- canonical Phase 2 list


def _phase2_spec(
    pattern: str,
    handler: Callable[[RouteContext], Any],
    *,
    kind: str = "json",
    query_params: tuple[str, ...] | None = None,
    name: str | None = None,
) -> RouteSpec:
    return RouteSpec(
        phase=PHASE2,
        pattern=pattern,
        handler=handler,
        methods=tuple(ALLOWED_HTTP_METHODS),
        name=name or pattern,
        query_params=query_params,
        kind=kind,
    )


# Single phase-tagged route list mirroring the Phase 2 contract table (§4.2).
ROUTE_SPECS: tuple[RouteSpec, ...] = (
    _phase2_spec("/", handle_static_index, kind="static", query_params=()),
    _phase2_spec("/static/{assetPath}", handle_static_asset, kind="static", query_params=()),
    _phase2_spec("/api/health", handle_health, query_params=()),
    _phase2_spec("/api/projects", handle_projects_list, query_params=()),
    _phase2_spec("/api/projects/{projectId}", handle_project_detail, query_params=()),
    _phase2_spec("/api/projects/{projectId}/health", handle_project_health, query_params=()),
    _phase2_spec("/api/projects/{projectId}/model-lock", handle_project_model_lock, query_params=()),
    _phase2_spec("/api/projects/{projectId}/agents", handle_project_agents, query_params=()),
    _phase2_spec("/api/projects/{projectId}/delegations", handle_project_delegations, query_params=()),
    _phase2_spec(
        "/api/projects/{projectId}/activity",
        handle_project_activity,
        query_params=tuple(ACTIVITY_QUERY_PARAMS),
    ),
    _phase2_spec(
        "/api/projects/{projectId}/documents",
        handle_project_documents,
        query_params=tuple(DOCUMENT_QUERY_PARAMS),
    ),
    _phase2_spec(
        "/api/projects/{projectId}/documents/{docId}",
        handle_project_document,
        query_params=tuple(DOCUMENT_QUERY_PARAMS),
    ),
    _phase2_spec(
        "/api/projects/{projectId}/events",
        handle_project_events,
        kind="sse",
        query_params=(),
    ),
)

# Verify at import time that the canonical Phase 2 list exactly matches config.
if tuple(spec.pattern for spec in ROUTE_SPECS) != tuple(PHASE2_ROUTE_PATTERNS):
    raise RouteRegistryError("ROUTE_SPECS does not match configured Phase 2 allowlist")

# Friendly aliases for later route/integration tasks.
PHASE2_ROUTE_SPECS = ROUTE_SPECS
create_registry = build_registry

__all__ = [
    "MULTI_SEGMENT_PARAMS",
    "PHASE2_ROUTE_SPECS",
    "PHASE3_MODULE",
    "PHASE3_REGISTER_FUNCTION",
    "ROUTE_SPECS",
    "RouteContext",
    "RouteRegistry",
    "RouteRegistryError",
    "RouteResult",
    "RouteSpec",
    "build_registry",
    "create_registry",
    "expected_allowlists",
    "handle_health",
    "handle_project_activity",
    "handle_project_agents",
    "handle_project_delegations",
    "handle_project_detail",
    "handle_project_document",
    "handle_project_documents",
    "handle_project_events",
    "handle_project_health",
    "handle_project_model_lock",
    "handle_projects_list",
    "handle_static_asset",
    "handle_static_index",
]
