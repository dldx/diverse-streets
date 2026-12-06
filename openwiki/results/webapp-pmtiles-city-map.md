---
type: Result
title: Webapp PMTiles city map and the dropped features payload
description: Dropped the unused buffered-ribbon `features` array from the per-borough payload (-68% raw) and moved the city map's non-rankable context geometry into a GDAL-built PMTiles archive served lazily via HTTP Range requests, with a reversible flag and a GeoJSON fallback.
tags: [results, webapp, pmtiles, gdal, payload, performance, map]
status: stable
generated: { by: coding-agent/pi, at: 2026-12-06T01:30:00Z }
stale_after: 2027-06-06T00:00:00Z
sources:
  - id: combine-boroughs
    resource: /scripts/combine_boroughs.py
    title: combine_boroughs.py — payload builder; now emits a PMTiles archive and can restore/omit `features`
  - id: split-payload
    resource: /results/webapp-split-payload.md
    title: The id-keyed index + per-borough geometry payload this change trims
  - id: gdal-pmtiles
    resource: https://gdal.org/en/stable/drivers/vector/pmtiles.html
    title: GDAL PMTiles vector driver (ogr2ogr -f PMTiles)
    author: org:GDAL
  - id: protomaps-pmtiles
    resource: https://docs.protomaps.com/pmtiles/
    title: PMTiles — single-file tile archive with HTTP Range requests
    author: org:Protomaps
---

# Scope

Two related webapp payload changes landed together:

1. **`features` dropped.** `combine_boroughs.py` no longer writes the legacy
   `features` array (buffered ribbon polygons) into `borough_<tag>.json`. The
   webapp never read it — the city map draws `streetLines` and the inset draws
   `streetLines` + `venuesByStreet` — so this was pure dead weight. A new
   `--include-features` flag restores the old output, and
   `BoroughData.features` is now optional in the webapp types.[^combine-boroughs]
2. **PMTiles city map.** The bulk non-rankable context geometry now ships as a
   single GDAL-built `streets.pmtiles` archive loaded lazily by HTTP Range
   requests; the client-coloured rankable overlay stays GeoJSON.

The split-payload architecture (index + per-borough files) is described in
[Webapp Split Payload](/results/webapp-split-payload.md); the map libraries
and basemap in
[Webapp MapLibre + OpenFreeMap](/results/webapp-maplibre-openfreemap.md); the
24-authority dataset in
[Zone 3 Expansion Plan](/results/zone-3-expansion-plan.md). Styling is the
Tailwind v4 work in
[Webapp Tailwind Migration](/results/webapp-tailwind-migration.md).

## Dropping `features`

`features` held the 9 m buffered ribbon polygons that the WebGL/SVG era used.
When the city map moved to zoom-scaled centre-lines, that array became unused by
the client but was still emitted for every build.

| metric | with `features` | dropped | delta |
|---|---:|---:|---:|
| raw payload (JSON) | 57.71 MiB | **18.36 MiB** | **−68%** |
| gzip -9 | 8.21 MiB | **3.12 MiB** | −62% |
| brotli -11 | 6.85 MiB | **2.27 MiB** | −67% |

A `--include-features` build reproduces the 57.71 MiB payload exactly (verified:
109,665 features). The borough files still carry the two maps the app actually
uses — `streetLines` (**38,954** entries / **110,143** segments) and
`venuesByStreet` (**4,887** ids / **25,630** venues).

## PMTiles archive

`combine_boroughs.py --pmtiles` (default **on**; `--no-pmtiles` disables) writes
`webapp/static/data/streets.pmtiles` using **GDAL 3.11**'s PMTiles vector driver
— no tippecanoe:

```sh
ogr2ogr -f PMTiles webapp/static/data/streets.pmtiles <tmp>.geojson \
  -nln streets -dsco MINZOOM=9 -dsco MAXZOOM=14 -dsco TYPE=overlay
```

Archive facts:

| property | value |
|---|---|
| size | **6.91 MiB** |
| layer name | `streets` |
| per-feature props | `id` (string), `boroughs` (pipe-joined tags), `rankable` (0/1) |
| features / segments | **38,407** features / **110,143** segments |
| distinct ids by zoom | z10 35,572, z12 38,373, z14 38,384 |
| rankable at z14 | 691 |

One benign GDAL warning reports a tile exceeding the default 500 KB max size; it
is encoded at lower resolution and is harmless.

The index gains `"pmtiles": "streets.pmtiles"` **only when the archive is
produced**, so a `--no-pmtiles` build leaves the previous GeoJSON path intact.

