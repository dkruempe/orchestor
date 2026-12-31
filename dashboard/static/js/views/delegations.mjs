/**
 * Phase 2 delegations view.
 *
 * Consumes `GET /api/projects/{projectId}/delegations` through the injected
 * read-only API client and renders the flat chronological delegation list plus
 * the nested parent/child session tree with redacted session labels, depth,
 * task/review links, results, verification levels, timestamps, sources and the
 * protocol-evidence note. No full session ids, token paths/hashes or absolute
 * paths are rendered; all state strings are inert text through `dom.mjs`. No
 * mutation controls exist.
 */
import * as domCore from "../dom.mjs";
import * as formatCore from "../format.mjs";
import * as routesCore from "../routes.mjs";
import * as stylesCore from "../styles.mjs";
import {
  buildProjectApiPath,
  captureFocusKey,
  cleanText,
  formatScalar,
  formatTimestamp,
  getVerificationPresentation,
  isPlainObject,
  normalizeViewError,
  renderDefinitionList,
  renderLinkNav,
  renderStatusBadge,
  renderStatusPanel,
  replaceContainer,
  resolveApiGet,
  resolveProjectId,
  restoreFocusKey,
} from "./projects.mjs";
import {
  buildRecoveryLinks,
  ensureViewsBStylesheet,
  formatSessionRef,
  renderErrorPanel,
  renderGroupHeader,
  renderGroupSection,
  renderRefreshNotice,
  renderVerificationSurface,
  toNonNegativeInteger,
} from "./model-lock.mjs";

export const VIEW_STYLESHEET = "/static/css/views-b.css";
export const VIEW_MODULE_STYLESHEET = stylesCore.normalizeStylesheetPath(VIEW_STYLESHEET);
export const styles = Object.freeze([VIEW_MODULE_STYLESHEET]);

export const DELEGATIONS_API_SUFFIX = "/delegations";
const ASSOCIATION_ID_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
const MAX_TREE_DEPTH = 64;

export function delegationsApiPath(projectId) {
  return buildProjectApiPath(projectId, DELEGATIONS_API_SUFFIX);
}

function normalizeAssociationId(value) {
  if (typeof value !== "string") {
    return null;
  }
  const trimmed = value.trim();
  return ASSOCIATION_ID_RE.test(trimmed) ? trimmed : null;
}

function normalizeResult(value) {
  const key = cleanText(value, { fallback: "", maxLength: 40 }).toUpperCase();
  if (key === "MATCH") {
    return {
      key: "MATCH",
      label: "MATCH",
      icon: "✓",
      tone: "pass",
      description: "Delegation model resolved to the locked model.",
    };
  }
  if (key === "MISMATCH") {
    return {
      key: "MISMATCH",
      label: "MISMATCH",
      icon: "✕",
      tone: "fail",
      description: "Delegation model did not match the locked model.",
    };
  }
  return {
    key: key || "UNKNOWN",
    label: key ? formatCore.formatStatusLabel(key) : "Unknown",
    icon: "?",
    tone: "unknown",
    description: "Delegation result is not recognized.",
  };
}

