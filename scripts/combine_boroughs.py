"""Combine several borough inventories into a split webapp payload.

Reads each borough's venues CSV (preferring the FSQ-merged file), flags chains
across the union and joins global per-street diversity stats to the OSM street
ribbons. Unlike the old single-file payload, the output is split so the webapp
can load stats/search instantly and lazy-stream borough geometry:

  <outdir>/london.json            global index: stats, search index, families
  <outdir>/borough_<tag>.json     that borough's lines and venues (plus the
                                  legacy ribbon `features` only with
                                  --include-features; the current webapp does
                                  not read `features`, so it is omitted by
                                  default to keep the payload small)
  <outdir>/overview.json          rankable streets only, reusing the exact
                                  per-borough streetLines (no extra simplify):
                                  {"streetLines": {<street_id>: [[[lon,lat],...]]}}
  <outdir>/streets.pmtiles        PMTiles vector archive of *every* street line
                                  (rankable and not), layer `streets`, used by
                                  the webapp city map for context geometry.

The index is built once; each borough's geometry is simplified and rounded
independently until *that file* fits `--per-borough-mb` (default 3 MB). The
overview reuses the exact per-borough `streetLines` geometry (already
simplified with `LINE_SIMPLIFY`/`LINE_DP`), merging/deduping by street id with
no extra simplification, so its coloured core matches the full lines exactly.
`--overview-mb` (default 4 MB) is now only an advisory size: exceeding it
prints a warning but the exact geometry is still written. `--max-mb` is also
only a soft warning on the summed payload.

PMTiles output (on by default; `--no-pmtiles` disables and removes the file):
one MultiLineString feature per street entity (duplicate segments across
borough files deduped), layer name `streets`, properties:
  id        street entity id (string)
  boroughs  pipe-joined borough tags ("camden|islington")
  rankable  1 when the street passes the same ranking filter as the index
            (n >= --min-n and not (0 < length_m < --min-length-m)), else 0.
`--pmtiles-min-zoom`/`--pmtiles-max-zoom` (default 9/14) are written as PMTiles
dataset creation options. Requires GDAL's PMTiles vector driver and `ogr2ogr`;
if either is unavailable the archive is skipped with a warning and no
`pmtiles` key is added to the index.

New councils are additive: `--tags` defaults to `all`, which resolves to every
registered tag (from `scripts/boroughs.py`) that has a venues or venues_merged
CSV; passing a comma list validates each tag against the registry.

Run:
  uv run scripts/combine_boroughs.py
  uv run scripts/combine_boroughs.py --tags islington --outdir /tmp/data
  uv run scripts/combine_boroughs.py --per-borough-mb 2.5 --overview-mb 3
  uv run scripts/combine_boroughs.py --no-pmtiles
"""
import argparse
import json
import math
import shutil
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
from shapely.geometry import LineString, Point
from shapely.ops import unary_union

import analyze
import export_viz
from boroughs import BOROUGHS, BOROUGH_NAMES, completed_tags

RESULTS = Path("results")
DATA = Path("data")

# (simplify tolerance in degrees, coordinate decimal places) — tried in order
# until the payload fits. Roughly 8 / 17 / 28 / 45 m at London's latitude.
SIMPLIFY_ATTEMPTS = [
    (0.00007, 5),
    (0.00015, 5),
    (0.00025, 4),
    (0.0004, 4),
]

# street *line* geometry (drawn in the per-street explorer) is exported once,
# independently of the ribbon simplification above. ~22 m at London's latitude.
LINE_SIMPLIFY = 0.0002
LINE_DP = 5

# same-named OSM ways are joined into one street entity when they come within
# this many metres of each other. Contiguous ways share nodes (distance 0);
# distinct same-named streets are typically hundreds of metres apart or more.
SNAP_M = 30.0
SNAP_DEG = SNAP_M / 111_320.0

# A venue only contributes to a split entity's postcode suffix when it lies
# within this many metres of that entity's geometry. Farther venues are often
# misassigned by the upstream address matcher (e.g. Shoreditch "High Street"
# venues landing on the E14 cluster), so they must not dominate the suffix.
NEAR_VENUE_M = 400.0

# Maximum venue-to-street assignment distance. An address can mention a street
# name that exists only in another part of London (no nearby same-named OSM
# way), which would otherwise attach the venue to a cluster kilometres away and
# stretch the per-street inset. Beyond this cap the venue is left unassigned.
MAX_ASSIGN_M = 1000.0


def display_name(tag: str) -> str:
    return BOROUGH_NAMES.get(tag, tag.replace("_", " ").title())


def line_length_m(line) -> float:
    """Equirectangular length of a lon/lat polyline in metres.

    Accepts either a sequence of ``(lon, lat)`` pairs or a shapely geometry.
    Multi-part geometries (MultiLineString / GeometryCollection) are summed
    recursively; non-line components (points, polygons from a boundary clip)
    are ignored.
    """
    if hasattr(line, "geom_type"):
        if line.is_empty:
            return 0.0
        geom_type = line.geom_type
        if geom_type in ("MultiLineString", "GeometryCollection"):
            return sum(line_length_m(part) for part in line.geoms)
        if geom_type in ("LineString", "LinearRing"):
            line = list(line.coords)
        else:
            return 0.0
    total = 0.0
    for (lon1, lat1), (lon2, lat2) in zip(line, line[1:]):
        midlat = math.radians((lat1 + lat2) / 2.0)
        dx = (lon2 - lon1) * 111_320.0 * math.cos(midlat)
        dy = (lat2 - lat1) * 111_320.0
        total += math.hypot(dx, dy)
    return total


def _comb_or_zero(n: int, k: int) -> int:
    """math.comb, but 0 when k > n (sampling more than the urn holds)."""
    return math.comb(n, k) if n >= k else 0


def rarefied_richness(counts, m: int = 12) -> float | None:
    """Hurlbert's expected species richness in a sample of m without replacement."""
    n = sum(counts)
    if n < m:
        return None
    denom = math.comb(n, m)
    return sum(1.0 - _comb_or_zero(n - c, m) / denom for c in counts) if denom else None


def compute_rarity_weights(union: pd.DataFrame) -> dict:
    """City-wide rarity weights for the rarity-weighted diversity metric.

    Mirrors the scoring universe of ``export_viz.stats_from_df`` exactly
    (non-chain rows with a known family other than ``pub_bar``) and derives,
    independently for the fine labels (``specific`` falling back to
    ``family``) and for the families, the self-information of each cuisine
    label:

        bits[c] = min(log2((N+1)/(n_c+1)), log2(N/10))

    where N is the universe size and n_c the count of label c; the cap stops
    absent/singleton artefact labels from dominating. ``meanBits`` is the
    prevalence-weighted mean surprise (the bits carried by a random venue
    from the city); the per-label weight used by the street metric is the
    normalised bit score ``bits[c] / meanBits``.

    Missing information is not an exotic cuisine: the literal ``"unknown"``
    label (venues whose cuisine evidence stayed inconclusive) is pinned to
    that level's ``meanBits`` after it is computed, so an unresolved cuisine
    neither excites nor bores — it weighs exactly like the average venue
    (ŵ = 1) and contributes average surprise. ``meanBits`` itself stays as
    computed from the raw bits (no renormalisation). At each level the
    override is applied to the same rounded values the map ships, so client
    and CSV stay consistent; if ``"unknown"`` is absent the override is a
    no-op (no fake label is injected).

    Returns ``{"fine": {"bits": {...}, "meanBits": float},
    "family": {"bits": {...}, "meanBits": float}}``. Bits and meanBits are
    rounded to 4 decimals — the webapp ships them as-is and recomputes the
    weights client-side, so the street metrics here must derive from the same
    rounded values.
    """
    df = union
    if "chain" in df.columns:
        df = df[~df["chain"].fillna(False)]
    known = df[df["family"].notna() & (df["family"] != "pub_bar")]
    n_total = len(known)
    if n_total == 0:
        print("rarity weights: empty scoring universe; no weight maps built")
        return {"fine": {"bits": {}, "meanBits": 0.0},
                "family": {"bits": {}, "meanBits": 0.0}}

    def level_bits(labels) -> tuple[dict[str, float], float, int]:
        counts = Counter(labels)
        cap = math.log2(n_total / 10.0)
        bits: dict[str, float] = {}
        capped_labels: set[str] = set()
        for label, count in counts.items():
            raw = math.log2((n_total + 1) / (count + 1))
            if raw > cap:
                capped_labels.add(str(label))
            bits[str(label)] = round(min(raw, cap), 4)
        mean_bits = round(sum(
            count / n_total * bits[str(label)]
            for label, count in counts.items()), 4)
        # The literal "unknown" label is missing information, not a cuisine:
        # pin it to meanBits so it weighs exactly like the average venue
        # (ŵ = bits/meanBits = 1) and contributes average surprise. meanBits
        # itself stays as computed from the raw bits (no renormalisation); if
        # "unknown" is absent this is a no-op (never inject a fake label).
        if "unknown" in bits:
            bits["unknown"] = mean_bits
            capped_labels.discard("unknown")
        # the cap count is derived after the override, so it matches the map
        # that ships (a capped "unknown" is demoted to average surprise).
        return bits, mean_bits, len(capped_labels)

    fine_bits, fine_mean, fine_capped = level_bits(
        known["specific"].fillna(known["family"]))
    family_bits, family_mean, family_capped = level_bits(known["family"])
    print(f"rarity weights: universe {n_total} scored venues, "
          f"{len(fine_bits)} fine labels ({fine_capped} at the cap), "
          f"{len(family_bits)} families ({family_capped} at the cap), "
          f"meanBits fine={fine_mean} family={family_mean}")
    return {
        "fine": {"bits": fine_bits, "meanBits": fine_mean},
        "family": {"bits": family_bits, "meanBits": family_mean},
    }


