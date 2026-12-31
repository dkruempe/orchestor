/**
 * Dependency-free, XSS-safe Markdown parser and renderer.
 *
 * All input is treated as untrusted text:
 *   - raw HTML is never interpreted; it is escaped into inert text;
 *   - only a small allowlist of Markdown constructs is rendered;
 *   - URLs are validated against an allowlist (same-origin paths/fragments
 *     and external http/https links) and dangerous schemes are rejected even
 *     when obfuscated with case, whitespace, control characters, entities or
 *     percent-encoding;
 *   - external links receive rel="noopener noreferrer" and target="_blank";
 *   - images are never emitted as resource-loading elements, only as inert
 *     text or a safe link;
 *   - HTML-string output escapes every dynamic value and emits only
 *     renderer-controlled tags/attributes;
 *   - DOM output uses document text nodes and validated attributes only.
 *
 * The module has no DOM, timer, storage or network side effects at import
 * time and works identically in Node and modern browsers.
 */
import { escapeHtml } from "./format.mjs";
import {
  DomSafetyError,
  appendChildren,
  clearElement,
  createElement,
  isSafeAttributeName,
  setAttributeSafe,
  setText,
} from "./dom.mjs";

export { escapeHtml };

const MAX_INPUT_LENGTH = 2 * 1024 * 1024;
const MAX_URL_LENGTH = 2048;
const MAX_INLINE_DEPTH = 8;
const MAX_LINK_ATTEMPTS = 512;
const MAX_LINK_LABEL_LENGTH = 1024;
const MAX_LINK_DESTINATION_LENGTH = 2048;
const MAX_TABLE_COLUMNS = 128;
const MAX_LANG_LENGTH = 32;

export const ALLOWED_EXTERNAL_SCHEMES = Object.freeze(["http", "https"]);
export const BLOCKED_URL_SCHEMES = Object.freeze([
  "javascript",
  "data",
  "vbscript",
  "file",
]);

const NAMED_ENTITIES = Object.freeze({
  amp: "&",
  lt: "<",
  gt: ">",
  quot: '"',
  apos: "'",
  colon: ":",
  tab: "\t",
  newline: "\n",
  nbsp: " ",
});

const EXTERNAL_HOST_RE =
  /^(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*|\[[0-9A-Fa-f:.]+\])(?::(\d{1,5}))?$/;
