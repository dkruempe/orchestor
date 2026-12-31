"""Sanitized stderr logging for the read-only dashboard HTTP server.

The dashboard never writes files or durable logs.  Request logging is a single
sanitized line per completed request containing only the method, a normalized
route-template (or whitelisted-segment) path with the query stripped and
control characters removed, and the HTTP status.  Sensitive canaries (session
identifiers, token paths/hashes/values and absolute filesystem paths) are
removed at this boundary.  Exception tracebacks are never logged.

No function in this module performs filesystem I/O.
"""
from __future__ import annotations

import re
import sys
from typing import Any, TextIO

from . import errors, redaction

# --------------------------------------------------------------------------- patterns / bounds

_HEX64_RE = re.compile(r"(?<![A-Za-z0-9])[0-9a-fA-F]{64}(?![A-Za-z0-9])")
_SESSION_WORD_TOKEN_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_-])(?!redacted-session(?![A-Za-z0-9_-]))"
    r"[A-Za-z0-9_-]*session[A-Za-z0-9_-]*(?![A-Za-z0-9_-])"
)
# Opaque multi-segment hyphenated identifiers with both letters and digits
# (for example ``plain-canary-source-XYZ790``) are treated as session-like
# opaque ids at the server error/log boundary.
_OPAQUE_ID_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_-])(?=[A-Za-z0-9_-]*[0-9])(?=[A-Za-z0-9_-]*[A-Za-z])"
    r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+){3,}(?![A-Za-z0-9_-])"
)
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_NEWLINE_OR_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]+")
_SAFE_METHOD_RE = re.compile(r"^[A-Z]{1,16}$")
_SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_MAX_LOG_PATH_CHARS = 256
_MAX_LOG_MESSAGE_CHARS = 200

# Literal path segments that are safe to echo in a request log line.  Any other
# segment (project ids, document ids, unknown paths) is replaced with a
# placeholder so dynamic identifiers can never reach stderr.
_SAFE_LOG_SEGMENTS = frozenset(
    {
        "api",
        "projects",
        "static",
        "health",
        "model-lock",
        "agents",
        "delegations",
        "activity",
        "documents",
        "events",
        "workflow",
        "tasks",
        "reviews",
        "index.html",
    }
)


# --------------------------------------------------------------------------- scrubbing helpers


def scrub_sensitive_text(
    value: Any,
    *,
    data_root: Any = None,
    max_length: int = 500,
) -> str:
    """Return single-line text with secrets, tracebacks and abs paths removed.

    Applies the pure redaction helpers first, then a stricter server-boundary
    pass that also removes any bare 64-hex token-shaped run and all control
    characters.  This is intentionally stronger than the general redaction
    helpers because it is used only for server error text and stderr logs.
    """
    if value is None:
        text = ""
    elif isinstance(value, bytes):
        text = value.decode("utf-8", "replace")
    elif isinstance(value, str):
        text = value
    else:
        text = str(value)
    # Pure helpers: token paths/assignments, session ids/keys, tracebacks and
    # absolute filesystem paths.
    text = redaction.scrub_engine_text(text, data_root=data_root)
    text = errors.sanitize_error_text(text, data_root=data_root, max_length=0)
    # Free-text non-``ses_`` session-like identifiers are scrubbed at the
    # server error/log boundary; already-redacted labels are left intact.
    text = _SESSION_WORD_TOKEN_RE.sub(redaction.REDACTED_OPAQUE_SESSION_LABEL, text)
    text = _OPAQUE_ID_TOKEN_RE.sub(redaction.REDACTED_OPAQUE_SESSION_LABEL, text)
    # Defense in depth: server error/log text never needs a standalone 64-hex
    # value (token-shaped canary) even outside token context.
    text = _HEX64_RE.sub(redaction.REDACTED_TOKEN_LABEL, text)
    text = _NEWLINE_OR_CONTROL_RE.sub(" ", text)
    text = " ".join(text.split())
    if max_length > 0 and len(text) > max_length:
        text = text[: max_length - 1].rstrip() + "\u2026"
    return text


