# /// script
# requires-python = ">=3.10"
# dependencies = ["duckdb"]
# ///
"""Find venues whose FSQ cuisine categorisation is ambiguous.

The motivating case is "Punk Cake", whose FSQ record carries two labels:

    Dining and Drinking > Cafe, Coffee, and Tea House
    Dining and Drinking > Restaurant > French Restaurant

`fsq_cuisine()` only recognises the *second* label (the cafe leaf is absent from
FSQ_TO_CUISINE), so it returns "french" while the venue row still displays
"fsq_category = Cafe, Coffee, and Tea House". That split between the displayed
category and the derived cuisine is the ambiguity this script inventories.

It joins the final venue CSV to the FSQ parquet by `fsq_place_id` (a duckdb
join, not a huge IN-list), inspects ALL `fsq_category_labels` for each matched
venue, and writes every flagged row to a review CSV.

Run:
  uv run scripts/find_ambiguous_cuisine.py
  uv run scripts/find_ambiguous_cuisine.py \\
      --venues results/london_venues.csv \\
      --parquet data/fsq_places_gb.parquet \\
      --out results/ambiguous_cuisine_pois.csv
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).parent))
from merge_fsq import FSQ_TO_CUISINE, fsq_cuisine  # noqa: E402


FLAG_ORDER = [
    "fsq_multi_cuisine",
    "fsq_late_label",
    "cuisine_conflict",
    "fsq_backfill",
]

OUT_COLUMNS = [
    "name",
    "chain",
    "address",
    "postcode",
    "lat",
    "lon",
    "borough_tag",
    "street",
    "current_family",
    "current_specific",
    "cuisine_source",
    "fsq_place_id",
    "fsq_name",
    "fsq_category_first",
    "all_labels",
    "recognized_labels",
    "used_cuisine",
    "ambiguity_flags",
    "primary_ambiguous",
]


def _sql_str(path: str) -> str:
    """Single-quote a filesystem path for inline use in a duckdb statement."""
    return "'" + str(path).replace("'", "''") + "'"


def is_chain(value) -> bool:
    """Robustly parse the venue CSV ``chain`` flag.

    The combined bundle writes ``True``/``False``; treat ``true``/``1``/``yes``
    (case-insensitive, trimmed) as truthy and anything else as false.
    """
    return str(value or "").strip().lower() in {"true", "1", "yes"}


def load_venues(venues_path: str, parquet_path: str) -> list[dict]:
    """Join every venue row to its full FSQ label list.

    Returns dicts with every CSV column plus `fsq_labels` (list[str] or None).
    """
    con = duckdb.connect()
    try:
        rows = con.execute(
            f"""
            SELECT v.*, p.fsq_category_labels AS fsq_labels
            FROM read_csv({_sql_str(venues_path)}, header = true, all_varchar = true) AS v
            LEFT JOIN {_sql_str(parquet_path)} AS p USING (fsq_place_id)
            """
        ).fetchall()
        columns = [d[0] for d in con.description]
    finally:
        con.close()
    return [dict(zip(columns, row)) for row in rows]


def analyse(venue: dict) -> dict:
    """Compute the ambiguity flags and the review-CSV row for one venue."""
    labels = venue.get("fsq_labels") or []
    labels = [str(x) for x in labels]

    # (label index, family, specific) for every recognised leaf, in order.
    recognised: list[tuple[int, str, str]] = []
    for idx, label in enumerate(labels):
        leaf = label.split(" > ")[-1].strip().lower()
        if leaf in FSQ_TO_CUISINE:
            family, specific = FSQ_TO_CUISINE[leaf]
            recognised.append((idx, family, specific))

    used = fsq_cuisine(labels)  # first recognised leaf, or None
    distinct = {(family, specific) for _, family, specific in recognised}

    # Punk Cake pattern: an unrecognised/venue-type label precedes the cuisine.
    late_label = bool(recognised) and recognised[0][0] > 0

    multi_cuisine = len(distinct) >= 2

    current = (venue.get("family") or "", venue.get("specific") or "")
    source = (venue.get("cuisine_source") or "").strip()
    current_nonempty = bool(current[0].strip() or current[1].strip())
    # True disagreement: an existing cuisine differs from the FSQ-derived one.
    cuisine_conflict = (
        current_nonempty and used is not None and tuple(used) != current
    )
    # Backfill candidate: no current cuisine, FSQ recognised one. Not ambiguous.
    fsq_backfill = (not current_nonempty) and used is not None

    flags = {
        "fsq_multi_cuisine": multi_cuisine,
        "fsq_late_label": late_label,
        "cuisine_conflict": cuisine_conflict,
        "fsq_backfill": fsq_backfill,
    }
    primary_ambiguous = (
        multi_cuisine or late_label or cuisine_conflict
    )
    active = [name for name in FLAG_ORDER if flags[name]]

    return {
        "name": venue.get("name") or "",
        "chain": is_chain(venue.get("chain")),
        "address": venue.get("address") or "",
        "postcode": venue.get("postcode") or "",
        "lat": venue.get("lat") or "",
        "lon": venue.get("lon") or "",
        "borough_tag": venue.get("borough_tag") or "",
        "street": venue.get("street") or "",
        "current_family": current[0],
        "current_specific": current[1],
        "cuisine_source": source,
        "fsq_place_id": venue.get("fsq_place_id") or "",
        "fsq_name": venue.get("fsq_name") or "",
        "fsq_category_first": venue.get("fsq_category") or "",
        "all_labels": " | ".join(labels),
        "recognized_labels": " | ".join(
            f"{family}/{specific}" for _, family, specific in recognised
        ),
        "used_cuisine": f"{used[0]}/{used[1]}" if used else "",
        "ambiguity_flags": ";".join(active),
        "primary_ambiguous": primary_ambiguous,
        "_ambig_count": len(active),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--venues", default="results/london_venues.csv")
    ap.add_argument("--parquet", default="data/fsq_places_gb.parquet")
    ap.add_argument("--out", default="results/ambiguous_cuisine_pois.csv")
    args = ap.parse_args()

    venues = load_venues(args.venues, args.parquet)

    with_fsq_id = [v for v in venues if (v.get("fsq_place_id") or "").strip()]
    matched = [v for v in with_fsq_id if v.get("fsq_labels") is not None]
    missing_from_parquet = len(with_fsq_id) - len(matched)

    analysed = [analyse(v) for v in with_fsq_id]
    flagged = [r for r in analysed if r["_ambig_count"] > 0]
    flagged.sort(key=lambda r: (-r["_ambig_count"], r["name"].lower()))

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=OUT_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(flagged)

    # ---------------------------------------------------------------- summary
    print("=" * 78)
    print("Ambiguous FSQ cuisine inventory")
    print("=" * 78)
    print(f"venues CSV                : {args.venues}")
    print(f"FSQ parquet               : {args.parquet}")
    print(f"output                    : {args.out}")
    print()
    print(f"total venues in CSV       : {len(venues)}")
    print(f"with non-empty fsq_place_id: {len(with_fsq_id)}")
    print(f"  matched in parquet      : {len(matched)}")
    print(f"  missing from parquet    : {missing_from_parquet}")
    print()
    counts = {name: 0 for name in FLAG_ORDER}
    for r in analysed:
        for name in r["ambiguity_flags"].split(";"):
            if name:
                counts[name] += 1
    for name in FLAG_ORDER:
        print(f"  {name:<20}: {counts[name]}")
    print(f"  {'any flag':<20}: {len(flagged)}")
    n_primary = sum(1 for r in analysed if r["primary_ambiguous"])
    print(f"  {'primary_ambiguous':<20}: {n_primary}")
    n_chain = sum(1 for r in analysed if r["chain"])
    print(f"  {'chain=true':<20}: {n_chain}")
    n_primary_nonchain = sum(
        1 for r in analysed if r["primary_ambiguous"] and not r["chain"])
    print(f"  {'primary non-chain':<20}: {n_primary_nonchain}  (effective pool)")
    print()
    print(f"flagged output rows       : {len(flagged)}")
    print(f"  chain=true              : {sum(1 for r in flagged if r['chain'])}")
    print(f"  primary non-chain       : "
          f"{sum(1 for r in flagged if r['primary_ambiguous'] and not r['chain'])}")
    print()

    families = sorted({(v.get("family") or "").strip() for v in venues} - {""})
    specifics = sorted({(v.get("specific") or "").strip() for v in venues} - {""})
    print(f"distinct family values    : {len(families)}")
    print(f"distinct specific values  : {len(specifics)}")
    print("specific values (sorted)  :")
    for value in specifics:
        print(f"  - {value}")
    print()

    print("-" * 78)
    print("10 example flagged rows")
    print("-" * 78)
    for r in flagged[:10]:
        print(
            f"{r['name'][:32]:<32} {r['borough_tag']:<15} "
            f"{r['current_family']}/{r['current_specific']:<16} "
            f"-> {r['used_cuisine']:<28} [{r['ambiguity_flags']}]"
        )
    print()

    punk = [r for r in analysed if r["fsq_place_id"] == "694091b1b9c5366b7b781c3d"]
    if not punk:
        punk = [r for r in analysed if r["name"].strip().lower() == "punk cake"]
    print("-" * 78)
    print("Punk Cake")
    print("-" * 78)
    if punk:
        p = punk[0]
        print(f"present in output : {'yes' if p['primary_ambiguous'] else 'NO'}")
        print(f"primary_ambiguous : {p['primary_ambiguous']}")
        print(f"fsq_place_id      : {p['fsq_place_id']}")
        for col in OUT_COLUMNS:
            print(f"  {col:<18}: {p[col]}")
    else:
        print("NOT FOUND in venue CSV / parquet join")
    print()


if __name__ == "__main__":
    main()
