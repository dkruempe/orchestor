"""Pure, read-only redaction helpers for dashboard payloads and engine text.

The module performs no file I/O, subprocess work or environment access.  Every
function is deterministic, leaves its inputs untouched and is idempotent so it
can be applied both before serialization and again at logging/error boundaries.

Redaction rules
---------------
* Recursively traverse mappings and sequences.  Token/secret keys (notably
  ``plugin_token_sha256``, token value/hash/path fields) are omitted entirely;
  ``plugin_sha256`` and other non-secret integrity fields are preserved.
* Replace every ``ses_*`` identifier with ``ses_<redacted>``.
* Every session-like key at any nesting depth (including
  ``history[].details.session``) has its value replaced by an opaque redacted
  label regardless of whether the original value had a ``ses_`` prefix.  Keys
  containing a ``session`` identifier segment (for example
  ``parent_session_extra``) are also treated as session-like; free-text key
  scrubbing follows the same identifier-segment heuristic where the key is
  followed by ``:``/``=`` and a scalar or bracketed list.
* Text helpers scrub relative/absolute ``.opencode/plugins/.runtime-token``
  paths, token hashes/values in token context, generic absolute filesystem
  paths, traceback frames/raw stderr and session identifiers.

Linear-time scrubbing
---------------------
Token-path, token-field, special-absolute-path and session-list/key scrubbing
are driven by literal ``str.find``/literal-regex searches plus bounded local
expansion (or bounded identifier/value parsing), never by unanchored unbounded
repeated path-prefix or list-body regex groups.  Every scanner advances a
monotonic cursor, so adversarial long lines (64 KiB through the 1 MiB document
cap) complete in time linear in the input length.

Accepted residual limitation
----------------------------
Standalone unlabeled 64-hex values are redacted only when the line contains a
token context marker (``token``/``plugin_token``/``runtime-token``); a bare
64-hex string outside token context is preserved.  This module is therefore not
a general secret detector and makes no broader secret-detection claim.
"""
from __future__ import annotations

import re
from typing import Any, Mapping

from .config import SESSION_IDENTITY_KEYS, SESSION_LIST_KEYS, TOKEN_HASH_FIELDS

# --------------------------------------------------------------------------- labels / bounds
SESSION_ID_MAX_LENGTH = 128
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")

REDACTED_SESSION_LABEL = "ses_<redacted>"
SESSION_LABEL = REDACTED_SESSION_LABEL
REDACTED_OPAQUE_SESSION_LABEL = "<redacted-session>"
REDACTED_TOKEN_LABEL = "<redacted-token>"
TOKEN_REDACTED = REDACTED_TOKEN_LABEL
REDACTED_TOKEN_PATH_LABEL = "<token-path>"
TOKEN_PATH_REDACTED = REDACTED_TOKEN_PATH_LABEL
REDACTED_PATH_LABEL = "<path>"
PATH_REDACTED = REDACTED_PATH_LABEL
REDACTED_TRACEBACK_LABEL = "<traceback removed>"
TRACEBACK_REDACTED = REDACTED_TRACEBACK_LABEL

SESSION_LIKE_KEYS = frozenset(SESSION_IDENTITY_KEYS) | frozenset(SESSION_LIST_KEYS) | frozenset(
    {"sessions", "orchestrator_session"}
)
SENSITIVE_TOKEN_KEYS = frozenset(TOKEN_HASH_FIELDS) | frozenset(
    {
        "plugin_token",
        "runtime_token",
        "token",
        "tokens",
        "token_value",
        "token_hash",
        "token_sha",
        "token_path",
        "plugin_token_path",
        "runtime_token_path",
        "token_file",
        "plugin_token_file",
        "runtime_token_file",
        "secret",
        "secrets",
        "password",
        "credential",
        "credentials",
        "api_key",
        "private_key",
    }
)

# --------------------------------------------------------------------------- patterns
# Literal-only patterns and bounded scanners.  No unanchored unbounded repeated
# path-prefix or list-body regex is used for token paths, special absolute paths
# or session lists.
_SESSION_PREFIX_RE = re.compile(r"ses_[A-Za-z0-9_-]+")
_SESSION_WORD_LITERAL_RE = re.compile(r"session", re.IGNORECASE)
# Already-redacted labels are skipped in C so large lists of labels stay cheap.
_SESSION_PAIR_LITERAL_RE = re.compile(r"(?i)(?<!<redacted-)session")
_SESSION_LIST_ITEM_RE = re.compile(
    r"""(?<![A-Za-z0-9_<-])(["']?)([A-Za-z0-9_-]{1,128})\1(?![A-Za-z0-9_><-])"""
)

