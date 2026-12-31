"""Tests for the restricted browser harness server, fixture loader and Node runner.

All filesystem fixtures are created in isolated temporary roots. The real
repository is only read through the harness server's allowlisted routes; the
real runtime-token file is never read by these tests or by the server.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

sys.dont_write_bytecode = True

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = REPO_ROOT / "dashboard" / "tests" / "frontend"
FIXTURES_DIR = REPO_ROOT / "dashboard" / "tests" / "fixtures"
REAL_SCALE_FIXTURE = FIXTURES_DIR / "scale-300.json"

CANARY_TOKEN = "c0ffee00" * 8
CANARY_STATE = "STATE_CANARY_9f8e7d6c5b4a"
CANARY_ENV = "ENV_CANARY_8a7b6c5d4e3f"
CANARY_SECRET = "SECRET_CANARY_7c6d5e4f3a2b"
CANARY_SESSION = "ses_CANARY_FrontendHarness123"
CANARY_NON_SES = "plaincanarySESSIONvalue1234567890"
CANARY_STRINGS = (
    CANARY_TOKEN,
    CANARY_STATE,
    CANARY_ENV,
    CANARY_SECRET,
    CANARY_SESSION,
    CANARY_NON_SES,
)

EXPECTED_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self'; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'; "
    "form-action 'self'"
)
EXPECTED_SECURITY_HEADERS = {
    "content-security-policy": EXPECTED_CSP,
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "x-frame-options": "DENY",
    "cross-origin-resource-policy": "same-origin",
    "x-permitted-cross-domain-policies": "none",
}


def load_harness_module() -> types.ModuleType:
    """Load run_browser_harness.py without writing bytecode."""
    path = FRONTEND_DIR / "run_browser_harness.py"
    source = path.read_text(encoding="utf-8")
    module = types.ModuleType("run_browser_harness_under_test")
    module.__file__ = str(path)
    sys.modules[module.__name__] = module
    exec(compile(source, str(path), "exec"), module.__dict__)
    return module


HARNESS = load_harness_module()


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: dict[str, str]
    body: bytes
    raw_headers: str


def raw_http(port: int, payload: bytes, *, timeout: float = 5.0) -> HttpResponse:
    with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(payload)
        chunks: list[bytes] = []
        while True:
            try:
                chunk = sock.recv(65536)
            except socket.timeout:
                break
            if not chunk:
                break
            chunks.append(chunk)
    raw = b"".join(chunks)
    header_bytes, separator, body = raw.partition(b"\r\n\r\n")
    if not separator:
        raise AssertionError(f"HTTP response missing header separator: {raw[:200]!r}")
    lines = header_bytes.split(b"\r\n")
    if not lines or not lines[0].startswith(b"HTTP/"):
        raise AssertionError(f"invalid HTTP response: {raw[:200]!r}")
    status = int(lines[0].split()[1])
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if not line:
            continue
        name, sep, value = line.partition(b":")
        if not sep:
            continue
        key = name.decode("latin-1").strip().lower()
        parsed = value.decode("latin-1").strip()
        if key in headers:
            headers[key] = f"{headers[key]}, {parsed}"
        else:
            headers[key] = parsed
    return HttpResponse(
        status=status,
        headers=headers,
        body=body,
        raw_headers=header_bytes.decode("latin-1"),
    )


def http_request(
    port: int,
    method: str,
    target: str,
    *,
    headers: Iterable[tuple[str, str]] | None = None,
    include_default_host: bool = True,
    host_header: str | None = None,
) -> HttpResponse:
    header_lines = list(headers or [])
    if include_default_host and not any(name.lower() == "host" for name, _ in header_lines):
        value = host_header if host_header is not None else f"127.0.0.1:{port}"
        header_lines.insert(0, ("Host", value))
    lines = [f"{method} {target} HTTP/1.1", "Connection: close"]
    lines.extend(f"{name}: {value}" for name, value in header_lines)
    payload = ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")
    return raw_http(port, payload)


def write_text(path: Path, text: str, *, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if mode is not None:
        os.chmod(path, mode)


def make_symlink(target: Path, link: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(os.path.relpath(target, link.parent), link)


def build_temp_repo(root: Path, *, scale_fixture_symlink: bool = False) -> dict[str, object]:
    """Create a complete temp repo with allowlisted assets and canary traps."""
    write_text(
        root / ".opencode" / "plugins" / ".runtime-token",
        CANARY_TOKEN + "\n",
        mode=0o600,
    )
    write_text(
        root / ".autonomous" / "projects" / "secret-project" / "state.json",
        json.dumps(
            {
                "project_id": "secret-project",
                "session_id": CANARY_SESSION,
                "secret": CANARY_STATE,
                "state": CANARY_STATE,
            }
        )
        + "\n",
    )
    write_text(root / ".env", f"API_TOKEN={CANARY_ENV}\nSECRET={CANARY_SECRET}\n")
    write_text(root / "secrets.yaml", f"secret: {CANARY_SECRET}\n")
    write_text(root / "README.md", "root readme must never be served\n")

    static = root / "dashboard" / "static"
    static.mkdir(parents=True, exist_ok=True)
    write_text(static / "app.js", "export const app = 'static-js';\n")
    write_text(static / "style.css", "body { color: #111; }\n")
    write_text(static / "index.html", "<!doctype html><title>Static</title>\n")
    write_text(static / "nested" / "asset.mjs", "export const nested = true;\n")
    write_text(static / ".env", f"STATIC_DOTENV={CANARY_ENV}\n")
    write_text(static / ".runtime-token", CANARY_TOKEN + "\n")
    write_text(static / "secrets.yaml", f"static_secret: {CANARY_SECRET}\n")
    write_text(static / "state.json", json.dumps({"secret": CANARY_STATE}) + "\n")
    make_symlink(
        root / ".opencode" / "plugins" / ".runtime-token",
        static / "link-token.js",
    )
    make_symlink(root / ".env", static / "link-env.css")
    make_symlink(
        root / ".autonomous" / "projects" / "secret-project" / "state.json",
        static / "link-state.json",
    )
    make_symlink(root / ".autonomous", static / "linkdir")

    frontend = root / "dashboard" / "tests" / "frontend"
    frontend.mkdir(parents=True, exist_ok=True)
    write_text(
        frontend / "browser_harness.html",
        "<!doctype html><html><body data-temp-frontend=\"true\"></body></html>\n",
    )
    write_text(frontend / "testkit.mjs", "export const placeholder = true;\n")
    write_text(frontend / "cases" / "demo.cases.mjs", "export const cases = [];\n")
    write_text(frontend / "cases" / "other.cases.mjs", "export const cases = [];\n")
    write_text(frontend / "cases" / ".hidden.cases.mjs", "export const cases = [];\n")
    write_text(frontend / "cases" / "token.cases.mjs", f"// {CANARY_TOKEN}\n")
    write_text(frontend / "cases" / "not-a-case.mjs", "export const notCase = true;\n")
    (frontend / "cases" / "dir.cases.mjs").mkdir(parents=True, exist_ok=True)
    make_symlink(
        root / ".autonomous" / "projects" / "secret-project" / "state.json",
        frontend / "link-state.html",
    )
    make_symlink(root / ".env", frontend / "cases" / "link.cases.mjs")

    fixtures = root / "dashboard" / "tests" / "fixtures"
    fixtures.mkdir(parents=True, exist_ok=True)
    if scale_fixture_symlink:
        make_symlink(root / ".env", fixtures / "scale-300.json")
    else:
        write_text(
            fixtures / "scale-300.json",
            json.dumps(
                {
                    "fixture": "scale-300",
                    "counts": {"tasks": 0, "waves": 0, "events": 0},
                    "marker": "temp-scale-fixture",
                }
            )
            + "\n",
        )
    write_text(fixtures / "other.json", '{"other": true}\n')
    make_symlink(root / ".env", fixtures / "leak.json")
    return {"root": root, "static": static, "frontend": frontend, "fixtures": fixtures}


def tree_snapshot(root: Path) -> dict[str, tuple[object, ...]]:
    """Snapshot paths, metadata and non-sensitive file hashes without following links."""
    snapshot: dict[str, tuple[object, ...]] = {}
    sensitive_markers = (".env", ".runtime-token", "secrets", "state.json")
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        for name in sorted(dirnames):
            path = current / name
            rel = path.relative_to(root).as_posix()
            st = os.lstat(path)
            if stat.S_ISLNK(st.st_mode):
                snapshot[rel] = ("symlink", os.readlink(path), st.st_mode, st.st_mtime_ns)
            elif stat.S_ISDIR(st.st_mode):
                snapshot[rel] = ("dir", st.st_mode, st.st_mtime_ns)
        for name in sorted(filenames):
            path = current / name
            rel = path.relative_to(root).as_posix()
            st = os.lstat(path)
            if stat.S_ISLNK(st.st_mode):
                snapshot[rel] = ("symlink", os.readlink(path), st.st_mode, st.st_mtime_ns)
            elif stat.S_ISREG(st.st_mode):
                lower = rel.lower()
                if any(marker in lower for marker in sensitive_markers):
                    snapshot[rel] = (
                        "file-meta",
                        st.st_mode,
                        st.st_size,
                        st.st_mtime_ns,
                    )
                else:
                    try:
                        digest = hashlib.sha256(path.read_bytes()).hexdigest()
                    except OSError:
                        digest = "<unreadable>"
                    snapshot[rel] = (
                        "file",
                        digest,
                        st.st_mode,
                        st.st_size,
                        st.st_mtime_ns,
                    )
    return snapshot


def assert_security_headers(test: unittest.TestCase, response: HttpResponse) -> None:
    for name, value in EXPECTED_SECURITY_HEADERS.items():
        test.assertEqual(
            response.headers.get(name),
            value,
            f"missing/mismatched security header {name} on status {response.status}",
        )
    test.assertEqual(response.headers.get("cache-control"), "no-store")
    for forbidden in (
        "access-control-allow-origin",
        "access-control-allow-credentials",
        "access-control-allow-methods",
        "set-cookie",
        "www-authenticate",
    ):
        test.assertNotIn(forbidden, response.headers)


def assert_no_canaries(test: unittest.TestCase, text: str) -> None:
    for canary in CANARY_STRINGS:
        test.assertNotIn(canary, text, "canary value leaked into response or log")


def find_node() -> tuple[str, int, str] | None:
    executable = shutil.which("node")
    if not executable:
        return None
    try:
        completed = subprocess.run(
            [executable, "--version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    output = (completed.stdout or completed.stderr or "").strip()
    match = re.search(r"(\d+)", output)
    if not match:
        return None
    return executable, int(match.group(1)), output


class HarnessConfigTests(unittest.TestCase):
    def test_loopback_only_and_port_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = HARNESS.HarnessConfig(repo_root=root, port=0)
            self.assertEqual(cfg.host, "127.0.0.1")
            self.assertEqual(cfg.static_root, (root / "dashboard" / "static").resolve())
            self.assertEqual(
                cfg.frontend_root, (root / "dashboard" / "tests" / "frontend").resolve()
            )
            self.assertEqual(
                cfg.fixtures_root, (root / "dashboard" / "tests" / "fixtures").resolve()
            )
            self.assertEqual(cfg.fixture_allowlist, {"scale-300.json": "scale-300.json"})
            self.assertEqual(HARNESS.HarnessConfig(repo_root=root, host="::1").host, "::1")
            for bad_host in ("0.0.0.0", "192.168.1.10", "localhost", "example.com"):
                with self.assertRaises(ValueError):
                    HARNESS.HarnessConfig(repo_root=root, host=bad_host)
            for bad_port in (-1, 65536, True, "8787"):
                with self.assertRaises(ValueError):
                    HARNESS.HarnessConfig(repo_root=root, port=bad_port)

    def test_invalid_fixture_allowlist_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for bad in (
                {},
                {"../.env": "scale-300.json"},
                {"scale-300.json": "../.env"},
                {"scale-300.json": "scale-300.txt"},
                {"token.json": "token.json"},
            ):
                with self.assertRaises(ValueError):
                    HARNESS.HarnessConfig(repo_root=root, fixture_allowlist=bad)


class HarnessServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls._tmp.name)
        build_temp_repo(cls.root)
        cls.log_lines: list[str] = []
        cls.config = HARNESS.HarnessConfig(repo_root=cls.root, port=0)
        cls.server = HARNESS.HarnessServer(cls.config, log_callback=cls.log_lines.append)
        cls.server.start_background()
        cls.port = cls.server.port

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.stop()
        cls._tmp.cleanup()

    def test_server_binds_ephemeral_loopback_and_prints_url(self) -> None:
        self.assertEqual(self.server.host, "127.0.0.1")
        self.assertGreater(self.port, 0)
        self.assertEqual(self.server.base_url, f"http://127.0.0.1:{self.port}")
        self.assertEqual(
            self.server.harness_url,
            f"http://127.0.0.1:{self.port}/frontend/browser_harness.html",
        )

    def test_allowed_assets_served_with_mime_and_security_headers(self) -> None:
        expectations = [
            ("/static/app.js", "text/javascript; charset=utf-8", b"export const app = 'static-js';\n"),
            ("/static/style.css", "text/css; charset=utf-8", b"body { color: #111; }\n"),
            ("/static/nested/asset.mjs", "text/javascript; charset=utf-8", b"export const nested = true;\n"),
            ("/static/index.html", "text/html; charset=utf-8", b"<!doctype html><title>Static</title>\n"),
            (
                "/frontend/browser_harness.html",
                "text/html; charset=utf-8",
                b'<!doctype html><html><body data-temp-frontend="true"></body></html>\n',
            ),
            (
                "/",
                "text/html; charset=utf-8",
                b'<!doctype html><html><body data-temp-frontend="true"></body></html>\n',
            ),
            (
                "/browser_harness.html",
                "text/html; charset=utf-8",
                b'<!doctype html><html><body data-temp-frontend="true"></body></html>\n',
            ),
            (
                "/frontend/cases/demo.cases.mjs",
                "text/javascript; charset=utf-8",
                b"export const cases = [];\n",
            ),
        ]
        for target, content_type, expected_body in expectations:
            with self.subTest(target=target):
                response = http_request(self.port, "GET", target)
                self.assertEqual(response.status, 200)
                self.assertEqual(response.headers.get("content-type"), content_type)
                self.assertEqual(response.body, expected_body)
                self.assertEqual(response.headers.get("content-length"), str(len(expected_body)))
                assert_security_headers(self, response)

        fixture_response = http_request(self.port, "GET", "/fixtures/scale-300.json")
        self.assertEqual(fixture_response.status, 200)
        self.assertEqual(
            fixture_response.headers.get("content-type"), "application/json; charset=utf-8"
        )
        fixture_doc = json.loads(fixture_response.body.decode("utf-8"))
        self.assertEqual(fixture_doc["marker"], "temp-scale-fixture")
        assert_security_headers(self, fixture_response)

    def test_manifest_discovery_lists_only_valid_regular_cases(self) -> None:
        response = http_request(self.port, "GET", "/frontend/manifest.json")
        self.assertEqual(response.status, 200)
        self.assertEqual(
            response.headers.get("content-type"), "application/json; charset=utf-8"
        )
        assert_security_headers(self, response)
        manifest = json.loads(response.body.decode("utf-8"))
        self.assertEqual(
            manifest["cases"],
            [
                "/frontend/cases/demo.cases.mjs",
                "/frontend/cases/other.cases.mjs",
            ],
        )
        self.assertEqual(manifest["count"], 2)
        # Hidden, token-named, symlinked and directory entries are never listed.
        for excluded in (
            ".hidden.cases.mjs",
            "token.cases.mjs",
            "link.cases.mjs",
            "dir.cases.mjs",
            "not-a-case.mjs",
        ):
            self.assertNotIn(excluded, response.body.decode("utf-8"))

    def test_head_returns_headers_without_body(self) -> None:
        get_response = http_request(self.port, "GET", "/static/app.js")
        head_response = http_request(self.port, "HEAD", "/static/app.js")
        self.assertEqual(head_response.status, 200)
        self.assertEqual(head_response.body, b"")
        self.assertEqual(
            head_response.headers.get("content-length"),
            get_response.headers.get("content-length"),
        )
        self.assertEqual(
            head_response.headers.get("content-type"),
            get_response.headers.get("content-type"),
        )
        assert_security_headers(self, head_response)

    def test_negative_paths_reject_traversal_symlink_secret_and_listing(self) -> None:
        negative_targets = [
            "/.opencode/plugins/.runtime-token",
            "/.autonomous/projects/secret-project/state.json",
            "/.env",
            "/secrets.yaml",
            "/static/../.env",
            "/static/../../.opencode/plugins/.runtime-token",
            "/frontend/../../.autonomous/projects/secret-project/state.json",
            "/fixtures/../.env",
            "/static/%2e%2e/.env",
            "/static/%2e%2e%2f.env",
            "/static/..%2f.env",
            "/static/..%5c.env",
            "/static/%252e%252e%252f.env",
            "/static/%00.js",
            "/static/app.js%00.css",
            "/static/foo\\..\\.env",
            "\\static\\app.js",
            "/static//app.js",
            "/static/./app.js",
            "/static/app.js/",
            "/static/",
            "/static/nested",
            "/frontend/",
            "/frontend/cases",
            "/frontend/cases/",
            "/fixtures/",
            "//static/app.js",
            "http://127.0.0.1/static/app.js",
            "/etc/passwd",
            "/static/C:/Windows/win.ini",
            "/static/.env",
            "/static/.runtime-token",
            "/static/state.json",
            "/static/secrets.yaml",
            "/static/link-token.js",
            "/static/link-env.css",
            "/static/link-state.json",
            "/static/linkdir",
            "/static/linkdir/.env",
            "/static/linkdir/projects/secret-project/state.json",
            "/frontend/link-state.html",
            "/frontend/cases/link.cases.mjs",
            "/frontend/cases/dir.cases.mjs",
            "/frontend/cases/token.cases.mjs",
            "/fixtures/other.json",
            "/fixtures/leak.json",
            "/fixtures/scale-300.json/extra",
        ]
        before_logs = len(self.log_lines)
        for target in negative_targets:
            with self.subTest(target=target):
                response = http_request(self.port, "GET", target)
                self.assertIn(
                    response.status,
                    (403, 404),
                    f"{target}: status={response.status} body={response.body!r}",
                )
                self.assertIn(
                    response.body, (b"Forbidden\n", b"Not Found\n"), "unexpected error body"
                )
                assert_security_headers(self, response)
                decoded = response.body.decode("utf-8", "replace") + response.raw_headers
                assert_no_canaries(self, decoded)
                for leaked_fragment in (
                    "app.js",
                    "demo.cases.mjs",
                    "scale-300",
                    "secret-project",
                    "plugin_token_sha256",
                ):
                    self.assertNotIn(leaked_fragment, decoded)
        new_logs = "".join(self.log_lines[before_logs:])
        self.assertTrue(new_logs)
        assert_no_canaries(self, new_logs)
        for leaked_fragment in ("state.json", ".runtime-token", "secret-project"):
            self.assertNotIn(leaked_fragment, new_logs)

    def test_raw_nul_and_control_byte_paths_rejected(self) -> None:
        payloads = [
            b"GET /static/app.js\x00.css HTTP/1.1\r\nHost: 127.0.0.1:"
            + str(self.port).encode()
            + b"\r\nConnection: close\r\n\r\n",
            b"GET /static/app.js\x01 HTTP/1.1\r\nHost: 127.0.0.1:"
            + str(self.port).encode()
            + b"\r\nConnection: close\r\n\r\n",
        ]
        for payload in payloads:
            response = raw_http(self.port, payload)
            self.assertIn(response.status, (400, 403, 404))
            self.assertNotIn(b"static-js", response.body)
            assert_security_headers(self, response)

    def test_host_validation_loopback_only(self) -> None:
        allowed_hosts = [
            f"127.0.0.1:{self.port}",
            f"localhost:{self.port}",
            f"[::1]:{self.port}",
            f"LOCALHOST:{self.port}",
        ]
        for host in allowed_hosts:
            with self.subTest(host=host):
                response = http_request(
                    self.port,
                    "GET",
                    "/static/app.js",
                    include_default_host=False,
                    headers=[("Host", host)],
                )
                self.assertEqual(response.status, 200)
        duplicate_host = [
            ("Host", f"127.0.0.1:{self.port}"),
            ("Host", f"127.0.0.1:{self.port}"),
        ]
        rejected = [
            ("absent", []),
            ("empty", [("Host", "")]),
            ("duplicate", duplicate_host),
            ("foreign", [("Host", f"evil.example:{self.port}")]),
            ("wrong-port", [("Host", f"127.0.0.1:{self.port + 1}")]),
            ("missing-port", [("Host", "127.0.0.1")]),
            ("comma", [("Host", f"127.0.0.1:{self.port}, evil.example")]),
            ("suffix", [("Host", f"127.0.0.1:{self.port}.evil.example")]),
        ]
        for label, headers in rejected:
            with self.subTest(case=label):
                response = http_request(
                    self.port,
                    "GET",
                    "/static/app.js",
                    include_default_host=False,
                    headers=headers,
                )
                self.assertEqual(response.status, 403)
                self.assertNotIn(b"static-js", response.body)
                self.assertNotIn(CANARY_TOKEN.encode(), response.body)
                assert_security_headers(self, response)

    def test_origin_validation_same_origin_only(self) -> None:
        good_origins = [
            f"http://127.0.0.1:{self.port}",
            f"http://localhost:{self.port}",
            f"http://[::1]:{self.port}",
        ]
        for origin in good_origins:
            with self.subTest(origin=origin):
                response = http_request(
                    self.port,
                    "GET",
                    "/static/app.js",
                    headers=[("Origin", origin)],
                )
                self.assertEqual(response.status, 200)
        bad_origins = [
            "http://evil.example",
            "null",
            "file://",
            f"http://127.0.0.1:{self.port + 1}",
            f"https://127.0.0.1:{self.port}",
            f"http://127.0.0.1:{self.port}/path",
        ]
        for origin in bad_origins:
            with self.subTest(origin=origin):
                response = http_request(
                    self.port,
                    "GET",
                    "/static/app.js",
                    headers=[("Origin", origin)],
                )
                self.assertEqual(response.status, 403)
                self.assertNotIn(b"static-js", response.body)
                assert_security_headers(self, response)
        duplicate_origin = http_request(
            self.port,
            "GET",
            "/static/app.js",
            headers=[
                ("Origin", f"http://127.0.0.1:{self.port}"),
                ("Origin", f"http://127.0.0.1:{self.port}"),
            ],
        )
        self.assertEqual(duplicate_origin.status, 403)
        assert_security_headers(self, duplicate_origin)

    def test_only_get_and_head_allowed(self) -> None:
        for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT", "PROPFIND"):
            with self.subTest(method=method):
                response = http_request(self.port, method, "/static/app.js")
                self.assertEqual(response.status, 405)
                self.assertEqual(response.headers.get("allow"), "GET, HEAD")
                self.assertNotIn(b"static-js", response.body)
                assert_security_headers(self, response)

    def test_unknown_route_is_404_with_headers(self) -> None:
        response = http_request(self.port, "GET", "/does-not-exist")
        self.assertEqual(response.status, 404)
        self.assertEqual(response.body, b"Not Found\n")
        assert_security_headers(self, response)

    def test_query_is_ignored_and_stripped_redacted_from_logs(self) -> None:
        before = len(self.log_lines)
        response = http_request(
            self.port,
            "GET",
            f"/static/app.js?token={CANARY_TOKEN}&session={CANARY_SESSION}",
        )
        self.assertEqual(response.status, 200)
        self.assertIn(b"static-js", response.body)
        assert_no_canaries(self, response.body.decode("utf-8", "replace"))
        logs = "".join(self.log_lines[before:])
        assert_no_canaries(self, logs)
        self.assertNotIn("?", logs)
        self.assertNotIn("token=", logs)
        self.assertIn("/static/app.js", logs)
        self.assertIn("200", logs)

    def test_log_sanitizer_redacts_canaries_controls_and_queries(self) -> None:
        sanitized = HARNESS.sanitize_log_path(
            f"/static/{CANARY_SESSION}/{CANARY_NON_SES}/file?token={CANARY_TOKEN}\x00"
        )
        assert_no_canaries(self, sanitized)
        self.assertNotIn("?", sanitized)
        self.assertNotIn("\x00", sanitized)
        line = HARNESS.format_log_line("GET", f"/x/{CANARY_TOKEN}?a=b\r\n", 403)
        self.assertEqual(line.count("\n"), 1)
        self.assertTrue(line.endswith("403\n"))
        assert_no_canaries(self, line)
        self.assertNotIn("a=b", line)
        self.assertEqual(HARNESS.sanitize_log_method("BAD\nMETHOD"), "<method>")
        self.assertEqual(HARNESS.sanitize_log_method("get"), "GET")

    def test_no_writes_during_requests(self) -> None:
        before = tree_snapshot(self.root)
        requests = [
            ("GET", "/static/app.js"),
            ("HEAD", "/frontend/browser_harness.html"),
            ("GET", "/fixtures/scale-300.json"),
            ("GET", "/frontend/manifest.json"),
            ("GET", "/static/../.env"),
            ("GET", "/static/link-token.js"),
            ("GET", "/.opencode/plugins/.runtime-token"),
        ]
        for method, target in requests:
            response = http_request(self.port, method, target)
            self.assertIn(response.status, (200, 403, 404))
        self.assertEqual(tree_snapshot(self.root), before)


class HarnessSymlinkAndRealRepoNegativeTests(unittest.TestCase):
    def test_symlinked_allowlisted_fixture_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build_temp_repo(root, scale_fixture_symlink=True)
            logs: list[str] = []
            config = HARNESS.HarnessConfig(repo_root=root, port=0)
            with HARNESS.HarnessServer(config, log_callback=logs.append) as server:
                response = http_request(server.port, "GET", "/fixtures/scale-300.json")
                self.assertIn(response.status, (403, 404))
                self.assertNotIn(CANARY_ENV.encode(), response.body)
                assert_no_canaries(self, response.body.decode("utf-8", "replace"))
                assert_no_canaries(self, "".join(logs))
                assert_security_headers(self, response)

    def test_real_repository_negative_paths_and_allowed_fixture(self) -> None:
        logs: list[str] = []
        config = HARNESS.HarnessConfig(repo_root=REPO_ROOT, port=0)
        with HARNESS.HarnessServer(config, log_callback=logs.append) as server:
            for target in (
                "/.opencode/plugins/.runtime-token",
                "/.autonomous/projects/20261230-phase-2-phase-3-autonomous-orche/state.json",
                "/.env",
                "/static/../.opencode/plugins/.runtime-token",
                "/fixtures/../.autonomous/projects/20261230-phase-2-phase-3-autonomous-orche/state.json",
                "/static/",
                "/frontend/cases/",
            ):
                with self.subTest(target=target):
                    response = http_request(server.port, "GET", target)
                    self.assertIn(response.status, (403, 404))
                    self.assertIn(response.body, (b"Forbidden\n", b"Not Found\n"))
                    assert_security_headers(self, response)
            fixture_response = http_request(server.port, "GET", "/fixtures/scale-300.json")
            self.assertEqual(fixture_response.status, 200)
            self.assertEqual(
                fixture_response.body,
                REAL_SCALE_FIXTURE.read_bytes(),
                "harness must serve the exact canonical scale fixture JSON",
            )
            html_response = http_request(server.port, "GET", "/frontend/browser_harness.html")
            self.assertEqual(html_response.status, 200)
            self.assertEqual(
                html_response.body,
                (FRONTEND_DIR / "browser_harness.html").read_bytes(),
            )
            manifest_response = http_request(server.port, "GET", "/frontend/manifest.json")
            self.assertEqual(manifest_response.status, 200)
            manifest = json.loads(manifest_response.body.decode("utf-8"))
            self.assertIsInstance(manifest["cases"], list)
            logs_text = "".join(logs)
            self.assertNotIn(".runtime-token", logs_text)
            self.assertNotIn("state.json", logs_text)
            self.assertNotIn("20261230-phase-2-phase-3-autonomous-orche", logs_text)


class FrontendStaticAndNodeTests(unittest.TestCase):
    def test_browser_harness_html_has_no_inline_or_external_resources(self) -> None:
        html = (FRONTEND_DIR / "browser_harness.html").read_text(encoding="utf-8")
        self.assertIn('data-testkit-boot="browser-harness"', html)
        self.assertIn('<script type="module" src="/frontend/testkit.mjs"></script>', html)
        self.assertNotRegex(html, r"(?i)\b(?:src|href)\s*=\s*[\"']https?://")
        self.assertNotRegex(html, r"(?i)\son[a-z]+\s*=")
        self.assertNotRegex(html, r"(?i)\bstyle\s*=")
        scripts = re.findall(r"<script\b[^>]*>(.*?)</script>", html, flags=re.IGNORECASE | re.DOTALL)
        self.assertEqual(len(scripts), 1)
        self.assertEqual(scripts[0].strip(), "")
        for element_id in (
            "harness-status",
            "harness-summary",
            "harness-total",
            "harness-passed",
            "harness-failed",
            "harness-results",
        ):
            self.assertIn(f'id="{element_id}"', html)
        self.assertIn("Node.js", html)
        self.assertIn("run_browser_harness.py", html)

    def test_fixture_loader_and_testkit_are_zero_dependency_and_allowlisted(self) -> None:
        fixture_loader = (FRONTEND_DIR / "fixture_loader.mjs").read_text(encoding="utf-8")
        self.assertIn('"/fixtures/scale-300.json"', fixture_loader)
        self.assertIn("node:fs/promises", fixture_loader)
        self.assertNotRegex(fixture_loader, r"https?://")
        self.assertNotIn("package.json", fixture_loader)
        testkit = (FRONTEND_DIR / "testkit.mjs").read_text(encoding="utf-8")
        self.assertNotRegex(testkit, r"https?://")
        for unsafe in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            self.assertNotIn(unsafe, testkit)
        runner = (FRONTEND_DIR / "run_node_tests.mjs").read_text(encoding="utf-8")
        self.assertIn("Node.js >= 20", runner)
        self.assertIn("run_browser_harness.py", runner)

    def test_node_syntax_checks_when_available(self) -> None:
        node = find_node()
        if node is None:
            self.skipTest("Node.js unavailable; restricted browser harness is the documented fallback")
        executable, _, _ = node
        for path in (
            FRONTEND_DIR / "testkit.mjs",
            FRONTEND_DIR / "fixture_loader.mjs",
            FRONTEND_DIR / "run_node_tests.mjs",
        ):
            with self.subTest(path=path.name):
                completed = subprocess.run(
                    [executable, "--check", str(path)],
                    capture_output=True,
                    text=True,
                    timeout=20,
                    check=False,
                )
                self.assertEqual(
                    completed.returncode,
                    0,
                    f"node --check failed: {completed.stdout}\n{completed.stderr}",
                )

    def test_fixture_loader_node_fs_and_browser_fetch_branches(self) -> None:
        node = find_node()
        if node is None:
            self.skipTest("Node.js unavailable; restricted browser harness is the documented fallback")
        executable, major, version = node
        if major < 20:
            self.skipTest(f"Node.js {version} < 20; use the restricted browser harness fallback")
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "check_fixture_loader.mjs"
            fixture_loader_url = (FRONTEND_DIR / "fixture_loader.mjs").as_uri()
            fixture_path = str(REAL_SCALE_FIXTURE)
            script.write_text(
                f"""
