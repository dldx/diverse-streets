---
type: Method
title: Cross-borough street geometry
description: Why globally deduped OSM ways clipped to a single borough left gaps in drawn cross-borough streets, and the per-intersecting-borough emission fix that keeps dedupe for clustering and length.
tags: [geospatial, osm, geometry, cross-borough, street-lines, pmtiles]
status: stable
generated: { by: coding-agent/pi, at: 2026-12-06T15:10:00Z }
stale_after: 2027-12-06T00:00:00Z
sources:
  - id: combine
    resource: /scripts/combine_boroughs.py
    title: combine_boroughs.py — load_ways / cluster_ways / build_lines_by_tag
---

# Cross-borough street geometry

A street can cross a borough boundary (e.g. `Kingsbury Road#1` runs from Brent
into Barnet), but the OSM way is fetched by *each* borough's Overpass query.
The original combine step deduped ways **globally by `way/ID`** and then drew
each way clipped only to the first `tag` whose boundary it intersected. Every
slice in the other borough was silently dropped, leaving a gap in the rendered
line (and in the PMTiles/overview geometry) at the boundary.

## Root cause

1. `load_ways()` kept one `(tag, name, line)` per OSM way in a `seen` set and
   took the *first* intersecting tag as the owner.
2. `build_lines_by_tag()` then clipped that way only to
   `boundaries[owner_tag]`.
3. Example: way `4377615` (Kingsbury Road) spans lon −0.26183 → −0.24821 across
   Brent and Barnet. Barnet came first in tag order, so Brent's 1,149 m slice
   was never emitted; the payload had a ~696 m hole between the Brent and
   Barnet pieces. Length was unaffected because `length_by_street()` already
   clipped the *unique* way to the union boundary.

## Fix

Keep one unique `ways` entry per OSM way — so clustering, venue assignment and
`length_m` stay deduped — but record **all** intersecting borough tags and emit
the geometry once per borough:

- `load_ways(tags, elements_by_tag, boundaries)` → `(ways, way_tags)`, where
  `way_tags[i]` is every tag (in tag order) whose elements contain the way id
  **and** whose boundary the way intersects. Re-encountering a way under
  another tag appends that tag to its existing entry (no duplicate `ways` row).
- `cluster_ways(ways, way_tags)` sets `entities[eid]["tags"]` to the union of
  `way_tags` across the cluster, so `street_borough_tags()` /
  `london.json.streets[id].boroughs` list every borough the street crosses. A
  separate `owner_tags` keeps the legacy own-borough venue-assignment and
  label-suffix fallback unchanged, isolating the fix to geometry.
- `build_lines_by_tag(ways, boundaries, entity_id_by_way, way_tags)` loops over
  `way_tags[i]`, clips the way to each borough boundary, splits the result into
  LineStrings and appends it under that borough's file. Only the owner tag
  falls back to the full way when the clip is empty (so every entity keeps at
  least one line); non-owner tags with an empty clip emit nothing. The union of
  a street's per-borough slices is now the whole in-London way.

`build_features_by_tag()` (the legacy, off-by-default buffered ribbons) is
unchanged and still iterates the unique `ways`.

## Verification (24-authority Zones 1–3 build)

- **Length regression**: all 2,038 `results/london_streets.csv` rows kept
  `n`, `kinds`, `simpson`, `shannon` and `length_m` **identical** to the
  pre-fix CSV (max |Δ`length_m`| = **0.0 m**); rankable count stayed **692**.
- **Kingsbury continuity**: `Kingsbury Road#1` now emits 2 Barnet + 16 Brent
  slices (overview 18); the largest nearest-endpoint gap dropped from
  **696.1 m to 0.0 m**.
- **Global gaps**: entities with an internal piece-to-piece gap > 50 m fell
  **244 → 26**. The remaining 26 are genuine out-of-envelope breaks (streets
  continuing into boroughs outside the 24-authority set).
- **Payload**: per-borough `streetLines` grew from 38,954 entries / 110,143
  segments to **39,458 / 111,727**; `overview.json` 0.71 → 0.72 MiB,
  `london.json` 8.83 → 8.84 MiB, `streets.pmtiles` rebuilt at **6.95 MiB**.
- **`boroughs`**: 39 rows in `results/london_streets.csv` gained a borough
  (0 lost) — the intended cross-borough change.
