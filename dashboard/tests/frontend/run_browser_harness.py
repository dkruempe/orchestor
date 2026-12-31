#!/usr/bin/env python3
"""Restricted allowlist-only loopback browser test harness server.

This server exists solely to serve dashboard frontend test assets to a local
browser without Node.js. It is intentionally NOT a general-purpose static
server and never serves the repository root.

Allowlisted routes (GET/HEAD only, no query semantics, no directory listings):
  /                               -> dashboard/tests/frontend/browser_harness.html
  /browser_harness.html           -> dashboard/tests/frontend/browser_harness.html
  /frontend/manifest.json         -> discovered allowlisted cases/*.cases.mjs manifest
  /frontend/<path>                -> dashboard/tests/frontend/<path>
  /static/<path>                  -> dashboard/static/<path>
  /fixtures/<name>                -> explicit in-memory fixture allowlist only
                                     (default: scale-300.json -> fixtures/scale-300.json)

Security properties:
  * binds loopback hosts only (127.0.0.1 or ::1) on an ephemeral/default port;
  * validates Host against the active loopback origin and same-origin Origin;
  * serves only allowlisted roots and explicit fixture JSON files;
  * rejects traversal, encoded paths, backslashes, NUL/control characters,
    duplicate slashes, absolute/Windows paths, dotfiles, secret/env/token/state
    paths, symlinks, non-regular files and directory listings before reading;
  * uses realpath containment plus O_NOFOLLOW/lstat component traversal;
  * emits strict CSP/security headers and Cache-Control: no-store on every
    response, with no CORS headers and no cookies;
  * writes no files and logs sanitized request lines only (queries stripped,
    control characters removed, session/token/canary-like values redacted).

Explicit Node.js fallback documentation:
  When Node.js >= 20 is available, run frontend tests with:
      node dashboard/tests/frontend/run_node_tests.mjs
  or `node --test dashboard/tests/frontend/node/*.test.mjs`.
  When Node.js is unavailable, start this restricted server:
      python3 -B dashboard/tests/frontend/run_browser_harness.py
  and open the printed loopback URL (browser_harness.html). The browser harness
  loads testkit.mjs, discovers cases via /frontend/manifest.json and displays
  explicit PASS/FAIL totals without installing any packages or using network
  resources outside the loopback server.
"""
from __future__ import annotations

import argparse
import errno
import json
import os
import re
import socket
import stat
import sys
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, Mapping

DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_HOST = "127.0.0.1"
LOOPBACK_BIND_HOSTS = ("127.0.0.1", "::1")
LOOPBACK_HOST_NAMES = ("127.0.0.1", "localhost", "::1")
ALLOWED_METHODS = ("GET", "HEAD")
DEFAULT_FIXTURE_ALLOWLIST: dict[str, str] = {"scale-300.json": "scale-300.json"}

MAX_PATH_LENGTH = 2048
MAX_RAW_TARGET_LENGTH = 4096
MAX_ASSET_BYTES = 8 * 1024 * 1024
MAX_LOG_PATH_LENGTH = 300

CONTENT_SECURITY_POLICY = (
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
SECURITY_HEADERS: dict[str, str] = {
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Cross-Origin-Resource-Policy": "same-origin",
    "X-Permitted-Cross-Domain-Policies": "none",
}
ASSET_MIME_TYPES: dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8",
}

_SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$")
_CASE_FILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.cases\.mjs$")
_SECRET_BASENAMES = frozenset(
    {".netrc", ".npmrc", "secrets.yaml", "secrets.yml", "credentials.json"}
)
_SECRET_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".p8", ".jks")
_SECRET_PREFIXES = ("id_rsa", "id_ed25519", "id_ecdsa", "id_dsa")

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_WHITESPACE_RE = re.compile(r"\s+")
_SESSION_RE = re.compile(r"ses_[A-Za-z0-9_-]+")
_KV_SECRET_RE = re.compile(
    r"(?i)(token|secret|password|passwd|session|credential|key)([=/:_-])[A-Za-z0-9._-]+"
)
_CANARY_RE = re.compile(r"(?i)[A-Za-z0-9_-]*canary[A-Za-z0-9_-]*")
_LONG_HEX_RE = re.compile(r"\b[0-9a-fA-F]{16,}\b")
_LONG_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{24,}")
_SENSITIVE_SEGMENT_HINTS = ("token", "secret", "password", "credential", "session", "state", "env")

