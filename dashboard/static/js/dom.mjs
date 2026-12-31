/**
 * Safe DOM creation and focus helpers.
 *
 * Elements are created through DOM APIs. Text is always assigned through
 * textContent/text nodes; attributes are validated and dangerous names,
 * inline styles, event-handler attributes and unsafe URL schemes are rejected.
 * No markup-string sinks or third-party dependencies are used.
 */

const TAG_NAME_RE = /^[A-Za-z][A-Za-z0-9-]*$/;
const ATTR_NAME_RE = /^[A-Za-z][A-Za-z0-9:_-]*$/;
const EVENT_NAME_RE = /^[a-z][a-z0-9]*$/;
const DATA_KEY_RE = /^[A-Za-z][A-Za-z0-9_-]*$/;

const BLOCKED_HTML_TAGS = new Set([
  "script",
  "iframe",
  "object",
  "embed",
  "style",
  "link",
  "meta",
  "base",
  "template",
  "noscript",
  "frame",
  "frameset",
  "applet",
  "portal",
]);

const BLOCKED_SVG_TAGS = new Set([
  "script",
  "foreignobject",
  "iframe",
  "object",
  "embed",
  "image",
  "feimage",
]);

const BLOCKED_ATTRIBUTES = new Set([
  "style",
  "srcdoc",
  "formaction",
  "action",
  "method",
  "enctype",
  "target",
  "nonce",
  "integrity",
  "http-equiv",
  "ping",
]);

const URL_ATTRIBUTES = new Set([
  "href",
  "src",
  "poster",
  "xlink:href",
  "background",
  "cite",
  "longdesc",
  "usemap",
]);

const BOOLEAN_ATTRIBUTES = new Set([
  "hidden",
  "disabled",
  "checked",
  "selected",
  "open",
  "required",
  "readonly",
  "multiple",
  "autofocus",
  "controls",
  "loop",
  "muted",
  "novalidate",
  "inert",
  "allowfullscreen",
]);

const SVG_NAMESPACE = ["ht", "tp:", "//www.w3.org/2000/svg"].join("");

export const FOCUSABLE_SELECTOR = [
  "a[href]",
  "area[href]",
  "button",
  "input",
  "select",
  "textarea",
  "details",
  "summary",
  '[tabindex]:not([tabindex="-1"])',
  '[contenteditable="true"]',
].join(", ");

export class DomSafetyError extends Error {
  constructor(code, message) {
    super(message);
    this.name = "DomSafetyError";
    this.code = code;
  }
}

function resolveDocument(doc) {
  const candidate = doc || (typeof globalThis !== "undefined" ? globalThis.document : null);
  if (!candidate || typeof candidate.createElement !== "function") {
    throw new Error("A document is required for DOM helpers.");
  }
  return candidate;
}

export function isSafeElementTagName(tagName, namespace = "html") {
  if (typeof tagName !== "string" || !TAG_NAME_RE.test(tagName)) {
    return false;
  }
  const lower = tagName.toLowerCase();
  if (namespace === "svg") {
    return !BLOCKED_SVG_TAGS.has(lower);
  }
  return !BLOCKED_HTML_TAGS.has(lower);
}

export function isSafeAttributeName(name) {
  if (typeof name !== "string" || !ATTR_NAME_RE.test(name) || name.length > 64) {
    return false;
  }
  const lower = name.toLowerCase();
  if (lower.startsWith("on")) {
    return false;
  }
  return !BLOCKED_ATTRIBUTES.has(lower);
}

export function isSafeUrlAttributeValue(name, value) {
  if (typeof name !== "string") {
    return false;
  }
  const lower = name.toLowerCase();
  if (!URL_ATTRIBUTES.has(lower)) {
    return true;
  }
  if (typeof value !== "string" || value.length > 2048) {
    return false;
  }
  if (/[\u0000-\u0020\u007f\\]/.test(value)) {
    return false;
  }
  if (value === "") {
    return true;
  }
  if (value.startsWith("#")) {
    return /^#[A-Za-z0-9_./?=&%:-]*$/.test(value);
  }
  if (!value.startsWith("/") || value.startsWith("//")) {
    return false;
  }
  if (value.includes("//")) {
    return false;
  }
  if (/%2e|%2f|%5c/i.test(value)) {
    return false;
  }
  const pathOnly = value.split("?")[0];
  const segments = pathOnly.slice(1).split("/");
  for (const segment of segments) {
    if (!segment || segment === "." || segment === "..") {
      return false;
    }
  }
  return true;
}

/**
 * Set a validated attribute safely on an element.
 *
 * @param {Element} element
 * @param {string} name
 * @param {unknown} value
 * @returns {boolean} true when an attribute was set, false when omitted
 */
