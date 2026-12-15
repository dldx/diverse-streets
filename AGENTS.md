# diverse-streets

Geospatial analysis to find the most cuisine-diverse street in London.
Working proof of concept for **Finsbury Park**, **all of Islington**, and a
**five-borough London slice** (Camden, Hackney, Haringey, Islington, Tower
Hamlets); the pipeline is parameterised so each borough is a repeatable recipe.

## Knowledge log — `openwiki/`

**All knowledge and learning produced in this project must be recorded in
`openwiki/`**, an [Open Knowledge Format (OKF) v0.2](https://github.com/GoogleCloudPlatform/open-knowledge-format)
bundle. Whenever you learn something durable — a data-source gotcha, a
decision, a method, a dead end — add or update a concept there instead of
leaving it only in chat history:

- **One `.md` file = one concept**, with YAML frontmatter. Only `type` is
  required; also set `title`, `description`, `tags`, `status`, `generated`
  (`{ by: coding-agent/pi, at: <ISO8601> }`), `stale_after` for
  time-sensitive facts, and `sources` + footnote citations for claims.
- **Reserved files**: `index.md` (directory listing, *no frontmatter*) and
  `log.md` (change history, newest first, ISO 8601 date headings). Update
  both on every change.
- **Cross-link** concepts with bundle-relative links (`/methods/...`).
- **Validate** after changes: `bash .agents/skills/okf-open-knowledge-format/scripts/validate.sh openwiki/`
  (must pass the 3 conformance rules). The bundled validator rejects *any*
  frontmatter on `index.md`, including `okf_version`.
- Prefer `okflint` (`uv tool install okflint`) if available — see the skill
  for usage.

Structure: `openwiki/methods/` (metrics, playbooks), `openwiki/data/`
(dataset concepts), `openwiki/results/` (PoC results, plans, implementation
notes). Extend as the project grows.

## Repo layout

```
scripts/          fetch_osm.py / fetch_fhrs.py / analyze.py / export_viz.py,
                  merge_fsq.py / confirm_matches_jev.py / resolve_review.py,
                  combine_boroughs.py / find_ambiguous_cuisine.py /
                  analyse_cuisine_priority.py / resolve_cuisine_web.py /
                  cdp_browser.py / export_cuisine_review.py /
                  build_cuisine_overrides.py (uv)
data/             raw downloads (gitignored) — OSM + FHRS JSON per --tag, FSQ parquet
results/          per-tag and combined venue/street CSVs (committed)
openwiki/         OKF knowledge bundle
.agents/skills/   Skills to load
docs/research.md  original research write-up
webapp/           SvelteKit visualisation (bun)
```

## Running the pipeline (Python via `uv`)

```sh
# per borough: TAG/NAME/ID/BBOX from the table below; --tag namespaces every file
uv run scripts/fetch_osm.py   --tag X --boundary "London Borough of X"  # boundary + POIs + named streets
uv run scripts/fetch_fhrs.py  --authority <ID> --tag X
uv run scripts/analyze.py     --tag X --bbox "S,W,N,E"                  # -> results/{tag}_{venues,streets}.csv
uv run scripts/confirm_matches_jev.py --tag X --bbox "S,W,N,E" --bands review,dup,audit --audit-sample 80 --cache data/jev_match_cache_X.json
uv run scripts/merge_fsq.py   --tag X --bbox "S,W,N,E"
uv run scripts/resolve_review.py --tag X --bbox "S,W,N,E" --cache data/jev_review_cache_X.json
uv run scripts/merge_fsq.py   --tag X --bbox "S,W,N,E"                  # -> results/{tag}_venues_merged.csv
uv run scripts/export_viz.py  --tag X --area "X, London"                # -> webapp/src/lib/data/streets_{tag}.json
# once, after all boroughs:
uv run scripts/combine_boroughs.py   # -> results/london_{venues,streets}.csv + webapp/static/data/{london,borough_*}.json
```

`--boundary` derives (and saves) the bbox from the OSM admin relation, so the
explicit bbox is only needed for the later steps that don't read that JSON.
Substitute the real names — e.g. `tower_hamlets` uses
`--boundary "London Borough of Tower Hamlets"`.

| tag | OSM boundary | FHRS `localAuthorityId` | bbox (S,W,N,E) |
|---|---|---|---|
| `camden` | London Borough of Camden | 93 | `51.5127,-0.2135,51.5730,-0.1053` |
| `hackney` | London Borough of Hackney | 99 | `51.5198,-0.1045,51.5778,-0.0165` |
| `haringey` | London Borough of Haringey | 101 | `51.5646,-0.1713,51.6112,-0.0414` |
| `islington` | London Borough of Islington | 106 | `51.5180,-0.1420,51.5750,-0.0750` |
| `tower_hamlets` | London Borough of Tower Hamlets | 117 | `51.4845,-0.0802,51.5447,0.0099` |

- Overpass queries need a **User-Agent** header; expect occasional **502s** —
  `fetch_osm.py` already retries across two endpoints.
- Overpass bbox order is `(south, west, north, east)`.
- The boundary relation (fetched automatically for non-PoC tags) filters
  venues to the borough; `out geom` member ways are **open ring fragments** —
  stitch with `shapely.ops.linemerge` + `polygonize` (naive per-way
  `Polygon()` union is invalid and throws `GEOS TopologyException`).

### Zone 3 expansion (complete)

Status: **24 of 24 authorities built (Stages 1–6 complete)**.

The dataset was extended from the five boroughs above to the **24
authorities in the Zones 1–3 envelope**, in six resumable stages. The
authoritative `tag → OSM boundary → FHRS authority ID` mapping lives in
`scripts/boroughs.py`; run `uv run scripts/run_borough.py --tag X` repeatedly
(it skips completed steps). The payload is ~57.7 MiB, split into lazy-loaded
per-borough files (`london.json` 8.83 MiB index + `overview.json` 0.64 MiB + 24
borough files); `run_borough.py` remains the resumable per-borough driver.
Plan, stage table, follow-ups, webapp scaling design and naming traps:
[`openwiki/results/zone-3-expansion-plan.md`](openwiki/results/zone-3-expansion-plan.md).

### Web-search cuisine verification (optional enrichment)

Two-pass: `combine_boroughs.py` builds the combined inventory **first**, the
web-search pass runs on `results/london_venues.csv`, then
`combine_boroughs.py` runs **again** to apply the edits into the final payload.
`combine_boroughs.py` auto-applies `results/cuisine_overrides.csv` (committed,
PII-minimal) on every run; use `--no-cuisine-edits` to reproduce the pre-edit
baseline.

```sh
# 1. unedited combined inventory (pass 1) into gitignored data/ so the published payload is untouched
uv run scripts/combine_boroughs.py --no-cuisine-edits --no-pmtiles --outdir data/pass1_noedits --venues-out data/london_venues_noedits.csv --streets-out data/london_streets_noedits.csv --cuisine-audit-out data/pass1_noedits/cuisine_edits_applied.csv
# 2. ambiguous-cuisine inventory (adds the chain flag) + priority queue
uv run scripts/find_ambiguous_cuisine.py --venues data/london_venues_noedits.csv --parquet data/fsq_places_gb.parquet --out results/ambiguous_cuisine_pois.csv
uv run scripts/analyse_cuisine_priority.py --resolutions results/cuisine_web_resolutions_full.csv --inventory results/ambiguous_cuisine_pois.csv --venues data/london_venues_noedits.csv --out results/cuisine_priority_queue.csv
# 3. resumable web pass (chains excluded by default) — see the script for all flags
uv run scripts/resolve_cuisine_web.py --provider firecrawl --fallback-provider searchapi_ddg --max-fallbacks 8 --venue-format --scrape-low --max-scrapes 20 --queue results/cuisine_priority_top300.csv --skip-existing --limit 100 --out results/cuisine_web_resolutions_full.csv --workers 3 --rpm 8 --no-scrape
#    keyless alternative (no Firecrawl/SearchApi): local Chrome on :9222 does search + scrape
uv run scripts/resolve_cuisine_web.py --provider browser_ddg --no-fallback --scrape-low --scrape-backend browser --max-scrapes 20 --queue results/cuisine_priority_top300.csv --skip-existing --limit 100 --out results/cuisine_web_resolutions_full.csv --workers 3
# 4. operator exports → build/refresh results/cuisine_overrides.csv
uv run scripts/export_cuisine_review.py --in results/cuisine_web_resolutions_full.csv --changes results/cuisine_changes.csv --review results/cuisine_review_queue.csv
uv run scripts/build_cuisine_overrides.py   # changes ⨝ inventory → committed PII-minimal results/cuisine_overrides.csv
# 5. final payload (pass 2; auto-applies the overrides)
uv run scripts/combine_boroughs.py
```

Full stage-by-stage map: [`openwiki/methods/full-pipeline.md`](openwiki/methods/full-pipeline.md).

## Verification tooling

- **Python**: `uv run scripts/analyze.py` prints coverage + top streets.
- **Webapp**: `webapp/dbg.mjs` drives headless Chromium (playwright-core +
  system browsers in `~/.cache/ms-playwright`) — captures console/page/HTTP
  errors + screenshots, desktop and mobile viewports. It now has 8 scenarios:
  rapid lens/granularity clicks, mobile touch taps, metric-toggle +
  leaderboard changes, and 390 px overflow checks. `bun run check`
  (svelte-check) and `bun run build` must pass.
- Headless browser quirks: full chromium crashes on crashpad in the sandbox —
  `dbg.mjs` auto-resolves an executable (`$CHROME_PATH` > newest
  `chromium_headless_shell` > newest full chromium). playwright-core's
  bundled version may expect newer browser builds than installed —
  pass the explicit executable path.

## Key gotchas (learn the hard way, so read first)

**FHRS API**
- Requires header **`x-api-version: 2`** — without it every call 404s with
  "The API 'X' doesn't exist". No key needed.
- Totals live under `meta.totalCount`, not `total`.
- `Establishments?longitude=&latitude=&maxDistanceLimit=` radius search works
  (miles); for whole-borough use `localAuthorityId=` (IDs: Camden 93, Hackney
  99, Haringey 101, Islington 106, Tower Hamlets 117).
- **Geocodes are postcode centroids** — many businesses share identical
  lat/lon; never place a venue on a street with them. Assign streets from
  address text matched against OSM street names (abbreviation expansion:
  rd→road, st→street…), geocode-snap only as fallback.
- **No cuisine field** — only `BusinessType`. Cuisine comes from OSM tags +
  business-name heuristics (see `analyze.py` NAME_HINTS / SPECIFIC_MAP).
- Address lines are messy: business names sometimes appear *inside* address
  lines — search the text for known street names, don't parse positionally.

**OSM / Overpass**
- Street query must include **`trunk` and `*_link` highway classes** — missing
  them silently dropped all of Seven Sisters Road (82 segments) and
  misassigned 43 venues.
- `cuisine` is semicolon-separated and needs normalisation; coverage is thin
  (~50–60% of venues) — always report coverage, never silently drop
  untagged venues from denominators.
- Bulk geometry export is **`out geom;`** (`out geometry;` → HTTP 400).
- `fetch_osm.py --boundary` derives the bbox from the OSM admin relation and
  saves it as `data/osm_boundary_{tag}.json`; always pass the borough name
  explicitly (only Islington is the built-in default). Later steps still need
  the explicit bbox string.

**Pipeline / data**
- **Never key streets by name — use the spatial `street_id`.** Same-named OSM
  ways are union-found into one entity when within **30 m** (full/unclipped
  geometry), so contiguous cross-borough roads stay whole while distinct
  same-named roads split. IDs are `id = name` for a single cluster and
  `id = f"{name}#{k}"` for a split name. Every payload map
  (`london.json.streets`, `streetLines`, `venuesByStreet`, feature
  `properties`) is keyed by `id`; each entry also carries a display `name` and
  a globally unique `label` (e.g. `High Street (N8)`; duplicate labels get a
  deterministic ` #k`). `name`/`label` are display-only — joining or keying on
  them re-merges every "High Street" in London. Venues attach to the nearest
  cluster of their matched street name (own-borough clusters first) and only
  within **1 km** (`MAX_ASSIGN_M = 1000`); farther venues keep no `street_id`
  (still counted in `venuesTotal`/coverage, not per-street stats). At combine
  time the address matcher re-derives the street from the **longest
  whole-phrase** OSM name in the address (`analyze.norm`), fixing e.g.
  `Shoreditch High Street` being swallowed by `High Street` and
  `Queensbridge Road` by `Bridge Road`.
- Use a **per-tag Jev cache** (`--cache data/jev_match_cache_{tag}.json`,
  `data/jev_review_cache_{tag}.json`) so parallel borough runs don't clobber
  each other's cached decisions.
- Chains are flagged **globally** in the combined bundle
  (`combine_boroughs.py`) but **per-borough** in `results/{tag}_streets.csv`;
  a brand that spans boroughs can therefore show fewer chain rows in a
  per-borough file than in `results/london_venues.csv`.
- **`familiesFine` (cuisine → family) is canonical, not first-seen**:
  `export_viz.canonical_families()` uses the taxonomy
  (`analyze.specific_families()`) and falls back to the majority real family;
  the resolver placeholder `unknown` never votes and is never a key. Web edits
  with `family="unknown"` and a known cuisine get that cuisine's family when
  applied (`normalise_edit_cuisine`); `specific="unknown"` stays as the neutral
  "cuisine unclear" fine label (the webapp always counts it). ~3% of venues
  legitimately carry a family other than their cuisine's (an Italian café is
  `cafe_dessert`/`italian`).
