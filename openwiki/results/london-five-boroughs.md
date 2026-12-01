---
type: Result
title: London five-borough expansion and length normalisation
description: Extending the venue pipeline from Islington to Camden, Hackney, Haringey and Tower Hamlets, combining them into one ranked London dataset of spatial street entities with length-normalised views.
tags: [results, london, boroughs, fhrs, fsq, length, webapp]
status: stable
generated: { by: coding-agent/pi, at: 2026-11-28T12:00:00Z }
stale_after: 2027-11-22T00:00:00Z
sources:
  - id: combine-boroughs
    resource: /scripts/combine_boroughs.py
    title: combine_boroughs.py — per-borough merge, global chain flags and combined payload
  - id: london-streets
    resource: /results/london_streets.csv
    title: Combined London street stats (550 street entities, length-normalised fields)
  - id: london-venues
    resource: /results/london_venues.csv
    title: Combined London venue inventory
  - id: fhrs-authorities
    resource: https://api.ratings.food.gov.uk/Authorities
    title: FHRS Authorities API — local authority IDs
    author: org:Food Standards Agency
  - id: length-normalisation
    resource: /methods/length-normalisation.md
    title: Street-length normalisation of diversity scores
---

# Scope

The pipeline was extended from all-of-Islington to a **five-borough London
slice**: Camden, Hackney, Haringey, Islington and Tower Hamlets. Each borough is
fetched, scored, merged with Foursquare OS Places and exported independently;
`scripts/combine_boroughs.py` then dedupes the union, flags chains globally,
attaches length-normalised street stats and writes one webapp payload.[^combine-boroughs]

This is a vertical slice across inner London, **not all of London**: boroughs
outside these five are unrepresented, and the remaining outer-London authorities
would need the FHRS bulk CSV + a Geofabrik extract (see
[Supplementary Datasets](/data/supplementary-datasets.md)).

## Borough configuration

| tag | OSM boundary relation | FHRS `localAuthorityId` | bbox (S,W,N,E) |
|---|---|---|---|
| `camden` | London Borough of Camden | 93 | `51.5127,-0.2135,51.5730,-0.1053` |
| `hackney` | London Borough of Hackney | 99 | `51.5198,-0.1045,51.5778,-0.0165` |
| `haringey` | London Borough of Haringey | 101 | `51.5646,-0.1713,51.6112,-0.0414` |
| `islington` | London Borough of Islington | 106 | `51.5180,-0.1420,51.5750,-0.0750` |
| `tower_hamlets` | London Borough of Tower Hamlets | 117 | `51.4845,-0.0802,51.5447,0.0099` |

The authority IDs come from the FHRS Authorities API.[^fhrs-authorities] The
FHRS API needs the `x-api-version: 2` header (no key); borough inventory is
fetched with `localAuthorityId=`, not a radius query.

## Run recipe

For each borough, substitute its tag/name/bbox from the table above
(`X` is the tag; `tower_hamlets` uses `--boundary "London Borough of Tower Hamlets"`):

```sh
uv run scripts/fetch_osm.py   --tag X --boundary "London Borough of X"
uv run scripts/fetch_fhrs.py  --authority <ID> --tag X
uv run scripts/analyze.py     --tag X --bbox "<S,W,N,E>"
uv run scripts/confirm_matches_jev.py --tag X --bbox "<S,W,N,E>" --bands review,dup,audit --audit-sample 80 --cache data/jev_match_cache_X.json
uv run scripts/merge_fsq.py   --tag X --bbox "<S,W,N,E>"
uv run scripts/resolve_review.py --tag X --bbox "<S,W,N,E>" --cache data/jev_review_cache_X.json
uv run scripts/merge_fsq.py   --tag X --bbox "<S,W,N,E>"
uv run scripts/export_viz.py  --tag X --area "X, London"
uv run scripts/combine_boroughs.py   # -> results/london_streets.csv + webapp/static/data/{london,borough_*}.json
```

`fetch_osm.py --boundary` derives (and saves) the bbox from the OSM admin
relation, so the explicit bbox is only needed for the later steps that do not
read the boundary JSON. The per-tag `--cache` paths keep the Jev match and review
caches from colliding when boroughs are run in parallel. `combine_boroughs.py`
defaults to `--min-n 6` and `--min-length-m 200` (see
[Webapp Split Payload](/results/webapp-split-payload.md)).

## Per-borough results

Counts are independents-only unless stated. "Independents scored" is the
pre-merge `analyze.py` coverage (denominator = all pre-merge venues); "merged
coverage" is the share of all merged rows carrying a cuisine after the FSQ
backfill. "Chains" is the pre-merge `analyze.py` count — the merged/exported
view can differ slightly because `fhrs:id` dedupe happens before the merge.