function normalizeDelegation(item, index) {
  const source = isPlainObject(item) ? item : {};
  const verification = getVerificationPresentation(source.verification_level);
  const result = normalizeResult(source.result);
  const taskId = normalizeAssociationId(source.task_id);
  const reviewId = normalizeAssociationId(source.review_id);
  return {
    id: cleanText(source.id, { fallback: `Delegation ${index + 1}`, maxLength: 80 }),
    at: formatTimestamp(source.at, "Not recorded"),
    stage: cleanText(source.stage, { fallback: "—", maxLength: 100 }),
    agent: cleanText(source.agent, { fallback: "—", maxLength: 120 }),
    taskId,
    taskDisplay: taskId || cleanText(source.task_id, { fallback: "—", maxLength: 80 }),
    reviewId,
    reviewDisplay: reviewId || cleanText(source.review_id, { fallback: "—", maxLength: 80 }),
    delegationDepth: toNonNegativeInteger(source.delegation_depth),
    parentSession: formatSessionRef(source.parent_session),
    childSession: formatSessionRef(source.child_session),
    parentModelId: cleanText(source.parent_model_id, { fallback: "—", maxLength: 200 }),
    configuredModelId: cleanText(source.configured_model_id, { fallback: "—", maxLength: 200 }),
    resolvedModelId: cleanText(source.resolved_model_id, { fallback: "—", maxLength: 200 }),
    runtimeModelId: cleanText(source.runtime_model_id, { fallback: "—", maxLength: 200 }),
    verificationLevel: verification.level,
    verificationLabel: verification.label,
    verificationIcon: verification.icon,
    verificationTone: verification.tone,
    verificationDescription: verification.description,
    verificationLimitation: verification.limitation,
    result: result.key,
    resultLabel: result.label,
    resultIcon: result.icon,
    resultTone: result.tone,
    resultDescription: result.description,
    source: cleanText(source.source, { fallback: "—", maxLength: 200 }),
    lockVersion: formatScalar(source.lock_version, "—"),
    verifiedAt: formatTimestamp(source.verified_at, "—"),
  };
}

function normalizeTreeNode(node, index, level, seen) {
  const source = isPlainObject(node) ? node : {};
  if (seen && seen.has(source)) {
    return null;
  }
  if (level > MAX_TREE_DEPTH) {
    return null;
  }
  if (seen) {
    seen.add(source);
  }
  const checkIds = Array.isArray(source.check_ids)
    ? source.check_ids
        .map((value) => cleanText(value, { fallback: "", maxLength: 80 }))
        .filter((value) => value.length > 0)
    : [];
  const childrenRaw = Array.isArray(source.children) ? source.children : [];
  const children = [];
  for (let childIndex = 0; childIndex < childrenRaw.length; childIndex += 1) {
    const child = normalizeTreeNode(childrenRaw[childIndex], childIndex, level + 1, seen);
    if (child) {
      children.push(child);
    }
  }
  const session = formatSessionRef(source.session);
  const depth = toNonNegativeInteger(source.delegation_depth);
  return {
    key: `tree:${level}:${index}:${session}:${depth}`,
    session,
    depth,
    treeLevel: level + 1,
    firstSeenAt: formatTimestamp(source.first_seen_at, "Not recorded"),
    checkIds,
    children,
  };
}

export function buildDelegationsViewModel(data, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const malformed = !isPlainObject(data);
  const source = isPlainObject(data) ? data : {};
  const requestedProjectId = routesCore.isValidProjectId(opts.projectId) ? opts.projectId : null;
  const sourceProjectId = routesCore.isValidProjectId(source.project_id) ? source.project_id : null;
  const projectId = sourceProjectId || requestedProjectId;
  const validId = Boolean(projectId);
  const displayId = cleanText(projectId || source.project_id || opts.projectId, {
    fallback: "Unknown project",
    maxLength: 128,
  });
  const delegationsRaw = Array.isArray(source.delegations) ? source.delegations : [];
  const delegations = delegationsRaw
    .filter(isPlainObject)
    .map((item, index) => normalizeDelegation(item, index));
  const treeRaw = Array.isArray(source.tree) ? source.tree : [];
  const seen = new Set();
  const tree = [];
  for (let index = 0; index < treeRaw.length; index += 1) {
    const node = normalizeTreeNode(treeRaw[index], index, 0, seen);
    if (node) {
      tree.push(node);
    }
  }
  const count = Number.isInteger(source.count) && source.count >= 0
    ? source.count
    : delegations.length;
  const note =
    cleanText(source.note, { fallback: "", maxLength: 600 }) ||
    formatCore.PROTOCOL_PARENTAGE_LIMITATION;
  const authoritativeSource = cleanText(source.authoritative_source, {
    fallback: "state.json project.model_lock.delegation_checks",
    maxLength: 200,
  });
  const mismatchCount = delegations.filter((entry) => entry.result === "MISMATCH").length;
  const empty = delegations.length === 0 && tree.length === 0;
  return {
    kind: "delegations",
    malformed,
    projectId,
    validId,
    displayId,
    delegations,
    tree,
    count,
    mismatchCount,
    note,
    authoritativeSource,
    empty,
    treeEmpty: tree.length === 0,
    protocolLimitation: formatCore.PROTOCOL_PARENTAGE_LIMITATION,
    verifiedLimitation: formatCore.VERIFIED_LIMITATION,
    authorityLimitation: formatCore.DERIVED_AUTHORITY_LIMITATION,
  };
}

