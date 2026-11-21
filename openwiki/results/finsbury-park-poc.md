---
type: Result
title: Finsbury Park proof of concept
description: End-to-end PoC run (FHRS + OSM, street assignment, Simpson index) for the Finsbury Park area, with headline results and engineering learnings.
tags: [poc, results, finsbury-park]
status: stable
generated: { by: coding-agent/pi, at: 2026-11-21T00:00:00Z }
stale_after: 2027-02-21T00:00:00Z
sources:
  - id: poc-scripts
    resource: /scripts
    title: PoC scripts (fetch_osm.py, fetch_fhrs.py, analyze.py)
  - id: poc-results
    resource: /results/finsbury_park_streets.csv
    title: Per-street Simpson index output
---

# Result

First end-to-end run of the pipeline for the Finsbury Park bbox
(51.5560, −0.1160 → 51.5730, −0.0980), 2026-11-21.

## Headline result

**Stroud Green Road is the most cuisine-diverse street** in the PoC area:

| rank | street | N | kinds | Simpson | Shannon | eff. kinds |
|---|---|---|---|---|---|---|
| 1 | Stroud Green Road | 47 | 13 | **0.893** | 2.35 | 10.5 |
| 2 | Blackstock Road | 33 | 11 | 0.858 | 2.12 | 8.4 |
| 3 | Seven Sisters Road | 8 | 6 | 0.812 | 1.73 | 5.7 |
| 4 | Wells Terrace | 8 | 6 | 0.812 | 1.73 | 5.7 |
| 5 | Fonthill Road | 6 | 5 | 0.778 | 1.56 | 4.8 |

Stroud Green Road's mix: café/dessert ×8, Italian ×6, African/Caribbean ×5,
East Asian ×5, chicken/burgers ×5, Turkish/ME ×5, plus 7 more kinds — this
passes the smell test against ground truth (a famously mixed high street).
Full table: `/results/finsbury_park_streets.csv`; venue-level detail:
`/results/finsbury_park_venues.csv`.

## Pipeline numbers

- OSM food POIs: 201 (after dropping pubs/bars without cuisine tags)
- OSM named streets: 306
- FHRS establishments in bbox: 352 (of 3190 fetched within a 2-mile radius)
- FHRS↔OSM matches (name + ≤75 m): 82
- Venues included with known cuisine: 174 of 298 → **58% coverage**
- Streets reaching the N ≥ 6 threshold: 8
- Street assignment: 150 from FHRS address text, 66 from OSM `addr:street`,
  82 from geocode-snap fallback; 0 unassigned

## Engineering learnings (api/overpass specifics)

1. **FHRS API v2 requires the `x-api-version: 2` header** — without it every
   call returns `The API 'X' doesn't exist`. No API key needed. Pagination
   metadata lives under `meta.totalCount` / `meta.totalPages`, not `total`.
2. `Establishments?longitude=&latitude=&maxDistanceLimit=` works as a radius
   search (distance appears to be **miles**); bbox-filter client-side.
3. Overpass bulk geometry export is `out geom;` — `out geometry;` is a 400
   Bad Request.
4. FHRS address lines are messy: business names sometimes appear *inside*
   address lines ("ACADEMIC DAY NURSERY 1 ADEN TERRACE" in AddressLine2),
   so street-name extraction must search for known OSM street names in the
   text rather than assume positional fields.
5. Address-based street extraction (searching normalised text for OSM street
   names, with UK abbreviation expansion rd→road, st→street…) beat the
   geocode-snap fallback in reliability and confirms the
   [Street Assignment playbook](/methods/street-assignment.md).

## Known PoC limitations

- 58% cuisine coverage: most FHRS-only venues have no cuisine signal; their
  cuisines are invisible, biasing toward streets with OSM-tagged venues.
- Street grouping is by name only — long streets (Seven Sisters Road) span
  many neighbourhoods and should later be split into segments (GLA high
  street boundaries, ONSPD).
- Name-heuristic cuisine inference is approximate (e.g. "grill", "kitchen"
  are ambiguous and not used).
- Only 8 streets crossed N ≥ 6; the min-N threshold interacts with the
  coverage problem — raising coverage matters more than relaxing N.
- Radius fetch used `maxDistanceLimit=2` (~3.2 km) then bbox-filtered;
  a bulk-CSV/authority-based fetch will be needed at full-London scale.

## Related

- [Simpson Diversity Index](/methods/simpson-diversity-index.md)
- [Street Assignment](/methods/street-assignment.md)
- [FHRS Open Data](/data/fhrs-open-data.md)
- [OSM Food POIs](/data/osm-food-pois.md)
