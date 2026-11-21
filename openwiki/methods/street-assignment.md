---
type: Playbook
title: Assigning venues to streets
description: Playbook for placing food venues on named London streets when the authoritative dataset's coordinates are postcode centroids.
tags: [geospatial, matching, methodology]
status: stable
generated: { by: coding-agent/pi, at: 2026-11-21T00:00:00Z }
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

## 4. Aggregation unit

- Cluster venues by (street name, postcode district / OSM way segment).
- Group contiguous segments of the same named street so "Upper Street" is one
  street, not thirty fragments.

## 5. Dedup decisions to document

- Pubs with third-party kitchens can carry **multiple FHRS records per
  physical venue**; dedupe by location + name.
- Decide whether N branches of one chain count as N venues or 1 brand.
  Default: count venues (they are real cuisine supply), but note
  brand-dominance in the output.

## Pitfalls

- Do **not** use FHRS coordinates for placement — they are postcode
  centroids shared by many businesses.
- Do not silently drop unmatched FHRS venues from denominators; report
  coverage of the matching step.
