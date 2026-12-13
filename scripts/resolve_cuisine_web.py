# /// script
# requires-python = ">=3.10"
# dependencies = ["duckdb", "requests", "typesafe-sdk", "websockets>=13"]
# ///
"""Resolve ambiguous venue cuisine with a web search + a Jev judgment.

Input is the review inventory from ``find_ambiguous_cuisine.py``. For each
selected venue we build a web query from the name/address, fetch a handful of
results via a search provider (Firecrawl, SearchApi's DuckDuckGo Light engine,
or ``browser_ddg``: DuckDuckGo's HTML page in a local Chrome over CDP, keyless),
and ask Jev (TypeSafe System One) one batched set of questions: are any results
about this venue, which is best, is it a food/drink venue, and which broad
family / specific cuisine does the evidence support.

Low-confidence rows can get a targeted page scrape (``--scrape-low``) from
Firecrawl (``--scrape-backend firecrawl``, ~1 credit) or the same local Chrome
(``--scrape-backend browser``, free). See ``cdp_browser.py`` for the Chrome
setup.

Code owns: row selection, query construction, provider throttling/retrying and
caching, answer parsing, comparison with the current cuisine, and routing to a
recommendation (confirm / change / backfill / unknown / no_evidence).

Everything is cached: search results by (provider, query, limit, scrape/locale)
in ``data/firecrawl_cache.json`` and Jev answers by (state, questions, model) in
``data/jev_cuisine_cache.json``, so re-runs never re-spend credits.

Run:
  uv run scripts/resolve_cuisine_web.py --dry-run --limit 5
  uv run scripts/resolve_cuisine_web.py --name "Punk Cake" --limit 1 --no-scrape
  uv run scripts/resolve_cuisine_web.py --limit 200 --workers 3 --rpm 8
  uv run scripts/resolve_cuisine_web.py --provider searchapi_ddg --limit 5
  # keyless search + scrape through Chrome on :9222 (only TYPESAFE_API_KEY)
  uv run scripts/resolve_cuisine_web.py --provider browser_ddg --no-fallback \
      --scrape-low --scrape-backend browser --limit 20

Needs FIRECRAWL_API_KEY (default ``--provider firecrawl``) or
SEARCHAPI_API_KEY (``--provider searchapi_ddg``) — or neither with
``browser_ddg`` + a Chrome on ``--cdp`` — plus TYPESAFE_API_KEY in .env (or the
environment).
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).parent))
from cdp_browser import CDPBrowser, CDPError, SearchChallenge  # noqa: E402
from confirm_matches_jev import Cache, load_env  # noqa: E402


FIRECRAWL_URL = "https://api.firecrawl.dev/v2/search"
FIRECRAWL_SCRAPE_URL = "https://api.firecrawl.dev/v2/scrape"
FIRECRAWL_LOCATION = "London, England, United Kingdom"
SEARCHAPI_URL = "https://www.searchapi.io/api/v1/search"

# ---------------------------------------------------------------------------
# Single-flight fetch locks
# ---------------------------------------------------------------------------
# Concurrent workers can both miss the same query cache entry and both hit the
# network (the "Booking Office 1869" double-fetch). Each cache key gets its own
# lock so only the first worker fetches; the rest wait, then read the cache.
_FETCH_LOCKS: dict[str, threading.Lock] = {}
_FETCH_LOCKS_GUARD = threading.Lock()


def _lock_for(key: str) -> threading.Lock:
    """Return the per-cache-key fetch lock, creating it on first use."""
    with _FETCH_LOCKS_GUARD:
        lock = _FETCH_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _FETCH_LOCKS[key] = lock
        return lock


# A failed first live scrape (HTTP 400/404) means the endpoint/contract is
# wrong; disable scraping for the rest of the run so we never burn credits.
_SCRAPE_GATE_LOCK = threading.Lock()
_SCRAPE_GATE: dict[str, bool | str] = {
    "live_seen": False, "disabled": False, "error": ""}


def scrape_disabled() -> tuple[bool, str]:
    with _SCRAPE_GATE_LOCK:
        return bool(_SCRAPE_GATE["disabled"]), str(_SCRAPE_GATE["error"])


# ---------------------------------------------------------------------------
# Local Chrome over CDP (browser_ddg search + browser scrape)
# ---------------------------------------------------------------------------
# One shared tab (CDPBrowser serialises calls). Searches additionally hold
# _BROWSER_SEARCH_LOCK so a block-pause stalls every worker's searches, not
# just one. DuckDuckGo answers zero-result queries with its anomaly page, so a
# single challenge is treated as "no results"; a run of them triggers a canary
# query, and only a challenged canary (after one pause) disables the provider.
DDG_CANARY_QUERY = "restaurants in London"
_BROWSER: CDPBrowser | None = None
_BROWSER_INIT_LOCK = threading.Lock()
_BROWSER_SEARCH_LOCK = threading.Lock()
_BROWSER_GATE: dict[str, int | bool | str] = {
    "challenges": 0, "disabled": False, "error": ""}


def get_browser(endpoint: str) -> CDPBrowser:
    """Connect lazily (first use) to the Chrome at ``endpoint``; raise CDPError."""
    global _BROWSER
    with _BROWSER_INIT_LOCK:
        if _BROWSER is None:
            _BROWSER = CDPBrowser(endpoint)
        return _BROWSER


def close_browser() -> None:
    global _BROWSER
    with _BROWSER_INIT_LOCK:
        if _BROWSER is not None:
            _BROWSER.close()
            _BROWSER = None


def _ddg_canary_ok(browser: CDPBrowser, args, limiter: RateLimiter) -> bool:
    limiter.acquire()
    try:
        return bool(browser.search_ddg(DDG_CANARY_QUERY, 1, args.locale))
    except CDPError:
        return False


def browser_search(query: str, args, limiter: RateLimiter) -> tuple[list[dict], int, str]:
    """DuckDuckGo HTML via local Chrome, behind the challenge gate.

    Returns ``(results, 0, error)``. Errors (challenge, CDP failure, gate
    closed) are returned, never raised, so ``fetch_results`` leaves them
    uncached and the row is flagged for review.
    """
    with _BROWSER_SEARCH_LOCK:
        if _BROWSER_GATE["disabled"]:
            return [], 0, f"browser search disabled: {_BROWSER_GATE['error']}"
        try:
            browser = get_browser(args.cdp)
        except CDPError as exc:
            _BROWSER_GATE.update(disabled=True, error=str(exc)[:200])
            return [], 0, f"browser unavailable: {exc}"
        last_err = ""
        for attempt in range(2):
            limiter.acquire()
            try:
                results = browser.search_ddg(query, args.results_limit, args.locale)
            except SearchChallenge:
                _BROWSER_GATE["challenges"] = int(_BROWSER_GATE["challenges"]) + 1
                if int(_BROWSER_GATE["challenges"]) < args.browser_max_challenges:
                    return [], 0, "ddg challenge (likely zero results)"
                if _ddg_canary_ok(browser, args, limiter):
                    _BROWSER_GATE["challenges"] = 0
                    return [], 0, "ddg challenge (zero results; canary ok)"
                print(f"  DuckDuckGo is challenging every query; pausing "
                      f"{args.browser_block_wait:.0f}s before one retry")
                time.sleep(args.browser_block_wait)
                if _ddg_canary_ok(browser, args, limiter):
                    _BROWSER_GATE["challenges"] = 0
                    continue  # unblocked: retry this query once
                _BROWSER_GATE.update(
                    disabled=True,
                    error="DuckDuckGo still challenging after pause (rate-limited)")
                print("  browser_ddg disabled for the rest of this run "
                      "(re-run later with --skip-existing)")
                return [], 0, f"browser search disabled: {_BROWSER_GATE['error']}"
            except CDPError as exc:
                last_err = f"browser error: {exc}"
                if attempt == 0:
                    time.sleep(2)
                    continue
                return [], 0, last_err[:300]
            _BROWSER_GATE["challenges"] = 0
            return results, 0, ""
        return [], 0, (last_err or "browser search failed")[:300]


def browser_scrape(url: str, endpoint: str, cache: Cache) -> tuple[str, int, str, bool]:
    """Page text via local Chrome. Returns ``(text, credits=0, error, cached)``.

    Cached under the ``browser_scrape`` model (``{"url": url}``) in the scrape
    cache, storing up to ``cdp_browser.TEXT_CACHE_CHARS``; callers truncate.
    """
    skey = cache.key({"url": url}, {}, "browser_scrape")
    with _lock_for(skey):
        cached = cache.get(skey)
        if cached is not None:
            return str(cached.get("markdown") or ""), 0, "", True
        try:
            text, final_url = get_browser(endpoint).page_text(url)
        except CDPError as exc:
            return "", 0, f"browser scrape: {exc}"[:300], False
        cache.put(skey, {"markdown": text, "final_url": final_url, "creditsUsed": 0})
        return text, 0, "", False

# The 13 broad families and 108 specifics used by the venue CSV. Read live from
# the venue export when available (see load_taxonomy); these are fallbacks.
FAMILIES_FALLBACK = [
    "african_caribbean", "british_irish", "cafe_dessert", "chicken_burgers",
    "east_asian", "european_other", "indian_south_asian", "italian",
    "latin_american", "mediterranean", "other", "southeast_asian",
    "turkish_middle_eastern",
]

# One-line glosses so the Choice descriptions are unambiguous. Self-describing
# keys still get a short gloss.
FAMILY_GLOSS = {
    "african_caribbean": "African and Caribbean cuisines (Nigerian, Somali, Ethiopian, Jamaican, etc.).",
    "british_irish": "British and Irish food (pub grub, fish & chips, gastropub, pie, Sunday roast).",
    "cafe_dessert": "Cafes/coffee/tea, bakeries, patisseries, desserts, ice cream, cake.",
    "chicken_burgers": "Fried chicken shops and burger outlets.",
    "east_asian": "Chinese, Japanese, Korean, Taiwanese and other East Asian cuisines.",
    "european_other": "European cuisines without a more specific family here (French, German, Greek, Polish, European).",
    "indian_south_asian": "Indian, Pakistani, Bangladeshi, Sri Lankan and Nepalese cuisines.",
    "italian": "Italian food: pizza, pasta, Italian restaurants.",
    "latin_american": "Latin American cuisines (Mexican, Brazilian, Colombian, Peruvian, Cuban).",
    "mediterranean": "Mediterranean food (falafel, shawarma, Greek, Moroccan, Middle Eastern, tapas).",
    "other": "Generic/uncategorised (deli, sandwich, snack, street food, hot dog, diner, international).",
    "southeast_asian": "Thai, Vietnamese, Malaysian, Indonesian, Filipino and Singaporean cuisines.",
    "turkish_middle_eastern": "Turkish, Lebanese, Persian, Israeli, Arabic and Middle Eastern cuisines.",
}

OUT_COLUMNS = [
    "name", "chain", "provider", "provider_used", "fallback_triggered",
    "fallback_status", "scrape_status", "scrape_error",
    "fallback_skipped", "address", "postcode",
    "borough_tag", "street",
    "current_family", "current_specific", "cuisine_source", "fsq_place_id",
    "query", "n_results", "firecrawl_error",
    "first_provider", "first_family", "first_specific", "first_specific_conf",
    "first_relevance",
    "jev_results_relevant", "jev_best_result", "jev_best_result_url",
    "jev_is_food_venue", "jev_cuisine_family", "jev_cuisine_family_conf",
    "jev_cuisine_specific", "jev_cuisine_specific_conf",
    "current_matches_jev", "recommendation", "needs_review",
    "venue_format", "venue_format_conf", "format_needs_review", "is_permanent",
    "top_titles",
]


class RateLimiter:
    """Reserve evenly spaced request slots; safe across worker threads."""

    def __init__(self, rpm: float):
        self.interval = 60.0 / rpm if rpm and rpm > 0 else 0.0
        self._next_slot = 0.0
        self._lock = threading.Lock()

    def acquire(self) -> None:
        if self.interval <= 0:
            return
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._next_slot)
            self._next_slot = slot + self.interval
        delay = slot - now
        if delay > 0:
            time.sleep(delay)


def load_taxonomy(venues_path: Path) -> tuple[list[str], list[str]]:
    """Distinct non-empty family / specific values, from the venue export."""
    if not venues_path.exists():
        return list(FAMILIES_FALLBACK), []
    families: set[str] = set()
    specifics: set[str] = set()
    with venues_path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            fam = (row.get("family") or "").strip()
            spec = (row.get("specific") or "").strip()
            if fam:
                families.add(fam)
            if spec:
                specifics.add(spec)
    return sorted(families), sorted(specifics)


def build_query(row: dict) -> str:
    """`<name> <address> <postcode> [street borough London]`, trimmed to 500.

    Never wrap the name in double quotes (project rule): exact-phrase search
    returns nothing for messy FHRS names such as ``GAILS'S BAKERY/KINGS CROSS``
    (DuckDuckGo then serves its anomaly page), while the plain words find the
    venue; the Jev judge scores relevance anyway. Any quotes already inside a
    name are dropped for the same reason.

    Without an address or postcode there is nothing to anchor the search, so
    just widen the name with the borough (if known) and ``London``. A postcode
    but no address is enough to disambiguate on its own.
    """
    name = " ".join((row.get("name") or "").replace('"', " ").split())
    parts = [name]
    addr = (row.get("address") or "").strip() or (row.get("fsq_address") or "").strip()
    postcode = (row.get("postcode") or "").strip() or (row.get("fsq_postcode") or "").strip()
    borough = (row.get("borough_tag") or "").strip().replace("_", " ")
    if not addr and not postcode:
        # No address to search on: append the borough (if known) and London.
        # The street alone is too narrow/ambiguous, so leave it out.
        if borough:
            parts.append(borough)
        parts.append("London")
        return " ".join(p for p in parts if p)[:500]
    if not addr and postcode:
        # A postcode is a strong enough anchor; keep the query tight.
        parts.append(postcode)
        parts.append("London")
        return " ".join(p for p in parts if p)[:500]
    parts.append(addr)
    if postcode:
        parts.append(postcode)
    thin = len(addr) < 12
    if thin:
        street = (row.get("street") or "").strip()
        if street:
            parts.append(street)
        if borough:
            parts.append(borough)
        parts.append("London")
    query = " ".join(p for p in parts if p)
    return query[:500]


def _firecrawl_body(query: str, results_limit: int, scrape: bool) -> dict:
    body = {
        "query": query,
        "limit": results_limit,
        "country": "UK",
        "location": FIRECRAWL_LOCATION,
        "highlights": True,
    }
    if scrape:
        body["scrapeOptions"] = {
            "formats": ["markdown"],
            "onlyMainContent": True,
        }
    return body


def _parse_firecrawl(payload: dict, results_limit: int) -> tuple[list[dict], int]:
    data = payload.get("data") or {}
    web = data.get("web") if isinstance(data, dict) else data
    web = web or []
    results = []
    for item in web[:results_limit]:
        md = item.get("markdown") or ""
        highlights = item.get("highlights") or []
        if isinstance(highlights, list):
            highlights = " ".join(str(h) for h in highlights if h)
        else:
            highlights = str(highlights)
        description = (item.get("description") or "").strip()
        snippet = description or highlights
        results.append({
            "title": (item.get("title") or "").strip(),
            "url": (item.get("url") or "").strip(),
            "description": description,
            "snippet": snippet[:1000],
            "markdown": md[:2000] if md else "",
        })
    try:
        credits = int(payload.get("creditsUsed") or 0)
    except (TypeError, ValueError):
        credits = 0
    return results, credits


def firecrawl_search(query: str, results_limit: int, scrape: bool, api_key: str,
                     limiter: RateLimiter) -> tuple[list[dict], int, str]:
    """POST to Firecrawl; retry once on 429/5xx. Returns (results, credits, error)."""
    body = _firecrawl_body(query, results_limit, scrape)
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    last_err = ""
    for attempt in range(2):
        limiter.acquire()
        try:
            resp = requests.post(FIRECRAWL_URL, headers=headers, json=body, timeout=60)
        except requests.RequestException as exc:
            last_err = f"request error: {exc}"
            if attempt == 0:
                time.sleep(2 ** attempt)
                continue
            return [], 0, last_err
        if resp.status_code == 200:
            try:
                payload = resp.json()
            except ValueError:
                return [], 0, f"HTTP 200 non-JSON: {resp.text[:300]}"
            if payload.get("success") is False:
                return [], 0, f"success=false: {json.dumps(payload)[:300]}"
            results, credits = _parse_firecrawl(payload, results_limit)
            return results, credits, ""
        if resp.status_code == 429 or resp.status_code >= 500:
            last_err = f"HTTP {resp.status_code}: {resp.text[:300]}"
            if attempt == 0:
                time.sleep(2 ** attempt)
                continue
            return [], 0, last_err
        return [], 0, f"HTTP {resp.status_code}: {resp.text[:300]}"
    return [], 0, last_err or "unknown Firecrawl error"


def firecrawl_scrape(url: str, api_key: str, limiter: RateLimiter,
                     cache: Cache) -> tuple[str, int, str]:
    """Scrape one page to markdown via ``POST /v2/scrape``.

    Returns ``(markdown, credits, error)`` with ``credits == 1`` on a live
    success and ``0`` on a cache hit. The cache key is ``{"url": url}`` under
    the ``firecrawl_scrape`` model, storing ``{"markdown", "creditsUsed": 1}``.
    A first live request that returns 400/404 disables scraping for the rest of
    the run so a wrong contract never burns credits.
    """
    skey = cache.key({"url": url}, {}, "firecrawl_scrape")
    with _lock_for(skey):
        cached = cache.get(skey)
        if cached is not None:
            return str(cached.get("markdown") or ""), 0, ""
        body = {"url": url, "formats": ["markdown"], "onlyMainContent": True}
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        with _SCRAPE_GATE_LOCK:
            if _SCRAPE_GATE["disabled"]:
                return "", 0, f"scrape disabled: {_SCRAPE_GATE['error']}"
            last_err = ""
            for attempt in range(2):
                limiter.acquire()
                try:
                    resp = requests.post(FIRECRAWL_SCRAPE_URL, headers=headers,
                                         json=body, timeout=60)
                except requests.RequestException as exc:
                    last_err = f"request error: {exc}"
                    if attempt == 0:
                        time.sleep(2 ** attempt)
                        continue
                    return "", 0, last_err
                first_live = not _SCRAPE_GATE["live_seen"]
                _SCRAPE_GATE["live_seen"] = True
                if resp.status_code in (400, 404):
                    last_err = f"HTTP {resp.status_code}: {resp.text[:300]}"
                    if first_live:
                        _SCRAPE_GATE["disabled"] = True
                        _SCRAPE_GATE["error"] = last_err
                        print(f"  scrape disabled for this run: {last_err}")
                    return "", 0, last_err
                if resp.status_code == 200:
                    try:
                        payload = resp.json()
                    except ValueError:
                        return "", 0, f"HTTP 200 non-JSON: {resp.text[:300]}"
                    if payload.get("success") is False:
                        return "", 0, f"success=false: {json.dumps(payload)[:300]}"
                    data = payload.get("data") or {}
                    markdown = (data.get("markdown") or "") if isinstance(data, dict) else ""
                    cache.put(skey, {"markdown": markdown, "creditsUsed": 1})
                    return markdown, 1, ""
                if resp.status_code == 429 or resp.status_code >= 500:
                    last_err = f"HTTP {resp.status_code}: {resp.text[:300]}"
                    if attempt == 0:
                        time.sleep(2 ** attempt)
                        continue
                    return "", 0, last_err
                return "", 0, f"HTTP {resp.status_code}: {resp.text[:300]}"
            return "", 0, last_err or "unknown Firecrawl scrape error"


def _searchapi_credits(payload: dict) -> int:
    """Best-effort search credits for a SearchApi response.

    DuckDuckGo Light has no documented per-response credit field, so assume the
    Light API costs **1 credit per successful request**. If the payload ever
    exposes an obvious credit/usage count, report that instead.
    """
    for key in ("credits_used", "creditsUsed", "credits", "usage", "cost"):
        val = payload.get(key)
        if isinstance(val, (int, float)):
            return int(val)
        if isinstance(val, dict):
            for sub in ("credits_used", "creditsUsed", "credits", "total", "used"):
                sub_val = val.get(sub)
                if isinstance(sub_val, (int, float)):
                    return int(sub_val)
    return 1


def searchapi_search(query: str, results_limit: int, locale: str, api_key: str,
                     limiter: RateLimiter) -> tuple[list[dict], int, str]:
    """GET SearchApi DuckDuckGo Light; retry once on 429/5xx.

    Returns ``(results, credits, error)`` with the same internal result shape as
    ``firecrawl_search`` (``title``/``url``/``description``/``snippet``/
    ``markdown``): ``link`` -> ``url``, ``snippet`` -> ``description``, and no
    markdown (there is no scrape step on this engine).
    """
    params = {
        "engine": "duckduckgo_light",
        "q": query,
        "locale": locale,
        "api_key": api_key,
    }
    last_err = ""
    for attempt in range(2):
        limiter.acquire()
        try:
            resp = requests.get(SEARCHAPI_URL, params=params, timeout=60)
        except requests.RequestException as exc:
            last_err = f"request error: {exc}"
            if attempt == 0:
                time.sleep(2 ** attempt)
                continue
            return [], 0, last_err
        if resp.status_code == 200:
            try:
                payload = resp.json()
            except ValueError:
                return [], 0, f"HTTP 200 non-JSON: {resp.text[:300]}"
            organic = payload.get("organic_results") or []
            results = []
            for item in organic[:results_limit]:
                snippet = (item.get("snippet") or "").strip()
                results.append({
                    "title": (item.get("title") or "").strip(),
                    "url": (item.get("link") or "").strip(),
                    "description": snippet,
                    "snippet": snippet[:1000],
                    "markdown": "",
                })
            return results, _searchapi_credits(payload), ""
        if resp.status_code == 429 or resp.status_code >= 500:
            last_err = f"HTTP {resp.status_code}: {resp.text[:300]}"
            if attempt == 0:
                time.sleep(2 ** attempt)
                continue
            return [], 0, last_err
        return [], 0, f"HTTP {resp.status_code}: {resp.text[:300]}"
    return [], 0, last_err or "unknown SearchApi error"


def build_questions(results: list[dict], families: list[str], specifics: list[str]):
    from typesafe_sdk import Choice, Noul

    criteria = {}
    for i, r in enumerate(results, 1):
        criteria[f"r{i}"] = f"{r.get('title') or 'untitled'} — {r.get('url') or 'no url'}"
    criteria["none"] = "None of these results is about this venue."

    family_criteria = {}
    for fam in families:
        family_criteria[fam] = FAMILY_GLOSS.get(fam, fam.replace("_", " "))
    family_criteria["unknown"] = "The evidence is insufficient or conflicting."

    specific_criteria = {spec: spec for spec in specifics}
    specific_criteria["unknown"] = "The evidence is insufficient or conflicting."

    return {
        "results_relevant": Noul(instructions=(
            "Do any of the `web_results` describe the SAME physical food/drink "
            "venue as `venue` (same business, same or adjacent address), as "
            "opposed to a different business, a different branch, a recipe page, "
            "a news article, or a directory entry for an unrelated venue?")),
        "best_result": Choice(
            instructions=(
                "Which single web result, if any, is most clearly about "
                "`venue`? Pick `none` if none are about this venue."),
            criteria=criteria),
        "cuisine_family": Choice(
            instructions=(
                "Based on `web_results` that are actually about `venue` "
                "(ignore results about a different business or generic recipes), "
                "which broad cuisine FAMILY best describes the food served? If "
                "the evidence is insufficient or conflicting, answer `unknown`."),
            criteria=family_criteria),
        "cuisine_specific": Choice(
            instructions=(
                "Based on the same relevant evidence, which specific cuisine "
                "best describes `venue`? Answer `unknown` if the evidence is "
                "insufficient. Do not guess from the venue's current label."),
            criteria=specific_criteria),
        "is_food_venue": Noul(instructions=(
            "Is `venue` a food or drink venue (restaurant, cafe, bakery, "
            "takeaway, pub, bar) rather than a retailer/other business?")),
    }


def build_venue_format_questions(results: list[dict]):
    """A separate Jev call judging permanent spot vs temporary market pitch.

    The single axis is permanence: a permanent standalone premises OR a
    permanent unit inside an indoor/covered market hall versus a temporary
    street-market pitch, pop-up, or mobile truck/van. Truck-vs-stall is not a
    distinction the caller cares about, so all mobile/pop-up forms collapse
    into ``temporary_stall``.

    Kept apart from ``build_questions`` so the cuisine-answer cache key (state +
    question dict + model) is unchanged and previously cached cuisine judgments
    stay valid.
    """
    from typesafe_sdk import Choice, Noul

    criteria = {
        "fixed_premises": (
            "A permanent standalone restaurant/cafe/takeaway/shop with its own "
            "fixed address/building, NOT inside a market hall."),
        "permanent_market_unit": (
            "A permanent unit/shop/stall inside an indoor or covered market "
            "hall (e.g. a numbered unit or a shop within a market building "
            "such as Nags Head Covered Market, Brixton Village, a Market Halls "
            "site), trading regularly from that same spot."),
        "temporary_stall": (
            "A temporary or semi-permanent pitch/stall at a street market or "
            "street-food market (e.g. a lunch-time street market pitch, a "
            "Saturday-only market stall, a mobile truck/van or pop-up). No "
            "permanent unit/building of its own."),
        "unknown": "The evidence is insufficient or conflicting.",
    }

    return {
        "venue_format": Choice(
            instructions=(
                "Judge whether `venue` trades from a PERMANENT spot or a "
                "TEMPORARY market pitch, from `web_results` (and `venue`'s "
                "name/address/street/borough). The only axis that matters is "
                "permanence, NOT whether it is a truck/stall/unit. "
                "Distinguish `permanent_market_unit` from `temporary_stall`: a "
                "numbered unit or shop INSIDE an indoor/covered market "
                "building (\"Unit 4\", \"Unit 197\", \"Unit 3.22\", a named "
                "shop within Nags Head Covered Market / Brixton Village / a "
                "Market Halls / Seven Dials Market site) that trades regularly "
                "is permanent; a numbered PITCH (\"Pitch 31/32\"), an open-air "
                "street market, market-day/lunch-time-only trading, a pop-up, "
                "or a van/truck is temporary. A numbered *pitch* is temporary; "
                "a numbered *unit/shop inside a covered market* is permanent. "
                "Any mobile truck/van or pop-up goes to `temporary_stall` even "
                "if it trades at a market. Pick `unknown` if the evidence is "
                "insufficient or conflicting."),
            criteria=criteria),
        "is_permanent": Noul(instructions=(
            "Does the evidence indicate a permanent spot that trades regularly "
            "from the same physical location (a standalone premises OR a "
            "permanent unit inside a market hall), as opposed to a temporary "
            "market-day pitch/stall, pop-up, or mobile truck?")),
    }


def build_state(row: dict, results: list[dict], scrape: bool, results_limit: int) -> dict:
    labels = (row.get("all_labels") or "").strip()
    fsq_labels = [x.strip() for x in labels.split("|") if x.strip()] if labels else []
    venue = {
        "name": (row.get("name") or "").strip(),
        "address": (row.get("address") or "").strip(),
        "postcode": (row.get("postcode") or "").strip(),
        "street": (row.get("street") or "").strip(),
        "borough": (row.get("borough_tag") or "").strip(),
        "current_family": (row.get("current_family") or "").strip(),
        "current_specific": (row.get("current_specific") or "").strip(),
        "cuisine_source": (row.get("cuisine_source") or "").strip(),
        "fsq_labels": fsq_labels,
        "lat": row.get("lat") or "",
        "lon": row.get("lon") or "",
    }
    web_results = []
    for r in results[:results_limit]:
        entry = {
            "title": r.get("title") or "",
            "url": r.get("url") or "",
            "description": r.get("description") or r.get("snippet") or "",
        }
        if scrape and r.get("markdown"):
            entry["markdown"] = r["markdown"][:1500]
        web_results.append(entry)
    return {"venue": venue, "web_results": web_results}


def is_chain(value) -> bool:
    """Robustly parse a ``chain`` flag from the inventory/venue CSV.

    ``true``/``1``/``yes`` (case-insensitive, trimmed) are truthy; anything
    else — including blank — is false.
    """
    return str(value or "").strip().lower() in {"true", "1", "yes"}


QueueEntry = tuple[str, str, str]
QueueKey = tuple[str, str]
QueueKeys = tuple[list[QueueEntry], set[QueueKey], set[QueueKey],
                  dict[QueueKey, int], dict[QueueKey, int]]


def load_queue_keys(path: Path) -> "QueueKeys":
    """Read a priority-queue CSV into lookup keys for ``--queue``.

    Returns ``(entries, fsq_name, name_street, fsq_rank, name_street_rank)``.
    ``entries`` preserves queue order for reporting; the two sets power robust
    matching (primary ``(fsq_place_id, name)``, fallback ``(name, street)``,
    case-insensitive and stripped); the rank dicts map each key to its position
    in the queue so ``--limit`` takes the highest-priority (risk-sorted) rows.
    """
    qrows = list(csv.DictReader(path.open(encoding="utf-8")))
    entries: list[tuple[str, str, str]] = []
    fsq_name: set[tuple[str, str]] = set()
    name_street: set[tuple[str, str]] = set()
    fsq_rank: dict[tuple[str, str], int] = {}
    ns_rank: dict[tuple[str, str], int] = {}
    for i, q in enumerate(qrows):
        name = (q.get("name") or "").strip()
        street = (q.get("street") or "").strip()
        fsq = (q.get("fsq_place_id") or "").strip()
        entries.append((fsq, name, street))
        if fsq and name:
            fsq_name.add((fsq, name.lower()))
            fsq_rank.setdefault((fsq, name.lower()), i)
        if name and street:
            name_street.add((name.lower(), street.lower()))
            ns_rank.setdefault((name.lower(), street.lower()), i)
    return entries, fsq_name, name_street, fsq_rank, ns_rank


def queue_match(row: dict, fsq_name: set[tuple[str, str]],
                name_street: set[tuple[str, str]]) -> bool:
    """True if ``row`` matches a queue entry (fsq+name, else name+street)."""
    name = (row.get("name") or "").strip()
    street = (row.get("street") or "").strip()
    fsq = (row.get("fsq_place_id") or "").strip()
    if fsq and name and (fsq, name.lower()) in fsq_name:
        return True
    if name and street and (name.lower(), street.lower()) in name_street:
        return True
    return False


def venue_keys(row: dict) -> set[tuple[str, str]]:
    """Identity keys of one venue row: ``("ns", name|street)`` and, when an FSQ
    id is present, ``("fsq", id|name)``. Two rows are the same venue if they
    share any key."""
    name = (row.get("name") or "").strip()
    street = (row.get("street") or "").strip()
    fsq = (row.get("fsq_place_id") or "").strip()
    keys = {("ns", f"{name}|{street}")}
    if fsq and name:
        keys.add(("fsq", f"{fsq}|{name.lower()}"))
    return keys


def row_selected(row: dict, flags: list[str], include_all: bool) -> bool:
    if include_all:
        return True
    if not flags:
        return True
    active = {f for f in (row.get("ambiguity_flags") or "").split(";") if f}
    for flag in flags:
        if flag == "primary_ambiguous":
            if str(row.get("primary_ambiguous", "")).strip().lower() in ("true", "1", "yes"):
                return True
        elif flag in active:
            return True
    return False


def compare_current(matches: str | None, family: str, specific: str,
                    current_family: str, current_specific: str) -> str:
    """Rule: specific if known else family, compared at the same granularity."""
    if specific and specific != "unknown":
        return "true" if specific == current_specific else "false"
    if family and family != "unknown":
        return "true" if family == current_family else "false"
    return ""


def recommendation(relevant: float | None, family: str, specific: str,
                   matches: str, current_family: str, current_specific: str) -> str:
    if relevant is None or relevant < 0.5:
        return "no_evidence"
    cuisine_unknown = (family in ("", "unknown")) and (specific in ("", "unknown"))
    if cuisine_unknown:
        return "no_evidence"
    # Both current labels blank and Jev has known cuisine: this fills a gap
    # rather than correcting a label, so call it a backfill, not a change.
    current_blank = (not current_family.strip()) and (not current_specific.strip())
    if current_blank:
        return "backfill"
    if matches == "true":
        return "confirm"
    if matches == "false":
        return "change"
    return "unknown"


# ---------------------------------------------------------------------------
# Provider cascade, reusable judgments and confidence routing
# ---------------------------------------------------------------------------

def provider_cache_key(provider: str, query: str, args) -> tuple[dict, str]:
    """Search-result cache key, preserving the original key shapes.

    The Firecrawl key stays ``(query, results_limit, scrape)`` so existing cache
    entries remain valid; SearchApi includes provider/engine/locale so it never
    collides with a Firecrawl entry for the same query.
    """
    if provider == "searchapi_ddg":
        return ({"provider": "searchapi_ddg", "engine": "duckduckgo_light",
                 "query": query, "results_limit": args.results_limit,
                 "locale": args.locale}, "searchapi_ddg")
    if provider == "browser_ddg":
        return ({"provider": "browser_ddg", "engine": "duckduckgo_html",
                 "query": query, "results_limit": args.results_limit,
                 "locale": args.locale}, "browser_ddg")
    return ({"query": query, "results_limit": args.results_limit,
             "scrape": args.scrape}, "firecrawl")


def fetch_results(provider: str, query: str, args, fc_cache: Cache,
                  limiter: RateLimiter, fc_key: str,
                  searchapi_key: str,
                  browser_limiter: RateLimiter | None = None) -> dict:
    """Fetch (or load cached) results for one provider.

    Returns ``{"results", "credits", "error", "cached"}``. The whole cache-check
    + network-fetch + cache-put block is single-flighted per cache key, so
    concurrent workers asking for the same query fetch it at most once.
    """
    state, cache_model = provider_cache_key(provider, query, args)
    ckey = fc_cache.key(state, {}, cache_model)
    with _lock_for(ckey):
        cached = fc_cache.get(ckey)
        if cached is not None:
            return {"results": cached.get("results", []),
                    "credits": int(cached.get("creditsUsed", 0) or 0),
                    "error": "", "cached": True}
        if args.dry_run:
            return {"results": [], "credits": 0,
                    "error": "dry-run (no results)", "cached": False}
        if provider == "searchapi_ddg":
            results, credits, error = searchapi_search(
                query, args.results_limit, args.locale, searchapi_key, limiter)
        elif provider == "browser_ddg":
            results, credits, error = browser_search(
                query, args, browser_limiter or limiter)
        else:
            results, credits, error = firecrawl_search(
                query, args.results_limit, args.scrape, fc_key, limiter)
        if not error:
            fc_cache.put(ckey, {"results": results, "creditsUsed": credits})
        return {"results": results, "credits": credits, "error": error,
                "cached": False}


def _answer_key(questions: dict) -> dict:
    return {k: q.model_dump(mode="json", exclude_none=True)
            for k, q in questions.items()}


def _best_result(ans: dict, results: list[dict]) -> tuple[str, str, str]:
    best = ans.get("best_result", {}).get("choice", "")
    if best.startswith("r") and best[1:].isdigit():
        idx = int(best[1:]) - 1
        if 0 <= idx < len(results):
            return best, results[idx].get("title") or "", results[idx].get("url") or ""
    return best, "", ""


def parse_cuisine_answer(ans: dict, results: list[dict]) -> dict:
    relevant = float(ans["results_relevant"]["noul"])
    fam_ans = ans["cuisine_family"]
    spec_ans = ans["cuisine_specific"]
    best, best_title, best_url = _best_result(ans, results)
    return {
        "relevance": relevant,
        "best_choice": best,
        "best_title": best_title,
        "best_url": best_url,
        "is_food_venue": float(ans["is_food_venue"]["noul"]),
        "family": fam_ans["choice"],
        "family_conf": float(fam_ans.get("confidence") or 0),
        "specific": spec_ans["choice"],
        "specific_conf": float(spec_ans.get("confidence") or 0),
    }


def judge_cuisine(row: dict, results: list[dict], args, client: Cache,
                  jev_cache: Cache, families: list[str],
                  specifics: list[str], scrape: bool | None = None) -> dict:
    """One cached Jev cuisine judgment over ``results``.

    ``scrape`` overrides ``args.scrape`` for the state's markdown inclusion
    (used by the targeted scrape re-judgment); the default leaves non-scrape
    runs byte-identical, so existing cuisine cache entries stay valid.
    """
    use_scrape = args.scrape if scrape is None else scrape
    state = build_state(row, results, use_scrape, args.results_limit)
    questions = build_questions(results, families, specifics)
    qd = _answer_key(questions)
    jkey = jev_cache.key(state, qd, args.model)
    ans = jev_cache.get(jkey)
    if ans is None:
        resp = client.system_one(state=state, questions=questions)
        ans = {k: a.model_dump(mode="json") for k, a in resp.answers.items()}
        jev_cache.put(jkey, ans)
    return parse_cuisine_answer(ans, results)


def judge_venue_format(row: dict, results: list[dict], args, client,
                       jev_cache: Cache, scrape: bool | None = None) -> dict:
    """One cached Jev permanent-vs-temporary judgment over the chosen results."""
    use_scrape = args.scrape if scrape is None else scrape
    state = build_state(row, results, use_scrape, args.results_limit)
    questions = build_venue_format_questions(results)
    qd = _answer_key(questions)
    jkey = jev_cache.key(state, qd, args.model)
    ans = jev_cache.get(jkey)
    if ans is None:
        resp = client.system_one(state=state, questions=questions)
        ans = {k: a.model_dump(mode="json") for k, a in resp.answers.items()}
        jev_cache.put(jkey, ans)
    fmt = ans["venue_format"]
    return {
        "venue_format": fmt["choice"],
        "venue_format_conf": float(fmt.get("confidence") or 0),
        "is_permanent": float(ans["is_permanent"]["noul"]),
    }


def compute_format_needs_review(venue_format, venue_format_conf,
                                is_permanent) -> str:
    """Flag venue-format judgments that need human review.

    Returns "true"/"false" from the stored format judgment. Only call this when
    the format was actually assessed (``--venue-format`` on); otherwise leave
    the output cell blank. ``is_permanent`` is the Noul permanence probability.
    """
    vf = (venue_format or "").strip()
    try:
        conf = float(venue_format_conf)
    except (TypeError, ValueError):
        conf = None
    try:
        perm = float(is_permanent)
    except (TypeError, ValueError):
        perm = None

    choice_permanent = vf in ("fixed_premises", "permanent_market_unit")
    noul_permanent = (perm > 0.5) if perm is not None else False
    needs = (
        (conf is not None and conf < 0.6)
        or vf in ("", "unknown")
        or perm is None
        or choice_permanent != noul_permanent
    )
    return str(needs).lower()


def _specific_known(j: dict) -> bool:
    return j.get("specific") not in ("", "unknown", None)


def _family_known(j: dict) -> bool:
    return j.get("family") not in ("", "unknown", None)


def low_confidence(j: dict, args) -> bool:
    """True when the cuisine evidence is not strong enough to act on."""
    if j["relevance"] < args.min_relevance:
        return True
    if j["family"] in ("", "unknown"):
        return True
    if _specific_known(j):
        return j["specific_conf"] < args.min_specific_conf
    return j["family_conf"] < args.min_family_conf


def choose_better(first: dict, second: dict) -> dict:
    """Pick the more decisive judgment.

    Precedence (ties keep ``first``):

    1. A family-known judgment beats a family-``unknown`` one. This stops a
       scraped ``family=unknown`` verdict (high confidence that the specific is
       unknown) from discarding a pre-scrape judgment with a known family.
    2. A known specific beats an unknown specific.
    3. If BOTH specifics are known, higher ``specific_conf`` wins. When both
       specifics are unknown we do NOT compare ``specific_conf``.
    4. Higher ``family_conf`` wins.
    5. Higher ``relevance`` wins.
    6. Otherwise keep ``first``.
    """
    a_fam, b_fam = _family_known(first), _family_known(second)
    if a_fam != b_fam:
        return first if a_fam else second
    a_known, b_known = _specific_known(first), _specific_known(second)
    if a_known != b_known:
        return first if a_known else second
    if a_known and b_known:
        if first["specific_conf"] != second["specific_conf"]:
            return first if first["specific_conf"] > second["specific_conf"] else second
    if first["family_conf"] != second["family_conf"]:
        return first if first["family_conf"] > second["family_conf"] else second
    if first["relevance"] != second["relevance"]:
        return first if first["relevance"] > second["relevance"] else second
    return first


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--in", dest="input_csv", default="results/ambiguous_cuisine_pois.csv")
    ap.add_argument("--out", default="results/cuisine_web_resolutions.csv")
    ap.add_argument("--venues", default="results/london_venues.csv",
                    help="used to read the family/specific taxonomy")
    ap.add_argument("--flags", default="primary_ambiguous",
                    help="comma list of ambiguity flags; ANY-match selection")
    ap.add_argument("--all", action="store_true", help="process every input row")
    ap.add_argument("--exclude-chains", dest="exclude_chains", action="store_true",
                    default=True,
                    help="drop selected rows flagged chain (default)")
    ap.add_argument("--include-chains", dest="exclude_chains",
                    action="store_false",
                    help="keep chain venues in the selection")
    ap.add_argument("--limit", type=int, default=25, help="max rows (0 = no cap)")
    ap.add_argument("--skip-existing", dest="skip_existing", action="store_true",
                    default=False,
                    help="drop input rows whose (name, street) is already in --out")
    ap.add_argument("--name", default=None, help="only rows whose name contains this")
    ap.add_argument("--names", default=None,
                    help="comma list of name substrings; include a row if ANY match")
    ap.add_argument("--queue", default=None,
                    help="priority-queue CSV; restrict selected rows to those in it "
                         "(matches fsq_place_id+name, else name+street)")
    providers = ["firecrawl", "searchapi_ddg", "browser_ddg"]
    ap.add_argument("--provider", choices=providers,
                    default="firecrawl", help="primary web search provider")
    ap.add_argument("--fallback-provider", choices=providers,
                    default="searchapi_ddg",
                    help="second provider tried when the primary judgment is weak")
    ap.add_argument("--no-fallback", dest="fallback", action="store_false",
                    default=True, help="disable the confidence-triggered cascade")
    ap.add_argument("--min-relevance", type=float, default=0.6)
    ap.add_argument("--min-specific-conf", type=float, default=0.6)
    ap.add_argument("--min-family-conf", type=float, default=0.5)
    ap.add_argument("--max-fallbacks", type=int, default=0,
                    help="cap on fallback triggers this run (0 = no cap)")
    ap.add_argument("--venue-format", dest="venue_format", action="store_true",
                    default=False,
                    help="add a separate Jev permanent-spot vs temporary-stall call")
    ap.add_argument("--no-venue-format", dest="venue_format", action="store_false")
    ap.add_argument("--locale", default="uk-en",
                    help="DuckDuckGo locale for searchapi_ddg/browser_ddg (ignored by Firecrawl)")
    ap.add_argument("--results-limit", type=int, default=5)
    ap.add_argument("--scrape", dest="scrape", action="store_true", default=False)
    ap.add_argument("--no-scrape", dest="scrape", action="store_false")
    ap.add_argument("--scrape-low", dest="scrape_low", action="store_true",
                    default=False,
                    help="targeted page scrape (--scrape-backend) on low-confidence rows only")
    ap.add_argument("--scrape-backend", choices=["firecrawl", "browser"],
                    default="firecrawl",
                    help="firecrawl = /v2/scrape (~1 credit/URL); browser = page "
                         "text from the local Chrome on --cdp (free)")
    ap.add_argument("--max-scrapes", type=int, default=20,
                    help="hard cap on targeted scrape attempts this run")
    ap.add_argument("--scrape-chars", type=int, default=4000,
                    help="truncate scraped markdown to this many characters")
    ap.add_argument("--scrape-cache", default="data/firecrawl_scrape_cache.json")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--rpm", type=float, default=8.0,
                    help="Firecrawl/SearchApi requests/minute")
    ap.add_argument("--cdp", default=os.environ.get("CHROME_CDP", "http://127.0.0.1:9222"),
                    help="Chrome DevTools endpoint (HTTP base or ws:// URL) for "
                         "browser_ddg / --scrape-backend browser")
    ap.add_argument("--browser-rpm", type=float, default=8.0,
                    help="DuckDuckGo page loads/minute for browser_ddg")
    ap.add_argument("--browser-max-challenges", type=int, default=2,
                    help="consecutive DDG challenges before a canary block check")
    ap.add_argument("--browser-block-wait", type=float, default=120.0,
                    help="seconds to pause when the canary is challenged too")
    ap.add_argument("--model", default=os.environ.get("TYPESAFE_MODEL", "jev-latest"))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--fc-cache", default="data/firecrawl_cache.json")
    ap.add_argument("--jev-cache", default="data/jev_cuisine_cache.json")
    args = ap.parse_args()

    load_env()

    families, specifics = load_taxonomy(Path(args.venues))
    if not families:
        families = list(FAMILIES_FALLBACK)

    rows = list(csv.DictReader(Path(args.input_csv).open(encoding="utf-8")))
    flags = [f.strip() for f in args.flags.split(",") if f.strip()]
    selected = [r for r in rows if row_selected(r, flags, args.all)]
    if args.name:
        needle = args.name.lower()
        selected = [r for r in selected if needle in (r.get("name") or "").lower()]
    if args.names:
        needles = [n.strip().lower() for n in args.names.split(",") if n.strip()]
        selected = [r for r in selected
                    if any(n in (r.get("name") or "").lower() for n in needles)]
    # Chains (Greggs, German Doner Kebab, …) are not cuisine signals: exclude
    # them by default so they never enter the resolution pool.
    n_before_chain = len(selected)
    if args.exclude_chains:
        selected = [r for r in selected if not is_chain(r.get("chain"))]
    n_chains_dropped = n_before_chain - len(selected)
    # Restrict to a priority queue (e.g. cuisine_priority_top100.csv). Matching
    # is fsq_place_id+name first, then name+street for rows without an fsq id.
    # Applied before sort/dedupe/--limit so a queued top-N stays highest-risk
    # first, and composes with the filters above.
    queue_report = ""
    queue_unmatched: list[tuple[str, str, str]] = []
    q_fsq_rank: dict[tuple[str, str], int] = {}
    q_ns_rank: dict[tuple[str, str], int] = {}
    if args.queue:
        q_entries, q_fsq_name, q_name_street, q_fsq_rank, q_ns_rank = load_queue_keys(
            Path(args.queue))
        input_fsq_name = {
            ((r.get("fsq_place_id") or "").strip(),
             (r.get("name") or "").strip().lower())
            for r in rows
            if (r.get("fsq_place_id") or "").strip()
            and (r.get("name") or "").strip()
        }
        input_name_street = {
            ((r.get("name") or "").strip().lower(),
             (r.get("street") or "").strip().lower())
            for r in rows
            if (r.get("name") or "").strip()
            and (r.get("street") or "").strip()
        }
        queue_unmatched = [
            (fsq, name, street) for fsq, name, street in q_entries
            if not ((fsq and name and (fsq, name.lower()) in input_fsq_name)
                    or (name and street
                        and (name.lower(), street.lower()) in input_name_street))
        ]
        n_before_queue = len(selected)
        selected = [r for r in selected
                    if queue_match(r, q_fsq_name, q_name_street)]
        queue_report = (
            f"queue         : {args.queue} ({len(q_entries)} rows, "
            f"{len(q_entries) - len(queue_unmatched)} matched input, "
            f"{n_before_queue - len(selected)} dropped by queue filter, "
            f"{len(queue_unmatched)} unmatched)")
    # Deterministic order so repeated --limit chunks are stable across runs.
    # With --queue, order by queue position so --limit takes the highest-risk
    # rows first (the queue is pre-sorted by risk_score desc); otherwise by name.
    if args.queue:
        def _queue_rank(r: dict) -> int:
            name = (r.get("name") or "").strip()
            street = (r.get("street") or "").strip()
            fsq = (r.get("fsq_place_id") or "").strip()
            ranks: list[int] = []
            if fsq and name and (fsq, name.lower()) in q_fsq_rank:
                ranks.append(q_fsq_rank[(fsq, name.lower())])
            if name and street and (name.lower(), street.lower()) in q_ns_rank:
                ranks.append(q_ns_rank[(name.lower(), street.lower())])
            return min(ranks) if ranks else 10 ** 9
        selected.sort(key=lambda r: (_queue_rank(r), (r.get("name") or "").lower(),
                                     (r.get("street") or "")))
    else:
        selected.sort(key=lambda r: ((r.get("name") or "").lower(),
                                     (r.get("street") or "")))
    # Output rows are merged by (name, street); skip duplicate input rows so a
    # venue is fetched/judged once (and one duplicate cannot overwrite another).
    # The inventory can hold one venue twice under different streets (same
    # fsq_place_id + name), so dedupe on both keys: searching it twice spends a
    # second judgment and can yield conflicting change/confirm verdicts.
    seen: set[tuple[str, str]] = set()
    deduped: list[dict] = []
    for r in selected:
        keys = venue_keys(r)
        if keys & seen:
            continue
        seen |= keys
        deduped.append(r)
    n_dupes = len(selected) - len(deduped)
    selected = deduped
    # With --skip-existing, drop rows already resolved in the output file so a
    # repeated `--limit N` run processes the NEXT N unprocessed rows.
    if args.skip_existing:
        existing_keys: set[tuple[str, str]] = set()
        out_exists = Path(args.out)
        if out_exists.exists():
            with out_exists.open(encoding="utf-8") as fh:
                for r in csv.DictReader(fh):
                    existing_keys |= venue_keys(r)
        selected = [r for r in selected if not (venue_keys(r) & existing_keys)]
    if args.limit:
        selected = selected[: args.limit]

    print(f"input         : {args.input_csv} ({len(rows)} rows)")
    print(f"selected      : {len(selected)} rows"
          f" (flags={flags or 'any'}{', --all' if args.all else ''})")
    print(f"duplicates    : {n_dupes} repeat venue rows skipped "
          f"(same name+street or fsq_place_id+name)")
    print(f"chains        : {'excluded' if args.exclude_chains else 'included'}"
          f" ({n_chains_dropped} dropped)")
    if queue_report:
        print(queue_report)
        for fsq, name, street in queue_unmatched[:10]:
            print(f"  unmatched queue row: {name!r} / {street!r} / {fsq or '-'}")
        if len(queue_unmatched) > 10:
            print(f"  … {len(queue_unmatched) - 10} more unmatched queue rows")
    print(f"taxonomy      : {len(families)} families, {len(specifics)} specifics")
    print(f"results/venue : {args.results_limit}  scrape={args.scrape}"
          f"  workers={args.workers}  rpm={args.rpm}")
    fallback = args.fallback_provider if args.fallback else None
    if fallback == args.provider:
        fallback = None
    print(f"provider      : {args.provider}"
          f"  fallback={fallback or 'off'}"
          f"  thresholds(rel={args.min_relevance}, spec={args.min_specific_conf},"
          f" fam={args.min_family_conf})")
    print(f"venue-format  : {'on' if args.venue_format else 'off'}")
    print(f"targeted scrape: {'on' if args.scrape_low else 'off'}"
          f"  backend={args.scrape_backend}"
          f"  max={args.max_scrapes}  chars={args.scrape_chars}")

    fc_cache = Cache(Path(args.fc_cache))
    jev_cache = Cache(Path(args.jev_cache))
    scrape_cache = Cache(Path(args.scrape_cache))
    limiter = RateLimiter(args.rpm)
    browser_limiter = RateLimiter(args.browser_rpm)

    fc_key = os.environ.get("FIRECRAWL_API_KEY", "")
    searchapi_key = os.environ.get("SEARCHAPI_API_KEY", "")
    key_env = {"firecrawl": ("FIRECRAWL_API_KEY", fc_key),
               "searchapi_ddg": ("SEARCHAPI_API_KEY", searchapi_key)}
    client = None
    if not args.dry_run:
        if args.provider in key_env and not key_env[args.provider][1]:
            raise SystemExit(f"{key_env[args.provider][0]} missing (.env or environment)")
        if fallback in key_env and not key_env[fallback][1]:
            print(f"warning: {fallback} key missing; disabling fallback")
            fallback = None
        if args.scrape_low and args.scrape_backend == "firecrawl" and not fc_key:
            print("warning: FIRECRAWL_API_KEY missing; disabling targeted scrape "
                  "(use --scrape-backend browser for a keyless scrape)")
            args.scrape_low = False
        # Fail fast on the Chrome connection instead of erroring every row.
        browser_users = [what for what, used in (
            ("provider", args.provider == "browser_ddg"),
            ("fallback", fallback == "browser_ddg"),
            ("scrape", args.scrape_low and args.scrape_backend == "browser"),
        ) if used]
        if browser_users:
            try:
                get_browser(args.cdp)
            except CDPError as exc:
                if "provider" in browser_users:
                    raise SystemExit(f"browser_ddg: {exc}")
                print(f"warning: {exc}")
                if "fallback" in browser_users:
                    print("warning: disabling the browser_ddg fallback")
                    fallback = None
                if "scrape" in browser_users:
                    print("warning: disabling targeted browser scrape")
                    args.scrape_low = False
            else:
                print(f"browser       : {args.cdp} (isolated context, "
                      f"{args.browser_rpm:g} DDG loads/min) for {', '.join(browser_users)}")
        if not os.environ.get("TYPESAFE_API_KEY"):
            raise SystemExit("TYPESAFE_API_KEY missing (.env or environment)")
        from typesafe_sdk import TypeSafeClient
        client = TypeSafeClient(model=args.model, timeout=90)

    credits_by_provider: dict[str, int] = {args.provider: 0}
    if fallback:
        credits_by_provider.setdefault(fallback, 0)
    credits_lock = threading.Lock()
    fallback_state = {"used": 0, "skipped": 0}
    search_stats: dict[str, dict[str, int]] = {
        p: {"new": 0, "cached": 0} for p in credits_by_provider}
    scrape_state = {"used": 0, "skipped": 0}
    scrape_credits = {"used": 0, "cached": 0, "new": 0}

    def resolve(row: dict) -> dict:
        query = build_query(row)
        print(f"  query: {query}")
        out = {
            "name": (row.get("name") or "").strip(),
            "chain": "true" if is_chain(row.get("chain")) else "false",
            "provider": args.provider,
            "provider_used": args.provider,
            "fallback_triggered": "false",
            "fallback_status": "not_needed",
            "scrape_status": "",
            "scrape_error": "",
            "fallback_skipped": "false",
            "address": (row.get("address") or "").strip(),
            "postcode": (row.get("postcode") or "").strip(),
            "borough_tag": (row.get("borough_tag") or "").strip(),
            "street": (row.get("street") or "").strip(),
            "current_family": (row.get("current_family") or "").strip(),
            "current_specific": (row.get("current_specific") or "").strip(),
            "cuisine_source": (row.get("cuisine_source") or "").strip(),
            "fsq_place_id": (row.get("fsq_place_id") or "").strip(),
            "query": query,
            "n_results": 0,
            "firecrawl_error": "",
            "first_provider": args.provider,
            "first_family": "",
            "first_specific": "",
            "first_specific_conf": "",
            "first_relevance": "",
            "jev_results_relevant": "",
            "jev_best_result": "",
            "jev_best_result_url": "",
            "jev_is_food_venue": "",
            "jev_cuisine_family": "",
            "jev_cuisine_family_conf": "",
            "jev_cuisine_specific": "",
            "jev_cuisine_specific_conf": "",
            "current_matches_jev": "",
            "recommendation": "no_evidence",
            "needs_review": "",
            "venue_format": "",
            "venue_format_conf": "",
            "format_needs_review": "",
            "is_permanent": "",
            "top_titles": "",
        }

        primary = fetch_results(args.provider, query, args, fc_cache, limiter,
                                fc_key, searchapi_key, browser_limiter)
        with credits_lock:
            search_stats[args.provider]["cached" if primary["cached"] else "new"] += 1
            if not primary["cached"]:
                credits_by_provider[args.provider] += primary["credits"]

        first_results = primary["results"]
        error = primary["error"]
        out.update({
            "n_results": len(first_results),
            "firecrawl_error": error,
            "top_titles": " | ".join(
                (r.get("title") or "") for r in first_results[:3]
                if r.get("title")),
        })

        first_j = None
        if not args.dry_run and not error and first_results:
            first_j = judge_cuisine(row, first_results, args, client, jev_cache,
                                    families, specifics)
            out.update({
                "first_family": first_j["family"],
                "first_specific": first_j["specific"],
                "first_specific_conf": round(first_j["specific_conf"], 3),
                "first_relevance": round(first_j["relevance"], 3),
            })

        chosen_j = first_j
        chosen_results = first_results
        chosen_provider = args.provider
        fallback_triggered = False
        fallback_skipped = False
        fallback_error = ""
        first_low = first_j is not None and low_confidence(first_j, args)

        if first_low and fallback:
            # Reserve a fallback slot before spending anything, so a hard cap
            # can never be exceeded even with parallel workers.
            reserve = False
            with credits_lock:
                if args.max_fallbacks and fallback_state["used"] >= args.max_fallbacks:
                    fallback_state["skipped"] += 1
                    fallback_skipped = True
                else:
                    fallback_state["used"] += 1
                    reserve = True
            if reserve:
                fallback_triggered = True
                fb = fetch_results(fallback, query, args, fc_cache, limiter,
                                   fc_key, searchapi_key, browser_limiter)
                with credits_lock:
                    search_stats[fallback]["cached" if fb["cached"] else "new"] += 1
                    if not fb["cached"]:
                        credits_by_provider[fallback] = (
                            credits_by_provider.get(fallback, 0) + fb["credits"])
                if not fb["error"] and fb["results"]:
                    second_j = judge_cuisine(row, fb["results"], args, client,
                                             jev_cache, families, specifics)
                    if choose_better(first_j, second_j) is second_j:
                        chosen_j = second_j
                        chosen_results = fb["results"]
                        chosen_provider = fallback
                else:
                    fallback_error = fb["error"] or "fallback returned no results"

        out["provider_used"] = chosen_provider
        out["fallback_triggered"] = str(fallback_triggered).lower()
        out["fallback_skipped"] = str(fallback_skipped).lower()
        if first_low:
            if not fallback:
                out["fallback_status"] = "disabled"
            elif fallback_triggered:
                out["fallback_status"] = "attempted"
            elif fallback_skipped:
                out["fallback_status"] = "skipped_cap"
            else:
                out["fallback_status"] = "disabled"
        out["n_results"] = len(chosen_results)
        out["top_titles"] = " | ".join(
            (r.get("title") or "") for r in chosen_results[:3] if r.get("title"))
        if fallback_error:
            prefix = f"{error} | " if error else ""
            out["firecrawl_error"] = prefix + f"fallback: {fallback_error}"

        # --- Targeted scrape on a low-confidence chosen judgment ---------------
        # Burn at most --max-scrapes Firecrawl scrape credits, only where the
        # cuisine verdict is weak. A scrape that produces a better judgment
        # replaces the chosen results (and so also informs venue format).
        scrape_status = ""
        scrape_error = ""
        scrape_won = False
        if chosen_j is not None:
            best_url = (chosen_j.get("best_url") or "").strip()
            if not best_url and chosen_results:
                best_url = (chosen_results[0].get("url") or "").strip()
            if not args.scrape_low:
                scrape_status = "not_needed"
            elif not low_confidence(chosen_j, args):
                scrape_status = "not_needed"
            elif not best_url:
                scrape_status = "no_url"
            else:
                disabled, disabled_err = (
                    scrape_disabled() if args.scrape_backend == "firecrawl"
                    else (False, ""))
                if disabled:
                    scrape_status = "failed"
                    scrape_error = f"scrape disabled: {disabled_err}"[:300]
                else:
                    # Reserve a scrape slot before spending, so the cap holds
                    # even with parallel workers.
                    reserve = False
                    with credits_lock:
                        if scrape_state["used"] >= args.max_scrapes:
                            scrape_state["skipped"] += 1
                        else:
                            scrape_state["used"] += 1
                            reserve = True
                    if not reserve:
                        scrape_status = "skipped_cap"
                    else:
                        if args.scrape_backend == "browser":
                            md, scr_credits, scr_err, scr_cached = browser_scrape(
                                best_url, args.cdp, scrape_cache)
                        else:
                            md, scr_credits, scr_err = firecrawl_scrape(
                                best_url, fc_key, limiter, scrape_cache)
                            scr_cached = scr_credits == 0 and not scr_err
                        with credits_lock:
                            scrape_credits["used"] += scr_credits
                            scrape_credits["cached" if scr_cached else "new"] += 1
                        if scr_err:
                            scrape_status = "failed"
                            scrape_error = scr_err[:300]
                        elif not md:
                            scrape_status = "empty"
                        else:
                            scrape_status = "attempted"
                            augmented = [dict(r) for r in chosen_results]
                            matched = False
                            for r in augmented:
                                if (r.get("url") or "").strip() == best_url:
                                    r["markdown"] = md[:args.scrape_chars]
                                    matched = True
                                    break
                            if not matched:
                                augmented.append({
                                    "title": "Scraped page", "url": best_url,
                                    "description": "", "snippet": "",
                                    "markdown": md[:args.scrape_chars]})
                            j_scrape = judge_cuisine(
                                row, augmented, args, client, jev_cache,
                                families, specifics, scrape=True)
                            final_j = choose_better(chosen_j, j_scrape)
                            if final_j is j_scrape:
                                chosen_j = j_scrape
                                chosen_results = augmented
                                scrape_won = True
            out["scrape_status"] = scrape_status
            out["scrape_error"] = scrape_error

        if chosen_j is not None:
            family = chosen_j["family"]
            specific = chosen_j["specific"]
            matches = compare_current(
                None, family, specific,
                out["current_family"], out["current_specific"])
            rec = recommendation(
                chosen_j["relevance"], family, specific, matches,
                out["current_family"], out["current_specific"])
            out.update({
                "jev_results_relevant": round(chosen_j["relevance"], 3),
                "jev_best_result": chosen_j["best_title"],
                "jev_best_result_url": chosen_j["best_url"],
                "jev_is_food_venue": round(chosen_j["is_food_venue"], 3),
                "jev_cuisine_family": family,
                "jev_cuisine_family_conf": round(chosen_j["family_conf"], 3),
                "jev_cuisine_specific": specific,
                "jev_cuisine_specific_conf": round(chosen_j["specific_conf"], 3),
                "current_matches_jev": matches,
                "recommendation": rec,
                "needs_review": str(low_confidence(chosen_j, args)).lower(),
            })
            if args.venue_format:
                vf = judge_venue_format(
                    row, chosen_results, args, client, jev_cache,
                    scrape=True if (args.scrape or scrape_won) else None)
                out.update({
                    "venue_format": vf["venue_format"],
                    "venue_format_conf": round(vf["venue_format_conf"], 3),
                    "format_needs_review": compute_format_needs_review(
                        vf["venue_format"], vf["venue_format_conf"],
                        vf["is_permanent"]),
                    "is_permanent": round(vf["is_permanent"], 3),
                })
        elif not args.dry_run:
            # Processed but no usable evidence (no results / fetch error): there
            # is no judgment to trust, so flag it for human review.
            out["needs_review"] = "true"
        return out

    def resolve_safe(row: dict) -> dict | None:
        # One row's failure (e.g. a Jev/TypeSafe timeout after its own retries)
        # must not abort the batch and discard every finished row. Returning
        # None leaves the row unwritten, so --skip-existing retries it next run.
        try:
            return resolve(row)
        except Exception as exc:  # noqa: BLE001
            print(f"  row failed (retry later): {(row.get('name') or '').strip()!r}: "
                  f"{type(exc).__name__}: {str(exc)[:120]}")
            return None

    try:
        if selected:
            with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
                results = list(pool.map(resolve_safe, selected))
        else:
            results = []
    finally:
        close_browser()  # disposes our isolated context; Chrome keeps running
    n_failed = sum(r is None for r in results)
    new_rows = [r for r in results if r is not None]
    if n_failed:
        print(f"not written : {n_failed} rows raised an error (retry later)")

    # A row whose browser search never ran (gate closed after a block, Chrome
    # unreachable, CDP failure) carries no evidence about the venue. Writing it
    # would make --skip-existing treat it as done, so leave it out to be
    # retried by a later run. (A "ddg challenge" row is kept: that is DDG's
    # answer for a zero-result query.)
    retry_prefixes = ("browser search disabled", "browser unavailable", "browser error")
    n_retry = sum((r.get("firecrawl_error") or "").startswith(retry_prefixes) for r in new_rows)
    new_rows = [r for r in new_rows
                if not (r.get("firecrawl_error") or "").startswith(retry_prefixes)]
    if n_retry:
        print(f"not written : {n_retry} rows whose browser search failed (retry later)")

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    existing: dict[tuple[str, str], dict] = {}
    if out_path.exists():
        for r in csv.DictReader(out_path.open(encoding="utf-8")):
            existing[(r.get("name", ""), r.get("street", ""))] = r
    for r in new_rows:
        existing[(r["name"], r["street"])] = r
    # Rows from chunk 1/2 predate scraping: backfill the new columns as blank.
    for r in existing.values():
        r.setdefault("scrape_status", "")
        r.setdefault("scrape_error", "")
    out_rows = sorted(existing.values(),
                      key=lambda r: ((r.get("recommendation") or ""),
                                     (r.get("name") or "").lower()))
    with out_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=OUT_COLUMNS, extrasaction="ignore",
                                restval="")
        writer.writeheader()
        writer.writerows(out_rows)

    summary: dict[str, int] = {}
    for r in new_rows:
        key = r["recommendation"] or "unknown"
        summary[key] = summary.get(key, 0) + 1
    print()
    print(f"wrote {out_path}: {len(out_rows)} total rows "
          f"({len(new_rows)} this run)")
    print(f"this run: {dict(sorted(summary.items()))}")
    print(f"fallback  : triggers={fallback_state['used']}"
          f"  skipped(cap)={fallback_state['skipped']}")
    if _BROWSER_GATE["disabled"]:
        print(f"browser   : disabled mid-run: {_BROWSER_GATE['error']}")
    print(f"scrape    : backend={args.scrape_backend}"
          f"  attempted={scrape_state['used']}"
          f"  skipped(cap)={scrape_state['skipped']}"
          f"  credits={scrape_credits['used']}"
          f"  cache_hits={scrape_credits['cached']}")
    for prov, used in sorted(credits_by_provider.items()):
        stats = search_stats.get(prov, {"new": 0, "cached": 0})
        print(f"{prov} credits used this run: {used}"
              f"  (new searches={stats['new']} cache hits={stats['cached']})")


if __name__ == "__main__":
    main()
