---
type: Method
title: End-to-end pipeline from raw downloads to the published payload
description: Ordered map of the five-borough London pipeline — per-borough OSM/FHRS acquisition, street analysis, Jev match confirmation, FSQ merge, review resolution, combined inventory, the optional web-search cuisine verification pass, and the final combine_boroughs.py run that applies the committed cuisine overrides into the webapp payload.
tags: [method, pipeline, orchestration, cuisine, web-search, combine, payload, five-boroughs]
status: stable
generated: { by: coding-agent/pi, at: 2026-12-02T20:00:00Z }
stale_after: 2027-06-02T00:00:00Z
sources:
  - id: fetch-osm
    resource: /scripts/fetch_osm.py
    title: fetch_osm.py — OSM boundary, food POIs and named streets
  - id: fetch-fhrs
    resource: /scripts/fetch_fhrs.py
    title: fetch_fhrs.py — FHRS establishments by local authority
  - id: analyze
    resource: /scripts/analyze.py
    title: analyze.py — street assignment, cuisine derivation, per-street stats
  - id: confirm
    resource: /scripts/confirm_matches_jev.py
    title: confirm_matches_jev.py — Jev confirmation/selection of FHRS+OSM ↔ FSQ matches
  - id: merge-fsq
    resource: /scripts/merge_fsq.py
    title: merge_fsq.py — FSQ OS Places merge and cuisine enrichment
  - id: resolve-review
    resource: /scripts/resolve_review.py
    title: resolve_review.py — resolves the Jev review band
  - id: export-viz
    resource: /scripts/export_viz.py
    title: export_viz.py — legacy per-borough webapp payload
  - id: combine
    resource: /scripts/combine_boroughs.py
    title: combine_boroughs.py — combined inventory, global chains, cuisine overrides, split payload
  - id: find-ambiguous
    resource: /scripts/find_ambiguous_cuisine.py
    title: find_ambiguous_cuisine.py — ambiguous-cuisine inventory with chain flag
  - id: priority
    resource: /scripts/analyse_cuisine_priority.py
    title: analyse_cuisine_priority.py — outcome stats, change-risk model and priority queue
  - id: resolve-cuisine
    resource: /scripts/resolve_cuisine_web.py
    title: resolve_cuisine_web.py — Firecrawl/SearchApi + Jev cuisine resolver
  - id: export-review
    resource: /scripts/export_cuisine_review.py
    title: export_cuisine_review.py — changes + human review queue exports
  - id: method
    resource: /methods/web-search-cuisine-verification.md
    title: Web-search cuisine verification (design, providers, cascade, measured chunks)
  - id: inventory
    resource: /results/ambiguous-cuisine-identification.md
    title: The ambiguous-cuisine inventory
  - id: edits
    resource: /results/cuisine-edits-pipeline.md
    title: Verified web cuisine edits applied in the combined pipeline
---

# Scope and outputs

This is the full runbook for the **five-borough London slice** (Camden,
Hackney, Haringey, Islington, Tower Hamlets). It turns raw downloads into three
publishable artefacts:

| output | what it is | committed |
|---|---|---|
| `results/london_venues.csv` | combined per-venue inventory (8,959 rows after cross-borough dedupe; 205 rows `cuisine_source="web"`) | no (PII) |
| `results/london_streets.csv` | per-street stats for the spatial street entities | yes |
| `webapp/static/data/london.json` + `borough_<tag>.json` | the split webapp payload (index + five geometry files, 11.07 MiB total) | yes |

Each borough is a repeatable recipe parameterised by `--tag`, its OSM boundary
name, its FHRS `localAuthorityId` and a bbox (see the table in
[`AGENTS.md`](../../AGENTS.md)). Every Python step runs through **`uv run …`**.

# Two-pass structure

The key ordering constraint: the combined inventory must exist **before** the
web-search verification can run, and `combine_boroughs.py` must run **twice** —
once to build that inventory and once to apply the verified edits.

```text
raw data/  ──►  per-borough CSV  ──►  combine (pass 1)  ──►  london_venues.csv
 (OSM, FHRS, FSQ)   (5 boroughs)          │                  london_streets.csv
                                          │                  initial payload
                                          ▼
                            web-search cuisine verification
                            (inventory → queue → resolve → edits)
                                          │
                                          ▼
                            results/cuisine_overrides.csv
                                          │
                                          ▼
                              combine (pass 2)  ──►  final payload
                            (auto-applies the overrides)
```

