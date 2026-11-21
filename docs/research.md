# Research: finding London's most cuisine-diverse street

*Researched 21 Nov 2026. Companion to `AGENTS.md`.*

## 1. The metric — Simpson's Diversity Index

Per the [MapBees methodology post](https://mapbees.com/blog/simpson-diversity-index-how-mixed):

- **Simpson "How mixed"**: `D = 1 − Σ (nᵢ/N)²` — the probability that two
  venues picked at random from the area serve *different* cuisines.
  0 = monoculture, → 1 = maximally mixed. Squaring is what makes a dominant
  cuisine weigh heavily (37/40 Italian ⇒ D ≈ 0.14 vs six even cuisines ⇒ D ≈ 0.83).
- It is mathematically identical to the **Herfindahl–Hirschman Index (HHI)**
  used by competition regulators (`HHI = 10 000 × (1 − D)`).
- Complementary readings MapBees also uses, worth computing alongside:
  - **Shannon "How even"**: `H = −Σ (nᵢ/N) ln(nᵢ/N)` — punishes a dominant
    cuisine harder; also compute effective number of cuisines `exp(H)`.
  - **"How many kinds"**: raw count of distinct cuisines present (a sanity
    check — 30 Italians + 1 Thai has 2 kinds but low Simpson).
- MapBees computes this per **H3 hex (~350 m)** over a 10-minute walk buffer,
  because a single hex rarely holds enough venues for the index to be
  meaningful. Their London max observed value was **0.82**; 17,222 of
  London's 40,253 hexes had an answer.
- **Our adaptation**: the question is per-*street*, not per-hex. So we
  aggregate over venues assigned to a named street, and must impose a
  **minimum venue count** (e.g. ≥ 8–10) or small-sample streets win by
  luck (2 venues, 2 cuisines → D = 1.0). Report D together with N and
  distinct-cuisine count.

## 2. Data source 1 — FSA FHRS open data

<https://ratings.food.gov.uk/open-data> (Open Government Licence).

- **Bulk download (best option)**: a single CSV of *all* local authorities,
  updated daily: `https://safhrsprodstorage.blob.core.windows.net/opendatafileblobstorage/FHRS_All_en-GB.csv`
  (~615k businesses). Previously the data was per-local-authority XML only.
- **API v2** (free, no registration, JSON or XML):
  `https://api.ratings.food.gov.uk` — e.g. `/Establishments`,
  `/Authorities` (one file per local authority). See
  <https://api.ratings.food.gov.uk/Help> and the v1 guidance PDF on the
  open-data page. Docs reference api1-ratings.food.gov.uk for v1.
- **Business types** lookup: `https://api1-ratings.food.gov.uk/business-types/xml`
  (e.g. ID 1 = "Restaurant/Cafe/Canteen").
- **Useful fields**: `FHRSID`, `BusinessName`, `BusinessType`,
  `AddressLine1–4`, `PostCode`, `RatingValue`, `LocalAuthorityCode/Name`,
  `Geocode.Latitude/Longitude`.
- **⚠ Critical gotcha — geocodes are postcode centroids.** Multiple
  businesses on the same postcode share *identical* lat/lon (e.g. 13
  different venues at exactly 51.581051, −0.122344). Do **not** rely on the
  coordinates to place a venue on a street. Use the address lines +
  postcode, or match against OSM (see §4).
- **⚠ FHRS has no cuisine field.** `BusinessType` only distinguishes
  restaurant / takeaway / pub / café / retailer / school etc. Cuisine
  attribution must come from OSM tags, business-name heuristics
  ("Pizza", "Chinese", "Kebab", "Sushi", "Curry House", chain names, …),
  or a fusion of both.
- Multiple FHRS records can exist per physical venue (pub + kitchen
  franchise + Sunday-lunch operator); dedupe by location/name.
- Prior art: the OSM wiki page
  [UK_Food_Hygiene_Rating_Scheme](https://wiki.openstreetmap.org/wiki/UK_Food_Hygiene_Rating_Scheme)
  documents the scheme, the **FHODOT** tool and `fhrs:id` tagging; mappers
  have been linking FHRS IDs into OSM for years, which helps matching.

## 3. Data source 2 — OpenStreetMap

- **Query**: Overpass API or `osmnx` for
  `amenity in {restaurant, fast_food, cafe, food_court, pub, bar}` (decide
  inclusion set upfront — pubs/bars *serve food* but dilute the cuisine
  question; consider a run both ways) plus `cuisine=*`.
- `cuisine` is **multi-valued, semicolon-separated** (`cuisine=pizza;italian`),
  so split on `;` when counting. Canonical values in
  [Key:cuisine](https://wiki.openstreetmap.org/wiki/Key:cuisine); many
  non-canonical variants exist in practice, so normalise (lowercase, alias
  map: e.g. `chinese`/`sichuan`/`cantonese`… → decide grouping).
- **Coverage caveat**: `cuisine` is only present on a minority of UK food
  POIs (Taginfo UK shows the key exists but distribution/completeness is
  thin; OSM-derived "prevailing cuisine" maps typically only cover venues
  that are tagged). Compute and report the coverage rate; do not silently
  drop untagged venues from denominators without acknowledging bias.
- Greater London extract options: Geofabrik `greater-london-latest.osm.pbf`
  (clean, complete city boundary) or osmnx `features_from_place("London, UK")`.
- Alternative POI sources worth knowing about (MapBees itself uses Overture
  Maps): Overture Maps places theme has cuisine categories + UK coverage;
  useful as a cross-check or backfill for OSM tagging gaps.

## 4. The hard part — assigning venues to streets

FHRS gives us *addresses*; OSM gives us *geometry and cuisine*. Strategy:

1. **FHRS-side street assignment (primary)**: parse `AddressLine*` for a
   street name + `PostCode`. Postcode units (~15 addresses) are already
   street-segment-scale in the UK, so postcode ≈ street segment is a strong
   prior. Validate the street name against OSM highway names within the
   postcode area so we report the real street ("Brick Lane", not
   "Brick Ln").
2. **OSM-side matching (enrichment)**: for OSM venues, use
   `addr:street`/`addr:postcode` when present; otherwise snap the POI point
   to the nearest named OSM road (small buffer, e.g. ≤ 25 m, prefer
   `highway in {primary…residential}` and shopping streets) — the standard
   point-to-road snap approach.
3. **FHRS↔OSM entity resolution** to fuse cuisine onto FHRS venues (and
   confirm street): match on (a) `fhrs:id` tag where mappers already added
   it, (b) normalised business name + postcode, (c) name + proximity within
   postcode-centroid radius. Expect a partial match rate; design for it.
4. **Street aggregation unit**: cluster venues by (street name, postcode
   district / OSM way segment). Consider grouping contiguous segments of
   the same named street (e.g. via OSM relation or name+district) so
   "Upper Street" is one street, not 30 fragments.
5. Dedupe chains-within-one-street decisions: decide whether 6 branches of
   the same chain count as 6 venues or 1 brand (brands are not
   "diversity of ownership" — but they are diversity of cuisine if cuisines
   differ; default: count venues, note the brand-dominance caveat).

## 5. Proposed pipeline

```
1_data/   download FHRS_All_en-GB.csv + Greater London OSM extract
2_clean/  filter London LAs (via LocalAuthorityCode list), business types,
          dedupe, parse addresses
3_geo/    geocode/assign streets: postcode + addr:street ↔ OSM highway names;
          snap OSM POIs to streets; FHRS↔OSM name matching (rapidfuzz)
4_index/  normalise cuisine labels; per-street cuisine counts; Simpson D,
          Shannon H, effective # cuisines, N, distinct kinds
5_rank/   min-N filter, rank, sensitivity checks (incl./excl. pubs & takeaways,
          different min-N), outputs: CSV + map of top streets
```

Stack: Python + `pandas`, `geopandas`, `osmnx`/`overpass` or `pyrosm`,
`rapidfuzz` for name matching, optionally `h3` if we want hex/hedged
comparisons, `marimo` for the analysis notebook (see skill).

## 6. Known risks & mitigations

| Risk | Mitigation |
|---|---|
| FHRS coords = postcode centroids | Never trust FHRS geocode for street placement; use address text + OSM validation |
| OSM `cuisine` coverage incomplete | Report coverage %; backfill via name heuristics; consider Overture categories |
| Cuisine taxonomy messy (multi-values, variants, granularity: `ramen` vs `japanese`) | Normalisation table; decide granularity (top-level cuisine families) and stick to it |
| Small-sample streets | Min-N filter; show N alongside D |
| Inclusion set ambiguity (cafés? takeaways? pubs?) | Make it a parameter; run sensitivity analysis |
| Venue ≠ establishment (franchises, multi-FHRS records) | Dedupe rules documented in `2_clean/` |

## 7. Licences & attribution

- FHRS data: Open Government Licence (Crown copyright) — credit
  "Food Standards Agency".
- OSM data: ODbL — credit "© OpenStreetMap contributors".
- Both are fine for this analysis; do not import FHRS coordinates into OSM
  (per OSM wiki guidance).