// --------------------------------------------------------------------------- DOM rendering

function buildAssociationNode(doc, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const id = typeof opts.id === "string" && ASSOCIATION_ID_RE.test(opts.id) ? opts.id : null;
  const display = cleanText(opts.display || id || "—", { fallback: "—", maxLength: 80 });
  if (!id || !routesCore.isValidProjectId(opts.projectId)) {
    return domCore.createElement("span", { text: display }, doc);
  }
  const label = cleanText(opts.label, { fallback: "Item", maxLength: 20 });
  const href = routesCore.projectViewHref(opts.projectId, "workflow");
  return domCore.createElement(
    "a",
    {
      className: "vb-inline-link",
      attrs: {
        href,
        "data-focus-key": cleanText(opts.focusKey, { fallback: "", maxLength: 160 }),
        "data-association": cleanText(opts.kind, { fallback: "task", maxLength: 20 }),
        "data-target-id": id,
        "aria-label": `Open workflow for ${kindLabel(opts.kind)} ${id}`,
      },
      text: `${label} ${id}`,
    },
    doc,
  );
}

function kindLabel(kind) {
  return kind === "review" ? "review" : "task";
}

function renderDelegationRecord(doc, delegation, index, projectId) {
  const li = domCore.createElement(
    "li",
    {
      className: "vb-record vb-delegation-item",
      attrs: {
        "data-role": "delegation-item",
        "data-delegation-id": delegation.id,
      },
    },
    doc,
  );
  const header = domCore.createElement("div", { className: "vb-record-header" }, doc);
  domCore.appendChildren(
    header,
    [
      domCore.createElement("span", {
        className: "vb-record-title",
        text: cleanText(`${delegation.id} — ${delegation.agent}`, {
          fallback: delegation.id,
          maxLength: 220,
        }),
      }, doc),
      " ",
      renderStatusBadge(doc, {
        key: `result:${delegation.result}`,
        label: delegation.resultLabel,
        icon: delegation.resultIcon,
        tone: delegation.resultTone,
        description: delegation.resultDescription,
      }),
    ],
    doc,
  );

  const taskNode = buildAssociationNode(doc, {
    projectId,
    kind: "task",
    label: "Task",
    id: delegation.taskId,
    display: delegation.taskDisplay,
    focusKey: `vb:delegations:${index}:task`,
  });
  const reviewNode = buildAssociationNode(doc, {
    projectId,
    kind: "review",
    label: "Review",
    id: delegation.reviewId,
    display: delegation.reviewDisplay,
    focusKey: `vb:delegations:${index}:review`,
  });
  const verificationNode = renderVerificationSurface(doc, delegation.verificationLevel, {
    role: "delegation-verification",
    includeLimitation: true,
  });

  domCore.appendChildren(
    li,
    [
      header,
      renderDefinitionList(
        doc,
        [
          { label: "Delegation id", value: delegation.id },
          { label: "At", value: delegation.at },
          { label: "Stage", value: delegation.stage },
          { label: "Agent", value: delegation.agent },
          { label: "Task link", value: taskNode },
          { label: "Review link", value: reviewNode },
          { label: "Delegation depth", value: String(delegation.delegationDepth) },
          { label: "Parent session (redacted)", value: delegation.parentSession },
          { label: "Child session (redacted)", value: delegation.childSession },
          { label: "Parent model", value: delegation.parentModelId },
          { label: "Configured model", value: delegation.configuredModelId },
          { label: "Resolved model", value: delegation.resolvedModelId },
          { label: "Runtime model", value: delegation.runtimeModelId },
          { label: "Verification level", value: verificationNode },
          { label: "Result", value: delegation.resultLabel },
          { label: "Source", value: delegation.source },
          { label: "Lock version", value: delegation.lockVersion },
          { label: "Verified at", value: delegation.verifiedAt },
        ],
        {
          className: "definition-list vb-dl",
          ariaLabel: `Delegation ${delegation.id} fields`,
        },
      ),
    ],
    doc,
  );
  return li;
}