_TOKEN_PATH_LITERAL_RE = re.compile(r"\.runtime-token", re.IGNORECASE)
_TOKEN_LITERAL_RE = re.compile(r"token", re.IGNORECASE)
_SESSION_LITERAL_RE = re.compile(r"ses_|session", re.IGNORECASE)
_KNOWN_POSIX_ROOT_LITERAL_RE = re.compile(
    r"/(?:home|Users|tmp|var|etc|opt|root|usr|mnt|srv|private|workspace|"
    r"workspaces|data|repo|repos|project|projects|app|build|run|media|nix)"
)
_SPECIAL_PATH_ROOTS = (".autonomous", ".opencode", "orchestration", "dashboard")
_SPECIAL_ROOT_LITERAL_RE = re.compile(r"\.autonomous|\.opencode|orchestration|dashboard")
_TOKEN_CONTEXT_RE = re.compile(r"(?i)(?:\btoken\b|plugin_token|runtime-token|\.runtime-token)")
_HEX_RUN_RE = re.compile(r"\b[0-9a-fA-F]{32,128}\b")

_TRACEBACK_RE = re.compile(r"Traceback \(most recent call last\):.*", re.DOTALL)
_PY_FRAME_RE = re.compile(r'(?m)^\s*File "[^"]*", line \d+, in .*$')
_STACK_FRAME_RE = re.compile(r"(?m)^\s*at\s+.*$")
_RAISE_LINE_RE = re.compile(r"(?m)^\s*raise\s+.*$")