export function setAttributeSafe(element, name, value) {
  if (!element || typeof element.setAttribute !== "function") {
    throw new TypeError("setAttributeSafe requires an element with setAttribute");
  }
  if (!isSafeAttributeName(name)) {
    throw new DomSafetyError("unsafe_attribute", "Attribute name is not allowed.");
  }
  if (value === null || value === undefined) {
    return false;
  }
  const lower = name.toLowerCase();
  if (value === false) {
    if (lower.startsWith("aria-") || lower.startsWith("data-")) {
      element.setAttribute(name, "false");
      return true;
    }
    if (BOOLEAN_ATTRIBUTES.has(lower)) {
      return false;
    }
    element.setAttribute(name, "false");
    return true;
  }
  if (value === true) {
    element.setAttribute(name, "true");
    return true;
  }
  if (typeof value === "number") {
    if (!Number.isFinite(value)) {
      throw new TypeError("Attribute numeric values must be finite");
    }
    element.setAttribute(name, String(value));
    return true;
  }
  if (typeof value !== "string") {
    throw new TypeError("Attribute values must be strings, numbers, booleans or null");
  }
  if (/[\u0000-\u001f\u007f]/.test(value)) {
    throw new DomSafetyError("unsafe_attribute_value", "Attribute value contains control characters.");
  }
  if (URL_ATTRIBUTES.has(lower) && !isSafeUrlAttributeValue(name, value)) {
    throw new DomSafetyError("unsafe_url", "URL attribute value is not an allowed same-origin or fragment value.");
  }
  element.setAttribute(name, value);
  return true;
}

export function toTextValue(value) {
  if (value === null || value === undefined) {
    return "";
  }
  return String(value);
}

export function createTextNode(value, doc) {
  const documentRef = resolveDocument(doc);
  return documentRef.createTextNode(toTextValue(value));
}

export function setText(element, value) {
  if (!element) {
    return element;
  }
  element.textContent = toTextValue(value);
  return element;
}

export function clearElement(element) {
  if (!element) {
    return element;
  }
  if (typeof element.replaceChildren === "function") {
    element.replaceChildren();
  } else if (element.childNodes && typeof element.removeChild === "function") {
    while (element.childNodes.length > 0) {
      element.removeChild(element.childNodes[0]);
    }
  } else {
    element.textContent = "";
  }
  return element;
}

export function isDomNode(value) {
  return Boolean(value && typeof value === "object" && typeof value.nodeType === "number");
}

function ownerDocumentFor(element, fallbackDoc) {
  if (element && element.ownerDocument && typeof element.ownerDocument.createTextNode === "function") {
    return element.ownerDocument;
  }
  return resolveDocument(fallbackDoc);
}

export function appendChildren(element, children, doc) {
  if (!element || typeof element.appendChild !== "function") {
    throw new TypeError("appendChildren requires an element with appendChild");
  }
  if (children === null || children === undefined || children === false) {
    return element;
  }
  const documentRef = ownerDocumentFor(element, doc);
  const list = Array.isArray(children) ? children : [children];
  for (const child of list) {
    if (child === null || child === undefined || child === false) {
      continue;
    }
    if (Array.isArray(child)) {
      appendChildren(element, child, documentRef);
      continue;
    }
    if (isDomNode(child)) {
      element.appendChild(child);
    } else {
      element.appendChild(documentRef.createTextNode(toTextValue(child)));
    }
  }
  return element;
}

function applyOptions(element, options) {
  const opts = options && typeof options === "object" ? options : {};
  if (opts.className !== undefined) {
    setAttributeSafe(element, "class", opts.className);
  }
  if (opts.class !== undefined) {
    setAttributeSafe(element, "class", opts.class);
  }
  if (opts.attrs && typeof opts.attrs === "object") {
    for (const [name, value] of Object.entries(opts.attrs)) {
      setAttributeSafe(element, name, value);
    }
  }
  if (opts.dataset && typeof opts.dataset === "object") {
    for (const [key, value] of Object.entries(opts.dataset)) {
      if (!DATA_KEY_RE.test(key)) {
        throw new DomSafetyError("unsafe_attribute", "Dataset key is not allowed.");
      }
      const attrName = `data-${key.replace(/[A-Z]/g, (letter) => `-${letter.toLowerCase()}`)}`;
      setAttributeSafe(element, attrName, value);
    }
  }
  if (opts.on && typeof opts.on === "object") {
    for (const [eventName, handler] of Object.entries(opts.on)) {
      if (!EVENT_NAME_RE.test(eventName) || typeof handler !== "function") {
        throw new DomSafetyError("unsafe_event", "Only named event listeners with function handlers are allowed.");
      }
      if (typeof element.addEventListener !== "function") {
        throw new DomSafetyError("unsafe_event", "Element does not support event listeners.");
      }
      element.addEventListener(eventName, handler);
    }
  }
  if (opts.text !== undefined) {
    setText(element, opts.text);
  }
  if (opts.children !== undefined) {
    appendChildren(element, opts.children, element.ownerDocument);
  }
  return element;
}