**Pass 1** builds the combined data. Run it with `--no-cuisine-edits` (or
before any overrides file exists) so the inventory is the unedited baseline.
**Pass 2** is plain `combine_boroughs.py`: it defaults to the committed
`results/cuisine_overrides.csv` and writes the corrected labels into the
payload and both London CSVs. See
[cuisine edits in the pipeline](/results/cuisine-edits-pipeline.md).

# Stage map (ordered)

## 1. Per-borough acquisition

```sh
# OSM: admin boundary (derives + saves the bbox), food POIs, named streets
uv run scripts/fetch_osm.py  --tag X --boundary "London Borough of X"

# FHRS: establishments for the council's localAuthorityId
uv run scripts/fetch_fhrs.py --authority <ID> --tag X
```

Inputs: Overpass + FHRS APIs (network). Outputs: `data/osm_boundary_X.json`,
`data/osm_food_pois_X.json`, `data/osm_streets_X.json`, `data/fhrs_X.json`.

## 2. Street analysis

```sh
uv run scripts/analyze.py --tag X --bbox "S,W,N,E"
```

Assigns venues to streets, derives cuisine from OSM tags + name heuristics, and
computes per-street counts. Inputs: the `data/osm_*_X.json` + `data/fhrs_X.json`
downloads. Outputs: `results/X_venues.csv`, `results/X_streets.csv`.

## 3. Jev match confirmation

```sh
uv run scripts/confirm_matches_jev.py --tag X --bbox "S,W,N,E" \
  --bands review,dup,audit --audit-sample 80 \
  --cache data/jev_match_cache_X.json
```

Confirms/selects the FHRS+OSM ↔ FSQ matches the cheap matcher cannot decide.
Inputs: `results/X_venues.csv` + the FSQ parquet. Output:
`results/X_jev_matches.csv`. Method:
[Jev match confirmation](/methods/jev-match-confirmation.md).

## 4. FSQ merge (first pass)

```sh
uv run scripts/merge_fsq.py --tag X --bbox "S,W,N,E"
```

Joins FSQ OS Places onto the inventory and enriches cuisine. Inputs: `X_venues.csv`,
`X_jev_matches.csv`. Output: `results/X_venues_merged.csv`.

## 5. Review resolution

```sh
uv run scripts/resolve_review.py --tag X --bbox "S,W,N,E" \
  --cache data/jev_review_cache_X.json
```

Resolves the Jev `review` band against the merged inventory. Inputs:
`X_venues_merged.csv`, `X_jev_matches.csv`. Output:
`results/X_review_resolutions.csv`.

## 6. FSQ merge (second pass)

```sh
uv run scripts/merge_fsq.py --tag X --bbox "S,W,N,E"
```

Re-merges with the review resolutions now present (same output path,
`results/X_venues_merged.csv`).

## 7. Legacy per-borough payload

```sh
uv run scripts/export_viz.py --tag X --area "X, London"
```

Pre-five-borough visualisation export; superseded by `combine_boroughs.py` but
still available. Output: `webapp/src/lib/data/streets_X.json` (gitignored).

## 8. Combine (pass 1)

```sh
uv run scripts/combine_boroughs.py --no-cuisine-edits
```

Dedupes across boroughs, flags chains globally, builds spatial street entities,
and writes the combined inventory + an initial payload. Inputs: each
`results/X_venues_merged.csv`. Outputs: `results/london_venues.csv`,
`results/london_streets.csv`, `webapp/static/data/{london,borough_*}.json`.

## 9. Web-search cuisine verification (optional enrichment)

See the next section. It consumes an **unedited** combined venue CSV. Once
the payload carries overrides, `results/london_venues.csv` is the *edited*
pass-2 output, so rebuild the baseline into gitignored `data/` instead of
overwriting the published payload:

```sh
uv run scripts/combine_boroughs.py --no-cuisine-edits --no-pmtiles \
  --outdir data/pass1_noedits --venues-out data/london_venues_noedits.csv \
  --streets-out data/london_streets_noedits.csv \
  --cuisine-audit-out data/pass1_noedits/cuisine_edits_applied.csv
```

