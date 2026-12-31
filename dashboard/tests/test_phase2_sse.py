"""Phase 2 SSE real-orchctl mutation, reconnect, restart and cap tests (T-021).

Uses a real loopback ``dashboard.http.create_server`` and real
``dashboard.sse.SseBroker`` with isolated temporary roots:

* A real copied ``orchestration/orchctl.py`` mutation (``failure-add``) with
  no live OpenCode session produces ``state_changed`` within the 2000 ms
  propagation budget, with exact domain hints and ``history_length``, and
  unchanged state produces no duplicate revision event.
* Idle streams receive ``: heartbeat <utc-iso>`` comments.
* Per-project sequence/connection isolation across streams.
* Same-instance ``Last-Event-ID`` skips suppressed sequences while a foreign
  epoch is ignored for dedup; reconnect always receives ``connected`` and
  never replays missed events.
* A server restart generates a new epoch, resets sequence, sends
  ``connected`` and requires clients to refetch canonical endpoints.
* The per-project connection cap of 32 returns structured JSON 503 for the
  33rd connection and releases all sockets/threads/pollers on close.
* A direct atomic state replacement unit test supplements the real-server
  checks.

The real repository ``.autonomous`` tree is never mutated; every file lives in
a temporary root.
"""
from __future__ import annotations

import atexit
import importlib.util
import io
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Restricted test shells may reject `PYTHONDONTWRITEBYTECODE=1 python3 -B`;
# stop this process from writing bytecode for the remaining dashboard imports
# and remove only caches created for dashboard modules loaded in this process.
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

from dashboard import http as http_module  # noqa: E402
from dashboard import orchctl_adapter, sse, store  # noqa: E402
from dashboard.config import (  # noqa: E402
    DashboardConfig,
    SECURITY_HEADERS,
    SSE_CHANGE_PROPAGATION_BUDGET_MS,
    SSE_MAX_CONNECTIONS_PER_PROJECT,
    SSE_RETRY_MS,
)
from dashboard.tests import fixtures  # noqa: E402

FIXED_NOW = datetime(2026, 12, 30, 12, 5, 0, tzinfo=timezone.utc)
HEARTBEAT_RE = re.compile(r"^: heartbeat \d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00$")
PROJECT_A = "sse-project-a"
PROJECT_B = "sse-project-b"