def rarity_metrics(counts: dict[str, int], weights: dict) -> tuple[float, float]:
    """Rarity-weighted diversity of one street's cuisine counts.

    ``rarity`` is the weighted Hill number of order 2,
    ``1 / sum(q_c**2 / w_c)`` with ``q_c = count_c / n`` and the normalised
    weight ``w_c = bits[c] / meanBits``: Simpson-consistent, interpretable as
    the effective number of equally-rare cuisines. ``surprise`` is the raw
    prevalence-weighted self-information ``sum(q_c * bits[c])`` in bits. A
    label missing from the weight map is weighted at 1.0 and contributes no
    surprise.
    """
    bits: dict[str, float] = weights.get("bits", {})
    mean_bits = weights.get("meanBits", 0.0)
    n = sum(counts.values())
    if n < 2 or mean_bits <= 0:
        return 0.0, 0.0
    inv = 0.0
    surprise = 0.0
    for label, count in counts.items():
        q = count / n
        b = bits.get(label)
        inv += q * q / (b / mean_bits if b is not None else 1.0)
        if b is not None:
            surprise += q * b
    return 1.0 / inv, surprise


def load_venues(tag: str) -> pd.DataFrame:
    merged = RESULTS / f"{tag}_venues_merged.csv"
    raw = RESULTS / f"{tag}_venues.csv"
    path = merged if merged.exists() else raw
    if not path.exists():
        raise FileNotFoundError(
            f"missing venues CSV for {tag!r}: tried {merged} and {raw}")
    df = pd.read_csv(path)
    df["borough_tag"] = tag
    return df


def dedupe_union(df: pd.DataFrame) -> pd.DataFrame:
    """Drop exact duplicate venues across boroughs (same name + 5dp location)."""
    keys = pd.DataFrame({
        "name": df["name"].fillna("").astype(str).str.casefold(),
        "lat": df["lat"].round(5),
        "lon": df["lon"].round(5),
    })
    keep = ~keys.duplicated(keep="first")
    return df[keep].reset_index(drop=True)


WEB_AUDIT_COLUMNS = {
    "web_prev_family": None,
    "web_prev_specific": None,
    "web_conf": np.nan,
    "web_needs_review": False,
    "web_src": "",
}

CUISINE_EDIT_SUMMARY_KEYS = (
    "applied", "backfill_applied", "already", "stale", "unmatched_edits",
    "applied_needs_review", "chain_skipped",
)


def _cuisine_key(value) -> str:
    """Trim/casefold a cuisine key; NaN-like values become the empty string."""
    if pd.isna(value):
        return ""
    text = str(value).strip().casefold()
    return "" if text in {"", "nan", "none"} else text


def _truthy(value) -> bool:
    """Parse the booleans written by the web-search export."""
    if isinstance(value, str):
        return value.strip().casefold() in {"true", "1", "yes", "y"}
    return bool(value) if not pd.isna(value) else False


def normalise_edit_cuisine(
        family: str, specific: str,
        canonical_family: dict[str, str] | None) -> tuple[str, str]:
    """Resolve the resolver's literal ``family="unknown"`` in one edit.

    A row that names a cuisine but no family (``family="unknown"``, known
    ``specific``) takes that specific's canonical family; with no canonical
    family it is kept as-is. ``specific="unknown"`` (cuisine evidence
    inconclusive) is deliberately kept: it is the neutral fine label the rarity
    metric pins to ``meanBits`` (blanking it would turn each such venue into a
    family-named fine label with its own, often capped, rarity).
    """
    unknown = export_viz.UNKNOWN_LABEL
    spec_key = _cuisine_key(specific)
    if (_cuisine_key(family) == unknown and spec_key and spec_key != unknown
            and canonical_family):
        family = canonical_family.get(spec_key, family)
    return family, specific


def apply_cuisine_edits(
        df: pd.DataFrame, edits: pd.DataFrame,
        canonical_family: dict[str, str] | None = None,
) -> tuple[pd.DataFrame, dict]:
    """Apply verified web-search cuisine edits to a venues frame.

    Edits are matched by ``(fsq_place_id, name.casefold())`` first, then by
    ``(name.casefold(), borough_tag)`` with the street name when both sides
    carry one. A row is only changed when its current cuisine still matches the
    edit's recorded ``current_*`` (``change``) or is blank (``backfill``), so a
    repeated run is idempotent and an upstream re-classification is reported as
    stale rather than silently overwritten.

    Provenance is written to ``web_prev_family`` / ``web_prev_specific`` /
    ``web_conf`` / ``web_needs_review`` / ``web_src`` and ``cuisine_source``
    becomes ``"web"``. Chain rows are never edited. The new values pass
    through ``normalise_edit_cuisine`` first (``canonical_family`` maps a
    specific to its family; see ``export_viz.canonical_families``).
    """
    df = df.copy()
    for col, default in WEB_AUDIT_COLUMNS.items():
        if col not in df.columns:
            df[col] = default
    if "cuisine_source" not in df.columns:
        df["cuisine_source"] = ""
    summary = {
        "applied": 0,
        "backfill_applied": 0,
        "already": 0,
        "stale": 0,
        "unmatched_edits": 0,
        "applied_needs_review": 0,
        "chain_skipped": 0,
    }
    if edits is None or edits.empty:
        return df, summary

    name_key = df["name"].map(_cuisine_key)
    borough_key = (df["borough_tag"].map(_cuisine_key)
                   if "borough_tag" in df.columns
                   else pd.Series("", index=df.index))
    street_key = (df["street"].map(_cuisine_key)
                  if "street" in df.columns
                  else pd.Series("", index=df.index))
    fsq_key = (df["fsq_place_id"].map(_cuisine_key)
               if "fsq_place_id" in df.columns
               else pd.Series("", index=df.index))
    chain_key = (df["chain"].fillna(False).astype(bool)
                 if "chain" in df.columns
                 else pd.Series(False, index=df.index))
    edits_have_fsq = "fsq_place_id" in edits.columns

    col_pos = {c: df.columns.get_loc(c) for c in
               ("family", "specific", "cuisine_source", *WEB_AUDIT_COLUMNS)}
    # positions are used instead of labels so duplicate frame indices can never
    # make one edit hit the wrong row.
    name_values = name_key.to_numpy()
    borough_values = borough_key.to_numpy()
    street_values = street_key.to_numpy()
    fsq_values = fsq_key.to_numpy()
    chain_values = chain_key.to_numpy()

    for edit in edits.to_dict("records"):
        name = _cuisine_key(edit.get("name"))
        borough = _cuisine_key(edit.get("borough_tag"))
        street = _cuisine_key(edit.get("street"))
        fsq = _cuisine_key(edit.get("fsq_place_id")) if edits_have_fsq else ""
        recommendation = _cuisine_key(edit.get("recommendation"))
        current_family = _cuisine_key(edit.get("current_family"))
        current_specific = _cuisine_key(edit.get("current_specific"))
        if not recommendation:
            # The committed PII-minimal overrides file drops the explicit
            # recommendation column; a blank recorded current cuisine is a
            # backfill, anything else is a change.
            recommendation = ("change" if (current_family or current_specific)
                              else "backfill")
        new_family_raw = edit.get("new_family")
        new_specific_raw = edit.get("new_specific")
        new_family = "" if _cuisine_key(new_family_raw) == "" else str(
            new_family_raw).strip()
        new_specific = "" if _cuisine_key(new_specific_raw) == "" else str(
            new_specific_raw).strip()
        new_family, new_specific = normalise_edit_cuisine(
            new_family, new_specific, canonical_family)
        new_family_key = _cuisine_key(new_family)
        new_specific_key = _cuisine_key(new_specific)
        needs_review = _truthy(edit.get("needs_review"))
        provider = "" if pd.isna(edit.get("provider_used")) else str(
            edit.get("provider_used")).strip()
        confs = pd.to_numeric(pd.Series([
            edit.get("new_family_conf"), edit.get("new_specific_conf"),
        ]), errors="coerce").dropna()
        web_conf = float(confs.max()) if not confs.empty else np.nan

        mask = ((fsq_values == fsq) & (name_values == name) if fsq
                else np.zeros(len(df), dtype=bool))
        if not mask.any():
            mask = (name_values == name) & (borough_values == borough)
            if street:
                street_mask = mask & (street_values == street)
                if street_mask.any():
                    mask = street_mask
        positions = np.flatnonzero(mask)
        if not positions.size:
            summary["unmatched_edits"] += 1
            continue

        for pos in positions:
            if chain_values[pos]:
                summary["chain_skipped"] += 1
                continue
            old_family = df.iat[pos, col_pos["family"]]
            old_specific = df.iat[pos, col_pos["specific"]]
            cur_family = _cuisine_key(old_family)
            cur_specific = _cuisine_key(old_specific)

            if (cur_family == new_family_key
                    and cur_specific == new_specific_key):
                summary["already"] += 1
                continue
            if recommendation == "change":
                if (cur_family != current_family
                        or cur_specific != current_specific):
                    summary["stale"] += 1
                    continue
            elif recommendation == "backfill":
                if cur_family or cur_specific:
                    summary["stale"] += 1
                    continue
            else:
                summary["stale"] += 1
                continue

            df.iat[pos, col_pos["family"]] = (
                new_family if new_family else np.nan)
            df.iat[pos, col_pos["specific"]] = (
                new_specific if new_specific else np.nan)
            df.iat[pos, col_pos["web_prev_family"]] = old_family
            df.iat[pos, col_pos["web_prev_specific"]] = old_specific
            df.iat[pos, col_pos["cuisine_source"]] = "web"
            df.iat[pos, col_pos["web_conf"]] = web_conf
            df.iat[pos, col_pos["web_needs_review"]] = needs_review
            df.iat[pos, col_pos["web_src"]] = provider
            summary["applied_needs_review"] += int(needs_review)
            if recommendation == "backfill":
                summary["backfill_applied"] += 1
            else:
                summary["applied"] += 1
    return df, summary