function renderTreeList(doc, nodes, projectId, level = 1) {
  const ul = domCore.createElement(
    "ul",
    {
      className: level === 1 ? "vb-tree" : "vb-tree-children",
      attrs: level === 1
        ? { "data-role": "delegation-tree", "aria-label": "Delegation session tree" }
        : { "aria-label": `Child sessions at depth ${level}` },
    },
    doc,
  );
  for (let index = 0; index < nodes.length; index += 1) {
    const node = nodes[index];
    const li = domCore.createElement(
      "li",
      {
        className: "vb-tree-item",
        attrs: {
          "data-role": "tree-node",
          "data-depth": String(node.depth),
          "data-tree-level": String(node.treeLevel),
        },
      },
      doc,
    );
    const nodeBox = domCore.createElement("div", { className: "vb-tree-node" }, doc);
    domCore.appendChildren(
      nodeBox,
      [
        domCore.createElement("span", {
          className: "vb-tree-session mono",
          text: `Session: ${node.session}`,
        }, doc),
        domCore.createElement("span", {
          className: "vb-tree-meta",
          text: `Depth ${node.depth} · First seen: ${node.firstSeenAt}`,
        }, doc),
      ],
      doc,
    );
    if (node.checkIds.length > 0) {
      domCore.appendChildren(
        nodeBox,
        [domCore.createElement("span", {
          className: "vb-tree-checks",
          text: `Check ids: ${node.checkIds.join(", ")}`,
        }, doc)],
        doc,
      );
    }
    domCore.appendChildren(li, [nodeBox], doc);
    if (node.children.length > 0) {
      domCore.appendChildren(li, [renderTreeList(doc, node.children, projectId, level + 1)], doc);
    }
    domCore.appendChildren(ul, [li], doc);
  }
  return ul;
}

