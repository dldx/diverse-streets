# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Export cuisine changes and the human review queue from resolved rows.

Reads ``results/cuisine_web_resolutions_full.csv`` (non-chain resolutions) and
writes two PII-bearing CSVs (both gitignored):

* ``results/cuisine_changes.csv`` — rows whose ``recommendation`` is ``change``
  or ``backfill`` (the cuisine edit an operator may apply). ``jev_cuisine_*`` is
  mapped to ``new_*`` and ``jev_best_result_url`` to ``evidence_url``.
* ``results/cuisine_review_queue.csv`` — rows with ``needs_review == true``,
  carrying the same useful columns plus the review-reason fields.

Run:
  uv run scripts/export_cuisine_review.py
  uv run scripts/export_cuisine_review.py \\
      --in results/cuisine_web_resolutions_full.csv \\
      --changes results/cuisine_changes.csv \\
      --review results/cuisine_review_queue.csv
"""

from __future__ import annotations

import argparse
import csv
from collections import Counter
from pathlib import Path


CHANGES_COLUMNS = [
    "fsq_place_id", "name", "address", "postcode", "borough_tag", "street",
    "current_family", "current_specific",
    "new_family", "new_specific", "new_family_conf", "new_specific_conf",
    "cuisine_source", "provider_used", "recommendation",
    "needs_review", "format_needs_review", "venue_format", "is_permanent",
    "evidence_url", "top_titles",
]

REVIEW_COLUMNS = [
    "name", "address", "postcode", "borough_tag", "street",
    "current_family", "current_specific",
    "new_family", "new_specific", "new_family_conf", "new_specific_conf",
    "cuisine_source", "provider_used", "recommendation",
    "needs_review", "format_needs_review", "venue_format", "venue_format_conf",
    "is_permanent", "jev_cuisine_specific_conf", "scrape_status",
    "fallback_status", "evidence_url", "top_titles",
]

# Rename the Jev answer fields to the operator-facing ``new_*`` names.
FIELD_MAP = {
    "new_family": "jev_cuisine_family",
    "new_specific": "jev_cuisine_specific",
    "new_family_conf": "jev_cuisine_family_conf",
    "new_specific_conf": "jev_cuisine_specific_conf",
    "evidence_url": "jev_best_result_url",
}

REC_ORDER = {"change": 0, "backfill": 1}


def project(row: dict, columns: list[str]) -> dict:
    """Pick ``columns`` from ``row``, resolving the ``new_*``/evidence aliases."""
    out = {}
    for col in columns:
        src = FIELD_MAP.get(col, col)
        out[col] = (row.get(src) or "").strip()
    return out


def write_csv(path: Path, columns: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--in", dest="input_csv",
                    default="results/cuisine_web_resolutions_full.csv")
    ap.add_argument("--changes", default="results/cuisine_changes.csv")
    ap.add_argument("--review", default="results/cuisine_review_queue.csv")
    args = ap.parse_args()

    rows = list(csv.DictReader(Path(args.input_csv).open(encoding="utf-8")))
    rec_counts = Counter((r.get("recommendation") or "").strip() for r in rows)

    changes = [project(r, CHANGES_COLUMNS) for r in rows
               if (r.get("recommendation") or "").strip() in REC_ORDER]
    changes.sort(key=lambda r: (REC_ORDER[r["recommendation"]],
                                (r["name"] or "").lower(), r["name"]))

    review = [project(r, REVIEW_COLUMNS) for r in rows
              if (r.get("needs_review") or "").strip().lower() == "true"]
    review.sort(key=lambda r: (REC_ORDER.get(r["recommendation"], 9),
                               (r["name"] or "").lower(), r["name"]))

    write_csv(Path(args.changes), CHANGES_COLUMNS, changes)
    write_csv(Path(args.review), REVIEW_COLUMNS, review)

    print(f"input       : {args.input_csv} ({len(rows)} rows)")
    print(f"recommendation: {dict(sorted(rec_counts.items()))}")
    print(f"changes     : {args.changes} ({len(changes)} rows; "
          f"change={sum(1 for r in changes if r['recommendation'] == 'change')}, "
          f"backfill={sum(1 for r in changes if r['recommendation'] == 'backfill')})")
    print(f"review      : {args.review} ({len(review)} rows)")

    # The review set is a different cut from the change set; report the overlap
    # with the format flag explicitly (it also fires on non-review rows).
    review_names = {(r["name"], r["street"]) for r in review}
    fmt_all = [r for r in rows
               if (r.get("format_needs_review") or "").strip().lower() == "true"]
    fmt_in_review = [r for r in fmt_all
                     if ((r.get("name") or "").strip(),
                         (r.get("street") or "").strip()) in review_names]
    print(f"format_needs_review: {len(fmt_all)} total, "
          f"{len(fmt_in_review)} inside the review queue, "
          f"{len(fmt_all) - len(fmt_in_review)} outside")

    print("\nchanges — first 5:")
    for r in changes[:5]:
        print(f"  {r['name']}: {r['current_family']}/{r['current_specific']}"
              f" -> {r['new_family']}/{r['new_specific']}"
              f"  [{r['recommendation']}]")
    print("\nreview — first 5:")
    for r in review[:5]:
        print(f"  {r['name']}: {r['current_family']}/{r['current_specific']}"
              f" -> {r['new_family']}/{r['new_specific']}"
              f"  [{r['recommendation']}, needs_review={r['needs_review']}]")


if __name__ == "__main__":
    main()