_WINDOWS_PATH_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/][^\s'\"<>|,;:()\[\]{}]*")
_KNOWN_POSIX_ROOT_RE = re.compile(
    r"(?<![\w.])/(?:home|Users|tmp|var|etc|opt|root|usr|mnt|srv|private|workspace|"
    r"workspaces|data|repo|repos|project|projects|app|build|run|media|nix)"
    r"(?:/[^\s'\"<>|,;:()\[\]{}\\/]*)*(?![A-Za-z0-9_.-])"
)
_GENERIC_ABS_PATH_RE = re.compile(
    r"(?<![\w./:])(?!(?:/api|/static)(?:/|$|[\s'\"<>|,;:()\[\]{}]))"
    r"/[A-Za-z0-9._~+@%-]+(?:/[^\s'\"<>|,;:()\[\]{}\\/]*)+"
)

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WHITESPACE_RE = re.compile(r"\s+")


# --------------------------------------------------------------------------- key helpers

def is_sensitive_key(key: Any) -> bool:
    """True for token/secret/hash/path field names that must be omitted."""
    if not isinstance(key, str):
        return False
    normalized = key.strip().lower().replace("-", "_")
    if not normalized:
        return False
    if normalized in SENSITIVE_TOKEN_KEYS or normalized in TOKEN_HASH_FIELDS:
        return True
    if "token" in normalized:
        return True
    return any(
        marker in normalized
        for marker in ("secret", "password", "credential", "api_key", "private_key")
    )


def is_session_key(key: Any) -> bool:
    """True for session-like keys whose values are opaque session identifiers.

    Exact configured keys, session prefix/suffix forms, and dynamic keys with a
    ``session`` underscore-separated segment (for example
    ``parent_session_extra``) are session-like.  Keys where ``session`` is only
    embedded inside another segment (for example ``mysession``) remain outside
    the heuristic.
    """
    if not isinstance(key, str):
        return False
    normalized = key.strip().lower().replace("-", "_")
    if not normalized:
        return False
    if normalized in SESSION_LIKE_KEYS:
        return True
    if normalized.endswith(("_session", "_session_id", "_session_ref")):
        return True
    if normalized.startswith("session_"):
        return True
    return "_session_" in normalized


def _session_label(value: str) -> str:
    if value == "":
        return ""
    if value in (REDACTED_SESSION_LABEL, REDACTED_OPAQUE_SESSION_LABEL):
        return value
    if value.startswith("ses_"):
        return REDACTED_SESSION_LABEL
    return REDACTED_OPAQUE_SESSION_LABEL


# --------------------------------------------------------------------------- linear scanners

def _is_word_char(ch: str) -> bool:
    return ch == "_" or ch.isalnum()


def _is_ident_char(ch: str) -> bool:
    return ch.isascii() and (ch.isalnum() or ch in "_-")


def _is_path_delimiter(ch: str) -> bool:
    return ch.isspace() or ch in "'\"<>|,;:()[]{}"


def _is_path_segment_char(ch: str) -> bool:
    return not _is_path_delimiter(ch) and ch not in "/\\"


def _is_special_boundary_char(ch: str) -> bool:
    return ch.isascii() and (ch.isalnum() or ch in "_.-")


def _expand_token_path_start(text: str, literal_start: int, lower_bound: int) -> int:
    """Bounded-by-delimiter backwards path expansion for a literal hit."""
    if literal_start <= lower_bound:
        return literal_start
    prev = text[literal_start - 1]
    if prev == ":":
        if (
            literal_start - 2 >= lower_bound
            and text[literal_start - 2].isascii()
            and text[literal_start - 2].isalpha()
        ):
            return literal_start - 2
        return literal_start
    if prev not in "/\\":
        return literal_start
    i = literal_start - 1
    while i > lower_bound:
        ch = text[i - 1]
        if ch in "/\\" or _is_path_segment_char(ch):
            i -= 1
            continue
        if ch == ":":
            if (
                i - 2 >= lower_bound
                and text[i - 2].isascii()
                and text[i - 2].isalpha()
            ):
                return i - 2
            return i
        return i
    return i


def _scrub_token_paths(text: str) -> str:
    """Replace each path ending in ``.runtime-token`` in one linear pass."""
    n = len(text)
    pieces: list[str] = []
    last_emit = 0
    search_from = 0
    matched = False
    while True:
        found = _TOKEN_PATH_LITERAL_RE.search(text, search_from)
        if found is None:
            break
        start, end = found.span()
        if end < n and _is_word_char(text[end]):
            search_from = end
            continue
        match_start = _expand_token_path_start(text, start, last_emit)
        pieces.append(text[last_emit:match_start])
        pieces.append(REDACTED_TOKEN_PATH_LABEL)
        last_emit = end
        search_from = end
        matched = True
    if not matched:
        return text
    pieces.append(text[last_emit:])
    return "".join(pieces)


def _scan_special_range(text: str, start: int, end: int, candidate: int | None) -> int | None:
    """Update the earliest qualifying absolute-path start over a text interval."""
    for i in range(start, end):
        ch = text[i]
        if _is_path_delimiter(ch):
            candidate = None
        elif ch == "/" and candidate is None:
            if i == 0 or not (_is_word_char(text[i - 1]) or text[i - 1] == "."):
                candidate = i
    return candidate


def _scrub_special_abs_paths(text: str) -> str:
    """Redact absolute paths that contain a known repository root segment.

    The scan is driven by literal root hits; each hit expands backwards only
    across the current path chunk once (tracked monotonically) and forwards
    across suffix segments, so adversarial slash/root-prefix runs are linear.
    """
    n = len(text)
    pieces: list[str] = []
    last_emit = 0
    scan_pos = 0
    search_from = 0
    candidate: int | None = None
    matched = False
    while True:
        found = _SPECIAL_ROOT_LITERAL_RE.search(text, search_from)
        if found is None:
            break
        root_start, root_end = found.span()
        if (
            root_start == 0
            or text[root_start - 1] not in "/\\"
            or (root_end < n and _is_special_boundary_char(text[root_end]))
        ):
            search_from = root_end if root_end > search_from else root_start + 1
            continue
        if root_start > scan_pos:
            candidate = _scan_special_range(text, scan_pos, root_start, candidate)
            scan_pos = root_start
        if candidate is None:
            scan_pos = root_end
            search_from = root_end
            continue
        suffix_end = root_end
        while suffix_end < n and text[suffix_end] == "/":
            suffix_end += 1
            while suffix_end < n and _is_path_segment_char(text[suffix_end]):
                suffix_end += 1
        if suffix_end < n and _is_special_boundary_char(text[suffix_end]):
            # Defensive boundary check; regular suffix expansion consumes such chars.
            search_from = root_end
            continue
        pieces.append(text[last_emit:candidate])
        pieces.append(REDACTED_PATH_LABEL)
        last_emit = suffix_end
        scan_pos = suffix_end
        search_from = suffix_end
        candidate = None
        matched = True
    if not matched:
        return text
    pieces.append(text[last_emit:])
    return "".join(pieces)


def _session_key_context(
    text: str, occ_start: int, occ_end: int
) -> tuple[int, tuple[int, int, int] | None]:
    """Return (identifier_token_end, (prefix_start, key_end, value_start) | None)."""
    n = len(text)
    i = occ_start
    while i > 0 and _is_ident_char(text[i - 1]):
        i -= 1
    j = occ_end
    while j < n and _is_ident_char(text[j]):
        j += 1
    while i < j and text[i] == "-":
        i += 1
    while j > i and text[j - 1] == "-":
        j -= 1
    if i >= j:
        return max(j, occ_end), None
    token_end = j
    if j < n and not (
        text[j] in "'\"" or text[j].isspace() or text[j] in ":="
    ):
        return token_end, None
    if not is_session_key(text[i:j]):
        return token_end, None
    if j < n and _is_word_char(text[j]):
        return token_end, None
    prefix_start = i
    if i > 0 and text[i - 1] in "'\"":
        prefix_start = i - 1
    elif i > 0 and _is_word_char(text[i - 1]):
        return token_end, None
    k = j
    if k < n and text[k] in "'\"":
        k += 1
    while k < n and text[k].isspace():
        k += 1
    if k >= n or text[k] not in ":=":
        return token_end, None
    k += 1
    while k < n and text[k].isspace():
        k += 1
    return token_end, (prefix_start, j, k)


def _session_list_item_repl(item: re.Match[str]) -> str:
    quote, value = item.group(1), item.group(2)
    return f"{quote}{_session_label(value)}{quote}"


def _scrub_session_lists(text: str) -> str:
    """Scrub keyed ``key=[...]`` session lists with a single forward scan."""
    if _SESSION_WORD_LITERAL_RE.search(text) is None:
        return text
    n = len(text)
    pieces: list[str] = []
    last_emit = 0
    pos = 0
    matched = False
    while True:
        found = _SESSION_WORD_LITERAL_RE.search(text, pos)
        if found is None:
            break
        token_end, context = _session_key_context(text, found.start(), found.end())
        if context is None:
            pos = max(token_end, found.end())
            continue
        _prefix_start, key_end, value_start = context
        if value_start >= n or text[value_start] != "[":
            pos = max(key_end, found.end())
            continue
        body_start = value_start + 1
        close = text.find("]", body_start)
        if close == -1:
            # No closing bracket anywhere after this body start: no later list
            # can close either, so the list pass is done in linear time.
            break
        if close > body_start:
            body = text[body_start:close]
            if "ses_" in body:
                inner = _SESSION_LIST_ITEM_RE.sub(_session_list_item_repl, body)
            else:
                # No ses_ prefix can be present here (prefix scrubbing already
                # replaced complete ses_ ids), so every matched item uses the
                # opaque label and a constant replacement template stays in C.
                inner = _SESSION_LIST_ITEM_RE.sub(r"\1<redacted-session>\1", body)
        else:
            inner = ""
        pieces.append(text[last_emit:body_start])
        pieces.append(inner)
        last_emit = close
        pos = close + 1
        matched = True
    if not matched:
        return text
    pieces.append(text[last_emit:])
    return "".join(pieces)


def _scrub_session_pairs(text: str) -> str:
    """Scrub keyed scalar session values with bounded identifier parsing."""
    if _SESSION_WORD_LITERAL_RE.search(text) is None:
        return text
    n = len(text)
    pieces: list[str] = []
    last_emit = 0
    skip_until = 0
    matched = False
    for found in _SESSION_PAIR_LITERAL_RE.finditer(text):
        occ_start, occ_end = found.span()
        if occ_start < skip_until:
            continue
        if (
            (occ_start == 0 or not _is_ident_char(text[occ_start - 1]))
            and occ_end + 1 < n
            and text[occ_end] in ":="
            and text[occ_end + 1] == "["
        ):
            # Keyed list handled by _scrub_session_lists; not a scalar pair.
            skip_until = occ_end + 2
            continue
        token_end, context = _session_key_context(text, occ_start, occ_end)
        if context is None:
            skip_until = max(skip_until, token_end, occ_end)
            continue
        prefix_start, key_end, value_start = context
        value_cursor = value_start
        if value_cursor < n and text[value_cursor] in "'\"":
            value_cursor += 1
        val_start = value_cursor
        limit = val_start + SESSION_ID_MAX_LENGTH
        run_end = val_start
        while run_end < n and run_end < limit and _is_ident_char(text[run_end]):
            run_end += 1
        if (
            run_end == val_start
            or (run_end == limit and run_end < n and _is_ident_char(text[run_end]))
            or (run_end < n and text[run_end] == "<")
        ):
            skip_until = max(skip_until, key_end, occ_end)
            continue
        close_end = (
            run_end + 1 if (run_end < n and text[run_end] in "'\"") else run_end
        )
        pieces.append(text[last_emit:prefix_start])
        pieces.append(text[prefix_start:val_start])
        pieces.append(_session_label(text[val_start:run_end]))
        if close_end > run_end:
            pieces.append(text[run_end:close_end])
        last_emit = close_end
        skip_until = close_end
        matched = True
    if not matched:
        return text
    pieces.append(text[last_emit:])
    return "".join(pieces)


def _token_key_matches(token: str) -> bool:
    """True when a bounded ``...token...`` key matches the token-field rule."""
    length = len(token)
    if length < 5 or length > 517:
        return False
    lowered = token.lower()
    max_index = min(256, length - 5)
    min_index = max(0, length - 261)
    index = lowered.find("token")
    while index != -1 and index <= max_index:
        if index >= min_index:
            return True
        index = lowered.find("token", index + 1)
    return False


def _scrub_token_assignments(text: str) -> str:
    """Scrub token-key assignments using literal hits and bounded key/value parsing."""
    n = len(text)
    pieces: list[str] = []
    last_emit = 0
    pos = 0
    matched = False
    placeholder = REDACTED_TOKEN_PATH_LABEL
    while True:
        found = _TOKEN_LITERAL_RE.search(text, pos)
        if found is None:
            break
        i = found.start()
        while i > 0 and _is_ident_char(text[i - 1]):
            i -= 1
        j = found.end()
        while j < n and _is_ident_char(text[j]):
            j += 1
        token_end = j
        if not _token_key_matches(text[i:j]):
            pos = max(token_end, found.end())
            continue
        prefix_start = i
        if i > 0 and text[i - 1] in "'\"":
            prefix_start = i - 1
            if prefix_start > 0 and _is_ident_char(text[prefix_start - 1]):
                pos = token_end
                continue
        elif i > 0 and _is_ident_char(text[i - 1]):
            pos = token_end
            continue
        k = j
        if k < n and text[k] in "'\"":
            k += 1
        while k < n and text[k].isspace():
            k += 1
        if k >= n or text[k] not in ":=":
            pos = token_end
            continue
        k += 1
        while k < n and text[k].isspace():
            k += 1
        if k >= n:
            pos = token_end
            continue
        v = k + 1 if text[k] in "'\"" else k
        if text.startswith(placeholder, v):
            ph_end = v + len(placeholder)
            close_end = ph_end + 1 if (ph_end < n and text[ph_end] in "'\"") else ph_end
            pieces.append(text[last_emit:prefix_start])
            pieces.append(REDACTED_TOKEN_PATH_LABEL)
            last_emit = close_end
            pos = close_end
            matched = True
            continue
        limit = min(n, v + 256)
        run_end = v
        while run_end < limit and _is_ident_char(text[run_end]):
            run_end += 1
        if run_end == v:
            pos = token_end
            continue
        close_end = run_end + 1 if (run_end < n and text[run_end] in "'\"") else run_end
        pieces.append(text[last_emit:prefix_start])
        pieces.append(REDACTED_TOKEN_LABEL)
        last_emit = close_end
        pos = close_end
        matched = True
    if not matched:
        return text
    pieces.append(text[last_emit:])
    return "".join(pieces)


def _scrub_token_context_hashes(text: str) -> str:
    """Redact long hex runs only on lines that mention token context."""
    if not _TOKEN_CONTEXT_RE.search(text):
        return text
    lines = text.splitlines(keepends=True)
    if len(lines) == 1:
        return _HEX_RUN_RE.sub(REDACTED_TOKEN_LABEL, text)
    scrubbed: list[str] = []
    for line in lines:
        if _TOKEN_CONTEXT_RE.search(line):
            line = _HEX_RUN_RE.sub(REDACTED_TOKEN_LABEL, line)
        scrubbed.append(line)
    return "".join(scrubbed)


def _scrub_session_text(text: str) -> str:
    """Scrub prefixed, keyed scalar and keyed list session identifiers."""
    if not _SESSION_LITERAL_RE.search(text):
        return text
    text = _SESSION_PREFIX_RE.sub(REDACTED_SESSION_LABEL, text)
    if _SESSION_WORD_LITERAL_RE.search(text):
        text = _scrub_session_lists(text)
        text = _scrub_session_pairs(text)
    return text


def _scrub_text(
    text: str,
    *,
    data_root: Any = None,
    collapse_whitespace: bool = False,
    max_length: int | None = None,
) -> str:
    # Token paths and token fields/hashes first so generic path scrubbing does
    # not swallow the semantic token placeholder.  Literal pre-checks keep
    # long unbroken alphanumeric/base64/slash lines off the token scanners.
    has_token_literal = _TOKEN_LITERAL_RE.search(text) is not None
    if has_token_literal:
        if _TOKEN_PATH_LITERAL_RE.search(text):
            text = _scrub_token_paths(text)
        text = _scrub_token_assignments(text)
        text = _scrub_token_context_hashes(text)

    # Session identifiers, both prefixed anywhere and keyed values.
    text = _scrub_session_text(text)

    # Drop traceback blocks and raw stack lines entirely.  Literal pre-checks
    # keep large clean payloads off four full-line regex scans.
    if "Traceback" in text:
        text = _TRACEBACK_RE.sub(REDACTED_TRACEBACK_LABEL, text)
    if 'File "' in text:
        text = _PY_FRAME_RE.sub("", text)
    if "at " in text or "at\t" in text or "at\r" in text:
        text = _STACK_FRAME_RE.sub("", text)
    if "raise" in text:
        text = _RAISE_LINE_RE.sub("", text)

    # Exact injected data root (including any suffix path), then generic
    # absolute filesystem paths.  Each path pattern is guarded by a literal
    # pre-check and uses unambiguous segment classes.
    if data_root is not None:
        root_text = str(data_root).rstrip("/\\")
        if root_text and root_text in text:
            root_pattern = re.compile(
                re.escape(root_text)
                + r"(?![A-Za-z0-9_.-])(?:[\\/][^\s'\"<>|,;:()\[\]{}\\/]*)*"
            )
            text = root_pattern.sub(REDACTED_PATH_LABEL, text)
    if ":" in text:
        text = _WINDOWS_PATH_RE.sub(REDACTED_PATH_LABEL, text)
    if "/" in text and _KNOWN_POSIX_ROOT_LITERAL_RE.search(text):
        text = _KNOWN_POSIX_ROOT_RE.sub(REDACTED_PATH_LABEL, text)
    if any(root in text for root in _SPECIAL_PATH_ROOTS):
        text = _scrub_special_abs_paths(text)
    if "/" in text:
        text = _GENERIC_ABS_PATH_RE.sub(REDACTED_PATH_LABEL, text)

    text = _CONTROL_RE.sub(" ", text)
    if collapse_whitespace:
        text = _WHITESPACE_RE.sub(" ", text).strip()
    if max_length is not None and max_length > 0 and len(text) > max_length:
        text = text[: max_length - 1].rstrip() + "…"
    return text


def redact_text(value: Any, *, data_root: Any = None) -> str:
    """Scrub tokens, sessions, tracebacks and absolute paths from free text.

    Newlines and Markdown formatting are preserved; use
    :func:`scrub_engine_text` for single-line engine error/warning/log output.
    """
    if value is None:
        return ""
    if isinstance(value, bytes):
        text = value.decode("utf-8", "replace")
    elif isinstance(value, str):
        text = value
    else:
        text = str(value)
    return _scrub_text(text, data_root=data_root, collapse_whitespace=False)


def scrub_engine_text(
    value: Any,
    *,
    data_root: Any = None,
    max_length: int | None = None,
) -> str:
    """Return single-line sanitized engine/error/log text with no secrets.

    Removes relative/absolute ``.opencode/plugins/.runtime-token`` paths,
    token-like hashes and values in token context, generic absolute filesystem
    paths, traceback frames/raw stderr, and session identifiers.
    """
    if value is None:
        return ""
    if isinstance(value, bytes):
        text = value.decode("utf-8", "replace")
    elif isinstance(value, str):
        text = value
    else:
        text = str(value)
    return _scrub_text(
        text,
        data_root=data_root,
        collapse_whitespace=True,
        max_length=max_length,
    )


def redact_markdown(value: Any, *, data_root: Any = None) -> str:
    """Redact session ids/tokens/paths in Markdown while preserving layout."""
    return redact_text(value, data_root=data_root)


def redact_session_ids(value: Any) -> str:
    """Redact only session identifiers/key-value pairs in text."""
    if value is None:
        return ""
    text = value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)
    return _scrub_session_text(text)