- `.gitignore` must ignore **`/data/` (root only)** — a bare `data/` pattern
  also matches `webapp/src/lib/data/` and would silently un-track the payload.
- `--min-length-m` (default **200 m**) feeds the ranking filter written into the
  index as `minLengthM`: a street is rankable iff `n >= minN` **and** not
  (`0 < length_m < minLengthM`); unknown length (`0`) stays rankable. This
  drops lunch-market/yard segments (Brunswick Centre 55 m, Neal's Yard 68 m,
  Canada Square 121 m, …) from the raw/length/density ranks — 206 of the 550
  streets with stats are rankable in the current five-borough payload.
- **`combine_boroughs.py` payload flags**: `--include-features` (default
  **off**) restores the legacy buffered-ribbon `features` array in
  `borough_<tag>.json`; it is not emitted by default (the webapp never read it,
  and dropping it cuts the JSON payload ~57.71 → 18.36 MiB raw).
  `--pmtiles`/`--no-pmtiles` (default **on**) writes
  `webapp/static/data/streets.pmtiles` for the city map's non-rankable context
  geometry, built by **GDAL 3.11** (`ogr2ogr -f PMTiles`, layer `streets`); this
  runs locally in the combine step, **not** in CI, so `ogr2ogr` must be present
  on the build machine. `--no-pmtiles` omits the archive (and the index's
  `pmtiles` key) and the webapp falls back to the GeoJSON path.
