#!/usr/bin/env python3
"""Dashboard full performance benchmark (Phase 2 + Phase 3, T-030, stdlib only).

Prints one JSON report to stdout and writes only inside temporary roots (the
fixture roots, the copied static root and temporary Node harness scripts).  It
never modifies repository files, evidence files, state or bytecode.

Canonical invocation (full default-mode evidence)::

    PYTHONDONTWRITEBYTECODE=1 python3 -B dashboard/tests/perf_bench.py --json

Bounded quick validation mode used by tests::

    PYTHONDONTWRITEBYTECODE=1 python3 -B dashboard/tests/perf_bench.py --json --quick

Measurement scope
-----------------
* T-006 20-project fixture (includes the validated 300-task/20-wave/2000-event
  project) and a separate validated large (300/20/2000) fixture.
* Retained Phase 2 budgets: ``/api/projects`` p95 < 250 ms, project detail
  p95 < 300 ms, activity limit=100/500 latency and body ceilings on 2000 events,
  ``/api/health`` p95 < 50 ms (20-project + large, instrumentation proving no
  eager state.json content reads), project health cold/warm latency and spawn
  counts under semaphore max 2/debounce, static asset and JSON ETag overhead,
  SSE state-change propagation and shared poller read counts, SSE polling
  fallback per refresh, Markdown adversarial 64 KiB/near-1 MiB parse+render,
  capped 2000-event activity view initial/refresh/load-more/retained/DOM caps,
  and bounded agents/documents view renders on the 300-task fixture.
* Phase 3 budgets: ``/workflow`` p95 < 500 ms and body <= 1 MiB on the validated
  300-task/20-wave fixture; task detail body <= 128 KiB; pure workflow layout
  p95 < 150 ms; integrated DOM/SVG render p95 < 3 s with graph DOM <= 1200 and
  task+wave table DOM <= 3000; filter transform p95 < 50 ms and integrated
  filter/UI update p95 < 100 ms on 300 tasks; collapsed/expanded/progressive
  render modes via the owned ``measure_layout.mjs`` Node harness and the
  restricted ``perf_harness.html`` browser harness.
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import json
import os
import platform
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dashboard import config as dashboard_config  # noqa: E402
from dashboard import http as http_module  # noqa: E402
from dashboard import orchctl_adapter  # noqa: E402
from dashboard.config import (  # noqa: E402
    ACTIVITY_BODY_BUDGET_BYTES,
    ACTIVITY_P95_BUDGET_MS,
    FILTER_TRANSFORM_BUDGET_MS,
    FILTER_UI_UPDATE_BUDGET_MS,
    INITIAL_RENDER_300_NODES_BUDGET_MS,
    LAYOUT_300_NODES_BUDGET_MS,
    ORCHCTL_DEBOUNCE_SECONDS,
    ORCHCTL_SEMAPHORE_MAX,
    PROJECT_DETAIL_P95_BUDGET_MS,
    PROJECTS_P95_BUDGET_MS,
    SSE_CHANGE_PROPAGATION_BUDGET_MS,
    SSE_POLL_INTERVAL_SECONDS,
    TASK_DETAIL_MAX_PAYLOAD_BYTES,
    WORKFLOW_MAX_PAYLOAD_BYTES,
    WORKFLOW_P95_BUDGET_MS,
    DashboardConfig,
)
from dashboard.tests import fixtures, phase2_perf_bench as phase2, preflight  # noqa: E402
from dashboard.tests.phase2_perf_bench import (  # noqa: E402
    ACTIVITY_MAX_RENDERED_EVENTS,
    ACTIVITY_MAX_RETAINED_EVENTS,
    ACTIVITY_VIEW_INITIAL_BUDGET_MS,
    ACTIVITY_VIEW_REFRESH_BUDGET_MS,
    AGENTS_DOCUMENTS_RENDER_BUDGET_MS,
    HEALTH_ENDPOINT_BUDGET_MS,
    MARKDOWN_64K_BUDGET_MS,
    MARKDOWN_NEAR_1M_BUDGET_MS,
    SSE_POLLING_FALLBACK_BUDGET_MS,
    MutableClock,
    ServerHarness,
    _envelope_errors,
    _instrument_health_project_count,
    _measure_health_fixture,
    _metric_activity,
    _metric_project_detail,
    _metric_projects,
    _metric_server_health,
    _metric_static_etag,
    _node_metrics_from_report,
    _write_static_root,
    compute_stats,
    make_metric,
    make_unverified_metric,
    measure_sse,
    request_json,
    run_copied_orchctl,
    sample_http,
    summarize_fixture_root,
)

FIXED_NOW = datetime(2026, 12, 30, 12, 5, 0, tzinfo=timezone.utc)
LARGE_PROJECT_ID = fixtures.LARGE_PROJECT_ID
WORKFLOW_TASKS = 300
WORKFLOW_WAVES = 20
TASK_DETAIL_BENCH_TASK = "T-001"
GRAPH_DOM_ELEMENT_CAP = 1200
TABLE_DOM_ELEMENT_CAP = 3000
LONG_OBJECTIVE_CHARS_PER_TASK = 400
LONG_OBJECTIVE_P95_BUDGET_MS = WORKFLOW_P95_BUDGET_MS
FILTER_QUERY = "Common objective"
FILTER_QUERY_ALT = "Unique beta objective marker"

PHASE3_NODE_METRIC_IDS = (
    "filter_transform_300_tasks",
    "filter_ui_update_300_tasks",
    "workflow_view_render_300_tasks",
)
PHASE3_LAYOUT_METRIC_IDS = (
    "workflow_layout_300_nodes",
    "workflow_integrated_render_300_tasks",
    "workflow_dom_caps_and_modes",
)

# Extra Node harness section appended to the phase-2 frontend harness.  It
# imports the real views/dag modules and measures Phase 3 filter transform,
# mounted workflow view render (incl. windowed table DOM) and integrated
# filter/UI update on the live 300-task/20-wave workflow payload.
WORKFLOW_VIEW_NODE_SECTION = r'''
await captureSection("workflow_view", async () => {
  const workflowView = await importRepo("dashboard/static/js/views/workflow.mjs");
  const dagModel = await importRepo("dashboard/static/js/dag-model.mjs");
  const filtersModule = await importRepo("dashboard/static/js/filters.mjs");
  const workflowData = JSON.parse(fs.readFileSync(path.join(dataDir, "workflow.json"), "utf8"));
  const reviewsData = JSON.parse(fs.readFileSync(path.join(dataDir, "reviews.json"), "utf8"));
  const query = typeof runtime.filter_query === "string" && runtime.filter_query
    ? runtime.filter_query
    : "Common objective";
  const queryAlt = typeof runtime.filter_query_alt === "string" && runtime.filter_query_alt
    ? runtime.filter_query_alt
    : "Unique beta objective marker";
  const filterWarmups = Number.isInteger(runtime.filter_warmups) && runtime.filter_warmups >= 0
    ? runtime.filter_warmups
    : 2;
  if (query === queryAlt) {
    throw new Error("selective filter queries must differ");
  }
  if (!Array.isArray(workflowData.nodes) || workflowData.nodes.length !== 300) {
    throw new Error(`workflow fixture node count ${workflowData.nodes ? workflowData.nodes.length : "missing"} != 300`);
  }
  if (!Array.isArray(workflowData.waves) || workflowData.waves.length !== 20) {
    throw new Error(`workflow fixture wave count ${workflowData.waves ? workflowData.waves.length : "missing"} != 20`);
  }

  // Deterministic objective-only selective workload cloned in memory from the
  // live 300-task /workflow payload. The following marker partition makes
  // query A match 150 tasks, query B match 60 tasks and the remaining 90 match
  // neither; both alternating states are materially < 300 and differ.
  const augmentedWorkflowData = {
    ...workflowData,
    nodes: workflowData.nodes.map((node, index) => {
      let objective;
      if (index < 150) {
        objective = `${query} for ${node.id}`;
      } else if (index < 210) {
        objective = `${queryAlt} for ${node.id}`;
      } else {
        objective = `Other objective for ${node.id}`;
      }
      return { ...node, objective };
    }),
  };
  const model = dagModel.buildDagModel(augmentedWorkflowData);
  if (!model || !Array.isArray(model.nodes)) {
    throw new Error("buildDagModel did not produce nodes for workflow payload");
  }

  // Pure filter transform (no DOM): documented warmup then alternating
  // selective objective-only queries with different matched counts.
  for (let i = 0; i < filterWarmups; i += 1) {
    filtersModule.filterWorkflow(model, { query: i % 2 === 0 ? query : queryAlt });
  }
  const transformSamples = [];
  const transformMatched = [];
  for (let i = 0; i < runtime.filter_transform_samples; i += 1) {
    const value = i % 2 === 0 ? query : queryAlt;
    const started = nowMs();
    const result = filtersModule.filterWorkflow(model, { query: value });
    transformSamples.push(roundMs(nowMs() - started));
    if (!result || typeof result.matchedCount !== "number") {
      throw new Error("filterWorkflow result missing matchedCount");
    }
    transformMatched.push(result.matchedCount);
  }
  const transformMatchedObserved = Array.from(new Set(transformMatched)).sort((a, b) => a - b);
  if (transformMatchedObserved.length < 2) {
    throw new Error(`filter transform matchedCount did not alternate between distinct values: ${JSON.stringify(transformMatchedObserved)}`);
  }
  if (transformMatchedObserved.some((count) => typeof count !== "number" || count <= 0 || count >= model.nodes.length)) {
    throw new Error(`filter transform matchedCount must be positive and < total: ${JSON.stringify(transformMatchedObserved)}`);
  }
  const lastTransformMatched = transformMatched.length ? transformMatched[transformMatched.length - 1] : null;

  const revision = `sha256:${"a".repeat(64)}`;
  const projectId = workflowData && typeof workflowData.project_id === "string"
    ? workflowData.project_id
    : runtime.poll_project_id;

  function makeContext() {
    const stored = {};
    const stats = { viewStateUpdates: 0 };
    const doc = createFakeDocument();
    const container = doc.createElement("div");
    doc.body.appendChild(container);
    const context = {
      projectId,
      revision,
      document: doc,
      apiGetEnvelope: async (requestPath) => {
        const text = String(requestPath);
        if (text.endsWith("/workflow")) {
          return {
            ok: true,
            data: augmentedWorkflowData,
            error: null,
            generated_at: "2026-12-30T12:05:00+00:00",
            revision,
            status: 200,
          };
        }
        if (text.endsWith("/reviews")) {
          return {
            ok: true,
            data: reviewsData,
            error: null,
            generated_at: "2026-12-30T12:05:00+00:00",
            revision,
            status: 200,
          };
        }
        throw new Error(`Unexpected workflow view path: ${requestPath}`);
      },
      apiGet: async () => {
        throw new Error("task detail requests are not part of the performance harness");
      },
      loadStylesheet: () => Promise.resolve(null),
      getViewState: () => stored,
      updateViewState: (patch) => {
        stats.viewStateUpdates += 1;
        if (patch && typeof patch === "object") {
          Object.assign(stored, patch);
        }
      },
      announce: () => true,
      viewportSize: { width: 1280, height: 800 },
      reducedMotion: true,
      coalesceFilterInput: false,
      coalesceFilterSelects: false,
    };
    return { doc, container, context, stats };
  }

  function summarizeDom(handle) {
    const dom = handle.getDomStats();
    const renderStats = handle.getRenderStats();
    return {
      graphDomElements: dom.graphDomElements,
      graphStatsDomElements: dom.graphStatsDomElements,
      tableHostElements: dom.table.tableHostElements,
      taskTableElements: dom.table.taskTableElements,
      waveTableElements: dom.table.waveTableElements,
      tableElementsTotal: dom.table.tableElementsTotal,
      taskWindowRows: dom.table.taskWindowRows,
      waveWindowRows: dom.table.waveWindowRows,
      totalTaskRows: dom.table.totalTaskRows,
      totalWaveRows: dom.table.totalWaveRows,
      fullViewDomElements: dom.fullViewDomElements,
      caps: dom.caps,
      renderMode: renderStats ? renderStats.renderMode : null,
      nodeCount: renderStats ? renderStats.nodeCount : null,
      edgeCount: renderStats ? renderStats.edgeCount : null,
      laneCount: renderStats ? renderStats.laneCount : null,
      graphRenderCount: dom.graphRenderCount,
      tableUpdateCount: dom.tableUpdateCount,
    };
  }

  // View warmup mounts (not measured), then measured fresh mount per sample.
  for (let i = 0; i < runtime.workflow_view_warmups; i += 1) {
    const { context, container } = makeContext();
    const warmupHandle = await workflowView.mount(container, context);
    warmupHandle.unmount();
  }
  const viewSamples = [];
  const viewDomSamples = [];
  for (let i = 0; i < runtime.workflow_view_iterations; i += 1) {
    const { context, container } = makeContext();
    const started = nowMs();
    const handle = await workflowView.mount(container, context);
    viewSamples.push(roundMs(nowMs() - started));
    viewDomSamples.push(summarizeDom(handle));
    handle.unmount();
  }

  // Integrated filter UI update samples on one mounted 300-task view.
  // Warmup updates alternate both selective states (ending on query B so the
  // first measured query A is guaranteed to change state), then every measured
  // update must rebuild graph + windowed tables + persistence.
  const {
    context: updateContext,
    container: updateContainer,
    stats: updateStats,
  } = makeContext();
  const updateHandle = await workflowView.mount(updateContainer, updateContext);
  const updateSamples = [];
  const updateDetails = [];
  let updateBaseline = null;
  try {
    for (let i = 0; i < filterWarmups; i += 1) {
      const value = i % 2 === 0 ? query : queryAlt;
      const warmupResult = updateHandle.applyNowFilters({ key: "query", value });
      if (!warmupResult || warmupResult.ok !== true) {
        throw new Error(`filter UI warmup failed: ${warmupResult ? warmupResult.reason || "unknown" : "null"}`);
      }
    }
    const baselineDom = updateHandle.getDomStats();
    updateBaseline = {
      graphRenderCount: baselineDom.graphRenderCount,
      tableUpdateCount: baselineDom.tableUpdateCount,
      viewStateUpdates: updateStats.viewStateUpdates,
    };
    for (let i = 0; i < runtime.filter_ui_iterations; i += 1) {
      const value = i % 2 === 0 ? query : queryAlt;
      const started = nowMs();
      const result = updateHandle.applyNowFilters({ key: "query", value });
      const elapsed = roundMs(nowMs() - started);
      if (!result || result.ok !== true) {
        throw new Error(`filter UI applyNowFilters failed: ${result ? result.reason || "unknown" : "null"}`);
      }
      const dom = summarizeDom(updateHandle);
      const currentState = updateHandle.getState();
      const lastUpdate = currentState && currentState.lastIntegratedUpdate
        ? currentState.lastIntegratedUpdate
        : null;
      updateSamples.push(elapsed);
      updateDetails.push({
        index: i,
        value,
        matchedCount: result.result ? result.result.matchedCount : null,
        durationMs: elapsed,
        viewStateUpdates: updateStats.viewStateUpdates,
        graphRendered: lastUpdate ? Boolean(lastUpdate.graphRendered) : false,
        tableUpdated: lastUpdate ? Boolean(lastUpdate.tableUpdated) : false,
        integratedUpdateMs:
          lastUpdate && typeof lastUpdate.durationMs === "number"
            ? roundMs(lastUpdate.durationMs)
            : null,
        ...dom,
      });
    }
  } finally {
    updateHandle.unmount();
  }
  if (updateDetails.length === 0) {
    throw new Error("no filter UI update samples recorded");
  }
  const updateMatchedObserved = Array.from(
    new Set(updateDetails.map((item) => item.matchedCount)),
  ).sort((a, b) => a - b);
  if (updateMatchedObserved.length < 2) {
    throw new Error(`filter UI update matchedCount did not alternate between distinct values: ${JSON.stringify(updateMatchedObserved)}`);
  }
  if (updateMatchedObserved.some((count) => typeof count !== "number" || count <= 0 || count >= model.nodes.length)) {
    throw new Error(`filter UI update matchedCount must be positive and < total: ${JSON.stringify(updateMatchedObserved)}`);
  }
  const updateNodeCountsObserved = Array.from(
    new Set(updateDetails.map((item) => item.nodeCount).filter((value) => value !== null && value !== undefined)),
  ).sort((a, b) => a - b);
  if (updateNodeCountsObserved.length < 2) {
    throw new Error(`filter UI update graph nodeCount did not change between states: ${JSON.stringify(updateNodeCountsObserved)}`);
  }
  const updateTableRowsObserved = Array.from(
    new Set(updateDetails.map((item) => item.totalTaskRows)),
  ).sort((a, b) => a - b);
  if (updateTableRowsObserved.length < 2) {
    throw new Error(`filter UI update table totalTaskRows did not change between states: ${JSON.stringify(updateTableRowsObserved)}`);
  }
  for (let i = 0; i < updateDetails.length; i += 1) {
    const detail = updateDetails[i];
    if (typeof detail.graphRenderCount !== "number" || detail.graphRenderCount <= updateBaseline.graphRenderCount) {
      throw new Error(`filter UI update ${i} graphRenderCount did not increment past baseline`);
    }
    if (typeof detail.tableUpdateCount !== "number" || detail.tableUpdateCount <= updateBaseline.tableUpdateCount) {
      throw new Error(`filter UI update ${i} tableUpdateCount did not increment past baseline`);
    }
    if (typeof detail.viewStateUpdates !== "number" || detail.viewStateUpdates <= updateBaseline.viewStateUpdates) {
      throw new Error(`filter UI update ${i} viewStateUpdates did not increment past baseline`);
    }
    if (detail.graphRendered !== true) {
      throw new Error(`filter UI update ${i} did not render the graph`);
    }
    if (detail.tableUpdated !== true) {
      throw new Error(`filter UI update ${i} did not update the task/wave tables`);
    }
    if (!(detail.graphDomElements > 0) || !(detail.tableElementsTotal > 0)) {
      throw new Error(`filter UI update ${i} did not record positive DOM counts`);
    }
    if (i > 0) {
      const previous = updateDetails[i - 1];
      if (detail.matchedCount === previous.matchedCount) {
        throw new Error(`filter UI update ${i} matchedCount repeated ${detail.matchedCount}`);
      }
      if (!(detail.graphRenderCount > previous.graphRenderCount)) {
        throw new Error(`filter UI update ${i} graphRenderCount did not increment`);
      }
      if (!(detail.tableUpdateCount > previous.tableUpdateCount)) {
        throw new Error(`filter UI update ${i} tableUpdateCount did not increment`);
      }
      if (!(detail.viewStateUpdates > previous.viewStateUpdates)) {
        throw new Error(`filter UI update ${i} viewStateUpdates did not increment`);
      }
    }
  }

  return {
    fixture: {
      project_id: projectId,
      task_count: workflowData.nodes.length,
      wave_count: workflowData.waves.length,
      edge_count: Array.isArray(workflowData.edges) ? workflowData.edges.length : null,
      model_node_count: model.nodes.length,
      objective_workload_partition: {
        query_a: query,
        query_a_tasks: 150,
        query_b: queryAlt,
        query_b_tasks: 60,
        other_tasks: 90,
      },
    },
    filter_transform: {
      samples_ms: transformSamples,
      query,
      query_alt: queryAlt,
      matched_counts: transformMatched,
      matched_counts_observed: transformMatchedObserved,
      last_matched_count: lastTransformMatched,
      model_node_count: model.nodes.length,
      warmup_updates: filterWarmups,
      method:
        "filterWorkflow pure transform on buildDagModel(live 300-task /workflow payload with deterministic objective-only markers) after 2 warmup calls, alternating two selective queries with different matched counts; no DOM",
    },
    view_render: {
      samples_ms: viewSamples,
      dom_samples: viewDomSamples,
      method: "views/workflow.mjs mount with deterministic fake DOM on live 300-task/20-wave /workflow payload; includes SVG graph, windowed accessible tables, filters, legends and reviews",
    },
    filter_ui_update: {
      samples_ms: updateSamples,
      details: updateDetails,
      baseline: updateBaseline,
      queries: { a: query, b: queryAlt },
      matched_counts_observed: updateMatchedObserved,
      node_counts_observed: updateNodeCountsObserved,
      total_task_rows_observed: updateTableRowsObserved,
      graph_dom_elements_observed: Array.from(
        new Set(updateDetails.map((item) => item.graphDomElements)),
      ).sort((a, b) => a - b),
      warmup_updates: filterWarmups,
      method:
        "mounted workflow view handle.applyNowFilters after documented alternating warmup; two selective objective-only queries (150 vs 60 matched of 300) force genuine bounded graph rebuild + windowed task/wave table rebuild + filter state + view-state persistence; every measured iteration records matchedCount, graphRenderCount, tableUpdateCount, viewStateUpdates, render mode, DOM counts",
    },
    node_version: process.version,
  };
});
'''

_PHASE2_NODE_OUTPUT_MARKER = "\nconst output = JSON.stringify(report);"
if _PHASE2_NODE_OUTPUT_MARKER not in phase2.NODE_HARNESS:
    raise RuntimeError("phase2 NODE_HARNESS output marker changed; update T-030 harness composer")
NODE_HARNESS = phase2.NODE_HARNESS.replace(
    _PHASE2_NODE_OUTPUT_MARKER,
    WORKFLOW_VIEW_NODE_SECTION + _PHASE2_NODE_OUTPUT_MARKER,
)


# --------------------------------------------------------------------------- Phase 3 HTTP metrics


def _metric_workflow(
    port: int,
    project_id: str,
    *,
    samples: int,
    warmup: int,
    concurrency: int,
    expected_tasks: int = WORKFLOW_TASKS,
    expected_waves: int = WORKFLOW_WAVES,
) -> dict[str, Any]:
    path = f"/api/projects/{project_id}/workflow"

    def validator(result: Any) -> tuple[list[str], dict[str, Any]]:
        try:
            parsed = json.loads(result.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return ["response body is not valid JSON"], {}
        errors = _envelope_errors(result, parsed)
        data = parsed.get("data") if isinstance(parsed, dict) else None
        if not isinstance(data, dict):
            errors.append("data is not an object")
            return errors, {}
        nodes = data.get("nodes")
        waves = data.get("waves")
        if not isinstance(nodes, list) or len(nodes) != expected_tasks:
            errors.append(
                f"workflow nodes length {len(nodes) if isinstance(nodes, list) else None} != {expected_tasks}"
            )
        if not isinstance(waves, list) or len(waves) != expected_waves:
            errors.append(
                f"workflow waves length {len(waves) if isinstance(waves, list) else None} != {expected_waves}"
            )
        if data.get("has_plan") is not True:
            errors.append(f"has_plan {data.get('has_plan')!r} is not true")
        wave_order = data.get("wave_order")
        if isinstance(wave_order, list) and len(wave_order) != expected_waves:
            errors.append(f"wave_order length {len(wave_order)} != {expected_waves}")
        return errors, {
            "task_count": len(nodes) if isinstance(nodes, list) else None,
            "wave_count": len(waves) if isinstance(waves, list) else None,
            "plan_status": data.get("plan_status"),
            "project_id": data.get("project_id"),
        }

    sampled = sample_http(
        port,
        path,
        samples=samples,
        warmup=warmup,
        concurrency=concurrency,
        validator=validator,
    )
    return make_metric(
        "workflow_endpoint",
        (
            f"GET /api/projects/{{projectId}}/workflow p95 < {WORKFLOW_P95_BUDGET_MS} ms and body "
            f"<= {WORKFLOW_MAX_PAYLOAD_BYTES} bytes on validated {expected_tasks}-task/{expected_waves}-wave fixture"
        ),
        category="http-api-phase3",
        samples_ms=sampled["latencies_ms"],
        threshold_ms=WORKFLOW_P95_BUDGET_MS,
        statuses=sampled["statuses"],
        bytes_list=sampled["bytes_list"],
        body_budget_bytes=WORKFLOW_MAX_PAYLOAD_BYTES,
        concurrency_clients=concurrency,
        methodology=(
            f"{warmup} warmup + {samples} measured loopback GET requests across {concurrency} clients; "
            "envelope, has_plan, 300 nodes and 20 waves validated; canonical body bytes checked against budget"
        ),
        details={
            "project_id": project_id,
            "expected_tasks": expected_tasks,
            "expected_waves": expected_waves,
            "task_count": sampled["extra"].get("task_count"),
            "wave_count": sampled["extra"].get("wave_count"),
            "plan_status": sampled["extra"].get("plan_status"),
            "warmup_statuses": sampled["warmup_statuses"],
        },
        validation_errors=sampled["validation_errors"],
        mitigation="Profile workflow snapshot/index projection or payload growth; preserve complete canonical DAG and redaction.",
    )


def _metric_task_detail(
    port: int,
    project_id: str,
    task_id: str,
    *,
    samples: int,
    warmup: int,
    concurrency: int,
) -> dict[str, Any]:
    path = f"/api/projects/{project_id}/tasks/{task_id}"

    def validator(result: Any) -> tuple[list[str], dict[str, Any]]:
        try:
            parsed = json.loads(result.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return ["response body is not valid JSON"], {}
        errors = _envelope_errors(result, parsed)
        data = parsed.get("data") if isinstance(parsed, dict) else None
        if not isinstance(data, dict):
            errors.append("data is not an object")
            return errors, {}
        if data.get("id") != task_id:
            errors.append(f"task id {data.get('id')!r} != {task_id!r}")
        for field in ("title", "status", "wave", "freshness", "depends_on"):
            if field not in data:
                errors.append(f"missing task detail field: {field}")
        return errors, {"task_id": data.get("id"), "status": data.get("status")}

    sampled = sample_http(
        port,
        path,
        samples=samples,
        warmup=warmup,
        concurrency=concurrency,
        validator=validator,
    )
    return make_metric(
        "task_detail_payload",
        f"GET /api/projects/{{projectId}}/tasks/{task_id} payload <= {TASK_DETAIL_MAX_PAYLOAD_BYTES} bytes",
        category="http-api-payload-phase3",
        samples_ms=sampled["latencies_ms"],
        threshold_ms=None,
        evaluation_basis="body bytes",
        statuses=sampled["statuses"],
        bytes_list=sampled["bytes_list"],
        body_budget_bytes=TASK_DETAIL_MAX_PAYLOAD_BYTES,
        concurrency_clients=concurrency,
        methodology=(
            f"{warmup} warmup + {samples} measured loopback requests across {concurrency} clients; "
            f"envelope/status/task id validated; exact body bytes checked against {TASK_DETAIL_MAX_PAYLOAD_BYTES} byte ceiling; latency stats informational"
        ),
        details={
            "project_id": project_id,
            "task_id": task_id,
            "task_status": sampled["extra"].get("status"),
            "warmup_statuses": sampled["warmup_statuses"],
        },
        validation_errors=sampled["validation_errors"],
        structural_threshold_description=(
            f"HTTP 200 envelope with task id/fields; body bytes <= {TASK_DETAIL_MAX_PAYLOAD_BYTES}"
        ),
        mitigation="Inspect task detail related reviews/findings and redaction cost; preserve complete task fields and payload ceiling.",
    )


# --------------------------------------------------------------------------- Phase 3 Node/layout metrics


def _metric_miss(
    metric_id: str,
    description: str,
    *,
    category: str,
    threshold_ms: float | None,
    methodology: str,
    error: str,
    mitigation: str,
    details: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return make_metric(
        metric_id,
        description,
        category=category,
        samples_ms=[],
        threshold_ms=threshold_ms,
        methodology=methodology,
        details=dict(details or {}),
        validation_errors=[error],
        mitigation=mitigation,
    )


def _phase3_unavailable_metrics(error: str) -> list[dict[str, Any]]:
    return [
        make_unverified_metric(
            "filter_transform_300_tasks",
            "Pure workflow filter transform on 300 tasks p95 < 50 ms",
            category="frontend-workflow",
            threshold_ms=FILTER_TRANSFORM_BUDGET_MS,
            methodology="Node harness importing filters.mjs buildDagModel/filterWorkflow; unavailable",
            limitation=error,
        ),
        make_unverified_metric(
            "filter_ui_update_300_tasks",
            "Integrated workflow filter/UI update on 300 tasks p95 < 100 ms",
            category="frontend-workflow",
            threshold_ms=FILTER_UI_UPDATE_BUDGET_MS,
            methodology="Node fake-DOM workflow view mount/applyNowFilters harness; unavailable",
            limitation=error,
        ),
        make_unverified_metric(
            "workflow_view_render_300_tasks",
            "Integrated workflow view render on 300 tasks p95 < 3000 ms with DOM caps",
            category="frontend-workflow",
            threshold_ms=INITIAL_RENDER_300_NODES_BUDGET_MS,
            methodology="Node fake-DOM workflow view mount harness; unavailable",
            limitation=error,
        ),
    ]


def _phase3_node_metrics_from_report(
    node_report: Mapping[str, Any] | None,
    *,
    node_error: str | None,
    node_available: bool,
    quick: bool,
) -> list[dict[str, Any]]:
    if not node_available:
        limitation = (
            node_error
            or "Node.js runtime not available (preflight Q-001); Phase 3 filter/workflow view metrics unverified."
        )
        return _phase3_unavailable_metrics(limitation)
    sections = node_report.get("sections") if isinstance(node_report, Mapping) else None
    section = sections.get("workflow_view") if isinstance(sections, Mapping) else None
    node_version = node_report.get("node_version") if isinstance(node_report, Mapping) else None
    if not isinstance(section, Mapping) or "error" in section:
        error = (
            section.get("error")
            if isinstance(section, Mapping)
            else (node_error or "missing workflow_view harness section")
        )
        return [
            _metric_miss(
                "filter_transform_300_tasks",
                "Pure workflow filter transform on 300 tasks p95 < 50 ms",
                category="frontend-workflow",
                threshold_ms=FILTER_TRANSFORM_BUDGET_MS,
                methodology="Node harness importing filters.mjs; harness failed",
                error=f"Node workflow harness failed: {error}",
                mitigation="Fix Node harness/runtime and rerun benchmark.",
                details={"node_version": node_version, "quick": quick},
            ),
            _metric_miss(
                "filter_ui_update_300_tasks",
                "Integrated workflow filter/UI update on 300 tasks p95 < 100 ms",
                category="frontend-workflow",
                threshold_ms=FILTER_UI_UPDATE_BUDGET_MS,
                methodology="Node fake-DOM workflow view mount/applyNowFilters harness; harness failed",
                error=f"Node workflow harness failed: {error}",
                mitigation="Fix Node harness/runtime and rerun benchmark.",
                details={"node_version": node_version, "quick": quick},
            ),
            _metric_miss(
                "workflow_view_render_300_tasks",
                "Integrated workflow view render on 300 tasks p95 < 3000 ms with DOM caps",
                category="frontend-workflow",
                threshold_ms=INITIAL_RENDER_300_NODES_BUDGET_MS,
                methodology="Node fake-DOM workflow view mount harness; harness failed",
                error=f"Node workflow harness failed: {error}",
                mitigation="Fix Node harness/runtime and rerun benchmark.",
                details={"node_version": node_version, "quick": quick},
            ),
        ]

    fixture = section.get("fixture") if isinstance(section.get("fixture"), Mapping) else {}
    transform = section.get("filter_transform") if isinstance(section.get("filter_transform"), Mapping) else {}
    update = section.get("filter_ui_update") if isinstance(section.get("filter_ui_update"), Mapping) else {}
    view = section.get("view_render") if isinstance(section.get("view_render"), Mapping) else {}

    transform_samples = [float(value) for value in transform.get("samples_ms", [])]
    update_samples = [float(value) for value in update.get("samples_ms", [])]
    view_samples = [float(value) for value in view.get("samples_ms", [])]
    view_dom_samples = list(view.get("dom_samples", [])) if isinstance(view.get("dom_samples"), list) else []
    update_details = list(update.get("details", [])) if isinstance(update.get("details"), list) else []

    fixture_failures: list[str] = []
    if fixture.get("task_count") != WORKFLOW_TASKS:
        fixture_failures.append(f"workflow fixture tasks {fixture.get('task_count')!r} != {WORKFLOW_TASKS}")
    if fixture.get("wave_count") != WORKFLOW_WAVES:
        fixture_failures.append(f"workflow fixture waves {fixture.get('wave_count')!r} != {WORKFLOW_WAVES}")

    transform_failures = list(fixture_failures)
    if not transform_samples:
        transform_failures.append("no filter transform samples measured")
    transform_matched = [
        int(value)
        for value in transform.get("matched_counts", [])
        if isinstance(value, (int, float)) and not isinstance(value, bool)
    ]
    transform_matched_observed = sorted(set(transform_matched))
    if len(transform_matched_observed) < 2:
        transform_failures.append(
            f"filter transform matchedCount did not alternate between distinct values: {transform_matched_observed}"
        )
    if any(count <= 0 or count >= WORKFLOW_TASKS for count in transform_matched_observed):
        transform_failures.append(
            f"filter transform matchedCount must be positive and < {WORKFLOW_TASKS}: {transform_matched_observed}"
        )
    for index in range(1, len(transform_matched)):
        if transform_matched[index] == transform_matched[index - 1]:
            transform_failures.append(
                f"filter transform matchedCount repeated at sample {index}: {transform_matched[index]}"
            )
            break

    update_failures = list(fixture_failures)
    if not update_samples:
        update_failures.append("no filter UI update samples measured")
    if not update_details:
        update_failures.append("no filter UI update DOM details recorded")
    update_dom_records = [item for item in update_details if isinstance(item, Mapping)]
    if update_samples and len(update_dom_records) != len(update_samples):
        update_failures.append(
            f"filter UI update DOM details recorded for {len(update_dom_records)} of {len(update_samples)} samples"
        )
    max_update_graph_dom = max(
        (int(item.get("graphDomElements", 0) or 0) for item in update_dom_records),
        default=0,
    )
    max_update_table_total = max(
        (int(item.get("tableElementsTotal", 0) or 0) for item in update_dom_records),
        default=0,
    )
    max_update_table_host = max(
        (int(item.get("tableHostElements", 0) or 0) for item in update_dom_records),
        default=0,
    )
    max_update_full_view = max(
        (int(item.get("fullViewDomElements", 0) or 0) for item in update_dom_records),
        default=0,
    )
    update_matched = [
        item.get("matchedCount")
        for item in update_dom_records
        if isinstance(item.get("matchedCount"), (int, float))
        and not isinstance(item.get("matchedCount"), bool)
    ]
    update_matched_observed = sorted({int(value) for value in update_matched})
    if len(update_matched_observed) < 2:
        update_failures.append(
            f"filter UI update matchedCount did not change between alternating states: {update_matched_observed}"
        )
    if any(count <= 0 or count >= WORKFLOW_TASKS for count in update_matched_observed):
        update_failures.append(
            f"filter UI update matchedCount must be positive and < {WORKFLOW_TASKS}: {update_matched_observed}"
        )
    if len(update_matched) == len(update_dom_records):
        for index in range(1, len(update_matched)):
            if update_matched[index] == update_matched[index - 1]:
                update_failures.append(
                    f"filter UI update matchedCount repeated at sample {index}: {update_matched[index]}"
                )
                break
    else:
        update_failures.append(
            f"filter UI update matchedCount missing for {len(update_dom_records) - len(update_matched)} samples"
        )
    update_node_counts = sorted(
        {
            int(item.get("nodeCount"))
            for item in update_dom_records
            if isinstance(item.get("nodeCount"), (int, float))
        }
    )
    if len(update_node_counts) < 2:
        update_failures.append(
            f"filter UI update graph nodeCount did not change between states: {update_node_counts}"
        )
    update_table_rows = sorted(
        {
            int(item.get("totalTaskRows"))
            for item in update_dom_records
            if isinstance(item.get("totalTaskRows"), (int, float))
        }
    )
    if len(update_table_rows) < 2:
        update_failures.append(
            f"filter UI update table totalTaskRows did not change between states: {update_table_rows}"
        )
    update_baseline = update.get("baseline") if isinstance(update.get("baseline"), Mapping) else {}
    baseline_graph = update_baseline.get("graphRenderCount")
    baseline_table = update_baseline.get("tableUpdateCount")
    baseline_view_state = update_baseline.get("viewStateUpdates")
    graph_counter_values: list[int] = []
    table_counter_values: list[int] = []
    view_state_counter_values: list[int] = []
    for index, item in enumerate(update_dom_records):
        graph_count = item.get("graphRenderCount")
        table_count = item.get("tableUpdateCount")
        view_state_count = item.get("viewStateUpdates")
        if isinstance(graph_count, (int, float)) and not isinstance(graph_count, bool):
            graph_counter_values.append(int(graph_count))
        else:
            update_failures.append(f"filter UI update {index} missing graphRenderCount")
        if isinstance(table_count, (int, float)) and not isinstance(table_count, bool):
            table_counter_values.append(int(table_count))
        else:
            update_failures.append(f"filter UI update {index} missing tableUpdateCount")
        if isinstance(view_state_count, (int, float)) and not isinstance(view_state_count, bool):
            view_state_counter_values.append(int(view_state_count))
        else:
            update_failures.append(f"filter UI update {index} missing viewStateUpdates")
        if item.get("graphRendered") is not True:
            update_failures.append(f"filter UI update {index} did not render the graph")
        if item.get("tableUpdated") is not True:
            update_failures.append(f"filter UI update {index} did not update the tables")
        if not isinstance(item.get("graphDomElements"), (int, float)) or int(item.get("graphDomElements", 0)) <= 0:
            update_failures.append(f"filter UI update {index} missing positive graph DOM count")
        if not isinstance(item.get("tableElementsTotal"), (int, float)) or int(item.get("tableElementsTotal", 0)) <= 0:
            update_failures.append(f"filter UI update {index} missing positive table DOM count")
    if graph_counter_values:
        if isinstance(baseline_graph, (int, float)) and not (
            graph_counter_values[-1] > int(baseline_graph)
        ):
            update_failures.append("filter UI update graphRenderCount did not increment past baseline")
        if len(set(graph_counter_values)) < 2 or any(
            graph_counter_values[index] <= graph_counter_values[index - 1]
            for index in range(1, len(graph_counter_values))
        ):
            update_failures.append(
                f"filter UI update graphRenderCount did not strictly increment across samples: {graph_counter_values[:6]}"
            )
    if table_counter_values:
        if isinstance(baseline_table, (int, float)) and not (
            table_counter_values[-1] > int(baseline_table)
        ):
            update_failures.append("filter UI update tableUpdateCount did not increment past baseline")
        if len(set(table_counter_values)) < 2 or any(
            table_counter_values[index] <= table_counter_values[index - 1]
            for index in range(1, len(table_counter_values))
        ):
            update_failures.append(
                f"filter UI update tableUpdateCount did not strictly increment across samples: {table_counter_values[:6]}"
            )
    if view_state_counter_values:
        if isinstance(baseline_view_state, (int, float)) and not (
            view_state_counter_values[-1] > int(baseline_view_state)
        ):
            update_failures.append("filter UI update viewStateUpdates did not increment past baseline")
        if len(set(view_state_counter_values)) < 2 or any(
            view_state_counter_values[index] <= view_state_counter_values[index - 1]
            for index in range(1, len(view_state_counter_values))
        ):
            update_failures.append(
                f"filter UI update viewStateUpdates did not strictly increment across samples: {view_state_counter_values[:6]}"
            )
    if update_dom_records:
        if max_update_graph_dom > GRAPH_DOM_ELEMENT_CAP:
            update_failures.append(
                f"filter UI update graph DOM {max_update_graph_dom} > {GRAPH_DOM_ELEMENT_CAP}"
            )
        if max_update_table_total > TABLE_DOM_ELEMENT_CAP:
            update_failures.append(
                f"filter UI update task+wave table DOM {max_update_table_total} > {TABLE_DOM_ELEMENT_CAP}"
            )
        if max_update_table_host > TABLE_DOM_ELEMENT_CAP:
            update_failures.append(
                f"filter UI update table host DOM {max_update_table_host} > {TABLE_DOM_ELEMENT_CAP}"
            )

    view_failures = list(fixture_failures)
    if not view_samples:
        view_failures.append("no workflow view render samples measured")
    if not view_dom_samples:
        view_failures.append("no workflow view DOM samples recorded")
    view_dom_records = [item for item in view_dom_samples if isinstance(item, Mapping)]
    max_view_graph_dom = max(
        (int(item.get("graphDomElements", 0) or 0) for item in view_dom_records),
        default=0,
    )
    max_view_table_total = max(
        (int(item.get("tableElementsTotal", 0) or 0) for item in view_dom_records),
        default=0,
    )
    max_view_table_host = max(
        (int(item.get("tableHostElements", 0) or 0) for item in view_dom_records),
        default=0,
    )
    max_view_full_view = max(
        (int(item.get("fullViewDomElements", 0) or 0) for item in view_dom_records),
        default=0,
    )
    view_modes = sorted(
        {
            str(item.get("renderMode"))
            for item in view_dom_records
            if item.get("renderMode") is not None
        }
    )
    view_node_counts = sorted(
        {
            int(item.get("nodeCount"))
            for item in view_dom_records
            if isinstance(item.get("nodeCount"), (int, float))
        }
    )
    if view_dom_records:
        if max_view_graph_dom > GRAPH_DOM_ELEMENT_CAP:
            view_failures.append(
                f"workflow view graph DOM {max_view_graph_dom} > {GRAPH_DOM_ELEMENT_CAP}"
            )
        if max_view_table_total > TABLE_DOM_ELEMENT_CAP:
            view_failures.append(
                f"workflow view task+wave table DOM {max_view_table_total} > {TABLE_DOM_ELEMENT_CAP}"
            )
        if max_view_table_host > TABLE_DOM_ELEMENT_CAP:
            view_failures.append(
                f"workflow view table host DOM {max_view_table_host} > {TABLE_DOM_ELEMENT_CAP}"
            )

    metrics = [
        make_metric(
            "filter_transform_300_tasks",
            "Pure workflow filter transform on 300-task fixture p95 < 50 ms",
            category="frontend-workflow",
            samples_ms=transform_samples,
            threshold_ms=FILTER_TRANSFORM_BUDGET_MS,
            concurrency_clients=1,
            methodology=str(
                transform.get(
                    "method",
                    "Node harness: buildDagModel + filterWorkflow pure transform on live 300-task /workflow payload",
                )
            ),
            details={
                "fixture": dict(fixture),
                "query": transform.get("query"),
                "query_alt": transform.get("query_alt"),
                "matched_counts": transform_matched,
                "matched_counts_observed": transform_matched_observed,
                "last_matched_count": transform.get("last_matched_count"),
                "warmup_updates": transform.get("warmup_updates"),
                "model_node_count": transform.get("model_node_count"),
                "samples": transform_samples[:20],
                "node_version": node_version,
                "quick": quick,
            },
            validation_errors=transform_failures,
            mitigation="Profile filter haystack/search evaluation in filters.mjs; keep single-pass bounded filtering.",
        ),
        make_metric(
            "filter_ui_update_300_tasks",
            "Integrated workflow filter/UI update on 300 tasks p95 < 100 ms with graph DOM <= 1200 and table DOM <= 3000",
            category="frontend-workflow",
            samples_ms=update_samples,
            threshold_ms=FILTER_UI_UPDATE_BUDGET_MS,
            concurrency_clients=1,
            methodology=str(
                update.get(
                    "method",
                    "mounted workflow view handle.applyNowFilters alternating selective objective-only queries on 300 tasks",
                )
            ),
            details={
                "fixture": dict(fixture),
                "queries": update.get("queries"),
                "matched_counts": update_matched,
                "matched_counts_observed": update_matched_observed,
                "node_counts_observed": update_node_counts,
                "total_task_rows_observed": update_table_rows,
                "graph_dom_elements_observed": update.get("graph_dom_elements_observed"),
                "baseline_counters": update_baseline,
                "warmup_updates": update.get("warmup_updates"),
                "counter_trace": [
                    {
                        "index": item.get("index"),
                        "value": item.get("value"),
                        "matchedCount": item.get("matchedCount"),
                        "graphRendered": item.get("graphRendered"),
                        "tableUpdated": item.get("tableUpdated"),
                        "graphRenderCount": item.get("graphRenderCount"),
                        "tableUpdateCount": item.get("tableUpdateCount"),
                        "viewStateUpdates": item.get("viewStateUpdates"),
                        "nodeCount": item.get("nodeCount"),
                        "graphDomElements": item.get("graphDomElements"),
                        "tableElementsTotal": item.get("tableElementsTotal"),
                    }
                    for item in update_dom_records
                ],
                "samples": update_samples[:20],
                "dom_records": [
                    {
                        "index": item.get("index"),
                        "value": item.get("value"),
                        "matchedCount": item.get("matchedCount"),
                        "durationMs": item.get("durationMs"),
                        "graphRendered": item.get("graphRendered"),
                        "tableUpdated": item.get("tableUpdated"),
                        "graphRenderCount": item.get("graphRenderCount"),
                        "tableUpdateCount": item.get("tableUpdateCount"),
                        "viewStateUpdates": item.get("viewStateUpdates"),
                        "graphDomElements": item.get("graphDomElements"),
                        "tableElementsTotal": item.get("tableElementsTotal"),
                        "tableHostElements": item.get("tableHostElements"),
                        "fullViewDomElements": item.get("fullViewDomElements"),
                        "renderMode": item.get("renderMode"),
                        "nodeCount": item.get("nodeCount"),
                        "totalTaskRows": item.get("totalTaskRows"),
                    }
                    for item in update_dom_records
                ],
                "max_graph_dom_elements": max_update_graph_dom,
                "max_table_elements_total": max_update_table_total,
                "max_table_host_elements": max_update_table_host,
                "max_full_view_dom_elements": max_update_full_view,
                "graph_dom_cap": GRAPH_DOM_ELEMENT_CAP,
                "table_dom_cap": TABLE_DOM_ELEMENT_CAP,
                "node_version": node_version,
                "quick": quick,
            },
            validation_errors=update_failures,
            mitigation="Profile signature-keyed graph/table rebuild, row cache and filter render path; preserve DOM caps and complete data.",
        ),
        make_metric(
            "workflow_view_render_300_tasks",
            "Integrated workflow view (SVG graph + windowed tables) render on 300 tasks p95 < 3000 ms; graph DOM <= 1200; table DOM <= 3000",
            category="frontend-workflow",
            samples_ms=view_samples,
            threshold_ms=INITIAL_RENDER_300_NODES_BUDGET_MS,
            concurrency_clients=1,
            methodology=str(
                view.get(
                    "method",
                    "workflow view mount on live 300-task/20-wave payload with deterministic fake DOM; DOM counts via handle.getDomStats()",
                )
            ),
            details={
                "fixture": dict(fixture),
                "samples": view_samples[:20],
                "dom_samples": [
                    {
                        "graphDomElements": item.get("graphDomElements"),
                        "tableElementsTotal": item.get("tableElementsTotal"),
                        "tableHostElements": item.get("tableHostElements"),
                        "fullViewDomElements": item.get("fullViewDomElements"),
                        "taskWindowRows": item.get("taskWindowRows"),
                        "waveWindowRows": item.get("waveWindowRows"),
                        "totalTaskRows": item.get("totalTaskRows"),
                        "renderMode": item.get("renderMode"),
                        "nodeCount": item.get("nodeCount"),
                        "laneCount": item.get("laneCount"),
                    }
                    for item in view_dom_records
                ],
                "max_graph_dom_elements": max_view_graph_dom,
                "max_table_elements_total": max_view_table_total,
                "max_table_host_elements": max_view_table_host,
                "max_full_view_dom_elements": max_view_full_view,
                "render_modes_observed": view_modes,
                "node_counts_observed": view_node_counts,
                "graph_dom_cap": GRAPH_DOM_ELEMENT_CAP,
                "table_dom_cap": TABLE_DOM_ELEMENT_CAP,
                "node_version": node_version,
                "quick": quick,
            },
            validation_errors=view_failures,
            mitigation="Profile workflow view graph/table mount path, bounded row window and DOM counts; preserve graph<=1200/table<=3000 and complete data.",
        ),
    ]
    return metrics


def _layout_unavailable_metrics(error: str) -> list[dict[str, Any]]:
    return [
        make_unverified_metric(
            "workflow_layout_300_nodes",
            "Pure workflow layout of 300 nodes p95 < 150 ms (measure_layout.mjs)",
            category="frontend-layout",
            threshold_ms=LAYOUT_300_NODES_BUDGET_MS,
            methodology="Node measure_layout.mjs harness; unavailable",
            limitation=error,
        ),
        make_unverified_metric(
            "workflow_integrated_render_300_tasks",
            "Integrated DOM/SVG render of 300 tasks p95 < 3000 ms (measure_layout.mjs)",
            category="frontend-layout",
            threshold_ms=INITIAL_RENDER_300_NODES_BUDGET_MS,
            methodology="Node measure_layout.mjs harness; unavailable",
            limitation=error,
        ),
        make_unverified_metric(
            "workflow_dom_caps_and_modes",
            "Workflow collapsed/expanded/progressive render modes present and graph DOM <= 1200",
            category="frontend-layout",
            threshold_ms=None,
            methodology="Node measure_layout.mjs harness; unavailable",
            limitation=error,
        ),
    ]


def _measure_layout_metrics(
    layout_report: Mapping[str, Any] | None,
    *,
    layout_error: str | None,
    node_available: bool,
    quick: bool,
) -> list[dict[str, Any]]:
    if not node_available:
        limitation = (
            layout_error
            or "Node.js runtime not available (preflight Q-001); measure_layout.mjs workflow layout/render metrics unverified."
        )
        return _layout_unavailable_metrics(limitation)
    if not isinstance(layout_report, Mapping) or layout_report.get("status") == "error":
        error = (
            layout_report.get("error")
            if isinstance(layout_report, Mapping)
            else (layout_error or "missing measure_layout.mjs output")
        )
        return [
            _metric_miss(
                "workflow_layout_300_nodes",
                "Pure workflow layout of 300 nodes p95 < 150 ms",
                category="frontend-layout",
                threshold_ms=LAYOUT_300_NODES_BUDGET_MS,
                methodology="Node measure_layout.mjs harness failed",
                error=f"measure_layout.mjs failed: {error}",
                mitigation="Fix measure_layout.mjs harness/runtime and rerun benchmark.",
                details={"quick": quick},
            ),
            _metric_miss(
                "workflow_integrated_render_300_tasks",
                "Integrated DOM/SVG render of 300 tasks p95 < 3000 ms",
                category="frontend-layout",
                threshold_ms=INITIAL_RENDER_300_NODES_BUDGET_MS,
                methodology="Node measure_layout.mjs harness failed",
                error=f"measure_layout.mjs failed: {error}",
                mitigation="Fix measure_layout.mjs harness/runtime and rerun benchmark.",
                details={"quick": quick},
            ),
            _metric_miss(
                "workflow_dom_caps_and_modes",
                "Workflow render modes and graph DOM caps",
                category="frontend-layout",
                threshold_ms=None,
                methodology="Node measure_layout.mjs harness failed",
                error=f"measure_layout.mjs failed: {error}",
                mitigation="Fix measure_layout.mjs harness/runtime and rerun benchmark.",
                details={"quick": quick},
            ),
        ]

    fixture = layout_report.get("fixture") if isinstance(layout_report.get("fixture"), Mapping) else {}
    layout_section = layout_report.get("layout") if isinstance(layout_report.get("layout"), Mapping) else {}
    modes = (
        layout_report.get("render_modes")
        if isinstance(layout_report.get("render_modes"), Mapping)
        else {}
    )
    checks = layout_report.get("checks") if isinstance(layout_report.get("checks"), list) else []
    failed_check_names = [
        check.get("name")
        for check in checks
        if isinstance(check, Mapping) and check.get("passed") is not True
    ]
    method = str(layout_report.get("method", "measure_layout.mjs workflow harness"))
    mode = layout_report.get("mode")
    node_version = layout_report.get("node_version")
    samples_info = layout_report.get("samples") if isinstance(layout_report.get("samples"), Mapping) else {}
    reported_layout_warmup = samples_info.get("warmup")
    reported_layout_warmup_int = None
    if isinstance(reported_layout_warmup, (int, float)) and not isinstance(reported_layout_warmup, bool):
        reported_layout_warmup_int = max(0, int(reported_layout_warmup))
    # measure_layout.mjs warms layout and collapsed/progressive modes by up to
    # one render but uses zero warmup for the first (expanded) render mode.
    effective_mode_warmups = {
        "expanded": 0,
        "collapsed": (
            min(1, reported_layout_warmup_int) if reported_layout_warmup_int is not None else None
        ),
        "progressive": (
            min(1, reported_layout_warmup_int) if reported_layout_warmup_int is not None else None
        ),
    }
    effective_mode_warmup_note = (
        "layout warmup {}; per-mode render warmups expanded={} (first mode uses zero warmup in "
        "measure_layout.mjs), collapsed={}, progressive={}; measured n unchanged"
    ).format(
        reported_layout_warmup_int,
        effective_mode_warmups["expanded"],
        effective_mode_warmups["collapsed"],
        effective_mode_warmups["progressive"],
    )

    fixture_failures: list[str] = []
    if fixture.get("tasks") != WORKFLOW_TASKS:
        fixture_failures.append(f"layout fixture tasks {fixture.get('tasks')!r} != {WORKFLOW_TASKS}")
    if fixture.get("waves") != WORKFLOW_WAVES:
        fixture_failures.append(f"layout fixture waves {fixture.get('waves')!r} != {WORKFLOW_WAVES}")

    layout_samples = [float(value) for value in layout_section.get("samples_ms", [])]
    layout_failures = list(fixture_failures)
    if not layout_samples:
        layout_failures.append("no layout samples measured")
    if "layout_300_nodes_p95_under_150ms" in failed_check_names:
        layout_failures.append("measure_layout check layout_300_nodes_p95_under_150ms failed")

    def mode_record(label: str) -> dict[str, Any]:
        raw = modes.get(label) if isinstance(modes.get(label), Mapping) else {}
        samples = [float(value) for value in raw.get("samples_ms", [])]
        return {
            "label": label,
            "raw": raw,
            "samples_ms": samples,
            "stats": compute_stats(samples),
            "render_mode": raw.get("render_mode"),
            "node_count": raw.get("node_count"),
            "edge_count": raw.get("edge_count"),
            "lane_count": raw.get("lane_count"),
            "omitted_nodes": raw.get("omitted_nodes"),
            "dom_elements": raw.get("dom_elements"),
            "dom_total_nodes": raw.get("dom_total_nodes"),
            "bounded": raw.get("bounded"),
            "timings_ms": raw.get("timings_ms"),
            "threshold_ms": raw.get("threshold_ms"),
            "status": raw.get("status"),
            "passed": raw.get("passed"),
            "warmup_count": effective_mode_warmups.get(label),
        }

    mode_records = {label: mode_record(label) for label in ("expanded", "collapsed", "progressive")}
    render_failures = list(fixture_failures)
    for label in ("expanded", "collapsed", "progressive"):
        record = mode_records[label]
        if not record["samples_ms"]:
            render_failures.append(f"no {label} render samples measured")
        if record["render_mode"] is None:
            render_failures.append(f"{label} render mode missing")
        dom_value = record["dom_elements"]
        if not isinstance(dom_value, (int, float)):
            render_failures.append(f"{label} graph DOM element count missing")
        elif dom_value > GRAPH_DOM_ELEMENT_CAP:
            render_failures.append(
                f"{label} graph DOM elements {dom_value} > {GRAPH_DOM_ELEMENT_CAP}"
            )
        if label == "expanded":
            if record["render_mode"] != "full":
                render_failures.append(f"expanded render_mode {record['render_mode']!r} != full")
            if record["node_count"] != WORKFLOW_TASKS:
                render_failures.append(
                    f"expanded node_count {record['node_count']!r} != {WORKFLOW_TASKS}"
                )
        if label == "progressive":
            if record["render_mode"] != "progressive":
                render_failures.append(
                    f"progressive render_mode {record['render_mode']!r} != progressive"
                )
            omitted = record["omitted_nodes"]
            if not isinstance(omitted, (int, float)) or omitted <= 0:
                render_failures.append(
                    f"progressive omitted_nodes {omitted!r} is not > 0"
                )

    expanded_samples = mode_records["expanded"]["samples_ms"]
    mode_p95s = [
        record["stats"]["p95_ms"]
        for record in mode_records.values()
        if isinstance(record["stats"]["p95_ms"], (int, float))
    ]
    worst_mode_p95 = max(mode_p95s) if mode_p95s else None
    if "integrated_render_p95_under_3000ms" in failed_check_names:
        render_failures.append("measure_layout check integrated_render_p95_under_3000ms failed")

    dom_mode_failures = list(render_failures)
    if "graph_dom_cap_1200_all_modes" in failed_check_names:
        dom_mode_failures.append("measure_layout check graph_dom_cap_1200_all_modes failed")
    if "collapsed_render_mode_present" in failed_check_names:
        dom_mode_failures.append("measure_layout check collapsed_render_mode_present failed")
    if "progressive_render_mode_bounded" in failed_check_names:
        dom_mode_failures.append("measure_layout check progressive_render_mode_bounded failed")

    modes_summary = {
        label: {
            "render_mode": record["render_mode"],
            "node_count": record["node_count"],
            "edge_count": record["edge_count"],
            "lane_count": record["lane_count"],
            "omitted_nodes": record["omitted_nodes"],
            "dom_elements": record["dom_elements"],
            "dom_total_nodes": record["dom_total_nodes"],
            "bounded": record["bounded"],
            "stats": record["stats"],
            "timings_ms": record["timings_ms"],
            "threshold_ms": record["threshold_ms"],
            "status": record["status"],
            "passed": record["passed"],
            "warmup_count": record["warmup_count"],
        }
        for label, record in mode_records.items()
    }

    metrics = [
        make_metric(
            "workflow_layout_300_nodes",
            "Pure workflow layout of 300 nodes p95 < 150 ms (measure_layout.mjs)",
            category="frontend-layout",
            samples_ms=layout_samples,
            threshold_ms=LAYOUT_300_NODES_BUDGET_MS,
            concurrency_clients=1,
            methodology=method,
            details={
                "fixture": dict(fixture),
                "layout_stats": layout_section.get("stats"),
                "node_count": fixture.get("layout_nodes"),
                "harness_mode": mode,
                "layout_warmup": reported_layout_warmup_int,
                "mode_warmups": effective_mode_warmups,
                "mode_warmup_note": effective_mode_warmup_note,
                "node_version": node_version,
                "samples": layout_samples[:20],
                "quick": quick,
            },
            validation_errors=layout_failures,
            mitigation="Profile dag-layout.mjs topological/lane placement on 300 nodes; preserve deterministic O(V+E) behavior.",
        ),
        make_metric(
            "workflow_integrated_render_300_tasks",
            "Integrated DOM/SVG render of 300 tasks p95 < 3000 ms across expanded/collapsed/progressive modes; graph DOM <= 1200",
            category="frontend-layout",
            samples_ms=expanded_samples,
            threshold_ms=INITIAL_RENDER_300_NODES_BUDGET_MS,
            evaluation_basis="max mode p95_ms",
            evaluated_value_ms=worst_mode_p95,
            concurrency_clients=1,
            methodology=method,
            details={
                "fixture": dict(fixture),
                "modes": modes_summary,
                "worst_mode_p95_ms": None if worst_mode_p95 is None else round(worst_mode_p95, 3),
                "graph_dom_cap": GRAPH_DOM_ELEMENT_CAP,
                "harness_mode": mode,
                "layout_warmup": reported_layout_warmup_int,
                "mode_warmups": effective_mode_warmups,
                "mode_warmup_note": effective_mode_warmup_note,
                "node_version": node_version,
                "quick": quick,
            },
            validation_errors=render_failures,
            mitigation="Profile dag-render.mjs node/edge/lane DOM creation and bounded plan; preserve render modes and DOM cap.",
        ),
        make_metric(
            "workflow_dom_caps_and_modes",
            "Workflow collapsed/expanded/progressive render modes present and graph DOM elements <= 1200",
            category="frontend-layout",
            samples_ms=[],
            threshold_ms=None,
            evaluation_basis="structural checks",
            concurrency_clients=1,
            methodology=method,
            details={
                "fixture": dict(fixture),
                "modes": modes_summary,
                "render_modes_observed": {
                    label: record["render_mode"] for label, record in mode_records.items()
                },
                "max_graph_dom_elements": max(
                    (
                        int(record["dom_elements"])
                        for record in mode_records.values()
                        if isinstance(record["dom_elements"], (int, float))
                    ),
                    default=0,
                ),
                "graph_dom_cap": GRAPH_DOM_ELEMENT_CAP,
                "harness_checks": checks,
                "harness_mode": mode,
                "layout_warmup": reported_layout_warmup_int,
                "mode_warmups": effective_mode_warmups,
                "mode_warmup_note": effective_mode_warmup_note,
                "node_version": node_version,
                "quick": quick,
            },
            validation_errors=dom_mode_failures,
            structural_threshold_description=(
                "fixture 300 tasks/20 waves; expanded/collapsed/progressive modes present; expanded full 300 nodes; "
                "progressive bounded with omitted nodes > 0; graph DOM elements <= 1200 per mode"
            ),
            mitigation="Inspect progressive/collapse planning in collapse.mjs/dag-render.mjs; preserve bounded DOM caps.",
        ),
    ]
    return metrics


# --------------------------------------------------------------------------- Node / measure_layout subprocesses


def run_node_harness(
    *,
    repo_root: Path,
    base_url: str,
    data_dir: Path,
    node_path: str | None,
    timeout: float = 120.0,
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
        tail = (proc.stderr or "").strip().splitlines()[-4:]
        return None, f"Node harness exited {proc.returncode}: {' | '.join(tail)}"
    try:
        report = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return None, f"Node harness output was not JSON: {exc}"
    if not isinstance(report, dict):
        return None, "Node harness output was not a JSON object"
    return report, None


def run_measure_layout(
    *,
    repo_root: Path,
    cwd: Path,
    node_path: str | None,
    samples: int,
    warmup: int,
    timeout: float = 120.0,
) -> tuple[dict[str, Any] | None, str | None]:
    if not node_path:
        return None, "Node.js not found on PATH (preflight Q-001); measure_layout.mjs unverified."
    script = repo_root / "dashboard" / "tests" / "frontend" / "measure_layout.mjs"
    try:
        proc = subprocess.run(
            [
                node_path,
                str(script),
                "--json",
                "--samples",
                str(samples),
                "--warmup",
                str(warmup),
            ],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"measure_layout.mjs could not run: {type(exc).__name__}: {exc}"
    if proc.returncode != 0:
        tail = (proc.stderr or "").strip().splitlines()[-4:]
        stdout_tail = (proc.stdout or "").strip().splitlines()[-2:]
        return None, (
            f"measure_layout.mjs exited {proc.returncode}: "
            f"{' | '.join(tail or stdout_tail)}"
        )
    try:
        report = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return None, f"measure_layout.mjs output was not JSON: {exc}"
    if not isinstance(report, dict):
        return None, "measure_layout.mjs output was not a JSON object"
    return report, None


# --------------------------------------------------------------------------- benchmark driver


def sample_configuration(quick: bool = False) -> dict[str, int]:
    """Sample/warmup plan; default mode uses >=20 samples for every budget metric.

    ``--quick`` is a separate bounded validation mode for unit tests and never
    claims acceptance evidence.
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
        "filter_transform_samples": 2 if quick else 20,
        "filter_ui_iterations": 2 if quick else 20,
        "filter_warmups": 2,
        "workflow_view_iterations": 1 if quick else 20,
        "workflow_view_warmups": 1 if quick else 2,
        "measure_layout_samples": 3 if quick else 20,
        "measure_layout_warmup": 1,
    }


