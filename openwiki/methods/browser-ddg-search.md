---
type: Method
title: Keyless web search and scrape through a local Chrome over CDP (browser_ddg)
description: Replace Firecrawl search/scrape in the cuisine resolver by driving a user-started Chrome on the DevTools port (9222) — DuckDuckGo's HTML results page for search, rendered page text for the low-confidence scrape — with an isolated browser context and no API key. Includes the unquoted-query rule and a 20-row parity check against the stored Firecrawl/SearchApi verdicts.
tags: [method, web-search, cdp, chrome, duckduckgo, scrape, firecrawl-replacement, cuisine, jev, keyless]
status: draft
generated: { by: coding-agent/pi, at: 2026-12-13T15:07:32Z }
stale_after: 2027-03-13T00:00:00Z
sources:
  - id: module
    resource: /scripts/cdp_browser.py
    title: cdp_browser.py — sync CDP client, DuckDuckGo HTML extractor, page-text extractor
  - id: resolver
    resource: /scripts/resolve_cuisine_web.py
    title: resolve_cuisine_web.py — browser_ddg provider, browser scrape backend
  - id: method
    resource: /methods/web-search-cuisine-verification.md
    title: Web-search cuisine verification (the pipeline this plugs into)
  - id: flights
    resource: ~/Carbon_Tracker/Git/flights (flights_agent/cdp.py, browser.py, SKILL.md)
    title: Flights agent — direct CDP over WebSocket + TypeSafe Jev DOM control (pattern source)
  - id: cdp-target
    resource: https://chromedevtools.github.io/devtools-protocol/tot/Target/
    title: Chrome DevTools Protocol — Target domain (createBrowserContext, createTarget, attachToTarget)
    author: org:Google
  - id: chrome-136
    resource: https://developer.chrome.com/blog/remote-debugging-port
    title: Changes to remote debugging switches (Chrome 136)
    author: org:Google
---

# Why

The [web-search cuisine pass](/methods/web-search-cuisine-verification.md)
paid per call: Firecrawl search ~2 credits, Firecrawl scrape ~1 credit per URL,
SearchApi DuckDuckGo Light ~1.[^method] A Chrome the user already runs with
`--remote-debugging-port=9222` can do both jobs for free. The pattern comes from
the flights agent: a direct synchronous CDP client over `websockets`, with no
Playwright.[^flights]

**Jev judges here; it does not drive the browser.** The flights agent needs a
Jev action loop because Google Flights is a stateful single-page app with no
stable URL parameters. A DuckDuckGo results page is URL-addressable
(`html.duckduckgo.com/html/?q=…&kl=uk-en`), so loading it and reading results
with a fixed extractor is deterministic, faster and free. Jev keeps doing what
it already did: judging relevance and cuisine, and picking `best_url` for the
scrape.[^resolver] A Jev-driven step loop would only pay off for pages whose
evidence sits behind a click (a "Menu" link, a cookie wall). That is a possible
follow-up.

# Design

`scripts/cdp_browser.py` (`CDPBrowser`):[^module]

- **Connect, never launch.** Resolves the WebSocket URL from
  `http://127.0.0.1:9222/json/version` (or `--cdp`, or `$CHROME_CDP`). The
  sandbox cannot run full Chromium (crashpad), and Chrome is the user's.
- **Isolation.** `Target.createBrowserContext` gives an incognito-like context
  with none of the user's cookies or logins. One background tab
  (`Target.createTarget`, `background: true`) is attached with `flatten: true`.
  `Browser.setDownloadBehavior: deny` is scoped to that context, and
  `Emulation.setFocusEmulationEnabled` keeps the background tab rendering.
  `close()` disposes the context: the user's tabs and Chrome are never
  touched.[^cdp-target] In a headed Chrome the new context may open its own
  window for the duration of the run.
- **Navigation wait.** The previous page's `document.readyState` is already
  `complete`, so a per-navigation token is planted on `window` before
  `Page.navigate`. The load counts as done when the token is gone (new document)
  and the state is `complete`. Pages that never fire `load` are accepted once
  `interactive`. This is the same race the flights agent hit.[^flights]
- **Search.** `.result` minus `.result--ad`, `a.result__a` for the title, and
  `.result__snippet`. The real target is the `uddg=` parameter of DuckDuckGo's
  `//duckduckgo.com/l/?…` redirect; `y.js` ad click-throughs are dropped. The
  output uses the shared result shape (`title/url/description/snippet/markdown`),
  so the Jev questions are unchanged.
- **Page text** (the scrape replacement). Waits up to 4 s for the body text
  length to stop changing, then returns: the title, the meta/og description, any
  schema.org JSON-LD `@type`/`servesCuisine` (a direct cuisine signal), and the
  rendered `innerText` of `main`/`[role=main]`/`article` (falling back to `body`
  when that has under 200 chars). Scripts, navigation, header/footer, forms,
  dialogs and cookie/consent nodes are stripped from a clone rendered
  off-screen. The stored text is capped at 20,000 chars and truncated to
  `--scrape-chars` when used.
- **Thread safety.** One re-entrant lock per browser: the resolver's `--workers`
  share the tab serially, while Jev calls still overlap.

Resolver wiring (`resolve_cuisine_web.py`):[^resolver]

- `--provider browser_ddg` / `--fallback-provider browser_ddg`. Cache key
  `{provider: browser_ddg, engine: duckduckgo_html, query, results_limit,
  locale}` in `data/firecrawl_cache.json`; 0 credits.