_O_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
_O_BINARY = getattr(os, "O_BINARY", 0)


class _Forbidden(Exception):
    """Path/route rejected before reading content."""


class _NotFound(Exception):
    """Allowlisted route or regular file does not exist."""


class _TooLarge(Exception):
    """Allowlisted asset exceeds the harness size cap."""


class _HttpReject(Exception):
    def __init__(self, status: int, body: bytes):
        super().__init__(status)
        self.status = status
        self.body = body


# --------------------------------------------------------------------------- path policy


def is_forbidden_segment(segment: str) -> bool:
    """True for dotfiles, secret/env/token/state names and unsafe segments."""
    if not isinstance(segment, str) or not segment:
        return True
    lower = segment.lower()
    if segment.startswith("."):
        return True
    if _SEGMENT_RE.fullmatch(segment) is None:
        return True
    if "state.json" in lower:
        return True
    if lower in _SECRET_BASENAMES:
        return True
    if any(lower.endswith(suffix) for suffix in _SECRET_SUFFIXES):
        return True
    if any(lower.startswith(prefix) for prefix in _SECRET_PREFIXES):
        return True
    if lower == ".env" or lower.startswith(".env.") or lower.endswith(".env") or ".env." in lower:
        return True
    if "token" in lower or "secret" in lower or "credential" in lower or "password" in lower:
        return True
    return False


def validate_asset_relpath(raw_rel: str) -> list[str]:
    """Validate a relative asset path without touching the filesystem."""
    if not isinstance(raw_rel, str) or not raw_rel:
        raise _Forbidden
    if len(raw_rel) > MAX_PATH_LENGTH:
        raise _Forbidden
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_rel):
        raise _Forbidden
    if "%" in raw_rel or "\\" in raw_rel:
        raise _Forbidden
    if raw_rel.startswith("/") or raw_rel.endswith("/") or "//" in raw_rel:
        raise _Forbidden
    if re.match(r"^[A-Za-z]:", raw_rel):
        raise _Forbidden
    segments = raw_rel.split("/")
    if any(segment in ("", ".", "..") for segment in segments):
        raise _Forbidden
    if any(is_forbidden_segment(segment) for segment in segments):
        raise _Forbidden
    return segments


def parse_request_target(raw_target: str) -> str:
    """Validate the raw request target and return a normalized path (query ignored)."""
    if not isinstance(raw_target, str) or not raw_target:
        raise _Forbidden
    if len(raw_target) > MAX_RAW_TARGET_LENGTH:
        raise _Forbidden
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_target):
        raise _Forbidden
    if not raw_target.startswith("/") or raw_target.startswith("//"):
        raise _Forbidden
    path = raw_target.split("?", 1)[0]
    if not path.startswith("/") or "#" in path:
        raise _Forbidden
    if len(path) > MAX_PATH_LENGTH:
        raise _Forbidden
    if path == "/":
        return "/"
    if path.endswith("/") or "//" in path:
        raise _Forbidden
    if "%" in path or "\\" in path:
        raise _Forbidden
    segments = validate_asset_relpath(path[1:])
    return "/" + "/".join(segments)


# --------------------------------------------------------------------------- safe file access


def _is_within(root_real: str, candidate: str) -> bool:
    try:
        return os.path.commonpath([root_real, candidate]) == root_real
    except ValueError:
        return False


def _map_open_error(exc: OSError) -> Exception:
    if exc.errno == errno.ELOOP:
        return _Forbidden()
    if exc.errno in (errno.ENOENT, errno.ENOTDIR):
        return _NotFound()
    return _Forbidden()


