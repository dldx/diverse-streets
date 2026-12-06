"""Resumable, idempotent per-borough pipeline driver.

Runs the seven per-borough steps in order and skips any step whose output
already exists, so a stage can be interrupted and re-run safely. Use ``--force``
to redo everything (the final merge always re-runs because it applies review
resolutions).

Steps, outputs and commands:
  1. osm     data/osm_boundary_<tag>.json, data/osm_food_pois_<tag>.json,
             data/osm_streets_<tag>.json
  2. fhrs    data/fhrs_<tag>.json
  3. analyze results/<tag>_venues.csv, results/<tag>_streets.csv
  4. jev     results/<tag>_jev_matches.csv
  5. merge1  results/<tag>_venues_merged.csv
  6. review  results/<tag>_review_resolutions.csv
  7. merge2  (always re-run) results/<tag>_venues_merged.csv

The bbox for steps 3-7 is derived from the boundary saved by step 1, never
hand-copied. A missing boundary is a hard error outside ``--dry-run``; the dry
run prints a placeholder so the full command sequence is still visible.

Usage:
  # one borough
  uv run scripts/run_borough.py --tag westminster
  # every registered borough without a merged venues CSV
  uv run scripts/run_borough.py --all-missing
  # inspect commands without running them
  uv run scripts/run_borough.py --dry-run --tag westminster --tag southwark
  # stop after the first failure (default keeps going)
  uv run scripts/run_borough.py --tag westminster --tag southwark --fail-fast

Stage batches from the Zone 1-3 expansion plan (run 3-4 Jev jobs at a time):
  1 (pilot)            westminster, southwark
  2 (inner west/south) lambeth, wandsworth, hammersmith_and_fulham,
                       kensington_and_chelsea, city_of_london
  3 (east)             newham, waltham_forest, greenwich, lewisham
  4 (south)            merton, croydon, bromley
  5 (west/outer)       ealing, hounslow, richmond_upon_thames
  6 (north)            barnet, brent

After each stage, re-run ``uv run scripts/combine_boroughs.py`` and commit.
"""
from __future__ import annotations

import argparse
import shlex
import subprocess
from datetime import datetime
from pathlib import Path

import boroughs

DATA = Path("data")
RESULTS = Path("results")
UV = "uv"


class StepError(RuntimeError):
    """A step cannot build its command (e.g. the boundary file is missing)."""


def _ts() -> str:
    """Local ISO-8601 timestamp without a timezone suffix, second precision."""
    return datetime.now().isoformat(timespec="seconds")


def _bbox_arg(tag: str, dry_run: bool) -> str:
    """Return the bbox string, or a visible placeholder during a dry run."""
    value = boroughs.bbox_str(tag)
    if value is not None:
        return value
    if dry_run:
        return f"<bbox: run osm for {tag} first>"
    raise StepError(
        f"no bbox for {tag!r}: step 'osm' must produce "
        f"data/osm_boundary_{tag}.json first")


def _steps(tag: str, args: argparse.Namespace, dry_run: bool) -> list[tuple]:
    """Build ``(name, outputs, command_factory)`` tuples for one tag.

    ``outputs`` is None for steps that always run. ``command_factory`` may
    raise :class:`StepError` if a prerequisite is missing.
    """
    boundary = boroughs.boundary_name(tag)
    authority = boroughs.fhrs_id(tag)

    def osm_cmd() -> list[str]:
        return [UV, "run", "scripts/fetch_osm.py", "--tag", tag,
                "--boundary", boundary]

    def fhrs_cmd() -> list[str]:
        return [UV, "run", "scripts/fetch_fhrs.py", "--authority",
                str(authority), "--tag", tag]

    def analyze_cmd() -> list[str]:
        return [UV, "run", "scripts/analyze.py", "--tag", tag,
                "--bbox", _bbox_arg(tag, dry_run)]

    def jev_cmd() -> list[str]:
        return [UV, "run", "scripts/confirm_matches_jev.py", "--tag", tag,
                "--bbox", _bbox_arg(tag, dry_run),
                "--bands", args.bands,
                "--audit-sample", str(args.audit_sample),
                "--cache", f"data/jev_match_cache_{tag}.json",
                "--workers", str(args.workers)]

    def merge_cmd() -> list[str]:
        return [UV, "run", "scripts/merge_fsq.py", "--tag", tag,
                "--bbox", _bbox_arg(tag, dry_run)]

    def review_cmd() -> list[str]:
        return [UV, "run", "scripts/resolve_review.py", "--tag", tag,
                "--bbox", _bbox_arg(tag, dry_run),
                "--cache", f"data/jev_review_cache_{tag}.json"]

    return [
        ("osm",
         [DATA / f"osm_boundary_{tag}.json",
          DATA / f"osm_food_pois_{tag}.json",
          DATA / f"osm_streets_{tag}.json"],
         osm_cmd),
        ("fhrs", [DATA / f"fhrs_{tag}.json"], fhrs_cmd),
        ("analyze",
         [RESULTS / f"{tag}_venues.csv", RESULTS / f"{tag}_streets.csv"],
         analyze_cmd),
        ("jev", [RESULTS / f"{tag}_jev_matches.csv"], jev_cmd),
        ("merge1", [RESULTS / f"{tag}_venues_merged.csv"], merge_cmd),
        ("review", [RESULTS / f"{tag}_review_resolutions.csv"], review_cmd),
        # review resolutions are applied by a second merge; cheap, always run.
        ("merge2", None, merge_cmd),
    ]


