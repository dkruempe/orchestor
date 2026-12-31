#!/usr/bin/env python3
"""Phase 2 dashboard performance benchmark (T-022A, stdlib only).

Prints one JSON report to stdout and writes only inside temporary roots (the
fixture roots, the copied static root and the temporary Node harness script).
It never modifies repository files, evidence files, state or bytecode.

Canonical invocation::

    PYTHONDONTWRITEBYTECODE=1 python3 -B dashboard/tests/phase2_perf_bench.py --json

Quick validation mode used by the unit test::

    python3 -B dashboard/tests/phase2_perf_bench.py --json --quick

Measurement scope
-----------------
* T-006 20-project fixture (includes the 300-task/20-wave/2000-event project)
  and a separate valid large (300/20/2000) fixture validated with the copied
  real ``orchctl.py``.
* ``/api/projects``, project detail, activity limit=100/500 payload ceilings,
  ``/api/health`` lightweight liveness (20-project + large, instrumentation
  proving no eager state.json content reads), project health cold/warm latency
  and subprocess spawn counts under semaphore max 2/debounce, static asset and
  JSON ETag overhead, SSE propagation and shared poller fan-out, and the
  Phase 2 frontend render/polling metrics via a temporary Node harness.
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import http.client
import io
import json
import math
import os
import platform
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dashboard import config as dashboard_config  # noqa: E402
from dashboard import http as http_module  # noqa: E402
from dashboard import orchctl_adapter, sse, store  # noqa: E402
from dashboard.config import (  # noqa: E402
    ACTIVITY_BODY_BUDGET_BYTES,
    ACTIVITY_P95_BUDGET_MS,
    ORCHCTL_COMBINED_DEADLINE_SECONDS,
    ORCHCTL_DEBOUNCE_SECONDS,
    ORCHCTL_SEMAPHORE_MAX,
    PROJECT_DETAIL_P95_BUDGET_MS,
    PROJECTS_P95_BUDGET_MS,
    SSE_CHANGE_PROPAGATION_BUDGET_MS,
    SSE_POLL_INTERVAL_SECONDS,
    DashboardConfig,
)
from dashboard.tests import fixtures, preflight  # noqa: E402

FIXED_NOW = datetime(2026, 12, 30, 12, 5, 0, tzinfo=timezone.utc)
LARGE_PROJECT_ID = fixtures.LARGE_PROJECT_ID

# Concrete thresholds for the T-022A metrics not already defined in config.py.
HEALTH_ENDPOINT_BUDGET_MS = 50
MARKDOWN_64K_BUDGET_MS = 50
MARKDOWN_NEAR_1M_BUDGET_MS = 500
STATIC_ETAG_OVERHEAD_BUDGET_MS = 250
JSON_ETAG_OVERHEAD_BUDGET_MS = 250
ACTIVITY_VIEW_INITIAL_BUDGET_MS = 250
ACTIVITY_VIEW_REFRESH_BUDGET_MS = 100
ACTIVITY_MAX_RETAINED_EVENTS = 1000
ACTIVITY_MAX_RENDERED_EVENTS = 200
AGENTS_DOCUMENTS_RENDER_BUDGET_MS = 200
SSE_POLLING_FALLBACK_BUDGET_MS = 250

STATIC_BENCH_ASSET = "js/app.mjs"
STATIC_BENCH_PATH = f"/static/{STATIC_BENCH_ASSET}"

NODE_HARNESS = r'''
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const [, , repoRootArg, baseUrlArg, dataDirArg] = process.argv;
const repoRoot = path.resolve(repoRootArg);
const baseUrl = baseUrlArg;
const dataDir = dataDirArg;

async function importRepo(relativePath) {
  return await import(pathToFileURL(path.join(repoRoot, relativePath)).href);
}

function roundMs(value) {
  return Number(Number(value).toFixed(3));
}

const nowMs = () =>
  typeof performance !== "undefined" && typeof performance.now === "function"
    ? performance.now()
    : Date.now();

function createFakeDocument() {
  const registry = new Map();
  const doc = {
    activeElement: null,
    readyState: "complete",
    _createdTags: [],
  };

  function makeElement(tagName) {
    const el = {
      nodeType: 1,
      tagName: String(tagName),
      namespaceURI: null,
      ownerDocument: doc,
      childNodes: [],
      parentNode: null,
      _attrs: new Map(),
      _listeners: new Map(),
      _text: "",
      scrollTop: 0,
    };
    Object.defineProperty(el, "textContent", {
      get() {
        if (el.childNodes.length > 0) {
          return el.childNodes.map((child) => child.textContent || "").join("");
        }
        return el._text;
      },
      set(value) {
        el.childNodes = [];
        el._text = value === null || value === undefined ? "" : String(value);
      },
    });
    Object.defineProperty(el, "hidden", {
      get() {
        return el._attrs.has("hidden");
      },
      set(value) {
        if (value) {
          el._attrs.set("hidden", "true");
        } else {
          el._attrs.delete("hidden");
        }
      },
    });
    el.setAttribute = (name, value) => {
      el._attrs.set(String(name), String(value));
    };
    el.getAttribute = (name) =>
      el._attrs.has(String(name)) ? el._attrs.get(String(name)) : null;
    el.hasAttribute = (name) => el._attrs.has(String(name));
    el.removeAttribute = (name) => {
      el._attrs.delete(String(name));
    };
    el.appendChild = (child) => {
      if (child.parentNode && typeof child.parentNode.removeChild === "function") {
        child.parentNode.removeChild(child);
      }
      child.parentNode = el;
      el.childNodes.push(child);
      el._text = "";
      return child;
    };
    el.insertBefore = (child, reference) => {
      if (!reference) {
        return el.appendChild(child);
      }
      if (child.parentNode && typeof child.parentNode.removeChild === "function") {
        child.parentNode.removeChild(child);
      }
      const index = el.childNodes.indexOf(reference);
      if (index < 0) {
        return el.appendChild(child);
      }
      el.childNodes.splice(index, 0, child);
      child.parentNode = el;
      el._text = "";
      return child;
    };
    el.replaceChild = (newChild, oldChild) => {
      const index = el.childNodes.indexOf(oldChild);
      if (index < 0) {
        return oldChild;
      }
      if (newChild.parentNode && typeof newChild.parentNode.removeChild === "function") {
        newChild.parentNode.removeChild(newChild);
      }
      oldChild.parentNode = null;
      el.childNodes[index] = newChild;
      newChild.parentNode = el;
      el._text = "";
      return oldChild;
    };
    el.removeChild = (child) => {
      const index = el.childNodes.indexOf(child);
      if (index >= 0) {
        el.childNodes.splice(index, 1);
      }
      child.parentNode = null;
      return child;
    };
    el.replaceChildren = (...nodes) => {
      for (const child of el.childNodes.slice()) {
        el.removeChild(child);
      }
      el._text = "";
      for (const node of nodes) {
        el.appendChild(node);
      }
    };
    el.addEventListener = (type, handler) => {
      if (!el._listeners.has(type)) {
        el._listeners.set(type, []);
      }
      el._listeners.get(type).push(handler);
    };
    el.removeEventListener = (type, handler) => {
      const list = el._listeners.get(type);
      if (!list) {
        return;
      }
      const index = list.indexOf(handler);
      if (index >= 0) {
        list.splice(index, 1);
      }
    };
    el.dispatch = (type) => {
      for (const handler of (el._listeners.get(type) || []).slice()) {
        handler({ type, target: el, preventDefault() {} });
      }
    };
    el.click = () => el.dispatch("click");
    el.focus = () => {
      doc.activeElement = el;
    };
    el.scrollIntoView = () => {};
    el.contains = (node) => {
      if (node === el) {
        return true;
      }
      return el.childNodes.some((child) => (child.contains ? child.contains(node) : false));
    };
    el.querySelectorAll = () => [];
    return el;
  }

  doc.createElement = (tagName) => {
    doc._createdTags.push(String(tagName));
    return makeElement(tagName);
  };
  doc.createElementNS = (namespaceURI, tagName) => {
    const el = makeElement(tagName);
    el.namespaceURI = namespaceURI;
    return el;
  };
  doc.createTextNode = (text) => ({
    nodeType: 3,
    textContent: String(text),
    parentNode: null,
  });
  doc.getElementById = (id) => registry.get(String(id)) || null;
  doc.querySelector = (selector) => {
    if (typeof selector === "string" && selector.startsWith("#")) {
      return registry.get(selector.slice(1)) || null;
    }
    return null;
  };
  doc.querySelectorAll = () => [];
  doc.head = makeElement("head");
  doc.body = makeElement("body");
  doc.documentElement = makeElement("html");
  return doc;
}

function walkElements(root, out = []) {
  if (!root) {
    return out;
  }
  if (root.nodeType === 1) {
    out.push(root);
  }
  for (const child of root.childNodes || []) {
    walkElements(child, out);
  }
  return out;
}

function distinctBacktickRuns(target) {
  let k = 1;
  while (((k + 1) * (k + 2)) / 2 + k < target) {
    k += 1;
  }
  const parts = ["x"];
  for (let len = k; len >= 1; len -= 1) {
    parts.push("`".repeat(len));
    if (len > 1) {
      parts.push("x");
    }
  }
  let text = parts.join("");
  if (text.length < target) {
    text += "x".repeat(target - text.length);
  }
  return text;
}

function adversarialPatterns(size) {
  return {
    underscore: "_word ".repeat(Math.ceil(size / 6)).slice(0, size),
    star: "*a ".repeat(Math.ceil(size / 3)).slice(0, size),
    backticks: distinctBacktickRuns(size),
  };
}

const runtime = JSON.parse(fs.readFileSync(path.join(dataDir, "runtime.json"), "utf8"));
const payloads = {
  agents: JSON.parse(fs.readFileSync(path.join(dataDir, "agents.json"), "utf8")),
  documents: JSON.parse(fs.readFileSync(path.join(dataDir, "documents.json"), "utf8")),
  documentDetail: JSON.parse(
    fs.readFileSync(path.join(dataDir, "document_detail.json"), "utf8"),
  ),
};

const report = {
  node_version: process.version,
  sections: {},
};

async function captureSection(name, fn) {
  try {
    report.sections[name] = await fn();
  } catch (error) {
    report.sections[name] = {
      error: error instanceof Error ? `${error.name}: ${error.message}` : String(error),
    };
  }
}

const markdown = await importRepo("dashboard/static/js/markdown.mjs");
const activity = await importRepo("dashboard/static/js/views/activity.mjs");
const agentsView = await importRepo("dashboard/static/js/views/agents.mjs");
const documentsView = await importRepo("dashboard/static/js/views/documents.mjs");
const sseClientModule = await importRepo("dashboard/static/js/sse-client.mjs");

await captureSection("markdown", async () => {
  const smallSize = 64 * 1024;
  const largeSize = 1048000;
  const smallPatterns = adversarialPatterns(smallSize);
  const largePatterns = adversarialPatterns(largeSize);
  const out = {
    size_64k: smallSize,
    size_near_1m: largeSize,
    patterns_64k: {},
    patterns_near_1m: {},
  };

  function measurePattern(source, samples) {
    // Warmup once; verify output preserves literal content.
    const warmup = markdown.renderMarkdown(source);
    if (typeof warmup !== "string" || warmup.length < source.length) {
      throw new Error("markdown render output did not preserve source length");
    }
    const times = [];
    let outputLength = 0;
    for (let i = 0; i < samples; i += 1) {
      const start = nowMs();
      const rendered = markdown.renderMarkdown(source);
      times.push(roundMs(nowMs() - start));
      outputLength = rendered.length;
      if (rendered.length < source.length) {
        throw new Error("markdown render truncated adversarial output");
      }
    }
    return { samples_ms: times, output_length: outputLength, source_length: source.length };
  }

  for (const [label, source] of Object.entries(smallPatterns)) {
    out.patterns_64k[label] = measurePattern(source, runtime.markdown_samples);
  }
  for (const [label, source] of Object.entries(largePatterns)) {
    out.patterns_near_1m[label] = measurePattern(source, runtime.markdown_near_samples);
  }
  out.method = "renderMarkdown (parse + deterministic HTML render) in Node; fake DOM not used for markdown";
  return out;
});

await captureSection("activity", async () => {
  const NOW_ISO = "2026-12-30T12:05:00+00:00";
  const REV_A = `sha256:${"a".repeat(64)}`;
  const REV_B = `sha256:${"b".repeat(64)}`;
  function activityEvent(ordinal, type, details = {}) {
    return {
      at: `2026-12-30T12:0${Math.min(ordinal % 10, 9)}:00+00:00`,
      event: type,
      details,
      cursor: `h:${ordinal}`,
      ordinal,
    };
  }
  function makePageData(limit, before, includeNewEvents) {
    let startOrdinal = 2000;
    if (before) {
      const match = /^h:(\d+)$/.exec(before);
      startOrdinal = match ? Number.parseInt(match[1], 10) - 1 : 2000;
    } else if (includeNewEvents) {
      startOrdinal = 2005;
    }
    const events = [];
    for (let i = 0; i < limit; i += 1) {
      const ordinal = startOrdinal - i;
      if (ordinal < 1) {
        break;
      }
      events.push(activityEvent(ordinal, "task_assigned", { task: `T-${(ordinal % 300) + 1}` }));
    }
    const lowest = events.length > 0 ? events[events.length - 1].ordinal : 0;
    const hasMore = before === null && includeNewEvents ? true : lowest > 1;
    return {
      project_id: "scale-300-project",
      events,
      count: events.length,
      limit,
      before,
      next_before: hasMore && lowest > 1 ? `h:${lowest}` : null,
      has_more: hasMore && lowest > 1,
      total_history: includeNewEvents ? 2005 : 2000,
      order: "newest_first",
    };
  }

  const iterations = [];
  for (let iteration = 0; iteration < runtime.activity_iterations; iteration += 1) {
    const doc = createFakeDocument();
    const container = doc.createElement("div");
    let publishNewEvents = false;
    let revision = REV_A;
    const apiGetEnvelope = async (requestPath) => {
      const beforeMatch = /[?&]before=([^&]+)/.exec(requestPath);
      const before = beforeMatch ? decodeURIComponent(beforeMatch[1]) : null;
      const limitMatch = /[?&]limit=(\d+)/.exec(requestPath);
      const limit = limitMatch ? Number.parseInt(limitMatch[1], 10) : 100;
      return {
        ok: true,
        data: makePageData(limit, before, publishNewEvents),
        revision,
      };
    };
    const mountStart = nowMs();
    const handle = await activity.mount(container, {
      document: doc,
      projectId: "scale-300-project",
      revision: REV_A,
      apiGetEnvelope,
      sse: false,
    });
    const initialMs = nowMs() - mountStart;
    const loadMoreTimes = [];
    for (let pageNumber = 2; pageNumber <= 11; pageNumber += 1) {
      const pageStart = nowMs();
      const loaded = await handle.loadMore();
      loadMoreTimes.push(roundMs(nowMs() - pageStart));
      if (!loaded || !loaded.ok) {
        throw new Error(`activity loadMore page ${pageNumber} failed`);
      }
    }
    const statsAfterLoad = handle.getRenderStats();
    publishNewEvents = true;
    revision = REV_B;
    const refreshStart = nowMs();
    const refreshed = await handle.refresh({ changedDomains: ["history"], revision: REV_B });
    const refreshMs = nowMs() - refreshStart;
    if (!refreshed || !refreshed.ok) {
      throw new Error("activity refresh failed");
    }
    const stats = handle.getRenderStats();
    const elements = walkElements(container);
    const domEventNodes = elements.filter(
      (el) => el.getAttribute("data-role") === "activity-event",
    ).length;
    const domEventItems = elements.filter(
      (el) => el.getAttribute("data-role") === "activity-event-item",
    ).length;
    handle.unmount();
    iterations.push({
      initial_ms: roundMs(initialMs),
      load_more_ms: loadMoreTimes,
      refresh_ms: roundMs(refreshMs),
      retained_after_load: statsAfterLoad.retainedEvents,
      rendered_after_load: statsAfterLoad.renderedNodes,
      retained: stats.retainedEvents,
      rendered: stats.renderedNodes,
      dom_event_nodes: domEventNodes,
      dom_event_items: domEventItems,
      event_nodes_created: stats.eventNodesCreated,
      full_renders: stats.fullRenders,
      retained_limit: activity.MAX_RETAINED_EVENTS,
      rendered_limit: activity.MAX_RENDERED_EVENT_NODES,
    });
  }
  return {
    iterations,
    caps_from_module: {
      max_retained: activity.MAX_RETAINED_EVENTS,
      max_rendered: activity.MAX_RENDERED_EVENT_NODES,
      render_budget_ms: activity.ACTIVITY_RENDER_BUDGET_MS,
      refresh_budget_ms: activity.ACTIVITY_REFRESH_BUDGET_MS,
    },
    method:
      "activity.mount + 10x loadMore + SSE-style refresh over 2000 events (100/page) with deterministic fake DOM; DOM event node counts traverse rendered tree",
    now_iso: NOW_ISO,
  };
});

await captureSection("views", async () => {
  const NOW_ISO = "2026-12-30T12:05:00+00:00";
  const REVISION = `sha256:${"a".repeat(64)}`;
  const iterations = runtime.view_iterations;
  const warmups = runtime.view_warmups;
  const out = {
    agents: {
      samples_ms: [],
      dom_nodes: [],
      agent_count: 0,
      listed_agents: 0,
      profile_task_surfaces: 0,
      assigned_task_surfaces: 0,
      payload_bytes: runtime.agents_payload_bytes,
      dom_node_cap: agentsView.AGENTS_INITIAL_DOM_NODE_CAP,
      lazy_collapsed: agentsView.AGENTS_LAZY_DISCLOSURE === true,
      task_usage_initial_limit: agentsView.AGENTS_TASK_USAGE_INITIAL_RENDER_LIMIT,
      disclosure_count: 0,
      collapsed_disclosures: 0,
      initial_usage_cards: 0,
      sample_freshness_rows: 0,
    },
    documents: {
      samples_ms: [],
      dom_nodes: [],
      document_count: 0,
      selected_doc_id: runtime.document_id,
      content_bytes: runtime.document_content_bytes,
      payload_bytes: runtime.documents_payload_bytes,
    },
  };

  const renderAgentsOnce = () => {
    const doc = createFakeDocument();
    const start = nowMs();
    const model = agentsView.buildAgentsViewModel(payloads.agents, { now: NOW_ISO });
    const view = agentsView.renderAgentsView(doc, model, { now: NOW_ISO });
    const elapsed = nowMs() - start;
    return { elapsed, model, view };
  };
  const renderDocumentsOnce = () => {
    const doc = createFakeDocument();
    const selection = runtime.document_id;
    const start = nowMs();
    const docsModel = documentsView.buildDocumentsViewModel(payloads.documents, {
      projectId: payloads.documents.project_id,
      selection,
      revision: REVISION,
    });
    const documentModel = documentsView.buildDocumentViewModel(payloads.documentDetail, {
      projectId: payloads.documents.project_id,
      docId: selection,
      revision: REVISION,
    });
    const view = documentsView.renderDocumentsView(doc, docsModel, {
      selectedDocId: selection,
      documentModel,
      revision: REVISION,
    });
    const elapsed = nowMs() - start;
    return { elapsed, docsModel, view };
  };

  for (let w = 0; w < warmups; w += 1) {
    renderAgentsOnce();
    renderDocumentsOnce();
  }

  for (let i = 0; i < iterations; i += 1) {
    const { elapsed, model, view } = renderAgentsOnce();
    out.agents.samples_ms.push(roundMs(elapsed));
    const elements = walkElements(view);
    out.agents.dom_nodes.push(elements.length);
    if (i === 0) {
      out.agents.agent_count = model.agentCount;
      out.agents.listed_agents = model.agents.length;
      out.agents.profile_task_surfaces = model.agents.reduce(
        (total, agent) => total + agent.profileTasks.length,
        0,
      );
      out.agents.assigned_task_surfaces = model.agents.reduce(
        (total, agent) => total + agent.assignedTasks.length,
        0,
      );
      out.agents.disclosure_count = elements.filter(
        (el) =>
          el.tagName === "details" && el.getAttribute("data-role") === "agent-disclosure",
      ).length;
      out.agents.collapsed_disclosures = elements.filter(
        (el) =>
          el.tagName === "details" &&
          el.getAttribute("data-role") === "agent-disclosure" &&
          !el.hasAttribute("open"),
      ).length;
      out.agents.initial_usage_cards = elements.filter(
        (el) => el.getAttribute("data-role") === "task-usage",
      ).length;
      out.agents.sample_freshness_rows = elements.filter(
        (el) => el.getAttribute("data-role") === "agent-freshness-sample",
      ).length;
    }
  }

  for (let i = 0; i < iterations; i += 1) {
    const { elapsed, docsModel, view } = renderDocumentsOnce();
    out.documents.samples_ms.push(roundMs(elapsed));
    out.documents.dom_nodes.push(walkElements(view).length);
    if (i === 0) {
      out.documents.document_count = docsModel.documents.length;
    }
  }
  out.method =
    "build*ViewModel + render*View with fake DOM on actual /agents and /documents payloads from the 300-task fixture";
  return out;
});

await captureSection("sse_polling", async () => {
  if (typeof fetch !== "function") {
    throw new Error("global fetch unavailable in Node runtime");
  }
  const projectId = runtime.poll_project_id;
  const fetchImpl = (url, options = {}) => {
    const text = String(url);
    const absolute = text.startsWith("http://") || text.startsWith("https://")
      ? text
      : `${baseUrl}${text}`;
    return fetch(absolute, options);
  };
  const configuredPollIntervalMs = sseClientModule.DEFAULT_POLL_INTERVAL_MS;
  const client = sseClientModule.createSseClient(projectId, {
    EventSource: null,
    fetchImpl,
    pollIntervalMs: configuredPollIntervalMs,
    pollTimeoutMs: 5000,
    onRefetch: async () => {},
  });
  const times = [];
  let lastResult = null;
  client.start();
  try {
    for (let i = 0; i < runtime.poll_samples; i += 1) {
      const start = nowMs();
      lastResult = await client.pollNow();
      times.push(roundMs(nowMs() - start));
      if (!lastResult || !lastResult.revision) {
        throw new Error("polling fallback refresh did not resolve a revision");
      }
    }
  } finally {
    client.stop();
  }
  return {
    samples_ms: times,
    poll_path: sseClientModule.SSE_PROJECTS_POLL_PATH,
    configured_poll_interval_ms: configuredPollIntervalMs,
    harness_poll_interval_ms: configuredPollIntervalMs,
    poll_interval_option: "pollIntervalMs",
    default_poll_interval_ms: sseClientModule.DEFAULT_POLL_INTERVAL_MS,
    revision_found: Boolean(lastResult && lastResult.revision),
    last_result: lastResult,
    method:
      "createSseClient({EventSource:null, pollIntervalMs: DEFAULT_POLL_INTERVAL_MS}) polling fallback pollNow() against live loopback /api/projects; each sample includes client fetch+parse; configured interval matches harness option",
  };
});

const output = JSON.stringify(report);
process.stdout.write(output, () => {
  process.exit(0);
});
'''


# --------------------------------------------------------------------------- helpers


class MutableClock:
    def __init__(self, start: datetime = FIXED_NOW) -> None:
        self.base = start
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now = self.now + timedelta(seconds=seconds)

    def reset(self) -> None:
        self.now = self.base


class CountingRunner:
    """Wrap the real subprocess runner and record calls/active concurrency."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.calls: list[tuple[str, ...]] = []
        self.durations_ms: list[float] = []
        self.active = 0
        self.max_active = 0

    def reset_active_stats(self) -> None:
        with self._lock:
            self.max_active = self.active

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "call_count": len(self.calls),
                "active": self.active,
                "max_active": self.max_active,
            }

    def __call__(
        self,
        argv: list[str],
        *,
        cwd: Any,
        env: Any,
        deadline_seconds: float,
        max_output_bytes: int,
    ) -> orchctl_adapter.SpawnOutcome:
        with self._lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            self.calls.append(tuple(argv))
        started = time.perf_counter()
        try:
            return orchctl_adapter.default_process_runner(
                argv,
                cwd=cwd,
                env=env,
                deadline_seconds=deadline_seconds,
                max_output_bytes=max_output_bytes,
            )
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            with self._lock:
                self.durations_ms.append(round(elapsed_ms, 3))
                self.active -= 1