def read_safe_asset(root: Path, segments: list[str], max_bytes: int) -> bytes:
    """Read a regular asset inside ``root`` with realpath/O_NOFOLLOW containment.

    Rejects symlink components, symlink targets, directories and non-regular
    files before reading.  Never follows links outside the allowlisted root.
    """
    try:
        root_real = os.path.realpath(str(root), strict=True)
    except OSError as exc:
        raise _NotFound() from None
    if not os.path.isdir(root_real):
        raise _NotFound()

    candidate = os.path.join(root_real, *segments)
    try:
        real_candidate = os.path.realpath(candidate, strict=True)
    except FileNotFoundError:
        raise _NotFound() from None
    except (OSError, RuntimeError):
        raise _Forbidden() from None
    if not _is_within(root_real, real_candidate):
        raise _Forbidden()

    flags_dir_open = os.O_RDONLY | _O_DIRECTORY | _O_CLOEXEC
    flags_dir_nofollow = flags_dir_open | _O_NOFOLLOW
    flags_file_nofollow = os.O_RDONLY | _O_NOFOLLOW | _O_CLOEXEC | _O_BINARY

    cur_fd: int | None = None
    file_fd: int | None = None
    try:
        try:
            cur_fd = os.open(root_real, flags_dir_open)
        except OSError as exc:
            raise _map_open_error(exc) from None
        for segment in segments[:-1]:
            try:
                st = os.stat(segment, dir_fd=cur_fd, follow_symlinks=False)
            except OSError as exc:
                raise _map_open_error(exc) from None
            if stat.S_ISLNK(st.st_mode):
                raise _Forbidden()
            if not stat.S_ISDIR(st.st_mode):
                raise _NotFound()
            try:
                next_fd = os.open(segment, flags_dir_nofollow, dir_fd=cur_fd)
            except OSError as exc:
                raise _map_open_error(exc) from None
            os.close(cur_fd)
            cur_fd = next_fd
        final_name = segments[-1]
        try:
            final_lstat = os.stat(final_name, dir_fd=cur_fd, follow_symlinks=False)
        except OSError as exc:
            raise _map_open_error(exc) from None
        if stat.S_ISLNK(final_lstat.st_mode):
            raise _Forbidden()
        if stat.S_ISDIR(final_lstat.st_mode) or not stat.S_ISREG(final_lstat.st_mode):
            raise _Forbidden()
        try:
            file_fd = os.open(final_name, flags_file_nofollow, dir_fd=cur_fd)
        except OSError as exc:
            raise _map_open_error(exc) from None
        st = os.fstat(file_fd)
        if not stat.S_ISREG(st.st_mode):
            raise _Forbidden()
        if st.st_size > max_bytes:
            raise _TooLarge()
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(file_fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise _TooLarge()
            chunks.append(chunk)
        return b"".join(chunks)
    except OSError:
        raise _Forbidden() from None
    finally:
        if file_fd is not None:
            try:
                os.close(file_fd)
            except OSError:
                pass
        if cur_fd is not None:
            try:
                os.close(cur_fd)
            except OSError:
                pass


def discover_case_modules(frontend_root: Path) -> list[str]:
    """Return manifest URLs for allowlisted regular case modules (never symlinks)."""
    try:
        frontend_real = os.path.realpath(str(frontend_root), strict=True)
    except OSError:
        return []
    if not os.path.isdir(frontend_real):
        return []
    cases_dir = os.path.join(frontend_real, "cases")
    if os.path.islink(cases_dir) or not os.path.isdir(cases_dir):
        return []
    try:
        cases_real = os.path.realpath(cases_dir, strict=True)
    except OSError:
        return []
    if not _is_within(frontend_real, cases_real):
        return []
    try:
        names = sorted(os.listdir(cases_real))
    except OSError:
        return []
    discovered: list[str] = []
    for name in names:
        if _CASE_FILE_RE.fullmatch(name) is None:
            continue
        if is_forbidden_segment(name):
            continue
        candidate = os.path.join(cases_real, name)
        try:
            st = os.lstat(candidate)
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode):
            continue
        try:
            real_candidate = os.path.realpath(candidate, strict=True)
        except OSError:
            continue
        if not _is_within(cases_real, real_candidate):
            continue
        discovered.append(f"/frontend/cases/{name}")
    return discovered