- All Python steps run through **`uv run …`** (no global env in the sandbox);
  webapp bun commands still need the cache/TMPDIR vars listed below.

**Web-search cuisine / verified edits**
- The web pass **excludes chains by default** (`--exclude-chains`;
  `--include-chains` opts back in) — a chain branch is not a cuisine signal.
  The `chain` flag rides from `london_venues.csv` through the inventory into the
  resolver.
- Targeted scraping is **~1 Firecrawl credit per URL** and only fires on
  low-confidence rows (`--scrape-low`, capped by `--max-scrapes`); the initial
  search stays snippet-only (`--no-scrape`). Firecrawl search is ~2 credits per
  request, SearchApi DDG Light ~1.
- **Never put double quotes in search queries** (any provider). `build_query`
  emits plain `name address postcode …`: exact-phrase search returns nothing
  for messy FHRS names (`"GAILS'S BAKERY/KINGS CROSS"`), and Jev scores
  relevance anyway.
- **`browser_ddg` / `--scrape-backend browser` replace Firecrawl at 0 credits.**
  `scripts/cdp_browser.py` attaches to a Chrome **you** start outside the
  sandbox: `google-chrome --remote-debugging-port=9222
  --user-data-dir=$HOME/.cache/ds-chrome`. Chrome 136+ ignores the port on the
  default profile, and the sandbox can reach `localhost:9222` but can't launch
  Chromium. It works in an isolated browser context that is disposed on exit
  and never touches your tabs. Jev only judges; the DuckDuckGo results page is
  URL-addressable, so no Jev action loop is needed. Details:
  [`openwiki/methods/browser-ddg-search.md`](openwiki/methods/browser-ddg-search.md).
