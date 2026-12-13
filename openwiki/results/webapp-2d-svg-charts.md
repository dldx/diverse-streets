---
type: Result
title: Webapp — 2D SVG page and layerchart ScatterChart patterns
description: How the single-page SvelteKit visualisation's 2D SVG map and the layerchart v2 ScatterChart (size-vs-diversity) are built, and the gotchas (portal theming, per-point clicks, axis props).
tags: [webapp, sveltekit, svg, layerchart, scatter, theming]
status: stable
generated: { by: coding-agent/pi, at: 2026-12-07T15:00:00+09:00 }
stale_after: 2027-03-07T00:00:00Z
sources:
  - id: layerchart-v2-source
    resource: https://github.com/techniq/layerchart
    title: layerchart v2 dist source (components/ChartChildren, components/Points, components/tooltip)
    author: org:techniq
---

# Result

The webapp is a single SSR'd page (`webapp/src/routes/+page.svelte`): hero →
Simpson explainer → cuisine lenses → hand-rolled d3-geo SVG map → **2D
scatter (layerchart v2 `ScatterChart`)** of the active diversity metric (y)
vs venue count (x) → detail card → leaderboard. The scatter recomputes under
the active cuisine lens and metric toggle (same `recompute()` as everything
else) and click-selecting a point drives the same `selected` state as the map
and leaderboard.

## layerchart v2 `ScatterChart` patterns that work

- **Simplified chart API**: `<ScatterChart data={pts} x={(d) => d.n} y={(d) => d.simpson}
  xDomain yDomain padding grid highlight props>` — it wraps `Chart` + `Axis` +
  `Grid` + `Highlight` and defaults `tooltipContext` to quadtree hit-testing.
  The chart auto-measures its container (`bind:clientWidth/Height`), so give
  the wrapper a CSS height; it renders nothing until measured (SSR-safe:
  empty div server-side).
- **Per-point interaction needs a `marks` snippet** — not `props.points`.
  `props.points` spreads the *same* props onto every `<circle>`, so a
  click handler can't know its datum. Instead:
  ```svelte
  {#snippet marks()}
    <Points seriesKey="default" r={5}>
      {#snippet children({ points })}
        {#each points as pt (pt.data.name)}
          <circle cx={pt.x} cy={pt.y} fill={...} onclick={() => select(pt.data.name)} />
        {/each}
      {/snippet}
    </Points>
  {/snippet}
  ```
  Quadtree tooltips and `Highlight` keep working — they read the chart
  context (flat data + accessors), not the rendered circles.
- **Custom tooltip**: pass a `tooltip` snippet and wrap content in
  `<Tooltip.Root>`; the hovered datum is `context.tooltip.data` on the
  snippet's `context` (a `ChartState`). Typed via
  `{@const tip = context?.tooltip?.data as PolyProps | undefined}` —
  `{#if x as d}` with optional chaining does *not* bind in svelte-check.
- **Axis config** goes through the ChartChildren props object:
  `props={{ xAxis: { format }, yAxis: { format, tickMarks: false } }}`.
  `highlight={{ lines: false, points: true, axis: 'none' }}` for scatter.

## Gotchas

- **`Tooltip.Root` portals to `document.body` by default** (`portal = true`),
  so CSS custom properties scoped to the chart wrapper (`--color-surface-*`)
  never reach the tooltip — it falls back to `light-dark(white, black)` and
  renders **white on a dark page**. Fix: set the surface vars and
  `color-scheme: dark` on `:global(html)` (done in `+page.svelte`), not just
  on the chart container.
- **Axis tick labels are stroked with `light-dark(white, black)`**
  (`--color-surface-100` fallback) — without `color-scheme: dark` the halo
  is white and washes out the text on dark backgrounds.
- **Identical (x, y) points stack exactly** — multiple streets share the
  same venue count and Simpson score, so circles overlap and Playwright's
  actionability check reports "intercepts pointer events" on the topmost
  one. Click the *last* matching point in tests (it's on top); humans just
  hit the visible top circle. Not worth jittering the data for.
- Everything on the page shares one `recompute()` (see `+page.svelte`), so
  the scatter follows the broad/specific lens and family on/off toggles for
  free — new chart sections must feed off `ranked`/`recompute`, not the
  committed CSV values.

## Related

- [/results/webapp-layerchart-implementation.md](/results/webapp-layerchart-implementation.md) — the earlier 3D WebGL skyline (now superseded by the 2D page) and bun/SvelteKit setup gotchas.
- [/methods/simpson-diversity-index.md](/methods/simpson-diversity-index.md) — the metric being plotted.
