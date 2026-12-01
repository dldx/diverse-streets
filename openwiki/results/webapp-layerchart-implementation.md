---
type: Result
title: Webapp — LayerChart WebGL diversity skyline (implementation notes)
description: What was built for the SvelteKit + @layerchart/webgl visualisation, and the bun/SvelteKit/LayerChart gotchas encountered.
tags: [webapp, sveltekit, webgl, layerchart, bun]
status: stable
generated: { by: coding-agent/pi, at: 2026-11-21T00:00:00Z }
stale_after: 2027-02-21T00:00:00Z
sources:
  - id: layerchart-repo
    resource: https://github.com/techniq/layerchart
    title: layerchart source repo v2.11.0 (packages/webgl components + docs content)
    author: org:techniq
---

# Result

SvelteKit webapp (`webapp/`). The **map is now WebGL** (since 2026-12-07):
a flat top-down `@layerchart/webgl` `GeoPath` canvas — one instanced mark for
the whole FeatureCollection instead of 3,688 SVG paths (page DOM: ~4,170 →
~460 nodes) — with raycast hover tooltips (`tooltip` prop + `Tooltip.Root`)
and click-to-select read off the chart's tooltip state (`bind:context` →
`ctx.tooltip.data`; picking only updates on `pointermove`, so click handlers
should read it rather than the event target). The map is a client-only
island (`browser` flag + `onMount`) inside the SSR'd page — `ssr = false` is
only needed if the whole page goes WebGL. WebGL renders fine under
SwiftShader in `chromium_headless_shell` for headless verification.

Earlier: the app began as a 3D "diversity skyline" (extruded ribbon
polygons, height & colour = Simpson index (Viridis ramp), dark Carto basemap
via `GeoTile`, orbit/zoom camera, cuisine-family toggles that recompute the
index client-side and animate via `motion={{ type: 'tween' }}`), was
redrawn as a flat SVG page, and the SVG map has now come full circle back to
WebGL for memory reasons. Data:
`webapp/src/lib/data/streets_islington.json` — buffered OSM street ribbons
joined to per-street stats by `scripts/export_viz.py`.

## Stack facts (verified in this sandbox)

- **bun 1.4.0** works but its cache dir `~/.bun/install/cache` is read-only
  here — every bun package command needs
  `BUN_INSTALL_CACHE_DIR=$PWD/.tmp/cache TMPDIR=$PWD/.tmp`, else
  `bun add`/`bunx` fail with `EROFS: bun is unable to write files to
  tempdir`.
- Scaffold: `bunx sv create webapp --template minimal --types ts --no-add-ons --no-install`.
- Installed: `layerchart@2.11.0`, `@layerchart/webgl@2.11.0`,
  `three@0.187.0`, `@threlte/core@8.7.0`, plus `d3-geo`, `d3-scale`,
  `d3-scale-chromatic` (+ `@types/*`) imported directly.
- **Latest SvelteKit removed the `$lib` alias** — use `#lib/...` imports
  (error `module_removed_lib`), or re-add the alias in svelte.config.
- **WebGL + SSR**: `@layerchart/webgl` renders nothing server-side; set
  `export const ssr = false;` in `+layout.js`.

## API patterns that worked (from source verification)

- `<Chart geo={{ projection, fitGeojson }} z="simpson" zDomain zRange c="simpson"
  cDomain cScale view={perspective({rotate, tilt})} tooltipContext>` with
  `<WebGL>` layer holding marks.
- `GeoPath` with a **Polygon** FeatureCollection extrudes filled shapes
  (`z` → height, `fill` → colour through the chart's c-scale); **LineString**
  features are *not* filled — they draw as pixel-width 3D lines floating at
  their z-height. Hence the export script buffers each street LineString
  into a ~9 m ribbon polygon (exterior ring wound **clockwise** for d3-geo,
  `shapely.ops.orient(poly, sign=-1.0)`).
- `tooltipContext` is a boolean prop on `Chart`; marks opt in with `tooltip`;
  `Tooltip.Root` + children snippet receives the hovered feature as `data`.
- `onTransform={({ rotation }) => ...}` + `ondragstart/ondragend` keeps
  slider/leaderboard state in step with camera drags.
- `motion={{ type: 'tween', duration: 900 }}` on GeoPath eases height/fill
  between recomputes — the cuisine-toggle animation is free.
- **Map z-ordering / overlap**: `GeoPath`'s `z` is a pixel height, and the
  taller feature wins both depth and raycast picking. Lift every scored
  street by its *current-lens* rank (`liftByName` derived from
  `recompute` → sort by Simpson) so the highest-ranked street is the tallest
  (≈10.5 px), lower scored streets sit just below, and dimmed (<6 venues)
  streets stay at 0. The selected-street overlay uses the z-domain max
  (`z=1.2`) so it always renders above. Don't use the static exported `rank`
  — it ignores the fine/active-cuisine lenses.
- `GeoTile url` takes `(x, y, z) => url`; Carto dark raster:
  `https://a.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}.png`.

## Next steps

- Per-street camera fly-to from the leaderboard (transform dolly to coords).
- All-London export (bulk FHRS CSV + Geofabrik extract) — same page should
  hold; GeoPath draws the collection as one mark.
- Optional toggle: flat 2D top-down mode (omit `view`) for max-mark perf.
