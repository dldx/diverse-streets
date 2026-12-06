---
type: Plan
title: Zone 3 expansion — extending the dataset to the Zones 1–3 footprint
description: Staged plan to grow the five-borough London slice to 24 authorities (the Zones 1–3 envelope), with a single borough registry, a resumable per-borough driver, lazy geometry loading in the webapp and virtualised street search. Cuisine web verification is deferred.
tags: [plan, london, boroughs, zone-3, pipeline, webapp, virtualisation]
status: stable
generated: { by: coding-agent/pi, at: 2026-12-03T01:30:00Z }
stale_after: 2027-06-02T00:00:00Z
sources:
  - id: combine-boroughs
    resource: /scripts/combine_boroughs.py
    title: combine_boroughs.py — per-borough merge, global chain flags and split payload
  - id: full-pipeline
    resource: /methods/full-pipeline.md
    title: Full pipeline runbook
  - id: fhrs-authorities
    resource: https://api.ratings.food.gov.uk/Authorities
    title: FHRS Authorities API — local authority IDs
    author: org:Food Standards Agency
  - id: fare-zones
    resource: https://en.wikipedia.org/wiki/London_fare_zones
    title: London fare zones — station/borough coverage
  - id: virtua
    resource: https://www.npmjs.com/package/virtua
    title: virtua — Svelte 5 virtual list
---

# Decision: scope A, 24 authorities, added in stages

Travelcard zones are assigned to **stations, not land**, so "all boroughs in
Zone 3" needs an explicit rule. Three readings were considered:

| Option | Rule | Authorities | New |
|---|---|---:|---:|
| **A (chosen)** | Zones **1–3 envelope**: every authority with land inside Zones 1–3, including the central boroughs enclosed by the Zone 3 ring | **24** | **19** |
| B | Strict Zone 3 territory only | 20 | 15 |
| C | Whole authorities wholly/almost wholly inside Zones 1–3 | 11 | 6 |

Option A is chosen because it yields a **contiguous, hole-free** inner-London
map while staying anchored to a defensible fare-zone rule. Its known
imprecision: a few outer authorities qualify only through a small Zone 3 fringe
(Bromley via Crystal Palace; Richmond via North Sheen/Mortlake; Barnet via East
Finchley), so the whole authority is included.[^fare-zones]

Excluded under A (Zones 4–6 only): Barking and Dagenham, Bexley, Enfield,
Harrow, Havering, Hillingdon, Kingston upon Thames, Redbridge, Sutton.

**Cuisine web verification is deferred** for this expansion: new venues inherit
whatever FSQ/OSM cuisine the pipeline derives, and the committed
`results/cuisine_overrides.csv` still auto-applies where its keys match.

# Borough registry

Names and FHRS IDs were read from the live Overpass and FHRS APIs. Three naming
traps: **City of London is `admin_level=6`, not 8**; Greenwich, Kensington &
Chelsea and Kingston are `Royal Borough of…`; Westminster is
`City of Westminster`.

| tag | OSM `--boundary` | FHRS `--authority` | status |
|---|---|---:|---|
| `camden` | London Borough of Camden | 93 | existing |
| `hackney` | London Borough of Hackney | 99 | existing |
| `haringey` | London Borough of Haringey | 101 | existing |
| `islington` | London Borough of Islington | 106 | existing |
| `tower_hamlets` | London Borough of Tower Hamlets | 117 | existing |
| `barnet` | London Borough of Barnet | 89 | new |
| `brent` | London Borough of Brent | 91 | new |
| `bromley` | London Borough of Bromley | 92 | new |
| `croydon` | London Borough of Croydon | 94 | new |
| `ealing` | London Borough of Ealing | 96 | new |
| `greenwich` | Royal Borough of Greenwich | 98 | new |
| `hammersmith_and_fulham` | London Borough of Hammersmith and Fulham | 100 | new |
| `hounslow` | London Borough of Hounslow | 105 | new |
| `kensington_and_chelsea` | Royal Borough of Kensington and Chelsea | 107 | new |
| `lambeth` | London Borough of Lambeth | 109 | new |
| `lewisham` | London Borough of Lewisham | 110 | new |
| `merton` | London Borough of Merton | 111 | new |
| `newham` | London Borough of Newham | 112 | new |
| `richmond_upon_thames` | London Borough of Richmond upon Thames | 114 | new |
| `southwark` | London Borough of Southwark | 115 | new |
| `waltham_forest` | London Borough of Waltham Forest | 118 | new |
| `wandsworth` | London Borough of Wandsworth | 119 | new |
| `westminster` | City of Westminster | 120 | new |
| `city_of_london` | City of London (`admin_level=6`) | 95 | new |

bboxes are **derived at fetch time** by `fetch_osm.py --boundary` and saved as
`data/osm_boundary_<tag>.json`; they must not be hand-copied.

# Staged, resumable build

Each stage is independently runnable and leaves the payload in a valid state.
The driver `scripts/run_borough.py --tag X` runs the seven per-borough steps and
**skips any step whose output already exists**, so a stage can be paused and
resumed. After each stage, re-run `combine_boroughs.py` and commit.

