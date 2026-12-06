---
type: Result
title: Webapp split payload by council and minimum-length ranking
description: Why the five-borough webapp moved from one statically imported 14 MB JSON to a fetched, id-keyed index plus per-borough geometry files, and how the 200 m ranking filter changed the leaderboards.
tags: [results, webapp, payload, performance, vite, sveltekit, length, london]
status: stable
generated: { by: coding-agent/pi, at: 2026-11-28T12:00:00Z }
stale_after: 2027-11-24T00:00:00Z
sources:
  - id: combine-boroughs
    resource: /scripts/combine_boroughs.py
    title: combine_boroughs.py — per-borough merge, global chain flags, split payload and min-length filter
  - id: london-index
    resource: /webapp/static/data/london.json
    title: Global webapp index (area, boroughs, stats, families, minN/minLengthM, per-street stats)
  - id: borough-files
    resource: /webapp/static/data/borough_camden.json
    title: One geometry payload per borough (features, streetLines, venuesByStreet)
  - id: page
    resource: /webapp/src/routes/+page.svelte
    title: Client-side loaders (index first, then borough files) and isRankable
  - id: page-ts
    resource: /webapp/src/routes/+page.ts
    title: Page disables SSR because all data is fetched on mount
  - id: london-five-boroughs
    resource: /results/london-five-boroughs.md
    title: Combined London dataset and leaderboards
  - id: length-normalisation
    resource: /methods/length-normalisation.md
    title: Length normalisation method and the min-length ranking rule
---

# Scope

`combine_boroughs.py` used to write one ~14 MB
`webapp/src/lib/data/streets_london.json` that the SvelteKit page
**statically imported**. The page now ships a small global index plus one
geometry file per council, all in `webapp/static/data/` and fetched at
runtime.[^combine-boroughs] [^london-index] [^borough-files]

This concept records the architecture, the measured reason for the change and
the 200 m minimum-length ranking filter that shipped with it. The underlying
dataset and leaderboards are in
[London Five Boroughs](/results/london-five-boroughs.md); the metric method is
in [Length Normalisation](/methods/length-normalisation.md).

## Why the static import was pathological

A static ESM import makes Vite transform the JSON *and* emit its sourcemap. In
dev, the base64-inlined sourcemap travelled over the wire as part of the JS
module:

| quantity | measured |
|---|---|
| old payload | `streets_london.json`, ~14.3 MB |
| inline base64 sourcemap | ~69.3 MB |
| **dev JS module response** | **~83.6 MB (uncompressed)** |
| main-thread scripting | 5.7–9.7 s |
| end-to-end ready | 14.6–22.9 s |

Serving the same JSON as a **static asset** avoids the transform and the
sourcemap entirely; the browser downloads and `JSON.parse`s plain files. There
is no longer an 80 MB module to parse on the main thread.

## Payload shapes

### Index — `webapp/static/data/london.json` (1.64 MiB)

```jsonc
{
  "area": "London (5 boroughs)",
  "boroughs": [{ "tag": "camden", "name": "Camden", "file": "borough_camden.json" }],
  "stats": { "venuesTotal": 7633, "venuesChains": 1326, "venuesScored": 5335, "coverage": 0.7, "cuisineFromFsq": 1630 },
  "statsByBorough": { "camden": { /* same shape */ } },
  "families": [ /* 13 broad cuisine families */ ],
  "familiesFine": { "uyghur": "east_asian" /* specific -> family */ },
  "bbox": [51.4845, -0.2135, 51.6112, 0.0099],
  "minN": 6,
  "minLengthM": 200.0,
  "streets": {
    "High Street#1": {
      "name": "High Street",
      "label": "High Street (N8)",
      "boroughs": ["haringey"],
      "n": 24, "kinds": 9, "simpson": 0.795, "shannon": 1.87,
      "mix": { /* family -> count */ }, "mix_fine": { /* specific -> count */ },
      "length_m": 722.0, "sample": [ /* up to 12 venues */ ], "venues": 27
    }
  }
}
```

