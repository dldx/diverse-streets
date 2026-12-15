"""Export street-diversity GeoJSON for the LayerChart WebGL visualisation.

Joins per-street diversity stats to OSM street geometries, buffered into thin
polygons so GeoPath can draw them as ribbons. By default it uses the enriched
venues file (results/{tag}_venues_merged.csv) when present, falling back to the
raw FHRS+OSM file.

Output: webapp/src/lib/data/streets_{tag}.json (FeatureCollection).
"""
import argparse
import json
import math
from collections import Counter
from pathlib import Path

import pandas as pd
from shapely.geometry import LineString, Polygon
from shapely.ops import linemerge, orient, polygonize, unary_union

import analyze

# Literal placeholder the web-search resolver writes for "no conclusive answer";
# it is missing information, never a family or cuisine of its own.
UNKNOWN_LABEL = "unknown"


def canonical_families(known: pd.DataFrame) -> dict[str, str]:
    """One family per specific label: the ``familiesFine`` map.

    A specific can carry different families on different venues (the web
    edits record e.g. an Italian café as ``cafe_dessert``/``italian``), so
    taking the first pair seen made the map arbitrary (``dim sum`` came out
    as ``unknown``, ``tea`` as ``indian_south_asian``). The taxonomy's family
    wins when it knows the label (``analyze.specific_families``); otherwise
    the most common real family among the venues carrying it (ties broken
    alphabetically). The literal ``unknown`` placeholder never votes and is
    never a key.
    """
    taxonomy = analyze.specific_families()
    rows = known[known["specific"].notna() & known["family"].notna()]
    rows = rows[(rows["specific"] != UNKNOWN_LABEL)
                & (rows["family"] != UNKNOWN_LABEL)]
    votes: dict[str, Counter] = {}
    for spec, fam in rows[["specific", "family"]].itertuples(index=False):
        votes.setdefault(spec, Counter())[fam] += 1
    out: dict[str, str] = {}
    for spec in sorted(votes):
        if spec in taxonomy:
            out[spec] = taxonomy[spec]
        else:
            out[spec] = sorted(votes[spec].items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    return out

BBOX = (51.5560, -0.1160, 51.5730, -0.0980)  # overridden by --bbox
TAG = "finsbury_park"  # overridden by --tag
AREA_NAME = "Finsbury Park"
DATA = Path("data")
OUT = Path("webapp/src/lib/data/streets.json")

# metres -> degrees at roughly Islington's latitude
M_PER_DEG_LAT = 111_320.0
M_PER_DEG_LON = M_PER_DEG_LAT * math.cos(math.radians(51.545))
BUFFER_M = 9.0


def load_boundary(tag: str | None = None):
    path = DATA / f"osm_boundary_{tag or TAG}.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text())
    lines = []
    for el in data.get("elements", []):
        for member in el.get("members", []):
            if member.get("type") == "way" and member.get("geometry"):
                pts = [(g["lon"], g["lat"]) for g in member["geometry"]]
                if len(pts) >= 2:
                    lines.append(LineString(pts))
    if not lines:
        return None
    merged = linemerge(unary_union(lines))
    polys = [p.buffer(0) for p in polygonize(merged)]
    return unary_union(polys) if polys else None


def stats_from_df(df: pd.DataFrame,
                  group_col: str = "street") -> tuple[dict[str, dict], dict, dict[str, str]]:
    """Per-street diversity stats, grouped by `group_col`.

    `group_col` defaults to the raw street name, preserving the original
    per-borough export behaviour. `combine_boroughs.py` passes `street_id` so
    same-named but spatially distinct streets (e.g. every "High Street") get
    their own stats instead of being merged.
    """
    n_chains = int(df["chain"].fillna(False).sum()) if "chain" in df.columns else 0
    if "chain" in df.columns:
        df = df[~df["chain"].fillna(False)]
    known = df[df["family"].notna() & (df["family"] != "pub_bar")]
    provenance = (known["cuisine_source"].fillna("").astype(str)
                  if "cuisine_source" in known.columns else pd.Series([], dtype=str))
    totals = {
        "venuesTotal": int(len(df)),
        "venuesChains": n_chains,
        "venuesScored": int(len(known)),
        "coverage": round(len(known) / max(len(df), 1), 2),
        "cuisineFromFsq": int((provenance == "fsq").sum()),
    }
    # finest cuisine label per venue: the specific when we know it, else its family
    known = known.copy()
    known["label"] = known["specific"].fillna(known["family"])
    # specific -> family lookup for the webapp (to colour/filter fine labels)
    families_fine = canonical_families(known)

    # per-street venue sample: round-robin across cuisine families so a small
    # list showcases the street's variety, then fill the rest alphabetically
    MAX_SAMPLE = 12
    venues_by_street: dict[str, list[dict]] = {}
    for street, g in known.groupby(group_col):
        rows = g.sort_values("name").to_dict("records")
        by_fam: dict[str, list[dict]] = {}
        for r in rows:
            by_fam.setdefault(r["family"], []).append(r)
        fams = sorted(by_fam)
        sample, cursor = [], 0
        while len(sample) < MAX_SAMPLE and any(by_fam[f] for f in fams):
            fam = fams[cursor % len(fams)]
            cursor += 1
            if by_fam[fam]:
                sample.append(by_fam[fam].pop(0))
        venues_by_street[street] = [
            {"name": r["name"], "family": r["family"], "specific": r["specific"],
             "source": r["source"],
             "cuisine_source": "" if pd.isna(r.get("cuisine_source")) else r.get("cuisine_source")}
            for r in sample
        ]

    stats = {}
    for street, g in known.groupby(group_col):
        counts = Counter(g["family"])
        n = sum(counts.values())
        if n < 2:
            continue
        simpson = 1.0 - sum((c / n) ** 2 for c in counts.values())
        shannon = -sum((c / n) * math.log(c / n) for c in counts.values())
        stats[street] = {
            "n": int(n),
            "kinds": len(counts),
            "simpson": round(simpson, 3),
            "shannon": round(shannon, 3),
            "mix": {k: int(v) for k, v in counts.most_common()},
            "mix_fine": {k: int(v) for k, v in Counter(g["label"]).most_common()},
            "sample": venues_by_street.get(street, []),
        }
    ranked = sorted(
        [(s, v) for s, v in stats.items() if v["n"] >= 6],
        key=lambda kv: -kv[1]["simpson"],
    )
    for rank, (street, v) in enumerate(ranked, start=1):
        stats[street]["rank"] = rank
    return stats, totals, families_fine


def stats_by_street(venues_path: Path) -> tuple[dict[str, dict], dict, dict[str, str]]:
    return stats_from_df(pd.read_csv(venues_path))


def ribbon(line_coords: list[tuple[float, float]]) -> list[list[tuple[float, float]]] | None:
    """Buffer a street line into a thin polygon ring, exterior ring clockwise (d3-geo)."""
    if len(line_coords) < 2:
        return None
    line = LineString(line_coords)
    poly = line.buffer(BUFFER_M / M_PER_DEG_LAT, cap_style=2)  # metres approx in lat-degrees
    # a zero-length line (all points identical) buffers to an empty polygon;
    # leaving it in produces an empty ring, which crashes d3-geo's ring stream
    if not isinstance(poly, Polygon) or poly.is_empty:
        return None
    # d3-geo wants CLOCKWISE exterior rings (spherical convention; verified:
    # a CCW ring reads as the complement of the polygon — geoPath.area became
    # the whole projected viewport). The OSM wiki's RFC-7946 note is misleading
    # for d3-geo consumers.
    poly = orient(poly, sign=-1.0)
    ring = list(poly.exterior.coords)
    if len(ring) < 4:
        return None
    return [ring]


def main() -> None:
    global TAG, AREA_NAME, OUT
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="finsbury_park")
    ap.add_argument("--area", default=None, help="display name of the area")
    ap.add_argument("--venues", default=None,
                    help="venues CSV (default: merged if present, else raw)")
    args = ap.parse_args()
    TAG = args.tag
    if args.area:
        AREA_NAME = args.area
    OUT = Path(f"webapp/src/lib/data/streets_{TAG}.json")

    if args.venues:
        venues_path = Path(args.venues)
    else:
        merged = Path(f"results/{TAG}_venues_merged.csv")
        venues_path = merged if merged.exists() else Path(f"results/{TAG}_venues.csv")
    print(f"venues: {venues_path}")
    streets = json.loads((DATA / f"osm_streets_{TAG}.json").read_text())["elements"]
    stats, totals, families_fine = stats_by_street(venues_path)
    boundary = load_boundary()

    features = []
    for el in streets:
        name = el.get("tags", {}).get("name")
        coords = [(p["lon"], p["lat"]) for p in el.get("geometry") or []]
        ring = ribbon(coords)
        if not name or ring is None:
            continue
        # keep only ways inside the area (boundary if available, else bbox)
        line = LineString(coords)
        if boundary is not None:
            if not line.intersects(boundary):
                continue
        else:
            s, w, n, e = BBOX
            lats = [c[1] for c in coords]
            lons = [c[0] for c in coords]
            if max(lats) < s or min(lats) > n or max(lons) < w or min(lons) > e:
                continue
        st = stats.get(name, {})
        features.append({
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": ring},
            "properties": {
                "name": name,
                "n": st.get("n", 0),
                "kinds": st.get("kinds", 0),
                "simpson": st.get("simpson", 0),
                "shannon": st.get("shannon", 0),
                "mix": st.get("mix", {}),
                "mix_fine": st.get("mix_fine", {}),
                "rank": st.get("rank", 0),
                "sample": st.get("sample", []),
            },
        })

    families = sorted({k for f in features for k in f["properties"]["mix"]})
    payload = {
        "area": AREA_NAME,
        "families": families,
        "familiesFine": families_fine,
        "stats": totals,
        "features": features,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, separators=(",", ":")))
    print(f"Exported {len(features)} street ribbons ({len(stats)} streets with stats) -> {OUT}")


if __name__ == "__main__":
    main()