| Stage | Boroughs | Cumulative |
|---|---|---:|
| 1 (pilot) | `westminster`, `southwark` | 7 |
| 2 (inner west/south) | `lambeth`, `wandsworth`, `hammersmith_and_fulham`, `kensington_and_chelsea`, `city_of_london` | 12 |
| 3 (east) | `newham`, `waltham_forest`, `greenwich`, `lewisham` | 16 |
| 4 (south) | `merton`, `croydon`, `bromley` | 19 |
| 5 (west/outer) | `ealing`, `hounslow`, `richmond_upon_thames` | 22 |
| 6 (north) | `barnet`, `brent` | 24 |

Per borough: `fetch_osm` → `fetch_fhrs` → `analyze` → `confirm_matches_jev` →
`merge_fsq` → `resolve_review` → `merge_fsq`. Jev is the long pole; run 3–4
boroughs at a time with per-tag caches (`data/jev_match_cache_<tag>.json`,
`data/jev_review_cache_<tag>.json`). The FSQ parquet is a single GB-wide extract
and needs no extra download.

# Code changes

1. `scripts/boroughs.py` — single registry `{tag: {name, osm_boundary, fhrs_id}}`
   plus `bbox(tag)` (derives from the saved boundary JSON) and
   `completed_tags()`. Replaces the silent Islington/Finsbury fallbacks that
   exist in `fetch_osm`, `fetch_fhrs`, `analyze`, `merge_fsq`,
   `confirm_matches_jev`, `resolve_review` and `export_viz`.
2. `scripts/run_borough.py` — idempotent, resumable per-borough driver.
3. `combine_boroughs.py` — `BOROUGH_NAMES` from the registry, `--tags all`
   resolving to every registered tag with data, per-borough and overview size
   budgets, and a new `overview.json` output (simplified `streetLines` for
   rankable streets) for the webapp's all-borough map.
4. Webapp copy — make the "five boroughs" strings data-driven
   (`boroughs.length`).

Cuisine verification, the chain flag and the two-pass structure are unchanged.

# Webapp scaling

Scaling from 5 to 24 authorities multiplies the payload: current borough files
total ~9.9 MB and the index is 1.7 MB. At 24 authorities a naive build is
**~50–60 MB** of JSON, which must not be fetched in parallel on mount.

- **Lazy geometry**: fetch the index (stats, search, leaderboard) immediately;
  fetch only the selected borough's geometry on selector change; on street
  selection, fetch every borough listed in `streets[id].boroughs`.
- **Overview file**: `overview.json` holds simplified line geometry for
  rankable streets only, rendered in the "All boroughs" map. Full-fidelity
  lines are loaded per borough on demand.
- **Search**: keep the in-memory `index.streets` array (a 20k-entry scan is
  ~1–2 ms). Raise the result cap and render the dropdown with
  [`virtua`](/scripts/) `VList` (Svelte 5-first, small), add 80 ms debounce and
  full keyboard navigation (ArrowUp/Down, Home/End, Enter, Escape,
  `aria-activedescendant`).
- **Tailwind v4 adopted, shadcn-svelte not (yet)**: Tailwind v4 is now adopted
  and all component styles are utilities (see
  [Webapp Tailwind Migration](/results/webapp-tailwind-migration.md)); this
  makes shadcn-svelte feasible to adopt incrementally, but it is **not adopted
  yet**, and its `Command` still does not virtualise. IndexedDB remains not
  adopted (no substring index; in-memory `index.streets` is ~1–2 ms for ~20k
  records).

# Outcome (2026-12-03)

**All six stages are complete: 24 of 24 authorities built.** Stages 1 (pilot)
and 2 (inner west/south) completed first (their intermediate measured state is
in [the log](/log.md)); stages 3–6 — the 12
remaining boroughs (`newham`, `waltham_forest`, `greenwich`, `lewisham`,
`merton`, `croydon`, `bromley`, `ealing`, `hounslow`, `richmond_upon_thames`,
`barnet`, `brent`) — completed with the expected Overpass retries.

Measured final state of the combined 24-authority bundle:

- **Venues**: 35,811 per-borough rows → **35,734** after cross-borough dedupe;
  **9,480 chains** removed globally → **26,254 independents**; **17,235 scored
  (66%)**; **4,983** FSQ-derived cuisines.
- **Streets**: **38,407 street entities** (from 29,965 names; **4,374** names
  split into >1 entity); **2,038 with stats**; **692 rankable** (n ≥ 6 and
  length 0 or ≥ 200 m).
- **Payload**: **57.71 MiB** total — `london.json` **8.83 MiB** index,
  `overview.json` **0.64 MiB** (691 rankable street lines), and 24
  `borough_<tag>.json` files at **0.86–2.87 MiB** each.
- **Address re-match**: **2,021** venues re-assigned by the longest-phrase
  matcher; **577** left unassigned (>1 km); **88** assigned >400 m (max
  **1,000 m**, the assignment cap).
