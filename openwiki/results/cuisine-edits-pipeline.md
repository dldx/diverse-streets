---
type: Result
title: Verified web cuisine edits applied in the combined pipeline
description: Applying the verified web-search cuisine changes/backfills to every per-borough frame inside combine_boroughs.py from the committed PII-minimal results/cuisine_overrides.csv (falling back to the gitignored export) so the combined venue CSV, street stats and split webapp payload all inherit the corrections, with provenance columns and an audit export.
tags: [results, cuisine, pipeline, web-search, provenance, combine, payload]
status: stable
generated: { by: coding-agent/pi, at: 2026-12-02T19:00:00Z }
stale_after: 2027-12-02T00:00:00Z
sources:
  - id: combine-boroughs
    resource: /scripts/combine_boroughs.py
    title: combine_boroughs.py — per-borough merge, global chain flags and combined payload
  - id: method
    resource: /methods/web-search-cuisine-verification.md
    title: Web-search cuisine verification (the export that produces the edit set)
  - id: overrides
    resource: /results/cuisine_overrides.csv
    title: Committed PII-minimal cuisine overrides — 345 deduped rows with fsq_place_id (198 until 2026-12-13)
  - id: builder
    resource: /scripts/build_cuisine_overrides.py
    title: build_cuisine_overrides.py — changes ⨝ inventory → PII-minimal overrides
  - id: changes
    resource: /results/cuisine_changes.csv
    title: Verified cuisine edit export (gitignored, venue PII) — 199 rows, the source of the overrides
---

# Scope

`results/cuisine_changes.csv` is the operator-facing output of the
[web-search cuisine verification](/methods/web-search-cuisine-verification.md):
**199 edits** (192 `change`, 7 `backfill`), 61 of them flagged
`needs_review=true`. That export carries addresses/postcodes/streets, so it is
gitignored; the committed `results/cuisine_overrides.csv` is a PII-minimal
projection built by joining it to `results/ambiguous_cuisine_pois.csv` to
recover `fsq_place_id`. The projection keeps only
`fsq_place_id,name,borough_tag,current_family,current_specific,new_family,new_specific,new_family_conf,new_specific_conf,needs_review,provider_used`,
dropping addresses/postcodes/street; identical rows are deduped. A five-borough
run produced **198 unique rows** (0 unmatched joins; every edit matched an
inventory row, 6 of them through duplicate inventory rows that share one
`fsq_place_id`).

Until now the edits were an audit artefact only — the combined pipeline kept
rebuilding the payload from the raw per-borough inventories.
`scripts/combine_boroughs.py` now applies them automatically to every
per-borough frame *before* concatenation, so the union, global chain flags,
per-street stats, `statsByBorough`, `results/london_venues.csv`,
`results/london_streets.csv` and the split webapp payload all see the same
corrected cuisine labels.

# How the edits are applied

`apply_cuisine_edits(df, edits)` (in `combine_boroughs.py`):

1. **Adds provenance columns** if missing: `web_prev_family`,
   `web_prev_specific`, `web_conf`, `web_needs_review`, `web_src`.
2. **Matches each edit to rows** by `(fsq_place_id, name.casefold())` first
   (active for the committed overrides; this also matches every duplicate
   venue record that shares the FSQ id); then by
   `(name.casefold(), borough_tag)`, narrowing to `street` when both the edit
   and the venue carry a non-empty street. The overrides file has no `street`
   column, so that path degrades to name + borough — fine, since the FSQ path
   normally wins. Names are trimmed/casefolded and NaN-like values normalised
   to the empty string. With the old full export, if the narrow street match
   found nothing the matcher fell back to name + borough, recovering the 11
   venues whose assigned `street` is a shortened fragment (e.g. edit
   `Whitechapel High Street`, venue `High Street`).
3. **Applies only when safe**:
   - `change`: the row's current `(family, specific)` must equal the edit's
     `current_*`, then `family`/`specific` become `new_*`.
   - `backfill`: the row's current family **and** specific must both be blank.
     The overrides schema drops the explicit `recommendation` column, so a
     missing recommendation is inferred: blank recorded `current_*` means
     `backfill`, anything else means `change`.
   - A row already equal to `new_*` counts as `already` (idempotent when the
     function is re-applied to an edited frame).
   - Any other current value counts as `stale` and is left untouched, so an
     upstream re-classification is never silently overwritten.