- `results/cuisine_overrides.csv` is **committed and PII-minimal** (ids, names,
  borough, cuisine labels/confidences; no addresses/postcodes/streets) and is
  the canonical edit set. The full `results/cuisine_changes.csv`, the ambiguous
  inventory, the priority queue and the audit CSV are **gitignored** (PII).
- A full re-run always starts from raw per-borough CSVs, so `stale` is normally
  0; a row whose current pair no longer equals `current_*` is left untouched
  (safe no-op) rather than overwritten. Re-export the changes when upstream
  labels move. `--cuisine-edits-skip-review` applies only
  `needs_review=false` edits.

**d3-geo / geometry**
- d3-geo wants **clockwise exterior rings** (spherical convention): a CCW ring
  reads as the polygon's *complement* (`geoPath.area` ≈ whole viewport).
  `shapely.ops.orient(poly, sign=-1.0)`. Verify with `geoPath.area` against a
  **fixed-scale projection** — fitting the viewport to the feature itself
  always yields a large area and proves nothing.
- When joining stats to GeoJSON, remember the properties dict is built
  field-by-field in `export_viz.py` — new stat fields must be added there too
  (this bit us twice).
- Street `length_m` in the combined bundle is **clipped to the union of the
  five borough boundaries** (`line.intersection(unary_union(boundaries))`,
  summing line components recursively); the drawn ribbon still uses the full,
  unclipped way geometry. 2 of the 206 rankable street entities match no OSM
  length (15 of the 550 with stats).

**Webapp / bun**
- `~/.bun` is read-only in this sandbox: every bun package command needs
  `BUN_INSTALL_CACHE_DIR=$PWD/.tmp/cache TMPDIR=$PWD/.tmp`.
- Latest SvelteKit uses **`#lib/...` imports** (`$lib` was removed).
- **Tailwind v4 (CSS-first)**: config lives in `webapp/src/app.css`
  (`@import 'tailwindcss'` + `@theme` tokens); plugin `@tailwindcss/vite`; there
  is **no `tailwind.config.js`**.
- **All component styling is Tailwind utilities** — the old scoped `<style>`
  block is gone. Use the `@theme` tokens and `cn()` from `#lib/utils.js` (clsx +
  tailwind-merge). Import helper modules as `#lib/...`, not `$lib`.
- Importing Tailwind fixes the `base < components` layer order, which subtly
  changes layerchart's scatter gridline/tick strokes (cosmetic, accepted).
- Preflight shims for headings/lists/links/`code` and the `.page`
  `content-box` rule live in `app.css`; MapLibre popup theming lives there too.
- bun installs for Tailwind need the usual
  `BUN_INSTALL_CACHE_DIR=$PWD/.tmp/cache TMPDIR=$PWD/.tmp`.
- **Never statically import the payload** (`import data from '…json'`, as the
  old `streets_london.json` did). Vite dev inlines the module's sourcemap as
  ~69 MB of base64 on top of the 14 MB JSON and serves an **83.6 MB** JS module;
  parsing it put main-thread scripting at 5.7–9.7 s and end-to-end ready at
  14.6–22.9 s. Keep the split JSON in `webapp/static/data/` and `fetch()` it.