export function renderDelegationsView(doc, model, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const safeModel = isPlainObject(model) ? model : buildDelegationsViewModel({}, opts);
  const section = domCore.createElement(
    "section",
    {
      className: "views-b delegations-view",
      attrs: {
        "data-role": "delegations-view",
        "aria-labelledby": "delegations-view-heading",
      },
    },
    doc,
  );
  const badges = [
    {
      key: "delegation-count",
      label: `${safeModel.count} delegation check${safeModel.count === 1 ? "" : "s"}`,
      icon: "⇄",
      tone: "completed",
      description: `${safeModel.count} delegation checks are recorded.`,
    },
  ];
  if (safeModel.mismatchCount > 0) {
    badges.push({
      key: "mismatch-count",
      label: `${safeModel.mismatchCount} mismatch${safeModel.mismatchCount === 1 ? "" : "es"}`,
      icon: "✕",
      tone: "fail",
      description: `${safeModel.mismatchCount} delegation checks reported a model mismatch.`,
    });
  }
  domCore.appendChildren(
    section,
    [
      renderGroupHeader(doc, {
        headingId: "delegations-view-heading",
        title: "Delegations",
        projectLine: `Project: ${safeModel.displayId}`,
        badges,
        badgeRole: "delegations-badges",
        notes: [safeModel.verifiedLimitation],
      }),
    ],
    doc,
  );

  if (safeModel.empty) {
    domCore.appendChildren(
      section,
      [
        renderStatusPanel(doc, "empty", {
          title: "No delegations recorded",
          detail:
            "No canonical delegation checks or parent/child session evidence exist for this project.",
          limitation: safeModel.note,
        }),
      ],
      doc,
    );
  }

  // Evidence / protocol note section.
  domCore.appendChildren(
    section,
    [
      renderGroupSection(
        doc,
        "delegations-evidence-heading",
        "Protocol evidence",
        [
          domCore.createElement("p", {
            className: "limitation-note vb-protocol-note",
            attrs: {
              "data-role": "protocol-note",
              "data-limitation": "protocol-parentage",
            },
            text: safeModel.note,
          }, doc),
          renderDefinitionList(
            doc,
            [
              { label: "Delegation count", value: String(safeModel.count) },
              { label: "Flat list entries", value: String(safeModel.delegations.length) },
              { label: "Tree root nodes", value: String(safeModel.tree.length) },
              { label: "Authoritative source", value: safeModel.authoritativeSource },
            ],
            { className: "definition-list vb-dl", ariaLabel: "Delegation evidence metadata" },
          ),
        ],
        {
          role: "delegations-evidence",
          description:
            "Session parentage and delegation checks are protocol-recorded evidence; labels are opaque redacted placeholders.",
        },
      ),
    ],
    doc,
  );

  // Flat chronological list.
  const flatChildren = [
    domCore.createElement("p", {
      className: "section-note",
      text: `Delegation checks: ${safeModel.count}.`,
    }, doc),
  ];
  if (safeModel.delegations.length === 0) {
    flatChildren.push(domCore.createElement("p", {
      className: "empty-message",
      attrs: { "data-role": "delegations-flat-empty" },
      text: "No delegation checks recorded.",
    }, doc));
  } else {
    const ul = domCore.createElement(
      "ul",
      {
        className: "vb-list",
        attrs: { "data-role": "delegation-list", "aria-label": "Delegation checks" },
      },
      doc,
    );
    safeModel.delegations.forEach((delegation, index) => {
      domCore.appendChildren(
        ul,
        [renderDelegationRecord(doc, delegation, index, safeModel.validId ? safeModel.projectId : null)],
        doc,
      );
    });
    flatChildren.push(ul);
  }
  domCore.appendChildren(
    section,
    [
      renderGroupSection(
        doc,
        "delegations-flat-heading",
        "Delegation checks (chronological)",
        flatChildren,
        { role: "delegations-flat" },
      ),
    ],
    doc,
  );

  // Tree.
  const treeChildren = [
    domCore.createElement("p", {
      className: "section-note",
      text: "Nested parent/child session evidence; session labels are redacted opaque placeholders.",
    }, doc),
  ];
  if (safeModel.tree.length === 0) {
    treeChildren.push(domCore.createElement("p", {
      className: "empty-message",
      attrs: { "data-role": "delegations-tree-empty" },
      text: "No parent/child session evidence recorded.",
    }, doc));
  } else {
    treeChildren.push(renderTreeList(doc, safeModel.tree, safeModel.validId ? safeModel.projectId : null));
  }
  domCore.appendChildren(
    section,
    [
      renderGroupSection(
        doc,
        "delegations-tree-heading",
        "Session parentage tree",
        treeChildren,
        {
          role: "delegations-tree",
          description: safeModel.note,
        },
      ),
    ],
    doc,
  );

  if (safeModel.validId) {
    const links = [
      { view: "delegations", isActive: true },
      { view: "model-lock" },
      { view: "agents" },
      { view: "workflow" },
      { view: "overview" },
    ]
      .filter((entry) => routesCore.isKnownView(entry.view))
      .map((entry) => ({
        label: routesCore.getViewLabel(entry.view),
        href: routesCore.projectViewHref(safeModel.projectId, entry.view),
        view: entry.view,
        isActive: entry.isActive === true,
        focusKey: `vb:delegations:view:${entry.view}`,
      }));
    domCore.appendChildren(
      section,
      [
        renderLinkNav(doc, links, {
          ariaLabel: "Delegations related project views",
          role: "delegations-links",
          heading: "Related views",
          className: "view-links vb-links",
        }),
      ],
      doc,
    );
  }

  return section;
}