4. **Records provenance on apply**: `web_prev_family`/`web_prev_specific` hold
   the original pair, `cuisine_source="web"`,
   `web_conf=max(new_family_conf, new_specific_conf)`,
   `web_needs_review=needs_review`, `web_src=provider_used` (e.g.
   `firecrawl`, `searchapi_ddg`).
5. **Never edits chain rows**: `main()` pre-flags chains on the undeduped
   union and copies that mask onto each frame before applying edits, so a venue
   that only looks like a chain when all boroughs are combined is still
   protected. The real union flags are recomputed after dedupe as before. Any
   attempted chain hit is counted as `chain_skipped` and printed as a warning.

The summary dict counts rows, not distinct edits: `applied`,
`backfill_applied`, `already`, `stale`, `unmatched_edits`,
`applied_needs_review`, `chain_skipped`. `main()` prints each frame's summary
plus per-borough sums (a venue duplicated across borough frames can be counted
more than once) and the `cuisine_source == "web"` row count.

## CLI

```
uv run scripts/combine_boroughs.py \
  [--cuisine-edits FILE] \
  [--no-cuisine-edits] [--cuisine-edits-skip-review] \
  [--cuisine-audit-out results/cuisine_edits_applied.csv]
```

- With no `--cuisine-edits`, the default prefers the committed
  `results/cuisine_overrides.csv` and falls back to
  `results/cuisine_changes.csv` only when the overrides file is absent.
- `--cuisine-edits FILE` forces a specific edit set (e.g. the full export).
- `--no-cuisine-edits` reproduces the pre-edit data.
- `--cuisine-edits-skip-review` drops `needs_review == true` edits.
- A missing edit file prints a warning and continues without edits.
- The audit CSV (name, borough_tag, street, fsq_place_id, prev/new family and
  specific, web_conf, web_needs_review, web_src) is written for the applied
  rows and is **gitignored** like the edit export (venue PII).

# Measured run (five boroughs, 2026-12-02)