def wait_until(predicate: Any, timeout: float = 3.0, interval: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def build_request(
    method: str,
    target: str,
    host: str,
    *,
    headers: dict[str, str] | None = None,
) -> bytes:
    lines = [f"{method} {target} HTTP/1.1", f"Host: {host}"]
    for name, value in (headers or {}).items():
        lines.append(f"{name}: {value}")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")


def parse_head(head: bytes) -> tuple[int, dict[str, str]]:
    lines = head.decode("latin-1").split("\r\n")
    status = int(lines[0].split(" ")[1])
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if not line:
            continue
        name, _sep, value = line.partition(":")
        key = name.lower().strip()
        value = value.strip()
        if key in headers:
            headers[key] = headers[key] + ", " + value
        else:
            headers[key] = value
    return status, headers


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


def parse_sse_frame(frame: bytes | str) -> dict[str, Any]:
    text = frame.decode("utf-8") if isinstance(frame, bytes) else str(frame)
    assert text.endswith("\n\n"), repr(text)
    parsed: dict[str, Any] = {"data": None, "comments": []}
    data_lines: list[str] = []
    for line in text[:-2].split("\n"):
        if line.startswith(":"):
            parsed["comments"].append(line)
            continue
        name, sep, value = line.partition(":")
        assert sep == ":", line
        if value.startswith(" "):
            value = value[1:]
        if name == "data":
            data_lines.append(value)
        else:
            parsed[name] = value
    if data_lines:
        parsed["data"] = json.loads("\n".join(data_lines))
    parsed["raw"] = text
    return parsed


class SseStream:
    """Minimal real loopback SSE client preserving partial frames."""

    def __init__(
        self,
        port: int,
        project_id: str,
        *,
        last_event_id: str | None = None,
        timeout: float = 4.0,
    ) -> None:
        self.timeout = timeout
        self._buf = bytearray()
        self._eof = False
        headers = {"Accept": "text/event-stream"}
        if last_event_id is not None:
            headers["Last-Event-ID"] = last_event_id
        payload = build_request(
            "GET",
            f"/api/projects/{project_id}/events",
            f"127.0.0.1:{port}",
            headers=headers,
        )
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        self.sock.sendall(payload)
        marker = b"\r\n\r\n"
        deadline = time.monotonic() + timeout
        while marker not in self._buf:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("timed out waiting for SSE response headers")
            self.sock.settimeout(remaining)
            try:
                chunk = self.sock.recv(4096)
            except socket.timeout:
                raise TimeoutError("timed out waiting for SSE response headers") from None
            if not chunk:
                self._eof = True
                break
            self._buf.extend(chunk)
        if marker not in self._buf:
            raise AssertionError(f"SSE closed before headers: {bytes(self._buf)[:200]!r}")
        index = self._buf.index(marker)
        head = bytes(self._buf[:index])
        del self._buf[: index + len(marker)]
        self.status, self.headers = parse_head(head)
        self.body = b""
        if self.status != 200:
            deadline = time.monotonic() + timeout
            while not self._eof:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self.sock.settimeout(remaining)
                try:
                    chunk = self.sock.recv(65536)
                except (socket.timeout, OSError):
                    break
                if not chunk:
                    self._eof = True
                    break
                self._buf.extend(chunk)
            self.body = bytes(self._buf)
            self._buf.clear()

    def read_frame(self, *, timeout: float = 3.0) -> dict[str, Any] | None:
        deadline = time.monotonic() + timeout
        while True:
            marker = b"\n\n"
            if marker in self._buf:
                index = self._buf.index(marker)
                frame = bytes(self._buf[: index + 2])
                del self._buf[: index + 2]
                return parse_sse_frame(frame)
            if self._eof:
                return None
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            self.sock.settimeout(remaining)
            try:
                chunk = self.sock.recv(4096)
            except socket.timeout:
                return None
            except OSError:
                return None
            if not chunk:
                self._eof = True
                return None
            self._buf.extend(chunk)

    def read_next_non_heartbeat(self, *, timeout: float = 3.0) -> dict[str, Any] | None:
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            frame = self.read_frame(timeout=remaining)
            if frame is None:
                return None
            if frame.get("comments") and frame.get("event") is None and frame.get("data") is None:
                continue
            return frame

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class ServerHandle:
    def __init__(
        self,
        config: DashboardConfig,
        server: Any,
        thread: threading.Thread,
        logs: io.StringIO,
    ) -> None:
        self.config = config
        self.server = server
        self.thread = thread
        self.logs = logs
        self._stopped = False

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        try:
            self.server.shutdown()
        except Exception:
            pass
        try:
            self.thread.join(timeout=5.0)
        except Exception:
            pass
        try:
            self.server.server_close()
        except Exception:
            pass


class SseServerCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="dash-sse-test-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.static_root = self.root / "dashboard" / "static"
        (self.static_root / "assets").mkdir(parents=True, exist_ok=True)
        (self.static_root / "index.html").write_text(
            "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<title>SSE</title></head><body><main><h1>SSE</h1></main></body></html>\n",
            encoding="utf-8",
        )
        self.info = fixtures.build_healthy_root(
            self.root, PROJECT_A, task_count=6, wave_count=1, event_count=20
        )

    def add_project_b(self) -> fixtures.FixtureInfo:
        return fixtures.add_project(
            self.root, PROJECT_B, task_count=6, wave_count=1, event_count=20
        )

    def start_server(
        self,
        *,
        broker: Any = None,
        broker_kwargs: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> ServerHandle:
        config = DashboardConfig(
            data_root=self.root,
            static_root=self.static_root,
            port=0,
        )
        if broker is None and broker_kwargs is not None:
            broker = sse.SseBroker(config, **broker_kwargs)
        logs = io.StringIO()
        kwargs.setdefault("read_timeout", 2.0)
        kwargs.setdefault("write_timeout", 2.0)
        server = http_module.create_server(
            config, broker=broker, log_stream=logs, **kwargs
        )
        thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.02},
            name=f"test-sse-serve-{id(server)}",
            daemon=True,
        )
        thread.start()
        handle = ServerHandle(config, server, thread, logs)
        self.addCleanup(handle.stop)
        return handle

    def run_orchctl(self, project_id: str, *args: str) -> dict[str, Any]:
        env = orchctl_adapter.sanitized_subprocess_env()
        proc = subprocess.run(
            [
                "python3",
                "-B",
                "orchestration/orchctl.py",
                "--project",
                project_id,
                *args,
            ],
            cwd=str(self.root),
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload.get("ok"), payload)
        return payload

    def state_path(self, project_id: str) -> Path:
        return self.root / ".autonomous" / "projects" / project_id / "state.json"

    def read_state(self, project_id: str) -> tuple[dict[str, Any], bytes, str]:
        path = self.state_path(project_id)
        data = path.read_bytes()
        return json.loads(data.decode("utf-8")), data, store.compute_revision(data)

    def assert_security_headers(self, headers: dict[str, str]) -> None:
        for name, value in SECURITY_HEADERS.items():
            self.assertEqual(headers.get(name.lower()), value, name)

    def assert_sse_headers(self, headers: dict[str, str]) -> None:
        self.assertEqual(
            headers.get("content-type"), "text/event-stream; charset=utf-8"
        )
        self.assertEqual(headers.get("cache-control"), "no-store")
        self.assertIsNone(headers.get("etag"))
        self.assertIsNone(headers.get("content-length"))
        self.assertIsNone(headers.get("set-cookie"))
        self.assert_security_headers(headers)

    def assert_cleanup(self, handle: ServerHandle, project_ids: list[str]) -> None:
        broker = handle.server.broker
        self.assertTrue(
            wait_until(
                lambda: all(broker.connection_count(pid) == 0 for pid in project_ids),
                timeout=5.0,
            ),
            f"connections still active: {[broker.connection_count(pid) for pid in project_ids]}",
        )
        self.assertTrue(
            wait_until(lambda: broker.poller_count() == 0, timeout=5.0),
            f"poller_count={broker.poller_count()}",
        )
        self.assertTrue(handle.server.wait_for_idle(timeout=5.0))
        self.assertTrue(
            wait_until(
                lambda: not [
                    thread
                    for thread in threading.enumerate()
                    if thread.is_alive()
                    and (
                        thread.name.startswith("dashboard-http-worker-")
                        or thread.name.startswith("dashboard-sse-poller-")
                    )
                ],
                timeout=4.0,
            )
        )


