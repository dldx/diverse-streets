---
type: Result
title: Log colour ramp for raw diversity (city map + scatter + leaderboard)
description: Raw-Simpson colour is now log-scaled on the concentration (1 − Simpson = Σp²) over the fixed domain [0.2, 0.9] so the most diverse streets occupy more of the yellow end of the Viridis ramp. Length-adjusted and density ramps stay linear (with their existing percentile clamp). A plain log(Simpson) is wrong because it is undefined at 0 and compresses the diverse end.
tags: [results, webapp, visualisation, colour-scale, simpson]
status: stable
generated: { by: coding-agent/pi, at: 2026-12-06T18:00:00Z }
stale_after: 2027-06-06T00:00:00Z
sources:
  - id: scale
    resource: /webapp/src/lib/colorScale.ts
    title: logDiversityT(value, lo, hi) and the RAW_DOMAIN constant
  - id: page
    resource: /webapp/src/routes/+page.svelte
    title: rawScale/cScale wiring for city-map features, scatter points and the leaderboard mini-bar
  - id: dbg
    resource: /webapp/dbg.mjs
    title: Metric-toggle scenario asserts the hint copy and the raw→length→density→raw colour-refresh path
---

# Why a log ramp

Raw Simpson is already compressed at the top for a busy food city: the rankable
streets span **0.245–0.893** (median 0.781), and the top decile is only
**0.852–0.893**. A linear 0–1 Viridis ramp therefore spends ~4% of its colour
range on that top decile, so the streets that actually win look almost the same
as the merely-good ones.

`1 − Simpson` is the **concentration** `Σ p_i²` — the probability that two random
venues on the street share a cuisine — so `log(1 − Simpson)` is the natural
log transform: it expands the high-diversity (low-concentration) end and gives
the top decile roughly **2×** the colour spread of a linear ramp.

**A plain `log(Simpson)` is wrong.** It is undefined at 0 and, worse, it
*compresses* the high end (the derivative is largest near zero), which is the
opposite of what we want.

# Formula

`webapp/src/lib/colorScale.ts` exports `logDiversityT(value, lo, hi)`:

```ts
const concLo = max(ε, 1 - lo), concHi = max(ε, 1 - hi), conc = max(ε, 1 - clamp(value));
t = (log(concLo) - log(conc)) / (log(concLo) - log(concHi));   // clamped to [0,1]
```

`value = lo → 0`, `value = hi → 1`; a degenerate `hi <= lo` returns 0. The
`ε = 1e-6` guard keeps `log(1 - value)` finite.

The domain is fixed at **`RAW_DOMAIN = [0.2, 0.9]`**, which covers the observed
0.245–0.893 (a touch of clipping at both ends is harmless). Because the domain
is fixed, the ramp is stable across lenses/boroughs rather than rescaling itself
to the current view.

# Wiring

In `+page.svelte`:

```ts
const contScale = $derived(scaleSequential(interpolateViridis).domain(metricDomain));
const rawScale = (v: number) => interpolateViridis(logDiversityT(v, RAW_DOMAIN[0], RAW_DOMAIN[1]));
const cScale = (v: number) => (metric === 'raw' ? rawScale(v) : contScale(v));
```

- **City map**: `streetViz` colours each rankable feature with `cScale(metric)`.
- **Leaderboard mini-bar**: the bar background is `cScale(mv)`; the **width**
  still uses the linear `metricDomain` (raw domain stays `[0, 1]`), so width
  encodes the actual value proportionally while colour uses the log ramp.
- **Scatter**: points use `cScale(metric)` so colours match the map's
  active-metric ramp (raw still passes through the log-scaled `rawScale`;
  length/density use `contScale`).

Length-adjusted and density are untouched: `metricDomain` keeps its
data-driven min/max with the p95 clamp, and `contScale` maps them linearly
through Viridis.

# Copy

The map hint and the metric hint now say the raw ramp is log-scaled on the
concentration; the scatter caption is metric-aware (y = the active metric),
and the scatter's points follow `cScale(metric)` — under raw that is still the
log-scaled ramp.

# Verification

- Numeric (`bun -e` on `colorScale.ts`), monotonic non-decreasing:
  `0.2→0.000, 0.245→0.028, 0.5→0.226, 0.72→0.505, 0.78→0.621, 0.83→0.745,
  0.85→0.805, 0.864→0.852, 0.893→0.967, 0.9→1.000`. Top-decile spread
  `t(0.852) − t(0.83) = 0.0666` vs linear `0.0314` (**2.12×**).
- `bun run check`: 0 errors / 2 pre-existing a11y warnings.
- `bun run build`: passes.
- `dbg.mjs` metric-toggle scenario now also asserts the map + metric hints
  mention the log scale and that the city map canvas survives
  **raw → length → density → raw** with **0 console errors**; all **10/10**
  scenarios pass.

See also [Scatter Click to Detail](/results/webapp-scatter-click.md),
[MapLibre + OpenFreeMap](/results/webapp-maplibre-openfreemap.md) and the
[Simpson index](/methods/simpson-diversity-index.md).