| borough | FHRS fetched | venues pre→post merge | independents scored | chains | FSQ cuisine fills | streets ≥6 | top street (n / Simpson) |
|---|---:|---:|---|---:|---:|---:|---|
| Camden | 4,229 | 3,034→2,900 | 1,146 (38% pre-merge); merged coverage 2,022/2,900 (70%) | 416 | 637 | 56 | Shaftesbury Avenue 19 / 0.864 (Leather Lane 52 / 0.864) |
| Hackney | 2,281 | 1,585→1,462 | 681 (43%); merged 1,014/1,462 (69%) | 91 | 290 | 32 | Stoke Newington High Street 29 / 0.868 |
| Haringey | 1,950 | 1,099→1,034 | 523 (48%); merged 783/1,034 (76%) | 82 | 204 | 21 | Tottenham Lane 49 / 0.870 |
| Tower Hamlets | 3,180 | 2,235→1,936 | 899 (40%); merged 1,366/1,936 (71%) | 271 | 364 | 36 | Bethnal Green Road 61 / 0.866 |
| Islington (reference) | 2,666 | 1,713→1,639 | 800 (47%); merged 1,280/1,639 (78%) | 136 | 385 | 31 | Holloway Road 120 / 0.857 |

Islington was the original proof of concept; its lower merged coverage lift than
Camden/Hackney reflects that the FSQ review queue had already been fully
resolved there (see [FSQ Merge Implementation](/results/fsq-merge-implementation.md)).

## Combined dataset

`combine_boroughs.py` unions the five per-borough merged inventories,[^london-venues]

- 8,971 pre-dedupe venue rows → **8,959 after cross-borough dedupe** (venues
  that straddle a boundary or duplicate across borough files);
- **1,326 chains removed globally** (`fhrs:id`/name-based chain flagging now
  runs over the whole union, so a brand spanning two boroughs is caught);
- **7,633 independent venues**, of which **5,335 have a cuisine (70%)**;
- **6,488 spatial street entities** (6,488 globally unique labels), of which
  **550 have stats** and **206 are rankable (n ≥ 6 and length 0 or ≥ 200 m)** —
  16 of the 222 n ≥ 6 entities are under 200 m and excluded from every ranking;
  **365 names split into more than one entity**;
- **22,454 street ribbons** in the payload;
- venue assignment diagnostics: the longest-phrase address re-match reassigned
  **367** venues; venues more than 400 m from their entity fell **234 → 43
  (pre-cap) → 11 (post-cap)**, maximum assigned distance **944 m**;
- `results/london_streets.csv` has 550 rows,[^london-streets] 535 with a
  non-zero length (15 entities matched no OSM length), and it agrees with
  `london.json` on `boroughs` (entity way tags ∪ venue borough tags).

## Combined leaderboard

Raw Simpson (family lens, independents, n ≥ 6 and length 0 or ≥ 200 m):

| # | street | n | Simpson |
|---:|---|---:|---:|
| 1 | Tottenham Lane | 48 | 0.868 |
| 2 | Lower Clapton Road | 26 | 0.867 |
| 3 | Holloway Road | 110 | 0.865 |
| 4 | Leather Lane | 50 | 0.865 |
| 5 | West Green Road | 41 | 0.865 |
| 6 | Crouch Hill (N4) | 9 | 0.864 |
| 7 | Rosebery Avenue (EC1R) | 13 | 0.864 |
| 8 | Shaftesbury Avenue | 19 | 0.864 |
| 9 | Stoke Newington High Street | 27 | 0.864 |
| 10 | Seven Sisters Road | 71 | 0.863 |

Length-adjusted (Simpson ÷ expected-for-length ratio, with length; streets
under 200 m are no longer rankable):

| # | street | ratio | length |
|---:|---|---:|---:|
| 1 | East Bay Lane | 1.248 | 225 m |
| 2 | Exmouth Market | 1.211 | 244 m |
| 3 | Leather Lane | 1.202 | 435 m |
| 4 | Crouch Hill (N4) (`Crouch Hill#2`) | 1.193 | 485 m |
| 5 | Old Street (EC1V) #3 | 1.176 | 485 m |
| 6 | Charlotte Street | 1.176 | 448 m |
| 7 | Middlesex Street | 1.176 | 341 m |
| 8 | North Colonnade (E14) #1 | 1.175 | 245 m |
| 9 | Stoke Newington High Street | 1.166 | 701 m |
| 10 | Camden High Street (NW1) #1 | 1.166 | 291 m |

Cuisine kinds per 100 m (length ≥ 200 m only):

| # | street | kinds / 100 m | length |
|---:|---|---:|---:|
| 1 | Goodge Street | 3.929 | 204 m |
| 2 | Exmouth Market | 3.684 | 244 m |
| 3 | East Bay Lane | 3.560 | 225 m |
| 4 | Endell Street | 2.773 | 216 m |
| 5 | Store Street | 2.738 | 219 m |
| 6 | Broadway Market | 2.684 | 261 m |
| 7 | Museum Street | 2.633 | 228 m |
| 8 | Earlham Street | 2.457 | 244 m |
| 9 | North Colonnade (E14) #1 | 2.454 | 245 m |
| 10 | Camden High Street (NW1) #1 | 2.406 | 291 m |

## Length-normalisation finding

