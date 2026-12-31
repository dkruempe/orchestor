"""Tests for Phase 3 route registration and final HTTP route contract (T-024).

Coverage:
* Complete final route registry equals the documented Phase 2 + Phase 3
  allowlists in ``docs/dashboard-api.md`` (phase-tagged specs exactly, no extra
  routes), plus phase-filtered subset views.
* Real loopback-server GET/HEAD coverage for workflow, task detail and reviews
  in temporary data/static roots: envelopes, revision/generated_at, ETag/304,
  empty-body HEAD, no-store, security headers, no cookies/CORS, parity with
  ``dashboard.workflow`` builders and read-only temp-root stability.
* Parameter/path validation: malformed and traversal project/task ids,
  unknown/not-found project/task ids, query-parameter rejection for workflow
  and task detail, reviews filter validation (400 invalid_filter/invalid_request
  with project revision), cross-project isolation and no mutation controls.
* Present-but-broken ``dashboard.routes_phase3`` modules fail visibly with a
  structured ``RouteRegistryError`` through import/registration injection
  (never silently omitted) across registry build, server start and CLI main.
* Phase 2 route subset remains unchanged/green after real Phase 3 registration.
"""
from __future__ import annotations

import atexit
import hashlib
import http.client
import importlib.util
import io
import json
import os
import re
import socket
import sys
import tempfile
import threading
import types
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest import mock

# Restricted test shells may reject `PYTHONDONTWRITEBYTECODE=1 python3 -B`;
# stop this process from writing bytecode for remaining dashboard imports and
# remove only dashboard bytecode caches created during this process.
sys.dont_write_bytecode = True


def _process_start_ns() -> int:
    try:
        proc_stat = Path("/proc/self/stat").read_text(encoding="ascii")
        fields_after_comm = proc_stat.rsplit(")", 1)[1].split()
        start_ticks = int(fields_after_comm[19])
        clk_tck = os.sysconf("SC_CLK_TCK")
        btime = None
        for line in Path("/proc/stat").read_text(encoding="ascii").splitlines():
            if line.startswith("btime "):
                btime = int(line.split()[1])
                break
        if btime is not None and clk_tck > 0:
            return int((btime + start_ticks / clk_tck) * 1_000_000_000)
    except (OSError, ValueError, IndexError):
        pass
    try:
        return os.stat("/proc/self").st_ctime_ns
    except OSError:
        return 0


_PROCESS_START_NS = _process_start_ns()
_DASHBOARD_PACKAGE_DIR = Path(__file__).resolve().parents[1]


def _remove_generated_bytecode() -> None:
    cache_dirs: set[Path] = set()
    for module in list(sys.modules.values()):
        module_file = getattr(module, "__file__", None)
        if not isinstance(module_file, str) or not module_file:
            continue
        source = Path(module_file)
        try:
            resolved = source.resolve()
        except OSError:
            continue
        if not resolved.is_relative_to(_DASHBOARD_PACKAGE_DIR):
            continue
        if resolved.suffix == ".pyc":
            candidates = [resolved]
        elif resolved.suffix == ".py":
            try:
                candidates = [Path(importlib.util.cache_from_source(str(resolved)))]
            except (NotImplementedError, ValueError):
                continue
        else:
            continue
        for candidate in candidates:
            try:
                if candidate.is_symlink() or not candidate.is_file():
                    continue
                if candidate.stat().st_mtime_ns < _PROCESS_START_NS:
                    continue
                candidate.unlink()
            except OSError:
                continue
            cache_dirs.add(candidate.parent)
    for cache_dir in sorted(cache_dirs, key=lambda path: len(path.parts), reverse=True):
        try:
            if (
                cache_dir.name != "__pycache__"
                or cache_dir.is_symlink()
                or not cache_dir.is_dir()
            ):
                continue
            os.rmdir(cache_dir)
        except OSError:
            pass


atexit.register(_remove_generated_bytecode)

from dashboard import (  # noqa: E402
    config as config_module,
    http as http_module,
    projects_api,
    routes,
    routes_phase3,
    server as server_module,
    store,
    workflow,
)
from dashboard.config import (  # noqa: E402
    FINDING_FIELDS,
    REVIEW_FIELDS,
    REVIEW_QUERY_PARAMS,
    TASK_DETAIL_FIELDS,
    DashboardConfig,
)
from dashboard.errors import DashboardError  # noqa: E402
from dashboard.tests import fixtures  # noqa: E402

FIXED_NOW = datetime(2026, 12, 30, 12, 5, 0, tzinfo=timezone.utc)
FIXED_NOW_ISO = "2026-12-30T12:05:00+00:00"
REPO_ROOT = Path(__file__).resolve().parents[2]
CONTRACT_DOC_PATH = REPO_ROOT / "docs" / "dashboard-api.md"
ETAG_RE = re.compile(r'^"sha256:[0-9a-f]{64}"$')
SHA_REV_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
SHA_REV = object()


# --------------------------------------------------------------------------- contract doc parsing


def _section_bounds(doc_text: str, heading: str) -> tuple[int, int]:
    start = doc_text.index(heading)
    rest = doc_text[start + len(heading) :]
    candidates = []
    for marker in ("\n### ", "\n---"):
        index = rest.find(marker)
        if index != -1:
            candidates.append(index)
    end = min(candidates) if candidates else len(rest)
    return start, start + len(heading) + end


def parse_route_table(doc_text: str, phase: str) -> list[tuple[str, tuple[str, ...], tuple[str, ...], str]]:
    heading = (
        "### 4.2 Phase 2 route table"
        if phase == config_module.PHASE2
        else "### 4.3 Phase 3 route table"
    )
    start = doc_text.index(heading)
    section = doc_text[start:]
    for marker in ("\n### ", "\n---"):
        index = section.find(marker, len(heading))
        if index != -1:
            section = section[:index]
    rows: list[tuple[str, tuple[str, ...], tuple[str, ...], str]] = []
    for line in section.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) < 5 or cells[0] != f"`{phase}`":
            continue
        path = cells[1].strip("`")
        methods = tuple(part.strip() for part in cells[2].split(","))
        query_params = tuple(
            token
            for token in re.findall(r"`([A-Za-z_][A-Za-z0-9_-]*)`", cells[3])
            if token not in re.findall(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", path)
            and token[0].islower()
        )
        handler_cell = cells[4]
        if handler_cell.startswith("Static"):
            kind = "static"
        elif "SSE stream" in handler_cell:
            kind = "sse"
        else:
            kind = "json"
        rows.append((path, methods, query_params, kind))
    return rows


def parse_doc_pattern_bullet(doc_text: str, name: str) -> tuple[str, ...]:
    start = doc_text.index(f"- `{name}`:")
    end = doc_text.find("\n- `", start + 1)
    if end == -1:
        end = len(doc_text)
    return tuple(re.findall(r"`(/[^`]*)`", doc_text[start:end]))


def concrete_path(pattern: str, *, project_id: str = "demo", task_id: str = "T-001") -> str:
    return pattern.replace("{projectId}", project_id).replace("{taskId}", task_id)


# --------------------------------------------------------------------------- HTTP helpers


class Response:
    def __init__(self, status: int, headers: dict[str, str], body: bytes) -> None:
        self.status = status
        self.headers = headers
        self.body = body

    def header(self, name: str) -> str | None:
        return self.headers.get(name.lower())

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))


