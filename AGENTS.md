# diverse-streets

Geospatial analysis to find the most cuisine-diverse street in London.
Working proof of concept for **Finsbury Park** and **all of Islington**;
the pipeline is parameterised so any area is a repeatable one-liner.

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
- **Validate** after changes: `bash skills/okf-open-knowledge-format/scripts/validate.sh openwiki/`
  (must pass the 3 conformance rules). The bundled validator rejects *any*
  frontmatter on `index.md`, including `okf_version`.
- Prefer `okflint` (`uv tool install okflint`) if available — see the skill
  for usage.

Structure: `openwiki/methods/` (metrics, playbooks), `openwiki/data/`
(dataset concepts), `openwiki/results/` (PoC results, plans, implementation
notes). Extend as the project grows.

## Repo layout

```
scripts/          fetch_osm.py / fetch_fhrs.py / analyze.py / export_viz.py (uv)
data/             raw downloads (gitignored) — OSM + FHRS JSON per --tag
results/          per-tag venue/street CSVs (committed)
openwiki/         OKF knowledge bundle
skills/           okf-open-knowledge-format skill
docs/research.md  original research write-up
webapp/           SvelteKit visualisation (bun)
```

## Running the pipeline (Python via `uv`)

```sh
# 1–3. one area = four commands; --tag namespaces every file
uv run scripts/fetch_osm.py  --bbox "S,W,N,E" --tag islington   # POIs + named streets + boundary relation
uv run scripts/fetch_fhrs.py --authority <LocalAuthorityId> --tag islington
uv run scripts/analyze.py    --tag islington --bbox "S,W,N,E"   # -> results/{tag}_{venues,streets}.csv
uv run scripts/export_viz.py --tag islington --area "Islington, London"  # -> webapp/src/lib/data/streets_{tag}.json
```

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
  errors + screenshots, desktop and mobile viewports. `bun run check`
  (svelte-check) and `bun run build` must pass.
- Headless browser quirks: full chromium crashes on crashpad in the sandbox —
  use `chromium_headless_shell-*/chrome-headless-shell` via `CHROME_PATH`.
  playwright-core's bundled version may expect newer browser builds than
  installed — pass the explicit executable path.

## Key gotchas (learn the hard way, so read first)

**FHRS API**
- Requires header **`x-api-version: 2`** — without it every call 404s with
  "The API 'X' doesn't exist". No key needed.
- Totals live under `meta.totalCount`, not `total`.
- `Establishments?longitude=&latitude=&maxDistanceLimit=` radius search works
  (miles); for whole-borough use `localAuthorityId=` (Islington = 106).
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

**d3-geo / geometry**
- d3-geo wants **clockwise exterior rings** (spherical convention): a CCW ring
  reads as the polygon's *complement* (`geoPath.area` ≈ whole viewport).
  `shapely.ops.orient(poly, sign=-1.0)`. Verify with `geoPath.area` against a
  **fixed-scale projection** — fitting the viewport to the feature itself
  always yields a large area and proves nothing.
- When joining stats to GeoJSON, remember the properties dict is built
  field-by-field in `export_viz.py` — new stat fields must be added there too
  (this bit us twice).

**Webapp / bun**
- `~/.bun` is read-only in this sandbox: every bun package command needs
  `BUN_INSTALL_CACHE_DIR=$PWD/.tmp/cache TMPDIR=$PWD/.tmp`.
- Latest SvelteKit uses **`#lib/...` imports** (`$lib` was removed).
- WebGL (if ever revived) renders client-side only → `ssr = false`; the
  current SVG page SSRs fine.
- Core layerchart `GeoPath` renders a collection as **one** path with one
  event handler — no per-feature events. The page therefore hand-rolls the
  SVG map with d3-geo (one `<path>` per street). `@layerchart/webgl`
  (extruding GeoPath, GeoTile, perspective camera) is installed if we revive
  the 3D "diversity skyline".
- Svelte keyed `{#each}` throws `each_key_duplicate` at runtime — multiple
  OSM ways share street names; never key by name alone.
- JSON imports need `as unknown as {...}` casts (literal types too narrow).

## Webapp

```sh
cd webapp && bun run dev        # http://localhost:5173
bun run check && bun run build  # must pass before committing
```

Single explanatory page: hero → interactive Simpson explainer (sample-two-
random-venues widget) → "Cuisine lenses" (broad families vs specific
cuisines + family on/off filters — recomputes the index client-side, map/
leaderboard/detail all follow) → flat SVG map (tap/hover streets) → per-
street detail card (plain-English score, mix bars, venue sample, formula) →
leaderboard → method & caveats. Mobile-first single column.

Two-level taxonomy: families (13 broad groups) and specifics (uyghur, sushi,
kebab, pizza…) — per-street `mix` and `mix_fine` counts, `familiesFine`
(specific→family) map in the JSON. The fine lens can re-rank streets
(Holloway Road overtakes Stroud Green Road in specific mode).

## Current results (Islington)

- 907 of 1,713 venues scored (53% coverage) across 36 streets with ≥6 venues.
- Family lens: Stroud Green Road 0.889 (#1), Holloway Road 0.879 (107 venues),
  Essex Road 0.873, Caledonian Road 0.867, Upper Street 0.863.
- Specific lens: Holloway Road #1 (0.95, 35 kinds, 25.0 effective kinds).
- Coverage is the main limitation → next: Foursquare FSQ OS Places / Overture
  backfill (see `openwiki/data/supplementary-datasets.md`), then all of
  Greater London via the FHRS bulk CSV + Geofabrik extract.

## Skills available in this repo (skills/)

| Skill | Location | Use when |
|---|---|---|
| `okf-open-knowledge-format` (Open Knowledge Format, v0.2) | `skills/okf-open-knowledge-format/SKILL.md` (+ `references/`, `scripts/validate.sh`) | Structuring knowledge as an OKF-conformant bundle. Source: [fabricioctelles/skills](https://github.com/fabricioctelles/skills) (Apache-2.0, upstream [GoogleCloudPlatform/open-knowledge-format](https://github.com/GoogleCloudPlatform/open-knowledge-format)) |

## Environment notes

- Sandboxed (bubblewrap): writes are scoped to this project dir and `~/.pi`
  (note `~/.bun` is read-only — see bun gotcha above).
- Git repo on branch `main`; `.gitignore` excludes `data/`, `.tmp/`,
  `webapp/{node_modules,.svelte-kit,build}/`.
- Toolchain: **uv** for Python, **bun** for the webapp (no npm).