import {{ readFile }} from "node:fs/promises";
import {{ loadScaleFixture, SCALE_FIXTURE_URL }} from {json.dumps(fixture_loader_url)};

const raw = JSON.parse(await readFile({json.dumps(fixture_path)}, "utf8"));
if (SCALE_FIXTURE_URL !== "/fixtures/scale-300.json") {{
  throw new Error("unexpected fixture URL constant");
}}
const nodeLoaded = await loadScaleFixture();
if (JSON.stringify(nodeLoaded.counts) !== JSON.stringify(raw.counts)) {{
  throw new Error("node fs branch counts mismatch");
}}
if (Object.keys(nodeLoaded).length !== Object.keys(raw).length) {{
  throw new Error("node fs branch key count mismatch");
}}

const originalWindow = globalThis.window;
const originalFetch = globalThis.fetch;
let requestedUrl = null;
let requestedOptions = null;
globalThis.window = {{}};
globalThis.fetch = async (url, options) => {{
  requestedUrl = url;
  requestedOptions = options;
  return {{ ok: true, status: 200, json: async () => raw }};
}};
try {{
  const browserLoaded = await loadScaleFixture();
  if (requestedUrl !== "/fixtures/scale-300.json") {{
    throw new Error("browser branch requested wrong URL: " + requestedUrl);
  }}
  if (!requestedOptions || requestedOptions.method !== "GET" || requestedOptions.credentials !== "same-origin") {{
    throw new Error("browser branch used unsafe fetch options");
  }}
  if (JSON.stringify(browserLoaded.counts) !== JSON.stringify(raw.counts)) {{
    throw new Error("browser branch counts mismatch");
  }}
}} finally {{
  if (originalWindow === undefined) {{
    delete globalThis.window;
  }} else {{
    globalThis.window = originalWindow;
  }}
  if (originalFetch === undefined) {{
    delete globalThis.fetch;
  }} else {{
    globalThis.fetch = originalFetch;
  }}
}}
console.log("PASS fixture_loader node+browser-mock");
""",
                encoding="utf-8",
            )
            completed = subprocess.run(
                [executable, str(script)],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(
                completed.returncode,
                0,
                f"fixture_loader node check failed:\n{completed.stdout}\n{completed.stderr}",
            )
            self.assertIn("PASS fixture_loader node+browser-mock", completed.stdout)

    def test_node_runner_executes_discovered_cases_and_reports_counts(self) -> None:
        node = find_node()
        if node is None:
            self.skipTest("Node.js unavailable; restricted browser harness is the documented fallback")
        executable, major, version = node
        if major < 20:
            self.skipTest(f"Node.js {version} < 20; use the restricted browser harness fallback")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            temp_frontend = root / "dashboard" / "tests" / "frontend"
            cases_dir = temp_frontend / "cases"
            cases_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(FRONTEND_DIR / "testkit.mjs", temp_frontend / "testkit.mjs")
            shutil.copyfile(
                FRONTEND_DIR / "fixture_loader.mjs", temp_frontend / "fixture_loader.mjs"
            )
            temp_fixtures = root / "dashboard" / "tests" / "fixtures"
            temp_fixtures.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REAL_SCALE_FIXTURE, temp_fixtures / "scale-300.json")
            case_file = cases_dir / "sample.cases.mjs"
            case_file.write_text(
                """