def normalize_log_path(
    raw_path: Any,
    *,
    route_pattern: str | None = None,
    data_root: Any = None,
) -> str:
    """Return a safe log path with query/control chars stripped.

    When a request matched a registered route, its phase-tagged pattern (for
    example ``/api/projects/{projectId}``) is logged so dynamic identifiers are
    never echoed.  Unmatched/malformed paths are reduced to whitelisted literal
    segments with ``<segment>`` placeholders for anything else.
    """
    del data_root  # route patterns/whitelisted segments contain no user data.
    if route_pattern:
        candidate = str(route_pattern)
        candidate = candidate.split("?", 1)[0]
        candidate = _CONTROL_RE.sub("", candidate)
        if not candidate.startswith("/"):
            candidate = "/" + candidate
        if len(candidate) > _MAX_LOG_PATH_CHARS:
            candidate = candidate[: _MAX_LOG_PATH_CHARS - 1] + "\u2026"
        return candidate
    text = "" if raw_path is None else str(raw_path)
    text = text.split("?", 1)[0]
    text = _CONTROL_RE.sub("", text)
    if not text.startswith("/"):
        text = "/" + text
    parts = [part for part in text.split("/") if part != ""]
    safe_parts: list[str] = []
    for part in parts:
        if part in _SAFE_LOG_SEGMENTS or part == ".":
            safe_parts.append(part)
        elif _SAFE_SEGMENT_RE.fullmatch(part):
            # Unknown segment: keep only explicitly whitelisted literal words.
            safe_parts.append("<segment>")
        else:
            safe_parts.append("<segment>")
    normalized = "/" + "/".join(safe_parts) if safe_parts else "/"
    if len(normalized) > _MAX_LOG_PATH_CHARS:
        normalized = normalized[: _MAX_LOG_PATH_CHARS - 1] + "\u2026"
    return normalized


def safe_method(value: Any) -> str:
    """Return a conservative method label for logging."""
    if not isinstance(value, str):
        return "<method>"
    if _SAFE_METHOD_RE.fullmatch(value):
        return value
    return "<method>"


def safe_error_type(value: Any) -> str:
    """Return a conservative exception class label without any message text."""
    name = value if isinstance(value, str) else type(value).__name__
    if isinstance(name, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,79}", name):
        return name
    return "Exception"


def format_request_line(method: Any, path: Any, status: Any) -> str:
    """Format one sanitized request log line (without trailing newline)."""
    try:
        status_code = int(status)
    except (TypeError, ValueError):
        status_code = 0
    return f"dashboard: {safe_method(method)} {path} {status_code}"


# --------------------------------------------------------------------------- logger


class RequestLogger:
    """Writes sanitized single-line request/error logs to a text stream."""

    def __init__(self, *, data_root: Any = None, stream: TextIO | None = None) -> None:
        self.data_root = data_root
        self._stream = stream

    @property
    def stream(self) -> TextIO:
        return self._stream if self._stream is not None else sys.stderr

    def _emit(self, line: str) -> None:
        text = _NEWLINE_OR_CONTROL_RE.sub(" ", line).strip()
        if not text:
            return
        try:
            target = self.stream
            target.write(text + "\n")
            target.flush()
        except (OSError, ValueError):
            return

    def log_request(
        self,
        method: Any,
        path: Any,
        status: Any,
        *,
        route_pattern: str | None = None,
        raw_path: Any = None,
    ) -> str:
        """Emit a sanitized request line using the route pattern when available."""
        if route_pattern is not None:
            safe_path = normalize_log_path(route_pattern, route_pattern=route_pattern)
        elif isinstance(path, str) and path.startswith("/") and (
            path == "/" or _is_safe_normalized_path(path)
        ):
            safe_path = normalize_log_path(path)
        else:
            safe_path = normalize_log_path(raw_path if raw_path is not None else path)
        line = format_request_line(method, safe_path, status)
        self._emit(line)
        return line

    def log_internal_error(
        self,
        method: Any,
        path: Any,
        *,
        error_type: Any = "Exception",
        route_pattern: str | None = None,
        raw_path: Any = None,
        status: int = 500,
    ) -> str:
        """Emit a sanitized internal-error line with no exception message/traceback."""
        if route_pattern is not None:
            safe_path = normalize_log_path(route_pattern, route_pattern=route_pattern)
        else:
            safe_path = normalize_log_path(raw_path if raw_path is not None else path)
        label = safe_error_type(error_type)
        line = (
            f"dashboard: {safe_method(method)} {safe_path} {int(status)} "
            f"internal_error error_type={label}"
        )
        self._emit(line)
        return line

    def log_startup_error(self, message: Any, *, max_length: int = 300) -> str:
        """Emit a sanitized startup/shutdown error line (single line)."""
        text = scrub_sensitive_text(message, data_root=self.data_root, max_length=max_length)
        if not text:
            text = "startup error"
        line = f"dashboard: {text}"
        self._emit(line)
        return line


def _is_safe_normalized_path(path: str) -> bool:
    parts = [part for part in path.split("/") if part]
    return all(part in _SAFE_LOG_SEGMENTS for part in parts)


# Convenience module-level helpers for callers/tests.
def sanitize_log_text(value: Any, *, data_root: Any = None, max_length: int = 500) -> str:
    return scrub_sensitive_text(value, data_root=data_root, max_length=max_length)


def log_path(raw_path: Any, *, route_pattern: str | None = None, data_root: Any = None) -> str:
    return normalize_log_path(raw_path, route_pattern=route_pattern, data_root=data_root)


__all__ = [
    "RequestLogger",
    "format_request_line",
    "log_path",
    "normalize_log_path",
    "safe_error_type",
    "safe_method",
    "sanitize_log_text",
    "scrub_sensitive_text",
]
