/**
 * Shared safe-Markdown frontend cases (Node wrapper + restricted browser harness).
 *
 * All payloads are untrusted input strings; DOM cases use an injected fake
 * document so no real browser DOM or network access is required.
 */
import {
  assertEqual,
  assertFalse,
  assertIncludes,
  assertNotEqual,
  assertThrows,
  assertTrue,
} from "../testkit.mjs";
import * as markdown from "../../../static/js/markdown.mjs";

function createFakeDocument() {
  const doc = {
    _createdTags: [],
  };
  const makeElement = (tagName, namespaceURI = null) => {
    const el = {
      nodeType: 1,
      tagName,
      namespaceURI,
      ownerDocument: doc,
      childNodes: [],
      parentNode: null,
      textContent: "",
      _attrs: new Map(),
    };
    el.setAttribute = (name, value) => {
      el._attrs.set(String(name), String(value));
    };
    el.getAttribute = (name) => (el._attrs.has(String(name)) ? el._attrs.get(String(name)) : null);
    el.hasAttribute = (name) => el._attrs.has(String(name));
    el.appendChild = (child) => {
      if (child.parentNode && typeof child.parentNode.removeChild === "function") {
        child.parentNode.removeChild(child);
      }
      child.parentNode = el;
      el.childNodes.push(child);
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
      for (const node of nodes) {
        el.appendChild(node);
      }
    };
    return el;
  };
  doc.createElement = (tagName) => {
    doc._createdTags.push(String(tagName));
    return makeElement(tagName);
  };
  doc.createTextNode = (text) => ({
    nodeType: 3,
    textContent: String(text),
    parentNode: null,
  });
  return doc;
}

function walkElements(root, out = []) {
  for (const child of root.childNodes || []) {
    if (child && child.nodeType === 1) {
      out.push(child);
      walkElements(child, out);
    }
  }
  return out;
}

function textOf(node) {
  if (!node) {
    return "";
  }
  if (node.nodeType === 3) {
    return node.textContent || "";
  }
  return (node.childNodes || []).map(textOf).join("");
}

function hasRawEventHandlerAttribute(html) {
  const tags = html.match(/<[^>]*>/g) || [];
  return tags.some((tag) => {
    const withoutQuotedValues = tag.replace(/="[^"]*"|='[^']*'/g, '=""');
    return /\son[a-z]+\s*=/i.test(withoutQuotedValues);
  });
}

const SAFE_MARKDOWN = [
  "# Heading One",
  "",
  "## Heading Two",
  "",
  "Paragraph with **bold**, *emphasis*, and `inline <code>` plus [same](/api/projects/p-1/overview), [fragment](#/projects/p-1/overview) and [external](https://example.com/docs).",
  "",
  "- first **item**",
  "- second item",
  "",
  "1. ordered one",
  "2. ordered two",
  "",
  "```js",
  "const tag = \"<script>alert(1)</script>\";",
  "```",
  "",
  "| Name | Value |",
  "| :--- | ---: |",
  "| alpha | 1 |",
  "| beta | 2 |",
].join("\n");

const DANGEROUS_URLS = [
  "javascript:alert(1)",
  "JaVaScRiPt:alert(1)",
  " javascript:alert(1) ",
  "java\tscript:alert(1)",
  "java\nscript:alert(1)",
  "java script:alert(1)",
  "java\u0000script:alert(1)",
  "javascript&#58;alert(1)",
  "javascript&colon;alert(1)",
  "&#106;avascript:alert(1)",
  "&#x6a;avascript:alert(1)",
  "java&#x73;cript:alert(1)",
  "java%73cript:alert(1)",
  "javascript%3aalert(1)",
  "javascript%253aalert(1)",
  "&#x6a;avascript&#x3a;alert(1)",
  "data:text/html,<script>alert(1)</script>",
  "DATA:text/html;base64,PHNjcmlwdD4=",
  "data&#58;text/html,<script>alert(1)</script>",
  "vbscript:msgbox(1)",
  "VBScript:msgbox(1)",
  "file:///etc/passwd",
  "FILE:///etc/passwd",
];

