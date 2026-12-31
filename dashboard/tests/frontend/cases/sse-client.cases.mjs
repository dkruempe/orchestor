/**
 * Shared SSE client frontend cases (Node wrapper + restricted browser harness).
 *
 * EventSource, fetch and timers are injected fakes; no real timers, network or
 * storage are used.
 */
import {
  assertEqual,
  assertFalse,
  assertIncludes,
  assertNotEqual,
  assertThrows,
  assertTrue,
} from "../testkit.mjs";
import * as sse from "../../../static/js/sse-client.mjs";
import * as stateCore from "../../../static/js/state.mjs";

const PROJECT_ID = "proj-1";
const REV_A = `sha256:${"a".repeat(64)}`;
const REV_B = `sha256:${"b".repeat(64)}`;
const REV_C = `sha256:${"c".repeat(64)}`;
const REV_INVALID = `sha256:${"z".repeat(64)}`;
const GENERATED = "2026-12-30T12:00:00+00:00";
const EPOCH_1 = "epoch-one";
const EPOCH_2 = "epoch-two";

function connectedPayload(epoch, sequence, revision, extra = {}) {
  return {
    project_id: PROJECT_ID,
    epoch,
    sequence,
    revision,
    timestamp: GENERATED,
    retry_ms: 2000,
    ...extra,
  };
}

function stateChangedPayload(epoch, sequence, revision, changedDomains = ["tasks"], extra = {}) {
  return {
    project_id: PROJECT_ID,
    epoch,
    sequence,
    revision,
    changed_domains: changedDomains,
    history_length: sequence + 10,
    timestamp: GENERATED,
    ...extra,
  };
}

function createFakeTimers() {
  let now = 0;
  let nextId = 1;
  const tasks = new Map();
  const timers = {
    setTimeout(fn, ms) {
      const id = nextId;
      nextId += 1;
      const delay = typeof ms === "number" && Number.isFinite(ms) ? Math.max(0, ms) : 0;
      tasks.set(id, { fn, at: now + delay });
      return id;
    },
    clearTimeout(id) {
      tasks.delete(id);
    },
  };
  return {
    timers,
    now: () => now,
    pendingCount: () => tasks.size,
    delays: () => Array.from(tasks.values()).map((task) => Math.max(0, task.at - now)).sort((a, b) => a - b),
    advance(ms) {
      const target = now + Math.max(0, typeof ms === "number" && Number.isFinite(ms) ? ms : 0);
      let guard = 0;
      while (true) {
        let next = null;
        for (const [id, task] of tasks.entries()) {
          if (task.at <= target) {
            if (!next || task.at < next.task.at || (task.at === next.task.at && id < next.id)) {
              next = { id, task };
            }
          }
        }
        if (!next) {
          break;
        }
        tasks.delete(next.id);
        now = next.task.at;
        next.task.fn();
        guard += 1;
        if (guard > 1000) {
          throw new Error("fake timer loop detected");
        }
      }
      now = target;
    },
  };
}

async function settle() {
  for (let i = 0; i < 25; i += 1) {
    await Promise.resolve();
  }
}

function createEventSourceHarness() {
  const instances = [];
  class FakeEventSource {
    constructor(url, options) {
      this.url = url;
      this.options = options;
      this.meta = null;
      this.closed = false;
      this.listeners = new Map();
      instances.push(this);
    }
    addEventListener(type, handler) {
      if (!this.listeners.has(type)) {
        this.listeners.set(type, []);
      }
      this.listeners.get(type).push(handler);
    }
    removeEventListener(type, handler) {
      const list = this.listeners.get(type);
      if (!list) {
        return;
      }
      const index = list.indexOf(handler);
      if (index >= 0) {
        list.splice(index, 1);
      }
    }
    listenerCount(type) {
      return (this.listeners.get(type) || []).length;
    }
    close() {
      this.closed = true;
    }
    dispatch(type, event = {}) {
      const payload = { type, ...event };
      for (const handler of (this.listeners.get(type) || []).slice()) {
        handler(payload);
      }
    }
    emitOpen() {
      this.dispatch("open");
    }
    emitError() {
      this.dispatch("error");
    }
    emitConnected(data, lastEventId) {
      this.dispatch("connected", {
        data: typeof data === "string" ? data : JSON.stringify(data),
        lastEventId:
          lastEventId === undefined && data && typeof data === "object"
            ? `${data.epoch}:${data.sequence}`
            : lastEventId,
      });
    }
    emitStateChanged(data, lastEventId) {
      this.dispatch("state_changed", {
        data: typeof data === "string" ? data : JSON.stringify(data),
        lastEventId:
          lastEventId === undefined && data && typeof data === "object"
            ? `${data.epoch}:${data.sequence}`
            : lastEventId,
      });
    }
    emitRaw(type, rawData, lastEventId) {
      this.dispatch(type, { data: rawData, lastEventId });
    }
  }
  const factory = (url, meta) => {
    const es = new FakeEventSource(url, { withCredentials: false });
    es.meta = meta;
    return es;
  };
  return { instances, factory, FakeEventSource };
}