def _build_long_objective_root(
    source_root: Path,
    target_root: Path,
    *,
    objective_chars: int = LONG_OBJECTIVE_CHARS_PER_TASK,
) -> dict[str, Any]:
    """Create an isolated temp-root copy with bounded long task objectives.

    Only temporary roots are read/written; the source fixture root and real
    repository state are untouched. The workflow payload includes node.objective
    verbatim (T-061), so this workload bounds payload/latency growth.
    """
    shutil.copytree(source_root, target_root)
    state_path = target_root / ".autonomous" / "projects" / LARGE_PROJECT_ID / "state.json"
    data = json.loads(state_path.read_text(encoding="utf-8"))
    tasks = data.get("tasks") if isinstance(data, Mapping) else None
    if not isinstance(tasks, dict):
        raise RuntimeError("large fixture state tasks missing for long-objective workload")
    filler = "deterministic bounded workflow objective detail " * 60
    updated = 0
    for tid, task in tasks.items():
        if isinstance(task, dict):
            base = f"Long objective workload {tid}: "
            task["objective"] = (base + filler)[:objective_chars]
            updated += 1
    state_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return {"tasks": updated, "objective_chars": objective_chars}


def _measure_long_objective_workload(
    root_long: Path,
    static_root: Path,
    *,
    objective_chars: int,
    samples: int,
    warmup: int,
    concurrency: int,
) -> dict[str, Any]:
    """Measure /workflow body bytes and p95 latency on the long-objective temp root."""
    clock = MutableClock()
    config = DashboardConfig(
        data_root=root_long,
        static_root=static_root,
        clock=clock,
        port=0,
    )
    runner = phase2.CountingRunner()
    adapter = orchctl_adapter.OrchctlAdapter(config, runner=runner, clock=clock)
    with ServerHarness(config, adapter=adapter) as handle:
        metric = _metric_workflow(
            handle.port,
            LARGE_PROJECT_ID,
            samples=samples,
            warmup=warmup,
            concurrency=concurrency,
            expected_tasks=WORKFLOW_TASKS,
            expected_waves=WORKFLOW_WAVES,
        )
    bytes_info = metric.get("bytes") if isinstance(metric.get("bytes"), Mapping) else {}
    payload_bytes = bytes_info.get("max_bytes")
    status = metric.get("status")
    result: dict[str, Any] = {
        "workload": "long_objective_300_tasks",
        "tasks": WORKFLOW_TASKS,
        "waves": WORKFLOW_WAVES,
        "objective_chars_per_task": objective_chars,
        "n": metric.get("n"),
        "mean_ms": metric.get("mean_ms"),
        "p95_ms": metric.get("p95_ms"),
        "max_ms": metric.get("max_ms"),
        "threshold_ms": LONG_OBJECTIVE_P95_BUDGET_MS,
        "payload_bytes": payload_bytes,
        "body_budget_bytes": WORKFLOW_MAX_PAYLOAD_BYTES,
        "payload_ok": bytes_info.get("payload_ok"),
        "payload_headroom_bytes": (
            WORKFLOW_MAX_PAYLOAD_BYTES - int(payload_bytes)
            if isinstance(payload_bytes, (int, float))
            else None
        ),
        "status": status,
        "passed": status == "pass",
        "failures": list(metric.get("failures", [])),
        "methodology": metric.get("methodology"),
        "mitigation": (
            "Keep node.objective bounded/truncated or raise payload budget with contract review; "
            "long-objective residual is documented in performance.md when missed."
            if status != "pass"
            else None
        ),
    }
    if status != "pass":
        result["residual_limitation"] = (
            "Long-objective 300-task /workflow workload exceeded the 1 MiB payload and/or "
            f"p95 < {LONG_OBJECTIVE_P95_BUDGET_MS} ms budget; T-061 exposes node.objective "
            "verbatim without a server-side length cap, so residual risk is documented in performance.md."
        )
    return result


