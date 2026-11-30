// node --test tests/site/upstream.test.mjs: the upstream wheels scoreboard (data/upstream.json and site/upstream/).
import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { parseUpstreamData, validateEntry } from "../../site/upstream/upstream-logic.mjs";
import { renderUpstream } from "../../site/upstream/upstream.mjs";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const read = (rel) => fs.readFileSync(path.join(ROOT, rel), "utf8");

function makeDocument() {
  const createElement = (tagName) => {
    const attrs = {};
    const children = [];
    const node = {
      tagName,
      attrs,
      children,
      className: "",
      textContent: "",
      hidden: false,
      classList: { add() {}, remove() {}, toggle() {} },
      setAttribute(k, v) { attrs[k] = String(v); },
      getAttribute(k) { return attrs[k]; },
      append(...items) { children.push(...items); },
      replaceChildren(...items) { children.splice(0, children.length, ...items); },
    };
    Object.defineProperty(node, "innerHTML", {
      set() { throw new Error("DOM nodes only: innerHTML must not be used"); },
      get() { return ""; },
    });
    return node;
  };
  const byId = new Map([
    ["upstream-body", createElement("tbody")],
    ["upstream-status", createElement("p")],
    ["upstream-empty", createElement("p")],
  ]);
  return {
    createElement,
    getElementById: (id) => byId.get(id) ?? null,
    elements: byId,
  };
}

function collectLinks(node, out = []) {
  if (!node || typeof node !== "object") return out;
  if (node.tagName === "a") out.push({ href: node.attrs.href, text: node.textContent });
  for (const child of node.children || []) collectLinks(child, out);
  return out;
}

test("data/upstream.json validates and renders the four seed entries with merged before open", () => {
  const data = JSON.parse(read("data/upstream.json"));
  const doc = makeDocument();
  const rendered = renderUpstream(doc, data);

  assert.equal(rendered.length, 4);
  const tbody = doc.elements.get("upstream-body");
  assert.equal(tbody.children.length, 4);

  // Merged PRs come before open PRs.
  assert.deepEqual(
    tbody.children.map((row) => row.attrs["data-state"]),
    ["merged", "merged", "open", "open"],
  );
  assert.deepEqual(
    rendered.map((entry) => entry.package),
    ["cchardet", "rpds-py", "cedarpy", "h3"],
  );

  // Check PR links and package links on every rendered row.
  const prLinks = tbody.children.map((row) => collectLinks(row).map((l) => l.href));
  assert.deepEqual(prLinks, [
    ["../p/cchardet/", "https://github.com/PyYoshi/cChardet", "https://github.com/PyYoshi/cChardet/pull/184"],
    ["../p/rpds-py/", "https://github.com/crate-py/rpds", "https://github.com/crate-py/rpds/pull/337"],
    ["../p/cedarpy/", "https://github.com/k9securityio/cedar-py", "https://github.com/k9securityio/cedar-py/pull/130"],
    ["../p/h3/", "https://github.com/uber/h3-py", "https://github.com/uber/h3-py/pull/519"],
  ]);
  assert.match(doc.elements.get("upstream-status").textContent, /4 upstream PRs tracked \(2 merged, 2 open\)/);
  assert.equal(doc.elements.get("upstream-empty").hidden, true);
});

test("released entries sort ahead of merged and open entries", () => {
  const mixed = [
    { package: "h3", repo: "uber/h3-py", pr: "https://github.com/uber/h3-py/pull/519", platforms: ["musl-aarch64"], state: "open" },
    { package: "rpds-py", repo: "crate-py/rpds", pr: "https://github.com/crate-py/rpds/pull/337", platforms: ["3.14t win-arm64"], state: "merged", merged: "2026-11-25" },
    { package: "cchardet", repo: "PyYoshi/cChardet", pr: "https://github.com/PyYoshi/cChardet/pull/184", platforms: ["musl-aarch64"], state: "released", merged: "2026-11-26", release: "2.5.0" },
  ];
  assert.deepEqual(parseUpstreamData(mixed).map((e) => [e.package, e.state]), [
    ["cchardet", "released"],
    ["rpds-py", "merged"],
    ["h3", "open"],
  ]);
});

test("malformed entries are rejected cleanly", () => {
  const valid = {
    package: "rpds-py",
    repo: "crate-py/rpds",
    pr: "https://github.com/crate-py/rpds/pull/337",
    platforms: ["3.14t win-arm64"],
    state: "merged",
    merged: "2026-11-25",
  };
  assert.throws(() => validateEntry({ ...valid, repo: undefined }), /repo/);
  assert.throws(() => validateEntry({ ...valid, repo: "not-a-repo" }), /repo/);
  assert.throws(() => validateEntry({ ...valid, state: "pending" }), /unknown state/);
  assert.throws(() => validateEntry({ ...valid, package: "" }), /missing package/);
  assert.throws(() => validateEntry({ ...valid, pr: "javascript:alert(1)" }), /PR URL/);
  assert.throws(() => validateEntry({ ...valid, pr: "https://github.com/someone/else/pull/1" }), /not in crate-py\/rpds/);
  assert.throws(() => validateEntry({ ...valid, platforms: [] }), /platforms/);
  assert.throws(() => validateEntry({ ...valid, merged: null }), /merged date/);
  assert.throws(() => validateEntry({ ...valid, state: "released", release: null }), /release version/);
});

test("upstream page uses CSP, links assets properly, and is linked from the home page", () => {
  const html = read("site/upstream/index.html");
  const home = read("site/index.html");
  assert.match(html, /<meta http-equiv="Content-Security-Policy"/);
  assert.match(html, /<script type="module" src="upstream\.mjs"><\/script>/);
  assert.doesNotMatch(read("site/upstream/upstream.mjs"), /innerHTML/);
  assert.match(home, /<a href="upstream\/">/);
});