function createPollingFetch(handler) {
  const calls = [];
  const fetchImpl = async (url, options = {}) => {
    calls.push({ url, options });
    const callNumber = calls.length;
    const spec = typeof handler === "function" ? handler(callNumber, url, options) : handler;
    if (spec instanceof Error) {
      throw spec;
    }
    if (spec && spec.error instanceof Error) {
      throw spec.error;
    }
    const revision =
      spec && Object.prototype.hasOwnProperty.call(spec, "revision")
        ? spec.revision
        : REV_A;
    const payload = {
      ok: true,
      data: {
        projects: [{ project_id: PROJECT_ID, revision, degraded: false }],
      },
      error: null,
      generated_at: GENERATED,
      revision: null,
    };
    return {
      ok: true,
      status: 200,
      headers: {
        get(name) {
          return String(name).toLowerCase() === "etag" ? null : null;
        },
      },
      async text() {
        return JSON.stringify(payload);
      },
    };
  };
  return { fetchImpl, calls };
}

function createFakeElement() {
  const attrs = new Map();
  return {
    textContent: "",
    attrs,
    setAttribute(name, value) {
      attrs.set(String(name), String(value));
    },
    getAttribute(name) {
      return attrs.has(String(name)) ? attrs.get(String(name)) : null;
    },
  };
}