- **Length fit**: OLS `simpson ≈ 0.761 + 0.024·ln(length_km)` on the 691
  rankable streets with a known length.
- **Cuisine overrides**: **175 change + 7 backfill applied** → **182**
  `cuisine_source="web"` rows; **24** override rows hit chains and were skipped.
  Overrides only cover the original five boroughs, so the **19 new boroughs have
  no web-verified labels** (deferred by design).
- **Coverage by borough**: **54%** (City of London) to **81%** (Richmond upon
  Thames); most boroughs **61–77%**.

Leaderboards:

- Raw Simpson: **High Road Leytonstone 0.893 (54)**; High Road (NW10) 0.891
  (30); Stoney Street 0.888 (14); Wilton Road (SW1V) 0.886 (19); Station Road
  (E4) 0.882 (24).
- Length-adjusted: **Stoney Street 1.217**; Park Parade 1.195; Camberwell
  Church Street 1.189; Westow Hill 1.188; Wilton Road (SW1V) 1.186.
- Kinds/100 m: **George Street (CR0) 3.943 (34)**; Exmouth Market 3.684; Stoney
  Street 3.636; Rupert Street 3.464; Old Compton Street 3.378.

Webapp verification: `bun run check` 0 errors (2 pre-existing a11y warnings),
`bun run build` passes, and all 8 `dbg.mjs` scenarios pass with 0 console/page
errors. Lazy loading confirmed: initial mount fetches `london.json` +
`overview.json` + only the default selected street's borough files; selecting a
borough fetches just that borough file.

# Follow-ups

1. **Index size (still open)**: `london.json` is **8.83 MiB** — the initial
   blocking download and now the dominant one. The plan's ~5 MB guard is
   exceeded; split per-borough stats out of the index (or compress/pre-split)
   before adding more boroughs.
2. **Payload trimmed + PMTiles (2026-12-06)**: the unused `features` array was
   dropped, taking the JSON payload from **57.71 MiB to 18.36 MiB** raw
   (8.21→3.12 MiB gzip, 6.85→2.27 MiB brotli), and the city map's non-rankable
   context geometry moved to a **6.91 MiB GDAL-built `streets.pmtiles`** served
   lazily by HTTP Range requests (**~717 KiB** on first load; ~1.9 MiB total
   first-load transfer with index + overview). Both are reversible
   (`--include-features`, `--no-pmtiles`). See
   [Webapp PMTiles City Map](/results/webapp-pmtiles-city-map.md).
3. **Remaining caveats**: GitHub Pages does not document reliable `206` Range
   semantics — test the deployed archive with
   `curl -H 'Range: bytes=0-1023'` and use R2/CDN if unreliable; the 8.83 MiB
   index split is still the top transfer follow-up; mobile whole-city fit
   (~8.40) is below the archive `minzoom: 9`, so context tiles appear only after
   zooming.
4. **Cuisine verification** for the 19 new boroughs is deferred; run
   `find_ambiguous_cuisine.py` → priority → `resolve_cuisine_web.py` (chains
   excluded) if wanted.
5. **Outer-fringe over-inclusion** (Bromley, Richmond, Barnet) is accepted under
   scope A; a Zone-3 polygon clip is the refinement if precision matters.
6. Optionally adopt **shadcn-svelte** incrementally now that Tailwind v4 is in
   place (its `Command` still does not virtualise; `virtua` remains the search
   virtualiser).

# Verification

- Per borough: `uv run scripts/analyze.py --tag X` prints plausible coverage;
  all three `data/osm_*_X.json` and `data/fhrs_X.json` exist; per-borough venue
  counts reconcile in `results/london_venues.csv`.
- Payload: index renders search/leaderboard instantly; geometry lazy-loads;
  total files within budget; `bun run check` (0 errors) and `bun run build`
  pass; `webapp/dbg.mjs` scenarios pass on desktop and 390 px.
- `bash .agents/skills/okf-open-knowledge-format/scripts/validate.sh openwiki/`
  passes.

# Risks

1. Fare-zone ≠ polygon — the rule is documented above; whole-borough inclusion
   over-includes small Zone 4+ fringes.
2. Silent Islington fallbacks — removed by the registry.
3. Payload explosion — mitigated by lazy geometry + overview, not by accepting a
   50 MB first load.
4. Runtime/credit cost — Jev dominates; parallelise with per-tag caches.
5. Boundary-street venue assignment at borough edges — existing 1 km cap and
   cross-borough dedupe still apply.

[^combine-boroughs]: `scripts/combine_boroughs.py`.
[^full-pipeline]: [End-to-end Pipeline](/methods/full-pipeline.md).
[^fhrs-authorities]: FHRS Authorities API, https://api.ratings.food.gov.uk/Authorities.
[^fare-zones]: Wikipedia, *London fare zones*, https://en.wikipedia.org/wiki/London_fare_zones.
[^virtua]: virtua, https://www.npmjs.com/package/virtua.