`streets` has an entry for **all 6,488 spatial street entities**, including
unscored ones (`n == 0`); 550 carry stats. Keys are the spatial `id` (a plain
name for a single cluster, `"{name}#{k}"` for a split name), and every entry
carries both the display `name` and a globally unique `label` such as
`High Street (N8)`. The index alone can drive search, the scatter and the
combined leaderboard because stats are joined by `id`, never by name.

### Geometry — `borough_<tag>.json` (one per council)

```jsonc
{
  "tag": "islington",
  "name": "Islington",
  "features": [{
    "type": "Feature",
    "geometry": { "type": "Polygon", "coordinates": [/* ... */] },
    "properties": {
      "id": "Holloway Road",
      "name": "Holloway Road",
      "label": "Holloway Road",
      "borough": "Islington",
      "borough_tag": "islington"
    }
  }],
  "streetLines": { "Holloway Road": [[[lon, lat], /* ... */]] },
  "venuesByStreet": { "Holloway Road": [{ "name": "…", "lat": 0, "lon": 0, "family": "…", /* ... */ }] }
}
```

Features carry geometry plus `id`, display `name`, globally unique `label` and
the two borough properties; every statistic is joined from the index by `id`.
Both geometry maps — `streetLines` and `venuesByStreet` — are keyed by the same
`id`, which keeps same-named roads apart. This keeps the duplicated data out of
the geometry files.

The city map now draws `streetLines` as zoom-scaled **line layers**; the
buffered-polygon `features` are still emitted for compatibility but are no
longer read by the webapp (see
[Webapp MapLibre + OpenFreeMap](/results/webapp-maplibre-openfreemap.md)). The
per-street inset already used `streetLines`/`venuesByStreet`.

| file | size |
|---|---:|
| `london.json` (index) | 1.64 MiB |
| `borough_camden.json` | 2.19 MiB |
| `borough_hackney.json` | 1.80 MiB |
| `borough_haringey.json` | 1.57 MiB |
| `borough_islington.json` | 1.49 MiB |
| `borough_tower_hamlets.json` | 2.39 MiB |
| **total** | **11.07 MiB** (index + five borough files; 9.43 MiB for the borough files alone) |

The 22,454 feature ribbons and the two geometry maps — `streetLines` (6,422
ids / 22,509 simplified lines) and `venuesByStreet` (1,214 ids / 7,565
independents-only points) — live across the five borough files. Total is
11.07 MiB versus the old single ~13.4/14 MB file.

## Progressive loading

The page sets `export const ssr = false;` in `src/routes/+page.ts` because all
data is fetched client-side on mount.[^page-ts] The loader in
`+page.svelte`:[^page]

1. `fetch('/data/london.json')` and seed the UI (`active` families, search,
   leaderboard, scatter) — these need only the index;
2. immediately kick off `Promise.all(boroughs.map(loadBorough))`, one
   `fetch('/data/<file>')` per council, in parallel;
3. re-render map layers as each borough file resolves. A failed borough shows a
   local reload message instead of blanking the page.

Search/leaderboard/scatter are therefore interactive before any heavy geometry
arrives. The map's borough filter only needs the selected councils' files.

## Cross-borough detail merge

A street entity can span councils, so the per-street detail map does **not**
read a single borough. It takes `streets[id].boroughs`, then merges
`streetLines[id]` and `venuesByStreet[id]` from every one of those loaded
borough files before fitting the `geoMercator`. Cross-borough streets (Old
Street, Seven Sisters Road) therefore stay whole even though their geometry is
split across files. Selecting a cross-borough street also widens the borough
filter to include all its councils. Because everything is keyed by `id`, two
unrelated "High Street" entities never share a detail map.

## Adding a council

There is **no per-borough webapp code**. To add a council:

1. add its tag/name to `BOROUGH_NAMES` in `scripts/combine_boroughs.py`;
2. run its pipeline (fetch → analyze → merge → export) and re-run
   `combine_boroughs.py`.

The script writes a new `borough_<tag>.json` and appends a
`{ tag, name, file }` entry to the index's `boroughs[]`; the webapp picks it up
on the next load, including the "All N boroughs" label.

## Minimum street length for ranking

