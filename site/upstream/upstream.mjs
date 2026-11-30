// Upstream wheels scoreboard page: renders data/upstream.json with DOM nodes only (never HTML strings).

import { canonicalName, formatPrLabel, parseUpstreamData, summarizeEntries } from "./upstream-logic.mjs";

const STATE_LABEL = {
  released: "released on PyPI",
  merged: "merged",
  open: "open PR",
};

function el(doc, tag, attrs = {}, ...kids) {
  const node = doc.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const kid of kids.flat()) {
    if (kid !== null && kid !== undefined) node.append(kid);
  }
  return node;
}

export function renderUpstream(doc, raw) {
  const entries = parseUpstreamData(raw);
  const counts = summarizeEntries(entries);
  const body = doc.getElementById("upstream-body");
  const statusEl = doc.getElementById("upstream-status");
  const emptyEl = doc.getElementById("upstream-empty");

  const summaryParts = [];
  if (counts.released) summaryParts.push(`${counts.released} released`);
  if (counts.merged) summaryParts.push(`${counts.merged} merged`);
  if (counts.open) summaryParts.push(`${counts.open} open`);
  if (statusEl) {
    statusEl.textContent = counts.total
      ? `${counts.total} upstream ${counts.total === 1 ? "PR" : "PRs"} tracked (${summaryParts.join(", ")}).`
      : "No upstream PRs listed yet.";
  }

  const rows = entries.map((entry) => {
    const pkgLink = el(doc, "a", {
      href: `../p/${encodeURIComponent(canonicalName(entry.package))}/`,
      text: entry.package,
    });
    const repoLink = el(doc, "a", {
      class: "upstream-repo",
      href: `https://github.com/${entry.repo}`,
      rel: "noopener noreferrer",
      text: entry.repo,
    });
    const pkgCell = el(doc, "td", { class: "pkg" }, pkgLink, repoLink);

    const badge = el(doc, "span", {
      class: `state-pill state-${entry.state}`,
      text: STATE_LABEL[entry.state],
    });
    const detailText = entry.release
      ? `v${entry.release}${entry.merged ? ` (merged ${entry.merged})` : ""}`
      : entry.merged
        ? `merged ${entry.merged}`
        : "not merged yet";
    const statusCell = el(
      doc,
      "td",
      { class: "state-cell" },
      badge,
      el(doc, "span", { class: "state-meta", text: detailText }),
    );

    const platformsCell = el(
      doc,
      "td",
      { class: "platforms-cell" },
      el(
        doc,
        "ul",
        { class: "platform-tags" },
        entry.platforms.map((target) => el(doc, "li", {}, el(doc, "code", { text: target }))),
      ),
    );

    const prCell = el(
      doc,
      "td",
      { class: "pr-cell" },
      el(doc, "a", {
        href: entry.pr,
        rel: "noopener noreferrer",
        text: formatPrLabel(entry.pr, entry.repo),
      }),
    );

    return el(doc, "tr", { "data-state": entry.state }, pkgCell, statusCell, platformsCell, prCell);
  });

  body.replaceChildren(...rows);
  if (emptyEl) emptyEl.hidden = entries.length > 0;
  return entries;
}

async function init() {
  const statusEl = document.getElementById("upstream-status");
  try {
    const response = await fetch(new URL("../data/upstream.json", location.href));
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    renderUpstream(document, data);
  } catch (err) {
    if (statusEl) {
      statusEl.textContent = `Could not load upstream scoreboard (${err instanceof Error ? err.message : String(err)}).`;
      statusEl.classList.add("error");
    }
  }
}

if (typeof document !== "undefined" && typeof fetch === "function") {
  init();
}