# --------------------------------------------------------------------------- sanitized logging


def sanitize_log_path(raw_target: object) -> str:
    """Strip queries/control chars and redact session/token/canary-like values."""
    if not isinstance(raw_target, str):
        raw_target = str(raw_target if raw_target is not None else "")
    target = raw_target.split("?", 1)[0].split("#", 1)[0]
    if "%" in target:
        return "<encoded-target>"
    target = _CONTROL_RE.sub("", target)
    target = _WHITESPACE_RE.sub("_", target)
    target = _SESSION_RE.sub("ses_<redacted>", target)
    target = _KV_SECRET_RE.sub(r"\1\2<redacted>", target)
    target = _CANARY_RE.sub("<redacted>", target)
    target = _LONG_HEX_RE.sub("<redacted>", target)
    target = _LONG_TOKEN_RE.sub("<redacted>", target)
    segments = target.split("/")
    sanitized_segments = []
    for segment in segments:
        lower = segment.lower()
        if any(hint in lower for hint in _SENSITIVE_SEGMENT_HINTS):
            sanitized_segments.append("<redacted>")
        else:
            sanitized_segments.append(segment)
    target = "/".join(sanitized_segments)
    if not target:
        target = "/"
    if len(target) > MAX_LOG_PATH_LENGTH:
        target = target[: MAX_LOG_PATH_LENGTH - 3] + "..."
    return target


def sanitize_log_method(raw_method: object) -> str:
    raw = str(raw_method if raw_method is not None else "")
    if _CONTROL_RE.search(raw):
        return "<method>"
    text = raw.strip()
    if re.fullmatch(r"[A-Za-z]{1,16}", text):
        return text.upper()
    return "<method>"


def format_log_line(method: object, target: object, status: object) -> str:
    status_text = str(status) if isinstance(status, int) else "-"
    return f"[harness] {sanitize_log_method(method)} {sanitize_log_path(target)} {status_text}\n"


# --------------------------------------------------------------------------- configuration


def _normalize_fixture_allowlist(allowlist: Mapping[str, str]) -> dict[str, str]:
    if not isinstance(allowlist, Mapping) or not allowlist:
        raise ValueError("fixture allowlist must be a non-empty mapping")
    normalized: dict[str, str] = {}
    for key, mapped in allowlist.items():
        try:
            key_text = "/".join(validate_asset_relpath(key))
            mapped_text = "/".join(validate_asset_relpath(mapped))
        except _Forbidden:
            raise ValueError("invalid fixture allowlist entry") from None
        if not key_text.lower().endswith(".json") or not mapped_text.lower().endswith(".json"):
            raise ValueError("fixture allowlist entries must be explicit JSON files")
        normalized[key_text] = mapped_text
    return normalized


