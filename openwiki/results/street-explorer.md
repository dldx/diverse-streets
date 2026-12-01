---
type: Result
title: Searchable street explorer and per-street map
description: How the five-borough webapp lets you search all 6,488 spatial street entities and draws an OSM centre-line plus every independent venue from the split, runtime-fetched, id-keyed index + per-borough payload, including streets below the ranking threshold.
tags: [results, webapp, search, street-map, d3-geo, fhrs, payload]
status: stable
generated: { by: coding-agent/pi, at: 2026-11-28T12:00:00Z }
stale_after: 2027-11-23T00:00:00Z
sources:
  - id: combine-boroughs
    resource: /scripts/combine_boroughs.py
    title: combine_boroughs.py — writes the split webapp payload (index + per-borough streetLines/venuesByStreet)
  - id: london-index
    resource: /webapp/static/data/london.json
    title: Global index — 6,488-entity id-keyed streets map, minN, minLengthM
  - id: borough-files
    resource: /webapp/static/data/borough_camden.json
    title: One geometry payload per borough (features, streetLines, venuesByStreet)
  - id: page
    resource: /webapp/src/routes/+page.svelte
    title: Single-page webapp — search card, SVG street map, detail branches
  - id: dbg
    resource: /webapp/dbg.mjs
    title: Headless verification scenarios (incl. street search + 390 px overflow)
  - id: london-five-boroughs
    resource: /results/london-five-boroughs.md
    title: Combined London dataset and length normalisation
---

# What was added

The webapp previously only let you explore streets already scored by the
Simpson index (550 entities with stats). A **"Find a street"** card after the
hero now searches all **6,488 spatial street entities** in the combined index —
scored or not — and a **per-street map** shows the selected street's
centre-line and every independent venue on it. Entities are keyed by the
spatial `id`; the human `label` (e.g. `High Street (N8)`) is display-only.

## Payload fields (split by borough)

The payload is **not** statically imported. It lives in
`webapp/static/data/` and is `fetch()`ed at runtime, split into a small global
index plus one geometry file per council (see
[Webapp split payload](/results/webapp-split-payload.md)):[^combine-boroughs]

- **`london.json`** (index, 1.64 MiB) — `area`, `boroughs[{tag,name,file}]`,
  `stats`, `statsByBorough`, `families`, `familiesFine`, `bbox`, `minN`,
  `minLengthM`, and a `streets` map **keyed by the spatial `id`** covering
  **all 6,488 street entities** (scored or not). Each entry carries `name`,
  `label`, `boroughs` (the councils the entity appears in), `n`, `kinds`,
  `simpson`, `shannon`, `mix`, `mix_fine`, `length_m`, `sample` (up to 12
  venues) and `venues` (independent venue count). Search, the leaderboard and
  the scatter are driven by this file alone.[^london-index]
- **`borough_<tag>.json`** (one per council: Camden 2.19, Hackney 1.80,
  Haringey 1.57, Islington 1.49, Tower Hamlets 2.39 MiB) — `features` whose
  properties are `id`, `name`, `label`, `borough` and `borough_tag` (all
  statistics are joined from the index by `id`), plus the two id-keyed geometry
  maps:
  - `streetLines: { id: [[[lon, lat], …], …] }` — every deduped OSM way used
    for the ribbons, clipped to the five-borough `union_boundary` (the same
    intersection used for length), split into `LineString` components and
    simplified at `0.0002°` (~22 m) with coordinates rounded to 5 dp. A way
    that clips to nothing falls back to its full geometry, so every street
    entity keeps a line. Across the five files: **6,422 ids / 22,509
    simplified lines**, a superset of the index entities.
  - `venuesByStreet: { id: [{ name, lat, lon, family, specific, source,
    cuisine_source }] }` — independent venues only (`chain` false), with a
    non-empty `street_id` and numeric lat/lon, rounded to 6 dp. Venues whose
    cuisine is unknown keep `family: null` so the UI can still show them grey.
    Across the five files: **1,214 ids / 7,565 venue points**.

Total payload is **11.07 MiB** (1.64 MiB index + 9.43 MiB across the five
borough files) versus the old single ~13.4/14 MB `streets_london.json` that was
statically imported and made Vite serve an 83.6 MB dev JS module.[^borough-files]

## Search

The results list is computed from the index's `streets` keys (all 6,488
entities): case-insensitive startswith matches on `label`/`name` rank above
substring matches, tie-broken by independent venue count then label, capped at
10 rows. Enter selects the first result, Escape clears, and an outside click
closes the list. Selecting a street that the active borough filter hides first
widens `boroughTag` to include that street's boroughs (or `all`), so the detail
card can resolve it and fetch its geometry, then scrolls the detail/map section
into view.

