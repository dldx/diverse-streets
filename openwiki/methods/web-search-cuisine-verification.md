---
type: Method
title: Web-search cuisine verification with Firecrawl / SearchApi + Jev
description: Resolve ambiguous FSQ cuisine labels by searching the web with Firecrawl or SearchApi's DuckDuckGo Light engine, then asking TypeSafe's Jev whether the results are about the venue and which family/specific cuisine the evidence supports. A confidence-triggered provider cascade (Firecrawl → SearchApi), single-flight query dedup, a targeted Firecrawl scrape on low-confidence rows, and an optional separate permanence judgment (fixed premises / permanent market unit / temporary stall) extend the method.
tags: [method, cuisine, jev, typesafe, firecrawl, searchapi, web-search, resolution, venue-format, permanence, cascade, dedup, scrape, chain-exclusion]
status: draft
generated: { by: coding-agent/pi, at: 2026-12-02T16:00:00Z }
stale_after: 2027-06-01T00:00:00Z
sources:
  - id: script
    resource: /scripts/resolve_cuisine_web.py
    title: resolve_cuisine_web.py — web-search + Jev cuisine resolver
  - id: priority
    resource: /scripts/analyse_cuisine_priority.py
    title: analyse_cuisine_priority.py — outcome statistics, change-risk model and priority queue
  - id: export
    resource: /scripts/export_cuisine_review.py
    title: export_cuisine_review.py — changes + human review queue exports
  - id: applied
    resource: /results/cuisine-edits-pipeline.md
    title: Verified web cuisine edits applied in the combined pipeline
  - id: inventory
    resource: /results/ambiguous-cuisine-identification.md
    title: The ambiguous-cuisine inventory this method consumes
  - id: jev
    resource: /methods/jev-match-confirmation.md
    title: Prior Jev usage (match confirmation) and shared Cache/load_env helpers
  - id: firecrawl
    resource: https://docs.firecrawl.dev/features/search
    title: Firecrawl — Search endpoint
    author: org:Firecrawl
  - id: firecrawl-scrape
    resource: https://docs.firecrawl.dev/features/scrape
    title: Firecrawl — Scrape endpoint
    author: org:Firecrawl
  - id: browser
    resource: /methods/browser-ddg-search.md
    title: Keyless browser_ddg search + scrape through local Chrome over CDP
  - id: searchapi
    resource: https://www.searchapi.io/docs/duckduckgo-light
    title: SearchApi — DuckDuckGo Light engine
    author: org:SearchApi
---

# Why

FSQ's category labels are sometimes incomplete or stale, and the
[ambiguous-cuisine inventory](/results/ambiguous-cuisine-identification.md)
sizes the problem: 1,771 of 5,722 FSQ-matched venues are `primary_ambiguous`
(multi-cuisine, late-label, or a genuine current-vs-FSQ conflict).[^inventory] A
web search gives independent evidence — a venue's own site, a directory, a
hygiene-rating listing — which Jev can judge against the venue record.[^script]

# Design

**Code owns:** row selection, query construction, provider throttling/retrying
and content-addressed caching, question construction, answer parsing,
current-vs-Jev comparison, recommendation routing, and CSV merging.

