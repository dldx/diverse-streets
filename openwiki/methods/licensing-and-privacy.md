---
type: Method
title: Licensing, attribution and privacy for the published dataset
description: Per-source licence matrix (OSM ODbL, FHRS OGL v3.0, OpenFreeMap/OpenMapTiles, Foursquare OS Places, MIT code), what is published versus excluded, and how personal data and site privacy are handled.
tags: [licensing, privacy, attribution, publishing, odbl, ogl, openfreemap, foursquare]
status: stable
generated: { by: coding-agent/pi, at: 2026-12-01T01:50:00Z }
stale_after: 2027-12-01T00:00:00Z
sources:
  - id: license
    resource: /LICENSE
    title: MIT licence covering project-authored code only
  - id: notice
    resource: /NOTICE
    title: Bundled third-party JavaScript notices (MapLibre, Svelte, D3, LayerChart)
  - id: data-licenses
    resource: /DATA-LICENSES.md
    title: Per-source data licences and attribution strings
  - id: privacy
    resource: /PRIVACY.md
    title: Static-site and dataset privacy notes
  - id: page
    resource: /webapp/src/routes/+page.svelte
    title: On-site "Data, licences & privacy" card
  - id: gitignore
    resource: /.gitignore
    title: Raw and sensitive data that is never published
  - id: odbl
    resource: https://opendatacommons.org/licenses/odbl/1-0/
    title: Open Database License (ODbL) 1.0
    author: org:OpenDataCommons
  - id: ogl
    resource: https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/
    title: Open Government Licence v3.0
    author: org:UK-National-Archives
  - id: openfreemap
    resource: https://openfreemap.org/
    title: OpenFreeMap public vector tiles (OpenMapTiles schema)
    author: org:OpenFreeMap
  - id: fsq
    resource: https://location.foursquare.com/products/places-api/
    title: Foursquare OS Places — licence is the open item to confirm
    author: org:Foursquare
---

# Scope

The live site publishes an **aggregated, derived payload**, not the raw source
records. This concept records the licence each component carries, the
attribution it requires, exactly what is published versus excluded, and how
personal data on food businesses and visitor privacy are handled.[^license]
[^data-licenses] [^privacy]

The mechanics of the static build and the published tree are in
[Deploying to GitHub Pages](/results/deployment-github-pages.md); the payload
shapes are in [Webapp Split Payload](/results/webapp-split-payload.md).

## Licence matrix

| Component | Licence | Obligations / notes |
|---|---|---|
| OpenStreetMap geometry, places and `cuisine` tags | **ODbL 1.0**[^odbl] | Attribute "© OpenStreetMap contributors"; publish the derived database under the ODbL; keep the licence/attribution notice. |
| FHRS business records and ratings | **OGL v3.0**[^ogl] | Attribute the FSA and participating councils; include "Contains public sector information licensed under the Open Government Licence v3.0"; follow the FHRS terms; do **not** reproduce the FHRS badge/logo. |
| OpenFreeMap / OpenMapTiles basemap | **Attribution** ("OpenFreeMap © OpenMapTiles, Data from OpenStreetMap")[^openfreemap] | Keep attribution on the map; best-effort service with **no SLA**; do not mirror its tiles in bulk. |
| Foursquare OS Places | **Unresolved** (see open item)[^fsq] | Only **derived cuisine labels** are published; raw `fsq_*` fields and the source parquet are excluded; confirm the release's exact terms before redistributing raw records. |
| Project code | **MIT**[^license] | Keep the copyright and permission notice; code only — data is licensed separately. |
| Bundled JavaScript (MapLibre BSD-3, Svelte/SvelteKit MIT, D3 ISC, LayerChart MIT, transitive permissive) | Per package[^notice] | Retain the notices when redistributing the built bundle. |

Ratings reflect the FHRS inspection date for each business and may not reflect
current conditions — the site says so alongside the attribution.

## What is published vs excluded

