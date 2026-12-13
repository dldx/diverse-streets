---
type: Method
title: Simpson Diversity Index for cuisine mix
description: How to quantify how mixed a set of venues' cuisines is, using Simpson's index with Shannon and kind-count as cross-checks.
tags: [diversity, metrics, methodology]
status: stable
generated: { by: coding-agent/pi, at: 2026-11-21T00:00:00Z }
stale_after: 2027-05-21T00:00:00Z
sources:
  - id: mapbees-simpson
    resource: https://mapbees.com/blog/simpson-diversity-index-how-mixed
    title: How mixed — Simpson diversity index (MapBees methodology blog)
    author: human:Tinkal Gogoi (MapBees)
    last_modified: 2026-01-01T00:00:00Z
---

# Method

The core question — *how mixed is this street's food scene?* — is answered by
the **Simpson diversity index**, which MapBees uses for its "Variety" map.[^mapbees-simpson]

## Definition

`D = 1 − Σ (nᵢ/N)²`

where `nᵢ` is the number of venues of cuisine `i` in the area and `N` the total
number of venues. Interpretation: **the probability that two venues picked at
random serve different cuisines.**

- 0 = monoculture (one cuisine only)
- → 1 = as mixed as the set allows

Squaring is what makes a dominant cuisine weigh heavily: 30 of 40 venues
Italian ⇒ D ≈ 0.14; 40 venues split evenly over six cuisines ⇒ D ≈ 0.83.
A raw count cannot distinguish these two streets; D can.

## Relationship to other measures

- **Herfindahl–Hirschman Index (HHI)**, used by competition regulators, is
  exactly `10 000 × (1 − D)` — the same formula, invented independently.
- **Shannon evenness** ("how even"): `H = −Σ (nᵢ/N) ln(nᵢ/N)`. Rises with
  variety but punishes one dominant cuisine harder than Simpson, which is
  forgiving of a few rare kinds. Report `exp(H)` as the *effective number of
  cuisines*.
- **"How many kinds"**: the raw count of distinct cuisines present. A street
  with 30 Italians + 1 Thai has 2 kinds either way, but low Simpson. Use as a
  sanity check, not a headline metric.

## Calibration from MapBees' London run

- Computed per H3 hex (~350 m across, ~0.1 km²) over a 10-minute walk buffer,
  because a single hex rarely holds more than one or two venues — and two
  venues cannot be very mixed.
- 17,222 of London's 40,253 hexes had an answer; the **maximum observed value
  was 0.82**. Values much above that for small samples are suspicious.

## Adaptation for per-street analysis

The question here is per-*street*, not per-hex. Two adjustments:

1. **Minimum venue count filter** (e.g. N ≥ 8–10). Without it, a street with
   2 venues of 2 cuisines scores a perfect 1.0 and wins by luck. Always
   report D alongside N and the distinct-cuisine count.
2. **Legend in words**: a bare 0.14 is true but meaningless; "leans on one
   cuisine" is what it means. Report interpretations, not just numbers.

[^mapbees-simpson]: How mixed — Simpson diversity index, MapBees blog.

## Related

- [Street Assignment](/methods/street-assignment.md) defines the "area" over which this index is computed.
- [FHRS Open Data](/data/fhrs-open-data.md) and [OSM Food POIs](/data/osm-food-pois.md) supply the venues.
- See also [Rarity-weighted diversity](/methods/rarity-weighted-diversity.md) — the distinctiveness lens on top of this index (each cuisine weighted by how rare it is city-wide).
