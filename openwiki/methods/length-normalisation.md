---
type: Method
title: Street-length normalisation of diversity scores
description: Why raw Simpson is only weakly length-dependent, and how the webapp adds a length-adjusted Simpson and a per-100 m richness density for London streets.
tags: [diversity, metrics, methodology, length, sampling]
status: stable
generated: { by: coding-agent/pi, at: 2026-11-28T12:00:00Z }
stale_after: 2027-11-22T00:00:00Z
---

# Method

Longer streets have more venues and therefore more chances to sample a rare
cuisine, so a raw diversity score partly measures street length. The combined
five-borough pipeline carries three complementary views so the effect is
visible rather than hidden.

## Street length

`line_length_m` sums equirectangular segment lengths over each deduped,
boundary-intersecting OSM way:

```
d = hypot(dlon · 111320 · cos(midlat), dlat · 111320)
```

Each way is first clipped to the union of the five borough boundaries
(`line.intersection(union_boundary)`); only the in-area portion is measured, so
a way that continues beyond the admin boundary is no longer counted in full.
The intersection may be a `MultiLineString`/`GeometryCollection` or contain
stray points, so the helper sums every line component recursively and ignores
non-line parts. The drawn ribbon still uses the full, unclipped way geometry.

A spatial street entity can span many ways and several boroughs; the clipped
lengths are summed per entity (by `street_id`) after cross-borough way dedupe.
This is the length *inside the five-borough union*. Known residual limits: the
boundary polygon is built from the OSM admin relation's member ways (so it is
an approximation), and a way that only grazes a borough corner can still
contribute its clipped sliver.

## Why raw Simpson is only weakly length-dependent

The Simpson index is a **pairwise probability** (`1 − Σ share²`): it is
normalised by `N` and so does not grow mechanically with the number of venues.
Empirically, over the 204 rankable street entities with `n ≥ 6` and a known
length ≥ 200 m:

| pair | Pearson r |
|---|---|
| Simpson vs `ln(length)` | 0.27 |
| cuisine kinds vs `ln(length)` | 0.48 |
| cuisine kinds vs `ln(n)` | 0.79 |

The real length/sampling effect is on **richness** (`kinds`), not on the
pairwise mix. That motivates the two normalisations below.

## Length-adjusted Simpson

Fit an OLS line over rankable, length-known streets:

```
simpson = a + b · ln(length_km)
expected = a + b · ln(length_km)
ratio = simpson / expected        # only when expected > 0.05
```

`ratio > 1` means the street is more diverse than a street of its length would
be expected to be. On the current combined data (lengths clipped to the
five-borough union) the fit is `a ≈ 0.757`, `b ≈ 0.045` on 204 entities.

## Minimum street length for ranking

`scripts/combine_boroughs.py --min-length-m` (default **200 m**) defines the
rankable set:

```
rankable  <=>  n >= min_n  AND  NOT (0 < length_m < min_length_m)
```

Unknown length (`length_m == 0`) stays rankable; the raw ranking still includes
such streets. Both thresholds are written into the index as `minN` /
`minLengthM`, and the webapp's `isRankable` applies the same rule.

The filter exists because lunch-market alleys and yards (Brunswick Centre 55 m,
Neal's Yard 68 m, Canada Square 121 m, …) are not comparable street units:
their tiny denominators made them top the length-adjusted and density rankings
on one or two kinds' difference. Of the 550 entities with stats, 222 have
`n ≥ 6` and **206 are rankable** after dropping the 16 short ones. The
length-adjusted and density rankings only consider known lengths, so they run
over **204** entities, and the OLS fit is computed on those same 204. The
excluded entities still keep their raw Simpson in the detail card and remain on
the map.

## Per-100 m richness density

`kinds_per_100m = kinds / (length_m / 100)`, and the analogous
`venues_per_100m`. Short streets inflate this ratio, which is why the ranking
filter above drops sub-200 m segments; the remaining top is led by Goodge
Street (3.93), Exmouth Market (3.68) and East Bay Lane (3.56).

## Bundled fields

`scripts/combine_boroughs.py` writes these per street into
`results/london_streets.csv` and the webapp index's `streets` map
(`webapp/static/data/london.json`): `length_m`, `length_km`,
`venues_per_100m`, `kinds_per_100m`, `simpson_unbiased` (`D · n/(n−1)`),
`simpson_expected_length`, `simpson_length_ratio`, `kinds_rarefied_12`
(Hurlbert's expected richness in a sample of 12 without replacement), plus
`rank_length_adjusted` and `rank_density` (and `minN`/`minLengthM` at the index
top level). Geometry features in the borough files carry only `id`, `name`,
`label` and the borough properties, so the 22k-way payload stays small. In
`results/london_streets.csv` the three rank columns (`rank_raw`,
`rank_length_adjusted`, `rank_density`) are blank for unranked streets so
numeric sorts do not float them above ranked rows; the JSON payload keeps `0`.

## Caveats

- Boundary clipping: each OSM way is intersected with the union of the five
  borough boundaries, so only the in-area portion counts toward `length_m`.
  The drawn map ribbon still uses the full way geometry.
- 15 of the 550 entities with stats matched no OSM length (`length_m = 0`);
  their density and length-adjusted values are `null` and they are excluded
  from those rankings (but remain rankable on raw Simpson).
- The 200 m ranking filter removes 16 known-short `n ≥ 6` entities from the
  length-adjusted and density rankings, so those run over 204 entities.
- Cross-borough entities aggregate their length over every way in the entity;
  small `n` still makes `kinds_per_100m` noisy near the top.

## Related

- [London five boroughs](/results/london-five-boroughs.md) — the combined dataset these fields are computed on, with the top-10 tables
- [Webapp split payload](/results/webapp-split-payload.md) — where the index fields ship and how the min-length filter reaches the client
- [Simpson diversity index](/methods/simpson-diversity-index.md) — the raw metric being normalised
- [Street assignment](/methods/street-assignment.md) — how venues reach a street before lengths are summed
- See also [Rarity-weighted diversity](/methods/rarity-weighted-diversity.md) — the fourth lens; near length-neutral (r = 0.12), so no length-adjusted variant was built.
