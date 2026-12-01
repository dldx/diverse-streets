---
type: Plan
title: Merge FSQ OS Places into the venue inventory
description: Proposed pipeline for joining Foursquare OS Places onto our FHRS+OSM venue records — deterministic bridges first, then scored spatial+name matching, then provenance-aware cuisine enrichment.
tags: [merge, matching, fsq, fhrs, osm, cuisine, plan]
status: draft
generated: { by: coding-agent/pi, at: 2026-11-22T00:00:00Z }
sources:
  - id: fsq-os-places
    resource: https://docs.foursquare.com/data-products/docs/access-fsq-os-places
    title: Foursquare — Access FSQ OS Places
    author: org:Foursquare
  - id: fsq-schema
    resource: https://docs.foursquare.com/data-products/docs/places-os-data-schema
    title: Foursquare — Places OS Data Schemas
    author: org:Foursquare
---

# Merge plan

Goal: attach a granular Foursquare cuisine + quality signal to as many of our
Islington venues as possible, without letting FSQ overwrite better evidence we
already hold (OSM free-text cuisine, FHRS hygiene rating). Enrichment only —
the Simpson index keeps its existing denominators and chain exclusion.

Related: [FSQ OS Places](/data/supplementary-datasets.md),
[FHRS](/data/fhrs-open-data.md), [OSM](/data/osm-food-pois.md),
[Street Assignment](/methods/street-assignment.md).

## 1. What we have (field inventory)

### Our pipeline — `results/{tag}_venues.csv` (1,713 rows, Islington)
| field | notes |
|---|---|
| `source` | `fhrs` (1,163) or `osm` (550) |
| `name`, `lat`, `lon` | FHRS coords are **postcode centroids** |
| `family`, `specific` | cuisine; 906/1,713 known (53%) |
| `street`, `street_source` | address match or geocode-snap |
| `matched` | FHRS↔OSM fuzzy match flag |
| `chain` | 136 flagged, excluded from index |

### Raw FHRS (dropped by the current export)
`FHRSID`, `BusinessType`, `AddressLine1-4`, `PostCode`, `Phone` (mostly empty),
`RatingValue`, `RatingDate`, `RatingKey`, `scores.{Hygiene,Structural,ConfidenceInManagement}`,
`LocalAuthorityCode`, `LocalAuthorityName`.

### Raw OSM POI tags (2313 POIs; 1236 have `cuisine`)
`amenity`, `cuisine`, `addr:street/housenumber/postcode`, `opening_hours`,
`website`, `phone`, `wheelchair`, `outdoor_seating`, `indoor_seating`,
`takeaway`, `diet:vegetarian/vegan`, and **`fhrs:id` (961 POIs, 959 unique —
363 match the Islington FHRS fetch)**. `fhrs:id` is not used anywhere today.

### FSQ OS Places — `places.datasets.places_os` (verified)
27 columns: `fsq_place_id`, `name`, `latitude`, `longitude`, `address`,
`locality`, `region`, `postcode`, `admin_region`, `post_town`, `po_box`,
`country`, `date_created`, `date_refreshed`, **`date_closed`**, `tel`, `website`,
`email`, `facebook_id`, `instagram`, `twitter`, **`fsq_category_ids`**,
**`fsq_category_labels`**, `placemaker_url`, **`unresolved_flags`**, `geom`, `bbox`.

Counts: 4.46M GB rows; 65,471 POIs in the Islington bbox, of which **11,492 are
`Dining and Drinking`**. Cuisine lives in `fsq_category_labels` (breadcrumb, most
granular last, e.g. `Dining and Drinking > Restaurant > Turkish Restaurant`).
No chain/brand field in the open tier.

## 2. Matching experiment (already run, 2026-11-22)

Candidates limited to FSQ `Dining and Drinking`, ≤150 m, normalised-name ratio
≥0.62, greedy nearest-name:

- **1,244 / 1,713 (73%)** our venues have a plausible FSQ match.
- **539 of the 807 (67%)** venues with *no* cuisine would gain one.
- FHRS 819/1,163 matched; OSM 425/550.
- **116 matches are FSQ-flagged closed** (`date_closed`) — a free data-quality win.
- Sample false positives: `1 Rebel Gym → 1Rebel Angel (Gym)`,
  `3rd Generation → PFD International (Furniture)` — the 0.62 threshold is too
  loose; category gating + a higher bar is needed.

## 3. Merge design

### Stage 0 — preparation
- Keep the GB parquet (`data/fsq_places_gb.parquet`, gitignored) as the FSQ source.
- Restrict FSQ to `Dining and Drinking` (plus selected `Retail > Food…` if we
  decide to enrich takeaways). Keep `date_closed`/`unresolved_flags` as attributes,
  never as filters for joining.
- Extract the existing `norm_name`/abbreviation expansion from `analyze.py` into a
  shared helper so both pipelines normalise identically.
- Normalise addresses: strip flat/shop prefixes, lowercase, expand `rd/st/ave`,
  parse house number.

### Stage 1 — deterministic bridges (best-first)
1. **`OSM.tags['fhrs:id'] == FHRS.FHRSID`** → 363 known links; adopt as the
   authoritative FHRS↔OSM match (replaces fuzzy `matched` for those).
