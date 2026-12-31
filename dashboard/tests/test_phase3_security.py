"""Phase 3 security, canary, escaping, boundary and static-sink tests (T-029).

Coverage:
* Canary fixture with readable synthetic token, ``ses_*`` and non-``ses``
  session ids, nested ``history.details.session``, session-like keys, token
  path/hash/value, ``plugin_token_sha256`` and a secret canary across Phase 3
  workflow/task/reviews, SSE connected/state_changed frames, errors and logs.
* Malformed/traversal/encoded/backslash/duplicate-slash/unknown ids return
  structured 400/404 without file access or forbidden text; cross-project
  isolation; security headers/no CORS/cookies/no-store; GET/HEAD only with
  mutating methods 405 and no temp-root changes.
* Phase 3 requests read only allowlisted canonical snapshot files (no
  ``.opencode``/token/secret paths); static AST audit of workflow.py and
  routes_phase3.py shows no direct I/O writes or secret access.
* Explicit FR-011 malicious payload state/API tests: fixtures containing
  ``<script>``, event-handler attributes, ``javascript:``/``data:``/
  ``vbscript:``/``file:`` URLs and raw HTML/iframes in task title/objective/
  description/acceptance/owned paths/notes/tests and review/finding summary/
  description/components; serialized Phase 3 API values remain inert JSON text
  data in the exact redacted string/list/dict shapes.
* Static scan of workflow/drawer/review frontend modules asserts no unsafe
  ``innerHTML``/HTML APIs, eval/Function sinks or dangerous URL constructs;
  T-028 case/static evidence exists and the served shell has no inline
  script/style or external URLs.

All fixtures are created under temporary roots; real repository ``.autonomous``
and token/secret content are never read or written.
"""
from __future__ import annotations

import ast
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
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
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
REPO_ROOT = Path(__file__).resolve().parents[2]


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
    paths,
    redaction,
    routes_phase3,
    store,
    workflow,
)
from dashboard.config import (  # noqa: E402
    CONTENT_SECURITY_POLICY,
    FINDING_FIELDS,
    REVIEW_FIELDS,
    SECURITY_HEADERS,
    TASK_DETAIL_FIELDS,
    DashboardConfig,
)
from dashboard.tests import fixtures  # noqa: E402

FIXED_NOW = datetime(2026, 12, 30, 12, 5, 0, tzinfo=timezone.utc)
FIXED_NOW_ISO = "2026-12-30T12:05:00+00:00"
STATIC_ROOT_FILES = {
    "index.html": (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<title>Security fixture</title></head><body><main><h1>Security</h1>"
        "</main></body></html>\n"
    ),
    "assets/app.css": "body{margin:0}\n",
    "assets/module.mjs": "export const value = 7;\n",
}
SECRET_CANARY = "PHASE3_SECRET_CANARY_9f8e7d6c5b4a"
PRIMARY_MARKER = "PRIMARY-ONLY-CANARY"
SECONDARY_MARKER = "SECONDARY-CANARY-ONLY"


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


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
                try:
                    digest = hashlib.sha256(path.read_bytes()).hexdigest()
                except OSError:
                    digest = "<unreadable>"
                result[rel] = (
                    "file",
                    digest,
                    st.st_mode & 0o777,
                    st.st_mtime_ns,
                    st.st_size,
                )
    return result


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
    if body:
        lines.append(f"Content-Length: {len(body)}")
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


def wait_until(predicate: Any, timeout: float = 4.0, interval: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def recv_until(
    sock: socket.socket,
    predicate: Any,
    *,
    initial: bytes = b"",
    timeout: float = 4.0,
) -> bytes:
    data = bytearray(initial)
    deadline = time.monotonic() + timeout
    sock.settimeout(0.2)
    while time.monotonic() < deadline:
        if predicate(bytes(data)):
            return bytes(data)
        try:
            chunk = sock.recv(65536)
        except socket.timeout:
            continue
        except OSError:
            break
        if not chunk:
            break
        data.extend(chunk)
    return bytes(data)


def write_static_root(root: Path, files: dict[str, str | bytes] | None = None) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    merged = dict(STATIC_ROOT_FILES)
    if files:
        merged.update(files)
    for rel, content in merged.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
    return root


def create_http_server(
    *,
    data_root: Path,
    static_root: Path,
    log_stream: io.StringIO,
    **kwargs: Any,
) -> tuple[Any, threading.Thread]:
    config = DashboardConfig(
        data_root=data_root,
        static_root=static_root,
        clock=lambda: FIXED_NOW,
        port=0,
        host="127.0.0.1",
    )
    kwargs.setdefault("read_timeout", 2.0)
    kwargs.setdefault("write_timeout", 2.0)
    kwargs.setdefault("log_stream", log_stream)
    server = http_module.create_server(config, **kwargs)
    thread = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.02},
        name=f"phase3-security-serve-{id(server)}",
        daemon=True,
    )
    thread.start()
    return server, thread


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


