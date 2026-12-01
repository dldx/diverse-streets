---
type: Method
title: Jev match confirmation for FHRS+OSM ↔ FSQ venues
description: Use TypeSafe's Jev (System One) to confirm or select venue matches that a cheap spatial+name matcher cannot decide, with measured results on the Islington data.
tags: [matching, jev, typesafe, entity-alignment, venue, cuisine]
status: stable
generated: { by: coding-agent/pi, at: 2026-11-22T00:00:00Z }
sources:
  - id: typesafe-entity-alignment
    resource: https://docs.typesafe.ai/cookbooks/entity_alignment
    title: TypeSafe — Knowledge graph entity alignment cookbook
    author: org:TypeSafe
  - id: typesafe-choice
    resource: https://docs.typesafe.ai/primitives/choice
    title: TypeSafe — Choice primitive
    author: org:TypeSafe
  - id: typesafe-models
    resource: https://docs.typesafe.ai/models
    title: TypeSafe — Models (Jev 1.14, pricing, context)
    author: org:TypeSafe
---

# Why Jev

The cheap matcher (grid + normalised-name ratio) gets most pairs right but has a
wide "maybe" band and predictable false positives (gyms, other branches of a
chain, same-name businesses at different sites). That is exactly the shape of
[TypeSafe's entity-alignment cookbook](/data/supplementary-datasets.md): code
does candidate generation, a `Score` question judges the pair, and field `Noul`s
say *why*. Implementation: `scripts/confirm_matches_jev.py`.

# Design

**Code owns:** spatial shortlist (150 m, FHRS centroid-tolerant), normalised-name
ratio, address/postcode loading from the raw FHRS/OSM downloads, dedupe, routing,
caching.

**Jev owns:** the semantic judgment on ambiguous pairs.

## Pair mode (default)

One request per venue–candidate pair. State:
`venue` (name, address, postcode, street, our cuisine, source, lat/lon, FHRS
rating) and `candidate` (name, address, postcode, category path, distance,
`date_closed`).

Questions (one request, answered in parallel):

- `link_state`: **Score** with 3 levels — different · ambiguous (rebrand,
  postcode-centroid, unclear chain branch) · same physical venue.
- `same_name`: **Noul** — ignoring case/punctuation/generic suffixes.
- `same_site`: **Noul** — weigh address/postcode over distance (FHRS coords are
  postcode centroids).
- `both_food_venues`: **Noul** — a gym/casino/shop is not a food venue.
- `same_brand_other_branch`: **Noul** — same chain, different address.

Routing (in code):

1. `both_food_venues < 0.3` → unlinked (not food).
2. `same_name < 0.35 AND same_site < 0.45` → unlinked.
3. `same_brand_other_branch > 0.7` → unlinked (chain branch).
4. `confidence < 0.5` → review.
5. Else round the Score to the nearest level: unlinked / review / same.

## Select mode (duplicate clusters)

When a venue has ≥2 candidates above the name threshold (FSQ often has duplicate
records at one address), ask a **Choice** over up to four candidates plus `none`,
with a companion **Noul** `any_is_same`. Each option description carries name,
address, postcode, category and distance.

Routing: `any_is_same < 0.3` → unlinked; `choice=none` with high `any_is_same` →
review (don't discard the signal); otherwise `same`.

# Gotchas (learned live)

- **Name the kind question `both_food_venues`, not `same_kind`.** `same_kind`
  was read as "same cuisine" (a coffee shop and a French bistro scored 0.31).
- **Low Choice confidence is not failure when options are duplicates.** Two
  records of the same venue legitimately split probability (Anilo's vs Anito's,
  same address, confidence 0.34). Treat a same-address runner-up within 0.05 name
  ratio as agreement.
- **`choice=none` + high `any_is_same` must go to review**, not unlinked — this
  caught `Lahmacino`, duplicate `McDonald's` and `Costa Coffee` records.
- **FHRS repeats the business name inside `AddressLine1`** — strip it before
  sending state, or `same_site` degrades.
- **Confidence summarises distribution concentration**, not truth. Keep the
  0.65–0.85 band in human review.
- Cache every answer keyed by `(state, questions, model)` — re-routing is free,
  re-running is free (`data/jev_match_cache.json`, gitignored).

# Measured (Islington, 2026-11-22, `jev-latest`)

- Cost: ~357 requests in **~21 s** with 8 workers (cache warm). Jev 1.14 is
  \$42/Btok input, output free — this run is well under \$0.01.
- Review band (0.62–0.85): 174 pairs → **96 same, 38 unlinked, 40 review**.
- Duplicate clusters: 103 venues → **88 same, 8 unlinked, 7 review**.
- Audit of the cheap `≥0.85` band: 80 sampled → **72 same, 8 review, 0 unlinked**
  (~90% precision; don't skip the audit entirely).
- Full merge (`scripts/merge_fsq.py`): 1,713 venues → 1,639 after the
  deterministic OSM↔FHRS `fhrs:id` bridge (74 duplicates merged). **1,154 venues
  matched to an FSQ POI** (802 deterministic, 77 Jev-select, 64 Jev-pair, 77
  cheap-auto, 42 resolved; the rest are duplicate rows sharing a POI), **0 left
  in review**. FSQ filled cuisine for ~350 venues (+7 via the `fhrs:id` merge) →
  coverage **55% → 78%** overall and **51% → 77%** for independents.
- Review resolution (`scripts/resolve_review.py`): the 61-row queue went to
  **56 same / 4 unlinked / 0 review**. A 5-way relationship question
  (same name / renamed / different branch / different site / different operator
  at one address) separated cases the binary judgement flattened; a forced
  binary verdict plus name-overlap (token containment, ≥2 distinctive shared
  tokens) closed the rest. The last case was a manual decision: `Maandeeq
  Coffee and Restaurant` and `Grandson Coffee` share a postcode and are 16 m
  apart, but are not the same business.

# Reproduce

```sh
# dry-run: build state/questions, no API key needed
uv run scripts/confirm_matches_jev.py --tag islington --dry-run --limit 3

# review band + duplicate clusters + a random 80-pair audit of the auto band
uv run scripts/confirm_matches_jev.py --tag islington \
  --bands review,dup,audit --audit-sample 80 --workers 8

# output: results/islington_jev_matches.csv, cache: data/jev_match_cache.json
```

# Related

- [FSQ venue merge plan](/results/fsq-venue-merge-plan.md) — where this sits
- [FSQ OS Places](/data/supplementary-datasets.md) — dataset + access recipe
- [Street Assignment](/methods/street-assignment.md) — postcode-centroid caveat
