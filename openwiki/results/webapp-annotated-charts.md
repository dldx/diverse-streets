---
type: Result
title: Annotated charts — scatter callouts, mix treemap, sampling chart
description: The 2026-12-14/15 chart pass with LayerChart 2.11 — annotations (AnnotationPoint/Line/Range) and rich tooltips on the size-vs-diversity scatter, the capped mix bars replaced by an all-cuisines nested treemap, a convergence chart in the Simpson explainer, a leaderboard median tick, a brushable histogram legend that filters the city map and fades the scatter — plus the LayerChart gotchas hit on the way.
tags: [results, webapp, layerchart, annotation, tooltip, treemap, scatter, brush, legend, maplibre]
status: stable
generated: { by: coding-agent/pi, at: 2026-12-15T15:00:00Z }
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
- **City-map legend → brush filter** (2026-12-15): the gradient bar became a
  36-bin **histogram of the scored streets along the colour ramp** (bar height ∝ √
  count, each bar in its ramp colour, a stepped ramp strip underneath) with a
  LayerChart **x-brush** (`<Chart brush={…}>`). Bins live in ramp space (`rampT()`:
  the log-on-Σp² position for raw, the p95-clamped linear position otherwise), so a
  brushed range is exactly a range of map colours; `cScale` is now
  `interpolateViridis(rampT(v))` for every metric. The brush snaps to bin edges
  (`constrain`), each street carries its `bin` in the map features, and the map
  applies it with `setFilter` only (no `setData`), so it follows the drag live.
  Brushed-out ranked streets drop to the grey dim layer and ignore hover/click;
  the scatter fades them (the pinned selection stays solid). A readout gives the
  actual value range and "k of N scored streets"; "show all", a click outside the
  selection or a double-click clears it; two `sr-only` range inputs give keyboard
  and screen-reader access (the histogram shows a focus ring). The brush resets
  when the ramp moves (metric switch, or a non-raw domain change from lens/borough).
- **Per-street inset follows the lens** (2026-12-15): in the specific lens the
  inset legend lists **every cuisine** on the street (the web-verified `specific`
  labels in `venuesByStreet`), grouped under a family label, and the markers take
  a per-cuisine **shade of the family colour** (`cuisineShades`: the family's
  biggest cuisine keeps the family colour, the rest alternate lighter/darker). The
  same shades colour the mix treemap tiles and the venue sample, so a cuisine is
  one colour across the card. Click a cuisine to toggle it, double-click to solo
  it, click a family label to show only that family. Holloway Road (N7): 14
  family chips → 40 cuisine chips (incl. "no cuisine data · 31" and "cuisine
  unclear · 1"). The family lens is unchanged.
- **Treemap tile → venue list** (2026-12-15): clicking a mix tile (or Enter /
  Space on the focused tile; tiles are `role="button"` `<g>`s via LayerChart
  `Group`'s attribute pass-through) picks it: the tile gets a yellow outline,
  the rest dim, "A taste of the street" switches from the 12-venue `sample` to
  **every venue of that kind** from the full `venuesByStreet` list (Holloway
  Road (N7): all 14 cafés; family lens: all 16 East Asian), and the inset solos
  the same kind. The pick key is the inset legend key (`tileKey` ≡
  `venueKind`), so list, map and tile always agree. Clicking the tile again,
  "back to the sample", changing street/lens, or toggling a cuisine family
  clears it.

Verified: `bun run check` 0 errors (2 pre-existing a11y warnings), `bun run build`
passes, `dbg.mjs` all 10 scenarios with 0 console errors (desktop + 390 px), no
horizontal overflow at 390 px. Legend brush (2026-12-15, headless, desktop + 390 px):
drag top of the raw ramp → "Simpson 0.81–0.89 · 275 of 694" with 419 scatter points
faded; move, keyboard nudge, "show all", click-to-clear and the metric-switch reset
all behave; a CDP touch drag brushes without scrolling the page.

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
- **`BrushContext`'s `x` prop sync deactivates a full-domain selection**:
  `syncFromExternal` sets `active = false` when the external range equals the
  domain, so treat "everything" as `null` rather than `[0, 1]`. Pass
  `x: range ?? [null, null]` to clear the brush from outside (metric switch,
  "show all").
- **Double-clicking the brush root calls `selectAll()` without firing
  `onChange`**, which would leave the selection and app state out of sync. An
  `ondblclickcapture` on the wrapper clears the app state first.
- **The brush range `<div>` sits above the marks** (`z-index: 10`); its default
  tinted fill muddies the bar colours. Style it with edges only
  (`classes.range`); utilities beat LayerChart's `@layer base` defaults.
- **MapLibre dim layer colour**: `streets-dim` used the feature `color`; with the
  brush, ranked streets land on that layer too, so it now paints a constant
  `#242c3d` (identical for unranked streets).
- **`familiesFine` was first-seen, not canonical** (fixed 2026-12-15): it kept
  the first `(specific, family)` pair seen, so 9 labels had the wrong family
  (`dim sum` → `unknown`, `tea` → indian_south_asian, `vegetarian` →
  cafe_dessert, `taiwanese`/`colombian` → cafe_dessert, `nigerian`/`hot dog` →
  other, `basque` → mediterranean) and the resolver placeholder `unknown` was a
  key (→ british_irish). Now `export_viz.canonical_families()` takes the
  taxonomy's family (`analyze.specific_families()`, from the same tables the
  classifier uses) and falls back to the majority real family in the data; the
  `unknown` placeholder never votes and is never a key. The 3% of venues whose
  own family differs from their cuisine's canonical family are web edits that
  classify two ways (an Italian café = `cafe_dessert`/`italian`). The inset
  groups the specific lens by `famOf()`, exactly like the treemap, so the card
  stays consistent.
- **The `unknown` fine label is "cuisine unclear"**: family known, cuisine
  evidence inconclusive (129 venues). It pools several families, so in the
  webapp it has no family (`famOf` → `unknown`), is never removed by the family
  toggles (`countsFor`, like missing data it counts in `n`), and reads "cuisine
  unclear" on the treemap and inset; venues with no cuisine at all read "no
  cuisine data".
- Port 5173 can be held by another project's Vite server on this machine; run the
  dev server with `--port <n> --strictPort` and point `dbg.mjs` at it with `DBG_URL`.

# Citations

[^page]: `/webapp/src/routes/+page.svelte`
[^css]: `/webapp/src/app.css`
[^lc]: LayerChart 2.11 `AnnotationPoint.base.svelte` / `AnnotationLine.base.svelte` (`pointer-events: none` on labels and links)
[^credits]: [Visual inspiration and credits](/design/visual-inspiration-and-credits.md)
