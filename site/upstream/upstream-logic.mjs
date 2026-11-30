// Pure helpers for the upstream wheels scoreboard (site/upstream/). Nothing here touches the DOM or network.

export const VALID_STATES = ["released", "merged", "open"];
const STATE_ORDER = { released: 0, merged: 1, open: 2 };
const REPO_RE = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;
const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);

export function canonicalName(name) {
  return String(name).trim().toLowerCase().replace(/[-_.]+/g, "-");
}

export function validatePrUrl(raw) {
  if (typeof raw !== "string" || !raw.trim()) return null;
  let parsed;
  try {
    parsed = new URL(raw);
  } catch {
    return null;
  }
  if (parsed.protocol !== "https:" || parsed.hostname !== "github.com") return null;
  const parts = parsed.pathname.split("/").filter(Boolean);
  if (parts.length !== 4 || parts[2] !== "pull" || !/^\d+$/.test(parts[3])) return null;
  return parsed.href;
}

export function formatPrLabel(prUrl, fallbackRepo = "") {
  const valid = validatePrUrl(prUrl);
  if (!valid) return fallbackRepo;
  const parts = new URL(valid).pathname.split("/").filter(Boolean);
  return `${parts[0]}/${parts[1]}#${parts[3]}`;
}

export function validateEntry(entry, index = 0) {
  const at = `upstream entry #${index}`;
  if (!isObject(entry)) throw new TypeError(`${at}: expected an object`);
  if (typeof entry.package !== "string" || !entry.package.trim()) {
    throw new Error(`${at}: missing package name`);
  }
  if (typeof entry.repo !== "string" || !REPO_RE.test(entry.repo)) {
    throw new Error(`${at} (${entry.package}): invalid or missing repo`);
  }
  const pr = validatePrUrl(entry.pr);
  if (!pr) {
    throw new Error(`${at} (${entry.package}): invalid or missing GitHub PR URL`);
  }
  const prRepo = new URL(pr).pathname.split("/").filter(Boolean).slice(0, 2).join("/");
  if (prRepo.toLowerCase() !== entry.repo.trim().toLowerCase()) {
    throw new Error(`${at} (${entry.package}): PR URL is not in ${entry.repo}`);
  }
  if (!Array.isArray(entry.platforms) || entry.platforms.length === 0 || entry.platforms.some((p) => typeof p !== "string" || !p.trim())) {
    throw new Error(`${at} (${entry.package}): platforms must be a non-empty array of strings`);
  }
  if (typeof entry.state !== "string" || !Object.hasOwn(STATE_ORDER, entry.state)) {
    throw new Error(`${at} (${entry.package}): unknown state ${String(entry.state)}`);
  }
  const merged = entry.merged ?? null;
  const release = entry.release ?? null;
  if (merged !== null && (typeof merged !== "string" || !DATE_RE.test(merged))) {
    throw new Error(`${at} (${entry.package}): merged must be null or YYYY-MM-DD`);
  }
  if (release !== null && (typeof release !== "string" || !release.trim())) {
    throw new Error(`${at} (${entry.package}): release must be null or a non-empty string`);
  }
  if ((entry.state === "merged" || entry.state === "released") && !merged) {
    throw new Error(`${at} (${entry.package}): state ${entry.state} requires a merged date`);
  }
  if (entry.state === "released" && !release) {
    throw new Error(`${at} (${entry.package}): state released requires a release version`);
  }
  return {
    package: entry.package.trim(),
    repo: entry.repo.trim(),
    pr,
    platforms: entry.platforms.map((p) => p.trim()),
    state: entry.state,
    merged,
    release: release ? release.trim() : null,
  };
}

export function sortUpstreamEntries(entries) {
  return [...entries].sort((a, b) => {
    const rankDiff = STATE_ORDER[a.state] - STATE_ORDER[b.state];
    if (rankDiff !== 0) return rankDiff;
    if (a.merged && b.merged && a.merged !== b.merged) return b.merged.localeCompare(a.merged);
    return a.package.localeCompare(b.package);
  });
}

export function parseUpstreamData(raw) {
  const list = Array.isArray(raw) ? raw : isObject(raw) && Array.isArray(raw.entries) ? raw.entries : null;
  if (!list) throw new Error("upstream data must be an array or an object with an entries array");
  const validated = list.map((entry, idx) => validateEntry(entry, idx));
  return sortUpstreamEntries(validated);
}

export function summarizeEntries(entries) {
  const counts = { total: entries.length, released: 0, merged: 0, open: 0 };
  for (const entry of entries) counts[entry.state] += 1;
  return counts;
}