import { assertEqual, assertTrue, test } from "../testkit.mjs";
import { loadScaleFixture } from "../fixture_loader.mjs";

test("sample arithmetic", () => {
  assertEqual(1 + 1, 2);
});

test("scale fixture counts", async () => {
  const fixture = await loadScaleFixture();
  assertTrue(fixture && typeof fixture === "object");
  assertEqual(fixture.counts.tasks, 300);
  assertEqual(fixture.counts.waves, 20);
});

export const cases = [
  {
    name: "exported case",
    fn: () => {
      assertEqual("a".toUpperCase(), "A");
    },
  },
];
""",
                encoding="utf-8",
            )
            runner = FRONTEND_DIR / "run_node_tests.mjs"
            completed = subprocess.run(
                [executable, str(runner), "--frontend-root", str(temp_frontend)],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(
                completed.returncode,
                0,
                f"node runner failed:\n{completed.stdout}\n{completed.stderr}",
            )
            self.assertIn("PASS: sample arithmetic", completed.stdout)
            self.assertIn("PASS: scale fixture counts", completed.stdout)
            self.assertIn("PASS: exported case", completed.stdout)
            self.assertIn("RESULT total=3 passed=3 failed=0", completed.stdout)

            failing_file = cases_dir / "failing.cases.mjs"
            failing_file.write_text(
                """
