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
                  combine_boroughs.py (uv)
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
- `.gitignore` must ignore **`/data/` (root only)** — a bare `data/` pattern
  also matches `webapp/src/lib/data/` and would silently un-track the payload.
- `--min-length-m` (default **200 m**) feeds the ranking filter written into the
  index as `minLengthM`: a street is rankable iff `n >= minN` **and** not
  (`0 < length_m < minLengthM`); unknown length (`0`) stays rankable. This
  drops lunch-market/yard segments (Brunswick Centre 55 m, Neal's Yard 68 m,
  Canada Square 121 m, …) from the raw/length/density ranks — 206 of the 550
  streets with stats are rankable in the current five-borough payload.
- All Python steps run through **`uv run …`** (no global env in the sandbox);
  webapp bun commands still need the cache/TMPDIR vars listed below.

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
  `+page.svelte`; `layerchart` remains only for the `ScatterChart`. The deps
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
- v1 uses OpenFreeMap's hosted tiles; a **self-hosted PMTiles + R2** setup is
  the later option (GitHub Pages can't hold a >100 MiB archive and doesn't
  support Git LFS).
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
shown) → per-street detail card with a **per-street MapLibre inset** (one
MapLibre instance fitted to the OSM line + every independent venue; dark casing
+ `#fde725` line; family-coloured circle layer with unknown `#7a8290`;
postcode-centroid coincident venues fanned on a deterministic ~8e-5° ring;
popup tooltip; local family legend; `scrollZoom` off, no rotation, attribution
off) followed by plain-English score, mix bars, venue sample, formula → scatter
(layerchart `ScatterChart`, Simpson vs venue count — the only remaining
layerchart use) → **combined London leaderboard** → method & caveats. A
**metric toggle** switches raw Simpson / length-adjusted / kinds-per-100 m and
reacts to the active cuisine lens (map, leaderboard, detail and hero chip
follow; the scatter stays on raw Simpson). Streets that fail the ranking filters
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

## Skills available in this repo (.agents/skills/)

| Skill | Location | Use when |
|---|---|---|
| `okf-open-knowledge-format` (Open Knowledge Format, v0.2) | `.agents/skills/okf-open-knowledge-format/SKILL.md` (+ `references/`, `scripts/validate.sh`) | Structuring knowledge as an OKF-conformant bundle. Source: [fabricioctelles/skills](https://github.com/fabricioctelles/skills) (Apache-2.0, upstream [GoogleCloudPlatform/open-knowledge-format](https://github.com/GoogleCloudPlatform/open-knowledge-format)) |

## Environment notes

- Sandboxed (bubblewrap): writes are scoped to this project dir and `~/.pi`
  (note `~/.bun` is read-only — see bun gotcha above).
- Git repo on branch `main`; `.gitignore` excludes `/data/` (root only),
  `.tmp/`, `webapp/{node_modules,.svelte-kit,build}/`.
- Toolchain: **uv** for Python, **bun** for the webapp (no npm).