class RealOrchctlSseTests(SseServerCase):
    def test_real_orchctl_mutation_emits_state_changed_within_budget_no_duplicates(self) -> None:
        handle = self.start_server()
        port = handle.server.port
        pid = self.info.project_id
        stream = SseStream(port, pid)
        self.addCleanup(stream.close)
        self.assertEqual(stream.status, 200)
        self.assert_sse_headers(stream.headers)
        connected = stream.read_frame(timeout=2.0)
        self.assertIsNotNone(connected)
        assert connected is not None
        self.assertEqual(connected.get("event"), "connected")
        self.assertEqual(connected.get("retry"), str(SSE_RETRY_MS))
        connected_data = connected["data"]
        self.assertEqual(connected_data["project_id"], pid)
        self.assertEqual(connected_data["sequence"], 0)
        self.assertEqual(connected_data["retry_ms"], SSE_RETRY_MS)
        epoch = connected_data["epoch"]
        self.assertTrue(epoch)
        self.assertEqual(connected.get("id"), f"{epoch}:0")

        initial_state, _initial_bytes, initial_rev = self.read_state(pid)
        self.assertEqual(connected_data["revision"], initial_rev)
        initial_meta = sse.metadata_from_state(
            initial_state, initial_rev, history_length=len(initial_state["history"])
        )

        self.run_orchctl(pid, "failure-add", "--reason", "sse mutation test")
        mutation_done = time.monotonic()
        new_state, _new_bytes, new_rev = self.read_state(pid)
        self.assertNotEqual(new_rev, initial_rev)
        new_meta = sse.metadata_from_state(
            new_state, new_rev, history_length=len(new_state["history"])
        )
        expected_hints = sse.diff_domain_hints(
            initial_meta.domain_digests, new_meta.domain_digests
        )
        self.assertIn("history", expected_hints)
        self.assertIn("failures", expected_hints)

        frame = stream.read_next_non_heartbeat(timeout=4.0)
        delivery = time.monotonic() - mutation_done
        self.assertIsNotNone(frame, "expected state_changed after real orchctl mutation")
        assert frame is not None
        self.assertLessEqual(
            delivery,
            SSE_CHANGE_PROPAGATION_BUDGET_MS / 1000.0,
            f"state_changed propagation exceeded budget: {delivery:.3f}s",
        )
        self.assertEqual(frame.get("event"), "state_changed")
        event = frame["data"]
        self.assertEqual(event["project_id"], pid)
        self.assertEqual(event["epoch"], epoch)
        self.assertEqual(event["sequence"], 1)
        self.assertEqual(event["revision"], new_rev)
        self.assertEqual(event["changed_domains"], expected_hints)
        self.assertEqual(event["changed_domains"], sorted(event["changed_domains"]))
        self.assertTrue(
            set(event["changed_domains"]) <= set(sse.ALLOWED_DOMAIN_TAGS)
        )
        self.assertEqual(event["history_length"], len(new_state["history"]))
        self.assertGreater(event["history_length"], len(initial_state["history"]))
        self.assertEqual(frame.get("id"), f"{epoch}:1")
        self.assertTrue(str(event["timestamp"]).endswith("+00:00"))

        # Unchanged canonical state must not produce a duplicate revision event
        # across at least one subsequent poll interval.
        duplicate = stream.read_next_non_heartbeat(timeout=1.3)
        self.assertIsNone(duplicate, "duplicate state_changed emitted for unchanged revision")
        self.assertEqual(handle.server.broker.sequence_for(pid), 1)
        self.assertEqual(handle.server.broker.metadata_for(pid).revision, new_rev)

        stream.close()
        self.assert_cleanup(handle, [pid])

    def test_idle_stream_heartbeat_comment_and_cleanup(self) -> None:
        handle = self.start_server(
            broker_kwargs={"heartbeat_interval": 0.15, "poll_interval": 0.1}
        )
        port = handle.server.port
        pid = self.info.project_id
        stream = SseStream(port, pid)
        self.addCleanup(stream.close)
        self.assertEqual(stream.status, 200)
        connected = stream.read_frame(timeout=2.0)
        self.assertIsNotNone(connected)
        assert connected is not None
        self.assertEqual(connected.get("event"), "connected")

        heartbeat = stream.read_frame(timeout=2.0)
        self.assertIsNotNone(heartbeat, "expected heartbeat comment frame")
        assert heartbeat is not None
        self.assertIsNone(heartbeat.get("event"))
        self.assertIsNone(heartbeat.get("data"))
        self.assertEqual(len(heartbeat["comments"]), 1)
        comment = heartbeat["comments"][0]
        self.assertRegex(comment, HEARTBEAT_RE)
        self.assertTrue(heartbeat["raw"].endswith("\n\n"))

        stream.close()
        self.assert_cleanup(handle, [pid])

    def test_per_project_isolation_and_independent_sequences(self) -> None:
        info_b = self.add_project_b()
        handle = self.start_server(broker_kwargs={"poll_interval": 0.1})
        port = handle.server.port
        pid_a = self.info.project_id
        pid_b = info_b.project_id
        stream_a = SseStream(port, pid_a)
        stream_b = SseStream(port, pid_b)
        self.addCleanup(stream_a.close)
        self.addCleanup(stream_b.close)
        connected_a = stream_a.read_frame(timeout=2.0)
        connected_b = stream_b.read_frame(timeout=2.0)
        assert connected_a is not None and connected_b is not None
        self.assertEqual(connected_a["data"]["project_id"], pid_a)
        self.assertEqual(connected_b["data"]["project_id"], pid_b)
        epoch = connected_a["data"]["epoch"]
        self.assertEqual(connected_b["data"]["epoch"], epoch)
        _, _, rev_a0 = self.read_state(pid_a)
        _, _, rev_b0 = self.read_state(pid_b)
        self.assertEqual(connected_a["data"]["revision"], rev_a0)
        self.assertEqual(connected_b["data"]["revision"], rev_b0)

        self.run_orchctl(pid_a, "failure-add", "--reason", "isolation mutation A")
        _, _, rev_a1 = self.read_state(pid_a)
        event_a = stream_a.read_next_non_heartbeat(timeout=3.0)
        self.assertIsNotNone(event_a)
        assert event_a is not None
        self.assertEqual(event_a.get("event"), "state_changed")
        self.assertEqual(event_a["data"]["project_id"], pid_a)
        self.assertEqual(event_a["data"]["sequence"], 1)
        self.assertEqual(event_a["data"]["revision"], rev_a1)

        self.run_orchctl(pid_b, "failure-add", "--reason", "isolation mutation B")
        _, _, rev_b1 = self.read_state(pid_b)
        event_b = stream_b.read_next_non_heartbeat(timeout=3.0)
        self.assertIsNotNone(event_b)
        assert event_b is not None
        self.assertEqual(event_b.get("event"), "state_changed")
        self.assertEqual(event_b["data"]["project_id"], pid_b)
        self.assertEqual(event_b["data"]["sequence"], 1)
        self.assertEqual(event_b["data"]["revision"], rev_b1)

        # A's stream must not receive B's change.
        leaked = stream_a.read_next_non_heartbeat(timeout=0.35)
        self.assertIsNone(leaked)
        self.assertEqual(handle.server.broker.sequence_for(pid_a), 1)
        self.assertEqual(handle.server.broker.sequence_for(pid_b), 1)

        stream_a.close()
        stream_b.close()
        self.assert_cleanup(handle, [pid_a, pid_b])

    def test_reconnect_last_event_id_same_instance_skip_no_replay(self) -> None:
        handle = self.start_server(broker_kwargs={"poll_interval": 0.1})
        port = handle.server.port
        pid = self.info.project_id
        stream1 = SseStream(port, pid)
        connected1 = stream1.read_frame(timeout=2.0)
        assert connected1 is not None
        epoch = connected1["data"]["epoch"]

        self.run_orchctl(pid, "failure-add", "--reason", "reconnect mutation 1")
        _, _, rev1 = self.read_state(pid)
        first = stream1.read_next_non_heartbeat(timeout=3.0)
        self.assertIsNotNone(first)
        assert first is not None
        self.assertEqual(first["data"]["sequence"], 1)
        self.assertEqual(first["data"]["revision"], rev1)
        self.assertEqual(first.get("id"), f"{epoch}:1")
        stream1.close()
        self.assertTrue(
            wait_until(lambda: handle.server.broker.connection_count(pid) == 0, timeout=3.0)
        )

        # Reconnect with the current same-epoch Last-Event-ID: connected is
        # always sent with the current sequence/revision and no missed event is
        # replayed (no replay/history).
        stream2 = SseStream(port, pid, last_event_id=f"{epoch}:1")
        self.addCleanup(stream2.close)
        connected2 = stream2.read_frame(timeout=2.0)
        self.assertIsNotNone(connected2)
        assert connected2 is not None
        self.assertEqual(connected2.get("event"), "connected")
        self.assertEqual(connected2["data"]["epoch"], epoch)
        self.assertEqual(connected2["data"]["sequence"], 1)
        self.assertEqual(connected2["data"]["revision"], rev1)
        self.assertIsNone(
            stream2.read_next_non_heartbeat(timeout=0.35),
            "missed state_changed event must not be replayed",
        )

        # Same-epoch Last-Event-ID far ahead suppresses subsequent sequences;
        # a foreign epoch is ignored for dedup.
        stream3 = SseStream(port, pid, last_event_id=f"{epoch}:99")
        self.addCleanup(stream3.close)
        connected3 = stream3.read_frame(timeout=2.0)
        assert connected3 is not None
        self.assertEqual(connected3["data"]["sequence"], 1)
        self.assertEqual(connected3["data"]["revision"], rev1)

        stream4 = SseStream(port, pid)
        self.addCleanup(stream4.close)
        connected4 = stream4.read_frame(timeout=2.0)
        assert connected4 is not None
        self.assertEqual(connected4["data"]["sequence"], 1)

        self.run_orchctl(pid, "failure-add", "--reason", "reconnect mutation 2")
        _, _, rev2 = self.read_state(pid)
        self.assertNotEqual(rev2, rev1)
        second = stream2.read_next_non_heartbeat(timeout=3.0)
        self.assertIsNotNone(second)
        assert second is not None
        self.assertEqual(second["data"]["epoch"], epoch)
        self.assertEqual(second["data"]["sequence"], 2)
        self.assertEqual(second["data"]["revision"], rev2)
        self.assertEqual(second.get("id"), f"{epoch}:2")

        seen_by_unfiltered = stream4.read_next_non_heartbeat(timeout=3.0)
        self.assertIsNotNone(seen_by_unfiltered)
        assert seen_by_unfiltered is not None
        self.assertEqual(seen_by_unfiltered["data"]["sequence"], 2)
        self.assertEqual(seen_by_unfiltered["data"]["revision"], rev2)

        # Last-Event-ID epoch:99 suppresses sequence 2 (2 <= 99).
        self.assertIsNone(stream3.read_next_non_heartbeat(timeout=0.35))

        stream2.close()
        stream3.close()
        stream4.close()
        self.assert_cleanup(handle, [pid])

    def test_restart_epoch_reset_connected_and_refetch_semantics(self) -> None:
        handle1 = self.start_server(broker_kwargs={"poll_interval": 0.1})
        port1 = handle1.server.port
        pid = self.info.project_id
        stream1 = SseStream(port1, pid)
        connected1 = stream1.read_frame(timeout=2.0)
        assert connected1 is not None
        epoch1 = connected1["data"]["epoch"]
        _, _, rev0 = self.read_state(pid)
        self.assertEqual(connected1["data"]["sequence"], 0)
        self.assertEqual(connected1["data"]["revision"], rev0)
        stream1.close()
        handle1.stop()

        # Mutate while the server instance is down; the old epoch/sequence is
        # lost and the restarted server must use a new epoch with sequence 0.
        self.run_orchctl(pid, "failure-add", "--reason", "restart mutation 1")
        _, _, rev1 = self.read_state(pid)
        self.assertNotEqual(rev1, rev0)

        handle2 = self.start_server(broker_kwargs={"poll_interval": 0.1})
        port2 = handle2.server.port
        stream2 = SseStream(port2, pid)
        self.addCleanup(stream2.close)
        connected2 = stream2.read_frame(timeout=2.0)
        self.assertIsNotNone(connected2)
        assert connected2 is not None
        self.assertEqual(connected2.get("event"), "connected")
        epoch2 = connected2["data"]["epoch"]
        self.assertNotEqual(epoch2, epoch1)
        self.assertEqual(connected2["data"]["sequence"], 0)
        self.assertEqual(connected2["data"]["revision"], rev1)
        self.assertEqual(connected2.get("id"), f"{epoch2}:0")

        # Client refetch path: canonical endpoints report the same revision as
        # the connected event so a restart/downtime triggers a full refresh.
        response = raw_exchange(
            port2,
            build_request(
                "GET",
                f"/api/projects/{pid}/activity?limit=5",
                f"127.0.0.1:{port2}",
            ),
        )
        head, sep, body = response.partition(b"\r\n\r\n")
        self.assertTrue(sep)
        status, headers = parse_head(head)
        self.assertEqual(status, 200)
        envelope = json.loads(body.decode("utf-8"))
        self.assertIs(envelope["ok"], True)
        self.assertEqual(envelope["revision"], rev1)
        self.assertEqual(envelope["data"]["project_id"], pid)

        projects_response = raw_exchange(
            port2,
            build_request("GET", "/api/projects", f"127.0.0.1:{port2}"),
        )
        p_head, _p_sep, p_body = projects_response.partition(b"\r\n\r\n")
        p_status, _p_headers = parse_head(p_head)
        self.assertEqual(p_status, 200)
        p_envelope = json.loads(p_body.decode("utf-8"))
        entries = [
            entry
            for entry in p_envelope["data"]["projects"]
            if entry["project_id"] == pid
        ]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["revision"], rev1)

        # An old-epoch Last-Event-ID is ignored for dedup after restart, so the
        # new epoch's first state_changed (sequence 1) is delivered.
        stream3 = SseStream(port2, pid, last_event_id=f"{epoch1}:0")
        self.addCleanup(stream3.close)
        connected3 = stream3.read_frame(timeout=2.0)
        assert connected3 is not None
        self.assertEqual(connected3["data"]["epoch"], epoch2)
        self.assertEqual(connected3["data"]["sequence"], 0)

        self.run_orchctl(pid, "failure-add", "--reason", "restart mutation 2")
        _, _, rev2 = self.read_state(pid)
        event = stream3.read_next_non_heartbeat(timeout=3.0)
        self.assertIsNotNone(event)
        assert event is not None
        self.assertEqual(event.get("event"), "state_changed")
        self.assertEqual(event["data"]["epoch"], epoch2)
        self.assertEqual(event["data"]["sequence"], 1)
        self.assertEqual(event["data"]["revision"], rev2)
        self.assertEqual(event.get("id"), f"{epoch2}:1")

        stream2.close()
        stream3.close()
        self.assert_cleanup(handle2, [pid])

    def test_connection_cap_32_structured_503_and_cleanup(self) -> None:
        info_b = self.add_project_b()
        handle = self.start_server(broker_kwargs={"poll_interval": 0.1})
        port = handle.server.port
        pid_a = self.info.project_id
        pid_b = info_b.project_id
        streams: list[SseStream] = []
        try:
            for index in range(SSE_MAX_CONNECTIONS_PER_PROJECT):
                stream = SseStream(port, pid_a)
                self.assertEqual(stream.status, 200, f"connection {index}")
                self.assertEqual(
                    stream.headers.get("content-type"),
                    "text/event-stream; charset=utf-8",
                )
                streams.append(stream)
            self.assertEqual(
                handle.server.broker.connection_count(pid_a),
                SSE_MAX_CONNECTIONS_PER_PROJECT,
            )

            # Per-project cap independence: project B can still subscribe.
            stream_b = SseStream(port, pid_b)
            self.addCleanup(stream_b.close)
            self.assertEqual(stream_b.status, 200)
            connected_b = stream_b.read_frame(timeout=2.0)
            assert connected_b is not None
            self.assertEqual(connected_b["data"]["project_id"], pid_b)
            self.assertEqual(handle.server.broker.connection_count(pid_b), 1)

            overload = raw_exchange(
                port,
                build_request(
                    "GET",
                    f"/api/projects/{pid_a}/events",
                    f"127.0.0.1:{port}",
                ),
            )
            head, sep, body = overload.partition(b"\r\n\r\n")
            self.assertTrue(sep)
            status, headers = parse_head(head)
            self.assertEqual(status, 503)
            self.assertEqual(
                headers.get("content-type"), http_module.HTTP_JSON_CONTENT_TYPE
            )
            self.assertEqual(headers.get("cache-control"), "no-store")
            self.assertIsNone(headers.get("etag"))
            self.assert_security_headers(headers)
            envelope = json.loads(body.decode("utf-8"))
            self.assertIs(envelope["ok"], False)
            self.assertEqual(envelope["error"]["code"], "service_unavailable")
            self.assertEqual(
                envelope["error"]["details"],
                {"reason": "sse_connection_cap", "cap": SSE_MAX_CONNECTIONS_PER_PROJECT},
            )
            self.assertEqual(
                handle.server.broker.connection_count(pid_a),
                SSE_MAX_CONNECTIONS_PER_PROJECT,
            )
        finally:
            for stream in streams:
                stream.close()
            if "stream_b" in locals():
                stream_b.close()

        self.assert_cleanup(handle, [pid_a, pid_b])
        self.assertEqual(handle.server.broker.connection_count(pid_a), 0)
        self.assertEqual(handle.server.broker.connection_count(pid_b), 0)