def load_ways(tags: list[str], elements_by_tag: dict, boundaries: dict):
    """Collect boundary-intersecting, deduped street ways as shapely lines.

    The boundary check runs on the original geometry (before simplification), so
    a street that dips into the borough is kept regardless of later tolerance.
    Dedupe by OSM way id: borough queries can return the same way twice.

    Return ``(ways, way_tags)``. ``ways`` keeps one entry per unique way (the
    first intersecting tag is its owner, used for clustering and length), while
    ``way_tags[i]`` records every tag in ``tags`` order whose elements contain
    the way id *and* whose boundary the way intersects. A way that spans two
    boroughs therefore appears once in ``ways`` but under both tags in
    ``way_tags``, so its geometry can be emitted (clipped) per borough.
    """
    ways = []
    way_tags: list[list[str]] = []
    index_by_id: dict[str, int] = {}
    for tag in tags:
        boundary = boundaries[tag]
        for el in elements_by_tag[tag]:
            name = el.get("tags", {}).get("name")
            coords = [(p["lon"], p["lat"]) for p in el.get("geometry") or []]
            if not name or len(coords) < 2:
                continue
            way_id = f"{el['type']}/{el['id']}"
            if way_id in index_by_id:
                i = index_by_id[way_id]
                if tag not in way_tags[i] and (
                        boundary is None or ways[i][2].intersects(boundary)):
                    way_tags[i].append(tag)
                continue
            line = LineString(coords)
            if boundary is not None and not line.intersects(boundary):
                continue
            index_by_id[way_id] = len(ways)
            ways.append((tag, name, line))
            way_tags.append([tag])
    return ways, way_tags


def cluster_ways(ways, way_tags) -> tuple[dict[str, dict], dict[int, str]]:
    """Cluster same-named OSM ways into spatial street entities.

    Returned ``(entities, entity_id_by_way)``. Within each street name, ways
    are union-found into one entity whenever they come within ``SNAP_DEG`` of
    each other (contiguous OSM ways share nodes, so distance 0). Clusters are
    ordered deterministically by their south-west rounded coordinate.

    ID scheme is backwards-compatible: a name with a single cluster keeps the
    plain name as its id; a split name gets ``"<name>#<k>"`` (1-based).

    Each entity records ``tags`` = the union of every borough its ways
    intersect (used for the payload's ``boroughs``) and ``owner_tags`` = the
    first intersecting tag per way, which keeps venue assignment and the
    label-suffix fallback identical to the pre-fix behaviour.
    """
    by_name: dict[str, list[int]] = {}
    for i, (_tag, name, _line) in enumerate(ways):
        by_name.setdefault(name, []).append(i)

    entities: dict[str, dict] = {}
    entity_id_by_way: dict[int, str] = {}

    for name, idxs in by_name.items():
        parent = {i: i for i in idxs}

        def find(a: int) -> int:
            while parent[a] != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a

        for pos, ia in enumerate(idxs):
            line_a = ways[ia][2]
            for ib in idxs[pos + 1:]:
                if line_a.distance(ways[ib][2]) <= SNAP_DEG:
                    ra, rb = find(ia), find(ib)
                    if ra != rb:
                        parent[ra] = rb

        groups: dict[int, list[int]] = {}
        for i in idxs:
            groups.setdefault(find(i), []).append(i)
        clusters = list(groups.values())
        clusters.sort(key=lambda g: (
            round(min(ways[i][2].bounds[0] for i in g), 4),
            round(min(ways[i][2].bounds[1] for i in g), 4),
        ))

        n = len(clusters)
        for k, group in enumerate(clusters, start=1):
            eid = name if n == 1 else f"{name}#{k}"
            tags: set[str] = set()
            owner_tags: set[str] = set()
            entity_ways = []
            for i in group:
                tags.update(way_tags[i])
                owner_tags.add(ways[i][0])
                entity_ways.append((ways[i][0], ways[i][2]))
            entities[eid] = {
                "id": eid,
                "name": name,
                "k": k,
                # every borough the street's ways intersect (payload/reporting)
                "tags": tags,
                # first intersecting tag per way: keeps the legacy own-borough
                # venue-assignment and label-suffix behaviour unchanged
                "owner_tags": owner_tags,
                "ways": entity_ways,
            }
            for i in group:
                entity_id_by_way[i] = eid

    return entities, entity_id_by_way


def ids_by_name(entities: dict[str, dict]) -> dict[str, list[str]]:
    """Map each street name to the (ordered) entity ids sharing it."""
    out: dict[str, list[str]] = {}
    for eid, entity in entities.items():
        out.setdefault(entity["name"], []).append(eid)
    return out


def street_borough_tags(entities: dict[str, dict],
                        union: pd.DataFrame) -> dict[str, set[str]]:
    """Borough tags contributing a street: entity way tags ∪ venue tags.

    A street can be drawn by a borough (its OSM ways intersect that borough's
    boundary) without any of its venues being filed under that borough, and
    vice versa. The index and the analysis CSV must use the same union.
    """
    tags = {eid: set(entity["tags"]) for eid, entity in entities.items()}
    for street_id, g in union.dropna(subset=["street_id"]).groupby("street_id"):
        tags.setdefault(str(street_id), set()).update(
            g["borough_tag"].dropna().astype(str))
    return tags


def rematch_address_streets(union: pd.DataFrame, ways) -> pd.DataFrame:
    """Re-match venues by the longest whole street-name phrase in the address.

    ``analyze.street_from_address`` returns the *first* OSM name found as a
    substring, so a generic name can win inside a longer one: an address on
    "Shoreditch High Street" is filed under "High Street", and one on
    "Queensbridge Road" under "Bridge Road". Here each address is normalised
    exactly as the upstream matcher does (same abbreviation expansion) and
    scanned for whole word n-grams (any length up to the longest street name).
    The longest phrase that names an OSM street overrides the row's current
    street only when it is longer in normalised characters. Rows without an
    address are left untouched.
    """
    if "address" not in union.columns:
        return union

    names = sorted({name for _tag, name, _line in ways if name})
    norm_to_name: dict[str, str] = {}
    for name in names:
        norm_to_name.setdefault(analyze.norm(name), name)
    norm_to_name.pop("", None)
    if not norm_to_name:
        return union
    max_words = max(len(key.split()) for key in norm_to_name)

    out = union.copy()
    changed: Counter[tuple[str, str]] = Counter()
    for i, address in out["address"].items():
        if pd.isna(address) or not str(address).strip():
            continue
        tokens = analyze.norm(str(address)).split()
        if not tokens:
            continue

        # longest whole-phrase street name contained in the address
        match = ""
        match_len = 0
        for n in range(1, min(max_words, len(tokens)) + 1):
            for start in range(len(tokens) - n + 1):
                phrase = " ".join(tokens[start:start + n])
                canonical = norm_to_name.get(phrase)
                if canonical and len(phrase) > match_len:
                    match, match_len = canonical, len(phrase)

        if not match:
            continue
        old = out.at[i, "street"]
        old_len = 0 if pd.isna(old) else len(analyze.norm(str(old)))
        if match_len > old_len:
            out.at[i, "street"] = match
            if "street_source" in out.columns:
                out.at[i, "street_source"] = "address-longest"
            changed[(str(old) if not pd.isna(old) else "", match)] += 1

    n_changed = sum(changed.values())
    print(f"address re-match: {n_changed} venue(s) reassigned to a longer "
          f"street name")
    for (old, new), count in changed.most_common(10):
        print(f"    {old or '(none)'} -> {new} ({count})")
    return out