2. **Postcode + house number + normalised name** equality → accept.
3. **Postcode + exact normalised name** → accept (guards against centroid drift).

### Stage 2 — scored probabilistic match (our venue ↔ FSQ)
Candidate generation: spatial grid / STRtree, radius 150 m for FHRS (centroid
geocode), 75 m for OSM. Score:

| signal | weight |
|---|---|
| token-set/Jaro-Winkler name similarity | 0.55 |
| distance decay (1 − d/radius) | 0.20 |
| postcode equality | 0.15 |
| house-number equality | 0.10 |

- **Accept ≥ 0.85**, **review 0.65–0.85**, reject below.
- **One-to-one assignment**: greedy best-score, one FSQ POI per venue and vice
  versa; tie-break prefer `date_closed IS NULL`, then closest.
- **Category gate**: candidate must be `Dining and Drinking`. If our FHRS record's
  best match is a non-dining FSQ POI (gym, casino, retailer), mark the venue
  `likely_non_food` for review — this cleans our 1,713 (e.g. "1 Rebel Gym",
  "Admiral Casino").
- Dedupe multiple FHRS records at one address before matching.

### Stage 2.5 — Jev confirmation on the uncertain band
The cheap score above is the shortlist, not the decision. Hand the 0.65–0.85 band
(plus duplicate clusters and a random audit of the ≥0.85 band) to TypeSafe's Jev:
a 3-level `Score` for different/ambiguous/same plus `Noul`s for name, site,
food-venue kind and chain-branch; a `Choice` + companion `Noul` when several FSQ
candidates could be the same venue. Code handles routing, one-to-one assignment
and caching. Verified live on 357 pairs: 96 confirmed / 38 rejected / 40 review
on the review band, and 90% precision on sampled auto-accepts. See
[Jev match confirmation](/methods/jev-match-confirmation.md) and
`scripts/confirm_matches_jev.py`.

**Implemented** in `scripts/merge_fsq.py` (2026-11-22): see the measured results
in [FSQ merge implementation](/results/fsq-merge-implementation.md).

### Stage 3 — enrichment semantics (provenance-aware)
Emit one row per venue with a canonical value plus `*_source` columns:

- **Cuisine precedence**: OSM `cuisine` (free-text, most specific) → FSQ
  `fsq_category_labels` (granular but fixed) → existing name heuristics → none.
  *Never* let a generic FSQ label (`Restaurant`, `Cafe`) override a specific OSM
  or name value; record the conflict instead.
- **New fields** from FSQ: `fsq_place_id`, `fsq_category_label` (granular),
  `fsq_category_l1` (breadcrumb root), `fsq_address`, `fsq_postcode`,
  `fsq_website`, `fsq_tel`, `fsq_date_closed`, `fsq_flags`, `match_score`,
  `match_method` (`fhrs_id` | `postcode_exact` | `spatial_name`).
- **New fields** from FHRS raw: `fhrs_id`, `rating_value`, `rating_date`,
  `hygiene/structural/management` scores, `phone`, `postcode`.
- **New fields** from OSM raw: `website`, `phone`, `opening_hours`,
  `wheelchair`, `outdoor_seating`, `fhrs_id`.
- Keep `family`/`specific` as the index inputs; add `specific_source` so the
  webapp can show where a cuisine came from.

### Stage 4 — validation & reporting
- Coverage by source and threshold; cuisine coverage before/after
  (906 → ~1,400 expected).
- **Conflict matrix**: our `specific` vs FSQ granular label per street; inspect
  the 0.65–0.85 review band manually (target: <5% of matched).
- Recompute the Simpson leaderboard on the enriched `specific` set and diff
  against the current one (expect shifts, not a wholesale re-rank).
- Spot-check 30 random accepted matches + all `likely_non_food` flags.

## 4. Outputs
- `results/{tag}_venues_merged.csv` — enriched canonical venues.
- `results/{tag}_matches.csv` — audit trail: our id, fsq id, score, method,
  accepted/review, conflicts.
- `scripts/merge_fsq.py` — one command, `--tag`, `--review-threshold`.
- Optional: extend `export_viz.py` to carry `fsq_category_label` and
  `specific_source` into the webapp detail card.

## 5. Risks / caveats
- FHRS centroid geocodes → distance is weak evidence; lean on name/postcode.
- FSQ duplicates at one address → require one-to-one assignment.
- Fixed FSQ taxonomy misses niche labels (no Uyghur/Sichuan/Uzbek in GB) → keep
  OSM/name as primary for those.
- FSQ `date_closed` may lag; treat as a flag, not a delete.
- Licensing: FSQ OS Places is Apache 2.0 — committing the *merged results* is
  fine with "Powered by Foursquare" attribution; never commit the raw parquet.

## 6. Next step
Stages 1–3 are implemented in `scripts/merge_fsq.py` and have produced
`results/islington_venues_merged.csv`: 1,639 venues after the `fhrs:id` dedupe,
1,019 FSQ matches, cuisine coverage 55% → 76% (independents 51% → 75%), 138 in
review. Remaining work: resolve the 138-item review queue, decide whether to
widen candidate generation to recover the 356 unmatched cuisine-less venues, and
switch the webapp over to the enriched cuisine field.