def _sanitized_env() -> dict[str, str]:
    env = orchctl_adapter.sanitized_subprocess_env()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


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
    filter_transform_samples = plan["filter_transform_samples"]
    filter_ui_iterations = plan["filter_ui_iterations"]
    filter_warmups = plan["filter_warmups"]
    workflow_view_iterations = plan["workflow_view_iterations"]
    measure_layout_samples = plan["measure_layout_samples"]
    measure_layout_warmup = plan["measure_layout_warmup"]

    preflight_report = preflight.collect_preflight()
    node_info = preflight_report.get("node", {})
    node_path = shutil.which("node") if node_info.get("available") else None
    node_available = bool(node_info.get("available") and node_path)

    if temp_base is not None:
        resolved_temp_base = Path(temp_base).resolve()
        if resolved_temp_base == REPO_ROOT or resolved_temp_base.is_relative_to(REPO_ROOT):
            raise ValueError("--temp-base must be outside the repository")
        resolved_temp_base.mkdir(parents=True, exist_ok=True)
    else:
        resolved_temp_base = Path("/tmp/opencode") if Path("/tmp/opencode").is_dir() else None
    temp_dir = tempfile.TemporaryDirectory(prefix="dashboard-perf-", dir=resolved_temp_base)
    root_20 = Path(temp_dir.name) / "twenty"
    root_large = Path(temp_dir.name) / "large"
    root_long_objective = Path(temp_dir.name) / "long-objective"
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
        long_build_started = time.perf_counter()
        long_fixture_info = _build_long_objective_root(
            root_large,
            root_long_objective,
            objective_chars=LONG_OBJECTIVE_CHARS_PER_TASK,
        )
        long_build_ms = round((time.perf_counter() - long_build_started) * 1000.0, 3)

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

        # ---- 20-project server: retained Phase 2 + Phase 3 HTTP endpoints
        clock_20 = MutableClock()
        config_20 = DashboardConfig(
            data_root=root_20,
            static_root=static_root,
            clock=clock_20,
            port=0,
        )
        runner_20 = phase2.CountingRunner()
        adapter_20 = orchctl_adapter.OrchctlAdapter(
            config_20,
            runner=runner_20,
            clock=clock_20,
        )
        payload_details: dict[str, Any] = {}
        node_report: dict[str, Any] | None = None
        node_error: str | None = None
        layout_report: dict[str, Any] | None = None
        layout_error: str | None = None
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
            workflow_metric = _metric_workflow(
                port_20,
                LARGE_PROJECT_ID,
                samples=samples,
                warmup=warmup,
                concurrency=concurrency,
                expected_tasks=WORKFLOW_TASKS,
                expected_waves=WORKFLOW_WAVES,
            )
            metrics.append(workflow_metric)
            metrics.append(
                _metric_task_detail(
                    port_20,
                    LARGE_PROJECT_ID,
                    TASK_DETAIL_BENCH_TASK,
                    samples=samples,
                    warmup=warmup,
                    concurrency=concurrency,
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

            # Fetch live payloads for Node view/filter/layout harnesses.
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
            workflow_result, workflow_envelope = request_json(
                port_20, f"/api/projects/{LARGE_PROJECT_ID}/workflow"
            )
            workflow_data = (
                workflow_envelope.get("data")
                if isinstance(workflow_envelope, dict) and workflow_envelope.get("ok") is True
                else None
            )
            reviews_result, reviews_envelope = request_json(
                port_20, f"/api/projects/{LARGE_PROJECT_ID}/reviews"
            )
            reviews_data = (
                reviews_envelope.get("data")
                if isinstance(reviews_envelope, dict) and reviews_envelope.get("ok") is True
                else None
            )
            payload_errors: list[str] = []
            if not isinstance(agents_data, dict):
                payload_errors.append("agents payload fetch failed")
            if not isinstance(documents_data, dict):
                payload_errors.append("documents payload fetch failed")
            if not isinstance(document_data, dict):
                payload_errors.append("document detail payload fetch failed")
            if not isinstance(workflow_data, dict):
                payload_errors.append("workflow payload fetch failed")
            if not isinstance(reviews_data, dict):
                payload_errors.append("reviews payload fetch failed")
            payload_details = {
                "agents_payload_bytes": len(agents_result.body),
                "documents_payload_bytes": len(documents_result.body),
                "document_content_bytes": len(document_result.body),
                "workflow_payload_bytes": len(workflow_result.body),
                "reviews_payload_bytes": len(reviews_result.body),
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
                (node_data_dir / "workflow.json").write_text(
                    json.dumps(workflow_data, ensure_ascii=False), encoding="utf-8"
                )
                (node_data_dir / "reviews.json").write_text(
                    json.dumps(reviews_data, ensure_ascii=False), encoding="utf-8"
                )
                runtime_config = {
                    "markdown_samples": node_samples,
                    "markdown_near_samples": markdown_near_samples,
                    "activity_iterations": activity_iterations,
                    "view_iterations": view_iterations,
                    "view_warmups": view_warmups,
                    "poll_samples": poll_samples,
                    "poll_project_id": LARGE_PROJECT_ID,
                    "filter_query": FILTER_QUERY,
                    "filter_query_alt": FILTER_QUERY_ALT,
                    "filter_warmups": filter_warmups,
                    "filter_transform_samples": filter_transform_samples,
                    "filter_ui_iterations": filter_ui_iterations,
                    "workflow_view_iterations": workflow_view_iterations,
                    "workflow_view_warmups": plan["workflow_view_warmups"],
                    "document_id": document_id,
                    "agents_payload_bytes": len(agents_result.body),
                    "documents_payload_bytes": len(documents_result.body),
                    "document_content_bytes": len(document_result.body),
                    "workflow_payload_bytes": len(workflow_result.body),
                    "reviews_payload_bytes": len(reviews_result.body),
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
                        timeout=30.0 if quick else 120.0,
                    )
                    layout_report, layout_error = run_measure_layout(
                        repo_root=REPO_ROOT,
                        cwd=node_data_dir,
                        node_path=node_path,
                        samples=measure_layout_samples,
                        warmup=measure_layout_warmup,
                        timeout=30.0 if quick else 90.0,
                    )
                else:
                    node_error = (
                        "Node.js runtime unavailable (preflight Q-001); frontend render metrics unverified."
                    )
                    layout_error = node_error
            else:
                node_error = "; ".join(payload_errors)
                layout_error = node_error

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
        runner_large = phase2.CountingRunner()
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

        # ---- bounded long-objective workflow workload (T-061 objective growth)
        long_objective_workload = _measure_long_objective_workload(
            root_long_objective,
            static_root,
            objective_chars=LONG_OBJECTIVE_CHARS_PER_TASK,
            samples=samples,
            warmup=warmup,
            concurrency=concurrency,
        )
        long_objective_workload["fixture_build_ms"] = long_build_ms
        long_objective_workload["fixture_info"] = dict(long_fixture_info)
        workflow_metric["details"]["long_objective_workload"] = long_objective_workload

        # ---- Phase 2 Node metrics (retained) + Phase 3 Node/layout metrics
        metrics.extend(
            _node_metrics_from_report(
                node_report,
                node_error=node_error,
                node_available=node_available,
                payload_details=payload_details,
                quick=quick,
            )
        )
        metrics.extend(
            _phase3_node_metrics_from_report(
                node_report,
                node_error=node_error,
                node_available=node_available,
                quick=quick,
            )
        )
        metrics.extend(
            _measure_layout_metrics(
                layout_report,
                layout_error=layout_error,
                node_available=node_available,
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
        measured_budget_ids = [metric["id"] for metric in metrics]
        report = {
            "schema_version": 1,
            "tool": "dashboard-perf-bench",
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
                "canonical": "PYTHONDONTWRITEBYTECODE=1 python3 -B dashboard/tests/perf_bench.py --json",
                "quick_validation": "PYTHONDONTWRITEBYTECODE=1 python3 -B dashboard/tests/perf_bench.py --json --quick",
                "measure_layout": "node dashboard/tests/frontend/measure_layout.mjs --json",
                "browser_harness": "python3 -B dashboard/tests/frontend/run_browser_harness.py (open /frontend/perf_harness.html)",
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
                "http_status_validation": "every measured response status and envelope/payload fields validated; expected statuses recorded",
                "percentile_method": "nearest-rank index ceil(p/100*n)-1",
                "body_bytes": "exact HTTP Content-Length/body byte length of canonical response; checked against payload ceilings",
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
                    "filter_transform_samples": filter_transform_samples,
                    "filter_ui_iterations": filter_ui_iterations,
                    "filter_warmups": filter_warmups,
                    "filter_queries": {"a": FILTER_QUERY, "b": FILTER_QUERY_ALT},
                    "filter_workload": (
                        "live 300-task /workflow payload cloned in memory with deterministic objective-only markers: "
                        "query A matches 150 tasks, query B matches 60 tasks, remaining 90 match neither; alternating "
                        "states differ and are both materially < 300"
                    ),
                    "workflow_view_iterations": workflow_view_iterations,
                    "workflow_view_warmups": plan["workflow_view_warmups"],
                    "sample_plan": plan,
                    "method": (
                        "temporary Node harness importing dashboard/static/js ES modules with deterministic fake DOM; "
                        "Phase 2 markdown/activity/agents/documents/SSE polling retained from T-022A methodology; "
                        "Phase 3 workflow filter transform and integrated filter/UI update use selective objective-only "
                        "queries (150 vs 60 matched) with warmup, asserting matchedCount changes, graphRenderCount/"
                        "tableUpdateCount/viewStateUpdates increments and per-iteration DOM stats; benchmark frontend "
                        "timings remain Node fake-DOM, not real browser paint; headless Chromium validation of "
                        "perf_harness.html (layout/integrated render path) is executed separately by test_performance.py "
                        "and recorded in performance.md; no real-browser filter-inclusive timing is claimed"
                    ),
                },
                "workflow_layout": {
                    "harness": "dashboard/tests/frontend/measure_layout.mjs (Node CLI using fixture_loader.mjs + dag-layout.mjs + dag-render.mjs)",
                    "samples": measure_layout_samples,
                    "warmup": measure_layout_warmup,
                    "mode_warmups": {
                        "expanded": 0,
                        "collapsed": min(1, measure_layout_warmup),
                        "progressive": min(1, measure_layout_warmup),
                    },
                    "mode_warmup_note": (
                        "measure_layout.mjs warms layout by --warmup and warms collapsed/progressive render modes "
                        "by min(1, --warmup), but expanded is the first render mode and uses zero warmup; measured "
                        "n is preserved for every mode"
                    ),
                    "modes": ["expanded", "collapsed", "progressive"],
                    "budgets_ms": {
                        "layout": LAYOUT_300_NODES_BUDGET_MS,
                        "integrated_render": INITIAL_RENDER_300_NODES_BUDGET_MS,
                    },
                    "dom_caps": {
                        "graph": GRAPH_DOM_ELEMENT_CAP,
                        "table": TABLE_DOM_ELEMENT_CAP,
                    },
                    "method": (
                        "Node fake DOM measure_layout.mjs run with --json --samples N --warmup M; "
                        "renderIntegratedWorkflow for expanded/collapsed/progressive with expanded 0 warmup and "
                        "collapsed/progressive min(1,M) warmup; performance.now(); browser equivalent "
                        "/frontend/perf_harness.html uses real DOM and the same module (validated headlessly by "
                        "test_performance.py when preinstalled Chromium is available)"
                    ),
                },
                "quick": quick,
            },
            "fixtures": {
                "twenty_projects": fixture_20_summary,
                "large": fixture_large_summary,
                "node_payloads": payload_details,
                "workflow_layout": {
                    "harness_report": layout_report,
                    "error": layout_error,
                },
                "workflow_long_objective": long_objective_workload,
            },
            "q004_status": {
                "discovery_status": "PENDING_MEASUREMENT",
                "discovery_file_modified": False,
                "discovery_read_performed": False,
                "discovery_status_source": (
                    "immutable planning caveat documented in performance.md; perf_bench does not read real "
                    ".autonomous/** (security boundary)"
                ),
                "discovery_status_caveat": (
                    "PLANNING/discovery.json Q-004 remains PENDING_MEASUREMENT at the orchestration layer and is "
                    "not modified or read at runtime by this benchmark; measurement completeness below is reported "
                    "independently and must be reconciled by the orchestrator/planner."
                ),
                "measurement_complete": True,
                "all_budgets_met": not misses and not unverified,
                "long_objective_workload_passed": long_objective_workload.get("passed") is True,
                "measured_budget_ids": sorted(set(measured_budget_ids)),
                "missed_budget_ids": misses,
                "unverified_ids": unverified,
                "recommended_resolution": (
                    "T-064 records measured Phase 2+3 budget results in dashboard/evidence/performance.md; "
                    "update discovery.json Q-004 via the orchestrator/planner (T-064 does not edit .autonomous; "
                    "discovery remains the immutable PENDING_MEASUREMENT caveat in this report)."
                ),
            },
            "results": metrics,
            "limitations": [
                (
                    "Benchmark frontend timings use Node fake DOM, not real browser layout/paint. The owned "
                    "restricted perf_harness.html is executed headlessly in preinstalled Chromium by "
                    "test_performance.py (stdlib CDP) for real-DOM layout/integrated render timing and DOM "
                    "counts recorded in performance.md; no real-browser filter-inclusive full-view timing is "
                    "claimed."
                ),
                (
                    "T-061 long-objective payload growth: bounded 300-task workload with "
                    f"{LONG_OBJECTIVE_CHARS_PER_TASK}-char objectives measured {long_objective_workload.get('payload_bytes')} "
                    f"bytes / 1,048,576 and p95 {long_objective_workload.get('p95_ms')} ms / "
                    f"{LONG_OBJECTIVE_P95_BUDGET_MS} ms (status {long_objective_workload.get('status')}); "
                    "node.objective remains verbatim with no server-side length cap, so objectives much longer "
                    "than this bounded workload remain a documented residual risk in performance.md."
                ),
                (
                    "Q-004 immutable caveat: discovery.json Q-004 remains PENDING_MEASUREMENT; this benchmark "
                    "reports measurement_complete/all_budgets_met without reading or editing real .autonomous/**."
                ),
                "measure_layout.mjs / scale-300 fixture use the canonical 300-task/20-wave JSON fixture read-only; no repository or evidence files are written by the benchmark.",
                "If a metric is marked unverified, no pass is claimed for it; see metric limitation. Misses include explicit failures and mitigation.",
            ],
            "quick_mode": quick,
        }
        return report
    finally:
        temp_dir.cleanup()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Dashboard full performance benchmark (Phase 2 + Phase 3)")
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
            "tool": "dashboard-perf-bench",
            "status": "error",
            "error": f"{type(exc).__name__}: {exc}",
        }
        sys.stdout.write(json.dumps(payload, sort_keys=True, ensure_ascii=False) + "\n")
        return 1
    sys.stdout.write(json.dumps(report, sort_keys=True, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
