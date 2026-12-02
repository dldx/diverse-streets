---
type: Result
title: Identifying ambiguous FSQ cuisine categorisation
description: A duckdb join over the full FSQ label lists that inventories every venue whose cuisine categorisation is ambiguous — multi-cuisine FSQ records, the late-label "Punk Cake" pattern, and genuine current-vs-FSQ conflicts (plus a separate backfill flag).
tags: [results, fsq, cuisine, taxonomy, duckdb, data-quality]
status: stable
generated: { by: coding-agent/pi, at: 2026-12-01T02:30:00Z }
stale_after: 2027-12-01T00:00:00Z
sources:
  - id: script
    resource: /scripts/find_ambiguous_cuisine.py
    title: find_ambiguous_cuisine.py — joins venue CSV to FSQ parquet and writes the review CSV
  - id: output
    resource: /results/ambiguous_cuisine_pois.csv
    title: Flagged venue rows (generated, gitignored-class data output)
  - id: merge-fsq
    resource: /scripts/merge_fsq.py
    title: merge_fsq.py — defines FSQ_TO_CUISINE and fsq_cuisine(), which this script reuses
  - id: fsq-merge
    resource: /results/fsq-merge-implementation.md
    title: FSQ merge implementation and the original cuisine mapping
---

# Scope

The final venue CSV stores only the **first** FSQ category
(`fsq_category_path` = `fsq_category_labels[0]`), while the cuisine is derived
by `fsq_cuisine()`, which skips unrecognised leaf labels and returns the first
*recognised* one.[^merge-fsq] When those two disagree the row reads
ambiguously. "Punk Cake" is the canonical case: its labels are
`Cafe, Coffee, and Tea House` followed by `French Restaurant`; the cafe leaf is
absent from `FSQ_TO_CUISINE`, so the displayed category is the cafe but the
cuisine is `european_other/french`.

`scripts/find_ambiguous_cuisine.py` inventories every such venue. It takes no
external AI calls — it is pure data identification, meant to size and scope a
later Jev cuisine-classification pass.[^script]

## Method

1. A single duckdb statement `LEFT JOIN`s `results/london_venues.csv`
   (`read_csv(..., all_varchar = true)`) to `data/fsq_places_gb.parquet`
   `USING (fsq_place_id)`, selecting the whole `fsq_category_labels` array.
   Venues with a blank `fsq_place_id` are ignored.
2. For each matched venue it walks every label, maps recognised leaves through
   `FSQ_TO_CUISINE` and records the ordered `(family, specific)` list.
3. Four boolean flags are computed (see below); `primary_ambiguous =
   fsq_multi_cuisine OR fsq_late_label OR cuisine_conflict`. `fsq_backfill` is
   reported but does **not** make a row primary-ambiguous.
4. Flagged rows are written to `results/ambiguous_cuisine_pois.csv` (sorted by
   flag count descending, then name), and a summary — per-flag counts, the
   primary-ambiguous count, ten examples, the Punk Cake row, and the distinct
   family/specific inventory — is printed.[^output]

### Flag definitions (refined 2026-12-01)

| flag | meaning |
|---|---|
| `fsq_multi_cuisine` | ≥ 2 distinct recognised `(family, specific)` pairs |
| `fsq_late_label` | the first recognised label is not FSQ label 0 (Punk Cake pattern) |
| `cuisine_conflict` | current `(family, specific)` is non-empty, FSQ-derived `used` pair is non-empty, and they differ — a true disagreement |
| `fsq_backfill` | current `(family, specific)` is blank and FSQ recognised one — a backfill candidate, not an ambiguity |

The two old flags were replaced: `fsq_later_disagrees` was definitionally
identical to `fsq_multi_cuisine`, and `osm_fsq_conflict` conflated real
disagreements with cuisine-less venues. `cuisine_conflict` now requires a
non-empty current cuisine; cuisine-less venues land in `fsq_backfill`.

## Results (five-borough run, 2026-12-01, refined flags)

- 8,959 venues; **5,722** have a non-empty `fsq_place_id`, and all 5,722 were
  found in the parquet (0 missing).
- `fsq_multi_cuisine` **960**, `fsq_late_label` **157**,
  `cuisine_conflict` **965**, `fsq_backfill` **168**.
- **1,901** venues carry at least one flag; **1,771** are
  `primary_ambiguous` (multi-cuisine, late-label or genuine conflict).
- Punk Cake still flags `fsq_late_label` and is `primary_ambiguous`.
- Taxonomy size across the whole CSV: **13** families, **108** distinct
  specifics. Families: `african_caribbean`, `british_irish`, `cafe_dessert`,
  `chicken_burgers`, `east_asian`, `european_other`, `indian_south_asian`,
  `italian`, `latin_american`, `mediterranean`, `other`, `southeast_asian`,
  `turkish_middle_eastern`.
- Every matched record has a non-empty label list and every one starts with
  `Dining and Drinking`, so "category 0 is not a food category" was not a
  source of noise in this run.

## Gotchas

- `fsq_backfill` is deliberately **not** part of `primary_ambiguous`: those
  venues have no incumbent cuisine to correct, so a web/Jev check is refining
  a fill, not resolving a conflict.
- `cuisine_conflict` compares the raw `(family, specific)` tuple. A venue with
  a family but a blank specific differs from a fully-populated FSQ pair, so it
  flags as a conflict.
- Many `cuisine_source` values are `existing` or `osm via fhrs:id`; the flag no
  longer special-cases `fsq` as a source — it is a pure pair comparison.
- Importing `merge_fsq` is safe: it has an `if __name__ == "__main__"` guard, so
  no pipeline work runs on import.

[^script]: `scripts/find_ambiguous_cuisine.py`
[^merge-fsq]: `scripts/merge_fsq.py` (`FSQ_TO_CUISINE`, `fsq_cuisine`)
[^output]: `results/ambiguous_cuisine_pois.csv`

The next step consumes this inventory: [web-search cuisine verification](/methods/web-search-cuisine-verification.md).
