"""Fetch OSM food POIs and named highways for the Finsbury Park PoC bbox."""
import json
from pathlib import Path

import requests

# Finsbury Park station centred bbox:
# (south, west, north, east) = (51.5560, -0.1160, 51.5730, -0.0980)
BBOX = (51.5560, -0.1160, 51.5730, -0.0980)
BB = ",".join(str(v) for v in BBOX)

QUERY = f"""
[out:json][timeout:60];
(
  nwr["amenity"~"^(restaurant|fast_food|cafe|pub|bar|food_court)$"]["name"]({BB});
);
out center tags;
"""

QUERY_STREETS = f"""
[out:json][timeout:60];
(
  way["highway"~"^(trunk|primary|secondary|tertiary|residential|pedestrian|unclassified|living_street|trunk_link|primary_link|secondary_link|tertiary_link)$"]["name"]({BB});
);
out geom;
"""


def run(query: str) -> dict:
    resp = requests.post(
        "https://overpass-api.de/api/interpreter",
        data={"data": query},
        headers={"User-Agent": "diverse-streets-poc/0.1 (research)"},
        timeout=90,
    )
    resp.raise_for_status()
    return resp.json()


def main() -> None:
    out = Path("data")
    out.mkdir(exist_ok=True)

    pois = run(QUERY)
    (out / "osm_food_pois.json").write_text(json.dumps(pois))
    n_pois = len(pois.get("elements", []))
    print(f"OSM food POIs: {n_pois}")

    streets = run(QUERY_STREETS)
    (out / "osm_streets.json").write_text(json.dumps(streets))
    n_streets = len(streets.get("elements", []))
    print(f"OSM named streets: {n_streets}")


if __name__ == "__main__":
    main()