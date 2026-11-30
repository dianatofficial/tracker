"""Rank wheelgap build-lab candidates for upstream wheel PRs, marking inactive or already-claimed ones as blocked.

    python3 scripts/upstream_shortlist.py [--builds data/builds.json] [--coverage data/coverage.json] \\
        [--out upstream-shortlist.json] [--limit 30]

Network calls (PyPI project JSON and GitHub API searches) go through a single `fetch` function with a timeout and
read `GITHUB_TOKEN` (or `GH_TOKEN`) from the environment for `api.github.com`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

if __package__:  # imported as scripts.upstream_shortlist (tests)
    from . import build_upstream_fixes
else:
    import build_upstream_fixes

SCHEMA = 1
TIMEOUT = 20.0
MAX_RESPONSE_BYTES = 4_000_000
INACTIVE_DAYS = 183  # ~6 months
USER_AGENT = "wheelgap-tracker-shortlist (https://github.com/wheelgap/tracker)"
API = "https://api.github.com"

TARGET_TERMS: dict[str, tuple[str, ...]] = {
    "win-arm64": ("win_arm64", '"Windows ARM"', "windows-11-arm"),
    "musl": ("musllinux",),
    "freethreaded": ('"free-threaded"', "freethreaded", "3.14t", "3.15t"),
    "3.15": ('"3.15"',),
}

FetchFn = Callable[[str], tuple[int, str]]


def default_fetch(
    url: str,
    *,
    token: str | None = None,
    timeout: float = TIMEOUT,
    opener: Callable[..., Any] = urllib.request.urlopen,
) -> tuple[int, str]:
    """GET `url` returning (http_status, body_text). Sends bearer token to api.github.com only."""
    tok = token if token is not None else (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    send_token = url.startswith(API + "/") and bool(tok)
    if send_token:
        headers["X-GitHub-Api-Version"] = "2022-11-28"
    req = urllib.request.Request(url, headers=headers)
    if send_token:
        # Unredirected, so a redirect to another host never carries the token.
        req.add_unredirected_header("Authorization", f"Bearer {tok}")
    if opener is urllib.request.urlopen and url.startswith(API + "/search/"):
        # Search allows 30 requests a minute with a token and 10 without one.
        time.sleep(2.1 if send_token else 6.1)
    for attempt in range(3):
        try:
            with opener(req, timeout=timeout) as resp:
                raw = resp.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise OSError(f"{url}: response exceeded {MAX_RESPONSE_BYTES} bytes")
            return 200, raw.decode("utf-8", errors="replace")
        except urllib.error.HTTPError as err:
            if err.code in (404, 422):
                return err.code, ""
            if err.code in (403, 429) and attempt < 2:
                time.sleep(_retry_delay(err.headers, attempt))
                continue
            raise OSError(f"{url}: HTTP {err.code}") from err
    raise OSError(f"{url}: retries exhausted")


def _retry_delay(headers: Any, attempt: int) -> float:
    """Seconds to wait before retrying a 403/429: Retry-After, else until x-ratelimit-reset (capped), else a backoff."""
    retry_after = (headers.get("Retry-After") or "") if headers else ""
    if retry_after.isdigit():
        return min(65, int(retry_after))
    reset = (headers.get("x-ratelimit-reset") or "") if headers else ""
    if reset.isdigit():
        return max(1.0, min(65.0, int(reset) - time.time() + 1))
    return 15.0 * (attempt + 1)


def search_terms_for_target(target: str) -> tuple[str, ...]:
    """Return GitHub issue/PR search terms matching the platform/Python of a build target (e.g. '3.14 win-arm64')."""
    parts = target.split()
    python_ver = parts[0] if parts else ""
    platform = parts[1] if len(parts) > 1 else ""
    terms: list[str] = []
    if platform == "win-arm64":
        terms.extend(TARGET_TERMS["win-arm64"])
    elif platform.startswith("musl-"):
        terms.extend(TARGET_TERMS["musl"])
    if python_ver.endswith("t"):
        terms.extend(TARGET_TERMS["freethreaded"])
    elif python_ver == "3.15":
        terms.extend(TARGET_TERMS["3.15"])
    if not terms and platform:
        terms.append(platform)
    return tuple(dict.fromkeys(terms))


def _github_repo_from_pypi(pypi_doc: dict) -> str | None:
    info = pypi_doc.get("info") if isinstance(pypi_doc, dict) else None
    if not isinstance(info, dict):
        return None
    repo, _found = build_upstream_fixes.pick_repo(info)
    return repo  # None when PyPI names no GitHub repo or several different ones: don't guess


def collect_clean_candidates(builds: dict, coverage: dict) -> list[dict]:
    """Return non-pure-Python packages that built cleanly in data/builds.json whose latest release lacks a wheel."""
    targets = coverage.get("targets") or []
    target_idx = {t["label"]: i for i, t in enumerate(targets) if isinstance(t, dict) and "label" in t}
    by_name: dict[str, dict] = {}
    for pkg in coverage.get("packages") or []:
        if isinstance(pkg, dict) and isinstance(pkg.get("name"), str):
            by_name[build_upstream_fixes.canonical(pkg["name"])] = pkg

    # Keep the latest clean build per (canonical package, target).
    best: dict[tuple[str, str], dict] = {}
    for row in builds.get("results") or []:
        if not isinstance(row, dict):
            continue
        if row.get("outcome") != "built" or row.get("import") != "ok":
            continue
        name = row.get("name")
        target = row.get("target")
        if not isinstance(name, str) or not isinstance(target, str):
            continue
        python_ver = target.split()[0] if target.split() else ""
        if python_ver.endswith("t") and row.get("gil") != "kept-off":
            continue

        key = build_upstream_fixes.canonical(name)
        pkg = by_name.get(key)
        if not pkg or pkg.get("pure") is True:
            continue
        idx = target_idx.get(target)
        results = pkg.get("results") or []
        if idx is None or idx >= len(results) or results[idx] == "wheel":
            continue

        prev = best.get((key, target))
        date = str(row.get("date") or "")
        if prev is None or date > prev["build_date"]:
            best[(key, target)] = {
                "rank": pkg.get("rank") if isinstance(pkg.get("rank"), int) else 1_000_000,
                "name": pkg["name"],
                "version": str(pkg.get("version") or row.get("version") or ""),
                "target": target,
                "target_status": results[idx],
                "build_date": date,
            }

    return sorted(best.values(), key=lambda c: (c["rank"], c["name"], c["target"]))


def _parse_iso_date(text: str | None) -> dt.date | None:
    if not text or not isinstance(text, str):
        return None
    m = re.match(r"(\d{4}-\d{2}-\d{2})", text)
    if not m:
        return None
    try:
        return dt.date.fromisoformat(m.group(1))
    except ValueError:
        return None


def evaluate_candidate(
    candidate: dict,
    *,
    fetch: FetchFn,
    today: dt.date,
    pypi_cache: dict[str, str | None],
    merged_cache: dict[str, str | None],
    existing_cache: dict[tuple[str, tuple[str, ...]], list[dict] | None],
    pypi_errors: dict[str, str] | None = None,
) -> dict:
    """Enrich a candidate with GitHub repo metadata, last merged PR date, existing issues/PRs, and block reason."""
    name = candidate["name"]
    canon = build_upstream_fixes.canonical(name)
    if pypi_errors is None:
        pypi_errors = {}

    if canon not in pypi_cache:
        version = str(candidate.get("version") or "").strip()
        pypi_url = (
            f"https://pypi.org/pypi/{urllib.parse.quote(name)}/{urllib.parse.quote(version)}/json"
            if version
            else f"https://pypi.org/pypi/{urllib.parse.quote(name)}/json"
        )
        status, body = fetch(pypi_url)
        if status != 200 or not body:
            pypi_cache[canon] = None
            pypi_errors[canon] = f"PyPI lookup failed (HTTP {status})"
        else:
            pypi_cache[canon] = _github_repo_from_pypi(json.loads(body))
    repo = pypi_cache[canon]

    if not repo:
        return {
            **candidate,
            "repo": None,
            "last_merged_pr": None,
            "existing": [],
            "blocked": True,
            "reason": pypi_errors.get(canon) or "no single GitHub repo linked on PyPI",
        }

    if repo not in merged_cache:
        status, body = fetch(
            f"{API}/repos/{repo}/pulls?state=closed&sort=updated&direction=desc&per_page=100"
        )
        if status != 200 or not body:
            merged_cache[repo] = f"error: HTTP {status}"
        else:
            merged_dates = [
                parsed
                for pr in json.loads(body)
                if (parsed := _parse_iso_date(pr.get("merged_at"))) is not None
            ]
            merged_cache[repo] = max(merged_dates).isoformat() if merged_dates else None
    last_merged = merged_cache[repo]
    merged_error = last_merged[len("error: "):] if last_merged and last_merged.startswith("error: ") else None
    if merged_error:
        last_merged = None

    terms = search_terms_for_target(candidate["target"])
    cache_key = (repo, terms)
    if cache_key not in existing_cache:
        seen_nums: set[int] = set()
        found: list[dict] | None = []
        # GitHub search rejects queries with more than 5 OR operators (422), so query in chunks of <= 5 terms.
        for start in range(0, len(terms), 5):
            chunk = terms[start : start + 5]
            query = f"repo:{repo} is:open ({' OR '.join(chunk)})"
            q = urllib.parse.quote(query, safe="")
            status, body = fetch(f"{API}/search/issues?q={q}&per_page=5")
            if status != 200 or not body:
                found = None  # couldn't search, so an existing PR can't be ruled out
                break
            for item in json.loads(body).get("items") or []:
                num = item.get("number")
                if num in seen_nums:
                    continue
                if isinstance(num, int):
                    seen_nums.add(num)
                found.append(
                    {
                        "number": num,
                        "kind": "pr" if "pull_request" in item else "issue",
                        "title": item.get("title"),
                        "url": item.get("html_url"),
                    }
                )
        existing_cache[cache_key] = found
    existing = existing_cache[cache_key]

    reasons: list[str] = []
    merged_date = _parse_iso_date(last_merged)
    if merged_error:
        reasons.append(f"couldn't read recent PRs ({merged_error})")
    elif merged_date is None:
        reasons.append("no merged PR among the 100 most recently updated closed PRs")
    elif (today - merged_date).days > INACTIVE_DAYS:
        reasons.append(f"inactive more than 6 months (last merged PR {last_merged})")

    if existing is None:
        reasons.append("couldn't search for an existing issue or PR")
        existing = []
    elif existing:
        prs = [e for e in existing if e["kind"] == "pr"]
        hit = prs[0] if prs else existing[0]
        label = "PR" if hit["kind"] == "pr" else "issue"
        reasons.append(f"existing {label} #{hit['number']}: {hit['title']}")

    return {
        **candidate,
        "repo": repo,
        "last_merged_pr": last_merged,
        "existing": existing,
        "blocked": bool(reasons),
        "reason": "; ".join(reasons) if reasons else None,
    }


def build_shortlist(
    builds: dict,
    coverage: dict,
    *,
    fetch: FetchFn | None = None,
    limit: int | None = None,
    today: dt.date | None = None,
) -> dict:
    """Rank clean build-lab candidates and mark blocked ones."""
    fetch_fn = fetch or default_fetch
    ref_day = today or dt.datetime.now(dt.UTC).date()
    raw_candidates = collect_clean_candidates(builds, coverage)
    if limit is not None:
        raw_candidates = raw_candidates[:limit]

    pypi_cache: dict[str, str | None] = {}
    merged_cache: dict[str, str | None] = {}
    existing_cache: dict[tuple[str, tuple[str, ...]], list[dict] | None] = {}
    pypi_errors: dict[str, str] = {}

    enriched = []
    for cand in raw_candidates:
        try:
            enriched.append(
                evaluate_candidate(
                    cand,
                    fetch=fetch_fn,
                    today=ref_day,
                    pypi_cache=pypi_cache,
                    merged_cache=merged_cache,
                    existing_cache=existing_cache,
                    pypi_errors=pypi_errors,
                )
            )
        except (OSError, ValueError) as err:  # json.JSONDecodeError is a ValueError
            enriched.append(
                {**cand, "repo": None, "last_merged_pr": None, "existing": [], "blocked": True,
                 "reason": f"couldn't check: {err}"}
            )
    return {
        "schema": SCHEMA,
        "generated": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "count": len(enriched),
        "ready_count": sum(1 for c in enriched if not c["blocked"]),
        "candidates": enriched,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--builds", type=Path, default=Path("data/builds.json"))
    parser.add_argument("--coverage", type=Path, default=Path("data/coverage.json"))
    parser.add_argument("--out", type=Path, default=Path("upstream-shortlist.json"))
    parser.add_argument("--limit", type=int, default=40)
    args = parser.parse_args(argv)

    builds = json.loads(args.builds.read_text(encoding="utf-8"))
    coverage = json.loads(args.coverage.read_text(encoding="utf-8"))
    shortlist = build_shortlist(builds, coverage, limit=args.limit)
    build_upstream_fixes.write_atomic(args.out, json.dumps(shortlist, indent=1) + "\n")

    unblocked = [c for c in shortlist["candidates"] if not c["blocked"]]
    print(
        f"Evaluated {shortlist['count']} candidates -> {shortlist['ready_count']} ready "
        f"(wrote {args.out})"
    )
    for item in unblocked[:10]:
        print(
            f"  #{item['rank']} {item['name']} ({item['target']}) -> {item['repo']} "
            f"[last PR: {item['last_merged_pr']}]"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
