---
type: Dataset
title: Supplementary datasets for cuisine-diversity analysis
description: Reviewed open datasets beyond FHRS and OSM that can strengthen the analysis — POI backfill, street definitions, postcode lookups, and cross-checks.
tags: [data-source, uk, geospatial, review]
status: stable
generated: { by: coding-agent/pi, at: 2026-11-21T00:00:00Z }
stale_after: 2027-02-21T00:00:00Z
sources:
  - id: fsq-os-places
    resource: https://docs.foursquare.com/data-products/docs/access-fsq-os-places
    title: Foursquare — FSQ OS Places (open source places dataset)
    author: org:Foursquare
  - id: overture-places
    resource: https://docs.overturemaps.org/schema/reference/places/place/
    title: Overture Maps schema — places theme
    author: org:Overture Maps Foundation
  - id: gla-high-streets
    resource: https://data.london.gov.uk/dataset/gla-high-street-boundaries-2rq4w
    title: GLA High Street Boundaries (London Datastore)
    author: org:Greater London Authority
  - id: onspd
    resource: https://www.ons.gov.uk/methodology/geography/geographicalproducts/postcodeproducts
    title: ONS Postcode Directory (ONSPD) / National Statistics Postcode Lookup
    author: org:ONS
  - id: os-opendata
    resource: https://www.ordnancesurvey.co.uk/products/open-data
    title: Ordnance Survey OS OpenData portfolio
    author: org:Ordnance Survey
  - id: ch-free-product
    resource: https://www.gov.uk/guidance/companies-house-data-products
    title: Companies House free bulk data products
    author: org:Companies House
---

# Dataset review

Beyond the core [FHRS Open Data](/data/fhrs-open-data.md) and
[OSM Food POs](/data/osm-food-pois.md) sources, these datasets are useful.
Ordered by expected value to the project.

## High value

### 1. Foursquare FSQ OS Places — POI backfill with cuisine categories

Open-source POI dataset (released 2024, refreshed monthly) covering ~100M+
places globally. Apache 2.0. Verified 2026-12-07 against the live docs and
Hugging Face/S3 endpoints:

- **Granular category taxonomy** (`fsq_category_ids` / `fsq_category_labels`,
  e.g. "Italian Restaurant", "Korean Restaurant") — far denser cuisine signal
  than OSM tags. Best candidate to backfill the OSM cuisine-coverage gap.
  **But it is a fixed taxonomy (1K+ categories), not free text**: the
  restaurant branch is dense (Italian, Chinese, Indian, Pakistani, Bangladeshi,
  Thai, Korean, Turkish, Lebanese, Afghan…) yet lacks niche labels — an
  empirical scan of the GB slice (2026-11-22) found **no "Uyghur", "Sichuan"
  or "Uzbek"** labels, while "Afghan" (221), "Turkish" (3,596), "Pakistani"
  (382) and "Bangladeshi" (150) are present. OSM `cuisine=*` + name heuristics
  therefore stay the primary *specific* signal; FSQ is a backfill.
- **Quality fields** that FHRS/OSM lack: `date_closed`, `date_refreshed`,
  and `unresolved_flags` (`closed`, `duplicate`, `doesnt_exist`…) — lets us
  drop dead venues FHRS still lists.
- **No brand/chain field in OS Places** — brand association is a
  Pro/Premium feature. Chain detection stays name-based on our side
  (see [/methods/chain-detection.md](/methods/chain-detection.md)).
- **Access (changed):** the legacy public S3 bucket
  (`fsq-os-places-us-east-1`) now holds only LICENSE/NOTICE — parquet data
  is gone. Current channels:
  1. **Hugging Face `foursquare/fsq-os-places`** — gated "auto" dataset
     (one-time: HF account + accept terms + token; no human review).
     Latest release `dt=2026-11-17`: places = 100 parquet files,
     **11.6 GB total**; categories = 1 file (64 KB). Fits this sandbox's
     free disk (15 GB) but only just — prefer streaming a filtered read
     (duckdb httpfs + `country='GB'` + bbox pushdown) or downloading once
     then deleting.
  2. **Foursquare Places Portal** (Iceberg catalog; account + access token;
     DuckDB/Spark/PyIceberg connection snippets provided) — now the *primary*
     channel per the 2026-03-31 docs; also listed on the Snowflake Marketplace.
  3. Legacy PMTiles vector tiles still on S3 (not useful for bulk tabular
     analysis).
- The datasets-server row API cannot be probed unauthenticated for gated
  datasets (verified 401) — a token is unavoidable.
- **Access recipe (verified 2026-11-22, DuckDB 2.0.1 via `uv`):**
  token lives in `.env` as `FSQ_ACCESS_TOKEN` (gitignored; `.env.example`
  committed). Steps: `INSTALL/LOAD httpfs; iceberg;` →
  `CREATE SECRET iceberg_secret (TYPE ICEBERG, TOKEN '<tok>')` →
  `ATTACH 'places' AS places (TYPE iceberg, SECRET iceberg_secret, ENDPOINT 'https://catalog.h3-hub.foursquare.com/iceberg')`
  → query `places.datasets.places_os`.
  - The warehouse **must** be `places` (`GET /v1/config?warehouse=places`
    returns `overrides.prefix = "places"`); any other warehouse 404s. DuckDB
    derives this from the attach alias, so **the alias must be `places`**.
  - Gotcha: `/v1/places/namespaces/.../tables` **lists empty** even though
    tables exist — bind the known name directly instead of relying on
    `information_schema` discovery.
  - S3 is private (403 direct). The catalog vends temporary credentials via
    `X-Iceberg-Access-Delegation: vended-credentials` (DuckDB sends this); a
    plain HTTP client must request it to get `config.s3.*`.
  - The table is **unpartitioned**, so any filter is a full remote scan. One
    `COPY (SELECT … WHERE country='GB') TO 'data/fsq_places_gb.parquet'`
    took ~159 s → **4,459,350 GB rows, 323 MB zstd**; query locally afterwards.

