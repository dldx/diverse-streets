---
type: Method
title: Chain detection and exclusion (independents-only lens)
description: How venues are flagged as chains and excluded from the diversity index — in-borough name duplicates plus a UK brand list — and why FSQ OS Places can't do it for us.
tags: [methods, chains, filtering, webapp]
status: stable
generated: { by: coding-agent/pi, at: 2026-12-07T15:00:00+09:00 }
stale_after: 2027-03-07T00:00:00Z
sources:
  - id: fsq-os-places-schema
    resource: https://docs.foursquare.com/data-products/docs/places-os-data-schema
    title: FSQ OS Places schema (no brand field in the open tier)
    author: org:Foursquare
---

# Method

The webapp and index score **independent venues only**. A venue is flagged
as a `chain` (boolean column in `results/{tag}_venues.csv`, excluded from
the Simpson index, the leaderboard, and the venue samples) when either:

1. **In-borough duplicate rule** — its `chain_key(name)` appears ≥ 3 times
   across the whole analysis area.
2. **Known-brand rule** — `chain_key(name)` equals or starts with an entry
   in `KNOWN_CHAINS` in `scripts/analyze.py`. This catches UK multi-site
   brands that happen to have only one or two branches inside the borough,
   where rule 1 is blind (e.g. a single Itsu or Leon).

## The normalizer (`chain_key`)

Lowercase → apostrophes removed *before* punctuation stripping (so
"Nando's" → "nandos", "Rosa's Thai Cafe" → "rosa thai") → non-alphanumerics
to spaces → drop filler tokens (the, and, ltd, restaurant, cafe, takeaway,
kitchens, food, bar, brasserie, grill, house, of, at, no) → drop
single-letter tokens. Grouping on this collapses "Pret A Manger (X)" and
"Pret" style variants.

## Why the thresholds

- **≥ 2 same-name venues is too loose**: generic independent names collide
  ("Saffron" x2 = a cafe and an Indian restaurant; "Frequency" x2 = two
  different coffee shops). Measured on Islington: ≥2 flags 139/906 scored
  venues (15%), of which several are false positives; ≥3 plus the brand
  list flags 136 with no observed false positives in the top-25 review.
- **The brand list is essential, not optional**: in-borough counting alone
  misses exactly the big single-branch chains a borough-wide analysis most
  needs to catch.

## Known gap: FSQ can't brand-match for us

FSQ OS Places has **no brand/chain field in the open tier** (brand
association is Pro/Premium). A stronger future heuristic once FSQ is
downloaded: count `chain_key` matches across *all of Greater London*
(rather than one borough) — a name with ≥3 sites London-wide but ≥3 in the
borough is currently indistinguishable from a name with ≥3 sites only here.
Overture Maps places theme has the same limitation.

## Results (Islington, 2026-12-07)

136 of 1,713 venues flagged as chains (18 Pret, 8 Costa, 8 Starbucks,
8 Subway, 6 McDonald's, 5 Domino's…). Scored venues: 907 → 800 (47%
coverage of the 1,577 independents). Leaderboard reshuffle: **Holloway Road
takes #1 (0.887, 92 venues)**, Caledonian Road #2 (0.874), Essex Road #3
(0.862); Stroud Green Road drops to #4 (0.861) — its edge leaned on chain
cafés.

## Related

- [/data/supplementary-datasets.md](/data/supplementary-datasets.md) — FSQ access notes (gated HF dataset, 11.6 GB).
- [/methods/simpson-diversity-index.md](/methods/simpson-diversity-index.md) — the metric the filter feeds.