> Svelte 5 gotcha: `oninput` is a *delegated* event, so `event.currentTarget` is
> the delegation root — read `event.target.value` instead, otherwise the input
> value is read as `undefined` and the field resets.

## Per-street map

The detail section renders an SVG (`viewBox="0 0 800 420"`, responsive width,
dark background) whenever a street is selected, including `n < 6`. Its geometry
is merged across councils: the page reads `streets[id].boroughs` from the
index, then concatenates `streetLines[id]` and `venuesByStreet[id]` from
every one of those loaded `borough_<tag>.json` files before fitting the
projection, so cross-borough streets (Old Street, Seven Sisters Road) stay
whole while split same-named roads stay apart. Then:

- a d3 `geoMercator()` projection fitted with ~20 px padding to a
  `GeometryCollection` of the street's `MultiLineString` lines and a
  `MultiPoint` of its venue coordinates (either half may be empty);
- the line(s) drawn with a dark halo (`#0b0e14`, width 6) under a bright
  `#fde725` line (width 2.5) via `geoPath(projection)`;
- every venue as a dot coloured by cuisine family (`famColor`), cuisine-unknown
  venues neutral grey with a lighter fill, radius 5 (3.5 above 80 venues);
- **postcode-centroid nudge:** FHRS geocodes are postcode centroids, so many
  venues share exact coordinates. Dots are grouped by rounded projected pixel
  position and coincident groups are fanned onto a small ring (radius
  `5 + min(4, √count)` px) so every venue is visible;
- hover/focus/tap a dot for a tooltip with the venue name, `specific || family`
  (or "cuisine unknown") and the source / FSQ-cuisine badge;
- a legend with one chip per cuisine family present (counts included, "unknown"
  for missing cuisine). Clicking a chip dims/hides that family in this map only
  (local state, independent of the global cuisine lens), with an "all" reset.

Header copy shows the street name, borough label, `N independent venues · M
scored` and `length_m` when known. Chains are excluded from the markers,
matching the independents-only index; this is stated under the map.

## Streets below the threshold

For `n < 6` the detail card still shows the map and legend but replaces the
rank badge and score with: "Only {n} scored venue(s) — below the 6-venue
threshold, so this street isn't ranked." When `n >= 2` the raw Simpson is shown
labelled "raw Simpson (unranked)"; it is never presented as a ranking.

## Verification

- `uv run scripts/combine_boroughs.py` — index `streets` 6,488 id keys (550
  with stats), 6,488 unique labels; five borough files with 22,454 feature
  ribbons; merged `streetLines` 6,422 ids / 22,509 simplified lines and
  `venuesByStreet` 1,214 ids / 7,565 venues; total payload 11.07 MiB (index
  1.64 MiB + 9.43 MiB of borough files).
- `bun run check` — 0 errors, 4 pre-existing a11y warnings; `bun run build`
  passes.
- `webapp/dbg.mjs` now has **8 scenarios**, including "street search + street
  map" (Holloway Road: 1 street path, 144 venue dots, 15 legend chips) and a
  fresh 390 px mobile run (`scrollWidth == clientWidth == 390`, map card fits).
- Screenshots spot-checked: Holloway Road (144 independent venues, 110 scored,
  4.0 km), Grafton Way (unscored note + raw 0.38), Brick Lane at 390 px
  (108 dots, no overflow).

## Caveats

- 5,265 ids have a line but no independent venue (mostly residential ways);
  the map then shows the line and an empty legend.
- One line-only entity (`Camden Market North Yard Entrance`) has a line but no
  ribbon feature (its way buffered to nothing), hence 6,422 line ids across
  the borough files vs 22,454 feature ribbons / 6,488 index entities.
- 15 of the 550 scored entities still have no OSM length, so the header omits
  the length for them (and they stay rankable under `minLengthM`).
- Selecting a street re-renders the WebGL overview map; under software rendering
  (headless SwiftShader) this can stall the main thread for tens of seconds, so
  the dbg search scenario polls via `page.evaluate` rather than Playwright's
  30-second actionability/textContent caps.

## Related

- [London five boroughs](/results/london-five-boroughs.md) — the combined dataset and leaderboard
- [Street assignment](/methods/street-assignment.md) — why FHRS geocodes are postcode centroids
- [Chain detection](/methods/chain-detection.md) — why chains are excluded
- [Webapp implementation](/results/webapp-layerchart-implementation.md) — WebGL map and SvelteKit gotchas

[^combine-boroughs]: `scripts/combine_boroughs.py`
[^london-index]: `webapp/static/data/london.json`
[^borough-files]: `webapp/static/data/borough_<tag>.json`
[^page]: `webapp/src/routes/+page.svelte`
[^dbg]: `webapp/dbg.mjs`
[^london-five-boroughs]: `openwiki/results/london-five-boroughs.md`
