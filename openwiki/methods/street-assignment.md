---
type: Playbook
title: Assigning venues to streets
description: Playbook for placing food venues on named London streets when the authoritative dataset's coordinates are postcode centroids, including spatial street entities, id-keyed aggregation and the 1 km assignment cap.
tags: [geospatial, matching, methodology, street-identity]
status: stable
generated: { by: coding-agent/pi, at: 2026-11-28T12:00:00Z }
stale_after: 2027-05-21T00:00:00Z
sources:
  - id: osm-wiki-fhrs
    resource: https://wiki.openstreetmap.org/wiki/UK_Food_Hygiene_Rating_Scheme
    title: OSM wiki — UK Food Hygiene Rating Scheme (location inaccuracy section)
    author: wiki:OpenStreetMap contributors
---

# Playbook

FHRS gives us *addresses*; OSM gives us *geometry, street names and cuisine*.
Neither alone puts a venue reliably on a street. Combine them:

## 1. FHRS-side street assignment (primary)

1. Parse `AddressLine1–4` for a street name (handle "Unit 6", "Block 4",
   floor/shop prefixes) and take `PostCode`.
2. UK postcode units cover ~15 addresses, so **postcode ≈ street segment** is
   a strong prior — often stronger than the FHRS geocode
   (see [FHRS Open Data](/data/fhrs-open-data.md), Schema → Location inaccuracy).
3. Validate the parsed street name against OSM highway names near the
   postcode centroid, so we report the canonical street ("Brick Lane", not
   "Brick Ln") and catch parse errors.

## 2. OSM-side assignment (for OSM venues)

1. Prefer `addr:street` / `addr:postcode` tags when present.
2. Otherwise **snap** the POI point to the nearest named OSM road within a
   small buffer (~25 m), preferring `highway in {primary, secondary, tertiary,
   residential}` — the standard point-to-road snap approach.

## 3. FHRS ↔ OSM entity resolution (enrichment)

Match FHRS establishments to OSM POIs to attach cuisine labels to FHRS
records (FHRS has no cuisine field — see [FHRS Open Data](/data/fhrs-open-data.md)):
match on (a) the `fhrs:id` tag where mappers already linked them, (b)
normalised business name + postcode, (c) name + proximity within the
postcode-centroid radius. Expect a **partial match rate**; design for it
rather than assuming full coverage.

## 4. Aggregation unit — spatial street entities, not names

A **street name is not an identity**: London has many unrelated "High Street",
"High Road" and "Green Lane" roads. `scripts/combine_boroughs.py` therefore
builds spatial entities from the OSM ways:

- Within each street name, ways are **union-found** into one entity whenever
  their full, unclipped geometries come within **30 m** (`SNAP_M`). Contiguous
  OSM ways share nodes (distance 0), so a cross-borough road such as Seven
  Sisters Road stays one entity; physically distinct same-named roads split.
- Entity IDs are stable and name-based for display compatibility: a name with
  one cluster keeps `id = name`; a split name gets `id = "{name}#{k}"` with
  `k` ordered deterministically by the cluster's south-west coordinate.
- Every payload map is keyed by this `id`: `london.json.streets`,
  `streetLines`, `venuesByStreet` and feature `properties`. Each entry also
  carries the plain display `name` and a globally unique `label` (see §6).
  Do **not** join or key on `name`/`label` — that re-merges every same-named
  road in London.

Venue→entity assignment then works on the matched street name:

1. A venue whose street name has several entities is assigned to the nearest
   cluster of that name, preferring clusters whose OSM ways came from the
   venue's own borough.
2. The best candidate is accepted only within **1 km** (`MAX_ASSIGN_M =
   1000`). Farther venues keep no `street_id`: they still count in
   `venuesTotal`/coverage but contribute to no per-street stats or inset.
3. A name with no OSM geometry at all uses the plain name as a stats-only key,
   so it stays searchable; the cap cannot apply without a geometry to measure
   against.

At combine time the address matcher is also re-run with a **longest
whole-phrase** rule: each address is normalised exactly as `analyze.norm` does
(same abbreviation expansion) and scanned for word n-grams up to the longest
OSM street name. The longest phrase that names an OSM street overrides the
row's existing street when it is longer. This fixes the original
first-substring matcher in `analyze.py`, which let a generic name win inside a
longer one — `Shoreditch High Street` was filed under `High Street` and
`Queensbridge Road` under `Bridge Road`. The re-match reassigned **367**
venues in the five-borough run. `analyze.py`'s substring matcher remains for
the per-borough pipeline; this combine-time pass corrects the final
assignment.

Final five-borough diagnostics: **6,488 street entities** with 6,488 unique
labels, **365 names split into more than one entity**; venues more than 400 m
from their entity fell **234 → 43 (pre-cap) → 11 (post-cap)**, with a maximum
assigned distance of **944 m**. `results/london_streets.csv` and
`london.json` now agree on `boroughs` (entity way tags ∪ venue borough tags).

## 5. Dedup decisions to document

- Pubs with third-party kitchens can carry **multiple FHRS records per
  physical venue**; dedupe by location + name.
- Decide whether N branches of one chain count as N venues or 1 brand.
  Default: count venues (they are real cuisine supply), but note
  brand-dominance in the output.

## 6. Disambiguating split street names (labels)

Same-named OSM ways are clustered into spatial street entities (see §4). A
name with more than one cluster gets a display label `"{name} ({suffix})"`
(e.g. `High Street (N8)`); the plain `name` stays unchanged for search and the
`id` remains the stable key.

Suffix preference in `scripts/combine_boroughs.py`:

1. Dominant outward postcode district among venues **within 400 m** of the
   entity's geometry (projected to local metres so the radius is isotropic).
   Farther venues are often misassigned by the upstream address matcher and
   must not dominate the suffix.
2. If no venue is within 400 m, fall back to all venues assigned to the entity.
3. If no postcode is available, the dominant borough display name.
4. Otherwise the cluster ordinal (`#k`).

After labelling, group entities by label. Any label still shared by more than
one entity gets a deterministic ordinal appended (`"{label} #{k}"`, using the
cluster ordinal or sorted id order) so every `label` in `london.json.streets`
is globally unique. `label` is **display-only**: the webapp search, leaderboard
and detail card show it but carry the `id` as the key, so splitting a name never
re-merges roads.

## Pitfalls

- Do **not** use FHRS coordinates for placement — they are postcode
  centroids shared by many businesses.
- Do not silently drop unmatched FHRS venues from denominators; report
  coverage of the matching step.
- A few generic names (e.g. `Greenhill`, `Centre Street`) still attract venues
  from near-identical names or have no nearby OSM geometry; even after the
  longest-phrase re-match, a handful of assignments remain approximate. Two Bow
  `High Street` fragments have no venues at all. Fix the upstream matching
  rather than papering over it with labels.

## Related

- [London five boroughs](/results/london-five-boroughs.md) — the address-first assignment applied across five boroughs
- [FHRS open data](/data/fhrs-open-data.md) — why geocodes are postcode centroids
- [Length normalisation](/methods/length-normalisation.md) — how assigned venues become per-street length/density stats