export const cases = [
  {
    name: "sse: exports helpers, validates project ids and parses event ids",
    async fn() {
      assertEqual(typeof sse.createSseClient, "function");
      assertEqual(typeof sse.buildEventsUrl, "function");
      assertEqual(typeof sse.computeBackoffDelay, "function");
      assertEqual(typeof sse.parseEventId, "function");
      assertEqual(typeof sse.getConnectionStatusInfo, "function");
      assertEqual(typeof sse.renderSseStatusInto, "function");
      assertEqual(sse.SSE_STATES, ["connected", "reconnecting", "polling", "disconnected"]);
      assertEqual(sse.POLLING_MESSAGE, "Live stream unavailable; polling for updates automatically.");
      const pollingInfo = sse.getConnectionStatusInfo("polling");
      assertEqual(pollingInfo.state, "polling");
      assertEqual(pollingInfo.label, "Live updates via polling");
      assertEqual(pollingInfo.message, "Live stream unavailable; polling for updates automatically.");
      assertTrue(pollingInfo.polling);
      assertFalse(pollingInfo.connected);
      assertFalse(pollingInfo.message.includes("disconnected"));
      assertFalse(pollingInfo.message.includes("stale"));
      const disconnectedInfo = sse.getConnectionStatusInfo("disconnected");
      assertEqual(disconnectedInfo.state, "disconnected");
      assertEqual(disconnectedInfo.message, stateCore.CONNECTION_MESSAGES.disconnected);
      assertFalse(disconnectedInfo.polling);
      assertEqual(sse.buildEventsUrl("proj-1"), "/api/projects/proj-1/events");
      assertEqual(sse.buildEventsUrl("Project_1.test"), "/api/projects/Project_1.test/events");
      for (const bad of ["", "a/b", "../x", ".hidden", "secret-token", "plain-password", "has space", "a\\b"]) {
        assertThrows(
          () => sse.buildEventsUrl(bad),
          (error) => error.name === "SseClientError" && error.code === "invalid_project_id",
          `expected invalid project id: ${bad}`,
        );
      }
      assertThrows(
        () => sse.createSseClient("a/b"),
        (error) => error.code === "invalid_project_id",
      );

      assertEqual(sse.parseEventId("epoch-1:5"), { epoch: "epoch-1", sequence: 5 });
      assertEqual(sse.parseEventId(" a:b:7 "), { epoch: "a:b", sequence: 7 });
      assertEqual(sse.parseEventId("epoch:0"), { epoch: "epoch", sequence: 0 });
      for (const bad of [null, undefined, "", "bad", "epoch:", ":1", "epoch:-1", "epoch:abc", "epoch:1.5", 123]) {
        assertEqual(sse.parseEventId(bad), null, `expected invalid event id: ${String(bad)}`);
      }

      assertEqual(sse.computeBackoffDelay(1), 2000);
      assertEqual(sse.computeBackoffDelay(2), 4000);
      assertEqual(sse.computeBackoffDelay(3), 8000);
      assertEqual(sse.computeBackoffDelay(4), 16000);
      assertEqual(sse.computeBackoffDelay(5), 30000);
      assertEqual(sse.computeBackoffDelay(8), 30000);
      assertEqual(sse.computeBackoffDelay(0), 2000);
      assertEqual(
        [1, 2, 3, 4, 5].map((attempt) =>
          sse.computeBackoffDelay(attempt, { retryMs: 2000, maxRetryMs: 10000 }),
        ),
        [2000, 4000, 8000, 10000, 10000],
      );
      assertEqual(sse.computeBackoffDelay(1, { retryMs: 1 }), sse.MIN_RETRY_MS);
      assertEqual(sse.computeBackoffDelay(3, { retryMs: 500 }), 2000);
    },
  },
  {
    name: "sse: exposes connected/reconnecting/disconnected transitions and polite status hooks",
    async fn() {
      const harness = createEventSourceHarness();
      const clock = createFakeTimers();
      const poll = createPollingFetch({ revision: REV_A });
      const announcements = [];
      const statusChanges = [];
      const statusSubscription = [];
      const client = sse.createSseClient(PROJECT_ID, {
        eventSourceFactory: harness.factory,
        fetchImpl: poll.fetchImpl,
        timers: clock.timers,
        coalesceMs: 0,
        onRefetch: () => {},
        announcementQueue: {
          announceConnection(state) {
            announcements.push(state);
          },
        },
        onStatusChange(info) {
          statusChanges.push(info);
        },
      });
      assertEqual(client.url, `/api/projects/${PROJECT_ID}/events`);
      assertEqual(client.getState().status, "disconnected");
      assertEqual(client.getState().ariaLive, "polite");
      assertEqual(client.getStatus(), "disconnected");

      const infoConnected = sse.getConnectionStatusInfo("connected");
      assertEqual(infoConnected.state, "connected");
      assertEqual(infoConnected.ariaLive, "polite");
      assertEqual(infoConnected.channel, "polite");
      assertEqual(infoConnected.message, stateCore.CONNECTION_MESSAGES.connected);
      assertTrue(infoConnected.connected);
      assertEqual(
        sse.getConnectionStatusInfo("reconnecting").message,
        stateCore.CONNECTION_MESSAGES.reconnecting,
      );
      assertEqual(
        sse.getConnectionStatusInfo("bogus").message,
        stateCore.CONNECTION_MESSAGES.disconnected,
      );
      const element = createFakeElement();
      sse.renderSseStatusInto(element, "reconnecting");
      assertEqual(element.textContent, stateCore.CONNECTION_MESSAGES.reconnecting);
      assertEqual(element.getAttribute("aria-live"), "polite");
      assertEqual(element.getAttribute("role"), "status");
      assertEqual(element.getAttribute("data-connection"), "reconnecting");

      const unsubscribe = client.subscribeStatus((info) => {
        statusSubscription.push(info.state);
      });
      client.start();
      assertEqual(client.getState().status, "reconnecting");
      assertEqual(harness.instances.length, 1);
      assertEqual(harness.instances[0].url, `/api/projects/${PROJECT_ID}/events`);
      assertEqual(harness.instances[0].meta.lastEventId, null);
      assertEqual(harness.instances[0].meta.projectId, PROJECT_ID);
      assertEqual(announcements, ["reconnecting"]);

      const first = harness.instances[0];
      first.emitOpen();
      assertEqual(client.getStatus(), "connected");
      assertEqual(announcements, ["reconnecting", "connected"]);
      first.emitConnected(connectedPayload(EPOCH_1, 0, REV_A));
      assertEqual(client.getStatus(), "connected");
      assertEqual(announcements, ["reconnecting", "connected"]);
      const connectedState = client.getState();
      assertEqual(connectedState.lastEventId, `${EPOCH_1}:0`);
      assertEqual(connectedState.epoch, EPOCH_1);
      assertEqual(connectedState.sequence, 0);
      assertEqual(connectedState.lastRevision, REV_A);
      assertEqual(connectedState.refetchCount, 0);

      first.emitError();
      assertTrue(first.closed);
      assertEqual(first.listenerCount("open"), 0);
      assertEqual(first.listenerCount("error"), 0);
      assertEqual(first.listenerCount("connected"), 0);
      assertEqual(first.listenerCount("state_changed"), 0);
      assertEqual(client.getStatus(), "reconnecting");
      assertTrue(client.getState().pollingActive);
      assertTrue(announcements.includes("reconnecting"));
      const announcementCountAfterError = announcements.length;

      clock.advance(2000);
      await settle();
      assertEqual(harness.instances.length, 2);
      assertEqual(harness.instances[1].meta.lastEventId, `${EPOCH_1}:0`);
      harness.instances[1].emitOpen();
      harness.instances[1].emitConnected(connectedPayload(EPOCH_1, 0, REV_A));
      assertEqual(client.getState().refetchCount, 1);
      assertEqual(client.getState().lastRefetch.reason, "reconnect");
      assertTrue(client.getState().lastRefetch.reasons.includes("reconnect"));
      assertTrue(announcements.length > announcementCountAfterError);

      unsubscribe();
      const beforeStop = statusSubscription.length;
      client.stop();
      assertEqual(client.getStatus(), "disconnected");
      assertTrue(harness.instances[1].closed);
      assertEqual(client.getState().refetchCount, 1);
      assertEqual(clock.pendingCount(), 0);
      assertEqual(statusSubscription.length, beforeStop);
      assertTrue(announcements.includes("disconnected"));
      assertTrue(statusChanges.length >= 3);
      client.stop();
      assertEqual(client.getStatus(), "disconnected");
    },
  },
  {
    name: "sse: refetches on reconnect, server epoch restart and revision changes",
    async fn() {
      const harness = createEventSourceHarness();
      const clock = createFakeTimers();
      const poll = createPollingFetch({ revision: REV_A });
      const refetches = [];
      const client = sse.createSseClient(PROJECT_ID, {
        eventSourceFactory: harness.factory,
        fetchImpl: poll.fetchImpl,
        timers: clock.timers,
        pollIntervalMs: 60000,
        maxRetryMs: 10000,
        coalesceMs: 0,
        onRefetch(info) {
          refetches.push(info);
        },
      });
      client.start();
      const first = harness.instances[0];
      first.emitOpen();
      first.emitConnected(connectedPayload(EPOCH_1, 2, REV_A));
      await settle();
      assertEqual(refetches.length, 0);

      first.emitError();
      clock.advance(2000);
      await settle();
      const second = harness.instances[1];
      assertEqual(second.meta.lastEventId, `${EPOCH_1}:2`);
      assertEqual(second.meta.epoch, EPOCH_1);
      assertEqual(second.meta.sequence, 2);
      second.emitOpen();
      second.emitConnected(connectedPayload(EPOCH_1, 2, REV_A));
      await settle();
      assertEqual(refetches.length, 1);
      assertEqual(refetches[0].reason, "reconnect");
      assertEqual(refetches[0].revision, REV_A);
      assertTrue(refetches[0].reasons.includes("reconnect"));
      assertFalse(refetches[0].reasons.includes("epoch_changed"));
      assertFalse(refetches[0].reasons.includes("revision_changed"));

      second.emitConnected(connectedPayload(EPOCH_1, 2, REV_A));
      await settle();
      assertEqual(refetches.length, 1);

      second.emitError();
      clock.advance(2000);
      await settle();
      const third = harness.instances[2];
      assertEqual(third.meta.lastEventId, `${EPOCH_1}:2`);
      third.emitOpen();
      third.emitConnected(connectedPayload(EPOCH_2, 0, REV_A));
      await settle();
      assertEqual(refetches.length, 2);
      assertEqual(refetches[1].reason, "epoch_changed");
      assertTrue(refetches[1].reasons.includes("epoch_changed"));
      assertEqual(refetches[1].epoch, EPOCH_2);
      assertEqual(client.getState().epoch, EPOCH_2);
      assertEqual(client.getState().sequence, 0);
      assertEqual(client.getState().lastEventId, `${EPOCH_2}:0`);

      third.emitError();
      clock.advance(2000);
      await settle();
      const fourth = harness.instances[3];
      assertEqual(fourth.meta.lastEventId, `${EPOCH_2}:0`);
      fourth.emitOpen();
      fourth.emitConnected(connectedPayload(EPOCH_2, 5, REV_B));
      await settle();
      assertEqual(refetches.length, 3);
      assertEqual(refetches[2].reason, "revision_changed");
      assertTrue(refetches[2].reasons.includes("revision_changed"));
      assertTrue(refetches[2].reasons.includes("reconnect"));
      assertEqual(refetches[2].revision, REV_B);
      assertEqual(refetches[2].previousRevision, REV_A);
      assertEqual(client.getState().lastRevision, REV_B);
      assertEqual(client.getState().lastEventId, `${EPOCH_2}:5`);
      fourth.emitOpen();
      client.stop();
      assertEqual(clock.pendingCount(), 0);
    },
  },
  {
    name: "sse: suppresses duplicate sequences, stale epochs and duplicate revisions",
    async fn() {
      const harness = createEventSourceHarness();
      const clock = createFakeTimers();
      const refetches = [];
      const client = sse.createSseClient(PROJECT_ID, {
        eventSourceFactory: harness.factory,
        timers: clock.timers,
        coalesceMs: 0,
        onRefetch(info) {
          refetches.push(info);
        },
      });
      client.start();
      const es = harness.instances[0];
      es.emitOpen();
      es.emitConnected(connectedPayload(EPOCH_1, 0, REV_A));
      assertEqual(refetches.length, 0);

      es.emitStateChanged(stateChangedPayload(EPOCH_1, 1, REV_B, ["tasks", "history"]));
      await settle();
      assertEqual(refetches.length, 1);
      assertEqual(refetches[0].reason, "state_changed");
      assertEqual(refetches[0].revision, REV_B);
      assertEqual(refetches[0].changedDomains, ["tasks", "history"]);
      assertEqual(refetches[0].changed_domains, ["tasks", "history"]);
      assertEqual(client.getState().sequence, 1);
      assertEqual(client.getState().lastRevision, REV_B);
      assertEqual(client.getState().lastEventId, `${EPOCH_1}:1`);

      es.emitStateChanged(stateChangedPayload(EPOCH_1, 1, REV_B, ["tasks"]));
      assertEqual(refetches.length, 1);

      es.emitStateChanged(stateChangedPayload(EPOCH_1, 2, REV_B, ["tasks"]));
      assertEqual(refetches.length, 1);
      assertEqual(client.getState().sequence, 2);
      assertEqual(client.getState().lastEventId, `${EPOCH_1}:2`);

      es.emitStateChanged(stateChangedPayload(EPOCH_1, 1, REV_C, ["tasks"]));
      assertEqual(refetches.length, 1);
      assertEqual(client.getState().lastRevision, REV_B);

      es.emitStateChanged(stateChangedPayload(EPOCH_2, 9, REV_C, ["tasks"]));
      assertEqual(refetches.length, 1);
      assertEqual(client.getState().lastRevision, REV_B);

      es.emitStateChanged(stateChangedPayload(EPOCH_1, 3, REV_C, ["tasks"], { project_id: "other-project" }));
      assertEqual(refetches.length, 1);

      es.emitRaw("state_changed", "not json", `${EPOCH_1}:3`);
      assertEqual(refetches.length, 1);

      es.emitStateChanged(stateChangedPayload(EPOCH_1, 3, REV_INVALID, ["tasks"]));
      assertEqual(refetches.length, 1);

      es.emitStateChanged(stateChangedPayload(EPOCH_1, 3, REV_C, ["tasks", "unknown_domain", "tasks"]));
      await settle();
      assertEqual(refetches.length, 2);
      assertEqual(refetches[1].revision, REV_C);
      assertEqual(refetches[1].changedDomains, ["tasks"]);
      assertEqual(client.getState().sequence, 3);
      assertEqual(client.getState().lastRevision, REV_C);
      client.stop();
    },
  },
  {
    name: "sse: coalesces rapid state_changed bursts into one refetch",
    async fn() {
      const harness = createEventSourceHarness();
      const clock = createFakeTimers();
      const refetches = [];
      const client = sse.createSseClient(PROJECT_ID, {
        eventSourceFactory: harness.factory,
        timers: clock.timers,
        coalesceMs: 50,
        onRefetch(info) {
          refetches.push(info);
        },
      });
      client.start();
      const es = harness.instances[0];
      es.emitOpen();
      es.emitConnected(connectedPayload(EPOCH_1, 0, REV_A));
      es.emitStateChanged(stateChangedPayload(EPOCH_1, 1, REV_B, ["tasks"]));
      es.emitStateChanged(stateChangedPayload(EPOCH_1, 2, REV_C, ["waves", "tasks"]));
      assertEqual(refetches.length, 0);
      const pending = client.getState().pendingStateChange;
      assertTrue(Boolean(pending));
      assertEqual(pending.revision, REV_C);
      assertEqual(pending.eventCount, 2);
      assertEqual(client.getState().lastRevision, REV_C);
      clock.advance(49);
      assertEqual(refetches.length, 0);
      clock.advance(1);
      await settle();
      assertEqual(refetches.length, 1);
      assertEqual(refetches[0].reason, "state_changed");
      assertEqual(refetches[0].revision, REV_C);
      assertEqual(refetches[0].changedDomains, ["tasks", "waves"]);
      assertEqual(refetches[0].coalescedEvents, 2);
      assertEqual(client.getState().pendingStateChange, null);

      es.emitStateChanged(stateChangedPayload(EPOCH_1, 3, REV_C, ["tasks"]));
      clock.advance(100);
      await settle();
      assertEqual(refetches.length, 1);
      assertEqual(client.getState().sequence, 3);
      client.stop();
      assertEqual(clock.pendingCount(), 0);
    },
  },
  {
    name: "sse: bounded backoff uses retry guidance and stops after max attempts",
    async fn() {
      const harness = createEventSourceHarness();
      const clock = createFakeTimers();
      const poll = createPollingFetch({ revision: REV_A });
      const announcements = [];
      const refetches = [];
      const client = sse.createSseClient(PROJECT_ID, {
        eventSourceFactory: harness.factory,
        fetchImpl: poll.fetchImpl,
        timers: clock.timers,
        pollIntervalMs: 60000,
        retryMs: 2000,
        maxRetryMs: 5000,
        maxReconnectAttempts: 2,
        coalesceMs: 0,
        announcementQueue: {
          announceConnection(state) {
            announcements.push(state);
          },
        },
        onRefetch(info) {
          refetches.push(info);
        },
      });
      client.start();
      const first = harness.instances[0];
      first.emitOpen();
      first.emitConnected(connectedPayload(EPOCH_1, 0, REV_A, { retry_ms: 3000 }));
      assertEqual(client.getState().retryMs, 3000);
      assertEqual(client.getState().backoffDelays, [3000, 5000]);

      first.emitError();
      assertEqual(client.getState().reconnectAttempt, 1);
      assertTrue(clock.delays().includes(3000));
      assertEqual(client.getStatus(), "reconnecting");
      clock.advance(3000);
      await settle();
      assertEqual(harness.instances.length, 2);

      const second = harness.instances[1];
      second.emitError();
      assertEqual(client.getState().reconnectAttempt, 2);
      assertTrue(clock.delays().includes(5000));
      assertFalse(clock.delays().includes(6000));
      clock.advance(5000);
      await settle();
      assertEqual(harness.instances.length, 3);

      const third = harness.instances[2];
      third.emitError();
      assertEqual(client.getState().reconnectAttempt, 2);
      assertEqual(client.getStatus(), "polling");
      assertTrue(client.getState().pollingActive);
      assertTrue(announcements.includes("polling"));
      assertFalse(announcements.includes("disconnected"));
      assertEqual(
        client.getConnectionStatusInfo().message,
        "Live stream unavailable; polling for updates automatically.",
      );
      const instanceCount = harness.instances.length;
      clock.advance(100000);
      await settle();
      assertEqual(harness.instances.length, instanceCount);
      client.stop();
      assertEqual(client.getStatus(), "disconnected");
      assertTrue(announcements.includes("disconnected"));
      assertEqual(clock.pendingCount(), 0);
      assertEqual(refetches.length, 0);
    },
  },
  {
    name: "sse: falls back to bounded polling when EventSource is unsupported",
    async fn() {
      const clock = createFakeTimers();
      const poll = createPollingFetch((call) => {
        if (call === 1) {
          return { revision: REV_A };
        }
        if (call === 2) {
          return { revision: REV_A };
        }
        if (call === 3) {
          return { revision: REV_B };
        }
        if (call === 4) {
          return { error: new Error("network CANARY_SESSION ses_CANARY /home/secret") };
        }
        return { revision: REV_C };
      });
      const announcements = [];
      const refetches = [];
      const client = sse.createSseClient(PROJECT_ID, {
        EventSource: null,
        fetchImpl: poll.fetchImpl,
        timers: clock.timers,
        pollIntervalMs: 10,
        coalesceMs: 0,
        announcementQueue: {
          announceConnection(state) {
            announcements.push(state);
          },
        },
        onRefetch(info) {
          refetches.push(info);
        },
      });
      assertEqual(client.getState().pollingActive, false);
      client.start();
      assertEqual(client.getStatus(), "polling");
      assertTrue(client.getState().pollingActive);
      assertEqual(client.getState().pollIntervalMs, sse.MIN_POLL_INTERVAL_MS);
      assertEqual(announcements, ["polling"]);
      const pollingStatus = client.getConnectionStatusInfo();
      assertEqual(pollingStatus.state, "polling");
      assertEqual(pollingStatus.message, "Live stream unavailable; polling for updates automatically.");
      assertFalse(pollingStatus.message.includes("Disconnected"));
      const pollingElement = createFakeElement();
      sse.renderSseStatusInto(pollingElement, "polling");
      assertEqual(pollingElement.textContent, sse.POLLING_MESSAGE);
      assertEqual(pollingElement.getAttribute("data-connection"), "polling");
      assertEqual(clock.delays(), [sse.MIN_POLL_INTERVAL_MS]);

      clock.advance(500);
      await settle();
      assertEqual(poll.calls.length, 1);
      assertEqual(poll.calls[0].url, "/api/projects");
      assertEqual(poll.calls[0].options.method, "GET");
      assertEqual(poll.calls[0].options.credentials, "omit");
      assertEqual(poll.calls[0].options.cache, "no-store");
      assertEqual(poll.calls[0].options.mode, "same-origin");
      assertEqual(poll.calls[0].options.redirect, "error");
      assertEqual(poll.calls[0].options.headers.Accept, "application/json");
      assertFalse(Object.prototype.hasOwnProperty.call(poll.calls[0].options.headers, "Cookie"));
      assertEqual(refetches.length, 1);
      assertEqual(refetches[0].reason, "polling");
      assertEqual(refetches[0].revision, REV_A);
      assertTrue(refetches[0].reasons.includes("polling_fallback"));
      assertEqual(client.getState().lastRevision, REV_A);
      assertEqual(clock.delays(), [sse.MIN_POLL_INTERVAL_MS]);

      clock.advance(500);
      await settle();
      assertEqual(poll.calls.length, 2);
      assertEqual(refetches.length, 1);
      assertEqual(clock.delays(), [sse.MIN_POLL_INTERVAL_MS]);

      clock.advance(500);
      await settle();
      assertEqual(poll.calls.length, 3);
      assertEqual(refetches.length, 2);
      assertEqual(refetches[1].revision, REV_B);
      assertEqual(refetches[1].previousRevision, REV_A);
      assertTrue(refetches[1].reasons.includes("revision_changed"));
      assertEqual(client.getState().lastRevision, REV_B);

      clock.advance(500);
      await settle();
      assertEqual(poll.calls.length, 4);
      assertEqual(refetches.length, 2);
      const pollError = client.getState().lastPollError;
      assertTrue(typeof pollError === "string" && pollError.length > 0);
      assertFalse(pollError.includes("CANARY_SESSION"));
      assertFalse(pollError.includes("ses_CANARY"));
      assertFalse(pollError.includes("/home/secret"));
      assertEqual(clock.delays(), [sse.MIN_POLL_INTERVAL_MS]);

      clock.advance(500);
      await settle();
      assertEqual(poll.calls.length, 5);
      assertEqual(refetches.length, 3);
      assertEqual(refetches[2].revision, REV_C);
      assertEqual(client.getState().lastPollError, null);

      client.stop();
      assertEqual(client.getStatus(), "disconnected");
      assertEqual(client.getState().active, false);
      assertEqual(client.getState().pollingActive, false);
      assertTrue(announcements.includes("disconnected"));
      assertEqual(clock.pendingCount(), 0);
      const callsAtStop = poll.calls.length;
      clock.advance(10000);
      await settle();
      assertEqual(poll.calls.length, callsAtStop);
    },
  },
  {
    name: "sse: errors start polling fallback while bounded reconnect still runs",
    async fn() {
      const harness = createEventSourceHarness();
      const clock = createFakeTimers();
      const poll = createPollingFetch({ revision: REV_A });
      const refetches = [];
      const client = sse.createSseClient(PROJECT_ID, {
        eventSourceFactory: harness.factory,
        fetchImpl: poll.fetchImpl,
        timers: clock.timers,
        pollIntervalMs: 500,
        retryMs: 2000,
        coalesceMs: 0,
        onRefetch(info) {
          refetches.push(info);
        },
      });
      client.start();
      const first = harness.instances[0];
      first.emitOpen();
      first.emitConnected(connectedPayload(EPOCH_1, 0, REV_A));
      first.emitError();
      assertEqual(client.getStatus(), "reconnecting");
      assertTrue(client.getState().pollingActive);
      assertTrue(clock.delays().includes(2000));
      assertTrue(clock.delays().includes(500));

      clock.advance(2000);
      await settle();
      assertEqual(harness.instances.length, 2);
      assertTrue(poll.calls.length >= 1);
      assertEqual(refetches.length, 0);
      const second = harness.instances[1];
      second.emitOpen();
      assertFalse(client.getState().pollingActive);
      second.emitConnected(connectedPayload(EPOCH_1, 0, REV_A));
      await settle();
      assertEqual(client.getState().pollingActive, false);
      assertEqual(refetches.length, 1);
      assertEqual(refetches[0].reason, "reconnect");
      const pollCallsAfterConnect = poll.calls.length;
      clock.advance(2000);
      await settle();
      assertEqual(poll.calls.length, pollCallsAfterConnect);
      client.stop();
      assertEqual(clock.pendingCount(), 0);
    },
  },
  {
    name: "sse: stop cleans up listeners, timers and callbacks without duplicate application",
    async fn() {
      const harness = createEventSourceHarness();
      const clock = createFakeTimers();
      const refetches = [];
      const client = sse.createSseClient(PROJECT_ID, {
        eventSourceFactory: harness.factory,
        timers: clock.timers,
        coalesceMs: 50,
        onRefetch(info) {
          refetches.push(info);
        },
      });
      client.start();
      const es = harness.instances[0];
      es.emitOpen();
      es.emitConnected(connectedPayload(EPOCH_1, 0, REV_A));
      es.emitStateChanged(stateChangedPayload(EPOCH_1, 1, REV_B, ["tasks"]));
      assertEqual(refetches.length, 0);
      assertTrue(client.getState().pendingStateChange !== null);
      client.stop();
      assertTrue(es.closed);
      assertEqual(es.listenerCount("open"), 0);
      assertEqual(es.listenerCount("error"), 0);
      assertEqual(es.listenerCount("connected"), 0);
      assertEqual(es.listenerCount("state_changed"), 0);
      assertEqual(clock.pendingCount(), 0);
      assertEqual(client.getState().pendingStateChange, null);
      assertEqual(client.getState().active, false);
      assertEqual(client.getStatus(), "disconnected");

      es.emitStateChanged(stateChangedPayload(EPOCH_1, 2, REV_C, ["tasks"]));
      es.emitError();
      clock.advance(10000);
      await settle();
      assertEqual(refetches.length, 0);
      assertEqual(harness.instances.length, 1);
      assertEqual(clock.pendingCount(), 0);
      client.stop();
      client.destroy();
      client.close();
      assertEqual(harness.instances.length, 1);
      assertEqual(refetches.length, 0);
    },
  },
  {
    name: "sse: malformed connected events and mismatched projects are ignored safely",
    async fn() {
      const harness = createEventSourceHarness();
      const clock = createFakeTimers();
      const refetches = [];
      const client = sse.createSseClient(PROJECT_ID, {
        eventSourceFactory: harness.factory,
        fetchImpl: createPollingFetch({ revision: REV_A }).fetchImpl,
        timers: clock.timers,
        pollIntervalMs: 60000,
        coalesceMs: 0,
        onRefetch(info) {
          refetches.push(info);
        },
      });
      client.start();
      const es = harness.instances[0];
      es.emitOpen();
      es.emitConnected(connectedPayload(EPOCH_1, 0, REV_A, { project_id: "other-project" }));
      assertEqual(client.getState().lastRevision, null);
      assertEqual(client.getState().lastEventId, null);
      es.emitRaw("connected", "not-json", `${EPOCH_1}:0`);
      assertEqual(client.getState().lastRevision, null);
      es.emitRaw("connected", "<script>alert(1)</script>", `${EPOCH_1}:0`);
      assertEqual(client.getState().lastRevision, null);
      es.emitConnected(connectedPayload(EPOCH_1, 0, REV_INVALID));
      assertEqual(client.getState().lastRevision, null);
      es.emitConnected(connectedPayload(EPOCH_1, 0, REV_A), `${EPOCH_1}:5`);
      assertEqual(client.getState().lastRevision, null);
      es.emitConnected(connectedPayload(EPOCH_1, 0, REV_A));
      assertEqual(client.getState().lastRevision, REV_A);
      assertEqual(refetches.length, 0);
      assertNotEqual(client.getState().lastEventId, null);
      client.stop();
    },
  },
];
