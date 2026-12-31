/**
 * Shared Phase 3 workflow filter/search UI cases (T-026, FR-020 / US-008).
 *
 * Environment-neutral: runs in Node via `node --test` and in the restricted
 * browser harness. Uses only testkit assertions, real filter/state/view
 * modules, the canonical 300-task fixture through T-007's public
 * `fixture_loader.mjs` (read-only) and an injected fake DOM. No repository
 * writes, network access or third-party dependencies are used.
 */
import {
  assertDeepEqual,
  assertEqual,
  assertFalse,
  assertIncludes,
  assertTrue,
} from "../testkit.mjs";
import { loadScaleFixture } from "../fixture_loader.mjs";
import { buildDagModel } from "../../../static/js/dag-model.mjs";
import { createAnnouncementQueue } from "../../../static/js/state.mjs";
import {
  DEFAULT_FILTERS,
  FILTER_BUDGET_MS,
  createFilters,
  serializeFilters,
} from "../../../static/js/filters.mjs";
import * as filterState from "../../../static/js/filter-state.mjs";
import * as workflowFilters from "../../../static/js/views/workflow-filters.mjs";

const BASE_HASH = "#/projects/proj-a/workflow";

function cloneJson(value) {
  return JSON.parse(JSON.stringify(value));
}

function isPlainObjectFilterState(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function sortedIds(ids) {
  return ids.slice().sort((left, right) => (left === right ? 0 : left < right ? -1 : 1));
}

function expectedFixtureIds(fixture, predicate) {
  return sortedIds(fixture.nodes.filter(predicate).map((node) => node.id));
}

function nowMs() {
  if (
    typeof globalThis !== "undefined" &&
    globalThis.performance &&
    typeof globalThis.performance.now === "function"
  ) {
    return globalThis.performance.now();
  }
  return Date.now();
}

function measureBest(fn, { warmup = 2, iterations = 7 } = {}) {
  for (let index = 0; index < warmup; index += 1) {
    fn();
  }
  const samples = [];
  let last = null;
  for (let index = 0; index < iterations; index += 1) {
    const start = nowMs();
    last = fn();
    samples.push(nowMs() - start);
  }
  samples.sort((left, right) => left - right);
  return {
    best: samples[0],
    median: samples[Math.floor(samples.length / 2)],
    max: samples[samples.length - 1],
    result: last,
  };
}

// --------------------------------------------------------------------------- fake DOM

function createFakeDocument() {
  const registry = new Map();
  const docListeners = new Map();
  const doc = {
    activeElement: null,
    readyState: "complete",
    defaultView: null,
  };

  function makeElement(tagName) {
    const el = {
      nodeType: 1,
      tagName: String(tagName).toUpperCase(),
      namespaceURI: null,
      ownerDocument: doc,
      childNodes: [],
      parentNode: null,
      _attrs: new Map(),
      _listeners: new Map(),
      _text: "",
      value: "",
      disabled: false,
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
          el._attrs.set("hidden", "");
        } else {
          el._attrs.delete("hidden");
        }
      },
    });
    el.setAttribute = (name, value) => {
      el._attrs.set(String(name), String(value));
      if (String(name) === "id") {
        registry.set(String(value), el);
      }
    };
    el.getAttribute = (name) => (el._attrs.has(String(name)) ? el._attrs.get(String(name)) : null);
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
      const existing = el.childNodes.indexOf(child);
      if (existing >= 0) {
        el.childNodes.splice(existing, 1);
        child.parentNode = null;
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
    el.dispatch = (type, extra = {}) => {
      for (const handler of (el._listeners.get(type) || []).slice()) {
        handler({
          type,
          target: el,
          preventDefault() {},
          stopPropagation() {},
          ...extra,
        });
      }
    };
    el.focus = () => {
      doc.activeElement = el;
    };
    el.click = () => {
      el.focus();
      el.dispatch("click");
    };
    el.contains = (node) => {
      if (node === el) {
        return true;
      }
      return el.childNodes.some((child) =>
        child && typeof child.contains === "function" ? child.contains(node) : false,
      );
    };
    el.querySelectorAll = () => [];
    return el;
  }

  doc.createElement = (tagName) => makeElement(tagName);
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
  doc.addEventListener = (type, handler) => {
    if (!docListeners.has(type)) {
      docListeners.set(type, []);
    }
    docListeners.get(type).push(handler);
  };
  doc.removeEventListener = (type, handler) => {
    const list = docListeners.get(type);
    if (!list) {
      return;
    }
    const index = list.indexOf(handler);
    if (index >= 0) {
      list.splice(index, 1);
    }
  };
  doc.head = makeElement("head");
  doc.body = makeElement("body");
  doc.documentElement = makeElement("html");
  return doc;
}

function childNodesOf(node) {
  const collection = node && node.childNodes;
  if (!collection) {
    return [];
  }
  if (Array.isArray(collection)) {
    return collection;
  }
  const out = [];
  if (typeof collection.length === "number") {
    const length = Math.max(0, Math.floor(collection.length));
    for (let index = 0; index < length; index += 1) {
      let child =
        typeof collection.item === "function" ? collection.item(index) : null;
      if ((child === null || child === undefined) && index < collection.length) {
        child = collection[index];
      }
      if (child !== null && child !== undefined) {
        out.push(child);
      }
    }
    return out;
  }
  if (
    typeof Symbol !== "undefined" &&
    typeof collection[Symbol.iterator] === "function"
  ) {
    try {
      return Array.from(collection);
    } catch {
      return out;
    }
  }
  return out;
}

function walkElements(root, out = []) {
  if (!root) {
    return out;
  }
  if (root.nodeType === 1) {
    out.push(root);
  }
  for (const child of childNodesOf(root)) {
    walkElements(child, out);
  }
  return out;
}

function findAll(root, predicate) {
  return walkElements(root).filter(predicate);
}

function findByAttr(root, name, value) {
  return findAll(root, (el) => typeof el.getAttribute === "function" && el.getAttribute(name) === value);
}

function findByRole(root, role) {
  return findAll(root, (el) => el.getAttribute("data-role") === role);
}

function textOf(root) {
  if (!root) {
    return "";
  }
  if (root.nodeType === 3) {
    return root.textContent || "";
  }
  const children = childNodesOf(root);
  if (children.length > 0) {
    return children.map(textOf).join("");
  }
  return root.textContent || "";
}

/**
 * Non-Array array-like collection mimicking a real NodeList/HTMLCollection
 * without exposing the Array prototype or an iterator (length/item/indexes
 * only, plus the minimal helpers needed by the fake DOM's own bookkeeping).
 */
function makeArrayLikeCollection(items, { iterable = false } = {}) {
  const store = Array.prototype.slice.call(items);
  const list = {};
  const sync = () => {
    for (const key of Object.keys(list)) {
      if (/^\d+$/.test(key)) {
        delete list[key];
      }
    }
    for (let index = 0; index < store.length; index += 1) {
      list[index] = store[index];
    }
    list.length = store.length;
  };
  list.item = (index) => {
    const numeric = Number(index);
    return Number.isInteger(numeric) && numeric >= 0 && numeric < store.length
      ? store[numeric]
      : null;
  };
  list.at = (index) => store.at ? store.at(index) : undefined;
  list.map = (fn, thisArg) => store.map(fn, thisArg);
  list.some = (fn, thisArg) => store.some(fn, thisArg);
  list.filter = (fn, thisArg) => store.filter(fn, thisArg);
  list.slice = (start, end) => store.slice(start, end);
  list.join = (separator) => store.join(separator);
  list.indexOf = (item) => store.indexOf(item);
  list.push = (...args) => {
    const length = store.push(...args);
    sync();
    return length;
  };
  list.splice = (start, deleteCount, ...args) => {
    const removed = store.splice(start, deleteCount, ...args);
    sync();
    return removed;
  };
  if (iterable) {
    list[Symbol.iterator] = () => store[Symbol.iterator]();
  }
  sync();
  return list;
}

function convertChildNodesToArrayLike(root, options = {}) {
  const stack = [root];
  while (stack.length > 0) {
    const node = stack.pop();
    if (!node || typeof node !== "object" || !node.childNodes) {
      continue;
    }
    const children = childNodesOf(node);
    for (const child of children) {
      if (child && child.nodeType === 1) {
        stack.push(child);
      }
    }
    node.childNodes = makeArrayLikeCollection(children, options);
  }
  return root;
}

function createManualTimerAndClock(startAt = 1000) {
  let now = startAt;
  let nextId = 1;
  const active = new Map();
  const all = new Map();
  function setTimeoutFn(fn, ms) {
    const id = nextId;
    nextId += 1;
    const delay = Math.max(0, Number(ms) || 0);
    const entry = { id, fn, delay, dueAt: now + delay, cleared: false };
    active.set(id, entry);
    all.set(id, entry);
    return id;
  }
  function clearTimeoutFn(id) {
    const entry = active.get(id);
    if (entry) {
      entry.cleared = true;
    }
    active.delete(id);
  }
  function advance(ms) {
    now += Math.max(0, Number(ms) || 0);
    const due = Array.from(active.values())
      .filter((entry) => entry.dueAt <= now)
      .sort((left, right) => left.dueAt - right.dueAt || left.id - right.id);
    for (const entry of due) {
      if (entry.cleared || !active.has(entry.id)) {
        continue;
      }
      active.delete(entry.id);
      entry.fn();
    }
    return due.length;
  }
  function forceRunAll() {
    for (const entry of Array.from(all.values())) {
      entry.cleared = true;
      try {
        entry.fn();
      } catch {
        // Stale timer callbacks must be inert in tests.
      }
    }
    all.clear();
    active.clear();
  }
  return {
    setTimeout: setTimeoutFn,
    clearTimeout: clearTimeoutFn,
    advance,
    forceRunAll,
    getNow() {
      return now;
    },
    pendingCount() {
      return active.size;
    },
    pendingDelays() {
      return Array.from(active.values()).map((entry) => entry.delay);
    },
  };
}