class SecurityTestBase(unittest.TestCase):
    maxDiff = None

    def make_temp_dir(self, prefix: str = "phase3-sec-") -> Path:
        td = tempfile.TemporaryDirectory(prefix=prefix)
        self.addCleanup(td.cleanup)
        return Path(td.name)

    def make_static_root(self, files: dict[str, str | bytes] | None = None) -> Path:
        root = self.make_temp_dir("phase3-sec-static-")
        write_static_root(root, files)
        return root

    def start_server(
        self,
        *,
        data_root: Path,
        static_root: Path | None = None,
        log_stream: io.StringIO | None = None,
        **kwargs: Any,
    ) -> tuple[Any, io.StringIO]:
        static = static_root if static_root is not None else self.make_static_root()
        logs = log_stream if log_stream is not None else io.StringIO()
        server, thread = create_http_server(
            data_root=data_root,
            static_root=static,
            log_stream=logs,
            **kwargs,
        )
        self.addCleanup(stop_server, server, thread)
        return server, logs

    def request(
        self,
        server: Any,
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
                header_map[key] = (
                    header_map[key] + ", " + value if key in header_map else value
                )
            return Response(resp.status, header_map, data)
        finally:
            conn.close()

    def assert_security_headers(self, response: Response) -> None:
        for name, value in SECURITY_HEADERS.items():
            self.assertEqual(
                response.header(name),
                value,
                msg=f"missing/wrong security header {name} for status {response.status}",
            )
        self.assertEqual(
            response.header("content-security-policy"), CONTENT_SECURITY_POLICY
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
        else:
            self.assertIsNone(data["data"])
            self.assertIsInstance(data["error"], dict)
            self.assertIsInstance(data["error"].get("code"), str)
            self.assertTrue(data["error"]["code"])
            self.assertIsInstance(data["error"].get("message"), str)
            self.assertTrue(data["error"]["message"])
            self.assertNotIn("\n", data["error"]["message"])
            self.assertNotIn("\r", data["error"]["message"])
        if revision is not ...:
            self.assertEqual(data["revision"], revision)
        return data

    def assert_no_forbidden_text(
        self, payload: bytes | str, values: list[str]
    ) -> None:
        text = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else payload
        for value in values:
            self.assertNotIn(value, text, msg=f"forbidden value leaked: {value!r}")

    def assert_json_error(
        self,
        response: Response,
        status: int,
        code: str,
        *,
        forbidden: list[str] | None = None,
        revision: Any = ...,
    ) -> dict[str, Any]:
        self.assertEqual(response.status, status)
        self.assert_security_headers(response)
        self.assertEqual(response.header("cache-control"), "no-store")
        self.assertIsNone(response.header("etag"))
        envelope = self.assert_envelope(response, ok=False, revision=revision)
        self.assertEqual(envelope["error"]["code"], code)
        values = ["Traceback", 'File "', ".runtime-token", "plugin_token_sha256"]
        if forbidden:
            values.extend(forbidden)
        self.assert_no_forbidden_text(response.body, values)
        return envelope


def build_phase3_canary_root(root: Path) -> fixtures.FixtureInfo:
    """Create the Phase 3 canary fixture plus a clean secondary project."""
    info = fixtures.build_variant_root(root, "canary")
    pid = info.project_id
    token = fixtures.CANARY_TOKEN
    token_hash = info.token_sha256
    token_rel = fixtures.TOKEN_REL
    token_abs = str(root / token_rel)
    canary_ses = fixtures.CANARY_SES_SESSION
    canary_plain = fixtures.CANARY_NON_SES_SESSION
    canary_source = fixtures.CANARY_NON_SES_SOURCE
    dirty = (
        f"Phase3 canary {canary_ses} session_id={canary_plain} "
        f"source_session_id={canary_source} token={token} "
        f"plugin_token_sha256={token_hash} token_path={token_abs} "
        f"{root}/.autonomous/projects/{pid}/state.json "
        "Traceback (most recent call last):\n"
        f'  File "{root}/orchestration/orchctl.py", line 9, in main\n'
        f"RuntimeError: raw stderr leak {token}\n"
    )
    state = read_json(info.state_path)
    task = state["tasks"]["T-001"]
    task["title"] = f"{PRIMARY_MARKER} Canary title {dirty}"
    task["objective"] = f"Canary objective {dirty}"
    task["description"] = dirty
    task["expected_output"] = f"Canary output {dirty}"
    task["summary"] = dirty
    task["inputs"] = [dirty, canary_ses, f"session_id={canary_plain}"]
    task["acceptance_criteria"] = [dirty]
    task["owned_paths"] = [
        f"generated/canary/{canary_ses}",
        f"generated/canary/session_id={canary_plain}",
        f"generated/canary/{token_abs}",
    ]
    task["assignment_override"] = {
        "from": "backend-engineer",
        "to": "canary-agent",
        "reason": dirty,
    }
    task["failure"] = {
        "id": "FAIL-900",
        "task_id": "T-001",
        "type": "task_failed",
        "reason": dirty,
        "attempt": 1,
        "at": "2026-12-30T12:04:00+00:00",
        "token": token,
        "plugin_token_sha256": token_hash,
        "secret": SECRET_CANARY,
        "password": SECRET_CANARY,
        "session_id": canary_plain,
    }
    task["tests"] = [
        {
            "command": f"python3 -m unittest {canary_ses}",
            "exit_code": 0,
            "summary": dirty,
            "output": dirty,
            "secret": SECRET_CANARY,
        }
    ]
    task["notes"] = {
        "findings": [dirty],
        "risks": [f"risk session_id={canary_plain} {canary_ses}"],
        "assumptions": [f"assumption {token_abs}"],
        "dependencies": [f"dependency token={token}"],
        "recommended_next_actions": [dirty],
        "secret": [SECRET_CANARY],
    }

    review = next(
        (item for item in state.get("reviews", []) if item.get("findings")), None
    )
    if review is None:
        review = state["reviews"][0]
        review.setdefault("findings", []).append(
            {
                "id": "F-900",
                "review_id": review["id"],
                "severity": "Low",
                "category": "testing",
                "description": dirty,
                "evidence": dirty,
                "component": dirty,
                "fix": dirty,
                "acceptance": dirty,
                "status": "OPEN",
                "resolution": None,
                "resolved_at": None,
            }
        )
    review["summary"] = dirty
    review["file"] = f"{root}/.autonomous/projects/{pid}/REVIEWS/planning/canary.json"
    finding = review["findings"][0]
    for field in (
        "description",
        "evidence",
        "component",
        "fix",
        "acceptance",
        "resolution",
    ):
        finding[field] = dirty
    finding["secret"] = SECRET_CANARY
    finding["token_path"] = token_abs
    finding["session_id"] = canary_plain

    state["history"].append(
        {
            "at": "2026-12-30T12:04:59+00:00",
            "event": "task_progress",
            "details": {
                "task": "T-001",
                "session": canary_plain,
                "session_id": canary_ses,
                "source_session_id": canary_source,
                "parent_session_extra": canary_plain,
                "orchestrator_sessions": [canary_ses, canary_plain],
                "history": {"details": {"session": canary_plain}},
                "token_path": token_abs,
                "plugin_token_sha256": token_hash,
                "token": token,
                "secret": SECRET_CANARY,
                "note": dirty,
            },
        }
    )
    write_json(info.state_path, state)
    info.state = state

    engine = fixtures.EngineInfo(
        root=root,
        token=info.token,
        token_sha256=info.token_sha256,
        plugin_sha256=info.plugin_sha256,
        agent_count=29,
    )
    secondary = fixtures.add_project(
        root,
        "phase3-secondary",
        task_count=4,
        wave_count=1,
        event_count=8,
        engine=engine,
    )
    secondary_state = read_json(secondary.state_path)
    secondary_state["tasks"]["T-001"]["title"] = f"{SECONDARY_MARKER} title"
    secondary_state["tasks"]["T-001"]["objective"] = f"{SECONDARY_MARKER} objective"
    secondary_state["reviews"][0]["summary"] = f"{SECONDARY_MARKER} review"
    write_json(secondary.state_path, secondary_state)
    info.extra = {
        **info.extra,
        "dirty": dirty,
        "secret_canary": SECRET_CANARY,
        "secondary_id": secondary.project_id,
        "primary_marker": PRIMARY_MARKER,
        "secondary_marker": SECONDARY_MARKER,
    }
    return info


def canary_forbidden(
    root: Path, info: fixtures.FixtureInfo, *, include_runtime_error: bool = True
) -> list[str]:
    values = [
        fixtures.CANARY_TOKEN,
        info.token_sha256,
        "plugin_token_sha256",
        fixtures.TOKEN_REL,
        str(root / fixtures.TOKEN_REL),
        str(root),
        fixtures.CANARY_SES_SESSION,
        fixtures.CANARY_NON_SES_SESSION,
        fixtures.CANARY_NON_SES_SOURCE,
        SECRET_CANARY,
        "Traceback",
        'File "',
    ]
    if include_runtime_error:
        values.append("RuntimeError")
    return values


# --------------------------------------------------------------------------- canary / boundary


class Phase3CanarySecurityTests(SecurityTestBase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._tmp_data = tempfile.TemporaryDirectory(prefix="phase3-sec-canary-data-")
        cls.addClassCleanup(cls._tmp_data.cleanup)
        cls.root = Path(cls._tmp_data.name)
        cls.info = build_phase3_canary_root(cls.root)
        cls.pid = cls.info.project_id
        cls.secondary_pid = cls.info.extra["secondary_id"]
        cls._tmp_static = tempfile.TemporaryDirectory(prefix="phase3-sec-canary-static-")
        cls.addClassCleanup(cls._tmp_static.cleanup)
        cls.static_root = write_static_root(Path(cls._tmp_static.name))
        cls.log_stream = io.StringIO()
        cls.server, cls._thread = create_http_server(
            data_root=cls.root,
            static_root=cls.static_root,
            log_stream=cls.log_stream,
        )
        cls.addClassCleanup(stop_server, cls.server, cls._thread)
        cls.forbidden = canary_forbidden(cls.root, cls.info)
        cls.forbidden_log = canary_forbidden(
            cls.root, cls.info, include_runtime_error=False
        )

    def _log_tail(self, start: int) -> str:
        return self.log_stream.getvalue()[start:]

    def _wait_for_log(self, start: int, needle: str) -> str:
        wait_until(
            lambda: needle in self.log_stream.getvalue()[start:],
            timeout=2.0,
        )
        return self._log_tail(start)

    def test_canary_redacted_in_workflow_task_detail_and_reviews(self) -> None:
        self.assertFalse(self.root.resolve().is_relative_to(REPO_ROOT.resolve()))
        raw_state = self.info.state_path.read_text(encoding="utf-8")
        self.assertIn(fixtures.CANARY_SES_SESSION, raw_state)
        self.assertIn(fixtures.CANARY_NON_SES_SESSION, raw_state)
        self.assertIn("plugin_token_sha256", raw_state)
        self.assertIn(SECRET_CANARY, raw_state)
        state = read_json(self.info.state_path)
        nested_events = [
            event
            for event in state["history"]
            if isinstance(event.get("details"), dict)
            and isinstance(event["details"].get("history"), dict)
            and isinstance(event["details"]["history"].get("details"), dict)
            and event["details"]["history"]["details"].get("session")
            == fixtures.CANARY_NON_SES_SESSION
        ]
        self.assertTrue(nested_events)
        nested_redacted = json.dumps(
            redaction.redact(nested_events[0], data_root=self.root)
        )
        self.assertNotIn(fixtures.CANARY_NON_SES_SESSION, nested_redacted)
        self.assertNotIn(fixtures.CANARY_SES_SESSION, nested_redacted)
        self.assertNotIn(SECRET_CANARY, nested_redacted)
        self.assertNotIn(fixtures.CANARY_TOKEN, nested_redacted)
        self.assertIn("<redacted-session>", nested_redacted)

        wf = self.request(
            self.server, "GET", f"/api/projects/{self.pid}/workflow"
        )
        self.assertEqual(wf.status, 200)
        self.assert_security_headers(wf)
        self.assert_envelope(wf, ok=True)
        self.assert_no_forbidden_text(wf.body, self.forbidden)
        self.assertNotIn("plugin_token_sha256", wf.text())
        self.assertNotIn("secret", wf.text())
        for placeholder in (
            "ses_<redacted>",
            "<redacted-session>",
            "<token-path>",
            "<redacted-token>",
            "<path>",
        ):
            self.assertIn(placeholder, wf.text(), placeholder)

        detail = self.request(
            self.server, "GET", f"/api/projects/{self.pid}/tasks/T-001"
        )
        self.assertEqual(detail.status, 200)
        self.assert_security_headers(detail)
        detail_env = self.assert_envelope(detail, ok=True)
        self.assertEqual(
            set(detail_env["data"]),
            set(TASK_DETAIL_FIELDS) | set(workflow.TASK_DETAIL_EXTRA_FIELDS),
        )
        self.assert_no_forbidden_text(detail.body, self.forbidden)
        self.assertNotIn("plugin_token_sha256", detail.text())
        self.assertNotIn("secret", detail.text())
        for placeholder in (
            "ses_<redacted>",
            "<redacted-session>",
            "<token-path>",
            "<redacted-token>",
            "<path>",
        ):
            self.assertIn(placeholder, detail.text(), placeholder)
        for literal in ("result_file", "baseline_file"):
            self.assertNotIn(literal, detail.text())

        reviews = self.request(
            self.server, "GET", f"/api/projects/{self.pid}/reviews"
        )
        self.assertEqual(reviews.status, 200)
        self.assert_security_headers(reviews)
        r_env = self.assert_envelope(reviews, ok=True)
        self.assertGreater(r_env["data"]["review_count"], 0)
        self.assert_no_forbidden_text(reviews.body, self.forbidden)
        self.assertNotIn("plugin_token_sha256", reviews.text())
        self.assertNotIn("secret", reviews.text())
        for placeholder in (
            "ses_<redacted>",
            "<redacted-session>",
            "<token-path>",
            "<redacted-token>",
            "<path>",
        ):
            self.assertIn(placeholder, reviews.text(), placeholder)
        for review in r_env["data"]["reviews"]:
            self.assertEqual(set(review), set(REVIEW_FIELDS))
            for finding in review["findings"]:
                self.assertEqual(set(finding), set(FINDING_FIELDS))

    def test_canary_absent_from_sse_errors_logs_and_sanitized_request_paths(self) -> None:
        host = f"127.0.0.1:{self.server.port}"
        original_state = self.info.state_path.read_bytes()
        sock, status, headers, rest = open_sse_socket(
            self.server.port,
            raw_payload(
                "GET", f"/api/projects/{self.pid}/events", host=host
            ),
        )
        frames = rest
        try:
            response = Response(status, headers, rest)
            self.assertEqual(status, 200)
            self.assert_security_headers(response)
            self.assertEqual(
                response.header("content-type"),
                "text/event-stream; charset=utf-8",
            )
            self.assertEqual(response.header("cache-control"), "no-store")
            self.assertIsNone(response.header("etag"))
            self.assert_no_forbidden_text(rest, self.forbidden)
            first_end = rest.find(b"\n\n")
            self.assertNotEqual(first_end, -1)
            connected = parse_sse_frame(rest[: first_end + 2])
            self.assertEqual(connected.get("event"), "connected")
            self.assertEqual(connected["data"]["project_id"], self.pid)

            state = read_json(self.info.state_path)
            state["tasks"]["T-001"]["summary"] = (
                str(state["tasks"]["T-001"].get("summary") or "") + " revised"
            )
            write_json(self.info.state_path, state)
            frames = recv_until(
                sock,
                lambda data: b"event: state_changed" in data,
                initial=rest,
                timeout=4.0,
            )
            self.assertIn(b"event: state_changed", frames)
            self.assert_no_forbidden_text(frames, self.forbidden)
            changed_frame = frames[frames.find(b"event: state_changed") :]
            changed_frame = changed_frame[: changed_frame.find(b"\n\n") + 2]
            changed = parse_sse_frame(changed_frame)
            self.assertEqual(changed.get("event"), "state_changed")
            self.assertEqual(changed["data"]["project_id"], self.pid)
        finally:
            sock.close()
            self.info.state_path.write_bytes(original_state)
        self.assertTrue(
            wait_until(
                lambda: self.server.broker.connection_count(self.pid) == 0,
                timeout=4.0,
            )
        )
        self.assertTrue(
            wait_until(lambda: self.server.broker.poller_count() == 0, timeout=4.0)
        )

        log_start = len(self.log_stream.getvalue())
        injected = (
            f"{self.info.extra['dirty']} secret={SECRET_CANARY} "
            f"token={fixtures.CANARY_TOKEN} "
            f"plugin_token_sha256={self.info.token_sha256} "
            f"session_id={fixtures.CANARY_NON_SES_SESSION}"
        )
        with mock.patch.object(
            workflow,
            "build_workflow_response",
            side_effect=RuntimeError(injected),
        ):
            failed = self.request(
                self.server, "GET", f"/api/projects/{self.pid}/workflow"
            )
        self.assertEqual(failed.status, 500)
        self.assert_security_headers(failed)
        self.assertEqual(failed.header("cache-control"), "no-store")
        self.assertIsNone(failed.header("etag"))
        failed_env = self.assert_envelope(failed, ok=False)
        self.assertEqual(failed_env["error"]["code"], "internal_error")
        self.assertEqual(failed_env["error"]["message"], "internal server error")
        self.assert_no_forbidden_text(failed.body, self.forbidden)
        log_text = self._wait_for_log(
            log_start, "GET /api/projects/{projectId}/workflow 500"
        )
        self.assert_no_forbidden_text(log_text, self.forbidden_log)
        self.assertIn("internal_error", log_text)
        self.assertIn("error_type=RuntimeError", log_text)

        log_start = len(self.log_stream.getvalue())
        malformed_cases = [
            f"/api/projects/{fixtures.CANARY_SES_SESSION}/workflow",
            f"/api/projects/{self.pid}/workflow?token={fixtures.CANARY_TOKEN}&secret={SECRET_CANARY}",
            f"/{fixtures.CANARY_NON_SES_SESSION}/workflow",
        ]
        for path in malformed_cases:
            with self.subTest(path=path):
                response = parse_raw_response(
                    raw_exchange(
                        self.server.port,
                        raw_payload("GET", path, host=host),
                    )
                )
                if "?" in path:
                    self.assertEqual(response.status, 400)
                    self.assertEqual(response.header("cache-control"), "no-store")
                    self.assert_security_headers(response)
                    env = self.assert_envelope(response, ok=False, revision=None)
                    self.assertEqual(env["error"]["code"], "invalid_request")
                    self.assert_no_forbidden_text(response.body, self.forbidden)
                else:
                    self.assertIn(response.status, (400, 404))
                    self.assert_security_headers(response)
                    self.assert_no_forbidden_text(response.body, self.forbidden)
        log_text = self._log_tail(log_start)
        wait_until(lambda: len(self._log_tail(log_start)) > 0, timeout=2.0)
        log_text = self._log_tail(log_start)
        self.assertTrue(log_text.strip())
        self.assert_no_forbidden_text(log_text, self.forbidden_log)
        for line in log_text.splitlines():
            self.assertTrue(line.startswith("dashboard: "), line)
            self.assertNotIn("\r", line)

    def test_malformed_traversal_cross_project_security_headers_and_no_mutation(self) -> None:
        pid = self.pid
        secondary_pid = self.secondary_pid
        before = fingerprint_temp_tree(self.root)
        log_start = len(self.log_stream.getvalue())
        host = f"127.0.0.1:{self.server.port}"

        for path in (
            f"/api/projects/{pid}/workflow",
            f"/api/projects/{pid}/tasks/T-001",
            f"/api/projects/{pid}/reviews",
            f"/api/projects/{secondary_pid}/workflow",
            f"/api/projects/{secondary_pid}/reviews",
        ):
            with self.subTest(cross_project=path):
                response = self.request(self.server, "GET", path)
                self.assertEqual(response.status, 200)
                self.assert_security_headers(response)
                self.assert_envelope(response, ok=True)
                self.assert_no_forbidden_text(response.body, self.forbidden)
                if pid in path:
                    self.assertNotIn(SECONDARY_MARKER, response.text())
                else:
                    self.assertNotIn(PRIMARY_MARKER, response.text())
                    self.assertNotIn(f"/{pid}/", response.text())

        with mock.patch.object(
            store, "load_snapshot", side_effect=AssertionError("file access")
        ) as loader:
            for path in (
                "/api/projects/bad!id/workflow",
                "/api/projects/bad!id/tasks/T-001",
                "/api/projects/bad!id/reviews",
            ):
                with self.subTest(bad_project=path):
                    response = self.request(self.server, "GET", path)
                    self.assert_json_error(
                        response,
                        400,
                        "invalid_project_id",
                        forbidden=self.forbidden,
                        revision=None,
                    )
            for bad_task in ("bad.task", "T-001.extra", "-T001", "a" * 65):
                with self.subTest(bad_task=bad_task):
                    response = self.request(
                        self.server,
                        "GET",
                        f"/api/projects/{pid}/tasks/{bad_task}",
                    )
                    self.assert_json_error(
                        response,
                        400,
                        "invalid_task_id",
                        forbidden=self.forbidden,
                        revision=None,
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
                    response = parse_raw_response(
                        raw_exchange(
                            self.server.port,
                            raw_payload("GET", target, host=host),
                        )
                    )
                    self.assertEqual(response.status, 400)
                    self.assert_security_headers(response)
                    self.assertEqual(response.header("cache-control"), "no-store")
                    env = self.assert_envelope(response, ok=False, revision=None)
                    self.assertEqual(env["error"]["code"], code)
                    self.assert_no_forbidden_text(response.body, self.forbidden)
            loader.assert_not_called()

        nul_response = parse_raw_response(
            raw_exchange(
                self.server.port,
                b"GET /api/health\x00 HTTP/1.1\r\nHost: "
                + host.encode("latin-1")
                + b"\r\n\r\n",
            )
        )
        self.assert_json_error(
            nul_response,
            400,
            "nul_byte",
            forbidden=self.forbidden,
            revision=None,
        )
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
                    forbidden=self.forbidden,
                    revision=None,
                )
        unknown_task = self.request(
            self.server, "GET", f"/api/projects/{pid}/tasks/T-999"
        )
        self.assert_json_error(
            unknown_task,
            404,
            "not_found",
            forbidden=self.forbidden,
            revision="sha256:"
            + hashlib.sha256(self.info.state_path.read_bytes()).hexdigest(),
        )
        cross_traversal = parse_raw_response(
            raw_exchange(
                self.server.port,
                raw_payload(
                    "GET",
                    f"/api/projects/{pid}/tasks/../{secondary_pid}",
                    host=host,
                ),
            )
        )
        self.assert_json_error(
            cross_traversal,
            400,
            "path_traversal",
            forbidden=self.forbidden,
            revision=None,
        )
        self.assertNotIn(SECONDARY_MARKER, cross_traversal.text())

        # Success GET/HEAD + ETag/304 + errors all carry security/no-store headers.
        for path in (
            f"/api/projects/{pid}/workflow",
            f"/api/projects/{pid}/tasks/T-001",
            f"/api/projects/{pid}/reviews",
        ):
            with self.subTest(headers_path=path):
                get_resp = self.request(self.server, "GET", path)
                self.assertEqual(get_resp.status, 200)
                self.assert_security_headers(get_resp)
                self.assertEqual(get_resp.header("cache-control"), "no-store")
                etag = get_resp.header("etag")
                self.assertIsNotNone(etag)
                head_resp = self.request(self.server, "HEAD", path)
                self.assertEqual(head_resp.status, 200)
                self.assertEqual(head_resp.body, b"")
                self.assert_security_headers(head_resp)
                self.assertEqual(head_resp.header("etag"), etag)
                self.assertEqual(head_resp.header("cache-control"), "no-store")
                self.assertEqual(
                    head_resp.header("content-length"), str(len(get_resp.body))
                )
                not_modified = self.request(
                    self.server,
                    "GET",
                    path,
                    headers={"If-None-Match": etag or ""},
                )
                self.assertEqual(not_modified.status, 304)
                self.assertEqual(not_modified.body, b"")
                self.assert_security_headers(not_modified)
                self.assertEqual(not_modified.header("cache-control"), "no-store")

        invalid_review = self.request(
            self.server, "GET", f"/api/projects/{pid}/reviews?verdict=OK"
        )
        self.assert_json_error(
            invalid_review,
            400,
            "invalid_filter",
            forbidden=self.forbidden,
            revision="sha256:"
            + hashlib.sha256(self.info.state_path.read_bytes()).hexdigest(),
        )
        invalid_filter = self.request(
            self.server, "GET", f"/api/projects/{pid}/reviews?phase=PLAN"
        )
        self.assertEqual(invalid_filter.status, 400)
        self.assert_security_headers(invalid_filter)
        self.assertEqual(invalid_filter.header("cache-control"), "no-store")
        self.assertIsNone(invalid_filter.header("etag"))

        # No mutation endpoints and no non-GET/HEAD methods.
        phase3_paths = (
            f"/api/projects/{pid}/workflow",
            f"/api/projects/{pid}/tasks/T-001",
            f"/api/projects/{pid}/reviews",
        )
        for path in (
            f"/api/projects/{pid}/workflow/action",
            f"/api/projects/{pid}/tasks/T-001/status",
            f"/api/projects/{pid}/reviews/approve",
            f"/api/projects/{pid}/mutate",
        ):
            with self.subTest(control_path=path):
                response = self.request(self.server, "GET", path)
                self.assert_json_error(
                    response,
                    404,
                    "not_found",
                    forbidden=self.forbidden,
                    revision=None,
                )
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
                    env = self.assert_envelope(response, ok=False, revision=None)
                    self.assertEqual(env["error"]["code"], "method_not_allowed")
                    self.assert_no_forbidden_text(response.body, self.forbidden)

        static_index = self.request(self.server, "GET", "/")
        self.assertEqual(static_index.status, 200)
        self.assert_security_headers(static_index)
        self.assertEqual(static_index.header("content-type"), "text/html; charset=utf-8")

        log_text = self._wait_for_log(
            log_start, f"/api/projects/{{projectId}}/tasks/{{taskId}} 200"
        )
        self.assert_no_forbidden_text(log_text, self.forbidden_log)
        for line in log_text.splitlines():
            self.assertTrue(line.startswith("dashboard: "), line)
        self.assertEqual(fingerprint_temp_tree(self.root), before)

    def test_phase3_requests_read_only_allowlisted_canonical_files(self) -> None:
        pid = self.pid
        recorded: list[str] = []
        original_safe_read = store.safe_read_bytes
        original_open = store.open_regular_fd_no_follow

        def recording_safe_read(*args: Any, **kwargs: Any) -> bytes:
            if len(args) >= 2:
                recorded.append(str(args[1]))
            return original_safe_read(*args, **kwargs)

        def recording_open(*args: Any, **kwargs: Any) -> int:
            if len(args) >= 2:
                recorded.append(str(args[1]))
            return original_open(*args, **kwargs)

        before = fingerprint_temp_tree(self.root)
        with mock.patch.object(
            store, "safe_read_bytes", side_effect=recording_safe_read
        ), mock.patch.object(
            store, "open_regular_fd_no_follow", side_effect=recording_open
        ):
            for path in (
                f"/api/projects/{pid}/workflow",
                f"/api/projects/{pid}/tasks/T-001",
                f"/api/projects/{pid}/reviews",
            ):
                response = self.request(self.server, "GET", path)
                self.assertEqual(response.status, 200)
        self.assertTrue(recorded)
        allowed = {
            f".autonomous/projects/{pid}/state.json",
            f".autonomous/projects/{pid}/config.json",
            "orchestration/config.json",
            ".autonomous/.lock",
        }
        self.assertTrue(
            set(recorded) <= allowed,
            f"unexpected read paths: {sorted(set(recorded) - allowed)}",
        )
        for rel in recorded:
            for forbidden in (
                ".opencode",
                ".runtime-token",
                ".env",
                "secrets",
                ".pem",
                ".key",
                ".git",
            ):
                self.assertNotIn(forbidden, rel)
        self.assertEqual(fingerprint_temp_tree(self.root), before)

    def test_phase3_backend_modules_have_no_direct_io_or_secret_access(self) -> None:
        forbidden_imports = {
            "subprocess",
            "sqlite3",
            "shelve",
            "pickle",
            "tempfile",
            "shutil",
            "socket",
            "urllib.request",
            "requests",
        }
        forbidden_calls = {
            "open",
            "read_text",
            "read_bytes",
            "write_text",
            "write_bytes",
            "stat",
            "lstat",
            "mkdir",
            "makedirs",
            "unlink",
            "remove",
            "rename",
            "rmtree",
            "Popen",
            "system",
            "popen",
            "check_output",
            "run",
        }
        forbidden_literals = (
            ".runtime-token",
            ".opencode",
            "plugin_token_sha256",
            "token_sha256",
            "runtime_token_sha256",
            ".env",
            ".netrc",
            ".npmrc",
            "secrets.yaml",
            "secrets.yml",
            "credentials.json",
            ".aws/credentials",
            "OPENCODE_SESSION_ID",
            "ORCHESTRATION_PLUGIN_TOKEN",
            "os.environ",
        )
        for module in (workflow, routes_phase3):
            path = Path(module.__file__)
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(path))
            imported: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported.update(alias.name.split(".")[0] for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported.add(node.module.split(".")[0])
            self.assertEqual(
                imported & forbidden_imports,
                set(),
                msg=f"{path.name} imports forbidden modules",
            )
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                if isinstance(func, ast.Name):
                    self.assertNotIn(
                        func.id,
                        forbidden_calls,
                        f"{path.name}:{node.lineno}: forbidden call {func.id}",
                    )
                elif isinstance(func, ast.Attribute):
                    self.assertNotIn(
                        func.attr,
                        forbidden_calls,
                        f"{path.name}:{node.lineno}: forbidden call .{func.attr}",
                    )
                    if isinstance(func.value, ast.Name) and func.value.id == "os":
                        self.assertIn(
                            func.attr,
                            {"PathLike"},
                            f"{path.name}:{node.lineno}: unexpected os access",
                        )
            docstring_constants: set[int] = set()
            for node in ast.walk(tree):
                if isinstance(
                    node,
                    (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef),
                ):
                    body = getattr(node, "body", [])
                    if (
                        body
                        and isinstance(body[0], ast.Expr)
                        and isinstance(body[0].value, ast.Constant)
                        and isinstance(body[0].value.value, str)
                    ):
                        docstring_constants.add(id(body[0].value))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and id(node) not in docstring_constants
                ):
                    for literal in forbidden_literals:
                        self.assertNotIn(
                            literal,
                            node.value,
                            f"{path.name}: forbidden literal {literal!r}",
                        )


# --------------------------------------------------------------------------- malicious payload / static


PAYLOADS = (
    "<script>alert('phase3-xss')</script>",
    '<img src=x onerror="window.__xss=1">',
    '<iframe src="javascript:alert(1)"></iframe>',
    '<svg onload="alert(2)"></svg>',
    '" onmouseover="alert(3)" data-x="1',
    "javascript:alert(4)",
    "data:text/html,<script>alert(5)</script>",
    "vbscript:msgbox(6)",
    "file:///etc/passwd",
    "<b>raw-html-bold</b></textarea>",
)


def build_malicious_root(root: Path) -> fixtures.FixtureInfo:
    info = fixtures.build_healthy_root(
        root, "phase3-malicious", task_count=6, wave_count=2, event_count=20
    )
    state = read_json(info.state_path)
    task = state["tasks"]["T-001"]
    task["title"] = f"{PAYLOADS[0]} {PAYLOADS[1]}"
    task["objective"] = f"{PAYLOADS[2]} {PAYLOADS[4]}"
    task["description"] = (
        f"{PAYLOADS[3]} {PAYLOADS[5]} {PAYLOADS[6]} {PAYLOADS[7]} {PAYLOADS[8]}"
    )
    task["expected_output"] = f"{PAYLOADS[8]} {PAYLOADS[9]}"
    task["inputs"] = [PAYLOADS[0], PAYLOADS[2], PAYLOADS[5]]
    task["acceptance_criteria"] = [
        PAYLOADS[1],
        PAYLOADS[3],
        PAYLOADS[6],
        PAYLOADS[9],
    ]
    task["owned_paths"] = [
        f"generated/{PAYLOADS[0]}",
        PAYLOADS[5],
        "<iframe src=x></iframe>",
    ]
    task["summary"] = f"{PAYLOADS[0]} {PAYLOADS[2]} {PAYLOADS[6]}"
    task["notes"] = {
        "findings": [f"note {PAYLOADS[1]}"],
        "risks": [f"risk {PAYLOADS[5]}"],
        "assumptions": [f"assumption {PAYLOADS[6]}"],
        "dependencies": [f"dependency {PAYLOADS[7]}"],
        "recommended_next_actions": [f"next {PAYLOADS[8]} {PAYLOADS[9]}"],
    }
    task["assignment_override"] = {
        "from": "backend-engineer",
        "to": "test-engineer",
        "reason": f"override {PAYLOADS[3]}",
    }
    task["tests"] = [
        {
            "command": f"python3 -m unittest {PAYLOADS[0]}",
            "exit_code": 0,
            "summary": f"summary {PAYLOADS[1]}",
            "output": f"output {PAYLOADS[5]} {PAYLOADS[6]}",
        }
    ]
    wave = state["waves"]["W1"]
    wave["objective"] = f"wave {PAYLOADS[2]} {PAYLOADS[9]}"

    review = next(
        (
            item
            for item in state.get("reviews", [])
            if item.get("phase") == "execution"
            and item.get("wave") == "W1"
            and item.get("findings")
        ),
        None,
    )
    if review is None:
        review = next(
            item for item in state.get("reviews", []) if item.get("findings")
        )
    review["summary"] = f"review {PAYLOADS[0]} {PAYLOADS[2]} {PAYLOADS[6]}"
    finding = review["findings"][0]
    finding["description"] = (
        f"finding {PAYLOADS[0]} {PAYLOADS[1]} {PAYLOADS[6]}"
    )
    finding["component"] = f"component {PAYLOADS[2]} {PAYLOADS[7]}"
    finding["evidence"] = f"evidence {PAYLOADS[3]} {PAYLOADS[8]}"
    finding["fix"] = f"fix {PAYLOADS[4]} {PAYLOADS[5]}"
    finding["acceptance"] = f"acceptance {PAYLOADS[1]} {PAYLOADS[9]}"
    finding["resolution"] = f"resolution {PAYLOADS[6]}"
    write_json(info.state_path, state)
    info.state = state
    info.extra = {**info.extra, "malicious_review_id": review["id"], "malicious_finding_id": finding["id"]}
    return info


class Phase3MaliciousPayloadSecurityTests(SecurityTestBase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._tmp_data = tempfile.TemporaryDirectory(
            prefix="phase3-sec-malicious-data-"
        )
        cls.addClassCleanup(cls._tmp_data.cleanup)
        cls.root = Path(cls._tmp_data.name)
        cls.info = build_malicious_root(cls.root)
        cls.pid = cls.info.project_id
        cls._tmp_static = tempfile.TemporaryDirectory(
            prefix="phase3-sec-malicious-static-"
        )
        cls.addClassCleanup(cls._tmp_static.cleanup)
        cls.static_root = write_static_root(Path(cls._tmp_static.name))
        cls.log_stream = io.StringIO()
        cls.server, cls._thread = create_http_server(
            data_root=cls.root,
            static_root=cls.static_root,
            log_stream=cls.log_stream,
        )
        cls.addClassCleanup(stop_server, cls.server, cls._thread)

    def _redact_text(self, value: Any) -> Any:
        return redaction.redact_text(value, data_root=self.root)

    def _redact(self, value: Any) -> Any:
        return redaction.redact(value, data_root=self.root)

    def test_malicious_task_review_fields_remain_inert_json_text_data(self) -> None:
        state = read_json(self.info.state_path)
        task = state["tasks"]["T-001"]
        review_id = self.info.extra["malicious_review_id"]
        finding_id = self.info.extra["malicious_finding_id"]
        malicious_review = next(
            r for r in state["reviews"] if r["id"] == review_id
        )
        malicious_finding = next(
            f for f in malicious_review["findings"] if f["id"] == finding_id
        )

        wf_response = self.request(
            self.server, "GET", f"/api/projects/{self.pid}/workflow"
        )
        detail_response = self.request(
            self.server, "GET", f"/api/projects/{self.pid}/tasks/T-001"
        )
        reviews_response = self.request(
            self.server, "GET", f"/api/projects/{self.pid}/reviews"
        )
        for response in (wf_response, detail_response, reviews_response):
            self.assertEqual(response.status, 200)
            self.assert_security_headers(response)
            self.assertEqual(
                response.header("content-type"),
                http_module.HTTP_JSON_CONTENT_TYPE,
            )
            self.assertEqual(response.header("cache-control"), "no-store")
            self.assertTrue(response.body.lstrip().startswith(b"{"))
            json.loads(response.body.decode("utf-8"))

        raw_combined = (
            wf_response.body + detail_response.body + reviews_response.body
        ).decode("utf-8")
        for marker in (
            "<script>",
            "onerror",
            "onmouseover",
            "javascript:",
            "data:",
            "vbscript:",
            "file:",
            "<iframe",
        ):
            self.assertIn(marker, raw_combined, marker)

        wf_data = self.assert_envelope(wf_response, ok=True)["data"]
        node = next(n for n in wf_data["nodes"] if n["id"] == "T-001")
        self.assertEqual(node["title"], self._redact_text(task["title"]))
        self.assertEqual(node["objective"], self._redact_text(task["objective"]))
        self.assertEqual(node["owned_paths"], self._redact(task["owned_paths"]))
        self.assertEqual(
            node["assignment_override"], self._redact(task["assignment_override"])
        )
        wave_obj = next(w for w in wf_data["waves"] if w["id"] == "W1")
        self.assertEqual(
            wave_obj["objective"],
            self._redact_text(state["waves"]["W1"]["objective"]),
        )
        self.assertIsInstance(node["title"], str)
        self.assertIn("<script>", node["title"])
        self.assertIn("onerror", node["title"])

        detail = self.assert_envelope(detail_response, ok=True)["data"]
        self.assertEqual(
            set(detail),
            set(TASK_DETAIL_FIELDS) | set(workflow.TASK_DETAIL_EXTRA_FIELDS),
        )
        for field in (
            "title",
            "objective",
            "description",
            "expected_output",
            "summary",
        ):
            self.assertEqual(
                detail[field], self._redact_text(task[field]), field
            )
            self.assertIsInstance(detail[field], str)
        for field in ("inputs", "acceptance_criteria", "owned_paths"):
            self.assertEqual(detail[field], self._redact(task[field]), field)
            self.assertIsInstance(detail[field], list)
            self.assertTrue(all(isinstance(item, str) for item in detail[field]))
        self.assertEqual(
            detail["assignment_override"], self._redact(task["assignment_override"])
        )
        self.assertEqual(detail["assignment_override"]["reason"], self._redact_text(task["assignment_override"]["reason"]))
        self.assertEqual(set(detail["notes"]), set(task["notes"]) - {"secret"})
        for key, value in task["notes"].items():
            if key == "secret":
                continue
            self.assertEqual(detail["notes"][key], self._redact(value), key)
            self.assertTrue(
                all(isinstance(item, str) for item in detail["notes"][key])
            )
        self.assertEqual(len(detail["tests"]), len(task["tests"]))
        for actual_entry, source_entry in zip(detail["tests"], task["tests"]):
            self.assertEqual(
                set(actual_entry), {"command", "exit_code", "summary", "output"}
            )
            self.assertEqual(
                actual_entry["command"], self._redact_text(source_entry["command"])
            )
            self.assertEqual(actual_entry["exit_code"], source_entry["exit_code"])
            self.assertEqual(
                actual_entry["summary"], self._redact_text(source_entry["summary"])
            )
            self.assertEqual(
                actual_entry["output"], self._redact_text(source_entry["output"])
            )
        related_review = next(
            r for r in detail["related_reviews"] if r["id"] == review_id
        )
        self.assertEqual(
            related_review["summary"],
            self._redact_text(malicious_review["summary"]),
        )
        related_finding = next(
            f
            for f in related_review["findings"]
            if f["id"] == finding_id
        )
        for field in (
            "description",
            "component",
            "evidence",
            "fix",
            "acceptance",
            "resolution",
        ):
            self.assertEqual(
                related_finding[field],
                self._redact_text(malicious_finding[field]),
                field,
            )
            self.assertIsInstance(related_finding[field], str)
        self.assertEqual(set(related_review), set(REVIEW_FIELDS))
        self.assertEqual(set(related_finding), set(FINDING_FIELDS))

        reviews_data = self.assert_envelope(reviews_response, ok=True)["data"]
        review = next(
            r for r in reviews_data["reviews"] if r["id"] == review_id
        )
        self.assertEqual(
            review["summary"], self._redact_text(malicious_review["summary"])
        )
        finding = next(f for f in review["findings"] if f["id"] == finding_id)
        for field in (
            "description",
            "component",
            "evidence",
            "fix",
            "acceptance",
            "resolution",
        ):
            self.assertEqual(
                finding[field], self._redact_text(malicious_finding[field]), field
            )
        for record in reviews_data["reviews"]:
            self.assertEqual(set(record), set(REVIEW_FIELDS))
            for item in record["findings"]:
                self.assertEqual(set(item), set(FINDING_FIELDS))
        for actual_entry in detail["tests"]:
            self.assertNotIn("<script>", json.dumps(actual_entry.get("exit_code")))

    def test_frontend_workflow_drawer_review_static_sinks_and_case_evidence(self) -> None:
        module_paths = [
            "dashboard/static/js/views/workflow.mjs",
            "dashboard/static/js/views/workflow-filters.mjs",
            "dashboard/static/js/task-drawer.mjs",
            "dashboard/static/js/dag-render.mjs",
            "dashboard/static/js/dom.mjs",
            "dashboard/static/js/format.mjs",
            "dashboard/static/js/markdown.mjs",
        ]
        forbidden_tokens = (
            "innerHTML",
            "outerHTML",
            "insertAdjacentHTML",
            "document.write",
            "createContextualFragment",
            "setHTMLUnsafe",
            "parseHTMLUnsafe",
            "dangerouslySetInnerHTML",
            "DOMParser",
            "eval(",
            "new Function",
            "javascript:",
            "vbscript:",
            "data:text/html",
        )
        sources: dict[str, str] = {}
        for rel in module_paths:
            path = REPO_ROOT / rel
            self.assertTrue(path.is_file(), rel)
            source = path.read_text(encoding="utf-8")
            sources[rel] = source
            for token in forbidden_tokens:
                self.assertNotIn(
                    token,
                    source,
                    f"{rel} must not contain unsafe sink/scheme {token!r}",
                )
            self.assertNotRegex(
                source,
                r"\b(?:href|src)\s*=\s*[\"']\s*(?:javascript|data|vbscript|file):",
                f"{rel} must not assign dangerous URL schemes",
            )
            self.assertNotRegex(
                source,
                r"createElement\(\s*[\"'](?:script|iframe|object|embed)[\"']",
                f"{rel} must not create raw script/iframe/object/embed elements",
            )
        # Safe rendering primitives are present and wired.
        dom_source = sources["dashboard/static/js/dom.mjs"]
        for expected in (
            "textContent",
            "createTextNode",
            "isSafeAttributeName",
            "isSafeUrlAttributeValue",
            "setAttributeSafe",
            "BLOCKED_HTML_TAGS",
            "BLOCKED_ATTRIBUTES",
            "unsafe_attribute",
            "unsafe_url",
        ):
            self.assertIn(expected, dom_source, expected)
        markdown_source = sources["dashboard/static/js/markdown.mjs"]
        for expected in (
            "escapeHtml",
            "sanitizeMarkdownUrl",
            "BLOCKED_URL_SCHEMES",
            '"javascript"',
            '"data"',
            '"vbscript"',
            '"file"',
            "escapeUntrustedText",
        ):
            self.assertIn(expected, markdown_source, expected)
        dag_source = sources["dashboard/static/js/dag-render.mjs"]
        self.assertIn("attributeText", dag_source)
        self.assertIn("[blocked-url]", dag_source)
        self.assertIn("from \"./dom.mjs\"", dag_source)
        workflow_source = sources["dashboard/static/js/views/workflow.mjs"]
        for expected in (
            "from \"../dom.mjs\"",
            "from \"../task-drawer.mjs\"",
            "renderReviewsContent",
            "resolveApiGetEnvelope",
            "[blocked-url]",
        ):
            self.assertIn(expected, workflow_source, expected)
        drawer_source = sources["dashboard/static/js/task-drawer.mjs"]
        for expected in (
            "from \"./dom.mjs\"",
            "normalizeTaskDetail",
            "normalizeReviewRecord",
            "normalizeFindingRecord",
            "setAttributeSafe",
            "text:",
        ):
            self.assertIn(expected, drawer_source, expected)

        # T-028 and T-027 shared unit/rendering checks exist and cover FR-011.
        workflow_cases_path = (
            REPO_ROOT / "dashboard/tests/frontend/cases/workflow-view.cases.mjs"
        )
        workflow_node_path = (
            REPO_ROOT / "dashboard/tests/frontend/node/workflow-view.test.mjs"
        )
        drawer_cases_path = (
            REPO_ROOT / "dashboard/tests/frontend/cases/drawer-viewport.cases.mjs"
        )
        drawer_node_path = (
            REPO_ROOT / "dashboard/tests/frontend/node/drawer-viewport.test.mjs"
        )
        for path in (
            workflow_cases_path,
            workflow_node_path,
            drawer_cases_path,
            drawer_node_path,
        ):
            self.assertTrue(path.is_file(), str(path))
        workflow_cases = workflow_cases_path.read_text(encoding="utf-8")
        for expected in (
            "malicious state fields render as inert text",
            "<script>",
            "onerror",
            "onclick",
            "javascript:",
            "data:",
            "vbscript:",
            "file:",
            "iframe",
        ):
            self.assertIn(expected, workflow_cases, expected)
        workflow_node = workflow_node_path.read_text(encoding="utf-8")
        for expected in (
            "innerHTML",
            "outerHTML",
            "insertAdjacentHTML",
            "document.write",
            "eval(",
            "new Function",
        ):
            self.assertIn(expected, workflow_node, expected)
        drawer_node = drawer_node_path.read_text(encoding="utf-8")
        self.assertIn("innerHTML", drawer_node)
        self.assertIn("insertAdjacentHTML", drawer_node)
        drawer_cases = drawer_cases_path.read_text(encoding="utf-8")
        self.assertTrue(drawer_cases.strip())

        shell_html = (
            REPO_ROOT / "dashboard/static/index.html"
        ).read_text(encoding="utf-8")
        self.assertNotIn("<script>", shell_html)
        self.assertNotIn("<style", shell_html)
        self.assertNotIn("javascript:", shell_html)
        self.assertNotIn("style=", shell_html)
        self.assertNotIn("http://", shell_html)
        self.assertNotIn("https://", shell_html)
        self.assertNotRegex(shell_html, r"(?i)\son[a-z]+\s*=")


if __name__ == "__main__":
    unittest.main()