Over the 204 rankable street entities with a known length (n ≥ 6 and length
≥ 200 m), the OLS fit is

```
simpson ≈ 0.757 + 0.045 · ln(length_km)
```

Raw Simpson is already a **pairwise probability** (`1 − Σ share²`), so it does
not grow mechanically with venue count. The measured correlation is weak
(r(Simpson, ln length) = 0.27), while richness is much more length-dependent
(r(kinds, ln length) = 0.48; r(kinds, ln n) = 0.79). In other words, the real
length effect is on **how many kinds a street can support**, not on the pairwise
mix — which is why the combined view also exposes length-adjusted Simpson and
kinds-per-100 m. The fit now excludes sub-200 m streets, so the short
market/yard segments that used to dominate the length-adjusted and density tops
drop out; the rank columns run raw 1..206, length-adjusted 1..204, density
1..204. See [Length Normalisation](/methods/length-normalisation.md) for the
full method.[^length-normalisation]

## Caveats

- **Five-borough vertical slice, not all of London.** Borough-level coverage and
  data completeness differ (Haringey merged coverage is highest at 76%, Camden
  70%); the missing outer boroughs mean this is not a London-wide ranking.
- **Streets are spatial entities, not names.** Same-named OSM ways within 30 m
  form one entity, so contiguous cross-borough roads (Old Street, Seven
  Sisters Road) stay whole while physically distinct same-named roads split and
  get labels such as `High Street (N8)`. Always join on the `id`, never the
  display `name`/`label`.
- **15 of the 550 stats entities have no OSM length** (`length_m = 0`), so they
  are absent from the length-adjusted and density rankings.
- **Boundary-clipped lengths.** Each way is measured only inside the union of
  the five boundaries, while the drawn ribbon uses the full way geometry.
- **Minimum street length.** The 200 m ranking filter excludes 16 of the 222
  n ≥ 6 entities (Brunswick Centre 55 m, Neal's Yard 68 m, Canada Square
  121 m, Spitalfields Market 199 m, …) — the short market/yard segments that
  used to dominate the length-adjusted and density tops. Those streets still
  appear on the map and keep their raw Simpson in the detail card.
- **FHRS geocodes are postcode centroids**, so street placement stays
  address-first (see [Street Assignment](/methods/street-assignment.md)).
- **Residual Jev review rows** per borough: Camden 5, Hackney 3, Haringey 1,
  Tower Hamlets 3 unresolved; these remain in `review` and are not accepted as
  matches.

## Webapp

The single-page webapp ships the combined London data **split by council**: a
global index (`webapp/static/data/london.json`, 1.64 MiB) plus five
`borough_<tag>.json` geometry files (9.43 MiB across five files; 11.07 MiB
total), replacing the old single ~13.4/14 MB
`webapp/src/lib/data/streets_london.json` static import. The page is
client-only (`ssr = false`): it fetches the index first and renders
search/leaderboard/scatter immediately, then progressively fetches the borough
files in parallel; per-street detail merges geometry across every borough in
`streets[id].boroughs`. The index's `streets` map, the geometry maps and the
feature properties are all keyed by the spatial `id`; `name`/`label` are
display-only. See [Webapp Split Payload](/results/webapp-split-payload.md).

- a **borough selector** — "All five boroughs" plus each borough individually;
- a **combined London leaderboard** (per-borough totals shown in the stats copy);
- a **metric toggle** — raw Simpson / length-adjusted / kinds per 100 m — which
  recomputes against the active cuisine lens; the map, leaderboard and detail
  card follow it (the scatter stays on raw Simpson);
- per-street stats live in the index's `streets` map (including `minN` /
  `minLengthM`), while each feature carries only `length_m` and the borough
  properties; rankable means `n ≥ minN` and not `0 < length_m < minLengthM`.

Verification: `bun run check` reports 0 errors (4 pre-existing warnings) and
`bun run build` passes; 6 headless `webapp/dbg.mjs` scenarios pass, including
metric-toggle and 390 px overflow checks.

## Related

- [Webapp split payload](/results/webapp-split-payload.md) — the per-council index + geometry split and the 200 m ranking filter
- [Length normalisation](/methods/length-normalisation.md) — the method behind the adjusted views
- [Street assignment](/methods/street-assignment.md) — placing postcode-centroid venues on streets
- [FHRS open data](/data/fhrs-open-data.md) — the borough inventories and authority IDs
- [Supplementary datasets](/data/supplementary-datasets.md) — FSQ/Overture backfill and London-wide options
- [FSQ merge implementation](/results/fsq-merge-implementation.md) — the per-borough merge that feeds each inventory
- [Simpson diversity index](/methods/simpson-diversity-index.md) — the metric being normalised

[^combine-boroughs]: `scripts/combine_boroughs.py`
[^london-venues]: `results/london_venues.csv`
[^london-streets]: `results/london_streets.csv`
[^fhrs-authorities]: FHRS Authorities API, https://api.ratings.food.gov.uk/Authorities
[^length-normalisation]: `openwiki/methods/length-normalisation.md`