class ServerHarness:
    """Real loopback dashboard server bound to an ephemeral port."""

    def __init__(
        self,
        config: DashboardConfig,
        *,
        adapter: Any = None,
        broker: Any = None,
        read_timeout: float = 5.0,
        write_timeout: float = 5.0,
    ) -> None:
        self.config = config
        self.adapter = adapter
        self.broker = broker
        self.read_timeout = read_timeout
        self.write_timeout = write_timeout
        self.logs = io.StringIO()
        self.server: Any = None
        self.thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        return int(self.server.port)

    def __enter__(self) -> "ServerHarness":
        self.server = http_module.create_server(
            self.config,
            adapter=self.adapter,
            broker=self.broker,
            log_stream=self.logs,
            read_timeout=self.read_timeout,
            write_timeout=self.write_timeout,
        )
        if self.adapter is None:
            self.adapter = self.server.adapter
        if self.broker is None:
            self.broker = self.server.broker
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.02},
            name=f"phase2-perf-serve-{id(self.server)}",
            daemon=True,
        )
        self.thread.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        self.stop()
        return False

    def stop(self) -> None:
        if self.server is None:
            return
        try:
            self.server.shutdown()
        except Exception:
            pass
        if self.thread is not None:
            try:
                self.thread.join(timeout=5.0)
            except Exception:
                pass
        try:
            self.server.server_close()
        except Exception:
            pass
        self.server = None


@dataclass
class HttpResult:
    status: int
    headers: dict[str, str]
    body: bytes
    elapsed_ms: float


def http_request(
    port: int,
    method: str,
    path: str,
    *,
    headers: Mapping[str, str] | None = None,
    timeout: float = 15.0,
) -> HttpResult:
    request_headers = dict(headers or {})
    started = time.perf_counter()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request(method, path, headers=request_headers)
        response = conn.getresponse()
        body = response.read()
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        header_map: dict[str, str] = {}
        for name, value in response.getheaders():
            key = name.lower()
            if key in header_map:
                header_map[key] = header_map[key] + ", " + value
            else:
                header_map[key] = value
        return HttpResult(response.status, header_map, body, elapsed_ms)
    finally:
        conn.close()


