---
type: Result
title: Scatter points select a street and scroll to the detail card
description: Why the layerchart scatter points were not reliably clickable (its hover-highlight overlay swallowed the click), the pointer-events fix, and routing the click through selectStreet() so geometry loads and the detail card scrolls into view — plus the desktop hover preview that draws a street's yellow highlight on the city map.
tags: [results, webapp, layerchart, scatter, interaction, accessibility]
status: stable
generated: { by: coding-agent/pi, at: 2026-12-06T14:00:00Z }
stale_after: 2027-06-06T00:00:00Z
sources:
  - id: app-css
    resource: /webapp/src/app.css
    title: Pointer-events override for layerchart's highlight overlays
  - id: page
    resource: /webapp/src/routes/+page.svelte
    title: Scatter marks snippet and the selectStreet() selection helper
  - id: dbg
    resource: /webapp/dbg.mjs
    title: Headless scenario proving a real hover+click reaches the marker and scrolls the card into view
---

# Symptom

Clicking a point in the **Size vs. raw diversity** scatter often did nothing,
especially on desktop. The scatter is a layerchart `<ScatterChart>` whose
custom `marks` snippet renders each point as
`<circle class="scat-pt" onclick={() => selectStreet(pt.data.id)}>`.

# Root cause

The chart uses `highlight={{ lines: false, points: true, axis: 'none' }}`, so
layerchart draws a highlight circle (`.lc-circle.lc-highlight-point`) **on top
of** the custom marker, and its computed `pointer-events` is `auto`. On desktop
the pointer hovers the marker (triggering the highlight), then the click lands
on the highlight overlay — which has no handler — so `onclick` never fires.
Even when a click did land, the old handler only assigned `selected`, leaving
the detail card below the fold and the change invisible.

# Fix

- **`webapp/src/app.css`** — make layerchart's highlight overlays
  non-interactive so clicks reach our markers. Minimum specificity was enough;
  no `!important` was required (verified the computed style is `none`):
  ```css
  .lc-highlight-point,
  .lc-highlight-line,
  .lc-highlight-area {
  	pointer-events: none;
  }
  ```
- **`webapp/src/routes/+page.svelte`** — the scatter point click now routes
  through the existing `selectStreet(pt.data.id)` instead of a bare
  `selected = …`. `selectStreet()` loads the street's borough geometry, widens
  the borough filter when needed, clears the search, and smooth-scrolls
  `#street-map` (the detail card) into view after 80 ms. Hover/selected styling,
  `role="button"` and `aria-label` are unchanged.
- **`webapp/dbg.mjs`** — new scenario *scatter point click selects + scrolls to
  detail*: scrolls the scatter into view, picks a point that is the topmost hit
  target at its centre (overlapping points would otherwise select a neighbour),
  hovers it with the real mouse so the highlight would have appeared, then
  performs a real `page.mouse.click` (not `el.click()`, so hit-testing is
  exercised). It asserts `#detail-title` switched to that point's street and
  that `#street-map` is in the viewport. It also logs the computed
  `pointer-events` of `.lc-highlight-point`.

# Hover preview

Hovering a point in **Size vs. raw diversity** now previews that street's
yellow highlight on the **city map** just above the scatter. The map's
`selected` GeoJSON source is driven by
`previewId = hoveredId ?? selected`: `onpointerenter` sets the transient
`hoveredId`, `onpointerleave` clears it (only if it still matches that point),
and clicking clears it before pinning with `selectStreet(id)` — so a hover
previews and reverts, while a click pins the selection.

Hovered geometry comes from the already-loaded `overview.streetLines[id]` (all
rankable streets), so previewing needs **no borough fetch**; the pinned
selection still uses the full per-borough `mapLines`. The city-map wrapper
exposes `data-preview-id={previewId ?? ''}` so headless tests can assert the
preview target without reaching Svelte state, each scatter circle carries
`data-street-id`, and the scatter hint now reads
“hover a point to preview it on the map”. The preview only touches the
`selected` source, not the PMTiles context, so it works with PMTiles present.

# Verification

- `bun run check`: **0 errors** / 2 pre-existing a11y warnings.
- `bun run build`: passes.
- `dbg.mjs`: **9/9** scenarios pass with **0** console/page errors; the
  scatter scenario logs `highlight-pointer-events=none`, the hit target is the
  `circle.scat-pt` itself, the detail title matches the point, and
  `card-in-view=true`. It also asserts the hover preview: `data-preview-id`
  becomes the point's street id on `page.mouse.move` onto it
  (`preview hover="Rotherhithe Street#2"`), reverts to `""` after moving away
  (`preview away=""`), and is pinned to the same id after the click
  (`preview pinned="Rotherhithe Street#2"`).

See also the [2D SVG charts note](/results/webapp-2d-svg-charts.md) and the
[Tailwind migration](/results/webapp-tailwind-migration.md).
