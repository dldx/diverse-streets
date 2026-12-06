"""Fetch OSM food POIs and named highways for a bbox (or an OSM admin boundary)."""
import argparse
import time
import json
from pathlib import Path

import requests


ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]

DEFAULT_BOUNDARY = "London Borough of Islington"


def derive_bbox(boundary: dict, pad: float) -> tuple[float, float, float, float] | None:
    """Derive (south, west, north, east) from Overpass `out geom` member ways."""
    lats: list[float] = []
    lons: list[float] = []
    for el in boundary.get("elements", []):
        for member in el.get("members", []):
            if member.get("type") != "way":
                continue
            for g in member.get("geometry") or []:
                if g and g.get("lat") is not None and g.get("lon") is not None:
                    lats.append(g["lat"])
                    lons.append(g["lon"])
    if not lats or not lons:
        return None
    return (
        min(lats) - pad,
        min(lons) - pad,
        max(lats) + pad,
        max(lons) + pad,
    )


def run(query: str) -> dict:
    last_err = None
    for attempt in range(4):
        url = ENDPOINTS[attempt % len(ENDPOINTS)]
        try:
            resp = requests.post(
                url,
                data={"data": query},
                headers={"User-Agent": "diverse-streets/0.1 (research)"},
                timeout=180,
            )
            resp.raise_for_status()
            return resp.json()
        except (requests.HTTPError, requests.ConnectionError, requests.Timeout) as e:
            last_err = e
            print(f"  endpoint {url} failed ({e}), retrying...")
            time.sleep(5)
    raise last_err


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bbox", default=None, help="south,west,north,east")
    ap.add_argument("--boundary", default=None,
                    help="OSM admin boundary name (defaults to London Borough "
                         "of Islington for non-PoC tags)")
    ap.add_argument("--pad", type=float, default=0.005,
                    help="degrees added to each side of the derived bbox")
    ap.add_argument("--tag", default="finsbury_park")
    args = ap.parse_args()

    # Explicit --boundary wins; otherwise non-PoC tags keep the Islington
    # default, while the finsbury_park PoC has no boundary unless asked for.
    if args.boundary is not None:
        boundary_name: str | None = args.boundary
    elif args.bbox is not None:
        # an explicit bbox is self-contained: do not fetch (and overwrite the
        # tag's saved boundary with) the legacy default borough.
        boundary_name = None
    elif args.tag != "finsbury_park":
        boundary_name = DEFAULT_BOUNDARY
    else:
        boundary_name = None

    if boundary_name is None and args.bbox is None:
        ap.error(f"--bbox is required for --tag {args.tag} "
                 "(no boundary name to derive it from)")

    out = Path("data")
    out.mkdir(exist_ok=True)

    bbox = tuple(float(v) for v in args.bbox.split(",")) if args.bbox else None

    if boundary_name is not None:
        query_boundary = f"""
[out:json][timeout:120];
(
  relation["boundary"="administrative"]["name"="{boundary_name}"];
);
out geom;
"""
        boundary = run(query_boundary)
        elements = boundary.get("elements", [])
        if not elements:
            raise RuntimeError(
                f"OSM boundary query returned no elements for {boundary_name!r}")
        (out / f"osm_boundary_{args.tag}.json").write_text(json.dumps(boundary))
        print(f"OSM boundary relations: {len(elements)}")

        if bbox is None:
            derived = derive_bbox(boundary, args.pad)
            if derived is None:
                raise RuntimeError(
                    f"could not derive a bbox from boundary {boundary_name!r} "
                    "(no member way geometry)")
            bbox = derived
            print(f"Derived bbox: {','.join(str(v) for v in bbox)} "
                  f"(pad={args.pad})")
        else:
            print(f"Using explicit bbox: {','.join(str(v) for v in bbox)}")

    assert bbox is not None  # guaranteed by the argparse check above
    bb = ",".join(str(v) for v in bbox)

    query_pois = f"""
[out:json][timeout:120];
(
  nwr["amenity"~"^(restaurant|fast_food|cafe|pub|bar|food_court)$"]["name"]({bb});
);
out center tags;
"""
    query_streets = f"""
[out:json][timeout:120];
(
  way["highway"~"^(trunk|primary|secondary|tertiary|residential|pedestrian|unclassified|living_street|trunk_link|primary_link|secondary_link|tertiary_link)$"]["name"]({bb});
);
out geom;
"""

    pois = run(query_pois)
    (out / f"osm_food_pois_{args.tag}.json").write_text(json.dumps(pois))
    print(f"OSM food POIs: {len(pois.get('elements', []))}")

    streets = run(query_streets)
    (out / f"osm_streets_{args.tag}.json").write_text(json.dumps(streets))
    print(f"OSM named streets: {len(streets.get('elements', []))}")


if __name__ == "__main__":
    main()
