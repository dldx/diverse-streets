---
type: Result
title: FSQ merge implementation (Islington)
description: What scripts/merge_fsq.py actually did — deterministic bridges, Jev-confirmed matches, cuisine mapping, coverage lift, and the remaining gaps.
tags: [merge, fsq, fhrs, osm, jev, results, islington]
status: stable
generated: { by: coding-agent/pi, at: 2026-11-22T00:00:00Z }
sources:
  - id: fsq-os-places
    resource: https://docs.foursquare.com/data-products/docs/access-fsq-os-places
    title: Foursquare — Access FSQ OS Places
    author: org:Foursquare
  - id: typesafe-entity-alignment
    resource: https://docs.typesafe.ai/cookbooks/entity_alignment
    title: TypeSafe — entity alignment cookbook
    author: org:TypeSafe
---

# Implementation

`scripts/merge_fsq.py` produces `results/islington_venues_merged.csv` from:

1. `results/islington_venues.csv` (FHRS + OSM, 1,713 rows);
2. raw `data/fhrs_islington.json` + `data/osm_food_pois_islington.json`
   (address, postcode, rating, OSM tags, `fhrs:id`);
3. `data/fsq_places_gb.parquet` (FSQ dining POIs in the bbox);
4. `results/islington_jev_matches.csv` (the Jev review/dup/audit decisions).

```sh
uv run scripts/confirm_matches_jev.py --tag islington --bands review,dup,audit --audit-sample 80
uv run scripts/merge_fsq.py --tag islington
uv run scripts/resolve_review.py --tag islington      # second-stage resolution
uv run scripts/merge_fsq.py --tag islington           # applies the resolutions
```

# Pipeline

**OSM↔FHRS bridge (`fhrs:id`).** 74 OSM POIs carried an `fhrs:id` that matched a
separate FHRS row in our inventory — duplicates the fuzzy matcher missed. The
FHRS row is kept, taking the OSM POI's precise coordinates, cuisine, website.
1,713 → 1,639 venues.

**FSQ matching, best evidence first.**

| method | count | rule |
|---|---:|---|
| deterministic | 802 | exact normalised name + postcode; or exact name + ≤30 m; or postcode + house number with ratio ≥0.6 |
| deterministic_dup | 62 | same, for a duplicate venue row sharing one FSQ POI |
| jev_select | 77 (+7 dup) | Jev `Choice` picked the right duplicate-cluster record |
| jev | 64 (+1 dup) | Jev pair `Score` confirmed the review-band candidate |
| cheap_auto | 77 (+8 dup) | name ratio ≥0.85, not otherwise decided |
| resolved | 42 (+14 dup) | second-stage Jev resolution of the review queue |
| review | **0** | queue fully resolved |
| none | 483 | no candidate |

1,154 accepted. Duplicate venue records (same name/site) may share one FSQ POI;
genuinely different businesses cannot.

**Review resolution.** 61 rows initially queued. The second-stage script gives
Jev the computed evidence (name ratio, postcode/house-number agreement,
distance, chain flag) and asks a 5-way relationship (`same_name`,
`same_renamed`, `different_branch`, `different_site`, `different_same_site`);
remaining doubtful rows get a forced binary verdict. Name overlap (token
containment / ≥2 distinctive shared tokens) resolves obvious suffix variants
(`Hainan House London`, `The Sugar Shack - Islington`). Final: **56 same,
4 unlinked** (3 Costa/Pret branch mismatches + 1 manual: `Maandeeq` is not
`Grandson Coffee`), **0 left in review**.

**Cuisine fill.** FSQ leaf category → our family/specific map in `merge_fsq.py`
(~100 labels). Generic labels (`Restaurant`, `Fast Food Restaurant`, `Food
Court`, `Theme Restaurant`) and pub/bar labels are deliberately not mapped —
they are venue types, not cuisines. Existing OSM/name cuisine always wins; FSQ
only fills gaps.

# Results

- Cuisine coverage: **895/1,639 (55%) → 1,280/1,639 (78%)**.
  Independents: **800/1,577 (51%) → 1,160/1,509 (77%)**.
- New cuisine sources: FSQ (~350 venues) + `fhrs:id` OSM merge (7).
- Remaining cuisine-less venues: mostly **unmatched**; only ~39 matched venues
  still lack cuisine because the FSQ label is generic. The ceiling is matching,
  not taxonomy.

# Leaderboard shift (family lens, independents, ≥6 venues)

Merged data, top streets: Crouch Hill 0.864 (9 venues — small-N artefact),
Blackstock Road 0.862 (30), Junction Road 0.858 (24), **Holloway Road 0.857
(120)**, Seven Sisters Road 0.853 (56), Newington Green Road 0.853 (19), Old
Street 0.852 (37), Exmouth Market 0.850 (27). The large streets are stable;
small streets with 8–9 families surface first, as they did in the original
family leaderboard. The specific lens should be recomputed before drawing
conclusions.

# Webapp wiring

`scripts/export_viz.py` now defaults to `results/{tag}_venues_merged.csv` (the
raw file is still available via `--venues`), so the map, leaderboard, scatter and
detail cards all use the enriched cuisine. Two new payload fields:

- `stats.cuisineFromFsq` — venues whose cuisine came from FSQ (368).
- per-sample `cuisine_source` — the detail card renders a small **FSQ** badge
  when a venue's cuisine was filled from Foursquare.

The method copy now names Foursquare OS Places and reports the new coverage
(77% of 1,509 independents; 368 cuisines from FSQ). Verification: `bun run
check` (0 errors), `bun run build`, and a headless page load with no console
errors and the FSQ badge present. Also fixed a pre-existing duplicate-key crash
(`each_key_duplicate`, two venues named "Niche") by keying the venue sample on
name + index.

# Related

- [Merge plan](/results/fsq-venue-merge-plan.md)
- [Jev match confirmation](/methods/jev-match-confirmation.md)
- [FSQ OS Places](/data/supplementary-datasets.md)
- [London five boroughs](/results/london-five-boroughs.md) — the merge repeated per borough and combined into one dataset
