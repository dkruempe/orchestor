"""Hardened loopback-only read-only HTTP server for the dashboard.

Security and protocol properties (contract ``docs/dashboard-api.md`` §3):

* Binds only ``127.0.0.1`` or ``::1`` (validated through ``DashboardConfig``).
* GET/HEAD only; every other method returns structured ``405`` with
  ``Allow: GET, HEAD`` before route handling.
* Exact Host allowlist (``127.0.0.1:<port>``, ``localhost:<port>``,
  ``[::1]:<port>``) and same-origin ``Origin`` validation when present;
  absent/empty/duplicate/foreign/wrong-port Host or foreign Origin -> 403
  structured error.  No CORS, cookies, auth or redirect headers are emitted.
* Bounded request line (8192), headers (16384 / 100), body (65536), path
  (2048), query (2048 / 32 params); oversized line/headers/body -> 413, and
  malformed paths/targets/query-count -> 400 with stable codes.
* Bounded worker/connection semaphore (64 by default; SSE included) with a
  structured 503 refusal when saturated, socket read/write timeouts and
  clean disconnect/shutdown handling.
* Every response (including errors, 304 and SSE) includes the six documented
  security headers.  API/SSE use ``Cache-Control: no-store``; static assets
  use ``public, max-age=60``; strong ETag/``If-None-Match`` 304 is computed
  from freshly built canonical representation bytes (never stale API data).
* Static serving is symlink-free, rejects traversal/dotfiles/secret paths,
  never lists directories and serves only allowlisted extensions/MIME types
  (``.mjs`` -> ``text/javascript; charset=utf-8``).
* Structured error envelopes never contain tracebacks, absolute paths,
  secrets or session IDs; unexpected exceptions become sanitized 500
  ``internal_error`` responses and sanitized stderr logs.
* SSE streams subscribe to the shared broker *before* headers are written;
  capacity/broken broker errors become structured 503 JSON envelopes; HEAD
  never subscribes; write timeouts call ``mark_write_timeout`` and all paths
  unsubscribe/close cleanly in ``finally``.

The factory seam :func:`create_server` accepts an injected
:class:`dashboard.config.DashboardConfig` (``data_root``/``static_root``/
``clock``/``port``/``host``) plus optional registry/adapter/broker/logger and
timeout/cap overrides for tests.  No request path writes files or spawns
subprocesses directly (only W2's read-only adapter bridge may spawn the
sanctioned read-only ``orchctl`` commands).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import select
import socket
import socketserver
import threading
import time
import urllib.parse
from collections.abc import Mapping
from http.server import ThreadingHTTPServer
from typing import Any, Callable, TextIO

from . import errors, logging as request_logging, paths, routes, sse
from .config import (
    ALLOWED_HTTP_METHODS,
    API_NO_STORE_CACHE_CONTROL,
    CONTENT_SECURITY_POLICY,
    DashboardConfig,
    HTTP_CONNECTION_CAP,
    HTTP_MAX_BODY_BYTES,
    HTTP_MAX_HEADERS,
    HTTP_MAX_HEADER_BYTES,
    HTTP_MAX_PATH_LENGTH,
    HTTP_MAX_QUERY_LENGTH,
    HTTP_MAX_QUERY_PARAMS,
    HTTP_MAX_REQUEST_LINE_BYTES,
    HTTP_MAX_WORKERS,
    HTTP_SOCKET_READ_TIMEOUT_SECONDS,
    HTTP_SOCKET_WRITE_TIMEOUT_SECONDS,
    SECURITY_HEADERS,
    STATIC_CACHE_CONTROL,
    STATIC_MIME_TYPES,
)
from .errors import DashboardError
from .logging import RequestLogger
from .orchctl_adapter import OrchctlAdapter

HTTP_JSON_CONTENT_TYPE = "application/json; charset=utf-8"
SSE_POLL_READ_TIMEOUT_SECONDS = 0.2
_MAX_STATIC_PATH_LENGTH = 512
_METHOD_TOKEN_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
_HEADER_NAME_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
_DIGITS_RE = re.compile(r"^[0-9]+$")
_HTTP_VERSIONS = frozenset({"HTTP/1.1", "HTTP/1.0"})
_REASON_PHRASES = {
    200: "OK",
    304: "Not Modified",
    400: "Bad Request",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    413: "Payload Too Large",
    415: "Unsupported Media Type",
    500: "Internal Server Error",
    503: "Service Unavailable",
}


# --------------------------------------------------------------------------- protocol errors / envelopes


class _ProtocolError(Exception):
    """Internal transport-level protocol failure mapped to a structured error."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        details: Mapping[str, Any] | None = None,
        extra_headers: Mapping[str, str] | None = None,
        revision: str | None = None,
    ) -> None:
        self.status = int(status)
        self.code = code
        self.message = message
        self.details = dict(details) if details is not None else None
        self.extra_headers = dict(extra_headers) if extra_headers is not None else None
        self.revision = revision
        super().__init__(message)


