"""Sanitized error envelopes, stable error codes and text scrubbing helpers.

Errors never include stack traces, filesystem absolute paths, runtime-token paths,
token hashes or session identifiers.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

from . import redaction
from .config import SENSITIVE_FIELD_KEYS, utc_now

# --------------------------------------------------------------------------- error codes / statuses
ERROR_STATUS: dict[str, int] = {
    "invalid_request": 400,
    "invalid_project_id": 400,
    "invalid_task_id": 400,
    "invalid_wave_id": 400,
    "invalid_document_id": 400,
    "invalid_filter": 400,
    "invalid_cursor": 400,
    "invalid_path": 400,
    "path_traversal": 400,
    "backslash_path": 400,
    "duplicate_slash": 400,
    "nul_byte": 400,
    "encoded_path": 400,
    "path_too_long": 400,
    "secret_path_rejected": 400,
    "symlink_rejected": 400,
    "not_regular_file": 400,
    "document_not_allowed": 400,
    "not_found": 404,
    "project_not_found": 404,
    "state_not_found": 404,
    "document_not_found": 404,
    "method_not_allowed": 405,
    "payload_too_large": 413,
    "unsupported_media_type": 415,
    "internal_error": 500,
    "degraded": 503,
    "service_unavailable": 503,
    "lock_unavailable": 503,
    "engine_degraded": 503,
    "engine_timeout": 503,
    "corrupt_state": 503,
    "corrupt_config": 503,
    "state_unreadable": 503,
    "config_unreadable": 503,
    "unreadable": 503,
    "unsafe_root": 503,
    "forbidden_path": 400,
}

_TRACEBACK_RE = re.compile(r"Traceback \(most recent call last\):.*", re.DOTALL)
_PY_FRAME_RE = re.compile(r'(?m)^\s*File "[^"]*", line \d+, in .*$')
_STACK_FRAME_RE = re.compile(r"(?m)^\s*at\s+.*$")
_WIN_ABS_PATH_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/][^\s'\"<>|,;:()\[\]{}]*")
# Single unbounded class (no nested repetition) so slash-heavy lines scan linearly.
_POSIX_ABS_PATH_RE = re.compile(r"(?<![\w.])/[^\s'\"<>|,;:()\[\]{}]*")
_TOKEN_PATH_LITERAL_RE = re.compile(r"\.runtime-token")
_TOKEN_PATH_EXACT_RE = re.compile(
    r"\.opencode[\\/]plugins[\\/]\.runtime-token"
)
_TOKEN_HASH_LITERAL_RE = re.compile(r"token_sha256", re.IGNORECASE)
_TOKEN_HASH_RE = re.compile(
    r"(?i)\b(plugin_token_sha256|token_sha256|runtime_token_sha256)\b\s*[:=]\s*['\"]?[0-9a-f]{64}['\"]?"
)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WHITESPACE_RE = re.compile(r"\s+")


def status_for_error(code: str) -> int:
    """Return the documented HTTP status for a stable error code."""
    return ERROR_STATUS.get(code, 500)


def _is_error_path_char(ch: str) -> bool:
    return not (ch.isspace() or ch in "'\"<>/\\")


def _is_error_lookbehind_forbidden(ch: str) -> bool:
    return ch.isascii() and (ch.isalnum() or ch in "_.-")


def _scrub_error_token_paths(text: str) -> str:
    """Scrub ``.opencode[/\\]plugins[/\\].runtime-token`` paths linearly.

    Literal hits drive the scan.  A monotonic ``scan_floor`` bounds backward
    path expansion and advances past every processed candidate (accepted or
    rejected), so previously examined path bytes are never re-walked; skipped
    non-matching text is preserved separately via ``last_emit``.  Repeated
    slash/backslash-separated exact token paths are each replaced.
    """
    pieces: list[str] = []
    last_emit = 0
    scan_floor = 0
    search_from = 0
    matched = False
    while True:
        found = _TOKEN_PATH_EXACT_RE.search(text, search_from)
        if found is None:
            break
        start, end = found.span()
        match_start = start
        expanded = False
        if start > scan_floor and text[start - 1] in "/\\":
            i = start - 1
            while i > scan_floor:
                ch = text[i - 1]
                if ch in "/\\" or _is_error_path_char(ch):
                    i -= 1
                    continue
                break
            match_start = i
            expanded = match_start < start
        if (
            not expanded
            and match_start > 0
            and _is_error_lookbehind_forbidden(text[match_start - 1])
        ):
            scan_floor = max(scan_floor, end)
            search_from = end
            continue
        pieces.append(text[last_emit:match_start])
        pieces.append("<token-path>")
        last_emit = end
        scan_floor = max(scan_floor, end)
        search_from = end
        matched = True
    if not matched:
        return text
    pieces.append(text[last_emit:])
    return "".join(pieces)


def sanitize_error_text(
    value: Any,
    *,
    data_root: str | Path | None = None,
    max_length: int = 500,
) -> str:
    """Return a single-line, path/traceback/session-safe error message string."""
    if value is None:
        text = "error"
    elif isinstance(value, str):
        text = value
    else:
        text = str(value)

    if data_root is not None:
        root_text = str(data_root)
        if root_text:
            text = text.replace(root_text, "<data-root>")
        try:
            resolved = str(Path(data_root).resolve(strict=False))
        except OSError:
            resolved = ""
        if resolved and resolved != root_text:
            text = text.replace(resolved, "<data-root>")

    # Drop Python tracebacks and stack frames entirely.
    if "Traceback" in text:
        text = _TRACEBACK_RE.sub("<traceback removed>", text)
    if 'File "' in text:
        text = _PY_FRAME_RE.sub("", text)
    if "at " in text or "at\t" in text or "at\r" in text:
        text = _STACK_FRAME_RE.sub("", text)

    # Sanitize secrets before generic path scrubbing.  Literal pre-checks keep
    # long unbroken lines off the token/path/session patterns.
    if _TOKEN_HASH_LITERAL_RE.search(text):
        text = _TOKEN_HASH_RE.sub(lambda m: f"{m.group(1)}=<redacted>", text)
    if _TOKEN_PATH_LITERAL_RE.search(text) and ".opencode" in text:
        text = _scrub_error_token_paths(text)
    text = redaction.redact_session_ids(text)

    # Generic absolute filesystem paths (POSIX and Windows drive paths).
    if ":" in text:
        text = _WIN_ABS_PATH_RE.sub("<path>", text)
    if "/" in text:
        text = _POSIX_ABS_PATH_RE.sub("<path>", text)

    text = _CONTROL_RE.sub(" ", text)
    text = _WHITESPACE_RE.sub(" ", text).strip()
    if not text:
        text = "error"
    if max_length > 0 and len(text) > max_length:
        text = text[: max_length - 1].rstrip() + "…"
    return text


def utc_iso(value: datetime | str | None = None, *, clock: Callable[[], datetime] | None = None) -> str:
    """Format a UTC timestamp as ISO-8601 with an explicit ``+00:00`` offset."""
    if value is None:
        value = clock() if clock is not None else utc_now()
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        else:
            value = value.astimezone(timezone.utc)
        return value.isoformat(timespec="seconds")
    return str(value)


def _is_sensitive_key(key: Any) -> bool:
    if not isinstance(key, str):
        return False
    if redaction.is_sensitive_key(key) or redaction.is_session_key(key):
        return True
    lowered = key.lower()
    if key in SENSITIVE_FIELD_KEYS or lowered in SENSITIVE_FIELD_KEYS:
        return True
    return any(token in lowered for token in ("token", "secret", "password"))


def _sanitize_detail_value(value: Any, *, data_root: str | Path | None, depth: int = 0) -> Any:
    if depth > 4:
        return "<truncated>"
    if isinstance(value, str):
        return sanitize_error_text(value, data_root=data_root)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, item in value.items():
            if _is_sensitive_key(key):
                continue
            key_text = key if isinstance(key, str) else str(key)
            result[key_text] = _sanitize_detail_value(item, data_root=data_root, depth=depth + 1)
        return result
    if isinstance(value, (list, tuple, set)):
        return [_sanitize_detail_value(item, data_root=data_root, depth=depth + 1) for item in value]
    return sanitize_error_text(str(value), data_root=data_root)


def make_error(
    code: str,
    message: str,
    *,
    status: int | None = None,
    generated_at: datetime | str | None = None,
    revision: str | None = None,
    details: Mapping[str, Any] | None = None,
    data_root: str | Path | None = None,
    clock: Callable[[], datetime] | None = None,
    max_message_length: int = 500,
) -> dict[str, Any]:
    """Build the stable sanitized error envelope."""
    error: dict[str, Any] = {
        "code": code or "internal_error",
        "message": sanitize_error_text(message, data_root=data_root, max_length=max_message_length),
    }
    if details is not None:
        sanitized_details = _sanitize_detail_value(dict(details), data_root=data_root)
        if sanitized_details:
            error["details"] = sanitized_details
    _ = status  # HTTP status is selected through status_for_error when sending responses.
    return {
        "ok": False,
        "data": None,
        "error": error,
        "generated_at": utc_iso(generated_at, clock=clock),
        "revision": revision,
    }


def error_envelope(
    code: str,
    message: str,
    **kwargs: Any,
) -> dict[str, Any]:
    """Alias for :func:`make_error` for callers that prefer envelope terminology."""
    return make_error(code, message, **kwargs)


def success_envelope(
    data: Any,
    *,
    generated_at: datetime | str | None = None,
    revision: str | None = None,
    clock: Callable[[], datetime] | None = None,
) -> dict[str, Any]:
    """Build the success envelope with the same stable top-level keys."""
    return {
        "ok": True,
        "data": data,
        "error": None,
        "generated_at": utc_iso(generated_at, clock=clock),
        "revision": revision,
    }


class DashboardError(Exception):
    """A structured error with a stable code and HTTP status."""

    def __init__(
        self,
        code: str,
        message: str | None = None,
        *,
        status: int | None = None,
        details: Mapping[str, Any] | None = None,
        revision: str | None = None,
        data_root: str | Path | None = None,
    ) -> None:
        self.code = code or "internal_error"
        self.message = sanitize_error_text(message or self.code.replace("_", " "), data_root=data_root)
        self.status = status if status is not None else status_for_error(self.code)
        self.details = dict(details) if details is not None else None
        self.revision = revision
        super().__init__(self.message)

    def to_envelope(
        self,
        *,
        generated_at: datetime | str | None = None,
        revision: str | None = None,
        data_root: str | Path | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> dict[str, Any]:
        return make_error(
            self.code,
            self.message,
            status=self.status,
            generated_at=generated_at,
            revision=revision if revision is not None else self.revision,
            details=self.details,
            data_root=data_root,
            clock=clock,
        )