def parse_head_bytes(head: bytes) -> tuple[int, dict[str, str]]:
    lines = head.decode("latin-1").split("\r\n")
    status = int(lines[0].split(" ")[1])
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if not line:
            continue
        name, _sep, value = line.partition(":")
        key = name.lower().strip()
        val = value.strip()
        headers[key] = headers[key] + ", " + val if key in headers else val
    return status, headers


def parse_raw_response(raw: bytes) -> Response:
    head, sep, body = raw.partition(b"\r\n\r\n")
    if not sep:
        raise AssertionError(f"incomplete HTTP response: {raw[:200]!r}")
    status, headers = parse_head_bytes(head)
    return Response(status, headers, body)


def raw_exchange(port: int, payload: bytes, *, timeout: float = 4.0) -> bytes:
    sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    try:
        sock.sendall(payload)
        sock.settimeout(timeout)
        chunks: list[bytes] = []
        while True:
            try:
                chunk = sock.recv(65536)
            except socket.timeout:
                break
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        sock.close()


def raw_get(port: int, target: str) -> Response:
    payload = (
        f"GET {target} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n"
    ).encode("latin-1")
    return parse_raw_response(raw_exchange(port, payload))


def make_static_root(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "index.html").write_text(
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<title>Dashboard</title></head><body><main><h1>Dashboard</h1></main>"
        "</body></html>\n",
        encoding="utf-8",
    )
    assets = root / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    (assets / "app.css").write_text("body{margin:0}\n", encoding="utf-8")
    return root


def start_test_server(
    config: DashboardConfig,
) -> tuple[http_module.DashboardHTTPServer, threading.Thread, io.StringIO]:
    log_stream = io.StringIO()
    server = http_module.create_server(
        config,
        log_stream=log_stream,
        read_timeout=2.0,
        write_timeout=2.0,
    )
    thread = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.02},
        name=f"phase3-routes-serve-{id(server)}",
        daemon=True,
    )
    thread.start()
    return server, thread, log_stream


def stop_test_server(
    server: http_module.DashboardHTTPServer, thread: threading.Thread
) -> None:
    try:
        server.shutdown()
    except Exception:
        pass
    try:
        thread.join(timeout=4.0)
    except Exception:
        pass
    try:
        server.server_close()
    except Exception:
        pass


def fingerprint_temp_tree(root: Path) -> dict[str, tuple[Any, ...]]:
    """Content/metadata snapshot strictly for a temporary fixture root."""
    root = Path(root)
    resolved = root.resolve()
    repo_root = REPO_ROOT.resolve()
    if resolved == repo_root or resolved.is_relative_to(repo_root):
        raise AssertionError("refusing to fingerprint the repository root")
    result: dict[str, tuple[Any, ...]] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        for name in sorted(dirnames):
            path = current / name
            rel = path.relative_to(root).as_posix()
            st = os.lstat(path)
            if os.path.islink(path):
                result[rel] = ("symlink", os.readlink(path))
            elif os.path.isdir(path):
                result[rel] = ("dir", st.st_mode & 0o777)
        for name in sorted(filenames):
            path = current / name
            rel = path.relative_to(root).as_posix()
            st = os.lstat(path)
            if os.path.islink(path):
                result[rel] = ("symlink", os.readlink(path))
            elif os.path.isfile(path):
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                result[rel] = (
                    "file",
                    digest,
                    st.st_mode & 0o777,
                    st.st_mtime_ns,
                    st.st_size,
                )
    return result


# --------------------------------------------------------------------------- shared assertions


class Phase3TestMixin:
    maxDiff = None

    def make_temp_dir(self, prefix: str = "phase3-routes-") -> Path:
        td = tempfile.TemporaryDirectory(prefix=prefix)
        self.addCleanup(td.cleanup)
        return Path(td.name)

    def request(
        self,
        server: http_module.DashboardHTTPServer,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> Response:
        conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10.0)
        try:
            conn.request(method, path, headers=dict(headers or {}))
            resp = conn.getresponse()
            body = resp.read()
            header_map: dict[str, str] = {}
            for name, value in resp.getheaders():
                key = name.lower()
                header_map[key] = (
                    header_map[key] + ", " + value if key in header_map else value
                )
            return Response(resp.status, header_map, body)
        finally:
            conn.close()

    def assert_security_headers(self, response: Response) -> None:
        for name, value in config_module.SECURITY_HEADERS.items():
            self.assertEqual(
                response.header(name),
                value,
                msg=f"missing/wrong security header {name} for status {response.status}",
            )
        for forbidden in (
            "set-cookie",
            "authorization",
            "www-authenticate",
            "location",
            "vary",
        ):
            self.assertIsNone(
                response.header(forbidden), msg=f"forbidden header {forbidden}"
            )
        cors = [
            name for name in response.headers if name.startswith("access-control-")
        ]
        self.assertEqual(cors, [], msg="CORS headers must never be emitted")

    def assert_etag_format(self, etag: Any) -> str:
        self.assertIsInstance(etag, str)
        self.assertIsNotNone(ETAG_RE.fullmatch(etag), msg=f"bad ETag: {etag!r}")
        return etag  # type: ignore[return-value]

    def assert_no_forbidden_text(self, response: Response, root: Path | None = None) -> None:
        text = response.body.decode("utf-8", "replace")
        forbidden = [
            "Traceback",
            'File "',
            ".runtime-token",
            "plugin_token_sha256",
            "ses_fixture",
        ]
        if root is not None:
            forbidden.append(str(root))
        for value in forbidden:
            self.assertNotIn(value, text)

    def assert_envelope(
        self,
        response: Response,
        *,
        ok: bool,
        revision: Any = ...,
    ) -> dict[str, Any]:
        self.assertEqual(
            response.header("content-type"), http_module.HTTP_JSON_CONTENT_TYPE
        )
        envelope = response.json()
        self.assertEqual(
            set(envelope), {"ok", "data", "error", "generated_at", "revision"}
        )
        self.assertIs(envelope["ok"], ok)
        self.assertEqual(envelope["generated_at"], FIXED_NOW_ISO)
        if ok:
            self.assertIsNone(envelope["error"])
            self.assertIsInstance(envelope["data"], dict)
        else:
            self.assertIsNone(envelope["data"])
            self.assertIsInstance(envelope["error"], dict)
            self.assertTrue(envelope["error"].get("code"))
            message = envelope["error"].get("message")
            self.assertIsInstance(message, str)
            self.assertTrue(message)
            self.assertLessEqual(len(message), 500)
            self.assertNotIn("\n", message)
            self.assertNotIn("\r", message)
        if revision is SHA_REV:
            self.assertIsInstance(envelope["revision"], str)
            self.assertIsNotNone(SHA_REV_RE.fullmatch(envelope["revision"]))
        elif revision is not ...:
            self.assertEqual(envelope["revision"], revision)
        return envelope

    def assert_json_error(
        self,
        response: Response,
        status: int,
        code: str,
        *,
        revision: Any = ...,
        root: Path | None = None,
    ) -> dict[str, Any]:
        self.assertEqual(response.status, status)
        self.assert_security_headers(response)
        self.assertEqual(response.header("cache-control"), "no-store")
        self.assertIsNone(response.header("etag"))
        envelope = self.assert_envelope(response, ok=False, revision=revision)
        self.assertEqual(envelope["error"]["code"], code)
        self.assert_no_forbidden_text(response, root)
        return envelope