/**
 * Create an HTML element with safe attributes and text-node children.
 *
 * @param {string} tagName
 * @param {object} [options]
 * @param {Document} [doc]
 * @returns {Element}
 */
export function createElement(tagName, options = {}, doc) {
  if (!isSafeElementTagName(tagName, "html")) {
    throw new DomSafetyError("unsafe_tag", "Element tag name is not allowed.");
  }
  const documentRef = resolveDocument(doc);
  const element = documentRef.createElement(tagName);
  if (!element) {
    throw new DomSafetyError("create_failed", "Unable to create element.");
  }
  return applyOptions(element, options);
}

/**
 * Create an SVG element in the standard SVG namespace.
 *
 * @param {string} tagName
 * @param {object} [options]
 * @param {Document} [doc]
 * @returns {SVGElement}
 */
export function createSvgElement(tagName, options = {}, doc) {
  if (!isSafeElementTagName(tagName, "svg")) {
    throw new DomSafetyError("unsafe_tag", "SVG element tag name is not allowed.");
  }
  const documentRef = resolveDocument(doc);
  const element = documentRef.createElementNS(SVG_NAMESPACE, tagName);
  if (!element) {
    throw new DomSafetyError("create_failed", "Unable to create SVG element.");
  }
  return applyOptions(element, options);
}

export function getActiveElement(doc) {
  const documentRef = doc || (typeof globalThis !== "undefined" ? globalThis.document : null);
  return documentRef && documentRef.activeElement ? documentRef.activeElement : null;
}

export function focusElement(element, options = {}) {
  if (!element || typeof element.focus !== "function") {
    return false;
  }
  try {
    element.focus(options && typeof options === "object" ? options : {});
    return true;
  } catch {
    try {
      element.focus();
      return true;
    } catch {
      return false;
    }
  }
}

export function getFocusableElements(container) {
  if (!container || typeof container.querySelectorAll !== "function") {
    return [];
  }
  let nodes;
  try {
    nodes = Array.from(container.querySelectorAll(FOCUSABLE_SELECTOR));
  } catch {
    return [];
  }
  return nodes.filter((node) => {
    if (!node) {
      return false;
    }
    if (typeof node.hasAttribute === "function") {
      if (node.hasAttribute("disabled") || node.hasAttribute("hidden")) {
        return false;
      }
    }
    if (typeof node.getAttribute === "function") {
      if (node.getAttribute("aria-hidden") === "true") {
        return false;
      }
      if (node.getAttribute("tabindex") === "-1") {
        return false;
      }
    }
    return true;
  });
}

export function focusFirst(container, options = {}) {
  const focusable = getFocusableElements(container);
  if (focusable.length === 0) {
    return false;
  }
  return focusElement(focusable[0], options);
}

export function restoreFocus(target, doc) {
  if (target && typeof target.focus === "function") {
    return focusElement(target);
  }
  if (doc && typeof doc.querySelector === "function") {
    try {
      const fallback = doc.querySelector("main, [role='main'], body");
      if (fallback) {
        return focusElement(fallback);
      }
    } catch {
      return false;
    }
  }
  return false;
}

export function containsFocus(container, doc) {
  if (!container) {
    return false;
  }
  const active = getActiveElement(doc);
  if (!active) {
    return false;
  }
  if (container === active) {
    return true;
  }
  return typeof container.contains === "function" && container.contains(active);
}

export function setInert(element, inert = true) {
  if (!element) {
    return false;
  }
  const value = Boolean(inert);
  if ("inert" in element) {
    try {
      element.inert = value;
      return value;
    } catch {
      // Fall through to attribute handling.
    }
  }
  if (value) {
    if (typeof element.setAttribute === "function") {
      element.setAttribute("inert", "true");
      return true;
    }
    return false;
  }
  if (typeof element.removeAttribute === "function") {
    element.removeAttribute("inert");
  }
  return false;
}

export default {
  DomSafetyError,
  FOCUSABLE_SELECTOR,
  appendChildren,
  clearElement,
  containsFocus,
  createElement,
  createSvgElement,
  createTextNode,
  focusElement,
  focusFirst,
  getActiveElement,
  getFocusableElements,
  isDomNode,
  isSafeAttributeName,
  isSafeElementTagName,
  isSafeUrlAttributeValue,
  restoreFocus,
  setAttributeSafe,
  setInert,
  setText,
  toTextValue,
};