## Architecture: tiles for context, GeoJSON for colour

Colour depends on the active **cuisine lens / metric**, so it cannot be baked
into tiles. The two layers are therefore deliberately disjoint:

- **Tiles** supply only **non-rankable context lines**: source `streets-vec`
  (`pmtiles://` + an absolute `asset()` URL), layer `streets-vec-dim` with
  filter `rankable == 0`, `minzoom: 9`.
- **`overview.json` GeoJSON overlay** stays the client-coloured **rankable**
  set (`streets-casing` / `streets-ranked`), plus a dim layer for lines the lens
  currently excludes.

They are disjoint by construction: the lens can only *reduce* rankability, so a
line is either tile context (non-rankable) or overlay (rankable, coloured or
dimmed). Hover/click on a tile feature resolves its stats from
`index.streets[id]` by id.

The webapp uses **`pmtiles@4.5.0`**; its `Protocol` is imported lazily and
registered with `maplibregl.addProtocol('pmtiles', …)` **before** the
`streets-vec` source is added.

Borough switching filters both the tile and overlay layers with:

```js
['!=', ['index-of', ['concat', '|', ['get', 'boroughs'], '|'],
        ['concat', '|', tag, '|']], -1]
```

so switching boroughs no longer loads a whole borough file just to redraw the
city map.

### Fallback

If `index.pmtiles` is absent, the previous **overview + per-borough GeoJSON**
path is used unchanged (verified by intercepting the archive request). The
counterpart is that the single-borough inline map no longer fetches borough
geometry for the city map, but the **per-street inset still fetches the selected
street's borough file(s)** for `venuesByStreet` and the line.

## Measurements

- **First-load transfer**: initial whole-city load = **5 HTTP Range requests,
  all `206`, ~717 KiB** of the archive; index gzip **1.08 MiB** + overview gzip
  **0.12 MiB** + tiles ~**0.72 MiB** ⇒ **~1.9 MiB first-load transfer**.
- Selecting Camden/Hackney = **0 new tile requests** (the borough filter hides
  lines already on the map).
- **Build**: page chunk **266.36 kB** (gzip 82.74), new PMTiles lib chunk
  **18.72 kB** (gzip 7.34); MapLibre unchanged.

## Gotchas

- **Range hosting.** GitHub Pages does not document reliable `206` range
  semantics. **Test `curl -H 'Range: bytes=0-1023'` against the deployed URL**
  and switch to R2/CDN if unreliable. The 6.91 MiB archive is well under the
  repo's 100 MB file limit. (The name is `streets.pmtiles`, layer `streets`.)
- **minzoom vs mobile fit.** The archive starts at `minzoom: 9`. A mobile
  whole-city fit (~8.40) is below that, so context tiles appear only after
  zooming in; the coloured rankable cores always render (they are the GeoJSON
  overlay).
- **Lens-colour constraint.** Do not bake colour into tiles — only non-rankable
  context goes there; rankable lines stay in `overview.json` so lens/metric
  changes recolour instantly.
- **Container sizing.** MapLibre forces `position: absolute` on its container;
  using `absolute inset-0` left the canvas at 300 px inside a 558 px box. Use
  **`h-full w-full`** instead. With the fix the fit zoom rose **8.26 → 9.23**.
- **Index dominance.** The **8.83 MiB `london.json`** remains the dominant
  initial download; splitting it is still the top follow-up.

## Verification

- `bun run check` — 0 errors (2 pre-existing a11y warnings).
- `bun run build` — passes.
- `webapp/dbg.mjs` — **8/8** scenarios, 0 console/page errors.
- Independent visual QA: "acceptable change / pass".
- Fallback path verified via a route intercept (no `pmtiles` → overview +
  per-borough GeoJSON).
- `--include-features` reproduces the 57.71 MiB payload (109,665 features);
  default build is 18.36 MiB JSON + 6.91 MiB PMTiles.

## Related

- [Webapp Split Payload](/results/webapp-split-payload.md) — the index + per-borough architecture this trims
- [Webapp MapLibre + OpenFreeMap](/results/webapp-maplibre-openfreemap.md) — map libraries, basemap, layer model
- [Webapp Tailwind Migration](/results/webapp-tailwind-migration.md) — the styling layer
- [Zone 3 Expansion Plan](/results/zone-3-expansion-plan.md) — the 24-authority dataset and follow-ups

[^combine-boroughs]: `scripts/combine_boroughs.py`
[^split-payload]: `openwiki/results/webapp-split-payload.md`
