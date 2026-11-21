"""Fetch FHRS establishments near Finsbury Park via the FSA API v2.

API notes (verified 2026-11-21):
- Header `x-api-version: 2` is REQUIRED.
- Establishments endpoint supports longitude/latitude/maxDistanceLimit search.
- Distance appears to be in miles; we use 2 (~3.2 km) and bbox-filter locally.
"""
import argparse
import json
import time
from pathlib import Path

import requests

BBOX = (51.5560, -0.1160, 51.5730, -0.0980)  # S, W, N, E
CENTRE_LAT, CENTRE_LON = 51.5641, -0.1078  # Finsbury Park station

BASE = "https://api.ratings.food.gov.uk/Establishments"
HEADERS = {"x-api-version": "2", "User-Agent": "diverse-streets-poc/0.1"}


def fetch_page(page: int, authority: int | None) -> dict:
    params = {
        "pageNumber": page,
        "pageSize": 5000,
    }
    if authority:
        params["localAuthorityId"] = authority
    else:
        params["longitude"] = CENTRE_LON
        params["latitude"] = CENTRE_LAT
        params["maxDistanceLimit"] = 2
    resp = requests.get(BASE, params=params, headers=HEADERS, timeout=60)
    resp.raise_for_status()
    return resp.json()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--authority", type=int, default=None, help="FHRS LocalAuthorityId")
    ap.add_argument("--tag", default="finsbury_park", help="output filename tag")
    args = ap.parse_args()
    out = Path("data")
    out.mkdir(exist_ok=True)

    establishments = []
    page = 1
    total = None
    while True:
        data = fetch_page(page, args.authority)
        meta = data.get("meta", {})
        total = meta.get("totalCount", total)
        batch = data.get("establishments", [])
        establishments.extend(batch)
        print(f"page {page}: +{len(batch)} (total={total})")
        if len(establishments) >= total or not batch:
            break
        page += 1
        time.sleep(1)

    (out / f"fhrs_{args.tag}.json").write_text(json.dumps(establishments))
    print(f"Fetched {len(establishments)} FHRS establishments")


if __name__ == "__main__":
    main()