and pass `--venues data/london_venues_noedits.csv` to the inventory and
priority steps below (2026-12-13 24-authority rebuild).

## 10. Combine (pass 2, final)

```sh
uv run scripts/combine_boroughs.py
```

Defaults to `results/cuisine_overrides.csv`, applies the verified edits to every
per-borough frame, and rewrites the London CSVs + payload. This is the published
artefact.

# Web-search cuisine verification

An optional enrichment pass over venues whose FSQ cuisine is ambiguous. It is
deliberately separate from the per-borough loop because it needs the **combined**
inventory and the global chain flag. Design and measured results:
[web-search cuisine verification](/methods/web-search-cuisine-verification.md).
Inventory method: [ambiguous-cuisine identification](/results/ambiguous-cuisine-identification.md).

## 1. Inventory

```sh
uv run scripts/find_ambiguous_cuisine.py \
  --venues results/london_venues.csv \
  --parquet data/fsq_places_gb.parquet \
  --out results/ambiguous_cuisine_pois.csv
```

Joins the venue CSV to the full FSQ label lists and flags
`fsq_multi_cuisine` / `fsq_late_label` / `cuisine_conflict` (plus
`fsq_backfill`). Writes `chain` as the second column so downstream steps can
exclude chains. Output: `results/ambiguous_cuisine_pois.csv` (gitignored, PII).

## 2. Priority queue

```sh
uv run scripts/analyse_cuisine_priority.py \
  --resolutions results/cuisine_web_resolutions_full.csv \
  --inventory results/ambiguous_cuisine_pois.csv \
  --venues results/london_venues.csv \
  --out results/cuisine_priority_queue.csv
```

Local, read-only analysis over already-processed rows, the inventory and the
venue inventory. Writes `results/cuisine_priority_queue.csv` (gitignored) and
prints outcome statistics + the change-risk model. The operator copies the top
slice into `results/cuisine_priority_top100.csv` / `_top300.csv` alongside the
full queue. The queue carries `fsq_place_id`, so the resolver's `--queue`
matches on FSQ id + name first, which survives street reassignments between
builds.

## 3. Resolve (web search + Jev)

A realistic resumable chunk restricted to the priority queue:

```sh
uv run scripts/resolve_cuisine_web.py \
  --provider firecrawl --fallback-provider searchapi_ddg \
  --max-fallbacks 8 --venue-format \
  --scrape-low --max-scrapes 20 \
  --exclude-chains \
  --queue results/cuisine_priority_top300.csv \
  --skip-existing --limit 100 \
  --out results/cuisine_web_resolutions_full.csv \
  --workers 3 --rpm 8 --no-scrape
```

What the flags do:

- `--provider firecrawl` primary search; `--fallback-provider searchapi_ddg`
  DuckDuckGo Light fallback when the primary judgment is weak
  (`--no-fallback` disables the cascade).
- `--max-fallbacks N` is a lock-reserved hard cap on fallback requests.
- `--venue-format` adds the separate permanence judgment
  (`fixed_premises` / `permanent_market_unit` / `temporary_stall` / `unknown`).
- `--scrape-low` scrapes only the best URL of low-confidence rows;
  `--max-scrapes` caps it. `--no-scrape` keeps the initial search snippet-only
  (do not also scrape all search results).
- `--exclude-chains` is the default; chains are dropped before selection.
- `--queue FILE` restricts to the priority queue (matches `fsq_place_id`+`name`,
  else `name`+`street`) and sorts by queue position, so `--limit` takes the
  highest-risk rows first.
- `--skip-existing` drops `(name, street)` rows already in `--out`, making
  repeated `--limit 100` runs process the next 100.
- Preview selection with `--dry-run` (no network, no cache writes).

Output: `results/cuisine_web_resolutions_full.csv` (gitignored, PII) with
per-venue cuisine judgment, recommendation (`confirm` / `change` / `backfill` /
`no_evidence`), provider provenance and the `web_*` review fields.

## 4. Export the edits and review queue