class DirectAtomicReplacementTests(unittest.TestCase):
    def test_direct_atomic_replace_emits_one_event_and_suppresses_duplicate(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="dash-sse-atomic-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        info = fixtures.build_healthy_root(
            root, "atomic-project", task_count=6, wave_count=1, event_count=20
        )
        assert info.state_path is not None
        config = DashboardConfig(
            data_root=root,
            static_root=root / "dashboard" / "static",
            clock=lambda: FIXED_NOW,
            port=0,
        )
        broker = sse.SseBroker(
            config,
            auto_start_pollers=False,
            clock=lambda: FIXED_NOW,
        )
        self.addCleanup(broker.close)
        pid = info.project_id
        subscription = broker.subscribe(pid)
        self.addCleanup(subscription.unsubscribe)
        connected = parse_sse_frame(subscription.get_frame(timeout=1.0))
        self.assertEqual(connected.get("event"), "connected")
        self.assertEqual(connected["data"]["sequence"], 0)

        initial_state = json.loads(info.state_path.read_text(encoding="utf-8"))
        initial_rev = store.compute_revision(info.state_path.read_bytes())
        self.assertEqual(connected["data"]["revision"], initial_rev)
        initial_meta = sse.metadata_from_state(
            initial_state, initial_rev, history_length=len(initial_state["history"])
        )
        new_state = json.loads(json.dumps(initial_state))
        new_state["updated_at"] = "2026-12-30T12:40:00+00:00"
        new_state["history"].append(
            {
                "at": "2026-12-30T12:40:00+00:00",
                "event": "atomic_replacement_marker",
                "details": {"marker": "atomic"},
            }
        )
        new_bytes = fixtures.json_text(new_state).encode("utf-8")
        new_rev = store.compute_revision(new_bytes)
        new_meta = sse.metadata_from_state(
            new_state, new_rev, history_length=len(new_state["history"])
        )
        expected_hints = sse.diff_domain_hints(
            initial_meta.domain_digests, new_meta.domain_digests
        )

        tmp_path = info.state_path.with_name(".state.json.atomic.tmp")
        tmp_path.write_bytes(new_bytes)
        os.replace(tmp_path, info.state_path)
        self.assertFalse(tmp_path.exists())
        self.assertEqual(store.compute_revision(info.state_path.read_bytes()), new_rev)

        event = broker.poll_once(pid)
        self.assertIsNotNone(event)
        assert event is not None
        self.assertEqual(event.sequence, 1)
        self.assertEqual(event.event_id, f"{broker.epoch}:1")
        frame = parse_sse_frame(event.frame)
        self.assertEqual(frame.get("event"), "state_changed")
        self.assertEqual(frame.get("id"), event.event_id)
        data = frame["data"]
        self.assertEqual(data["project_id"], pid)
        self.assertEqual(data["epoch"], broker.epoch)
        self.assertEqual(data["sequence"], 1)
        self.assertEqual(data["revision"], new_rev)
        self.assertEqual(data["history_length"], len(new_state["history"]))
        self.assertEqual(data["changed_domains"], expected_hints)
        self.assertIn("history", data["changed_domains"])

        queued = parse_sse_frame(subscription.get_frame(timeout=1.0))
        self.assertEqual(queued.get("event"), "state_changed")
        self.assertEqual(queued["data"], data)

        # No state change since the atomic replacement: duplicate suppressed.
        self.assertIsNone(broker.poll_once(pid))
        self.assertEqual(subscription.pending_count, 0)

        subscription.unsubscribe()
        self.assertEqual(broker.connection_count(pid), 0)
        self.assertEqual(broker.poller_count(), 0)
        broker.close()
        self.assertTrue(broker.closed)


if __name__ == "__main__":
    unittest.main()
