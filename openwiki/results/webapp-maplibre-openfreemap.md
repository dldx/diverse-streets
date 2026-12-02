---
type: Result
title: Webapp maps on MapLibre GL JS + OpenFreeMap
description: Both webapp map views moved from layerchart WebGL / hand-rolled SVG to MapLibre GL JS over OpenFreeMap's public dark vector style, with the city drawn as zoom-scaled centre-line street layers, a per-street inset, lazy worker loading, and the 3D lift dropped.
tags: [results, webapp, maplibre, openfreemap, maps, basemap, performance, sveltekit]
status: stable
generated: { by: coding-agent/pi, at: 2026-11-24T00:00:00Z }
stale_after: 2027-11-24T00:00:00Z
sources:
  - id: page
    resource: /webapp/src/routes/+page.svelte
    title: MapLibre city map + per-street inset, lazy import, per-feature colours, popups
  - id: package
    resource: /webapp/package.json
    title: maplibre-gl dependency; unused @layerchart/webgl, @threlte/core and three deps
  - id: dbg
    resource: /webapp/dbg.mjs
    title: Headless verification scenarios (8 scenarios, desktop + 390 px)
  - id: openfreemap-dark
    resource: https://tiles.openfreemap.org/styles/dark
    title: OpenFreeMap public dark vector style (OpenMapTiles schema, z0–14)
    author: org:OpenFreeMap
  - id: split-payload
    resource: /results/webapp-split-payload.md
    title: Index + per-borough geometry payload the maps render
  - id: london-five-boroughs
    resource: /results/london-five-boroughs.md
    title: Combined London dataset and leaderboards
---

# Scope

Both webapp map views — the **city map** and the **per-street inset** — now use
**MapLibre GL JS** over **OpenFreeMap's public dark vector basemap**
(`https://tiles.openfreemap.org/styles/dark`).[^page] [^openfreemap-dark] This
replaces the `@layerchart/webgl` city canvas (and its raycast picking) and the
hand-rolled inline SVG inset. The data payload is unchanged; see
[Webapp Split Payload](/results/webapp-split-payload.md) for the index +
per-borough geometry files the maps render, and
[London Five Boroughs](/results/london-five-boroughs.md) for the dataset and
leaderboards.

## Decision

The WebGL layerchart map fixed an early DOM-node blow-up but dragged in
`three.js` and an opaque picking model. MapLibre gives a real vector basemap,
native pan/zoom, and built-in layer events for hover/click, while keeping the
streets as a plain GeoJSON **line** source. `layerchart` is still used, but only
for the `ScatterChart`; the map no longer depends on `@layerchart/webgl` (and
therefore not on `three.js`).[^page] [^package]

The basemap choice is deliberate: OpenFreeMap's `styles/dark` is free, needs
**no API key** and **no protocol registration**, and serves the OpenMapTiles
schema (z0–14) with glyphs and sprites included.[^openfreemap-dark]

## City map architecture

MapLibre is initialised on mount from the index's `bbox` (`fitBounds` padding
16) with `attributionControl: { compact: true }`.[^page] On `load` the map:

- hides the basemap's business/POI symbol layers (`layer.type === 'symbol'` and
  an `id` containing `poi`) so only our streets carry meaning;
- builds one GeoJSON `streets` source of **centre-line features** from every
  loaded borough's id-keyed `streetLines`, each joined by `id` to the
  lens/metric-aware `streetViz` so the feature carries `properties.color`,
  `rankable`, `metric`, `n`, `kinds`, `label` and the rest;
- draws the streets as **line layers, not filled ribbons** (round caps/joins):
  - `streets-dim` — filter `['!', ['get', 'rankable']]`, colour
    `['get', 'color']`, width zoom 9→1 / 12→1.5 / 15→2.5 / 18→4, opacity 0.28
    (faint centre-lines underneath);
  - `streets-casing` — filter rankable, `#0b0e14`, width +2 px over the core,
    opacity 0.7;
  - `streets-ranked` — filter rankable, colour `['get', 'color']`, width zoom
    9→2.5 / 12→4 / 15→7 / 18→12, opacity 0.95;
- adds a separate `selected` source from the selected street's merged
  `mapLines`, with `selected-glow` (blurred `#ffd166`, opacity 0.3) under
  `selected-line` (`#ffd166`);
- binds `mousemove`/`mouseleave` on both `streets-ranked` and `streets-dim` to a
  MapLibre `Popup` tooltip, and `click` to set the shared `selected` state.

Subsequent lens, metric, geometry and selection changes stream into the
existing sources with `setData` rather than recreating the map.

### Why centre-lines instead of filled ribbons

The earlier city map extruded each street's **9 m buffered polygon** as a filled
`streets-fill`/`streets-line` pair. On the detailed vector basemap those ribbons
read as blobs and leave visible seams at turns and junctions. Drawing the OSM
centre-lines as zoom-scaled line layers follows the roads instead: measured at
z≈15.3 the strokes are a median 4.5 px wide (max 13.4 px, **0 % over 14 px**),
so they sit on the road casing without smothering it. The lens/metric colouring
is unchanged — it now tints a line rather than a polygon.