```sh
uv run scripts/export_cuisine_review.py \
  --in results/cuisine_web_resolutions_full.csv \
  --changes results/cuisine_changes.csv \
  --review results/cuisine_review_queue.csv
```

Writes `results/cuisine_changes.csv` (the `change` + `backfill` rows an operator
may apply) and `results/cuisine_review_queue.csv` (`needs_review=true` rows).
Both carry venue PII and are gitignored.

## 5. Canonical overrides

`results/cuisine_overrides.csv` is the **committed, PII-minimal** edit set,
rebuilt by `uv run scripts/build_cuisine_overrides.py`. The script joins
`cuisine_changes.csv` to `results/ambiguous_cuisine_pois.csv` on
`(name, street)` to recover `fsq_place_id`, drops addresses/postcodes/streets,
and removes identical rows while keeping the export order. Re-run on the old
199-row export, it reproduces the original hand-built 198-row file byte for
byte, so a refresh diff shows only the new edits. Columns:

`fsq_place_id,name,borough_tag,current_family,current_specific,new_family,new_specific,new_family_conf,new_specific_conf,needs_review,provider_used`

This file — not the gitignored export — is the source of truth for a fresh
clone.

## 6. Combine (pass 2)

```sh
uv run scripts/combine_boroughs.py
```

`--cuisine-edits` defaults to `results/cuisine_overrides.csv` (falling back to
`results/cuisine_changes.csv` only if the overrides are absent),
`--no-cuisine-edits` reproduces the pre-edit data, and
`--cuisine-edits-skip-review` applies only `needs_review=false` edits. Applied
rows are written to `results/cuisine_edits_applied.csv` (gitignored) for audit.

# Data contracts and key fields

| key / field | contract |
|---|---|
| `fsq_place_id` + `name` | primary match key for overrides (names casefolded/trimmed); `fsq_place_id` also edits every duplicate venue record sharing that id |
| `name` + `borough_tag` (+ `street` when present) | fallback override match; the overrides omit `street`, so this degrades to name + borough |
| `street_id` | spatial street entity key (never join/aggregate on display `name`/`label`); see [street assignment](/methods/street-assignment.md) |
| `current_family` / `current_specific` → `new_family` / `new_specific` | the edit; applied only when the row's current pair matches (`change`) or is blank (`backfill`) |
| `needs_review` | low-confidence flag copied from the resolver; `--cuisine-edits-skip-review` filters on it |
| `web_prev_family`, `web_prev_specific` | the pre-edit cuisine pair, recorded on apply |
| `web_conf`, `web_needs_review`, `web_src` | max(new confidences), review flag, and provider (`firecrawl` / `searchapi_ddg`) |
| `cuisine_source="web"` | marks a row whose cuisine came from the verified edit set |
| `chain` | truthy (`true`/`1`/`yes`) for chain venues; never edited by the override pass and excluded from the web pass by default |

Safe-apply rules: a row already equal to `new_*` is `already` (idempotent); a
row whose current pair differs from both `current_*` and `new_*` is `stale` and
left untouched, so an upstream reclassification is never silently overwritten.

# Environment and caches

All steps read `.env` from the repo root (`load_env` in
`confirm_matches_jev.py`, reused by `resolve_cuisine_web.py`), so `uv run …`
commands need no extra exports.

| variable | used by |
|---|---|
| `FSQ_ACCESS_TOKEN` | FSQ OS Places parquet/API (`merge_fsq.py`, `find_ambiguous_cuisine.py`) |
| `TYPESAFE_API_KEY` | every Jev call (`confirm_matches_jev.py`, `resolve_review.py`, `resolve_cuisine_web.py`) |
| `FIRECRAWL_API_KEY` | `resolve_cuisine_web.py` when the primary provider is `firecrawl` (default) |
| `SEARCHAPI_API_KEY` | `resolve_cuisine_web.py` when `searchapi_ddg` is used as primary or fallback |

Caches (all under the gitignored `data/`):

- `data/firecrawl_cache.json` — search results. The SearchApi fallback writes
  here too, under a provider-scoped key (`provider: searchapi_ddg`), so there is
  **no separate `searchapi_cache.json`** (a legacy file may linger).