Per-borough frame summaries (row-level; `unmatched_edits` is mostly the other
boroughs' edits):

Run with the **198-row committed overrides file** (the source of truth for a
fresh clone):

| frame | applied | backfill | already | stale | unmatched | applied needs_review | chain skipped |
|---|---:|---:|---:|---:|---:|---:|---:|
| camden | 45 | 3 | 2 | 3 | 151 | 13 | 0 |
| hackney | 42 | 2 | 0 | 0 | 155 | 12 | 0 |
| haringey | 23 | 1 | 1 | 1 | 175 | 10 | 0 |
| islington | 45 | 1 | 0 | 1 | 155 | 22 | 0 |
| tower_hamlets | 43 | 0 | 1 | 1 | 156 | 10 | 0 |
| **per-frame sums** | **198** | **7** | **4** | **6** | **792** | **67** | **0** |

- **205 union rows with `cuisine_source="web"`**, from **198 change
  applications + 7 backfill applications**. The committed overrides hold 191
  `change` + 7 `backfill` = 198 unique rows (one duplicate `Bentore` row was
  deduped); duplicate venue records sharing an FSQ id make the change
  applications exceed 191. This is **+2 vs the old street-matched run's 203**:
  the overrides carry `fsq_place_id`, so the FSQ match edits *every* duplicate
  venue record sharing that id, including the two whose assigned street
  differs (`Arabesque` on Chester Road, `Gaia Bistro` on Hackney Road). Both
  are the same physical venue, so editing both is consistent.
- **No true unmatched edits.** `792 = 4 × 198`: every override matched exactly
  one borough frame, so each edit matched at least one venue row.
- Duplicate venue records sharing an FSQ id also explain the `already` and
  extra `stale` counts: once the first duplicate is changed, the next visit
  sees the new pair (`already`), or a duplicate whose current pair differs
  (`stale`).
- **7 applied rows are backfills** with `web_prev_family`/`web_prev_specific`
  blank, as expected.
- `chain_skipped = 0`: none of the edits targets a chain venue.

Spot-checks in `results/london_venues.csv`:

| name | borough / street | prev | new | web_conf | web_src |
|---|---|---|---|---:|---|
| 081 Pizzeria Napoletana | hackney / Great Eastern Street | italian / italian | italian / pizza | 0.99 | firecrawl |
| 215 Hackney | hackney / Stoke Newington High Street | cafe_dessert / coffee | turkish_middle_eastern / middle eastern | 0.96 | firecrawl |
| Abla | hackney / Kingsland High Street | turkish_middle_eastern / kebab | turkish_middle_eastern / turkish | 0.96 | searchapi_ddg |
| Abokado | tower_hamlets / Alie Street | east_asian / japanese | east_asian / sushi | 0.99 | firecrawl |

The same labels appear in `webapp/static/data/london.json` (`streets[id].sample`)
and `webapp/static/data/borough_<tag>.json` (`venuesByStreet`); both carry
`cuisine_source: "web"` and the new family/specific. The freshly regenerated
payload was checked for 081 Pizzeria Napoletana (hackney), 215 Hackney
(hackney), Frida (camden, mexican) and Hainan House (islington, chinese): all
four appear with `cuisine_source: "web"`.

## Pipeline output after the edits

- venues: **8,971 → 8,959** after cross-borough dedupe; **205 web rows**.
- **6,488** street entities, **551** with stats, **206 rankable**; 22,454
  ribbons; 6,507 per-borough line entries / 22,509 segments; 1,242
  `venuesByStreet` keys / 7,565 independents.
- payload: **11.07 MB** total at tolerance 7e-5/dp5 (`london.json` 1.64 MB +
  borough files 2.18/1.80/1.57/1.48/2.39 MB).
- New raw top: **Stoke Newington High Street 0.875 (27)** (215 Hackney's move
  from cafe to Turkish/Middle Eastern changes the mix), Tottenham Lane 0.868,
  Holloway Road 0.866. Length-adjusted and density tops are unchanged (East
  Bay Lane, Exmouth Market, Goodge Street).
- `bun run check` 0 errors (2 pre-existing a11y warnings) and `bun run build`
  passes.

# Refresh with the browser_ddg top-300 batch (24 authorities, 2026-12-13)

The [top-300 browser_ddg batch](/methods/web-search-cuisine-verification.md)
took the export to 346 edits. `uv run scripts/build_cuisine_overrides.py`, the
new scripted form of the projection above, rebuilt the overrides at **345
rows**.[^builder] On the old 199-row export it reproduces the 198-row file byte
for byte, so the git diff is 147 added lines (all `provider_used=browser_ddg`,
35 `needs_review=true`).

Pass-2 `combine_boroughs.py` over the 24-authority build:

| borough | applied | backfill | already | stale | chain_skipped |
|---|---|---|---|---|---|
| camden | 81 | 3 | 2 | 6 | 11 |
| hackney | 65 | 2 | 0 | 0 | 5 |
| haringey | 30 | 1 | 1 | 1 | 6 |
| islington | 65 | 1 | 0 | 0 | 12 |
| tower_hamlets | 61 | 0 | 1 | 1 | 11 |
| **per-frame sums** | **302** | **7** | **4** | **8** | **45** |

- **309 union venues** now carry `cuisine_source="web"`, up from 182 in the
  previous 24-authority payload (the five-borough payload had 205). 92 of the
  applied per-frame edits are `needs_review=true`. The 19 Zone-3 frames match
  nothing, because every override comes from the five-borough inventory.
- **45 `chain_skipped`:** the edits were chosen when the five-borough chain
  flags applied, but the 24-authority build flags brands globally, so more of
  the targeted venues now count as chains. These edits are safely ignored.
  **8 `stale`:** the venue's current label no longer equals the recorded
  `current_*`, so it is left untouched.
- **Street impact:** raw Simpson changed on **41** of 2,038 streets with
  stats; 692 rankable both before and after. Largest raw-rank risers:
  Commercial Street 264 → 178 (0.814 → 0.831), Charlotte Street 139 → 73,
  Chalk Farm Road 157 → 100. Largest fallers: Gloucester Avenue 511 → 638
  (0.722 → 0.611), Wentworth Street 433 → 582, Belsize Lane 165 → 286. The
  raw-Simpson top 20 is unchanged (led by Zone-3 streets, e.g. High Road
  Leytonstone 0.893). Rarity-weighted (fine) leader Chalk Farm Road 22.34
  (was 21.4).
- Payload diff: `london.json` and the five original `borough_<tag>.json`
  files; `overview.json` and `streets.pmtiles` are byte-unchanged.

# Refresh with the high-risk 24-authority tier (2026-12-13)

Overrides 345 → **562** rows (+217 from the 311-venue `high` tier of the
24-authority queue). The export now carries `fsq_place_id`, which the builder
prefers over the name+street inventory join.[^builder] Pass-2
`combine_boroughs.py`:

- Per-frame sums: applied 524, backfill 7, already 7, stale 9, chain_skipped
  45, applied needs_review 158. **All 24 frames now receive edits**:
  Westminster 33, Lambeth 16, Waltham Forest 16, Southwark 15, …; the original
  five got 30–88 each.
- **530 union venues** carry `cuisine_source="web"` (was 309).
- Raw Simpson changed on **92** streets; 692 rankable before and after.
  **New raw-Simpson #1: High Road (NW10)** 0.891 (30 venues). High Road
  Leytonstone fell 0.893 → 0.888 (now #3, behind Clapham High Street 0.888).
  Top-20 churn: The Vale (#3 entity) and Bethnal Green Road entered;
  Knight's Hill and Eltham High Street left.
- Largest raw-rank moves: risers Surrey Street (#2 entity) 137 → 33
  (0.840 → 0.864) and White Post Lane 189 → 90; fallers Balham Hill
  161 → 356 (0.833 → 0.778) and New Broadway 219 → 462.
- Rarity-weighted (fine) leader is still Chalk Farm Road, now 22.92.
- Payload diff: `london.json` + 22 borough files; `overview.json` and
  `streets.pmtiles` unchanged.

# Refresh with the Zone-3 per-borough quota (2026-12-13)

Overrides 562 → **818** (+256 from the 570-row top-30-per-authority Zone-3
batch). Pass-2 `combine_boroughs.py`:

- Per-frame sums: applied 775, backfill 14, already 8, stale 12, chain_skipped
  47, applied needs_review 227.
- **787 union venues** carry `cuisine_source="web"` (was 530).
- Raw Simpson changed on **76** streets; 692 rankable before and after.
  **New raw-Simpson #1: South End (CR0)** 0.893 (22 venues), then Clapham High
  Street 0.892 and High Road (NW10) 0.891. Top-20 churn: Sydenham Road (#2
  entity) and London Road (#1 entity) entered; The Vale (#3) and Bethnal Green
  Road left.
- Rarity-weighted (fine): Chalk Farm Road 22.88, then Portobello Road 21.68.
- Payload diff: `london.json` + 19 borough files.

# Refresh with medium-tier chunks 1–4 (2026-12-13)

Overrides 818 → **1,142** (+324). Pass-2 `combine_boroughs.py`:

- Per-frame sums: applied 1,086, backfill 33, already 13, stale 15,
  chain_skipped 47, applied needs_review 309.
- **1,117 union venues** carry `cuisine_source="web"` (was 787).
- Raw Simpson changed on **85** streets; 692 rankable (2,039 with stats, +1
  from a backfill). South End (CR0) 0.893 stays #1, then High Road (NW10)
  0.891. Top-20 churn: Tooting High Street and Stoke Newington High Street
  entered; Barking Road (#2 entity) and Brixton Hill left.
- Rarity-weighted (fine): Chalk Farm Road 23.26, then Upper Street 21.78.
- Payload diff: `london.json` + 23 borough files.

# Refresh with medium-tier chunks 5–7 (2026-12-13)

Overrides 1,142 → **1,384** (+242). Pass-2 `combine_boroughs.py`:

- Per-frame sums: applied 1,334, backfill 34, already 15, stale 18,
  chain_skipped 51, applied needs_review 387.
- **1,366 union venues** carry `cuisine_source="web"` (was 1,117).
- Raw Simpson changed on **67** streets; 692 rankable (2,040 with stats).
  South End (CR0) 0.893 still #1. Top-20 churn: Atlantic Road and High
  Street (#27 entity) entered; Station Road (#28) and Westow Hill left.
- **Rarity-weighted leaders changed.** Fine lens: Upper Street 21.76 now
  leads Chalk Farm Road 21.58 and Portobello Road 21.41. Family lens: Stoney
  Street 10.48 now leads Totterdown Street 10.43.
- Payload diff: `london.json` + 24 borough files.

# Refresh with low-tier chunks 8–9 (2026-12-14)

Overrides 1,384 → **1,503** (+119). Pass-2 `combine_boroughs.py`:

- Per-frame sums: applied 1,429, backfill 59, already 15, stale 18,
  chain_skipped 51, applied needs_review 417.
- **1,486 union venues** carry `cuisine_source="web"` (was 1,366).
- Raw Simpson changed on **39** streets; 692 rankable (2,045 with stats, +5
  from backfills). South End (CR0) 0.893 still #1. High Road Leytonstone
  rose to 0.891 (55 venues), level with High Road (NW10). Top-20 churn:
  Westow Hill and Barking Road (#2 entity) re-entered; Brewer Street and
  Camberwell Church Street left.
- Rarity-weighted (fine): Portobello Road 21.761 and Upper Street 21.747
  are now effectively tied for #1. Family lens: Stoney Street 10.46.
- Payload diff: `london.json` + 24 borough files.

# Final refresh: whole 24-authority queue applied (2026-12-14)

Overrides 1,503 → **1,765** (+262 from low-tier chunks 10–13). Pass-2
`combine_boroughs.py`:

- Per-frame sums: applied 1,621, backfill 137, already 15, stale 18,
  chain_skipped 51, applied needs_review 480.
- **1,756 union venues** carry `cuisine_source="web"`.
- 694 rankable streets (+2 from backfills); 2,052 with stats.
- **Against the no-edits baseline** (`data/london_streets_noedits.csv`):
  raw Simpson changed on **409** streets, and 13 of the top 20 survive.
  - Largest gains: Vivian Avenue (#2 entity) +0.167, Lisson Grove +0.157,
    Cromwell Road (#8) +0.138.
  - Largest drops: Camden Passage −0.208, Whitechapel High Street −0.204,
    London Wall −0.156. These were inflated by venues mislabelled as
    distinct cuisines (mostly cafés filed under `other/sandwich` or
    `other/international`).
- Leaders:

  | metric | #1 | then |
  |---|---|---|
  | raw Simpson | South End (CR0) 0.893 (22) | High Road Leytonstone 0.891 (55), High Road (NW10) 0.891 (30) |
  | length-adjusted | Stoney Street 1.202 | Westow Hill 1.197, George Street (CR0) 1.195 |
  | kinds/100 m | George Street (CR0) 3.943 | Surrey Street (CR0) 3.806, Exmouth Market 3.684 |
  | rarity (fine) | Upper Street 22.68 (65) | Portobello Road 21.71, Chalk Farm Road 21.58 |
  | rarity (family) | Totterdown Street 10.438 (8) | Stoney Street 10.436, Wilton Road (SW1V) 10.13 |

- Payload diff: `london.json`, 24 borough files, `overview.json` and
  `streets.pmtiles` (the rankable set grew by 2).

# Caveats

- The full edit export (`results/cuisine_changes.csv`), the ambiguous-venue
  inventory and the audit CSV are **not committed**: they contain venue PII
  and are listed in `.gitignore`. The PII-minimal
  `results/cuisine_overrides.csv` **is committed** so a fresh clone reproduces
  the edits; only derived cuisine labels + FSQ ids/names travel with it. The
  aggregated payload remains the only other published artefact.
- A full re-run always starts from the raw per-borough CSVs, so `already` is 0
  in normal pipeline runs; it only rises if the function is applied to an
  already-edited frame. `stale` is a safe no-op — re-export
  `results/cuisine_changes.csv` from the latest resolutions when upstream
  cuisine labels change.
- Matching is FSQ-id based first (the overrides carry `fsq_place_id`), then
  name+borough; a rename between export and re-run surfaces as `unmatched`
  rather than silently editing the wrong venue.
- Cross-borough duplicate venues are applied once per frame before dedupe, so
  per-frame sums can exceed the union count; the union `cuisine_source="web"`
  count is the authoritative total.
[^builder]: `scripts/build_cuisine_overrides.py`.
