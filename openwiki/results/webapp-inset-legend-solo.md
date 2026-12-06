---
type: Result
title: Inset cuisine legend — click toggles, double-click solos a family
description: The per-street inset map's cuisine legend supports single-click hide/show and double-click solo (show only one cuisine family), disambiguated by a 220 ms click debounce so the first click of a double-click never also toggles. Solo state reuses the existing dim/strikethrough chip styling and feeds the streetVenueFC venue source.
tags: [results, webapp, maplibre, interaction, legend, cuisine]
status: stable
generated: { by: coding-agent/pi, at: 2026-12-06T16:00:00Z }
stale_after: 2027-06-06T00:00:00Z
sources:
  - id: page
    resource: /webapp/src/routes/+page.svelte
    title: Legend handlers (onLegendClick/onLegendDblClick/isSolo/soloMapFamily) and the streetVenueFC venue source
  - id: dbg
    resource: /webapp/dbg.mjs
    title: Scenario J proves single-click toggle, double-click solo and un-solo via real mouse events
---

# Behaviour

The legend under the **per-street inset map** lists the cuisine families present
on the selected street (plus an "all" chip). It now supports three gestures:

- **Single click** a family chip — the existing toggle: hide it if shown, show it
  if hidden (adds/removes it from `hiddenFamilies`).
- **Double-click** a family chip — **solo**: hide every *other* family
  (`hiddenFamilies` = all `mapFamilies` except the chosen one), so the inset map
  shows only that family's venues. Double-clicking the already-soloed chip again
  restores everything (`hiddenFamilies = []`).
- **"all" chip** — unchanged reset (clear `hiddenFamilies`).

# Disambiguation (why a debounce)

Browsers fire `click` twice before a `dblclick`, so a naive pairing would toggle
twice on a double-click. A 220 ms timer delays the single-click toggle; the
second click cancels the pending timer and lets `dblclick` run `soloMapFamily`.
The debounced toggle is what makes a lone click still work:

```ts
let legendClickTimer: ReturnType<typeof setTimeout> | null = null;
function onLegendClick(f: string) {
  if (legendClickTimer) { clearTimeout(legendClickTimer); legendClickTimer = null; return; }
  legendClickTimer = setTimeout(() => { legendClickTimer = null; toggleMapFamily(f); }, 220);
}
function onLegendDblClick(f: string) {
  if (legendClickTimer) { clearTimeout(legendClickTimer); legendClickTimer = null; }
  soloMapFamily(f);
}
function isSolo(f: string): boolean {
  return !hiddenFamilies.includes(f) && mapFamilies.every((i) => i.f === f || hiddenFamilies.includes(i.f));
}
function soloMapFamily(f: string) {
  hiddenFamilies = isSolo(f) ? [] : mapFamilies.filter((i) => i.f !== f).map((i) => i.f);
}
```

`resetMapFamilies()` clears any pending timer and empties `hiddenFamilies`; it is
called by the "all" chip and by the effect that resets the legend whenever
`mapId` changes, so a stale timer can never toggle the next street.

# Sync + styling

`streetVenueFC` filters `mapVenues` by `hiddenFamilies`, and the inset map's
`street-venues` source is updated by the existing effect — so solo/toggle
re-renders the markers without extra wiring. Solo is visually obvious through
the pre-existing chip styling: hidden families keep the `opacity-35
line-through` treatment and `aria-pressed={!hiddenFamilies.includes(f)}`, so the
soloed chip is the only one pressed.

Test hooks: the legend container (`role="group"`) carries
`data-hidden-families` (pipe-joined), and `.street-map-wrap` carries
`data-visible-venues={streetVenueFC.features.length}`.

# Verification

- `bun run check`: 0 errors / 2 pre-existing a11y warnings.
- `bun run build`: passes.
- `dbg.mjs` scenario *inset legend: single-click toggle, double-click solo*
  (10th scenario) selects Holloway Road, then with real mouse events asserts:
  initial visible count equals the sum of chip counts and every chip is pressed;
  a single click hides that family (`aria-pressed=false`, visible drops by its
  count); "all" restores; a double-click leaves only the chosen chip pressed and
  `data-visible-venues` equal to that family's count; a second double-click
  restores all chips and the full visible count.

See also [Street Explorer](/results/street-explorer.md) and the
[MapLibre + OpenFreeMap note](/results/webapp-maplibre-openfreemap.md).