- `--scrape-backend browser`: page text cached under model `browser_scrape` in
  the scrape cache. `--max-scrapes` now caps time, not money. The Firecrawl
  400/404 kill-switch applies only to the Firecrawl backend.
- `--cdp` and `--browser-rpm` (default 8 loads/min).
- Startup fails fast if Chrome is unreachable when it is the primary provider.
  A fallback or scrape that needs the browser is disabled with a warning
  instead. `FIRECRAWL_API_KEY` is required only when a Firecrawl path is
  selected.

Fully keyless run (only `TYPESAFE_API_KEY` needed):

```sh
# once, outside the sandbox (Chrome 136+ ignores the port on the default profile)
google-chrome --remote-debugging-port=9222 --user-data-dir=$HOME/.cache/ds-chrome
uv run scripts/resolve_cuisine_web.py --provider browser_ddg --no-fallback \
    --scrape-low --scrape-backend browser --max-scrapes 20 \
    --queue results/cuisine_priority_top300.csv --skip-existing --limit 100 \
    --out results/cuisine_web_resolutions_full.csv --workers 3
```

[^chrome-136]

# Query rule: never double-quote search terms

Project rule (user, 2026-12-13): **search queries never use double quotes**, for
every provider. `build_query` now emits `<name> <address> <postcode> …` and
strips any `"` inside the name.[^resolver] Evidence: the quoted FHRS name
`"GAILS'S BAKERY/KINGS CROSS" 12 Handyside Street …` (note the typo) returned 0
DuckDuckGo results. Unquoted, the top results were gails.com/pages/kings-cross
and kingscross.co.uk/gails, and Jev confirmed `cafe_dessert/bakery` at 0.96.
This changes every query string, so Firecrawl/SearchApi entries cached under
the old quoted queries no longer hit.

# Parity check (2026-12-13, n = 20)

Stratified sample from `results/cuisine_web_resolutions_full.csv` (seed 13): 5
rows where the SearchApi fallback won, 3 where Firecrawl kept the fallback
row, 5 Firecrawl `confirm`, 4 Firecrawl `change`, 3 `no_evidence`. The run was
`--provider browser_ddg --no-fallback --scrape-low --scrape-backend browser
--max-scrapes 10 --workers 3`.

| run | rec. agree | family agree | specific agree | 0-result rows | errors | scrapes | wall time |
|---|---|---|---|---|---|---|---|
| quoted queries | 16/20 (17/20 after an unquoted retry fixed GAIL'S) | 15/20 | 15/20 | 1 | 0 | 9 | 2 m 29 s |
| **unquoted (current)** | **16/20** | 15/20 | 13/20 | **0** | 0 | **2** | ~2.5 min |

Unquoted disagreements with the stored verdicts:

- **3 of 4 are rows the stored run marked `no_evidence`** that browser_ddg
  resolved: GAIA → `italian/italian` 0.92 (matches the current label), Beechwood
  Sports Pub → `british_irish/british` 0.88, and Aldgate Sizzles →
  `cafe_dessert/unknown` 0.53 (weak, from a directory listing).
- **1 genuine conflict:** Beiriso, stored `japanese` 0.41 vs browser `korean`
  0.76. Sources call it "Asian fusion": a review case.
- Specific-label drift elsewhere is mostly near-synonyms (`other/sandwich` vs
  `other/unknown`) on thin evidence.
- With the quoted queries, the browser scrape reached TripAdvisor (the GAIA
  evidence), which Firecrawl's stored run had not used.

Cost: 0 search credits, 0 scrape credits; only the Jev calls remain.

**Production use:** the top-300 priority queue (301 rows, 2026-12-13) ran
entirely on `browser_ddg` + browser scrape with 0 errors. It
added 147 overrides (198 → 345). See
[the batch results](/methods/web-search-cuisine-verification.md) and
[the payload refresh](/results/cuisine-edits-pipeline.md).

# Caveats

- **Not reproducible in CI.** It needs the user's Chrome on 9222.
  `localhost:9222` is reachable from the bubblewrap sandbox; launching Chromium
  inside it is not.
- **Selector drift.** The DuckDuckGo HTML layout (`.result`, `.result__a`,
  `.result__snippet`, `.header__form`) is unversioned. If the page has no
  results and no header form, the run raises `unrecognised DuckDuckGo page`
  rather than caching an empty result.
- `searchapi_ddg` uses the same index, so it is a weak fallback for
  `browser_ddg`. A second engine (e.g. Brave Search or Mojeek, which run their
  own indexes) would make a stronger keyless cascade.

[^module]: `scripts/cdp_browser.py` — `CDPBrowser`, `DDG_EXTRACT_JS`, `PAGE_TEXT_JS`, `ddg_target_url`.
[^resolver]: `scripts/resolve_cuisine_web.py` — `browser_search`, `browser_scrape`, `build_query`, `provider_cache_key`.
[^method]: [Web-search cuisine verification](/methods/web-search-cuisine-verification.md) — provider costs and cascade.
[^flights]: Flights agent `SKILL.md` §2 (direct CDP, tab reuse, navigation race) and `flights_agent/cdp.py`.
[^cdp-target]: CDP Target domain — `createBrowserContext`, `disposeBrowserContext`, `createTarget(background)`.
[^chrome-136]: Chrome 136+ requires a non-default `--user-data-dir` for `--remote-debugging-port`.