def _postcode_district(value) -> str | None:
    """Outward code of a UK postcode ('N8 8AA' -> 'N8'); None when unknown."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    if pd.isna(value):
        return None
    text = str(value).strip().upper()
    if not text:
        return None
    return text.split()[0]


def assign_street_ids(
        union: pd.DataFrame, entities: dict[str, dict],
        id_by_name: dict[str, list[str]]) -> pd.DataFrame:
    """Attach a spatial ``street_id`` to every venue row.

    A venue shares its street name with one or more entities; with several it
    is assigned to the nearest one (restricted first to entities whose ways
    came from its own borough). The best candidate is only accepted within
    ``MAX_ASSIGN_M`` (measured on an equirectangular metre plane); farther
    venues are left unassigned (``street_id = None``) so a remote same-named
    street cannot stretch the inset or pollute its stats. Names absent from the
    OSM ways fall back to the plain name so their (stats-only) rows stay keyed
    and searchable — the cap never applies when there is no geometry at all.
    """
    projections = {
        eid: _project_entity_lines(entity) for eid, entity in entities.items()
    }

    def distance_m(eid: str, lon: float, lat: float) -> float:
        proj_lines, lon0, lat0, coslat = projections[eid]
        if not proj_lines:
            return math.inf
        point = Point((lon - lon0) * 111_320.0 * coslat,
                      (lat - lat0) * 111_320.0)
        return min((line.distance(point) for line in proj_lines),
                   default=math.inf)

    street_ids: list[str | None] = []
    assigned_distances: list[float] = []
    capped = 0
    for row in union.itertuples(index=False):
        street = getattr(row, "street")
        if pd.isna(street) or str(street).strip() == "":
            street_ids.append(None)
            continue
        street = str(street).strip()
        ids = id_by_name.get(street)
        if not ids:
            # no OSM geometry for this name: keep the name as the stats-only key
            street_ids.append(street)
            continue
        lat, lon = getattr(row, "lat"), getattr(row, "lon")
        has_loc = not (pd.isna(lat) or pd.isna(lon))
        if len(ids) == 1:
            eid = ids[0]
            if not has_loc:
                street_ids.append(eid)
                continue
            dist = distance_m(eid, float(lon), float(lat))
            if dist <= MAX_ASSIGN_M:
                street_ids.append(eid)
                assigned_distances.append(dist)
            else:
                street_ids.append(None)
                capped += 1
            continue
        btag = getattr(row, "borough_tag")
        candidates = [eid for eid in ids
                      if btag in entities[eid].get("owner_tags",
                                                   entities[eid]["tags"])] or ids
        if not has_loc:
            street_ids.append(candidates[0])
            continue
        best, best_dist = min(
            ((eid, distance_m(eid, float(lon), float(lat)))
             for eid in candidates),
            key=lambda pair: pair[1],
        )
        if best_dist <= MAX_ASSIGN_M:
            street_ids.append(best)
            assigned_distances.append(best_dist)
        else:
            street_ids.append(None)
            capped += 1

    far = [d for d in assigned_distances if d > NEAR_VENUE_M]
    max_d = max(assigned_distances, default=0.0)
    print(f"street assignment cap: {capped} venue(s) left unassigned "
          f"(>{MAX_ASSIGN_M:.0f} m from the nearest same-named street); "
          f"{len(far)} assigned venue(s) still >{NEAR_VENUE_M:.0f} m "
          f"(max {max_d:.0f} m)")

    out = union.copy()
    out["street_id"] = street_ids
    return out


def _dominant(values) -> str | None:
    """Most common non-null value, ties broken lexicographically (stable)."""
    counts = Counter(v for v in values if v is not None and not pd.isna(v))
    if not counts:
        return None
    return min(counts, key=lambda v: (-counts[v], v))


def _project_entity_lines(
        entity: dict) -> tuple[list[LineString], float, float, float]:
    """Project an entity's lon/lat lines to local metres around their centre.

    Shapely distances are in coordinate units; projecting to an equirectangular
    metre plane keeps the near-venue radius isotropic at London's latitude (a
    raw degree threshold would shrink east-west distances).
    """
    lines = [line for _tag, line in entity["ways"]]
    if not lines:
        return [], 0.0, 0.0, 1.0
    minx = min(line.bounds[0] for line in lines)
    miny = min(line.bounds[1] for line in lines)
    maxx = max(line.bounds[2] for line in lines)
    maxy = max(line.bounds[3] for line in lines)
    lon0 = (minx + maxx) / 2.0
    lat0 = (miny + maxy) / 2.0
    coslat = math.cos(math.radians(lat0))

    def project(lon, lat):
        return ((lon - lon0) * 111_320.0 * coslat,
                (lat - lat0) * 111_320.0)

    proj_lines = [
        LineString([project(x, y) for x, y in line.coords])
        for line in lines
    ]
    return proj_lines, lon0, lat0, coslat


def _near_venues(group: pd.DataFrame, entity: dict) -> pd.DataFrame:
    """Rows whose venue point lies within ``NEAR_VENUE_M`` of the entity."""
    if group is None or not len(group):
        return group
    proj_lines, lon0, lat0, coslat = _project_entity_lines(entity)
    if not proj_lines:
        return group.iloc[0:0]
    keep: list[bool] = []
    for row in group.itertuples(index=False):
        lat, lon = getattr(row, "lat"), getattr(row, "lon")
        if pd.isna(lat) or pd.isna(lon):
            keep.append(False)
            continue
        point = Point((float(lon) - lon0) * 111_320.0 * coslat,
                      (float(lat) - lat0) * 111_320.0)
        keep.append(
            min(line.distance(point) for line in proj_lines) <= NEAR_VENUE_M)
    return group[keep]


def _disambiguate_labels(entities: dict[str, dict]) -> None:
    """Make every entity label globally unique with a deterministic ordinal.

    Labels still shared after the suffix pass get ``" #<k>"`` appended, where
    ``k`` is the entity's cluster ordinal (or its position in sorted id order
    for ids without one). A final safety pass handles pathological collisions
    between different base labels.
    """
    by_label: dict[str, list[str]] = {}
    for eid, entity in entities.items():
        by_label.setdefault(entity["label"], []).append(eid)

    for label, eids in by_label.items():
        if len(eids) == 1:
            continue
        eids.sort(key=lambda eid: (entities[eid].get("k", 0), eid))
        for pos, eid in enumerate(eids, start=1):
            k = entities[eid].get("k") or pos
            entities[eid]["label"] = f"{label} #{k}"

    seen: dict[str, str] = {}
    for eid in sorted(entities):
        label = entities[eid]["label"]
        if label in seen:
            k = entities[eid].get("k") or 1
            candidate = f"{label} #{k}"
            n = 2
            while candidate in seen:
                candidate = f"{label} #{k}.{n}"
                n += 1
            entities[eid]["label"] = candidate
            label = candidate
        seen[label] = eid


def assign_labels(union: pd.DataFrame, entities: dict[str, dict]) -> None:
    """Give each multi-cluster entity a human label disambiguating its split.

    Suffix preference: dominant outward postcode district among venues *near*
    the entity's geometry (within ``NEAR_VENUE_M``), falling back to all venues
    assigned to it when no venue is near, then the dominant borough display
    name, then the cluster index. Labels are made globally unique afterwards.
    Single-cluster names keep the plain name as the label.
    """
    ids = ids_by_name(entities)
    assigned = union.dropna(subset=["street_id"])
    rows_by_id = {str(k): g for k, g in assigned.groupby("street_id")}

    for name, entity_ids in ids.items():
        if len(entity_ids) == 1:
            entities[entity_ids[0]]["label"] = name
            continue
        for eid in entity_ids:
            suffix = None
            group = rows_by_id.get(eid)
            if group is not None and len(group):
                near = _near_venues(group, entities[eid])
                source = near if len(near) else group
                if "postcode" in source.columns:
                    suffix = _dominant(
                        source["postcode"].map(_postcode_district))
                if suffix is None:
                    suffix = _dominant(
                        display_name(t) for t in group["borough_tag"].dropna())
            if suffix is None:
                owner_tags = entities[eid].get("owner_tags",
                                               entities[eid]["tags"])
                if owner_tags:
                    suffix = _dominant(
                        display_name(t) for t in owner_tags)
            if suffix is None:
                suffix = f"#{entities[eid]['k']}"
            entities[eid]["label"] = f"{name} ({suffix})"

    _disambiguate_labels(entities)


def split_line_parts(geom) -> list:
    """Flatten a (Multi)LineString / GeometryCollection into LineString parts."""
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type in ("MultiLineString", "GeometryCollection"):
        parts: list = []
        for part in geom.geoms:
            parts.extend(split_line_parts(part))
        return parts
    if geom.geom_type in ("LineString", "LinearRing"):
        return [geom]
    return []


def build_lines_by_tag(
        ways, boundaries,
        entity_id_by_way: dict[int, str],
        way_tags) -> dict[str, dict[str, list[list[list[float]]]]]:
    """Export each deduped OSM way once per borough it intersects.

    A way that crosses a borough boundary is emitted (clipped) into *every*
    intersecting borough's file, not just its owner's, so concatenating the
    per-borough slices reconstructs the whole in-London way and leaves no gap
    at borough borders. Each slice is clipped to that borough's boundary (not
    the union) and split into single LineStrings; coords are rounded to 5 dp.
    Only the owner tag falls back to the full way when the clip leaves nothing,
    so every street entity — scored or not — keeps at least one line; non-owner
    tags with an empty clip emit nothing (never a duplicated full way). Lines
    are keyed by the spatial street entity id, not the raw name.
    """
    lines_by_tag: dict[str, dict[str, list[list[list[float]]]]] = {
        tag: {} for tag in boundaries}
    for i, (owner_tag, _name, line) in enumerate(ways):
        eid = entity_id_by_way[i]
        for tag in way_tags[i]:
            boundary = boundaries.get(tag)
            measured = line if boundary is None else line.intersection(boundary)
            parts = split_line_parts(measured)
            if not parts and tag == owner_tag:
                parts = split_line_parts(line)
            target = lines_by_tag.setdefault(tag, {})
            for part in parts:
                simplified = part.simplify(
                    LINE_SIMPLIFY, preserve_topology=False)
                coords = [[round(x, LINE_DP), round(y, LINE_DP)]
                          for x, y in simplified.coords]
                if len(coords) >= 2:
                    target.setdefault(eid, []).append(coords)
    return lines_by_tag


def _group_venues_by_street(df: pd.DataFrame) -> dict[str, list[dict]]:
    """Independent venues with a street + numeric location, grouped by entity id.

    Chains are excluded (the index is independents-only). Venues whose
    cuisine is unknown are kept with `family`/`specific` null so the UI can
    still show them (grey). Coordinates are rounded to 6 dp. Grouping uses the
    spatial ``street_id`` (not the raw name) so same-named streets stay apart.
    """
    df = df[~df["chain"].fillna(False)].copy()
    df["lat"] = pd.to_numeric(df["lat"], errors="coerce")
    df["lon"] = pd.to_numeric(df["lon"], errors="coerce")
    df = df[df["street_id"].notna() & df["lat"].notna() & df["lon"].notna()]
    df["street_id"] = df["street_id"].astype(str).str.strip()
    df = df[df["street_id"] != ""]

    def opt(v):
        return None if pd.isna(v) else str(v)

    def txt(v):
        return "" if pd.isna(v) else str(v)

    out: dict[str, list[dict]] = {}
    for street_id, g in df.groupby("street_id", sort=False):
        out[str(street_id)] = [
            {
                "name": txt(r.get("name")),
                "lat": round(float(r["lat"]), 6),
                "lon": round(float(r["lon"]), 6),
                "family": opt(r.get("family")),
                "specific": opt(r.get("specific")),
                "source": txt(r.get("source")),
                "cuisine_source": txt(r.get("cuisine_source")),
            }
            for r in g.to_dict("records")
        ]
    return out


def build_venues_by_tag(
        union: pd.DataFrame, tags: list[str]) -> dict[str, dict[str, list[dict]]]:
    """Independent venues grouped per borough, then by street.

    Each deduped venue row already carries the `borough_tag` of the borough it
    was assigned to, so the per-tag maps partition the venue set.
    """
    return {
        tag: _group_venues_by_street(union[union["borough_tag"] == tag])
        for tag in tags
    }


def build_features_by_tag(ways, tolerance: float, dp: int,
                          entity_id_by_way: dict[int, str],
                          entities: dict[str, dict]) -> dict[str, list[dict]]:
    """Simplify each line, buffer it into a ribbon, grouped per borough.

    Only the ribbon identity travels with the geometry; stats, the cuisine mix
    and the venue sample now live once in `london.json.streets`, so each
    feature's properties are stripped to `id`, `name`, `label`, `borough`,
    `borough_tag`.
    """
    features_by_tag: dict[str, list[dict]] = {}
    for i, (tag, _name, line) in enumerate(ways):
        eid = entity_id_by_way[i]
        simplified = line.simplify(tolerance, preserve_topology=False)
        ring = export_viz.ribbon(list(simplified.coords))
        if ring is None:
            continue
        entity = entities[eid]
        features_by_tag.setdefault(tag, []).append({
            "type": "Feature",
            "geometry": {
                "type": "Polygon",
                "coordinates": [
                    [[round(x, dp), round(y, dp)] for x, y in ring_coords]
                    for ring_coords in ring
                ],
            },
            "properties": {
                "id": eid,
                "name": entity["name"],
                "label": entity["label"],
                "borough": display_name(tag),
                "borough_tag": tag,
            },
        })
    return features_by_tag


def build_index(tags: list[str], entities: dict[str, dict], stats: dict,
                totals: dict, stats_by_borough: dict,
                families_fine: dict[str, str], rarity: dict,
                length_by_street: dict[str, float],
                venue_counts: dict[str, int], union: pd.DataFrame,
                boundaries: dict, min_n: int, min_length_m: float) -> dict:
    """Build the global `london.json` index: search/stats, no geometry.

    Street keys are spatial entity ids: the union of every entity carried by an
    OSM way, every id that has diversity stats and every id that has venues.
    Stats-only streets (name absent from the OSM ways) use the plain name as
    their id. Each entry carries both the display `name` and a disambiguating
    `label` (e.g. ``High Street (N8)``) for split names. The `rarity` block
    carries the city-wide bits/meanBits weight maps (fine labels and families)
    for the rarity-weighted diversity metric.
    """
    borough_tags = street_borough_tags(entities, union)

    ids = set(entities) | set(stats) | set(borough_tags)
    streets: dict[str, dict] = {}
    for eid in ids:
        st = stats.get(eid)
        entity = entities.get(eid)
        name = entity["name"] if entity else str(eid)
        label = entity["label"] if entity else str(eid)
        streets[eid] = {
            "name": name,
            "label": label,
            "boroughs": sorted(borough_tags.get(eid, set())),
            "n": int(st.get("n", 0)) if st else 0,
            "kinds": int(st.get("kinds", 0)) if st else 0,
            "simpson": st.get("simpson", 0) if st else 0,
            "shannon": st.get("shannon", 0) if st else 0,
            "mix": st.get("mix", {}) if st else {},
            "mix_fine": st.get("mix_fine", {}) if st else {},
            "length_m": round(length_by_street.get(eid, 0.0), 1),
            "sample": st.get("sample", []) if st else [],
            "venues": int(venue_counts.get(eid, 0)),
        }

    families = sorted({k for v in stats.values() for k in v.get("mix", {})})

    # stable map fit: union of every loaded borough boundary
    minx = miny = math.inf
    maxx = maxy = -math.inf
    for boundary in boundaries.values():
        if boundary is None:
            continue
        b_minx, b_miny, b_maxx, b_maxy = boundary.bounds
        minx, miny = min(minx, b_minx), min(miny, b_miny)
        maxx, maxy = max(maxx, b_maxx), max(maxy, b_maxy)
    bbox = None if minx == math.inf else [miny, minx, maxy, maxx]

    return {
        "area": f"London ({len(tags)} "
                f"borough{'s' if len(tags) != 1 else ''})",
        "boroughs": [
            {"tag": t, "name": display_name(t), "file": f"borough_{t}.json"}
            for t in tags
        ],
        "overviewFile": "overview.json",
        "minN": min_n,
        "minLengthM": min_length_m,
        "stats": totals,
        "statsByBorough": stats_by_borough,
        "families": families,
        "familiesFine": families_fine,
        "rarity": rarity,
        "bbox": bbox,
        "streets": streets,
    }


def build_pmtiles(
        out_path: Path,
        lines_by_tag: dict[str, dict[str, list[list[list[float]]]]],
        streets: dict[str, dict],
        min_n: int,
        min_length_m: float,
        min_zoom: int,
        max_zoom: int) -> tuple[bool, int, int]:
    """Write every street line to a PMTiles vector archive via GDAL.

    One feature per street entity (a LineString, or a MultiLineString when the
    street spans several borough slices), layer name ``streets``. Duplicate
    segments (the same street coords appearing in more than one borough file)
    are kept once; distinct slices are all kept so cross-borough streets stay
    whole. Properties are ``id`` (street entity id), ``boroughs`` (pipe-joined
    tags) and ``rankable`` (1/0, using the same filter as the index ranking).

    Returns ``(produced, n_features, n_lines)``. Missing ``ogr2ogr`` or the
    PMTiles driver is a warning, not an error: ``produced`` is False and the
    caller must not advertise the file in the index.
    """
    if shutil.which("ogr2ogr") is None:
        print("WARNING: ogr2ogr not found on PATH; skipping PMTiles "
              "generation (install GDAL with the PMTiles driver)")
        return False, 0, 0

    by_id: dict[str, list[list[list[float]]]] = {}
    seen: set[tuple] = set()
    for tag in lines_by_tag:
        for eid, segs in lines_by_tag[tag].items():
            bucket = by_id.setdefault(eid, [])
            for seg in segs:
                key = (eid, tuple((round(x, 7), round(y, 7)) for x, y in seg))
                if key in seen:
                    continue
                seen.add(key)
                bucket.append(seg)

    features: list[dict] = []
    n_lines = 0
    for eid, segs in by_id.items():
        if not segs:
            continue
        st = streets.get(eid, {})
        length_m = st.get("length_m", 0.0) or 0.0
        is_rankable = (
            int(st.get("n", 0)) >= min_n
            and not (0 < length_m < min_length_m))
        geometry = (
            {"type": "LineString", "coordinates": segs[0]}
            if len(segs) == 1
            else {"type": "MultiLineString", "coordinates": segs}
        )
        features.append({
            "type": "Feature",
            "properties": {
                "id": str(eid),
                "boroughs": "|".join(st.get("boroughs", [])),
                "rankable": 1 if is_rankable else 0,
            },
            "geometry": geometry,
        })
        n_lines += len(segs)

    if not features:
        print("WARNING: no street lines to tile; skipping PMTiles generation")
        return False, 0, 0

    collection = {"type": "FeatureCollection", "features": features}
    with tempfile.TemporaryDirectory(prefix="streets_pmtiles_") as tmpdir:
        geojson_path = Path(tmpdir) / "streets.geojson"
        geojson_path.write_text(
            json.dumps(collection, separators=(",", ":")))
        cmd = [
            "ogr2ogr", "-f", "PMTiles", str(out_path), str(geojson_path),
            "-nln", "streets",
            "-dsco", f"MINZOOM={min_zoom}",
            "-dsco", f"MAXZOOM={max_zoom}",
            "-dsco", "TYPE=overlay",
        ]
        print("PMTiles: " + " ".join(cmd))
        try:
            proc = subprocess.run(
                cmd, check=True, capture_output=True, text=True)
        except FileNotFoundError:
            print("WARNING: ogr2ogr disappeared while running; skipping "
                  "PMTiles generation")
            return False, 0, 0
        except subprocess.CalledProcessError as exc:
            stderr = (exc.stderr or "").strip()
            print("WARNING: PMTiles generation failed (GDAL PMTiles driver "
                  "missing or ogr2ogr error); skipping")
            if stderr:
                for line in stderr.splitlines():
                    print(f"    {line}")
            return False, 0, 0

    warning = (proc.stderr or "").strip()
    if warning:
        for line in warning.splitlines():
            print(f"PMTiles warning: {line}")

    size = out_path.stat().st_size if out_path.exists() else 0
    print(f"PMTiles: layer=streets, zoom {min_zoom}-{max_zoom}, "
          f"{len(features)} features / {n_lines} line segments, "
          f"{size / 1024 / 1024:.2f} MB -> {out_path}")
    return True, len(features), n_lines


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tags", default="all",
                    help="comma-separated borough tags, or 'all' for every "
                         "registered tag with a venues/venues_merged CSV")
    ap.add_argument("--outdir", default="webapp/static/data",
                    help="directory for london.json + borough_<tag>.json + "
                         "overview.json")
    ap.add_argument("--venues-out", default="results/london_venues.csv")
    ap.add_argument("--streets-out", default="results/london_streets.csv")
    ap.add_argument("--min-n", type=int, default=6,
                    help="minimum venues for a street to be ranked")
    ap.add_argument("--min-length-m", type=float, default=200.0,
                    help="minimum OSM length (m) for a street to be ranked; "
                         "streets with unknown length (0) stay rankable")
    ap.add_argument("--per-borough-mb", type=float, default=3.0,
                    help="simplify each borough file until that file fits")
    ap.add_argument("--overview-mb", type=float, default=4.0,
                    help="advisory size budget for overview.json (rankable "
                         "street lines); exceeding it warns but the exact "
                         "per-borough streetLines are still written")
    ap.add_argument("--max-mb", type=float, default=16.0,
                    help="soft warning threshold for the summed payload "
                         "(does not fail the run)")
    ap.add_argument("--include-features", action="store_true",
                    help="also emit the legacy buffered ribbon `features` "
                         "array in each borough file (unused by the current "
                         "webapp; off by default for a much smaller payload)")
    ap.add_argument("--pmtiles", action=argparse.BooleanOptionalAction,
                    default=True,
                    help="write a PMTiles vector archive of every street line "
                         "(layer `streets`; properties id, boroughs, "
                         "rankable) alongside the index; --no-pmtiles "
                         "disables it and removes any existing archive")
    ap.add_argument("--pmtiles-name", default="streets.pmtiles",
                    help="PMTiles filename written into --outdir")
    ap.add_argument("--pmtiles-min-zoom", type=int, default=9,
                    help="PMTiles minimum zoom (GDAL MINZOOM dataset option)")
    ap.add_argument("--pmtiles-max-zoom", type=int, default=14,
                    help="PMTiles maximum zoom (GDAL MAXZOOM dataset option)")
    ap.add_argument("--cuisine-edits", default=None,
                    help="verified web-search cuisine edits applied to every "
                         "per-borough frame before combining; defaults to the "
                         "PII-minimal results/cuisine_overrides.csv, falling "
                         "back to results/cuisine_changes.csv when absent")
    ap.add_argument("--no-cuisine-edits", action="store_true",
                    help="ignore the cuisine edits file even if it exists")
    ap.add_argument("--cuisine-edits-skip-review", action="store_true",
                    help="apply only edits whose needs_review is false")
    ap.add_argument("--cuisine-audit-out",
                    default="results/cuisine_edits_applied.csv",
                    help="write the applied edit rows here for auditing")
    args = ap.parse_args()

    if args.tags.strip().casefold() == "all":
        tags = completed_tags()
        skipped = [tag for tag in BOROUGHS if tag not in tags]
        if skipped:
            print("registered tags skipped for lack of data: "
                  + ", ".join(skipped))
    else:
        tags = [t.strip() for t in args.tags.split(",") if t.strip()]
    if not tags:
        ap.error("--tags resolved to no boroughs with data")
    unknown = [t for t in tags if t not in BOROUGHS]
    if unknown:
        raise SystemExit(f"unknown borough tag(s): {', '.join(unknown)} "
                         f"(known: {', '.join(BOROUGHS)})")

    cuisine_edits = None
    if not args.no_cuisine_edits:
        if args.cuisine_edits:
            edits_path = Path(args.cuisine_edits)
        else:
            overrides_path = Path("results/cuisine_overrides.csv")
            edits_path = (overrides_path if overrides_path.exists()
                          else Path("results/cuisine_changes.csv"))
        if edits_path.exists():
            cuisine_edits = pd.read_csv(edits_path)
            if (args.cuisine_edits_skip_review
                    and "needs_review" in cuisine_edits.columns):
                n_edits = len(cuisine_edits)
                cuisine_edits = cuisine_edits[
                    ~cuisine_edits["needs_review"].map(_truthy)].copy()
                print(f"cuisine edits: skipped {n_edits - len(cuisine_edits)} "
                      f"needs_review rows")
            print(f"cuisine edits: {len(cuisine_edits)} rows from {edits_path}")
        else:
            print(f"WARNING: cuisine edits file not found at {edits_path}; "
                  "continuing without web cuisine edits")

    frames = [load_venues(tag) for tag in tags]
    edit_totals = {key: 0 for key in CUISINE_EDIT_SUMMARY_KEYS}
    if cuisine_edits is not None:
        # Pre-flag chains on the undeduped union so an edit can never overwrite
        # a chain venue, including a brand that only becomes a chain when the
        # boroughs are combined. The real union flags are recomputed below.
        probe = analyze.flag_chains(pd.concat(frames, ignore_index=True))
        chain_mask = probe["chain"].fillna(False).to_numpy()
        # canonical specific -> family from the unedited venues, used to give
        # an edit that names a cuisine but no family (literal "unknown") one
        canonical_family = export_viz.canonical_families(
            probe[probe["family"].notna()])
        offset = 0
        for i, (tag, frame) in enumerate(zip(tags, frames)):
            frame = frame.copy()
            frame["chain"] = chain_mask[offset:offset + len(frame)]
            offset += len(frame)
            frame, edit_summary = apply_cuisine_edits(
                frame, cuisine_edits, canonical_family)
            frames[i] = frame
            for key in CUISINE_EDIT_SUMMARY_KEYS:
                edit_totals[key] += edit_summary[key]
            print(f"cuisine edits [{tag}]: " + ", ".join(
                f"{key}={edit_summary[key]}"
                for key in CUISINE_EDIT_SUMMARY_KEYS))
        print("cuisine edits total (per-borough sums; a venue duplicated "
              "across borough frames can be counted more than once): " + ", ".join(
                  f"{key}={edit_totals[key]}"
                  for key in CUISINE_EDIT_SUMMARY_KEYS))
        if edit_totals["chain_skipped"]:
            print(f"WARNING: {edit_totals['chain_skipped']} edit row(s) hit "
                  "chain venues and were skipped")
        web_rows = sum(
            int((frame["cuisine_source"].astype(str).str.casefold() == "web")
                .sum())
            for frame in frames)
        print(f"cuisine_source == 'web' rows (per-borough frames): {web_rows}")

    union = pd.concat(frames, ignore_index=True)
    n_before = len(union)
    union = dedupe_union(union)
    n_after = len(union)
    union = analyze.flag_chains(union)

    # city-wide rarity weights for the rarity-weighted diversity metric: the
    # universe mirrors export_viz.stats_from_df's scoring filter (which only
    # reads chain/family/specific below), so compute it once, here.
    rarity_weights = compute_rarity_weights(union)

    # load street geometry once; the per-attempt loop only re-simplifies it
    elements_by_tag = {}
    boundaries = {}
    for tag in tags:
        boundaries[tag] = export_viz.load_boundary(tag)
        streets_path = DATA / f"osm_streets_{tag}.json"
        if not streets_path.exists():
            raise FileNotFoundError(
                f"missing OSM streets file for {tag!r}: {streets_path}")
        elements_by_tag[tag] = json.loads(streets_path.read_text()).get(
            "elements", [])
    ways, way_tags = load_ways(tags, elements_by_tag, boundaries)

    # Cluster same-named OSM ways into spatial street entities (so every
    # "High Street" is its own street) and assign each venue to the nearest
    # cluster. Labels disambiguate split names (e.g. "High Street (N8)").
    entities, entity_id_by_way = cluster_ways(ways, way_tags)
    # Re-match generic first-substring hits ("High Street") to the longest
    # whole street name actually present in the address ("Shoreditch High
    # Street"), then snap the corrected names to spatial entities.
    union = rematch_address_streets(union, ways)
    id_by_name = ids_by_name(entities)
    union = assign_street_ids(union, entities, id_by_name)
    assign_labels(union, entities)
    split_names = {name: ids for name, ids in id_by_name.items() if len(ids) > 1}
    print(f"street entities: {len(entities)} from {len(id_by_name)} names "
          f"({len(split_names)} names split into multiple entities)")

    venues_out = Path(args.venues_out)
    venues_out.parent.mkdir(parents=True, exist_ok=True)
    union.to_csv(venues_out, index=False)
    print(f"tags: {len(tags)} ({', '.join(tags)})")
    print(f"venues: {n_before} -> {n_after} after cross-borough dedupe")
    if cuisine_edits is not None:
        web_mask = (union["cuisine_source"].astype(str).str.casefold()
                    == "web")
        print(f"cuisine_source == 'web' venues in union: "
              f"{int(web_mask.sum())}")
        audit_out = Path(args.cuisine_audit_out)
        audit_out.parent.mkdir(parents=True, exist_ok=True)
        audit = union.loc[web_mask].rename(columns={
            "web_prev_family": "prev_family",
            "web_prev_specific": "prev_specific",
            "family": "new_family",
            "specific": "new_specific",
        })
        audit_cols = ["name", "borough_tag", "street", "fsq_place_id",
                      "prev_family", "prev_specific", "new_family",
                      "new_specific", "web_conf", "web_needs_review",
                      "web_src"]
        audit[audit_cols].to_csv(audit_out, index=False)
        print(f"cuisine edit audit: {len(audit)} rows -> {audit_out}")

    # global per-street stats: chains removed once across all boroughs. Keep
    # every street stats_from_df returns (n >= 2); ranking is re-derived below
    # once each street's length is known (stats_from_df pre-ranks at n >= 6).
    # Grouping by the spatial street_id keeps same-named streets apart.
    gstats, gtotals, gfamilies_fine = export_viz.stats_from_df(
        union, group_col="street_id")
    stats = dict(gstats)
    families_fine = dict(gfamilies_fine)

    # per-borough totals (re-flag chains within each borough to match the
    # existing per-borough pipeline output)
    stats_by_borough: dict[str, dict] = {}
    for tag, frame in zip(tags, frames):
        bdf = analyze.flag_chains(frame.copy())
        _, btotals, bfam_fine = export_viz.stats_from_df(bdf)
        stats_by_borough[tag] = btotals
        for spec, fam in bfam_fine.items():
            families_fine.setdefault(spec, fam)

    # venue points + per-borough line geometry for the searchable street
    # explorer. Both are independent of the ribbon-simplification loop below,
    # so build them once and reuse across every simplify attempt.
    venues_by_tag = build_venues_by_tag(union, tags)
    venues_by_street_counts: dict[str, int] = {}
    for tag_venues in venues_by_tag.values():
        for street_id, rows in tag_venues.items():
            venues_by_street_counts[street_id] = (
                venues_by_street_counts.get(street_id, 0) + len(rows))

    # --------------------------------------------------- length normalisation
    # A street is split over many OSM ways; sum the (deduped, boundary-
    # intersecting) way lengths into one length per *entity*. Ways that run
    # past the borough edge are clipped to the union of the five boundaries, so
    # only the in-area portion is measured (the drawn ribbon keeps the full
    # geometry). If no boundary loaded, fall back to full way lengths.
    borough_geoms = [b for b in boundaries.values() if b is not None]
    union_boundary = unary_union(borough_geoms) if borough_geoms else None
    length_by_street: dict[str, float] = {}
    for i, (_tag, _name, line) in enumerate(ways):
        eid = entity_id_by_way[i]
        measured = line if union_boundary is None else line.intersection(
            union_boundary)
        length_by_street[eid] = length_by_street.get(eid, 0.0) + line_length_m(
            measured)

    lines_by_tag = build_lines_by_tag(
        ways, boundaries, entity_id_by_way, way_tags)
    print(f"street lines: {sum(len(v) for v in lines_by_tag.values())} "
          f"per-borough street entries, "
          f"{sum(len(segs) for v in lines_by_tag.values() for segs in v.values())}"
          f" segments")
    print(f"venuesByStreet: "
          f"{sum(len(v) for v in venues_by_tag.values())} "
          f"per-borough street entries, "
          f"{sum(venues_by_street_counts.values())} venues")

    # guard: street mixes should only hold labels the weight maps know (both
    # sides derive from the same union); any straggler falls back to weight 1.
    missing_labels = sorted(
        {label for v in stats.values() for label in v["mix_fine"]
         if label not in rarity_weights["fine"]["bits"]}
        | {label for v in stats.values() for label in v["mix"]
           if label not in rarity_weights["family"]["bits"]})
    if missing_labels:
        print(f"WARNING: {len(missing_labels)} cuisine label(s) missing from "
              f"the rarity weight maps (weight 1.0 fallback): "
              f"{', '.join(missing_labels)}")

    for street, v in stats.items():
        length_m = round(length_by_street.get(street, 0.0), 1)
        v["length_m"] = length_m
        v["length_km"] = length_m / 1000.0
        v["venues_per_100m"] = (round(v["n"] / (length_m / 100.0), 3)
                                if length_m > 0 else None)
        v["kinds_per_100m"] = (round(v["kinds"] / (length_m / 100.0), 3)
                               if length_m > 0 else None)
        v["simpson_unbiased"] = (
            round(v["simpson"] * v["n"] / (v["n"] - 1), 3)
            if v["n"] >= 2 else 0)
        rarefied = rarefied_richness(list(v["mix"].values()), m=12)
        v["kinds_rarefied_12"] = None if rarefied is None else round(rarefied, 2)
        rarity_fine, surprise_fine = rarity_metrics(
            v["mix_fine"], rarity_weights["fine"])
        rarity_family, surprise_family = rarity_metrics(
            v["mix"], rarity_weights["family"])
        v["rarity_fine"] = round(rarity_fine, 3)
        v["surprise_fine"] = round(surprise_fine, 2)
        v["rarity_family"] = round(rarity_family, 3)
        v["surprise_family"] = round(surprise_family, 2)

    def rankable(v: dict) -> bool:
        """n >= min_n and not a known-too-short street (unknown length ok)."""
        length_m = v["length_m"]
        return v["n"] >= args.min_n and not (
            0 < length_m < args.min_length_m)

    # re-derive raw ranks now that lengths are known: stats_from_df pre-ranks
    # every street at n >= 6, so too-short streets must be demoted back to 0.
    for v in stats.values():
        v["rank"] = 0
    ranked_names = sorted(
        (s for s, v in stats.items() if rankable(v)),
        key=lambda s: -stats[s]["simpson"],
    )
    for rank, street in enumerate(ranked_names, start=1):
        stats[street]["rank"] = rank
    n_rankable = len(ranked_names)
    print(f"ranking filter: n >= {args.min_n}, length 0 (unknown) or "
          f">= {args.min_length_m:g} m")
    print(f"rankable streets: {n_rankable}/{len(stats)} with stats")

    # OLS: simpson = a + b * ln(length_km) over rankable, length-known streets.
    fit_pts = [(v["length_m"], v["simpson"]) for v in stats.values()
               if rankable(v) and v["length_m"] > 0]
    fit: tuple[float, float] | None = None
    if len(fit_pts) >= 2:
        xs = np.log(np.array([p[0] for p in fit_pts], dtype=float) / 1000.0)
        ys = np.array([p[1] for p in fit_pts], dtype=float)
        slope, intercept = np.polyfit(xs, ys, 1)
        fit = (float(intercept), float(slope))
    print("length fit simpson ~ ln(km): "
          + (f"intercept={fit[0]:.3f} slope={fit[1]:.3f} "
             f"on {len(fit_pts)} streets" if fit else "unavailable (<2 points)"))

    for v in stats.values():
        if v["length_m"] > 0 and fit is not None:
            expected = fit[0] + fit[1] * math.log(v["length_km"])
            v["simpson_expected_length"] = round(expected, 3)
            v["simpson_length_ratio"] = (round(v["simpson"] / expected, 3)
                                         if expected > 0.05 else None)
        else:
            v["simpson_expected_length"] = None
            v["simpson_length_ratio"] = None

    for v in stats.values():
        v["rank_length_adjusted"] = 0
        v["rank_density"] = 0
        v["rank_rarity"] = 0
    adjusted = sorted(
        (s for s, v in stats.items()
         if rankable(v) and v.get("simpson_length_ratio") is not None),
        key=lambda s: -stats[s]["simpson_length_ratio"])
    for rank, street in enumerate(adjusted, start=1):
        stats[street]["rank_length_adjusted"] = rank
    densest = sorted(
        (s for s, v in stats.items()
         if rankable(v) and v.get("kinds_per_100m") is not None),
        key=lambda s: -stats[s]["kinds_per_100m"])
    for rank, street in enumerate(densest, start=1):
        stats[street]["rank_density"] = rank
    rarest = sorted(
        (s for s, v in stats.items() if rankable(v)),
        key=lambda s: -stats[s]["rarity_fine"])
    for rank, street in enumerate(rarest, start=1):
        stats[street]["rank_rarity"] = rank

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    per_borough_bytes = args.per_borough_mb * 1024 * 1024
    overview_max_bytes = args.overview_mb * 1024 * 1024
    max_bytes = args.max_mb * 1024 * 1024  # soft total warning only

    # the index (stats, search strings, families) does not depend on ribbon
    # simplification, so serialise it once and reuse its byte count each try.
    index = build_index(tags, entities, stats, gtotals, stats_by_borough,
                        families_fine, rarity_weights, length_by_street,
                        venues_by_street_counts, union, boundaries,
                        args.min_n, args.min_length_m)

    # PMTiles context geometry: every street line (rankable or not). Generate
    # it *before* the index is serialised so `pmtiles` advertises a real file.
    pmtiles_path = outdir / args.pmtiles_name
    if args.pmtiles:
        produced, _n_feat, _n_lines = build_pmtiles(
            pmtiles_path, lines_by_tag, index["streets"],
            args.min_n, args.min_length_m,
            args.pmtiles_min_zoom, args.pmtiles_max_zoom)
        if produced:
            index["pmtiles"] = args.pmtiles_name
    elif pmtiles_path.exists():
        pmtiles_path.unlink()
        print(f"PMTiles: removed existing {pmtiles_path} (--no-pmtiles)")

    index_text = json.dumps(index, separators=(",", ":"))
    index_bytes = len(index_text.encode("utf-8"))

    # per-attempt: re-simplify the ribbons only; lines + venues are fixed.
    # Each borough independently takes the first (finest) attempt whose own
    # serialised file fits --per-borough-mb; the loop stops once every tag is
    # settled. A borough that never fits falls back to the coarsest attempt.
    attempts: list[tuple[float, int, dict[str, list[dict]],
                         dict[str, str], dict[str, int]]] = []
    chosen_attempt: dict[str, int] = {}
    for tolerance, dp in SIMPLIFY_ATTEMPTS:
        features_by_tag = (
            build_features_by_tag(ways, tolerance, dp, entity_id_by_way,
                                  entities)
            if args.include_features else {})
        borough_texts: dict[str, str] = {}
        borough_sizes: dict[str, int] = {}
        for tag in tags:
            payload = {
                "tag": tag,
                "name": display_name(tag),
                # `features` is legacy buffered ribbon geometry: the current
                # webapp draws the city map from `streetLines`, so including
                # it only bloats the payload. Emit it only on request.
                "streetLines": lines_by_tag.get(tag, {}),
                "venuesByStreet": venues_by_tag.get(tag, {}),
            }
            if args.include_features:
                payload["features"] = features_by_tag.get(tag, [])
            text = json.dumps(payload, separators=(",", ":"))
            borough_texts[tag] = text
            borough_sizes[tag] = len(text.encode("utf-8"))
        attempts.append(
            (tolerance, dp, features_by_tag, borough_texts, borough_sizes))
        for tag in tags:
            if (tag not in chosen_attempt
                    and borough_sizes[tag] <= per_borough_bytes):
                chosen_attempt[tag] = len(attempts) - 1
        total = index_bytes + sum(borough_sizes.values())
        print(f"try simplify={tolerance} dp={dp}: "
              f"{total / 1024 / 1024:.1f} MB total, largest borough "
              f"{max(borough_sizes.values()) / 1024 / 1024:.1f} MB")
        if len(chosen_attempt) == len(tags):
            break

    assert attempts
    for tag in tags:
        chosen_attempt.setdefault(tag, len(attempts) - 1)
    chosen_texts = {tag: attempts[chosen_attempt[tag]][3][tag] for tag in tags}
    chosen_sizes = {tag: attempts[chosen_attempt[tag]][4][tag] for tag in tags}
    chosen_features = {
        tag: attempts[chosen_attempt[tag]][2].get(tag, []) for tag in tags}

    for tag in tags:
        if chosen_sizes[tag] > per_borough_bytes:
            print(f"WARNING: {tag} is "
                  f"{chosen_sizes[tag] / 1024 / 1024:.2f} MB after the "
                  f"coarsest simplification (budget "
                  f"{args.per_borough_mb} MB; not fatal)")

    # overview.json: rankable streets only, merged and deduped across boroughs
    # by street id. Reuse the per-borough `streetLines` segments *exactly* —
    # they are already simplified with LINE_SIMPLIFY/LINE_DP and rounded — so
    # the coloured overlay core matches the full lines by construction. No
    # extra simplification here.
    rankable_lines: dict[str, list[list[list[float]]]] = {}
    seen_lines: dict[str, set[tuple]] = {}
    for tag in tags:
        for eid, segs in lines_by_tag.get(tag, {}).items():
            st = stats.get(eid)
            if st is None or not rankable(st):
                continue
            bucket = rankable_lines.setdefault(eid, [])
            seen = seen_lines.setdefault(eid, set())
            for seg in segs:
                key = tuple((round(x, 7), round(y, 7)) for x, y in seg)
                if key in seen:
                    continue
                seen.add(key)
                bucket.append(seg)

    overview = {"streetLines": rankable_lines}
    overview_bytes = len(
        json.dumps(overview, separators=(",", ":")).encode("utf-8"))
    if overview_bytes > overview_max_bytes:
        print(f"WARNING: overview.json is "
              f"{overview_bytes / 1024 / 1024:.2f} MB, over the advisory "
              f"--overview-mb {args.overview_mb} MB (exact geometry kept)")

    index_path = outdir / "london.json"
    overview_path = outdir / "overview.json"
    index_path.write_text(index_text)
    overview_path.write_text(
        json.dumps(overview, separators=(",", ":")))
    for tag, text in chosen_texts.items():
        (outdir / f"borough_{tag}.json").write_text(text)

    total = index_bytes + overview_bytes + sum(chosen_sizes.values())
    n_ranked = n_rankable
    n_features = sum(len(f) for f in chosen_features.values())
    if total > max_bytes:
        print(f"WARNING: summed payload is {total / 1024 / 1024:.1f} MB "
              f"(soft threshold --max-mb {args.max_mb} MB; not fatal)")
    # correctness: every council has a file and a boroughs entry
    for tag in tags:
        assert (outdir / f"borough_{tag}.json").exists(), tag
        assert any(b["tag"] == tag for b in index["boroughs"]), tag
    # correctness: every ribbon's entity id is searchable in the index
    missing = {feat["properties"]["id"]
               for feats in chosen_features.values() for feat in feats}
    missing -= index["streets"].keys()
    if missing:
        print(f"WARNING: {len(missing)} feature street id(s) missing from "
              f"the index, e.g. {sorted(missing)[:5]}")
    # correctness: every streetLines / venuesByStreet key is in the index
    geom_keys = set()
    for tag in tags:
        geom_keys |= set(lines_by_tag.get(tag, {}))
        geom_keys |= set(venues_by_tag.get(tag, {}))
    missing_geom = geom_keys - index["streets"].keys()
    if missing_geom:
        print(f"WARNING: {len(missing_geom)} geometry street id(s) missing "
              f"from the index, e.g. {sorted(missing_geom)[:5]}")

    print(f"features: {n_features}")
    print(f"streets in index: {len(index['streets'])}")
    print(f"streets with stats: {len(stats)} ({n_ranked} rankable)")
    print("chosen simplification (per borough):")
    for tag in tags:
        tolerance, dp = attempts[chosen_attempt[tag]][:2]
        print(f"  {tag}: tolerance={tolerance} deg, coords dp={dp}, "
              f"{chosen_sizes[tag] / 1024 / 1024:.2f} MB")
    print(f"overview: exact per-borough streetLines (no extra simplify), "
          f"{overview_bytes / 1024 / 1024:.2f} MB "
          f"({len(rankable_lines)} rankable streets)")
    print(f"  {index_path}: {index_bytes / 1024 / 1024:.2f} MB")
    print(f"  {overview_path}: {overview_bytes / 1024 / 1024:.2f} MB")
    for tag in tags:
        size = chosen_sizes[tag]
        print(f"  {outdir / f'borough_{tag}.json'}: "
              f"{size / 1024 / 1024:.2f} MB")
    print(f"  total: {total / 1024 / 1024:.2f} MB")
    if args.pmtiles and pmtiles_path.exists():
        pmtiles_size = pmtiles_path.stat().st_size
        print(f"  {pmtiles_path}: {pmtiles_size / 1024 / 1024:.2f} MB")
        print(f"  total incl. PMTiles: "
              f"{(total + pmtiles_size) / 1024 / 1024:.2f} MB")
    print(f"wrote {venues_out}")

    # ------------------------------------------------------ analysis table
    labels = {eid: entity["label"] for eid, entity in entities.items()}
    # same union as the index: OSM way tags ∪ venue borough tags, displayed as
    # borough names (so the CSV agrees with london.json's street boroughs).
    street_boroughs_union: dict[str, list[str]] = {
        eid: sorted(display_name(t) for t in btags)
        for eid, btags in street_borough_tags(entities, union).items()
    }
    rows = []
    for street_id, v in sorted(
        stats.items(),
        key=lambda kv: (kv[1].get("rank", 0) == 0, kv[1].get("rank", 0)),
    ):
        rows.append({
            # `street` is the human label (split names disambiguated); the
            # stable spatial key lives in `street_id`.
            "street": labels.get(street_id, street_id),
            "street_id": street_id,
            "boroughs": " + ".join(street_boroughs_union.get(street_id, [])),
            "n": v["n"],
            "kinds": v["kinds"],
            "simpson": v["simpson"],
            "shannon": v["shannon"],
            "effective_kinds": round(math.exp(v["shannon"]), 1),
            "length_m": v["length_m"],
            "venues_per_100m": v["venues_per_100m"],
            "kinds_per_100m": v["kinds_per_100m"],
            "simpson_unbiased": v["simpson_unbiased"],
            "simpson_expected_length": v["simpson_expected_length"],
            "simpson_length_ratio": v["simpson_length_ratio"],
            "kinds_rarefied_12": v["kinds_rarefied_12"],
            "rarity_simpson_fine": v["rarity_fine"],
            "surprise_bits_fine": v["surprise_fine"],
            "rarity_simpson_family": v["rarity_family"],
            "surprise_bits_family": v["surprise_family"],
            "top_mix": ", ".join(f"{k}:{c}"
                                 for k, c in list(v["mix"].items())[:6]),
            # blank rather than 0 for unranked streets, so numeric sorts do
            # not push them above the ranked ones. The JSON keeps 0.
            "rank_raw": v.get("rank", 0) or None,
            "rank_length_adjusted": v["rank_length_adjusted"] or None,
            "rank_density": v["rank_density"] or None,
            "rank_rarity": v["rank_rarity"] or None,
        })
    streets_out = Path(args.streets_out)
    streets_out.parent.mkdir(parents=True, exist_ok=True)
    streets_df = pd.DataFrame(rows)
    # nullable integers: ranked values stay integers, unranked stay empty
    for col in ("rank_raw", "rank_length_adjusted", "rank_density",
                "rank_rarity"):
        streets_df[col] = streets_df[col].astype("Int64")
    streets_df.to_csv(streets_out, index=False)
    n_with_length = sum(1 for v in stats.values() if v["length_m"] > 0)
    print(f"street lengths: {n_with_length}/{len(stats)} streets matched an "
          f"OSM length")
    print(f"wrote {streets_out}")

    def print_top(title: str, key: str) -> None:
        ranked_rows = sorted(
            ((s, v) for s, v in stats.items()
             if rankable(v) and v.get(key) is not None),
            key=lambda kv: -kv[1][key],
        )[:10]
        print(f"\ntop {len(ranked_rows)} {title}:")
        print(f"{'street':38}  {'n':>4}  {'len_m':>7}  {'value':>8}")
        for street_id, v in ranked_rows:
            street = labels.get(street_id, street_id)
            print(f"{street[:38]:38}  {v['n']:>4}  {v['length_m']:>7.0f}  "
                  f"{v[key]:>8.3f}")

    raw_top = sorted(
        ((s, v) for s, v in stats.items() if rankable(v)),
        key=lambda kv: kv[1].get("rank", 0))[:10]
    print(f"\ntop {len(raw_top)} raw Simpson:")
    print(f"{'street':38}  {'n':>4}  {'len_m':>7}  {'simpson':>8}")
    for street_id, v in raw_top:
        street = labels.get(street_id, street_id)
        print(f"{street[:38]:38}  {v['n']:>4}  {v['length_m']:>7.0f}  "
              f"{v['simpson']:>8.3f}")

    print_top("length-adjusted (simpson / expected)", "simpson_length_ratio")
    print_top("density (kinds / 100 m)", "kinds_per_100m")
    print_top("rarity-weighted (fine)", "rarity_fine")
    print_top("rarity-weighted (family)", "rarity_family")


if __name__ == "__main__":
    main()