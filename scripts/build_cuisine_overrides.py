# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Build the committed PII-minimal cuisine overrides from the operator export.

``results/cuisine_changes.csv`` (from ``export_cuisine_review.py``) carries
addresses, postcodes and streets, so it is gitignored. ``combine_boroughs.py``
applies ``results/cuisine_overrides.csv`` instead, which is committed. This
script derives it:

1. take each change/backfill's ``fsq_place_id`` from the export (copied from
   the resolution row, i.e. the id the venue was searched under). Only when
   it is missing (exports made before the column existed), join to
   ``results/ambiguous_cuisine_pois.csv`` on ``(name, street)`` (trimmed),
   one output row per distinct FSQ id. The export id is preferred because a
   rebuilt inventory can re-assign a venue's street (e.g. the 24-authority
   build moved two venues), which breaks the name+street join;
2. keep only ``OVERRIDE_COLUMNS`` (no address / postcode / street);
3. drop identical rows, keeping the export's order (change/backfill, then
   name), so a refresh only appends/moves the new edits in the diff.

An edit with no inventory match is kept with a blank ``fsq_place_id``;
``combine_boroughs.py`` then falls back to ``(name, borough_tag)`` matching.

Run:
  uv run scripts/build_cuisine_overrides.py
  uv run scripts/build_cuisine_overrides.py --changes results/cuisine_changes.csv \\
      --inventory results/ambiguous_cuisine_pois.csv --out results/cuisine_overrides.csv
"""

from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from pathlib import Path

OVERRIDE_COLUMNS = [
    "fsq_place_id", "name", "borough_tag", "current_family", "current_specific",
    "new_family", "new_specific", "new_family_conf", "new_specific_conf",
    "needs_review", "provider_used",
]


def key(row: dict) -> tuple[str, str]:
    return ((row.get("name") or "").strip(), (row.get("street") or "").strip())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--changes", default="results/cuisine_changes.csv")
    ap.add_argument("--inventory", default="results/ambiguous_cuisine_pois.csv")
    ap.add_argument("--out", default="results/cuisine_overrides.csv")
    args = ap.parse_args()

    fsq_ids: dict[tuple[str, str], list[str]] = defaultdict(list)
    with Path(args.inventory).open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            fsq = (row.get("fsq_place_id") or "").strip()
            if fsq and fsq not in fsq_ids[key(row)]:
                fsq_ids[key(row)].append(fsq)

    with Path(args.changes).open(newline="", encoding="utf-8") as fh:
        changes = list(csv.DictReader(fh))

    out: dict[tuple, dict] = {}
    unmatched = multi = 0
    for row in changes:
        own = (row.get("fsq_place_id") or "").strip()
        ids = [own] if own else (fsq_ids.get(key(row)) or [""])
        unmatched += ids == [""]
        multi += len(ids) > 1
        for fsq in ids:
            rec = {c: (row.get(c) or "").strip() for c in OVERRIDE_COLUMNS}
            rec["fsq_place_id"] = fsq
            out[tuple(rec[c] for c in OVERRIDE_COLUMNS)] = rec

    rows = list(out.values())  # dict keeps first-seen (export) order
    with Path(args.out).open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=OVERRIDE_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"changes   : {args.changes} ({len(changes)} rows)")
    print(f"overrides : {args.out} ({len(rows)} unique rows; "
          f"{unmatched} without an inventory match, {multi} with >1 FSQ id)")


if __name__ == "__main__":
    main()
