---
type: Dataset
title: OpenStreetMap food POIs and the cuisine tag
description: How to extract restaurant/café data and cuisine labels from OSM, including tag semantics, coverage caveats and extract options.
tags: [data-source, osm, food, geospatial]
status: stable
generated: { by: coding-agent/pi, at: 2026-11-21T00:00:00Z }
stale_after: 2027-02-21T00:00:00Z
sources:
  - id: osm-key-cuisine
    resource: https://wiki.openstreetmap.org/wiki/Key:cuisine
    title: OSM wiki — Key:cuisine
    author: wiki:OpenStreetMap contributors
  - id: taginfo-uk-cuisine
    resource: https://taginfo.geofabrik.de/europe:united-kingdom/keys/cuisine
    title: Taginfo UK — cuisine key statistics
    author: org:Geofabrik
---

# Dataset

OpenStreetMap food & drink POIs carry the cuisine labels that FHRS lacks.

## Query

Overpass API or `osmnx`/`pyrosm` for:

`amenity in {restaurant, fast_food, cafe, food_court, pub, bar}`

- The **inclusion set is a methodology decision**: pubs/bars serve food but
  may dilute the cuisine question. Make it a parameter and run sensitivity
  checks both ways (see [Simpson Diversity Index](/methods/simpson-diversity-index.md)).
- Greater London extract: Geofabrik `greater-london-latest.osm.pbf` (clean
  city boundary) or osmnx `features_from_place`.
- Alternative/cross-check source: **Overture Maps** places theme (what
  MapBees itself ingests) has cuisine categories and UK coverage — useful to
  backfill OSM tagging gaps.

## The `cuisine` tag

- Multi-valued, **semicolon-separated**: `cuisine=pizza;italian`. Split on
  `;` when counting.
- Canonical values are documented on the OSM wiki, but many non-canonical
  variants exist in practice. Normalise: lowercase + an alias map, and
  decide the **granularity** (e.g. do `ramen`, `sushi`, `izakaya` all fold
  into `japanese`?) before computing any index — then stick to it.

## Coverage caveat

`cuisine` is present on only a minority of UK food POIs (Taginfo UK shows
the key exists but with thin distribution relative to all food venues;
OSM-derived "prevailing cuisine" maps only cover tagged venues). Therefore:

- **Compute and report the cuisine-tag coverage rate** for the extracted
  venues.
- Do not silently drop untagged venues from denominators without
  acknowledging the bias (untagged venues skew toward independent/small
  establishments, which is exactly where cuisine diversity lives).

## Licence

ODbL — credit "© OpenStreetMap contributors".

## Related

- [FHRS Open Data](/data/fhrs-open-data.md) — the complementary authoritative inventory
- [Street Assignment](/methods/street-assignment.md) — matching FHRS records to these POIs
