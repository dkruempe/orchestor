/**
 * Shared Phase 3 DAG model, layout and filter frontend cases.
 *
 * Environment-neutral: runs in Node via `node --test` and in the restricted
 * browser test harness. The canonical 300-task/20-wave fixture is loaded only
 * through T-007's public `fixture_loader.mjs` (`loadScaleFixture`, read-only);
 * no repository writes, network access or third-party dependencies are used.
 */
import {
  assertDeepEqual,
  assertEqual,
  assertFalse,
  assertIncludes,
  assertTrue,
} from "../testkit.mjs";
import { loadScaleFixture } from "../fixture_loader.mjs";
import {
  NO_PLAN_MESSAGE,
  SERIALIZATION_LEGEND,
  TASK_STATUSES,
  buildDagModel,
  buildSearchText,
  buildWorkflowModel,
  escapeHtml,
} from "../../../static/js/dag-model.mjs";
import {
  DAG_LAYOUT_BUDGET_MS,
  DAG_LAYOUT_VERSION,
  SEMANTIC_ZOOM,
  getSemanticZoomLevel,
  layoutDag,
  normalizeCollapseState,
} from "../../../static/js/dag-layout.mjs";
import {
  DEFAULT_FILTERS,
  FILTER_BUDGET_MS,
  FILTERED_EMPTY_MESSAGE,
  FILTER_SEARCH_FIELDS,
  applyFilters,
  buildFilterChips,
  buildFilterFacets,
  buildNodeSearchText,
  clearFilter,
  clearFilters,
  countActiveFilters,
  createFilterUrlState,
  createFilters,
  filterWorkflow,
  hasActiveFilters,
  normalizeSearchText,
  parseFilters,
  preserveStateAcrossRefresh,
  serializeFilters,
  updateFilter,
} from "../../../static/js/filters.mjs";

function cloneJson(value) {
  return JSON.parse(JSON.stringify(value));
}

function nowMs() {
  if (globalThis.performance && typeof globalThis.performance.now === "function") {
    return globalThis.performance.now();
  }
  return Date.now();
}

function measureBest(fn, { warmup = 2, iterations = 7 } = {}) {
  for (let i = 0; i < warmup; i += 1) {
    fn();
  }
  const samples = [];
  let last = null;
  for (let i = 0; i < iterations; i += 1) {
    const start = nowMs();
    last = fn();
    const elapsed = nowMs() - start;
    samples.push(elapsed);
  }
  samples.sort((a, b) => a - b);
  const best = samples[0];
  const median = samples[Math.floor(samples.length / 2)];
  return { best, median, max: samples[samples.length - 1], result: last };
}

function collectHtmlStrings(value, path = "", out = []) {
  if (typeof value === "string") {
    if (/(?:Html|HTML)$/.test(path)) {
      out.push({ path, value });
    }
    return out;
  }
  if (Array.isArray(value)) {
    value.forEach((item, index) => collectHtmlStrings(item, `${path}[${index}]`, out));
    return out;
  }
  if (value && typeof value === "object") {
    for (const [key, item] of Object.entries(value)) {
      collectHtmlStrings(item, path ? `${path}.${key}` : key, out);
    }
  }
  return out;
}

function makeXssWorkflow() {
  const payload = `<script>alert("xss")</script><img src=x onerror="alert(1)">`;
  return {
    project_id: "xss-project",
    stage: "EXECUTING",
    plan_version: 1,
    approved_plan_version: 1,
    current_wave: "W1",
    has_plan: true,
    plan_status: "LOADED",
    empty_message: null,
    wave_order: ["W1"],
    nodes: [
      {
        id: "T-1",
        title: `Title ${payload}`,
        objective: `javascript:alert(1) data:text/html,${payload}`,
        wave: "W1",
        status: "PENDING",
        freshness: {
          state: "WAITING",
          reason: "pending_task",
          evidence_at: null,
          thresholds: { active_ttl_seconds: 120, stale_ttl_seconds: 600 },
        },
        agent_profile: "backend-engineer",
        agent: "backend-engineer",
        assignment_override: {
          from: "backend-engineer",
          to: "backend-engineer",
          reason: `Override ${payload}`,
        },
        model: "provider/model#default",
        model_lock_version: 1,
        model_verification: "CONFIGURATION_VERIFIED",
        complexity: "high",
        risk: "medium",
        owned_paths: [`generated/${payload}/file.js`],
        depends_on: [],
        dependents: [],
        testing_required: true,
        review_required: true,
        attempts: 0,
        started_at: null,
        completed_at: null,
        review_gate_summary: {
          wave_id: "W1",
          gate_status: "PENDING",
          required_dimensions: ["code"],
          missing_dimensions: ["code"],
          failed_dimensions: [],
          effective_open_blocking_findings_count: 0,
        },
      },
    ],
    edges: [],
    wave_edges: [],
    waves: [
      {
        id: "W1",
        objective: `Wave objective ${payload}`,
        status: "IN_PROGRESS",
        depends_on: [],
        task_ids: ["T-1"],
        generation: 1,
        plan_review_gates: ["code"],
        required_dimensions: ["code"],
        gate_summary: {
          scope: "execution",
          plan_version: 1,
          wave: "W1",
          wave_generation: 1,
          round: null,
          required_dimensions: ["code"],
          dimensions: { code: { verdict: "MISSING", review_ids: [] } },
          present_dimensions: [],
          missing_dimensions: ["code"],
          failed_dimensions: [],
          gate_status: "PENDING",
          scoped_review_ids: [],
          scoped_open_findings: [],
          scoped_open_findings_count: 0,
          effective_open_blocking_findings: [],
          effective_open_blocking_findings_count: 0,
          effective_scope: "wave_id_wide_across_generations",
          derived: true,
        },
        is_current: true,
        started_at: null,
        accepted_at: null,
        agent_assignment_summary: {
          by_agent: { "backend-engineer": 1 },
          by_profile: { "backend-engineer": 1 },
          overrides: 1,
        },
      },
    ],
    agent_assignments: [
      {
        task_id: "T-1",
        wave: "W1",
        agent_profile: "backend-engineer",
        agent: "backend-engineer",
        assignment_override: {
          from: "backend-engineer",
          to: "backend-engineer",
          reason: `Override ${payload}`,
        },
        model: "provider/model#default",
        model_lock_version: 1,
        model_verification: "CONFIGURATION_VERIFIED",
        status: "PENDING",
      },
    ],
    freshness_summary: {
      evaluated_at: "2026-12-30T12:05:00+00:00",
      thresholds: { active_ttl_seconds: 120, stale_ttl_seconds: 600 },
      total_tasks: 1,
      counts: {
        ACTIVE: 0,
        WAITING: 1,
        IDLE: 0,
        COMPLETED: 0,
        FAILED: 0,
        BLOCKED: 0,
        REVIEWING: 0,
        STALE: 0,
        UNKNOWN: 0,
      },
    },
    derived: true,
    authority_note: "Derived workflow view; authoritative enforcement remains in orchestration/orchctl.py.",
  };
}

function makeSmallWorkflow() {
  const fresh = (state, reason) => ({
    state,
    reason,
    evidence_at: null,
    thresholds: { active_ttl_seconds: 120, stale_ttl_seconds: 600 },
  });
  const makeNode = (id, wave, dependsOn, status, freshnessState) => ({
    id,
    title: `Task ${id}`,
    wave,
    status,
    freshness: fresh(freshnessState, `${freshnessState.toLowerCase()}_reason`),
    agent_profile: "backend-engineer",
    agent: status === "PENDING" ? null : "backend-engineer",
    assignment_override: null,
    model: null,
    model_lock_version: null,
    model_verification: null,
    complexity: "medium",
    risk: "medium",
    owned_paths: [`src/${id}.js`],
    depends_on: dependsOn,
    dependents: [],
    testing_required: true,
    review_required: true,
    attempts: status === "PENDING" ? 0 : 1,
    started_at: null,
    completed_at: null,
    review_gate_summary: {
      wave_id: wave,
      gate_status: "PENDING",
      required_dimensions: ["code"],
      missing_dimensions: ["code"],
      failed_dimensions: [],
      effective_open_blocking_findings_count: 0,
    },
  });
  return {
    project_id: "small-project",
    stage: "EXECUTING",
    plan_version: 2,
    approved_plan_version: 2,
    current_wave: "W2",
    has_plan: true,
    plan_status: "LOADED",
    empty_message: null,
    wave_order: ["W1", "W2"],
    nodes: [
      makeNode("T-001", "W1", ["T-002", "T-GHOST"], "COMPLETED", "COMPLETED"),
      makeNode("T-002", "W1", ["T-001"], "PENDING", "WAITING"),
      makeNode("T-003", "W2", ["T-001"], "FAILED", "FAILED"),
      makeNode("T-004", "W2", ["T-MISSING"], "BLOCKED", "BLOCKED"),
    ],
    edges: [
      { id: "task_dependency:T-001->T-002", source: "T-001", target: "T-002", kind: "task_dependency" },
      { id: "task_dependency:T-002->T-001", source: "T-002", target: "T-001", kind: "task_dependency" },
      { id: "task_dependency:T-001->T-003", source: "T-001", target: "T-003", kind: "task_dependency" },
      { id: "task_dependency:T-GHOST->T-001", source: "T-GHOST", target: "T-001", kind: "task_dependency" },
      { id: "task_dependency:T-002->T-MISSING", source: "T-002", target: "T-MISSING", kind: "task_dependency" },
    ],
    wave_edges: [
      { source: "W1", target: "W2", kind: "wave_dependency" },
      { source: "W1", target: "W-GHOST", kind: "wave_dependency" },
      { source: "W-GHOST", target: "W2", kind: "wave_dependency" },
    ],
    waves: [
      {
        id: "W1",
        objective: "Wave one",
        status: "ACCEPTED",
        depends_on: [],
        task_ids: ["T-001", "T-002"],
        generation: 1,
        plan_review_gates: ["code"],
        required_dimensions: ["code"],
        gate_summary: { gate_status: "PASS", required_dimensions: ["code"], missing_dimensions: [], failed_dimensions: [], effective_open_blocking_findings_count: 0 },
        is_current: false,
        started_at: null,
        accepted_at: "2026-12-30T12:00:00+00:00",
        agent_assignment_summary: { by_agent: { "backend-engineer": 1 }, by_profile: { "backend-engineer": 2 }, overrides: 0 },
      },
      {
        id: "W2",
        objective: "Wave two",
        status: "IN_PROGRESS",
        depends_on: ["W1", "W-GHOST"],
        task_ids: ["T-003", "T-004"],
        generation: 1,
        plan_review_gates: ["code"],
        required_dimensions: ["code"],
        gate_summary: { gate_status: "PENDING", required_dimensions: ["code"], missing_dimensions: ["code"], failed_dimensions: [], effective_open_blocking_findings_count: 0 },
        is_current: true,
        started_at: null,
        accepted_at: null,
        agent_assignment_summary: { by_agent: { "backend-engineer": 2 }, by_profile: { "backend-engineer": 2 }, overrides: 0 },
      },
    ],
    agent_assignments: [],
    freshness_summary: {
      evaluated_at: "2026-12-30T12:05:00+00:00",
      thresholds: { active_ttl_seconds: 120, stale_ttl_seconds: 600 },
      total_tasks: 4,
      counts: {
        ACTIVE: 0,
        WAITING: 1,
        IDLE: 0,
        COMPLETED: 1,
        FAILED: 1,
        BLOCKED: 1,
        REVIEWING: 0,
        STALE: 0,
        UNKNOWN: 0,
      },
    },
    derived: true,
    authority_note: "Derived workflow view.",
  };
}