# --------------------------------------------------------------------------- registry tests


class Phase3RegistryTests(Phase3TestMixin, unittest.TestCase):
    def test_final_registry_matches_complete_documented_allowlist(self) -> None:
        doc_text = CONTRACT_DOC_PATH.read_text(encoding="utf-8")
        phase2_rows = parse_route_table(doc_text, config_module.PHASE2)
        phase3_rows = parse_route_table(doc_text, config_module.PHASE3)
        self.assertEqual(len(phase2_rows), 13)
        self.assertEqual(len(phase3_rows), 3)
        self.assertEqual(
            tuple(row[0] for row in phase2_rows),
            tuple(config_module.PHASE2_ROUTE_PATTERNS),
        )
        self.assertEqual(
            tuple(row[0] for row in phase3_rows),
            tuple(config_module.PHASE3_ROUTE_PATTERNS),
        )
        self.assertEqual(
            parse_doc_pattern_bullet(doc_text, "PHASE2_ROUTE_PATTERNS"),
            tuple(config_module.PHASE2_ROUTE_PATTERNS),
        )
        self.assertEqual(
            parse_doc_pattern_bullet(doc_text, "PHASE3_ROUTE_PATTERNS"),
            tuple(config_module.PHASE3_ROUTE_PATTERNS),
        )
        all_rows = phase2_rows + phase3_rows
        all_patterns = tuple(row[0] for row in all_rows)
        self.assertEqual(
            all_patterns,
            tuple(config_module.PHASE2_ROUTE_PATTERNS)
            + tuple(config_module.PHASE3_ROUTE_PATTERNS),
        )

        registry = routes.build_registry()
        self.assertEqual(tuple(registry.loaded_phases), ("phase2", "phase3"))
        self.assertEqual(
            tuple(spec.pattern for spec in registry.specs), all_patterns
        )
        self.assertEqual(len(registry.specs), 16)
        self.assertEqual(
            len({spec.pattern for spec in registry.specs}), len(registry.specs)
        )
        self.assertEqual(
            registry.expected_allowlists["phase2"],
            tuple(config_module.PHASE2_ROUTE_PATTERNS),
        )
        self.assertEqual(
            registry.expected_allowlists["phase3"],
            tuple(config_module.PHASE3_ROUTE_PATTERNS),
        )
        self.assertEqual(
            set(registry.expected_allowlists), {"phase2", "phase3"}
        )
        self.assertEqual(
            tuple(registry.expected_patterns("phase2")),
            tuple(config_module.PHASE2_ROUTE_PATTERNS),
        )
        self.assertEqual(
            tuple(registry.expected_patterns("phase3")),
            tuple(config_module.PHASE3_ROUTE_PATTERNS),
        )

        phase2_patterns = set(config_module.PHASE2_ROUTE_PATTERNS)
        for row, spec in zip(all_rows, registry.specs):
            path, methods, query_params, kind = row
            expected_phase = (
                config_module.PHASE2 if path in phase2_patterns else config_module.PHASE3
            )
            with self.subTest(path=path):
                self.assertEqual(spec.phase, expected_phase)
                self.assertEqual(spec.pattern, path)
                self.assertEqual(spec.methods, methods)
                self.assertEqual(spec.methods, ("GET", "HEAD"))
                self.assertEqual(spec.query_params, query_params)
                self.assertEqual(spec.kind, kind)
                self.assertTrue(callable(spec.handler))
                self.assertTrue(spec.name)
                for method in config_module.MUTATING_HTTP_METHODS:
                    self.assertNotIn(method, spec.methods)

        # Phase 3 query parameters exactly match config (all others empty).
        for pattern, query_params, kind in (
            (routes_phase3.WORKFLOW_PATTERN, (), "json"),
            (routes_phase3.TASK_DETAIL_PATTERN, (), "json"),
            (
                routes_phase3.REVIEWS_PATTERN,
                tuple(REVIEW_QUERY_PARAMS),
                "json",
            ),
        ):
            with self.subTest(phase3_pattern=pattern):
                spec, _params = registry.match(
                    concrete_path(pattern, project_id="demo", task_id="T-001")
                )
                self.assertIsNotNone(spec)
                assert spec is not None
                self.assertEqual(spec.phase, config_module.PHASE3)
                self.assertEqual(spec.pattern, pattern)
                self.assertEqual(spec.query_params, query_params)
                self.assertEqual(spec.kind, kind)
                self.assertEqual(spec.methods, ("GET", "HEAD"))
        for pattern, handler in (
            (routes_phase3.WORKFLOW_PATTERN, routes_phase3.handle_workflow),
            (routes_phase3.TASK_DETAIL_PATTERN, routes_phase3.handle_task_detail),
            (routes_phase3.REVIEWS_PATTERN, routes_phase3.handle_reviews),
        ):
            spec, _ = registry.match(concrete_path(pattern))
            assert spec is not None
            self.assertIs(spec.handler, handler)

        # No extra routes: unmatched paths never resolve, including near-miss
        # action/control paths.
        for unexpected in (
            "/api/projects/demo/workflow/action",
            "/api/projects/demo/tasks/T-001/status",
            "/api/projects/demo/reviews/approve",
            "/api/projects/demo/mutate",
        ):
            with self.subTest(unexpected=unexpected):
                self.assertEqual(registry.match(unexpected), (None, {}))

        self.assertEqual(
            tuple(spec.pattern for spec in routes_phase3.PHASE3_ROUTE_SPECS),
            tuple(config_module.PHASE3_ROUTE_PATTERNS),
        )

    def test_phase_filtered_subsets_and_registration_guards(self) -> None:
        registry = routes.build_registry()
        phase2_specs = registry.phase_specs(config_module.PHASE2)
        phase3_specs = registry.phase_specs(config_module.PHASE3)
        self.assertEqual(
            tuple(spec.pattern for spec in phase2_specs),
            tuple(config_module.PHASE2_ROUTE_PATTERNS),
        )
        self.assertEqual(
            tuple(spec.pattern for spec in phase3_specs),
            tuple(config_module.PHASE3_ROUTE_PATTERNS),
        )
        self.assertTrue(all(spec.phase == config_module.PHASE2 for spec in phase2_specs))
        self.assertTrue(all(spec.phase == config_module.PHASE3 for spec in phase3_specs))
        self.assertEqual(
            routes.expected_allowlists(registry, config_module.PHASE3),
            tuple(config_module.PHASE3_ROUTE_PATTERNS),
        )
        self.assertEqual(
            routes.expected_allowlists(registry, config_module.PHASE2),
            tuple(config_module.PHASE2_ROUTE_PATTERNS),
        )
        self.assertEqual(
            tuple(spec.pattern for spec in registry.phase_specs("unknown-phase")), ()
        )
        self.assertEqual(registry.expected_patterns("unknown-phase"), ())

        # The canonical Phase 2 ROUTE_SPECS constant itself remains phase2-only.
        self.assertEqual(len(routes.ROUTE_SPECS), len(config_module.PHASE2_ROUTE_PATTERNS))
        self.assertTrue(
            all(spec.phase == config_module.PHASE2 for spec in routes.ROUTE_SPECS)
        )
        self.assertEqual(
            tuple(spec.pattern for spec in routes.ROUTE_SPECS),
            tuple(config_module.PHASE2_ROUTE_PATTERNS),
        )

        # Manual registration yields the same phase3 subset and rejects
        # duplicates/extra/wrong-method/unknown-registry usage.
        fresh = routes.RouteRegistry()
        for spec in routes.ROUTE_SPECS:
            fresh.register(spec)
        routes_phase3.register_phase3_routes(fresh)
        self.assertEqual(
            tuple(spec.pattern for spec in fresh.phase_specs(config_module.PHASE3)),
            tuple(config_module.PHASE3_ROUTE_PATTERNS),
        )
        with self.assertRaises(routes.RouteRegistryError):
            routes_phase3.register_phase3_routes(fresh)
        with self.assertRaises(routes.RouteRegistryError):
            fresh.register(
                routes.RouteSpec(
                    phase=config_module.PHASE3,
                    pattern="/api/projects/{projectId}/extra",
                    handler=lambda ctx: {},
                )
            )
        with self.assertRaises(routes.RouteRegistryError):
            fresh.register(
                routes.RouteSpec(
                    phase=config_module.PHASE3,
                    pattern=routes_phase3.WORKFLOW_PATTERN,
                    methods=("POST",),
                    handler=lambda ctx: {},
                )
            )
        with self.assertRaises(routes.RouteRegistryError):
            routes_phase3.register_phase3_routes(object())  # type: ignore[arg-type]

    def test_phase2_subset_stays_green_after_real_phase3_registration(self) -> None:
        doc_text = CONTRACT_DOC_PATH.read_text(encoding="utf-8")
        phase2_rows = parse_route_table(doc_text, config_module.PHASE2)
        registry = routes.build_registry()
        phase2_specs = registry.phase_specs(config_module.PHASE2)
        self.assertEqual(
            tuple(spec.pattern for spec in phase2_specs),
            tuple(row[0] for row in phase2_rows),
        )
        for row, spec in zip(phase2_rows, phase2_specs):
            path, methods, query_params, kind = row
            with self.subTest(phase2_path=path):
                self.assertEqual(spec.phase, config_module.PHASE2)
                self.assertEqual(spec.methods, methods)
                self.assertEqual(spec.query_params, query_params)
                self.assertEqual(spec.kind, kind)
        # Phase 3 routes must not shadow or alter Phase 2 matches.
        for path, expected in (
            ("/api/health", "/api/health"),
            ("/api/projects/demo", "/api/projects/{projectId}"),
            ("/api/projects/demo/documents/IDEA.md", "/api/projects/{projectId}/documents/{docId}"),
        ):
            spec, _params = registry.match(path)
            assert spec is not None
            self.assertEqual(spec.pattern, expected)
            self.assertEqual(spec.phase, config_module.PHASE2)

    def test_present_broken_phase3_module_fails_visibly_via_import_injection(self) -> None:
        def build_module(register: Any = None, *, include_attr: bool = True) -> types.ModuleType:
            module = types.ModuleType("dashboard.routes_phase3")
            if include_attr:
                module.register_phase3_routes = register
            return module

        def register_partial(registry: routes.RouteRegistry) -> None:
            registry.register(
                routes.RouteSpec(
                    phase=config_module.PHASE3,
                    pattern=routes_phase3.WORKFLOW_PATTERN,
                    handler=lambda ctx: {},
                )
            )

        def register_extra(registry: routes.RouteRegistry) -> None:
            registry.register(
                routes.RouteSpec(
                    phase=config_module.PHASE3,
                    pattern="/api/projects/{projectId}/extra",
                    handler=lambda ctx: {},
                )
            )

        def register_post(registry: routes.RouteRegistry) -> None:
            registry.register(
                routes.RouteSpec(
                    phase=config_module.PHASE3,
                    pattern=routes_phase3.WORKFLOW_PATTERN,
                    methods=("POST",),
                    handler=lambda ctx: {},
                )
            )

        cases: list[tuple[str, Any, str]] = [
            ("missing_attr", build_module(include_attr=False), "register_phase3_routes"),
            ("non_callable", build_module("not-callable"), "register_phase3_routes"),
            (
                "raises",
                build_module(
                    lambda registry: (_ for _ in ()).throw(RuntimeError("boom"))
                ),
                "registration failed",
            ),
            ("incomplete", build_module(register_partial), "incomplete"),
            ("extra", build_module(register_extra), "allowlist"),
            ("post_method", build_module(register_post), "GET and/or HEAD"),
        ]
        for label, module, expected_fragment in cases:
            with self.subTest(case=label):
                with mock.patch.dict(sys.modules, {"dashboard.routes_phase3": module}):
                    with self.assertRaises(routes.RouteRegistryError) as caught:
                        routes.build_registry()
                exc = caught.exception
                self.assertIsInstance(exc, DashboardError)
                self.assertEqual(exc.code, "route_registry_error")
                self.assertEqual(exc.status, 500)
                self.assertTrue(exc.message)
                self.assertIn(expected_fragment, exc.message)
                self.assertNotIn("Traceback", exc.message)
                self.assertNotIn('File "', exc.message)

        with self.subTest(case="import_error"):
            with mock.patch.object(
                routes.importlib,
                "import_module",
                side_effect=ImportError("present but broken"),
            ):
                with self.assertRaises(routes.RouteRegistryError) as caught:
                    routes.build_registry()
            self.assertIn("failed to import", caught.exception.message)

        with self.subTest(case="missing_submodule_not_swallowed"):
            submodule_error = ModuleNotFoundError(
                "No module named 'dashboard.routes_phase3.missing_dep'",
                name="dashboard.routes_phase3.missing_dep",
            )
            with mock.patch.object(
                routes.importlib, "import_module", side_effect=submodule_error
            ):
                with self.assertRaises(routes.RouteRegistryError) as caught:
                    routes.build_registry()
            self.assertIn("failed to import", caught.exception.message)

        with self.subTest(case="present_module_exact_name_not_swallowed"):
            present = build_module(lambda registry: None)
            exact_error = ModuleNotFoundError(
                "No module named 'dashboard.routes_phase3'",
                name="dashboard.routes_phase3",
            )
            with mock.patch.dict(
                sys.modules, {"dashboard.routes_phase3": present}
            ), mock.patch.object(
                routes.importlib, "import_module", side_effect=exact_error
            ):
                with self.assertRaises(routes.RouteRegistryError) as caught:
                    routes.build_registry()
            self.assertIn("failed to import", caught.exception.message)

        # Startup and CLI main surface the same structured failure (no silent
        # omission, no traceback).
        temp_root = self.make_temp_dir("phase3-broken-startup-")
        static_root = make_static_root(temp_root / "static")
        config = DashboardConfig(
            data_root=temp_root,
            static_root=static_root,
            clock=lambda: FIXED_NOW,
            port=0,
            host="127.0.0.1",
        )
        broken = build_module(
            lambda registry: (_ for _ in ()).throw(RuntimeError("startup boom"))
        )
        with self.subTest(case="server_start"):
            with mock.patch.dict(
                sys.modules, {"dashboard.routes_phase3": broken}
            ):
                with self.assertRaises(routes.RouteRegistryError):
                    server_module.start_server(config)
        with self.subTest(case="cli_main"):
            out = io.StringIO()
            err = io.StringIO()
            with mock.patch.dict(
                sys.modules, {"dashboard.routes_phase3": broken}
            ), mock.patch.object(
                server_module, "build_config", return_value=config
            ), mock.patch.object(sys, "stdout", out), mock.patch.object(
                sys, "stderr", err
            ):
                code = server_module.main(
                    ["--port", "0", "--host", "127.0.0.1"],
                    install_signals=False,
                )
            self.assertEqual(code, 1)
            self.assertEqual(out.getvalue(), "")
            self.assertIn("route registry error", err.getvalue())
            self.assertIn("registration failed", err.getvalue())
            self.assertNotIn("Traceback", err.getvalue())
            self.assertNotIn(str(temp_root), err.getvalue())

    def test_real_phase3_presence_auto_registration_and_t059_registry_regression(self) -> None:
        """Real routes_phase3.py auto-registers; full allowlist and subset stay exact.

        T-024/T-059 regression: with the real module present and imported in
        ``sys.modules``, the Phase 2 contract subset and the registry tests in
        ``dashboard.tests.test_http_server`` (which simulate genuine phase3
        absence via ``sys.modules``/``find_spec``/``import_module``) stay green.
        """
        module_path = (REPO_ROOT / "dashboard" / "routes_phase3.py").resolve()
        self.assertTrue(module_path.is_file(), "real phase3 route module must exist")
        self.assertIs(sys.modules.get(routes.PHASE3_MODULE), routes_phase3)
        self.assertFalse(routes._phase3_module_truly_absent())
        module_spec = importlib.util.find_spec(routes.PHASE3_MODULE)
        self.assertIsNotNone(module_spec)
        assert module_spec is not None
        self.assertIsNotNone(module_spec.origin)
        self.assertEqual(Path(module_spec.origin).resolve(), module_path)

        registry = routes.build_registry()
        expected_full = tuple(config_module.PHASE2_ROUTE_PATTERNS) + tuple(
            config_module.PHASE3_ROUTE_PATTERNS
        )
        self.assertEqual(tuple(registry.loaded_phases), ("phase2", "phase3"))
        self.assertEqual(tuple(spec.pattern for spec in registry.specs), expected_full)
        self.assertEqual(len(registry.specs), 16)
        self.assertEqual(len(set(expected_full)), 16)
        self.assertEqual(
            registry.phase_specs(config_module.PHASE3),
            tuple(routes_phase3.PHASE3_ROUTE_SPECS),
        )

        # Full final allowlist matches the complete documented Phase 2 + Phase 3
        # route tables after automatic real-module registration.
        doc_text = CONTRACT_DOC_PATH.read_text(encoding="utf-8")
        phase2_rows = parse_route_table(doc_text, config_module.PHASE2)
        phase3_rows = parse_route_table(doc_text, config_module.PHASE3)
        self.assertEqual(
            expected_full,
            tuple(row[0] for row in phase2_rows + phase3_rows),
        )
        self.assertTrue(
            set(config_module.PHASE2_ROUTE_PATTERNS).isdisjoint(
                config_module.PHASE3_ROUTE_PATTERNS
            )
        )

        # Phase 2 contract subset is unchanged/compatible after real Phase 3
        # registration (same specs, methods, query params, kinds and matches).
        phase2_specs = registry.phase_specs(config_module.PHASE2)
        self.assertEqual(phase2_specs, routes.ROUTE_SPECS)
        self.assertEqual(
            tuple(spec.pattern for spec in phase2_specs),
            tuple(row[0] for row in phase2_rows),
        )
        for row, spec in zip(phase2_rows, phase2_specs):
            path, methods, query_params, kind = row
            with self.subTest(phase2_contract_path=path):
                self.assertEqual(spec.phase, config_module.PHASE2)
                self.assertEqual(spec.methods, methods)
                self.assertEqual(spec.query_params, query_params)
                self.assertEqual(spec.kind, kind)
        for pattern in config_module.PHASE2_ROUTE_PATTERNS:
            if "{" in pattern:
                continue
            matched, _params = registry.match(pattern)
            self.assertIsNotNone(matched)
            assert matched is not None
            self.assertEqual(matched.phase, config_module.PHASE2)
            self.assertEqual(matched.pattern, pattern)
        for pattern in config_module.PHASE3_ROUTE_PATTERNS:
            self.assertNotIn(pattern, config_module.PHASE2_ROUTE_PATTERNS)

        # Regression for T-059: the real phase3 module is present while the
        # test_http_server registry tests run and stay green (their absence
        # simulation patches sys.modules/find_spec/import_module, restoring
        # the real phase3 module afterwards).
        from dashboard.tests import test_http_server

        suite = unittest.TestSuite(
            test_http_server.RouteRegistryTests(name)
            for name in (
                "test_canonical_json_and_error_envelope_scrubbing",
                "test_phase3_good_registration_and_fail_visible_broken_modules",
                "test_route_specs_phase2_allowlist_and_phase_filtered_views",
            )
        )
        result = unittest.TestResult()
        suite.run(result)
        self.assertEqual(result.testsRun, 3)
        self.assertFalse(result.skipped, msg=repr(result.skipped))
        self.assertTrue(
            result.wasSuccessful(),
            msg=f"errors={result.errors!r} failures={result.failures!r}",
        )
        self.assertIs(sys.modules.get(routes.PHASE3_MODULE), routes_phase3)
        self.assertFalse(routes._phase3_module_truly_absent())