- **Licensing & publishing:** the *dataset* is Apache 2.0 — derived
  analyses/articles and even redistribution are permitted with attribution +
  licence notice. The Foursquare *Developer Master Terms* (enterprise API
  terms) do **not** govern OS Places. If the paid Places API is used instead,
  its EULA §2.1(d) still expressly allows "external reports, analyses and
  demos" with "Powered by Foursquare" attribution, no *material portions* of
  the data exposed, and non-competitive use; §2.5.2/2.5.3 bar bulk
  redistribution / systematic bulk harvesting. So a published article is fine
  on either path, provided bulk data isn't dumped.

### 2. Overture Maps places theme — second POI source

GDF/parquet releases (monthly) with `categories` (taxonomy includes cuisine
subcategories), `addresses`, `confidence` scores, and provenance (much UK
POI data comes from Microsoft/Meta sources). What MapBees itself ingests.
GeoParquet; query with DuckDB. Use to validate OSM/FHRS counts and fill
cuisine gaps; `confidence` helps filter noise.

### 3. GLA High Street Boundaries — official street-area definitions

Boundaries of London high streets developed by the GLA Regeneration team
(London Datastore, shapefile/GeoPackage). **Solves the "what counts as one
street" problem for major streets**: instead of clustering segments ourselves,
we can report both per-named-street and per-official-high-street results.
High streets are precisely where restaurant density is highest.

### 4. ONS Postcode Directory (ONSPD) + postcodes.io — postcode glue

ONSPD (free, ONS) maps every live postcode to local authority, ward,
coordinates; `postcodes.io` offers a free API for the same (plus reverse
geocode and autocomplete). Essential plumbing for: grouping postcodes into
streets/districts, London borough filtering, and assigning FHRS postcodes to
geographies.

## Medium value

### 5. OS OpenData (Open Roads, OpenMap Local, Open Names)

Ordnance Survey free products: road geometry with names (Open Roads),
POI-adjacent layers (OpenMap Local), and authoritative street/place names
(Open Names). Alternative or complement to OSM highways for street snapping
and canonical street naming — cleaner attribution, updated cadence differs.

### 6. Companies House free bulk snapshot

Monthly CSV snapshot of all live companies including **SIC codes** (56101
"Licensed restaurants", 56103 "Take-away food shops…", 56210 "Catering",
56301/56302/56303 for licensed clubs/pubs). Free API also available. Use to
check for venues missing from both FHRS and OSM, and to flag chains
(multiple registrations of one brand). Weakness: registered office address ≠
trading address for many companies, so treat as a coverage audit, not a
primary inventory.

## Situational / caution

### 7. Just Eat / Deliveroo / Uber Eats

Academic studies have scraped delivery-platform menus to classify cuisines
(see e.g. public health OFDS research, GitHub `YuruHuang/Online-food-delivery`).
Platform menus are an excellent *cuisine* signal (explicit cuisine labels per
venue), but no open API and scraping violates ToS — only viable via published
academic datasets or licensed access. Not a pipeline component; a possible
future validation slice.

### 8. Google Maps / Places API — usable but not admissible

Tempting for coverage, but a poor fit for this project:

- **No cuisine field** — Places API (New) returns only `types`/`primaryType`
  from a *fixed* taxonomy (`italian_restaurant`, `pizza_restaurant`,
  `sushi_restaurant`, `kebab_shop`, `chinese_restaurant`, `vegan_restaurant`…).
  Coarse: no Uyghur, no Afghan, no finer regional distinction; many venues
  resolve to a generic `restaurant`. Narrower than OSM `cuisine` free-text for
  our ~100 specifics.
- **ToS blocks storage** — Maps Platform forbids scraping the site/app and caps
  caching of Places content at 30 days; only `place_id` may be persisted
  indefinitely. Writing a Google-derived `cuisine` column into committed
  `results/*.csv` would breach the terms.
- **Billed per call** — Text/Nearby Search + Place Details cost money;
  whole-London coverage exceeds free credit.

**Verdict:** not a pipeline component. Use FSQ OS Places / Overture (§1–2)
instead — open licences, granular cuisine categories, storable and committable.

### 9. Wikidata / OpenStreetMap-linked sources

Thin for restaurants in the UK; not worth pipeline time. Skip.

## Recommendation

Adopt in this order: **GLA high-street boundaries** (analysis unit) →
**ONSPD/postcodes.io** (plumbing, needed anyway) → **FSQ OS Places or
Overture** (cuisine backfill + cross-check; try FSQ first, it's purpose-built
for POI analysis) → OS Open Names if OSM street naming proves inconsistent.

## Related

- [FHRS Open Data](/data/fhrs-open-data.md) — primary inventory
- [OSM Food POIs](/data/osm-food-pois.md) — primary cuisine source
- [Street Assignment](/methods/street-assignment.md) — playbook these datasets plug into
- [Simpson Diversity Index](/methods/simpson-diversity-index.md) — the metric they feed
- [London Five Boroughs](/results/london-five-boroughs.md) — how FSQ backfill was applied across five boroughs