export const cases = [
  {
    name: "dag model: canonical 300-task/20-wave fixture counts, topology and required fields",
    async fn() {
      const fixture = await loadScaleFixture();
      const model = buildDagModel(fixture);
      assertTrue(model.hasPlan, "fixture has a plan");
      assertFalse(model.noPlan, "fixture is not no-plan");
      assertFalse(model.isEmpty, "fixture is not empty");
      assertEqual(model.nodes.length, 300, "node count");
      assertEqual(model.counts.nodes, 300, "counts.nodes");
      assertEqual(model.waves.length, 20, "wave count");
      assertEqual(model.counts.waves, 20, "counts.waves");
      assertEqual(model.waveOrder.length, 20, "wave order length");
      assertEqual(model.waveOrder[0], "W1", "first wave");
      assertEqual(model.waveOrder[19], "W20", "last wave");
      assertEqual(model.currentWave, "W20", "current wave");
      assertEqual(model.edges.length, 299, "task edge count");
      assertEqual(model.counts.edges, 299, "counts.edges");
      assertEqual(model.waveEdges.length, 19, "wave edge count");
      assertEqual(model.counts.waveEdges, 19, "counts.waveEdges");
      assertEqual(model.agentAssignments.length, 300, "agent assignments");
      assertEqual(model.counts.overrides, 22, "override count");
      assertEqual(model.planVersion, 1, "plan version");
      assertEqual(model.stage, "EXECUTING", "stage");
      assertEqual(model.counts.status, fixture.counts.status, "status counts match fixture");
      assertEqual(model.counts.freshness, fixture.counts.freshness, "freshness counts match fixture");
      assertEqual(model.freshnessSummary.counts, fixture.counts.freshness, "freshness summary counts");
      assertEqual(model.freshnessSummary.totalTasks, 300, "freshness total");
      assertEqual(model.waves.every((wave) => wave.task_ids.length === 15), true, "15 tasks per wave");
      assertEqual(model.waves.filter((wave) => wave.isCurrent).map((wave) => wave.id), ["W20"], "only W20 current");
      assertEqual(model.waves[19].gateStatus, "PENDING", "current wave gate pending");
      assertEqual(model.waves[0].gateStatus, "PASS", "accepted wave gate pass");

      // canonical nodes sorted by id; edges sorted by source/target, only existing endpoints
      const ids = model.nodes.map((node) => node.id);
      const sortedIds = ids.slice().sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
      assertEqual(ids, sortedIds, "nodes sorted by id");
      const edgeIds = model.edges.map((edge) => `${edge.source}->${edge.target}`);
      const sortedEdgeIds = edgeIds.slice().sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
      assertEqual(edgeIds, sortedEdgeIds, "edges sorted by source/target");
      const idSet = new Set(ids);
      assertTrue(model.edges.every((edge) => idSet.has(edge.source) && idSet.has(edge.target)), "all task edges reference existing nodes");
      assertTrue(
        model.waveEdges.every((edge) => model.waveOrder.includes(edge.source) && model.waveOrder.includes(edge.target)),
        "all wave edges reference existing waves",
      );

      assertEqual(model.tableRows.length, 300, "table row count");
      assertEqual(model.table.rowCount, 300, "table metadata count");
      assertEqual(model.tableRows[0].id, "T-001", "first table row follows wave order");
      assertEqual(model.tableRows[1].id, "T-002", "second table row");
      assertEqual(model.tableRows[15].id, "T-016", "row 16 starts W2");
      const row287 = model.tableRows.find((row) => row.id === "T-287");
      assertEqual(row287.freshness, "ACTIVE", "table row freshness");
      assertEqual(row287.status, "IN_PROGRESS", "table row status");
      assertEqual(row287.freshnessReason, "fresh_evidence_within_active_ttl", "table row reason");
      assertEqual(row287.lastEvidenceAt, "2026-12-30T12:04:52+00:00", "table row last evidence");

      // required node fields
      const t001 = model.nodeById["T-001"];
      for (const key of [
        "id",
        "title",
        "wave",
        "status",
        "freshness",
        "reason",
        "lastEvidenceAt",
        "lastEvidenceLabel",
        "agent_profile",
        "agent",
        "assignment_override",
        "model",
        "model_lock_version",
        "model_verification",
        "complexity",
        "risk",
        "owned_paths",
        "depends_on",
        "dependents",
        "testing_required",
        "review_required",
        "attempts",
        "review_gate_summary",
      ]) {
        assertTrue(Object.prototype.hasOwnProperty.call(t001, key), `node field ${key}`);
      }
      assertEqual(t001.id, "T-001", "T-001 id");
      assertEqual(t001.status, "COMPLETED", "T-001 status");
      assertEqual(t001.freshnessState, "COMPLETED", "T-001 freshness");
      assertEqual(t001.reason, "task_completed_no_pending_gate", "T-001 freshness reason");
      assertEqual(t001.lastEvidenceAt, "2026-12-30T12:01:02+00:00", "T-001 last evidence");
      assertEqual(t001.agent_profile, "backend-engineer", "T-001 profile");
      assertEqual(t001.agent, "backend-engineer", "T-001 agent");
      assertEqual(t001.review_gate_summary.gate_status, "PASS", "T-001 gate");
      assertEqual(t001.review_gate_summary.required_dimensions, ["code", "testing", "security"], "gate dims");
      assertEqual(t001.owned_paths, fixture.nodes[0].owned_paths, "owned paths copied");
      assertEqual(t001.depends_on, [], "T-001 deps");
      assertEqual(t001.dependents, ["T-002", "T-016"], "T-001 dependents");
      assertEqual(t001.attempts, 1, "T-001 attempts");
      assertIncludes(t001.freshness.limitation, "not proven process liveness", "freshness limitation");

      const t002 = model.nodeById["T-002"];
      assertEqual(t002.agent_profile, "frontend-engineer", "T-002 profile");
      assertEqual(t002.agent, "test-engineer", "T-002 assigned agent");
      assertEqual(t002.hasOverride, true, "T-002 override flag");
      assertIncludes(t002.assignmentOverride.reason, "fixture profile substitution", "override reason");
      assertIncludes(t002.assignmentLabel, "frontend-engineer → test-engineer", "override label");

      const t287 = model.nodeById["T-287"];
      assertEqual(t287.freshnessState, "ACTIVE", "T-287 ACTIVE");
      assertEqual(t287.reason, "fresh_evidence_within_active_ttl", "T-287 reason");
      assertEqual(t287.lastEvidenceAt, "2026-12-30T12:04:52+00:00", "T-287 evidence");
      assertEqual(t287.model_verification, "VERIFIED", "T-287 model verification");
      assertIncludes(t287.modelVerification.limitation, "not provider-side attestation", "VERIFIED limitation");

      const t286 = model.nodeById["T-286"];
      assertEqual(t286.freshnessState, "REVIEWING", "T-286 REVIEWING");
      assertEqual(t286.gateStatus, "PENDING", "T-286 gate pending");
      const t289 = model.nodeById["T-289"];
      assertEqual(t289.status, "FAILED", "T-289 failed");
      const t290 = model.nodeById["T-290"];
      assertEqual(t290.status, "BLOCKED", "T-290 blocked");
      const t300 = model.nodeById["T-300"];
      assertEqual(t300.agent, null, "T-300 unassigned");
      assertEqual(t300.agent_profile, "test-engineer", "T-300 profile");

      // waves and gate/agent summaries
      const w20 = model.waveById["W20"];
      assertEqual(w20.isCurrent, true, "W20 current flag");
      assertEqual(w20.status, "IN_PROGRESS", "W20 status");
      assertEqual(w20.gate_summary.gate_status, "PENDING", "W20 gate");
      assertEqual(w20.gate_summary.missing_dimensions, ["code", "testing", "security"], "W20 missing dims");
      assertEqual(w20.gate_summary.effective_open_blocking_findings_count, 0, "W20 effective findings");
      assertEqual(w20.agent_assignment_summary.by_profile["backend-engineer"], 2, "W20 by_profile");
      assertEqual(w20.agent_assignment_summary.overrides, 0, "W20 overrides");
      assertEqual(w20.depends_on, ["W19"], "W20 wave dependency");
      assertEqual(model.gateSummaryByWave.W20.gateStatus, "PENDING", "gate map W20");
      assertEqual(model.gateCounts.waves, { PASS: 19, FAIL: 0, PENDING: 1, MISSING: 0 }, "wave gate counts");
      assertEqual(model.assignmentOverrides.length, 22, "override list");
      assertEqual(model.assignmentOverrides[0].task_id, "T-002", "first override task");

      // labels and limitations
      assertEqual(model.labels.freshness.length, 9, "nine freshness labels");
      assertEqual(model.labels.gates.length, 4, "four gate labels");
      assertEqual(model.labels.legend.serialization, SERIALIZATION_LEGEND, "serialization legend present");
      assertIncludes(model.labels.limitations.serialization, "not proof of parallel execution", "no false parallelism");
      assertIncludes(model.authorityNote, "authoritative lifecycle and gate enforcement", "authority note");
      assertEqual(TASK_STATUSES.length, 5, "task status list");
      assertEqual(model.version, "1.0", "model version");
    },
  },
  {
    name: "dag model: deterministic normalization and no input mutation",
    async fn() {
      const fixture = await loadScaleFixture();
      const snapshot = JSON.stringify({
        nodes: fixture.nodes.map((node) => [node.id, node.status, node.title]),
        edges: fixture.edges,
        waveEdges: fixture.wave_edges,
        waves: fixture.waves.map((wave) => [wave.id, wave.status, wave.task_ids]),
      });
      const first = buildDagModel(fixture);
      const second = buildWorkflowModel(cloneJson(fixture));
      const after = JSON.stringify({
        nodes: fixture.nodes.map((node) => [node.id, node.status, node.title]),
        edges: fixture.edges,
        waveEdges: fixture.wave_edges,
        waves: fixture.waves.map((wave) => [wave.id, wave.status, wave.task_ids]),
      });
      assertEqual(after, snapshot, "fixture input was not mutated");
      assertDeepEqual(first.nodes.map((node) => node.id), second.nodes.map((node) => node.id), "deterministic node order");
      assertDeepEqual(first.edges, second.edges, "deterministic edges");
      assertDeepEqual(first.waveEdges, second.waveEdges, "deterministic wave edges");
      assertDeepEqual(first.tableRows, second.tableRows, "deterministic table rows");
      assertDeepEqual(first.counts, second.counts, "deterministic counts");
      assertDeepEqual(first.gateSummaries, second.gateSummaries, "deterministic gate summaries");
      assertDeepEqual(first.agentAssignments, second.agentAssignments, "deterministic assignments");
      assertEqual(JSON.stringify(first.nodeById["T-287"]), JSON.stringify(second.nodeById["T-287"]), "node normalization deterministic");
    },
  },
  {
    name: "dag layout: deterministic wave lanes, bounds, edges and semantic zoom metadata",
    async fn() {
      const fixture = await loadScaleFixture();
      const model = buildDagModel(fixture);
      const first = layoutDag(model);
      const second = layoutDag(model);
      assertEqual(first.version, DAG_LAYOUT_VERSION, "layout version");
      assertEqual(first.lanes.length, 20, "20 wave lanes");
      assertDeepEqual(first.lanes.map((lane) => lane.id), model.waveOrder, "lane order equals wave order");
      assertTrue(first.lanes.every((lane) => lane.taskCount === 15), "each lane has 15 tasks");
      assertEqual(first.nodes.length, 300, "layout visible nodes");
      assertEqual(first.counts.visibleNodes, 300, "layout counts visible nodes");
      assertEqual(first.edges.length, 299, "layout rendered edges");
      assertEqual(first.waveEdges.length, 19, "layout wave edges");
      assertEqual(first.topologicalOrder.length, 300, "topological order includes all nodes");
      assertEqual(new Set(first.topologicalOrder).size, 300, "topological order unique");
      assertEqual(first.cyclicNodeIds, [], "fixture has no cycles");
      assertEqual(first.serialization.nodeOrder.length, 300, "serialization node order");
      assertEqual(first.serialization.topologySignature, second.topologySignature, "topology signature stable");
      assertEqual(JSON.stringify(first.positions), JSON.stringify(second.positions), "positions deterministic");
      assertEqual(JSON.stringify(first.edges), JSON.stringify(second.edges), "edge paths deterministic");
      assertEqual(JSON.stringify(first.lanes), JSON.stringify(second.lanes), "lanes deterministic");
      assertEqual(JSON.stringify(first.waveEdges), JSON.stringify(second.waveEdges), "wave edges deterministic");

      // stable positions within bounds, finite SVG path metadata
      assertTrue(Number.isFinite(first.bounds.width) && first.bounds.width > 0, "canvas width finite");
      assertTrue(Number.isFinite(first.bounds.height) && first.bounds.height > 0, "canvas height finite");
      assertTrue(first.bounds.width <= 4096, "canvas width bounded");
      assertTrue(first.bounds.height <= 12000, "canvas height bounded for 20 waves");
      for (const node of first.nodes) {
        assertTrue(Number.isFinite(node.x) && Number.isFinite(node.y), `finite position ${node.id}`);
        assertTrue(Number.isFinite(node.width) && Number.isFinite(node.height), `finite dimensions ${node.id}`);
        assertTrue(node.x >= 0 && node.y >= 0, `non-negative position ${node.id}`);
        assertTrue(node.x + node.width <= first.bounds.width, `node within width ${node.id}`);
        assertTrue(node.y + node.height <= first.bounds.height, `node within height ${node.id}`);
        assertTrue(Boolean(first.positions[node.id]), `positions map has ${node.id}`);
        assertEqual(typeof node.ariaLabel, "string", "node aria label");
        assertEqual(typeof node.activeLabelHtml, "string", "node active label html");
      }
      for (const lane of first.lanes) {
        assertTrue(lane.x >= 0 && lane.y >= 0, `lane position ${lane.id}`);
        assertTrue(lane.x + lane.width <= first.bounds.width, `lane width within bounds ${lane.id}`);
        assertTrue(lane.y + lane.height <= first.bounds.height, `lane height within bounds ${lane.id}`);
        assertEqual(lane.nodeIds.length, 15, `lane node ids ${lane.id}`);
        assertEqual(lane.rows.length, 15, `lane row metadata ${lane.id}`);
        assertEqual(lane.isCurrent, lane.id === "W20", `lane current flag ${lane.id}`);
      }
      for (const edge of first.edges) {
        assertTrue(typeof edge.d === "string" && edge.d.startsWith("M "), `edge path ${edge.id}`);
        assertFalse(edge.d.includes("NaN") || edge.d.includes("undefined"), `finite path ${edge.id}`);
        assertTrue(Number.isFinite(edge.x1) && Number.isFinite(edge.y1), `edge start ${edge.id}`);
        assertTrue(Number.isFinite(edge.x2) && Number.isFinite(edge.y2), `edge end ${edge.id}`);
        assertTrue(Boolean(edge.sourceWave) && Boolean(edge.targetWave), `edge lane info ${edge.id}`);
        assertEqual(edge.crossWave, edge.sourceWave !== edge.targetWave, `crossWave flag ${edge.id}`);
      }
      for (const edge of first.waveEdges) {
        assertTrue(typeof edge.d === "string" && edge.d.startsWith("M "), `wave edge path ${edge.source}->${edge.target}`);
        assertFalse(edge.d.includes("NaN"), "finite wave edge path");
        assertTrue(Boolean(edge.sourceLaneId) && Boolean(edge.targetLaneId), "wave edge lane ids");
      }

      // semantic zoom and label simplification metadata
      assertEqual(getSemanticZoomLevel(0.4).level, "overview", "overview zoom");
      assertEqual(getSemanticZoomLevel(0.4).labelMode, "id-only", "overview label mode");
      assertEqual(getSemanticZoomLevel(0.7).level, "compact", "compact zoom");
      assertEqual(getSemanticZoomLevel(1.2).level, "detail", "detail zoom");
      assertEqual(SEMANTIC_ZOOM.minZoom, 0.25, "min zoom");
      assertEqual(SEMANTIC_ZOOM.maxZoom, 3, "max zoom");
      const overview = layoutDag(model, { zoom: 0.4 });
      const detail = layoutDag(model, { zoom: 1.2 });
      assertEqual(overview.semanticZoom.level, "overview", "layout overview metadata");
      assertEqual(overview.nodes[0].activeLabel, "T-001", "overview simplifies label to id");
      assertIncludes(detail.nodes[0].activeLabel, "T-001", "detail label includes id");
      assertIncludes(detail.nodes[0].activeLabel, "Fixture task T-001", "detail label includes title");
      assertEqual(JSON.stringify(overview.positions), JSON.stringify(detail.positions), "zoom does not move positions");
      assertEqual(overview.topologySignature, detail.topologySignature, "zoom does not change topology signature");

      // legend/serialization metadata: waves are not proof of parallel execution
      assertEqual(first.legend.parallelExecutionImplied, false, "no false parallelism");
      assertEqual(first.legend.dashboardScheduling, false, "no scheduling claim");
      assertEqual(first.axes.timeAxis, false, "no time axis claim");
      assertEqual(first.axes.parallelExecutionImplied, false, "axes no parallel claim");
      assertIncludes(first.legend.serializationNote, "not proof of parallel execution", "serialization note");

      // iterative cycle handling is deterministic and does not recurse forever
      const cyclicModel = buildDagModel(makeSmallWorkflow());
      const cyclicLayout = layoutDag(cyclicModel);
      assertDeepEqual(
        cyclicLayout.cyclicNodeIds,
        ["T-001", "T-002", "T-003"],
        "unresolved cycle/downstream nodes reported deterministically",
      );
      assertTrue(cyclicLayout.cyclicNodeIds.includes("T-001") && cyclicLayout.cyclicNodeIds.includes("T-002"), "cycle nodes reported");
      assertEqual(cyclicLayout.topologicalOrder.length, 4, "cyclic layout still orders all nodes");
      assertEqual(cyclicLayout.nodes.length, 4, "cyclic layout renders all nodes");
    },
  },
  {
    name: "dag layout: status updates preserve topology positions while topology changes alter signature",
    async fn() {
      const fixture = await loadScaleFixture();
      const baseModel = buildDagModel(fixture);
      const baseLayout = layoutDag(baseModel);
      const updatedRaw = cloneJson(fixture);
      const target = updatedRaw.nodes.find((node) => node.id === "T-287");
      target.status = "COMPLETED";
      target.freshness = {
        state: "COMPLETED",
        reason: "task_completed_no_pending_gate",
        evidence_at: "2026-12-30T12:04:59+00:00",
        thresholds: { active_ttl_seconds: 120, stale_ttl_seconds: 600 },
      };
      target.model_verification = "VERIFIED";
      const updatedModel = buildDagModel(updatedRaw);
      const updatedLayout = layoutDag(updatedModel);
      assertEqual(updatedModel.nodeById["T-287"].status, "COMPLETED", "status updated in place");
      assertEqual(updatedModel.nodeById["T-287"].freshnessState, "COMPLETED", "freshness updated in place");
      assertEqual(updatedModel.counts.status.COMPLETED, 287, "status counts updated");
      assertEqual(updatedLayout.topologySignature, baseLayout.topologySignature, "topology signature unchanged");
      assertEqual(JSON.stringify(updatedLayout.positions), JSON.stringify(baseLayout.positions), "positions preserved on status update");
      assertEqual(updatedLayout.nodes.length, baseLayout.nodes.length, "node count preserved");

      const changedRaw = cloneJson(fixture);
      const removedTarget = changedRaw.edges.find(
        (edge) => edge.source === "T-001" && edge.target === "T-002",
      );
      changedRaw.edges = changedRaw.edges.filter((edge) => edge !== removedTarget);
      const dependent = changedRaw.nodes.find((node) => node.id === "T-002");
      dependent.depends_on = dependent.depends_on.filter((dependency) => dependency !== "T-001");
      const changedModel = buildDagModel(changedRaw);
      const changedLayout = layoutDag(changedModel);
      assertEqual(changedModel.edges.length, 298, "edge removed from changed topology");
      assertTrue(
        changedLayout.topologySignature !== baseLayout.topologySignature,
        "topology change alters signature",
      );
    },
  },
  {
    name: "dag layout: wave and group collapse/expand deterministically hides nodes and edges",
    async fn() {
      const fixture = await loadScaleFixture();
      const model = buildDagModel(fixture);
      const expanded = layoutDag(model);
      const collapsed = layoutDag(model, { collapsedWaveIds: ["W20"] });
      const collapsedAgain = layoutDag(model, { collapsedWaveIds: ["W20"] });
      assertEqual(JSON.stringify(collapsed), JSON.stringify(collapsedAgain), "collapse deterministic");
      assertEqual(collapsed.collapsed.waves, ["W20"], "collapse state echoed");
      assertEqual(collapsed.hiddenNodeIds.length, 15, "W20 nodes hidden");
      assertTrue(collapsed.hiddenNodeIds.includes("T-286"), "T-286 hidden");
      assertTrue(collapsed.hiddenNodeIds.includes("T-300"), "T-300 hidden");
      assertEqual(collapsed.nodes.length, 285, "visible nodes after collapse");
      assertEqual(collapsed.counts.hiddenNodes, 15, "hidden node count");
      const w20Lane = collapsed.lanes.find((lane) => lane.id === "W20");
      assertEqual(w20Lane.collapsed, true, "W20 lane collapsed");
      assertEqual(w20Lane.collapsedBy, "wave", "collapsed by wave");
      assertEqual(w20Lane.nodeIds.length, 0, "collapsed lane hides node ids");
      assertTrue(Boolean(w20Lane.placeholder), "collapsed lane placeholder");
      assertEqual(w20Lane.placeholder.kind, "collapsed-wave", "collapsed placeholder kind");
      assertTrue(collapsed.edges.length < expanded.edges.length, "edges touching collapsed nodes are hidden");
      assertTrue(collapsed.hiddenEdges.length > 0, "hidden edges reported");
      assertEqual(collapsed.edges.length + collapsed.hiddenEdges.length, 299, "edge accounting");
      assertEqual(collapsed.topologySignature, expanded.topologySignature, "collapse does not alter topology signature");
      assertEqual(JSON.stringify(collapsed.positions["T-001"]), JSON.stringify(expanded.positions["T-001"]), "visible positions stable for earlier waves");
      const reExpanded = layoutDag(model, { collapsedWaveIds: [] });
      assertEqual(JSON.stringify(reExpanded.positions), JSON.stringify(expanded.positions), "expand restores baseline positions");

      const groups = [{ id: "G1", label: "Foundation", waveIds: ["W1", "W2"] }];
      const groupCollapsed = layoutDag(model, {
        waveGroups: groups,
        collapsedGroupIds: ["G1"],
      });
      assertEqual(groupCollapsed.groups.length, 1, "one wave group");
      assertEqual(groupCollapsed.groups[0].collapsed, true, "group collapsed");
      assertTrue(Boolean(groupCollapsed.groups[0].placeholder), "group placeholder");
      assertEqual(groupCollapsed.hiddenNodeIds.length, 30, "group hides two waves of nodes");
      assertEqual(groupCollapsed.nodes.length, 270, "visible nodes after group collapse");
      assertEqual(groupCollapsed.lanes.find((lane) => lane.id === "W1").hidden, true, "W1 hidden in collapsed group");
      assertEqual(groupCollapsed.counts.hiddenNodes, 30, "group hidden count");
      const groupCollapseAgain = layoutDag(model, {
        waveGroups: groups,
        collapsedGroupIds: ["G1"],
      });
      assertEqual(JSON.stringify(groupCollapsed), JSON.stringify(groupCollapseAgain), "group collapse deterministic");
      const groupExpanded = layoutDag(model, { waveGroups: groups, collapsedGroupIds: [] });
      assertEqual(groupExpanded.groups[0].collapsed, false, "group expanded");
      assertEqual(groupExpanded.nodes.length, 300, "group expanded shows all nodes");
      assertEqual(normalizeCollapseState({ waves: ["W2", "W1"], groups: ["G1"] }).waves, ["W1", "W2"], "collapse normalization sorted");
    },
  },
  {
    name: "dag layout: unknown dependencies and edges are never fabricated",
    async fn() {
      const model = buildDagModel(makeSmallWorkflow());
      assertEqual(model.nodes.length, 4, "small node count");
      assertEqual(model.edges.length, 3, "only existing task dependency edges survive");
      const edgePairs = model.edges.map((edge) => `${edge.source}->${edge.target}`);
      assertDeepEqual(
        edgePairs,
        ["T-001->T-002", "T-001->T-003", "T-002->T-001"],
        "existing edges only",
      );
      assertFalse(edgePairs.some((pair) => pair.includes("GHOST") || pair.includes("MISSING")), "no fabricated task edges");
      assertEqual(model.droppedEdges.length, 2, "dropped unknown edges reported");
      assertTrue(model.droppedEdges.every((edge) => edge.reason === "unknown_node"), "dropped reason unknown_node");
      assertEqual(model.nodeById["T-001"].depends_on, ["T-002", "T-GHOST"], "missing dependency preserved on node");
      assertEqual(model.nodeById["T-001"].missingDependencies, ["T-GHOST"], "missing dependency reported");
      assertEqual(model.nodeById["T-004"].missingDependencies, ["T-MISSING"], "missing dep T-MISSING reported");
      assertEqual(model.missingDependencies.length, 2, "missing dependencies count");

      assertEqual(model.waveEdges.length, 1, "only existing wave edge survives");
      assertEqual(model.waveEdges[0].source, "W1", "wave edge source");
      assertEqual(model.waveEdges[0].target, "W2", "wave edge target");
      assertEqual(model.droppedWaveEdges.length, 2, "dropped wave edges reported");
      assertEqual(model.waveById.W2.missingDependencies, ["W-GHOST"], "missing wave dependency preserved");
      assertEqual(model.missingWaveDependencies, [{ wave_id: "W2", dependency: "W-GHOST" }], "missing wave deps");

      const layout = layoutDag(model);
      assertEqual(layout.edges.length, 3, "layout renders existing edges only");
      assertEqual(layout.waveEdges.length, 1, "layout renders existing wave edge only");
      assertFalse(
        layout.edges.some((edge) => edge.source.includes("GHOST") || edge.target.includes("MISSING")),
        "layout fabricates no edges",
      );
      assertTrue(layout.cyclicNodeIds.includes("T-001") && layout.cyclicNodeIds.includes("T-002"), "cycle reported without recursion failure");
    },
  },
  {
    name: "dag model: no-plan and empty states are explicit across model, layout and filters",
    async fn() {
      const noPlanPayload = {
        project_id: "empty-project",
        stage: "PLANNING",
        plan_version: 0,
        approved_plan_version: null,
        current_wave: null,
        has_plan: false,
        plan_status: "NO_PLAN",
        empty_message: NO_PLAN_MESSAGE,
        wave_order: [],
        nodes: [],
        edges: [],
        wave_edges: [],
        waves: [],
        agent_assignments: [],
        freshness_summary: {
          evaluated_at: "2026-12-30T12:05:00+00:00",
          thresholds: { active_ttl_seconds: 120, stale_ttl_seconds: 600 },
          total_tasks: 0,
          counts: {
            ACTIVE: 0,
            WAITING: 0,
            IDLE: 0,
            COMPLETED: 0,
            FAILED: 0,
            BLOCKED: 0,
            REVIEWING: 0,
            STALE: 0,
            UNKNOWN: 0,
          },
        },
        derived: true,
        authority_note: "Derived workflow view.",
      };
      const model = buildDagModel(noPlanPayload);
      assertEqual(model.hasPlan, false, "hasPlan false");
      assertEqual(model.noPlan, true, "noPlan true");
      assertEqual(model.isEmpty, true, "isEmpty true");
      assertEqual(model.planStatus, "NO_PLAN", "plan status NO_PLAN");
      assertEqual(model.emptyMessage, NO_PLAN_MESSAGE, "no-plan message");
      assertEqual(model.emptyState.empty, true, "emptyState empty");
      assertEqual(model.emptyState.noPlan, true, "emptyState noPlan");
      assertEqual(model.emptyState.filtered, false, "emptyState not filtered");
      assertEqual(model.nodes.length, 0, "no nodes");
      assertEqual(model.waves.length, 0, "no waves");
      assertEqual(model.edges.length, 0, "no edges");
      assertEqual(model.waveEdges.length, 0, "no wave edges");
      assertEqual(model.tableRows.length, 0, "no table rows");
      assertEqual(model.counts.tasks, 0, "zero task count");
      assertEqual(model.counts.freshness.UNKNOWN, 0, "zero freshness counts");

      const layout = layoutDag(model);
      assertEqual(layout.empty, true, "layout empty flag");
      assertEqual(layout.noPlan, true, "layout noPlan flag");
      assertEqual(layout.lanes.length, 0, "no lanes");
      assertEqual(layout.nodes.length, 0, "no layout nodes");
      assertEqual(layout.edges.length, 0, "no layout edges");
      assertTrue(Number.isFinite(layout.bounds.width) && layout.bounds.width > 0, "bounded empty canvas width");
      assertTrue(Number.isFinite(layout.bounds.height) && layout.bounds.height > 0, "bounded empty canvas height");

      const filtered = filterWorkflow(model, { status: "PENDING" });
      assertEqual(filtered.totalCount, 0, "filtered total 0");
      assertEqual(filtered.matchedCount, 0, "filtered matched 0");
      assertEqual(filtered.isEmpty, true, "filtered isEmpty");
      assertEqual(filtered.isNoPlanEmpty, true, "filtered isNoPlanEmpty");
      assertEqual(filtered.isFilteredEmpty, false, "not classified as filter mismatch when no plan");
      assertEqual(filtered.emptyMessage, NO_PLAN_MESSAGE, "no-plan filter empty message");
      assertEqual(filtered.emptyState.noPlan, true, "filtered emptyState noPlan");

      const nullModel = buildDagModel(null);
      assertEqual(nullModel.noPlan, true, "null payload yields no-plan state");
      assertEqual(nullModel.isEmpty, true, "null payload empty");
      assertEqual(nullModel.emptyMessage, NO_PLAN_MESSAGE, "null payload default message");
      assertEqual(buildDagModel({ has_plan: true, plan_status: "LOADED", nodes: [], waves: [], wave_order: [] }).emptyState.empty, true, "loaded empty plan state");
    },
  },
  {
    name: "dag model/layout: escaping-safe labels for XSS and dangerous URL payloads",
    async fn() {
      const raw = makeXssWorkflow();
      const model = buildDagModel(raw);
      const node = model.nodeById["T-1"];
      const wave = model.waveById.W1;
      assertIncludes(node.title, "<script>", "plain text may contain inert payload text");
      assertIncludes(node.titleHtml, "&lt;script&gt;", "titleHtml escapes markup");
      assertFalse(node.titleHtml.includes("<script"), "titleHtml contains no raw script tag");
      assertFalse(node.titleHtml.includes("<img"), "titleHtml contains no raw img tag");
      assertFalse(node.objectiveHtml.includes("<script"), "objectiveHtml escaped");
      assertFalse(node.displayLabelHtml.includes("<"), "display label html escapes angle brackets");
      assertFalse(node.ariaLabelHtml.includes("<"), "aria label html escapes angle brackets");
      assertFalse(node.owned_paths_html.join(" ").includes("<"), "owned path html escaped");
      assertFalse(wave.objectiveHtml.includes("<"), "wave objective html escaped");
      const edgeModel = buildDagModel({
        ...raw,
        edges: [
          { id: "task_dependency:T-<x>->T-1", source: "T-1", target: "T-1", kind: "task_dependency" },
        ],
      });
      assertFalse(JSON.stringify(edgeModel.edges).includes("<script"), "edge metadata escaped");
      assertFalse(edgeModel.edges[0].labelHtml.includes("<"), "edge label html escaped");

      const layout = layoutDag(model);
      const layoutNode = layout.nodes[0];
      assertFalse(layoutNode.activeLabelHtml.includes("<"), "layout active label html escaped");
      assertFalse(layoutNode.compactLabelHtml.includes("<"), "layout compact label html escaped");
      assertFalse(layoutNode.detailedLabelHtml.includes("<"), "layout detailed label html escaped");
      assertFalse(layoutNode.displayLabelHtml.includes("<"), "layout display label html escaped");
      assertFalse(layoutNode.labelVariants.detail.html.includes("<"), "layout label variant escaped");
      assertFalse(layout.lanes[0].labelHtml.includes("<"), "lane label html escaped");
      assertFalse(layout.lanes[0].objectiveHtml.includes("<"), "lane objective html escaped");
      assertFalse(layout.nodes.some((item) => String(item.activeLabelHtml).includes("<")), "all layout labels safe");

      const allHtml = collectHtmlStrings({ model, layout });
      assertTrue(allHtml.length > 10, "collected html fields");
      for (const entry of allHtml) {
        assertFalse(
          entry.value.includes("<") || entry.value.includes(">"),
          `HTML field ${entry.path} must escape angle brackets`,
        );
      }
      assertEqual(escapeHtml(`<a href="x">&'`), "&lt;a href=&quot;x&quot;&gt;&amp;&#39;", "escapeHtml helper");

      const tableRow = model.tableRows[0];
      assertFalse(tableRow.titleHtml.includes("<"), "table row title synonymous escaped");
      assertFalse(tableRow.displayLabelHtml.includes("<"), "table row display label escaped");
      assertFalse(tableRow.ariaLabelHtml.includes("<"), "table row aria label html escaped");
      assertIncludes(tableRow.ariaLabel, "<script>", "table aria label is inert plain text");
    },
  },
  {
    name: "dag filters: exact subsets, combined filters, counts and graph/table sync",
    async fn() {
      const fixture = await loadScaleFixture();
      const model = buildDagModel(fixture);
      const base = filterWorkflow(model, clearFilters());
      assertEqual(base.matchedCount, 300, "unfiltered count");
      assertEqual(base.totalCount, 300, "unfiltered total");
      assertEqual(base.chips.length, 0, "no chips unfiltered");
      assertEqual(base.hasActiveFilters, false, "no active filters");
      assertEqual(base.nodeIds.length, 300, "all node ids");
      assertEqual(base.tableRows.length, 300, "all table rows");
      assertEqual(base.edges.length, 299, "all edges");
      assertEqual(base.waveEdges.length, 19, "all wave edges");
      assertEqual(base.waves.every((wave) => wave.visible), true, "all waves visible");
      assertEqual(base.resultCountLabel, "300 tasks", "unfiltered label");
      assertIncludes(base.summaryText, "Showing all 300 tasks", "unfiltered summary");
      assertEqual(DEFAULT_FILTERS.query, "", "default filters query empty");

      const casesToCheck = [
        {
          filters: { status: "PENDING" },
          expected: fixture.nodes.filter((node) => node.status === "PENDING").map((node) => node.id),
          count: 11,
        },
        {
          filters: { status: "FAILED" },
          expected: fixture.nodes.filter((node) => node.status === "FAILED").map((node) => node.id),
          count: 1,
        },
        {
          filters: { status: "BLOCKED" },
          expected: fixture.nodes.filter((node) => node.status === "BLOCKED").map((node) => node.id),
          count: 1,
        },
        {
          filters: { freshness: "REVIEWING" },
          expected: fixture.nodes.filter((node) => node.freshness.state === "REVIEWING").map((node) => node.id),
          count: 1,
        },
        {
          filters: { freshness: "ACTIVE" },
          expected: fixture.nodes.filter((node) => node.freshness.state === "ACTIVE").map((node) => node.id),
          count: 1,
        },
        {
          filters: { wave: "W20" },
          expected: fixture.nodes.filter((node) => node.wave === "W20").map((node) => node.id),
          count: 15,
        },
        {
          filters: { reviewGate: "PENDING" },
          expected: fixture.nodes
            .filter((node) => node.review_gate_summary.gate_status === "PENDING")
            .map((node) => node.id),
          count: 15,
        },
        {
          filters: { agentProfile: "frontend-engineer" },
          expected: fixture.nodes
            .filter((node) => node.agent_profile === "frontend-engineer")
            .map((node) => node.id),
          count: 28,
        },
        {
          filters: { agent: "test-engineer" },
          expected: fixture.nodes
            .filter((node) => node.agent === "test-engineer")
            .map((node) => node.id),
          count: 45,
        },
        {
          filters: { query: "Fixture task T-300" },
          expected: ["T-300"],
          count: 1,
        },
        {
          filters: { query: "t-287" },
          expected: ["T-287"],
          count: 1,
        },
        {
          filters: { status: "PENDING", freshness: "WAITING", wave: "W20" },
          expected: fixture.nodes
            .filter(
              (node) =>
                node.status === "PENDING" &&
                node.freshness.state === "WAITING" &&
                node.wave === "W20",
            )
            .map((node) => node.id),
          count: 11,
        },
        {
          filters: {
            status: "COMPLETED",
            freshness: "COMPLETED",
            wave: "W1",
            agentProfile: "backend-engineer",
            reviewGate: "PASS",
          },
          expected: fixture.nodes
            .filter(
              (node) =>
                node.status === "COMPLETED" &&
                node.freshness.state === "COMPLETED" &&
                node.wave === "W1" &&
                node.agent_profile === "backend-engineer" &&
                node.review_gate_summary.gate_status === "PASS",
            )
            .map((node) => node.id),
        },
        {
          filters: { agent: "test-engineer", agentProfile: "frontend-engineer" },
          expected: fixture.nodes
            .filter(
              (node) =>
                node.agent === "test-engineer" && node.agent_profile === "frontend-engineer",
            )
            .map((node) => node.id),
        },
        {
          filters: { query: "fixture task T-29" },
          expected: [
            "T-290",
            "T-291",
            "T-292",
            "T-293",
            "T-294",
            "T-295",
            "T-296",
            "T-297",
            "T-298",
            "T-299",
          ],
          count: 10,
        },
      ];
      // Explicit deterministic assertions (avoid relying on sorted fixture ordering).
      for (const testCase of casesToCheck) {
        const result = filterWorkflow(model, testCase.filters);
        const expectedSorted = testCase.expected.slice().sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
        assertDeepEqual(result.nodeIds, expectedSorted, `exact subset for ${JSON.stringify(testCase.filters)}`);
        assertEqual(result.matchedCount, expectedSorted.length, `matched count for ${JSON.stringify(testCase.filters)}`);
        if (testCase.count !== undefined) {
          assertEqual(result.matchedCount, testCase.count, `fixture count for ${JSON.stringify(testCase.filters)}`);
        }
        assertEqual(result.hiddenCount, 300 - expectedSorted.length, "hidden count");
        assertEqual(result.tableRows.length, expectedSorted.length, "table synchronized count");
        assertEqual(result.graph.nodeIds.length, expectedSorted.length, "graph synchronized count");
        const matchedSet = new Set(expectedSorted);
        assertTrue(result.tableRows.every((row) => matchedSet.has(row.id)), "table rows only matched ids");
        assertTrue(result.edges.every((edge) => matchedSet.has(edge.source) && matchedSet.has(edge.target)), "edges only between matched nodes");
        const expectedEdgeCount = model.edges.filter(
          (edge) => matchedSet.has(edge.source) && matchedSet.has(edge.target),
        ).length;
        assertEqual(result.edges.length, expectedEdgeCount, "edge subset exact");
        assertEqual(result.waves.length, model.waves.length, "wave summaries preserve lane list");
        assertTrue(
          result.waves.every((wave) => wave.matchedCount === wave.taskIds.length),
          "wave matched counts synchronized",
        );
      }

      const completedW1 = filterWorkflow(model, {
        status: "COMPLETED",
        freshness: "COMPLETED",
        wave: "W1",
        agentProfile: "backend-engineer",
        reviewGate: "PASS",
      });
      assertTrue(completedW1.matchedCount > 0, "combined filter has matches");
      assertIncludes(completedW1.resultCountLabel, "of 300 tasks", "filtered result label");
      assertIncludes(completedW1.summaryText, "Showing ", "filtered summary text");
      assertEqual(completedW1.chips.length, 5, "five active chips");
      assertEqual(completedW1.activeCount, 5, "active count five");
      assertEqual(
        completedW1.chips.map((chip) => chip.param),
        ["status", "freshness", "wave", "agent_profile", "gate"],
        "chip params ordered",
      );
      assertIncludes(completedW1.chips[0].ariaLabel, "Remove filter Status: COMPLETED", "chip aria label");
      assertIncludes(completedW1.chips[0].text, "Status: COMPLETED", "chip text");
      assertEqual(buildFilterChips({ status: "PENDING" }).length, 1, "chip builder");
      assertEqual(countActiveFilters({ status: "PENDING", wave: "W20" }), 2, "active count helper");
      assertTrue(hasActiveFilters({ status: "PENDING" }), "hasActiveFilters true");
      assertFalse(hasActiveFilters(clearFilters()), "hasActiveFilters false");

      const noMatch = filterWorkflow(model, { query: "zzz-no-such-task-zzz" });
      assertEqual(noMatch.matchedCount, 0, "no match count");
      assertEqual(noMatch.isEmpty, true, "no match isEmpty");
      assertEqual(noMatch.isFilteredEmpty, true, "no match filtered empty");
      assertEqual(noMatch.isNoPlanEmpty, false, "not no-plan empty");
      assertEqual(noMatch.emptyMessage, FILTERED_EMPTY_MESSAGE, "filtered empty message");
      assertEqual(noMatch.emptyState.filtered, true, "emptyState filtered");
      assertEqual(noMatch.emptyState.message, FILTERED_EMPTY_MESSAGE, "emptyState message");
      assertEqual(noMatch.edges.length, 0, "no edges on empty result");
      assertEqual(noMatch.waveEdges.length, 0, "no wave edges on empty result");
      assertEqual(noMatch.tableRows.length, 0, "no table rows on empty result");
      assertEqual(noMatch.chips.length, 1, "query chip present");
      assertIncludes(noMatch.resultCountLabel, "0 of 300 tasks", "no-match result label");

      const unknownStatus = filterWorkflow(model, { status: "NOT_A_STATUS" });
      assertEqual(unknownStatus.matchedCount, 0, "unknown status matches nothing");
      assertEqual(unknownStatus.isFilteredEmpty, true, "unknown status filtered empty");

      const objectiveFixture = makeSmallWorkflow();
      objectiveFixture.nodes = objectiveFixture.nodes.map((node) => ({
        ...node,
        objective:
          node.id === "T-003" ? "Searchable objective needle only in objective" : "ordinary objective",
      }));
      const objectiveModel = buildDagModel({ ok: true, data: objectiveFixture });
      assertEqual(objectiveModel.nodes.length, 4, "envelope input accepted");
      assertDeepEqual(
        filterWorkflow(objectiveModel, { query: "objective needle" }).nodeIds,
        ["T-003"],
        "search matches task objective",
      );
      assertDeepEqual(
        filterWorkflow(objectiveModel, { query: "t-004" }).nodeIds,
        ["T-004"],
        "search matches task id",
      );
      assertDeepEqual(
        filterWorkflow(objectiveModel, { query: "task t-002" }).nodeIds,
        ["T-002"],
        "search matches task title",
      );

      const cleared = filterWorkflow(model, clearFilters());
      assertEqual(cleared.matchedCount, 300, "clear restores full set");
      assertEqual(cleared.edges.length, 299, "clear restores edges");
      assertEqual(cleared.tableRows.length, 300, "clear restores table");
      assertEqual(updateFilter(clearFilters(), "wave", "W20").wave, "W20", "updateFilter");
      assertEqual(clearFilter({ status: "PENDING", wave: "W20" }, "status").status, "", "clearFilter status");
      assertEqual(clearFilter({ status: "PENDING", wave: "W20" }, "wave").wave, "", "clearFilter wave");

      const facets = buildFilterFacets(model);
      assertEqual(facets.total, 300, "facet total");
      assertEqual(facets.status.find((item) => item.value === "PENDING").count, 11, "facet pending count");
      assertEqual(facets.freshness.find((item) => item.value === "COMPLETED").count, 285, "facet completed freshness");
      assertEqual(facets.wave.length, 20, "facet wave count");
      assertEqual(facets.agent.find((item) => item.value === "test-engineer").count, 45, "facet agent count");
      assertEqual(facets.agentProfile.find((item) => item.value === "frontend-engineer").count, 28, "facet profile count");
      assertEqual(facets.reviewGate.find((item) => item.value === "PENDING").count, 15, "facet gate count");
      assertEqual(facets.unassignedAgents, 11, "unassigned agent facet");
    },
  },
  {
    name: "dag filters: URL query round-trip, aliases, URL state and refresh preservation",
    async fn() {
      const fixture = await loadScaleFixture();
      const model = buildDagModel(fixture);
      const combined = createFilters({
        query: "Fixture task",
        status: "pending",
        freshness: "waiting",
        wave: "W20",
        agent: "test-engineer",
        agentProfile: "test-engineer",
        reviewGate: "pending",
      });
      assertEqual(combined.status, "PENDING", "status normalized uppercase");
      assertEqual(combined.freshness, "WAITING", "freshness normalized uppercase");
      assertEqual(combined.reviewGate, "PENDING", "reviewGate normalized uppercase");
      const query = serializeFilters(combined);
      assertIncludes(query, "q=Fixture+task", "query serialization");
      assertIncludes(query, "agent_profile=test-engineer", "profile param");
      assertIncludes(query, "gate=PENDING", "gate param");
      assertFalse(query.startsWith("?"), "no leading question mark by default");
      assertEqual(serializeFilters(combined, { leadingQuestionMark: true }), `?${query}`, "leading question mark option");
      assertEqual(JSON.stringify(parseFilters(query)), JSON.stringify(combined), "round-trip from serialized query");
      assertEqual(JSON.stringify(parseFilters(`?${query}`)), JSON.stringify(combined), "round-trip from question mark");
      assertEqual(
        JSON.stringify(parseFilters(`#/projects/scale-300-project/workflow?${query}`)),
        JSON.stringify(combined),
        "round-trip from hash route",
      );
      assertEqual(
        JSON.stringify(parseFilters(`http://127.0.0.1:8787/#/projects/scale-300-project/workflow?${query}`)),
        JSON.stringify(combined),
        "round-trip from full URL hash",
      );

      const parsedAliases = parseFilters(
        "q=T-287&status=in_progress&freshness=active&wave=W20&agent=backend-engineer&agent_profile=backend-engineer&gate=PENDING&unknown=ignored",
      );
      assertDeepEqual(
        parsedAliases,
        {
          query: "T-287",
          status: "IN_PROGRESS",
          freshness: "ACTIVE",
          wave: "W20",
          agent: "backend-engineer",
          agentProfile: "backend-engineer",
          reviewGate: "PENDING",
        },
        "query aliases parsed and unknown ignored",
      );
      assertDeepEqual(parseFilters(""), createFilters({}), "empty query parses empty filters");
      assertEqual(serializeFilters(clearFilters()), "", "empty filters serialize empty");
      assertDeepEqual(parseFilters(serializeFilters(clearFilters())), clearFilters(), "empty round-trip");
      assertEqual(createFilters({ query: "  a   b  " }).query, "a b", "query whitespace normalized");
      assertEqual(createFilters({ status: "all" }).status, "", "all sentinel clears filter");
      assertEqual(createFilters({ q: "x", agent_profile: "y", review_gate: "z" }).agentProfile, "y", "input aliases accepted");
      const urlState = createFilterUrlState({ wave: "W20", status: "PENDING" });
      assertEqual(urlState.filters.wave, "W20", "url state filters");
      assertEqual(urlState.queryString, "status=PENDING&wave=W20", "url state query canonical order");
      assertDeepEqual(urlState.params, { status: "PENDING", wave: "W20" }, "url state params");
      assertEqual(urlState.hashQuery, "?status=PENDING&wave=W20", "url state hashQuery");

      // filter + selection + focus + collapse survive data refresh even when statuses change
      const filters = createFilters({ wave: "W20", status: "PENDING" });
      const before = filterWorkflow(model, filters);
      assertEqual(before.matchedCount, 11, "refresh baseline matches");
      const previousState = {
        filters,
        selection: "T-300",
        focus: "node:T-300",
        collapsed: { waves: ["W19"], groups: [] },
      };
      const refreshedRaw = cloneJson(fixture);
      refreshedRaw.nodes.find((node) => node.id === "T-300").status = "COMPLETED";
      const refreshedModel = buildDagModel(refreshedRaw);
      const preserved = preserveStateAcrossRefresh(previousState, refreshedModel);
      assertDeepEqual(preserved.filters, filters, "filters preserved across refresh");
      assertEqual(preserved.selection, "T-300", "selection preserved");
      assertEqual(preserved.selectionPreserved, true, "selectionPreserved flag");
      assertEqual(preserved.selectionVisible, false, "selection visibility reflects new filtered set");
      assertEqual(preserved.focus, "node:T-300", "focus preserved");
      assertDeepEqual(preserved.collapsed, { waves: ["W19"], groups: [] }, "collapse state preserved");
      assertDeepEqual(preserved.url, before.url, "url state preserved");
      assertEqual(preserved.result.matchedCount, 10, "filtered result recomputed on refresh");
      assertTrue(preserved.result.nodeIds.includes("T-299"), "unaffected matched node retained");
      assertFalse(preserved.result.nodeIds.includes("T-300"), "changed node leaves pending filter");
      assertEqual(applyFilters(refreshedModel, filters).matchedCount, 10, "applyFilters refresh consistent");
    },
  },
  {
    name: "dag filters/layout: measured 300-task transform/filter/layout budgets",
    async fn() {
      const fixture = await loadScaleFixture();
      const model = buildDagModel(fixture);
      const filters = createFilters({ status: "PENDING", wave: "W20", query: "t-29" });
      const modelTiming = measureBest(() => buildDagModel(fixture));
      const filterTiming = measureBest(() => filterWorkflow(model, filters));
      const layoutTiming = measureBest(() => layoutDag(model));
      const report = {
        fixture: "scale-300",
        nodes: model.nodes.length,
        waves: model.waves.length,
        modelBuildMs: { best: Number(modelTiming.best.toFixed(3)), median: Number(modelTiming.median.toFixed(3)) },
        filterMs: { best: Number(filterTiming.best.toFixed(3)), median: Number(filterTiming.median.toFixed(3)) },
        layoutMs: { best: Number(layoutTiming.best.toFixed(3)), median: Number(layoutTiming.median.toFixed(3)) },
        budgetsMs: {
          filterTransform: FILTER_BUDGET_MS,
          layout: DAG_LAYOUT_BUDGET_MS,
        },
      };
      console.log(`DAG_PERF ${JSON.stringify(report)}`);
      assertTrue(
        modelTiming.best < FILTER_BUDGET_MS,
        `model transform measured ${modelTiming.best.toFixed(3)}ms must be < ${FILTER_BUDGET_MS}ms`,
      );
      assertTrue(
        filterTiming.best < FILTER_BUDGET_MS,
        `filter transform measured ${filterTiming.best.toFixed(3)}ms must be < ${FILTER_BUDGET_MS}ms`,
      );
      assertTrue(
        layoutTiming.best < DAG_LAYOUT_BUDGET_MS,
        `layout measured ${layoutTiming.best.toFixed(3)}ms must be < ${DAG_LAYOUT_BUDGET_MS}ms`,
      );
      assertEqual(model.nodes.length, 300, "perf fixture nodes");
    },
  },
  {
    name: "dag model/filters: canonical node.objective objective-only search over 300-task fixture, missing/empty/redaction determinism and searchText normalization",
    async fn() {
      const fixture = await loadScaleFixture();
      const unique = "objectiveonlytermzqx7391";
      const objective = `Unique Objective ${unique}`;
      assertDeepEqual(FILTER_SEARCH_FIELDS, ["id", "title", "objective"], "filters search fields include objective");
      assertEqual(buildSearchText("  T-287 ", " Fixture\tTask ", `  ${objective}  `), `t-287 fixture task unique objective ${unique}`, "dag-model search text normalizes case/whitespace");
      assertEqual(normalizeSearchText("  Fixture\tTask  T-287 "), "fixture task t-287", "filters search part normalizes case/whitespace");
      assertEqual(
        buildNodeSearchText({ id: " T-287 ", title: " Fixture\tTask ", objective: `  ${objective}  ` }),
        `t-287 fixture task unique objective ${unique}`,
        "filters builds deterministic normalized searchText over id/title/objective",
      );
      assertEqual(buildNodeSearchText({ id: "T-287", title: "Fixture task" }), "t-287 fixture task", "missing objective contributes nothing");

      const raw = cloneJson(fixture);
      raw.nodes = raw.nodes.map((node) => {
        if (node.id === "T-287") {
          return { ...node, objective: `  ${objective}  ` };
        }
        if (node.id === "T-288") {
          return { ...node, objective: "" };
        }
        if (node.id === "T-289") {
          return { ...node, objective: null };
        }
        if (node.id === "T-290") {
          return { ...node, objective: 12345 };
        }
        if (node.id === "T-291") {
          const { objective: omitted, ...rest } = node;
          void omitted;
          return rest;
        }
        return { ...node, objective: "" };
      });
      const model = buildDagModel(raw);
      assertEqual(model.nodes.length, 300, "canonical 300-task fixture nodes");
      assertTrue(model.nodes.every((node) => typeof node.objective === "string"), "all canonical node objectives are strings");
      assertEqual(model.nodeById["T-287"].objective, objective, "objective preserved canonical string");
      assertEqual(model.nodeById["T-287"].objectiveText, objective, "objectiveText mirrors objective");
      assertIncludes(model.nodeById["T-287"].objectiveHtml, "Unique Objective", "objectiveHtml escaped variant exists");
      assertEqual(model.nodeById["T-287"].objectiveHtml.includes("<"), false, "objectiveHtml contains no raw markup");
      assertEqual(
        model.nodeById["T-287"].searchText,
        `t-287 fixture task t-287 unique objective ${unique}`,
        "node searchText is exact normalized id/title/objective concat",
      );
      assertEqual(model.nodeById["T-288"].objective, "", "empty string objective stays empty");
      assertEqual(model.nodeById["T-289"].objective, "", "null objective normalizes empty");
      assertEqual(model.nodeById["T-290"].objective, "", "non-string objective normalizes empty");
      assertEqual(model.nodeById["T-291"].objective, "", "missing objective normalizes empty");
      assertEqual(model.nodeById["T-288"].searchText, "t-288 fixture task t-288", "empty objective searchText has no trailing gap");
      assertEqual(model.nodeById["T-290"].searchText, "t-290 fixture task t-290", "non-string objective contributes no search text");
      assertEqual(model.tableRows.find((row) => row.id === "T-287").objective, objective, "table row objective preserved");
      assertEqual(model.tableRows.find((row) => row.id === "T-287").objectiveHtml.includes("<"), false, "table row objectiveHtml escaped");
      assertTrue(
        model.nodes.filter((node) => node.id !== "T-287").every((node) => !node.searchText.includes(unique)),
        "unique objective-only word absent from all other node search text",
      );

      const filtered = filterWorkflow(model, { query: `  ${unique.toUpperCase()}  ` });
      assertDeepEqual(filtered.nodeIds, ["T-287"], "objective-only unique word matches filter result node id");
      assertDeepEqual(filtered.graph.nodeIds, ["T-287"], "graph projected node IDs match objective");
      assertDeepEqual(filtered.graph.nodes.map((node) => node.id), ["T-287"], "graph projected nodes match objective");
      assertDeepEqual(filtered.tableRows.map((row) => row.id), ["T-287"], "table projected row IDs match objective");
      assertEqual(filtered.table.rowIds.length, 1, "table rowIds synchronized");
      assertEqual(filtered.table.rowIds[0], "T-287", "table rowIds contains objective task");
      assertEqual(filtered.matchedCount, 1, "objective match count");
      assertEqual(filtered.hiddenCount, 299, "hidden count");
      assertEqual(filtered.chips.length, 1, "query chip active");
      assertEqual(filtered.chips[0].key, "query", "query chip key");
      assertEqual(filtered.chips[0].value, unique.toUpperCase(), "query normalized case/whitespace");
      assertEqual(filtered.resultCountLabel, "1 of 300 tasks", "result count label");
      assertEqual(filtered.summaryText, "Showing 1 of 300 tasks.", "summary text");
      assertFalse(filtered.graph.hiddenNodeIds.includes("T-287"), "matched objective task not hidden");
      assertEqual(filtered.graph.hiddenNodeIds.length, 299, "hidden IDs list synchronized");
      assertDeepEqual(filterWorkflow(model, { query: `Unique\tObjective  ${unique}` }).nodeIds, ["T-287"], "multi-token AND objective search matches");
      assertDeepEqual(filterWorkflow(model, { query: "t-287" }).nodeIds, ["T-287"], "id search still matches");
      assertDeepEqual(filterWorkflow(model, { query: "fixture task t-287" }).nodeIds, ["T-287"], "title search still matches");
      const again = filterWorkflow(model, { query: unique });
      assertDeepEqual(again.nodeIds, ["T-287"], "objective search deterministic node ids");
      assertDeepEqual(again.tableRows.map((row) => row.id), ["T-287"], "objective search deterministic table ids");
      assertEqual(
        JSON.stringify(again.edges),
        JSON.stringify(filterWorkflow(model, { query: unique }).edges),
        "objective search deterministic edges",
      );
      assertEqual(JSON.stringify(again.waves), JSON.stringify(filterWorkflow(model, { query: unique }).waves), "objective search deterministic waves");

      // Canonical fixture without objective field (missing/empty) behaves deterministically without error.
      const missingModel = buildDagModel(fixture);
      assertTrue(missingModel.nodes.every((node) => node.objective === ""), "missing objective normalizes to empty string");
      assertEqual(missingModel.nodeById["T-287"].searchText, "t-287 fixture task t-287", "missing objective yields id/title searchText");
      const missingResult = filterWorkflow(missingModel, { query: unique });
      assertEqual(missingResult.matchedCount, 0, "missing objective yields zero objective matches");
      assertEqual(missingResult.isFilteredEmpty, true, "missing objective deterministic filtered empty");
      assertEqual(missingResult.emptyMessage, FILTERED_EMPTY_MESSAGE, "missing objective filtered empty message");
      assertDeepEqual(filterWorkflow(missingModel, { query: "T-287" }).nodeIds, ["T-287"], "missing objective id search deterministic");
      assertEqual(
        JSON.stringify(filterWorkflow(missingModel, { query: unique }).nodeIds),
        JSON.stringify(missingResult.nodeIds),
        "missing objective search deterministic",
      );

      // Safe/redacted objective: canary secrets/paths/markup never leak raw into objective/search/HTML.
      const canaryRaw = cloneJson(fixture);
      const canaryNode = canaryRaw.nodes.find((node) => node.id === "T-287");
      canaryNode.objective =
        "Inspect ses_0123456789abcdef0123456789abcdef at /home/dominik/secret/plan.md token=abcdef123456 <img src=x onerror=alert(1)>";
      const canaryModel = buildDagModel(canaryRaw);
      const safeObjective = canaryModel.nodeById["T-287"].objective;
      assertEqual(typeof safeObjective, "string", "canary objective is string");
      assertFalse(safeObjective.includes("ses_0123456789abcdef"), "objective redacts raw session id");
      assertFalse(safeObjective.includes("/home/dominik/secret"), "objective redacts absolute path");
      assertFalse(safeObjective.includes("abcdef123456"), "objective redacts token value");
      assertFalse(canaryModel.nodeById["T-287"].objectiveHtml.includes("<img"), "objectiveHtml escapes markup");
      assertFalse(canaryModel.nodeById["T-287"].objectiveHtml.includes("<"), "objectiveHtml has no raw angle bracket");
      assertEqual(
        filterWorkflow(canaryModel, { query: "ses_0123456789abcdef" }).matchedCount,
        0,
        "raw secret objective text is not searchable",
      );
      assertEqual(
        JSON.stringify(buildDagModel(canaryRaw).nodeById["T-287"].objective),
        JSON.stringify(canaryModel.nodeById["T-287"].objective),
        "objective redaction deterministic",
      );
    },
  },
  {
    name: "dag model/filters: per-wave hiddenTaskIds Sets and pre-indexed missingWaveDependencies scaling/determinism",
    async fn() {
      const fixture = await loadScaleFixture();
      const model = buildDagModel(fixture);
      const filtered = filterWorkflow(model, { query: "T-287" });
      assertEqual(filtered.waves.length, 20, "all wave summaries preserved");
      const w20 = filtered.waves.find((wave) => wave.id === "W20");
      assertDeepEqual(w20.taskIds, ["T-287"], "matched W20 task id");
      assertEqual(w20.hiddenTaskIds.length, 14, "W20 hidden task ids via set difference");
      assertFalse(w20.hiddenTaskIds.includes("T-287"), "matched task not hidden");
      assertTrue(w20.hiddenTaskIds.includes("T-286"), "other W20 task hidden");
      const hiddenTotal = filtered.waves.reduce((sum, wave) => sum + wave.hiddenTaskIds.length, 0);
      assertEqual(hiddenTotal, 299, "all hidden task ids accounted across waves");
      const otherWaves = filtered.waves.filter((wave) => wave.id !== "W20");
      assertTrue(otherWaves.every((wave) => wave.matchedCount === 0 && wave.hiddenTaskIds.length === 15), "unmatched waves hide all 15 tasks");
      // Reference comparison: every wave hiddenTaskIds equals canonical set difference.
      for (const wave of model.waves) {
        const summary = filtered.waves.find((item) => item.id === wave.id);
        const matched = wave.task_ids.filter((id) => filtered.nodeIds.includes(id));
        const matchedSet = new Set(matched);
        assertDeepEqual(summary.hiddenTaskIds, wave.task_ids.filter((id) => !matchedSet.has(id)), `set difference exact for ${wave.id}`);
      }

      // Missing wave dependency pre-index handles every wave in O(W+E) without dropping order.
      const raw = cloneJson(fixture);
      raw.waves = raw.waves.map((wave, index) => ({
        ...wave,
        depends_on: [...(Array.isArray(wave.depends_on) ? wave.depends_on : []), `W-MISSING-${String(index + 1).padStart(2, "0")}`],
      }));
      const missingModel = buildDagModel(raw);
      assertEqual(missingModel.missingWaveDependencies.length, 20, "one missing wave dependency per wave");
      raw.waves.forEach((wave, index) => {
        const expected = `W-MISSING-${String(index + 1).padStart(2, "0")}`;
        assertDeepEqual(missingModel.waveById[wave.id].missingDependencies, [expected], `wave ${wave.id} missing dependency pre-indexed`);
        assertEqual(
          missingModel.missingWaveDependencies.filter((item) => item.wave_id === wave.id).length,
          1,
          `global missing wave dependency list for ${wave.id}`,
        );
      });
      assertEqual(missingModel.waveEdges.length, 19, "missing wave dependencies never fabricate wave edges");
      assertEqual(JSON.stringify(buildDagModel(cloneJson(raw)).missingWaveDependencies), JSON.stringify(missingModel.missingWaveDependencies), "missing wave dependencies deterministic");
      assertEqual(JSON.stringify(buildDagModel(cloneJson(raw)).waveById), JSON.stringify(missingModel.waveById), "wave normalization deterministic with pre-index");

      const filterTiming = measureBest(() => filterWorkflow(model, { status: "PENDING", wave: "W20", query: "t-29" }));
      assertTrue(filterTiming.best < FILTER_BUDGET_MS, `filter transform ${filterTiming.best.toFixed(3)}ms < ${FILTER_BUDGET_MS}ms after Set fix`);
      if (typeof console !== "undefined" && typeof console.log === "function") {
        console.log(
          `DAG_FILTER_SET_PERF ${JSON.stringify({
            fixture: "scale-300",
            filterMs: { best: Number(filterTiming.best.toFixed(3)), median: Number(filterTiming.median.toFixed(3)) },
            hiddenTotal,
            missingWaveDependencies: missingModel.missingWaveDependencies.length,
            budgetMs: FILTER_BUDGET_MS,
          })}`,
        );
      }
    },
  },
];