@dataclass(frozen=True)
class HarnessConfig:
    """Allowlist-only harness roots and loopback listener configuration."""

    repo_root: Path = DEFAULT_REPO_ROOT
    static_root: Path | None = None
    frontend_root: Path | None = None
    fixtures_root: Path | None = None
    fixture_allowlist: Mapping[str, str] = field(
        default_factory=lambda: dict(DEFAULT_FIXTURE_ALLOWLIST)
    )
    host: str = DEFAULT_HOST
    port: int = 0
    max_asset_bytes: int = MAX_ASSET_BYTES

    def __post_init__(self) -> None:
        if self.host not in LOOPBACK_BIND_HOSTS:
            raise ValueError("harness host must be a loopback bind address (127.0.0.1 or ::1)")
        if (
            isinstance(self.port, bool)
            or not isinstance(self.port, int)
            or not 0 <= self.port <= 65535
        ):
            raise ValueError("harness port must be an integer between 0 and 65535")
        if (
            isinstance(self.max_asset_bytes, bool)
            or not isinstance(self.max_asset_bytes, int)
            or self.max_asset_bytes <= 0
        ):
            raise ValueError("max_asset_bytes must be a positive integer")
        repo_root = Path(self.repo_root).expanduser().resolve(strict=False)
        static_root = (
            Path(self.static_root).expanduser()
            if self.static_root is not None
            else repo_root / "dashboard" / "static"
        )
        frontend_root = (
            Path(self.frontend_root).expanduser()
            if self.frontend_root is not None
            else repo_root / "dashboard" / "tests" / "frontend"
        )
        fixtures_root = (
            Path(self.fixtures_root).expanduser()
            if self.fixtures_root is not None
            else repo_root / "dashboard" / "tests" / "fixtures"
        )
        object.__setattr__(self, "repo_root", repo_root)
        object.__setattr__(self, "static_root", static_root.resolve(strict=False))
        object.__setattr__(self, "frontend_root", frontend_root.resolve(strict=False))
        object.__setattr__(self, "fixtures_root", fixtures_root.resolve(strict=False))
        object.__setattr__(
            self, "fixture_allowlist", _normalize_fixture_allowlist(self.fixture_allowlist)
        )


# --------------------------------------------------------------------------- HTTP handler


class HarnessRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "DashboardHarness/1.0"
    sys_version = ""
    timeout = 5.0

    server: "HarnessServer"

    # Suppress BaseHTTPRequestHandler's default stderr logging (unsanitized).
    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - stdlib signature
        return

    def log_request(self, code: object = "-", size: object = "-") -> None:
        return

    def log_error(self, format: str, *args: object) -> None:  # noqa: A002 - stdlib signature
        return

    def version_string(self) -> str:
        return self.server_version

    def __getattr__(self, name: str):
        if name.startswith("do_"):
            return self._handle_any_method
        raise AttributeError(name)

    def do_GET(self) -> None:
        self._handle_request()

    def do_HEAD(self) -> None:
        self._handle_request()

    def _handle_any_method(self) -> None:
        self._handle_request()

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        # Sanitized fallback for malformed requests / unsupported protocol versions.
        status = int(code) if isinstance(code, int) and 400 <= code < 600 else 400
        if status in (414, 431):
            status = 400
        self._send_plain(
            status,
            b"Bad Request\n" if status == 400 else b"Request Rejected\n",
            log_method=getattr(self, "command", "") or "",
            log_target=getattr(self, "path", "") or "",
        )

    def _allowed_hosts(self) -> set[str]:
        port = self.server.port
        return {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}

    def _validate_host(self) -> None:
        values = self.headers.get_all("Host") if self.headers is not None else None
        if not values or len(values) != 1:
            raise _HttpReject(403, b"Forbidden\n")
        raw = values[0].strip()
        if not raw or " " in raw or "," in raw or raw.lower() not in self._allowed_hosts():
            raise _HttpReject(403, b"Forbidden\n")

    def _validate_origin(self) -> None:
        values = (self.headers.get_all("Origin") if self.headers is not None else None) or []
        if not values:
            return
        if len(values) != 1:
            raise _HttpReject(403, b"Forbidden\n")
        raw = values[0].strip()
        allowed_origins = {f"http://{authority}" for authority in self._allowed_hosts()}
        if not raw or " " in raw or "," in raw or raw.lower() not in allowed_origins:
            raise _HttpReject(403, b"Forbidden\n")

    def _resolve_route(self, normalized_path: str) -> tuple[str, object]:
        config = self.server.config
        if normalized_path in ("/", "/browser_harness.html"):
            return (
                "file",
                (config.frontend_root, ["browser_harness.html"], ASSET_MIME_TYPES[".html"]),
            )
        if normalized_path == "/frontend/manifest.json":
            return ("manifest", None)
        if normalized_path.startswith("/frontend/"):
            segments = validate_asset_relpath(normalized_path[len("/frontend/"):])
            mime = self._mime_for(segments)
            return ("file", (config.frontend_root, segments, mime))
        if normalized_path.startswith("/static/"):
            segments = validate_asset_relpath(normalized_path[len("/static/"):])
            mime = self._mime_for(segments)
            return ("file", (config.static_root, segments, mime))
        if normalized_path.startswith("/fixtures/"):
            fixture_name = normalized_path[len("/fixtures/"):]
            mapped = config.fixture_allowlist.get(fixture_name)
            if mapped is None:
                raise _NotFound()
            segments = validate_asset_relpath(mapped)
            if not mapped.lower().endswith(".json"):
                raise _Forbidden()
            return ("file", (config.fixtures_root, segments, ASSET_MIME_TYPES[".json"]))
        raise _NotFound()

    @staticmethod
    def _mime_for(segments: list[str]) -> str:
        extension = os.path.splitext(segments[-1])[1].lower()
        mime = ASSET_MIME_TYPES.get(extension)
        if mime is None:
            raise _Forbidden()
        return mime

    def _raw_request_target(self) -> str:
        # Python's http.server may normalize self.path (for example collapsing
        # a leading double slash). Validate the raw request-line target too so
        # duplicate-slash/traversal probes are rejected before routing.
        requestline = getattr(self, "requestline", "") or ""
        parts = requestline.split()
        if len(parts) >= 2:
            return parts[1]
        return getattr(self, "path", "") or ""

    def _handle_request(self) -> None:
        method = getattr(self, "command", "") or ""
        target = self._raw_request_target()
        try:
            self._validate_host()
            self._validate_origin()
        except _HttpReject as exc:
            self._send_plain(
                exc.status, exc.body, log_method=method, log_target=target, allow=False
            )
            return
        if method not in ALLOWED_METHODS:
            self._send_plain(
                405, b"Method Not Allowed\n", log_method=method, log_target=target, allow=True
            )
            return
        head = method == "HEAD"
        try:
            normalized_path = parse_request_target(target)
            route_kind, payload = self._resolve_route(normalized_path)
            if route_kind == "manifest":
                cases = discover_case_modules(self.server.config.frontend_root)
                body = (
                    json.dumps(
                        {"cases": cases, "count": len(cases)},
                        sort_keys=True,
                        separators=(",", ":"),
                    ).encode("utf-8")
                    + b"\n"
                )
                self._send_bytes(
                    200,
                    body,
                    "application/json; charset=utf-8",
                    head=head,
                    log_method=method,
                    log_target=target,
                )
                return
            root, segments, mime = payload  # type: ignore[misc]
            data = read_safe_asset(root, segments, self.server.config.max_asset_bytes)
            self._send_bytes(
                200, data, mime, head=head, log_method=method, log_target=target
            )
        except _HttpReject as exc:
            self._send_plain(exc.status, exc.body, log_method=method, log_target=target)
        except _NotFound:
            self._send_plain(404, b"Not Found\n", log_method=method, log_target=target)
        except _Forbidden:
            self._send_plain(403, b"Forbidden\n", log_method=method, log_target=target)
        except _TooLarge:
            self._send_plain(413, b"Payload Too Large\n", log_method=method, log_target=target)
        except Exception:
            self._send_plain(
                500, b"Internal Server Error\n", log_method=method, log_target=target
            )

    def _send_plain(
        self,
        status: int,
        body: bytes,
        *,
        log_method: object,
        log_target: object,
        allow: bool = False,
    ) -> None:
        head = (getattr(self, "command", "") or "").upper() == "HEAD"
        self._send_bytes(
            status,
            body,
            "text/plain; charset=utf-8",
            head=head,
            log_method=log_method,
            log_target=log_target,
            allow=allow,
        )

    def _send_bytes(
        self,
        status: int,
        body: bytes,
        content_type: str,
        *,
        head: bool,
        log_method: object,
        log_target: object,
        allow: bool = False,
    ) -> None:
        try:
            self.send_response(status)
            for name, value in SECURITY_HEADERS.items():
                self.send_header(name, value)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            if allow:
                self.send_header("Allow", "GET, HEAD")
            self.end_headers()
            if not head and body:
                self.wfile.write(body)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.close_connection = True
            self.server.record_log(log_method, log_target, status)