- **MapLibre GL JS** (not `@layerchart/webgl`) draws both maps. Import it
  **lazily** (`const mod = await import('maplibre-gl')`) and register the
  Vite-bundled worker:
  `import mlWorkerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url'`
  then `mod.setWorkerUrl(mlWorkerUrl)`; import `maplibre-gl/dist/maplibre-gl.css`
  at the top. The page is `ssr = false`, so the client-only maps need no
  `browser` guard.
- **Basemap is OpenFreeMap's public dark vector style**
  (`https://tiles.openfreemap.org/styles/dark`) — free, **no API key and no
  protocol registration**; OpenMapTiles schema, z0–14, glyphs/sprites included.
  Keep attribution (OpenFreeMap + OpenMapTiles + OSM) on the city map; the
  inset disables it (the city map carries it).
- `@layerchart/webgl` and `three` are **no longer bundled** — removed from
  `+page.svelte`; `layerchart` (2D SVG) draws the scatter, the mix treemap
  (`Treemap` from `layerchart/hierarchy` + `d3-hierarchy`) and the explainer's
  sampling `LineChart`. The deps
  (`@layerchart/webgl`, `@threlte/core`, `three`) are still listed in
  `package.json` but unused/unbundled (no `three.js` in client chunks).
- `styles/dark` references a `wood-pattern` sprite that the served `ofm_f384`
  sprite lacks → one **benign** console warning per page (upstream, not ours).
- City selection = a separate `selected` GeoJSON source with a yellow
  fill/line overlay; lens/metric recompute into `mapFC` with a per-feature
  `properties.color`. Hover/click use MapLibre layer events (replaces the old
  layerchart raycast). The map is now **flat** — the WebGL 3D `lift`/z-ordering
  tiers are gone — but pan/zoom works. The inset tooltip is a MapLibre `Popup`,
  not an absolutely-positioned HTML tooltip.