const SCHEME_RE = /^[a-z][a-z0-9+.-]*$/;
const FRAGMENT_RE = /^#[A-Za-z0-9_./?=&%:-]*$/;
const UNSAFE_URL_CHARS_RE = /[\u0000-\u0020\u007f\u2028\u2029\\<>"'`]/;
const UNSAFE_TEXT_CONTROL_RE = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g;
const ENCODED_TRAVERSAL_RE = /%2e|%2f|%5c/i;
const SAFE_TABLE_ALIGNMENTS = new Set(["left", "right", "center"]);
const HTML_UNSAFE_TAG_RE = /^[<>"'`\\]/;

function asSource(value) {
  if (value === null || value === undefined) {
    return "";
  }
  let text = String(value);
  if (text.length > MAX_INPUT_LENGTH) {
    text = text.slice(0, MAX_INPUT_LENGTH);
  }
  return text.replace(/\r\n?/g, "\n");
}

/**
 * Escape an untrusted value for safe HTML text/attribute context.
 *
 * @param {unknown} value
 * @returns {string}
 */
export function escapeUntrustedText(value) {
  return escapeHtml(value === null || value === undefined ? "" : String(value));
}

/**
 * Escape an untrusted value for safe HTML attribute interpolation.
 *
 * This is intentionally identical to escapeHtml (both quote styles and the
 * ampersand are escaped) so every attribute interpolation in this module can
 * use a single audited helper.
 *
 * @param {unknown} value
 * @returns {string}
 */
export function escapeAttr(value) {
  return escapeHtml(value === null || value === undefined ? "" : String(value));
}

function safeTableAlignment(value) {
  return typeof value === "string" && SAFE_TABLE_ALIGNMENTS.has(value) ? value : null;
}

/**
 * Decode a small bounded set of HTML entities (numeric decimal/hex and common
 * named entities) for scheme inspection. This is used only for detection;
 * rendering always escapes the original literal text.
 *
 * @param {string} input
 * @returns {string}
 */
export function decodeHtmlEntities(input) {
  let text = String(input ?? "");
  for (let pass = 0; pass < 3; pass += 1) {
    const next = text.replace(
      /&(?:#x([0-9a-fA-F]{1,6})|#([0-9]{1,7})|([A-Za-z][A-Za-z0-9]{1,15}));?/g,
      (match, hex, decimal, name) => {
        if (hex) {
          const code = Number.parseInt(hex, 16);
          if (Number.isFinite(code) && code >= 0 && code <= 0x10ffff) {
            try {
              return String.fromCodePoint(code);
            } catch {
              return match;
            }
          }
          return match;
        }
        if (decimal) {
          const code = Number.parseInt(decimal, 10);
          if (Number.isFinite(code) && code >= 0 && code <= 0x10ffff) {
            try {
              return String.fromCodePoint(code);
            } catch {
              return match;
            }
          }
          return match;
        }
        if (name) {
          const key = name.toLowerCase();
          if (Object.prototype.hasOwnProperty.call(NAMED_ENTITIES, key)) {
            return NAMED_ENTITIES[key];
          }
        }
        return match;
      },
    );
    if (next === text) {
      return text;
    }
    text = next;
  }
  return text;
}

function decodePercentBounded(input) {
  let text = String(input ?? "");
  for (let pass = 0; pass < 3; pass += 1) {
    const next = text.replace(/%([0-9a-fA-F]{2})/g, (_match, hex) =>
      String.fromCharCode(Number.parseInt(hex, 16)),
    );
    if (next === text) {
      break;
    }
    text = next;
  }
  return text;
}

function inspectUrlProbe(raw) {
  const decoded = decodeHtmlEntities(raw);
  if (/[\u0000-\u0020\u007f\u2028\u2029\\]/.test(decoded)) {
    return { blocked: true, scheme: null };
  }
  const percentDecoded = decodePercentBounded(decoded);
  const probe = percentDecoded.trim().toLowerCase();
  const colon = probe.indexOf(":");
  if (colon < 0) {
    return { blocked: false, scheme: null };
  }
  const firstDelimiter = probe.search(/[/?#]/);
  if (firstDelimiter >= 0 && firstDelimiter < colon) {
    return { blocked: false, scheme: null };
  }
  const scheme = probe.slice(0, colon);
  if (!scheme) {
    return { blocked: true, scheme: null };
  }
  if (BLOCKED_URL_SCHEMES.includes(scheme)) {
    return { blocked: true, scheme };
  }
  if (!SCHEME_RE.test(scheme)) {
    return { blocked: true, scheme };
  }
  if (!ALLOWED_EXTERNAL_SCHEMES.includes(scheme)) {
    return { blocked: true, scheme };
  }
  return { blocked: false, scheme };
}

function validateExternalUrl(raw, scheme) {
  if (raw.length > MAX_URL_LENGTH) {
    return { safe: false, href: null, external: false, reason: "url_too_long" };
  }
  const lower = raw.toLowerCase();
  const prefix = `${scheme}://`;
  if (!lower.startsWith(prefix)) {
    return { safe: false, href: null, external: false, reason: "invalid_scheme_syntax" };
  }
  const remainder = raw.slice(prefix.length);
  if (!remainder || remainder.startsWith("/") || remainder.startsWith("\\")) {
    return { safe: false, href: null, external: false, reason: "invalid_host" };
  }
  const authorityEndMatch = /[/?#]/.exec(remainder);
  const authorityEnd = authorityEndMatch ? authorityEndMatch.index : remainder.length;
  const authority = remainder.slice(0, authorityEnd);
  if (!authority || authority.includes("@") || authority.length > 255) {
    return { safe: false, href: null, external: false, reason: "invalid_authority" };
  }
  const hostMatch = EXTERNAL_HOST_RE.exec(authority);
  if (!hostMatch) {
    return { safe: false, href: null, external: false, reason: "invalid_host" };
  }
  if (hostMatch[1] !== undefined) {
    const port = Number.parseInt(hostMatch[1], 10);
    if (!Number.isFinite(port) || port < 1 || port > 65535) {
      return { safe: false, href: null, external: false, reason: "invalid_port" };
    }
  }
  return { safe: true, href: raw, external: true, reason: "external_http" };
}

function validateSameOriginPath(raw) {
  if (raw.length > MAX_URL_LENGTH) {
    return { safe: false, href: null, external: false, reason: "url_too_long" };
  }
  if (raw.includes("//") || ENCODED_TRAVERSAL_RE.test(raw)) {
    return { safe: false, href: null, external: false, reason: "unsafe_path" };
  }
  let pathAndQuery = raw;
  let fragment = "";
  const hashIndex = raw.indexOf("#");
  if (hashIndex >= 0) {
    pathAndQuery = raw.slice(0, hashIndex);
    fragment = raw.slice(hashIndex);
    if (!FRAGMENT_RE.test(fragment) || ENCODED_TRAVERSAL_RE.test(fragment)) {
      return { safe: false, href: null, external: false, reason: "unsafe_fragment" };
    }
  }
  const queryIndex = pathAndQuery.indexOf("?");
  const path = queryIndex >= 0 ? pathAndQuery.slice(0, queryIndex) : pathAndQuery;
  if (!path.startsWith("/") || path.startsWith("//")) {
    return { safe: false, href: null, external: false, reason: "unsafe_path" };
  }
  if (path !== "/") {
    const segments = path.slice(1).split("/");
    for (const segment of segments) {
      if (!segment || segment === "." || segment === "..") {
        return { safe: false, href: null, external: false, reason: "unsafe_path" };
      }
    }
  }
  return { safe: true, href: raw, external: false, reason: "same_origin" };
}

/**
 * Validate and classify a Markdown link/image destination.
 *
 * @param {unknown} rawUrl
 * @returns {{safe: boolean, href: string|null, external: boolean, reason: string}}
 */
export function sanitizeMarkdownUrl(rawUrl) {
  if (typeof rawUrl !== "string") {
    return { safe: false, href: null, external: false, reason: "not_a_string" };
  }
  const trimmed = rawUrl.trim();
  if (!trimmed) {
    return { safe: false, href: null, external: false, reason: "empty" };
  }
  if (trimmed.length > MAX_URL_LENGTH) {
    return { safe: false, href: null, external: false, reason: "url_too_long" };
  }
  if (UNSAFE_URL_CHARS_RE.test(trimmed)) {
    return { safe: false, href: null, external: false, reason: "unsafe_characters" };
  }
  const probe = inspectUrlProbe(trimmed);
  if (probe.blocked) {
    return {
      safe: false,
      href: null,
      external: false,
      reason: probe.scheme ? `blocked_scheme_${probe.scheme}` : "obfuscated_url",
    };
  }
  if (probe.scheme) {
    return validateExternalUrl(trimmed, probe.scheme);
  }
  if (trimmed.startsWith("#")) {
    if (!FRAGMENT_RE.test(trimmed) || ENCODED_TRAVERSAL_RE.test(trimmed)) {
      return { safe: false, href: null, external: false, reason: "unsafe_fragment" };
    }
    return { safe: true, href: trimmed, external: false, reason: "fragment" };
  }
  if (trimmed.startsWith("/")) {
    return validateSameOriginPath(trimmed);
  }
  return { safe: false, href: null, external: false, reason: "relative_path" };
}

export function isSafeMarkdownUrl(rawUrl) {
  return sanitizeMarkdownUrl(rawUrl).safe;
}

export function isDangerousMarkdownUrl(rawUrl) {
  return !isSafeMarkdownUrl(rawUrl);
}

// --------------------------------------------------------------------------- inline parser

const MAX_INLINE_SCAN_FACTOR = 16;
const MIN_INLINE_SCAN_CHARS = 8192;
const MAX_BACKTICK_FALLBACK_ATTEMPTS = 64;

function isInlineSpace(char) {
  return typeof char === "string" && /\s/.test(char);
}

function createInlineBudget(sourceLength = 0) {
  const length = Number.isFinite(sourceLength) && sourceLength > 0 ? Math.floor(sourceLength) : 0;
  return {
    remaining: MAX_LINK_ATTEMPTS,
    scanChars: Math.max(MIN_INLINE_SCAN_CHARS, length * MAX_INLINE_SCAN_FACTOR),
  };
}

/**
 * Precompute inline delimiter closer positions and backtick runs in a single
 * pass over the source. Scanning work is linear in the source length and all
 * later lookups move monotonic cursors instead of rescanning from the opener.
 *
 * @param {string} source
 * @returns {object}
 */
function buildInlineScanIndex(source) {
  const length = source.length;
  const singleClosers = { "*": [], "_": [] };
  const doubleClosers = { "*": [], "_": [] };
  const backtickRuns = [];
  let i = 0;
  while (i < length) {
    const ch = source[i];
    if (ch !== "*" && ch !== "_" && ch !== "`") {
      i += 1;
      continue;
    }
    let end = i + 1;
    while (end < length && source[end] === ch) {
      end += 1;
    }
    const runLength = end - i;
    if (ch === "`") {
      backtickRuns.push({ start: i, length: runLength });
      i = end;
      continue;
    }
    if (runLength === 1) {
      if (i > 0) {
        const previous = source[i - 1];
        if (previous !== "\\" && !isInlineSpace(previous)) {
          singleClosers[ch].push(i);
        }
      }
    } else {
      // The legacy scanner skips candidate starts followed by another marker
      // and settles on the last two markers of the run.
      const candidate = i + runLength - 2;
      if (candidate > 0) {
        const previous = source[candidate - 1];
        if (previous !== "\\" && !isInlineSpace(previous)) {
          doubleClosers[ch].push(candidate);
        }
      }
    }
    i = end;
  }
  const lengths = Array.from(new Set(backtickRuns.map((run) => run.length))).sort((a, b) => a - b);
  const startsByLength = new Map();
  const lists = lengths.map((runLength) => {
    const starts = [];
    startsByLength.set(runLength, starts);
    return { runLength, starts };
  });
  for (const run of backtickRuns) {
    for (let k = 0; k < lists.length && lists[k].runLength <= run.length; k += 1) {
      lists[k].starts.push(run.start);
    }
  }
  const runLengthByStart = new Map();
  for (const run of backtickRuns) {
    runLengthByStart.set(run.start, run.length);
  }
  return {
    singleClosers,
    doubleClosers,
    startsByLength,
    runLengthByStart,
    cursors: new Map(),
    closerCursors: new Map(),
  };
}

function findClosingDelimiter(source, delimiter, from, scanIndex) {
  const char = delimiter[0];
  const isDouble = delimiter.length === 2;
  const positions = isDouble ? scanIndex.doubleClosers[char] : scanIndex.singleClosers[char];
  const cursorKey = `${isDouble ? "d" : "s"}:${char}`;
  let cursor = scanIndex.closerCursors.get(cursorKey) || 0;
  while (cursor < positions.length && positions[cursor] <= from) {
    cursor += 1;
  }
  scanIndex.closerCursors.set(cursorKey, cursor);
  if (cursor >= positions.length) {
    return -1;
  }
  return positions[cursor];
}

function findBacktickClose(source, fence, from, scanIndex, budget) {
  const length = fence.length;
  const starts = scanIndex.startsByLength.get(length);
  if (starts) {
    let cursor = scanIndex.cursors.get(length) || 0;
    while (cursor < starts.length) {
      const start = starts[cursor];
      const runLength = scanIndex.runLengthByStart.get(start) || length;
      const lastOccurrence = start + runLength - length;
      if (lastOccurrence <= from) {
        cursor += 1;
        continue;
      }
      const occurrence = start > from ? start : from + 1;
      if (occurrence <= lastOccurrence) {
        scanIndex.cursors.set(length, cursor);
        if (budget) {
          budget.scanChars -= Math.max(1, Math.min(occurrence - from, 64));
        }
        return occurrence;
      }
      cursor += 1;
    }
    scanIndex.cursors.set(length, cursor);
    return -1;
  }
  // Bounded fallback for opener run lengths not present as a full run (for
  // example when an escape splits a backtick run).
  let search = from;
  let attempts = 0;
  while (attempts < MAX_BACKTICK_FALLBACK_ATTEMPTS && search <= source.length - length) {
    attempts += 1;
    const index = source.indexOf(fence, search);
    if (index < 0) {
      return -1;
    }
    if (budget) {
      budget.scanChars -= Math.max(1, index - search + length);
      if (budget.scanChars <= 0) {
        return -1;
      }
    }
    if (index > from) {
      return index;
    }
    search = index + 1;
  }
  return -1;
}

function parseLinkAt(source, bracketIndex, isImage, depth, budget) {
  const maxLabelEnd = Math.min(source.length, bracketIndex + MAX_LINK_LABEL_LENGTH + 2);
  let depthCount = 0;
  let labelEnd = -1;
  for (let i = bracketIndex; i < maxLabelEnd; i += 1) {
    const ch = source[i];
    if (ch === "\\") {
      i += 1;
      continue;
    }
    if (ch === "[") {
      depthCount += 1;
    } else if (ch === "]") {
      depthCount -= 1;
      if (depthCount === 0) {
        labelEnd = i;
        break;
      }
    }
  }
  if (labelEnd < 0) {
    return null;
  }
  if (source[labelEnd + 1] !== "(") {
    return null;
  }
  const label = source.slice(bracketIndex + 1, labelEnd);
  const parenStart = labelEnd + 1;
  const maxParenEnd = Math.min(source.length, parenStart + MAX_LINK_DESTINATION_LENGTH + 512);
  let parenDepth = 0;
  let parenEnd = -1;
  for (let i = parenStart; i < maxParenEnd; i += 1) {
    const ch = source[i];
    if (ch === "\\") {
      i += 1;
      continue;
    }
    if (ch === "(") {
      parenDepth += 1;
    } else if (ch === ")") {
      parenDepth -= 1;
      if (parenDepth === 0) {
        parenEnd = i;
        break;
      }
    }
  }
  if (parenEnd < 0) {
    return null;
  }
  const inner = source.slice(parenStart + 1, parenEnd).trim();
  if (!inner) {
    return {
      node: isImage
        ? {
          type: "image",
          alt: label,
          url: "",
          safe: false,
          href: null,
          external: false,
          blockedReason: "empty",
          title: null,
        }
        : {
          type: "link",
          children: [{ type: "text", value: label }],
          url: "",
          safe: false,
          href: null,
          external: false,
          blockedReason: "empty",
          title: null,
        },
      end: parenEnd + 1,
    };
  }
  let destination = "";
  let rest = "";
  if (inner.startsWith("<")) {
    const closeAngle = inner.indexOf(">");
    if (closeAngle < 0) {
      return null;
    }
    destination = inner.slice(1, closeAngle);
    rest = inner.slice(closeAngle + 1).trim();
  } else {
    const whitespaceIndex = inner.search(/\s/);
    if (whitespaceIndex < 0) {
      destination = inner;
    } else {
      destination = inner.slice(0, whitespaceIndex);
      rest = inner.slice(whitespaceIndex).trim();
    }
  }
  let title = null;
  if (rest) {
    const opener = rest[0];
    const closer = opener === "(" ? ")" : opener;
    if ((opener === '"' || opener === "'" || opener === "(") && rest.endsWith(closer) && rest.length >= 2) {
      title = rest.slice(1, -1).trim();
    } else {
      return null;
    }
  }
  const result = sanitizeMarkdownUrl(destination);
  if (isImage) {
    return {
      node: {
        type: "image",
        alt: label,
        url: destination,
        safe: result.safe,
        href: result.safe ? result.href : null,
        external: result.external,
        blockedReason: result.safe ? null : result.reason,
        title,
      },
      end: parenEnd + 1,
    };
  }
  const children =
    depth < MAX_INLINE_DEPTH
      ? parseInlineInternal(label, depth + 1, budget)
      : [{ type: "text", value: label }];
  return {
    node: {
      type: "link",
      children,
      url: destination,
      safe: result.safe,
      href: result.safe ? result.href : null,
      external: result.external,
      blockedReason: result.safe ? null : result.reason,
      title,
    },
    end: parenEnd + 1,
  };
}

function parseInlineInternal(text, depth = 0, budget = null) {
  const source = String(text ?? "");
  if (depth >= MAX_INLINE_DEPTH) {
    return [{ type: "text", value: source }];
  }
  const activeBudget =
    budget && typeof budget === "object"
      ? budget
      : createInlineBudget(source.length);
  if (!Number.isFinite(activeBudget.scanChars) || activeBudget.scanChars <= 0) {
    return [{ type: "text", value: source }];
  }
  activeBudget.scanChars -= source.length;
  if (activeBudget.scanChars < 0) {
    return [{ type: "text", value: source }];
  }
  const scanIndex = buildInlineScanIndex(source);
  const nodes = [];
  let buffer = "";
  const flush = () => {
    if (buffer) {
      nodes.push({ type: "text", value: buffer });
      buffer = "";
    }
  };
  let i = 0;
  while (i < source.length) {
    const ch = source[i];
    if (ch === "\\" && i + 1 < source.length && /[\\`*_{}[\]()#+\-.!|>]/.test(source[i + 1])) {
      buffer += source[i + 1];
      i += 2;
      continue;
    }
    if (ch === "`") {
      let runLength = 1;
      while (i + runLength < source.length && source[i + runLength] === "`") {
        runLength += 1;
      }
      const fence = source.slice(i, i + runLength);
      const close = findBacktickClose(source, fence, i + runLength, scanIndex, activeBudget);
      if (close > i + runLength) {
        flush();
        let code = source.slice(i + runLength, close).replace(/\n/g, " ");
        if (code.length >= 2 && code.startsWith(" ") && code.endsWith(" ") && code.trim() !== "") {
          code = code.slice(1, -1);
        }
        nodes.push({ type: "code", value: code });
        i = close + runLength;
        continue;
      }
      buffer += fence;
      i += runLength;
      continue;
    }
    if ((ch === "!" && source[i + 1] === "[") || ch === "[") {
      if (activeBudget.remaining > 0) {
        activeBudget.remaining -= 1;
        const isImage = ch === "!";
        const parsed = parseLinkAt(
          source,
          isImage ? i + 1 : i,
          isImage,
          depth,
          activeBudget,
        );
        if (parsed) {
          flush();
          nodes.push(parsed.node);
          i = parsed.end;
          continue;
        }
      }
      buffer += ch;
      i += 1;
      continue;
    }
    if (ch === "*" || ch === "_") {
      const isStrong = source[i + 1] === ch;
      const delimiter = isStrong ? ch + ch : ch;
      const contentStart = i + delimiter.length;
      if (contentStart < source.length && !/\s/.test(source[contentStart])) {
        const close = findClosingDelimiter(source, delimiter, contentStart, scanIndex);
        if (close > contentStart) {
          const inner = source.slice(contentStart, close);
          const intraword =
            ch === "_" &&
            !isStrong &&
            i > 0 &&
            /[A-Za-z0-9]/.test(source[i - 1]) &&
            /[A-Za-z0-9]/.test(source[close + 1] || "");
          if (!intraword) {
            flush();
            nodes.push({
              type: isStrong ? "strong" : "em",
              children: parseInlineInternal(inner, depth + 1, activeBudget),
            });
            i = close + delimiter.length;
            continue;
          }
        }
      }
    }
    buffer += ch;
    i += 1;
  }
  flush();
  return nodes;
}

/**
 * Parse inline Markdown constructs into plain token objects.
 *
 * @param {unknown} text
 * @returns {Array<object>}
 */
export function parseInline(text) {
  const source = String(text ?? "");
  return parseInlineInternal(source, 0, createInlineBudget(source.length));
}

// --------------------------------------------------------------------------- block parser

function isBlankLine(line) {
  return /^[ \t]*$/.test(line);
}

function matchFenceOpen(line) {
  return /^ {0,3}(`{3,}|~{3,})(.*)$/.exec(line);
}

function matchHeading(line) {
  const match = /^ {0,3}(#{1,6})(?:[ \t]+(.*))?$/.exec(line);
  if (!match) {
    return null;
  }
  const content = (match[2] || "").replace(/[ \t]+#+[ \t]*$/, "").trim();
  return { level: match[1].length, content };
}

function matchHorizontalRule(line) {
  const stripped = line.replace(/^ {0,3}/, "").replace(/[ \t]+$/, "");
  if (stripped.length < 3) {
    return false;
  }
  const compact = stripped.replace(/[ \t]/g, "");
  if (compact.length < 3) {
    return false;
  }
  const first = compact[0];
  if (first !== "-" && first !== "*" && first !== "_") {
    return false;
  }
  return compact.split("").every((ch) => ch === first);
}

function matchUnorderedItem(line) {
  const match = /^ {0,3}([-+*])[ \t]+(.*)$/.exec(line);
  return match ? { marker: match[1], content: match[2] } : null;
}

function matchOrderedItem(line) {
  const match = /^ {0,3}(\d{1,9})[.)][ \t]+(.*)$/.exec(line);
  return match ? { marker: match[1], content: match[2] } : null;
}

function matchIndentedCode(line) {
  if (line.startsWith("\t")) {
    return line.slice(1);
  }
  if (line.startsWith("    ")) {
    return line.slice(4);
  }
  return null;
}

function splitTableRow(line) {
  let trimmed = line.trim();
  if (trimmed.startsWith("|")) {
    trimmed = trimmed.slice(1);
  }
  if (trimmed.endsWith("|") && !trimmed.endsWith("\\|")) {
    trimmed = trimmed.slice(0, -1);
  }
  const cells = [];
  let current = "";
  for (let i = 0; i < trimmed.length; i += 1) {
    const ch = trimmed[i];
    if (ch === "\\" && i + 1 < trimmed.length && trimmed[i + 1] === "|") {
      current += "|";
      i += 1;
      continue;
    }
    if (ch === "|") {
      cells.push(current.trim());
      current = "";
      if (cells.length > MAX_TABLE_COLUMNS) {
        cells.push(trimmed.slice(i + 1).trim());
        return cells;
      }
      continue;
    }
    current += ch;
  }
  cells.push(current.trim());
  return cells;
}

function parseTableSeparator(line) {
  if (!line.includes("|") && !line.includes("-")) {
    return null;
  }
  const cells = splitTableRow(line);
  if (cells.length === 0) {
    return null;
  }
  const alignments = [];
  for (const cell of cells) {
    if (!/^:?-{1,}:?$/.test(cell)) {
      return null;
    }
    const left = cell.startsWith(":");
    const right = cell.endsWith(":");
    alignments.push(left && right ? "center" : right ? "right" : left ? "left" : null);
  }
  return alignments;
}

function isTableStart(lines, index) {
  const line = lines[index];
  if (!line || !line.includes("|")) {
    return null;
  }
  const next = lines[index + 1];
  if (next === undefined) {
    return null;
  }
  const alignments = parseTableSeparator(next);
  if (!alignments) {
    return null;
  }
  const headerCells = splitTableRow(line);
  if (headerCells.length !== alignments.length) {
    return null;
  }
  return { headerCells, alignments };
}

function startsBlockConstruct(lines, index) {
  const line = lines[index];
  if (isBlankLine(line)) {
    return true;
  }
  if (matchFenceOpen(line)) {
    return true;
  }
  if (matchHeading(line)) {
    return true;
  }
  if (matchHorizontalRule(line)) {
    return true;
  }
  if (matchUnorderedItem(line) || matchOrderedItem(line)) {
    return true;
  }
  if (matchIndentedCode(line) !== null) {
    return true;
  }
  if (isTableStart(lines, index)) {
    return true;
  }
  return false;
}

function collectList(lines, startIndex, ordered) {
  const items = [];
  let index = startIndex;
  const matcher = ordered ? matchOrderedItem : matchUnorderedItem;
  while (index < lines.length) {
    const line = lines[index];
    if (isBlankLine(line)) {
      let lookahead = index + 1;
      while (lookahead < lines.length && isBlankLine(lines[lookahead])) {
        lookahead += 1;
      }
      if (lookahead < lines.length && matcher(lines[lookahead])) {
        index = lookahead;
        continue;
      }
      break;
    }
    const item = matcher(line);
    if (!item) {
      break;
    }
    let content = item.content.trim();
    index += 1;
    while (index < lines.length) {
      const continuation = lines[index];
      if (isBlankLine(continuation) || matcher(continuation)) {
        break;
      }
      if (!/^[ \t]{2,}/.test(continuation)) {
        break;
      }
      if (startsBlockConstruct(lines, index) && !/^[ \t]{2,}/.test(continuation)) {
        break;
      }
      content += `\n${continuation.trim()}`;
      index += 1;
    }
    items.push(content);
  }
  return { items, nextIndex: index };
}

/**
 * Parse Markdown source into plain block tokens (no HTML strings).
 *
 * @param {unknown} source
 * @returns {Array<object>}
 */
export function parseMarkdown(source) {
  const text = asSource(source);
  if (!text) {
    return [];
  }
  const lines = text.split("\n");
  const inlineBudget = createInlineBudget(text.length);
  const parseInlineBlock = (value) => parseInlineInternal(value, 0, inlineBudget);
  const tokens = [];
  let index = 0;
  while (index < lines.length) {
    const line = lines[index];
    if (isBlankLine(line)) {
      index += 1;
      continue;
    }
    const fence = matchFenceOpen(line);
    if (fence) {
      const fenceChar = fence[1][0];
      const fenceLength = fence[1].length;
      const info = fence[2].trim();
      const codeLines = [];
      index += 1;
      const closeRe = new RegExp(`^ {0,3}${fenceChar === "`" ? "`" : "~"}{${fenceLength},}[ \\t]*$`);
      while (index < lines.length && !closeRe.test(lines[index])) {
        codeLines.push(lines[index]);
        index += 1;
      }
      if (index < lines.length) {
        index += 1;
      }
      tokens.push({
        type: "code_block",
        text: codeLines.join("\n"),
        lang: info.split(/\s+/)[0] || "",
      });
      continue;
    }
    const heading = matchHeading(line);
    if (heading) {
      tokens.push({
        type: "heading",
        level: heading.level,
        children: parseInlineBlock(heading.content),
      });
      index += 1;
      continue;
    }
    if (matchHorizontalRule(line)) {
      tokens.push({ type: "hr" });
      index += 1;
      continue;
    }
    const table = isTableStart(lines, index);
    if (table) {
      const header = table.headerCells.map((cell) => parseInlineBlock(cell));
      const alignments = table.alignments;
      index += 2;
      const rows = [];
      while (index < lines.length) {
        const rowLine = lines[index];
        if (isBlankLine(rowLine) || !rowLine.includes("|")) {
          break;
        }
        if (matchUnorderedItem(rowLine) || matchOrderedItem(rowLine) || matchHeading(rowLine) || matchFenceOpen(rowLine)) {
          break;
        }
        const cells = splitTableRow(rowLine);
        const normalized = [];
        for (let column = 0; column < header.length; column += 1) {
          normalized.push(parseInlineBlock(cells[column] || ""));
        }
        rows.push(normalized);
        index += 1;
      }
      tokens.push({ type: "table", header, alignments, rows });
      continue;
    }
    if (matchUnorderedItem(line)) {
      const collected = collectList(lines, index, false);
      tokens.push({
        type: "list",
        ordered: false,
        items: collected.items.map((item) => parseInlineBlock(item)),
      });
      index = collected.nextIndex;
      continue;
    }
    if (matchOrderedItem(line)) {
      const collected = collectList(lines, index, true);
      const orderedMatch = matchOrderedItem(line);
      tokens.push({
        type: "list",
        ordered: true,
        start: orderedMatch ? Number.parseInt(orderedMatch.marker, 10) : 1,
        items: collected.items.map((item) => parseInlineBlock(item)),
      });
      index = collected.nextIndex;
      continue;
    }
    const indented = matchIndentedCode(line);
    if (indented !== null) {
      const codeLines = [];
      while (index < lines.length) {
        const candidate = lines[index];
        if (isBlankLine(candidate)) {
          codeLines.push("");
          index += 1;
          continue;
        }
        const stripped = matchIndentedCode(candidate);
        if (stripped === null) {
          break;
        }
        codeLines.push(stripped);
        index += 1;
      }
      while (codeLines.length > 0 && codeLines[codeLines.length - 1] === "") {
        codeLines.pop();
      }
      tokens.push({ type: "code_block", text: codeLines.join("\n"), lang: "" });
      continue;
    }
    const paragraphLines = [line];
    index += 1;
    while (index < lines.length) {
      const candidate = lines[index];
      if (isBlankLine(candidate)) {
        break;
      }
      if (startsBlockConstruct(lines, index)) {
        break;
      }
      paragraphLines.push(candidate);
      index += 1;
    }
    tokens.push({
      type: "paragraph",
      children: parseInlineBlock(paragraphLines.join("\n")),
    });
  }
  return tokens;
}

// --------------------------------------------------------------------------- HTML renderer

function clampMarkdownHeadingLevel(level, headingOffset = 0) {
  const numericLevel = Number.isFinite(level) ? Math.trunc(level) : Number.parseInt(level, 10);
  const base = Number.isFinite(numericLevel) && numericLevel >= 1 ? numericLevel : 1;
  const numericOffset = Number.isFinite(headingOffset) ? Math.trunc(headingOffset) : 0;
  return Math.min(6, Math.max(1, base + numericOffset));
}

function renderInlineNodesToHtml(nodes) {
  let html = "";
  for (const node of Array.isArray(nodes) ? nodes : []) {
    switch (node.type) {
      case "text":
        html += escapeHtml(node.value);
        break;
      case "code":
        html += `<code>${escapeHtml(node.value)}</code>`;
        break;
      case "em":
        html += `<em>${renderInlineNodesToHtml(node.children)}</em>`;
        break;
      case "strong":
        html += `<strong>${renderInlineNodesToHtml(node.children)}</strong>`;
        break;
      case "link": {
        const checked = sanitizeMarkdownUrl(node.href);
        if (checked.safe && checked.href) {
          const attrs = [`href="${escapeAttr(checked.href)}"`];
          if (node.title) {
            attrs.push(`title="${escapeAttr(node.title)}"`);
          }
          if (checked.external) {
            attrs.push('rel="noopener noreferrer"', 'target="_blank"');
          }
          html += `<a ${attrs.join(" ")}>${renderInlineNodesToHtml(node.children)}</a>`;
        } else {
          html += `<span class="md-link-blocked">${renderInlineNodesToHtml(node.children)} [blocked link]</span>`;
        }
        break;
      }
      case "image": {
        const checked = sanitizeMarkdownUrl(node.href);
        if (checked.safe && checked.href) {
          const attrs = [
            'class="md-image-link"',
            `href="${escapeAttr(checked.href)}"`,
          ];
          if (node.title) {
            attrs.push(`title="${escapeAttr(node.title)}"`);
          }
          if (checked.external) {
            attrs.push('rel="noopener noreferrer"', 'target="_blank"');
          }
          html += `<a ${attrs.join(" ")}>Image: ${escapeHtml(node.alt || "image")}</a>`;
        } else {
          html += `<span class="md-image-blocked">Image: ${escapeHtml(node.alt || "image")} [blocked image]</span>`;
        }
        break;
      }
      default:
        break;
    }
  }
  return html;
}

function renderBlockTokenToHtml(token, options = {}) {
  switch (token.type) {
    case "heading": {
      const level = clampMarkdownHeadingLevel(token.level || 1, options.headingOffset);
      return `<h${level}>${renderInlineNodesToHtml(token.children)}</h${level}>`;
    }
    case "paragraph":
      return `<p>${renderInlineNodesToHtml(token.children)}</p>`;
    case "hr":
      return "<hr>";
    case "list": {
      const tag = token.ordered ? "ol" : "ul";
      const startAttr =
        token.ordered && Number.isInteger(token.start) && token.start !== 1
          ? ` start="${token.start}"`
          : "";
      const items = token.items
        .map((item) => `<li>${renderInlineNodesToHtml(item)}</li>`)
        .join("");
      return `<${tag}${startAttr}>${items}</${tag}>`;
    }
    case "code_block": {
      const lang = String(token.lang || "").trim().split(/\s+/)[0];
      const safeLang = /^[A-Za-z0-9_+-]{1,32}$/.test(lang) ? lang : "";
      const classAttr = safeLang ? ` class="language-${safeLang}"` : "";
      return `<pre><code${classAttr}>${escapeHtml(token.text)}</code></pre>`;
    }
    case "table": {
      const alignments = Array.isArray(token.alignments) ? token.alignments : [];
      const header = Array.isArray(token.header) ? token.header : [];
      const rows = Array.isArray(token.rows) ? token.rows : [];
      const headerCells = header
        .map((cell, idx) => {
          const alignment = safeTableAlignment(alignments[idx]);
          const alignAttr = alignment ? ` data-align="${escapeAttr(alignment)}"` : "";
          return `<th${alignAttr}>${renderInlineNodesToHtml(cell)}</th>`;
        })
        .join("");
      const bodyRows = rows
        .map((row) => {
          const cells = (Array.isArray(row) ? row : [])
            .map((cell, idx) => {
              const alignment = safeTableAlignment(alignments[idx]);
              const alignAttr = alignment ? ` data-align="${escapeAttr(alignment)}"` : "";
              return `<td${alignAttr}>${renderInlineNodesToHtml(cell)}</td>`;
            })
            .join("");
          return `<tr>${cells}</tr>`;
        })
        .join("");
      return `<table><thead><tr>${headerCells}</tr></thead><tbody>${bodyRows}</tbody></table>`;
    }
    default:
      return "";
  }
}

export function renderMarkdownTokensToHtml(tokens, options = {}) {
  const opts = options && typeof options === "object" ? options : {};
  return (Array.isArray(tokens) ? tokens : [])
    .map((token) => renderBlockTokenToHtml(token, opts))
    .join("\n");
}

/**
 * Render Markdown to a safe HTML string. Every dynamic value is escaped and
 * only renderer-controlled tags/attributes are emitted. `options.headingOffset`
 * shifts every heading level (clamped to h1-h6) so documents can nest below
 * their reader heading.
 *
 * @param {unknown} source
 * @param {{headingOffset?: number}} [options]
 * @returns {string}
 */
export function renderMarkdownHtml(source, options = {}) {
  return renderMarkdownTokensToHtml(parseMarkdown(source), options);
}

/**
 * Render Markdown to a safe, fully escaped HTML string. Alias of
 * renderMarkdownHtml for view modules that expect a concise helper name.
 *
 * @param {unknown} source
 * @param {{headingOffset?: number}} [options]
 * @returns {string}
 */
export function renderMarkdown(source, options = {}) {
  return renderMarkdownHtml(source, options);
}

// --------------------------------------------------------------------------- DOM renderer

function sanitizeAttributeText(value) {
  if (value === null || value === undefined) {
    return "";
  }
  return String(value).replace(UNSAFE_TEXT_CONTROL_RE, "");
}

const EXTERNAL_LINK_ALLOWED_ATTRS = Object.freeze(["href", "rel", "target"]);

function setValidatedLinkAttribute(anchor, name, value) {
  if (typeof anchor.setAttribute !== "function") {
    throw new DomSafetyError("unsafe_attribute", "Element does not support attributes.");
  }
  setAttributeSafe(anchor, name, value);
}

function applyValidatedExternalLinkAttribute(anchor, name, value) {
  if (typeof anchor.setAttribute !== "function") {
    throw new DomSafetyError("unsafe_attribute", "Element does not support attributes.");
  }
  if (typeof name !== "string" || !EXTERNAL_LINK_ALLOWED_ATTRS.includes(name)) {
    throw new DomSafetyError("unsafe_attribute", "Attribute is not allowed on external links.");
  }
  if (name !== "target" && !isSafeAttributeName(name)) {
    throw new DomSafetyError("unsafe_attribute", "Attribute name is not allowed.");
  }
  if (name === "href") {
    const checked = sanitizeMarkdownUrl(value);
    if (!checked.safe || !checked.href || !checked.external || checked.href !== value) {
      throw new DomSafetyError("unsafe_url", "External link href must be a validated http(s) URL.");
    }
    anchor.setAttribute(name, checked.href);
    return;
  }
  if (name === "rel") {
    if (value !== "noopener noreferrer") {
      throw new DomSafetyError("unsafe_attribute_value", "External link rel value is not allowed.");
    }
    setAttributeSafe(anchor, "rel", value);
    return;
  }
  // Narrow allowance for target="_blank": dom.mjs blocks generic target
  // attributes, so only this fixed constant is permitted for validated
  // external links after rel=noopener noreferrer is set.
  if (value !== "_blank") {
    throw new DomSafetyError("unsafe_attribute_value", "External link target value is not allowed.");
  }
  anchor.setAttribute("target", "_blank");
}

function applyValidatedLinkAttributes(anchor, checked, options = {}) {
  if (!checked || checked.safe !== true || typeof checked.href !== "string" || !checked.href) {
    throw new DomSafetyError("unsafe_url", "Link attributes require a validated safe URL.");
  }
  const title =
    typeof options.title === "string" && options.title
      ? sanitizeAttributeText(options.title)
      : null;
  if (checked.external === true) {
    applyValidatedExternalLinkAttribute(anchor, "href", checked.href);
    if (title) {
      setValidatedLinkAttribute(anchor, "title", title);
    }
    applyValidatedExternalLinkAttribute(anchor, "rel", "noopener noreferrer");
    applyValidatedExternalLinkAttribute(anchor, "target", "_blank");
    return;
  }
  setValidatedLinkAttribute(anchor, "href", checked.href);
  if (title) {
    setValidatedLinkAttribute(anchor, "title", title);
  }
}

function renderInlineNodesToDom(nodes, doc) {
  const out = [];
  for (const node of Array.isArray(nodes) ? nodes : []) {
    switch (node.type) {
      case "text":
        out.push(doc.createTextNode(String(node.value)));
        break;
      case "code":
        out.push(createElement("code", { text: node.value }, doc));
        break;
      case "em":
        out.push(createElement("em", { children: renderInlineNodesToDom(node.children, doc) }, doc));
        break;
      case "strong":
        out.push(createElement("strong", { children: renderInlineNodesToDom(node.children, doc) }, doc));
        break;
      case "link": {
        const checked = sanitizeMarkdownUrl(node.href);
        if (checked.safe && checked.href) {
          const anchor = createElement("a", {
            children: renderInlineNodesToDom(node.children, doc),
          }, doc);
          applyValidatedLinkAttributes(anchor, checked, { title: node.title });
          out.push(anchor);
        } else {
          const blocked = createElement("span", {
            className: "md-link-blocked",
            children: renderInlineNodesToDom(node.children, doc),
          }, doc);
          appendChildren(blocked, [" [blocked link]"], doc);
          out.push(blocked);
        }
        break;
      }
      case "image": {
        const checked = sanitizeMarkdownUrl(node.href);
        if (checked.safe && checked.href) {
          const anchor = createElement("a", {
            className: "md-image-link",
            text: `Image: ${node.alt || "image"}`,
          }, doc);
          applyValidatedLinkAttributes(anchor, checked, { title: node.title });
          out.push(anchor);
        } else {
          out.push(createElement("span", {
            className: "md-image-blocked",
            text: `Image: ${node.alt || "image"} [blocked image]`,
          }, doc));
        }
        break;
      }
      default:
        break;
    }
  }
  return out;
}

function renderBlockTokenToDom(token, doc, options = {}) {
  switch (token.type) {
    case "heading": {
      const level = clampMarkdownHeadingLevel(token.level || 1, options.headingOffset);
      return createElement(`h${level}`, {
        children: renderInlineNodesToDom(token.children, doc),
      }, doc);
    }
    case "paragraph":
      return createElement("p", {
        children: renderInlineNodesToDom(token.children, doc),
      }, doc);
    case "hr":
      return createElement("hr", {}, doc);
    case "list": {
      const list = createElement(token.ordered ? "ol" : "ul", {}, doc);
      if (token.ordered && Number.isInteger(token.start) && token.start !== 1) {
        setAttributeSafe(list, "start", String(token.start));
      }
      for (const item of token.items) {
        list.appendChild(
          createElement("li", {
            children: renderInlineNodesToDom(item, doc),
          }, doc),
        );
      }
      return list;
    }
    case "code_block": {
      const lang = String(token.lang || "").trim().split(/\s+/)[0];
      const safeLang = /^[A-Za-z0-9_+-]{1,32}$/.test(lang) ? lang : "";
      const code = createElement("code", { text: token.text }, doc);
      if (safeLang) {
        setAttributeSafe(code, "class", `language-${safeLang}`);
      }
      return createElement("pre", { children: [code] }, doc);
    }
    case "table": {
      const table = createElement("table", {}, doc);
      const thead = createElement("thead", {}, doc);
      const headerRow = createElement("tr", {}, doc);
      const alignments = Array.isArray(token.alignments) ? token.alignments : [];
      const header = Array.isArray(token.header) ? token.header : [];
      const rows = Array.isArray(token.rows) ? token.rows : [];
      header.forEach((cell, idx) => {
        const th = createElement("th", {
          children: renderInlineNodesToDom(cell, doc),
        }, doc);
        const alignment = safeTableAlignment(alignments[idx]);
        if (alignment) {
          setAttributeSafe(th, "data-align", alignment);
        }
        headerRow.appendChild(th);
      });
      thead.appendChild(headerRow);
      table.appendChild(thead);
      const tbody = createElement("tbody", {}, doc);
      for (const row of rows) {
        const tr = createElement("tr", {}, doc);
        (Array.isArray(row) ? row : []).forEach((cell, idx) => {
          const td = createElement("td", {
            children: renderInlineNodesToDom(cell, doc),
          }, doc);
          const alignment = safeTableAlignment(alignments[idx]);
          if (alignment) {
            setAttributeSafe(td, "data-align", alignment);
          }
          tr.appendChild(td);
        });
        tbody.appendChild(tr);
      }
      table.appendChild(tbody);
      return table;
    }
    default:
      return doc.createTextNode("");
  }
}

/**
 * Render Markdown into a container element using safe DOM APIs only.
 *
 * @param {Element} container
 * @param {unknown} source
 * @param {{document?: Document, headingOffset?: number}} [options]
 * @returns {Element}
 */
export function renderMarkdownInto(container, source, options = {}) {
  if (!container || typeof container.appendChild !== "function") {
    throw new TypeError("renderMarkdownInto requires a container element.");
  }
  const opts = options && typeof options === "object" ? options : {};
  const doc =
    opts.document ||
    container.ownerDocument ||
    (typeof globalThis !== "undefined" ? globalThis.document : null);
  if (!doc || typeof doc.createElement !== "function") {
    throw new Error("A document is required to render Markdown into the DOM.");
  }
  clearElement(container);
  const tokens = parseMarkdown(source);
  for (const token of tokens) {
    container.appendChild(renderBlockTokenToDom(token, doc, opts));
  }
  return container;
}

/**
 * Render an untrusted/state string into a container as inert text using the
 * DOM textContent API.
 *
 * @param {Element} container
 * @param {unknown} value
 * @returns {Element}
 */
export function renderStateTextInto(container, value) {
  if (!container) {
    throw new TypeError("renderStateTextInto requires a container element.");
  }
  return setText(container, value === null || value === undefined ? "" : String(value));
}

export default {
  ALLOWED_EXTERNAL_SCHEMES,
  BLOCKED_URL_SCHEMES,
  decodeHtmlEntities,
  escapeAttr,
  escapeHtml,
  escapeUntrustedText,
  isDangerousMarkdownUrl,
  isSafeMarkdownUrl,
  parseInline,
  parseMarkdown,
  renderMarkdown,
  renderMarkdownHtml,
  renderMarkdownInto,
  renderMarkdownTokensToHtml,
  renderStateTextInto,
  sanitizeMarkdownUrl,
};