def request_json(
    port: int,
    path: str,
    *,
    headers: Mapping[str, str] | None = None,
    timeout: float = 15.0,
) -> tuple[HttpResult, Any]:
    result = http_request(port, "GET", path, headers=headers, timeout=timeout)
    try:
        parsed = json.loads(result.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        parsed = None
    return result, parsed


def percentile(sorted_values: list[float], pct: float) -> float | None:
    if not sorted_values:
        return None
    if pct <= 0:
        return sorted_values[0]
    if pct >= 100:
        return sorted_values[-1]
    index = max(1, math.ceil((pct / 100.0) * len(sorted_values))) - 1
    return sorted_values[min(index, len(sorted_values) - 1)]


def compute_stats(values_ms: list[float]) -> dict[str, Any]:
    cleaned = sorted(float(value) for value in values_ms)
    if not cleaned:
        return {
            "n": 0,
            "mean_ms": None,
            "p95_ms": None,
            "max_ms": None,
            "min_ms": None,
        }
    return {
        "n": len(cleaned),
        "mean_ms": round(sum(cleaned) / len(cleaned), 3),
        "p95_ms": round(percentile(cleaned, 95) or 0.0, 3),
        "max_ms": round(cleaned[-1], 3),
        "min_ms": round(cleaned[0], 3),
    }


def _envelope_errors(result: HttpResult, parsed: Any, *, expected_ok: bool = True) -> list[str]:
    errors: list[str] = []
    if result.status != 200:
        errors.append(f"expected HTTP 200, got {result.status}")
    if not isinstance(parsed, dict):
        errors.append("response body is not a JSON object")
        return errors
    if set(parsed.keys()) != {"ok", "data", "error", "generated_at", "revision"}:
        errors.append(f"unexpected envelope keys: {sorted(parsed.keys())}")
    if parsed.get("ok") is not expected_ok:
        errors.append(f"envelope ok={parsed.get('ok')!r}, expected {expected_ok!r}")
    if expected_ok and parsed.get("error") is not None:
        errors.append("expected null error")
    if not isinstance(parsed.get("generated_at"), str):
        errors.append("generated_at is not a string")
    return errors


def sample_http(
    port: int,
    path: str,
    *,
    samples: int,
    warmup: int,
    concurrency: int,
    headers: Mapping[str, str] | None = None,
    method: str = "GET",
    expected_statuses: tuple[int, ...] = (200,),
    validator: Callable[[HttpResult], tuple[list[str], dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Run warmup + measured loopback requests and return measurements."""

    warmup_statuses: list[int] = []
    for _ in range(max(0, warmup)):
        warm = http_request(port, method, path, headers=headers)
        warmup_statuses.append(warm.status)

    def one(_index: int) -> HttpResult:
        return http_request(port, method, path, headers=headers)

    if concurrency <= 1:
        results = [one(index) for index in range(samples)]
    else:
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            results = list(pool.map(one, range(samples)))

    latencies = [result.elapsed_ms for result in results]
    statuses = [result.status for result in results]
    bytes_list = [len(result.body) for result in results]
    validation_errors: list[str] = []
    extra: dict[str, Any] = {}
    for result in results:
        if result.status not in expected_statuses:
            validation_errors.append(
                f"status {result.status} not in expected {list(expected_statuses)}"
            )
        if validator is not None:
            errors, detail = validator(result)
            validation_errors.extend(errors)
            if detail:
                for key, value in detail.items():
                    if key not in extra:
                        extra[key] = value
    # De-duplicate repeated validation messages while preserving order.
    seen: set[str] = set()
    unique_errors: list[str] = []
    for message in validation_errors:
        if message not in seen:
            seen.add(message)
            unique_errors.append(message)
    return {
        "latencies_ms": latencies,
        "statuses": statuses,
        "bytes_list": bytes_list,
        "warmup_statuses": warmup_statuses,
        "validation_errors": unique_errors,
        "extra": extra,
        "first_headers": dict(results[0].headers) if results else {},
    }


def make_metric(
    metric_id: str,
    description: str,
    *,
    category: str,
    samples_ms: list[float],
    threshold_ms: float | None,
    evaluation_basis: str = "p95_ms",
    evaluated_value_ms: float | None = None,
    statuses: list[int] | None = None,
    expected_statuses: tuple[int, ...] = (200,),
    bytes_list: list[int] | None = None,
    body_budget_bytes: int | None = None,
    concurrency_clients: int | None = None,
    methodology: str,
    details: Mapping[str, Any] | None = None,
    validation_errors: list[str] | None = None,
    extra_failures: list[str] | None = None,
    structural_threshold_description: str | None = None,
    mitigation: str | None = None,
) -> dict[str, Any]:
    stats = compute_stats(samples_ms)
    failures: list[str] = list(validation_errors or [])
    if statuses is not None:
        bad = sorted({status for status in statuses if status not in expected_statuses})
        if bad:
            failures.append(f"unexpected HTTP statuses: {bad}")
    bytes_summary: dict[str, Any] | None = None
    payload_ok: bool | None = None
    if bytes_list is not None:
        max_bytes = max(bytes_list) if bytes_list else 0
        mean_bytes = round(sum(bytes_list) / len(bytes_list), 2) if bytes_list else 0.0
        bytes_summary = {
            "n": len(bytes_list),
            "mean_bytes": mean_bytes,
            "max_bytes": max_bytes,
            "min_bytes": min(bytes_list) if bytes_list else 0,
            "body_budget_bytes": body_budget_bytes,
        }
        if body_budget_bytes is not None:
            payload_ok = all(value <= body_budget_bytes for value in bytes_list)
            bytes_summary["payload_ok"] = payload_ok
            if not payload_ok:
                failures.append(
                    f"max body {max_bytes} exceeds budget {body_budget_bytes}"
                )
    if threshold_ms is not None:
        if evaluated_value_ms is None:
            evaluated_value_ms = stats["p95_ms"]
        if evaluated_value_ms is None:
            failures.append("no measured samples for threshold evaluation")
        elif not (evaluated_value_ms < threshold_ms):
            failures.append(
                f"{evaluation_basis} {evaluated_value_ms} ms is not < {threshold_ms} ms"
            )
    failures.extend(extra_failures or [])
    status = "pass" if not failures else "miss"
    metric = {
        "id": metric_id,
        "category": category,
        "description": description,
        "status": status,
        "passed": status == "pass",
        "threshold_ms": threshold_ms,
        "threshold_description": (
            structural_threshold_description
            if threshold_ms is None
            else f"{evaluation_basis} < {threshold_ms} ms"
        ),
        "evaluation_basis": evaluation_basis,
        "evaluated_value_ms": None if evaluated_value_ms is None else round(evaluated_value_ms, 3),
        "n": stats["n"],
        "mean_ms": stats["mean_ms"],
        "p95_ms": stats["p95_ms"],
        "max_ms": stats["max_ms"],
        "min_ms": stats["min_ms"],
        "statuses": sorted(set(statuses)) if statuses is not None else [],
        "concurrency_clients": concurrency_clients,
        "bytes": bytes_summary,
        "methodology": methodology,
        "details": dict(details or {}),
        "failures": failures,
        "mitigation": (
            mitigation
            or "Profile the measured path, identify the cost driver, and document an optimization or accepted limitation without weakening correctness."
        )
        if status == "miss"
        else None,
    }
    return metric


def make_unverified_metric(
    metric_id: str,
    description: str,
    *,
    category: str,
    threshold_ms: float | None,
    methodology: str,
    limitation: str,
    details: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": metric_id,
        "category": category,
        "description": description,
        "status": "unverified",
        "passed": None,
        "threshold_ms": threshold_ms,
        "threshold_description": (
            f"p95 < {threshold_ms} ms" if threshold_ms is not None else "structural checks"
        ),
        "evaluation_basis": "p95_ms" if threshold_ms is not None else "structural",
        "evaluated_value_ms": None,
        "n": 0,
        "mean_ms": None,
        "p95_ms": None,
        "max_ms": None,
        "min_ms": None,
        "statuses": [],
        "concurrency_clients": None,
        "bytes": None,
        "methodology": methodology,
        "details": dict(details or {}),
        "failures": [limitation],
        "mitigation": "Recorded as unverified tooling limitation; no pass claimed.",
        "limitation": limitation,
    }


def _sanitized_env() -> dict[str, str]:
    env = orchctl_adapter.sanitized_subprocess_env()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def run_copied_orchctl(root: Path, project_id: str, *args: str, timeout: float = 30.0) -> dict[str, Any]:
    command = [sys.executable, "-B", "orchestration/orchctl.py", "--project", project_id]
    command.extend(args)
    started = time.perf_counter()
    proc = subprocess.run(
        command,
        cwd=root,
        env=_sanitized_env(),
        capture_output=True,
        text=True,
        timeout=timeout,
        shell=False,
        check=False,
    )
    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)
    parsed: Any = None
    try:
        parsed = json.loads(proc.stdout) if proc.stdout.strip() else None
    except json.JSONDecodeError:
        parsed = None
    return {
        "argv": [Path(command[0]).name, *command[1:]],
        "exit_code": proc.returncode,
        "ok": bool(isinstance(parsed, dict) and parsed.get("ok") is True),
        "duration_ms": elapsed_ms,
        "stdout_bytes": len(proc.stdout.encode("utf-8")),
        "stderr_bytes": len(proc.stderr.encode("utf-8")),
    }


def summarize_fixture_root(root: Path, label: str, *, large_project_id: str | None = None) -> dict[str, Any]:
    projects_dir = root / ".autonomous" / "projects"
    project_entries: list[dict[str, Any]] = []
    task_status_totals: dict[str, int] = {}
    wave_status_totals: dict[str, int] = {}
    total_state_bytes = 0
    total_tasks = 0
    total_waves = 0
    total_events = 0
    total_reviews = 0
    for project_dir in sorted(projects_dir.iterdir()):
        if project_dir.is_symlink() or not project_dir.is_dir():
            continue
        state_path = project_dir / "state.json"
        if not state_path.is_file():
            continue
        state_bytes = state_path.stat().st_size
        state = json.loads(state_path.read_text(encoding="utf-8"))
        tasks = state.get("tasks", {}) if isinstance(state.get("tasks"), dict) else {}
        waves = state.get("waves", {}) if isinstance(state.get("waves"), dict) else {}
        history = state.get("history", []) if isinstance(state.get("history"), list) else []
        reviews = state.get("reviews", []) if isinstance(state.get("reviews"), list) else []
        task_statuses: dict[str, int] = {}
        for task in tasks.values():
            status = str(task.get("status", "UNKNOWN"))
            task_statuses[status] = task_statuses.get(status, 0) + 1
            task_status_totals[status] = task_status_totals.get(status, 0) + 1
        wave_statuses: dict[str, int] = {}
        for wave in waves.values():
            status = str(wave.get("status", "UNKNOWN"))
            wave_statuses[status] = wave_statuses.get(status, 0) + 1
            wave_status_totals[status] = wave_status_totals.get(status, 0) + 1
        total_state_bytes += state_bytes
        total_tasks += len(tasks)
        total_waves += len(waves)
        total_events += len(history)
        total_reviews += len(reviews)
        project_entries.append(
            {
                "project_id": project_dir.name,
                "state_bytes": state_bytes,
                "task_count": len(tasks),
                "wave_count": len(waves),
                "event_count": len(history),
                "review_count": len(reviews),
                "task_statuses": dict(sorted(task_statuses.items())),
                "wave_statuses": dict(sorted(wave_statuses.items())),
            }
        )
    large = next(
        (entry for entry in project_entries if entry["project_id"] == large_project_id),
        None,
    )
    return {
        "label": label,
        "project_count": len(project_entries),
        "total_state_bytes": total_state_bytes,
        "max_state_bytes": max((entry["state_bytes"] for entry in project_entries), default=0),
        "total_tasks": total_tasks,
        "total_waves": total_waves,
        "total_events": total_events,
        "total_reviews": total_reviews,
        "task_status_distribution": dict(sorted(task_status_totals.items())),
        "wave_status_distribution": dict(sorted(wave_status_totals.items())),
        "large_project": large,
        "projects": project_entries,
    }


def _write_static_root(root: Path) -> Path:
    static_root = root / "dashboard" / "static"
    if static_root.exists():
        shutil.rmtree(static_root)
    static_root.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(REPO_ROOT / "dashboard" / "static", static_root)
    return static_root


def _instrument_health_project_count(port: int, path: str, expected_count: int) -> dict[str, Any]:
    counts = {
        "safe_read_bytes": 0,
        "load_snapshot": 0,
        "build_index": 0,
        "list_projects": 0,
    }
    originals = {
        "safe_read_bytes": store.safe_read_bytes,
        "load_snapshot": store.load_snapshot,
        "build_index": store.build_index,
        "list_projects": store.list_projects,
    }

    def counted(name: str) -> Callable[..., Any]:
        original = originals[name]

        def wrapper(*args: Any, **kwargs: Any) -> Any:
            counts[name] += 1
            return original(*args, **kwargs)

        return wrapper

    with mock.patch.object(store, "safe_read_bytes", counted("safe_read_bytes")), mock.patch.object(
        store, "load_snapshot", counted("load_snapshot")
    ), mock.patch.object(store, "build_index", counted("build_index")), mock.patch.object(
        store, "list_projects", counted("list_projects")
    ):
        result, parsed = request_json(port, path)
    data = parsed.get("data") if isinstance(parsed, dict) else None
    project_count = data.get("project_count") if isinstance(data, dict) else None
    return {
        "status": result.status,
        "project_count": project_count,
        "expected_project_count": expected_count,
        "counts_ok": project_count == expected_count,
        "state_content_reads": counts,
        "no_eager_state_reads": all(value == 0 for value in counts.values()),
        "request_ms": round(result.elapsed_ms, 3),
    }


def _metric_projects(port: int, project_count: int, *, samples: int, warmup: int, concurrency: int) -> dict[str, Any]:
    def validator(result: HttpResult) -> tuple[list[str], dict[str, Any]]:
        try:
            parsed = json.loads(result.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return ["response body is not valid JSON"], {}
        errors = _envelope_errors(result, parsed)
        data = parsed.get("data") if isinstance(parsed, dict) else None
        if not isinstance(data, dict):
            errors.append("data is not an object")
            return errors, {}
        projects = data.get("projects")
        if not isinstance(projects, list) or len(projects) != project_count:
            errors.append(f"projects length {len(projects) if isinstance(projects, list) else None} != {project_count}")
        if data.get("count") != project_count:
            errors.append(f"count {data.get('count')!r} != {project_count}")
        if data.get("empty") is not False:
            errors.append("empty flag is not false")
        return errors, {"projects_count": data.get("count")}

    sampled = sample_http(
        port,
        "/api/projects",
        samples=samples,
        warmup=warmup,
        concurrency=concurrency,
        validator=validator,
    )
    return make_metric(
        "projects_list",
        f"GET /api/projects latency on {project_count}-project fixture",
        category="http-api",
        samples_ms=sampled["latencies_ms"],
        threshold_ms=PROJECTS_P95_BUDGET_MS,
        statuses=sampled["statuses"],
        bytes_list=sampled["bytes_list"],
        concurrency_clients=concurrency,
        methodology=(
            f"{warmup} warmup + {samples} measured loopback HTTP GET requests across "
            f"{concurrency} concurrent clients; status/envelope validated; body bytes recorded"
        ),
        details={
            "fixture_project_count": project_count,
            "warmup_statuses": sampled["warmup_statuses"],
            "projects_count": sampled["extra"].get("projects_count"),
        },
        validation_errors=sampled["validation_errors"],
    )


def _metric_project_detail(
    port: int,
    project_id: str,
    *,
    samples: int,
    warmup: int,
    concurrency: int,
    adapter: Any,
) -> dict[str, Any]:
    spawn_before = adapter.spawn_count if adapter is not None else 0

    def validator(result: HttpResult) -> tuple[list[str], dict[str, Any]]:
        try:
            parsed = json.loads(result.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return ["response body is not valid JSON"], {}
        errors = _envelope_errors(result, parsed)
        data = parsed.get("data") if isinstance(parsed, dict) else None
        if not isinstance(data, dict):
            errors.append("data is not an object")
            return errors, {}
        if data.get("project_id") != project_id:
            errors.append(f"project_id {data.get('project_id')!r} != {project_id!r}")
        missing = [
            field
            for field in ("tasks", "waves", "metrics", "model_lock", "next_actions")
            if field not in data
        ]
        if missing:
            errors.append(f"missing detail fields: {missing}")
        return errors, {"detail_project_id": data.get("project_id")}

    sampled = sample_http(
        port,
        f"/api/projects/{project_id}",
        samples=samples,
        warmup=warmup,
        concurrency=concurrency,
        validator=validator,
    )
    spawn_after = adapter.spawn_count if adapter is not None else 0
    return make_metric(
        "project_detail",
        f"GET /api/projects/{{projectId}} latency on {project_id} (300-task fixture project)",
        category="http-api",
        samples_ms=sampled["latencies_ms"],
        threshold_ms=PROJECT_DETAIL_P95_BUDGET_MS,
        statuses=sampled["statuses"],
        bytes_list=sampled["bytes_list"],
        concurrency_clients=concurrency,
        methodology=(
            f"{warmup} warmup + {samples} measured loopback requests across {concurrency} clients; "
            "adapter status cache is warm after warmup (measured spawn delta recorded)"
        ),
        details={
            "project_id": project_id,
            "spawn_count_delta_measured": spawn_after - spawn_before,
            "warmup_statuses": sampled["warmup_statuses"],
        },
        validation_errors=sampled["validation_errors"],
    )


def _metric_activity(
    port: int,
    project_id: str,
    limit: int,
    *,
    samples: int,
    warmup: int,
    concurrency: int,
    adapter: Any,
) -> dict[str, Any]:
    budget_ms = ACTIVITY_P95_BUDGET_MS[limit]
    body_budget = ACTIVITY_BODY_BUDGET_BYTES[limit]
    spawn_before = adapter.spawn_count if adapter is not None else 0
    path = f"/api/projects/{project_id}/activity?limit={limit}"

    def validator(result: HttpResult) -> tuple[list[str], dict[str, Any]]:
        try:
            parsed = json.loads(result.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return ["response body is not valid JSON"], {}
        errors = _envelope_errors(result, parsed)
        data = parsed.get("data") if isinstance(parsed, dict) else None
        if not isinstance(data, dict):
            errors.append("data is not an object")
            return errors, {}
        events = data.get("events")
        if not isinstance(events, list) or len(events) != limit:
            errors.append(f"events length {len(events) if isinstance(events, list) else None} != {limit}")
        if data.get("limit") != limit:
            errors.append(f"limit {data.get('limit')!r} != {limit}")
        if data.get("total_history", 0) < 2000:
            errors.append(f"total_history {data.get('total_history')!r} < 2000")
        if data.get("order") != "newest_first":
            errors.append(f"order {data.get('order')!r} != newest_first")
        return errors, {
            "total_history": data.get("total_history"),
            "returned_count": data.get("count"),
        }

    sampled = sample_http(
        port,
        path,
        samples=samples,
        warmup=warmup,
        concurrency=concurrency,
        validator=validator,
    )
    spawn_after = adapter.spawn_count if adapter is not None else 0
    return make_metric(
        f"activity_limit_{limit}",
        f"GET activity?limit={limit} latency and <= {body_budget} byte body on 2000-event project",
        category="http-api-payload",
        samples_ms=sampled["latencies_ms"],
        threshold_ms=budget_ms,
        statuses=sampled["statuses"],
        bytes_list=sampled["bytes_list"],
        body_budget_bytes=body_budget,
        concurrency_clients=concurrency,
        methodology=(
            f"{warmup} warmup + {samples} measured loopback requests across {concurrency} clients; "
            f"exact canonical JSON body size checked against {body_budget} bytes"
        ),
        details={
            "project_id": project_id,
            "limit": limit,
            "total_history": sampled["extra"].get("total_history"),
            "returned_count": sampled["extra"].get("returned_count"),
            "spawn_count_delta_measured": spawn_after - spawn_before,
            "warmup_statuses": sampled["warmup_statuses"],
        },
        validation_errors=sampled["validation_errors"],
    )


def _metric_server_health(
    port: int,
    *,
    label: str,
    expected_project_count: int,
    samples: int,
    warmup: int,
    concurrency: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    def validator(result: HttpResult) -> tuple[list[str], dict[str, Any]]:
        try:
            parsed = json.loads(result.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return ["response body is not valid JSON"], {}
        errors = _envelope_errors(result, parsed)
        data = parsed.get("data") if isinstance(parsed, dict) else None
        if not isinstance(data, dict):
            errors.append("data is not an object")
            return errors, {}
        if data.get("service") != "dashboard" or data.get("read_only") is not True:
            errors.append("unexpected service/read_only fields")
        if data.get("project_count") != expected_project_count:
            errors.append(
                f"project_count {data.get('project_count')!r} != {expected_project_count}"
            )
        phases = data.get("route_phases")
        if not isinstance(phases, list) or "phase2" not in phases:
            errors.append("route_phases does not include phase2")
        return errors, {"project_count": data.get("project_count")}

    sampled = sample_http(
        port,
        "/api/health",
        samples=samples,
        warmup=warmup,
        concurrency=concurrency,
        validator=validator,
    )
    instrumentation = _instrument_health_project_count(port, "/api/health", expected_project_count)
    instrumentation_failures: list[str] = []
    if not instrumentation["counts_ok"]:
        instrumentation_failures.append("instrumented project_count mismatch")
    if not instrumentation["no_eager_state_reads"]:
        instrumentation_failures.append(
            f"eager state content reads detected: {instrumentation['state_content_reads']}"
        )
    metric = make_metric(
        f"health_endpoint_{label}",
        f"GET /api/health p95 < {HEALTH_ENDPOINT_BUDGET_MS} ms on {label} with no eager state.json content reads",
        category="http-api-lightweight",
        samples_ms=sampled["latencies_ms"],
        threshold_ms=HEALTH_ENDPOINT_BUDGET_MS,
        statuses=sampled["statuses"],
        bytes_list=sampled["bytes_list"],
        concurrency_clients=concurrency,
        methodology=(
            f"{warmup} warmup + {samples} measured loopback requests across {concurrency} clients; "
            "separate instrumented GET /api/health patches store.safe_read_bytes/load_snapshot/"
            "build_index/list_projects with counting wrappers and asserts zero calls"
        ),
        details={
            "fixture": label,
            "project_count": sampled["extra"].get("project_count"),
            "no_eager_state_read_verification": instrumentation,
            "warmup_statuses": sampled["warmup_statuses"],
        },
        validation_errors=sampled["validation_errors"],
        extra_failures=instrumentation_failures,
    )
    return metric, instrumentation


def _metric_static_etag(
    port: int,
    *,
    samples: int,
    warmup: int,
    concurrency: int,
    static_root: Path,
) -> list[dict[str, Any]]:
    asset_path = static_root / STATIC_BENCH_ASSET
    asset_bytes = asset_path.read_bytes()

    def validator_static_200(result: HttpResult) -> tuple[list[str], dict[str, Any]]:
        errors: list[str] = []
        if result.status != 200:
            errors.append(f"expected 200, got {result.status}")
        if result.body != asset_bytes:
            errors.append("static body does not match fixture asset bytes")
        if "etag" not in result.headers:
            errors.append("missing ETag")
        if result.headers.get("cache-control") != dashboard_config.STATIC_CACHE_CONTROL:
            errors.append("unexpected static Cache-Control")
        return errors, {"etag": result.headers.get("etag")}

    static_200 = sample_http(
        port,
        STATIC_BENCH_PATH,
        samples=samples,
        warmup=warmup,
        concurrency=concurrency,
        validator=validator_static_200,
    )
    etag = static_200["extra"].get("etag")
    etag_headers = {"If-None-Match": etag} if isinstance(etag, str) else {}

    def validator_static_304(result: HttpResult) -> tuple[list[str], dict[str, Any]]:
        errors: list[str] = []
        if result.status != 304:
            errors.append(f"expected 304, got {result.status}")
        if result.body:
            errors.append("304 static response must have empty body")
        if etag and result.headers.get("etag") != etag:
            errors.append("304 ETag mismatch")
        return errors, {"etag": result.headers.get("etag")}

    static_304 = sample_http(
        port,
        STATIC_BENCH_PATH,
        samples=samples,
        warmup=warmup,
        concurrency=concurrency,
        headers=etag_headers,
        expected_statuses=(304,),
        validator=validator_static_304,
    )

    json_project_etag = None
    json_etag_check, parsed_projects = request_json(port, "/api/projects")
    if isinstance(parsed_projects, dict) and json_etag_check.status == 200:
        json_project_etag = json_etag_check.headers.get("etag")
    json_headers = {"If-None-Match": json_project_etag} if json_project_etag else {}

    def validator_json_304(result: HttpResult) -> tuple[list[str], dict[str, Any]]:
        errors: list[str] = []
        if result.status != 304:
            errors.append(f"expected 304, got {result.status}")
        if result.body:
            errors.append("304 JSON response must have empty body")
        if json_project_etag and result.headers.get("etag") != json_project_etag:
            errors.append("304 JSON ETag mismatch")
        return errors, {"etag": result.headers.get("etag")}

    json_304 = sample_http(
        port,
        "/api/projects",
        samples=samples,
        warmup=warmup,
        concurrency=concurrency,
        headers=json_headers,
        expected_statuses=(304,),
        validator=validator_json_304,
    )

    static_asset_bytes = len(asset_bytes)
    metrics = [
        make_metric(
            "static_asset_200",
            f"Static asset serving overhead: GET {STATIC_BENCH_PATH} ({static_asset_bytes} bytes)",
            category="static-etag",
            samples_ms=static_200["latencies_ms"],
            threshold_ms=STATIC_ETAG_OVERHEAD_BUDGET_MS,
            statuses=static_200["statuses"],
            expected_statuses=(200,),
            bytes_list=static_200["bytes_list"],
            concurrency_clients=concurrency,
            methodology=(
                f"{warmup} warmup + {samples} measured loopback GET/HEAD-free static requests across "
                f"{concurrency} clients; body bytes, ETag and Cache-Control validated"
            ),
            details={
                "path": STATIC_BENCH_PATH,
                "asset_bytes": static_asset_bytes,
                "etag": etag,
                "cache_control": dashboard_config.STATIC_CACHE_CONTROL,
                "warmup_statuses": static_200["warmup_statuses"],
            },
            validation_errors=static_200["validation_errors"],
        ),
        make_metric(
            "static_asset_304",
            f"Static ETag conditional overhead: GET {STATIC_BENCH_PATH} with matching If-None-Match",
            category="static-etag",
            samples_ms=static_304["latencies_ms"],
            threshold_ms=STATIC_ETAG_OVERHEAD_BUDGET_MS,
            statuses=static_304["statuses"],
            expected_statuses=(304,),
            bytes_list=static_304["bytes_list"],
            concurrency_clients=concurrency,
            methodology=(
                f"{warmup} warmup + {samples} measured conditional static GETs across {concurrency} "
                "clients; 304 status, empty body and ETag equality validated"
            ),
            details={
                "path": STATIC_BENCH_PATH,
                "asset_bytes": static_asset_bytes,
                "etag": etag,
                "warmup_statuses": static_304["warmup_statuses"],
            },
            validation_errors=static_304["validation_errors"],
        ),
        make_metric(
            "json_etag_304",
            "JSON ETag serving overhead: GET /api/projects with matching If-None-Match (304)",
            category="static-etag",
            samples_ms=json_304["latencies_ms"],
            threshold_ms=JSON_ETAG_OVERHEAD_BUDGET_MS,
            statuses=json_304["statuses"],
            expected_statuses=(304,),
            bytes_list=json_304["bytes_list"],
            concurrency_clients=concurrency,
            methodology=(
                f"{warmup} warmup + {samples} measured conditional requests across {concurrency} "
                "clients; canonical /api/projects body is rebuilt and hashed for ETag before 304"
            ),
            details={
                "path": "/api/projects",
                "etag": json_project_etag,
                "cache_control": dashboard_config.API_NO_STORE_CACHE_CONTROL,
                "warmup_statuses": json_304["warmup_statuses"],
            },
            validation_errors=json_304["validation_errors"],
        ),
    ]
    return metrics


def _measure_health_fixture(
    handle: ServerHarness,
    *,
    label: str,
    project_id: str,
    clock: MutableClock,
    runner: CountingRunner,
    samples: int,
    warmup: int,
    concurrency: int,
    extra_projects: list[str] | None = None,
) -> list[dict[str, Any]]:
    adapter = handle.adapter
    port = handle.port
    adapter.clear_cache()
    clock.reset()
    runner.reset_active_stats()
    spawn_before = adapter.spawn_count
    cold_result, cold_parsed = request_json(port, f"/api/projects/{project_id}/health")
    cold_spawn_delta = adapter.spawn_count - spawn_before
    cold_failures: list[str] = []
    cold_data: dict[str, Any] = {}
    if cold_parsed is None or not isinstance(cold_parsed, dict):
        cold_failures.append("cold health response is not valid JSON")
    else:
        cold_failures.extend(_envelope_errors(cold_result, cold_parsed))
        data = cold_parsed.get("data")
        if isinstance(data, dict):
            cold_data = data
            engine = data.get("engine") if isinstance(data.get("engine"), dict) else {}
            if data.get("status") != "OK":
                cold_failures.append(f"cold status {data.get('status')!r} != OK")
            if engine.get("cache_status") != "miss":
                cold_failures.append(f"cold cache_status {engine.get('cache_status')!r} != miss")
            if engine.get("semaphore_max") != ORCHCTL_SEMAPHORE_MAX:
                cold_failures.append(
                    f"cold semaphore_max {engine.get('semaphore_max')!r} != {ORCHCTL_SEMAPHORE_MAX}"
                )
            if engine.get("debounce_seconds") != ORCHCTL_DEBOUNCE_SECONDS:
                cold_failures.append(
                    f"cold debounce_seconds {engine.get('debounce_seconds')!r} != {ORCHCTL_DEBOUNCE_SECONDS}"
                )
    if cold_spawn_delta != 3:
        cold_failures.append(f"cold spawn count {cold_spawn_delta} != 3")
    if runner.max_active > ORCHCTL_SEMAPHORE_MAX:
        cold_failures.append(
            f"observed active subprocesses {runner.max_active} > {ORCHCTL_SEMAPHORE_MAX}"
        )
    cold_metric = make_metric(
        f"project_health_cold_{label}",
        f"GET /api/projects/{{projectId}}/health cold (miss) latency and spawn count on {label}",
        category="project-health",
        samples_ms=[cold_result.elapsed_ms],
        threshold_ms=None,
        evaluation_basis="structural checks",
        statuses=[cold_result.status],
        bytes_list=[len(cold_result.body)],
        concurrency_clients=1,
        methodology=(
            "single cold request after adapter.clear_cache(); real copied orchctl validate/recover/status "
            "subprocesses via CountingRunner; spawn delta, cache_status, semaphore_max and debounce validated"
        ),
        details={
            "fixture": label,
            "project_id": project_id,
            "spawn_count_delta": cold_spawn_delta,
            "max_active_subprocesses": runner.max_active,
            "semaphore_max": (cold_data.get("engine") or {}).get("semaphore_max")
            if isinstance(cold_data.get("engine"), dict)
            else None,
            "debounce_seconds": (cold_data.get("engine") or {}).get("debounce_seconds")
            if isinstance(cold_data.get("engine"), dict)
            else None,
            "cache_ttl_seconds": (cold_data.get("engine") or {}).get("cache_ttl_seconds")
            if isinstance(cold_data.get("engine"), dict)
            else None,
            "cache_status": (cold_data.get("engine") or {}).get("cache_status")
            if isinstance(cold_data.get("engine"), dict)
            else None,
        },
        validation_errors=cold_failures,
        structural_threshold_description=(
            "cold spawn delta == 3; cache_status == miss; semaphore_max == 2; "
            "debounce_seconds == 5.0; max active subprocesses <= 2"
        ),
        mitigation="Investigate engine spawn/cache/semaphore path or host load; preserve concrete budgets.",
    )

    spawn_before_warm = adapter.spawn_count
    warm_latencies: list[float] = []
    warm_statuses: list[int] = []
    warm_bytes: list[int] = []
    warm_failures: list[str] = []
    warm_cache_statuses: set[str] = set()
    for _ in range(max(1, warmup)):
        warm_result, warm_parsed = request_json(port, f"/api/projects/{project_id}/health")
        if warm_parsed is None or warm_result.status != 200:
            warm_failures.append("warmup health request failed")
    for _ in range(samples):
        warm_result, warm_parsed = request_json(port, f"/api/projects/{project_id}/health")
        warm_latencies.append(warm_result.elapsed_ms)
        warm_statuses.append(warm_result.status)
        warm_bytes.append(len(warm_result.body))
        if warm_parsed is None or not isinstance(warm_parsed, dict):
            warm_failures.append("warm health response is not valid JSON")
            continue
        warm_failures.extend(_envelope_errors(warm_result, warm_parsed))
        data = warm_parsed.get("data")
        engine = data.get("engine") if isinstance(data, dict) and isinstance(data.get("engine"), dict) else {}
        cache_status = engine.get("cache_status")
        if isinstance(cache_status, str):
            warm_cache_statuses.add(cache_status)
        if cache_status != "hit":
            warm_failures.append(f"warm cache_status {cache_status!r} != hit")
        if engine.get("semaphore_max") != ORCHCTL_SEMAPHORE_MAX:
            warm_failures.append("warm semaphore_max mismatch")
        if engine.get("debounce_seconds") != ORCHCTL_DEBOUNCE_SECONDS:
            warm_failures.append("warm debounce_seconds mismatch")
    warm_spawn_delta = adapter.spawn_count - spawn_before_warm
    if warm_spawn_delta != 0:
        warm_failures.append(f"warm spawn delta {warm_spawn_delta} != 0")
    if runner.max_active > ORCHCTL_SEMAPHORE_MAX:
        warm_failures.append(f"observed max active {runner.max_active} > {ORCHCTL_SEMAPHORE_MAX}")
    warm_metric = make_metric(
        f"project_health_warm_{label}",
        f"GET /api/projects/{{projectId}}/health warm cache latency and zero-spawn check on {label}",
        category="project-health",
        samples_ms=warm_latencies,
        threshold_ms=None,
        evaluation_basis="structural checks",
        statuses=warm_statuses,
        bytes_list=warm_bytes,
        concurrency_clients=1,
        methodology=(
            f"one warmup + {samples} measured warm cache-hit requests after cold miss with fixed clock; "
            "expects zero new subprocess spawns and cache_status=hit"
        ),
        details={
            "fixture": label,
            "project_id": project_id,
            "spawn_count_delta": warm_spawn_delta,
            "max_active_subprocesses": runner.max_active,
            "cache_statuses_observed": sorted(warm_cache_statuses),
            "warmup_count": max(1, warmup),
        },
        validation_errors=warm_failures,
        structural_threshold_description=(
            "warm spawn delta == 0; every response cache_status == hit; semaphore_max == 2; "
            "debounce_seconds == 5.0; max active subprocesses <= 2"
        ),
        mitigation="Verify adapter cache key/revision/fingerprint alignment; keep cold spawn count explicit.",
    )

    # Controlled debounce probe without admitting extra cold spawns: shorten TTL
    # in memory so the cache entry expires while the 5s debounce window remains.
    original_ttl = adapter.cache_ttl_seconds
    spawn_before_debounce = adapter.spawn_count
    debounce_failures: list[str] = []
    debounce_data: dict[str, Any] = {}
    try:
        adapter.cache_ttl_seconds = 1.0
        clock.advance(2.0)
        debounce_result, debounce_parsed = request_json(port, f"/api/projects/{project_id}/health")
        debounce_spawn_delta = adapter.spawn_count - spawn_before_debounce
        if debounce_parsed is None or not isinstance(debounce_parsed, dict):
            debounce_failures.append("debounce probe response is not valid JSON")
        else:
            debounce_failures.extend(_envelope_errors(debounce_result, debounce_parsed))
            data = debounce_parsed.get("data")
            if isinstance(data, dict):
                debounce_data = data
                engine = data.get("engine") if isinstance(data.get("engine"), dict) else {}
                if engine.get("cache_status") != "debounced":
                    debounce_failures.append(
                        f"debounce cache_status {engine.get('cache_status')!r} != debounced"
                    )
                if engine.get("semaphore_max") != ORCHCTL_SEMAPHORE_MAX:
                    debounce_failures.append("debounce semaphore_max mismatch")
        if debounce_spawn_delta != 0:
            debounce_failures.append(f"debounce spawn delta {debounce_spawn_delta} != 0")
    finally:
        adapter.cache_ttl_seconds = original_ttl
        clock.reset()
    debounce_metric = make_metric(
        f"project_health_debounce_probe_{label}",
        f"Per-project debounce probe: TTL-expired, debounce-active health request spawns 0 on {label}",
        category="project-health",
        samples_ms=[debounce_result.elapsed_ms],
        threshold_ms=None,
        evaluation_basis="structural checks",
        statuses=[debounce_result.status],
        bytes_list=[len(debounce_result.body)],
        concurrency_clients=1,
        methodology=(
            "after cold miss, adapter.cache_ttl_seconds temporarily set to 1.0 and fixed clock advanced 2.0s "
            "(past TTL, inside 5.0s debounce), then one GET /health; expects cache_status=debounced, 0 spawns"
        ),
        details={
            "fixture": label,
            "project_id": project_id,
            "spawn_count_delta": debounce_spawn_delta,
            "cache_status": (debounce_data.get("engine") or {}).get("cache_status")
            if isinstance(debounce_data.get("engine"), dict)
            else None,
            "debounce_seconds": ORCHCTL_DEBOUNCE_SECONDS,
            "semaphore_max": ORCHCTL_SEMAPHORE_MAX,
            "probe_ttl_seconds": 1.0,
            "clock_advance_seconds": 2.0,
        },
        validation_errors=debounce_failures,
        structural_threshold_description=(
            "cache_status == debounced; spawn delta == 0; semaphore_max == 2"
        ),
        mitigation="Confirm debounce key matches revision/fingerprint and remains inside configured 5s window.",
    )

    metrics = [cold_metric, warm_metric, debounce_metric]

    if extra_projects:
        # Concurrency probe on two small projects: 6 real spawns with semaphore cap 2.
        for pid in extra_projects:
            adapter.clear_cache()
        clock.reset()
        runner.reset_active_stats()
        spawn_before_concurrent = adapter.spawn_count
        concurrent_failures: list[str] = []
        statuses: list[int] = []
        latencies: list[float] = []
        with ThreadPoolExecutor(max_workers=len(extra_projects)) as pool:
            futures = [
                pool.submit(request_json, port, f"/api/projects/{pid}/health")
                for pid in extra_projects
            ]
            for future in futures:
                result, parsed = future.result()
                statuses.append(result.status)
                latencies.append(result.elapsed_ms)
                if parsed is None or not isinstance(parsed, dict):
                    concurrent_failures.append("concurrent health response is not valid JSON")
                else:
                    concurrent_failures.extend(_envelope_errors(result, parsed))
        spawn_delta = adapter.spawn_count - spawn_before_concurrent
        max_active = runner.max_active
        if any(status != 200 for status in statuses):
            concurrent_failures.append(f"concurrent health statuses {statuses} not all 200")
        if max_active > ORCHCTL_SEMAPHORE_MAX:
            concurrent_failures.append(f"max active {max_active} > {ORCHCTL_SEMAPHORE_MAX}")
        if spawn_delta != 3 * len(extra_projects):
            concurrent_failures.append(
                f"concurrent spawn delta {spawn_delta} != {3 * len(extra_projects)}"
            )
        metrics.append(
            make_metric(
                "health_semaphore_probe_20_projects",
                "Concurrent cold health on two projects with shared semaphore cap 2",
                category="project-health",
                samples_ms=latencies,
                threshold_ms=None,
                evaluation_basis="structural checks",
                statuses=statuses,
                concurrency_clients=len(extra_projects),
                methodology=(
                    f"{len(extra_projects)} concurrent cold health requests to distinct projects after "
                    "adapter.clear_cache(); CountingRunner records max active subprocesses and spawn delta"
                ),
                details={
                    "projects": list(extra_projects),
                    "spawn_count_delta": spawn_delta,
                    "max_active_subprocesses": max_active,
                    "semaphore_max": ORCHCTL_SEMAPHORE_MAX,
                },
                validation_errors=concurrent_failures,
                structural_threshold_description=(
                    "2 concurrent cold health requests produce 6 spawns; max active subprocesses <= 2; "
                    "all responses HTTP 200"
                ),
                mitigation="Inspect global adapter semaphore usage; saturation failures remain bounded/structured.",
            )
        )
    return metrics


# --------------------------------------------------------------------------- SSE measurement


def _build_sse_reader(config: DashboardConfig) -> tuple[Callable[[str], Any], dict[str, Any]]:
    stats: dict[str, Any] = {
        "reads": 0,
        "durations_ms": [],
        "errors": 0,
        "lock": threading.Lock(),
    }
    base_adapter = sse.ProjectStateAdapter(config)

    def reader(project_id: str) -> sse.ProjectMetadata:
        started = time.perf_counter()
        try:
            return base_adapter.read_metadata(project_id)
        except Exception:
            with stats["lock"]:
                stats["errors"] += 1
            raise
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            with stats["lock"]:
                stats["reads"] += 1
                stats["durations_ms"].append(round(elapsed_ms, 3))

    return reader, stats


class SseStreamClient:
    """Minimal raw loopback SSE client preserving partial frames."""

    def __init__(self, port: int, project_id: str, timeout: float = 6.0) -> None:
        self._buf = bytearray()
        self._eof = False
        self.timeout = timeout
        payload = (
            f"GET /api/projects/{project_id}/events HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            "Accept: text/event-stream\r\n\r\n"
        ).encode("latin-1")
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        self.sock.sendall(payload)
        marker = b"\r\n\r\n"
        deadline = time.monotonic() + timeout
        while marker not in self._buf:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self.close()
                raise TimeoutError("timed out waiting for SSE headers")
            self.sock.settimeout(remaining)
            try:
                chunk = self.sock.recv(4096)
            except socket.timeout:
                self.close()
                raise TimeoutError("timed out waiting for SSE headers") from None
            if not chunk:
                self._eof = True
                break
            self._buf.extend(chunk)
        if marker not in self._buf:
            self.close()
            raise AssertionError("SSE closed before headers")
        index = self._buf.index(marker)
        head = bytes(self._buf[:index])
        del self._buf[: index + len(marker)]
        lines = head.decode("latin-1").split("\r\n")
        self.status = int(lines[0].split(" ")[1])
        headers: dict[str, str] = {}
        for line in lines[1:]:
            if not line:
                continue
            name, _sep, value = line.partition(":")
            headers[name.lower().strip()] = value.strip()
        self.headers = headers

    def read_frame(self, *, timeout: float = 4.0) -> dict[str, Any] | None:
        deadline = time.monotonic() + timeout
        while True:
            marker = b"\n\n"
            if marker in self._buf:
                index = self._buf.index(marker)
                raw = bytes(self._buf[: index + 2])
                del self._buf[: index + 2]
                return self._parse_frame(raw)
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

    def read_non_heartbeat(self, *, timeout: float = 4.0) -> dict[str, Any] | None:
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

    @staticmethod
    def _parse_frame(raw: bytes) -> dict[str, Any]:
        parsed: dict[str, Any] = {"data": None, "comments": []}
        data_lines: list[str] = []
        text = raw.decode("utf-8")
        for line in text[:-2].split("\n"):
            if line.startswith(":"):
                parsed["comments"].append(line)
                continue
            name, sep, value = line.partition(":")
            if not sep:
                continue
            if value.startswith(" "):
                value = value[1:]
            if name == "data":
                data_lines.append(value)
            else:
                parsed[name] = value
        if data_lines:
            parsed["data"] = json.loads("\n".join(data_lines))
        return parsed

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


def _wait_until(predicate: Callable[[], bool], timeout: float = 5.0, interval: float = 0.02) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def measure_sse(
    root: Path,
    large_project_id: str,
    *,
    static_root: Path,
    mutations: int,
    subscribers: int,
    poll_interval: float,
    observation_window: float,
) -> list[dict[str, Any]]:
    clock = MutableClock()
    config = DashboardConfig(
        data_root=root,
        static_root=static_root,
        clock=clock,
        port=0,
    )
    reader, stats = _build_sse_reader(config)
    broker = sse.SseBroker(config, reader=reader, poll_interval=poll_interval)
    streams: list[SseStreamClient] = []
    metrics: list[dict[str, Any]] = []
    read_failures: list[str] = []
    try:
        with ServerHarness(config, broker=broker) as handle:
            port = handle.port
            for _ in range(subscribers):
                stream = SseStreamClient(port, large_project_id)
                streams.append(stream)
                if stream.status != 200:
                    raise AssertionError(f"SSE subscribe status {stream.status}")
            connected_frames = []
            for stream in streams:
                frame = stream.read_frame(timeout=4.0)
                if frame is None or frame.get("event") != "connected":
                    raise AssertionError("missing connected frame on SSE subscriber")
                connected_frames.append(frame)
            initial_reads = stats["reads"]
            if initial_reads != 1:
                read_failures.append(
                    f"initial shared read count {initial_reads} != 1 for {subscribers} subscribers"
                )
            if broker.poller_count() != 1:
                read_failures.append(f"poller_count {broker.poller_count()} != 1")

            # Observe shared polling fan-out over an idle window.
            reads_before_window = stats["reads"]
            window_start = time.monotonic()
            time.sleep(observation_window)
            elapsed = time.monotonic() - window_start
            reads_during_window = stats["reads"] - reads_before_window
            expected_max_reads = int(elapsed / poll_interval) + 2
            if reads_during_window > expected_max_reads:
                read_failures.append(
                    f"poller reads {reads_during_window} > expected max {expected_max_reads} in {elapsed:.3f}s"
                )
            if subscribers >= 4 and reads_during_window >= subscribers * max(1, int(elapsed / poll_interval)):
                read_failures.append(
                    f"poller reads {reads_during_window} did not share across {subscribers} subscribers"
                )
            read_durations = list(stats["durations_ms"])
            read_stats = compute_stats(read_durations)
            shared_metric = make_metric(
                "sse_shared_poller_reads",
                f"Shared SSE poller fan-out: {subscribers} subscribers, poll_interval={poll_interval}s",
                category="sse",
                samples_ms=read_durations,
                threshold_ms=None,
                evaluation_basis="structural checks",
                statuses=[],
                concurrency_clients=subscribers,
                methodology=(
                    f"{subscribers} real SSE streams to {large_project_id}; instrumented reader counts metadata "
                    f"reads over {elapsed:.2f}s idle window and verifies one poller/read per interval across subscribers"
                ),
                details={
                    "subscribers": subscribers,
                    "poll_interval_seconds": poll_interval,
                    "initial_shared_reads": initial_reads,
                    "reads_during_window": reads_during_window,
                    "observation_window_seconds": round(elapsed, 3),
                    "expected_max_shared_reads": expected_max_reads,
                    "shared_poller_threads": broker.poller_count(),
                    "poller_read_latency": read_stats,
                    "read_errors": stats["errors"],
                },
                validation_errors=read_failures + (
                    ["poller read errors recorded"] if stats["errors"] else []
                ),
                structural_threshold_description=(
                    "initial reads == 1 for N subscribers; exactly one poller thread; reads over window "
                    "<= int(elapsed/poll_interval)+2 and shared across subscribers (not N per interval)"
                ),
                mitigation="Inspect SseBroker shared poller/read metadata path and subscriber fan-out.",
            )
            metrics.append(shared_metric)

            # Real copied-orchctl mutations and per-subscriber delivery timing.
            propagation_samples: list[float] = []
            mutation_details: list[dict[str, Any]] = []
            propagation_failures: list[str] = []
            for mutation_index in range(mutations):
                before_state = json.loads(
                    (root / ".autonomous" / "projects" / large_project_id / "state.json").read_text(
                        encoding="utf-8"
                    )
                )
                reads_before_mutation = stats["reads"]
                mutation_start = time.monotonic()
                mutation = run_copied_orchctl(
                    root,
                    large_project_id,
                    "failure-add",
                    "--reason",
                    f"phase2 perf SSE mutation {mutation_index + 1}",
                )
                mutation_done = time.monotonic()
                if mutation["exit_code"] != 0 or not mutation["ok"]:
                    propagation_failures.append(
                        f"mutation {mutation_index + 1} failed: exit={mutation['exit_code']}"
                    )
                state_path = root / ".autonomous" / "projects" / large_project_id / "state.json"
                new_state_bytes = state_path.read_bytes()
                new_state = json.loads(new_state_bytes.decode("utf-8"))
                new_revision = store.compute_revision(new_state_bytes)
                if len(new_state.get("history", [])) <= len(before_state.get("history", [])):
                    propagation_failures.append(
                        f"mutation {mutation_index + 1} did not grow history"
                    )
                deliveries: list[float] = []
                frames: list[dict[str, Any]] = []
                for stream in streams:
                    frame = stream.read_non_heartbeat(timeout=4.0)
                    delivered = time.monotonic()
                    if frame is None:
                        propagation_failures.append(
                            f"subscriber missing state_changed for mutation {mutation_index + 1}"
                        )
                        continue
                    delivery_ms = max(0.0, (delivered - mutation_done) * 1000.0)
                    deliveries.append(delivery_ms)
                    frames.append(frame)
                    if frame.get("event") != "state_changed":
                        propagation_failures.append(
                            f"unexpected SSE frame event {frame.get('event')!r}"
                        )
                    event_data = frame.get("data") if isinstance(frame.get("data"), dict) else {}
                    if event_data.get("revision") != new_revision:
                        propagation_failures.append(
                            f"state_changed revision {event_data.get('revision')!r} != {new_revision!r}"
                        )
                    if event_data.get("sequence") != mutation_index + 1:
                        propagation_failures.append(
                            f"state_changed sequence {event_data.get('sequence')!r} != {mutation_index + 1}"
                        )
                if deliveries:
                    propagation_samples.extend(deliveries)
                    max_delivery = max(deliveries)
                else:
                    max_delivery = None
                mutation_details.append(
                    {
                        "mutation_index": mutation_index + 1,
                        "mutation_duration_ms": round((mutation_done - mutation_start) * 1000.0, 3),
                        "orchctl_exit_code": mutation["exit_code"],
                        "subscriber_delivery_ms": [round(value, 3) for value in deliveries],
                        "max_delivery_ms": None if max_delivery is None else round(max_delivery, 3),
                        "poll_reads_during_mutation": stats["reads"] - reads_before_mutation,
                        "changed_domains": (
                            frames[0]["data"].get("changed_domains")
                            if frames and isinstance(frames[0].get("data"), dict)
                            else None
                        ),
                        "history_length": (
                            frames[0]["data"].get("history_length")
                            if frames and isinstance(frames[0].get("data"), dict)
                            else None
                        ),
                        "new_revision": new_revision,
                    }
                )
            worst_delivery = max(propagation_samples) if propagation_samples else None
            if worst_delivery is not None and worst_delivery >= SSE_CHANGE_PROPAGATION_BUDGET_MS:
                propagation_failures.append(
                    f"max delivery {worst_delivery:.3f} ms >= {SSE_CHANGE_PROPAGATION_BUDGET_MS} ms"
                )
            propagation_stats = compute_stats(propagation_samples)
            metrics.append(
                make_metric(
                    "sse_state_change_propagation",
                    f"Canonical state mutation to SSE state_changed delivery < {SSE_CHANGE_PROPAGATION_BUDGET_MS} ms",
                    category="sse",
                    samples_ms=propagation_samples,
                    threshold_ms=SSE_CHANGE_PROPAGATION_BUDGET_MS,
                    evaluation_basis="max delivery_ms",
                    evaluated_value_ms=worst_delivery,
                    statuses=[],
                    concurrency_clients=subscribers,
                    methodology=(
                        f"{mutations} real copied-orchctl failure-add mutations on {large_project_id} with "
                        f"{subscribers} SSE subscribers; propagation measured from orchctl completion to last "
                        "subscriber state_changed frame; sequence/revision/domain hints validated"
                    ),
                    details={
                        "subscribers": subscribers,
                        "poll_interval_seconds": poll_interval,
                        "propagation_statistics": propagation_stats,
                        "worst_delivery_ms": None if worst_delivery is None else round(worst_delivery, 3),
                        "mutations": mutation_details,
                        "poller_read_latency": compute_stats(list(stats["durations_ms"])),
                    },
                    validation_errors=propagation_failures,
                    mitigation=(
                        "Check SseBroker poll interval, metadata read cost on large state and fan-out queue; "
                        "keep exact propagation measured."
                    ),
                )
            )

            for stream in streams:
                stream.close()
            streams.clear()
            cleanup_ok = _wait_until(
                lambda: broker.connection_count(large_project_id) == 0
                and broker.poller_count() == 0,
                timeout=5.0,
            )
            # Attach cleanup evidence to the shared metric details (no new metric).
            metrics[0]["details"]["cleanup_ok"] = cleanup_ok
            if not cleanup_ok:
                metrics[0]["failures"].append("SSE broker poller/connections did not clean up")
                metrics[0]["status"] = "miss"
                metrics[0]["passed"] = False
                metrics[0]["mitigation"] = "Inspect subscriber unsubscribe/poller shutdown path."
    finally:
        for stream in streams:
            stream.close()
    return metrics


# --------------------------------------------------------------------------- Node harness orchestration


def _node_metrics_from_report(
    node_report: Mapping[str, Any] | None,
    *,
    node_error: str | None,
    node_available: bool,
    payload_details: Mapping[str, Any],
    quick: bool,
) -> list[dict[str, Any]]:
    if not node_available or node_report is None:
        limitation = (
            node_error
            or "Node.js runtime not available (preflight Q-001); Markdown/activity/agents/documents/SSE polling UI metrics unverified."
        )
        return [
            make_unverified_metric(
                "markdown_adversarial_64k",
                "Markdown adversarial 64 KiB parse/render < 50 ms",
                category="frontend-markdown",
                threshold_ms=MARKDOWN_64K_BUDGET_MS,
                methodology="Node harness importing dashboard/static/js/markdown.mjs would run; unavailable",
                limitation=limitation,
            ),
            make_unverified_metric(
                "markdown_adversarial_near_1m",
                "Markdown near-1 MiB adversarial parse/render < 500 ms",
                category="frontend-markdown",
                threshold_ms=MARKDOWN_NEAR_1M_BUDGET_MS,
                methodology="Node harness importing dashboard/static/js/markdown.mjs would run; unavailable",
                limitation=limitation,
            ),
            make_unverified_metric(
                "activity_view_initial_render",
                "Activity capped 2000-event initial render < 250 ms",
                category="frontend-view",
                threshold_ms=ACTIVITY_VIEW_INITIAL_BUDGET_MS,
                methodology="Node fake-DOM activity.mount harness would run; unavailable",
                limitation=limitation,
            ),
            make_unverified_metric(
                "activity_view_refresh",
                "Activity refresh < 100 ms",
                category="frontend-view",
                threshold_ms=ACTIVITY_VIEW_REFRESH_BUDGET_MS,
                methodology="Node fake-DOM activity.refresh harness would run; unavailable",
                limitation=limitation,
            ),
            make_unverified_metric(
                "activity_view_load_more",
                "Activity load-more < 100 ms",
                category="frontend-view",
                threshold_ms=ACTIVITY_VIEW_REFRESH_BUDGET_MS,
                methodology="Node fake-DOM activity.loadMore harness would run; unavailable",
                limitation=limitation,
            ),
            make_unverified_metric(
                "activity_view_caps",
                "Activity caps retained <= 1000 and rendered/DOM event nodes <= 200",
                category="frontend-view",
                threshold_ms=None,
                methodology="Node fake-DOM activity harness would run; unavailable",
                limitation=limitation,
            ),
            make_unverified_metric(
                "agents_view_render_300_tasks",
                "Agents view render on 300-task fixture < 200 ms",
                category="frontend-view",
                threshold_ms=AGENTS_DOCUMENTS_RENDER_BUDGET_MS,
                methodology="Node fake-DOM agents view harness would run; unavailable",
                limitation=limitation,
            ),
            make_unverified_metric(
                "documents_view_render_300_tasks",
                "Documents view render on 300-task fixture < 200 ms",
                category="frontend-view",
                threshold_ms=AGENTS_DOCUMENTS_RENDER_BUDGET_MS,
                methodology="Node fake-DOM documents view harness would run; unavailable",
                limitation=limitation,
            ),
            make_unverified_metric(
                "sse_polling_fallback_refresh",
                "SSE polling fallback per refresh < 250 ms",
                category="frontend-sse",
                threshold_ms=SSE_POLLING_FALLBACK_BUDGET_MS,
                methodology="Node sse-client polling fallback harness would run; unavailable",
                limitation=limitation,
            ),
        ]

    sections = node_report.get("sections") if isinstance(node_report.get("sections"), Mapping) else {}
    node_version = node_report.get("node_version")
    metrics: list[dict[str, Any]] = []

    markdown_section = sections.get("markdown")
    if isinstance(markdown_section, Mapping) and "error" not in markdown_section:
        def _flatten(pattern_key: str) -> tuple[list[float], dict[str, Any]]:
            patterns = markdown_section.get(pattern_key)
            flattened: list[float] = []
            details: dict[str, Any] = {}
            if isinstance(patterns, Mapping):
                for label, record in patterns.items():
                    if isinstance(record, Mapping):
                        samples = [float(v) for v in record.get("samples_ms", [])]
                        flattened.extend(samples)
                        details[label] = {
                            "n": len(samples),
                            **compute_stats(samples),
                            "source_length": record.get("source_length"),
                            "output_length": record.get("output_length"),
                        }
            return flattened, details

        small_samples, small_patterns = _flatten("patterns_64k")
        large_samples, large_patterns = _flatten("patterns_near_1m")
        small_worst = max((entry["p95_ms"] for entry in small_patterns.values() if entry["p95_ms"] is not None), default=None)
        large_worst = max((entry["p95_ms"] for entry in large_patterns.values() if entry["p95_ms"] is not None), default=None)
        metrics.append(
            make_metric(
                "markdown_adversarial_64k",
                "Markdown near-cap adversarial parse/render 64 KiB < 50 ms",
                category="frontend-markdown",
                samples_ms=small_samples,
                threshold_ms=MARKDOWN_64K_BUDGET_MS,
                evaluation_basis="max pattern p95_ms",
                evaluated_value_ms=small_worst,
                methodology=(
                    "Node temp harness imports dashboard/static/js/markdown.mjs; renderMarkdown parse+HTML render "
                    "for underscore/_word, star/*a and distinct backtick adversarial patterns; 1 warmup + samples"
                ),
                details={
                    "size_bytes": markdown_section.get("size_64k"),
                    "patterns": small_patterns,
                    "node_version": node_version,
                    "node_method": markdown_section.get("method"),
                    "quick": quick,
                },
                validation_errors=(
                    ["no 64 KiB markdown samples measured"] if not small_samples else []
                ),
                mitigation="Profile markdown delimiter scan; preserve single-pass bounded behavior or document miss.",
            )
        )
        metrics.append(
            make_metric(
                "markdown_adversarial_near_1m",
                "Markdown near-cap adversarial parse/render near 1 MiB < 500 ms",
                category="frontend-markdown",
                samples_ms=large_samples,
                threshold_ms=MARKDOWN_NEAR_1M_BUDGET_MS,
                evaluation_basis="max pattern p95_ms",
                evaluated_value_ms=large_worst,
                methodology=(
                    "Node temp harness imports markdown.mjs; renderMarkdown parse+HTML render for adversarial "
                    "_word, *a and distinct-backtick inputs sized 1,048,000 chars; 1 warmup + samples"
                ),
                details={
                    "size_chars": markdown_section.get("size_near_1m"),
                    "patterns": large_patterns,
                    "node_version": node_version,
                    "node_method": markdown_section.get("method"),
                    "quick": quick,
                },
                validation_errors=(
                    ["no near-1 MiB markdown samples measured"] if not large_samples else []
                ),
                mitigation="Inspect markdown parser passes/budgets; report miss honestly with mitigation.",
            )
        )
    else:
        error = markdown_section.get("error") if isinstance(markdown_section, Mapping) else "missing section"
        for metric_id, threshold in (
            ("markdown_adversarial_64k", MARKDOWN_64K_BUDGET_MS),
            ("markdown_adversarial_near_1m", MARKDOWN_NEAR_1M_BUDGET_MS),
        ):
            metrics.append(
                make_metric(
                    metric_id,
                    f"Markdown adversarial threshold {threshold} ms",
                    category="frontend-markdown",
                    samples_ms=[],
                    threshold_ms=threshold,
                    methodology="Node markdown harness",
                    validation_errors=[f"Node markdown harness failed: {error}"],
                    mitigation="Fix Node harness/runtime and rerun benchmark.",
                )
            )

    activity_section = sections.get("activity")
    if isinstance(activity_section, Mapping) and "error" not in activity_section:
        iterations = activity_section.get("iterations")
        iterations = list(iterations) if isinstance(iterations, list) else []
        initial_samples = [float(item["initial_ms"]) for item in iterations if "initial_ms" in item]
        refresh_samples = [float(item["refresh_ms"]) for item in iterations if "refresh_ms" in item]
        load_more_samples: list[float] = []
        for item in iterations:
            for value in item.get("load_more_ms", []):
                load_more_samples.append(float(value))
        retained_values = [int(item.get("retained", 0)) for item in iterations]
        rendered_values = [int(item.get("rendered", 0)) for item in iterations]
        dom_values = [int(item.get("dom_event_nodes", 0)) for item in iterations]
        cap_failures: list[str] = []
        if not iterations:
            cap_failures.append("no activity iterations measured")
        if any(value > ACTIVITY_MAX_RETAINED_EVENTS for value in retained_values):
            cap_failures.append(f"retained entries exceed {ACTIVITY_MAX_RETAINED_EVENTS}")
        if any(value > ACTIVITY_MAX_RENDERED_EVENTS for value in rendered_values):
            cap_failures.append(f"rendered event nodes exceed {ACTIVITY_MAX_RENDERED_EVENTS}")
        if any(value > ACTIVITY_MAX_RENDERED_EVENTS for value in dom_values):
            cap_failures.append(f"DOM event nodes exceed {ACTIVITY_MAX_RENDERED_EVENTS}")
        activity_method = str(activity_section.get("method", "Node activity harness"))
        metrics.extend(
            [
                make_metric(
                    "activity_view_initial_render",
                    "Activity capped 2000-event/multi-page initial render < 250 ms",
                    category="frontend-view",
                    samples_ms=initial_samples,
                    threshold_ms=ACTIVITY_VIEW_INITIAL_BUDGET_MS,
                    methodology=activity_method,
                    details={
                        "iterations": len(iterations),
                        "retained_after_load": retained_values,
                        "rendered_after_load": rendered_values,
                        "node_version": node_version,
                        "quick": quick,
                    },
                    validation_errors=["no activity initial render samples"] if not initial_samples else [],
                    mitigation="Profile activity mount/rendering on capped 2000-event view.",
                ),
                make_metric(
                    "activity_view_refresh",
                    "Activity SSE-style refresh < 100 ms on capped 2000-event multi-page view",
                    category="frontend-view",
                    samples_ms=refresh_samples,
                    threshold_ms=ACTIVITY_VIEW_REFRESH_BUDGET_MS,
                    methodology=activity_method,
                    details={
                        "iterations": len(iterations),
                        "refresh_samples": len(refresh_samples),
                        "node_version": node_version,
                        "quick": quick,
                    },
                    validation_errors=["no activity refresh samples"] if not refresh_samples else [],
                    mitigation="Profile incremental activity patch/reconcile path.",
                ),
                make_metric(
                    "activity_view_load_more",
                    "Activity load-more < 100 ms across pages to retention cap",
                    category="frontend-view",
                    samples_ms=load_more_samples,
                    threshold_ms=ACTIVITY_VIEW_REFRESH_BUDGET_MS,
                    methodology=activity_method + "; 10 loadMore calls per iteration",
                    details={
                        "iterations": len(iterations),
                        "load_more_samples": len(load_more_samples),
                        "node_version": node_version,
                        "quick": quick,
                    },
                    validation_errors=["no activity load-more samples"] if not load_more_samples else [],
                    mitigation="Profile incremental older-page append/trim path.",
                ),
                make_metric(
                    "activity_view_caps",
                    "Activity retained entries <= 1000 and rendered/DOM event nodes <= 200",
                    category="frontend-view",
                    samples_ms=[],
                    threshold_ms=None,
                    evaluation_basis="caps",
                    statuses=[],
                    methodology=activity_method,
                    details={
                        "max_retained_observed": max(retained_values, default=0),
                        "max_rendered_observed": max(rendered_values, default=0),
                        "max_dom_event_nodes_observed": max(dom_values, default=0),
                        "retained_limit": ACTIVITY_MAX_RETAINED_EVENTS,
                        "rendered_limit": ACTIVITY_MAX_RENDERED_EVENTS,
                        "dom_node_limit": ACTIVITY_MAX_RENDERED_EVENTS,
                        "iterations": len(iterations),
                        "node_version": node_version,
                    },
                    validation_errors=cap_failures,
                    structural_threshold_description=(
                        "retained entries <= 1000; rendered event nodes <= 200; DOM event nodes <= 200 "
                        "after 2000-event multi-page load and refresh"
                    ),
                    mitigation="Check activity cap/trim and rendered-window logic in views/activity.mjs.",
                ),
            ]
        )
    else:
        error = activity_section.get("error") if isinstance(activity_section, Mapping) else "missing section"
        for metric_id, threshold in (
            ("activity_view_initial_render", ACTIVITY_VIEW_INITIAL_BUDGET_MS),
            ("activity_view_refresh", ACTIVITY_VIEW_REFRESH_BUDGET_MS),
            ("activity_view_load_more", ACTIVITY_VIEW_REFRESH_BUDGET_MS),
        ):
            metrics.append(
                make_metric(
                    metric_id,
                    f"Activity view timing threshold {threshold} ms",
                    category="frontend-view",
                    samples_ms=[],
                    threshold_ms=threshold,
                    methodology="Node activity harness",
                    validation_errors=[f"Node activity harness failed: {error}"],
                    mitigation="Fix Node harness/runtime and rerun benchmark.",
                )
            )
        metrics.append(
            make_metric(
                "activity_view_caps",
                "Activity retained/rendered caps",
                category="frontend-view",
                samples_ms=[],
                threshold_ms=None,
                evaluation_basis="caps",
                methodology="Node activity harness",
                validation_errors=[f"Node activity harness failed: {error}"],
                structural_threshold_description="retained <=1000; rendered/DOM <=200",
                mitigation="Fix Node harness/runtime and rerun benchmark.",
            )
        )

    views_section = sections.get("views")
    if isinstance(views_section, Mapping) and "error" not in views_section:
        agents_section = views_section.get("agents") if isinstance(views_section.get("agents"), Mapping) else {}
        documents_section = (
            views_section.get("documents") if isinstance(views_section.get("documents"), Mapping) else {}
        )
        agents_samples = [float(v) for v in agents_section.get("samples_ms", [])]
        agents_dom_nodes = [int(v) for v in agents_section.get("dom_nodes", [])]
        agents_cap = agents_section.get("dom_node_cap")
        agents_failures: list[str] = []
        if not agents_samples:
            agents_failures.append("no agents render samples")
        if not isinstance(agents_cap, int) or agents_cap <= 0:
            agents_failures.append(f"documented agents DOM node cap invalid: {agents_cap!r}")
        elif agents_dom_nodes and max(agents_dom_nodes) > agents_cap:
            agents_failures.append(
                f"agents initial DOM nodes {max(agents_dom_nodes)} exceed documented cap {agents_cap}"
            )
        if agents_section.get("lazy_collapsed") is not True:
            agents_failures.append("agents lazy/collapsed disclosure flag is not true")
        if agents_section.get("task_usage_initial_limit") != 0:
            agents_failures.append(
                f"agents initial task-usage render limit {agents_section.get('task_usage_initial_limit')!r} != 0"
            )
        if agents_section.get("initial_usage_cards") != 0:
            agents_failures.append(
                f"agents initial task-usage cards {agents_section.get('initial_usage_cards')!r} != 0"
            )
        listed_agents = agents_section.get("listed_agents")
        if agents_section.get("disclosure_count") != listed_agents:
            agents_failures.append(
                f"agents disclosure count {agents_section.get('disclosure_count')!r} != listed agents {listed_agents!r}"
            )
        if agents_section.get("collapsed_disclosures") != listed_agents:
            agents_failures.append(
                f"agents collapsed disclosures {agents_section.get('collapsed_disclosures')!r} != listed agents {listed_agents!r}"
            )
        documents_samples = [float(v) for v in documents_section.get("samples_ms", [])]
        metrics.append(
            make_metric(
                "agents_view_render_300_tasks",
                "Agents view render on 300-task fixture < 200 ms with bounded lazy DOM",
                category="frontend-view",
                samples_ms=agents_samples,
                threshold_ms=AGENTS_DOCUMENTS_RENDER_BUDGET_MS,
                methodology=(
                    "Node fake-DOM buildAgentsViewModel + initial renderAgentsView over live /agents payload from "
                    "300-task fixture: catalog table + 29 collapsed native <details>/<summary> agent disclosures "
                    "with lazy task-usage bodies (bounded initial DOM cap) and one freshness sample per agent; "
                    "full task usage/overrides/reviews remain available on expansion"
                ),
                details={
                    "payload_bytes": payload_details.get("agents_payload_bytes"),
                    "agent_count": agents_section.get("agent_count"),
                    "listed_agents": listed_agents,
                    "profile_task_surfaces": agents_section.get("profile_task_surfaces"),
                    "assigned_task_surfaces": agents_section.get("assigned_task_surfaces"),
                    "dom_nodes": agents_dom_nodes,
                    "max_dom_nodes": max(agents_dom_nodes) if agents_dom_nodes else None,
                    "dom_node_cap": agents_cap,
                    "lazy_collapsed": agents_section.get("lazy_collapsed"),
                    "task_usage_initial_limit": agents_section.get("task_usage_initial_limit"),
                    "disclosure_count": agents_section.get("disclosure_count"),
                    "collapsed_disclosures": agents_section.get("collapsed_disclosures"),
                    "initial_usage_cards": agents_section.get("initial_usage_cards"),
                    "sample_freshness_rows": agents_section.get("sample_freshness_rows"),
                    "samples": agents_samples,
                    "node_version": node_version,
                    "quick": quick,
                },
                validation_errors=agents_failures,
                mitigation="Profile agents view normalization/render or the initial disclosure DOM budget on the 300-task payload.",
            )
        )
        metrics.append(
            make_metric(
                "documents_view_render_300_tasks",
                "Documents view render on 300-task fixture < 200 ms",
                category="frontend-view",
                samples_ms=documents_samples,
                threshold_ms=AGENTS_DOCUMENTS_RENDER_BUDGET_MS,
                methodology=(
                    "Node fake-DOM buildDocumentsViewModel + buildDocumentViewModel + renderDocumentsView over "
                    "live /documents list and selected document payload from 300-task fixture"
                ),
                details={
                    "payload_bytes": payload_details.get("documents_payload_bytes"),
                    "document_content_bytes": payload_details.get("document_content_bytes"),
                    "selected_doc_id": documents_section.get("selected_doc_id"),
                    "document_count": documents_section.get("document_count"),
                    "dom_nodes": documents_section.get("dom_nodes"),
                    "samples": documents_samples,
                    "node_version": node_version,
                    "quick": quick,
                },
                validation_errors=["no documents render samples"] if not documents_samples else [],
                mitigation="Profile document list + reader render on 300-task fixture.",
            )
        )
    else:
        error = views_section.get("error") if isinstance(views_section, Mapping) else "missing section"
        for metric_id in ("agents_view_render_300_tasks", "documents_view_render_300_tasks"):
            metrics.append(
                make_metric(
                    metric_id,
                    "Phase 2 view render < 200 ms on 300-task fixture",
                    category="frontend-view",
                    samples_ms=[],
                    threshold_ms=AGENTS_DOCUMENTS_RENDER_BUDGET_MS,
                    methodology="Node views harness",
                    validation_errors=[f"Node views harness failed: {error}"],
                    mitigation="Fix Node harness/runtime and rerun benchmark.",
                )
            )

    polling_section = sections.get("sse_polling")
    if isinstance(polling_section, Mapping) and "error" not in polling_section:
        polling_samples = [float(v) for v in polling_section.get("samples_ms", [])]
        polling_interval = polling_section.get("configured_poll_interval_ms")
        harness_interval = polling_section.get("harness_poll_interval_ms")
        polling_failures: list[str] = []
        if not polling_section.get("revision_found"):
            polling_failures.append("polling fallback did not resolve revision")
        if not polling_samples:
            polling_failures.append("no polling fallback samples")
        if not isinstance(polling_interval, (int, float)) or polling_interval <= 0:
            polling_failures.append(f"configured polling interval invalid: {polling_interval!r}")
        if polling_interval != harness_interval:
            polling_failures.append(
                f"configured polling interval {polling_interval!r} != harness option {harness_interval!r}"
            )
        if polling_section.get("poll_interval_option") != "pollIntervalMs":
            polling_failures.append(
                f"polling interval option {polling_section.get('poll_interval_option')!r} != 'pollIntervalMs'"
            )
        if polling_section.get("default_poll_interval_ms") != polling_interval:
            polling_failures.append(
                f"default polling interval {polling_section.get('default_poll_interval_ms')!r} != configured {polling_interval!r}"
            )
        metrics.append(
            make_metric(
                "sse_polling_fallback_refresh",
                "SSE polling fallback per refresh < 250 ms",
                category="frontend-sse",
                samples_ms=polling_samples,
                threshold_ms=SSE_POLLING_FALLBACK_BUDGET_MS,
                methodology=(
                    "Node sse-client createSseClient({EventSource:null, pollIntervalMs: DEFAULT_POLL_INTERVAL_MS}) "
                    "polling fallback pollNow() against live loopback server; each sample fetches and parses GET /api/projects "
                    "client-side; configured interval matches the actual harness option"
                ),
                details={
                    "poll_path": polling_section.get("poll_path"),
                    "configured_poll_interval_ms": polling_interval,
                    "harness_poll_interval_ms": harness_interval,
                    "default_poll_interval_ms": polling_section.get("default_poll_interval_ms"),
                    "poll_interval_option": polling_section.get("poll_interval_option"),
                    "revision_found": polling_section.get("revision_found"),
                    "samples": polling_samples,
                    "node_version": node_version,
                    "quick": quick,
                },
                validation_errors=polling_failures,
                mitigation="Inspect sse-client polling fallback fetch/parse path; keep /api/projects lightweight.",
            )
        )
    else:
        error = polling_section.get("error") if isinstance(polling_section, Mapping) else "missing section"
        metrics.append(
            make_metric(
                "sse_polling_fallback_refresh",
                "SSE polling fallback per refresh < 250 ms",
                category="frontend-sse",
                samples_ms=[],
                threshold_ms=SSE_POLLING_FALLBACK_BUDGET_MS,
                methodology="Node sse-client polling fallback harness",
                validation_errors=[f"Node SSE polling harness failed: {error}"],
                mitigation="Fix Node harness/runtime and rerun benchmark.",
            )
        )
    return metrics


def run_node_harness(
    *,
    repo_root: Path,
    base_url: str,
    data_dir: Path,
    node_path: str | None,
    timeout: float = 90.0,
) -> tuple[dict[str, Any] | None, str | None]:
    if not node_path:
        return None, "Node.js not found on PATH (preflight Q-001); frontend render metrics unverified."
    script = data_dir / "node_harness.mjs"
    script.write_text(NODE_HARNESS, encoding="utf-8")
    try:
        proc = subprocess.run(
            [node_path, str(script), str(repo_root), base_url, str(data_dir)],
            cwd=str(data_dir),
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"Node harness could not run: {type(exc).__name__}: {exc}"
    if proc.returncode != 0:
        tail = (proc.stderr or "").strip().splitlines()[-3:]
        return None, f"Node harness exited {proc.returncode}: {' | '.join(tail)}"
    try:
        report = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return None, f"Node harness output was not JSON: {exc}"
    if not isinstance(report, dict):
        return None, "Node harness output was not a JSON object"
    return report, None


# --------------------------------------------------------------------------- benchmark driver


def sample_configuration(quick: bool = False) -> dict[str, int]:
    """Sample/warmup plan; default mode uses >=20 samples for every budget metric.

    ``--quick`` is a separate bounded validation mode for unit tests and never
    claims acceptance evidence. Default mode raises frontend/polling sample
    counts to 20 per metric (Markdown per adversarial pattern, activity
    iterations, agent/document views and SSE polling fallback).
    """
    return {
        "http_samples": 4 if quick else 20,
        "http_warmup": 1 if quick else 3,
        "node_samples": 2 if quick else 20,
        "markdown_64k_samples_per_pattern": 2 if quick else 20,
        "markdown_near_samples_per_pattern": 1 if quick else 20,
        "activity_iterations": 1 if quick else 20,
        "view_iterations": 2 if quick else 20,
        "view_warmups": 1 if quick else 2,
        "poll_samples": 2 if quick else 20,
        "sse_mutations": 1 if quick else 5,
        "sse_subscribers": 4,
        "sse_poll_interval_seconds": 0.2 if quick else SSE_POLL_INTERVAL_SECONDS,
        "sse_observation_window_seconds": 0.7 if quick else 2.2,
    }


def run_benchmark(
    *,
    quick: bool = False,
    samples_arg: int | None = None,
    temp_base: Path | None = None,
) -> dict[str, Any]:
    started_all = time.perf_counter()
    plan = sample_configuration(quick)
    samples = int(samples_arg) if samples_arg is not None else plan["http_samples"]
    if samples < 1:
        raise ValueError("--samples must be >= 1")
    warmup = plan["http_warmup"]
    concurrency = 2
    node_samples = plan["node_samples"]
    markdown_near_samples = plan["markdown_near_samples_per_pattern"]
    activity_iterations = plan["activity_iterations"]
    view_iterations = plan["view_iterations"]
    view_warmups = plan["view_warmups"]
    poll_samples = plan["poll_samples"]
    sse_mutations = plan["sse_mutations"]
    sse_subscribers = plan["sse_subscribers"]
    sse_poll_interval = plan["sse_poll_interval_seconds"]
    sse_observation_window = plan["sse_observation_window_seconds"]

    preflight_report = preflight.collect_preflight()
    node_info = preflight_report.get("node", {})
    node_available = bool(node_info.get("available"))
    node_path = shutil.which("node") if node_available else None

    if temp_base is not None:
        resolved_temp_base = Path(temp_base).resolve()
        if resolved_temp_base == REPO_ROOT or resolved_temp_base.is_relative_to(REPO_ROOT):
            raise ValueError("--temp-base must be outside the repository")
        resolved_temp_base.mkdir(parents=True, exist_ok=True)
    else:
        resolved_temp_base = Path("/tmp/opencode") if Path("/tmp/opencode").is_dir() else None
    temp_dir = tempfile.TemporaryDirectory(prefix="phase2-perf-", dir=resolved_temp_base)
    root_20 = Path(temp_dir.name) / "twenty"
    root_large = Path(temp_dir.name) / "large"
    node_data_dir = Path(temp_dir.name) / "node-data"
    root_20.mkdir(parents=True, exist_ok=True)
    root_large.mkdir(parents=True, exist_ok=True)
    node_data_dir.mkdir(parents=True, exist_ok=True)

    metrics: list[dict[str, Any]] = []
    try:
        fixture_build_started = time.perf_counter()
        fixtures.build_twenty_projects_root(root_20)
        twenty_build_ms = round((time.perf_counter() - fixture_build_started) * 1000.0, 3)
        large_build_started = time.perf_counter()
        fixtures.build_large_root(root_large)
        large_build_ms = round((time.perf_counter() - large_build_started) * 1000.0, 3)
        static_root = _write_static_root(root_20)

        validate_20 = run_copied_orchctl(root_20, LARGE_PROJECT_ID, "validate")
        validate_large = run_copied_orchctl(root_large, LARGE_PROJECT_ID, "validate")

        fixture_20_summary = summarize_fixture_root(
            root_20, "twenty_projects", large_project_id=LARGE_PROJECT_ID
        )
        fixture_20_summary["build_ms"] = twenty_build_ms
        fixture_20_summary["orchctl_validate"] = validate_20
        fixture_large_summary = summarize_fixture_root(
            root_large, "large", large_project_id=LARGE_PROJECT_ID
        )
        fixture_large_summary["build_ms"] = large_build_ms
        fixture_large_summary["orchctl_validate"] = validate_large

        # ---- 20-project server: main HTTP endpoints, static/ETag, Node harness
        clock_20 = MutableClock()
        config_20 = DashboardConfig(
            data_root=root_20,
            static_root=static_root,
            clock=clock_20,
            port=0,
        )
        runner_20 = CountingRunner()
        adapter_20 = orchctl_adapter.OrchctlAdapter(
            config_20,
            runner=runner_20,
            clock=clock_20,
        )
        payload_details: dict[str, Any] = {}
        node_report: dict[str, Any] | None = None
        node_error: str | None = None
        with ServerHarness(config_20, adapter=adapter_20) as handle_20:
            port_20 = handle_20.port
            metrics.append(
                _metric_projects(
                    port_20,
                    fixture_20_summary["project_count"],
                    samples=samples,
                    warmup=warmup,
                    concurrency=concurrency,
                )
            )
            metrics.append(
                _metric_project_detail(
                    port_20,
                    LARGE_PROJECT_ID,
                    samples=samples,
                    warmup=warmup,
                    concurrency=concurrency,
                    adapter=adapter_20,
                )
            )
            metrics.append(
                _metric_activity(
                    port_20,
                    LARGE_PROJECT_ID,
                    100,
                    samples=samples,
                    warmup=warmup,
                    concurrency=concurrency,
                    adapter=adapter_20,
                )
            )
            metrics.append(
                _metric_activity(
                    port_20,
                    LARGE_PROJECT_ID,
                    500,
                    samples=samples,
                    warmup=warmup,
                    concurrency=concurrency,
                    adapter=adapter_20,
                )
            )
            health_20_metric, _ = _metric_server_health(
                port_20,
                label="20_projects",
                expected_project_count=fixture_20_summary["project_count"],
                samples=samples,
                warmup=warmup,
                concurrency=concurrency,
            )
            metrics.append(health_20_metric)
            metrics.extend(
                _metric_static_etag(
                    port_20,
                    samples=samples,
                    warmup=warmup,
                    concurrency=concurrency,
                    static_root=static_root,
                )
            )

            # Fetch live payloads for Node view rendering on the 300-task project.
            agents_result, agents_envelope = request_json(
                port_20, f"/api/projects/{LARGE_PROJECT_ID}/agents"
            )
            documents_result, documents_envelope = request_json(
                port_20, f"/api/projects/{LARGE_PROJECT_ID}/documents"
            )
            agents_data = (
                agents_envelope.get("data")
                if isinstance(agents_envelope, dict) and agents_envelope.get("ok") is True
                else None
            )
            documents_data = (
                documents_envelope.get("data")
                if isinstance(documents_envelope, dict) and documents_envelope.get("ok") is True
                else None
            )
            document_id = "TASKS/T-001.md"
            if isinstance(documents_data, dict):
                doc_ids = [
                    entry.get("doc_id")
                    for entry in documents_data.get("documents", [])
                    if isinstance(entry, dict)
                ]
                if document_id not in doc_ids and doc_ids:
                    document_id = str(doc_ids[0])
            document_result, document_envelope = request_json(
                port_20,
                f"/api/projects/{LARGE_PROJECT_ID}/documents/{document_id}",
            )
            document_data = (
                document_envelope.get("data")
                if isinstance(document_envelope, dict) and document_envelope.get("ok") is True
                else None
            )
            payload_errors: list[str] = []
            if not isinstance(agents_data, dict):
                payload_errors.append("agents payload fetch failed")
            if not isinstance(documents_data, dict):
                payload_errors.append("documents payload fetch failed")
            if not isinstance(document_data, dict):
                payload_errors.append("document detail payload fetch failed")
            payload_details = {
                "agents_payload_bytes": len(agents_result.body),
                "documents_payload_bytes": len(documents_result.body),
                "document_content_bytes": len(document_result.body),
                "document_id": document_id,
                "fetch_errors": payload_errors,
            }
            if not payload_errors:
                (node_data_dir / "agents.json").write_text(
                    json.dumps(agents_data, ensure_ascii=False), encoding="utf-8"
                )
                (node_data_dir / "documents.json").write_text(
                    json.dumps(documents_data, ensure_ascii=False), encoding="utf-8"
                )
                (node_data_dir / "document_detail.json").write_text(
                    json.dumps(document_data, ensure_ascii=False), encoding="utf-8"
                )
                runtime_config = {
                    "markdown_samples": node_samples,
                    "markdown_near_samples": markdown_near_samples,
                    "activity_iterations": activity_iterations,
                    "view_iterations": view_iterations,
                    "view_warmups": view_warmups,
                    "poll_samples": poll_samples,
                    "poll_project_id": LARGE_PROJECT_ID,
                    "document_id": document_id,
                    "agents_payload_bytes": len(agents_result.body),
                    "documents_payload_bytes": len(documents_result.body),
                    "document_content_bytes": len(document_result.body),
                }
                (node_data_dir / "runtime.json").write_text(
                    json.dumps(runtime_config, ensure_ascii=False), encoding="utf-8"
                )
                if node_available and node_path:
                    node_report, node_error = run_node_harness(
                        repo_root=REPO_ROOT,
                        base_url=f"http://127.0.0.1:{port_20}",
                        data_dir=node_data_dir,
                        node_path=node_path,
                        timeout=30.0 if quick else 90.0,
                    )
                else:
                    node_error = (
                        "Node.js runtime unavailable (preflight Q-001); frontend render metrics unverified."
                    )
            else:
                node_error = "; ".join(payload_errors)

            metrics.extend(
                _measure_health_fixture(
                    handle_20,
                    label="20_projects",
                    project_id=LARGE_PROJECT_ID,
                    clock=clock_20,
                    runner=runner_20,
                    samples=samples,
                    warmup=warmup,
                    concurrency=concurrency,
                    extra_projects=["project-01", "project-02"],
                )
            )

        # ---- large-only fixture: /api/health p95 and health cold/warm/debounce
        clock_large = MutableClock()
        config_large = DashboardConfig(
            data_root=root_large,
            static_root=static_root,
            clock=clock_large,
            port=0,
        )
        runner_large = CountingRunner()
        adapter_large = orchctl_adapter.OrchctlAdapter(
            config_large,
            runner=runner_large,
            clock=clock_large,
        )
        with ServerHarness(config_large, adapter=adapter_large) as handle_large:
            health_large_metric, _ = _metric_server_health(
                handle_large.port,
                label="large_fixture",
                expected_project_count=fixture_large_summary["project_count"],
                samples=samples,
                warmup=warmup,
                concurrency=concurrency,
            )
            metrics.append(health_large_metric)
            metrics.extend(
                _measure_health_fixture(
                    handle_large,
                    label="large_fixture",
                    project_id=LARGE_PROJECT_ID,
                    clock=clock_large,
                    runner=runner_large,
                    samples=samples,
                    warmup=warmup,
                    concurrency=concurrency,
                )
            )

        # ---- SSE propagation/shared poller on large fixture
        metrics.extend(
            measure_sse(
                root_large,
                LARGE_PROJECT_ID,
                static_root=static_root,
                mutations=sse_mutations,
                subscribers=sse_subscribers,
                poll_interval=sse_poll_interval,
                observation_window=sse_observation_window,
            )
        )

        metrics.extend(
            _node_metrics_from_report(
                node_report,
                node_error=node_error,
                node_available=node_available,
                payload_details=payload_details,
                quick=quick,
            )
        )
        if node_report is not None:
            for metric in metrics:
                if metric["category"].startswith("frontend-"):
                    metric["details"].setdefault(
                        "node_version", node_report.get("node_version")
                    )

        fixture_20_summary.pop("projects", None)
        fixture_large_summary.pop("projects", None)
        misses = [metric["id"] for metric in metrics if metric["status"] == "miss"]
        unverified = [metric["id"] for metric in metrics if metric["status"] == "unverified"]
        passed = [metric["id"] for metric in metrics if metric["status"] == "pass"]
        overall_status = (
            "pass" if not misses and not unverified else ("miss" if misses else "unverified_present")
        )
        total_elapsed_ms = round((time.perf_counter() - started_all) * 1000.0, 3)
        report = {
            "schema_version": 1,
            "tool": "phase2-perf-bench",
            "mode": "quick" if quick else "default",
            "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "summary": {
                "status": overall_status,
                "metrics_total": len(metrics),
                "metrics_passed": len(passed),
                "metrics_missed": len(misses),
                "metrics_unverified": len(unverified),
                "passed_ids": passed,
                "missed_ids": misses,
                "unverified_ids": unverified,
                "total_runtime_ms": total_elapsed_ms,
            },
            "commands": {
                "canonical": "PYTHONDONTWRITEBYTECODE=1 python3 -B dashboard/tests/phase2_perf_bench.py --json",
                "quick_validation": "PYTHONDONTWRITEBYTECODE=1 python3 -B dashboard/tests/phase2_perf_bench.py --json --quick",
                "invoked_argv": sys.argv,
            },
            "environment": {
                "python": preflight_report.get("python"),
                "platform": {
                    "system": platform.system(),
                    "release": platform.release(),
                    "machine": platform.machine(),
                    "processor": platform.processor(),
                    "cpu_count": os.cpu_count(),
                },
                "node": preflight_report.get("node"),
                "browser": {
                    "found": preflight_report.get("browser", {}).get("found"),
                    "available_any": preflight_report.get("browser", {}).get("available_any"),
                },
                "a11y": {
                    "found": preflight_report.get("a11y", {}).get("found"),
                    "available_any": preflight_report.get("a11y", {}).get("available_any"),
                },
                "preflight_questions": {
                    key: {
                        "status": value.get("status"),
                        "resolution": value.get("resolution"),
                    }
                    for key, value in preflight_report.get("questions", {}).items()
                    if key in ("Q-001", "Q-002", "Q-004")
                },
                "temp_root_base": str(resolved_temp_base) if resolved_temp_base else "system-temp",
            },
            "methodology": {
                "fixture_builder": "dashboard.tests.fixtures T-006 builders in temp roots (validated with copied real orchctl.py)",
                "warmup_requests_per_http_metric": warmup,
                "measured_requests_per_http_metric": samples,
                "http_concurrency_clients": concurrency,
                "http_timing_clock": "time.perf_counter around loopback http.client request + response read; client-side JSON validation excluded from latency",
                "percentile_method": "nearest-rank index ceil(p/100*n)-1",
                "body_bytes": "exact HTTP Content-Length/body byte length of canonical response",
                "sse": {
                    "subscribers": sse_subscribers,
                    "poll_interval_seconds": sse_poll_interval,
                    "observation_window_seconds": sse_observation_window,
                    "mutations": sse_mutations,
                    "mutation_command": "copied orchestration/orchctl.py failure-add --reason ...",
                    "propagation_start": "time.monotonic() immediately after orchctl completion",
                },
                "frontend": {
                    "node_available": node_available,
                    "node_version": (node_report or {}).get("node_version"),
                    "node_samples": node_samples,
                    "markdown_64k_samples_per_pattern": node_samples,
                    "markdown_near_samples": markdown_near_samples,
                    "markdown_near_samples_per_pattern": markdown_near_samples,
                    "activity_iterations": activity_iterations,
                    "view_iterations": view_iterations,
                    "view_warmups": view_warmups,
                    "poll_samples": poll_samples,
                    "sample_plan": plan,
                    "method": "temporary Node harness importing dashboard/static/js ES modules with deterministic fake DOM; no real browser layout measurement (honest tooling limitation); default mode uses >=20 samples per frontend/polling metric",
                },
                "quick": quick,
            },
            "fixtures": {
                "twenty_projects": fixture_20_summary,
                "large": fixture_large_summary,
                "node_payloads": payload_details,
            },
            "results": metrics,
            "limitations": [
                "Frontend timings use Node fake DOM, not real browser layout/paint; headless browser/accessibility tools were absent per preflight Q-002.",
                "If a metric is marked unverified, no pass is claimed for it; see metric limitation.",
            ],
            "quick_mode": quick,
        }
        return report
    finally:
        temp_dir.cleanup()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Phase 2 dashboard performance benchmark")
    parser.add_argument(
        "--json",
        action="store_true",
        help="emit JSON report to stdout (always emitted; flag accepted for canonical invocation)",
    )
    parser.add_argument(
        "--quick",
        action="store_true",
        help="bounded validation mode with fewer samples/iterations (not acceptance evidence)",
    )
    parser.add_argument(
        "--samples",
        type=int,
        default=None,
        help="measured HTTP request samples per endpoint (default 20; quick default 4)",
    )
    parser.add_argument(
        "--temp-base",
        default=None,
        help="optional isolated parent directory outside the repository for benchmark temp roots",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        report = run_benchmark(
            quick=args.quick,
            samples_arg=args.samples,
            temp_base=Path(args.temp_base) if args.temp_base else None,
        )
    except Exception as exc:  # noqa: BLE001 - CLI reports structured failure
        payload = {
            "schema_version": 1,
            "tool": "phase2-perf-bench",
            "status": "error",
            "error": f"{type(exc).__name__}: {exc}",
        }
        sys.stdout.write(json.dumps(payload, sort_keys=True, ensure_ascii=False) + "\n")
        return 1
    sys.stdout.write(json.dumps(report, sort_keys=True, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
