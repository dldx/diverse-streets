---
type: Dataset
title: FSA Food Hygiene Rating Scheme (FHRS) open data
description: The Food Standards Agency's open dataset of food businesses with ratings, addresses and geocodes — the authoritative venue inventory for this project.
tags: [data-source, uk, food, opendata]
status: stable
generated: { by: coding-agent/pi, at: 2026-11-22T23:59:00Z }
stale_after: 2027-02-21T00:00:00Z
sources:
  - id: fsa-open-data
    resource: https://ratings.food.gov.uk/open-data
    title: FSA open-data page (downloads, API links, scheme notes)
    author: org:Food Standards Agency
    last_modified: 2026-11-21T00:00:00Z
  - id: osm-wiki-fhrs
    resource: https://wiki.openstreetmap.org/wiki/UK_Food_Hygiene_Rating_Scheme
    title: OSM wiki — UK Food Hygiene Rating Scheme
    author: wiki:OpenStreetMap contributors
---

# Dataset

Food hygiene ratings for businesses in England, Northern Ireland and Wales
(FHRS scheme; Scotland uses FHIS). Includes restaurants, pubs, cafés,
takeaways, hotels, supermarkets and other food shops.[^fsa-open-data]

## Access

| Channel | URL | Notes |
|---|---|---|
| **Bulk CSV (preferred)** | `https://safhrsprodstorage.blob.core.windows.net/opendatafileblobstorage/FHRS_All_en-GB.csv` | All local authorities in one file, ~615k businesses, updated daily |
| API v2 (JSON/XML) | `https://api.ratings.food.gov.uk` | Free, no registration; e.g. `/Establishments`, `/Authorities` |
| Per-authority XML | via open-data page | One file per local authority |
| Business types lookup | `https://api1-ratings.food.gov.uk/business-types/xml` | e.g. ID 1 = "Restaurant/Cafe/Canteen" |

The API requires the `x-api-version: 2` request header (no key or
`Authorization` token). For a whole authority, query
`/Establishments?localAuthorityId=<ID>`.

## London borough authority IDs

Used by the five-borough run ([London Five Boroughs](/results/london-five-boroughs.md)):

| Borough | `localAuthorityId` |
|---|---:|
| Camden | 93 |
| Hackney | 99 |
| Haringey | 101 |
| Islington | 106 |
| Tower Hamlets | 117 |

## Schema (key fields per establishment)

- `FHRSID` — system-generated, globally unique (reused `LocalAuthorityBusinessID`s keep their FHRSID)
- `LocalAuthorityBusinessID` — unique only within a local authority
- `BusinessName`, `BusinessType`, `BusinessTypeID`
- `AddressLine1–4`, `PostCode`
- `RatingValue`, `RatingKey`, `RatingDate` (or `AwaitingPublication` on appeal; `NewRatingPending` flags in-workflow re-ratings)
- `Scores.Hygiene`, `Scores.Structural`, `Scores.ConfidenceInManagement` (FHRS only; absent after re-score upload)
- `LocalAuthorityCode`, `LocalAuthorityName`
- `Geocode.Latitude`, `Geocode.Longitude`
- `SchemeType` (FHRS vs FHIS)

## Critical gotchas (learned)

1. **Geocodes are postcode centroids.** Many businesses on the same postcode
   share *identical* lat/lon — e.g. 13 distinct venues in N8 8PT all at
   exactly 51.581051, −0.122344. Never use these coordinates to place a
   venue on a street; use [Street Assignment](/methods/street-assignment.md)
   instead. (Also a licence concern: coordinates may derive from a postcode
   lookup.)
2. **No cuisine field.** `BusinessType` only distinguishes restaurant /
   takeaway / pub / café / retailer / school etc. Cuisine must come from
   [OSM Food POIs](/data/osm-food-pois.md) or business-name heuristics.
3. **Multiple records per physical venue** — pubs outsourcing kitchens can
   have separate FHRS records for wet sales, the kitchen franchise, even a
   separate Sunday-lunch operator. Dedupe by location + name.
4. Private-address establishments may lack address/geocode data.

## Licence

Open Government Licence (Crown copyright). Credit "Food Standards Agency".
Per OSM wiki guidance, do **not** import FHRS data (especially coordinates)
into OpenStreetMap; linking via `fhrs:id` tags is the established pattern.

[^fsa-open-data]: FSA open-data page, https://ratings.food.gov.uk/open-data

## Related

- [OSM Food POIs](/data/osm-food-pois.md) — the cuisine source fused onto this inventory
- [Street Assignment](/methods/street-assignment.md) — how these records get placed on streets
- [London Five Boroughs](/results/london-five-boroughs.md) — per-borough authority IDs and inventory sizes
