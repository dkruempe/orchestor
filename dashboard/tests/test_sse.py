"""Tests for the Phase 2 SSE epoch/sequence broker and subscriber lifecycle (T-012).

Coverage:
* Per-server epoch, per-project monotonic sequence, connected-always semantics,
  state_changed-on-revision-change only, duplicate revision suppression,
  compact domain hints/history length, retry guidance and heartbeat comments.
* Single shared poller per subscribed project: N subscribers cause at most one
  compact metadata read per interval, new subscribers reuse shared metadata,
  polling stops and metadata is released after the last unsubscribe.
* Same-instance Last-Event-ID ``<epoch>:<sequence>`` skip, malformed/foreign
  epoch handling, no missed-event replay and documented refetch-on-reconnect,
  restart epoch reset.
* Per-project connection cap 32 with structured 503 refusal, per-project
  isolation and cap independence, bounded subscriber queues, slow-subscriber
  queue-overflow and write-timeout eviction hooks, disconnect cleanup, broker
  shutdown and read-failure resilience.
* Redaction canaries (no session IDs/token path/hash/secrets/raw state),
  read-only/no-persistent-store/no-file-write guarantees, connect error mapping.
"""
from __future__ import annotations

import ast
import atexit
import copy
import hashlib
import json
import os
import shutil
import stat
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from dashboard import paths, sse, store
from dashboard.config import (
    DashboardConfig,
    SECURITY_HEADERS,
    SSE_HEARTBEAT_SECONDS,
    SSE_MAX_CONNECTIONS_PER_PROJECT,
    SSE_POLL_INTERVAL_SECONDS,
    SSE_RETRY_MS,
    SSE_WRITE_TIMEOUT_SECONDS,
)
from dashboard.errors import DashboardError
from dashboard.tests import fixtures

FIXED_NOW = datetime(2026, 12, 30, 12, 5, 0, tzinfo=timezone.utc)
EPOCH_A = "epoch-a"
EPOCH_B = "epoch-b"
REV_1 = "sha256:" + "1" * 64
REV_2 = "sha256:" + "2" * 64
REV_3 = "sha256:" + "3" * 64
REV_4 = "sha256:" + "4" * 64
REV_5 = "sha256:" + "5" * 64


def _remove_generated_bytecode() -> None:
    """Remove generated ``__pycache__`` directories under dashboard after the run."""
    dashboard_dir = Path(__file__).resolve().parents[1]
    for cache_dir in sorted(dashboard_dir.rglob("__pycache__"), reverse=True):
        if cache_dir.is_dir() and not cache_dir.is_symlink():
            shutil.rmtree(cache_dir, ignore_errors=True)


atexit.register(_remove_generated_bytecode)


class MutableClock:
    def __init__(self, start: datetime = FIXED_NOW) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now = self.now + timedelta(seconds=seconds)


def make_config(root: Path, clock: Any = None) -> DashboardConfig:
    return DashboardConfig(
        data_root=root,
        static_root=root / "dashboard" / "static",
        clock=clock or (lambda: FIXED_NOW),
        port=0,
    )


def make_domains(seed: str = "v1") -> dict[str, str]:
    return {tag: f"{seed}-{tag}-digest" for tag in sse.ALLOWED_DOMAIN_TAGS}


def make_meta(
    revision: str | None,
    *,
    history_length: int = 0,
    domains: dict[str, str] | None = None,
) -> sse.ProjectMetadata:
    return sse.ProjectMetadata(
        revision=revision,
        history_length=history_length,
        domain_digests=dict(domains) if domains is not None else make_domains(),
    )


class FakeReader:
    """Deterministic injectable metadata reader with call counts and failure toggles."""

    def __init__(self, metadata_by_project: dict[str, sse.ProjectMetadata]) -> None:
        self.metadata_by_project = dict(metadata_by_project)
        self.calls: dict[str, int] = {pid: 0 for pid in metadata_by_project}
        self.fail_once: set[str] = set()
        self.fail_always: set[str] = set()
        self.read_events: dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    def __call__(self, project_id: str) -> sse.ProjectMetadata:
        with self._lock:
            self.calls[project_id] = self.calls.get(project_id, 0) + 1
            event = self.read_events.setdefault(project_id, threading.Event())
            event.set()
            if project_id in self.fail_always:
                raise RuntimeError("simulated read failure")
            if project_id in self.fail_once:
                self.fail_once.discard(project_id)
                raise RuntimeError("simulated single read failure")
            return self.metadata_by_project[project_id]

    def set_metadata(self, project_id: str, metadata: sse.ProjectMetadata) -> None:
        with self._lock:
            self.metadata_by_project[project_id] = metadata

    def set_revision(
        self,
        project_id: str,
        revision: str | None,
        *,
        history_length: int = 0,
        domains: dict[str, str] | None = None,
    ) -> sse.ProjectMetadata:
        metadata = make_meta(revision, history_length=history_length, domains=domains)
        self.set_metadata(project_id, metadata)
        return metadata


def parse_frame(frame: str) -> dict[str, Any]:
    assert frame.endswith("\n\n"), repr(frame)
    assert "\r" not in frame
    body = frame[:-2]
    lines = body.split("\n")
    fields: dict[str, Any] = {}
    comments: list[str] = []
    data_lines: list[str] = []
    for line in lines:
        if line.startswith(":"):
            comments.append(line)
            continue
        name, sep, value = line.partition(":")
        assert sep == ":", line
        if value.startswith(" "):
            value = value[1:]
        if name == "data":
            data_lines.append(value)
        else:
            fields[name] = value
    fields["comments"] = comments
    fields["data_lines"] = data_lines
    fields["data"] = json.loads("\n".join(data_lines)) if data_lines else None
    fields["raw"] = frame
    return fields


def read_frame(subscription: sse.SseSubscription, timeout: float = 0.5) -> dict[str, Any]:
    frame = subscription.get_frame(timeout=timeout)
    assert frame is not None, "expected an SSE frame"
    return parse_frame(frame)


