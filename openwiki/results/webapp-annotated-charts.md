---
type: Result
title: Annotated charts — scatter callouts, mix treemap, sampling chart
description: The 2026-12-14 chart pass with LayerChart 2.11 — annotations (AnnotationPoint/Line/Range) and rich tooltips on the size-vs-diversity scatter, the capped mix bars replaced by an all-cuisines nested treemap, a convergence chart in the Simpson explainer, a leaderboard median tick — plus the LayerChart gotchas hit on the way.
tags: [results, webapp, layerchart, annotation, tooltip, treemap, scatter]
status: stable
generated: { by: coding-agent/pi, at: 2026-12-14T16:00:00Z }
stale_after: 2027-06-14T00:00:00Z
sources:
  - id: page
    resource: /webapp/src/routes/+page.svelte
    title: Chart markup, layoutNotes() callout layout, mixHierarchy(), toy sampling history
  - id: css
    resource: /webapp/src/app.css
    title: Opaque LayerChart tooltip theme
  - id: lc
    resource: /webapp/node_modules/layerchart/dist/components/AnnotationPoint/AnnotationPoint.base.svelte
    title: LayerChart 2.11 AnnotationPoint (smart label placement, ring + link)
  - id: credits
    resource: /design/visual-inspiration-and-credits.md
    title: Which reference inspired which chart
---

# What changed

Design references and credits: [Visual inspiration and credits](/design/visual-inspiration-and-credits.md)[^credits].

- **Scatter** (`ScatterChart`)[^page]: the hatched top-10% `AnnotationRange`, a dashed
  median `AnnotationLine` (1× for length-adjusted), and ringed `AnnotationPoint`
  callouts with leader links on the #1 street, the street with the most venues and
  the pinned selection. Plus an x-axis label and a tooltip with rank, venues · kinds,
  length and a family-mix strip.
- **The mix**: the capped top-8/10 bars + grey "N other kinds" bar were replaced by
  a **nested treemap** (`Treemap` from `layerchart/hierarchy` + `d3-hierarchy`)
  showing **every cuisine**, grouped by family in the specific lens. On Holloway Road
  (N7) that is 39 cuisines from 100 venues. Small tiles drop their label but keep
  the tooltip (count, share, share², % of Σp²).
- **Explainer**: a `LineChart` of the running share of different pairs with a 95%
  `Area` funnel and the true index as an `AnnotationLine`; a "+50 pairs" button.
- **Leaderboard**: a median tick inside each mini-bar.

Verified: `bun run check` 0 errors (2 pre-existing a11y warnings), `bun run build`
passes, `dbg.mjs` all 10 scenarios with 0 console errors (desktop + 390 px), no
horizontal overflow at 390 px.

# Gotchas

- **Put annotations in `belowMarks`, rings above with `pointer-events-none`.** A
  range rect or line drawn above the points would swallow scatter clicks (the same
  trap as `.lc-highlight-point`, see [scatter click](/results/webapp-scatter-click.md)).
  Callout rings must sit above to be visible, so they get `pointer-events-none`.
  Their labels and links are already non-interactive in LayerChart's CSS[^lc].
- **`AnnotationPoint labelPlacement="smart"` needs pixel `labelX/labelY`**, so the
  callouts are rendered in an `aboveMarks({ context })` snippet (scales available)
  rather than via the data-unit `annotations` prop. `layoutNotes()` tries candidate
  offsets and rejects any label box that overlaps the reference/band labels or
  another callout, or whose leader would cross a fixed label. The reference label is
  inset 24 px because the busiest street always sits at the right edge (x = max n).
- **An `Area` inside a `LineChart` becomes a tooltip target.** The funnel rows
  (`{t, lo, hi}`) were returned as hovered data and the tooltip showed `NaN%`; the
  tooltip now reads the share from the history by `t`.
- **LayerChart tooltips are 90% translucent** (`@layer components`), so bars and
  tiles bled through the text. An unlayered
  `.lc-tooltip-container[data-variant='default']` rule in `app.css` makes them opaque
  with the MapLibre popup theme[^css].
- **`obj[k] ??= {}` on a Svelte 5 `$state` proxy warns `assignment_value_stale`**:
  the expression returns the raw object, not the proxy, so mutations through it
  aren't tracked. Assign first, then read back through the proxy.
- `Treemap` is **not** exported from the `layerchart` root: import it from
  `layerchart/hierarchy`. `d3-hierarchy` (+ `@types/d3-hierarchy`) is now a direct
  dependency instead of relying on LayerChart's transitive copy.
- Port 5173 can be held by another project's Vite server on this machine; run the
  dev server with `--port <n> --strictPort` and point `dbg.mjs` at it with `DBG_URL`.

# Citations

[^page]: `/webapp/src/routes/+page.svelte`
[^css]: `/webapp/src/app.css`
[^lc]: LayerChart 2.11 `AnnotationPoint.base.svelte` / `AnnotationLine.base.svelte` (`pointer-events: none` on labels and links)
[^credits]: [Visual inspiration and credits](/design/visual-inspiration-and-credits.md)