- v1 uses OpenFreeMap's hosted basemap tiles; the **city-map context geometry**
  is now a locally built **PMTiles** archive (see the next bullets). A
  self-hosted PMTiles basemap + R2 remains a later option (GitHub Pages can't
  hold a >100 MiB archive and doesn't support Git LFS).
- **PMTiles is the city-map context source.** Use **`pmtiles@4.5.0`**, import
  its `Protocol` lazily, and call `maplibregl.addProtocol('pmtiles', …)`
  **before** adding the source (otherwise the `pmtiles://` URL has no handler).
  The archive is `webapp/static/data/streets.pmtiles`, layer **`streets`**;
  reference it through an absolute `asset()` URL (`pmtiles://` + base path).
  `<script>` imports the lib lazily so it lands in its own small chunk.
- **Tiles carry only non-rankable context** (`streets-vec-dim`, filter
  `rankable == 0`, `minzoom: 9`); **`overview.json` stays the client-coloured
  rankable overlay** (`streets-casing`/`streets-ranked` + a lens-reduced dim
  layer) because colour depends on the active cuisine lens/metric and cannot be
  baked into tiles. Tile vs overlay is disjoint by construction (the lens can
  only reduce rankability).
- **Borough filter** applies to both tile and overlay layers via
  `['!=', ['index-of', ['concat','|',['get','boroughs'],'|'],
  ['concat','|',tag,'|']], -1]` — `boroughs` is pipe-joined tags, so this
  matches a tag exactly (no substring false positives). Switching boroughs must
  **not** load a whole borough file for the city map; hover/click on tile
  features resolve stats from `index.streets[id]` by id.
- **Fallback when `pmtiles` is absent** (index has no `pmtiles` key, or the
  request fails): use the previous overview + per-borough GeoJSON path
  unchanged. The per-street inset still fetches the selected street's borough
  file(s) for `venuesByStreet`/line.
- **GitHub Pages Range reliability**: Pages does not document dependable `206`
  semantics. Test the deployed archive with
  `curl -H 'Range: bytes=0-1023' <url>`; if it is unreliable, serve the archive
  from R2/CDN. The 6.91 MiB archive is under the repo's 100 MB file limit.
- **MapLibre container must not use `absolute inset-0`** — MapLibre forces
  `position: absolute` on its container, leaving the canvas 300 px inside a
  taller box. Use **`h-full w-full`** instead (fit zoom rose 8.26 → 9.23).
- Svelte keyed `{#each}` throws `each_key_duplicate` at runtime — key street
  entries by the spatial `id`, never by `name`/`label` alone (see the
  Pipeline/data gotcha above).
- JSON imports need `as unknown as {...}` casts (literal types too narrow).

## Webapp

```sh
cd webapp && bun run dev        # http://localhost:5173
bun run check && bun run build  # must pass before committing
```

Single explanatory page over the **combined five-borough London data**, split
into a small global index (`webapp/static/data/london.json`, 1.64 MiB) plus one
geometry file per borough (`webapp/static/data/borough_<tag>.json`, 9.43 MiB
across five files; 11.07 MiB total). The page is client-only
(`src/routes/+page.ts` sets `ssr = false`): on mount it `fetch`es
`/data/london.json` — `area`, `boroughs[{tag,name,file}]`, `stats`,
`statsByBorough`, `families`, `familiesFine`, `bbox`, `minN`, `minLengthM`,
and a `streets` map keyed by the spatial `id` (`name`, `label`, `boroughs[]`,
`n`, `kinds`, `simpson`, `shannon`, `mix`, `mix_fine`, `length_m`, `sample`,
`venues`) — renders search/leaderboard/scatter from it immediately, then
progressively fetches all five borough files in parallel. Borough files carry
only `features` (geometry + `id`/`name`/`label`/`borough`/`borough_tag`),
`streetLines` and `venuesByStreet`; stats are joined to geometry by `id`, and
both geometry maps are keyed by `id` too. Search, leaderboard, detail card and
map display the human `label` but carry the `id` as the stable key. The
per-street detail map merges `streetLines`/`venuesByStreet` across every
borough listed in `streets[id].boroughs`, so cross-borough streets stay whole.
Adding a council needs only a `BOROUGH_NAMES` entry in
`scripts/combine_boroughs.py` + a pipeline run — there is no per-borough
webapp code.

UX: hero → **"Find a street" search** (all 6,488 street entities, scored or
not; keyboard + outside-click handling; cross-borough selection widens the
borough filter) → interactive Simpson explainer (sample-two-random-venues
widget) → "Cuisine lenses" (broad families vs specific cuisines + family on/off
filters — recomputes the index client-side, map/leaderboard/detail all follow)
→ **borough selector** ("All five boroughs" + each borough) → **MapLibre city
map** (OpenFreeMap `styles/dark` vector basemap; a GeoJSON `streets` source
tinted per feature from the active lens/metric → `streets-fill` + `streets-line`;
a separate yellow `selected` overlay; hover popup + click-to-select via MapLibre
events; pan/zoom, fit to `index.bbox`, basemap POI layers hidden, attribution
shown; the legend is a brushable histogram of the scored streets along the
colour ramp — dragging keeps only that colour slice on the map and fades the
rest in the scatter) → per-street detail card with a **per-street MapLibre inset** (one
MapLibre instance fitted to the OSM line + every independent venue; dark casing
+ `#fde725` line; family-coloured circle layer with unknown `#7a8290`;
postcode-centroid coincident venues fanned on a deterministic ~8e-5° ring;
popup tooltip; local legend that follows the lens — families, or in the specific
lens every cuisine grouped by family with per-cuisine shades shared with the
treemap; `scrollZoom` off, no rotation, attribution
off) followed by plain-English score, an all-cuisines **mix treemap** (nested by
family in the specific lens; tooltips give share and share²; clicking a tile
lists every venue of that kind and solos it on the inset), venue sample,
formula → scatter (layerchart `ScatterChart`, metric vs venue count, annotated
with a median line, a top-10% band and callouts on the #1 / busiest / selected
street) → **combined London leaderboard** (median tick) → method & caveats. The
explainer adds a sampling `LineChart` converging on the true index. Chart
inspiration credits live in `openwiki/design/visual-inspiration-and-credits.md`
(never under a chart); gotchas in
`openwiki/results/webapp-annotated-charts.md`. A
**metric toggle** switches raw Simpson / length-adjusted / kinds-per-100 m /
rarity-weighted and reacts to the active cuisine lens (map, leaderboard,
detail, hero chip and the size-vs-diversity scatter all follow). Streets that
fail the ranking filters
(`n < minN`, or `0 < length_m < minLengthM`) still render the map/legend but
show a "not ranked" note instead of a rank/score (raw Simpson only when
`n >= 2`); chains are excluded from the venue markers. Mobile-first single
column. Per-street stats live in the index's `streets` map; features carry only
`id`/`name`/`label` and the borough props. Geometry maps: `streetLines` (6,422
ids / 22,509 simplified lines) and `venuesByStreet` (1,214 ids / 7,565
independents-only points, unknown cuisine kept grey). Total payload 11.07 MiB —
still cheaper than the old single ~13.4/14 MB `streets_london.json`.

**Maps — MapLibre + OpenFreeMap.** Both views are MapLibre GL JS over
OpenFreeMap's public dark vector style, imported lazily with the Vite
`?worker&url` worker (see the gotchas above). The city map adds the
lens/metric-aware GeoJSON `streets` source (per-feature `properties.color`) as
`streets-fill` (opacity 0.85) + `streets-line`, plus a yellow `selected`
source/layers; hover shows a MapLibre popup and click selects, replacing the old
layerchart raycast. The inset is one MapLibre instance (`street-line` casing +
`#fde725` line, `street-venues` family-coloured circles, `fitBounds` padding 32
with a ~275 m minimum span). The map is **flat** — the old WebGL 3D
`lift`/z-ordering tiers are gone — but pan/zoom now works. Measured build:
initial route chunk ~212.9 kB (gzip 65.2 kB); MapLibre is a separate dynamic
chunk (~1,116.7 kB, gzip 305.6 kB) plus a 556.3 kB worker, and there is no
`three.js` in the client chunks. `bun run check` 0 errors (2 pre-existing a11y
warnings); `bun run build` passes. Recorded in
[`openwiki/results/webapp-maplibre-openfreemap.md`](openwiki/results/webapp-maplibre-openfreemap.md).

Two-level taxonomy: families (13 broad groups) and specifics (uyghur, sushi,
kebab, pizza…) — per-street `mix` and `mix_fine` counts, `familiesFine`
(specific→family) map in the JSON. The fine lens can re-rank streets
(Holloway Road overtakes Stroud Green Road in specific mode).

## Deploying to GitHub Pages

The webapp builds to a **fully static** site (GitHub Pages project URL
`https://<owner>.github.io/diverse-streets/`).

- **Adapter**: `@sveltejs/adapter-static` with `fallback: '404.html'`
  (`webapp/vite.config.ts`); `adapter-auto` is no longer imported. The route
  sets `export const prerender = true` alongside `ssr = false`, so the build
  emits a prerendered client shell.
- **Base path**: `paths.base` reads `process.env.BASE_PATH` (default `''`), so
  local dev/build is unchanged while CI sets `BASE_PATH=/diverse-streets`
  (Actions supplies it from `configure-pages`). All data fetches go through
  `import { asset } from '$app/paths'` — `fetch(asset('data/...'))` (SvelteKit 3
  no longer exports `base`; `asset()` prefixes the base path). Never hardcode
  root-absolute asset paths. Only `https://tiles.openfreemap.org/styles/dark`
  and the MapLibre `?worker&url` import are exempt.
- **CI**: `.github/workflows/deploy.yml` — checkout → setup-bun →
  configure-pages (captures `base_path`) → `bun install --frozen-lockfile` →
  `bun run build` with `BASE_PATH` → upload-pages-artifact → deploy-pages.
  `webapp/static/.nojekyll` is committed (and the artifact upload sets
  `include-hidden-files: true`) so `_app/` is served.
- **Committed vs ignored**: only source and the derived payload are published.
  **Committed**: `webapp/static/data/*.json`, `webapp/static/.nojekyll`,
  scripts, docs, `results/*_streets.csv`. **Ignored / never published**:
  raw `data/` (OSM/FHRS JSON, FSQ parquet, caches), `results/*_venues.csv`,
  `results/*_venues_merged.csv`, `results/*_jev_matches.csv`,
  `results/*_review_resolutions.csv`, and the stale `webapp/src/lib/data/`
  static payload.
- **Licence / PII policy**: publish the derived, aggregated payload only —
  never raw venue records, FSQ parquet or match/review caches (see
  `DATA-LICENSES.md`, `PRIVACY.md`). Keep OSM (ODbL), FHRS (OGL v3.0) and
  basemap attribution on the page and in the repo.

## Current results (five-borough London, independents only)

Combined bundle (`results/london_venues.csv`, `results/london_streets.csv`,
`webapp/static/data/{london,borough_*}.json`):

- 8,971 per-borough rows → 8,959 after cross-borough dedupe → 1,326 chains
  removed globally → **7,633 independents, 5,335 scored (70%)**;
  **6,488 street entities** (6,488 unique labels; 365 names split into >1
  entity), 550 with stats, **206 rankable (n ≥ 6 and length 0 or ≥ 200 m)**;
  22,454 ribbons. `results/london_streets.csv` and `london.json` agree on
  `boroughs` (entity way tags ∪ venue borough tags).
- **205 venue rows now carry `cuisine_source="web"`** after the verified
  web-search edits (198 PII-minimal override rows; chains were excluded from
  the web pass), so `results/london_venues.csv` and the payload inherit the
  corrected cuisine labels.
- Venue assignment diagnostics: the longest-phrase address re-match reassigned
  367 venues; venues >400 m from their entity fell **234 → 43 (pre-cap) → 11
  (post-cap)**, max assigned distance 944 m.
- Raw Simpson top: Tottenham Lane 0.868 (48), Lower Clapton Road 0.867 (26),
  Holloway Road 0.865 (110), Leather Lane 0.865 (50), West Green Road 0.865
  (41).
- Length-adjusted top: East Bay Lane 1.248 (225 m), Exmouth Market 1.211
  (244 m), Leather Lane 1.202 (435 m), Crouch Hill (N4) `Crouch Hill#2` 1.193
  (485 m), Charlotte Street 1.176 (448 m).
- Kinds/100 m top: Goodge Street 3.929 (204 m), Exmouth Market 3.684, East Bay
  Lane 3.560, Endell Street 2.773, Store Street 2.738.
- Length-normalisation finding: OLS `simpson ≈ 0.757 + 0.045·ln(length_km)` on
  the rankable entities with a known length; r(Simpson, ln length)=0.27,
  r(kinds, ln length)=0.48, r(kinds, ln n)=0.79 — the length effect is on
  richness, not the pairwise mix.
- Islington reference: 1,713→1,639 merged; 800/1,577 independents scored (47%)
  pre-merge, merged coverage 1,280/1,639 (78%). The pre-merge Islington-only
  family lens had Holloway Road 0.887 (92 venues), Caledonian Road 0.874, Essex
  Road 0.862; specific lens Holloway Road 0.95 (35 kinds).
- Coverage is still the main limitation → next: Foursquare FSQ OS Places /
  Overture backfill (see `openwiki/data/supplementary-datasets.md`) for the
  remaining boroughs, then all of Greater London via the FHRS bulk CSV +
  Geofabrik extract.

### Current results (Zone 3, 24 authorities)

The full Zones 1–3 build supersedes the five-borough figures above
([plan + follow-ups](openwiki/results/zone-3-expansion-plan.md)):

- 35,811 rows → 35,734 after dedupe; 9,480 chains removed → **26,254
  independents, 17,235 scored (66%)**; **38,407 street entities** (4,374 names
  split), 2,038 with stats, **692 rankable**; payload **18.36 MiB JSON**
  (`features` dropped; `london.json` 8.83 MiB + `overview.json` 0.64 MiB + 24
  borough files) **+ 6.91 MiB PMTiles**; first-load transfer **~1.9 MiB**
  (index gzip 1.08 + overview gzip 0.12 + ~0.72 tiles). A
  `--include-features` build restores the old 57.71 MiB payload.
- Raw Simpson top: South End (CR0) 0.893 (22) after the 2026-12-13 cuisine
  edits (High Road Leytonstone was 0.893 before them, now 0.888);
  length-adjusted: Stoney Street 1.202; kinds/100 m: George Street (CR0) 3.943
  (34).
- **1,756 venues carry `cuisine_source="web"`** (1,765 override rows, 478
  `needs_review=true`). **The whole 24-authority ambiguous-cuisine queue is
  resolved**: all 4,361 primary non-chain venues (4,362 rows), with
  2026-12-13/14 browser_ddg edit rates of 69% high / 45% Zone-3 quota / 40%
  medium / 33% low. Against the
  no-edits baseline, raw Simpson moved on 409 streets and 13 of the top 20
  survive. Next: the 997-row human review queue, or a fresh inventory after
  upstream data changes.
- Rebuilding the inventory can **re-assign venues to other streets**, so
  never join edits on `(name, street)` alone. The export carries
  `fsq_place_id` and `build_cuisine_overrides.py` prefers it. The inventory
  can also hold one venue twice under different streets: the resolver dedupes
  selection and `--skip-existing` on name+street **or** FSQ id+name
  (`venue_keys()`). Rows whose browser search never ran (Chrome unreachable) are not written, and neither are rows that raise (e.g. a
  Jev/TypeSafe timeout), so an interrupted run or API hiccup loses nothing:
  re-run with `--skip-existing`.
- **Rarity-weighted top:** Upper Street 22.7 (65), then Portobello Road 21.7
  and Chalk Farm Road 21.6 since the 2026-12-13/14 cuisine edits (Chalk Farm
  Road led before them); family-lens: Stoney Street 10.463 (14) and
  Totterdown Street 10.462 (8), a near-tie — effective cuisine count with city-wide rarity weights
  (fine 120 labels, cap at ≤10 venues); nearly length-neutral (r = 0.12).
  See `openwiki/methods/rarity-weighted-diversity.md`.

## Skills available in this repo (.agents/skills/)

| Skill | Location | Use when |
|---|---|---|
| `okf-open-knowledge-format` (Open Knowledge Format, v0.2) | `.agents/skills/okf-open-knowledge-format/SKILL.md` (+ `references/`, `scripts/validate.sh`) | Structuring knowledge as an OKF-conformant bundle. Source: [fabricioctelles/skills](https://github.com/fabricioctelles/skills) (Apache-2.0, upstream [GoogleCloudPlatform/open-knowledge-format](https://github.com/GoogleCloudPlatform/open-knowledge-format)) |

## Environment notes

- Sandboxed (bubblewrap): writes are scoped to this project dir and `~/.pi`
  (note `~/.bun` is read-only — see bun gotcha above).
- Git repo on branch `main`; `.gitignore` excludes `/data/` (root only),
  `.tmp/`, `webapp/{node_modules,.svelte-kit,build}/`.
- Toolchain: **uv** for Python, **bun** for the webapp (no npm). Secrets live in
  `.env` (loaded by `load_env`): `FSQ_ACCESS_TOKEN`, `TYPESAFE_API_KEY`,
  `FIRECRAWL_API_KEY` (Firecrawl search/scrape), `SEARCHAPI_API_KEY` (SearchApi
  DuckDuckGo Light). See `.env.example`. The keyless `browser_ddg` path needs
  neither key, only a Chrome on `$CHROME_CDP` / `--cdp` (default
  `http://127.0.0.1:9222`).