`combine_boroughs.py` gained `--min-length-m` (default **200 m**). The rule is:

```
rankable  <=>  n >= min_n  AND  NOT (0 < length_m < min_length_m)
```

Unknown length (`length_m == 0`) stays rankable. Both thresholds are written to
the index as `minN` and `minLengthM`, and the page's `isRankable` applies them
to the map, leaderboard and detail card. Streets that fail the filter still
render their map/legend but show a "not ranked" note (raw Simpson only when
`n >= 2`).

Effect: of the 550 entities with stats, **222 have n ≥ 6 and 206 are rankable**;
16 n ≥ 6 entities are excluded as lunch-market/yard segments:

| street | length |
|---|---:|
| Brunswick Centre | 55 m |
| George Street | 68 m |
| Neal's Yard | 68 m |
| Boundary Road #1 | 98 m |
| Crispin Place | 110 m |
| Canada Square #1 | 121 m |
| Canada Square #2 | 121 m |
| St Giles High Street | 141 m |
| Leigh Street | 143 m |
| Eversholt Street #1 | 145 m |
| Clifton Terrace | 145 m |
| Warren Street #1 | 155 m |
| Wollstonecraft Street | 156 m |
| Gilbeys Yard | 168 m |
| Market Square | 180 m |
| Spitalfields Market | 199 m |

Those segments used to top the length-adjusted and density tables on tiny
denominators. After the filter the ranks run raw **1..206**, length-adjusted
**1..204**, density **1..204** (the last two also drop the 15 entities with
unknown length).

New tops:

- **Raw Simpson** — Tottenham Lane 0.868 (48), Lower Clapton Road 0.867 (26),
  Holloway Road 0.865 (110), Leather Lane 0.865 (50), West Green Road 0.865
  (41).
- **Length-adjusted** — East Bay Lane 1.248 (225 m), Exmouth Market 1.211
  (244 m), Leather Lane 1.202 (435 m), Crouch Hill (N4) `Crouch Hill#2` 1.193
  (485 m), Charlotte Street 1.176 (448 m).
- **Kinds/100 m** — Goodge Street 3.929 (204 m), Exmouth Market 3.684
  (244 m), East Bay Lane 3.560 (225 m), Endell Street 2.773, Store Street
  2.738.
- **OLS** — `simpson ≈ 0.757 + 0.045·ln(length_km)` on the rankable entities
  with a known length.

See [Length Normalisation](/methods/length-normalisation.md) for why the
minimum-length rule exists and how the adjusted/density metrics are built.

## Verification

- OKF validator passes all conformance rules.
- `bun run check` and `bun run build` pass; the production build emits the
  static `data/` assets alongside the client bundle.

## Later changes (2026-12-06)

The descriptions above are the historical split-payload design and remain
accurate for the index + `streetLines`/`venuesByStreet` structure. Two things
have since changed:

- Borough files **no longer carry `features`** (the buffered ribbon polygons the
  webapp never read); this cut the JSON payload from 57.71 MiB to 18.36 MiB
  raw. `--include-features` restores the old output.
- The city map now uses **`streets.pmtiles`** (a GDAL-built archive served by
  HTTP Range requests) for **non-rankable context** lines, while
  **`overview.json`** remains the client-coloured **rankable** overlay. Colour
  still depends on the cuisine lens/metric, so only context lines are tiled.

Details and measurements: [Webapp PMTiles City Map](/results/webapp-pmtiles-city-map.md).

## Related

- [London five boroughs](/results/london-five-boroughs.md) — the dataset and leaderboards this payload serves
- [Length normalisation](/methods/length-normalisation.md) — the method behind the adjusted and density rankings
- [Street explorer](/results/street-explorer.md) — the search + per-street map that consumes `streetLines`/`venuesByStreet`

[^combine-boroughs]: `scripts/combine_boroughs.py`
[^london-index]: `webapp/static/data/london.json`
[^borough-files]: `webapp/static/data/borough_<tag>.json`
[^page]: `webapp/src/routes/+page.svelte`
[^page-ts]: `webapp/src/routes/+page.ts`
