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
    ap.add_argument("--bbox", required=True, help="south,west,north,east")
    ap.add_argument("--tag", default="finsbury_park")
    args = ap.parse_args()
    bbox = tuple(float(v) for v in args.bbox.split(","))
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
    # administrative boundary polygon (for filtering venues to the borough)
    query_boundary = """
[out:json][timeout:120];
(
  relation["boundary"="administrative"]["name"="London Borough of Islington"];
);
out geom;
"""

    out = Path("data")
    out.mkdir(exist_ok=True)

    pois = run(query_pois)
    (out / f"osm_food_pois_{args.tag}.json").write_text(json.dumps(pois))
    print(f"OSM food POIs: {len(pois.get('elements', []))}")

    streets = run(query_streets)
    (out / f"osm_streets_{args.tag}.json").write_text(json.dumps(streets))
    print(f"OSM named streets: {len(streets.get('elements', []))}")

    if args.tag != "finsbury_park":  # boundary only needed for larger areas
        boundary = run(query_boundary)
        (out / f"osm_boundary_{args.tag}.json").write_text(json.dumps(boundary))
        print(f"OSM boundary relations: {len(boundary.get('elements', []))}")


if __name__ == "__main__":
    main()