# --------------------------------------------------------------------------- server


class HarnessServer(ThreadingHTTPServer):
    """Loopback-only threaded server bound to an allowlist-only handler."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        config: HarnessConfig,
        *,
        log_callback: Callable[[str], None] | None = None,
    ) -> None:
        if config.host not in LOOPBACK_BIND_HOSTS:
            raise ValueError("harness host must be loopback-only")
        self.config = config
        self.log_callback = log_callback
        self.log_records: list[str] = []
        self._log_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        if ":" in config.host:
            self.address_family = socket.AF_INET6
        super().__init__((config.host, config.port), HarnessRequestHandler)

    @property
    def host(self) -> str:
        return str(self.server_address[0])

    @property
    def port(self) -> int:
        return int(self.server_address[1])

    @property
    def base_url(self) -> str:
        host_part = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host_part}:{self.port}"

    @property
    def harness_url(self) -> str:
        return f"{self.base_url}/frontend/browser_harness.html"

    @property
    def url(self) -> str:
        return self.harness_url

    def record_log(self, method: object, target: object, status: object) -> None:
        line = format_log_line(method, target, status)
        with self._log_lock:
            self.log_records.append(line)
        callback = self.log_callback
        if callback is not None:
            try:
                callback(line)
            except Exception:
                pass
        else:
            try:
                sys.stderr.write(line)
                sys.stderr.flush()
            except OSError:
                pass

    def get_logs_text(self) -> str:
        with self._log_lock:
            return "".join(self.log_records)

    def start_background(self) -> threading.Thread:
        if self._thread is not None and self._thread.is_alive():
            return self._thread
        self._thread = threading.Thread(
            target=self.serve_forever,
            kwargs={"poll_interval": 0.05},
            name="dashboard-browser-harness",
            daemon=True,
        )
        self._thread.start()
        return self._thread

    def stop(self) -> None:
        thread = self._thread
        if thread is not None and thread.is_alive():
            try:
                self.shutdown()
            except Exception:
                pass
        try:
            self.server_close()
        except Exception:
            pass
        if thread is not None:
            thread.join(timeout=5.0)
        self._thread = None

    def __enter__(self) -> "HarnessServer":
        self.start_background()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.stop()

    def handle_error(self, request: object, client_address: object) -> None:
        # Never echo request data, paths or tracebacks for failed connections.
        return


# --------------------------------------------------------------------------- CLI


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Start the restricted allowlist-only loopback browser test harness server. "
            "Serves only explicit test assets; never serves the repository root."
        )
    )
    parser.add_argument(
        "--host",
        default=DEFAULT_HOST,
        choices=LOOPBACK_BIND_HOSTS,
        help="loopback bind address (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=0,
        help="loopback port (default: 0 selects an ephemeral port)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    try:
        config = HarnessConfig(host=args.host, port=args.port)
    except ValueError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    try:
        server = HarnessServer(config)
    except OSError as exc:
        sys.stderr.write(
            f"error: cannot bind harness server on {args.host}:{args.port} "
            f"({exc.strerror or 'unavailable'})\n"
        )
        return 1
    sys.stdout.write(f"Dashboard frontend test harness: {server.harness_url}\n")
    sys.stdout.write(
        "Fallback docs: Node.js >=20 uses `node dashboard/tests/frontend/run_node_tests.mjs`; "
        "this restricted loopback browser harness is the zero-dependency fallback. "
        "Press Ctrl+C to stop.\n"
    )
    sys.stdout.flush()
    try:
        server.serve_forever(poll_interval=0.1)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