# --------------------------------------------------------------------------- HTTP server tests


class Phase3HttpTests(Phase3TestMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._tmp_data = tempfile.TemporaryDirectory(prefix="phase3-routes-data-")
        cls.addClassCleanup(cls._tmp_data.cleanup)
        cls.root = Path(cls._tmp_data.name)
        cls.project_id = "phase3-primary"
        cls.secondary_id = "phase3-secondary"
        cls.info = fixtures.build_healthy_root(
            cls.root,
            cls.project_id,
            task_count=6,
            wave_count=2,
            event_count=40,
        )
        engine = fixtures.EngineInfo(
            root=cls.root,
            token=cls.info.token,
            token_sha256=cls.info.token_sha256,
            plugin_sha256=cls.info.plugin_sha256,
            agent_count=29,
        )
        cls.secondary_info = fixtures.add_project(
            cls.root,
            cls.secondary_id,
            task_count=3,
            wave_count=1,
            event_count=8,
            engine=engine,
        )
        cls._tmp_static = tempfile.TemporaryDirectory(prefix="phase3-routes-static-")
        cls.addClassCleanup(cls._tmp_static.cleanup)
        cls.static_root = make_static_root(Path(cls._tmp_static.name))
        cls.config = DashboardConfig(
            data_root=cls.root,
            static_root=cls.static_root,
            clock=lambda: FIXED_NOW,
            port=0,
            host="127.0.0.1",
        )
        cls.server, cls._thread, cls._log = start_test_server(cls.config)
        cls.addClassCleanup(stop_test_server, cls.server, cls._thread)

    def _revision(self, project_id: str) -> str:
        state_path = self.root / ".autonomous" / "projects" / project_id / "state.json"
        return "sha256:" + hashlib.sha256(state_path.read_bytes()).hexdigest()

    def test_workflow_get_head_envelope_headers_etag_304_and_builder_parity(self) -> None:
        path = f"/api/projects/{self.project_id}/workflow"
        revision = self._revision(self.project_id)
        before = fingerprint_temp_tree(self.root)

        response = self.request(self.server, "GET", path)
        self.assertEqual(response.status, 200)
        self.assert_security_headers(response)
        self.assertEqual(response.header("cache-control"), "no-store")
        self.assertIsNone(response.header("vary"))
        etag = self.assert_etag_format(response.header("etag"))
        self.assertEqual(
            etag, '"sha256:' + hashlib.sha256(response.body).hexdigest() + '"'
        )
        envelope = self.assert_envelope(response, ok=True, revision=revision)
        self.assertEqual(
            response.body, http_module.canonical_json_bytes(envelope)
        )
        data = envelope["data"]
        self.assertEqual(set(data), set(workflow.WORKFLOW_DATA_FIELDS))
        self.assertEqual(data["project_id"], self.project_id)
        self.assertIs(data["has_plan"], True)
        self.assertEqual(data["plan_status"], "LOADED")
        self.assertEqual(len(data["nodes"]), 6)
        self.assertEqual(len(data["waves"]), 2)
        self.assertIs(data["derived"], True)
        self.assertEqual(data["authority_note"], workflow.WORKFLOW_AUTHORITY_NOTE)
        self.assertEqual(
            data, workflow.build_workflow_data(self.config, self.project_id)
        )
        self.assert_no_forbidden_text(response, self.root)

        # Deterministic identical response and ETag.
        repeat = self.request(self.server, "GET", path)
        self.assertEqual(repeat.status, 200)
        self.assertEqual(repeat.header("etag"), etag)
        self.assertEqual(repeat.body, response.body)

        # HEAD has identical status/headers and empty body.
        head = self.request(self.server, "HEAD", path)
        self.assertEqual(head.status, 200)
        self.assertEqual(head.body, b"")
        self.assert_security_headers(head)
        self.assertEqual(head.header("content-type"), response.header("content-type"))
        self.assertEqual(head.header("cache-control"), "no-store")
        self.assertEqual(head.header("etag"), etag)
        self.assertEqual(head.header("content-length"), str(len(response.body)))

        # Conditional GET/HEAD match -> empty 304; weak/foreign never match.
        not_modified = self.request(
            self.server, "GET", path, headers={"If-None-Match": etag}
        )
        self.assertEqual(not_modified.status, 304)
        self.assertEqual(not_modified.body, b"")
        self.assert_security_headers(not_modified)
        self.assertEqual(not_modified.header("etag"), etag)
        self.assertEqual(not_modified.header("cache-control"), "no-store")
        self.assertIsNone(not_modified.header("content-length"))
        head_304 = self.request(
            self.server, "HEAD", path, headers={"If-None-Match": etag}
        )
        self.assertEqual(head_304.status, 304)
        self.assertEqual(head_304.body, b"")
        self.assertEqual(head_304.header("etag"), etag)
        weak = self.request(
            self.server,
            "GET",
            path,
            headers={"If-None-Match": "W/" + etag},
        )
        self.assertEqual(weak.status, 200)
        self.assertEqual(weak.header("etag"), etag)

        # Health reports both loaded phases after real Phase 3 registration.
        health = self.request(self.server, "GET", "/api/health")
        self.assertEqual(health.status, 200)
        health_env = self.assert_envelope(health, ok=True, revision=None)
        self.assertEqual(health_env["data"]["route_phases"], ["phase2", "phase3"])
        self.assertEqual(health_env["data"]["project_count"], 2)

        self.assertEqual(fingerprint_temp_tree(self.root), before)

    def test_task_detail_get_head_fields_etag_unknown_and_builder_parity(self) -> None:
        task_id = "T-002"
        path = f"/api/projects/{self.project_id}/tasks/{task_id}"
        revision = self._revision(self.project_id)
        before = fingerprint_temp_tree(self.root)

        response = self.request(self.server, "GET", path)
        self.assertEqual(response.status, 200)
        self.assert_security_headers(response)
        self.assertEqual(response.header("cache-control"), "no-store")
        etag = self.assert_etag_format(response.header("etag"))
        self.assertEqual(
            etag, '"sha256:' + hashlib.sha256(response.body).hexdigest() + '"'
        )
        envelope = self.assert_envelope(response, ok=True, revision=revision)
        self.assertEqual(
            response.body, http_module.canonical_json_bytes(envelope)
        )
        data = envelope["data"]
        self.assertEqual(
            set(data),
            set(TASK_DETAIL_FIELDS) | set(workflow.TASK_DETAIL_EXTRA_FIELDS),
        )
        self.assertEqual(data["id"], task_id)
        self.assertIs(data["derived"], True)
        self.assertEqual(data["authority_note"], workflow.TASK_DETAIL_AUTHORITY_NOTE)
        self.assertEqual(
            data,
            workflow.build_task_detail_data(self.config, self.project_id, task_id),
        )
        self.assertLessEqual(
            len(http_module.canonical_json_bytes(data)),
            config_module.TASK_DETAIL_MAX_PAYLOAD_BYTES,
        )
        self.assert_no_forbidden_text(response, self.root)
        for literal in ("result_file", "baseline_file", "session_id"):
            self.assertNotIn(literal, json.dumps(data, ensure_ascii=False))

        head = self.request(self.server, "HEAD", path)
        self.assertEqual(head.status, 200)
        self.assertEqual(head.body, b"")
        self.assert_security_headers(head)
        self.assertEqual(head.header("content-type"), response.header("content-type"))
        self.assertEqual(head.header("cache-control"), "no-store")
        self.assertEqual(head.header("etag"), etag)
        self.assertEqual(head.header("content-length"), str(len(response.body)))

        not_modified = self.request(
            self.server, "GET", path, headers={"If-None-Match": etag}
        )
        self.assertEqual(not_modified.status, 304)
        self.assertEqual(not_modified.body, b"")
        self.assertEqual(not_modified.header("etag"), etag)
        self.assert_security_headers(not_modified)

        unknown_path = f"/api/projects/{self.project_id}/tasks/T-999"
        unknown = self.request(self.server, "GET", unknown_path)
        self.assert_json_error(
            unknown,
            404,
            "not_found",
            revision=revision,
            root=self.root,
        )
        self.assertEqual(unknown.json()["error"]["message"], "task not found")
        unknown_head = self.request(self.server, "HEAD", unknown_path)
        self.assertEqual(unknown_head.status, 404)
        self.assertEqual(unknown_head.body, b"")
        self.assert_security_headers(unknown_head)
        self.assertEqual(
            unknown_head.header("content-length"), str(len(unknown.body))
        )
        self.assertIsNone(unknown_head.header("etag"))

        self.assertEqual(fingerprint_temp_tree(self.root), before)

    def test_reviews_get_head_filters_and_invalid_parameters(self) -> None:
        base = f"/api/projects/{self.project_id}/reviews"
        revision = self._revision(self.project_id)
        before = fingerprint_temp_tree(self.root)

        response = self.request(self.server, "GET", base)
        self.assertEqual(response.status, 200)
        self.assert_security_headers(response)
        self.assertEqual(response.header("cache-control"), "no-store")
        etag = self.assert_etag_format(response.header("etag"))
        envelope = self.assert_envelope(response, ok=True, revision=revision)
        self.assertEqual(
            response.body, http_module.canonical_json_bytes(envelope)
        )
        data = envelope["data"]
        self.assertEqual(set(data), set(workflow.REVIEWS_DATA_FIELDS))
        self.assertEqual(data["project_id"], self.project_id)
        self.assertEqual(
            data["filters"], {field: None for field in REVIEW_QUERY_PARAMS}
        )
        self.assertEqual(data["review_count"], len(data["reviews"]))
        self.assertGreater(data["review_count"], 0)
        self.assertIs(data["derived"], True)
        self.assertIs(data["authoritative"], False)
        self.assertEqual(data["authority_note"], workflow.REVIEWS_AUTHORITY_NOTE)
        self.assertEqual(
            data, workflow.build_reviews_data(self.config, self.project_id)
        )
        for review in data["reviews"]:
            self.assertEqual(set(review), set(REVIEW_FIELDS))
            self.assertNotIn("session_id", review)
            self.assertEqual(
                [finding["id"] for finding in review["findings"]],
                sorted(finding["id"] for finding in review["findings"]),
            )
            for finding in review["findings"]:
                self.assertEqual(set(finding), set(FINDING_FIELDS))
        self.assert_no_forbidden_text(response, self.root)

        head = self.request(self.server, "HEAD", base)
        self.assertEqual(head.status, 200)
        self.assertEqual(head.body, b"")
        self.assert_security_headers(head)
        self.assertEqual(head.header("content-type"), response.header("content-type"))
        self.assertEqual(head.header("cache-control"), "no-store")
        self.assertEqual(head.header("etag"), etag)
        self.assertEqual(head.header("content-length"), str(len(response.body)))
        not_modified = self.request(
            self.server, "GET", base, headers={"If-None-Match": etag}
        )
        self.assertEqual(not_modified.status, 304)
        self.assertEqual(not_modified.body, b"")
        self.assertEqual(not_modified.header("etag"), etag)
        self.assert_security_headers(not_modified)

        # Valid filters (AND semantics) return subsets but never change gates.
        filtered_cases = [
            (
                "phase=execution&wave=W1&dimension=code&reviewer=code-reviewer&verdict=PASS",
                {
                    "phase": "execution",
                    "wave": "W1",
                    "dimension": "code",
                    "reviewer": "code-reviewer",
                    "verdict": "PASS",
                },
                lambda review: (
                    review["phase"] == "execution"
                    and review["wave"] == "W1"
                    and review["dimension"] == "code"
                    and review["reviewer"] == "code-reviewer"
                    and review["verdict"] == "PASS"
                ),
            ),
            (
                "phase=planning&verdict=PASS",
                {
                    "phase": "planning",
                    "wave": None,
                    "dimension": None,
                    "reviewer": None,
                    "verdict": "PASS",
                },
                lambda review: (
                    review["phase"] == "planning"
                    and review["verdict"] == "PASS"
                ),
            ),
        ]
        for query, expected_filters, predicate in filtered_cases:
            with self.subTest(query=query):
                filtered = self.request(self.server, "GET", f"{base}?{query}")
                self.assertEqual(filtered.status, 200)
                self.assert_security_headers(filtered)
                self.assertEqual(filtered.header("cache-control"), "no-store")
                self.assert_etag_format(filtered.header("etag"))
                f_env = self.assert_envelope(
                    filtered, ok=True, revision=revision
                )
                f_data = f_env["data"]
                self.assertEqual(f_data["filters"], expected_filters)
                self.assertTrue(f_data["reviews"])
                self.assertEqual(f_data["review_count"], len(f_data["reviews"]))
                self.assertTrue(all(predicate(r) for r in f_data["reviews"]))
                self.assertEqual(f_data["gate_summary"], data["gate_summary"])
                self.assertEqual(
                    f_data,
                    workflow.build_reviews_data(
                        self.config, self.project_id, query=query
                    ),
                )

        # Invalid enum/pattern values -> 400 invalid_filter with project revision.
        invalid_filters = [
            ("phase=PLAN", "phase"),
            ("phase=planning2", "phase"),
            ("wave=W.1", "wave"),
            ("wave=../W1", "wave"),
            ("dimension=Code", "dimension"),
            ("dimension=code.x", "dimension"),
            ("reviewer=-rev", "reviewer"),
            ("reviewer=rev.one", "reviewer"),
            ("verdict=OK", "verdict"),
            ("verdict=", "verdict"),
        ]
        for query, field in invalid_filters:
            with self.subTest(invalid_filter=query):
                invalid = self.request(self.server, "GET", f"{base}?{query}")
                env = self.assert_json_error(
                    invalid,
                    400,
                    "invalid_filter",
                    revision=revision,
                    root=self.root,
                )
                self.assertEqual(env["error"].get("details"), {"field": field})

        unknown_duplicate = [
            ("?bogus=1", "invalid_request", "bogus"),
            ("?phase=planning&phase=execution", "invalid_request", "phase"),
            ("?verdict=PASS&verdict=FAIL", "invalid_request", "verdict"),
        ]
        for suffix, code, field in unknown_duplicate:
            with self.subTest(query=suffix):
                invalid = self.request(self.server, "GET", base + suffix)
                env = self.assert_json_error(
                    invalid,
                    400,
                    code,
                    revision=revision,
                    root=self.root,
                )
                self.assertEqual(env["error"].get("details"), {"field": field})

        self.assertEqual(fingerprint_temp_tree(self.root), before)

    def test_parameter_validation_malformed_traversal_unknown_ids_no_file_access(self) -> None:
        pid = self.project_id
        # Malformed project/task ids are rejected before snapshot loading.
        with mock.patch.object(
            store, "load_snapshot", side_effect=AssertionError("file access")
        ) as loader:
            for path in (
                f"/api/projects/bad!id/workflow",
                f"/api/projects/bad!id/tasks/T-001",
                f"/api/projects/bad!id/reviews",
            ):
                with self.subTest(invalid_project=path):
                    response = self.request(self.server, "GET", path)
                    self.assert_json_error(
                        response, 400, "invalid_project_id", revision=None, root=self.root
                    )
            for bad_task_id in ("bad.task", "T-001.extra", "-T001", "a" * 65):
                with self.subTest(invalid_task_id=bad_task_id):
                    response = self.request(
                        self.server,
                        "GET",
                        f"/api/projects/{pid}/tasks/{bad_task_id}",
                    )
                    self.assert_json_error(
                        response,
                        400,
                        "invalid_task_id",
                        revision=None,
                        root=self.root,
                    )
            # HTTP-layer path traversal/encoding/backslash/duplicate slash
            # rejections happen before route dispatch and never load project state.
            raw_cases = [
                (f"/api/projects/{pid}/tasks/../state", "path_traversal"),
                (f"/api/projects/{pid}/tasks/%2e%2e/state", "encoded_path"),
                (f"/api/projects/{pid}/tasks/a\\b", "backslash_path"),
                (f"/api/projects/{pid}/tasks//T-001", "duplicate_slash"),
            ]
            for target, expected_code in raw_cases:
                with self.subTest(raw_target=target):
                    response = raw_get(self.server.port, target)
                    self.assert_json_error(
                        response,
                        400,
                        expected_code,
                        revision=None,
                        root=self.root,
                    )
            loader.assert_not_called()

        # Unknown/missing project -> 404 project_not_found with null revision.
        for path in (
            "/api/projects/missing-project/workflow",
            "/api/projects/missing-project/tasks/T-001",
            "/api/projects/missing-project/reviews",
        ):
            with self.subTest(missing_project=path):
                response = self.request(self.server, "GET", path)
                self.assert_json_error(
                    response,
                    404,
                    "project_not_found",
                    revision=None,
                    root=self.root,
                )

        # Workflow/task detail accept no query parameters (http layer rejects).
        for path in (
            f"/api/projects/{pid}/workflow?x=1",
            f"/api/projects/{pid}/workflow?phase=planning",
            f"/api/projects/{pid}/tasks/T-001?x=1",
            f"/api/projects/{pid}/tasks/T-001?limit=1",
        ):
            with self.subTest(no_query_path=path):
                response = self.request(self.server, "GET", path)
                self.assert_json_error(
                    response, 400, "invalid_request", revision=None, root=self.root
                )

    def test_cross_project_isolation(self) -> None:
        primary_revision = self._revision(self.project_id)
        secondary_revision = self._revision(self.secondary_id)
        self.assertNotEqual(primary_revision, secondary_revision)

        primary_wf = self.request(
            self.server, "GET", f"/api/projects/{self.project_id}/workflow"
        )
        secondary_wf = self.request(
            self.server, "GET", f"/api/projects/{self.secondary_id}/workflow"
        )
        self.assertEqual(primary_wf.status, 200)
        self.assertEqual(secondary_wf.status, 200)
        p_env = self.assert_envelope(primary_wf, ok=True, revision=primary_revision)
        s_env = self.assert_envelope(secondary_wf, ok=True, revision=secondary_revision)
        self.assertEqual(p_env["data"]["project_id"], self.project_id)
        self.assertEqual(s_env["data"]["project_id"], self.secondary_id)
        self.assertEqual(len(p_env["data"]["nodes"]), 6)
        self.assertEqual(len(s_env["data"]["nodes"]), 3)
        self.assertEqual(len(p_env["data"]["waves"]), 2)
        self.assertEqual(len(s_env["data"]["waves"]), 1)
        self.assertNotEqual(p_env["data"], s_env["data"])
        p_titles = {n["owned_paths"][0] for n in p_env["data"]["nodes"]}
        s_titles = {n["owned_paths"][0] for n in s_env["data"]["nodes"]}
        self.assertTrue(all(self.project_id in value for value in p_titles))
        self.assertTrue(all(self.secondary_id in value for value in s_titles))

        primary_reviews = self.request(
            self.server, "GET", f"/api/projects/{self.project_id}/reviews"
        )
        secondary_reviews = self.request(
            self.server, "GET", f"/api/projects/{self.secondary_id}/reviews"
        )
        p_reviews = self.assert_envelope(
            primary_reviews, ok=True, revision=primary_revision
        )["data"]
        s_reviews = self.assert_envelope(
            secondary_reviews, ok=True, revision=secondary_revision
        )["data"]
        self.assertEqual(p_reviews["project_id"], self.project_id)
        self.assertEqual(s_reviews["project_id"], self.secondary_id)
        self.assertNotEqual(p_reviews["reviews"], s_reviews["reviews"])
        self.assertGreater(p_reviews["review_count"], s_reviews["review_count"])

        # T-006 exists only in the 6-task primary project.
        primary_task = self.request(
            self.server, "GET", f"/api/projects/{self.project_id}/tasks/T-006"
        )
        self.assertEqual(primary_task.status, 200)
        self.assert_envelope(primary_task, ok=True, revision=primary_revision)
        secondary_task = self.request(
            self.server, "GET", f"/api/projects/{self.secondary_id}/tasks/T-006"
        )
        self.assert_json_error(
            secondary_task,
            404,
            "not_found",
            revision=secondary_revision,
            root=self.root,
        )

    def test_no_mutation_routes_or_controls_and_read_only_endpoints(self) -> None:
        pid = self.project_id
        before = fingerprint_temp_tree(self.root)
        registry = self.server.registry
        phase3_specs = registry.phase_specs(config_module.PHASE3)
        self.assertEqual(
            tuple(spec.pattern for spec in phase3_specs),
            tuple(config_module.PHASE3_ROUTE_PATTERNS),
        )
        for spec in registry.specs:
            self.assertEqual(spec.methods, ("GET", "HEAD"))
            self.assertNotIn("POST", spec.methods)
            self.assertNotIn("PUT", spec.methods)
            self.assertNotIn("PATCH", spec.methods)
            self.assertNotIn("DELETE", spec.methods)

        phase3_paths = [
            f"/api/projects/{pid}/workflow",
            f"/api/projects/{pid}/tasks/T-001",
            f"/api/projects/{pid}/reviews",
        ]
        for method in config_module.MUTATING_HTTP_METHODS:
            for path in phase3_paths:
                with self.subTest(method=method, path=path):
                    response = self.request(self.server, method, path)
                    self.assertEqual(response.status, 405)
                    self.assertEqual(response.header("allow"), "GET, HEAD")
                    self.assert_security_headers(response)
                    self.assertEqual(response.header("cache-control"), "no-store")
                    self.assertIsNone(response.header("etag"))
                    env = self.assert_envelope(
                        response, ok=False, revision=None
                    )
                    self.assertEqual(env["error"]["code"], "method_not_allowed")
                    self.assert_no_forbidden_text(response, self.root)

        # Near-miss control paths are 404, never hidden mutation endpoints.
        for path in (
            f"/api/projects/{pid}/workflow/action",
            f"/api/projects/{pid}/workflow/cancel",
            f"/api/projects/{pid}/tasks/T-001/status",
            f"/api/projects/{pid}/tasks/T-001/update",
            f"/api/projects/{pid}/reviews/approve",
            f"/api/projects/{pid}/mutate",
        ):
            with self.subTest(control_path=path):
                response = self.request(self.server, "GET", path)
                self.assert_json_error(
                    response, 404, "not_found", revision=None, root=self.root
                )

        # Reads on all three endpoints leave the temp fixture tree untouched.
        for path in phase3_paths:
            response = self.request(self.server, "GET", path)
            self.assertEqual(response.status, 200)
        self.assertEqual(fingerprint_temp_tree(self.root), before)


if __name__ == "__main__":
    unittest.main()