export const cases = [
  {
    name: "markdown: exports escaping and safe rendering helpers",
    async fn() {
      assertEqual(typeof markdown.renderMarkdown, "function");
      assertEqual(typeof markdown.renderMarkdownHtml, "function");
      assertEqual(typeof markdown.renderMarkdownInto, "function");
      assertEqual(typeof markdown.renderMarkdownTokensToHtml, "function");
      assertEqual(typeof markdown.renderStateTextInto, "function");
      assertEqual(typeof markdown.escapeHtml, "function");
      assertEqual(typeof markdown.escapeAttr, "function");
      assertEqual(typeof markdown.escapeUntrustedText, "function");
      assertEqual(typeof markdown.sanitizeMarkdownUrl, "function");
      assertEqual(typeof markdown.isSafeMarkdownUrl, "function");
      assertEqual(typeof markdown.isDangerousMarkdownUrl, "function");
      assertEqual(typeof markdown.parseMarkdown, "function");
      assertEqual(typeof markdown.parseInline, "function");
      assertEqual(
        markdown.escapeHtml(`<script>"x" & 'y'</script>`),
        "&lt;script&gt;&quot;x&quot; &amp; &#39;y&#39;&lt;/script&gt;",
      );
      assertEqual(markdown.escapeAttr(`a"b'c<d>e&f`), "a&quot;b&#39;c&lt;d&gt;e&amp;f");
      assertEqual(markdown.escapeHtml(null), "");
      assertEqual(markdown.escapeAttr(undefined), "");
      assertEqual(markdown.escapeUntrustedText(42), "42");
      assertEqual(markdown.renderMarkdown(null), "");
      assertEqual(markdown.renderMarkdown(""), "");
    },
  },
  {
    name: "markdown: renders headings, lists, code, emphasis, tables and safe links",
    async fn() {
      const html = markdown.renderMarkdownHtml(SAFE_MARKDOWN);
      assertEqual(html, markdown.renderMarkdown(SAFE_MARKDOWN));
      assertIncludes(html, "<h1>Heading One</h1>");
      assertIncludes(html, "<h2>Heading Two</h2>");
      assertIncludes(html, "<strong>bold</strong>");
      assertIncludes(html, "<em>emphasis</em>");
      assertIncludes(html, "<code>inline &lt;code&gt;</code>");
      assertIncludes(html, "<ul><li>first <strong>item</strong></li><li>second item</li></ul>");
      assertIncludes(html, '<ol><li>ordered one</li><li>ordered two</li></ol>');
      assertIncludes(html, '<pre><code class="language-js">');
      assertIncludes(html, "const tag = &quot;&lt;script&gt;alert(1)&lt;/script&gt;&quot;;");
      assertFalse(html.includes("<script"));
      assertIncludes(html, "<table><thead><tr>");
      assertIncludes(html, '<th data-align="left">Name</th>');
      assertIncludes(html, '<th data-align="right">Value</th>');
      assertIncludes(html, '<td data-align="left">alpha</td>');
      assertIncludes(html, '<td data-align="right">2</td>');
      assertIncludes(html, '<a href="/api/projects/p-1/overview">same</a>');
      assertIncludes(html, '<a href="#/projects/p-1/overview">fragment</a>');
      assertIncludes(
        html,
        '<a href="https://example.com/docs" rel="noopener noreferrer" target="_blank">external</a>',
      );
      assertFalse(html.includes("<img"));
      assertFalse(html.includes("<iframe"));
    },
  },
  {
    name: "markdown: raw HTML, script, iframe and event handler attributes are inert",
    async fn() {
      const payload = [
        "<script>alert('xss')</script>",
        '<img src=x onerror="alert(1)">',
        '<iframe src="https://evil.example/"></iframe>',
        '<svg onload="alert(1)"><script>alert(2)</script></svg>',
        '<a href="javascript:alert(1)" onclick="alert(2)">click</a>',
        "<div style=\"background:url(https://evil.example/x)\">raw</div>",
        "text with & ampersand and < brackets >",
      ].join("\n\n");
      const html = markdown.renderMarkdownHtml(payload);
      assertFalse(html.includes("<script"));
      assertFalse(html.includes("<iframe"));
      assertFalse(html.includes("<img"));
      assertFalse(html.includes("<svg"));
      assertFalse(html.includes("<a "));
      assertFalse(hasRawEventHandlerAttribute(html));
      assertFalse(/<[^>]*\sstyle\s*=/i.test(html));
      assertIncludes(html, "&lt;script&gt;alert(&#39;xss&#39;)&lt;/script&gt;");
      assertIncludes(html, "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;");
      assertIncludes(html, "text with &amp; ampersand and &lt; brackets &gt;");
      assertFalse(html.includes('href="javascript'));
    },
  },
  {
    name: "markdown: rejects dangerous and obfuscated URL schemes for links and images",
    async fn() {
      for (const url of DANGEROUS_URLS) {
        const result = markdown.sanitizeMarkdownUrl(url);
        assertFalse(result.safe, `expected unsafe URL: ${JSON.stringify(url)}`);
        assertEqual(result.href, null);
        assertTrue(markdown.isDangerousMarkdownUrl(url), `isDangerous failed for ${url}`);
        assertFalse(markdown.isSafeMarkdownUrl(url));
      }
      for (const url of ["javascript:alert(1)", "data:text/html,x", "vbscript:msgbox(1)", "file:///etc/passwd"]) {
        const md = `[label](${url}) ![alt](${url})`;
        const html = markdown.renderMarkdownHtml(md);
        assertFalse(html.includes("<a "), `rendered anchor for ${url}`);
        assertFalse(html.includes("<img"), `rendered image for ${url}`);
        assertFalse(/href\s*=\s*["'][^"']*(?:javascript|data|vbscript|file):/i.test(html));
        assertIncludes(html, 'class="md-link-blocked"');
        assertIncludes(html, 'class="md-image-blocked"');
        assertIncludes(html, "[blocked link]");
        assertIncludes(html, "[blocked image]");
      }
    },
  },
  {
    name: "markdown: allows only safe same-origin, fragment and http(s) external links",
    async fn() {
      const safeExternal = markdown.sanitizeMarkdownUrl("https://example.com/docs?x=1&y=2");
      assertTrue(safeExternal.safe);
      assertEqual(safeExternal.href, "https://example.com/docs?x=1&y=2");
      assertTrue(safeExternal.external);
      assertTrue(markdown.sanitizeMarkdownUrl("http://localhost:8787/path").safe);
      const fragment = markdown.sanitizeMarkdownUrl("#/projects/p-1/overview");
      assertTrue(fragment.safe);
      assertFalse(fragment.external);
      const sameOrigin = markdown.sanitizeMarkdownUrl("/api/projects/p-1/overview?x=1");
      assertTrue(sameOrigin.safe);
      assertFalse(sameOrigin.external);

      const unsafe = [
        "",
        "   ",
        "relative/path",
        "//evil.example/x",
        "/api/../secret",
        "/api/%2e%2e/secret",
        "https://user:pass@evil.example/",
        "https://evil.example:99999/",
        "https://evil.example\\@good.example/",
        "https://evil.example/\"onmouseover=\"alert(1)",
        "https://",
        "http://",
      ];
      for (const url of unsafe) {
        assertFalse(markdown.sanitizeMarkdownUrl(url).safe, `unexpectedly safe: ${JSON.stringify(url)}`);
      }
      const rendered = markdown.renderMarkdownHtml(
        "[safe](/api/projects/p-1/overview) [ext](https://example.com/a?b=c&d=e)",
      );
      assertIncludes(rendered, 'href="/api/projects/p-1/overview"');
      assertIncludes(rendered, 'href="https://example.com/a?b=c&amp;d=e" rel="noopener noreferrer" target="_blank"');
    },
  },
  {
    name: "markdown: malicious state titles, findings and review fields stay escaped",
    async fn() {
      const field =
        '<script>alert("state")</script> \'single\' " onmouseover="alert(1)" <iframe src="https://evil.example/x"></iframe> & co';
      const md = [
        `## ${field}`,
        "",
        `- Finding: ${field}`,
        "- Review: [evidence](javascript:alert(1))",
        "",
        `[safe](/ok "title ${'\" onfocus=\"alert(1)'}")`,
      ].join("\n");
      const html = markdown.renderMarkdownHtml(md);
      assertFalse(html.includes("<script"));
      assertFalse(html.includes("<iframe"));
      assertFalse(html.includes("href=\"javascript"));
      assertFalse(hasRawEventHandlerAttribute(html));
      assertIncludes(html, "&lt;script&gt;alert(&quot;state&quot;)&lt;/script&gt;");
      assertIncludes(html, "&#39;single&#39;");
      assertIncludes(html, "&lt;iframe src=&quot;https://evil.example/x&quot;&gt;&lt;/iframe&gt;");
      assertIncludes(html, 'class="md-link-blocked"');
      assertIncludes(html, "&amp; co");
      assertIncludes(html, 'title="title');
      assertIncludes(html, "&quot; onfocus=&quot;");
      assertIncludes(html, "&#39;single&#39;");
    },
  },
  {
    name: "markdown: token renderer re-validates hostile token objects",
    async fn() {
      const html = markdown.renderMarkdownTokensToHtml([
        {
          type: "paragraph",
          children: [
            {
              type: "link",
              safe: true,
              href: "javascript:alert(1)",
              external: true,
              children: [{ type: "text", value: "bad" }],
            },
            {
              type: "image",
              safe: true,
              href: "data:text/html,<script>x</script>",
              alt: "<img src=x onerror=alert(1)>",
            },
          ],
        },
        {
          type: "table",
          header: [[{ type: "text", value: "H" }]],
          alignments: ['"><script>alert(1)</script>'],
          rows: [[[{ type: "text", value: "C" }]]],
        },
      ]);
      assertFalse(html.includes("<script"));
      assertFalse(html.includes("javascript:"));
      assertFalse(html.includes("<img"));
      assertFalse(html.includes('data-align="&quot;'));
      assertIncludes(html, "md-link-blocked");
      assertIncludes(html, "md-image-blocked");
    },
  },
  {
    name: "markdown: DOM rendering uses text nodes and validated attributes only",
    async fn() {
      const doc = createFakeDocument();
      const container = doc.createElement("div");
      const stateTitle = '<script>alert("title")</script>';
      const source = [
        `## ${stateTitle}`,
        "",
        "[blocked](javascript:alert(1)) ![blocked image](data:text/html,x)",
        "[same](/api/projects/p/overview) [external](https://example.com/docs)",
        "",
        "- <img src=x onerror=alert(1)>",
        "",
        "| A | B |",
        "| --- | :---: |",
        "| <iframe src=x> | **ok** |",
      ].join("\n");
      markdown.renderMarkdownInto(container, source, { document: doc });
      const elements = walkElements(container);
      const tags = elements.map((el) => el.tagName);
      for (const forbidden of ["script", "img", "iframe", "svg", "object", "embed", "style"]) {
        assertFalse(tags.includes(forbidden), `created forbidden tag ${forbidden}`);
        assertFalse(doc._createdTags.includes(forbidden), `created forbidden tag ${forbidden}`);
      }
      const heading = elements.find((el) => el.tagName === "h2");
      assertTrue(Boolean(heading));
      assertEqual(textOf(heading), stateTitle);
      for (const el of elements) {
        for (const attrName of el._attrs.keys()) {
          assertFalse(/^on/i.test(attrName), `event handler attribute set: ${attrName}`);
          assertNotEqual(attrName.toLowerCase(), "style");
        }
      }
      const anchors = elements.filter((el) => el.tagName === "a");
      assertEqual(anchors.length, 2);
      const same = anchors.find((el) => el.getAttribute("href") === "/api/projects/p/overview");
      assertTrue(Boolean(same));
      assertEqual(same.getAttribute("rel"), null);
      assertEqual(same.getAttribute("target"), null);
      const external = anchors.find((el) => el.getAttribute("href") === "https://example.com/docs");
      assertTrue(Boolean(external));
      assertEqual(external.getAttribute("rel"), "noopener noreferrer");
      assertEqual(external.getAttribute("target"), "_blank");
      assertFalse(anchors.some((el) => /javascript:|data:/i.test(el.getAttribute("href") || "")));
      assertTrue(elements.some((el) => el.getAttribute("class") === "md-link-blocked"));
      assertTrue(elements.some((el) => el.getAttribute("class") === "md-image-blocked"));
      assertIncludes(textOf(container), "<img src=x onerror=alert(1)>");
      assertIncludes(textOf(container), "<iframe src=x>");
      assertTrue(elements.some((el) => el.getAttribute("data-align") === "center"));

      const stateContainer = doc.createElement("div");
      const payload = '<img src=x onerror="alert(1)"> & <script>alert(2)</script>';
      markdown.renderStateTextInto(stateContainer, payload);
      assertEqual(stateContainer.textContent, payload);
      assertEqual(stateContainer.childNodes.length, 0);

      assertThrows(
        () => markdown.renderMarkdownInto(null, "# x"),
        (error) => error instanceof TypeError,
      );
    },
  },
  {
    name: "markdown: handles empty/invalid link destinations and escaped pipes safely",
    async fn() {
      const html = markdown.renderMarkdownHtml(
        "[empty]() [missing]( \n) ![empty-image]()\n\n| A \\| B | C |\n| --- | --- |\n| x \\| y | z |",
      );
      assertFalse(html.includes("<a "));
      assertFalse(html.includes("<img"));
      assertIncludes(html, "blocked");
      assertIncludes(html, "<th>A | B</th>");
      assertIncludes(html, "<td>x | y</td>");
      assertTrue(markdown.parseMarkdown(null).length === 0);
      assertTrue(markdown.parseInline("<b>x</b>").length > 0);
      assertEqual(markdown.renderMarkdown(123), "<p>123</p>");
    },
  },
  {
    name: "markdown: heading offset maps h1-h3 below reader heading without h1-h3 or skipped levels",
    async fn() {
      const source = "# One\n\n## Two\n\n### Three\n\n#### Four\n\n###### Six";
      const html = markdown.renderMarkdown(source, { headingOffset: 3 });
      assertIncludes(html, "<h4>One</h4>");
      assertIncludes(html, "<h5>Two</h5>");
      assertIncludes(html, "<h6>Three</h6>");
      assertIncludes(html, "<h6>Four</h6>");
      assertIncludes(html, "<h6>Six</h6>");
      assertFalse(/<h[123][ >]/.test(html));
      // Default rendering remains unchanged for callers without an offset.
      const plain = markdown.renderMarkdown("# One\n\n## Two");
      assertIncludes(plain, "<h1>One</h1>");
      assertIncludes(plain, "<h2>Two</h2>");
      // Large offsets clamp at h6 rather than writing invalid heading tags.
      const clamped = markdown.renderMarkdown("# a\n\n###### b", { headingOffset: 10 });
      assertIncludes(clamped, "<h6>a</h6>");
      assertIncludes(clamped, "<h6>b</h6>");

      const doc = createFakeDocument();
      const container = doc.createElement("div");
      markdown.renderMarkdownInto(container, source, { document: doc, headingOffset: 3 });
      const levels = walkElements(container)
        .filter((el) => /^h[1-6]$/.test(el.tagName))
        .map((el) => Number(el.tagName.slice(1)));
      assertEqual(levels, [4, 5, 6, 6, 6]);
    },
  },
  {
    name: "markdown: 64 KiB adversarial delimiter patterns render without quadratic rescans",
    async fn() {
      const size = 64 * 1024;
      const nowMs = () => (typeof performance !== "undefined" && typeof performance.now === "function"
        ? performance.now()
        : Date.now());
      const underscorePattern = "_word ".repeat(Math.ceil(size / 6)).slice(0, size);
      const starPattern = "*a ".repeat(Math.ceil(size / 3)).slice(0, size);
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
      const backtickPattern = distinctBacktickRuns(size);
      const outputs = {};
      for (const [label, source] of [
        ["underscore", underscorePattern],
        ["star", starPattern],
        ["backticks", backtickPattern],
      ]) {
        let bestMs = Number.POSITIVE_INFINITY;
        let rendered = "";
        for (let attempt = 0; attempt < 3; attempt += 1) {
          const start = nowMs();
          rendered = markdown.renderMarkdown(source);
          const elapsed = nowMs() - start;
          if (elapsed < bestMs) {
            bestMs = elapsed;
          }
        }
        assertTrue(rendered.length > 0, `${label} adversarial output must render`);
        assertTrue(rendered.length >= source.length, `${label} literal content must be preserved`);
        assertTrue(bestMs < 750, `${label} 64 KiB render took ${bestMs.toFixed(1)} ms`);
        outputs[label] = { ms: Number(bestMs.toFixed(3)), length: source.length };
      }
      const measured = { size, patterns: outputs };
      if (typeof console !== "undefined" && typeof console.log === "function") {
        console.log(`markdown-64k-perf ${JSON.stringify(measured)}`);
      }
    },
  },
  {
    name: "markdown: near-1 MiB adversarial patterns render via HTML/DOM within bounded time",
    async fn() {
      const size = 1048000;
      const nowMs = () => (typeof performance !== "undefined" && typeof performance.now === "function"
        ? performance.now()
        : Date.now());
      const underscorePattern = "_word ".repeat(Math.ceil(size / 6)).slice(0, size);
      const starPattern = "*a ".repeat(Math.ceil(size / 3)).slice(0, size);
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
      const backtickPattern = distinctBacktickRuns(size);
      const doc = createFakeDocument();
      const results = {};

      // 64 KiB baselines for an explicit linear scaling ratio (~16x input).
      const smallSize = 64 * 1024;
      const smallUnderscore = underscorePattern.slice(0, smallSize);
      const smallStar = starPattern.slice(0, smallSize);
      const smallBacktick = distinctBacktickRuns(smallSize);
      let smallDomMs = Number.POSITIVE_INFINITY;
      for (let attempt = 0; attempt < 3; attempt += 1) {
        const smallContainer = doc.createElement("div");
        const start = nowMs();
        markdown.renderMarkdownInto(smallContainer, smallUnderscore, { document: doc });
        smallDomMs = Math.min(smallDomMs, nowMs() - start);
      }
      let smallStarMs = Number.POSITIVE_INFINITY;
      for (let attempt = 0; attempt < 3; attempt += 1) {
        const start = nowMs();
        markdown.renderMarkdown(smallStar);
        smallStarMs = Math.min(smallStarMs, nowMs() - start);
      }
      let smallBacktickMs = Number.POSITIVE_INFINITY;
      for (let attempt = 0; attempt < 3; attempt += 1) {
        const start = nowMs();
        markdown.renderMarkdown(smallBacktick);
        smallBacktickMs = Math.min(smallBacktickMs, nowMs() - start);
      }

      // _word near-cap through the DOM renderer (renderMarkdownInto).
      let bestDomMs = Number.POSITIVE_INFINITY;
      let domTextLength = 0;
      for (let attempt = 0; attempt < 2; attempt += 1) {
        const container = doc.createElement("div");
        const start = nowMs();
        markdown.renderMarkdownInto(container, underscorePattern, { document: doc });
        const elapsed = nowMs() - start;
        if (elapsed < bestDomMs) {
          bestDomMs = elapsed;
        }
        domTextLength = textOf(container).length;
      }
      assertTrue(domTextLength >= size, "near-cap _word DOM output must preserve content");
      assertTrue(bestDomMs < 4000, `near-cap _word DOM render took ${bestDomMs.toFixed(1)} ms`);
      results.underscoreDom = {
        ms: Number(bestDomMs.toFixed(3)),
        smallMs: Number(smallDomMs.toFixed(3)),
        ratio: Number((bestDomMs / Math.max(smallDomMs, 0.25)).toFixed(2)),
        length: underscorePattern.length,
      };

      // *a near-cap through the HTML renderer (renderMarkdown).
      let bestStarMs = Number.POSITIVE_INFINITY;
      let starHtml = "";
      for (let attempt = 0; attempt < 2; attempt += 1) {
        const start = nowMs();
        starHtml = markdown.renderMarkdown(starPattern);
        const elapsed = nowMs() - start;
        if (elapsed < bestStarMs) {
          bestStarMs = elapsed;
        }
      }
      assertTrue(starHtml.length >= size, "near-cap *a HTML output must preserve content");
      assertTrue(bestStarMs < 4000, `near-cap *a HTML render took ${bestStarMs.toFixed(1)} ms`);
      results.starHtml = {
        ms: Number(bestStarMs.toFixed(3)),
        smallMs: Number(smallStarMs.toFixed(3)),
        ratio: Number((bestStarMs / Math.max(smallStarMs, 0.25)).toFixed(2)),
        length: starPattern.length,
      };

      // Distinct unmatched backtick runs near-cap through renderMarkdown.
      let bestBacktickMs = Number.POSITIVE_INFINITY;
      let backtickHtml = "";
      for (let attempt = 0; attempt < 2; attempt += 1) {
        const start = nowMs();
        backtickHtml = markdown.renderMarkdown(backtickPattern);
        const elapsed = nowMs() - start;
        if (elapsed < bestBacktickMs) {
          bestBacktickMs = elapsed;
        }
      }
      assertTrue(backtickHtml.length >= size, "near-cap backtick output must preserve content");
      assertTrue(bestBacktickMs < 4000, `near-cap backtick render took ${bestBacktickMs.toFixed(1)} ms`);
      results.backticksHtml = {
        ms: Number(bestBacktickMs.toFixed(3)),
        smallMs: Number(smallBacktickMs.toFixed(3)),
        ratio: Number((bestBacktickMs / Math.max(smallBacktickMs, 0.25)).toFixed(2)),
        length: backtickPattern.length,
      };

      // Linear scaling ratio guard: ~16x input should not approach quadratic
      // (~256x) scaling; allow generous measurement noise up to 128x.
      assertTrue(results.underscoreDom.ratio <= 128, `underscore scaling ratio ${results.underscoreDom.ratio} exceeded linear bound`);
      assertTrue(results.starHtml.ratio <= 128, `star scaling ratio ${results.starHtml.ratio} exceeded linear bound`);
      assertTrue(results.backticksHtml.ratio <= 128, `backtick scaling ratio ${results.backticksHtml.ratio} exceeded linear bound`);
      const measured = { size, results };
      if (typeof console !== "undefined" && typeof console.log === "function") {
        console.log(`markdown-nearcap-perf ${JSON.stringify(measured)}`);
      }
    },
  },
];