- `data/firecrawl_scrape_cache.json` — targeted page scrapes, keyed by URL.
- `data/jev_cuisine_cache.json` — cuisine/venue-format judgments.
- `data/jev_match_cache_{tag}.json`, `data/jev_review_cache_{tag}.json` —
  per-borough Jev match/review caches (keep them per-tag so parallel borough
  runs do not clobber each other).

# Cost and rate notes

- **Firecrawl search** — ~2 credits per search (up to 10 results); free tier
  ~10 req/min, 2 concurrent. `--rpm` (default 8) throttles it.
- **Firecrawl scrape** — ~1 credit per successfully scraped URL (0 on a cache
  hit); `--scrape-low` pays for at most `--max-scrapes` pages per run, only on
  low-confidence rows.
- **SearchApi DuckDuckGo Light** — ~1 credit per request (no scrape step).
- **Jev** — one cheap batched call per venue (cuisine) plus one more with
  `--venue-format`.

A full 1,771-venue pass is ~3,542 Firecrawl search credits or ~1,771 SearchApi
credits, plus Jev and scrape credits. The priority queue's measured operating
points (from the processed A–H slice) were: top 50 ≈31 actionable venues
caught (1.92× lift), top 100 ≈44 (1.35×), top 200 ≈91 (1.38×), top 300 ≈128
(~44.5% of the expected actionable pool, 1.31×); 50–100 for credit-tight runs,
~300 for best bulk value. The targeted-scrape-on-low-confidence design keeps
retrieval cheap: snippets first, only the weak tail gets a page fetch.

# Committed vs gitignored (PII and licence)

**Committed** (safe to publish / needed for a fresh clone):

- `results/cuisine_overrides.csv` — PII-minimal overrides (ids, names, borough,
  cuisine labels, confidences; **no addresses/postcodes/streets**).
- `results/london_streets.csv` — aggregated street statistics.
- `webapp/static/data/*.json` — the derived, aggregated payload.

**Gitignored** (venue PII or re-fetchable raw data):

- `results/london_venues.csv`, `results/{tag}_venues*.csv`,
  `results/{tag}_jev_matches.csv`, `results/{tag}_review_resolutions.csv`.
- `results/ambiguous_cuisine_pois.csv`, `results/cuisine_web_resolutions*.csv`,
  `results/cuisine_changes.csv`, `results/cuisine_review_queue.csv`,
  `results/cuisine_priority_*.csv`, `results/cuisine_edits_applied.csv`.
- All of `data/` (OSM/FHRS/FSQ downloads and caches).

The committed overrides deliberately carry no addresses; the full changes
export (with addresses) stays local. See
[licensing and privacy](/methods/licensing-and-privacy.md).

# Go deeper

- [Web-search cuisine verification](/methods/web-search-cuisine-verification.md) — provider cascade, dedup, targeted scrape, venues/permanence, measured chunks.
- [Ambiguous cuisine identification](/results/ambiguous-cuisine-identification.md) — flags, counts and taxonomy behind the inventory.
- [Verified cuisine edits in the pipeline](/results/cuisine-edits-pipeline.md) — matching keys, safe-apply/stale behaviour, provenance and the 205-row result.
- [Jev match confirmation](/methods/jev-match-confirmation.md) — the earlier Jev pass that confirms FSQ matches.
- [Street assignment](/methods/street-assignment.md) — spatial street entities, longest-phrase matching, 1 km cap.
- [London five boroughs](/results/london-five-boroughs.md) — the combined dataset, rankings and length normalisation.

[^fetch-osm]: `scripts/fetch_osm.py`
[^fetch-fhrs]: `scripts/fetch_fhrs.py`
[^analyze]: `scripts/analyze.py`
[^confirm]: `scripts/confirm_matches_jev.py`
[^merge-fsq]: `scripts/merge_fsq.py`
[^resolve-review]: `scripts/resolve_review.py`
[^export-viz]: `scripts/export_viz.py`
[^combine]: `scripts/combine_boroughs.py`
[^find-ambiguous]: `scripts/find_ambiguous_cuisine.py`
[^priority]: `scripts/analyse_cuisine_priority.py`
[^resolve-cuisine]: `scripts/resolve_cuisine_web.py`
[^export-review]: `scripts/export_cuisine_review.py`