def canonical_json_bytes(value: Any) -> bytes:
    """Deterministic UTF-8 JSON bytes used for API bodies and ETag hashing."""
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def etag_for_bytes(body: bytes) -> str:
    """Strong ETag over the exact representation bytes."""
    return '"sha256:' + hashlib.sha256(body).hexdigest() + '"'


def _scrub_error_detail(value: Any, *, data_root: Any = None) -> Any:
    if isinstance(value, str):
        return request_logging.scrub_sensitive_text(value, data_root=data_root, max_length=500)
    if isinstance(value, Mapping):
        return {
            (key if isinstance(key, str) else str(key)): _scrub_error_detail(
                item, data_root=data_root
            )
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_scrub_error_detail(item, data_root=data_root) for item in value]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return request_logging.scrub_sensitive_text(value, data_root=data_root, max_length=500)


def build_error_envelope(
    code: str,
    message: str,
    *,
    status: int | None = None,
    details: Mapping[str, Any] | None = None,
    revision: str | None = None,
    data_root: Any = None,
    clock: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Build the documented sanitized error envelope with strict text scrubbing."""
    envelope = errors.make_error(
        code,
        message,
        status=status,
        revision=revision,
        details=details,
        data_root=data_root,
        clock=clock,
    )
    error = envelope.get("error")
    if isinstance(error, dict):
        scrubbed = request_logging.scrub_sensitive_text(
            error.get("message") or str(code or "error").replace("_", " "),
            data_root=data_root,
            max_length=500,
        )
        error["message"] = scrubbed or str(code or "error").replace("_", " ")
        if "details" in error:
            error["details"] = _scrub_error_detail(error["details"], data_root=data_root)
    return envelope


def _drain_available_input(sock: socket.socket, *, wait: float = 0.0) -> None:
    """Best-effort bounded drain of unread request bytes before closing.

    Prevents a TCP reset from discarding an error response when a rejected
    request carried a small body that the route never read.
    """
    if wait > 0:
        try:
            readable, _writable, _exceptional = select.select([sock], [], [], wait)
        except (OSError, ValueError):
            return
        if not readable:
            return
    try:
        sock.setblocking(False)
    except OSError:
        return
    try:
        for _ in range(16):
            try:
                chunk = sock.recv(65536)
            except (BlockingIOError, InterruptedError):
                break
            except OSError:
                break
            if not chunk:
                break
    finally:
        try:
            sock.setblocking(True)
        except OSError:
            pass


def encode_response_bytes(
    status: int,
    headers: Mapping[str, str],
    body: bytes = b"",
    *,
    include_content_length: bool = True,
    content_length: int | None = None,
) -> bytes:
    """Serialize one HTTP/1.1 response with ``Connection: close``."""
    reason = _REASON_PHRASES.get(status, "Unknown")
    lines = [f"HTTP/1.1 {int(status)} {reason}"]
    for name, value in headers.items():
        lines.append(f"{name}: {value}")
    if include_content_length:
        cl = len(body) if content_length is None else int(content_length)
        lines.append(f"Content-Length: {cl}")
    lines.append("Connection: close")
    head = ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")
    return head + body


# --------------------------------------------------------------------------- socket reader


class _SocketReader:
    """Bounded buffered line/exact reader over a blocking socket with timeout."""

    def __init__(self, sock: socket.socket) -> None:
        self._sock = sock
        self._buf = bytearray()
        self._eof = False

    def _fill(self) -> bool:
        if self._eof:
            return False
        chunk = self._sock.recv(4096)
        if not chunk:
            self._eof = True
            return False
        self._buf.extend(chunk)
        return True

    def read_line(
        self,
        max_line_bytes: int,
        *,
        too_large_message: str,
    ) -> tuple[bytes | None, int]:
        """Return ``(line_without_eol, raw_len)`` or ``(None, 0)`` on clean EOF.

        ``raw_len`` includes the line terminator.  Lines exceeding
        ``max_line_bytes`` (excluding terminator) raise 413.
        """
        while True:
            idx = self._buf.find(b"\n")
            if idx != -1:
                raw = bytes(self._buf[: idx + 1])
                del self._buf[: idx + 1]
                line = raw[:-1]
                if line.endswith(b"\r"):
                    line = line[:-1]
                if b"\r" in line:
                    raise _ProtocolError(400, "invalid_request", "malformed line ending")
                if len(line) > max_line_bytes:
                    raise _ProtocolError(413, "payload_too_large", too_large_message)
                return line, len(raw)
            if len(self._buf) > max_line_bytes + 2:
                raise _ProtocolError(413, "payload_too_large", too_large_message)
            if not self._fill():
                if not self._buf:
                    return None, 0
                raise _ProtocolError(400, "invalid_request", "incomplete request")

    def read_exact(self, length: int) -> bytes:
        data = bytearray()
        remaining = int(length)
        while len(data) < remaining:
            if self._buf:
                take = min(remaining - len(data), len(self._buf))
                data.extend(self._buf[:take])
                del self._buf[:take]
                continue
            if not self._fill():
                raise _ProtocolError(400, "invalid_request", "incomplete request body")
        return bytes(data)


# --------------------------------------------------------------------------- HTTP handler


class DashboardRequestHandler(socketserver.BaseRequestHandler):
    """Single-request-per-connection hardened HTTP handler."""

    server: "DashboardHTTPServer"

    def setup(self) -> None:  # noqa: D401 - socketserver hook
        self._reader = _SocketReader(self.request)
        self._method = ""
        self._target = ""
        self._head = False
        self._header_values: dict[str, list[str]] = {}
        self._status_for_log: int | None = None
        self._response_sent = False
        self._route_pattern_for_log: str | None = None
        self._raw_path_for_log: str | None = None
        self._logged = False

    def handle(self) -> None:
        try:
            self._process()
        except _ProtocolError as exc:
            self._safe_error(
                exc.status,
                exc.code,
                exc.message,
                details=exc.details,
                extra_headers=exc.extra_headers,
                revision=exc.revision,
            )
        except DashboardError as exc:
            self._safe_error(
                exc.status,
                exc.code,
                exc.message,
                details=exc.details,
                revision=exc.revision,
            )
        except socket.timeout:
            # Slow/idle client: close without leaking a worker or a response.
            return
        except (ConnectionError, OSError):
            return
        except Exception as exc:
            self.server.logger.log_internal_error(
                self._method,
                self._raw_path_for_log or "/",
                error_type=type(exc).__name__,
                route_pattern=self._route_pattern_for_log,
            )
            if not self._response_sent:
                self._safe_error(500, "internal_error", "internal server error")
        finally:
            self._log_request_once()

    # ------------------------------------------------------------------ request pipeline

    def _process(self) -> None:
        parsed = self._read_request_line()
        if parsed is None:
            return
        method, target, _version = parsed
        self._method = method
        self._target = target
        raw_target_path = target.split("?", 1)[0]
        self._raw_path_for_log = raw_target_path
        self._head = method == "HEAD"
        self._read_headers()
        self._validate_host_and_origin()
        if method not in ALLOWED_HTTP_METHODS:
            raise _ProtocolError(
                405,
                "method_not_allowed",
                "method not allowed",
                extra_headers={"Allow": "GET, HEAD"},
            )
        path, query, query_pairs = self._parse_target(target)
        self._raw_path_for_log = path
        self._enforce_body_limits()
        self._dispatch(method, path, query, query_pairs)

    def _read_request_line(self) -> tuple[str, str, str] | None:
        line, _raw_len = self._reader.read_line(
            HTTP_MAX_REQUEST_LINE_BYTES,
            too_large_message="request line exceeds size limit",
        )
        if line is None:
            return None
        try:
            text = line.decode("ascii")
        except UnicodeDecodeError:
            raise _ProtocolError(400, "invalid_request", "request line is malformed") from None
        if "\x00" in text:
            raise _ProtocolError(400, "nul_byte", "NUL bytes are not allowed")
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text):
            raise _ProtocolError(400, "invalid_request", "request line is malformed")
        parts = text.split(" ")
        if len(parts) != 3 or not all(parts):
            raise _ProtocolError(400, "invalid_request", "request line is malformed")
        method, target, version = parts
        if _METHOD_TOKEN_RE.fullmatch(method) is None:
            raise _ProtocolError(400, "invalid_request", "request method is malformed")
        if version not in _HTTP_VERSIONS:
            raise _ProtocolError(400, "invalid_request", "HTTP version is not supported")
        return method, target, version

    def _read_headers(self) -> None:
        header_bytes = 0
        header_count = 0
        self._header_values = {}
        while True:
            line, raw_len = self._reader.read_line(
                HTTP_MAX_HEADER_BYTES,
                too_large_message="request headers exceed size limit",
            )
            if line is None:
                raise _ProtocolError(400, "invalid_request", "incomplete request headers")
            header_bytes += raw_len
            if header_bytes > HTTP_MAX_HEADER_BYTES:
                raise _ProtocolError(413, "payload_too_large", "request headers exceed size limit")
            if line == b"":
                break
            header_count += 1
            if header_count > HTTP_MAX_HEADERS:
                raise _ProtocolError(400, "invalid_request", "too many request headers")
            try:
                text = line.decode("latin-1")
            except UnicodeDecodeError:  # pragma: no cover - latin-1 never fails
                raise _ProtocolError(400, "invalid_request", "request header is malformed") from None
            if ":" not in text:
                raise _ProtocolError(400, "invalid_request", "request header is malformed")
            name, _, value = text.partition(":")
            if _HEADER_NAME_RE.fullmatch(name) is None:
                raise _ProtocolError(400, "invalid_request", "request header is malformed")
            value = value.strip(" \t")
            if any((ord(ch) < 0x20 and ch != "\t") or ord(ch) == 0x7F for ch in value):
                raise _ProtocolError(400, "invalid_request", "request header is malformed")
            self._header_values.setdefault(name.lower(), []).append(value)

    def _validate_host_and_origin(self) -> None:
        port = self.server.port
        allowed_hosts = {
            f"127.0.0.1:{port}",
            f"localhost:{port}",
            f"[::1]:{port}",
        }
        host_values = self._header_values.get("host", [])
        if len(host_values) != 1 or host_values[0] not in allowed_hosts:
            raise _ProtocolError(403, "forbidden_host", "request host is not allowed")
        origin_values = self._header_values.get("origin", [])
        if origin_values:
            allowed_origins = {
                f"http://127.0.0.1:{port}",
                f"http://localhost:{port}",
                f"http://[::1]:{port}",
            }
            if len(origin_values) != 1 or origin_values[0] not in allowed_origins:
                raise _ProtocolError(403, "forbidden_origin", "request origin is not allowed")

    def _parse_target(self, target: str) -> tuple[str, str, tuple[tuple[str, str], ...]]:
        if "#" in target:
            raise _ProtocolError(400, "invalid_request", "request target is malformed")
        path, _sep, query = target.partition("?")
        if not path.startswith("/"):
            raise _ProtocolError(400, "invalid_request", "request target is malformed")
        if len(path) > HTTP_MAX_PATH_LENGTH:
            raise _ProtocolError(400, "invalid_request", "request path is too long")
        if len(query) > HTTP_MAX_QUERY_LENGTH:
            raise _ProtocolError(400, "invalid_request", "query string is too long")
        query_pairs = tuple(urllib.parse.parse_qsl(query, keep_blank_values=True))
        if len(query_pairs) > HTTP_MAX_QUERY_PARAMS:
            raise _ProtocolError(400, "invalid_request", "too many query parameters")
        self._validate_request_path(path)
        return path, query, query_pairs

    @staticmethod
    def _validate_request_path(path: str) -> None:
        if "\x00" in path:
            raise DashboardError("nul_byte", "NUL bytes are not allowed", status=400)
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in path):
            raise DashboardError("invalid_path", "control characters are not allowed", status=400)
        if "%" in path:
            raise DashboardError(
                "encoded_path", "percent-encoded paths are not allowed", status=400
            )
        if "\\" in path:
            raise DashboardError("backslash_path", "backslashes are not allowed", status=400)
        if "//" in path:
            raise DashboardError("duplicate_slash", "duplicate slashes are not allowed", status=400)
        parts = path.split("/")
        if any(part in (".", "..") for part in parts):
            raise DashboardError("path_traversal", "path traversal is not allowed", status=400)

    def _enforce_body_limits(self) -> None:
        content_length_values = self._header_values.get("content-length", [])
        if len(content_length_values) > 1:
            raise _ProtocolError(400, "invalid_request", "duplicate content length header")
        body_len = 0
        if content_length_values:
            raw = content_length_values[0].strip()
            if _DIGITS_RE.fullmatch(raw) is None:
                raise _ProtocolError(400, "invalid_request", "invalid content length header")
            canonical_length = raw.lstrip("0") or "0"
            max_length = str(int(HTTP_MAX_BODY_BYTES))
            if len(canonical_length) > len(max_length) or (
                len(canonical_length) == len(max_length)
                and canonical_length > max_length
            ):
                raise _ProtocolError(413, "payload_too_large", "request body exceeds size limit")
            try:
                body_len = int(canonical_length)
            except ValueError:
                raise _ProtocolError(
                    400, "invalid_request", "invalid content length header"
                ) from None
            if body_len > HTTP_MAX_BODY_BYTES:
                raise _ProtocolError(413, "payload_too_large", "request body exceeds size limit")
        if self._header_values.get("transfer-encoding"):
            raise _ProtocolError(400, "invalid_request", "transfer encoding is not supported")
        if body_len > 0:
            content_types = self._header_values.get("content-type", [])
            if len(content_types) != 1:
                raise _ProtocolError(415, "unsupported_media_type", "unsupported content type")
            media_type = content_types[0].split(";", 1)[0].strip().lower()
            if media_type != "application/json":
                raise _ProtocolError(415, "unsupported_media_type", "unsupported content type")
            self._reader.read_exact(body_len)

    def _dispatch(
        self,
        method: str,
        path: str,
        query: str,
        query_pairs: tuple[tuple[str, str], ...],
    ) -> None:
        spec, params = self.server.registry.match(path)
        if spec is None:
            raise DashboardError("not_found", "route not found", status=404)
        self._route_pattern_for_log = spec.pattern
        if method not in spec.methods:
            raise _ProtocolError(
                405,
                "method_not_allowed",
                "method not allowed",
                extra_headers={"Allow": ", ".join(spec.methods) or "GET, HEAD"},
            )
        if not spec.query_params and query_pairs:
            raise DashboardError("invalid_request", "query parameters are not allowed", status=400)
        headers_map = {
            name: (values[0] if len(values) == 1 else ", ".join(values))
            for name, values in self._header_values.items()
        }
        context = routes.RouteContext(
            registry=self.server.registry,
            config=self.server.config,
            method=method,
            path=path,
            params=params,
            query=query,
            query_pairs=query_pairs,
            headers=headers_map,
            adapter=self.server.adapter,
            broker=self.server.broker,
        )
        result = spec.handler(context)
        if isinstance(result, routes.RouteResult):
            resolved = result
        elif isinstance(result, dict):
            resolved = routes.RouteResult.json(result)
        else:
            raise TypeError("route handler returned an unsupported result")
        if resolved.kind == "json":
            self._serve_json_envelope(resolved.body, method)
        elif resolved.kind == "static":
            self._serve_static(resolved.static_path, method)
        elif resolved.kind == "sse":
            self._serve_sse(resolved, context, method)
        else:
            raise TypeError("route result kind is not supported")

    # ------------------------------------------------------------------ response helpers

    def _if_none_match_matches(self, etag: str) -> bool:
        values = self._header_values.get("if-none-match", [])
        for raw in values:
            for part in raw.split(","):
                token = part.strip()
                if not token:
                    continue
                if token == "*":
                    return True
                if token.startswith("W/"):
                    continue
                if token == etag:
                    return True
        return False

    def _write_response(
        self,
        status: int,
        headers: Mapping[str, str] | None = None,
        body: bytes = b"",
        *,
        head: bool = False,
        include_content_length: bool = True,
    ) -> None:
        merged = dict(SECURITY_HEADERS)
        if headers:
            for name, value in headers.items():
                merged[name] = value
        self._status_for_log = int(status)
        self._response_sent = True
        full_body = body if status != 304 else b""
        payload_body = full_body if not head else b""
        payload = encode_response_bytes(
            status,
            merged,
            payload_body,
            include_content_length=include_content_length,
            content_length=len(full_body),
        )
        self.request.settimeout(self.server.write_timeout)
        self.request.sendall(payload)

    def _safe_error(
        self,
        status: int,
        code: str,
        message: str,
        *,
        details: Mapping[str, Any] | None = None,
        extra_headers: Mapping[str, str] | None = None,
        revision: str | None = None,
    ) -> None:
        if self._response_sent:
            return
        try:
            self._send_error(
                status,
                code,
                message,
                details=details,
                extra_headers=extra_headers,
                revision=revision,
            )
        except (socket.timeout, OSError):
            return
        except Exception:
            return
        _drain_available_input(self.request, wait=0.02)

    def _send_error(
        self,
        status: int,
        code: str,
        message: str,
        *,
        details: Mapping[str, Any] | None = None,
        extra_headers: Mapping[str, str] | None = None,
        revision: str | None = None,
    ) -> None:
        envelope = build_error_envelope(
            code,
            message,
            status=status,
            details=details,
            revision=revision,
            data_root=self.server.config.data_root,
            clock=self.server.config.clock,
        )
        body = canonical_json_bytes(envelope)
        headers = {
            "Content-Type": HTTP_JSON_CONTENT_TYPE,
            "Cache-Control": API_NO_STORE_CACHE_CONTROL,
        }
        if extra_headers:
            headers.update(extra_headers)
        self._write_response(status, headers, body, head=self._head)

    def _serve_json_envelope(self, body: Any, method: str) -> None:
        if not isinstance(body, Mapping):
            raise TypeError("JSON route result must be an object")
        canonical = canonical_json_bytes(body)
        headers = {
            "Content-Type": HTTP_JSON_CONTENT_TYPE,
            "Cache-Control": API_NO_STORE_CACHE_CONTROL,
        }
        if body.get("ok") is True:
            etag = etag_for_bytes(canonical)
            headers["ETag"] = etag
            if self._if_none_match_matches(etag):
                self._write_response(
                    304,
                    headers,
                    b"",
                    head=True,
                    include_content_length=False,
                )
                return
        self._write_response(200, headers, canonical, head=(method == "HEAD"))

    # ------------------------------------------------------------------ static serving

    def _serve_static(self, asset_path: Any, method: str) -> None:
        if not isinstance(asset_path, str) or not asset_path:
            raise DashboardError("not_found", "static asset not found", status=404)
        if asset_path.endswith("/"):
            # Directory-form request: never list or redirect; reject as 404.
            raise DashboardError("not_found", "static asset not found", status=404)
        try:
            normalized = paths.validate_relative_path(
                asset_path,
                max_length=_MAX_STATIC_PATH_LENGTH,
            )
        except paths.PathValidationError as exc:
            raise self._map_static_error(exc) from None
        parts = normalized.split("/")
        if any(part.startswith(".") for part in parts):
            if paths.is_secret_path(normalized):
                raise DashboardError(
                    "secret_path_rejected",
                    "secret, env or token paths are not allowed",
                    status=400,
                    data_root=self.server.config.data_root,
                )
            raise DashboardError(
                "forbidden_path", "hidden paths are not allowed", status=400
            )
        if paths.is_secret_path(normalized):
            raise DashboardError(
                "secret_path_rejected",
                "secret, env or token paths are not allowed",
                status=400,
                data_root=self.server.config.data_root,
            )
        try:
            if os.path.islink(str(self.server.config.static_root)):
                raise DashboardError(
                    "symlink_rejected",
                    "symlink path rejected",
                    status=400,
                    data_root=self.server.config.data_root,
                )
        except OSError:
            pass
        suffix = "." + parts[-1].rsplit(".", 1)[1].lower() if "." in parts[-1] else ""
        if suffix not in STATIC_MIME_TYPES:
            raise DashboardError("not_found", "static asset not found", status=404)
        try:
            body = paths.safe_read_bytes(self.server.config.static_root, normalized)
        except paths.PathValidationError as exc:
            raise self._map_static_error(exc) from None
        except OSError:
            raise DashboardError(
                "unreadable",
                "static asset is unreadable",
                status=503,
                data_root=self.server.config.data_root,
            ) from None
        content_type = STATIC_MIME_TYPES[suffix]
        etag = etag_for_bytes(body)
        headers = {
            "Content-Type": content_type,
            "Cache-Control": STATIC_CACHE_CONTROL,
            "ETag": etag,
        }
        if self._if_none_match_matches(etag):
            self._write_response(
                304,
                headers,
                b"",
                head=True,
                include_content_length=False,
            )
            return
        self._write_response(200, headers, body, head=(method == "HEAD"))

    def _map_static_error(self, exc: paths.PathValidationError) -> DashboardError:
        code = getattr(exc, "code", "invalid_path") or "invalid_path"
        message = getattr(exc, "message", None) or code.replace("_", " ")
        if code in ("not_found", "not_regular_file"):
            return DashboardError(
                "not_found",
                "static asset not found",
                status=404,
                data_root=self.server.config.data_root,
            )
        if code == "payload_too_large":
            return DashboardError(
                "payload_too_large",
                "static asset exceeds size limit",
                status=413,
                data_root=self.server.config.data_root,
            )
        if code in ("unreadable", "eacces", "eperm"):
            return DashboardError(
                "unreadable",
                "static asset is unreadable",
                status=503,
                data_root=self.server.config.data_root,
            )
        return DashboardError(
            code,
            errors.sanitize_error_text(message, data_root=self.server.config.data_root),
            status=errors.status_for_error(code),
            data_root=self.server.config.data_root,
        )

    # ------------------------------------------------------------------ SSE serving

    def _write_sse_headers(self) -> None:
        headers = sse.sse_response_headers()
        lines = ["HTTP/1.1 200 OK"]
        for name, value in headers.items():
            lines.append(f"{name}: {value}")
        lines.append("Connection: close")
        payload = ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")
        self._status_for_log = 200
        self._response_sent = True
        self.request.settimeout(self.server.write_timeout)
        self.request.sendall(payload)

    def _validate_sse_head_project(self, context: routes.RouteContext, project_id: str) -> None:
        try:
            sse.read_project_metadata(context.config, project_id)
        except DashboardError as exc:
            if exc.code == "symlink_rejected":
                raise DashboardError(
                    "project_not_found",
                    "project not found",
                    status=404,
                    data_root=context.data_root,
                ) from None
            raise
        except paths.PathValidationError as exc:
            if getattr(exc, "code", None) == "symlink_rejected":
                raise DashboardError(
                    "project_not_found",
                    "project not found",
                    status=404,
                    data_root=context.data_root,
                ) from None
            raise DashboardError(
                error_code := getattr(exc, "code", "invalid_path") or "invalid_path",
                errors.sanitize_error_text(
                    getattr(exc, "message", None) or "invalid project", data_root=context.data_root
                ),
                status=errors.status_for_error(error_code),
                data_root=context.data_root,
            ) from None
        except Exception:
            raise DashboardError(
                "state_unreadable",
                "project state is unreadable",
                status=503,
                data_root=context.data_root,
            ) from None

    def _client_closed(self) -> bool:
        try:
            readable, _writable, _exceptional = select.select([self.request], [], [], 0)
        except (OSError, ValueError):
            return True
        if not readable:
            return False
        try:
            self.request.recv(4096, socket.MSG_PEEK)
        except (OSError, ValueError):
            return True
        # EOF or unexpected client data on a read-only SSE stream: end it.
        return True

    def _serve_sse(
        self,
        resolved: routes.RouteResult,
        context: routes.RouteContext,
        method: str,
    ) -> None:
        project_id = resolved.project_id or ""
        if method == "HEAD":
            self._validate_sse_head_project(context, project_id)
            self._write_sse_headers()
            return
        try:
            subscription = context.broker.subscribe(
                project_id,
                last_event_id=resolved.last_event_id,
            )
        except DashboardError:
            raise
        except Exception:
            raise DashboardError(
                "service_unavailable",
                "SSE subscription unavailable",
                status=503,
                data_root=context.data_root,
            ) from None
        sub_id = getattr(subscription, "subscription_id", None)
        if isinstance(sub_id, int):
            self.server.register_sse_socket(sub_id, self.request)
        try:
            self._write_sse_headers()
            while not getattr(subscription, "closed", False):
                frame = subscription.get_frame(timeout=SSE_POLL_READ_TIMEOUT_SECONDS)
                if frame is not None:
                    payload = frame if isinstance(frame, bytes) else str(frame).encode("utf-8")
                    try:
                        self.request.settimeout(self.server.write_timeout)
                        self.request.sendall(payload)
                    except (socket.timeout, TimeoutError):
                        try:
                            subscription.mark_write_timeout()
                        except Exception:
                            pass
                        break
                    except (BrokenPipeError, ConnectionError, OSError):
                        break
                    if getattr(subscription, "closed", False):
                        break
                    continue
                if getattr(subscription, "closed", False):
                    break
                if self._client_closed():
                    break
        finally:
            try:
                subscription.unsubscribe()
            except Exception:
                pass
            if isinstance(sub_id, int):
                self.server.unregister_sse_socket(sub_id)

    # ------------------------------------------------------------------ logging

    def _log_request_once(self) -> None:
        if self._logged:
            return
        self._logged = True
        if self._method == "" or self._raw_path_for_log is None:
            return
        if self._status_for_log is None:
            return
        self.server.logger.log_request(
            self._method,
            self._raw_path_for_log,
            self._status_for_log,
            route_pattern=self._route_pattern_for_log,
            raw_path=self._raw_path_for_log,
        )


# --------------------------------------------------------------------------- server


class DashboardHTTPServer(ThreadingHTTPServer):
    """Threaded, bounded, loopback-only dashboard HTTP server."""

    allow_reuse_address = True
    daemon_threads = True
    block_on_close = False
    request_queue_size = 128

    def server_bind(self) -> None:
        # Bind without the HTTPServer ``socket.getfqdn`` DNS lookup; only the
        # configured loopback address/port are ever used locally.
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = self.config.host if hasattr(self, "config") else host
        self.server_port = port

    def __init__(
        self,
        config: DashboardConfig,
        *,
        registry: routes.RouteRegistry,
        adapter: Any,
        broker: Any,
        logger: RequestLogger,
        read_timeout: float,
        write_timeout: float,
        connection_cap: int,
    ) -> None:
        self.config = config
        self.registry = registry
        self.adapter = adapter
        self.broker = broker
        self.logger = logger
        self.read_timeout = float(read_timeout)
        self.write_timeout = float(write_timeout)
        self.connection_cap = int(connection_cap)
        self.address_family = socket.AF_INET6 if config.host == "::1" else socket.AF_INET
        self._slots = threading.BoundedSemaphore(self.connection_cap)
        self._state_lock = threading.Lock()
        self._active_connections = 0
        self._worker_threads: set[threading.Thread] = set()
        self._active_sockets: set[socket.socket] = set()
        self._sse_sockets: dict[int, socket.socket] = {}
        self._next_worker_id = 0
        self._closed = False
        self._close_lock = threading.Lock()
        if hasattr(broker, "set_eviction_hook"):
            try:
                broker.set_eviction_hook(self._on_sse_eviction)
            except Exception:
                pass
        try:
            super().__init__((config.host, config.port), DashboardRequestHandler)
        except Exception:
            try:
                if hasattr(broker, "close"):
                    broker.close()
            except Exception:
                pass
            raise
        self.server_name = config.host
        self.server_port = self.server_address[1]

    # -- introspection ----------------------------------------------------
    @property
    def host(self) -> str:
        return self.config.host

    @property
    def port(self) -> int:
        return int(self.server_address[1])

    @property
    def active_connections(self) -> int:
        with self._state_lock:
            return self._active_connections

    @property
    def active_sockets(self) -> int:
        with self._state_lock:
            return len(self._active_sockets)

    @property
    def loopback_url(self) -> str:
        host = self.config.host
        if host == "::1":
            return f"http://[::1]:{self.port}"
        return f"http://127.0.0.1:{self.port}"

    base_url = loopback_url
    url = loopback_url

    def worker_threads(self) -> list[threading.Thread]:
        with self._state_lock:
            return [thread for thread in self._worker_threads if thread.is_alive()]

    def wait_for_idle(self, timeout: float = 3.0) -> bool:
        deadline = time.monotonic() + max(0.0, float(timeout))
        while time.monotonic() < deadline:
            if self.active_connections == 0:
                return True
            time.sleep(0.01)
        return self.active_connections == 0

    # -- SSE eviction socket map -----------------------------------------
    def register_sse_socket(self, subscription_id: int, sock: socket.socket) -> None:
        with self._state_lock:
            self._sse_sockets[int(subscription_id)] = sock

    def unregister_sse_socket(self, subscription_id: int | None) -> None:
        if subscription_id is None:
            return
        with self._state_lock:
            self._sse_sockets.pop(int(subscription_id), None)

    def _on_sse_eviction(self, subscription: Any, reason: str) -> None:
        del reason
        sub_id = getattr(subscription, "subscription_id", None)
        if not isinstance(sub_id, int):
            return
        with self._state_lock:
            sock = self._sse_sockets.get(sub_id)
        if sock is None:
            return
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    # -- bounded workers --------------------------------------------------
    def _send_overload_response(self, request: socket.socket) -> None:
        try:
            envelope = build_error_envelope(
                "service_unavailable",
                "server connection limit reached",
                status=503,
                details={"reason": "connection_cap", "cap": self.connection_cap},
                data_root=self.config.data_root,
                clock=self.config.clock,
            )
            body = canonical_json_bytes(envelope)
            headers = dict(SECURITY_HEADERS)
            headers.update(
                {
                    "Content-Type": HTTP_JSON_CONTENT_TYPE,
                    "Cache-Control": API_NO_STORE_CACHE_CONTROL,
                }
            )
            payload = encode_response_bytes(503, headers, body, include_content_length=True)
            try:
                request.settimeout(min(0.5, self.write_timeout))
                request.sendall(payload)
            except OSError:
                pass
            _drain_available_input(request, wait=0.05)
        finally:
            try:
                request.shutdown(socket.SHUT_WR)
            except OSError:
                pass
            try:
                request.close()
            except OSError:
                pass

    def process_request(self, request: socket.socket, client_address: Any) -> None:
        if self._closed or not self._slots.acquire(blocking=False):
            self._send_overload_response(request)
            return
        with self._state_lock:
            self._next_worker_id += 1
            worker_id = self._next_worker_id
            thread = threading.Thread(
                target=self._worker_entry,
                args=(request, client_address),
                name=f"dashboard-http-worker-{worker_id}",
                daemon=True,
            )
            self._active_connections += 1
            self._active_sockets.add(request)
            self._worker_threads.add(thread)
        try:
            thread.start()
        except Exception:
            with self._state_lock:
                self._active_connections -= 1
                self._active_sockets.discard(request)
                self._worker_threads.discard(thread)
            self._slots.release()
            try:
                request.close()
            except OSError:
                pass
            raise

    def _worker_entry(self, request: socket.socket, client_address: Any) -> None:
        try:
            request.settimeout(self.read_timeout)
            self.finish_request(request, client_address)
        except Exception:
            # Handler catches its own errors; this is a last-resort guard that
            # never prints tracebacks.
            pass
        finally:
            try:
                self.shutdown_request(request)
            except Exception:
                pass
            with self._state_lock:
                self._active_connections -= 1
                self._active_sockets.discard(request)
                self._worker_threads.discard(threading.current_thread())
            try:
                self._slots.release()
            except ValueError:
                pass

    def handle_error(self, request: Any, client_address: Any) -> None:
        """Never emit default tracebacks to stderr."""
        del request, client_address

    def server_close(self) -> None:
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
        try:
            super().server_close()
        finally:
            try:
                if hasattr(self.broker, "close"):
                    self.broker.close()
            except Exception:
                pass
            with self._state_lock:
                sockets = list(self._active_sockets)
                threads = list(self._worker_threads)
            for sock in sockets:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    sock.close()
                except OSError:
                    pass
            current = threading.current_thread()
            deadline = time.monotonic() + 2.0
            for thread in threads:
                if thread is current or not thread.is_alive():
                    continue
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                thread.join(remaining)
            try:
                if hasattr(self.broker, "close"):
                    self.broker.close()
            except Exception:
                pass


# --------------------------------------------------------------------------- factory


def create_server(
    config: DashboardConfig,
    *,
    registry: routes.RouteRegistry | None = None,
    adapter: Any = None,
    broker: Any = None,
    logger: RequestLogger | None = None,
    log_stream: TextIO | None = None,
    read_timeout: float = HTTP_SOCKET_READ_TIMEOUT_SECONDS,
    write_timeout: float = HTTP_SOCKET_WRITE_TIMEOUT_SECONDS,
    connection_cap: int = HTTP_CONNECTION_CAP,
    worker_cap: int = HTTP_MAX_WORKERS,
) -> DashboardHTTPServer:
    """Create a bound dashboard server on an ephemeral or configured port.

    The caller remains responsible for ``serve_forever()``/``shutdown()``/
    ``server_close()``.  ``config`` is injected; production defaults come from
    :class:`DashboardConfig` (repository root and ``dashboard/static``).
    """
    if not isinstance(config, DashboardConfig):
        raise TypeError("config must be a DashboardConfig")
    if isinstance(read_timeout, bool) or float(read_timeout) <= 0:
        raise ValueError("read_timeout must be positive")
    if isinstance(write_timeout, bool) or float(write_timeout) <= 0:
        raise ValueError("write_timeout must be positive")
    for name, value in (("connection_cap", connection_cap), ("worker_cap", worker_cap)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{name} must be a positive integer")
    effective_cap = min(int(connection_cap), int(worker_cap))
    registry_obj = registry if registry is not None else routes.build_registry()
    adapter_obj = adapter if adapter is not None else OrchctlAdapter(config)
    broker_obj = broker if broker is not None else sse.SseBroker(config)
    logger_obj = logger if logger is not None else RequestLogger(
        data_root=config.data_root,
        stream=log_stream,
    )
    return DashboardHTTPServer(
        config,
        registry=registry_obj,
        adapter=adapter_obj,
        broker=broker_obj,
        logger=logger_obj,
        read_timeout=float(read_timeout),
        write_timeout=float(write_timeout),
        connection_cap=effective_cap,
    )


__all__ = [
    "CONTENT_SECURITY_POLICY",
    "DashboardHTTPServer",
    "DashboardRequestHandler",
    "HTTP_JSON_CONTENT_TYPE",
    "build_error_envelope",
    "canonical_json_bytes",
    "create_server",
    "encode_response_bytes",
    "etag_for_bytes",
]