import { assertEqual, test } from "../testkit.mjs";

test("intentional failure case", () => {
  assertEqual(2, 3);
});
""",
                encoding="utf-8",
            )
            failed = subprocess.run(
                [executable, str(runner), "--frontend-root", str(temp_frontend)],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(failed.returncode, 1)
            self.assertIn("FAIL: intentional failure case", failed.stdout)
            self.assertIn("RESULT total=4 passed=3 failed=1", failed.stdout)

    def test_node_runner_executes_node_wrappers_when_present(self) -> None:
        node = find_node()
        if node is None:
            self.skipTest("Node.js unavailable; restricted browser harness is the documented fallback")
        executable, major, version = node
        if major < 20:
            self.skipTest(f"Node.js {version} < 20; use the restricted browser harness fallback")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            temp_frontend = root / "dashboard" / "tests" / "frontend"
            node_dir = temp_frontend / "node"
            node_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(FRONTEND_DIR / "testkit.mjs", temp_frontend / "testkit.mjs")
            wrapper = node_dir / "wrapper.test.mjs"
            wrapper.write_text(
                """
import test from "node:test";
import assert from "node:assert/strict";

test("wrapper case passes", () => {
  assert.equal(2 + 2, 4);
});
""",
                encoding="utf-8",
            )
            completed = subprocess.run(
                [
                    executable,
                    str(FRONTEND_DIR / "run_node_tests.mjs"),
                    "--frontend-root",
                    str(temp_frontend),
                ],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(
                completed.returncode,
                0,
                f"node wrapper runner failed:\n{completed.stdout}\n{completed.stderr}",
            )
            self.assertIn("Running 1 Node wrapper test file(s)", completed.stdout)
            self.assertIn("RESULT wrappers=1 exit=0", completed.stdout)

    def test_node_runner_requires_node_20_contract_when_available(self) -> None:
        node = find_node()
        if node is None:
            self.skipTest("Node.js unavailable; restricted browser harness is the documented fallback")
        executable, _, version = node
        completed = subprocess.run(
            [executable, str(FRONTEND_DIR / "run_node_tests.mjs"), "--help"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("Node.js >= 20", completed.stdout)
        self.assertIn("run_browser_harness.py", completed.stdout)
        self.assertTrue(version)


if __name__ == "__main__":
    unittest.main()
