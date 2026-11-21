"""Export street-diversity GeoJSON for the LayerChart WebGL visualisation.

Joins per-street diversity stats (from results/finsbury_park_venues.csv) to
OSM street geometries (data/osm_streets.json), buffered into thin polygons so
GeoPath can extrude them as 3D ribbons.

Output: webapp/src/lib/data/streets.json (FeatureCollection).
"""
import json
import math
from collections import Counter
from pathlib import Path

import pandas as pd
from shapely.geometry import LineString, Polygon
from shapely.ops import orient

BBOX = (51.5560, -0.1160, 51.5730, -0.0980)
DATA = Path("data")
OUT = Path("webapp/src/lib/data/streets.json")

# metres -> degrees at Finsbury Park's latitude
M_PER_DEG_LAT = 111_320.0
M_PER_DEG_LON = M_PER_DEG_LAT * math.cos(math.radians(51.5641))
BUFFER_M = 9.0


def stats_by_street() -> dict[str, dict]:
    df = pd.read_csv("results/finsbury_park_venues.csv")
    known = df[df["family"].notna() & (df["family"] != "pub_bar")]

    # per-street venue sample: round-robin across cuisine families so a small
    # list showcases the street's variety, then fill the rest alphabetically
    MAX_SAMPLE = 12
    venues_by_street: dict[str, list[dict]] = {}
    for street, g in known.groupby("street"):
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
            {"name": r["name"], "family": r["family"], "source": r["source"]} for r in sample
        ]

    stats = {}
    for street, g in known.groupby("street"):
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
            "sample": venues_by_street.get(street, []),
        }
    ranked = sorted(
        [(s, v) for s, v in stats.items() if v["n"] >= 6],
        key=lambda kv: -kv[1]["simpson"],
    )
    for rank, (street, v) in enumerate(ranked, start=1):
        stats[street]["rank"] = rank
    return stats


def ribbon(line_coords: list[tuple[float, float]]) -> list[list[tuple[float, float]]] | None:
    """Buffer a street line into a thin polygon ring, exterior ring clockwise (d3-geo)."""
    if len(line_coords) < 2:
        return None
    line = LineString(line_coords)
    poly = line.buffer(BUFFER_M / M_PER_DEG_LAT, cap_style=2)  # metres approx in lat-degrees
    # d3-geo wants CLOCKWISE exterior rings (spherical convention; verified:
    # a CCW ring reads as the complement of the polygon — geoPath.area became
    # the whole projected viewport). The OSM wiki's RFC-7946 note is misleading
    # for d3-geo consumers.
    poly = orient(poly, sign=-1.0)
    if not isinstance(poly, Polygon):
        return None
    return [list(poly.exterior.coords)]


def main() -> None:
    streets = json.loads((DATA / "osm_streets.json").read_text())["elements"]
    stats = stats_by_street()

    features = []
    for el in streets:
        name = el.get("tags", {}).get("name")
        coords = [(p["lon"], p["lat"]) for p in el.get("geometry") or []]
        ring = ribbon(coords)
        if not name or ring is None:
            continue
        s, w, n, e = BBOX
        # skip ways entirely outside the PoC bbox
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
                "rank": st.get("rank", 0),
                "sample": st.get("sample", []),
            },
        })

    families = sorted({k for f in features for k in f["properties"]["mix"]})
    payload = {"families": families, "features": features}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, separators=(",", ":")))
    print(f"Exported {len(features)} street ribbons ({len(stats)} streets with stats) -> {OUT}")


if __name__ == "__main__":
    main()