**The provider owns:** retrieval. Three are available via `--provider`:
`firecrawl` (default), `searchapi_ddg`, and the keyless `browser_ddg`
(DuckDuckGo's HTML page in a local Chrome over CDP, plus `--scrape-backend
browser` for the low-confidence scrape — see
[browser_ddg](/methods/browser-ddg-search.md)). All produce the same internal
result shape (`title`/`url`/`description`/`snippet`/`markdown`), so
`build_state` and Jev are unchanged.

### Provider: Firecrawl (default)

One `POST /v2/search` per venue with `country=UK`,
`location="London, England, United Kingdom"`, `highlights=true` and, only with
`--scrape`, `scrapeOptions={formats:[markdown], onlyMainContent:true}`. Free
tier: 10 req/min, 2 concurrent browsers, 2 credits per search (≤10 results) + 1
credit per scraped page; `429` on rate limit. The script throttles to `--rpm`
(default 8) and retries once on `429`/`5xx`.[^firecrawl]

### Provider: SearchApi DuckDuckGo Light (`--provider searchapi_ddg`)

One `GET https://www.searchapi.io/api/v1/search` per venue with
`engine=duckduckgo_light`, `q=<query>`, `locale` (default `uk-en`, set with
`--locale`) and `api_key` (or `Authorization: Bearer <key>`). The JSON
`organic_results[]` are sliced to `--results-limit`; each result maps
`title`→`title`, `link`→`url`, `snippet`→`description`/`snippet`, and
`markdown` stays empty (the Light engine has no scrape step — `--scrape` is
ignored). The Light API costs **1 credit per request**; the response has no
documented credit field, so the script reports `1` per successful call (and
would honour an explicit credit/usage field if present). `429`/`5xx` is retried
once, like Firecrawl. Needs `SEARCHAPI_API_KEY`; Firecrawl needs
`FIRECRAWL_API_KEY`.[^searchapi]

### Provider cascade (Firecrawl primary → SearchApi fallback)

`--provider` is the **primary** provider and `--fallback-provider` (default
`searchapi_ddg`) is tried only when the primary cuisine judgment is weak;
`--no-fallback` disables the cascade. Per venue:

1. Fetch results with the primary provider and make one cuisine judgment.
2. `low_confidence(j)` is true when **any** of: relevance `< --min-relevance`
   (default 0.6); family is empty/`unknown`; the specific is known and its
   confidence `< --min-specific-conf` (0.6); or the specific is `unknown` and
   the family confidence `< --min-family-conf` (0.5).
3. If low-confidence **and** the fallback is enabled (and differs from the
   primary), run it for the **same query** and make a second cuisine judgment
   over the fallback's own results.
4. `choose_better` picks the more decisive judgment by this precedence (ties
   keep the primary / `first`):
   1. **family-known beats family-unknown** (see the scrape-degradation fix
      below);
   2. a known specific beats an unknown one;
   3. if **both** specifics are known, higher `specific_conf` wins — when both
      are unknown the specific confidence is **not** compared (it means
      "confidence it is unknown");
   4. higher `family_conf`;
   5. higher `relevance`.
5. `--max-fallbacks N` (default 0 = no cap) reserves fallback slots under a
   lock before spending, so a hard cap cannot be exceeded even with parallel
   workers; rows past the cap are marked `fallback_skipped=true`.

The output adds `provider_used` (the chosen judgment's provider),
`fallback_triggered`, `fallback_skipped`, `first_provider` and the primary
judgment's audit fields (`first_family`, `first_specific`,
`first_specific_conf`, `first_relevance`). The existing `jev_*` columns always
describe the **chosen** judgment. `needs_review` is `low_confidence(chosen)`
for **every** processed row — whether or not a fallback ran — so a row that
hits the `--max-fallbacks` cap (and is therefore not retried) is still flagged
when its chosen judgment is weak; a row that produced no usable evidence
(0 results / fetch error) is also flagged.

### Single-flight query dedup

The result caches are content-addressed by query, but two workers can both miss
the same key and both hit the network (chunk 2 fetched the shared
`Booking Office 1869` query twice, wasting 2 Firecrawl credits). A module-level
registry now gives each cache key its own `threading.Lock`
(`fetch_locks` + a guard lock behind `_lock_for(key)`). `fetch_results()` wraps
the **whole** cache-check + network-fetch + cache-put block in
`with _lock_for(ckey):`, so only the first worker fetches; the others block,
then read the just-written cache entry. The lock is **not** held during Jev
calls — only the fetch section — and the scrape path uses the same helper with
its own URL cache key. A 5-thread unit test on the literal
`"Booking Office 1869" NW1 2AR London` query (mocked HTTP) made **1** network
call and returned 1 new / 4 cached results.

### Targeted scrape on low confidence (`--scrape-low`)

The initial search stays snippet-only (`--no-scrape`), so a weak verdict can be
retried by scraping the single **best** result's page instead of paying for
markdown on all five results. After the provider cascade has chosen a cuisine
judgment and its results:

1. `best_url` comes from the chosen judgment's `best_result` choice
   (`rN` → `results[N-1].url`); if that is `none`/empty, the first result's URL.
2. Scrape only when `--scrape-low` is on, a URL exists, and the chosen judgment
   is `low_confidence()`.
3. `POST https://api.firecrawl.dev/v2/scrape`[^firecrawl-scrape] with
   `{"url", "formats":["markdown"], "onlyMainContent":true}`, cached by
   `{"url": url}` under the `firecrawl_scrape` model in
   `data/firecrawl_scrape_cache.json` as `{"markdown", "creditsUsed": 1}`
   (1 credit per live success, 0 on a cache hit; retry once on 429/5xx). If the
   **first live** scrape returns 400/404, scraping is disabled for the rest of
   the run so a wrong contract cannot burn credits.
4. On success, the matching-url result gets `markdown[:--scrape-chars]`
   (default 4,000 chars), the cuisine questions are re-asked with
   `build_state(..., scrape=True)`, and `choose_better(chosen_j, j_scrape)`
   decides. If the scraped judgment wins, its augmented results become the
   final results (so the venue-format judgment also sees the markdown).
5. `--max-scrapes` (default 20) is a lock-reserved hard cap; statuses are
   `not_needed` / `attempted` / `skipped_cap` / `failed` / `empty` / `no_url`
   (blank when there was no judgment at all). A failure writes a truncated
   `scrape_error`. Output columns `scrape_status` and `scrape_error` sit
   directly after `fallback_status`; older rows are read back with those cells
   blank.

`build_state` and the cuisine/venue-format question dicts are unchanged, so
prior cuisine cache entries stay valid; only the scrape re-judgment uses
`scrape=True` (a new state it did not previously cache).

**Jev owns:** the semantic judgment. One `system_one` call per venue with five
questions:[^jev]

- `results_relevant` — **Noul**: are any results the same physical food/drink
  venue (not a different branch, recipe page, news article or unrelated
  directory entry)?
- `best_result` — **Choice** over `r1..rN` (`"<title> — <url>"`) plus `none`.
- `cuisine_family` — **Choice** over the 13 broad families plus `unknown`.
- `cuisine_specific` — **Choice** over the 108 specifics plus `unknown`.
- `is_food_venue` — **Noul**.

State is `{"venue": {name, address, postcode, street, borough, current_family,
current_specific, cuisine_source, fsq_labels, lat, lon}, "web_results":
[{title, url, description, markdown?}]}` (markdown truncated to 1,500 chars for
the first `--results-limit` results).

### Venue-format judgment (`--venue-format`, opt-in)

A **separate** `system_one` call over the *chosen* provider's results, so it
never changes the cuisine cache key. It judges **one axis: permanence** — a
permanent spot versus a temporary market pitch. Truck-vs-stall is explicitly
irrelevant, so all mobile/pop-up forms collapse into the temporary bucket. Two
questions:

- `venue_format` — **Choice**:
  - `fixed_premises` — a permanent standalone
    restaurant/cafe/takeaway/shop with its own fixed address/building, **not**
    inside a market hall.
  - `permanent_market_unit` — a permanent unit/shop/stall **inside an indoor or
    covered market hall** (a numbered unit, or a shop within Nags Head Covered
    Market, Brixton Village, a Market Halls / Seven Dials Market site), trading
    regularly from that same spot.
  - `temporary_stall` — a temporary or semi-permanent pitch/stall at a street
    market (lunch-time street-market pitch, Saturday-only stall, open-air
    market) **or any mobile truck/van/pop-up**; no permanent unit of its own.
  - `unknown` — insufficient or conflicting evidence.
- `is_permanent` — **Noul** (renamed from `is_fixed_premises`): "Does the
  evidence indicate a permanent spot that trades regularly from the same
  physical location (a standalone premises OR a permanent unit inside a market
  hall), as opposed to a temporary market-day pitch/stall, pop-up, or mobile
  truck?"

The instruction teaches the decisive cue: a numbered **pitch** ("Pitch 31/32")
or an open-air/market-day-only stall is `temporary_stall`; a numbered
**unit/shop inside a covered market building** ("Unit 4 and 5 Nags Head
Covered Market", "Unit 197 Camden Market", "BW14 Seven Dials Market") is
`permanent_market_unit`. Uses the same `build_state`. It writes
`venue_format`, `venue_format_conf`, `is_permanent` and `format_needs_review`.
Off by default, so normal cuisine runs are unchanged. Changing the question
dict changes the venue-format cache key, so old `venue_format` entries become
unused (the cuisine question dict is untouched, so cuisine answers still hit).

#### `format_needs_review` (derived audit flag)

`format_needs_review` sits immediately after `venue_format_conf` and is derived
from the same venue-format judgment by the helper
`compute_format_needs_review()` in the row-assembly path (right after
`judge_venue_format()`, never by re-parsing the CSV). Let
`choice_permanent = venue_format in ("fixed_premises", "permanent_market_unit")`
and `noul_permanent = is_permanent > 0.5`. The flag is **true** when **any** of:

- `venue_format_conf < 0.6` (low-confidence format call);
- `venue_format` is blank or `unknown`;
- `is_permanent` is blank;
- `choice_permanent != noul_permanent` (the Choice and the Noul disagree on
  permanence).

Otherwise it is **false**. When the format was never assessed — `--venue-format`
off, or the venue produced no results / fetch error so `judge_venue_format()`
never ran — the cell is left **blank** (not `true`), so a missing judgment is
never counted as a positive review signal. `venue_format`,
`venue_format_conf` and `is_permanent` are unchanged.

## Selection

Rows are selected by ambiguity flag (`--flags`), an exact substring
(`--name`) or a comma list of substrings (`--names`, ANY match). Selected rows
are sorted by `(name.lower(), street)` **before** `--limit`, so repeated
`--limit N` chunks are deterministic and stable across runs. Duplicate input
rows that would collapse to the same `(name, street)` output row are
de-duplicated before `--limit`, so a venue is fetched and judged once.

`--skip-existing` (default off) drops any input row whose `(name, street)` is
already present in `--out` (read when the file exists), so a repeated
`--limit 100` invocation processes the **next** 100 unprocessed rows and the
output accumulates chunk by chunk. Use a fresh `--out` file when the schema
changes (e.g. adding `venue_format*` columns) so every row carries the new
columns.

### Queue-restricted selection (`--queue`)

`--queue FILE` restricts the selected rows to those present in a priority-queue
CSV (e.g. `results/cuisine_priority_top100.csv`). Matching is robust: primary
on `(fsq_place_id, name)` (fsq ids exact, names case-insensitive/stripped) and
a fallback on `(name, street)` for rows with no fsq id. The filter runs after
the flag/`--name`/`--names`/chain filters and **before** sort/`--limit`, so it
composes with `--exclude-chains` (default), `--skip-existing`, `--names` and
`--limit`. When `--queue` is set, the sort key is the row's **position in the
queue** (which is pre-sorted by `risk_score` desc) rather than name, so
`--limit N` takes the highest-risk rows first; without `--queue` the
alphabetical `(name.lower(), street)` order is unchanged. The run banner prints
how many queue rows matched the input, how many selected rows the queue filter
dropped, and the unmatched queue rows (first 10 by name), e.g.:

```
queue         : results/cuisine_priority_top100.csv (100 rows, 100 matched input,
                1421 dropped by queue filter, 0 unmatched)
```

A dry run (`--dry-run`, no network) confirms the selection:
`uv run scripts/resolve_cuisine_web.py --queue results/cuisine_priority_top100.csv --dry-run --limit 100 --out /tmp/opencode/top100_dry.csv`
selects 100 non-chain rows; `--queue results/cuisine_priority_top300.csv --limit 10`
picks the first 10 queue rows (all `risk_score` 50.3 in the current queue).

### Chain exclusion (default)

Chains are not cuisine signals — a Greggs or German Doner Kebab branch says
nothing about the diversity of the street — so the inventory now carries the
venue CSV's `chain` flag and the resolver **excludes chains by default**.
`find_ambiguous_cuisine.py` reads `chain` from `results/london_venues.csv` and
writes it as the second column of `results/ambiguous_cuisine_pois.csv`; both
scripts parse it robustly (`true`/`1`/`yes`, case-insensitive, are truthy;
anything else, including blank, is false) because the combined bundle writes
`True`/`False`. `resolve_cuisine_web.py` drops selected rows whose `chain` is
truthy after the flag/`--name`/`--names` filters and before the deterministic
sort/`--limit`, and writes a `chain` column (after `name`) on every output row.
`--include-chains` opts chains back in; `--exclude-chains` is the default.
Neither the cuisine/venue-format logic nor any cache key changes, so existing
caches stay valid.

The 700 already-processed rows were backfilled by joining
`fsq_place_id`+`name` to the regenerated inventory (all 700 matched): **93
chain rows** were split into `results/cuisine_web_resolutions_chains_removed.csv`
(gitignored audit copy), leaving **607 non-chain rows** in
`results/cuisine_web_resolutions_full.csv`. Both `Greggs` and
`German Doner Kebab` are among the removed rows. The inventory's
`primary_ambiguous` pool drops from 1,771 to **1,521 non-chain** rows (962 of
the 5,722 FSQ-matched venues are chains; 256 of the 1,901 flagged rows).

## Query construction

`<name> <address|fsq_address> <postcode|fsq_postcode>`, plus `street`,
`borough_tag` and `London` when the address is thin (< 12 chars or empty).
Trimmed to 500 chars. **The name is never wrapped in double quotes** (project
rule since 2026-12-13; quotes inside names are stripped): exact-phrase search
returned nothing for messy FHRS names, e.g. `"GAILS'S BAKERY/KINGS CROSS"`,
which the plain words find. Rows resolved before then used the quoted form
`"<name>" …`, so their cached search entries no longer match.[^browser]

## Routing

- `current_matches_jev` — compare Jev's specific (if not `unknown`, else its
  family) with the current specific/family at the same granularity; blank if
  both are unknown.
- `recommendation` — `no_evidence` if relevance < 0.5 or both Jev cuisines
  are unknown; else `backfill` when the current family **and** specific are
  both blank (the evidence fills a gap, it does not correct a label); else
  `confirm` when the cuisine matches; else `change`; else `unknown`.

Outputs `results/cuisine_web_resolutions.csv`, merged keyed by `(name, street)`
so incremental runs (e.g. `--name` smoke tests, then `--limit N` batches)
accumulate.

# Caching and cost

Both calls are cached: search results in `data/firecrawl_cache.json` (the cache
file is shared; the key includes the provider so entries never collide) and Jev
answers by `(state, questions, model)` in `data/jev_cuisine_cache.json` (reusing
the thread-safe `Cache` from `confirm_matches_jev.py`). The Firecrawl key is
`(query, results_limit, scrape)` and the SearchApi key is
`(provider, engine, query, results_limit, locale)`, so switching provider never
returns the other's results (and existing Firecrawl cache entries stay valid).
The venue-format call uses the same state but a different question dict, so it
gets its own cache entry; the cuisine question dict is untouched, so previously
cached cuisine answers stay valid. Targeted scrapes add a third cache,
`data/firecrawl_scrape_cache.json`, keyed by `{"url"}` under the
`firecrawl_scrape` model. Re-runs never re-spend credits.
`--dry-run` skips both networks and never writes a cache entry, so a dry run
cannot poison a real run. All three caches sit behind the per-key single-flight
locks, so a duplicate query (or URL) in one run is fetched once.

At 2 credits per Firecrawl search (no scrape), 1 credit per SearchApi request
and 1 credit per scraped page, a full 1,771-venue pass costs ~3,542 Firecrawl
credits or ~1,771 SearchApi credits, plus ~1,771 Jev calls and at most
`--max-scrapes` extra scrape credits. Batching by `--limit` and `--rpm 8` keeps
a single pass roughly at the free-tier rate limit.

# Measured (2026-12-01)

Live smoke test, `--name "Punk Cake" --limit 1 --no-scrape`:

- Query: `"Punk Cake" Tottenham Lane haringey London`
- **5** results, **2** Firecrawl credits, no error. Top titles: `Punk Cake -
  London`, `Punk Cake | Rating Business Details - Food Hygiene Ratings`,
  `Wedding Cakes Near Me in London Borough Of Haringey`.
- Jev: `results_relevant` 0.98, `is_food_venue` 0.95,
  `cuisine_family` `cafe_dessert` (0.96), `cuisine_specific` `bakery` (0.42).
- Current `european_other/french` vs Jev `cafe_dessert/bakery` →
  `current_matches_jev=false`, recommendation `change`. The web evidence
  (bakery/dessert listings) supports the cafe/bakery label that FSQ's
  unrecognised first label pointed at.

`--dry-run --limit 5` wrote 5 rows with `firecrawl_error="dry-run (no
results)"`, recommendation `no_evidence`, 0 credits, exit 0.

### SearchApi DuckDuckGo Light smoke test (2026-12-01)

Two live requests (`--provider searchapi_ddg --limit 1 --locale uk-en`,
`uk-en` accepted — no HTTP 400), one per venue, **1 credit each (2 total)**:

| venue | results | relevance | family (conf) | specific (conf) | recommendation |
|---|---|---|---|---|---|
| Punk Cake | 5 | 0.89 | cafe_dessert (0.95) | cake (0.59) | change |
| 081 Pizzeria Napoletana | 5 | 0.99 | italian (0.99) | pizza (0.84) | change |

Both agree with the cached Firecrawl verdicts (Punk Cake `cafe_dessert`;
081 `italian/pizza`, both `change`); DDG's snippets were directory/FHRS
listings and the venue's own site, slightly lower relevance for Punk Cake
(0.89 vs 0.98) and a `cake` vs `bakery` specific. The `snippet` is carried into
Jev state as `web_results[i].description` (verified). Output went to
`results/cuisine_web_resolutions_searchapi.csv` (gitignored test artifact).

25-venue demonstrative batch (`--limit 25 --workers 3 --rpm 8 --no-scrape`,
all fresh queries — Punk Cake was not in the alphabetical slice): exit 0,
**50** Firecrawl credits, no `firecrawl_error`. Pre-merge run summary was
`confirm 17 / change 6 / backfill 2`; merging keyed by `(name, street)` folded
two same-street `Abraco` rows into one, leaving the file at **25 rows:
confirm 16 / change 7 / backfill 2** (the `change` includes the earlier Punk
Cake row). No `unknown` or `no_evidence` rows — all 25 had relevance ≥ 0.93 and
a known Jev cuisine. Specific confidence was < 0.5 for 5/25 (median 0.75), and
family was known while specific was `unknown` for 4/25; routing compares at the
family level in that case, so 3 confirmed and 1 backfilled.

### Cascade + venue-format prototype (2026-12-01)

Cost-capped run (`--provider firecrawl --fallback-provider searchapi_ddg
--venue-format --max-fallbacks 5 --workers 2 --rpm 8 --no-scrape`, output
`results/cuisine_web_resolutions_proto.csv`, gitignored). Six distinct venues,
7 matched rows (two `Abraco` rows de-duplicated to one). **8 new Firecrawl
credits** (4 fresh searches × 2) and **2 new SearchApi credits** (1 per
fallback); the cached `100 Hoxton`/`Abraco` searches and all cuisine answers
were reused. 2 fallback triggers, 0 skipped by the cap.

| venue | provider_used | fallback | chosen cuisine (conf) | venue_format (conf) | is_fixed_prob | needs_review |
|---|---|---|---|---|---|---|
| 100 Hoxton | firecrawl | no | southeast_asian / filipino (0.99) | fixed_premises (1.00) | 0.91 | false |
| Abraco | firecrawl | **yes** (DDG kept primary) | cafe_dessert / coffee (0.51) | fixed_premises (1.00) | 0.94 | **true** |
| Dope Thai | firecrawl | no | southeast_asian / thai (0.98) | market_stall (0.82) | 0.04 | false |
| El Jugo | firecrawl | no | cafe_dessert / juice (0.70) | market_stall (0.91) | 0.06 | false |
| Sud Italia | firecrawl | no | italian / pizza (0.98) | market_stall (0.27) | 0.17 | false |
| Taste of Desi Spice | **searchapi_ddg** | **yes** (DDG chosen) | indian_south_asian / indian (0.53 → 0.98) | market_stall (0.50) | 0.60 | false |

The venue-format call read the stall signal directly from snippets: Leather
Lane pitches (`"Pitch 31/32. Leather Lane Market"`, `"Pitch 35 Leather Lane
Market"`) → `market_stall`; `100 Hoxton`/`Abraco` street addresses → 
`fixed_premises` with `is_fixed_premises` 0.91/0.94.

Snippet evidence for the harder calls:

- Sud Italia — "Made from scratch inside their distinctive blue van…" → Jev
  said `market_stall` 0.27 with `is_fixed_premises` 0.17; the "van" wording
  arguably points at `food_truck`, i.e. a stall/truck confusion, but the low
  confidence is the honest signal.
- Taste of Desi Spice — "operates from Unit 4 and 5 in Nags Head Covered
  Market" → `market_stall` 0.50 vs `is_fixed_premises` 0.60: a fixed unit
  *inside* a covered market is genuinely ambiguous, and the two questions
  disagreed.
- Abraco — the DDG fallback did not improve on the primary's `coffee` 0.51
  (still below the 0.6 threshold), so `needs_review=true` — the cascade ran
  and correctly reported that it did not resolve the venue.

Cuisine cache compatibility was verified: all 28 pre-existing
`data/jev_cuisine_cache.json` entries were byte-identical after the run and the
cached `100 Hoxton`/`Abraco` cuisine answers still hit. The 13 new entries are
separate cuisine/fallback/venue-format keys; the venue-format questions never
share a key with the cuisine call.

Snippet-based fixed-vs-stall is viable when the address itself says "Pitch" or
the site says "stall/van/truck" (3/3 Leather Lane/Spitalfields cases got a
format call, 2 at high confidence). It fails on (a) directory pages that only
repeat a street address or FHRS business type, (b) a fixed unit inside a market
hall, and (c) a mobile van described as a market trader. Confidence tracks the
evidence quality, so treat low-confidence `venue_format` as unknown rather than
overriding. **This table uses the superseded four-way taxonomy; the permanence
re-run below replaces it.**

### Permanence venue-format re-run (2026-12-01)

Re-ran the same six prototype venues plus five indoor/covered-market units
(`--provider firecrawl --no-fallback --venue-format --no-scrape --workers 2
--rpm 8`, output `results/cuisine_web_resolutions_proto2.csv`, gitignored) to
test the new `permanent_market_unit` vs `temporary_stall` split. **0 SearchApi
credits** (`--no-fallback`). Firecrawl: 6 prototype searches cached; 9 new
searches across three invocations = **18 new credits** (the first exploratory
pass pulled two extra substring-matched branches, then a clean re-run used 2
more new venues and a final cached-only pass added `Taste of Desi Spice`).
**No errors.**

| venue | address cue | expected | `venue_format` (conf) | `is_permanent` |
|---|---|---|---|---|
| 100 Hoxton | 100-102 Hoxton Street | fixed_premises | fixed_premises (1.00) | 0.92 |
| Abraco | 139 Blackstock Road | fixed_premises | fixed_premises (1.00) | 0.95 |
| Dope Thai | Pitch 31/32, Leather Lane Market | temporary_stall | temporary_stall (1.00) | 0.27 |
| El Jugo | Pitch 35 Leather Lane Market | temporary_stall | temporary_stall (0.99) | 0.23 |
| Sud Italia | Old Spitalfields Market (+ "blue van") | temporary_stall | temporary_stall (0.71) | 0.49 |
| Taste of Desi Spice | Unit 4 and 5 Nags Head Covered Market | permanent_market_unit | permanent_market_unit (1.00) | 0.91 |
| HOLY SHEEP | Unit 197 Camden Market Hawley Wharf | permanent_market_unit | permanent_market_unit (0.79) | 0.89 |
| Magic Falafel | Unit 311-313 The Stables Market | permanent_market_unit | permanent_market_unit (0.95) | 0.91 |
| Philippe Conticini UK | Unit 732-736 North Yard The Stables Market | permanent_market_unit | permanent_market_unit (0.96) | 0.92 |
| M'eat The Vegans | Unit 729-31 The Stables Market | permanent_market_unit | permanent_market_unit (0.88) | 0.87 |
| Los Gordos | BW14 - Seven Dials Market | permanent_market_unit | permanent_market_unit (0.75) | 0.69 |
| Los Gordos (thin) | (no address; "Shorts Gardens") | unknown/– | unknown (0.27) | 0.64 |
| M'eat the Vegans (thin) | (no address; "Chalk Farm Road") | unknown/– | permanent_market_unit (0.97) | 0.89 |

**11/11 intended venues matched expectation** (6 prototype + 5 new market
units); the two thin-address duplicate rows were not part of the intended set
(one `unknown`, one correctly inferred permanent from "Chalk Farm Road"/Stables
Market snippets).

The decisive snippets:

- Leather Lane pitches — `"Address. Pitch 31/32. Leather Lane Market London
  EC1N 7TJ"` (FHRS) and `"Pitch 35 Leather Lane Market Leather Lane London
  EC1N 7TJ"` → `temporary_stall`, `is_permanent` 0.23–0.27.
- Nags Head — `"Unit 4 and 5 Nags Head Covered Market 22 Seven Sisters Road"`
  → `permanent_market_unit` 1.00, `is_permanent` 0.91 (previously the old
  taxonomy split `market_stall` 0.50 / `is_fixed_premises` 0.60).
- Camden Stables — `"Unit 729-731, The Stables Market Chalk Farm Road"` and
  `"Unit 732-736 Ground Floor North Yard Building A+B The Stables Market"` →
  `permanent_market_unit` 0.88/0.96, `is_permanent` 0.87/0.92.
- Seven Dials — `"BW14 - SEVEN DIALS MARKET 35 Earlham Street London WC2H
  9LX"`; `"Visit our shop in Camden Market"` for Magic Falafel.
- Sud Italia — `"Made from scratch inside their distinctive blue van"` → still
  `temporary_stall` (0.71) as intended (van folds into temporary), but the
  `is_permanent` 0.49 is the honest low-confidence signal: the venue otherwise
  reads as a Spitalfields restaurant.

**Assessment.** The split works from snippets whenever the address carries the
decisive token: a numbered *pitch* vs a numbered *unit inside a named covered
market* is exactly the signal Jev needs, and `is_permanent` tracks it (0.2–0.3
for pitches vs 0.7–0.95 for units). Failure modes: (a) a permanent shop whose
address merely says "X Market" with no unit number (Sud Italia-style, or a
street-market address) — permanence is genuinely unclear; (b) a market hall
mixing permanent units and rotating temporary traders, where the business's own
unit status is what matters but snippets may not say; (c) addresses with no
"Unit"/"Pitch" token at all (thin rows above → `unknown` or heuristic); (d)
market-hall directory pages that list both kinds. Confidence + `is_permanent`
should gate any automated decision: low confidence (`< ~0.6`) or a disagreement
between the Choice and the Noul is the ambiguous case, not a clean label.

### Full-scale chunk 1 — first 100 rows (2026-12-01)

First chunk of the resumable full run into a fresh output file so every row
carries the `venue_format*` columns:

```
uv run scripts/resolve_cuisine_web.py \
  --provider firecrawl --fallback-provider searchapi_ddg --max-fallbacks 20 \
  --venue-format --skip-existing --limit 100 \
  --out results/cuisine_web_resolutions_full.csv \
  --workers 3 --rpm 8 --no-scrape
```

**100 selected / 100 processed**, output **100 rows**, exit 0, **11 m 50 s**
wall clock (the `--rpm 8` throttle dominates). No `429`/HTTP errors reached the
log; the only recorded error was one fallback that returned no results.

**Cost.** Firecrawl **150 credits** (76 new searches; 75 at 2 credits each plus
one 0-result search at 0; **24 of the 100** primary searches were cache hits)
and SearchApi **19 credits** (19 new requests at 1 credit; **1 of 20** fallback
requests was a cache hit). Total new spend **169 credits**, matching the cache
growth (41 → 136 entries, 80 → 249 summed `creditsUsed`). Cached rows still
carry their original `creditsUsed` in the cache, so the run's own spend is the
script's "credits used this run" line, not the stored field.

**Distributions (n = 100).** `recommendation` — confirm 67, change 25,
backfill 2, no_evidence 6 (0 unknown). `venue_format` — fixed_premises 94,
permanent_market_unit 2, temporary_stall 2, unknown 1, blank 1; **5** rows had
`venue_format_conf < 0.6`. `needs_review` — **26 true / 74 false** (all 14
cap-skipped rows are among the true set, confirming the fix). `fallback_triggered`
20, `fallback_skipped` (cap) 14, `provider_used` searchapi 13 / firecrawl 87.
One row had 0 results (`Antepeliler`), one had `firecrawl_error="fallback:
fallback returned no results"` (`Al-Kouther Food`). No duplicate `(name,
street)`, no non-food venues, 4 blank-address rows (query falls back to
name+street+borough+London).

**Spot-check.** `Amigo Mexican Grill` (`83 Brick Lane`, an "Upmarket" food
hall) → `temporary_stall` 0.64 / `is_permanent` 0.34 from `"...visit our stall
at Upmarket on weekend"`; `Arepazo Bros.` (`West Yard, Camden Lock Place`) →
`temporary_stall` 0.24 but `is_permanent` 0.70, and its `venue_format_conf`
0.24 is **not** folded into `needs_review` (which tracks cuisine only) — a
known gap; `A'DO'RE Fritto` (`Unit M 196 Hawley Wharf`) → `permanent_market_unit`
0.52 from `"UNIT M196, Water lane Hawley Wharf London"` + `"Camden Market"`;
`Argentinian Grill` (`Unit 1 Wharf Kitchen, 45 Bank Street`) →
`permanent_market_unit` 0.69. Cuisine reads looked right in all four.
Systematic notes: many `needs_review` rows are cafe/coffee specifics scoring
0.3–0.55 against the 0.6 `--min-specific-conf`; the fallback cap (20) was
reached, leaving 14 low-confidence rows unretried (correctly flagged); a
couple of market-hall venues have a Choice/Noul disagreement (e.g. Arepazo
`temporary_stall` vs `is_permanent` 0.70) that the confidence gate should
catch before any automated use.

### Full-scale chunk 2 — next 100 rows + `format_needs_review` backfill (2026-12-01)

Added the `format_needs_review` column (rule above) and backfilled the existing
100 chunk-1 rows in place from their stored `venue_format`,
`venue_format_conf`, `is_permanent` (all other columns and row order
preserved): **6 true / 94 false**. (One chunk-1 row is a no-evidence row with
blank format fields; the backfill rule — blank `venue_format` ⇒ true — marks it
true, whereas a live chunk-2 no-evidence row stays **blank** because
`judge_venue_format()` never runs. Both follow the stated rule; the difference
is intended.)

Then ran the next chunk with the same resumable command (`--skip-existing`
skipped the 100 chunk-1 rows):

```
uv run scripts/resolve_cuisine_web.py \
  --provider firecrawl --fallback-provider searchapi_ddg --max-fallbacks 20 \
  --venue-format --skip-existing --limit 100 \
  --out results/cuisine_web_resolutions_full.csv \
  --workers 3 --rpm 8 --no-scrape
```

**100 selected / 100 processed**, output **200 total rows**, exit 0, **14 m 55 s**
wall clock. No persistent `429`s and no HTTP errors; the only two
`firecrawl_error` values were `fallback: fallback returned no results`
(`Be'La Cafe`, `Biddle Bros Bar`).

**Cost.** Firecrawl **194 credits** (97 paid primary searches × 2; **3**
zero-result searches at 0) and SearchApi **20 credits** (20 new fallback
requests at 1 each, exactly the `--max-fallbacks 20` cap). **0 cache hits** —
every fetch was new; the 120 requests produced **119 distinct** cache entries
(136 → 255) because the two `Booking Office 1869` rows share one query key
(the duplicate was fetched twice, wasting 2 Firecrawl credits). Cache growth
matches the credit accounting exactly.

**Distributions (n = 100 new rows).** `recommendation` — confirm 44, change 33,
no_evidence 22, backfill 1 (0 unknown). `venue_format` — fixed_premises 95,
temporary_stall 1, unknown 1, blank 3; **4** rows had `venue_format_conf < 0.6`.
`format_needs_review` — **4 true / 93 false / 3 blank** (the 3 blanks are the
zero-result rows where the format call never ran). `needs_review` — 43 true /
57 false. `fallback_status` — not_needed 59, skipped_cap 21, attempted 20;
`provider_used` firecrawl 93 / searchapi_ddg 7; 20 fallback triggers. Zero-result
rows: `Baraka Eatery`, `Beans & Bbites`, `Bloomsberry Street Kitchen` (3).

**Query-fix check (blank addresses).** 13 of 100 chunk-2 rows have a blank
address. The widened query — `"<name>" <borough> London` when there is no
address **and** no postcode, or `"<name>" <postcode> London` when a postcode
survives — returned 5 results for **12/13** (only `Bloomsberry Street Kitchen`
returned 0). Outcomes for the blank-address set: 5 confirm, 3 change, 5
no_evidence — i.e. the fix anchors the search and gets results, but the
remaining no_evidence rows are the usual cuisine-`unknown` cases, not query
failures. One systematic issue surfaced: `Booking Office 1869` appears twice
(NW1 2AR, one with a blank street and one `Midland Road`), so the same query is
fetched twice for two output rows; de-duplicating on query (not just
`(name, street)`) would save a request.

**Examples (chunk 2 unless noted).**

| kind | name | address | cuisine family/specific (conf) | provider_used | venue_format (conf) | is_permanent | format_needs_review |
|---|---|---|---|---|---|---|---|
| change | Barbican Cafe | (blank; Lever Street) | cafe_dessert / breakfast (0.92/0.58) | firecrawl | fixed_premises (0.99) | 0.92 | false |
| backfill | Barrio East Limited | 141-143 Shoreditch High Street E1 6JE | latin_american / unknown (0.82/0.71) | firecrawl | fixed_premises (1.00) | 0.96 | false |
| confirm | Baretto Coffee | 37 Tottenham Street W1T 4RU | cafe_dessert / coffee (0.99/0.58) | searchapi_ddg | fixed_premises (0.97) | 0.90 | false |
| permanent_market_unit (chunk 1) | A'DO'RE Fritto | Unit M 196 Hawley Wharf, Water Lane NW1 8JZ | italian / italian (1.00/0.56) | firecrawl | permanent_market_unit (0.52) | 0.86 | true |
| temporary_stall | Bombay Boy | 1 Admirals Way E14 9SN | indian_south_asian / unknown (0.63/0.56) | firecrawl | temporary_stall (0.48) | 0.30 | true |
| format_needs_review=true | Be-oom | 27 Exmouth Market EC1R 4QL | cafe_dessert / tea (0.67/0.70) | firecrawl | fixed_premises (0.55) | 0.80 | true |

**Assessment.** Still working as expected: the cascade cap held at exactly 20
SearchApi requests, `format_needs_review` cleanly flags low-confidence/unknown/
Choice-Noul-disagreement format calls while leaving un-assessed rows blank, and
the 19 of 22 `no_evidence` rows that *did* return results are all
cuisine-`unknown` (relevant food venue, evidence never names a cuisine) rather
than retrieval failures. Before chunk 3: (1) de-duplicate identical queries to
avoid the `Booking Office 1869` double-fetch; (2) the `no_evidence`-but-relevant
tail is now the dominant bucket — consider a `--scrape` pass or accepting it;
(3) the fallback cap of 20 still leaves ~21 low-confidence rows unretried per
100 (all correctly flagged `needs_review`).

### Full-scale chunk 3 — next 100 rows + dedup + targeted scrape (2026-12-01)

Same resumable command as chunk 2 plus the targeted scrape:

```
uv run scripts/resolve_cuisine_web.py \
  --provider firecrawl --fallback-provider searchapi_ddg --max-fallbacks 20 \
  --venue-format --scrape-low --max-scrapes 20 \
  --skip-existing --limit 100 \
  --out results/cuisine_web_resolutions_full.csv \
  --workers 3 --rpm 8 --no-scrape
```

**100 selected / 100 processed**, output **300 total rows**, exit 0, **15 m 56 s**
wall clock (956 s). The first invocation crashed after 93 s on a missing
`scrape_credits["new"]` counter; the fix was one dict key, the run was repeated,
and every cache entry was reused (see cost table for the extra spend).

**Dedup.** Chunk 3 happened to contain **0 duplicate queries** (the two
`Booking Office 1869` rows were already in chunk 2 and skipped). The
single-flight guard was verified directly: 4 threads calling `fetch_results` on
the literal `"Booking Office 1869" NW1 2AR London` query (mocked HTTP) made
**1** network call (1 new, 3 cached); a general 5-thread test made 1 call too.
The cache file grew **255 → 375 entries (+120)**, exactly the **120 new fetches**
(100 primary + 20 fallback); a duplicate fetch would have produced fewer
entries than fetches.

**Cost.**

| item | final run | aborted attempt | session total |
|---|---|---|---|
| Firecrawl search credits | 184 | 12 | **196** |
| Firecrawl scrape credits | 17 | 2 | **19** |
| SearchApi credits | 16 | 4 | **20** |

Final-run searches: **93 new primary + 7 cache hits**, **16 new fallback + 4
cache hits**. The aborted attempt's 11 entries (7 primary + 4 fallback) are the
final run's 11 cache hits. Scrape: final run used **20 slots** — 19 `attempted`
(17 live successes + the 2 cached aborted Briki / BRIOCHE BLOOM pages) and 1
`failed` (Cafe Cactus, HTTP 500) — plus 8 `skipped_cap`; across the session that
is **20 live scrape requests** (18 final + 2 aborted), **19 scrape credits /
19 cached pages**, one failure. Total Firecrawl spend 196 + 19 = **215**
credits, SearchApi **20**, Jev 235 new cache entries.

**Distributions (n = 100 new rows).** `recommendation` — confirm 56, change 38,
no_evidence 6 (**0 backfill, 0 unknown**). `venue_format` — fixed_premises 95,
temporary_stall 2, permanent_market_unit 1, blank 2; **5** with
`venue_format_conf < 0.6`. `format_needs_review` — **5 true / 93 false / 2
blank**. `needs_review` — 25 true / 75 false. `fallback_status` — not_needed
62, attempted 20, skipped_cap 18. `scrape_status` — not_needed 70, attempted
19, skipped_cap 8, failed 1, blank 2. `provider_used` — firecrawl 88 /
searchapi_ddg 12. Zero-result rows: `British Library restaurant`,
`Bursa Kebab Evi` (both blank-address queries, so 2 blank `scrape_status`);
**0** non-empty `firecrawl_error`; the only `scrape_error` is Cafe Cactus.

**Scrape effectiveness.** Of 19 `attempted` rows, **7** scraped judgments won
`choose_better` and **12** kept the original. The 7 won rows: 3 cuisine-label
changes (Cafe Metro family `unknown → cafe_dessert`; Briki specific `coffee →
greek`; Burr & Co specific `cafe → coffee`) and 4 same-label confidence gains
(Cafe Marrone 0.58 → 0.84, Cafe Palestina 0.55 → 0.61, Caffe 43 0.34 → 0.38,
Cafe Saffron 0.92 → 0.93). No specific went `unknown → known`; one family did.
Impact: 2 recommendations flipped (`change → confirm`: Briki, Burr & Co) and 5
`needs_review` flipped true → false (Cafe Marrone, Cafe Metro, Cafe Palestina,
Briki, Burr & Co). Caffe 43 and Cafe Saffron stayed low-confidence (Cafe
Saffron's relevance actually fell 0.45 → 0.39, so `no_evidence` is retained).
**0 empty**, 1 failed.

Four scrape examples (verbatim markdown that justified the call):

| venue | cuisine before → after (conf) | scrape_status | scraped fragment |
|---|---|---|---|
| Briki | mediterranean/coffee (0.68/0.28) → mediterranean/**greek** (0.54/0.65); change → confirm | attempted | `"Enjoy our signature coffees, the Greek freddo classics, with freshly baked filo pastries, small plates, and a variety of cakes and desserts."` |
| Burr & Co | cafe_dessert/**cafe** (0.89/0.39) → cafe_dessert/**coffee** (0.92/0.62); change → confirm | attempted | `"- Cuisine: coffee shop"` |
| Cafe Metro | **unknown**/middle eastern (0.30/0.75) → **cafe_dessert**/middle eastern (0.38/0.75) | attempted | `"[#158 of 2,139 Coffee & Tea Spots in London]…[Cafe]…"` (Tripadvisor) |
| Cafe Palestina | turkish_middle_eastern/middle eastern (0.81/0.55) → (0.85/0.61); needs_review true → false | attempted | `"## Visit us in Camden, North London for Palestinian food, crafts and regular events."` |

**Examples (chunk 3).**

| kind | name | address | current → Jev cuisine (conf) | recommendation | venue_format (conf) | scrape_status |
|---|---|---|---|---|---|---|
| change | CAFE DE NATA | 209-210 Chalk Farm Road NW1 8AB | cafe_dessert/cafe → cafe_dessert/portuguese (0.99/0.99) | change | fixed_premises (0.92) | not_needed |
| backfill | — (none this chunk) | — | — | — | — | — |
| permanent_market_unit | Cafe Caribbean | SP4 Unit D Old Spitalfields Market | african_caribbean/caribbean → african_caribbean/caribbean (0.97/0.93) | confirm | permanent_market_unit (0.72), is_permanent 0.79 | not_needed |
| scrape-aided | Briki | 67 Exmouth Market EC1R 4QL | mediterranean/greek → mediterranean/greek (0.54/0.65), was coffee (0.28) | change → confirm | fixed_premises (0.92) | attempted |

**Assessment.** Targeted scraping is useful but modest: 7/19 weak judgments
improved, and it fixed a few high-value cases a snippet could not (Briki's menu
says Greek, Burr & Co's listing says coffee shop, Cafe Metro's Tripadvisor page
says Coffee & Tea). The remaining 12 scraped pages merely repeated the snippet
verdict, and Cafe Saffron's low relevance is a *wrong-page* problem scraping
cannot fix. Dedup is working and costs nothing when queries are unique. Before
chunk 4: (1) keep `--scrape-low --max-scrapes 20` (≈1 credit per weak row,
cheap relative to search); (2) consider scraping even when the *first* provider
is weak but before the search fallback, or accept the cascade order; (3) the
`no_evidence`-but-relevant tail remains the dominant bucket (6/100 here, mostly
thin addresses or generic "restaurant" pages); (4) the fallback cap (20) still
leaves 18 low-confidence rows unretried per 100, all flagged `needs_review`.


### Full-scale chunk 4 — next 100 rows, budget rebalanced to scraping (2026-12-01)

SearchApi was treated as scarce and Firecrawl scraping as abundant: the same
resumable command but the fallback cap halved (`--max-fallbacks 10`) and the
targeted scrape kept at its full cap (`--scrape-low --max-scrapes 20`):

```
uv run scripts/resolve_cuisine_web.py \
  --provider firecrawl --fallback-provider searchapi_ddg \
  --max-fallbacks 10 \
  --venue-format \
  --scrape-low --max-scrapes 20 \
  --skip-existing --limit 100 \
  --out results/cuisine_web_resolutions_full.csv \
  --workers 3 --rpm 8 --no-scrape
```

**100 selected / 100 processed** (the existing **300** rows were skipped),
output **400 total rows**, exit 0, **612 s** (10 m 12 s) wall clock for the
authoritative run. The command was accidentally killed by a 120 s shell timeout
three times before the final run; each aborted attempt cached its in-flight
searches/scrapes (all reused by the final run), so the session cost is reported
separately below.

**Cost.**

| item | final run | aborted attempts (×3) | session total |
|---|---|---|---|
| Firecrawl search credits | 122 (61 paid searches) | 74 (37 paid searches) | **196** |
| Firecrawl scrape credits | 17 (17 live, 2 cache hits) | 2 | **19** |
| SearchApi credits | 3 (3 new) | 7 | **10** |
| 0-result Firecrawl searches | 0 new | 2 (at 0 credits) | 2 |

Final-run cache hits: primary Firecrawl **39/100**, SearchApi fallback **7/10**
slots, scrape **2** of the 19 attempted pages. The cache file grew
**375 → 485 entries (+110 = 100 Firecrawl + 10 SearchApi)** — exactly the new
fetches, 39 + 7 of which the final run read from the aborted attempts' cache.
**225 new Jev cache entries.** Session Firecrawl spend 196 + 19 = **215**
credits, SearchApi **10**. No HTTP errors from either search provider and no
`429`s; the only scrape failure was `Clapton Table` (HTTP **403** — the site is
unsupported by Firecrawl, *not* a 400/404 contract error, so scraping stayed
enabled for the run).

**Distributions (n = 100 new rows).** `recommendation` — confirm 60, change 28,
no_evidence 9, backfill 3 (0 unknown). `venue_format` — fixed_premises 96,
permanent_market_unit 1, temporary_stall 1, blank 2; **2** rows had
`venue_format_conf < 0.6` (`Chaiiwala` 0.55, `Chop'd` 0.52).
`format_needs_review` — **2 true / 96 false / 2 blank**. `needs_review` — 27
true / 73 false. `fallback_status` — not_needed 66, skipped_cap 24, attempted
10; **10 fallback triggers** (the cap held exactly), `provider_used` firecrawl
93 / searchapi_ddg 7. `scrape_status` — not_needed 71, attempted 19,
skipped_cap 7, failed 1, blank 2. `current_matches_jev` — true 60, false 31,
blank 9. Zero-result rows: `Chesnut Cafe` and `Chicken Cottage` (both blank
format/scrape). **0** non-empty `firecrawl_error`; the only `scrape_error` is
`Clapton Table`. 7 blank-address rows, all handled by the widened query.

**Scrape effectiveness.** Of the **19** `attempted` scrapes, **12** scraped
judgments won `choose_better` and 7 kept the original. Of those, **3 changed a
cuisine label**, **3 flipped the recommendation**, and **2 cleared
`needs_review`** (`Coffee Matters`, `City Kebab`). **0 empty**, **1 failed**
(`Clapton Table` HTTP 403). The two "wins" that hurt are systematic: both kept
a `specific=unknown` but a *higher* specific-confidence, so `choose_better`
preferred them even though their family fell to `unknown`, turning a `confirm`
into a `no_evidence` (`Cinnamon Village`, `Cleopatra Restaurant & Shisha
Lounge`). `choose_better` ranked specific confidence even for an unknown
specific, where that confidence means "confidence it is unknown". **Fixed and
re-evaluated below.**

Three examples (verbatim scraped fragments):

| venue | cuisine before → after (conf) | scrape_status | scraped fragment |
|---|---|---|---|
| Coffee Corner | cafe_dessert/**cafe** (1.00/0.43) → cafe_dessert/**coffee** (0.99/0.44); change → confirm | attempted | `"This is a superb little coffee shop full of interesting people and stimulating background music."` |
| Coffee Matters | cafe_dessert/greek (0.87/0.54) → (0.81/**0.80**); needs_review true → false | attempted | `"COFFEEMATTERS — Specialty Coffee & Greek Brunch in Brick Lane, London"` / `"Specialty coffee, homemade bakes & Greek warmth…"` |
| Cinnamon Village | turkish_middle_eastern/**unknown** (0.35/0.60) → **unknown**/unknown (0.33/**0.71**); confirm → **no_evidence** (degraded) | attempted | `"Restaurant/Cafe/Canteen"` (the scraped FHRS page carried no cuisine signal, but a higher unknown-specific confidence made it win) |

**Examples (chunk 4).**

| kind | name | address | current → Jev cuisine (conf) | provider_used | venue_format (conf) | is_permanent | scrape_status |
|---|---|---|---|---|---|---|---|
| change | Caprinos Pizza | 324 Burdett Road, London | chicken_burgers/fried chicken → italian/pizza (0.91/0.98) | firecrawl | fixed_premises (1.00) | 0.96 | not_needed |
| backfill | Climpson's Arch | Helmsley Place | (blank) → british_irish/british (0.86/0.67) | firecrawl | fixed_premises (0.89) | 0.89 | not_needed |
| permanent_market_unit | Creperie and Juice Bar | 601-602 The Stables Market, Chalk Farm Road | cafe_dessert/crepes → cafe_dessert/crepes (0.64/0.44) | firecrawl | permanent_market_unit (0.76) | 0.86 | skipped_cap |
| temporary_stall | CHI CHI + THE PASTA FAMILY | outside, 4 Crispin Place | italian/italian → italian/unknown (0.80/0.75) | firecrawl | temporary_stall (0.79) | 0.16 | not_needed |
| scrape-aided | Coffee Matters | 157 Bethnal Green Road, London | cafe_dessert/coffee → cafe_dessert/greek (0.81/0.80) | firecrawl | fixed_premises (0.99) | 0.94 | attempted |
| needs_review | Caravan Exmouth Market | 11-13 Exmouth Market, EC1R 4QD | cafe_dessert/breakfast → cafe_dessert/international (0.44/0.50) | firecrawl | fixed_premises (0.81) | 0.90 | attempted |

**Assessment.** The budget rebalance held: the smaller fallback cap spent only
**3 new SearchApi credits** in the authoritative run (7 of the 10 slots were
cache hits from the aborted attempts) while scraping absorbed the low-confidence
tail (19 pages). Scraping is again modest but real (12/19 wins, 3 label changes,
2 review clears), and it is now cheap enough to keep as the default
low-confidence resolver while SearchApi is scarce. Before chunk 5: (1) the
`choose_better` unknown-specific quirk should rank *family-known* above a higher
"unknown" confidence, otherwise a scrape can demote a correct `confirm` to
`no_evidence`; (2) the 24 cap-skipped low-confidence rows are correctly flagged
`needs_review` but unretried — expect them to stay weak; (3) two zero-result
rows and one 403-blocked scrape remain the only retrieval failures.

### `choose_better` family-known fix + targeted re-evaluation (2026-12-01)

Chunk 4 surfaced a routing bug in `choose_better`: it compared
`specific_conf` even when **both** specifics were `unknown`, so a scraped
judgment with `family=unknown` (high confidence that the specific is unknown)
could beat the pre-scrape judgment that had a **known family**, degrading a
`confirm` to `no_evidence`. The fix adds `_family_known(j) = j["family"] not in
("", "unknown", None)` and puts **family-known-above-family-unknown** at the
top of the precedence; `specific_conf` is now compared only when both specifics
are actually known. Function name, call sites and cache keys
(`state`/`questions`/`model`) are unchanged, so all cached judgments stay valid.

Re-evaluated the affected rows (`scrape_status=attempted` **and** a known
`first_family` **and** a final family of ""/`unknown`): exactly **two**, both
from chunk 4. No row had a known `first_specific` degrade to unknown. They were
removed from `results/cuisine_web_resolutions_full.csv` (398 rows kept, header
and column order unchanged) and replayed with the fixed code and the **same
settings** (`--names ... --skip-existing --limit 5 --provider firecrawl
--fallback-provider searchapi_ddg --max-fallbacks 10 --venue-format
--scrape-low --max-scrapes 20 --workers 2 --rpm 8 --no-scrape`). `--names
"Cinnamon Village"` over-matches (Blackstock Road + Fortess Road + a duplicate);
the Fortess Road rows were already in `--out`, so `--skip-existing` left exactly
the two intended rows.

| venue | before (family/specific, conf) | after (family/specific, conf) | rec before → after | needs_review |
|---|---|---|---|---|
| Cinnamon Village (Blackstock Road) | unknown/unknown (0.33/0.71) | cafe_dessert/cafe (0.64/0.49) | no_evidence → **change** | true → true |
| Cleopatra Restaurant & Shisha Lounge (Turnpike Lane) | unknown/unknown (0.40/0.90) | other/unknown (0.43/0.87) | no_evidence → **confirm** | true → true |

**Cost caveat — not free.** The task expected ~0 new credits, but both rows
carried `fallback_status=skipped_cap` from chunk 4: the global `--max-fallbacks
10` cap had already been consumed, so their SearchApi fallback searches were
**never cached**. Replaying with the same settings therefore let the fallback
run: the first pass spent **2 new SearchApi credits + 1 new Firecrawl scrape
credit** (the failed-cap rows' fallback became the chosen provider for Cinnamon
Village, so its scrape hit a fresh URL). A second identical replay — caches now
warm — showed **0 new Firecrawl search / 0 new SearchApi / 0 new scrape
credits** (all cache hits) and was **byte-identical**, confirming idempotency.
Row count stayed **400**; `python3 -m py_compile` clean; no HTTP errors.

Worth noting: the fix also corrects the **fallback** step, and a third
family-known→unknown row exists — `Berginese` (Reuters Plaza), degraded by the
fallback (not the scrape), so it was outside the instructed
`scrape_status=attempted` scope and left unchanged. A future replay of it would
be fully cached (`fallback_status=attempted` originally) and would restore its
`mediterranean` family.

### Berginese fallback replay (2026-12-01)

Scanned the full 400-row output for **fallback**-degraded rows
(`fallback_status=attempted` **and** known `first_family` **and** final
`jev_cuisine_family` ""/`unknown`, or known `first_specific` degraded to
unknown): exactly **one** — `Berginese` (3 Reuters Plaza, Reuters Plaza, Tower
Hamlets). No row had a known `first_specific` degrade. Removed the row (399
kept, header/column order intact) and replayed with the same settings
(`--names "Berginese" --skip-existing --limit 1`, same provider/fallback/
venue-format/scrape flags).

| venue | before (family/specific, conf) | after (family/specific, conf) | rec before → after | needs_review |
|---|---|---|---|---|
| Berginese (Reuters Plaza) | unknown/unknown (0.32/0.76), via SearchApi fallback | mediterranean/unknown (0.38/0.75), via Firecrawl primary | no_evidence → **confirm** | true → true |

Output back to **400 rows**; all other rows byte-identical; a second replay was
fully cached (**0/0/0**) and byte-identical (same sha256); `py_compile` clean.

**Credit caveat — 1 scrape, not 0.** The task expected 0 new credits because
`fallback_status=attempted` should have warmed both search caches. Firecrawl
primary and SearchApi fallback were indeed cache hits (**0 search credits**),
but the fix flips the chosen judgment from the fallback (whose `best_url` was
`pulled.coffee`) to the primary (whose `best_url` is a `mapy.com` OSM page), so
the targeted scrape targeted a **never-scraped URL** and spent **1 Firecrawl
scrape credit**. That scrape did not win `choose_better` (cuisine stayed
`mediterranean` from the primary); it only populated `scrape_status=attempted`.
Side effect: `venue_format_conf` fell 0.89 → 0.39 (`format_needs_review`
false → true) because the format judgment is now made over the primary's
result set rather than the fallback's — inherent to the corrected chosen
provider, not the scrape.

### Full-scale chunk 5 — next 100 rows, fallback cap 8 (2026-12-02)

Same resumable command, with the SearchApi fallback rationed further
(`--max-fallbacks 8`) and the targeted scrape kept at `--max-scrapes 20`:

```
uv run scripts/resolve_cuisine_web.py \
  --provider firecrawl --fallback-provider searchapi_ddg \
  --max-fallbacks 8 \
  --venue-format \
  --scrape-low --max-scrapes 20 \
  --skip-existing --limit 100 \
  --out results/cuisine_web_resolutions_full.csv \
  --workers 3 --rpm 8 --no-scrape
```

**100 selected / 100 processed** (the existing **400** rows were skipped),
output **500 total rows**, exit 0. The run was launched in the background and
polled in short (<120 s) calls, so no tool-timeout abort occurred. The **first
background attempt ran ~14 min and then crashed** on a single transient
`TypeSafeAPITimeoutError: Request timed out (timeout=90)` raised inside
`judge_cuisine`; because the CSV is written only after `pool.map` completes, the
output file was left at 400 rows even though every search/scrape/Jev judgment
had already been cached. One retry with **identical settings** completed in
**~2 s** (all cached) and wrote the 500-row file; exit 0, no traceback.

**Cost.**

| item | failed attempt (new) | cached retry | credits |
|---|---|---|---|
| Firecrawl search entries | 98 (of 100 keys; 2 pre-existing) | 0 (100/100 cache hits) | **192** |
| SearchApi fallback entries | 8 | 0 (8/8 cache hits) | **8** |
| Firecrawl targeted scrapes | 19 live (1 failed, 0 credits) | 0 (19 cache hits) | **19** |

The failed attempt appended **106** new `firecrawl_cache` entries
(487 → 593) and **19** new `firecrawl_scrape_cache` entries (40 → 59); the Jev
cache grew **934 → 1151 (+217)**. Two chunk-5 Firecrawl queries (`Dope Thai`,
`El Jugo`, both Leather Lane pitches) were already cached from the venue-format
prototype, so the new spend is **192 Firecrawl search + 19 scrape = 211
Firecrawl** and **8 SearchApi**. The retry was fully cached (**0/0/0**). Cache
hits on the retry: Firecrawl primary **100/100**, SearchApi fallback **8/8**,
scrape **19** of 20 slots. No HTTP search errors and no `429`s.

**Distributions (n = 100 new rows).** `recommendation` — confirm 56, change 37,
no_evidence 6, backfill 1 (0 unknown). `venue_format` — fixed_premises 91,
permanent_market_unit 3, temporary_stall 3, unknown 1, blank 2. **6** rows had
`format_needs_review=true` (`format_needs_review` 6 true / 92 false / 2 blank).
`needs_review` — 27 true / 73 false. `fallback_status` — not_needed 70,
skipped_cap 22, attempted 8; **8 fallback triggers** (the cap held exactly),
`provider_used` firecrawl 94 / searchapi_ddg 6. `scrape_status` — not_needed 71,
attempted 19, skipped_cap 7, failed 1, blank 2. `current_matches_jev` — true 56,
false 38, blank 6. Two zero-result rows: `Dribble Tea`, `Dubai Shwarma` (both
blank format/scrape). **0** non-empty `firecrawl_error`. The only `scrape_error`
is `Damascu Bite`: `HTTP 403: {"success":false,"error":"We apologize for the
inconvenience but we do not support this site. …"}` (unsupported site, not a
400/404 contract error, so scraping stayed enabled).

**Scrape effectiveness.** Of the **19** `attempted` scrapes, **11** scraped
judgments won `choose_better` and 8 kept the original. Of the wins, **4 changed
a cuisine label**, **1 flipped the recommendation**, and **2 cleared
`needs_review`**. **0 empty**, **1 failed** (`Damascu Bite` HTTP 403).

Three examples (verbatim scraped fragments):

| venue | cuisine before → after (conf) | scrape_status | scraped fragment |
|---|---|---|---|
| Daffodil Mulligan | british_irish/**british** (1.00/0.34) → british_irish/**regional** (1.00/0.35); change → change, needs_review true → true | attempted | `"Richard Corrigan's Irish Bar & Restaurant in Shoreditch … big Irish flavours and plenty of craic."` |
| Double Knot Cafe | **unknown**/caribbean (0.27/0.57) → **african_caribbean**/caribbean (0.55/0.92); change → change, needs_review true → false | attempted | Tripadvisor category breadcrumb `"… Caribbean, British …"` |
| Drupe | cafe_dessert/vegetarian (0.80/0.35) → **mediterranean**/mediterranean (0.74/0.80); change → change, needs_review true → false | attempted | `"Inspired by the vibrant cuisines of the Mediterranean and Middle East, our menu …"` |

**Examples (chunk 5).**

| kind | name | address | current → Jev cuisine (conf) | provider_used | venue_format (conf) | is_permanent | scrape_status |
|---|---|---|---|---|---|---|---|
| change | Crudough Pizzeria | Shop, 10 Navigator Square, London | italian/italian → italian/pizza (0.99/0.71) | firecrawl | fixed_premises (0.97) | 0.93 | not_needed |
| backfill | Dolci Lounge | 26 High Road, Wood Green, London | (blank) → turkish_middle_eastern/lebanese (0.88/0.96) | firecrawl | fixed_premises (0.96) | 0.92 | not_needed |
| temporary_stall | Dope Thai | Pitch 31/32, Leather Lane Market, London | southeast_asian/thai → same (1.00/0.98) | firecrawl | temporary_stall (1.00) | 0.27 | not_needed |
| permanent_market_unit | Dutch Pancakes | Upmarket, 83 Brick Lane, London | cafe_dessert/dessert → cafe_dessert/dutch (0.87/0.89) | firecrawl | permanent_market_unit (0.44, format_needs_review true) | 0.79 | not_needed |
| scrape-aided | Double Knot Cafe | 30 Duncan Street, London, N1 8BW | cafe_dessert/cafe → african_caribbean/caribbean (0.55/0.92) | firecrawl | fixed_premises (0.99) | 0.91 | attempted |
| needs_review | Daffodil Mulligan | Basement And Ground Floors, 70-74 City Road, London | other/international → british_irish/regional (1.00/0.35) | searchapi_ddg | fixed_premises (1.00) | 0.97 | attempted |

**Assessment.** The `choose_better` family-known fix held: across all 100 rows,
**0** primary-known-family → final-unknown-family degradations and **0**
primary-known-specific → final-unknown-specific degradations (all 8 fallback
rows either kept or improved their family). The smaller fallback cap keeps
SearchApi spend low (8 credits) while 8 fallbacks still won 6 rows; scraping
absorbed the low-confidence tail (19 pages, 11 wins, 4 label changes). Retrieval
failures remain 2 zero-result rows plus one unsupported-site 403 scrape. Chunk 6
was **not** started. Remaining budget estimate: Firecrawl ≈ 669 − 211 ≈ **458**;
SearchApi ≈ 25 − 8 ≈ **17**.

### Full-scale chunk 6 — next 100 rows (2026-12-02)

Same resumable command, unchanged from chunk 5:

```
uv run scripts/resolve_cuisine_web.py \
  --provider firecrawl --fallback-provider searchapi_ddg \
  --max-fallbacks 8 \
  --venue-format \
  --scrape-low --max-scrapes 20 \
  --skip-existing --limit 100 \
  --out results/cuisine_web_resolutions_full.csv \
  --workers 3 --rpm 8 --no-scrape
```

**100 selected / 100 processed** (the existing **500** rows were skipped),
output **600 total rows**, exit 0, **~18 min 38 s** (1,118 s) in a single
background run — no timeout abort and no retry. The chunk is the **E–G** slice
(Elysee … Gails), so it is almost all cafés and takeaways: no market pitches and
no blank-cuisine input rows.

**Cost.**

| item | new | cache hits | credits |
|---|---|---|---|
| Firecrawl search entries | 100 keys | 0 | **198** (one zero-result search at 0) |
| SearchApi fallback entries | 8 | 0 | **8** |
| Firecrawl targeted scrapes | 18 live (+2 timeouts at 0) | 0 | **18** |

Firecrawl total **216** (198 search + 18 scrape), SearchApi **8**. The caches
grew: `firecrawl_cache` 593 → 701 (**+108** = 100 primary + 8 SearchApi entries,
which share this file), `firecrawl_scrape_cache` 59 → 77 (**+18**), Jev
`jev_cuisine_cache` 1153 → 1377 (**+224**). `searchapi_cache.json` stays at 2
(legacy; live SearchApi entries are keyed inside `firecrawl_cache`). No search
HTTP errors. Two scrapes hit a transient 60 s read timeout and spent nothing:
`Englands Lane Cafe` and `Espresso bar`, both
`request error: HTTPSConnectionPool(host='api.firecrawl.dev', port=443): Read timed out. (read timeout=60)`.
Scraping stayed enabled and used all 20 slots (18 successful + 2 failed).

**Distributions (n = 100 new rows).** `recommendation` — confirm 56, change 32,
no_evidence 12, **backfill 0**. `venue_format` — fixed_premises 98, unknown 1,
blank 1 (**0 temporary_stall, 0 permanent_market_unit**). `format_needs_review`
— 5 true / 94 false / 1 blank (`Fast Food Bar` 0.45, `Five Guys` 0.33,
`Fortune Fried Chicken` 0.20, `Fred` unknown 0.57, `FUNKY SWEET AND SAVOURY`
0.32). `needs_review` — 39 true / 61 false. `fallback_status` — not_needed 55,
skipped_cap 37, attempted 8 (cap held exactly); `provider_used` firecrawl 95 /
searchapi_ddg 5. `scrape_status` — not_needed 57, attempted 18, failed 2,
skipped_cap 22, blank 1. One zero-result row (`Espressio Coffee`, blank
format/scrape); **0** non-empty `firecrawl_error`.

**Scrape effectiveness.** Of the **18** successful `attempted` scrapes, **14**
scraped judgments won `choose_better` and 4 kept the original. Of the wins, **4
changed a cuisine label**, **2 flipped the recommendation**, and **4 cleared
`needs_review`**: Esters, Fantuan London, Fast Food Bar, Fazenda. **0 empty**,
**2 failed** (the timeouts above).

| venue | cuisine before → after (conf) | recommendation | scraped fragment |
|---|---|---|---|
| Fantuan London | east_asian/**taiwanese** (0.99/0.41) → east_asian/**chinese** (0.99/0.70); needs_review true → false | change → **confirm** | `"Chinese Restaurant … On Camden Passage, this ££ Shanghainese restaurant brings Shanghai staples including xiaolongbao, hand-pulled noodles…"` |
| Fika XChange | **unknown**/unknown (0.48/0.35) → **cafe_dessert**/coffee (0.58/0.43); needs_review true → true | no_evidence → **confirm** | `"… a space for connection, community, and conscious specialty tea and coffee … offering specialty coffee…"` |
| Fazenda | cafe_dessert/**unknown** (0.40/0.31) → cafe_dessert/**coffee** (0.75/0.65); needs_review true → false | change → change | `"The coffees are on the bitter side"` (Aldgate café listing) |

**Examples (chunk 6).**

| kind | name | address | current → Jev cuisine (conf) | provider_used | venue_format (conf) | is_permanent | scrape_status |
|---|---|---|---|---|---|---|---|
| change | Frida | 40 Camden High Street | european_other/french → **latin_american/mexican** (1.00/1.00) | firecrawl | fixed_premises (1.00) | 0.96 | not_needed |
| backfill | — *(none this chunk)* | — | — | — | — | — | — |
| temporary/permanent market | — *(none this chunk)* | closest: Fred (blank address) | cafe_dessert/ice cream → unknown/unknown (0.87/0.95) | firecrawl | **unknown** (0.57, format_needs_review true) | 0.60 | skipped_cap |
| scrape-aided | Fantuan London | 25 Camden Passage, London, N1 8EA | east_asian/taiwanese → east_asian/chinese (0.99/0.70); change → confirm | firecrawl | fixed_premises (0.95) | 0.91 | attempted |
| needs_review | Fanny's Bar | 92 Stoke Newington High Street | turkish_middle_eastern/kebab → **unknown/unknown** (0.89/0.96); no_evidence | firecrawl | fixed_premises (0.99) | 0.95 | attempted |

**Assessment.** The `choose_better` family-known fix again held: across all 100
rows, **0** primary-known-family → final-unknown-family and **0**
primary-known-specific → final-unknown-specific degradations (the 8 fallbacks
kept or improved the family). One new systematic pattern appeared: **11 rows
with a known current label ended at `unknown/unknown` → `no_evidence`** (Fanny's
Bar, Fantasy, Fare Restaurant + Bar, Farmer J Ltd. Holborn, Five Four Ate,
Floral Hall, Four Seasons Express, Fred, Fredericks Restaurant, GAIA, Gaia
Bistro). Their *primary* judgment was already high-confidence `unknown`, so the
fix is not at fault — the result pages simply do not state a cuisine — and all
11 are `needs_review=true`. Four were scraped and stayed unknown. This evidence
gap is what lifted `no_evidence` from 6 to 12 and left **0 backfill / 0 market
units** in this alphabetical slice, not a regression. Chunk 7 was **not**
started. Remaining budget estimate: Firecrawl ≈ 458 − 216 ≈ **242**; SearchApi
≈ 17 − 8 ≈ **9**. One more 100-venue chunk is affordable but tight (~216–220
Firecrawl: 100 paid searches + up to 20 scrapes) and within the 8-credit
SearchApi cap.

### Full-scale chunk 7 — next 100 rows, G–H slice (2026-12-02)

Same resumable command, unchanged from chunks 5–6:

```
uv run scripts/resolve_cuisine_web.py \
  --provider firecrawl --fallback-provider searchapi_ddg \
  --max-fallbacks 8 \
  --venue-format \
  --scrape-low --max-scrapes 20 \
  --skip-existing --limit 100 \
  --out results/cuisine_web_resolutions_full.csv \
  --workers 3 --rpm 8 --no-scrape
```

**100 selected / 100 processed** (the existing **600** rows were skipped; the
1,901-row inventory de-duplicates to a 1,732-row candidate pool, and this chunk
is candidates 601–700), output **700 total rows**, exit 0, **~15 m 58 s**
(958 s) in a single background `nohup` run — no timeout abort, no retry. The
slice runs `GAILS'S BAKERY/KINGS CROSS … Hanna Maria` and is **chain-dense**
(many `Greggs` and `German Doner Kebab` branches), which drives the high
`change` count below.

**Cost.**

| item | new | cache hits | credits |
|---|---|---|---|
| Firecrawl search entries | 100 keys | 0 | **200** (100 × 2, 0 zero-result) |
| SearchApi fallback entries | 8 | 0 | **8** |
| Firecrawl targeted scrapes | 19 live | 0 | **19** |

Firecrawl total **219** (200 search + 19 scrape), SearchApi **8**. The caches
grew: `firecrawl_cache` 701 → 809 (**+108** = 100 primary + 8 SearchApi
entries), `firecrawl_scrape_cache` 77 → 96 (**+19**), Jev
`jev_cuisine_cache` 1377 → 1604 (**+227**). `searchapi_cache.json` stays at 2
(legacy). No search HTTP errors, no `429`s, and **no 402 / insufficient-credit
errors** from either provider. All 100 primary searches returned results
(200 credits = 100 × 2; **0 zero-result**). The only scrape failure is
`Ground Control`:
`HTTP 403: {"success":false,"error":"We apologize for the inconvenience but we
do not support this site. …"}` (unsupported site, not a 400/404 contract error,
so scraping stayed enabled; 0 credits).

**Distributions (n = 100 new rows).** `recommendation` — confirm 54, change 42,
no_evidence 4, **backfill 0**. `venue_format` — fixed_premises 95,
permanent_market_unit 2, unknown 2, temporary_stall 1 (no blanks).
`format_needs_review` — **5 true / 95 false** (4 with `venue_format_conf < 0.6`:
`German Doner Kebab` 0.36, `Giuseppe's Tiramisu` 0.31, `GNOCCHI BAR` 0.31,
`Greggs` 0.32). `needs_review` — 21 true / 79 false. `fallback_status` —
not_needed 72, skipped_cap 20, attempted 8 (cap held exactly); `provider_used`
firecrawl 94 / searchapi_ddg 6. `scrape_status` — not_needed 76, attempted 19,
skipped_cap 4, failed 1. `current_matches_jev` — true 54, false 43, blank 3.
**0** zero-result rows and **0** non-empty `firecrawl_error`.

**Scrape effectiveness.** Of the **19** `attempted` scrapes, **9** scraped
judgments won `choose_better`, **2 changed a cuisine label**, **1 flipped the
recommendation**, and **3 cleared `needs_review`** (`Greens and Beans`,
`Greggs` Leather Lane, `GREGGS PLC` Euston). **0 empty**, **1 failed**
(`Ground Control` HTTP 403). "Won" is measured against the **pre-scrape chosen**
judgment: for `provider_used=firecrawl` rows that is the primary `first_*`
tuple, and for the two `provider_used=searchapi_ddg` attempted rows
(`Gallipoli`, `Giovanni's`) the fallback judgment was reconstructed from the
caches. Counting only against the primary `first_*` would give won = 10 /
label changes = 3, because `Giovanni's` family change is a **fallback** win,
not a scrape win.

| venue | cuisine before → after (conf) | recommendation | scraped fragment |
|---|---|---|---|
| Greens and Beans | other/**salad** (0.49) → **cafe_dessert**/salad (0.65); needs_review true → false | confirm → confirm | `"Coffee shop and salad bar on Museum Street serving fresh salad platters, hot dishes and coffee, close to the British Museum."` |
| Gospel Oak Cafe | cafe_dessert/**cafe** (0.32) → **british_irish/british** (0.56/0.39) | confirm → **change** | `"## Business type\n\nRestaurant/Cafe/Canteen"` (FHRS page — see caveat below) |
| Greggs (Leather Lane) | cafe_dessert/bakery (0.59) → cafe_dessert/bakery (**0.63**); needs_review true → false | change → change | `"## Holborn, 81 Leather Ln\n\n81/81A Leather Lane , EC1N 7TS"` (brand shop page) |

Caveat: `Gospel Oak Cafe`'s scrape-driven specific change to `british` is **not
visibly supported** by the scraped FHRS page (it only says
"Restaurant/Cafe/Canteen"), so this looks like a weak scrape-induced specific;
its `specific_conf` 0.39 keeps `needs_review=true`, which correctly flags it.

**Examples (chunk 7).**

| kind | name | address | current → Jev cuisine (conf) | provider_used | venue_format (conf) | is_permanent | scrape_status |
|---|---|---|---|---|---|---|---|
| change | Hainan House | 88 Upper Street, London, N1 0NP | chicken_burgers/fried chicken → **east_asian/chinese** (0.97/0.87) | firecrawl | fixed_premises (1.00) | 0.96 | not_needed |
| backfill | — *(none this chunk)* | — | cumulative example: Dolci Lounge, 26 High Road, Wood Green → **turkish_middle_eastern/lebanese** (0.88/0.96) | firecrawl | fixed_premises (0.96) | 0.92 | not_needed |
| permanent_market_unit | German Doner Kebab | 2 Nags Head Centre, 402-406 Holloway Road, N7 6PZ | turkish_middle_eastern/kebab → same (0.98/0.82) | firecrawl | **permanent_market_unit** (0.36, format_needs_review true) | 0.93 | not_needed |
| temporary_stall | GNOCCHI BAR | West Yard, Camden Lock Place, NW1 8AF | italian/italian → same (1.00/0.91) | firecrawl | **temporary_stall** (0.31, format_needs_review true) | 0.52 | not_needed |
| scrape-aided | Greens and Beans | Unit 2, 19 Museum Street, WC1A 1JN | other/salad → **cafe_dessert**/salad (0.61/0.65); needs_review true → false | firecrawl | fixed_premises (0.96) | 0.94 | attempted |
| needs_review | Hand of Glory | 240 Amhurst Road, E8 2BS | chicken_burgers/burger → **unknown/unknown** (0.47/0.91); no_evidence | firecrawl | fixed_premises (1.00) | 0.96 | skipped_cap |

**Assessment.** The `choose_better` family-known fix again held: across all 100
rows, **0** primary-known-family → final-unknown-family and **0**
primary-known-specific → final-unknown-specific degradations (the 8 fallback
rows kept or improved their family). The four `no_evidence` rows are
`Gallipoli Bistro / Gallipoli Again`, `Good To Go`, `Greggs` (Globe Town Market
Square) and `Hand of Glory`; all are `needs_review=true`, and two of them
(`Gallipoli`, `Hand of Glory`) have a known current label but no cuisine stated
on the result pages — the same evidence-gap pattern as chunk 6, not a routing
bug. No credit/payment errors; the only retrieval failure is the one
unsupported-site 403 scrape. **Budget is effectively exhausted:** after this
chunk, remaining estimate ≈ **23 Firecrawl** and ≈ **1 SearchApi**, which is
not enough for another 100-row chunk (it needs ~220 Firecrawl and up to 8
SearchApi). Chunk 8 was **not** started.

**Cumulative (all 700 rows).** `recommendation` — confirm **395**, change
**236**, no_evidence **62**, backfill **7**. `provider_used` — firecrawl
**644**, searchapi_ddg **56**. `venue_format` — fixed_premises **664**,
temporary_stall **10**, permanent_market_unit **9**, unknown **6**, blank
**11**. `needs_review=true` **208**; `format_needs_review=true` **34** (blank
10). Rows whose chosen cuisine differs from current (`change`) **236**; still
`no_evidence` **62**; tagged `temporary_stall` + `permanent_market_unit`
**19**. `fallback_status` — not_needed 449, skipped_cap 155, attempted 96;
`scrape_status` — not_needed 345, attempted 95, skipped_cap 48, failed 6,
blank 206 (chunks 1–2 predate scraping).

### Top-300 priority queue via `browser_ddg` (2026-12-13)

The first keyless production batch: `results/cuisine_priority_top300.csv` in
three `--skip-existing` chunks (100 / 100 / 101 rows) with `--provider
browser_ddg --no-fallback --scrape-low --scrape-backend browser --venue-format
--workers 3`, appended to `results/cuisine_web_resolutions_full.csv`
(607 → **908** rows).[^browser] Chunk 1 used `--max-scrapes 20` and hit the cap
on 18 low-confidence rows. Those 18 were re-run without `--skip-existing` at
`--max-scrapes 60`: searches and first judgments came from cache, so only the
scrape and its re-judgment were new. That cleared review on 6 rows and
resolved 3 `no_evidence` rows (2 to `change`, 1 to `confirm`, e.g.
`turkish_middle_eastern/kebab` 0.94). Chunks 2 and 3 used 60 directly.

| | rows | change | confirm | no_evidence | needs_review | scrapes |
|---|---|---|---|---|---|---|
| chunk 1 (before → after the 18 re-scrapes) | 100 | 49 → 51 | 44 → 45 | 7 → 4 | 34 → 28 | 19 + 18 |
| chunk 2 | 100 | 49 | 50 | 1 | 16 | 20 |
| chunk 3 | 101 | 47 | 47 | 7 | 22 | 36 |
| **total** | **301** | **147** | **142** | **12** | **66** | 92 used, 1 failed, 1 empty |

- **0 search/scrape credits, 0 errors**; every
  search returned 5 results. Wall time was ~13 min per 100 rows at 8 loads/min.
- **Change rate 49%** vs 32% over the earlier 607 rows. This is expected: the
  queue is sorted by the change-risk model, and the top 300 are 296 `high` +
  4 `medium`.
- **Change confidence** (specific): 65 ≥ 0.8, 45 in 0.6–0.8, 37 < 0.6. 59 of
  the 147 changes stay within the current family (specific-only refinements).
  The most common cross-family moves are `other → cafe_dessert` (9) and
  `chicken_burgers → british_irish` (6).
- **Venue format:** 293 fixed premises, 4 permanent market units, 3 temporary
  stalls, 1 unknown; 11 `format_needs_review`.
- The export now holds **346 edits** (339 change + 7 backfill) and the review
  queue 248 rows. `scripts/build_cuisine_overrides.py` grew the committed
  overrides from 198 to **345** rows: 147 added lines (35 of them
  `needs_review=true`), 0 without an inventory match, and the old 198 rows
  untouched.

**Coverage gap (closed later the same day, see below):** the ambiguous-cuisine
inventory and priority queue dated from the five-borough build (camden, hackney, haringey, islington,
tower_hamlets). The 19 authorities added in the
[Zone 3 expansion](/results/zone-3-expansion-plan.md) have never been
inventoried. After this batch, 579 queue rows remain (261 `medium`, 318
`low`), all in the original five boroughs. Covering Zone 3 needs a pass-1
`combine_boroughs.py --no-cuisine-edits`, then `find_ambiguous_cuisine.py` and
`analyse_cuisine_priority.py` on the 24-authority `london_venues.csv`.

### 24-authority inventory and queue rebuild (2026-12-13)

- **Pass 1** ran `combine_boroughs.py --no-cuisine-edits` with every output
  redirected to gitignored `data/` (`--outdir data/pass1_noedits
  --venues-out data/london_venues_noedits.csv --no-pmtiles`), so the
  published payload stayed untouched. Result: 35,734 venues.
- **Inventory** (`find_ambiguous_cuisine.py`): 22,066 FSQ-matched venues;
  6,901 flagged rows (3,321 multi-cuisine, 701 late-label, 3,301 conflict,
  858 backfill); 6,246 `primary_ambiguous`. **Pool: 4,361 primary non-chain**,
  up from 1,492 in the five-borough inventory. Westminster alone has 657.
- **Street reassignment gotcha:** the rebuilt inventory moved some venues to
  other streets (Bentore: Marsh Wall → Harbour Exchange Square; Coffee Lovers:
  Dalston Lane → Station Approach). Joining edits on `(name, street)` then
  loses their `fsq_place_id`. Fix: `export_cuisine_review.py` now writes
  `fsq_place_id` (copied from the resolution row), and
  `build_cuisine_overrides.py` prefers it, falling back to the inventory join
  only for older exports. Both paths reproduce the committed files byte for
  byte. Only 808 of the 908 resolved rows still match the new inventory by
  `(name, street)`, but all 908 match by FSQ id + name.
- **Priority model** (`analyse_cuisine_priority.py`, retrained on 908 rows:
  37.3% change, 38.1% actionable, 7.7% no_evidence): 908/908 rows joined to
  the inventory. **Unprocessed pool 3,451** after deduping 98 duplicate
  venue rows: 311 `high`, 1,923 `medium`, 1,217 `low`. 0 overlap with
  processed rows.
  - Operating points from in-sample validation (optimistic): top 100 → 81.5%
    actionable expected; top 300 → 62.0%; whole pool → 38.1% (≈ 1,315
    actionable edits if the rate transfers).
  - The top 311 (`high`) skew to Zone 3: Westminster 47, Southwark 23,
    Lambeth 22, Waltham Forest 19. The top of the queue is `other/sandwich`
    with `cuisine_conflict`, risk 85.1.
- Rewrote `results/cuisine_priority_top100.csv` / `_top300.csv` from the new
  queue (all `high`; min risk 61.4 / 48.1). Old five-borough files are kept
  outside the repo. Stale hardcoded "607" counts in
  `analyse_cuisine_priority.py` output now use the live row count.

### High-risk tier of the 24-authority queue via `browser_ddg` (2026-12-13)

All 311 `high` rows of the rebuilt queue (`data/cuisine_priority_high.csv`)
ran in three `--skip-existing` chunks with the same keyless settings as the
top-300 batch (`--max-scrapes 60`). Resolutions went 908 → **1,224** rows.

| | rows | change | confirm | no_evidence | needs_review | scrapes |
|---|---|---|---|---|---|---|
| chunk 1 | 100 | 78 | 18 | 4 | 29 | 42 |
| chunk 2 | 100 | 63 | 31 | 6 | 32 | 38 (+1 empty) |
| chunk 3 | 116 | 76 | 36 | 4 | 38 | 46 (+2 failed, 1 empty) |
| **total** | **316** | **217** | **85** | **14** | **99** | 126 used |

- 0 credits, 0 errors, 0 zero-result searches.
- **Change rate 69%** (78% in chunk 1, against the model's 81.5% in-sample
  expectation for the top 100). The risk model transfers to Zone 3.
- Change confidence: 77 ≥ 0.8, 70 in 0.6–0.8, 70 < 0.6. 51 of the 217 stay
  within the current family. Mostly Zone 3: Westminster 48, Southwark 25,
  Lambeth 22, Waltham Forest 19 of the 316.
- Dominant correction: FSQ "Sandwich Spot" venues labelled `other/sandwich`
  that are really cafés/delis/bakeries (25 of chunk 1's 78 changes).
  Resolved `other/sandwich` rows overall: 54 change / 17 confirm / 3
  no_evidence, 33 of the changes to `cafe_dessert`. Only 24 such rows remained
  unprocessed, so a mapping-rule fix was not worth it.
- **Duplicate-venue gotcha:** 316 rows for 311 queue entries. The inventory
  holds some venues twice under different streets (same `fsq_place_id` +
  name), and the resolver deduped only on `(name, street)`, so 5 venues were
  searched twice. 4 pairs disagreed (change vs confirm: Cardinals of Mayfair,
  L'Express City, M'eat the Vegans, Cafe mondo); 3 such pairs already existed
  among the first 607 rows. In combine, the `change` wins, since the override
  matches every record with that FSQ id.
  **Fix:** `venue_keys()` in `resolve_cuisine_web.py` dedupes the selection
  *and* `--skip-existing` on name+street **or** FSQ id+name. A dry run on the
  remaining queue then skips 100 repeat venue rows (3,138 to go).
- Export: 563 edits (556 change + 7 backfill), review queue 347. Overrides
  345 → **562** rows (+217, 65 of them `needs_review=true`, 22 boroughs; no
  FSQ id carries two different new labels). Payload effect:
  [cuisine edits refresh](/results/cuisine-edits-pipeline.md).

### Per-borough quota for the Zone-3 authorities (2026-12-13)

The `high` tier is a single London-wide risk cut-off, not a per-borough share.
After it, the original five boroughs had 57–74% of their ambiguous venues
resolved, while the 19 Zone-3 authorities had 2–14% (Westminster 47/639,
Merton 1/56). Corrections move Simpson scores, so the five were far better
corrected than the rest. To even this out, `data/cuisine_priority_zone3_top30.csv`
(gitignored) took the **top 30 unprocessed rows by risk in each Zone-3
authority**: 570 rows, all `medium` bucket, risk 33.1–41.6. Rows are ordered
round-robin by per-borough rank, so every chunk spans all 19.

| | rows | change | backfill | confirm | no_evidence | needs_review | scrapes |
|---|---|---|---|---|---|---|---|
| chunk 1 | 200 | 95 | 1 | 102 | 2 | 54 | 71 |
| chunk 2 | 200 | 91 | 2 | 107 | 0 | 38 | 57 |
| chunk 3 | 170 | 63 | 4 | 99 | 4 | 37 | 50 |
| **total** | **570** | **249** | **7** | **308** | **6** | **129** | 178 |

- 0 credits, 0 errors, 0 zero-result searches across 570 searches.
- **Edit rate 45%** (change + backfill), above the model's ~40% medium-bucket
  estimate. Change confidence: 114 ≥ 0.8, 74 in 0.6–0.8, 68 < 0.6.
- Zone-3 coverage now runs 12% (Westminster 77/639) to 55% (Merton 31/56).
- Resolutions 1,224 → **1,794**; overrides 562 → **818** (+256, 68 of them
  `needs_review=true`); review queue 476.
- **Resolver fix (no lost rows on an interrupted run):** rows whose browser
  search never ran (Chrome unreachable, CDP error, provider disabled mid-run)
  are no longer written. Before, they would have been stored as
  `no_evidence`, and `--skip-existing` would then have skipped them for good.
  Tested with a stub browser that fails after the first query: the rows after
  the failure were held back for retry.

### London-wide medium tier, chunks 1–4 (2026-12-13)

After the Zone-3 quota, the risk-sorted queue (`results/cuisine_priority_queue.csv`,
`--skip-existing`) resumed in 200-row chunks. A scratch loop stops when the
provider is disabled mid-run, the queue is empty, or the resolver errors.

| | rows | change | backfill | confirm | no_evidence |
|---|---|---|---|---|---|
| chunk 1 | 200 | 86 | 3 | 106 | 5 |
| chunk 2 | 200 | 68 | 7 | 115 | 10 |
| chunk 3 | 200 | 74 | 3 | 112 | 11 |
| chunk 4 | 200 | 77 | 6 | 113 | 4 |
| **total** | **800** | **305** | **19** | **446** | **30** |

- Edit rate 40.5%, matching the model's medium-bucket estimate. 164
  needs_review. Change confidence: 133 ≥ 0.8, 112 in 0.6–0.8, 79 < 0.6. 23
  boroughs, led by Westminster 206 and Southwark 76.
- Still 0 credits: 1,370 consecutive keyless searches since the Zone-3
  quota began.
- **Jev timeout crash:** the first chunk-4 attempt died on a
  `TypeSafeAPITimeoutError` (90 s, after the SDK's own retries). The
  exception propagated out of `pool.map` and the whole chunk was discarded;
  completed rows were not written. Judgments already cached in
  `data/jev_cuisine_cache.json` made the re-run cheaper (33 search-cache
  hits). **Fix:** `resolve_safe()` catches per-row exceptions and leaves that
  row unwritten for `--skip-existing` to retry. Tested with a stub that times
  out on one row: 5 written, 1 held back.
- Resolutions 1,794 → **2,594**; overrides 818 → **1,142** (+324, 81
  `needs_review=true`); review queue 640.

### London-wide medium tier, chunks 5–7 (2026-12-13)

| | rows | change | backfill | confirm | no_evidence |
|---|---|---|---|---|---|
| chunk 5 | 200 | 79 | 0 | 119 | 2 |
| chunk 6 | 200 | 88 | 0 | 109 | 3 |
| chunk 7 | 200 | 74 | 1 | 99 | 26 |
| **total** | **600** | **241** | **1** | **327** | **31** |

- Edit rate 40%; 165 needs_review; all 24 authorities. **The medium bucket
  is exhausted.** Chunk 7 was 153 medium + 47 low rows.
- Chunk 7's no_evidence spike (26) is not a retrieval failure. Every row
  had 5 DDG results. These are tail rows whose labels are
  already specific (french, italian, tea, coffee), where Jev found no
  confirming cuisine (18 judged `unknown`).
- Still 0 credits: 1,970 consecutive keyless searches.
- Resolutions 2,594 → **3,194**; overrides 1,142 → **1,384** (+242, 76
  `needs_review=true`); review queue 805. Remaining: **1,169 low-bucket rows**.

### Low tier, chunks 8–9 (2026-12-14)

| | rows | change | backfill | confirm | no_evidence |
|---|---|---|---|---|---|
| chunk 8 | 200 | 51 | 13 | 132 | 4 |
| chunk 9 | 200 | 44 | 11 | 136 | 9 |
| **total** | **400** | **95** | **24** | **268** | **13** |

- **Edit rate 30%**, against ~40% in the medium tier, as the risk model
  predicts. Backfills are more frequent here (24) because low-risk rows
  include more unlabelled venues. 60 needs_review; all 24 authorities.
- The loop stopped before chunk 10 because the user's Chrome on `:9222` went
  away (`curl` connection refused). The sandbox cannot relaunch Chrome, so the run waits for the user to restart it.
- Resolutions 3,194 → **3,594**; overrides 1,384 → **1,503** (+119, 30
  `needs_review=true`); review queue 865. Remaining: **769 low-bucket rows**.

### Low tier, chunks 10–13: queue complete (2026-12-14)

After the user restarted Chrome, the loop resumed and ran until the queue
was empty.

| | rows | change | backfill | confirm | no_evidence |
|---|---|---|---|---|---|
| chunk 10 | 200 | 52 | 23 | 116 | 9 |
| chunk 11 | 200 | 47 | 13 | 134 | 6 |
| chunk 12 | 200 | 40 | 27 | 128 | 5 |
| chunk 13 | 168 | 48 | 12 | 96 | 12 |
| **total** | **768** | **187** | **75** | **474** | **32** |

- Edit rate 34%; 132 needs_review; 0 errors, 0 credits.
  Chunk 14 selected 0 rows. The 2 queue rows not matched by FSQ id are
  resolved under the same name+street.

**Whole 24-authority queue, totals (2026-12-13/14, all `browser_ddg`):**

| tier | rows | edits (change + backfill) | edit rate |
|---|---|---|---|
| high | 316 | 217 | 69% |
| Zone-3 quota (top 30/authority, medium) | 570 | 256 | 45% |
| medium (London-wide) | 1,400 | 566 | 40% |
| low | 1,168 | 381 | 33% |
| **total** | **3,454** | **1,420** | **41%** |

- 3,138 consecutive keyless searches across the four tiers, 3 workers, 0
  credits.
- The decision-tree risk ordering held: edit rates fall monotonically by
  tier. Even the low tier still edits about 1 in 3 venues, mostly backfills
  of unlabelled venues plus same-family refinements.
- Two interruptions, both recovered without data loss: a Jev/TypeSafe
  timeout (fixed via per-row error isolation) and the user's Chrome
  disappearing (the loop stops on an unreachable endpoint; rerun with
  `--skip-existing`).
- Resolutions **4,362**: the whole 4,361-venue primary non-chain inventory
  (plus one same-name duplicate). Overrides **1,765** (478
  `needs_review=true`); review queue **997**.

# Prioritising which POIs to search (2026-12-02)

Web searches cost credits, so the 607 processed non-chain rows were treated as
a labelled sample and used to rank the remaining pool. `analyse_cuisine_priority.py`
joins the processed CSV back to the inventory by `fsq_place_id` + `name`
(**607/607 matched**, 0 unmatched) and to `london_venues.csv` for provenance
(607/607), derives inventory features, fits two shallow decision trees, and
writes a scored queue.[^priority]

## Outcomes (n = 607)

| outcome | n | share |
|---|---:|---:|
| confirm | 350 | 57.7% |
| change | 192 | 31.6% |
| backfill | 7 | 1.2% |
| no_evidence | 58 | 9.6% |
| **actionable** (`change` or `backfill`) | **199** | **32.8%** |

## What predicts a change

Rates are over all rows in the group. The clearest signals are
`cuisine_conflict`, a single FSQ label, generic `current_specific` values, and
the displayed FSQ leaf.

| signal | n | change | actionable | no_evidence |
|---|---:|---:|---:|---:|
| `cuisine_conflict` = yes | 323 | **37.8%** | 37.8% | 9.0% |
| `cuisine_conflict` = no | 284 | 24.6% | 27.1% | 10.2% |
| flag combination `cuisine_conflict` only | 222 | 38.3% | 38.3% | 9.5% |
| `cuisine_conflict` + `fsq_multi_cuisine` | 89 | 38.2% | 38.2% | 9.0% |
| `fsq_multi_cuisine` only | 234 | 24.8% | 24.8% | 7.7% |
| `fsq_late_label` only | 30 | 36.7% | 36.7% | 0.0% |
| `cuisine_source` = fsq | 165 | **34.5%** | 34.5% | 6.7% |
| `cuisine_source` = existing | 415 | 31.6% | 31.6% | 8.4% |
| `cuisine_source` = blank / `fsq_backfill` | 17 | 0.0% | 41.2% | **58.8%** |
| 1 FSQ label | 204 | **40.7%** | 40.7% | 8.3% |
| 2 FSQ labels | 315 | 25.7% | 27.3% | 9.5% |
| 3+ FSQ labels | 88 | 31.8% | 34.1% | 12.5% |
| `current_specific` = generic (cafe/coffee/sandwich…) | 258 | **36.4%** | 36.4% | 5.0% |
| `current_specific` = specific cuisine | 349 | 28.1% | 30.1% | 12.9% |
| FSQ leaf = Bakery | 19 | **57.9%** | 57.9% | 10.5% |
| FSQ leaf = Italian Restaurant | 21 | 14.3% | 14.3% | 14.3% |
| `current_family` = other | 30 | 56.7% | 56.7% | 10.0% |
| `current_family` = cafe_dessert | 239 | 34.3% | 34.3% | 5.0% |
| `match_ratio` 0.7–0.9 | 54 | 44.4% | 44.4% | 9.3% |
| `match_method` cheap_auto / jev_select / resolved | 38 / 48 / 32 | 42–44% | 44–45% | 4–13% |
| `match_method` deterministic | 419 | 27.7% | 28.9% | 10.3% |
| `street_source` = address-longest | 24 | 45.8% | 50.0% | 8.3% |
| venue `source` = osm | 164 | 35.4% | 37.2% | 9.1% |
| venue `source` = fhrs | 443 | 30.2% | 31.2% | 9.7% |

**Wasted-search signals.** Blank current cuisine / `fsq_backfill` rows are the
worst bet for a *change* but still the best bet for a *backfill*, and 58.8% of
them produced no evidence. Missing address (22.2% no_evidence) and
`street_source=snap` (23.1%) also skew towards wasted searches. `has_postcode`,
`has_fhrs_id` and `has_rating` were weak (≤3 pp).

## Interpretable model

On the **549 evidenced rows** (`change` + `confirm` + `backfill`), the
actionable base rate is **36.2%**. A `DecisionTreeClassifier(max_depth=3,
min_samples_leaf=20)` over `cuisine_source`, the four ambiguity flags,
`current_family`, `generic_specific`, `has_address`, `n_labels_bucket` and
`source` gives these readable rules:

1. **2 FSQ labels** → lower actionable probability (27.3% raw rate).
2. Not 2 labels, **family `cafe_dessert`** → lower.
3. Not 2 labels, **not `cafe_dessert`, exactly 1 FSQ label** → highest leaf
   (**51.4%** actionable).
4. Among 2-label rows, `cuisine_source=existing` with `cuisine_conflict`
   nudges the leaf up; most other 2-label combinations stay low.

Permutation importance (in-sample ROC-AUC): `n_labels=2` **0.073**,
`cuisine_source=existing` **0.034**, `source=osm` **0.025**,
`family=cafe_dessert` **0.017**, `cuisine_conflict` **0.014**.

For wasted searches, a second tree on all 607 rows is led by
`generic_specific` (importance **0.152**), `cuisine_source`, 3+ labels and
`cuisine_conflict`; the univariate reading is that blank cuisine/backfill rows
are the real no-evidence spike (58.8%).

The **risk score** is
`100 × P(actionable | evidenced) × (1 − P(no_evidence))`. Buckets are
`high ≥ 45`, `medium ≥ 30`, `low < 30`.

## Validation (in-sample, optimistic)

| top slice | K | actionable caught | precision | capture | lift |
|---|---:|---:|---:|---:|---:|
| 10% | 61 | 30 / 199 | 49.2% | 15.1% | 1.50× |
| 20% | 122 | 52 / 199 | 42.6% | 26.1% | 1.30× |
| 30% | 183 | 81 / 199 | 44.3% | 40.7% | 1.35× |
| 50% | 304 | 121 / 199 | 39.8% | 60.8% | 1.21× |

Precision@K: **48.0%** at 50, **43.0%** at 100 and 200, **40.3%** at 300
(base 32.8%). The queue score is therefore useful but not a sharp separator:
the top decile is roughly 1.5× base rate.

## Priority queue and operating points

`results/cuisine_priority_queue.csv` (gitignored: venue PII) holds **879 unique
POIs** — 898 unprocessed non-chain inventory rows, with 19 duplicate
`fsq_place_id`+`name` rows collapsed. Buckets: **high 296, medium 265, low
318**. Top rows are `other/sandwich` venues with `cuisine_conflict`, followed
by `fsq_late_label` bakeries and `cafe_dessert`/`fsq_multi_cuisine` cafés.

Expected capture assumes the processed sample's actionable rate (32.8%)
carries over, so the pool contains ≈288 actionable rows:

| search top K | ~% of pool | validation precision | expected caught | ~% of pool actionable | lift |
|---:|---:|---:|---:|---:|---:|
| 50 | 6% | 62.9% | 31 | 10.9% | 1.92× |
| 100 | 11% | 44.3% | 44 | 15.4% | 1.35× |
| 200 | 23% | 45.3% | 91 | 31.5% | 1.38× |
| 300 | 34% | 42.8% | 128 | 44.5% | 1.31× |
| 400 | 46% | 41.2% | 165 | 57.1% | 1.26× |
| 600 | 68% | 37.8% | 227 | 78.8% | 1.15× |
| 879 | 100% | 32.8% | 288 | 100% | 1.00× |

**Operating recommendation.** If credits are tight, search the **top 50–100**
(highest precision per credit, 1.9×/1.35× base). A budget of **~300** captures
the bulk of the achievable changes (~45% of the expected actionable pool at
1.31× lift) and is the best value-for-effort point; beyond ~400 the marginal
precision falls towards the base rate. Skip the blank-cuisine/`fsq_backfill`
tail unless backfilling blanks is itself valuable.

**Caveats.** The 607-row processed sample is an alphabetical **A–H slice**, not
a random sample, so venue-name and borough composition can bias the rates; the
queue inherits that bias. `change` means "web evidence disagreed with the
current label", not ground truth (Jev can be wrong, and the label may be old).
Chain flags come from the earlier global chain pass and are only as good as
that matcher. Validation is in-sample and therefore optimistic; the operating
points are an extrapolation, not a guarantee. Deduplicating inventory rows
collapses same-FSQ-id venues that may be distinct premises, so treat 879 as a
search list, not a census.

### Trimmed queues: top-100 / top-300

Two ready-to-run slices are written from the 879-row queue (same columns, sorted
`risk_score` desc then name; both gitignored because they carry venue PII):

- `results/cuisine_priority_top100.csv` — **100 rows, all `high` bucket**
  (`risk_score` 50.3 → 45.4).
- `results/cuisine_priority_top300.csv` — **300 rows: 296 high + 4 medium**
  (`risk_score` 50.3 → 44.9).

Feed either to the resolver with `--queue`. The queue filter keeps the
highest-risk rows first, so `--limit` can be used to batch a smaller number of
credits without losing the ordering. Example ready-to-run batches (same flags as
the funded chunks, `--no-scrape` because targeted scraping is opt-in):

```sh
# top-100 batch
uv run scripts/resolve_cuisine_web.py \
  --queue results/cuisine_priority_top100.csv --limit 100 \
  --provider firecrawl --fallback-provider searchapi_ddg --max-fallbacks 8 \
  --venue-format --scrape-low --max-scrapes 20 --skip-existing \
  --out results/cuisine_web_resolutions_full.csv --workers 3 --rpm 8 --no-scrape

# top-300 batch (repeat with --skip-existing; each run processes the next --limit)
uv run scripts/resolve_cuisine_web.py \
  --queue results/cuisine_priority_top300.csv --limit 300 \
  --provider firecrawl --fallback-provider searchapi_ddg --max-fallbacks 8 \
  --venue-format --scrape-low --max-scrapes 20 --skip-existing \
  --out results/cuisine_web_resolutions_full.csv --workers 3 --rpm 8 --no-scrape
```

### Exports: cuisine changes and the human review queue

`scripts/export_cuisine_review.py` reads the 607-row
`results/cuisine_web_resolutions_full.csv` and writes two derived, gitignored
CSVs (venue PII):

- **`results/cuisine_changes.csv` (199 rows)** — every `recommendation` of
  `change` (192) or `backfill` (7), sorted change-before-backfill then name.
  Columns are the operator-facing edit set: `name,address,postcode,borough_tag,
  street,current_family,current_specific,new_family,new_specific,
  new_family_conf,new_specific_conf,cuisine_source,provider_used,
  recommendation,needs_review,format_needs_review,venue_format,is_permanent,
  evidence_url,top_titles`. `jev_cuisine_family|specific|family_conf|
  specific_conf` map to `new_*` and `jev_best_result_url` to `evidence_url`.
- **`results/cuisine_review_queue.csv` (182 rows)** — every row with
  `needs_review == true`, with the same edit columns plus the review-reason
  fields `venue_format_conf`, `jev_cuisine_specific_conf`, `scrape_status` and
  `fallback_status`.

Counts reconcile with the processed sample: **607 = 350 confirm + 192 change +
7 backfill + 58 no_evidence**, so the 199 changes + 350 confirms + 58
no-evidence rows are exhaustive (no data loss). The review set is a different
cut: of the **28** rows with `format_needs_review=true`, only **12** are inside
the 182-row review queue (16 are flagged for format alone). Run it with
`uv run scripts/export_cuisine_review.py`.

### Applying the edits in the combined pipeline

`scripts/combine_boroughs.py` now reads `results/cuisine_changes.csv` and applies
it to every per-borough frame before concatenation (see
[Verified web cuisine edits](/results/cuisine-edits-pipeline.md)). The matcher
tries `(fsq_place_id, name)` then `(name, borough_tag[, street])`, applies a
`change` only when the current pair matches `current_*` and a `backfill` only
when the current pair is blank, and records `web_prev_family`,
`web_prev_specific`, `web_conf`, `web_needs_review` and `web_src` while setting
`cuisine_source="web"`. Chain rows are protected by a union-wide pre-flag.
`--cuisine-edits`, `--no-cuisine-edits`, `--cuisine-edits-skip-review` and
`--cuisine-audit-out` control the step; a missing edit file only warns. The
2026-12-02 five-borough run applied **196 change + 7 backfill = 203 rows**
(65 rows `needs_review=true`, 3 duplicate-row `stale`, 0 true unmatched,
0 chain hits) and regenerated the combined CSV, street stats and split payload.

# Caveats / human decisions

- The specific `Choice` has 109 options; confidence is naturally lower
  (Punk Cake's `bakery` was 0.42; in the 25-venue batch 5/25 specifics scored
  < 0.5). Consider gating `change` on family confidence or a
  specific-confidence threshold.
- Blank current labels are `backfill`, not `change` — the current/blank record
  is not being corrected, and `current_matches_jev` still reads `false` because
  the comparison is against the blank value. Do not count backfills as
  corrections of an existing label.
- Taxonomy granularity: a bakery's "specific" is `bakery`, not a national
  cuisine; the family/specific pair is the honest level of evidence.
- `no_evidence` is the safe default when relevance is low; do not treat it as
  "current label confirmed".

[^script]: `scripts/resolve_cuisine_web.py`
[^priority]: `scripts/analyse_cuisine_priority.py`
[^export]: `scripts/export_cuisine_review.py`
[^inventory]: `/results/ambiguous-cuisine-identification.md`
[^jev]: `/methods/jev-match-confirmation.md`
[^firecrawl]: https://docs.firecrawl.dev/features/search
[^firecrawl-scrape]: https://docs.firecrawl.dev/features/scrape
[^searchapi]: https://www.searchapi.io/docs/duckduckgo-light
[^browser]: [browser_ddg search + scrape](/methods/browser-ddg-search.md) — unquoted-query rule and the 20-row parity check.