export function renderDelegationsLoading(doc, projectId = "") {
  const suffix = projectId ? ` for project ${projectId}` : "";
  return renderStatusPanel(doc, "loading", {
    title: "Loading delegations",
    detail: `Reading delegation checks and session parentage evidence${suffix} from the local read-only API.`,
  });
}

export function renderDelegationsEmpty(doc, data, options = {}) {
  const model = buildDelegationsViewModel(data, options);
  return renderStatusPanel(doc, "empty", {
    title: "No delegations recorded",
    detail:
      "No canonical delegation checks or parent/child session evidence exist for this project.",
    limitation: model.note,
    recoveryLinks: buildRecoveryLinks(model.projectId, [
      { view: "model-lock", label: "Model lock" },
    ]),
  });
}

export function renderDelegationsError(doc, error, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const info = normalizeViewError(error);
  const projectId = routesCore.isValidProjectId(opts.projectId) ? opts.projectId : null;
  return renderErrorPanel(doc, {
    error,
    forceKind: info.degraded ? "degraded" : "error",
    title: info.degraded ? "Delegations unavailable (degraded)" : "Unable to load delegations",
    detail: info.message,
    limitation: formatCore.VERIFIED_LIMITATION,
    recoveryLinks: buildRecoveryLinks(projectId, [
      { view: "model-lock", label: "Model lock" },
      { view: "agents", label: "Agents" },
    ]),
    onRetry: opts.onRetry,
    retryLabel: "Refetch delegations",
    retryRole: "refetch",
    retryFocusKey: "vb:delegations:refetch",
  });
}

// --------------------------------------------------------------------------- mount