The `mapFC`, `allStreets` and `selectedFeature` derived states were removed;
line features come straight from loaded boroughs' `streetLines` joined to
`streetViz`.

### Attribution

The city map no longer passes a duplicate `customAttribution`. The OpenFreeMap
TileJSON already declares the style's attribution, and
`attributionControl: { compact: true }` renders it as a single collapsible
block (instead of the earlier doubled string).

### Borough `features` are now dead weight

The per-borough `features` arrays (the buffered polygons) are still emitted in
the payload for compatibility, but the city map no longer reads them. They are
redundant and a candidate for a future payload trim; stats are joined from the
index by `id` regardless.

## Per-street inset

The inset is one MapLibre instance (not SVG), created once and re-fed on
selection:[^page]

- `street-line` source → a dark `street-line-casing` (width 6) under a
  `#fde725` line (width 2.5), round caps/joins;
- `street-venues` source → a `circle` layer coloured by `FAMILY_COLORS`
  (`match` on the `family` property, unknown `#7a8290`), radius 4 with a thin
  dark stroke;
- coincident postcode-centroid venues are fanned on a deterministic ~8e-5°
  ring so they stay visible;
- `fitBounds` with padding 32 and a ~275 m minimum span so short streets do not
  over-zoom;
- `scrollZoom: false`, rotation disabled (`dragRotate`/`pitchWithRotate`/
  `touchPitch: false` + `touchZoomRotate.disableRotation()`), and
  `attributionControl: false` — the city map carries attribution;
- venue hover uses a MapLibre `Popup` (name, specific/family, source badge)
  rather than the old absolutely-positioned HTML tooltip.

## Lazy load and worker setup

MapLibre is **not** in the initial bundle. Both maps share one lazy loader:
`const mod = await import('maplibre-gl')`, then `mod.setWorkerUrl(mlWorkerUrl)`,
where the worker URL is Vite-bundled via
`import mlWorkerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url'`.
`maplibre-gl/dist/maplibre-gl.css` is imported at the top of the page. Since
`src/routes/+page.ts` exports `ssr = false`, the client-only maps need no
`browser` guard.[^page]

## Measured bundle and verification

| quantity | measured |
|---|---|
| initial route chunk | ~212.9 kB (gzip 65.2 kB) |
| MapLibre dynamic chunk | 1,116.7 kB (gzip 305.6 kB) |
| MapLibre worker | 556.3 kB |
| `three.js` in client chunks | none |

- `bun run check` — **0 errors** (2 pre-existing a11y warnings);
- `bun run build` — passes;[^package]
- headless `webapp/dbg.mjs` — all **8** scenarios pass, 0 console/page
  errors;[^dbg]
- live CDP — 52/52 OpenFreeMap responses were HTTP 200 (`styles/dark`,
  TileJSON, `.pbf` tiles, fonts, sprites), both canvases non-blank, and
  click-to-select, the length-adjusted metric toggle (→ East Bay Lane) and the
  "Holloway Road" search all worked.

## What was lost

- The WebGL **3D `lift`/z-ordering tiers** — the map is now **flat**. Pan/zoom,
  which the fixed-viewport chart did not offer, now works.
- The layerchart raycast picking and its tooltip-as-pick-state trick; MapLibre
  layer events replace it.
- The filled 9 m buffered-polygon city overlay (`streets-fill`/`streets-line`);
  zoom-scaled centre-line layers replace it.
- The inset's SVG `geoMercator` + absolutely-positioned HTML tooltip; MapLibre
  `fitBounds` + `Popup` replace it.

## Upstream warning (not ours)

`styles/dark` references a `wood-pattern` sprite that the served `ofm_f384`
sprite lacks, so each page logs **one benign console warning**. It is an
upstream style/sprite mismatch, not a webapp bug.[^openfreemap-dark]

## Future path

v1 depends on OpenFreeMap's hosted tiles. A **self-hosted PMTiles archive on
Cloudflare R2** is the later option for full control/offline serving. GitHub
Pages is not viable for that archive: it cannot hold a >100 MiB file and does
not support Git LFS.

## Related

- [Webapp split payload](/results/webapp-split-payload.md) — the index +
  per-borough geometry files both maps render
- [London five boroughs](/results/london-five-boroughs.md) — the dataset and
  leaderboards behind the map colours
- [Street explorer](/results/street-explorer.md) — the search + per-street
  detail flow served by the inset

[^page]: `webapp/src/routes/+page.svelte`
[^package]: `webapp/package.json`
[^dbg]: `webapp/dbg.mjs`
[^openfreemap-dark]: OpenFreeMap dark style, https://tiles.openfreemap.org/styles/dark
