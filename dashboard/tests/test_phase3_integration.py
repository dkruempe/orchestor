"""Phase 3 integration, contract, freshness, gate-parity and scale tests (T-029).

Coverage:
* Final complete route allowlist equals docs/dashboard-api.md after real T-024
  registration (Phase 2 + Phase 3 specs, methods, query params, kinds), with
  near-miss control routes absent and broken phase3 modules fail-visible.
* Real loopback-server Phase 3 workflow/task-detail/reviews contract values,
  statuses, limits, envelopes, revision/generated_at, no-store, ETag/304, HEAD,
  security headers and deterministic serialization against temp fixtures.
* No-plan empty state; malformed/traversal/unknown ids 400/404 without file
  access; cross-project isolation; no mutation endpoints; Phase 2 contract
  registry regression while Phase 3 is registered.
* 300-task/20-wave/2000-event fixture workflow <= 1 MiB, task detail <= 128 KiB,
  canonical scale fixture parity and indexed O(T+H+R) context (no full history
  scan).
* Freshness integration across workflow nodes/summary, task detail, project list
  readiness and injected clock IDLE/STALE transitions plus UNKNOWN handling.
* Gate scoping/effective-open-blocker parity with copied real orchctl
  plan-approve, wave-accept and project-accept block/accept outcomes.

All fixtures live under temporary roots; no request targets the real
repository state or token file.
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
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest import mock

# Restricted test shells may reject `PYTHONDONTWRITEBYTECODE=1 python3 -B`;
# stop this process from writing bytecode for remaining dashboard imports
# and remove only dashboard bytecode caches created during this process.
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
    freshness,
    gates,
    http as http_module,
    redaction,
    routes,
    routes_phase3,
    store,
    workflow,
)
from dashboard.config import (  # noqa: E402
    FINDING_FIELDS,
    PHASE2,
    PHASE3,
    REVIEW_FIELDS,
    REVIEW_QUERY_PARAMS,
    TASK_DETAIL_FIELDS,
    TASK_DETAIL_MAX_PAYLOAD_BYTES,
    WORKFLOW_MAX_PAYLOAD_BYTES,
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


def make_config(root: Path, clock: Any = None) -> DashboardConfig:
    return DashboardConfig(
        data_root=root,
        static_root=root / "dashboard" / "static",
        clock=clock or (lambda: FIXED_NOW),
        port=0,
        host="127.0.0.1",
    )


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def state_revision(root: Path, project_id: str) -> str:
    state_path = root / ".autonomous" / "projects" / project_id / "state.json"
    return "sha256:" + hashlib.sha256(state_path.read_bytes()).hexdigest()


def fingerprint_temp_tree(root: Path) -> dict[str, tuple[Any, ...]]:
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


def parse_route_table(doc_text: str, phase: str) -> list[tuple[str, tuple[str, ...], tuple[str, ...], str]]:
    heading = (
        "### 4.2 Phase 2 route table"
        if phase == PHASE2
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


def sanitized_env() -> dict[str, str]:
    env = os.environ.copy()
    for key in (
        "OPENCODE_SESSION_ID",
        "ORCHESTRATION_PROJECT",
        "ORCHESTRATION_PLUGIN_INVOCATION",
        "ORCHESTRATION_PLUGIN_TOKEN",
    ):
        env.pop(key, None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def run_orchctl(
    root: Path, project_id: str | None, *args: str, timeout: float = 90.0
) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, "-B", str(root / "orchestration/orchctl.py")]
    if project_id:
        command += ["--project", project_id]
    command += list(args)
    return subprocess.run(
        command,
        cwd=root,
        env=sanitized_env(),
        capture_output=True,
        text=True,
        timeout=timeout,
        shell=False,
        check=False,
    )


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


def raw_payload(
    method: str,
    target: str,
    *,
    host: str,
    headers: dict[str, str] | None = None,
    body: bytes = b"",
) -> bytes:
    lines = [f"{method} {target} HTTP/1.1", f"Host: {host}"]
    for name, value in (headers or {}).items():
        lines.append(f"{name}: {value}")
    if body:
        lines.append(f"Content-Length: {len(body)}")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body


def stop_server(server: Any, thread: threading.Thread) -> None:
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


def start_test_server(
    root: Path,
    static_root: Path,
    *,
    clock: Any = None,
    log_stream: io.StringIO | None = None,
) -> tuple[http_module.DashboardHTTPServer, threading.Thread, DashboardConfig, io.StringIO]:
    cfg = DashboardConfig(
        data_root=root,
        static_root=static_root,
        clock=clock or (lambda: FIXED_NOW),
        port=0,
        host="127.0.0.1",
    )
    logs = log_stream if log_stream is not None else io.StringIO()
    server = http_module.create_server(
        cfg,
        log_stream=logs,
        read_timeout=2.0,
        write_timeout=2.0,
    )
    thread = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.02},
        name=f"phase3-integration-serve-{id(server)}",
        daemon=True,
    )
    thread.start()
    return server, thread, cfg, logs


class Phase3IntegrationBase(unittest.TestCase):
    maxDiff = None

    def make_temp_dir(self, prefix: str = "phase3-integration-") -> Path:
        td = tempfile.TemporaryDirectory(prefix=prefix)
        self.addCleanup(td.cleanup)
        return Path(td.name)

    def make_static_root(self, root: Path) -> Path:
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

    def start_server_for_root(
        self,
        root: Path,
        *,
        clock: Any = None,
        static_root: Path | None = None,
    ) -> tuple[http_module.DashboardHTTPServer, io.StringIO, DashboardConfig]:
        static = static_root if static_root is not None else self.make_static_root(
            self.make_temp_dir("phase3-integration-static-")
        )
        server, thread, cfg, logs = start_test_server(root, static, clock=clock)
        self.addCleanup(stop_server, server, thread)
        return server, logs, cfg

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
        generated_at: str = FIXED_NOW_ISO,
    ) -> dict[str, Any]:
        self.assertEqual(
            response.header("content-type"), http_module.HTTP_JSON_CONTENT_TYPE
        )
        envelope = response.json()
        self.assertEqual(
            set(envelope), {"ok", "data", "error", "generated_at", "revision"}
        )
        self.assertIs(envelope["ok"], ok)
        self.assertEqual(envelope["generated_at"], generated_at)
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

    def assert_success_cache_headers_and_no_store(self, response: Response) -> str:
        self.assertEqual(response.status, 200)
        self.assert_security_headers(response)
        self.assertEqual(response.header("cache-control"), "no-store")
        self.assertIsNone(response.header("vary"))
        etag = self.assert_etag_format(response.header("etag"))
        self.assertEqual(
            etag, '"sha256:' + hashlib.sha256(response.body).hexdigest() + '"'
        )
        return etag

    def assert_head_and_conditional(
        self, server: http_module.DashboardHTTPServer, path: str, response: Response, etag: str
    ) -> None:
        head = self.request(server, "HEAD", path)
        self.assertEqual(head.status, 200)
        self.assertEqual(head.body, b"")
        self.assert_security_headers(head)
        self.assertEqual(head.header("content-type"), response.header("content-type"))
        self.assertEqual(head.header("cache-control"), "no-store")
        self.assertEqual(head.header("etag"), etag)
        self.assertEqual(head.header("content-length"), str(len(response.body)))

        not_modified = self.request(
            server, "GET", path, headers={"If-None-Match": etag}
        )
        self.assertEqual(not_modified.status, 304)
        self.assertEqual(not_modified.body, b"")
        self.assert_security_headers(not_modified)
        self.assertEqual(not_modified.header("etag"), etag)
        self.assertEqual(not_modified.header("cache-control"), "no-store")
        self.assertIsNone(not_modified.header("content-length"))

        head_304 = self.request(
            server, "HEAD", path, headers={"If-None-Match": etag}
        )
        self.assertEqual(head_304.status, 304)
        self.assertEqual(head_304.body, b"")
        self.assertEqual(head_304.header("etag"), etag)
        self.assertIsNone(head_304.header("content-length"))

        weak = self.request(
            server, "GET", path, headers={"If-None-Match": "W/" + etag}
        )
        self.assertEqual(weak.status, 200)
        self.assertEqual(weak.header("etag"), etag)
        self.assertEqual(weak.body, response.body)


# --------------------------------------------------------------------------- route registry


class Phase3RouteRegistryIntegrationTests(Phase3IntegrationBase):
    def test_final_route_allowlist_matches_contract_doc_after_real_t024_registration(self) -> None:
        doc_text = CONTRACT_DOC_PATH.read_text(encoding="utf-8")
        phase2_rows = parse_route_table(doc_text, PHASE2)
        phase3_rows = parse_route_table(doc_text, PHASE3)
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
        expected_patterns = tuple(config_module.PHASE2_ROUTE_PATTERNS) + tuple(
            config_module.PHASE3_ROUTE_PATTERNS
        )
        self.assertEqual(tuple(row[0] for row in all_rows), expected_patterns)

        registry = routes.build_registry()
        self.assertEqual(tuple(registry.loaded_phases), (PHASE2, PHASE3))
        self.assertEqual(tuple(spec.pattern for spec in registry.specs), expected_patterns)
        self.assertEqual(len(registry.specs), 16)
        self.assertEqual(
            len({spec.pattern for spec in registry.specs}), len(registry.specs)
        )
        self.assertEqual(
            dict(registry.expected_allowlists),
            {
                PHASE2: tuple(config_module.PHASE2_ROUTE_PATTERNS),
                PHASE3: tuple(config_module.PHASE3_ROUTE_PATTERNS),
            },
        )
        phase2_patterns = set(config_module.PHASE2_ROUTE_PATTERNS)
        for row, spec in zip(all_rows, registry.specs):
            path, methods, query_params, kind = row
            expected_phase = PHASE2 if path in phase2_patterns else PHASE3
            with self.subTest(path=path):
                self.assertEqual(spec.phase, expected_phase)
                self.assertEqual(spec.pattern, path)
                self.assertEqual(spec.methods, methods)
                self.assertEqual(spec.methods, ("GET", "HEAD"))
                self.assertEqual(spec.query_params, query_params)
                self.assertEqual(spec.kind, kind)
                self.assertTrue(callable(spec.handler))
                for method in config_module.MUTATING_HTTP_METHODS:
                    self.assertNotIn(method, spec.methods)
        self.assertEqual(registry.phase_specs(PHASE2), routes.ROUTE_SPECS)
        self.assertEqual(
            registry.phase_specs(PHASE3), routes_phase3.PHASE3_ROUTE_SPECS
        )
        for unexpected in (
            "/api/projects/demo/workflow/action",
            "/api/projects/demo/workflow/cancel",
            "/api/projects/demo/tasks/T-001/status",
            "/api/projects/demo/tasks/T-001/update",
            "/api/projects/demo/reviews/approve",
            "/api/projects/demo/mutate",
        ):
            with self.subTest(unexpected=unexpected):
                self.assertEqual(registry.match(unexpected), (None, {}))

    def test_broken_phase3_module_fails_visible_route_registry(self) -> None:
        def broken_raises() -> types.ModuleType:
            module = types.ModuleType("dashboard.routes_phase3")

            def register(registry: Any) -> None:
                raise RuntimeError("phase3 registration boom")

            module.register_phase3_routes = register
            return module

        missing = types.ModuleType("dashboard.routes_phase3")
        non_callable = types.ModuleType("dashboard.routes_phase3")
        non_callable.register_phase3_routes = "not-callable"
        cases = (
            ("missing", missing, "register_phase3_routes"),
            ("non_callable", non_callable, "register_phase3_routes"),
            ("raises", broken_raises(), "registration failed"),
        )
        for label, module, fragment in cases:
            with self.subTest(case=label):
                with mock.patch.dict(sys.modules, {"dashboard.routes_phase3": module}):
                    with self.assertRaises(routes.RouteRegistryError) as caught:
                        routes.build_registry()
                exc = caught.exception
                self.assertIsInstance(exc, DashboardError)
                self.assertEqual(exc.code, "route_registry_error")
                self.assertEqual(exc.status, 500)
                self.assertIn(fragment, exc.message)
                self.assertNotIn("Traceback", exc.message)
                self.assertNotIn('File "', exc.message)

    def test_phase2_contract_registry_regression_green_with_phase3_present(self) -> None:
        from dashboard.tests import test_phase2_contract

        # Real Phase 3 module remains present/imported while the Phase 2 contract
        # registry tests run; they stay green after Phase 3 registration.
        self.assertIs(sys.modules.get(routes.PHASE3_MODULE), routes_phase3)
        suite = unittest.TestSuite(
            test_phase2_contract.Phase2ContractRegistryTests(name)
            for name in (
                "test_documented_phase2_contract_matches_runtime_registry_subset",
                "test_parameter_cell_parser_rejects_drift_and_unknown_forms",
                "test_phase2_subset_stays_green_when_phase3_routes_register",
                "test_registry_rejects_extra_phase2_route_and_non_get_head_method",
            )
        )
        result = unittest.TestResult()
        suite.run(result)
        self.assertEqual(result.testsRun, 4)
        self.assertFalse(result.skipped, msg=repr(result.skipped))
        self.assertTrue(
            result.wasSuccessful(),
            msg=f"errors={result.errors!r} failures={result.failures!r}",
        )
        self.assertIs(sys.modules.get(routes.PHASE3_MODULE), routes_phase3)


# --------------------------------------------------------------------------- HTTP contract


class Phase3HttpIntegrationTests(Phase3IntegrationBase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._tmp_data = tempfile.TemporaryDirectory(prefix="phase3-integration-data-")
        cls.addClassCleanup(cls._tmp_data.cleanup)
        cls.root = Path(cls._tmp_data.name)
        cls.pid = "phase3-primary"
        cls.secondary_pid = "phase3-secondary"
        cls.info = fixtures.build_healthy_root(
            cls.root,
            cls.pid,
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
        cls.secondary = fixtures.add_project(
            cls.root,
            cls.secondary_pid,
            task_count=3,
            wave_count=1,
            event_count=8,
            engine=engine,
        )
        secondary_state = fixtures.read_json(cls.secondary.state_path)
        secondary_state["tasks"]["T-001"]["title"] = "SECONDARY-CANARY-ONLY title"
        secondary_state["tasks"]["T-001"]["objective"] = "SECONDARY-CANARY-ONLY objective"
        fixtures.write_json(cls.secondary.state_path, secondary_state)
        cls._tmp_static = tempfile.TemporaryDirectory(prefix="phase3-integration-static-")
        cls.addClassCleanup(cls._tmp_static.cleanup)
        cls.static_root = Phase3IntegrationBase.make_static_root(
            cls, Path(cls._tmp_static.name)
        )
        cls.log_stream = io.StringIO()
        cls.server, cls._thread, cls.config, _ = start_test_server(
            cls.root, cls.static_root, log_stream=cls.log_stream
        )
        cls.addClassCleanup(stop_server, cls.server, cls._thread)

    def test_workflow_contract_values_envelope_revision_generated_at_cache_head(self) -> None:
        path = f"/api/projects/{self.pid}/workflow"
        state = fixtures.read_json(self.info.state_path)
        revision = state_revision(self.root, self.pid)
        response = self.request(self.server, "GET", path)
        self.assertEqual(response.status, 200)
        etag = self.assert_success_cache_headers_and_no_store(response)
        envelope = self.assert_envelope(response, ok=True, revision=revision)
        self.assertEqual(response.body, canonical_json_bytes(envelope))
        data = envelope["data"]
        self.assertEqual(set(data), set(workflow.WORKFLOW_DATA_FIELDS))
        self.assertEqual(data["project_id"], self.pid)
        self.assertEqual(data["stage"], state["stage"])
        self.assertEqual(data["plan_version"], state["plan_version"])
        self.assertEqual(data["approved_plan_version"], state["approved_plan_version"])
        self.assertEqual(data["current_wave"], state["current_wave"])
        self.assertIs(data["has_plan"], True)
        self.assertEqual(data["plan_status"], "LOADED")
        self.assertIsNone(data["empty_message"])
        self.assertEqual(data["wave_order"], state["wave_order"])
        self.assertIs(data["derived"], True)
        self.assertEqual(data["authority_note"], workflow.WORKFLOW_AUTHORITY_NOTE)
        self.assertEqual([n["id"] for n in data["nodes"]], sorted(state["tasks"]))
        self.assertEqual(len(data["nodes"]), len(state["tasks"]))
        self.assertEqual([w["id"] for w in data["waves"]], state["wave_order"])
        for node in data["nodes"]:
            self.assertEqual(set(node), set(workflow.WORKFLOW_NODE_FIELDS))
            self.assertEqual(node["status"], state["tasks"][node["id"]]["status"])
            self.assertEqual(
                set(node["freshness"]),
                {"state", "reason", "evidence_at", "thresholds"},
            )
        for wave_obj in data["waves"]:
            self.assertEqual(set(wave_obj), set(workflow.WAVE_OBJECT_FIELDS))
            self.assertEqual(wave_obj["status"], state["waves"][wave_obj["id"]]["status"])
        self.assertEqual(len(data["agent_assignments"]), len(state["tasks"]))
        self.assertLessEqual(len(canonical_json_bytes(data)), WORKFLOW_MAX_PAYLOAD_BYTES)
        self.assertEqual(data, workflow.build_workflow_data(self.config, self.pid))
        self.assert_no_forbidden_text(response, self.root)

        repeat = self.request(self.server, "GET", path)
        self.assertEqual(repeat.status, 200)
        self.assertEqual(repeat.header("etag"), etag)
        self.assertEqual(repeat.body, response.body)
        self.assert_head_and_conditional(self.server, path, response, etag)

        health = self.request(self.server, "GET", "/api/health")
        self.assertEqual(health.status, 200)
        health_env = self.assert_envelope(health, ok=True, revision=None)
        self.assertEqual(health_env["data"]["route_phases"], ["phase2", "phase3"])

    def test_task_detail_contract_values_envelope_revision_generated_at_cache_head(self) -> None:
        task_id = "T-002"
        path = f"/api/projects/{self.pid}/tasks/{task_id}"
        state = fixtures.read_json(self.info.state_path)
        task = state["tasks"][task_id]
        revision = state_revision(self.root, self.pid)
        snapshot = store.load_snapshot(self.config, self.pid)
        config_data = fixtures.read_json(self.info.config_path)
        response = self.request(self.server, "GET", path)
        self.assertEqual(response.status, 200)
        etag = self.assert_success_cache_headers_and_no_store(response)
        envelope = self.assert_envelope(response, ok=True, revision=revision)
        self.assertEqual(response.body, canonical_json_bytes(envelope))
        data = envelope["data"]
        self.assertEqual(
            set(data),
            set(TASK_DETAIL_FIELDS) | set(workflow.TASK_DETAIL_EXTRA_FIELDS),
        )
        self.assertEqual(data["id"], task_id)
        for key in (
            "title",
            "objective",
            "description",
            "expected_output",
            "inputs",
            "acceptance_criteria",
            "covers",
            "owned_paths",
            "wave",
            "agent_profile",
            "agent",
            "assignment_override",
            "model",
            "model_lock_version",
            "model_verification",
            "complexity",
            "risk",
            "testing_required",
            "review_required",
            "status",
            "attempts",
            "started_at",
            "completed_at",
            "files_changed",
            "deliverables",
            "summary",
        ):
            self.assertEqual(data[key], task[key], key)
        self.assertEqual(data["depends_on"], sorted(task["depends_on"]))
        dependents: dict[str, list[str]] = {tid: [] for tid in state["tasks"]}
        for tid, item in state["tasks"].items():
            for dep in item.get("depends_on") or []:
                if dep in dependents:
                    dependents[dep].append(tid)
        for values in dependents.values():
            values.sort()
        self.assertEqual(data["dependents"], dependents[task_id])
        self.assertEqual(
            data["freshness"],
            freshness.classify_freshness(
                snapshot,
                task,
                snapshot.index,
                now=FIXED_NOW,
                gate_summary=gates.summarize_gates(state, config_data),
            ),
        )
        self.assertEqual(
            set(data["notes"]),
            {
                "findings",
                "risks",
                "assumptions",
                "dependencies",
                "recommended_next_actions",
            },
        )
        for review in data["related_reviews"]:
            self.assertEqual(set(review), set(REVIEW_FIELDS))
            for finding in review["findings"]:
                self.assertEqual(set(finding), set(FINDING_FIELDS))
        for finding in data["related_findings"]:
            self.assertEqual(set(finding), set(FINDING_FIELDS))
        self.assertIs(data["derived"], True)
        self.assertEqual(data["authority_note"], workflow.TASK_DETAIL_AUTHORITY_NOTE)
        self.assertLessEqual(len(canonical_json_bytes(data)), TASK_DETAIL_MAX_PAYLOAD_BYTES)
        self.assertEqual(
            data, workflow.build_task_detail_data(self.config, self.pid, task_id)
        )
        self.assert_no_forbidden_text(response, self.root)
        for literal in ("result_file", "baseline_file", "session_id"):
            self.assertNotIn(literal, response.body.decode("utf-8"))
        self.assert_head_and_conditional(self.server, path, response, etag)

        unknown_path = f"/api/projects/{self.pid}/tasks/T-999"
        unknown = self.request(self.server, "GET", unknown_path)
        env = self.assert_json_error(
            unknown, 404, "not_found", revision=revision, root=self.root
        )
        self.assertEqual(env["error"]["message"], "task not found")
        unknown_head = self.request(self.server, "HEAD", unknown_path)
        self.assertEqual(unknown_head.status, 404)
        self.assertEqual(unknown_head.body, b"")
        self.assert_security_headers(unknown_head)
        self.assertEqual(
            unknown_head.header("content-length"), str(len(unknown.body))
        )
        self.assertIsNone(unknown_head.header("etag"))

    def test_reviews_contract_values_filters_gates_envelope_cache_head(self) -> None:
        base = f"/api/projects/{self.pid}/reviews"
        state = fixtures.read_json(self.info.state_path)
        config_data = fixtures.read_json(self.info.config_path)
        revision = state_revision(self.root, self.pid)
        response = self.request(self.server, "GET", base)
        self.assertEqual(response.status, 200)
        etag = self.assert_success_cache_headers_and_no_store(response)
        envelope = self.assert_envelope(response, ok=True, revision=revision)
        self.assertEqual(response.body, canonical_json_bytes(envelope))
        data = envelope["data"]
        self.assertEqual(set(data), set(workflow.REVIEWS_DATA_FIELDS))
        self.assertEqual(data["project_id"], self.pid)
        self.assertEqual(
            data["filters"], {field: None for field in REVIEW_QUERY_PARAMS}
        )
        self.assertEqual(data["review_count"], len(data["reviews"]))
        expected_reviews = sorted(
            state["reviews"],
            key=lambda review: (
                str(review.get("created_at") or ""),
                str(review.get("id") or ""),
            ),
        )
        self.assertEqual(
            [review["id"] for review in data["reviews"]],
            [review["id"] for review in expected_reviews],
        )
        for review in data["reviews"]:
            self.assertEqual(set(review), set(REVIEW_FIELDS))
            self.assertEqual(
                [f["id"] for f in review["findings"]],
                sorted(f["id"] for f in review["findings"]),
            )
            for finding in review["findings"]:
                self.assertEqual(set(finding), set(FINDING_FIELDS))
        expected_gate = redaction.redact(
            gates.summarize_gates(state, config_data), data_root=self.root
        )
        self.assertEqual(data["gate_summary"], expected_gate)
        self.assertIs(data["derived"], True)
        self.assertIs(data["authoritative"], False)
        self.assertEqual(data["authority_note"], workflow.REVIEWS_AUTHORITY_NOTE)
        self.assertEqual(
            data["blocking_severities"],
            config_data["quality"]["blocking_severities"],
        )
        self.assertEqual(
            data, workflow.build_reviews_data(self.config, self.pid)
        )
        self.assert_no_forbidden_text(response, self.root)
        self.assert_head_and_conditional(self.server, base, response, etag)

        filtered_path = f"{base}?phase=execution&verdict=PASS"
        filtered = self.request(self.server, "GET", filtered_path)
        self.assertEqual(filtered.status, 200)
        self.assert_security_headers(filtered)
        self.assertEqual(filtered.header("cache-control"), "no-store")
        f_data = self.assert_envelope(
            filtered, ok=True, revision=revision
        )["data"]
        self.assertEqual(
            f_data["filters"],
            {
                "phase": "execution",
                "wave": None,
                "dimension": None,
                "reviewer": None,
                "verdict": "PASS",
            },
        )
        self.assertTrue(f_data["reviews"])
        self.assertTrue(
            all(
                r["phase"] == "execution" and r["verdict"] == "PASS"
                for r in f_data["reviews"]
            )
        )
        self.assertEqual(f_data["review_count"], len(f_data["reviews"]))
        self.assertEqual(f_data["gate_summary"], data["gate_summary"])

        for query, field in (
            ("phase=PLAN", "phase"),
            ("wave=../W1", "wave"),
            ("dimension=Code", "dimension"),
            ("reviewer=-reviewer", "reviewer"),
            ("verdict=OK", "verdict"),
        ):
            with self.subTest(invalid_filter=query):
                resp = self.request(self.server, "GET", f"{base}?{query}")
                env = self.assert_json_error(
                    resp,
                    400,
                    "invalid_filter",
                    revision=revision,
                    root=self.root,
                )
                self.assertEqual(env["error"].get("details"), {"field": field})
        for suffix in ("?bogus=1", "?phase=planning&phase=execution"):
            with self.subTest(invalid_request=suffix):
                resp = self.request(self.server, "GET", base + suffix)
                self.assert_json_error(
                    resp, 400, "invalid_request", revision=revision, root=self.root
                )

    def test_no_plan_empty_state_http(self) -> None:
        root = self.make_temp_dir("phase3-integration-noplan-")
        info = fixtures.build_variant_root(root, "no-plan")
        server, _logs, _cfg = self.start_server_for_root(root)
        revision = state_revision(root, info.project_id)
        workflow_response = self.request(
            server, "GET", f"/api/projects/{info.project_id}/workflow"
        )
        self.assertEqual(workflow_response.status, 200)
        self.assert_success_cache_headers_and_no_store(workflow_response)
        env = self.assert_envelope(workflow_response, ok=True, revision=revision)
        data = env["data"]
        self.assertEqual(data["project_id"], info.project_id)
        self.assertIs(data["has_plan"], False)
        self.assertEqual(data["plan_status"], "NO_PLAN")
        self.assertEqual(data["empty_message"], "No plan is loaded for this project.")
        for key in (
            "wave_order",
            "nodes",
            "edges",
            "wave_edges",
            "waves",
            "agent_assignments",
        ):
            self.assertEqual(data[key], [], key)
        self.assertEqual(data["freshness_summary"]["total_tasks"], 0)
        self.assertEqual(set(data["freshness_summary"]["counts"]), set(freshness.FRESHNESS_STATES))
        self.assertTrue(all(v == 0 for v in data["freshness_summary"]["counts"].values()))
        self.assertIs(data["derived"], True)
        self.assertEqual(data["authority_note"], workflow.WORKFLOW_AUTHORITY_NOTE)
        self.assertEqual(
            data, workflow.build_workflow_data(_cfg, info.project_id)
        )
        self.assert_no_forbidden_text(workflow_response, root)

        reviews_response = self.request(
            server, "GET", f"/api/projects/{info.project_id}/reviews"
        )
        self.assertEqual(reviews_response.status, 200)
        r_env = self.assert_envelope(reviews_response, ok=True, revision=revision)
        r_data = r_env["data"]
        self.assertEqual(r_data["reviews"], [])
        self.assertEqual(r_data["review_count"], 0)
        self.assertEqual(r_data["gate_summary"]["execution"], [])
        self.assertIs(r_data["derived"], True)
        self.assertIs(r_data["authoritative"], False)
        self.assertEqual(
            r_data, workflow.build_reviews_data(_cfg, info.project_id)
        )

        task_response = self.request(
            server, "GET", f"/api/projects/{info.project_id}/tasks/T-001"
        )
        self.assert_json_error(
            task_response, 404, "not_found", revision=revision, root=root
        )

    def test_malformed_traversal_unknown_ids_400_404_without_file_access(self) -> None:
        pid = self.pid
        with mock.patch.object(
            store, "load_snapshot", side_effect=AssertionError("file access")
        ) as loader:
            for path in (
                "/api/projects/bad!id/workflow",
                "/api/projects/bad!id/tasks/T-001",
                "/api/projects/bad!id/reviews",
            ):
                with self.subTest(invalid_project=path):
                    response = self.request(self.server, "GET", path)
                    self.assert_json_error(
                        response,
                        400,
                        "invalid_project_id",
                        revision=None,
                        root=self.root,
                    )
            for bad_task in ("bad.task", "T-001.extra", "-T001", "a" * 65):
                with self.subTest(invalid_task=bad_task):
                    response = self.request(
                        self.server,
                        "GET",
                        f"/api/projects/{pid}/tasks/{bad_task}",
                    )
                    self.assert_json_error(
                        response,
                        400,
                        "invalid_task_id",
                        revision=None,
                        root=self.root,
                    )
            for target, code in (
                (f"/api/projects/{pid}/tasks/../state", "path_traversal"),
                (f"/api/projects/{pid}/tasks/%2e%2e/state", "encoded_path"),
                (f"/api/projects/{pid}/tasks/a\\b", "backslash_path"),
                (f"/api/projects/{pid}/tasks//T-001", "duplicate_slash"),
                (f"/api/projects/{pid}/workflow?x=1", "invalid_request"),
                (f"/api/projects/{pid}/tasks/T-001?x=1", "invalid_request"),
            ):
                with self.subTest(raw_target=target):
                    response = raw_get(self.server.port, target)
                    self.assert_json_error(
                        response, 400, code, revision=None, root=self.root
                    )
            loader.assert_not_called()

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
        unknown_task = self.request(
            self.server, "GET", f"/api/projects/{pid}/tasks/T-999"
        )
        self.assert_json_error(
            unknown_task,
            404,
            "not_found",
            revision=state_revision(self.root, pid),
            root=self.root,
        )

    def test_cross_project_isolation(self) -> None:
        primary_revision = state_revision(self.root, self.pid)
        secondary_revision = state_revision(self.root, self.secondary_pid)
        self.assertNotEqual(primary_revision, secondary_revision)
        primary_responses = [
            self.request(self.server, "GET", f"/api/projects/{self.pid}/workflow"),
            self.request(
                self.server, "GET", f"/api/projects/{self.pid}/tasks/T-001"
            ),
            self.request(self.server, "GET", f"/api/projects/{self.pid}/reviews"),
        ]
        for response in primary_responses:
            self.assertEqual(response.status, 200)
            self.assert_no_forbidden_text(response, self.root)
            text = response.body.decode("utf-8")
            for marker in (
                "SECONDARY-CANARY-ONLY",
                self.secondary_pid,
                "generated/phase3-secondary",
            ):
                self.assertNotIn(marker, text)

        secondary_responses = [
            self.request(
                self.server, "GET", f"/api/projects/{self.secondary_pid}/workflow"
            ),
            self.request(
                self.server,
                "GET",
                f"/api/projects/{self.secondary_pid}/tasks/T-001",
            ),
            self.request(
                self.server, "GET", f"/api/projects/{self.secondary_pid}/reviews"
            ),
        ]
        for response in secondary_responses:
            self.assertEqual(response.status, 200)
            text = response.body.decode("utf-8")
            self.assertNotIn("PRIMARY-ONLY-CANARY", text)
            self.assertNotIn("generated/phase3-primary", text)
            self.assertNotIn("phase3-primary", text)
        secondary_wf = self.assert_envelope(
            secondary_responses[0], ok=True, revision=secondary_revision
        )["data"]
        self.assertEqual(secondary_wf["project_id"], self.secondary_pid)
        self.assertEqual(len(secondary_wf["nodes"]), 3)
        self.assertEqual(len(secondary_wf["waves"]), 1)
        primary_wf = self.assert_envelope(
            primary_responses[0], ok=True, revision=primary_revision
        )["data"]
        self.assertEqual(primary_wf["project_id"], self.pid)
        self.assertEqual(len(primary_wf["nodes"]), 6)
        self.assertEqual(len(primary_wf["waves"]), 2)
        self.assertNotEqual(primary_wf, secondary_wf)

        missing_in_secondary = self.request(
            self.server, "GET", f"/api/projects/{self.secondary_pid}/tasks/T-006"
        )
        self.assert_json_error(
            missing_in_secondary,
            404,
            "not_found",
            revision=secondary_revision,
            root=self.root,
        )
        traversal = raw_get(
            self.server.port,
            f"/api/projects/{self.pid}/tasks/../{self.secondary_pid}",
        )
        self.assert_json_error(
            traversal, 400, "path_traversal", revision=None, root=self.root
        )
        self.assertNotIn("SECONDARY-CANARY-ONLY", traversal.body.decode("utf-8"))

    def test_no_mutation_endpoints_and_read_only_temp_tree(self) -> None:
        pid = self.pid
        before = fingerprint_temp_tree(self.root)
        phase3_paths = (
            f"/api/projects/{pid}/workflow",
            f"/api/projects/{pid}/tasks/T-001",
            f"/api/projects/{pid}/reviews",
        )
        phase3_specs = self.server.registry.phase_specs(PHASE3)
        self.assertEqual(
            tuple(spec.pattern for spec in phase3_specs),
            tuple(config_module.PHASE3_ROUTE_PATTERNS),
        )
        for spec in self.server.registry.specs:
            self.assertEqual(spec.methods, ("GET", "HEAD"))
            for method in config_module.MUTATING_HTTP_METHODS:
                self.assertNotIn(method, spec.methods)
        for path in phase3_paths:
            response = self.request(self.server, "GET", path)
            self.assertEqual(response.status, 200)
            self.assert_security_headers(response)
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
        host = f"127.0.0.1:{self.server.port}"
        for method in config_module.MUTATING_HTTP_METHODS:
            for path in phase3_paths:
                with self.subTest(method=method, path=path):
                    response = parse_raw_response(
                        raw_exchange(
                            self.server.port,
                            raw_payload(method, path, host=host),
                        )
                    )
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
        self.assertEqual(fingerprint_temp_tree(self.root), before)


# --------------------------------------------------------------------------- scale


class Phase3ScaleIntegrationTests(Phase3IntegrationBase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._tmp_data = tempfile.TemporaryDirectory(prefix="phase3-scale-data-")
        cls.addClassCleanup(cls._tmp_data.cleanup)
        cls.root = Path(cls._tmp_data.name)
        cls.info = fixtures.build_large_root(cls.root)
        cls.pid = cls.info.project_id
        cls._tmp_static = tempfile.TemporaryDirectory(prefix="phase3-scale-static-")
        cls.addClassCleanup(cls._tmp_static.cleanup)
        cls.static_root = Phase3IntegrationBase.make_static_root(
            cls, Path(cls._tmp_static.name)
        )
        cls.server, cls._thread, cls.config, _ = start_test_server(
            cls.root, cls.static_root
        )
        cls.addClassCleanup(stop_server, cls.server, cls._thread)
        cls.doc = fixtures.load_scale_fixture()

    def test_scale_workflow_task_detail_payload_ceilings_and_parity(self) -> None:
        state = fixtures.read_json(self.info.state_path)
        self.assertEqual(len(state["tasks"]), 300)
        self.assertEqual(len(state["waves"]), 20)
        self.assertEqual(len(state["history"]), 2000)
        revision = state_revision(self.root, self.pid)

        workflow_path = f"/api/projects/{self.pid}/workflow"
        workflow_response = self.request(self.server, "GET", workflow_path)
        self.assertEqual(workflow_response.status, 200)
        self.assert_security_headers(workflow_response)
        self.assertEqual(workflow_response.header("cache-control"), "no-store")
        self.assertIsNotNone(self.assert_etag_format(workflow_response.header("etag")))
        w_env = self.assert_envelope(workflow_response, ok=True, revision=revision)
        w_data = w_env["data"]
        self.assertLessEqual(len(canonical_json_bytes(w_data)), WORKFLOW_MAX_PAYLOAD_BYTES)
        self.assertLessEqual(len(workflow_response.body), WORKFLOW_MAX_PAYLOAD_BYTES)
        for key in (
            "project_id",
            "stage",
            "plan_version",
            "approved_plan_version",
            "current_wave",
            "has_plan",
            "plan_status",
            "empty_message",
            "wave_order",
            "edges",
            "wave_edges",
            "agent_assignments",
            "freshness_summary",
            "derived",
            "authority_note",
        ):
            self.assertEqual(w_data[key], self.doc[key], key)
        self.assertEqual(
            [node["id"] for node in w_data["nodes"]],
            [node["id"] for node in self.doc["nodes"]],
        )
        plan_objectives = {
            item["id"]: item.get("objective")
            for item in state["plan"]["tasks"]
        }
        for actual, expected in zip(w_data["nodes"], self.doc["nodes"]):
            self.assertEqual(
                set(actual), set(expected) | {"objective"}, actual["id"]
            )
            for key in ("id", "title", "wave", "status", "owned_paths", "depends_on", "dependents"):
                self.assertEqual(actual[key], expected[key], (actual["id"], key))
            self.assertEqual(actual["objective"], plan_objectives[actual["id"]])
        self.assertEqual(len(w_data["nodes"]), 300)
        self.assertEqual(len(w_data["edges"]), 299)
        self.assertEqual(len(w_data["wave_edges"]), 19)
        self.assertEqual(len(w_data["waves"]), 20)
        self.assertEqual(len(w_data["agent_assignments"]), 300)
        self.assertEqual(w_data["freshness_summary"]["total_tasks"], 300)
        self.assertEqual(sum(w_data["freshness_summary"]["counts"].values()), 300)
        self.assertEqual(
            w_data["freshness_summary"],
            freshness.summarize_freshness(
                store.load_snapshot(self.config, self.pid), now=FIXED_NOW
            ),
        )
        repeat = self.request(self.server, "GET", workflow_path)
        self.assertEqual(repeat.body, workflow_response.body)
        self.assertEqual(repeat.header("etag"), workflow_response.header("etag"))

        detail_path = f"/api/projects/{self.pid}/tasks/T-001"
        detail_response = self.request(self.server, "GET", detail_path)
        self.assertEqual(detail_response.status, 200)
        self.assert_security_headers(detail_response)
        self.assertEqual(detail_response.header("cache-control"), "no-store")
        d_env = self.assert_envelope(detail_response, ok=True, revision=revision)
        d_data = d_env["data"]
        self.assertEqual(d_data["id"], "T-001")
        self.assertEqual(
            set(d_data),
            set(TASK_DETAIL_FIELDS) | set(workflow.TASK_DETAIL_EXTRA_FIELDS),
        )
        self.assertLessEqual(
            len(canonical_json_bytes(d_data)), TASK_DETAIL_MAX_PAYLOAD_BYTES
        )
        self.assertLessEqual(len(detail_response.body), TASK_DETAIL_MAX_PAYLOAD_BYTES)
        self.assertEqual(
            d_data, workflow.build_task_detail_data(self.config, self.pid, "T-001")
        )
        self.assertNotIn(str(self.root), detail_response.body.decode("utf-8"))
        self.assertNotIn("session_id", detail_response.body.decode("utf-8"))

    def test_scale_indexed_context_no_full_history_scan(self) -> None:
        snapshot = store.load_snapshot(self.config, self.pid)
        self.assertEqual(len(snapshot.history), 2000)
        history_iterations = [0]
        bucket_iterations = [0]

        class CountingList(list):
            def __init__(self, items: Any, counter: list[int]) -> None:
                super().__init__(items)
                self._counter = counter

            def __iter__(self):
                self._counter[0] += len(self)
                return super().__iter__()

        wrapped_state = dict(snapshot.state)
        wrapped_state["history"] = CountingList(
            snapshot.state["history"], history_iterations
        )
        wrapped_history = CountingList(snapshot.history, history_iterations)
        wrapped_buckets = {
            tid: CountingList(items, bucket_iterations)
            for tid, items in snapshot.index.history_by_task.items()
        }
        new_index = type(snapshot.index)(
            **{
                **{
                    field_name: getattr(snapshot.index, field_name)
                    for field_name in snapshot.index.__dataclass_fields__
                },
                "history_by_task": wrapped_buckets,
            }
        )
        instrumented = replace(
            snapshot,
            state=wrapped_state,
            history=wrapped_history,
            index=new_index,
        )
        data = workflow.workflow_data_for_snapshot(
            instrumented, data_root=self.root, clock=lambda: FIXED_NOW
        )
        self.assertEqual(len(data["nodes"]), 300)
        self.assertEqual(len(data["edges"]), 299)
        self.assertEqual(history_iterations[0], 0)
        self.assertLessEqual(bucket_iterations[0], len(snapshot.history))
        self.assertLessEqual(
            bucket_iterations[0] + len(data["nodes"]),
            len(snapshot.history) + len(snapshot.tasks),
        )
        before_detail_history = history_iterations[0]
        before_detail_buckets = bucket_iterations[0]
        detail = workflow.task_detail_data_for_snapshot(
            instrumented, "T-001", data_root=self.root, clock=lambda: FIXED_NOW
        )
        self.assertEqual(detail["id"], "T-001")
        self.assertEqual(history_iterations[0], before_detail_history)
        self.assertLessEqual(
            bucket_iterations[0] - before_detail_buckets, len(snapshot.history)
        )


# --------------------------------------------------------------------------- freshness


class Phase3FreshnessIntegrationTests(Phase3IntegrationBase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._tmp_data = tempfile.TemporaryDirectory(prefix="phase3-freshness-data-")
        cls.addClassCleanup(cls._tmp_data.cleanup)
        cls.root = Path(cls._tmp_data.name)
        cls.info = fixtures.build_healthy_root(
            cls.root,
            "phase3-freshness",
            task_count=10,
            wave_count=2,
            event_count=30,
        )
        cls.pid = cls.info.project_id
        cls.clock = [FIXED_NOW]
        cls._tmp_static = tempfile.TemporaryDirectory(prefix="phase3-freshness-static-")
        cls.addClassCleanup(cls._tmp_static.cleanup)
        cls.static_root = Phase3IntegrationBase.make_static_root(
            cls, Path(cls._tmp_static.name)
        )
        cls.server, cls._thread, cls.config, _ = start_test_server(
            cls.root,
            cls.static_root,
            clock=lambda: cls.clock[0],
        )
        cls.addClassCleanup(stop_server, cls.server, cls._thread)

    def tearDown(self) -> None:
        self.clock[0] = FIXED_NOW

    def test_freshness_parity_and_injected_clock_transitions(self) -> None:
        state = fixtures.read_json(self.info.state_path)
        config_data = fixtures.read_json(self.info.config_path)
        snapshot = store.load_snapshot(self.config, self.pid)
        workflow_response = self.request(
            self.server, "GET", f"/api/projects/{self.pid}/workflow"
        )
        self.assertEqual(workflow_response.status, 200)
        w_data = self.assert_envelope(
            workflow_response,
            ok=True,
            revision=state_revision(self.root, self.pid),
        )["data"]
        nodes = {node["id"]: node for node in w_data["nodes"]}
        gate_summaries = gates.summarize_gates(state, config_data)
        expected_freshness = {
            tid: freshness.classify_freshness(
                snapshot,
                task,
                snapshot.index,
                now=FIXED_NOW,
                gate_summary=gate_summaries,
            )
            for tid, task in state["tasks"].items()
        }
        for tid, expected in expected_freshness.items():
            self.assertEqual(nodes[tid]["freshness"], expected, tid)
            detail = workflow.build_task_detail_data(self.config, self.pid, tid)
            self.assertEqual(detail["freshness"], expected, tid)
        self.assertEqual(
            w_data["freshness_summary"],
            freshness.summarize_freshness(snapshot, now=FIXED_NOW),
        )
        observed_states = {item["state"] for item in expected_freshness.values()}
        self.assertTrue(
            {"WAITING", "ACTIVE", "FAILED", "BLOCKED", "COMPLETED", "REVIEWING"}
            <= observed_states,
            observed_states,
        )
        projects_response = self.request(self.server, "GET", "/api/projects")
        self.assertEqual(projects_response.status, 200)
        projects_data = self.assert_envelope(
            projects_response, ok=True, revision=None
        )["data"]
        entry = next(
            item
            for item in projects_data["projects"]
            if item["project_id"] == self.pid
        )
        self.assertEqual(
            entry["readiness"]["freshness_counts"],
            w_data["freshness_summary"]["counts"],
        )

        active_id = next(
            tid
            for tid, item in expected_freshness.items()
            if item["state"] == "ACTIVE"
        )
        evidence_at = datetime.fromisoformat(
            expected_freshness[active_id]["evidence_at"]
        )
        idle_now = evidence_at + timedelta(seconds=121)
        self.clock[0] = idle_now
        idle_detail = self.request(
            self.server, "GET", f"/api/projects/{self.pid}/tasks/{active_id}"
        )
        self.assertEqual(idle_detail.status, 200)
        idle_env = self.assert_envelope(
            idle_detail,
            ok=True,
            revision=state_revision(self.root, self.pid),
            generated_at=idle_now.isoformat(timespec="seconds"),
        )
        self.assertEqual(idle_env["data"]["freshness"]["state"], "IDLE")
        self.assertEqual(
            idle_env["data"]["freshness"]["reason"],
            "evidence_older_than_active_ttl",
        )
        idle_wf = self.request(
            self.server, "GET", f"/api/projects/{self.pid}/workflow"
        )
        idle_wf_env = self.assert_envelope(
            idle_wf,
            ok=True,
            revision=state_revision(self.root, self.pid),
            generated_at=idle_now.isoformat(timespec="seconds"),
        )
        idle_nodes = {
            node["id"]: node for node in idle_wf_env["data"]["nodes"]
        }
        self.assertEqual(idle_nodes[active_id]["freshness"]["state"], "IDLE")
        self.assertEqual(
            idle_wf_env["data"]["freshness_summary"]["evaluated_at"],
            idle_now.isoformat(timespec="seconds"),
        )
        idle_projects = self.request(self.server, "GET", "/api/projects")
        idle_counts = next(
            item
            for item in self.assert_envelope(
                idle_projects,
                ok=True,
                revision=None,
                generated_at=idle_now.isoformat(timespec="seconds"),
            )["data"]["projects"]
            if item["project_id"] == self.pid
        )["readiness"]["freshness_counts"]
        self.assertEqual(
            idle_counts, idle_wf_env["data"]["freshness_summary"]["counts"]
        )
        self.assertGreaterEqual(idle_counts["IDLE"], 1)

        stale_now = evidence_at + timedelta(seconds=601)
        self.clock[0] = stale_now
        stale_detail = self.request(
            self.server, "GET", f"/api/projects/{self.pid}/tasks/{active_id}"
        )
        stale_env = self.assert_envelope(
            stale_detail,
            ok=True,
            revision=state_revision(self.root, self.pid),
            generated_at=stale_now.isoformat(timespec="seconds"),
        )
        self.assertEqual(stale_env["data"]["freshness"]["state"], "STALE")
        self.assertEqual(
            stale_env["data"]["freshness"]["reason"],
            "evidence_older_than_stale_ttl",
        )
        stale_wf = self.request(
            self.server, "GET", f"/api/projects/{self.pid}/workflow"
        )
        stale_wf_data = self.assert_envelope(
            stale_wf,
            ok=True,
            revision=state_revision(self.root, self.pid),
            generated_at=stale_now.isoformat(timespec="seconds"),
        )["data"]
        stale_nodes = {node["id"]: node for node in stale_wf_data["nodes"]}
        self.assertEqual(stale_nodes[active_id]["freshness"]["state"], "STALE")

    def test_in_progress_without_session_is_unknown_never_active(self) -> None:
        root = self.make_temp_dir("phase3-freshness-unknown-")
        info = fixtures.build_healthy_root(
            root, "phase3-unknown", task_count=10, wave_count=2, event_count=20
        )
        state_path = root / ".autonomous/projects" / info.project_id / "state.json"
        state = fixtures.read_json(state_path)
        in_progress = next(
            tid
            for tid, task in state["tasks"].items()
            if task["status"] == "IN_PROGRESS"
        )
        state["tasks"][in_progress]["session_id"] = None
        fixtures.write_json(state_path, state)
        cfg = make_config(root)
        workflow_data = workflow.build_workflow_data(cfg, info.project_id)
        node = next(n for n in workflow_data["nodes"] if n["id"] == in_progress)
        self.assertEqual(node["freshness"]["state"], "UNKNOWN")
        self.assertEqual(node["freshness"]["reason"], "missing_session_id")
        detail = workflow.build_task_detail_data(
            cfg, info.project_id, in_progress
        )
        self.assertEqual(detail["freshness"]["state"], "UNKNOWN")
        self.assertEqual(detail["freshness"]["reason"], "missing_session_id")
        self.assertNotEqual(detail["freshness"]["state"], "ACTIVE")


# --------------------------------------------------------------------------- gate parity


def _parity_finding(fid: str, *, severity: str = "High", description: str = "finding") -> dict[str, Any]:
    return {
        "id": fid,
        "severity": severity,
        "status": "OPEN",
        "category": "testing",
        "description": description,
        "evidence": "REVIEWS/index.md",
        "component": "wave W1",
        "fix": "Resolve with evidence.",
        "acceptance": "Reviewer confirms.",
    }


def _parity_review(
    rid: str,
    *,
    phase: str,
    dimension: str,
    verdict: str,
    findings: list[dict[str, Any]],
    reviewer: str = "plan-testing-reviewer",
    plan_version: int | None = None,
    wave: str | None = None,
    wave_generation: int | None = None,
    round_number: int | None = None,
) -> dict[str, Any]:
    review: dict[str, Any] = {
        "id": rid,
        "phase": phase,
        "reviewer": reviewer,
        "dimension": dimension,
        "verdict": verdict,
        "summary": "Parity fixture review.",
        "file": f".autonomous/projects/parity/REVIEWS/{phase}/{rid}.json",
        "created_at": "2026-12-30T11:30:00+00:00",
        "findings": [
            {**finding, "review_id": finding.get("review_id", rid)}
            for finding in findings
        ],
    }
    if plan_version is not None:
        review["plan_version"] = plan_version
    if wave is not None:
        review["wave"] = wave
    if wave_generation is not None:
        review["wave_generation"] = wave_generation
    if round_number is not None:
        review["round"] = round_number
    return review


class Phase3GateParityIntegrationTests(Phase3IntegrationBase):
    @staticmethod
    def _parse_orchctl_error(proc: subprocess.CompletedProcess[str]) -> dict[str, Any]:
        text = proc.stderr.strip() or proc.stdout.strip()
        return json.loads(text)

    def test_planning_gate_matches_orchctl_plan_approve_block_then_pass(self) -> None:
        root = self.make_temp_dir("phase3-parity-plan-")
        info = fixtures.build_healthy_root(root)
        state = fixtures.read_json(info.state_path)
        state["stage"] = "PLAN_REVIEW"
        state["approved_plan_version"] = None
        state["reviews"].append(
            _parity_review(
                "RV-990",
                phase="planning",
                dimension="testing",
                verdict="FAIL",
                findings=[_parity_finding("F-990", description="Old plan blocker")],
                plan_version=0,
                reviewer="plan-testing-reviewer",
            )
        )
        fixtures.write_json(info.state_path, state)
        server, _logs, _cfg = self.start_server_for_root(root)
        response = self.request(
            server, "GET", f"/api/projects/{info.project_id}/reviews"
        )
        self.assertEqual(response.status, 200)
        env = self.assert_envelope(
            response,
            ok=True,
            revision=state_revision(root, info.project_id),
        )
        planning = env["data"]["gate_summary"]["planning"]
        self.assertEqual(planning["scope"], "planning")
        self.assertEqual(planning["gate_status"], "FAIL")
        self.assertEqual(planning["effective_scope"], "global")
        self.assertEqual(
            [f["id"] for f in planning["effective_open_blocking_findings"]],
            ["F-990"],
        )
        self.assertEqual(planning["effective_open_blocking_findings_count"], 1)

        blocked = run_orchctl(
            root, info.project_id, "plan-approve", "--version", "1"
        )
        self.assertNotEqual(blocked.returncode, 0, blocked.stdout + blocked.stderr)
        blocked_payload = self._parse_orchctl_error(blocked)
        self.assertIs(blocked_payload["ok"], False)
        self.assertIn("open blocking findings", blocked_payload["error"])
        self.assertIn("F-990", blocked_payload["error"])

        state["reviews"] = [r for r in state["reviews"] if r["id"] != "RV-990"]
        fixtures.write_json(info.state_path, state)
        clean_response = self.request(
            server, "GET", f"/api/projects/{info.project_id}/reviews"
        )
        clean_env = self.assert_envelope(
            clean_response,
            ok=True,
            revision=state_revision(root, info.project_id),
        )
        clean_planning = clean_env["data"]["gate_summary"]["planning"]
        self.assertEqual(clean_planning["gate_status"], "PASS")
        self.assertEqual(clean_planning["effective_open_blocking_findings"], [])
        self.assertEqual(clean_planning["effective_open_blocking_findings_count"], 0)
        allowed = run_orchctl(
            root, info.project_id, "plan-approve", "--version", "1"
        )
        self.assertEqual(allowed.returncode, 0, allowed.stdout + allowed.stderr)
        allowed_payload = json.loads(allowed.stdout)
        self.assertIs(allowed_payload["ok"], True)
        self.assertEqual(allowed_payload["stage"], "PLAN_APPROVED")

    def test_execution_gate_matches_orchctl_wave_accept_block_then_pass(self) -> None:
        root = self.make_temp_dir("phase3-parity-wave-")
        info = fixtures.build_healthy_root(root)
        state = fixtures.read_json(info.state_path)
        state["stage"] = "EXECUTING"
        state["current_wave"] = "W1"
        state["waves"]["W1"]["status"] = "IN_PROGRESS"
        self.assertTrue(
            all(
                state["tasks"][tid]["status"] == "COMPLETED"
                for tid in state["waves"]["W1"]["tasks"]
            )
        )
        state["reviews"].append(
            _parity_review(
                "RV-991",
                phase="execution",
                dimension="security",
                verdict="FAIL",
                findings=[
                    _parity_finding("F-991", description="Old generation blocker")
                ],
                reviewer="security-reviewer",
                wave="W1",
                wave_generation=0,
            )
        )
        fixtures.write_json(info.state_path, state)
        server, _logs, _cfg = self.start_server_for_root(root)
        revision = state_revision(root, info.project_id)
        wf_response = self.request(
            server, "GET", f"/api/projects/{info.project_id}/workflow"
        )
        self.assertEqual(wf_response.status, 200)
        wf_data = self.assert_envelope(
            wf_response, ok=True, revision=revision
        )["data"]
        w1 = next(w for w in wf_data["waves"] if w["id"] == "W1")
        self.assertEqual(w1["gate_summary"]["gate_status"], "FAIL")
        self.assertEqual(
            [f["id"] for f in w1["gate_summary"]["effective_open_blocking_findings"]],
            ["F-991"],
        )
        self.assertEqual(
            w1["gate_summary"]["effective_open_blocking_findings_count"], 1
        )
        w1_task_id = state["waves"]["W1"]["tasks"][0]
        node = next(n for n in wf_data["nodes"] if n["id"] == w1_task_id)
        self.assertEqual(node["review_gate_summary"]["gate_status"], "FAIL")
        self.assertEqual(
            node["review_gate_summary"]["effective_open_blocking_findings_count"], 1
        )
        reviews_response = self.request(
            server, "GET", f"/api/projects/{info.project_id}/reviews"
        )
        r_data = self.assert_envelope(
            reviews_response, ok=True, revision=revision
        )["data"]
        exec_w1 = next(
            item for item in r_data["gate_summary"]["execution"] if item["wave"] == "W1"
        )
        self.assertEqual(exec_w1["gate_status"], "FAIL")
        self.assertEqual(
            [f["id"] for f in exec_w1["effective_open_blocking_findings"]],
            ["F-991"],
        )

        blocked = run_orchctl(root, info.project_id, "wave-accept", "W1")
        self.assertNotEqual(blocked.returncode, 0, blocked.stdout + blocked.stderr)
        blocked_payload = self._parse_orchctl_error(blocked)
        self.assertIs(blocked_payload["ok"], False)
        self.assertIn("open blocking findings", blocked_payload["error"])
        self.assertIn("F-991", blocked_payload["error"])

        state["reviews"] = [r for r in state["reviews"] if r["id"] != "RV-991"]
        fixtures.write_json(info.state_path, state)
        revision = state_revision(root, info.project_id)
        clean_wf = self.request(
            server, "GET", f"/api/projects/{info.project_id}/workflow"
        )
        clean_wf_data = self.assert_envelope(
            clean_wf, ok=True, revision=revision
        )["data"]
        clean_w1 = next(w for w in clean_wf_data["waves"] if w["id"] == "W1")
        self.assertEqual(clean_w1["gate_summary"]["gate_status"], "PASS")
        self.assertEqual(
            clean_w1["gate_summary"]["effective_open_blocking_findings_count"], 0
        )
        clean_node = next(
            n for n in clean_wf_data["nodes"] if n["id"] == w1_task_id
        )
        self.assertEqual(clean_node["review_gate_summary"]["gate_status"], "PASS")
        self.assertEqual(
            clean_node["review_gate_summary"][
                "effective_open_blocking_findings_count"
            ],
            0,
        )
        clean_reviews = self.request(
            server, "GET", f"/api/projects/{info.project_id}/reviews"
        )
        clean_r_data = self.assert_envelope(
            clean_reviews, ok=True, revision=revision
        )["data"]
        clean_exec_w1 = next(
            item
            for item in clean_r_data["gate_summary"]["execution"]
            if item["wave"] == "W1"
        )
        self.assertEqual(clean_exec_w1["gate_status"], "PASS")
        self.assertEqual(
            clean_exec_w1["effective_open_blocking_findings_count"], 0
        )
        allowed = run_orchctl(root, info.project_id, "wave-accept", "W1")
        self.assertEqual(allowed.returncode, 0, allowed.stdout + allowed.stderr)
        allowed_payload = json.loads(allowed.stdout)
        self.assertIs(allowed_payload["ok"], True)
        self.assertEqual(allowed_payload["wave"], "W1")

    def test_final_gate_matches_orchctl_project_accept_global_blocker(self) -> None:
        root = self.make_temp_dir("phase3-parity-final-")
        info = fixtures.build_variant_root(root, "review-scopes")
        state = fixtures.read_json(info.state_path)
        state["stage"] = "FINAL_REVIEW"
        current_round = state["final_round"]
        self.assertEqual(current_round, 1)
        state["reviews"].append(
            _parity_review(
                "RV-992",
                phase="final",
                dimension="user_acceptance",
                verdict="PASS",
                findings=[],
                reviewer="acceptance-reviewer",
                round_number=current_round,
            )
        )
        fixtures.write_json(info.state_path, state)
        config_data = fixtures.read_json(info.config_path)
        expected_blockers = sorted(
            finding["id"]
            for review in state["reviews"]
            for finding in review["findings"]
            if finding["status"] == "OPEN"
            and finding["severity"]
            in config_data["quality"]["blocking_severities"]
        )
        self.assertEqual(len(expected_blockers), 2)
        server, _logs, _cfg = self.start_server_for_root(root)
        revision = state_revision(root, info.project_id)
        response = self.request(
            server, "GET", f"/api/projects/{info.project_id}/reviews"
        )
        self.assertEqual(response.status, 200)
        data = self.assert_envelope(
            response, ok=True, revision=revision
        )["data"]
        final = data["gate_summary"]["final"]
        self.assertEqual(final["scope"], "final")
        self.assertEqual(final["round"], current_round)
        self.assertEqual(
            final["dimensions"]["user_acceptance"]["verdict"], "PASS"
        )
        self.assertEqual(final["present_dimensions"], ["user_acceptance"])
        self.assertEqual(final["missing_dimensions"], [])
        self.assertEqual(final["failed_dimensions"], [])
        self.assertEqual(
            [f["id"] for f in final["effective_open_blocking_findings"]],
            expected_blockers,
        )
        self.assertEqual(final["effective_scope"], "global")
        self.assertEqual(final["gate_status"], "FAIL")

        rejected = run_orchctl(
            root,
            info.project_id,
            "project-accept",
            "--summary",
            "Parity blocked acceptance attempt.",
        )
        self.assertNotEqual(rejected.returncode, 0, rejected.stdout + rejected.stderr)
        rejected_payload = self._parse_orchctl_error(rejected)
        self.assertIs(rejected_payload["ok"], False)
        self.assertIn("open blocking findings", rejected_payload["error"])
        for finding_id in expected_blockers:
            self.assertIn(finding_id, rejected_payload["error"])

        for review in state["reviews"]:
            for finding in review["findings"]:
                if (
                    finding.get("status") == "OPEN"
                    and finding.get("severity")
                    in config_data["quality"]["blocking_severities"]
                ):
                    finding["status"] = "RESOLVED"
                    finding["resolution"] = "Resolved in parity fixture."
                    finding["resolved_at"] = "2026-12-30T12:40:00+00:00"
        fixtures.write_json(info.state_path, state)
        clean_response = self.request(
            server, "GET", f"/api/projects/{info.project_id}/reviews"
        )
        clean_data = self.assert_envelope(
            clean_response,
            ok=True,
            revision=state_revision(root, info.project_id),
        )["data"]
        clean_final = clean_data["gate_summary"]["final"]
        self.assertEqual(clean_final["effective_open_blocking_findings"], [])
        self.assertEqual(clean_final["effective_open_blocking_findings_count"], 0)
        self.assertEqual(clean_final["gate_status"], "PASS")


if __name__ == "__main__":
    unittest.main()