function mountWithFakeDoc(model, extraOptions = {}) {
  const doc = createFakeDocument();
  const container = doc.createElement("div");
  doc.body.appendChild(container);
  const handle = workflowFilters.mount(container, {
    document: doc,
    projectId: "proj-a",
    model,
    ...extraOptions,
  });
  return { doc, container, handle, root: container.childNodes[0] };
}

function findControl(root, key) {
  return findByAttr(root, "data-filter-key", key).find((el) =>
    ["INPUT", "SELECT", "BUTTON"].includes(el.tagName),
  );
}

// --------------------------------------------------------------------------- cases

export const cases = [
  {
    name: "filter-ui: URL query serialization and parse round-trip with aliases and unknown params",
    async fn() {
      const filters = createFilters({
        query: "Fixture task T-29",
        status: "failed",
        freshness: "waiting",
        wave: "W20",
        agent: "test-engineer",
        agentProfile: "frontend-engineer",
        reviewGate: "pending",
      });
      const query = serializeFilters(filters);
      assertIncludes(query, "q=Fixture+task+T-29", "query encodes spaces");
      assertIncludes(query, "agent_profile=frontend-engineer", "agent profile param");
      assertIncludes(query, "gate=PENDING", "gate param uppercase");

      const url = filterState.serializeFilterUrl(BASE_HASH, filters);
      assertTrue(url.startsWith(`${BASE_HASH}?`), "serialized filter URL keeps base hash");
      const parsed = filterState.parseFilterUrl(url);
      assertEqual(parsed.base, BASE_HASH, "base hash parsed");
      assertDeepEqual(parsed.filters, filters, "filters round-trip exactly");
      assertEqual(parsed.queryString, query, "query string round-trips");
      assertEqual(filterState.canonicalFilterUrl(url), url, "canonical URL is stable");

      const aliases = filterState.parseFilterUrl(
        `${BASE_HASH}?search=Fixture+task+T-29&status=failed&freshness_state=waiting&agent_profile=frontend-engineer&gate=pending&unknown=ignored`,
      );
      assertDeepEqual(aliases.filters, createFilters({
        query: "Fixture task T-29",
        status: "FAILED",
        freshness: "WAITING",
        agentProfile: "frontend-engineer",
        reviewGate: "PENDING",
      }), "aliases parse and unknown params are ignored");

      const empty = filterState.parseFilterUrl(BASE_HASH);
      assertDeepEqual(empty.filters, DEFAULT_FILTERS, "empty URL yields default filters");
      assertEqual(filterState.serializeFilterUrl(BASE_HASH, {}), BASE_HASH, "empty filters serialize without ?");

      const special = filterState.parseFilterUrl(
        filterState.serializeFilterUrl(BASE_HASH, { query: "a & b=c + d" }),
      );
      assertEqual(special.filters.query, "a & b=c + d", "special query characters round-trip");

      const fromState = filterState.createFilterUiState({ projectId: "proj-a", filterQuery: query });
      assertDeepEqual(fromState.filters, filters, "state creation parses filter query");
      assertEqual(fromState.queryString, query, "state exposes canonical query");
      assertDeepEqual(fromState.url.params, {
        q: "Fixture task T-29",
        status: "FAILED",
        freshness: "WAITING",
        wave: "W20",
        agent: "test-engineer",
        agent_profile: "frontend-engineer",
        gate: "PENDING",
      }, "URL params object");
    },
  },
  {
    name: "filter-ui: filter-state chips, counts, clear/remove and empty-result messaging on 300-task fixture",
    async fn() {
      const fixture = await loadScaleFixture();
      const model = buildDagModel(fixture);
      const initial = filterState.createFilterUiState({
        projectId: "proj-a",
        model,
        selection: "T-001",
        collapsed: { waves: ["W20"] },
        revision: `sha256:${"a".repeat(64)}`,
      });
      assertEqual(initial.version, filterState.FILTER_UI_VERSION, "state version");
      assertEqual(initial.budget.uiUpdateMs, 100, "budget metadata target");
      assertEqual(initial.budget.tasks, 300, "budget metadata fixture scale");
      assertEqual(initial.matchedCount, 300, "unfiltered matched count");
      assertEqual(initial.totalCount, 300, "total count");
      assertEqual(initial.chips.length, 0, "no chips initially");
      assertEqual(initial.hasActiveFilters, false, "no active filters initially");
      assertEqual(initial.resultCountLabel, "300 tasks", "unfiltered result label");
      assertIncludes(initial.summaryText, "Showing all 300 tasks", "unfiltered summary");
      assertEqual(initial.selection, "T-001", "selection preserved");
      assertEqual(initial.selectionVisible, true, "selection visible unfiltered");

      const failed = filterState.updateFilterUiValue(initial, "status", "failed");
      const expectedFailed = expectedFixtureIds(fixture, (node) => node.status === "FAILED");
      assertDeepEqual(failed.result.nodeIds, expectedFailed, "FAILED subset exact");
      assertEqual(failed.matchedCount, expectedFailed.length, "FAILED count");
      assertEqual(failed.chips.length, 1, "one chip");
      assertEqual(failed.chips[0].key, "status", "chip key");
      assertEqual(failed.chips[0].param, "status", "chip param");
      assertEqual(failed.chips[0].text, "Status: FAILED", "chip text");
      assertEqual(failed.chips[0].ariaLabel, "Remove filter Status: FAILED", "chip remove label");
      assertEqual(failed.chips[0].focusKey, "workflow-filter:chip:status", "chip focus key");
      assertEqual(failed.chips[0].removeAction.type, "clear-filter", "chip action metadata");
      assertEqual(failed.activeFilters[0].label, "Status", "active filter summary");
      assertIncludes(failed.resultCountLabel, "of 300 tasks", "filtered count label");
      assertIncludes(failed.announcementText, "Status filter applied.", "announcement prefix");
      assertIncludes(failed.announcementText, "Showing 1 of 300 tasks.", "announcement summary");
      assertEqual(failed.selection, "T-001", "selection preserved when filtered out");
      assertEqual(failed.selectionVisible, false, "selection hidden by filter");
      assertEqual(failed.selectionPreserved, true, "selection preserved flag");
      assertEqual(failed.collapsed.waves[0], "W20", "collapsed state preserved");

      const empty = filterState.updateFilterUiValue(failed, "wave", "W1");
      const expectedEmpty = expectedFixtureIds(
        fixture,
        (node) => node.status === "FAILED" && node.wave === "W1",
      );
      assertEqual(expectedEmpty.length, 0, "fixture FAILED+W1 is empty");
      assertEqual(empty.matchedCount, 0, "zero matches");
      assertEqual(empty.isEmpty, true, "isEmpty");
      assertEqual(empty.isFilteredEmpty, true, "filtered empty");
      assertEqual(empty.isNoPlanEmpty, false, "not no-plan empty");
      assertEqual(empty.emptyMessage, "No tasks match the active filters.", "filtered empty message");
      assertEqual(empty.emptyState.filtered, true, "emptyState filtered shape");
      assertEqual(empty.chips.length, 2, "two chips");
      assertIncludes(empty.announcementText, "Wave filter applied.", "empty announcement prefix");
      assertIncludes(empty.announcementText, "No tasks match the active filters.", "empty announcement message");

      const removed = filterState.removeFilterUiValue(empty, "status");
      const expectedWave = expectedFixtureIds(fixture, (node) => node.wave === "W1");
      assertDeepEqual(removed.result.nodeIds, expectedWave, "removing status restores wave subset");
      assertEqual(removed.chips.length, 1, "one chip after remove");
      assertEqual(removed.chips[0].key, "wave", "remaining chip");
      assertIncludes(removed.announcementText, "Status filter removed.", "remove announcement prefix");

      const cleared = filterState.clearAllFilterValues(removed);
      assertEqual(cleared.matchedCount, 300, "clear all restores full graph");
      assertEqual(cleared.chips.length, 0, "no chips after clear all");
      assertIncludes(cleared.announcementText, "All filters cleared.", "clear-all announcement");

      const profile = filterState.updateFilterUiValue(initial, "agent_profile", "frontend-engineer");
      const expectedProfile = expectedFixtureIds(
        fixture,
        (node) => node.agent_profile === "frontend-engineer",
      );
      assertDeepEqual(profile.result.nodeIds, expectedProfile, "agent_profile alias subset exact");
      assertEqual(profile.chips[0].key, "agentProfile", "alias canonicalized in chip");
      assertEqual(profile.chips[0].param, "agent_profile", "chip URL param");
      assertEqual(profile.chips[0].value, "frontend-engineer", "profile value preserved");

      const options = filterState.buildFilterControlOptions(failed);
      assertEqual(options.status.all.selected, false, "status all option unselected");
      const failedOption = options.status.options.find((option) => option.value === "FAILED");
      assertTrue(Boolean(failedOption), "FAILED option present");
      assertEqual(failedOption.selected, true, "FAILED option selected");
      assertEqual(failedOption.count, 1, "FAILED facet count");
      assertTrue(options.wave.options.length >= 20, "wave options derived from facets");

      const zeroOptions = filterState.buildFilterControlOptions(
        filterState.updateFilterUiValue(failed, "wave", "W1"),
      );
      const waveOption = zeroOptions.wave.options.find((option) => option.value === "W1");
      assertTrue(Boolean(waveOption), "current zero-match filter value retained in options");
      assertEqual(waveOption.selected, true, "zero-match filter value selected");

      // Refresh with changed canonical status preserves filters/selection/focus/collapsed.
      const updatedRaw = cloneJson(fixture);
      const failedNode = updatedRaw.nodes.find((node) => node.id === expectedFailed[0]);
      failedNode.status = "COMPLETED";
      failedNode.freshness = {
        state: "COMPLETED",
        reason: "task_completed_no_pending_gate",
        evidence_at: "2026-12-30T12:04:59+00:00",
        thresholds: { active_ttl_seconds: 120, stale_ttl_seconds: 600 },
      };
      const updatedModel = buildDagModel(updatedRaw);
      const refreshed = filterState.refreshFilterUiState(failed, updatedModel, {
        focus: "workflow-filter:status",
        revision: `sha256:${"b".repeat(64)}`,
      });
      assertDeepEqual(refreshed.filters, failed.filters, "filters preserved across refresh");
      assertEqual(refreshed.filtersPreserved, true, "filtersPreserved");
      assertEqual(refreshed.selectionPreserved, true, "selectionPreserved");
      assertEqual(refreshed.selection, "T-001", "selection preserved across refresh");
      assertEqual(refreshed.focusPreserved, true, "focusPreserved");
      assertEqual(refreshed.focus, "workflow-filter:status", "focus metadata preserved");
      assertEqual(refreshed.collapsedPreserved, true, "collapsedPreserved");
      assertDeepEqual(refreshed.collapsed, failed.collapsed, "collapsed state preserved");
      assertEqual(refreshed.viewPreserved, true, "viewPreserved");
      assertEqual(refreshed.lastRefresh.selectionVisible, false, "refresh selection visibility metadata");
      assertDeepEqual(
        refreshed.preserved,
        ["filters", "selection", "focus", "collapsed", "view"],
        "preserved list",
      );
      assertEqual(refreshed.revision, `sha256:${"b".repeat(64)}`, "revision updated");
      assertEqual(refreshed.matchedCount, 0, "updated model changes matched count while filter kept");
      assertEqual(refreshed.isFilteredEmpty, true, "refresh can become filtered empty");
      const viewState = filterState.toFilterViewState(refreshed);
      assertDeepEqual(viewState.filters, failed.filters, "view state filter snapshot");
      assertEqual(viewState.filterQuery, failed.queryString, "view state filter query");
      assertEqual(viewState.focus, "workflow-filter:status", "view state focus");
      assertDeepEqual(viewState.collapsed, failed.collapsed, "view state collapsed");

      // Polite announcement queue coalesces rapid filter updates.
      const queue = createAnnouncementQueue({ suppressInitial: false, minIntervalMs: 0 });
      const first = filterState.announceFilterState(failed, failed.lastChange, { queue });
      const second = filterState.announceFilterState(empty, empty.lastChange, { queue });
      assertEqual(first.announced, true, "announcement accepted");
      assertEqual(second.announced, true, "coalesced update accepted");
      assertEqual(first.coalesceKey, filterState.FILTER_ANNOUNCEMENT_COALESCE_KEY, "coalesce key");
      const snapshot = queue.getSnapshot();
      assertEqual(snapshot.queueLength, 1, "rapid filter updates coalesce into one queued message");
      assertTrue(snapshot.coalesced >= 1, "coalesced counter incremented");
      assertIncludes(queue.drain(0), "No tasks match the active filters.", "drained announcement text");
    },
  },
  {
    name: "filter-ui: mounted DOM has accessible labels, roles, states, chips and empty-result live messaging",
    async fn() {
      const fixture = await loadScaleFixture();
      const model = buildDagModel(fixture);
      const { doc, handle, root } = mountWithFakeDoc(model, { idPrefix: "wf-test" });

      assertEqual(root.tagName.toLowerCase(), "section", "root section");
      assertEqual(root.getAttribute("data-role"), "workflow-filters", "root data role");
      assertEqual(root.getAttribute("aria-labelledby"), "wf-test-heading", "root labelled by heading");
      const heading = doc.getElementById("wf-test-heading");
      assertTrue(Boolean(heading), "heading exists");
      assertEqual(heading.tagName.toLowerCase(), "h3", "default heading level");
      assertEqual(textOf(heading), "Filter workflow", "heading text");

      const searchRegion = findByRole(root, "filter-controls")[0];
      assertTrue(Boolean(searchRegion), "filter controls region");
      assertEqual(searchRegion.getAttribute("role"), "search", "search landmark role");
      assertEqual(searchRegion.getAttribute("aria-label"), "Workflow filters", "search landmark label");

      const help = doc.getElementById("wf-test-instructions");
      assertTrue(Boolean(help), "instructions element exists");
      assertIncludes(textOf(help), "persist across refreshes", "instruction text");

      const controls = findAll(root, (el) =>
        typeof el.getAttribute === "function" && el.getAttribute("data-filter-key") && el.tagName !== "BUTTON",
      );
      assertEqual(controls.length, 7, "seven filter controls");
      for (const definition of workflowFilters.FILTER_CONTROL_DEFINITIONS) {
        const control = findControl(root, definition.key);
        assertTrue(Boolean(control), `control exists: ${definition.key}`);
        const id = control.getAttribute("id");
        assertTrue(Boolean(id), `control id: ${definition.key}`);
        const label = findAll(root, (el) =>
          el.tagName === "LABEL" && el.getAttribute("for") === id,
        )[0];
        assertTrue(Boolean(label), `label for ${definition.key}`);
        assertEqual(textOf(label), definition.label, `label text for ${definition.key}`);
        assertEqual(control.getAttribute("data-focus-key"), `workflow-filter:${definition.key}`, `focus key ${definition.key}`);
        assertEqual(control.getAttribute("aria-describedby"), "wf-test-instructions", `described by help ${definition.key}`);
        assertEqual(control.getAttribute("aria-controls"), "wf-test-results", `controls results ${definition.key}`);
        assertEqual(control.getAttribute("aria-label"), definition.label, `accessible name ${definition.key}`);
        assertEqual(control.disabled, false, `enabled ${definition.key}`);
        if (definition.kind === "search") {
          assertEqual(control.tagName.toLowerCase(), "input", "search input tag");
          assertEqual(control.getAttribute("type"), "search", "search input type");
          assertEqual(control.getAttribute("placeholder"), definition.placeholder, "search placeholder");
          assertEqual(control.value, "", "search value initially empty");
        } else {
          assertEqual(control.tagName.toLowerCase(), "select", "select tag");
          const optionTexts = findAll(control, (el) => el.tagName === "OPTION").map(textOf);
          assertTrue(optionTexts.length > 1, `options for ${definition.key}`);
          assertEqual(optionTexts[0], definition.allLabel, `all option first for ${definition.key}`);
          assertEqual(control.value, "", `select value empty for ${definition.key}`);
        }
      }

      const results = doc.getElementById("wf-test-results");
      assertTrue(Boolean(results), "results region exists");
      assertEqual(results.getAttribute("data-role"), "filter-results", "results data role");
      assertEqual(results.getAttribute("aria-describedby"), "wf-test-empty", "results describes empty message");

      const clearAll = findByRole(root, "filter-clear-all")[0];
      assertEqual(clearAll.tagName.toLowerCase(), "button", "clear all button");
      assertEqual(clearAll.getAttribute("type"), "button", "clear all type");
      assertEqual(clearAll.getAttribute("aria-label"), "Clear all filters", "clear all accessible name");
      assertEqual(clearAll.getAttribute("data-focus-key"), "workflow-filter:clear-all", "clear all focus key");
      assertEqual(clearAll.disabled, true, "clear all disabled initially");
      assertEqual(clearAll.getAttribute("aria-disabled"), "true", "clear all aria-disabled initially");
      assertEqual(textOf(clearAll), "Clear all filters", "clear all visible text");

      const chipsList = findByRole(root, "filter-chips")[0];
      assertEqual(chipsList.tagName.toLowerCase(), "ul", "chips list");
      assertEqual(chipsList.getAttribute("aria-label"), "Active workflow filters", "chips list accessible name");
      assertIncludes(textOf(chipsList), "No filters active.", "empty chips message");

      const liveRegion = doc.getElementById("wf-test-live");
      assertEqual(liveRegion.getAttribute("role"), "status", "live region role");
      assertEqual(liveRegion.getAttribute("aria-live"), "polite", "live region polite");
      assertEqual(liveRegion.getAttribute("aria-atomic"), "true", "live region atomic");
      assertIncludes(liveRegion.getAttribute("class"), "visually-hidden", "live region visually hidden");
      assertEqual(textOf(liveRegion), "", "live region quiet on initial mount");

      assertEqual(textOf(findByRole(root, "filter-counts")[0]), "300 tasks", "counts initial");
      assertIncludes(textOf(findByRole(root, "filter-summary")[0]), "Showing all 300 tasks", "summary initial");
      const emptyEl = findByRole(root, "filter-empty-state")[0];
      assertEqual(emptyEl.hidden, true, "empty message hidden initially");
      assertEqual(root.getAttribute("data-filter-query"), "", "query metadata empty");
      assertEqual(root.getAttribute("data-total-count"), "300", "total metadata");
      assertEqual(root.getAttribute("data-active-filter-count"), "0", "active count metadata");

      const statusSelect = findControl(root, "status");
      statusSelect.value = "FAILED";
      statusSelect.dispatch("change");
      assertEqual(handle.getState().filters.status, "FAILED", "status filter applied");
      assertEqual(handle.getState().matchedCount, 1, "status result count");
      assertEqual(textOf(findByRole(root, "filter-counts")[0]), "1 of 300 tasks", "filtered counts");
      assertEqual(clearAll.disabled, false, "clear all enabled");
      assertEqual(clearAll.getAttribute("aria-disabled"), "false", "clear all aria-disabled false");
      const chip = findByRole(root, "filter-chip")[0];
      assertTrue(Boolean(chip), "status chip rendered");
      assertIncludes(textOf(chip), "Status: FAILED", "chip visible text");
      const removeButton = findByRole(chip, "filter-chip-remove")[0];
      assertEqual(removeButton.tagName.toLowerCase(), "button", "chip remove button");
      assertEqual(removeButton.getAttribute("type"), "button", "chip remove button type");
      assertEqual(removeButton.getAttribute("aria-label"), "Remove filter Status: FAILED", "chip remove accessible name");
      assertEqual(textOf(liveRegion), "Status filter applied. Showing 1 of 300 tasks.", "polite status announcement");

      const waveSelect = findControl(root, "wave");
      waveSelect.value = "W1";
      waveSelect.dispatch("change");
      assertEqual(handle.getState().matchedCount, 0, "combined filters empty");
      assertEqual(emptyEl.hidden, false, "empty message visible");
      assertEqual(textOf(emptyEl), "No tasks match the active filters.", "empty message text");
      assertEqual(emptyEl.getAttribute("data-empty-kind"), "filtered", "empty kind filtered");
      assertEqual(emptyEl.getAttribute("role"), "note", "empty message role");
      assertEqual(root.getAttribute("data-empty"), "true", "root empty metadata");
      assertEqual(textOf(findByRole(root, "filter-counts")[0]), "0 of 300 tasks", "empty counts");
      assertEqual(
        textOf(liveRegion),
        "Wave filter applied. No tasks match the active filters.",
        "empty result announced politely",
      );

      // Removing a chip updates focus-visible controls and result state.
      const statusRemove = findByAttr(root, "data-chip-key", "status").find(
        (el) => el.getAttribute("data-role") === "filter-chip-remove",
      );
      statusRemove.click();
      assertEqual(handle.getState().filters.status, "", "chip removed status");
      assertEqual(handle.getState().filters.wave, "W1", "wave filter remains");
      assertEqual(handle.getState().matchedCount, expectedFixtureIds(fixture, (node) => node.wave === "W1").length, "wave matches after removing status");
      assertEqual(emptyEl.hidden, true, "empty message hidden after non-empty result");
      assertTrue(handle.getState().activeCount === 1, "one active chip remains");

      // Clear-all restores the full fixture and disables itself.
      clearAll.click();
      assertEqual(handle.getState().activeCount, 0, "clear all removes chips");
      assertEqual(handle.getState().matchedCount, 300, "clear all restores all tasks");
      assertEqual(clearAll.disabled, true, "clear all disabled after clear");
      assertIncludes(textOf(chipsList), "No filters active.", "chips empty message after clear");
      assertEqual(doc.activeElement, findControl(root, "query"), "clear all returns focus to search input");
      assertIncludes(textOf(liveRegion), "All filters cleared.", "clear all announcement");

      // State-derived text is inert (no markup nodes created from payloads).
      const queryInput = findControl(root, "query");
      const payload = `<img src=x onerror="alert(1)">`;
      queryInput.value = payload;
      queryInput.dispatch("input");
      const payloadChip = findByRole(root, "filter-chip")[0];
      assertIncludes(textOf(payloadChip), payload, "payload rendered as inert text");
      assertEqual(
        findAll(root, (el) => ["SCRIPT", "IMG"].includes(el.tagName)).length,
        0,
        "no script or img elements created",
      );
      assertEqual(findAll(root, (el) => el.getAttribute("data-role") === "filter-chip").length, 1, "one payload chip");
    },
  },
  {
    name: "filter-ui: keyboard focus, chip/clear activation and state/focus preservation across refresh",
    async fn() {
      const fixture = await loadScaleFixture();
      const model = buildDagModel(fixture);
      const doc = createFakeDocument();
      const container = doc.createElement("div");
      doc.body.appendChild(container);
      const revisionA = `sha256:${"a".repeat(64)}`;
      const handle = workflowFilters.mount(container, {
        document: doc,
        projectId: "proj-a",
        model,
        idPrefix: "wf-refresh",
        viewState: {
          filters: { wave: "W20" },
          selection: "T-286",
          collapsed: { waves: ["W20"] },
          revision: revisionA,
        },
      });
      const root = container.childNodes[0];
      assertEqual(handle.getState().filters.wave, "W20", "persisted filter restored");
      assertEqual(handle.getState().selection, "T-286", "persisted selection restored");
      assertDeepEqual(handle.getState().collapsed, { waves: ["W20"] }, "persisted collapsed state restored");
      assertEqual(handle.getState().revision, revisionA, "persisted revision restored");
      assertEqual(handle.getState().matchedCount, expectedFixtureIds(fixture, (node) => node.wave === "W20").length, "persisted filter result applied");

      const queryInput = findControl(root, "query");
      queryInput.focus();
      assertEqual(doc.activeElement, queryInput, "search input focusable");
      queryInput.value = "Fixture task T-29";
      queryInput.dispatch("input");
      assertEqual(doc.activeElement, queryInput, "focus stays on search input while typing");
      const expectedQueryWave = expectedFixtureIds(
        fixture,
        (node) => node.wave === "W20" && /fixture task t-29/i.test(`${node.id} ${node.title}`),
      );
      assertDeepEqual(handle.getState().result.nodeIds, expectedQueryWave, "search + wave intersection exact");
      assertEqual(handle.getState().activeCount, 2, "query and wave chips active");
      assertEqual(handle.getState().chips[0].key, "query", "query chip first");
      assertEqual(handle.getState().chips[1].key, "wave", "wave chip second");

      // A trailing space draft does not clobber the typed value or normalize visibly.
      queryInput.value = "Fixture task T-29 ";
      queryInput.dispatch("input");
      assertEqual(queryInput.value, "Fixture task T-29 ", "focused search draft keeps trailing space");
      assertEqual(handle.getState().filters.query, "Fixture task T-29", "normalized query unchanged by draft space");

      // Removing the focused query chip moves focus to the next chip remove button.
      const queryRemove = findByAttr(root, "data-focus-key", "workflow-filter:chip:query")[0];
      assertTrue(Boolean(queryRemove), "query remove button present");
      queryRemove.focus();
      assertEqual(doc.activeElement, queryRemove, "chip remove button focusable");
      queryRemove.click();
      assertEqual(handle.getState().filters.query, "", "query chip removed");
      assertEqual(queryInput.value, "", "search input cleared after chip removal");
      const newActive = doc.activeElement;
      assertNotEqual(newActive, queryRemove, "detached chip button is not left focused");
      assertEqual(newActive.getAttribute("data-focus-key"), "workflow-filter:chip:wave", "focus moves to next chip remove button");
      assertEqual(container.contains(newActive), true, "focus remains inside filter controls");

      // Removing the last chip moves focus to its associated filter control.
      const waveRemove = findByAttr(root, "data-focus-key", "workflow-filter:chip:wave")[0];
      waveRemove.focus();
      waveRemove.click();
      assertEqual(handle.getState().activeCount, 0, "all chips removed");
      assertEqual(doc.activeElement, findControl(root, "wave"), "focus moves to associated wave select");
      assertIncludes(textOf(doc.getElementById("wf-refresh-chips") || findByRole(root, "filter-chips")[0]), "No filters active.", "empty chips message");

      // Empty result + selection hidden by filters, then simulated SSE refresh keeps focus/state.
      queryInput.focus();
      queryInput.value = "zzzz-no-match";
      queryInput.dispatch("input");
      assertEqual(handle.getState().matchedCount, 0, "no matches for sentinel query");
      assertEqual(handle.getState().isEmpty, true, "empty result state");
      assertEqual(handle.getState().selection, "T-286", "selection kept while hidden");
      assertEqual(handle.getState().selectionVisible, false, "selection marked hidden");
      const emptyEl = findByRole(root, "filter-empty-state")[0];
      assertEqual(emptyEl.hidden, false, "empty message visible before refresh");

      const updatedRaw = cloneJson(fixture);
      const t286 = updatedRaw.nodes.find((node) => node.id === "T-286");
      t286.title = "Fixture task T-286 refreshed";
      const updatedModel = buildDagModel(updatedRaw);
      const revisionB = `sha256:${"b".repeat(64)}`;
      const refreshResult = handle.update({
        model: updatedModel,
        revision: revisionB,
        source: "sse",
      });
      assertEqual(refreshResult.ok, true, "refresh update ok");
      assertEqual(refreshResult.updated, true, "refresh applied");
      assertEqual(refreshResult.budgetMs, 100, "refresh budget metadata");
      assertTrue(typeof refreshResult.durationMs === "number", "refresh duration metadata");
      assertEqual(doc.activeElement, queryInput, "search input keeps focus across refresh");
      assertEqual(queryInput.value, "zzzz-no-match", "draft query preserved across refresh");
      assertEqual(handle.getState().filters.query, "zzzz-no-match", "filters preserved across refresh");
      assertEqual(handle.getState().selection, "T-286", "selection preserved across refresh");
      assertDeepEqual(handle.getState().collapsed, { waves: ["W20"] }, "collapsed preserved across refresh");
      assertEqual(handle.getState().revision, revisionB, "revision updated");
      assertEqual(handle.getState().filtersPreserved, true, "filtersPreserved");
      assertEqual(handle.getState().selectionPreserved, true, "selectionPreserved");
      assertEqual(handle.getState().focusPreserved, true, "focusPreserved");
      assertEqual(handle.getState().collapsedPreserved, true, "collapsedPreserved");
      assertEqual(handle.getState().viewPreserved, true, "viewPreserved");
      assertEqual(handle.getState().totalCount, 300, "model refresh count preserved");

      // Focus on a chip survives refresh rebuild; focus outside the component is never stolen.
      handle.update({ filters: { status: "PENDING" }, model: updatedModel, source: "sse" });
      const statusRemove = findByAttr(root, "data-focus-key", "workflow-filter:chip:status")[0];
      statusRemove.focus();
      handle.update({ model: updatedModel, revision: `sha256:${"c".repeat(64)}`, source: "sse" });
      assertEqual(doc.activeElement.getAttribute("data-focus-key"), "workflow-filter:chip:status", "focused chip restored after refresh");
      assertEqual(container.contains(doc.activeElement), true, "restored chip inside container");

      const external = doc.createElement("button");
      doc.body.appendChild(external);
      external.focus();
      handle.update({ model: updatedModel, revision: `sha256:${"d".repeat(64)}`, source: "sse" });
      assertEqual(doc.activeElement, external, "refresh does not steal focus from outside");

      // First chip remove moves focus to control when no other chip remains.
      const currentStatusRemove = findByAttr(root, "data-focus-key", "workflow-filter:chip:status")[0];
      currentStatusRemove.focus();
      currentStatusRemove.click();
      assertEqual(handle.getState().activeCount, 0, "status chip removed");
      assertEqual(doc.activeElement, findControl(root, "status"), "focus moves to status select after final chip removal");
    },
  },
  {
    name: "filter-ui: styles helper loads filters.css and mount/update/unmount handle interface works",
    async fn() {
      assertEqual(workflowFilters.FILTERS_STYLESHEET, "/static/css/filters.css", "stylesheet path");
      assertEqual(workflowFilters.FILTERS_MODULE_STYLESHEET, "/static/css/filters.css", "normalized stylesheet path");
      assertEqual(workflowFilters.styles.length, 1, "styles export length");
      assertEqual(workflowFilters.styles[0], "/static/css/filters.css", "styles export path");
      assertTrue(workflowFilters.FILTER_TARGET_SIZE_PX >= 24, "target size metadata >=24");
      assertEqual(workflowFilters.FILTER_UI_BUDGET_MS, 100, "UI update budget metadata");
      assertEqual(FILTER_BUDGET_MS, 50, "pure filter budget metadata");
      assertEqual(filterState.FILTER_UI_UPDATE_BUDGET_MS, 100, "filter-state budget metadata");
      assertEqual(filterState.FILTER_UI_BUDGET.uiUpdateMs, 100, "budget object uiUpdateMs");
      assertEqual(filterState.FILTER_UI_BUDGET.tasks, 300, "budget object fixture scale");

      const doc = createFakeDocument();
      const calls = [];
      const loadStylesheet = (href, options) => {
        calls.push({ href, options });
        return Promise.resolve({ href });
      };
      const result = await workflowFilters.ensureFiltersStylesheet({ loadStylesheet }, doc);
      assertEqual(result.href, "/static/css/filters.css", "loader resolved stylesheet");
      assertEqual(calls.length, 1, "loader called once");
      assertEqual(calls[0].href, "/static/css/filters.css", "loader received filters.css path");
      assertEqual(calls[0].options.doc, doc, "loader received document");

      const fixture = await loadScaleFixture();
      const model = buildDagModel(fixture);
      const viewStateWrites = [];
      const container = doc.createElement("div");
      doc.body.appendChild(container);
      const handle = workflowFilters.mount(container, {
        document: doc,
        projectId: "proj-a",
        model,
        loadStylesheet,
        updateViewState(patch, viewName, projectId) {
          viewStateWrites.push({ patch, viewName, projectId });
        },
      });
      assertEqual(workflowFilters.getHandle(container), handle, "container handle registered");
      assertTrue(calls.length >= 2, "mount loads stylesheet via styles helper");
      assertTrue(viewStateWrites.length >= 1, "mount persists initial view state");
      assertEqual(viewStateWrites[0].viewName, "workflow", "view state scoped to workflow");
      assertEqual(viewStateWrites[0].projectId, "proj-a", "view state project scoped");
      assertTrue(isPlainObjectFilterState(viewStateWrites[0].patch.filters), "view state stores filters object");
      assertEqual(viewStateWrites[0].patch.filterQuery, "", "view state stores filter query");

      const updated = workflowFilters.update(container, { filters: { status: "BLOCKED" } });
      assertEqual(updated.ok, true, "top-level update works");
      assertEqual(updated.updated, true, "top-level update applied");
      assertDeepEqual(handle.getState().result.nodeIds, expectedFixtureIds(fixture, (node) => node.status === "BLOCKED"), "top-level update result exact");
      assertEqual(updated.budgetMs, 100, "update returns budget metadata");
      const lastViewState = viewStateWrites[viewStateWrites.length - 1];
      assertEqual(lastViewState.patch.filters.status, "BLOCKED", "view state persists updated filter");
      assertEqual(lastViewState.patch.filterQuery, "status=BLOCKED", "view state persists URL query");
      assertEqual(
        handle.getShareableHash("#/projects/proj-a/workflow"),
        "#/projects/proj-a/workflow?status=BLOCKED",
        "shareable hash round-trips active filters",
      );
      const roundTripped = filterState.parseFilterUrl(handle.getShareableHash("#/projects/proj-a/workflow"));
      assertDeepEqual(roundTripped.filters, { query: "", status: "BLOCKED", freshness: "", wave: "", agent: "", agentProfile: "", reviewGate: "" }, "shareable hash parses to same filters");

      // URL query on the initial location hash restores filters when no view state exists.
      const urlDoc = createFakeDocument();
      const urlContainer = urlDoc.createElement("div");
      urlDoc.body.appendChild(urlContainer);
      const urlHandle = workflowFilters.mount(urlContainer, {
        document: urlDoc,
        projectId: "proj-a",
        model,
        location: { hash: "#/projects/proj-a/workflow?status=FAILED&wave=W20" },
        persistViewState: false,
      });
      assertEqual(urlHandle.getState().filters.status, "FAILED", "initial URL hash status parsed");
      assertEqual(urlHandle.getState().filters.wave, "W20", "initial URL hash wave parsed");
      assertEqual(urlHandle.getState().activeCount, 2, "initial URL hash chips active");
      assertEqual(workflowFilters.buildShareableHash("#/projects/proj-a/workflow", urlHandle.getState()), "#/projects/proj-a/workflow?status=FAILED&wave=W20", "module shareable hash helper");

      assertEqual(handle.focus("status"), true, "focus helper finds control");
      assertEqual(doc.activeElement, findControl(handle.element, "status"), "focus helper focuses control");

      const direct = workflowFilters.update(handle, { filters: { status: "FAILED" } });
      assertEqual(direct.updated, true, "update by handle works");
      assertEqual(handle.getState().filters.status, "FAILED", "handle filter state updated");

      const unmounted = workflowFilters.unmount(container);
      assertEqual(unmounted, true, "unmount returns true");
      assertEqual(workflowFilters.getHandle(container), null, "handle removed");
      assertEqual(container.childNodes.length, 0, "root element removed from container");
      assertEqual(handle.update({ filters: { status: "PENDING" } }).ok, false, "unmounted handle refuses updates");
    },
  },
  {
    name: "filter-ui: measured update/filter budget metadata stays under 100ms target at 300 tasks",
    async fn() {
      const fixture = await loadScaleFixture();
      const model = buildDagModel(fixture);
      const doc = createFakeDocument();
      const container = doc.createElement("div");
      doc.body.appendChild(container);
      const handle = workflowFilters.mount(container, {
        document: doc,
        projectId: "proj-a",
        model,
        persistViewState: false,
      });
      const state = handle.getState();
      assertEqual(state.totalCount, 300, "300 tasks loaded");
      assertEqual(workflowFilters.FILTER_UI_BUDGET_MS, 100, "UI budget constant");
      assertEqual(state.budget.uiUpdateMs, 100, "state budget metadata");
      assertEqual(state.budget.tasks, 300, "state budget fixture scale");
      assertEqual(state.budget.filterTransformMs, 50, "state filter transform budget metadata");

      const stateMeasure = measureBest(() => {
        const next = filterState.updateFilterUiValue(state, "query", "fixture task T-29");
        return next.matchedCount;
      });
      const expected = expectedFixtureIds(fixture, (node) =>
        /fixture task t-29/i.test(`${node.id} ${node.title}`),
      );
      assertEqual(stateMeasure.result, expected.length, "measured filter subset count");
      assertTrue(stateMeasure.best < filterState.FILTER_UI_UPDATE_BUDGET_MS, "pure filter+state update best <100ms");
      assertTrue(stateMeasure.best < 50, "pure transform within <50ms filter transform target");

      let toggle = false;
      const uiMeasure = measureBest(
        () => {
          toggle = !toggle;
          const result = handle.update({
            filters: { query: toggle ? "Fixture task T-29" : "Fixture task T-30" },
            source: "budget-test",
          });
          return result.updated;
        },
        { warmup: 2, iterations: 5 },
      );
      assertEqual(uiMeasure.result, true, "DOM update applied during measurement");
      assertTrue(uiMeasure.best < 100, "DOM/UI update best <100ms at 300 tasks");
      const perf = {
        fixture: "scale-300",
        tasks: 300,
        stateUpdateMs: { best: Number(stateMeasure.best.toFixed(3)), median: Number(stateMeasure.median.toFixed(3)) },
        uiUpdateMs: { best: Number(uiMeasure.best.toFixed(3)), median: Number(uiMeasure.median.toFixed(3)) },
        budgetsMs: { filterTransform: 50, uiUpdate: 100 },
      };
      if (typeof console !== "undefined" && typeof console.log === "function") {
        console.log(`FILTER_UI_PERF ${JSON.stringify(perf)}`);
      }
    },
  },
  {
    name: "filter-ui: deterministic filter input scheduler coalesces rapid updates, flushes/applies/cancels with injectable timer and clock",
    async fn() {
      assertEqual(filterState.FILTER_INPUT_COALESCE_MS, 120, "default input coalesce delay metadata");
      assertEqual(filterState.DEFAULT_FILTER_INPUT_DEBOUNCE_MS, 120, "debounce alias metadata");
      assertEqual(filterState.FILTER_UI_BUDGET.inputCoalesceMs, 120, "budget exposes coalesce delay");
      assertDeepEqual(filterState.FILTER_SEARCH_FIELDS, ["id", "title", "objective"], "filter-state search fields include objective");
      for (const name of ["createFilterInputScheduler", "schedule", "scheduleFilter", "applyNow", "flush", "cancel"]) {
        assertEqual(typeof filterState[name], "function", `filter-state exports ${name}`);
      }

      const manual = createManualTimerAndClock(500);
      const applied = [];
      let mergeCalls = 0;
      const scheduler = filterState.createFilterInputScheduler({
        delayMs: 90,
        now: () => manual.getNow(),
        setTimeout: manual.setTimeout,
        clearTimeout: manual.clearTimeout,
        merge(previous, next) {
          mergeCalls += 1;
          const prior = Array.isArray(previous.combined) ? previous.combined : [previous.id];
          return { ...next, combined: [...prior, next.id] };
        },
        apply(request, meta) {
          applied.push({ request, meta });
          return { ok: true, id: request.id, meta };
        },
      });

      const first = scheduler.scheduleFilter({ id: "a" });
      assertEqual(first.scheduled, true, "first schedule accepted");
      assertEqual(first.coalesced, false, "first schedule not coalesced");
      assertEqual(first.delayMs, 90, "schedule timing delay metadata");
      manual.advance(30);
      const second = scheduler.scheduleFilter({ id: "b" });
      assertEqual(second.coalesced, true, "second rapid update coalesces");
      manual.advance(30);
      const third = scheduler.scheduleFilter({ id: "c" });
      assertEqual(third.coalesced, true, "third rapid update coalesces");
      assertEqual(third.pendingCoalesced, 2, "pending coalesce count metadata");
      assertEqual(manual.pendingCount(), 1, "coalesced into one timer");
      assertDeepEqual(manual.pendingDelays(), [90], "timer uses configured delay");
      const pendingSnapshot = scheduler.getSnapshot();
      assertEqual(pendingSnapshot.pending, true, "pending snapshot");
      assertEqual(pendingSnapshot.scheduleCount, 1, "one schedule burst");
      assertEqual(pendingSnapshot.coalesceCount, 2, "two coalesced updates");
      assertEqual(pendingSnapshot.appliedCount, 0, "nothing applied before flush");

      manual.advance(89);
      assertEqual(applied.length, 0, "not applied before debounce due time");
      manual.advance(1);
      assertEqual(applied.length, 1, "timer fired once after debounce");
      assertEqual(applied[0].request.id, "c", "final input value wins");
      assertDeepEqual(applied[0].request.combined, ["a", "b", "c"], "merge preserved coalesced sequence");
      assertEqual(applied[0].meta.reason, "timer", "timer apply reason");
      assertEqual(mergeCalls, 2, "merge invoked for each coalesced update");
      const afterTimer = scheduler.getSnapshot();
      assertEqual(afterTimer.pending, false, "pending cleared after timer");
      assertEqual(afterTimer.appliedCount, 1, "single apply counted");
      assertEqual(afterTimer.lastTiming.delayMs, 90, "timing records delay");
      assertEqual(afterTimer.lastTiming.coalescedCount, 2, "timing records coalesced count");
      assertEqual(afterTimer.lastTiming.waitedMs, 90, "timing records waited duration");
      assertTrue(afterTimer.lastTiming.waitedMs >= afterTimer.lastTiming.delayMs, "waited at least debounce delay");

      scheduler.schedule({ id: "d" });
      const cancelled = scheduler.cancel();
      assertEqual(cancelled.cancelled, true, "cancel clears pending timer");
      assertEqual(manual.pendingCount(), 0, "cancel clears timer handle");
      assertEqual(scheduler.getPendingRequest(), null, "no pending request after cancel");
      manual.advance(200);
      assertEqual(applied.length, 1, "cancelled update never applies");

      scheduler.schedule({ id: "e" });
      const flushed = scheduler.flush();
      assertEqual(flushed.applied, true, "flush applies pending request");
      assertEqual(flushed.flushed, true, "flush flag true");
      assertEqual(flushed.result.id, "e", "flush returns apply result");
      assertEqual(applied[1].request.id, "e", "flushed request applied");
      assertEqual(applied[1].meta.reason, "flush", "flush reason recorded");

      const immediate = scheduler.applyNow({ id: "f" });
      assertEqual(immediate.applied, true, "applyNow explicit request applied");
      assertEqual(applied[2].request.id, "f", "applyNow explicit request delivered");
      assertEqual(applied[2].meta.reason, "applyNow", "applyNow reason recorded");

      scheduler.schedule({ id: "g" });
      const immediatePending = scheduler.applyNow();
      assertEqual(immediatePending.applied, true, "applyNow flushes pending request");
      assertEqual(applied[3].request.id, "g", "pending request applied by applyNow");

      scheduler.schedule({ id: "h" });
      assertEqual(scheduler.getPendingRequest().id, "h", "pending request inspectable");
      scheduler.cancel();

      const wrapperScheduler = filterState.createFilterInputScheduler({
        delayMs: 30,
        now: () => manual.getNow(),
        setTimeout: manual.setTimeout,
        clearTimeout: manual.clearTimeout,
        apply(request) {
          return { echoed: request.value };
        },
      });
      assertEqual(filterState.schedule(wrapperScheduler, { value: "x" }).scheduled, true, "standalone schedule");
      assertEqual(filterState.cancel(wrapperScheduler).cancelled, true, "standalone cancel");
      assertEqual(filterState.scheduleFilter(wrapperScheduler, { value: "y" }).scheduled, true, "standalone scheduleFilter");
      const wrapperFlush = filterState.flush(wrapperScheduler);
      assertEqual(wrapperFlush.applied, true, "standalone flush applies");
      assertEqual(wrapperFlush.result.echoed, "y", "standalone flush result");
      assertEqual(filterState.scheduleFilter(wrapperScheduler, { value: "z" }).scheduled, true, "standalone reschedule");
      const wrapperApplyNow = filterState.applyNow(wrapperScheduler);
      assertEqual(wrapperApplyNow.applied, true, "standalone applyNow applies");
      assertEqual(wrapperApplyNow.result.echoed, "z", "standalone applyNow result");
    },
  },
  {
    name: "filter-ui: coalesced search input preserves focus/selection/chips/counts/empty/clear/URL/view-state and leaks nothing after destroy",
    async fn() {
      const fixture = await loadScaleFixture();
      const model = buildDagModel(fixture);
      const manual = createManualTimerAndClock(1000);
      const doc = createFakeDocument();
      const container = doc.createElement("div");
      doc.body.appendChild(container);
      const viewStateWrites = [];
      const handle = workflowFilters.mount(container, {
        document: doc,
        projectId: "proj-a",
        model,
        idPrefix: "wf-coalesce",
        filters: { wave: "W20" },
        selection: "T-286",
        collapsed: { waves: ["W20"] },
        revision: `sha256:${"e".repeat(64)}`,
        coalesceInput: true,
        debounceMs: 120,
        now: () => manual.getNow(),
        setTimeout: manual.setTimeout,
        clearTimeout: manual.clearTimeout,
        updateViewState(patch, viewName, projectId) {
          viewStateWrites.push({ patch: cloneJson(patch), viewName, projectId });
        },
      });
      const root = container.childNodes[0];
      const initialWrites = viewStateWrites.length;
      assertEqual(handle.getState().filters.wave, "W20", "initial filter active");
      assertEqual(handle.getState().matchedCount, 15, "initial W20 subset");

      const queryInput = findControl(root, "query");
      const clearAll = findByRole(root, "filter-clear-all")[0];
      const liveRegion = doc.getElementById("wf-coalesce-live");
      const emptyEl = findByRole(root, "filter-empty-state")[0];
      queryInput.focus();
      queryInput.value = "T-2";
      queryInput.dispatch("input");
      queryInput.value = "T-28";
      queryInput.dispatch("input");
      queryInput.value = "T-287";
      queryInput.dispatch("input");

      assertEqual(handle.getState().filters.query, "", "state remains old until debounce flush");
      assertEqual(queryInput.value, "T-287", "final typed input value preserved");
      assertEqual(doc.activeElement, queryInput, "focus stays on input while pending");
      assertEqual(manual.pendingCount(), 1, "rapid inputs coalesce into one timer");
      assertEqual(root.getAttribute("data-filter-pending"), "true", "pending indicator set");
      assertEqual(viewStateWrites.length, initialWrites, "view state not written before flush");
      const pending = handle.getScheduleState();
      assertEqual(pending.pending, true, "scheduler pending");
      assertEqual(pending.scheduleCount, 1, "one scheduled burst");
      assertEqual(pending.coalesceCount, 2, "two inputs coalesced");
      assertEqual(pending.pendingCoalesced, 2, "pending coalesced metadata");
      assertEqual(pending.delayMs, 120, "scheduler delay metadata");

      manual.advance(119);
      assertEqual(handle.getState().filters.query, "", "not applied before 120ms");
      assertEqual(manual.pendingCount(), 1, "timer still pending at 119ms");
      manual.advance(1);
      assertEqual(handle.getState().filters.query, "T-287", "final query applied on timer");
      assertDeepEqual(handle.getState().result.nodeIds, ["T-287"], "graph node ids filtered to match");
      assertDeepEqual(handle.getState().result.table.rowIds, ["T-287"], "table row ids filtered to match");
      assertDeepEqual(handle.getState().result.graph.nodeIds, ["T-287"], "graph projection filtered to match");
      assertEqual(handle.getState().matchedCount, 1, "matched count");
      assertEqual(handle.getState().resultCountLabel, "1 of 300 tasks", "count label updated");
      assertEqual(handle.getState().activeCount, 2, "query and wave chips active");
      assertDeepEqual(handle.getState().chips.map((chip) => chip.key), ["query", "wave"], "chips updated deterministically");
      assertEqual(handle.getState().selection, "T-286", "selection preserved");
      assertEqual(handle.getState().selectionVisible, false, "selection hidden by filter");
      assertDeepEqual(handle.getState().collapsed, { waves: ["W20"] }, "collapsed state preserved");
      assertEqual(clearAll.disabled, false, "clear-all enabled with active filters");
      assertEqual(emptyEl.hidden, true, "empty message hidden for match");
      assertEqual(liveRegion.textContent, "Search filter applied. Showing 1 of 300 tasks.", "polite announcement updated");
      assertEqual(handle.getQueryString(), "q=T-287&wave=W20", "URL query synced");
      assertEqual(root.getAttribute("data-filter-query"), "q=T-287&wave=W20", "root URL metadata synced");
      assertEqual(queryInput.value, "T-287", "input value stable after flush");
      assertEqual(doc.activeElement, queryInput, "focus remains on input after flush");
      assertEqual(root.getAttribute("data-filter-pending"), "false", "pending indicator cleared");
      assertEqual(manual.pendingCount(), 0, "no timer pending after flush");
      const afterFlush = handle.getScheduleState();
      assertEqual(afterFlush.pending, false, "scheduler idle after flush");
      assertEqual(afterFlush.appliedCount, 1, "one coalesced apply");
      assertEqual(afterFlush.lastTiming.delayMs, 120, "timing delay recorded");
      assertEqual(afterFlush.lastTiming.coalescedCount, 2, "timing coalesce count recorded");
      assertEqual(afterFlush.lastTiming.waitedMs, 120, "timing waited duration recorded");
      assertTrue(typeof afterFlush.lastTiming.applyMs === "number", "timing apply duration recorded");
      const lastWrite = viewStateWrites[viewStateWrites.length - 1];
      assertEqual(lastWrite.patch.filters.query, "T-287", "view state persists final query");
      assertEqual(lastWrite.patch.filterQuery, "q=T-287&wave=W20", "view state persists URL query");
      assertEqual(lastWrite.patch.selection, "T-286", "view state persists selection");
      assertDeepEqual(lastWrite.patch.collapsed, { waves: ["W20"] }, "view state persists collapsed state");
      assertEqual(lastWrite.projectId, "proj-a", "view state project scoped");

      // Rapid query + select changes coalesce together without losing final values.
      const statusSelect = findControl(root, "status");
      handle.scheduleFilter("query", "T-287");
      statusSelect.value = "FAILED";
      statusSelect.dispatch("change");
      assertEqual(manual.pendingCount(), 1, "query+select coalesce into one timer");
      assertEqual(handle.getScheduleState().pending, true, "mixed filter update pending");
      manual.advance(120);
      assertEqual(handle.getState().filters.query, "T-287", "coalesced query preserved with select");
      assertEqual(handle.getState().filters.status, "FAILED", "coalesced select preserved with query");
      assertEqual(handle.getState().matchedCount, 0, "combined coalesced filters matched count");
      assertEqual(emptyEl.hidden, false, "coalesced empty result visible");
      assertEqual(handle.getState().queryString, "q=T-287&status=FAILED&wave=W20", "coalesced URL includes both updates");
      assertDeepEqual(handle.getState().chips.map((chip) => chip.key), ["query", "status", "wave"], "coalesced chips ordered");
      clearAll.click();
      assertEqual(handle.getState().activeCount, 0, "cleared before next sequence");
      assertEqual(handle.getState().matchedCount, 300, "full fixture restored after clear");
      handle.setFilter("wave", "W20");
      assertEqual(handle.getState().filters.wave, "W20", "baseline wave restored");
      assertEqual(handle.getState().selection, "T-286", "selection preserved through coalesced clear-all");

      // Scheduled empty-result state.
      queryInput.value = "zzzz-no-match";
      queryInput.dispatch("input");
      manual.advance(120);
      assertEqual(handle.getState().isEmpty, true, "empty result applied");
      assertEqual(handle.getState().isFilteredEmpty, true, "filtered empty classification");
      assertEqual(emptyEl.hidden, false, "empty message shown");
      assertEqual(emptyEl.textContent, "No tasks match the active filters.", "empty message text");
      assertEqual(handle.getState().resultCountLabel, "0 of 300 tasks", "empty count label");
      assertEqual(liveRegion.textContent, "Search filter applied. No tasks match the active filters.", "empty announcement");
      assertEqual(handle.getQueryString(), "q=zzzz-no-match&wave=W20", "empty result URL synced");
      assertEqual(handle.getState().selection, "T-286", "selection preserved on empty result");
      assertDeepEqual(handle.getState().collapsed, { waves: ["W20"] }, "collapsed preserved on empty result");

      // Deterministic flush applies immediately and clears the pending timer.
      queryInput.focus();
      queryInput.value = "";
      queryInput.dispatch("input");
      assertEqual(manual.pendingCount(), 1, "blank query scheduled");
      const flushed = handle.flush();
      assertEqual(flushed.ok, true, "flush ok");
      assertEqual(flushed.flushed, true, "flush applied pending");
      assertEqual(flushed.applied, true, "flush applied flag");
      assertEqual(flushed.updated, true, "flush updated state");
      assertEqual(manual.pendingCount(), 0, "flush cleared timer");
      assertEqual(handle.getState().filters.query, "", "flush applied final blank query");
      assertEqual(handle.getState().matchedCount, 15, "flush restores W20 subset");
      assertEqual(uniqueIds(handle.getState().result.nodeIds).length, 15, "flush result deterministic W20 count");
      assertEqual(emptyEl.hidden, true, "empty hidden after flush restores match");
      assertEqual(handle.getState().resultCountLabel, "15 of 300 tasks", "restored count label");
      assertEqual(liveRegion.textContent, "Search filter applied. Showing 15 of 300 tasks.", "flush announcement");
      assertEqual(doc.activeElement, queryInput, "focus retained across flush");
      assertEqual(flushed.timing.appliedAt, manual.getNow(), "flush timing metadata appliedAt");
      assertEqual(root.getAttribute("data-filter-pending"), "false", "flush clears pending indicator");

      // Scheduled select update applied immediately by applyNow; timer cannot double-apply.
      const scheduledStatus = handle.scheduleFilter("status", "FAILED");
      assertEqual(scheduledStatus.ok, true, "scheduleFilter ok");
      assertEqual(scheduledStatus.scheduled, true, "scheduleFilter scheduled");
      assertEqual(scheduledStatus.pending, true, "scheduleFilter pending");
      assertEqual(scheduledStatus.timing.delayMs, 120, "scheduleFilter timing delay");
      assertTrue(Number.isFinite(scheduledStatus.timing.scheduledAt), "scheduleFilter scheduledAt timestamp");
      const appliedNow = handle.applyNow();
      assertEqual(appliedNow.ok, true, "applyNow ok");
      assertEqual(appliedNow.applied, true, "applyNow applied");
      assertEqual(appliedNow.flushed, true, "applyNow flushed pending");
      assertEqual(appliedNow.timing.reason, "applyNow", "applyNow reason metadata");
      assertEqual(handle.getState().filters.status, "FAILED", "applyNow applied select filter");
      assertDeepEqual(handle.getState().result.nodeIds, ["T-289"], "FAILED W20 fixture subset");
      assertDeepEqual(handle.getState().chips.map((chip) => chip.key), ["status", "wave"], "chips deterministic after applyNow");
      assertEqual(handle.getState().queryString, "status=FAILED&wave=W20", "URL synced after applyNow");
      assertEqual(manual.pendingCount(), 0, "applyNow cleared timer");
      const appliedCountBeforeAdvance = handle.getScheduleState().appliedCount;
      manual.advance(500);
      assertEqual(handle.getScheduleState().appliedCount, appliedCountBeforeAdvance, "timer cannot double-apply");

      // Cancel prevents application and preserves state/view-state.
      const writesBeforeCancel = viewStateWrites.length;
      const cancelScheduled = handle.scheduleFilter("freshness", "ACTIVE");
      assertEqual(cancelScheduled.pending, true, "freshness scheduled");
      manual.advance(60);
      const cancelResult = handle.cancel();
      assertEqual(cancelResult.ok, true, "cancel ok");
      assertEqual(cancelResult.cancelled, true, "cancel reports cancellation");
      assertEqual(manual.pendingCount(), 0, "cancel cleared timer");
      assertEqual(root.getAttribute("data-filter-pending"), "false", "cancel cleared pending indicator");
      assertEqual(handle.getState().filters.freshness, "", "cancelled filter not applied");
      manual.advance(500);
      assertEqual(handle.getState().filters.freshness, "", "cancelled filter stays unapplied");
      assertEqual(viewStateWrites.length, writesBeforeCancel, "cancel does not write view state");
      const emptyFlush = handle.flush();
      assertEqual(emptyFlush.ok, true, "flush with nothing pending ok");
      assertEqual(emptyFlush.flushed, false, "nothing pending flushed false");
      assertEqual(emptyFlush.applied, false, "nothing pending applied false");

      // Direct update cancels stale pending input; clear-all also cancels pending input.
      handle.scheduleFilter("query", "T-286");
      const direct = handle.setFilter("query", "T-287");
      assertEqual(direct.updated, true, "direct setFilter applied");
      assertEqual(handle.getState().filters.query, "T-287", "direct filter wins over pending");
      assertEqual(handle.getScheduleState().pending, false, "direct update cancels pending");
      assertEqual(manual.pendingCount(), 0, "direct update clears timer");
      manual.advance(500);
      assertEqual(handle.getState().filters.query, "T-287", "cancelled pending query does not overwrite direct state");

      handle.scheduleFilter("query", "zzzz-stale");
      clearAll.click();
      assertEqual(handle.getState().activeCount, 0, "clear-all cleared filters");
      assertEqual(handle.getState().filters.query, "", "clear-all cleared pending query");
      assertEqual(handle.getState().matchedCount, 300, "clear-all restored full fixture");
      assertEqual(clearAll.disabled, true, "clear-all disabled after clearing");
      assertEqual(doc.activeElement, queryInput, "clear-all returns focus to search input");
      assertEqual(handle.getScheduleState().pending, false, "clear-all cancels pending");
      assertEqual(manual.pendingCount(), 0, "clear-all cleared timer");
      manual.advance(500);
      assertEqual(handle.getState().filters.query, "", "cancelled pending query does not reappear after clear-all");

      // XSS payload coalesced through the same path stays inert text.
      const payload = `<img src=x onerror="alert(1)">`;
      queryInput.value = payload;
      queryInput.dispatch("input");
      manual.advance(120);
      const payloadChip = findByRole(root, "filter-chip")[0];
      assertIncludes(textOf(payloadChip), payload, "coalesced payload rendered as inert text");
      assertEqual(findAll(root, (el) => ["SCRIPT", "IMG"].includes(el.tagName)).length, 0, "no executable elements created");
      assertEqual(liveRegion.getAttribute("aria-live"), "polite", "polite live region preserved");
      assertEqual(emptyEl.getAttribute("role"), "note", "empty message role preserved");

      const perf = {
        fixture: "scale-300",
        tasks: 300,
        debounceMs: 120,
        coalescedInputs: 2,
        scheduling: afterFlush.lastTiming,
        appliedCountAtFirstFlush: afterFlush.appliedCount,
      };
      if (typeof console !== "undefined" && typeof console.log === "function") {
        console.log(`FILTER_COALESCE_PERF ${JSON.stringify(perf)}`);
      }

      // No post-destroy state leak: unmount cancels timer, stale forced callbacks are inert.
      const events = [];
      handle.subscribe((payload) => events.push(payload));
      const stateBeforeUnmount = handle.getState();
      const queryBeforeUnmount = stateBeforeUnmount.filters.query;
      const writesBeforeUnmount = viewStateWrites.length;
      const leakSchedule = handle.scheduleFilter("query", "T-286", { announce: true });
      assertEqual(leakSchedule.pending, true, "pending scheduled before destroy");
      assertTrue(manual.pendingCount() >= 1, "timer armed before destroy");
      handle.unmount();
      assertEqual(manual.pendingCount(), 0, "unmount clears timer");
      assertEqual(handle.getScheduleState().pending, false, "unmount cancels scheduler");
      manual.forceRunAll();
      assertEqual(handle.getState(), stateBeforeUnmount, "destroyed handle state object unchanged");
      assertEqual(handle.getState().filters.query, queryBeforeUnmount, "post-destroy query unchanged");
      assertEqual(viewStateWrites.length, writesBeforeUnmount, "post-destroy view state not written");
      assertEqual(events.length, 0, "post-destroy listener not called");
      const postDestroySchedule = handle.scheduleFilter("query", "T-287");
      assertEqual(postDestroySchedule.ok, false, "destroyed schedule refused");
      assertEqual(postDestroySchedule.reason, "unmounted", "destroyed schedule reason");
      const postDestroyFlush = handle.flush();
      assertEqual(postDestroyFlush.ok, false, "destroyed flush refused");
      assertEqual(postDestroyFlush.reason, "unmounted", "destroyed flush reason");
      assertEqual(container.childNodes.length, 0, "root removed from container");
    },
  },
  {
    name: "filter-ui: canonical objective query matches unique objective-only word in UI/results and missing/empty objective stays deterministic",
    async fn() {
      const fixture = await loadScaleFixture();
      const unique = "objectiveonlytermzqx7391";
      const objective = `Unique Objective ${unique}`;
      const raw = cloneJson(fixture);
      raw.nodes = raw.nodes.map((node) => ({
        ...node,
        objective: node.id === "T-287" ? `  ${objective}  ` : "",
      }));
      const model = buildDagModel(raw);
      assertEqual(model.nodes.length, 300, "300-task canonical fixture with canonical objective field");
      assertTrue(model.nodes.every((node) => typeof node.objective === "string"), "every node objective is canonical string");
      assertEqual(model.nodeById["T-287"].objective, objective, "objective preserved/trimmed");
      assertEqual(model.nodeById["T-287"].objectiveText, objective, "objectiveText preserved");
      assertIncludes(model.nodeById["T-287"].searchText, unique, "node searchText includes objective");
      assertEqual(model.nodeById["T-286"].objective, "", "empty objective stays empty");
      assertEqual(model.tableRows.find((row) => row.id === "T-287").objective, objective, "table row objective preserved");

      assertDeepEqual(workflowFilters.FILTER_SEARCH_FIELDS, ["id", "title", "objective"], "workflow-filters search fields include objective");
      assertIncludes(workflowFilters.WORKFLOW_FILTERS_INSTRUCTIONS, "objective", "instructions mention objective");
      const queryDefinition = workflowFilters.FILTER_CONTROL_DEFINITIONS.find((definition) => definition.key === "query");
      assertIncludes(queryDefinition.placeholder, "objective", "search placeholder mentions objective");
      assertIncludes(queryDefinition.description, "objective", "search control description mentions objective");

      const doc = createFakeDocument();
      const container = doc.createElement("div");
      doc.body.appendChild(container);
      const handle = workflowFilters.mount(container, {
        document: doc,
        projectId: "proj-a",
        model,
        idPrefix: "wf-objective",
        persistViewState: false,
      });
      const root = container.childNodes[0];
      const queryInput = findControl(root, "query");
      const liveRegion = doc.getElementById("wf-objective-live");
      const emptyEl = findByRole(root, "filter-empty-state")[0];
      queryInput.value = `  ${unique.toUpperCase()}  `;
      queryInput.dispatch("input");
      assertEqual(handle.getState().filters.query, unique.toUpperCase(), "query normalized case/whitespace");
      assertDeepEqual(handle.getState().result.nodeIds, ["T-287"], "objective-only unique word matches task in filter result");
      assertDeepEqual(handle.getState().result.graph.nodeIds, ["T-287"], "graph projected IDs match objective task");
      assertDeepEqual(handle.getState().result.table.rowIds, ["T-287"], "table projected IDs match objective task");
      assertDeepEqual(handle.getState().result.tableRows.map((row) => row.id), ["T-287"], "table rows match objective task");
      assertEqual(handle.getState().result.tableRows[0].objective, objective, "result row preserves objective");
      assertEqual(handle.getState().matchedCount, 1, "objective match count");
      assertEqual(handle.getState().chips[0].key, "query", "query chip active");
      assertEqual(handle.getState().resultCountLabel, "1 of 300 tasks", "objective result count label");
      assertEqual(emptyEl.hidden, true, "empty message hidden for objective match");
      assertEqual(liveRegion.textContent, "Search filter applied. Showing 1 of 300 tasks.", "objective match announced politely");
      assertEqual(root.getAttribute("data-result-count"), "1", "root result metadata reflects objective match");

      const clearAll = findByRole(root, "filter-clear-all")[0];
      clearAll.click();
      assertEqual(handle.getState().matchedCount, 300, "clear-all restores all tasks");
      assertEqual(handle.getState().filters.query, "", "query cleared");
      assertEqual(liveRegion.textContent, "All filters cleared. Showing all 300 tasks.", "clear-all announcement");

      // Missing/empty objective (canonical fixture without objective field) is deterministic and no error.
      const missingModel = buildDagModel(fixture);
      assertTrue(missingModel.nodes.every((node) => node.objective === ""), "missing objective normalizes to empty string");
      assertEqual(missingModel.nodeById["T-287"].objective, "", "missing objective node empty");
      assertIncludes(missingModel.nodeById["T-287"].searchText, "t-287", "missing objective keeps id search text");
      assertFalse(missingModel.nodeById["T-287"].searchText.includes(unique), "missing objective contributes no search text");

      const missingDoc = createFakeDocument();
      const missingContainer = missingDoc.createElement("div");
      missingDoc.body.appendChild(missingContainer);
      const missingHandle = workflowFilters.mount(missingContainer, {
        document: missingDoc,
        projectId: "proj-a",
        model: missingModel,
        idPrefix: "wf-objective-missing",
        persistViewState: false,
      });
      const missingRoot = missingContainer.childNodes[0];
      const missingInput = findControl(missingRoot, "query");
      const missingEmpty = findByRole(missingRoot, "filter-empty-state")[0];
      missingInput.value = unique;
      missingInput.dispatch("input");
      assertEqual(missingHandle.getState().matchedCount, 0, "missing/empty objective yields zero matches");
      assertEqual(missingHandle.getState().isFilteredEmpty, true, "deterministic filtered empty");
      assertEqual(missingEmpty.hidden, false, "empty message visible");
      assertEqual(missingEmpty.textContent, "No tasks match the active filters.", "filtered empty message deterministic");
      assertDeepEqual(missingHandle.getState().result.graph.nodeIds, [], "graph empty deterministically");
      assertDeepEqual(missingHandle.getState().result.table.rowIds, [], "table empty deterministically");
      missingInput.value = "T-287";
      missingInput.dispatch("input");
      assertDeepEqual(missingHandle.getState().result.nodeIds, ["T-287"], "id search still works with missing objective");
    },
  },
  {
    name: "filter-ui: workflow filter DOM traversal/focus accepts non-Array NodeList/HTMLCollection-like childNodes and updates in place",
    async fn() {
      const fixture = await loadScaleFixture();
      const model = buildDagModel(fixture);
      const doc = createFakeDocument();
      const container = doc.createElement("div");
      doc.body.appendChild(container);
      const handle = workflowFilters.mount(container, {
        document: doc,
        projectId: "proj-a",
        model,
        idPrefix: "wf-nodelist",
        persistViewState: false,
      });
      const root = container.childNodes[0];
      convertChildNodesToArrayLike(root, { iterable: false });
      assertEqual(Array.isArray(root.childNodes), false, "root childNodes is not an Array");
      assertEqual(typeof root.childNodes.length, "number", "array-like exposes length");
      assertEqual(typeof root.childNodes.item, "function", "array-like exposes item()");
      assertEqual(typeof root.childNodes[Symbol.iterator], "undefined", "non-iterable array-like has no Symbol.iterator");
      assertEqual(Array.isArray(root.childNodes[0].childNodes), false, "nested childNodes are non-Array array-like too");

      const statusControl = findControl(root, "status");
      assertTrue(Boolean(statusControl), "control found through non-Array test traversal");
      assertEqual(handle.focus("status"), true, "focus traversal accepts non-Array array-like childNodes");
      assertEqual(doc.activeElement, statusControl, "status select focused via array-like traversal");

      const updated = handle.update({
        filters: { status: "FAILED" },
        focusTarget: "workflow-filter:chip:status",
        source: "nodelist-test",
      });
      assertEqual(updated.ok, true, "update with non-Array childNodes ok");
      assertEqual(updated.updated, true, "update applied with non-Array childNodes");
      assertEqual(handle.getState().chips.length, 1, "chip rebuilt in place");
      assertEqual(handle.getState().result.nodeIds.length, 1, "filtered result updated");
      const focusedChip = doc.activeElement;
      assertTrue(Boolean(focusedChip), "focus restored to chip remove control");
      assertEqual(focusedChip.getAttribute("data-focus-key"), "workflow-filter:chip:status", "chip focus key restored through array-like traversal");
      assertTrue(container.contains(focusedChip), "focused chip inside container");
      assertEqual(findByRole(root, "filter-chip").length, 1, "chip visible through array-like traversal");

      // Real HTMLCollection/NodeList-like objects are usually iterable too; accept both forms.
      convertChildNodesToArrayLike(root, { iterable: true });
      assertEqual(Array.isArray(root.childNodes), false, "iterable collection still not Array");
      assertEqual(typeof root.childNodes[Symbol.iterator], "function", "iterable collection exposes iterator");
      assertEqual(handle.focus("query"), true, "focus traversal accepts iterable non-Array children");
      assertEqual(doc.activeElement, findControl(root, "query"), "query input focused with iterable array-like children");
    },
  },
];

function uniqueIds(ids) {
  return Array.from(new Set(ids));
}

// Local alias to avoid importing assertNotEqual specifically when not needed elsewhere.
function assertNotEqual(actual, expected, message = "values should differ") {
  assertTrue(actual !== expected, message);
}