export async function mount(container, context = {}) {
  const ctx = isPlainObject(context) ? context : {};
  const doc =
    (container && container.ownerDocument) ||
    ctx.document ||
    (typeof globalThis !== "undefined" ? globalThis.document : null);
  if (!container || !doc) {
    throw new Error("Delegations view requires a container and document.");
  }
  const apiGet = resolveApiGet(ctx);
  const projectId = resolveProjectId(ctx);
  const state = {
    destroyed: false,
    generation: 0,
    previousModel: null,
    initialResult: null,
  };

  void ensureViewsBStylesheet(ctx, doc);

  function updateRevision(revision) {
    if (!revision || typeof revision !== "string") {
      return;
    }
    const updater =
      typeof ctx.updateViewState === "function"
        ? ctx.updateViewState
        : ctx.stateStore && typeof ctx.stateStore.updateViewState === "function"
          ? (patch) => ctx.stateStore.updateViewState("delegations", patch)
          : null;
    if (!updater) {
      return;
    }
    try {
      updater({ revision });
    } catch {
      // State persistence is best effort and never blocks rendering.
    }
  }

  if (!projectId) {
    const invalid = {
      code: "invalid_project_id",
      message: "Project id is invalid or not allowed.",
      status: 0,
    };
    replaceContainer(container, [
      renderDelegationsError(doc, invalid, { projectId: null, onRetry: null }),
    ]);
    return {
      refresh: () => Promise.resolve({ ok: false, reason: "invalid_project_id" }),
      retry: () => Promise.resolve({ ok: false, reason: "invalid_project_id" }),
      unmount() {
        state.destroyed = true;
      },
      getModel: () => null,
    };
  }

  const apiPath = delegationsApiPath(projectId);

  async function load(options = {}) {
    if (state.destroyed) {
      return { ok: false, reason: "unmounted" };
    }
    const opts = isPlainObject(options) ? options : {};
    const focusKey = typeof opts.focusKey === "string" ? opts.focusKey : null;
    const generation = ++state.generation;
    domCore.setAttributeSafe(container, "aria-busy", "true");
    if (opts.showLoading !== false && !state.previousModel) {
      replaceContainer(container, [renderDelegationsLoading(doc, projectId)]);
    }
    try {
      const data = await apiGet(apiPath);
      if (state.destroyed || generation !== state.generation) {
        return { ok: false, reason: "superseded" };
      }
      if (!isPlainObject(data)) {
        const shapeError = new Error("Delegations response was not in the expected shape.");
        shapeError.code = "invalid_response";
        shapeError.name = "ApiError";
        throw shapeError;
      }
      const model = buildDelegationsViewModel(data, { projectId, now: ctx.now });
      state.previousModel = model;
      replaceContainer(container, [renderDelegationsView(doc, model, { now: ctx.now })]);
      domCore.setAttributeSafe(container, "aria-busy", "false");
      restoreFocusKey(container, focusKey);
      if (typeof opts.revision === "string") {
        updateRevision(opts.revision);
      }
      return { ok: true, model, empty: model.empty };
    } catch (error) {
      if (state.destroyed || generation !== state.generation) {
        return { ok: false, reason: "superseded" };
      }
      const info = normalizeViewError(error);
      if (state.previousModel) {
        replaceContainer(container, [
          renderRefreshNotice(doc, {
            error: { code: info.code, message: info.message, status: info.status },
            title: info.degraded ? "Delegations refresh degraded" : "Delegations refresh failed",
            detail: `${info.message} Showing previously loaded delegations data.`,
            limitation: formatCore.VERIFIED_LIMITATION,
            recoveryLinks: buildRecoveryLinks(projectId, [
              { view: "model-lock", label: "Model lock" },
            ]),
            onRetry: () => load({ showLoading: false, focusKey: "vb:delegations:refetch" }),
            retryLabel: "Refetch delegations",
            retryRole: "refetch",
            retryFocusKey: "vb:delegations:refetch",
          }),
          renderDelegationsView(doc, state.previousModel, { now: ctx.now }),
        ]);
      } else {
        replaceContainer(container, [
          renderDelegationsError(doc, error, {
            projectId,
            onRetry: () => load({ focusKey: "vb:delegations:refetch" }),
          }),
        ]);
      }
      domCore.setAttributeSafe(container, "aria-busy", "false");
      restoreFocusKey(container, focusKey);
      return { ok: false, error: info };
    }
  }

  state.initialResult = await load({ showLoading: true, revision: ctx.revision });

  return {
    refresh(info = {}) {
      if (state.destroyed) {
        return Promise.resolve({ ok: false, reason: "unmounted" });
      }
      const focusKey = captureFocusKey(container, doc);
      const revision = info && typeof info.revision === "string" ? info.revision : null;
      if (revision) {
        updateRevision(revision);
      }
      return load({ showLoading: false, focusKey, revision });
    },
    retry() {
      return load({ showLoading: false, focusKey: captureFocusKey(container, doc) });
    },
    unmount() {
      state.destroyed = true;
      state.generation += 1;
    },
    getModel() {
      return state.previousModel;
    },
    lastResult: state.initialResult,
  };
}

export default {
  DELEGATIONS_API_SUFFIX,
  VIEW_MODULE_STYLESHEET,
  VIEW_STYLESHEET,
  buildDelegationsViewModel,
  delegationsApiPath,
  mount,
  renderDelegationsEmpty,
  renderDelegationsError,
  renderDelegationsLoading,
  renderDelegationsView,
  styles,
};