# --------------------------------------------------------------------------- recursive redaction

def _redact_session_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str):
        return _session_label(value)
    if isinstance(value, bytes):
        return _session_label(value.decode("utf-8", "replace"))
    if isinstance(value, Mapping):
        result: dict[Any, Any] = {}
        for key, item in value.items():
            if isinstance(key, str) and is_sensitive_key(key):
                continue
            result[key] = _redact_session_value(item)
        return result
    if isinstance(value, (list, tuple, set, frozenset)):
        items = value
        if isinstance(value, (set, frozenset)):
            items = sorted(value, key=lambda entry: str(entry))
        return [_redact_session_value(item) for item in items]
    return _session_label(str(value))


def _redact_value(value: Any, *, data_root: Any = None) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return redact_text(value, data_root=data_root)
    if isinstance(value, bytes):
        return redact_text(value, data_root=data_root)
    if isinstance(value, Mapping):
        result: dict[Any, Any] = {}
        for key, item in value.items():
            if isinstance(key, str):
                if is_sensitive_key(key):
                    continue
                safe_key = redact_text(key, data_root=data_root)
                if is_session_key(key):
                    result[safe_key] = _redact_session_value(item)
                else:
                    result[safe_key] = _redact_value(item, data_root=data_root)
            else:
                result[key] = _redact_value(item, data_root=data_root)
        return result
    if isinstance(value, (list, tuple, set, frozenset)):
        items = value
        if isinstance(value, (set, frozenset)):
            items = sorted(value, key=lambda entry: str(entry))
        return [_redact_value(item, data_root=data_root) for item in items]
    return redact_text(str(value), data_root=data_root)


