"""Phase 2 API contract conformance and HTTP edge tests (T-019).

The contract tests are deliberately *phase-filtered*: the runtime route
registry is inspected through its ``phase2`` subset so registering Phase 3
routes in W5 leaves these tests green.  Documented Phase 2 routes, methods,
query parameters, limits, status mappings, envelopes, pagination, revision
metadata, cache/ETag/HEAD semantics and HTTP edges are compared against the
authoritative ``docs/dashboard-api.md`` contract and exercised against a real
loopback server started from injected temporary ``data_root``/``static_root``
directories.  No request touches the real repository state or token files.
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
import time
import types
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest import mock

# Restricted test shells may reject `PYTHONDONTWRITEBYTECODE=1 python3 -B`;
# stop this process from writing bytecode for remaining dashboard imports and
# remove only caches created for dashboard modules loaded during this process.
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
    """Remove only bytecode caches for dashboard modules loaded by this process."""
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
    routes as routes_module,
    server as server_module,
)
from dashboard.config import DashboardConfig  # noqa: E402
from dashboard.tests import fixtures  # noqa: E402

FIXED_NOW = datetime(2026, 12, 30, 12, 5, 0, tzinfo=timezone.utc)
FIXED_NOW_ISO = "2026-12-30T12:05:00+00:00"
REPO_ROOT = Path(__file__).resolve().parents[2]
CONTRACT_DOC_PATH = REPO_ROOT / "docs" / "dashboard-api.md"
SHA_REV = object()
SHA_REV_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
ETAG_RE = re.compile(r'^"sha256:[0-9a-f]{64}"$')

DOCUMENTED_FIXED_DOCUMENTS = (
    "IDEA.md",
    "REQUIREMENTS.md",
    "ASSUMPTIONS.md",
    "ARCHITECTURE.md",
    "PLAN.md",
    "WAVES.md",
    "EXECUTION_DAG.md",
    "STATE.md",
    "RECOVERY.md",
    "DECISIONS.md",
    "REVIEWS/index.md",
    "FINAL_ACCEPTANCE.md",
)
QUALITY_DOCUMENT_RE = re.compile(r"^QUALITY/[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.md$")
TASK_DOCUMENT_RE = re.compile(r"^TASKS/[A-Za-z0-9][A-Za-z0-9_-]{0,63}\.md$")

EXPECTED_PROJECT_IDS = [
    "alpha-project",
    "contract-project",
    "corrupt-project",
    "zeta-project",
]


# --------------------------------------------------------------------------- contract doc parsing


_NO_QUERY_CLAUSES = frozenset({"none", "no query params"})
_PATH_ONLY_CLAUSES = frozenset(
    {
        "validated project id",
        "relative asset path under static root",
        "multi-segment allowlisted doc id",
        "validated project id + multi-segment allowlisted doc id",
    }
)
_PATH_PLACEHOLDER_FRAGMENTS = {
    "projectId": "project id",
    "docId": "doc id",
    "assetPath": "asset path",
}


def parse_documented_parameter_cell(path: str, params_cell: str) -> tuple[str, ...]:
    """Parse one documented §4.2 Path/query parameters cell into query names.

    Every clause must be an explicit no-query marker, a documented path-only
    description matching the path placeholders, or a backticked query-parameter
    name clause.  Unrecognized free text fails closed so documentation drift
    cannot silently pass.
    """
    placeholders = tuple(re.findall(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", path))
    clauses = [part.strip() for part in params_cell.split(";") if part.strip()]
    if not clauses:
        raise AssertionError(f"empty documented parameter cell for {path!r}")
    query_params: list[str] = []
    path_clause_text: list[str] = []
    for clause in clauses:
        lowered = clause.lower()
        if lowered in _NO_QUERY_CLAUSES:
            continue
        if lowered in _PATH_ONLY_CLAUSES:
            if re.search(r"`[a-z][a-z0-9_-]*`", clause):
                raise AssertionError(
                    f"path-parameter clause declares a query parameter for {path!r}: {clause!r}"
                )
            path_clause_text.append(lowered)
            continue
        tokens = re.findall(r"`([a-z][a-z0-9_-]*)`", clause)
        if not tokens:
            raise AssertionError(
                f"unrecognized documented parameter clause for {path!r}: {clause!r}"
            )
        for token in tokens:
            if token in placeholders:
                raise AssertionError(
                    f"path placeholder documented as query parameter for {path!r}: {token!r}"
                )
            if token not in query_params:
                query_params.append(token)
    if placeholders:
        if path_clause_text:
            joined = " ".join(path_clause_text)
            for placeholder in placeholders:
                expected_fragment = _PATH_PLACEHOLDER_FRAGMENTS.get(placeholder)
                if expected_fragment is None:
                    raise AssertionError(
                        f"unrecognized path placeholder {placeholder!r} in route {path!r}"
                    )
                if expected_fragment not in joined:
                    raise AssertionError(
                        f"route {path!r} does not document path placeholder {placeholder!r}"
                    )
        elif not query_params:
            raise AssertionError(
                f"route {path!r} has path placeholders but neither a documented "
                "path-parameter clause nor documented query parameters"
            )
    elif path_clause_text:
        raise AssertionError(
            f"route {path!r} documents path parameters but has no path placeholders"
        )
    return tuple(query_params)


def parse_phase2_route_table(doc_text: str) -> list[tuple[str, tuple[str, ...], tuple[str, ...], str]]:
    """Parse the documented Phase 2 route table (§4.2) into structured rows."""
    start = doc_text.index("### 4.2 Phase 2 route table")
    end = doc_text.index("### 4.3", start)
    section = doc_text[start:end]
    rows: list[tuple[str, tuple[str, ...], tuple[str, ...], str]] = []
    for line in section.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) < 5 or cells[0] != "`phase2`":
            continue
        path = cells[1].strip("`")
        methods = tuple(part.strip() for part in cells[2].split(","))
        params_cell = cells[3]
        handler_cell = cells[4]
        query_params = parse_documented_parameter_cell(path, params_cell)
        if handler_cell.startswith("Static"):
            kind = "static"
        elif "SSE stream" in handler_cell:
            kind = "sse"
        else:
            kind = "json"
        rows.append((path, methods, query_params, kind))
    return rows


def inject_documented_query_param(doc_text: str, path: str, param: str) -> str:
    """Return a copy of the doc text adding a query param to one §4.2 row."""
    lines = doc_text.splitlines()
    changed = False
    for index, line in enumerate(lines):
        if not line.startswith("| `phase2` | "):
            continue
        cells = line.split("|")
        if len(cells) < 7 or cells[2].strip() != f"`{path}`":
            continue
        params_cell = cells[4].strip()
        cells[4] = f" {params_cell}; `{param}` "
        lines[index] = "|".join(cells)
        changed = True
        break
    if not changed:
        raise AssertionError(f"documented phase2 row not found for {path!r}")
    return "\n".join(lines) + "\n"


def concrete_route_path(
    pattern: str,
    *,
    project_id: str,
    doc_id: str = "IDEA.md",
    asset_path: str = "assets/app.css",
) -> str:
    substitutions = {
        "projectId": project_id,
        "docId": doc_id,
        "assetPath": asset_path,
    }
    concrete = pattern
    for name, value in substitutions.items():
        concrete = concrete.replace("{" + name + "}", value)
    if "{" in concrete:
        raise AssertionError(f"unresolved documented path placeholder: {pattern!r}")
    return concrete


def config_query_params_for_path(path: str) -> tuple[str, ...]:
    tail = path.rstrip("/").rsplit("/", 1)[-1]
    return tuple(config_module.ALLOWED_QUERY_PARAMS.get(tail, ()))


def parse_doc_phase2_pattern_bullet(doc_text: str) -> tuple[str, ...]:
    start = doc_text.index("- `PHASE2_ROUTE_PATTERNS`:")
    end = doc_text.index("- `PHASE3_ROUTE_PATTERNS`:", start)
    return tuple(re.findall(r"`(/[^`]*)`", doc_text[start:end]))


def parse_doc_inline_tuple(doc_text: str, name: str) -> tuple[str, ...]:
    match = re.search(rf"`{re.escape(name)} = \(([^)]*)\)`", doc_text)
    if match is None:
        raise AssertionError(f"documented constant {name} not found")
    return tuple(re.findall(r'"([^"]+)"', match.group(1)))


def parse_doc_allowed_query_params(doc_text: str) -> dict[str, tuple[str, ...]]:
    start = doc_text.index("- `ALLOWED_QUERY_PARAMS`:")
    end = doc_text.find("\n\n", start)
    section = doc_text[start : end if end != -1 else len(doc_text)]
    result: dict[str, tuple[str, ...]] = {}
    for match in re.finditer(r"`([a-z][a-z0-9_-]*)`\s*→\s*`\(([^)]*)\)`", section):
        result[match.group(1)] = tuple(re.findall(r'"([^"]+)"', match.group(2)))
    if not result:
        raise AssertionError("documented ALLOWED_QUERY_PARAMS not found")
    return result


def parse_doc_constant(doc_text: str, name: str) -> str:
    for line in doc_text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|") or f"`{name}`" not in stripped:
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        for index, cell in enumerate(cells[:-1]):
            if f"`{name}`" in cell:
                match = re.search(r"`([^`]+)`", cells[index + 1])
                if match is not None:
                    return match.group(1)
    raise AssertionError(f"documented constant {name} not found")


# --------------------------------------------------------------------------- response helpers


class Response:
    def __init__(self, status: int, headers: dict[str, str], body: bytes) -> None:
        self.status = status
        self.headers = headers
        self.body = body

    def header(self, name: str) -> str | None:
        return self.headers.get(name.lower())

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))

    def text(self) -> str:
        return self.body.decode("utf-8", "replace")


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


def raw_payload(
    method: str,
    target: str,
    *,
    host: str | None = None,
    origin: str | None = None,
    headers: dict[str, str] | list[tuple[str, str]] | None = None,
    body: bytes = b"",
    version: str = "HTTP/1.1",
) -> bytes:
    lines = [f"{method} {target} {version}"]
    if host is not None:
        lines.append(f"Host: {host}")
    if origin is not None:
        lines.append(f"Origin: {origin}")
    items = headers.items() if isinstance(headers, dict) else (headers or [])
    for name, value in items:
        lines.append(f"{name}: {value}")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body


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


def open_sse_socket(
    port: int,
    payload: bytes,
    *,
    timeout: float = 4.0,
) -> tuple[socket.socket, int, dict[str, str], bytes]:
    sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    sock.sendall(payload)
    sock.settimeout(timeout)
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf += chunk
    head, _sep, rest = buf.partition(b"\r\n\r\n")
    status, headers = parse_head_bytes(head)
    if status == 200:
        while b"\n\n" not in rest:
            chunk = sock.recv(4096)
            if not chunk:
                break
            rest += chunk
    return sock, status, headers, rest


def parse_sse_frame(frame: bytes) -> dict[str, Any]:
    assert frame.endswith(b"\n\n"), repr(frame)
    assert b"\r" not in frame, repr(frame)
    parsed: dict[str, Any] = {"comments": []}
    data_lines: list[str] = []
    for line in frame[:-2].decode("utf-8").split("\n"):
        if line.startswith(":"):
            parsed["comments"].append(line)
            continue
        name, _sep, value = line.partition(":")
        if value.startswith(" "):
            value = value[1:]
        if name == "data":
            data_lines.append(value)
        else:
            parsed[name] = value
    if data_lines:
        parsed["data"] = json.loads("\n".join(data_lines))
    return parsed


def wait_until(predicate: Any, timeout: float = 3.0, interval: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def make_static_root(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    files = {
        "index.html": (
            "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<title>Dashboard</title></head><body><main><h1>Dashboard</h1></main>"
            "</body></html>\n"
        ),
        "assets/app.css": "body{margin:0}\n",
        "assets/module.mjs": "export const value = 7;\n",
        "script.sh": "#!/bin/sh\necho not-served\n",
    }
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    (root / "assets" / "nested").mkdir(parents=True, exist_ok=True)
    return root


def start_test_server(
    data_root: Path,
    static_root: Path,
    *,
    clock: Any = None,
    **kwargs: Any,
) -> tuple[http_module.DashboardHTTPServer, threading.Thread, io.StringIO]:
    config = DashboardConfig(
        data_root=data_root,
        static_root=static_root,
        clock=clock or (lambda: FIXED_NOW),
        port=0,
        host="127.0.0.1",
    )
    kwargs.setdefault("read_timeout", 2.0)
    kwargs.setdefault("write_timeout", 2.0)
    log_stream = kwargs.setdefault("log_stream", io.StringIO())
    server = http_module.create_server(config, **kwargs)
    thread = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.02},
        name=f"phase2-contract-serve-{id(server)}",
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


# --------------------------------------------------------------------------- shared mixin


class Phase2ContractMixin:
    maxDiff = None

    def make_temp_dir(self, prefix: str = "phase2-contract-") -> Path:
        td = tempfile.TemporaryDirectory(prefix=prefix)
        self.addCleanup(td.cleanup)
        return Path(td.name)

    def make_static_temp_root(self, files: dict[str, str | bytes] | None = None) -> Path:
        root = self.make_temp_dir("phase2-contract-static-")
        make_static_root(root)
        if files:
            for rel, content in files.items():
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                if isinstance(content, bytes):
                    path.write_bytes(content)
                else:
                    path.write_text(content, encoding="utf-8")
        return root

    def start_server(
        self,
        data_root: Path,
        static_root: Path | None = None,
        **kwargs: Any,
    ) -> http_module.DashboardHTTPServer:
        static = static_root if static_root is not None else self.make_static_temp_root()
        server, thread, _log = start_test_server(data_root, static, **kwargs)
        self.addCleanup(stop_test_server, server, thread)
        return server

    def request(
        self,
        server: http_module.DashboardHTTPServer,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
        timeout: float = 10.0,
    ) -> Response:
        conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=timeout)
        try:
            conn.request(method, path, body=body, headers=dict(headers or {}))
            resp = conn.getresponse()
            data = resp.read()
            header_map: dict[str, str] = {}
            for name, value in resp.getheaders():
                key = name.lower()
                if key in header_map:
                    header_map[key] = header_map[key] + ", " + value
                else:
                    header_map[key] = value
            return Response(resp.status, header_map, data)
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
        ):
            self.assertIsNone(
                response.header(forbidden), msg=f"forbidden header {forbidden}"
            )
        cors = [
            name for name in response.headers if name.startswith("access-control-")
        ]
        self.assertEqual(cors, [], msg="CORS headers must never be emitted")

    def assert_no_forbidden_text(
        self, payload: bytes | str, values: list[str]
    ) -> None:
        text = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else payload
        for value in values:
            self.assertNotIn(value, text)

    def assert_etag_format(self, etag: str | None) -> str:
        self.assertIsNotNone(etag)
        assert etag is not None
        self.assertIsNotNone(
            ETAG_RE.fullmatch(etag), msg=f"invalid strong ETag format: {etag!r}"
        )
        return etag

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
        data = response.json()
        self.assertEqual(
            set(data.keys()), {"ok", "data", "error", "generated_at", "revision"}
        )
        self.assertIs(data["ok"], ok)
        self.assertEqual(data["generated_at"], FIXED_NOW_ISO)
        if ok:
            self.assertIsNone(data["error"])
            self.assertIsInstance(data["data"], dict)
        else:
            self.assertIsNone(data["data"])
            self.assertIsInstance(data["error"], dict)
            self.assertIsInstance(data["error"].get("code"), str)
            self.assertTrue(data["error"]["code"])
            message = data["error"].get("message")
            self.assertIsInstance(message, str)
            self.assertTrue(message)
            self.assertLessEqual(len(message), 500)
            self.assertNotIn("\n", message)
            self.assertNotIn("\r", message)
        if revision is SHA_REV:
            self.assertIsInstance(data["revision"], str)
            self.assertIsNotNone(SHA_REV_RE.fullmatch(data["revision"]))
        elif revision is not ...:
            self.assertEqual(data["revision"], revision)
        return data

    def assert_json_error(
        self,
        response: Response,
        status: int,
        code: str,
        *,
        revision: Any = ...,
        forbidden: list[str] | None = None,
    ) -> dict[str, Any]:
        self.assertEqual(response.status, status)
        self.assert_security_headers(response)
        self.assertEqual(response.header("cache-control"), "no-store")
        self.assertIsNone(response.header("etag"))
        envelope = self.assert_envelope(response, ok=False, revision=revision)
        self.assertEqual(envelope["error"]["code"], code)
        bad = ["Traceback", 'File "', ".runtime-token", "plugin_token_sha256", "/home/"]
        root = getattr(self, "root", None)
        if isinstance(root, Path):
            bad.append(str(root))
        if forbidden:
            bad.extend(forbidden)
        self.assert_no_forbidden_text(response.body, bad)
        return envelope

    @staticmethod
    def forbidden_body_values(root: Path | None) -> list[str]:
        values = [
            "plugin_token_sha256",
            ".runtime-token",
            "ses_fixture",
            "Traceback",
            "/home/",
        ]
        if root is not None:
            values.append(str(root))
        return values

    def assert_allowed_doc_id(self, doc_id: str) -> None:
        if doc_id in DOCUMENTED_FIXED_DOCUMENTS:
            return
        if QUALITY_DOCUMENT_RE.fullmatch(doc_id):
            return
        if TASK_DOCUMENT_RE.fullmatch(doc_id):
            return
        self.fail(f"document id is not allowlisted: {doc_id!r}")


# --------------------------------------------------------------------------- registry tests


class Phase2ContractRegistryTests(Phase2ContractMixin, unittest.TestCase):
    def _assert_documented_rows_match_runtime(
        self,
        doc_rows: list[tuple[str, tuple[str, ...], tuple[str, ...], str]],
    ) -> None:
        registry = routes_module.build_registry()
        phase2_specs = tuple(
            spec for spec in registry.specs if spec.phase == config_module.PHASE2
        )
        self.assertEqual(len(doc_rows), len(phase2_specs))
        self.assertEqual(tuple(row[0] for row in doc_rows), tuple(spec.pattern for spec in phase2_specs))
        for row, spec in zip(doc_rows, phase2_specs):
            path, methods, query_params, kind = row
            self.assertEqual(spec.pattern, path, msg=f"pattern mismatch for {path}")
            self.assertEqual(spec.methods, methods, msg=f"methods mismatch for {path}")
            self.assertEqual(
                spec.query_params,
                query_params,
                msg=f"documented query params {query_params!r} diverge from runtime {spec.query_params!r} for {path}",
            )
            self.assertEqual(
                query_params,
                config_query_params_for_path(path),
                msg=f"documented query params diverge from config for {path}",
            )
            self.assertEqual(spec.kind, kind, msg=f"kind mismatch for {path}")

    def test_documented_phase2_contract_matches_runtime_registry_subset(self) -> None:
        doc_text = CONTRACT_DOC_PATH.read_text(encoding="utf-8")
        doc_rows = parse_phase2_route_table(doc_text)
        doc_paths = tuple(row[0] for row in doc_rows)
        self.assertEqual(len(doc_rows), 13)
        self.assertEqual(doc_paths, parse_doc_phase2_pattern_bullet(doc_text))
        self.assertEqual(doc_paths, config_module.PHASE2_ROUTE_PATTERNS)
        self.assertEqual(
            parse_doc_inline_tuple(doc_text, "ALLOWED_HTTP_METHODS"),
            config_module.ALLOWED_HTTP_METHODS,
        )
        self.assertEqual(
            parse_doc_inline_tuple(doc_text, "MUTATING_HTTP_METHODS"),
            config_module.MUTATING_HTTP_METHODS,
        )
        self.assertEqual(
            parse_doc_allowed_query_params(doc_text),
            dict(config_module.ALLOWED_QUERY_PARAMS),
        )
        self.assertEqual(config_module.DOCUMENT_QUERY_PARAMS, ())
        self._assert_documented_rows_match_runtime(doc_rows)

        # Documented constants copied from config.py (contract §2).
        self.assertEqual(parse_doc_constant(doc_text, "API_NO_STORE_CACHE_CONTROL"), "no-store")
        self.assertEqual(config_module.API_NO_STORE_CACHE_CONTROL, "no-store")
        self.assertEqual(
            parse_doc_constant(doc_text, "STATIC_CACHE_CONTROL"), "public, max-age=60"
        )
        self.assertEqual(
            config_module.STATIC_CACHE_CONTROL, parse_doc_constant(doc_text, "STATIC_CACHE_CONTROL")
        )
        for name in (
            "ACTIVITY_DEFAULT_LIMIT",
            "ACTIVITY_MAX_LIMIT",
            "DOCUMENT_SIZE_CAP_BYTES",
            "HTTP_MAX_BODY_BYTES",
            "SSE_MAX_CONNECTIONS_PER_PROJECT",
        ):
            documented = parse_doc_constant(doc_text, name)
            self.assertEqual(str(getattr(config_module, name)), documented, name)
        self.assertEqual(
            tuple(DOCUMENTED_FIXED_DOCUMENTS), tuple(config_module.FIXED_PROJECT_DOCUMENTS)
        )

        registry = routes_module.build_registry()
        phase2_specs = tuple(
            spec for spec in registry.specs if spec.phase == config_module.PHASE2
        )
        self.assertEqual(tuple(spec.pattern for spec in phase2_specs), doc_paths)
        self.assertEqual(registry.phase_specs(config_module.PHASE2), phase2_specs)
        self.assertEqual(
            tuple(registry.expected_patterns(config_module.PHASE2)), doc_paths
        )
        self.assertEqual(
            tuple(registry.expected_allowlists[config_module.PHASE2]), doc_paths
        )
        self.assertIn(config_module.PHASE2, tuple(registry.loaded_phases))

        for row, spec in zip(doc_rows, phase2_specs):
            path, methods, query_params, kind = row
            with self.subTest(path=path):
                self.assertEqual(spec.methods, methods)
                self.assertEqual(spec.methods, ("GET", "HEAD"))
                self.assertTrue(callable(spec.handler))
                self.assertTrue(spec.name)
                for method in config_module.MUTATING_HTTP_METHODS:
                    self.assertNotIn(method, spec.methods)

        # No extra/duplicate Phase 2 routes and no non-GET/HEAD methods.
        self.assertEqual(len(phase2_specs), len(doc_paths))
        self.assertEqual(len({spec.pattern for spec in phase2_specs}), len(phase2_specs))
        self.assertEqual(
            {spec.methods for spec in phase2_specs}, {("GET", "HEAD")}
        )
        # Phase 3 specs (when present later) must never leak into Phase 2.
        for spec in registry.specs:
            if spec.phase == config_module.PHASE3:
                self.assertIn(spec.pattern, config_module.PHASE3_ROUTE_PATTERNS)

    def test_parameter_cell_parser_rejects_drift_and_unknown_forms(self) -> None:
        doc_text = CONTRACT_DOC_PATH.read_text(encoding="utf-8")
        baseline_rows = parse_phase2_route_table(doc_text)
        self._assert_documented_rows_match_runtime(baseline_rows)
        drift_paths = (
            "/",
            "/static/{assetPath}",
            "/api/health",
            "/api/projects",
            "/api/projects/{projectId}",
            "/api/projects/{projectId}/documents",
            "/api/projects/{projectId}/documents/{docId}",
            "/api/projects/{projectId}/events",
            "/api/projects/{projectId}/activity",
        )
        for path in drift_paths:
            with self.subTest(doc_drift_path=path):
                mutated = inject_documented_query_param(doc_text, path, "debug")
                mutated_rows = parse_phase2_route_table(mutated)
                with self.assertRaises(AssertionError):
                    self._assert_documented_rows_match_runtime(mutated_rows)
        # The parser fails closed on unparseable free-text parameter clauses
        # and on path-parameter clauses that do not match path placeholders.
        for path, cell in (
            ("/api/health", "none; optional"),
            ("/api/projects/{projectId}", "validated project id; arbitrary"),
            ("/api/projects", "validated project id"),
            ("/api/projects/{projectId}", "none"),
        ):
            with self.subTest(path=path, cell=cell):
                with self.assertRaises(AssertionError):
                    parse_documented_parameter_cell(path, cell)
        # Removing a documented query parameter from the activity row also
        # creates documented-vs-runtime divergence.
        lines = doc_text.splitlines()
        for index, line in enumerate(lines):
            if line.startswith("| `phase2` | `") and "`/api/projects/{projectId}/activity`" in line:
                cells = line.split("|")
                self.assertIn("`type`", cells[4])
                cells[4] = cells[4].replace(", `type` (`^[a-z][a-z0-9_-]{0,63}$`)", "")
                lines[index] = "|".join(cells)
                break
        else:
            self.fail("activity documentation row not found")
        missing_param_rows = parse_phase2_route_table("\n".join(lines) + "\n")
        with self.assertRaises(AssertionError):
            self._assert_documented_rows_match_runtime(missing_param_rows)

    def test_phase2_subset_stays_green_when_phase3_routes_register(self) -> None:
        def register_phase3(registry: routes_module.RouteRegistry) -> None:
            for pattern in config_module.PHASE3_ROUTE_PATTERNS:
                registry.register(
                    routes_module.RouteSpec(
                        phase=config_module.PHASE3,
                        pattern=pattern,
                        methods=("GET", "HEAD"),
                        handler=lambda ctx: {
                            "ok": True,
                            "data": {"pattern": ctx.path},
                            "error": None,
                            "generated_at": FIXED_NOW_ISO,
                            "revision": None,
                        },
                    )
                )

        module = types.ModuleType("dashboard.routes_phase3")
        module.register_phase3_routes = register_phase3
        with mock.patch.dict(sys.modules, {"dashboard.routes_phase3": module}):
            registry = routes_module.build_registry()

        self.assertEqual(
            tuple(registry.loaded_phases), (config_module.PHASE2, config_module.PHASE3)
        )
        doc_rows = parse_phase2_route_table(
            CONTRACT_DOC_PATH.read_text(encoding="utf-8")
        )
        phase2_specs = tuple(
            spec for spec in registry.specs if spec.phase == config_module.PHASE2
        )
        self.assertEqual(
            tuple(spec.pattern for spec in phase2_specs),
            tuple(row[0] for row in doc_rows),
        )
        self.assertEqual(
            tuple(registry.expected_patterns(config_module.PHASE2)),
            tuple(row[0] for row in doc_rows),
        )
        phase3_specs = tuple(
            spec for spec in registry.specs if spec.phase == config_module.PHASE3
        )
        self.assertEqual(
            tuple(spec.pattern for spec in phase3_specs),
            tuple(config_module.PHASE3_ROUTE_PATTERNS),
        )
        spec, params = registry.match("/api/projects/demo/reviews")
        self.assertIsNotNone(spec)
        assert spec is not None
        self.assertEqual(spec.phase, config_module.PHASE3)
        self.assertEqual(params, {"projectId": "demo"})

    def test_registry_rejects_extra_phase2_route_and_non_get_head_method(self) -> None:
        registry = routes_module.RouteRegistry()
        for spec in routes_module.ROUTE_SPECS:
            registry.register(spec)
        with self.assertRaises(routes_module.RouteRegistryError):
            registry.register(
                routes_module.RouteSpec(
                    phase=config_module.PHASE2,
                    pattern="/api/extra-phase2-route",
                    handler=lambda ctx: {},
                )
            )
        with self.assertRaises(routes_module.RouteRegistryError):
            registry.register(
                routes_module.RouteSpec(
                    phase=config_module.PHASE2,
                    pattern="/api/health",
                    handler=lambda ctx: {},
                )
            )
        with self.assertRaises(routes_module.RouteRegistryError):
            registry.register(
                routes_module.RouteSpec(
                    phase=config_module.PHASE2,
                    pattern="/api/health",
                    methods=("POST",),
                    handler=lambda ctx: {},
                )
            )


# --------------------------------------------------------------------------- HTTP contract tests


class Phase2ContractHttpTests(Phase2ContractMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._tmp_data = tempfile.TemporaryDirectory(prefix="phase2-contract-data-")
        cls.addClassCleanup(cls._tmp_data.cleanup)
        cls.root = Path(cls._tmp_data.name)
        cls.project_id = "contract-project"
        cls.info = fixtures.build_healthy_root(
            cls.root,
            cls.project_id,
            task_count=5,
            wave_count=1,
            event_count=150,
        )
        engine = fixtures.EngineInfo(
            root=cls.root,
            token=cls.info.token,
            token_sha256=cls.info.token_sha256,
            plugin_sha256=cls.info.plugin_sha256,
            agent_count=29,
        )
        for pid in ("alpha-project", "zeta-project"):
            fixtures.add_project(
                cls.root,
                pid,
                task_count=3,
                wave_count=1,
                event_count=10,
                engine=engine,
            )
        corrupt = cls.root / ".autonomous" / "projects" / "corrupt-project"
        corrupt.mkdir(parents=True, exist_ok=True)
        (corrupt / "state.json").write_text("{not valid json\n", encoding="utf-8")
        quality_doc = (
            cls.root
            / ".autonomous"
            / "projects"
            / cls.project_id
            / "QUALITY"
            / "contract-check.md"
        )
        quality_doc.parent.mkdir(parents=True, exist_ok=True)
        quality_doc.write_text(
            "# Contract check\n\nMulti-segment QUALITY document for route tests.\n",
            encoding="utf-8",
        )
        cls._tmp_static = tempfile.TemporaryDirectory(prefix="phase2-contract-static-")
        cls.addClassCleanup(cls._tmp_static.cleanup)
        cls.static_root = make_static_root(Path(cls._tmp_static.name))
        cls.server, cls._serve_thread, cls.log_stream = start_test_server(
            cls.root, cls.static_root
        )
        cls.addClassCleanup(stop_test_server, cls.server, cls._serve_thread)

    # -- payload validators -------------------------------------------------

    def _validate_health_payload(self, data: dict[str, Any]) -> None:
        self.assertEqual(
            set(data.keys()),
            {
                "service",
                "read_only",
                "version",
                "api_version",
                "loopback_only",
                "project_count",
                "route_phases",
            },
        )
        self.assertEqual(data["service"], "dashboard")
        self.assertIs(data["read_only"], True)
        self.assertEqual(data["version"], config_module.DASHBOARD_VERSION)
        self.assertEqual(data["api_version"], config_module.API_VERSION)
        self.assertIs(data["loopback_only"], True)
        self.assertEqual(data["project_count"], len(EXPECTED_PROJECT_IDS))
        self.assertEqual(data["route_phases"], list(self.server.registry.loaded_phases))
        self.assertIn("phase2", data["route_phases"])

    def _validate_projects_payload(self, data: dict[str, Any]) -> None:
        self.assertEqual(
            set(data.keys()),
            {"projects", "count", "empty", "empty_message", "lightweight_note"},
        )
        self.assertEqual(
            data["lightweight_note"],
            "Overview indicators are derived from canonical state without spawning orchctl validate; "
            "use /api/projects/{projectId}/health for authoritative validation output.",
        )
        self.assertEqual(data["count"], len(data["projects"]))
        self.assertEqual(data["count"], len(EXPECTED_PROJECT_IDS))
        self.assertIs(data["empty"], False)
        self.assertIsNone(data["empty_message"])
        ids = [entry["project_id"] for entry in data["projects"]]
        self.assertEqual(ids, EXPECTED_PROJECT_IDS)
        self.assertEqual(ids, sorted(ids))
        entry_fields = {
            "project_id",
            "degraded",
            "error_code",
            "error_message",
            "revision",
            "title",
            "idea_summary",
            "stage",
            "profile",
            "plan_version",
            "approved_plan_version",
            "current_wave",
            "created_at",
            "updated_at",
            "task_count",
            "wave_count",
            "counts",
            "readiness",
            "model_lock",
        }
        count_fields = {
            "tasks",
            "tasks_pending",
            "tasks_in_progress",
            "tasks_completed",
            "tasks_failed",
            "tasks_blocked",
            "waves",
            "waves_pending",
            "waves_in_progress",
            "waves_accepted",
            "reviews",
            "findings",
        }
        readiness_fields = {
            "lightweight",
            "source",
            "health",
            "open_blockers",
            "pending_approvals",
            "open_blocking_findings",
            "open_model_violations",
            "model_consistency_overall",
            "freshness_counts",
        }
        freshness_states = {
            "ACTIVE",
            "WAITING",
            "IDLE",
            "COMPLETED",
            "FAILED",
            "BLOCKED",
            "REVIEWING",
            "STALE",
            "UNKNOWN",
        }
        for entry in data["projects"]:
            self.assertEqual(set(entry.keys()), entry_fields)
            self.assertEqual(set(entry["counts"].keys()), count_fields)
            self.assertEqual(set(entry["readiness"].keys()), readiness_fields)
            self.assertEqual(
                set(entry["readiness"]["freshness_counts"].keys()), freshness_states
            )
            self.assertEqual(
                set(entry["model_lock"].keys()),
                {"model_id", "version", "runtime_enforcement"},
            )
            if entry["project_id"] == "corrupt-project":
                self.assertIs(entry["degraded"], True)
                self.assertIsNone(entry["revision"])
                self.assertEqual(entry["error_code"], "corrupt_state")
                self.assertTrue(entry["error_message"])
                self.assertEqual(entry["readiness"]["health"], "DEGRADED")
                self.assertEqual(entry["task_count"], 0)
                self.assertEqual(entry["wave_count"], 0)
            else:
                self.assertIs(entry["degraded"], False)
                self.assertIsNone(entry["error_code"])
                self.assertIsNone(entry["error_message"])
                self.assertIsNotNone(SHA_REV_RE.fullmatch(entry["revision"]))
                self.assertIn(entry["readiness"]["health"], ("OK", "ATTENTION", "BLOCKED"))
                self.assertEqual(entry["task_count"], entry["counts"]["tasks"])
                self.assertEqual(entry["wave_count"], entry["counts"]["waves"])
                self.assertIs(entry["readiness"]["lightweight"], True)
                self.assertEqual(entry["readiness"]["source"], "state.json-only")

    def _validate_project_payload(self, data: dict[str, Any]) -> None:
        self.assertEqual(set(data.keys()), set(config_module.PROJECT_DETAIL_FIELDS))
        self.assertEqual(data["project_id"], self.project_id)
        self.assertEqual(
            set(data["tasks"].keys()), {"total", "by_status", "freshness"}
        )
        self.assertEqual(
            set(data["tasks"]["by_status"].keys()),
            {"PENDING", "IN_PROGRESS", "COMPLETED", "FAILED", "BLOCKED"},
        )
        self.assertEqual(
            set(data["tasks"]["freshness"].keys()),
            {
                "ACTIVE",
                "WAITING",
                "IDLE",
                "COMPLETED",
                "FAILED",
                "BLOCKED",
                "REVIEWING",
                "STALE",
                "UNKNOWN",
            },
        )
        self.assertEqual(data["tasks"]["total"], sum(data["tasks"]["by_status"].values()))
        self.assertEqual(set(data["waves"].keys()), {"total", "by_status", "current"})
        self.assertEqual(
            set(data["waves"]["by_status"].keys()),
            {"PENDING", "IN_PROGRESS", "ACCEPTED"},
        )
        self.assertEqual(data["waves"]["total"], sum(data["waves"]["by_status"].values()))
        self.assertEqual(
            set(data["metrics"].keys()),
            {
                "tasks_completed",
                "tasks_failed",
                "retries",
                "reviews",
                "findings_total",
                "blocking_findings_resolved",
            },
        )
        self.assertEqual(
            set(data["model_lock"].keys()),
            {
                "model_id",
                "provider_id",
                "model",
                "variant",
                "version",
                "source",
                "created_at",
                "plugin_sha256",
                "runtime_enforcement",
                "migration_count",
                "consistency_overall",
                "consistency_pass",
                "runtime_coverage",
                "open_violations",
            },
        )
        self.assertEqual(
            data["blockers"], sorted(data["blockers"], key=lambda item: item["id"])
        )
        self.assertEqual(
            data["approvals"], sorted(data["approvals"], key=lambda item: item["id"])
        )
        self.assertEqual(
            data["decisions"], sorted(data["decisions"], key=lambda item: item["id"])
        )
        self.assertEqual(set(data["failures"].keys()), {"count", "items"})
        self.assertLessEqual(len(data["failures"]["items"]), 20)
        self.assertEqual(
            data["failures"]["items"],
            sorted(
                data["failures"]["items"],
                key=lambda item: (str(item.get("at") or ""), str(item.get("id") or "")),
                reverse=True,
            ),
        )
        for item in data["failures"]["items"]:
            self.assertEqual(
                set(item.keys()),
                {"id", "task_id", "type", "reason", "attempt", "at"},
            )
        self.assertIsInstance(data["open_blocking_findings"], int)
        self.assertIsInstance(data["next_actions"], list)

    def _validate_health_endpoint_payload(self, data: dict[str, Any]) -> None:
        self.assertEqual(
            set(data.keys()),
            {
                "project_id",
                "status",
                "degraded",
                "validation",
                "model_lock",
                "model_consistency",
                "open_blockers",
                "pending_approvals",
                "open_blocking_findings",
                "freshness",
                "next_actions",
                "engine",
                "limitations",
            },
        )
        self.assertEqual(data["project_id"], self.project_id)
        self.assertIsInstance(data["degraded"], bool)
        self.assertIn(data["status"], ("OK", "DEGRADED"))
        self.assertEqual(data["degraded"], data["status"] == "DEGRADED")
        self.assertEqual(
            set(data["validation"].keys()), {"ok", "errors", "warnings", "counts"}
        )
        self.assertEqual(
            set(data["validation"]["counts"].keys()), {"errors", "warnings"}
        )
        self.assertEqual(
            set(data["model_lock"].keys()),
            {"model_id", "version", "runtime_enforcement", "migrations"},
        )
        self.assertIn("overall", data["model_consistency"])
        self.assertIn("pass", data["model_consistency"])
        self.assertIn("limitations", data["model_consistency"])
        for key in ("open_blockers", "pending_approvals", "open_blocking_findings"):
            self.assertEqual(set(data[key].keys()), {"count", "items"})
            self.assertEqual(data[key]["count"], len(data[key]["items"]))
        self.assertEqual(
            set(data["freshness"].keys()),
            {"evaluated_at", "thresholds", "total_tasks", "counts"},
        )
        self.assertEqual(
            set(data["freshness"]["counts"].keys()),
            {
                "ACTIVE",
                "WAITING",
                "IDLE",
                "COMPLETED",
                "FAILED",
                "BLOCKED",
                "REVIEWING",
                "STALE",
                "UNKNOWN",
            },
        )
        self.assertEqual(
            set(data["engine"].keys()),
            {
                "cached_at",
                "fingerprint",
                "revision",
                "refreshing",
                "cache_status",
                "cache_ttl_seconds",
                "debounce_seconds",
                "combined_deadline_seconds",
                "semaphore_max",
            },
        )
        self.assertIsNotNone(SHA_REV_RE.fullmatch(data["engine"]["revision"]))
        self.assertTrue(data["limitations"])

    def _validate_model_lock_payload(self, data: dict[str, Any]) -> None:
        self.assertEqual(
            set(data.keys()),
            {
                "project_id",
                "status",
                "degraded",
                "degraded_reason",
                "model_id",
                "provider_id",
                "model",
                "variant",
                "version",
                "source",
                "created_at",
                "plugin_sha256",
                "runtime_enforcement",
                "migrations",
                "consistency",
                "violations",
                "delegation_checks",
                "limitations",
            },
        )
        self.assertEqual(data["project_id"], self.project_id)
        self.assertEqual(data["status"], "OK")
        self.assertIs(data["degraded"], False)
        self.assertIsNone(data["degraded_reason"])
        self.assertIsInstance(data["plugin_sha256"], str)
        self.assertIsNotNone(re.fullmatch(r"[0-9a-f]{64}", data["plugin_sha256"]))
        self.assertEqual(
            set(data["violations"].keys()),
            {"open", "historical", "open_count", "historical_count"},
        )
        self.assertEqual(
            data["violations"]["open_count"], len(data["violations"]["open"])
        )
        self.assertEqual(
            data["violations"]["historical_count"],
            len(data["violations"]["historical"]),
        )
        self.assertEqual(
            data["violations"]["open"],
            sorted(
                data["violations"]["open"],
                key=lambda item: (str(item.get("at") or ""), str(item.get("id") or "")),
            ),
        )
        self.assertEqual(
            data["violations"]["historical"],
            sorted(
                data["violations"]["historical"],
                key=lambda item: (str(item.get("at") or ""), str(item.get("id") or "")),
            ),
        )
        self.assertIsInstance(data["consistency"], dict)
        self.assertIn("overall", data["consistency"])
        self.assertIn("pass", data["consistency"])
        self.assertIsInstance(data["delegation_checks"], list)
        self.assertTrue(data["limitations"])

    def _validate_agents_payload(self, data: dict[str, Any]) -> None:
        self.assertEqual(
            set(data.keys()), {"project_id", "catalog", "agent_count", "agents"}
        )
        self.assertEqual(data["project_id"], self.project_id)
        self.assertEqual(
            set(data["catalog"].keys()),
            {"schema_version", "primary", "agent_count"},
        )
        self.assertEqual(data["catalog"]["schema_version"], "1.0")
        self.assertEqual(data["catalog"]["primary"], "autonomous-orchestrator")
        self.assertEqual(data["catalog"]["agent_count"], len(data["agents"]))
        self.assertEqual(data["agent_count"], len(data["agents"]))
        self.assertEqual(data["agent_count"], 29)
        ids = [agent["id"] for agent in data["agents"]]
        self.assertEqual(ids, sorted(ids))
        catalog = json.loads(
            (REPO_ROOT / "orchestration" / "agent-catalog.json").read_text(
                encoding="utf-8"
            )
        )["agents"]
        self.assertEqual(set(ids), set(catalog.keys()))
        agent_fields = {
            "id",
            "kind",
            "role",
            "specialty",
            "dimension",
            "allowed_delegates",
            "usage",
        }
        usage_fields = {
            "profile_tasks",
            "assigned_tasks",
            "assignment_overrides",
            "reviews",
            "planner_roles",
            "delegation_checks",
            "runtime_observations",
            "verification_levels",
            "activity_count",
        }
        for agent in data["agents"]:
            self.assertEqual(set(agent.keys()), agent_fields)
            entry = catalog[agent["id"]]
            self.assertEqual(agent["kind"], entry.get("kind"))
            self.assertEqual(agent["role"], entry.get("role"))
            self.assertEqual(agent["specialty"], entry.get("specialty"))
            self.assertEqual(agent["dimension"], entry.get("dimension"))
            self.assertEqual(
                agent["allowed_delegates"], list(entry.get("can_delegate") or [])
            )
            self.assertEqual(set(agent["usage"].keys()), usage_fields)
            self.assertEqual(
                set(agent["usage"]["verification_levels"].keys()),
                {"CONFIGURATION_VERIFIED", "VERIFIED", "UNVERIFIED", "MISMATCH"},
            )
            self.assertIsInstance(agent["usage"]["activity_count"], int)
            for task in agent["usage"]["profile_tasks"]:
                self.assertEqual(
                    set(task.keys()),
                    {
                        "task_id",
                        "title",
                        "wave",
                        "status",
                        "freshness",
                        "agent_profile",
                        "assigned_agent",
                        "assignment_override",
                        "model_verification",
                        "attempts",
                    },
                )
                self.assertEqual(
                    set(task["freshness"].keys()),
                    {"state", "reason", "evidence_at", "thresholds"},
                )

    def _validate_delegations_payload(self, data: dict[str, Any]) -> None:
        self.assertEqual(
            set(data.keys()),
            {
                "project_id",
                "delegations",
                "tree",
                "count",
                "note",
                "authoritative_source",
            },
        )
        self.assertEqual(data["project_id"], self.project_id)
        self.assertEqual(data["count"], len(data["delegations"]))
        self.assertEqual(
            data["note"],
            "Session parentage is protocol-recorded evidence from canonical state; "
            "session labels are opaque redacted labels and are not reversible.",
        )
        self.assertEqual(
            data["authoritative_source"],
            "state.json project.model_lock.delegation_checks",
        )
        delegations = data["delegations"]
        self.assertEqual(
            delegations,
            sorted(
                delegations,
                key=lambda item: (str(item.get("at") or ""), str(item.get("id") or "")),
            ),
        )
        delegation_fields = {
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
        }
        for item in delegations:
            self.assertEqual(set(item.keys()), delegation_fields)
            for key in ("parent_session", "child_session"):
                value = item[key]
                self.assertIn(value, (None, "", "ses_<redacted>", "<redacted-session>"))
        tree_node_fields = {
            "session",
            "delegation_depth",
            "first_seen_at",
            "children",
            "check_ids",
        }

        def check_node(node: dict[str, Any]) -> None:
            self.assertEqual(set(node.keys()), tree_node_fields)
            for child in node["children"]:
                check_node(child)

        for node in data["tree"]:
            check_node(node)

    def _validate_activity_payload(self, data: dict[str, Any]) -> None:
        self.assertEqual(
            set(data.keys()),
            {
                "project_id",
                "events",
                "count",
                "limit",
                "before",
                "next_before",
                "has_more",
                "total_history",
                "order",
            },
        )
        self.assertEqual(data["project_id"], self.project_id)
        self.assertEqual(data["order"], "newest_first")
        self.assertEqual(data["count"], len(data["events"]))
        self.assertLessEqual(data["count"], data["limit"])
        self.assertGreaterEqual(data["limit"], 1)
        self.assertLessEqual(data["limit"], config_module.ACTIVITY_MAX_LIMIT)
        ordinals = [event["ordinal"] for event in data["events"]]
        self.assertEqual(ordinals, sorted(ordinals, reverse=True))
        self.assertEqual(len(ordinals), len(set(ordinals)))
        for event in data["events"]:
            self.assertEqual(
                set(event.keys()), {"at", "event", "details", "cursor", "ordinal"}
            )
            self.assertEqual(event["cursor"], f"h:{event['ordinal']}")
            self.assertIsInstance(event["details"], dict)
            self.assertIsInstance(event["ordinal"], int)
        if data["events"]:
            expected_next = data["events"][-1]["cursor"] if data["has_more"] else None
            self.assertEqual(data["next_before"], expected_next)
        else:
            self.assertIsNone(data["next_before"])
            self.assertFalse(data["has_more"])

    def _validate_documents_payload(self, data: dict[str, Any]) -> None:
        self.assertEqual(
            set(data.keys()),
            {"project_id", "documents", "count", "empty", "empty_message"},
        )
        self.assertEqual(data["project_id"], self.project_id)
        self.assertEqual(data["count"], len(data["documents"]))
        self.assertEqual(data["empty"], data["count"] == 0)
        doc_ids = [entry["doc_id"] for entry in data["documents"]]
        self.assertEqual(doc_ids, sorted(doc_ids))
        for entry in data["documents"]:
            self.assertEqual(
                set(entry.keys()),
                {
                    "doc_id",
                    "content_type",
                    "size_bytes",
                    "sha256",
                    "derived",
                    "authoritative",
                },
            )
            self.assert_allowed_doc_id(entry["doc_id"])
            self.assertNotIn("state.json", entry["doc_id"])
            self.assertEqual(entry["content_type"], "text/markdown; charset=utf-8")
            self.assertIsInstance(entry["size_bytes"], int)
            self.assertGreaterEqual(entry["size_bytes"], 0)
            self.assertIsNotNone(re.fullmatch(r"[0-9a-f]{64}", entry["sha256"]))
            self.assertIs(entry["derived"], True)
            self.assertIs(entry["authoritative"], False)

    def _validate_document_payload(
        self,
        data: dict[str, Any],
        expected_doc_id: str,
        *,
        expected_project_id: str | None = None,
    ) -> None:
        self.assertEqual(
            set(data.keys()),
            {
                "project_id",
                "doc_id",
                "content_type",
                "content",
                "size_bytes",
                "sha256",
                "derived",
                "authoritative",
                "derived_label",
            },
        )
        self.assertEqual(
            data["project_id"], expected_project_id or self.project_id
        )
        self.assertEqual(data["doc_id"], expected_doc_id)
        self.assertEqual(data["content_type"], "text/markdown; charset=utf-8")
        self.assertIsInstance(data["content"], str)
        self.assertIsInstance(data["size_bytes"], int)
        self.assertIsNotNone(re.fullmatch(r"[0-9a-f]{64}", data["sha256"]))
        self.assertIs(data["derived"], True)
        self.assertIs(data["authoritative"], False)
        self.assertEqual(
            data["derived_label"],
            "Derived Markdown view generated by orchctl; canonical state.json and "
            "structured endpoints remain authoritative.",
        )

    # -- Phase 2 route coverage --------------------------------------------

    def test_every_phase2_json_route_get_head_envelope_cache_etag_and_304(self) -> None:
        pid = self.project_id
        api_paths: list[tuple[str, str]] = [
            ("/api/health", "health"),
            ("/api/projects", "projects"),
            (f"/api/projects/{pid}", "project"),
            (f"/api/projects/{pid}/health", "health_endpoint"),
            (f"/api/projects/{pid}/model-lock", "model_lock"),
            (f"/api/projects/{pid}/agents", "agents"),
            (f"/api/projects/{pid}/delegations", "delegations"),
            (f"/api/projects/{pid}/activity", "activity"),
            (f"/api/projects/{pid}/documents", "documents"),
            (f"/api/projects/{pid}/documents/IDEA.md", "document"),
        ]
        forbidden = self.forbidden_body_values(self.root)
        for path, kind in api_paths:
            with self.subTest(path=path):
                response = self.request(self.server, "GET", path)
                self.assertEqual(response.status, 200)
                self.assert_security_headers(response)
                self.assertEqual(response.header("cache-control"), "no-store")
                self.assertIsNone(response.header("vary"))
                etag = self.assert_etag_format(response.header("etag"))
                expected_revision = (
                    None if kind in ("health", "projects") else SHA_REV
                )
                envelope = self.assert_envelope(
                    response, ok=True, revision=expected_revision
                )
                payload = envelope["data"]
                if kind == "health":
                    self._validate_health_payload(payload)
                elif kind == "projects":
                    self._validate_projects_payload(payload)
                elif kind == "project":
                    self._validate_project_payload(payload)
                elif kind == "health_endpoint":
                    self._validate_health_endpoint_payload(payload)
                elif kind == "model_lock":
                    self._validate_model_lock_payload(payload)
                elif kind == "agents":
                    self._validate_agents_payload(payload)
                elif kind == "delegations":
                    self._validate_delegations_payload(payload)
                elif kind == "activity":
                    self._validate_activity_payload(payload)
                elif kind == "documents":
                    self._validate_documents_payload(payload)
                elif kind == "document":
                    self._validate_document_payload(payload, "IDEA.md")
                self.assert_no_forbidden_text(response.body, forbidden)

                head = self.request(self.server, "HEAD", path)
                self.assertEqual(head.status, 200)
                self.assertEqual(head.body, b"")
                self.assert_security_headers(head)
                self.assertEqual(head.header("content-type"), response.header("content-type"))
                self.assertEqual(head.header("cache-control"), "no-store")
                self.assertEqual(head.header("etag"), etag)
                self.assertEqual(head.header("content-length"), str(len(response.body)))
                self.assertIsNone(head.header("vary"))

                not_modified = self.request(
                    self.server, "GET", path, headers={"If-None-Match": etag}
                )
                self.assertEqual(not_modified.status, 304)
                self.assertEqual(not_modified.body, b"")
                self.assert_security_headers(not_modified)
                self.assertEqual(
                    not_modified.header("content-type"), response.header("content-type")
                )
                self.assertEqual(not_modified.header("cache-control"), "no-store")
                self.assertEqual(not_modified.header("etag"), etag)
                self.assertIsNone(not_modified.header("content-length"))
                self.assertIsNone(not_modified.header("vary"))

                head_not_modified = self.request(
                    self.server, "HEAD", path, headers={"If-None-Match": etag}
                )
                self.assertEqual(head_not_modified.status, 304)
                self.assertEqual(head_not_modified.body, b"")
                self.assertEqual(head_not_modified.header("etag"), etag)
                self.assertIsNone(head_not_modified.header("content-length"))

        # Strong comparison rules: '*' matches, weak comparison does not.
        health = self.request(self.server, "GET", "/api/health")
        health_etag = self.assert_etag_format(health.header("etag"))
        star = self.request(
            self.server, "GET", "/api/health", headers={"If-None-Match": "*"}
        )
        self.assertEqual(star.status, 304)
        self.assertEqual(star.body, b"")
        weak = self.request(
            self.server,
            "GET",
            "/api/health",
            headers={"If-None-Match": "W/" + health_etag},
        )
        self.assertEqual(weak.status, 200)
        self.assertEqual(weak.header("etag"), health_etag)
        self.assertEqual(weak.body, health.body)

    def test_static_routes_cache_mime_etag_304_head_and_never_stale(self) -> None:
        forbidden = self.forbidden_body_values(self.root)
        for path, content_type in (
            ("/", "text/html; charset=utf-8"),
            ("/static/assets/app.css", "text/css; charset=utf-8"),
            ("/static/assets/module.mjs", "text/javascript; charset=utf-8"),
        ):
            with self.subTest(path=path):
                response = self.request(self.server, "GET", path)
                self.assertEqual(response.status, 200)
                self.assert_security_headers(response)
                self.assertEqual(response.header("content-type"), content_type)
                self.assertEqual(
                    response.header("cache-control"),
                    config_module.STATIC_CACHE_CONTROL,
                )
                self.assertNotIn("no-store", response.header("cache-control") or "")
                etag = self.assert_etag_format(response.header("etag"))
                self.assert_no_forbidden_text(response.body, forbidden)
                head = self.request(self.server, "HEAD", path)
                self.assertEqual(head.status, 200)
                self.assertEqual(head.body, b"")
                self.assert_security_headers(head)
                self.assertEqual(head.header("content-type"), content_type)
                self.assertEqual(
                    head.header("cache-control"), config_module.STATIC_CACHE_CONTROL
                )
                self.assertEqual(head.header("etag"), etag)
                self.assertEqual(head.header("content-length"), str(len(response.body)))
                not_modified = self.request(
                    self.server, "GET", path, headers={"If-None-Match": etag}
                )
                self.assertEqual(not_modified.status, 304)
                self.assertEqual(not_modified.body, b"")
                self.assert_security_headers(not_modified)
                self.assertEqual(
                    not_modified.header("cache-control"),
                    config_module.STATIC_CACHE_CONTROL,
                )
                self.assertEqual(not_modified.header("etag"), etag)
                self.assertIsNone(not_modified.header("content-length"))

        module_path = self.static_root / "assets" / "module.mjs"
        original = module_path.read_bytes()
        old = self.request(self.server, "GET", "/static/assets/module.mjs")
        old_etag = self.assert_etag_format(old.header("etag"))
        try:
            module_path.write_text("export const value = 99;\n", encoding="utf-8")
            fresh = self.request(
                self.server,
                "GET",
                "/static/assets/module.mjs",
                headers={"If-None-Match": old_etag},
            )
            self.assertEqual(fresh.status, 200)
            self.assertNotEqual(fresh.header("etag"), old_etag)
            self.assertIn(b"99", fresh.body)
        finally:
            module_path.write_bytes(original)

        # Missing asset, directory, and disallowed extension -> 404 JSON error.
        for path in (
            "/static/missing.css",
            "/static/assets/nested/",
            "/static/assets/nested",
            "/static/script.sh",
        ):
            with self.subTest(not_found=path):
                response = self.request(self.server, "GET", path)
                self.assert_json_error(response, 404, "not_found", revision=None)

        # Static traversal/encoding/NUL/backslash/duplicate slash rejected as 400.
        host = f"127.0.0.1:{self.server.port}"
        raw_cases = [
            ("/static/../index.html", "path_traversal"),
            ("/static/%2e%2e/index.html", "encoded_path"),
            ("/static/a\\b.css", "backslash_path"),
            ("/static//index.html", "duplicate_slash"),
        ]
        for target, expected_code in raw_cases:
            with self.subTest(target=target):
                response = parse_raw_response(
                    raw_exchange(
                        self.server.port,
                        f"GET {target} HTTP/1.1\r\nHost: {host}\r\n\r\n".encode(
                            "latin-1"
                        ),
                    )
                )
                self.assert_json_error(response, 400, expected_code, revision=None)

        # API cache policy is never weakened by static cache policy.
        api = self.request(self.server, "GET", "/api/health")
        self.assertEqual(api.header("cache-control"), "no-store")
        self.assertNotIn("public", api.header("cache-control") or "")

    def test_activity_pagination_limits_order_and_no_duplicates_or_gaps(self) -> None:
        base = f"/api/projects/{self.project_id}/activity"
        first = self.request(self.server, "GET", base)
        self.assertEqual(first.status, 200)
        self.assert_security_headers(first)
        self.assertEqual(first.header("cache-control"), "no-store")
        self.assert_etag_format(first.header("etag"))
        env = self.assert_envelope(first, ok=True, revision=SHA_REV)
        self._validate_activity_payload(env["data"])
        total = env["data"]["total_history"]
        self.assertGreater(total, 100)
        self.assertEqual(env["data"]["limit"], config_module.ACTIVITY_DEFAULT_LIMIT)
        self.assertEqual(env["data"]["count"], config_module.ACTIVITY_DEFAULT_LIMIT)
        self.assertIs(env["data"]["has_more"], True)
        self.assertIsNone(env["data"]["before"])
        self.assertEqual(env["data"]["next_before"], env["data"]["events"][-1]["cursor"])
        self.assert_no_forbidden_text(
            first.body, self.forbidden_body_values(self.root)
        )

        # A page size that does not divide total_history must yield every ordinal
        # exactly once, strictly descending, with no duplicates or gaps.
        collected: list[int] = []
        before: str | None = None
        page_count = 0
        while True:
            path = base + "?limit=37" + (f"&before={before}" if before else "")
            response = self.request(self.server, "GET", path)
            self.assertEqual(response.status, 200)
            self.assert_security_headers(response)
            self.assertEqual(response.header("cache-control"), "no-store")
            data = self.assert_envelope(response, ok=True, revision=SHA_REV)["data"]
            self._validate_activity_payload(data)
            self.assertEqual(data["limit"], 37)
            self.assertEqual(data["before"], before)
            ordinals = [event["ordinal"] for event in data["events"]]
            collected.extend(ordinals)
            page_count += 1
            self.assertLess(page_count, 20)
            if not data["has_more"]:
                self.assertIsNone(data["next_before"])
                break
            before = data["next_before"]
            self.assertIsNotNone(before)
        self.assertEqual(collected, sorted(collected, reverse=True))
        self.assertEqual(len(collected), len(set(collected)))
        self.assertEqual(set(collected), set(range(total)))
        self.assertEqual(len(collected), total)

        # Type filter + pagination preserves total_history but paginates matches.
        all_typed = self.request(
            self.server, "GET", f"{base}?type=task_assigned&limit=500"
        )
        self.assertEqual(all_typed.status, 200)
        typed_data = self.assert_envelope(
            all_typed, ok=True, revision=SHA_REV
        )["data"]
        self._validate_activity_payload(typed_data)
        self.assertEqual(typed_data["limit"], 500)
        self.assertEqual(typed_data["total_history"], total)
        self.assertTrue(all(e["event"] == "task_assigned" for e in typed_data["events"]))
        typed_ordinals = [e["ordinal"] for e in typed_data["events"]]
        if typed_ordinals:
            typed_paged: list[int] = []
            cursor: str | None = None
            for _ in range(20):
                query = "limit=2&type=task_assigned" + (
                    f"&before={cursor}" if cursor else ""
                )
                resp = self.request(self.server, "GET", f"{base}?{query}")
                self.assertEqual(resp.status, 200)
                data = self.assert_envelope(resp, ok=True, revision=SHA_REV)["data"]
                self._validate_activity_payload(data)
                self.assertEqual(data["limit"], 2)
                self.assertTrue(all(e["event"] == "task_assigned" for e in data["events"]))
                typed_paged.extend(e["ordinal"] for e in data["events"])
                if not data["has_more"]:
                    break
                cursor = data["next_before"]
            self.assertEqual(typed_paged, typed_ordinals)

        unknown_type = self.request(
            self.server, "GET", f"{base}?type=nonexistent_contract_type"
        )
        self.assertEqual(unknown_type.status, 200)
        data = self.assert_envelope(unknown_type, ok=True, revision=SHA_REV)["data"]
        self._validate_activity_payload(data)
        self.assertEqual(data["events"], [])
        self.assertEqual(data["count"], 0)
        self.assertFalse(data["has_more"])
        self.assertIsNone(data["next_before"])
        self.assertEqual(data["total_history"], total)

        zero_cursor = self.request(self.server, "GET", f"{base}?before=h:0")
        self.assertEqual(zero_cursor.status, 200)
        data = self.assert_envelope(zero_cursor, ok=True, revision=SHA_REV)["data"]
        self._validate_activity_payload(data)
        self.assertEqual(data["events"], [])
        self.assertEqual(data["before"], "h:0")
        self.assertFalse(data["has_more"])
        self.assertIsNone(data["next_before"])

        max_cursor = self.request(self.server, "GET", f"{base}?before=h:{total}")
        self.assertEqual(max_cursor.status, 200)
        data = self.assert_envelope(max_cursor, ok=True, revision=SHA_REV)["data"]
        self._validate_activity_payload(data)
        self.assertEqual(data["before"], f"h:{total}")
        self.assertEqual(data["count"], min(total, config_module.ACTIVITY_DEFAULT_LIMIT))

        max_limit = self.request(self.server, "GET", f"{base}?limit=500")
        self.assertEqual(max_limit.status, 200)
        data = self.assert_envelope(max_limit, ok=True, revision=SHA_REV)["data"]
        self._validate_activity_payload(data)
        self.assertEqual(data["limit"], config_module.ACTIVITY_MAX_LIMIT)
        self.assertEqual(data["count"], total)
        self.assertFalse(data["has_more"])
        self.assertIsNone(data["next_before"])

    def test_activity_and_document_query_parameter_validation(self) -> None:
        base = f"/api/projects/{self.project_id}/activity"
        total_response = self.request(self.server, "GET", base)
        total = self.assert_envelope(
            total_response, ok=True, revision=SHA_REV
        )["data"]["total_history"]

        invalid_cases = [
            ("limit=0", "invalid_filter"),
            (f"limit={config_module.ACTIVITY_MAX_LIMIT + 1}", "invalid_filter"),
            ("limit=abc", "invalid_filter"),
            ("limit=1.5", "invalid_filter"),
            ("limit=", "invalid_filter"),
            ("limit=%2B1", "invalid_filter"),
            ("limit=1&limit=2", "invalid_request"),
            ("before=h:0&before=h:1", "invalid_request"),
            ("unknown=1", "invalid_request"),
            ("type=Bad", "invalid_filter"),
            ("type=1bad", "invalid_filter"),
            ("type=bad.type", "invalid_filter"),
            ("type=", "invalid_filter"),
            ("before=bad", "invalid_cursor"),
            ("before=h:", "invalid_cursor"),
            ("before=h:-1", "invalid_cursor"),
            ("before=h:abc", "invalid_cursor"),
            (f"before=h:{total + 1}", "invalid_cursor"),
            ("before=h:999999", "invalid_cursor"),
        ]
        for query, expected_code in invalid_cases:
            with self.subTest(query=query):
                response = self.request(self.server, "GET", f"{base}?{query}")
                self.assert_json_error(
                    response,
                    400,
                    expected_code,
                    revision=SHA_REV,
                )

        for query in ("limit=1", "limit=500", "before=h:0", "type=task_assigned"):
            with self.subTest(valid_query=query):
                response = self.request(self.server, "GET", f"{base}?{query}")
                self.assertEqual(response.status, 200)
                self.assert_security_headers(response)
                data = self.assert_envelope(
                    response, ok=True, revision=SHA_REV
                )["data"]
                self._validate_activity_payload(data)

        # Routes documented as accepting no query parameters reject any query.
        no_query_paths = [
            concrete_route_path(row[0], project_id=self.project_id)
            for row in parse_phase2_route_table(
                CONTRACT_DOC_PATH.read_text(encoding="utf-8")
            )
            if not row[0].endswith("/activity") and not row[2]
        ]
        self.assertIn("/", no_query_paths)
        self.assertIn(f"/api/projects/{self.project_id}/events", no_query_paths)
        for path in no_query_paths:
            with self.subTest(no_query_path=path):
                response = self.request(self.server, "GET", f"{path}?x=1")
                self.assert_json_error(response, 400, "invalid_request", revision=None)

    def test_every_documented_route_parameter_validation(self) -> None:
        doc_rows = parse_phase2_route_table(
            CONTRACT_DOC_PATH.read_text(encoding="utf-8")
        )
        self.assertEqual(len(doc_rows), 13)
        documented_query_invalid: dict[str, tuple[tuple[str, str], ...]] = {
            "limit": (
                ("limit=", "invalid_filter"),
                ("limit=0", "invalid_filter"),
                ("limit=abc", "invalid_filter"),
                (f"limit={config_module.ACTIVITY_MAX_LIMIT + 1}", "invalid_filter"),
            ),
            "before": (
                ("before=", "invalid_cursor"),
                ("before=bad", "invalid_cursor"),
                ("before=h:-1", "invalid_cursor"),
            ),
            "type": (
                ("type=", "invalid_filter"),
                ("type=Bad", "invalid_filter"),
            ),
        }
        project_routes: list[str] = []
        asset_routes: list[str] = []
        for path, methods, query_params, _kind in doc_rows:
            with self.subTest(route=path):
                self.assertEqual(methods, ("GET", "HEAD"))
                concrete = concrete_route_path(path, project_id=self.project_id)
                error_revision = SHA_REV if path.endswith("/activity") else None
                if "{projectId}" in path:
                    project_routes.append(path)
                if "{assetPath}" in path:
                    asset_routes.append(path)
                # Every documented route rejects unknown (and duplicate unknown)
                # query parameters with the structured invalid_request error.
                for query in ("unknown_param=1", "unknown_param=1&unknown_param=2"):
                    response = self.request(
                        self.server, "GET", f"{concrete}?{query}"
                    )
                    self.assert_json_error(
                        response, 400, "invalid_request", revision=error_revision
                    )
                # Every documented query parameter must have explicit
                # missing/invalid-value and duplicate-param expectations.
                for name in query_params:
                    self.assertIn(
                        name,
                        documented_query_invalid,
                        f"missing documented query-parameter contract cases for {name!r} on {path}",
                    )
                    for query, expected_code in documented_query_invalid[name]:
                        response = self.request(
                            self.server, "GET", f"{concrete}?{query}"
                        )
                        self.assert_json_error(
                            response,
                            400,
                            expected_code,
                            revision=error_revision,
                        )
                    duplicate = self.request(
                        self.server,
                        "GET",
                        f"{concrete}?{name}=1&{name}=2",
                    )
                    self.assert_json_error(
                        duplicate, 400, "invalid_request", revision=error_revision
                    )
        self.assertEqual(len(project_routes), 9)
        self.assertEqual(asset_routes, ["/static/{assetPath}"])
        # Path parameter validation is uniform across every project-scoped
        # documented route: invalid syntax -> 400, unknown project -> 404.
        for pattern in project_routes:
            with self.subTest(project_route=pattern):
                invalid = self.request(
                    self.server,
                    "GET",
                    concrete_route_path(pattern, project_id="bad!id"),
                )
                self.assert_json_error(
                    invalid, 400, "invalid_project_id", revision=None
                )
                missing = self.request(
                    self.server,
                    "GET",
                    concrete_route_path(pattern, project_id="missing-project"),
                )
                self.assert_json_error(
                    missing, 404, "project_not_found", revision=None
                )
        # Document id parameters: missing allowlisted doc -> 404, invalid or
        # unallowlisted id -> 400 (covered per-route here as well).
        doc_route = "/api/projects/{projectId}/documents/{docId}"
        missing_doc = self.request(
            self.server,
            "GET",
            concrete_route_path(
                doc_route,
                project_id=self.project_id,
                doc_id="QUALITY/missing.md",
            ),
        )
        self.assert_json_error(
            missing_doc, 404, "document_not_found", revision=SHA_REV
        )
        invalid_doc = self.request(
            self.server,
            "GET",
            concrete_route_path(
                doc_route,
                project_id=self.project_id,
                doc_id="not-allowlisted.txt",
            ),
        )
        self.assert_json_error(
            invalid_doc, 400, "document_not_allowed", revision=None
        )
        # Static asset parameter: missing asset -> 404 not_found.
        missing_asset = self.request(
            self.server,
            "GET",
            concrete_route_path(
                asset_routes[0],
                project_id=self.project_id,
                asset_path="missing.css",
            ),
        )
        self.assert_json_error(missing_asset, 404, "not_found", revision=None)

    def test_documents_list_get_allowlist_multi_segment_and_size_cap_isolated(self) -> None:
        pid = self.project_id
        listing = self.request(self.server, "GET", f"/api/projects/{pid}/documents")
        self.assertEqual(listing.status, 200)
        self.assert_security_headers(listing)
        self.assertEqual(listing.header("cache-control"), "no-store")
        self.assert_etag_format(listing.header("etag"))
        data = self.assert_envelope(listing, ok=True, revision=SHA_REV)["data"]
        self._validate_documents_payload(data)
        doc_ids = [entry["doc_id"] for entry in data["documents"]]
        self.assertIn("IDEA.md", doc_ids)
        self.assertIn("QUALITY/contract-check.md", doc_ids)
        self.assertNotIn("state.json", doc_ids)
        self.assert_no_forbidden_text(listing.body, self.forbidden_body_values(self.root))

        idea_path = (
            self.root / ".autonomous" / "projects" / pid / "IDEA.md"
        )
        raw = idea_path.read_bytes()
        idea = self.request(
            self.server, "GET", f"/api/projects/{pid}/documents/IDEA.md"
        )
        self.assertEqual(idea.status, 200)
        self.assert_security_headers(idea)
        self.assertEqual(idea.header("cache-control"), "no-store")
        idea_etag = self.assert_etag_format(idea.header("etag"))
        idea_env = self.assert_envelope(idea, ok=True, revision=SHA_REV)
        self._validate_document_payload(idea_env["data"], "IDEA.md")
        self.assertEqual(idea_env["data"]["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(idea_env["data"]["size_bytes"], len(raw))
        self.assert_no_forbidden_text(idea.body, self.forbidden_body_values(self.root))

        multi = self.request(
            self.server,
            "GET",
            f"/api/projects/{pid}/documents/QUALITY/contract-check.md",
        )
        self.assertEqual(multi.status, 200)
        multi_etag = self.assert_etag_format(multi.header("etag"))
        multi_env = self.assert_envelope(multi, ok=True, revision=SHA_REV)
        self._validate_document_payload(multi_env["data"], "QUALITY/contract-check.md")
        self.assertIn("Multi-segment QUALITY document", multi_env["data"]["content"])
        multi_head = self.request(
            self.server,
            "HEAD",
            f"/api/projects/{pid}/documents/QUALITY/contract-check.md",
        )
        self.assertEqual(multi_head.status, 200)
        self.assertEqual(multi_head.body, b"")
        self.assertEqual(multi_head.header("etag"), multi_etag)
        self.assertEqual(multi_head.header("content-length"), str(len(multi.body)))
        idea_304 = self.request(
            self.server,
            "GET",
            f"/api/projects/{pid}/documents/IDEA.md",
            headers={"If-None-Match": idea_etag},
        )
        self.assertEqual(idea_304.status, 304)
        self.assertEqual(idea_304.body, b"")

        # Invalid/unsupported document ids and missing allowlisted docs.
        for doc_id, status, code in (
            ("not-allowlisted.txt", 400, "document_not_allowed"),
            ("REVIEWS/planning/review.json", 400, "document_not_allowed"),
            ("state.json", 400, "document_not_allowed"),
            (".env", 400, "secret_path_rejected"),
            ("QUALITY/missing.md", 404, "document_not_found"),
            ("TASKS/T-999.md", 404, "document_not_found"),
        ):
            with self.subTest(doc_id=doc_id):
                response = self.request(
                    self.server, "GET", f"/api/projects/{pid}/documents/{doc_id}"
                )
                expected_rev = (
                    SHA_REV if status == 404 else None
                )
                self.assert_json_error(
                    response,
                    status,
                    code,
                    revision=expected_rev,
                )

        # Isolated root for size cap, invalid UTF-8, symlink rejection and redaction.
        root = self.make_temp_dir("phase2-contract-docs-")
        info = fixtures.build_healthy_root(
            root, "doc-project", task_count=3, wave_count=1, event_count=5
        )
        doc_project = root / ".autonomous" / "projects" / "doc-project"
        quality = doc_project / "QUALITY"
        quality.mkdir(parents=True, exist_ok=True)
        (quality / "valid.md").write_text(
            "# Valid\n\nsession ses_contract_canary_123 token path "
            ".opencode/plugins/.runtime-token\n",
            encoding="utf-8",
        )
        (quality / "over-cap.md").write_bytes(
            b"a" * (config_module.DOCUMENT_SIZE_CAP_BYTES + 1)
        )
        (quality / "invalid-utf8.md").write_bytes(b"\xff\xfe\x80\x00")
        outside = root / "outside-doc-canary.md"
        outside.write_text("# Outside canary\n\nCANARY-OUTSIDE-DOCUMENT\n", encoding="utf-8")
        (quality / "linked.md").symlink_to(outside)
        isolated = self.start_server(root)

        isolated_list = self.request(
            isolated, "GET", "/api/projects/doc-project/documents"
        )
        self.assertEqual(isolated_list.status, 200)
        isolated_data = self.assert_envelope(
            isolated_list, ok=True, revision=SHA_REV
        )["data"]
        listed_ids = [entry["doc_id"] for entry in isolated_data["documents"]]
        self.assertIn("QUALITY/valid.md", listed_ids)
        self.assertNotIn("QUALITY/over-cap.md", listed_ids)
        self.assertNotIn("QUALITY/linked.md", listed_ids)
        self.assertNotIn("state.json", listed_ids)

        valid = self.request(
            isolated, "GET", "/api/projects/doc-project/documents/QUALITY/valid.md"
        )
        self.assertEqual(valid.status, 200)
        valid_data = self.assert_envelope(valid, ok=True, revision=SHA_REV)["data"]
        self._validate_document_payload(
            valid_data, "QUALITY/valid.md", expected_project_id="doc-project"
        )
        self.assertIn("ses_<redacted>", valid_data["content"])
        self.assertNotIn("ses_contract_canary_123", valid_data["content"])
        self.assertIn("<token-path>", valid_data["content"])
        self.assertNotIn(".opencode/plugins/.runtime-token", valid_data["content"])

        over_cap = self.request(
            isolated, "GET", "/api/projects/doc-project/documents/QUALITY/over-cap.md"
        )
        self.assert_json_error(over_cap, 413, "payload_too_large", revision=SHA_REV)

        invalid_utf8 = self.request(
            isolated,
            "GET",
            "/api/projects/doc-project/documents/QUALITY/invalid-utf8.md",
        )
        self.assert_json_error(invalid_utf8, 503, "unreadable", revision=SHA_REV)

        linked = self.request(
            isolated, "GET", "/api/projects/doc-project/documents/QUALITY/linked.md"
        )
        self.assert_json_error(
            linked,
            400,
            "symlink_rejected",
            revision=SHA_REV,
            forbidden=["CANARY-OUTSIDE-DOCUMENT", str(root)],
        )

    def test_revision_stability_change_and_etag_never_stale(self) -> None:
        pid = self.project_id
        state_path = self.root / ".autonomous" / "projects" / pid / "state.json"
        original = state_path.read_bytes()
        original_revision = "sha256:" + hashlib.sha256(original).hexdigest()
        doc_path = f"/api/projects/{pid}/documents"
        list_path = "/api/projects"
        try:
            health = self.request(self.server, "GET", "/api/health")
            self.assert_envelope(health, ok=True, revision=None)

            projects_first = self.request(self.server, "GET", list_path)
            self.assertEqual(projects_first.status, 200)
            projects_etag = self.assert_etag_format(projects_first.header("etag"))
            projects_env = self.assert_envelope(
                projects_first, ok=True, revision=None
            )
            entry = next(
                item
                for item in projects_env["data"]["projects"]
                if item["project_id"] == pid
            )
            self.assertEqual(entry["revision"], original_revision)

            first = self.request(self.server, "GET", doc_path)
            self.assertEqual(first.status, 200)
            first_etag = self.assert_etag_format(first.header("etag"))
            first_env = self.assert_envelope(first, ok=True, revision=original_revision)
            self.assertEqual(first_env["data"]["project_id"], pid)

            repeat = self.request(self.server, "GET", doc_path)
            self.assertEqual(repeat.status, 200)
            self.assertEqual(repeat.header("etag"), first_etag)
            self.assert_envelope(repeat, ok=True, revision=original_revision)

            state = json.loads(original.decode("utf-8"))
            state["updated_at"] = "2026-12-30T13:00:00+00:00"
            changed_bytes = (
                json.dumps(state, indent=2, ensure_ascii=False) + "\n"
            ).encode("utf-8")
            state_path.write_bytes(changed_bytes)
            changed_revision = "sha256:" + hashlib.sha256(changed_bytes).hexdigest()
            self.assertNotEqual(changed_revision, original_revision)

            stale = self.request(
                self.server,
                "GET",
                doc_path,
                headers={"If-None-Match": first_etag},
            )
            self.assertEqual(stale.status, 200)
            self.assertNotEqual(stale.header("etag"), first_etag)
            stale_env = self.assert_envelope(
                stale, ok=True, revision=changed_revision
            )
            self.assertEqual(stale_env["data"]["project_id"], pid)

            list_stale = self.request(
                self.server,
                "GET",
                list_path,
                headers={"If-None-Match": projects_etag},
            )
            self.assertEqual(list_stale.status, 200)
            self.assertNotEqual(list_stale.header("etag"), projects_etag)
            list_env = self.assert_envelope(list_stale, ok=True, revision=None)
            changed_entry = next(
                item
                for item in list_env["data"]["projects"]
                if item["project_id"] == pid
            )
            self.assertEqual(changed_entry["revision"], changed_revision)

            # Error envelopes carry project revision when known, null otherwise.
            invalid_filter = self.request(
                self.server,
                "GET",
                f"/api/projects/{pid}/activity?limit=0",
            )
            self.assert_json_error(
                invalid_filter, 400, "invalid_filter", revision=changed_revision
            )
            unknown_project = self.request(
                self.server, "GET", "/api/projects/unknown-project"
            )
            self.assert_json_error(
                unknown_project, 404, "project_not_found", revision=None
            )
        finally:
            state_path.write_bytes(original)

    def test_unknown_routes_404_and_unknown_project_404_and_invalid_ids_400(self) -> None:
        registry = self.server.registry
        candidates = [
            "/api/contract-unregistered-route",
            f"/api/projects/{self.project_id}/contract-unregistered-route",
            "/__contract_unregistered__/path",
        ]
        unmatched = [
            candidate for candidate in candidates if registry.match(candidate)[0] is None
        ]
        self.assertTrue(unmatched, "expected at least one dynamically unregistered path")
        for path in unmatched:
            with self.subTest(path=path):
                response = self.request(self.server, "GET", path)
                self.assert_json_error(response, 404, "not_found", revision=None)
                head = self.request(self.server, "HEAD", path)
                self.assertEqual(head.status, 404)
                self.assertEqual(head.body, b"")
                self.assertEqual(head.header("content-length"), str(len(response.body)))
                self.assert_security_headers(head)
                self.assertIsNone(head.header("etag"))
                self.assertEqual(head.header("cache-control"), "no-store")

        unknown = self.request(self.server, "GET", "/api/projects/no-such-project")
        self.assert_json_error(unknown, 404, "project_not_found", revision=None)

        for path, code in (
            ("/api/projects/bad!id", "invalid_project_id"),
            ("/api/projects/bad!id/activity", "invalid_project_id"),
            ("/api/projects/bad!id/events", "invalid_project_id"),
        ):
            with self.subTest(path=path):
                response = self.request(self.server, "GET", path)
                self.assert_json_error(response, 400, code, revision=None)

    def test_corrupt_state_project_returns_structured_503(self) -> None:
        for path in (
            "/api/projects/corrupt-project",
            "/api/projects/corrupt-project/health",
            "/api/projects/corrupt-project/model-lock",
            "/api/projects/corrupt-project/agents",
            "/api/projects/corrupt-project/delegations",
            "/api/projects/corrupt-project/activity",
            "/api/projects/corrupt-project/documents",
        ):
            with self.subTest(path=path):
                response = self.request(self.server, "GET", path)
                self.assert_json_error(
                    response,
                    503,
                    "corrupt_state",
                    revision=None,
                    forbidden=[str(self.root)],
                )

    def test_missing_catalog_agents_returns_503_degraded_isolated(self) -> None:
        root = self.make_temp_dir("phase2-contract-catalog-")
        fixtures.build_healthy_root(
            root, "catalog-project", task_count=3, wave_count=1, event_count=5
        )
        (root / "orchestration" / "agent-catalog.json").unlink()
        server = self.start_server(root)
        response = self.request(
            server, "GET", "/api/projects/catalog-project/agents"
        )
        self.assert_json_error(
            response,
            503,
            "degraded",
            revision=SHA_REV,
            forbidden=[str(root)],
        )

    def test_lock_absent_health_returns_503_lock_unavailable_without_creation(self) -> None:
        root = self.make_temp_dir("phase2-contract-lock-")
        fixtures.build_healthy_root(
            root, "lock-project", task_count=3, wave_count=1, event_count=5
        )
        lock_path = root / ".autonomous" / ".lock"
        self.assertTrue(lock_path.is_file())
        lock_path.unlink()
        self.assertFalse(lock_path.exists())
        server = self.start_server(root)
        for path in (
            "/api/projects/lock-project/health",
            "/api/projects/lock-project",
            "/api/projects/lock-project/model-lock",
        ):
            with self.subTest(path=path):
                response = self.request(server, "GET", path)
                self.assert_json_error(
                    response,
                    503,
                    "lock_unavailable",
                    revision=SHA_REV,
                    forbidden=[str(root)],
                )
        self.assertFalse(lock_path.exists())

    def test_methods_405_allow_no_cors_and_no_state_change(self) -> None:
        pid = self.project_id
        state_path = self.root / ".autonomous" / "projects" / pid / "state.json"
        before = state_path.read_bytes()
        host = f"127.0.0.1:{self.server.port}"
        methods = list(config_module.MUTATING_HTTP_METHODS) + ["PROPFIND"]
        paths = ("/api/projects", "/", f"/api/projects/{pid}/events", "/unknown")
        for method in methods:
            for path in paths:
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
        self.assertEqual(state_path.read_bytes(), before)

    def test_host_and_origin_validation_403(self) -> None:
        port = self.server.port
        valid_hosts = [
            f"127.0.0.1:{port}",
            f"localhost:{port}",
            f"[::1]:{port}",
        ]
        for host in valid_hosts:
            with self.subTest(valid_host=host):
                response = parse_raw_response(
                    raw_exchange(
                        port, raw_payload("GET", "/api/health", host=host)
                    )
                )
                self.assertEqual(response.status, 200)
                self.assert_security_headers(response)
                self.assert_envelope(response, ok=True, revision=None)

        bad_hosts = [
            None,
            "",
            f"evil.example:{port}",
            f"127.0.0.1:{port + 1}",
        ]
        for host in bad_hosts:
            with self.subTest(bad_host=host):
                if host is None:
                    payload = b"GET /api/health HTTP/1.1\r\n\r\n"
                else:
                    payload = raw_payload("GET", "/api/health", host=host)
                response = parse_raw_response(raw_exchange(port, payload))
                self.assert_json_error(response, 403, "forbidden_host", revision=None)

        duplicate_host = (
            f"GET /api/health HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            f"Host: 127.0.0.1:{port}\r\n\r\n"
        ).encode("latin-1")
        response = parse_raw_response(raw_exchange(port, duplicate_host))
        self.assert_json_error(response, 403, "forbidden_host", revision=None)

        valid_origin = f"http://127.0.0.1:{port}"
        with_origin = parse_raw_response(
            raw_exchange(
                port,
                raw_payload(
                    "GET",
                    "/api/health",
                    host=f"127.0.0.1:{port}",
                    origin=valid_origin,
                ),
            )
        )
        self.assertEqual(with_origin.status, 200)
        self.assert_security_headers(with_origin)
        self.assert_envelope(with_origin, ok=True, revision=None)

        absent_origin = parse_raw_response(
            raw_exchange(
                port,
                raw_payload("GET", "/api/health", host=f"127.0.0.1:{port}"),
            )
        )
        self.assertEqual(absent_origin.status, 200)

        for origin in (
            "http://evil.example",
            "null",
            "file:///etc/passwd",
            f"http://127.0.0.1:{port + 1}",
        ):
            with self.subTest(origin=origin):
                response = parse_raw_response(
                    raw_exchange(
                        port,
                        raw_payload(
                            "GET",
                            "/api/health",
                            host=f"127.0.0.1:{port}",
                            origin=origin,
                        ),
                    )
                )
                self.assert_json_error(response, 403, "forbidden_origin", revision=None)

        duplicate_origin = (
            f"GET /api/health HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            f"Origin: http://127.0.0.1:{port}\r\n"
            f"Origin: http://127.0.0.1:{port}\r\n\r\n"
        ).encode("latin-1")
        response = parse_raw_response(raw_exchange(port, duplicate_origin))
        self.assert_json_error(response, 403, "forbidden_origin", revision=None)

        foreign_post = parse_raw_response(
            raw_exchange(
                port,
                raw_payload(
                    "POST",
                    "/api/projects",
                    host=f"evil.example:{port}",
                    origin="http://evil.example",
                ),
            )
        )
        self.assert_json_error(foreign_post, 403, "forbidden_host", revision=None)

    def test_http_bounds_content_type_and_malformed_request_handling(self) -> None:
        port = self.server.port
        host = f"127.0.0.1:{port}"

        def exchange(payload: bytes) -> Response:
            return parse_raw_response(raw_exchange(port, payload))

        long_line = (
            f"GET /{'a' * (config_module.HTTP_MAX_REQUEST_LINE_BYTES + 1)} HTTP/1.1\r\n"
            f"Host: {host}\r\n\r\n"
        ).encode("latin-1")
        self.assert_json_error(exchange(long_line), 413, "payload_too_large", revision=None)

        huge_header = (
            f"GET /api/health HTTP/1.1\r\nHost: {host}\r\n"
            f"X-Big: {'a' * (config_module.HTTP_MAX_HEADER_BYTES + 100)}\r\n\r\n"
        ).encode("latin-1")
        self.assert_json_error(exchange(huge_header), 413, "payload_too_large", revision=None)

        many_headers = [f"GET /api/health HTTP/1.1", f"Host: {host}"]
        many_headers.extend(f"X-{i}: v" for i in range(config_module.HTTP_MAX_HEADERS + 1))
        self.assert_json_error(
            exchange(("\r\n".join(many_headers) + "\r\n\r\n").encode("latin-1")),
            400,
            "invalid_request",
            revision=None,
        )

        long_path = (
            f"GET /{'a' * (config_module.HTTP_MAX_PATH_LENGTH + 1)} HTTP/1.1\r\n"
            f"Host: {host}\r\n\r\n"
        ).encode("latin-1")
        self.assert_json_error(exchange(long_path), 400, "invalid_request", revision=None)

        long_query = (
            f"GET /api/health?x={'a' * (config_module.HTTP_MAX_QUERY_LENGTH + 1)} HTTP/1.1\r\n"
            f"Host: {host}\r\n\r\n"
        ).encode("latin-1")
        self.assert_json_error(exchange(long_query), 400, "invalid_request", revision=None)

        many_params = "&".join(
            f"p{i}=1" for i in range(config_module.HTTP_MAX_QUERY_PARAMS + 1)
        )
        self.assert_json_error(
            exchange(
                f"GET /api/health?{many_params} HTTP/1.1\r\nHost: {host}\r\n\r\n".encode(
                    "latin-1"
                )
            ),
            400,
            "invalid_request",
            revision=None,
        )

        oversized_body = (
            f"GET /api/health HTTP/1.1\r\nHost: {host}\r\n"
            f"Content-Type: application/json\r\n"
            f"Content-Length: {config_module.HTTP_MAX_BODY_BYTES + 1}\r\n\r\n"
        ).encode("latin-1")
        self.assert_json_error(
            exchange(oversized_body), 413, "payload_too_large", revision=None
        )

        unsupported_type = (
            f"GET /api/health HTTP/1.1\r\nHost: {host}\r\n"
            f"Content-Type: text/plain\r\nContent-Length: 4\r\n\r\nabcd"
        ).encode("latin-1")
        self.assert_json_error(
            exchange(unsupported_type), 415, "unsupported_media_type", revision=None
        )

        supported_body = (
            f"GET /api/health HTTP/1.1\r\nHost: {host}\r\n"
            f"Content-Type: application/json; charset=utf-8\r\n"
            f"Content-Length: 2\r\n\r\n{{}}"
        ).encode("latin-1")
        supported = exchange(supported_body)
        self.assertEqual(supported.status, 200)
        self.assert_security_headers(supported)
        self.assert_envelope(supported, ok=True, revision=None)

        malformed_cases = [
            b"BADLINE\r\n\r\n",
            f"GET /api/health\r\nHost: {host}\r\n\r\n".encode("latin-1"),
            f"GET /api/health HTTP/9.9\r\nHost: {host}\r\n\r\n".encode("latin-1"),
            f"GET http://evil/api/health HTTP/1.1\r\nHost: {host}\r\n\r\n".encode("latin-1"),
            f"GET /api/health#frag HTTP/1.1\r\nHost: {host}\r\n\r\n".encode("latin-1"),
            f"GET /api/health HTTP/1.1\r\nHost: {host}\r\nBadHeader\r\n\r\n".encode("latin-1"),
            f"GET /api/health HTTP/1.1\r\nHost: {host}\r\n"
            f"Content-Length: abc\r\n\r\n".encode("latin-1"),
            f"GET /api/health HTTP/1.1\r\nHost: {host}\r\n"
            f"Content-Length: 1\r\nContent-Length: 1\r\n\r\n".encode("latin-1"),
            f"GET /api/health HTTP/1.1\r\nHost: {host}\r\n"
            f"Transfer-Encoding: chunked\r\n\r\n".encode("latin-1"),
        ]
        for payload in malformed_cases:
            with self.subTest(payload=payload[:50]):
                self.assert_json_error(
                    exchange(payload), 400, "invalid_request", revision=None
                )

        path_cases = [
            ("/api/projects/../health", "path_traversal"),
            ("/api/%2e%2e/health", "encoded_path"),
            ("/api\\health", "backslash_path"),
            ("//api/health", "duplicate_slash"),
        ]
        for target, expected_code in path_cases:
            with self.subTest(target=target):
                response = exchange(
                    f"GET {target} HTTP/1.1\r\nHost: {host}\r\n\r\n".encode("latin-1")
                )
                self.assert_json_error(response, 400, expected_code, revision=None)

        nul_target = b"GET /api/health\x00 HTTP/1.1\r\nHost: " + host.encode("latin-1") + b"\r\n\r\n"
        self.assert_json_error(exchange(nul_target), 400, "nul_byte", revision=None)

    def test_head_events_no_subscription_and_sse_stream_headers(self) -> None:
        pid = self.project_id
        host = f"127.0.0.1:{self.server.port}"

        head = parse_raw_response(
            raw_exchange(
                self.server.port,
                raw_payload("HEAD", f"/api/projects/{pid}/events", host=host),
            )
        )
        self.assertEqual(head.status, 200)
        self.assertEqual(head.body, b"")
        self.assert_security_headers(head)
        self.assertEqual(head.header("content-type"), "text/event-stream; charset=utf-8")
        self.assertEqual(head.header("cache-control"), "no-store")
        self.assertIsNone(head.header("etag"))
        self.assertIsNone(head.header("content-length"))
        self.assertEqual(self.server.broker.connection_count(pid), 0)
        self.assertEqual(self.server.broker.poller_count(), 0)

        sock, status, headers, rest = open_sse_socket(
            self.server.port,
            raw_payload("GET", f"/api/projects/{pid}/events", host=host),
        )
        try:
            response = Response(status, headers, rest)
            self.assertEqual(status, 200)
            self.assert_security_headers(response)
            self.assertEqual(
                response.header("content-type"), "text/event-stream; charset=utf-8"
            )
            self.assertEqual(response.header("cache-control"), "no-store")
            self.assertIsNone(response.header("etag"))
            self.assertIsNone(response.header("content-length"))
            self.assertNotIn("public", response.header("cache-control") or "")
            frame_end = rest.find(b"\n\n")
            self.assertNotEqual(frame_end, -1, repr(rest))
            frame = parse_sse_frame(rest[: frame_end + 2])
            self.assertEqual(frame.get("event"), "connected")
            self.assertEqual(frame.get("retry"), "2000")
            self.assertIn("id", frame)
            connected = frame["data"]
            self.assertEqual(connected["project_id"], pid)
            self.assertEqual(connected["sequence"], 0)
            self.assertIsInstance(connected["epoch"], str)
            self.assertTrue(connected["epoch"])
            self.assertEqual(frame["id"], f"{connected['epoch']}:0")
            self.assertIsNotNone(SHA_REV_RE.fullmatch(connected["revision"]))
            self.assertEqual(connected["timestamp"], FIXED_NOW_ISO)
            self.assertEqual(connected["retry_ms"], 2000)
        finally:
            sock.close()

        self.assertTrue(
            wait_until(lambda: self.server.broker.connection_count(pid) == 0, timeout=5.0)
        )
        self.assertTrue(
            wait_until(lambda: self.server.broker.poller_count() == 0, timeout=5.0)
        )
        self.assertTrue(self.server.wait_for_idle(timeout=4.0))
        poller_threads = [
            t
            for t in threading.enumerate()
            if t.is_alive() and t.name == f"dashboard-sse-poller-{pid}"
        ]
        self.assertEqual(poller_threads, [])

        # Unknown/invalid projects return structured JSON errors, not SSE streams.
        for target, expected_status, expected_code in (
            ("/api/projects/unknown-project/events", 404, "project_not_found"),
            ("/api/projects/bad!id/events", 400, "invalid_project_id"),
        ):
            with self.subTest(target=target):
                response = parse_raw_response(
                    raw_exchange(
                        self.server.port,
                        raw_payload("GET", target, host=host),
                    )
                )
                self.assert_json_error(
                    response, expected_status, expected_code, revision=None
                )

    def test_injected_500_internal_error_is_sanitized(self) -> None:
        canary_session = "ses_CANARY_contract_secret_123"
        state_path = str(
            self.root / ".autonomous" / "projects" / self.project_id / "state.json"
        )
        injected = RuntimeError(
            f"boom {canary_session} plain-canary-contract {state_path} "
            f".opencode/plugins/.runtime-token token_sha256={'a' * 64}\n"
            f'Traceback (most recent call last):\n  File "{state_path}", line 1, in x'
        )
        with mock.patch.object(
            projects_api, "build_projects_response", side_effect=injected
        ):
            response = self.request(self.server, "GET", "/api/projects")
        self.assert_json_error(
            response,
            500,
            "internal_error",
            revision=None,
            forbidden=[canary_session, state_path, "plain-canary-contract"],
        )


if __name__ == "__main__":
    unittest.main()