**Published** (committed to the public repo and served by Pages): project source,
docs and the deploy workflow; the derived payload
`webapp/static/data/*.json` (index + five borough files, ~11.07 MiB) plus
`webapp/static/.nojekyll`; and the aggregated `results/*_streets.csv`. See
[Deploying to GitHub Pages](/results/deployment-github-pages.md).

**Excluded / ignored** (never redistributed): raw `data/` downloads (OSM/FHRS
JSON, FSQ parquet, caches), per-venue tables `results/*_venues.csv` and
`results/*_venues_merged.csv`, match/review caches `results/*_jev_matches.csv`
and `results/*_review_resolutions.csv`, the stale `webapp/src/lib/data/`
payload, and `.env*`.[^gitignore]

Two previously tracked venue CSVs (`results/finsbury_park_venues.csv`,
`results/islington_venues.csv`) were untracked with `git rm --cached` and are now
ignored, so no raw venue table remains in the published tree.

## Personal data (PII)

Business names, locations and hygiene ratings are usually **not** personal data.
They can become personal where a **sole trader, partnership or home-based
business** is identifiable from them. The publishing policy therefore keeps
only business name, street assignment, a **coarse** point and inferred cuisine in
the payload:

- address lines, phone numbers and email addresses are **not** published;
- FHRS points are postcode centroids and are fanned for coincident venues, not
  precise business coordinates — so a home business is not pinpointed;
- inferred cuisine labels and chain flags are heuristic and may be wrong;
- to correct or remove a record, open an issue on the project repository.

## Site privacy

The deployed site is static and client-side, with no server-side component
operated by this project:[^privacy]

- no analytics, advertising, tracking pixels, cookies or accounts — and
  therefore **no consent banner**;
- loading the maps requests vector tiles from OpenFreeMap, which — like any web
  request — reveals standard technical information (IP address, user agent,
  requested tile) to that operator; the project neither controls nor receives
  that data.

## On-site statement

The page carries a small **"Data, licences & privacy"** card summarising the
OSM, OGL/FHRS, OpenFreeMap, inferred-data, privacy and no-endorsement
statements.[^page] It states the project is independent and not endorsed by
OpenStreetMap, the FSA, Foursquare, OpenFreeMap, OpenMapTiles, any council or
any listed business.

## Open item

The **Foursquare OS Places licence is unresolved**. Only derived cuisine labels
are published today and the raw records/parquet are excluded, so the current
deployment is unaffected — but the exact terms must be confirmed before any raw
FSQ data is redistributed. See
[Supplementary Datasets](/data/supplementary-datasets.md) for the dataset's
provenance and access notes.

## Related

- [Deploying to GitHub Pages](/results/deployment-github-pages.md) — what the
  static build publishes and how
- [Webapp Split Payload](/results/webapp-split-payload.md) — the aggregated
  payload shape that is licensed
- [FHRS Open Data](/data/fhrs-open-data.md) — OGL v3.0 source and its terms
- [OSM Food POIs](/data/osm-food-pois.md) — ODbL source for geometry and cuisine
- [Supplementary Datasets](/data/supplementary-datasets.md) — FSQ OS Places and
  the other extras

[^license]: `LICENSE` — MIT for project code.
[^notice]: `NOTICE` — bundled third-party JavaScript notices.
[^data-licenses]: `DATA-LICENSES.md` — per-source licences and attribution.
[^privacy]: `PRIVACY.md` — static-site and dataset privacy notes.
[^page]: `webapp/src/routes/+page.svelte` — on-site data/licences/privacy card.
[^gitignore]: `.gitignore` — raw and sensitive data exclusions.
[^odbl]: Open Database License 1.0, https://opendatacommons.org/licenses/odbl/1-0/
[^ogl]: Open Government Licence v3.0, https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/
[^openfreemap]: OpenFreeMap, https://openfreemap.org/
[^fsq]: Foursquare OS Places, https://location.foursquare.com/products/places-api/ — licence to confirm.