def run_tag(tag: str, args: argparse.Namespace) -> bool:
    """Run (or dry-run) one tag. Return True when the tag failed."""
    for name, outputs, command_factory in _steps(tag, args, args.dry_run):
        if (not args.force and outputs is not None
                and all(path.exists() for path in outputs)):
            print(f"{_ts()} [{tag}] {name}: SKIP "
                  f"({', '.join(str(p) for p in outputs)} exist)")
            continue

        try:
            command = command_factory()
        except StepError as exc:
            print(f"{_ts()} [{tag}] {name}: ERROR {exc}")
            print(f"{_ts()} [{tag}] failed at step {name}")
            return True

        print(f"{_ts()} [{tag}] {name}: RUN {shlex.join(command)}")
        if args.dry_run:
            continue
        try:
            subprocess.run(command, check=True)
        except subprocess.CalledProcessError as exc:
            print(f"{_ts()} [{tag}] {name}: FAILED (exit {exc.returncode})")
            print(f"{_ts()} [{tag}] failed at step {name}")
            return True
        except OSError as exc:
            print(f"{_ts()} [{tag}] {name}: FAILED ({exc})")
            print(f"{_ts()} [{tag}] failed at step {name}")
            return True

    suffix = " (dry run)" if args.dry_run else ""
    print(f"{_ts()} [{tag}] done{suffix}")
    return False


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Idempotent, resumable per-borough pipeline driver.")
    ap.add_argument("--tag", action="append", default=None, metavar="TAG",
                    help="borough tag to run (repeatable); see scripts/boroughs.py")
    ap.add_argument("--all-missing", action="store_true",
                    help="also run every registered tag whose merged venues CSV "
                         "is absent")
    ap.add_argument("--force", action="store_true",
                    help="re-run steps even when their output files exist")
    ap.add_argument("--keep-going", dest="keep_going", action="store_true",
                    default=True,
                    help="continue with the next tag after a failure (default)")
    ap.add_argument("--fail-fast", dest="keep_going", action="store_false",
                    help="stop after the first failing tag")
    ap.add_argument("--bands", default="review,dup,audit",
                    help="confirm_matches_jev --bands value")
    ap.add_argument("--audit-sample", type=int, default=80,
                    help="confirm_matches_jev audit sample size")
    ap.add_argument("--workers", type=int, default=6,
                    help="Jev/review worker count")
    ap.add_argument("--dry-run", action="store_true",
                    help="print commands without running them")
    args = ap.parse_args()

    requested = args.tag or []
    unknown = [tag for tag in requested if tag not in boroughs.BOROUGHS]
    if unknown:
        print(f"unknown borough tag(s): {', '.join(unknown)}")
        print(f"valid tags: {', '.join(boroughs.BOROUGHS)}")
        return 2

    tags: list[str] = []
    for tag in requested:
        if tag not in tags:
            tags.append(tag)
    if args.all_missing:
        for tag in boroughs.BOROUGHS:
            merged = RESULTS / f"{tag}_venues_merged.csv"
            if not merged.exists() and tag not in tags:
                tags.append(tag)

    if not tags:
        ap.error("no tags requested: pass --tag TAG (repeatable) or --all-missing")

    print(f"{_ts()} run_borough: {len(tags)} tag(s): {', '.join(tags)}"
          + (" [dry run]" if args.dry_run else ""))

    any_failed = False
    for tag in tags:
        failed = run_tag(tag, args)
        if failed:
            any_failed = True
            if not args.keep_going:
                print(f"{_ts()} stopping after first failure (--fail-fast)")
                break

    return 1 if any_failed else 0


if __name__ == "__main__":
    raise SystemExit(main())