def wait_until(predicate: Any, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return bool(predicate())


def live_poller_threads(project_id: str) -> list[threading.Thread]:
    """Return live process poller threads for one project (by thread name)."""
    thread_name = f"dashboard-sse-poller-{project_id}"
    return [
        thread
        for thread in threading.enumerate()
        if thread.is_alive() and thread.name == thread_name
    ]


def fingerprint_tree(root: Path) -> dict[str, tuple[Any, ...]]:
    result: dict[str, tuple[Any, ...]] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        for name in sorted(dirnames):
            path = current / name
            rel = path.relative_to(root).as_posix()
            st = os.lstat(path)
            if stat.S_ISLNK(st.st_mode):
                result[rel] = ("symlink", os.readlink(path))
            elif stat.S_ISDIR(st.st_mode):
                result[rel] = ("dir", st.st_mode & 0o777)
        for name in sorted(filenames):
            path = current / name
            rel = path.relative_to(root).as_posix()
            st = os.lstat(path)
            if stat.S_ISLNK(st.st_mode):
                result[rel] = ("symlink", os.readlink(path))
            elif stat.S_ISREG(st.st_mode):
                try:
                    digest = hashlib.sha256(path.read_bytes()).hexdigest()
                except OSError:
                    digest = "<unreadable>"
                result[rel] = ("file", digest, st.st_mode & 0o777, st.st_mtime_ns, st.st_size)
    return result


class ContractsAndFramingTests(unittest.TestCase):
    def test_headers_and_constants_match_contract(self) -> None:
        self.assertEqual(SSE_MAX_CONNECTIONS_PER_PROJECT, 32)
        self.assertEqual(SSE_RETRY_MS, 2000)
        self.assertEqual(SSE_HEARTBEAT_SECONDS, 15.0)
        self.assertEqual(SSE_POLL_INTERVAL_SECONDS, 1.0)
        self.assertEqual(SSE_WRITE_TIMEOUT_SECONDS, 5.0)
        self.assertEqual(sse.SSE_HEADERS["Content-Type"], "text/event-stream; charset=utf-8")
        self.assertEqual(sse.SSE_HEADERS["Cache-Control"], "no-store")
        headers = sse.sse_response_headers()
        for key, value in SECURITY_HEADERS.items():
            self.assertEqual(headers[key], value)
        self.assertNotIn("ETag", headers)
        self.assertNotIn("Content-Length", headers)
        self.assertNotIn("Set-Cookie", headers)
        self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_parse_last_event_id_valid_and_malformed(self) -> None:
        self.assertEqual(sse.parse_last_event_id("epoch-a:0"), ("epoch-a", 0))
        self.assertEqual(sse.parse_last_event_id("epoch-a:42"), ("epoch-a", 42))
        self.assertEqual(sse.parse_last_event_id(" ep:7 "), ("ep", 7))
        self.assertEqual(sse.parse_last_event_id("ep:with:colon:9"), ("ep:with:colon", 9))
        for bad in (None, "", "garbage", "epoch:", ":1", "epoch:-1", "epoch:x", "epoch:1.5", "epoch: 1"):
            self.assertIsNone(sse.parse_last_event_id(bad), bad)

    def test_domain_hint_diff_is_sorted_and_filtered(self) -> None:
        previous = make_domains("v1")
        current = make_domains("v1")
        self.assertEqual(sse.diff_domain_hints(None, current), [])
        self.assertEqual(sse.diff_domain_hints({}, current), [])
        self.assertEqual(sse.diff_domain_hints(previous, current), [])
        current["tasks"] = "changed"
        current["history"] = "changed"
        current["unknown_tag"] = "changed"
        self.assertEqual(sse.diff_domain_hints(previous, current), ["history", "tasks"])
        current["stage"] = "changed"
        self.assertEqual(
            sse.diff_domain_hints(previous, current),
            ["history", "stage", "tasks"],
        )

    def test_metadata_from_state_maps_every_domain_tag_compactly(self) -> None:
        base_state: dict[str, Any] = {
            "schema_version": 1,
            "project_id": "p",
            "idea": "Idea",
            "stage": "EXECUTING",
            "tasks": {"T-001": {"status": "PENDING"}},
            "waves": {"W1": {"status": "PENDING"}},
            "reviews": [],
            "history": [{"at": "2026-12-30T12:00:00+00:00", "event": "init", "details": {}}],
            "approvals": [],
            "blockers": [],
            "decisions": [],
            "failures": [],
            "project": {"model_lock": {"model_id": "p/m#default", "version": 1}},
        }
        initial = sse.metadata_from_state(base_state, REV_1, history_length=1)
        self.assertEqual(set(initial.domain_digests), set(sse.ALLOWED_DOMAIN_TAGS))
        self.assertEqual(initial.history_length, 1)
        self.assertEqual(initial.revision, REV_1)
        for digest in initial.domain_digests.values():
            self.assertRegex(digest, r"^[0-9a-f]{64}$")
        mutations = {
            "project": lambda st: st.__setitem__("idea", "Changed idea"),
            "stage": lambda st: st.__setitem__("stage", "PLANNING"),
            "tasks": lambda st: st["tasks"]["T-001"].__setitem__("status", "COMPLETED"),
            "waves": lambda st: st["waves"]["W1"].__setitem__("status", "IN_PROGRESS"),
            "reviews": lambda st: st["reviews"].append({"id": "RV-1"}),
            "history": lambda st: st["history"].append({"at": "x", "event": "y", "details": {}}),
            "model_lock": lambda st: st["project"]["model_lock"].__setitem__("version", 2),
            "approvals": lambda st: st["approvals"].append({"id": "AP-1"}),
            "blockers": lambda st: st["blockers"].append({"id": "B-1"}),
            "decisions": lambda st: st["decisions"].append({"id": "ADR-1"}),
            "failures": lambda st: st["failures"].append({"id": "FAIL-1"}),
        }
        self.assertEqual(set(mutations), set(sse.ALLOWED_DOMAIN_TAGS))
        for tag, mutate in mutations.items():
            state = copy.deepcopy(base_state)
            mutate(state)
            changed = sse.metadata_from_state(state, REV_2, history_length=len(state["history"]))
            self.assertEqual(
                sse.diff_domain_hints(initial.domain_digests, changed.domain_digests),
                [tag],
                tag,
            )

    def test_frame_formatting_and_field_sets(self) -> None:
        connected = sse.format_connected_frame(
            "proj",
            epoch=EPOCH_A,
            sequence=0,
            revision=REV_1,
            timestamp="2026-12-30T12:00:00+00:00",
        )
        frame = parse_frame(connected)
        self.assertEqual(frame["id"], f"{EPOCH_A}:0")
        self.assertEqual(frame["event"], "connected")
        self.assertEqual(frame["retry"], "2000")
        self.assertEqual(len(frame["data_lines"]), 1)
        self.assertEqual(
            set(frame["data"]),
            {"project_id", "epoch", "sequence", "revision", "timestamp", "retry_ms"},
        )
        self.assertEqual(frame["data"]["project_id"], "proj")
        self.assertEqual(frame["data"]["epoch"], EPOCH_A)
        self.assertEqual(frame["data"]["sequence"], 0)
        self.assertEqual(frame["data"]["revision"], REV_1)
        self.assertEqual(frame["data"]["retry_ms"], 2000)
        self.assertNotIn("\r", connected)

        changed = sse.format_state_changed_frame(
            "proj",
            epoch=EPOCH_A,
            sequence=3,
            revision=REV_2,
            changed_domains=("tasks", "history", "ses_CANARY", "/home/secret"),
            history_length=7,
            timestamp="2026-12-30T12:00:01+00:00",
        )
        frame = parse_frame(changed)
        self.assertEqual(frame["id"], f"{EPOCH_A}:3")
        self.assertEqual(frame["event"], "state_changed")
        self.assertNotIn("retry", frame)
        self.assertEqual(
            set(frame["data"]),
            {
                "project_id",
                "epoch",
                "sequence",
                "revision",
                "changed_domains",
                "history_length",
                "timestamp",
            },
        )
        self.assertEqual(frame["data"]["changed_domains"], ["history", "tasks"])
        self.assertEqual(frame["data"]["history_length"], 7)
        self.assertNotIn("CANARY", changed)
        self.assertNotIn("/home/secret", changed)

        heartbeat = sse.format_heartbeat_comment("2026-12-30T12:00:15+00:00")
        self.assertEqual(heartbeat, ": heartbeat 2026-12-30T12:00:15+00:00\n\n")
        self.assertIn("never replay", sse.NO_REPLAY_NOTE.lower())
        self.assertIn("refetch", sse.RECONNECT_GUIDANCE.lower())


class BrokerLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.clock = MutableClock()
        self.reader = FakeReader({"proj": make_meta(REV_1, history_length=2)})

    def _broker(self, **kwargs: Any) -> sse.SseBroker:
        defaults: dict[str, Any] = {
            "epoch": EPOCH_A,
            "auto_start_pollers": False,
            "clock": self.clock,
        }
        defaults.update(kwargs)
        broker = sse.SseBroker(make_config(self.root, self.clock), reader=self.reader, **defaults)
        self.addCleanup(broker.close)
        return broker

    def test_connected_is_always_sent_with_epoch_revision_sequence_and_retry(self) -> None:
        broker = self._broker()
        sub1 = broker.subscribe("proj")
        first = read_frame(sub1)
        self.assertEqual(first["event"], "connected")
        self.assertEqual(first["id"], f"{EPOCH_A}:0")
        self.assertEqual(first["retry"], "2000")
        self.assertEqual(
            first["data"],
            {
                "project_id": "proj",
                "epoch": EPOCH_A,
                "sequence": 0,
                "revision": REV_1,
                "timestamp": "2026-12-30T12:05:00+00:00",
                "retry_ms": 2000,
            },
        )
        self.assertEqual(self.reader.calls["proj"], 1)

        sub2 = broker.subscribe("proj", last_event_id=f"{EPOCH_A}:0")
        second = read_frame(sub2)
        self.assertEqual(second["event"], "connected")
        self.assertEqual(second["id"], f"{EPOCH_A}:0")
        self.assertEqual(second["data"]["epoch"], EPOCH_A)
        self.assertEqual(second["data"]["revision"], REV_1)
        self.assertEqual(second["data"]["sequence"], 0)
        self.assertEqual(self.reader.calls["proj"], 1, "second subscriber reuses shared metadata")
        sub1.unsubscribe()
        sub2.unsubscribe()

    def test_state_changed_only_on_revision_change_with_hints_history_and_sequence(self) -> None:
        broker = self._broker()
        sub1 = broker.subscribe("proj")
        sub2 = broker.subscribe("proj")
        read_frame(sub1)
        read_frame(sub2)
        domains = make_domains("v1")
        domains["tasks"] = "tasks-v2"
        domains["history"] = "history-v2"
        self.reader.set_revision("proj", REV_2, history_length=5, domains=domains)
        self.clock.advance(1)
        emitted = broker.poll_once("proj")
        self.assertIsNotNone(emitted)
        assert emitted is not None
        self.assertEqual(emitted.event, "state_changed")
        self.assertEqual(emitted.sequence, 1)
        self.assertEqual(emitted.event_id, f"{EPOCH_A}:1")
        for sub in (sub1, sub2):
            frame = read_frame(sub)
            self.assertEqual(frame["event"], "state_changed")
            self.assertEqual(frame["id"], f"{EPOCH_A}:1")
            self.assertEqual(
                set(frame["data"]),
                {
                    "project_id",
                    "epoch",
                    "sequence",
                    "revision",
                    "changed_domains",
                    "history_length",
                    "timestamp",
                },
            )
            self.assertEqual(frame["data"]["revision"], REV_2)
            self.assertEqual(frame["data"]["sequence"], 1)
            self.assertEqual(frame["data"]["changed_domains"], ["history", "tasks"])
            self.assertEqual(frame["data"]["history_length"], 5)
            self.assertEqual(frame["data"]["timestamp"], "2026-12-30T12:05:01+00:00")

        # Duplicate revision polls must not emit or enqueue duplicate events.
        self.assertIsNone(broker.poll_once("proj"))
        self.assertIsNone(broker.poll_once("proj"))
        self.assertIsNone(sub1.get_frame(timeout=0.02))
        self.assertIsNone(sub2.get_frame(timeout=0.02))
        self.assertEqual(broker.sequence_for("proj"), 1)

        domains_next = dict(domains)
        domains_next["history"] = "history-v3"
        self.reader.set_revision("proj", REV_3, history_length=6, domains=domains_next)
        emitted = broker.poll_once("proj")
        assert emitted is not None
        self.assertEqual(emitted.sequence, 2)
        for sub in (sub1, sub2):
            frame = read_frame(sub)
            self.assertEqual(frame["id"], f"{EPOCH_A}:2")
            self.assertEqual(frame["data"]["changed_domains"], ["history"])
            self.assertEqual(frame["data"]["history_length"], 6)
        self.assertEqual(broker.sequence_for("proj"), 2)

        sub3 = broker.subscribe("proj")
        frame = read_frame(sub3)
        self.assertEqual(frame["event"], "connected")
        self.assertEqual(frame["id"], f"{EPOCH_A}:2")
        self.assertEqual(frame["data"]["sequence"], 2)
        self.assertEqual(frame["data"]["revision"], REV_3)

    def test_same_instance_last_event_id_skip_and_foreign_epoch_ignored(self) -> None:
        broker = self._broker()
        future = broker.subscribe("proj", last_event_id=f"{EPOCH_A}:5")
        read_frame(future)
        self.reader.set_revision("proj", REV_2, history_length=3)
        emitted = broker.poll_once("proj")
        assert emitted is not None and emitted.sequence == 1
        self.assertIsNone(future.get_frame(timeout=0.02), "sequence 1 <= supplied 5 suppressed")

        foreign_epoch = broker.subscribe("proj", last_event_id=f"{EPOCH_B}:5")
        connected = read_frame(foreign_epoch)
        self.assertEqual(connected["event"], "connected")
        self.assertEqual(connected["data"]["sequence"], 1)
        self.reader.set_revision("proj", REV_3, history_length=4)
        emitted = broker.poll_once("proj")
        assert emitted is not None and emitted.sequence == 2
        self.assertIsNone(future.get_frame(timeout=0.02), "sequence 2 <= supplied 5 still suppressed")
        foreign_frame = read_frame(foreign_epoch)
        self.assertEqual(foreign_frame["event"], "state_changed")
        self.assertEqual(foreign_frame["id"], f"{EPOCH_A}:2")

        at_least = broker.subscribe("proj", last_event_id=f"{EPOCH_A}:2")
        read_frame(at_least)
        self.reader.set_revision("proj", REV_4, history_length=5)
        emitted = broker.poll_once("proj")
        assert emitted is not None and emitted.sequence == 3
        delivered = read_frame(at_least)
        self.assertEqual(delivered["id"], f"{EPOCH_A}:3", "sequence 3 > supplied 2 delivered")
        self.assertIsNone(future.get_frame(timeout=0.02))

        malformed = broker.subscribe("proj", last_event_id="epoch-a:not-a-number")
        read_frame(malformed)
        self.reader.set_revision("proj", REV_5, history_length=6)
        emitted = broker.poll_once("proj")
        assert emitted is not None and emitted.sequence == 4
        self.assertEqual(read_frame(malformed)["id"], f"{EPOCH_A}:4")

    def test_no_replay_on_reconnect_and_restart_epoch_semantics(self) -> None:
        broker = self._broker()
        sub = broker.subscribe("proj")
        connected = read_frame(sub)
        self.assertEqual(connected["data"]["revision"], REV_1)
        sub.unsubscribe()
        self.assertIsNone(broker.metadata_for("proj"))

        # State changes while nobody is subscribed: no poller and no event log.
        self.reader.set_revision("proj", REV_2, history_length=9)
        reconnected = broker.subscribe("proj")
        only = read_frame(reconnected)
        self.assertEqual(only["event"], "connected")
        self.assertEqual(only["data"]["revision"], REV_2)
        self.assertEqual(only["data"]["sequence"], 0)
        self.assertIsNone(reconnected.get_frame(timeout=0.02), "no missed-event replay")
        self.assertIsNone(broker.poll_once("proj"), "reconnected baseline already sees current revision")

        # Next real change emits one event from the new baseline.
        self.reader.set_revision("proj", REV_3, history_length=10)
        emitted = broker.poll_once("proj")
        assert emitted is not None and emitted.sequence == 1
        self.assertEqual(read_frame(reconnected)["data"]["revision"], REV_3)
        reconnected.unsubscribe()
        self.assertEqual(broker.sequence_for("proj"), 1)

        # Server restart: new epoch, reset sequence; old epoch Last-Event-ID ignored.
        broker2 = self._broker(epoch=EPOCH_B)
        sub2 = broker2.subscribe("proj", last_event_id=f"{EPOCH_A}:1")
        connected2 = read_frame(sub2)
        self.assertEqual(connected2["event"], "connected")
        self.assertEqual(connected2["id"], f"{EPOCH_B}:0")
        self.assertEqual(connected2["data"]["epoch"], EPOCH_B)
        self.assertEqual(connected2["data"]["sequence"], 0)
        self.assertEqual(connected2["data"]["revision"], REV_3)
        self.reader.set_revision("proj", REV_4, history_length=11)
        emitted2 = broker2.poll_once("proj")
        assert emitted2 is not None
        self.assertEqual(emitted2.event_id, f"{EPOCH_B}:1")
        frame2 = read_frame(sub2)
        self.assertEqual(frame2["id"], f"{EPOCH_B}:1")
        self.assertEqual(frame2["data"]["epoch"], EPOCH_B)
        self.assertEqual(broker2.sequence_for("proj"), 1)
        self.assertTrue(sse.generate_epoch())
        self.assertNotEqual(sse.generate_epoch(), sse.generate_epoch())

    def test_read_failure_retains_revision_emits_nothing_and_heartbeat_continues(self) -> None:
        broker = self._broker()
        sub = broker.subscribe("proj")
        read_frame(sub)
        self.reader.fail_always.add("proj")
        self.clock.advance(1)
        self.assertIsNone(broker.poll_once("proj"))
        self.assertIsNone(sub.get_frame(timeout=0.02))
        self.assertEqual(broker.metadata_for("proj").revision, REV_1)
        self.assertEqual(broker.sequence_for("proj"), 0)

        self.clock.advance(20)
        self.assertIsNone(broker.poll_once("proj"))
        heartbeat = read_frame(sub)
        self.assertEqual(heartbeat["data"], None)
        self.assertEqual(
            heartbeat["comments"],
            [": heartbeat 2026-12-30T12:05:21+00:00"],
        )
        self.assertEqual(broker.metadata_for("proj").revision, REV_1)

        self.reader.fail_always.discard("proj")
        self.reader.set_revision("proj", REV_2, history_length=8)
        emitted = broker.poll_once("proj")
        assert emitted is not None
        self.assertEqual(emitted.sequence, 1)
        frame = read_frame(sub)
        self.assertEqual(frame["event"], "state_changed")
        self.assertEqual(frame["data"]["revision"], REV_2)
        self.assertEqual(frame["data"]["history_length"], 8)

    def test_heartbeat_timing_state_change_resets_idle_and_no_duplicate_heartbeat(self) -> None:
        broker = self._broker()
        sub = broker.subscribe("proj")
        read_frame(sub)
        self.clock.advance(14.9)
        self.assertIsNone(broker.poll_once("proj"))
        self.assertIsNone(sub.get_frame(timeout=0.02))
        self.clock.advance(0.1)
        self.assertIsNone(broker.poll_once("proj"))
        hb = read_frame(sub)
        self.assertEqual(hb["comments"][0], ": heartbeat 2026-12-30T12:05:15+00:00")
        self.assertIsNone(broker.poll_once("proj"), "same clock must not duplicate heartbeat")
        self.assertIsNone(sub.get_frame(timeout=0.02))

        self.clock.advance(5)
        self.reader.set_revision("proj", REV_2, history_length=3)
        emitted = broker.poll_once("proj")
        assert emitted is not None
        self.assertEqual(read_frame(sub)["event"], "state_changed")
        self.clock.advance(14.9)
        self.clock.advance(0.1)
        self.assertIsNone(broker.poll_once("proj"))
        hb2 = read_frame(sub)
        self.assertEqual(hb2["comments"][0], ": heartbeat 2026-12-30T12:05:35+00:00")

    def test_broker_close_and_context_manager_cleanup(self) -> None:
        broker = self._broker()
        sub = broker.subscribe("proj")
        read_frame(sub)
        thread = broker.poller_thread_for("proj")
        self.assertIsNone(thread)  # auto_start_pollers=False
        broker.close()
        self.assertTrue(sub.closed)
        self.assertEqual(sub.close_reason, "broker_closed")
        self.assertIsNone(sub.get_frame(timeout=0.05))
        self.assertEqual(broker.active_projects(), [])
        broker.close()  # idempotent
        with self.assertRaises(sse.SseBrokerClosedError) as cm:
            broker.subscribe("proj")
        self.assertEqual(cm.exception.status, 503)
        self.assertEqual(cm.exception.code, "service_unavailable")

        broker2 = sse.SseBroker(
            make_config(self.root, self.clock),
            reader=self.reader,
            epoch=EPOCH_A,
            auto_start_pollers=False,
            clock=self.clock,
        )
        with broker2 as ctx:
            ctx_sub = ctx.subscribe("proj")
            frames = []
            frames.append(ctx_sub.get_frame(timeout=0.1))
            ctx_sub.unsubscribe()
            self.assertEqual(ctx_sub.get_frame(timeout=0.02), None)
            self.assertEqual(len(frames), 1)
        self.assertTrue(broker2.closed)


class SharedPollerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.clock = MutableClock()
        self.reader = FakeReader({"proj": make_meta(REV_1, history_length=1)})

    def _broker(self, **kwargs: Any) -> sse.SseBroker:
        defaults: dict[str, Any] = {
            "epoch": EPOCH_A,
            "auto_start_pollers": False,
            "clock": self.clock,
        }
        defaults.update(kwargs)
        broker = sse.SseBroker(make_config(self.root, self.clock), reader=self.reader, **defaults)
        self.addCleanup(broker.close)
        return broker

    def test_n_subscribers_cause_at_most_one_shared_read_per_interval(self) -> None:
        broker = self._broker()
        subscriptions = [broker.subscribe("proj") for _ in range(6)]
        self.assertEqual(self.reader.calls["proj"], 1)
        for sub in subscriptions:
            self.assertEqual(read_frame(sub)["event"], "connected")
        self.assertEqual(broker.poller_count(), 0)

        for index in range(1, 5):
            revision = f"sha256:{index + 1:064x}"
            self.reader.set_revision(
                "proj",
                revision,
                history_length=1 + index,
                domains=make_domains(f"v{index + 1}"),
            )
            emitted = broker.poll_once("proj")
            assert emitted is not None and emitted.sequence == index
            self.assertEqual(self.reader.calls["proj"], 1 + index)
            for sub in subscriptions:
                frame = read_frame(sub)
                self.assertEqual(frame["event"], "state_changed")
                self.assertEqual(frame["data"]["sequence"], index)
                self.assertEqual(frame["data"]["revision"], revision)

        seventh = broker.subscribe("proj")
        self.assertEqual(self.reader.calls["proj"], 5, "new subscriber reuses active shared metadata")
        connected = read_frame(seventh)
        self.assertEqual(connected["data"]["sequence"], 4)
        self.assertEqual(broker.active_projects(), ["proj"])
        self.assertEqual(broker.connection_count("proj"), 7)

        # Duplicate revision still costs exactly one shared read per interval, no event.
        self.assertIsNone(broker.poll_once("proj"))
        self.assertEqual(self.reader.calls["proj"], 6)
        for sub in subscriptions + [seventh]:
            self.assertIsNone(sub.get_frame(timeout=0.02))

        for sub in subscriptions + [seventh]:
            sub.unsubscribe()
        self.assertEqual(broker.active_projects(), [])
        self.assertIsNone(broker.metadata_for("proj"))
        self.assertEqual(broker.connection_count("proj"), 0)
        calls_before = self.reader.calls["proj"]
        self.assertIsNone(broker.poll_once("proj"))
        self.assertEqual(self.reader.calls["proj"], calls_before)

    def test_real_shared_poller_fans_out_and_stops_after_last_unsubscribe(self) -> None:
        broker = self._broker(auto_start_pollers=True, poll_interval=0.02)
        subs = [broker.subscribe("proj") for _ in range(3)]
        for sub in subs:
            read_frame(sub)
        self.assertEqual(broker.poller_count(), 1)
        thread = broker.poller_thread_for("proj")
        self.assertIsNotNone(thread)
        assert thread is not None
        self.assertTrue(thread.is_alive())
        self.assertTrue(thread.daemon)
        self.assertTrue(wait_until(lambda: self.reader.calls["proj"] >= 2, timeout=2.0))

        self.reader.set_revision("proj", REV_2, history_length=4, domains=make_domains("v2"))
        frame = read_frame(subs[0], timeout=2.0)
        self.assertEqual(frame["event"], "state_changed")
        self.assertEqual(frame["data"]["revision"], REV_2)
        self.assertEqual(frame["data"]["sequence"], 1)
        for sub in subs[1:]:
            other = read_frame(sub, timeout=1.0)
            self.assertEqual(other["event"], "state_changed")
            self.assertEqual(other["id"], f"{EPOCH_A}:1")

        subs[0].unsubscribe()
        subs[1].unsubscribe()
        self.assertEqual(broker.connection_count("proj"), 1)
        self.assertEqual(broker.active_projects(), ["proj"])
        self.assertIsNotNone(broker.metadata_for("proj"))
        self.assertTrue(thread.is_alive(), "poller remains while one subscriber exists")
        self.assertEqual(broker.poller_count(), 1)

        subs[2].unsubscribe()
        self.assertFalse(thread.is_alive(), "last unsubscribe stops and joins poller")
        self.assertEqual(broker.poller_count(), 0)
        self.assertIsNone(broker.poller_thread_for("proj"))
        self.assertIsNone(broker.metadata_for("proj"))
        self.assertEqual(broker.active_projects(), [])
        self.assertEqual(broker.connection_count("proj"), 0)
        calls_after = self.reader.calls["proj"]
        time.sleep(0.06)
        self.assertEqual(self.reader.calls["proj"], calls_after, "no polling after unsubscribe")
        self.assertIsNone(broker.poll_once("proj"))
        self.assertEqual(self.reader.calls["proj"], calls_after)
        self.assertFalse(subs[2].unsubscribe(), "unsubscribe is idempotent")

    def test_real_auto_poller_bounds_read_rate_and_single_live_thread(self) -> None:
        pid = "bounded-poller-project"
        reader = FakeReader({pid: make_meta(REV_1, history_length=1)})
        interval = 0.04
        broker = sse.SseBroker(
            make_config(self.root, self.clock),
            reader=reader,
            epoch=EPOCH_A,
            auto_start_pollers=True,
            poll_interval=interval,
            heartbeat_interval=100.0,
            clock=self.clock,
        )
        self.addCleanup(broker.close)
        subs = [broker.subscribe(pid)]
        self.assertEqual(read_frame(subs[0])["event"], "connected")
        self.assertTrue(wait_until(lambda: len(live_poller_threads(pid)) == 1, timeout=2.0))
        self.assertEqual(len(live_poller_threads(pid)), 1)

        # Additional subscribers must reuse the single shared poller thread.
        for _ in range(2):
            subs.append(broker.subscribe(pid))
            self.assertEqual(read_frame(subs[-1])["event"], "connected")
            self.assertEqual(
                len(live_poller_threads(pid)),
                1,
                "a second/third subscriber must not start another poller thread",
            )
        self.assertEqual(broker.poller_count(), 1)
        self.assertEqual(len(live_poller_threads(pid)), 1)

        # Bound the shared state-read rate over a bounded window.
        self.assertTrue(wait_until(lambda: reader.calls[pid] >= 2, timeout=2.0))
        calls_before = reader.calls[pid]
        window = 0.4
        start = time.monotonic()
        time.sleep(window)
        elapsed = time.monotonic() - start
        reads_in_window = reader.calls[pid] - calls_before
        max_expected_reads = int(elapsed / interval) + 2
        self.assertGreaterEqual(reads_in_window, 1, "shared poller must be actively polling")
        self.assertLessEqual(
            reads_in_window,
            max_expected_reads,
            f"shared poller read {reads_in_window} times in {elapsed:.3f}s; "
            f"expected <= {max_expected_reads} for interval {interval}",
        )
        self.assertEqual(len(live_poller_threads(pid)), 1)

        subs[0].unsubscribe()
        subs[1].unsubscribe()
        self.assertEqual(broker.connection_count(pid), 1)
        self.assertEqual(len(live_poller_threads(pid)), 1)
        self.assertIsNotNone(broker.metadata_for(pid))

        subs[2].unsubscribe()
        self.assertTrue(wait_until(lambda: not live_poller_threads(pid), timeout=2.0))
        self.assertEqual(live_poller_threads(pid), [])
        self.assertEqual(broker.poller_count(), 0)
        self.assertIsNone(broker.poller_thread_for(pid))
        self.assertIsNone(broker.metadata_for(pid))
        self.assertEqual(broker.active_projects(), [])
        self.assertEqual(broker.connection_count(pid), 0)
        calls_after_unsubscribe = reader.calls[pid]
        time.sleep(interval * 3)
        self.assertEqual(
            reader.calls[pid],
            calls_after_unsubscribe,
            "all pollers must stop after the last unsubscribe",
        )


class CapacityAndEvictionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.clock = MutableClock()
        self.reader = FakeReader(
            {
                "proj-a": make_meta(REV_1, history_length=1),
                "proj-b": make_meta(REV_2, history_length=2),
            }
        )

    def _broker(self, **kwargs: Any) -> sse.SseBroker:
        defaults: dict[str, Any] = {
            "epoch": EPOCH_A,
            "auto_start_pollers": False,
            "clock": self.clock,
        }
        defaults.update(kwargs)
        broker = sse.SseBroker(make_config(self.root, self.clock), reader=self.reader, **defaults)
        self.addCleanup(broker.close)
        return broker

    def test_connection_cap_32_structured_503_and_per_project_isolation(self) -> None:
        broker = self._broker()
        subs = [broker.subscribe("proj-a") for _ in range(32)]
        self.assertEqual(broker.connection_count("proj-a"), 32)
        self.assertEqual(self.reader.calls["proj-a"], 1)
        with self.assertRaises(sse.SseCapacityError) as cm:
            broker.subscribe("proj-a")
        error = cm.exception
        self.assertIsInstance(error, DashboardError)
        self.assertEqual(error.status, 503)
        self.assertEqual(error.code, "service_unavailable")
        self.assertEqual(error.details, {"reason": "sse_connection_cap", "cap": 32})
        self.assertNotIn(str(self.root), error.message)
        self.assertEqual(broker.connection_count("proj-a"), 32)
        envelope = error.to_envelope(generated_at=FIXED_NOW)
        self.assertEqual(set(envelope), {"ok", "data", "error", "generated_at", "revision"})
        self.assertFalse(envelope["ok"])
        self.assertIsNone(envelope["data"])
        self.assertEqual(envelope["error"]["code"], "service_unavailable")
        self.assertEqual(
            envelope["error"]["details"],
            {"reason": "sse_connection_cap", "cap": 32},
        )
        self.assertNotIn(str(self.root), json.dumps(envelope))

        # Cap is independent per project: project B still accepts connections.
        other = broker.subscribe("proj-b")
        self.assertEqual(broker.connection_count("proj-b"), 1)
        self.assertEqual(read_frame(other)["data"]["project_id"], "proj-b")

        # Releasing one slot allows a new connection for project A.
        subs[0].unsubscribe()
        self.assertEqual(broker.connection_count("proj-a"), 31)
        replacement = broker.subscribe("proj-a")
        self.assertEqual(broker.connection_count("proj-a"), 32)
        self.assertEqual(read_frame(replacement)["event"], "connected")
        for sub in subs[1:]:
            sub.unsubscribe()
        replacement.unsubscribe()
        other.unsubscribe()
        self.assertEqual(broker.active_projects(), [])

    def test_slow_subscriber_queue_overflow_is_evicted_with_hook(self) -> None:
        hooks: list[tuple[str, str]] = []
        broker = self._broker(
            subscriber_queue_size=1,
            eviction_hook=lambda sub, reason: hooks.append((sub.project_id, reason)),
        )
        fast = broker.subscribe("proj-a")
        slow = broker.subscribe("proj-a")
        self.assertEqual(read_frame(fast)["event"], "connected")
        self.assertEqual(slow.pending_count, 1, "slow subscriber leaves its connected frame undrained")
        self.assertFalse(slow.closed)

        self.reader.set_revision("proj-a", REV_3, history_length=3, domains=make_domains("v3"))
        emitted = broker.poll_once("proj-a")
        assert emitted is not None
        fast_frame = read_frame(fast)
        self.assertEqual(fast_frame["event"], "state_changed")
        self.assertEqual(fast_frame["data"]["sequence"], 1)

        self.assertTrue(slow.closed)
        self.assertEqual(slow.eviction_reason, "slow_subscriber")
        self.assertEqual(slow.close_reason, "slow_subscriber")
        self.assertIsNone(slow.get_frame(timeout=0.02))
        self.assertEqual(slow.pending_count, 0)
        self.assertEqual(hooks, [("proj-a", "slow_subscriber")])
        self.assertEqual(broker.connection_count("proj-a"), 1)
        self.assertFalse(fast.closed)
        self.assertEqual(broker.active_projects(), ["proj-a"])

        # Subsequent duplicate/change does not double-evict or re-call the hook.
        self.assertIsNone(broker.poll_once("proj-a"))
        self.assertEqual(len(hooks), 1)
        fast.unsubscribe()
        self.assertEqual(broker.active_projects(), [])
        self.assertIsNone(broker.metadata_for("proj-a"))

    def test_write_timeout_hook_evicts_last_subscriber_and_stops_poller(self) -> None:
        hooks: list[tuple[str, str]] = []
        broker = self._broker(
            auto_start_pollers=True,
            poll_interval=5.0,
            eviction_hook=lambda sub, reason: hooks.append((sub.project_id, reason)),
        )
        sub = broker.subscribe("proj-a")
        read_frame(sub)
        self.assertEqual(broker.poller_count(), 1)
        thread = broker.poller_thread_for("proj-a")
        assert thread is not None and thread.is_alive()

        self.assertTrue(sub.mark_write_timeout())
        self.assertTrue(sub.closed)
        self.assertEqual(sub.eviction_reason, "write_timeout")
        self.assertEqual(hooks, [("proj-a", "write_timeout")])
        self.assertFalse(thread.is_alive())
        self.assertEqual(broker.poller_count(), 0)
        self.assertEqual(broker.connection_count("proj-a"), 0)
        self.assertIsNone(broker.metadata_for("proj-a"))
        self.assertEqual(broker.active_projects(), [])

        # Idempotent: repeated timeout/evict/unsubscribe does not re-hook.
        self.assertFalse(sub.mark_write_timeout())
        self.assertFalse(broker.evict_subscriber(sub, reason="write_timeout"))
        self.assertFalse(sub.unsubscribe())
        self.assertEqual(len(hooks), 1)

        # Other project remains fully usable after eviction.
        other = broker.subscribe("proj-b")
        read_frame(other)
        self.assertEqual(broker.connection_count("proj-b"), 1)
        other.unsubscribe()

    def test_evict_one_subscriber_keeps_other_and_metadata(self) -> None:
        hooks: list[tuple[str, str]] = []
        broker = self._broker(
            eviction_hook=lambda sub, reason: hooks.append((sub.project_id, reason)),
        )
        first = broker.subscribe("proj-a")
        second = broker.subscribe("proj-a")
        read_frame(first)
        read_frame(second)
        self.assertTrue(broker.evict_subscriber(first, reason="write_timeout"))
        self.assertTrue(first.closed)
        self.assertFalse(second.closed)
        self.assertEqual(hooks, [("proj-a", "write_timeout")])
        self.assertEqual(broker.connection_count("proj-a"), 1)
        self.assertIsNotNone(broker.metadata_for("proj-a"))

        self.reader.set_revision("proj-a", REV_4, history_length=9)
        emitted = broker.poll_once("proj-a")
        assert emitted is not None
        self.assertEqual(read_frame(second)["data"]["sequence"], 1)
        second.unsubscribe()
        self.assertEqual(broker.active_projects(), [])
        self.assertIsNone(broker.metadata_for("proj-a"))


class RealStoreIsolationAndSafetyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.clock = MutableClock(FIXED_NOW + timedelta(seconds=300))

    def _two_projects(self) -> tuple[fixtures.FixtureInfo, fixtures.FixtureInfo]:
        engine = fixtures.copy_engine_prerequisites(self.root)
        first = fixtures.add_project(
            self.root,
            "project-a",
            task_count=4,
            wave_count=1,
            event_count=8,
            engine=engine,
        )
        second = fixtures.add_project(
            self.root,
            "project-b",
            task_count=4,
            wave_count=1,
            event_count=6,
            engine=engine,
        )
        return first, second

    def _broker(self, **kwargs: Any) -> sse.SseBroker:
        defaults: dict[str, Any] = {
            "epoch": EPOCH_A,
            "auto_start_pollers": False,
            "clock": self.clock,
        }
        defaults.update(kwargs)
        broker = sse.SseBroker(make_config(self.root, self.clock), **defaults)
        self.addCleanup(broker.close)
        return broker

    def test_project_isolation_sequences_reads_and_revisions_with_real_store(self) -> None:
        first, second = self._two_projects()
        cfg = make_config(self.root, self.clock)
        inner = sse.ProjectStateAdapter(cfg)
        calls: dict[str, int] = {}

        class CountingAdapter:
            def read_metadata(self, project_id: str) -> sse.ProjectMetadata:
                calls[project_id] = calls.get(project_id, 0) + 1
                return inner.read_metadata(project_id)

        broker = self._broker(store_adapter=CountingAdapter())
        sub_a = broker.subscribe("project-a")
        sub_b = broker.subscribe("project-b")
        frame_a = read_frame(sub_a)
        frame_b = read_frame(sub_b)
        self.assertEqual(frame_a["data"]["project_id"], "project-a")
        self.assertEqual(frame_b["data"]["project_id"], "project-b")
        rev_a = store.load_snapshot(cfg, "project-a").revision
        rev_b = store.load_snapshot(cfg, "project-b").revision
        self.assertEqual(frame_a["data"]["revision"], rev_a)
        self.assertEqual(frame_b["data"]["revision"], rev_b)
        self.assertNotEqual(rev_a, rev_b)
        self.assertEqual(calls, {"project-a": 1, "project-b": 1})
        self.assertEqual(broker.active_projects(), ["project-a", "project-b"])

        state_a = fixtures.read_json(first.state_path)
        state_a["history"].append(
            {"at": "2026-12-30T13:00:00+00:00", "event": "fixture_probe", "details": {"n": 1}}
        )
        fixtures.write_json(first.state_path, state_a)
        emitted_a = broker.poll_once("project-a")
        assert emitted_a is not None
        self.assertEqual(emitted_a.data["project_id"], "project-a")
        self.assertEqual(emitted_a.data["changed_domains"], ["history"])
        self.assertEqual(emitted_a.data["history_length"], len(state_a["history"]))
        changed_a = read_frame(sub_a)
        self.assertEqual(changed_a["event"], "state_changed")
        self.assertEqual(changed_a["data"]["sequence"], 1)
        self.assertEqual(changed_a["data"]["project_id"], "project-a")
        self.assertNotIn("project-b", changed_a["raw"])
        self.assertIsNone(sub_b.get_frame(timeout=0.02), "project B sees no project A event")
        self.assertEqual(broker.sequence_for("project-b"), 0)

        self.assertIsNone(broker.poll_once("project-b"), "B revision unchanged")
        self.assertIsNone(sub_a.get_frame(timeout=0.02))
        self.assertIsNone(sub_b.get_frame(timeout=0.02))

        state_b = fixtures.read_json(second.state_path)
        state_b["history"].append(
            {"at": "2026-12-30T13:01:00+00:00", "event": "fixture_probe_b", "details": {"n": 2}}
        )
        fixtures.write_json(second.state_path, state_b)
        emitted_b = broker.poll_once("project-b")
        assert emitted_b is not None and emitted_b.sequence == 1
        changed_b = read_frame(sub_b)
        self.assertEqual(changed_b["data"]["project_id"], "project-b")
        self.assertEqual(changed_b["data"]["history_length"], len(state_b["history"]))
        self.assertIsNone(sub_a.get_frame(timeout=0.02))
        self.assertNotIn("project-a", changed_b["raw"])
        self.assertEqual(broker.sequence_for("project-a"), 1)
        self.assertEqual(broker.sequence_for("project-b"), 1)

        state_a["history"].append(
            {"at": "2026-12-30T13:02:00+00:00", "event": "fixture_probe2", "details": {}}
        )
        fixtures.write_json(first.state_path, state_a)
        emitted_a2 = broker.poll_once("project-a")
        assert emitted_a2 is not None and emitted_a2.sequence == 2
        self.assertEqual(read_frame(sub_a)["id"], f"{EPOCH_A}:2")
        self.assertIsNone(sub_b.get_frame(timeout=0.02))

        sub_a.unsubscribe()
        self.assertIsNone(broker.metadata_for("project-a"))
        self.assertIsNotNone(broker.metadata_for("project-b"))
        self.assertEqual(broker.connection_count("project-b"), 1)
        state_b["history"].append(
            {"at": "2026-12-30T13:03:00+00:00", "event": "fixture_probe_b2", "details": {}}
        )
        fixtures.write_json(second.state_path, state_b)
        emitted_b2 = broker.poll_once("project-b")
        assert emitted_b2 is not None and emitted_b2.sequence == 2
        self.assertEqual(read_frame(sub_b)["id"], f"{EPOCH_A}:2")
        sub_b.unsubscribe()
        self.assertEqual(broker.active_projects(), [])
        self.assertEqual(broker.connection_count("project-b"), 0)

    def test_redaction_canary_frames_and_metadata_contain_no_sensitive_data(self) -> None:
        info = fixtures.build_variant_root(self.root, "canary")
        broker = self._broker(store_adapter=sse.ProjectStateAdapter(make_config(self.root, self.clock)))
        pid = info.project_id
        sub = broker.subscribe(pid)
        connected_raw = sub.get_frame(timeout=0.5)
        assert connected_raw is not None
        connected = parse_frame(connected_raw)
        self.assertEqual(connected["event"], "connected")
        self.assertEqual(connected["data"]["project_id"], pid)

        state = fixtures.read_json(info.state_path)
        state["idea"] = state["idea"] + f" {fixtures.CANARY_SES_SESSION}"
        state["history"].append(
            {
                "at": "2026-12-30T13:10:00+00:00",
                "event": "canary_probe",
                "details": {
                    "session_id": fixtures.CANARY_SES_SESSION,
                    "child_session": fixtures.CANARY_NON_SES_SESSION,
                    "source_session": fixtures.CANARY_NON_SES_SOURCE,
                    "token": fixtures.CANARY_TOKEN,
                    "plugin_token_sha256": info.token_sha256,
                },
            }
        )
        fixtures.write_json(info.state_path, state)
        emitted = broker.poll_once(pid)
        assert emitted is not None
        changed_raw = sub.get_frame(timeout=0.5)
        assert changed_raw is not None
        changed = parse_frame(changed_raw)
        self.assertEqual(changed["event"], "state_changed")
        self.assertEqual(changed["data"]["changed_domains"], ["history", "project"])
        self.assertEqual(changed["data"]["history_length"], len(state["history"]))
        self.assertEqual(
            set(changed["data"]),
            {
                "project_id",
                "epoch",
                "sequence",
                "revision",
                "changed_domains",
                "history_length",
                "timestamp",
            },
        )

        forbidden = [
            fixtures.CANARY_SES_SESSION,
            fixtures.CANARY_NON_SES_SESSION,
            fixtures.CANARY_NON_SES_SOURCE,
            info.token,
            info.token_sha256,
            info.plugin_sha256,
            ".runtime-token",
            ".opencode/plugins",
            "plugin_token_sha256",
            "session_id",
            "child_session",
            "source_session",
            "Fixture task T-",
            "Fixture project",
            "schema_version",
            str(self.root),
        ]
        for raw in (connected_raw, changed_raw):
            for needle in forbidden:
                self.assertNotIn(needle, raw, f"leaked {needle!r}")
            self.assertNotIn("CANARY", raw)

        metadata = broker.metadata_for(pid)
        self.assertIsNotNone(metadata)
        assert metadata is not None
        self.assertRegex(metadata.revision or "", r"^sha256:[0-9a-f]{64}$")
        self.assertEqual(set(metadata.domain_digests), set(sse.ALLOWED_DOMAIN_TAGS))
        for digest in metadata.domain_digests.values():
            self.assertRegex(digest, r"^[0-9a-f]{64}$")
        self.assertEqual(metadata.history_length, len(state["history"]))
        metadata_text = json.dumps(
            {
                "revision": metadata.revision,
                "history_length": metadata.history_length,
                "domain_digests": dict(metadata.domain_digests),
            },
            sort_keys=True,
        )
        for needle in forbidden[:8]:
            self.assertNotIn(needle, metadata_text)
        sub.unsubscribe()
        self.assertIsNone(broker.metadata_for(pid))

    def _minimal_state(self, project_id: str, canary: str) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "project_id": project_id,
            "idea": canary,
            "stage": "EXECUTING",
            "tasks": {},
            "waves": {},
            "history": [],
            "reviews": [],
            "project": {"model_lock": None},
        }

    def _assert_symlink_connect_rejected(
        self,
        root: Path,
        project_id: str,
        canary: str,
        link_path: Path,
    ) -> None:
        broker = sse.SseBroker(
            make_config(root, self.clock),
            epoch=EPOCH_A,
            auto_start_pollers=True,
            clock=self.clock,
        )
        self.addCleanup(broker.close)
        with self.assertRaises(DashboardError) as caught:
            broker.subscribe(project_id)
        exc = caught.exception
        self.assertEqual(type(exc), DashboardError, "symlink rejection must be normalized")
        self.assertEqual(exc.code, "project_not_found")
        self.assertEqual(exc.message, "project not found")
        self.assertEqual(exc.status, 404)
        self.assertIsNone(exc.revision)
        for forbidden in (str(root), str(link_path), canary, "state.json"):
            self.assertNotIn(forbidden, str(exc))

        envelope = exc.to_envelope(generated_at=FIXED_NOW)
        self.assertEqual(set(envelope), {"ok", "data", "error", "generated_at", "revision"})
        self.assertFalse(envelope["ok"])
        self.assertIsNone(envelope["data"])
        self.assertIsNone(envelope["revision"])
        self.assertEqual(
            envelope["error"],
            {"code": "project_not_found", "message": "project not found"},
        )
        serialized = json.dumps(envelope)
        for forbidden in (
            str(root),
            str(link_path),
            canary,
            "symlink",
            "state.json",
            "outside",
            "Traceback",
        ):
            self.assertNotIn(forbidden, serialized)

        # No channel, poller, subscription, metadata or sequence may be retained.
        self.assertEqual(broker.active_projects(), [])
        self.assertEqual(broker.connection_count(project_id), 0)
        self.assertIsNone(broker.metadata_for(project_id))
        self.assertEqual(broker.poller_count(), 0)
        self.assertIsNone(broker.poller_thread_for(project_id))
        self.assertEqual(broker.sequence_for(project_id), 0)
        self.assertNotIn(project_id, broker._channels)
        self.assertNotIn(project_id, broker._sequences)
        self.assertEqual(broker._subscription_counter, 0)
        self.assertEqual(live_poller_threads(project_id), [])

    def test_symlinked_project_directory_maps_to_project_not_found_without_retention(self) -> None:
        root = self.root / "symlinked-project-dir-case"
        root.mkdir()
        pid = "symlink-project-dir"
        canary = "CANARY_SYMLINK_PROJECT_DIR_CONTENT"
        outside_dir = root / "outside" / "real-project"
        outside_dir.mkdir(parents=True)
        (outside_dir / "state.json").write_text(
            json.dumps(self._minimal_state(pid, canary)),
            encoding="utf-8",
        )
        projects_dir = root / ".autonomous" / "projects"
        projects_dir.mkdir(parents=True)
        link_path = projects_dir / pid
        os.symlink(outside_dir, link_path, target_is_directory=True)
        self._assert_symlink_connect_rejected(root, pid, canary, link_path)

    def test_symlinked_state_file_maps_to_project_not_found_without_retention(self) -> None:
        root = self.root / "symlinked-state-file-case"
        root.mkdir()
        pid = "symlink-state-project"
        canary = "CANARY_SYMLINK_STATE_CONTENT"
        project_dir = root / ".autonomous" / "projects" / pid
        project_dir.mkdir(parents=True)
        outside_dir = root / "outside"
        outside_dir.mkdir()
        target = outside_dir / "outside-state.json"
        target.write_text(
            json.dumps(self._minimal_state(pid, canary)),
            encoding="utf-8",
        )
        link_path = project_dir / "state.json"
        os.symlink(target, link_path)
        self._assert_symlink_connect_rejected(root, pid, canary, link_path)

    def test_symlinked_intermediate_path_component_maps_to_project_not_found_without_retention(self) -> None:
        root = self.root / "symlinked-intermediate-path-case"
        root.mkdir()
        pid = "symlink-intermediate-project"
        canary = "CANARY_SYMLINK_INTERMEDIATE_CONTENT"
        outside_projects = root / "outside" / "projects"
        real_project_dir = outside_projects / pid
        real_project_dir.mkdir(parents=True)
        (real_project_dir / "state.json").write_text(
            json.dumps(self._minimal_state(pid, canary)),
            encoding="utf-8",
        )
        (root / ".autonomous").mkdir(parents=True)
        link_path = root / ".autonomous" / "projects"
        os.symlink(outside_projects, link_path, target_is_directory=True)
        self._assert_symlink_connect_rejected(root, pid, canary, link_path)

    def test_no_persistent_store_file_writes_or_forbidden_imports(self) -> None:
        engine = fixtures.copy_engine_prerequisites(self.root)
        info = fixtures.add_project(
            self.root,
            "write-probe",
            task_count=3,
            wave_count=1,
            event_count=5,
            engine=engine,
        )
        before = fingerprint_tree(self.root)
        broker = self._broker(store_adapter=sse.ProjectStateAdapter(make_config(self.root, self.clock)))
        sub = broker.subscribe(info.project_id)
        read_frame(sub)
        self.assertIsNone(broker.poll_once(info.project_id))
        self.clock.advance(20)
        self.assertIsNone(broker.poll_once(info.project_id))
        heartbeat = read_frame(sub)
        self.assertEqual(heartbeat["comments"][0], f": heartbeat {self.clock.now.isoformat()}")
        sub.unsubscribe()
        broker.close()
        after = fingerprint_tree(self.root)
        self.assertEqual(before, after, "SSE broker must not write/create/delete any file")

        source_path = Path(sse.__file__)
        source = source_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(source_path))
        forbidden_modules = {
            "subprocess",
            "sqlite3",
            "shelve",
            "pickle",
            "tempfile",
            "shutil",
            "marshal",
            "dbm",
        }
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        self.assertEqual(imported & forbidden_modules, set())

        def call_name(func: ast.AST) -> str:
            if isinstance(func, ast.Name):
                return func.id
            if isinstance(func, ast.Attribute):
                if isinstance(func.value, ast.Name):
                    return f"{func.value.id}.{func.attr}"
                return func.attr
            return ""

        forbidden_calls = {
            "open",
            "os.open",
            "io.open",
            "read_text",
            "read_bytes",
            "write_text",
            "write_bytes",
            "stat",
            "os.stat",
            "lstat",
            "os.lstat",
            "Popen",
            "subprocess.Popen",
            "system",
            "os.system",
            "popen",
            "os.popen",
            "mkdir",
            "makedirs",
            "unlink",
            "remove",
            "rename",
            "rmtree",
            "dump",
            "dumps_to_file",
        }
        forbidden_attrs = {
            "open",
            "read_text",
            "read_bytes",
            "write_text",
            "write_bytes",
            "stat",
            "lstat",
            "Popen",
            "system",
            "popen",
            "mkdir",
            "makedirs",
            "unlink",
            "remove",
            "rename",
            "rmtree",
        }
        audited_path_helpers = set(getattr(paths, "__all__", ()))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                # Explicitly audited paths helpers are allowed only as
                # module-qualified ``paths.<helper>`` calls.
                if (
                    isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "paths"
                    and node.func.attr in audited_path_helpers
                ):
                    continue
                name = call_name(node.func)
                self.assertNotIn(
                    name,
                    forbidden_calls,
                    f"sse.py:{node.lineno} forbidden call {name}",
                )
                if isinstance(node.func, ast.Attribute):
                    self.assertNotIn(
                        node.func.attr,
                        forbidden_attrs,
                        f"sse.py:{node.lineno} forbidden attribute call .{node.func.attr}",
                    )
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
            ".pem",
            ".p12",
            ".pfx",
            ".jks",
            "id_rsa",
            "id_ed25519",
            "id_ecdsa",
            "id_dsa",
        )
        for literal in forbidden_literals:
            self.assertNotIn(literal, source, f"token/secret path literal {literal!r} in sse.py")
        self.assertNotIn("_PERSISTENT", source)

    def test_connect_error_mapping_does_not_leak_channel_or_path(self) -> None:
        broker = self._broker()
        with self.assertRaises(paths.PathValidationError) as invalid:
            broker.subscribe("../bad")
        self.assertEqual(invalid.exception.code, "invalid_project_id")
        self.assertEqual(invalid.exception.status, 400)
        self.assertEqual(broker.active_projects(), [])
        self.assertEqual(broker.connection_count("../bad"), 0)
        self.assertIsNone(broker.metadata_for("../bad"))

        with self.assertRaises(DashboardError) as missing:
            broker.subscribe("missing-project")
        self.assertEqual(missing.exception.code, "project_not_found")
        self.assertEqual(missing.exception.status, 404)
        self.assertNotIn(str(self.root), missing.exception.message)
        self.assertEqual(broker.active_projects(), [])
        self.assertEqual(broker.poller_count(), 0)

        corrupt_dir = self.root / ".autonomous" / "projects" / "corrupt-project"
        corrupt_dir.mkdir(parents=True, exist_ok=True)
        (corrupt_dir / "state.json").write_text("{not json\n", encoding="utf-8")
        with self.assertRaises(DashboardError) as corrupt:
            broker.subscribe("corrupt-project")
        self.assertEqual(corrupt.exception.code, "corrupt_state")
        self.assertEqual(corrupt.exception.status, 503)
        self.assertNotIn(str(self.root), corrupt.exception.message)
        self.assertEqual(broker.active_projects(), [])
        self.assertEqual(broker.connection_count("corrupt-project"), 0)
        self.assertIsNone(broker.metadata_for("corrupt-project"))
        self.assertEqual(broker.poller_count(), 0)

        self_root = str(self.root)

        class BrokenReader:
            def __call__(self, project_id: str) -> sse.ProjectMetadata:
                raise RuntimeError("boom")

        broken_broker = self._broker(reader=BrokenReader())
        with self.assertRaises(DashboardError) as broken:
            broken_broker.subscribe("proj")
        self.assertEqual(broken.exception.code, "state_unreadable")
        self.assertEqual(broken.exception.status, 503)
        self.assertNotIn("boom", broken.exception.message)
        self.assertNotIn(self_root, broken.exception.message)
        self.assertEqual(broken_broker.active_projects(), [])
        self.assertEqual(broken_broker.connection_count("proj"), 0)


if __name__ == "__main__":
    unittest.main()
