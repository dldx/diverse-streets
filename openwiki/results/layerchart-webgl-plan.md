---
type: Plan
title: LayerChart WebGL street-diversity visualisation
description: Plan for a SvelteKit webapp using @layerchart/webgl to render London streets as an interactive 3D "diversity skyline".
tags: [visualisation, sveltekit, webgl, plan]
status: draft
generated: { by: coding-agent/pi, at: 2026-11-21T00:00:00Z }
stale_after: 2027-02-21T00:00:00Z
sources:
  - id: layerchart-webgl-guide
    resource: https://www.layerchart.com/docs/guides/webgl
    title: LayerChart WebGL guide (verified against source repo @ v2.11.0)
    author: org:techniq (LayerChart)
  - id: layerchart-repo
    resource: https://github.com/techniq/layerchart
    title: layerchart source repo (packages/layerchart, packages/webgl, docs content)
    author: org:techniq
---

# Plan

## What the research established

- **`@layerchart/webgl`** (v2.11.0, same version as `layerchart`) draws marks
  with **three.js via Threlte**; it is a separate package so three.js only
  loads where used. Peer deps: `three`, `@threlte/core`. Install: `bun add`.
- **Key API facts** (from the repo's docs/guides):
  - `<Chart data x y z view={perspective|orthographic} geo={{ projection, fitGeojson }}>`
    + `<WebGL>` layer holding marks: `Points`, `GeoPath`, `GeoTile`, `Surface`,
    `Bin`, `Spline`, `Area`, `Light`, `Contour`, `Raster`.
  - **GeoPath extrudes features by `z`** through the chart's `z` scale, with
    `motion` easing heights/fills between data changes — ideal for animated
    what-if filtering.
  - `geo={{ projection: geoMercator, fitGeojson: features }}` auto-fits the
    projection; `view={perspective({ rotate, tilt })}` is the camera;
    `transform={{ mode: 'canvas', drag: 'rotate', scrollMode: 'scale' }}`
    gives orbit/dolly interaction.
  - **GeoTile** renders XYZ basemap tiles inside WebGL (e.g. Versatiles
    satellite, or dark styles), with camera-following LOD.
  - **Flat 2D mode**: omit `view` → top-down unshaded layer for very many
    marks; Svg layers can overlay axes/legends/tooltips.
  - **Nothing renders on the server** — WebGL layers mount client-side; the
    page must be CSR-hydrated (`csr = true`, data served as static JSON).
  - d3-geo winding: rewind OSM-derived polygons before GeoPath.
- Tooling: **bun** (`bunx sv create`, `bun add`, `bun run dev`).

## Design concept — "the diversity skyline"

Full-viewport dark scene over Greater London. Each street is a **GeoPath
feature extruded by its diversity index** — height = Simpson D, colour =
diversity ramp (e.g. violet→yellow viridis-style), so the city reads as a
3D skyline where food-diverse high streets glow like towers and monoculture
streets stay flat and dark. Interactions:

- **Orbit** the city (drag to rotate, shift-scroll to dolly), tilt from
  overhead-map to horizon view.
- **Hover/click** a street → tooltip card: name, N, kinds, top mix, rank.
- **Top-10 leaderboard** sidebar (click → camera refits to that street).
- **Cuisine toggles**: switch families (e.g. hide café/dessert) → heights
  animate to recomputed Simpson via `motion`.
- **Legend** with worded ends ("one kind of place" → "very mixed"), per the
  [Simpson concept](/methods/simpson-diversity-index.md).

## Implementation steps

1. **Scaffold** `bunx sv create webapp` (SvelteKit, TS, minimal); `bun add
   layerchart@2 @layerchart/webgl three @threlte/core`; Tailwind 4 optional.
2. **Data export** (`scripts/export_viz.py`): join per-street stats to OSM
   street geometries → `webapp/static/data/streets.json` (GeoJSON
   FeatureCollection with `simpson`, `shannon`, `n`, `kinds`, `mix` props).
   PoC scope first (Finsbury Park bbox), then all-London bulk run.
3. **Map view** `src/routes/+page.svelte`: `Chart geo={{ projection:
   geoMercator, fitGeojson: streets }}` + `WebGL` with `GeoTile` dark basemap,
   `GeoPath z="simpson" fill` via color scale, `Light` (directional + shadow),
   `Points glow` for top streets.
4. **Interactions**: tooltip via core `Tooltip`, leaderboard, cuisine-toggles
   recompute + `motion` animate, camera `perspective({ motion: 'tween' })`.
5. **Performance**: one `WebGL` layer, GeoPath draws the collection as one
   mark (fast for thousands of features); rewind OSM geometry winding.

## Risks / notes

- WebGL context limits (16/page) — single WebGL layer, fine.
- Streets as `LineString` features extruded = ribbons; may need thin polygon
  buffers for nicer extrusion (try LineString first).
- Basemap tile usage policy: use a free/attribution-friendly style
  (Versatiles dark or Carto) with proper credits.