def redact(value: Any, *, data_root: Any = None) -> Any:
    """Recursively redact a JSON-like payload without mutating the input."""
    return _redact_value(value, data_root=data_root)


# Friendly aliases used across dashboard modules.
redact_payload = redact
redact_structure = redact
redact_data = redact
redact_value = redact
redact_string = redact_text
scrub_error_text = scrub_engine_text


__all__ = [
    "REDACTED_OPAQUE_SESSION_LABEL",
    "REDACTED_PATH_LABEL",
    "REDACTED_SESSION_LABEL",
    "REDACTED_TOKEN_LABEL",
    "REDACTED_TOKEN_PATH_LABEL",
    "REDACTED_TRACEBACK_LABEL",
    "SESSION_ID_MAX_LENGTH",
    "SESSION_ID_RE",
    "SESSION_LABEL",
    "SESSION_LIKE_KEYS",
    "SENSITIVE_TOKEN_KEYS",
    "TOKEN_PATH_REDACTED",
    "TOKEN_REDACTED",
    "TRACEBACK_REDACTED",
    "PATH_REDACTED",
    "is_sensitive_key",
    "is_session_key",
    "redact",
    "redact_data",
    "redact_markdown",
    "redact_payload",
    "redact_session_ids",
    "redact_string",
    "redact_structure",
    "redact_text",
    "redact_value",
    "scrub_engine_text",
    "scrub_error_text",
]
