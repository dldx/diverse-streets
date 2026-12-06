"""Single registry of the London authorities in the Zones 1-3 expansion.

No network calls and no side effects on import. Every pipeline step looks up
its OSM boundary name and FHRS local-authority id here instead of falling back
to the built-in Islington/Finsbury defaults.

Usage:
  import boroughs
  boroughs.BOROUGH_NAMES["westminster"]      # "Westminster"
  boroughs.boundary_name("westminster")      # "City of Westminster"
  boroughs.fhrs_id("westminster")            # 120
  boroughs.bbox_str("westminster")           # "51.4,...,-0.1,..." or None
  boroughs.completed_tags()                  # registered tags with results
"""
from __future__ import annotations

import json
from pathlib import Path

# tag -> display name, OSM admin boundary name, FHRS LocalAuthorityId.
# The five original boroughs stay first so existing runs keep their order;
# the rest follow the Zone 1-3 envelope table.
BOROUGHS: dict[str, dict] = {
    "camden": {
        "name": "Camden",
        "osm_boundary": "London Borough of Camden",
        "fhrs_id": 93,
    },
    "hackney": {
        "name": "Hackney",
        "osm_boundary": "London Borough of Hackney",
        "fhrs_id": 99,
    },
    "haringey": {
        "name": "Haringey",
        "osm_boundary": "London Borough of Haringey",
        "fhrs_id": 101,
    },
    "islington": {
        "name": "Islington",
        "osm_boundary": "London Borough of Islington",
        "fhrs_id": 106,
    },
    "tower_hamlets": {
        "name": "Tower Hamlets",
        "osm_boundary": "London Borough of Tower Hamlets",
        "fhrs_id": 117,
    },
    "barnet": {
        "name": "Barnet",
        "osm_boundary": "London Borough of Barnet",
        "fhrs_id": 89,
    },
    "brent": {
        "name": "Brent",
        "osm_boundary": "London Borough of Brent",
        "fhrs_id": 91,
    },
    "bromley": {
        "name": "Bromley",
        "osm_boundary": "London Borough of Bromley",
        "fhrs_id": 92,
    },
    "croydon": {
        "name": "Croydon",
        "osm_boundary": "London Borough of Croydon",
        "fhrs_id": 94,
    },
    "ealing": {
        "name": "Ealing",
        "osm_boundary": "London Borough of Ealing",
        "fhrs_id": 96,
    },
    "greenwich": {
        "name": "Greenwich",
        "osm_boundary": "Royal Borough of Greenwich",
        "fhrs_id": 98,
    },
    "hammersmith_and_fulham": {
        "name": "Hammersmith and Fulham",
        "osm_boundary": "London Borough of Hammersmith and Fulham",
        "fhrs_id": 100,
    },
    "hounslow": {
        "name": "Hounslow",
        "osm_boundary": "London Borough of Hounslow",
        "fhrs_id": 105,
    },
    "kensington_and_chelsea": {
        "name": "Kensington and Chelsea",
        "osm_boundary": "Royal Borough of Kensington and Chelsea",
        "fhrs_id": 107,
    },
    "lambeth": {
        "name": "Lambeth",
        "osm_boundary": "London Borough of Lambeth",
        "fhrs_id": 109,
    },
    "lewisham": {
        "name": "Lewisham",
        "osm_boundary": "London Borough of Lewisham",
        "fhrs_id": 110,
    },
    "merton": {
        "name": "Merton",
        "osm_boundary": "London Borough of Merton",
        "fhrs_id": 111,
    },
    "newham": {
        "name": "Newham",
        "osm_boundary": "London Borough of Newham",
        "fhrs_id": 112,
    },
    "richmond_upon_thames": {
        "name": "Richmond upon Thames",
        "osm_boundary": "London Borough of Richmond upon Thames",
        "fhrs_id": 114,
    },
    "southwark": {
        "name": "Southwark",
        "osm_boundary": "London Borough of Southwark",
        "fhrs_id": 115,
    },
    "waltham_forest": {
        "name": "Waltham Forest",
        "osm_boundary": "London Borough of Waltham Forest",
        "fhrs_id": 118,
    },
    "wandsworth": {
        "name": "Wandsworth",
        "osm_boundary": "London Borough of Wandsworth",
        "fhrs_id": 119,
    },
    "westminster": {
        "name": "Westminster",
        "osm_boundary": "City of Westminster",
        "fhrs_id": 120,
    },
    # City of London is admin_level=6 in OSM, not 8; the name is unambiguous.
    "city_of_london": {
        "name": "City of London",
        "osm_boundary": "City of London",
        "fhrs_id": 95,
    },
}

BOROUGH_NAMES: dict[str, str] = {tag: meta["name"]
                                 for tag, meta in BOROUGHS.items()}


def _meta(tag: str) -> dict:
    try:
        return BOROUGHS[tag]
    except KeyError:
        known = ", ".join(BOROUGHS)
        raise KeyError(
            f"unknown borough tag {tag!r}; known tags: {known}") from None


def boundary_name(tag: str) -> str:
    """OSM admin boundary name for a registered tag."""
    return _meta(tag)["osm_boundary"]


def fhrs_id(tag: str) -> int:
    """FHRS LocalAuthorityId for a registered tag."""
    return _meta(tag)["fhrs_id"]


def bbox(tag: str) -> tuple[float, float, float, float] | None:
    """Derive (south, west, north, east) from the saved boundary JSON.

    Returns None when ``data/osm_boundary_<tag>.json`` does not exist yet, i.e.
    the OSM fetch has not run for this tag. The import is lazy so importing
    this registry stays free of network/request dependencies.
    """
    path = Path("data") / f"osm_boundary_{tag}.json"
    if not path.exists():
        return None
    import fetch_osm  # lazy: keeps this module import-light
    return fetch_osm.derive_bbox(json.loads(path.read_text()), 0.005)


def bbox_str(tag: str) -> str | None:
    """``"s,w,n,e"`` for the saved boundary, or None when it is absent."""
    derived = bbox(tag)
    if derived is None:
        return None
    return ",".join(str(v) for v in derived)


def completed_tags(results_dir: str | Path = "results") -> list[str]:
    """Registered tags that have a venues or venues_merged CSV, in registry order."""
    directory = Path(results_dir)
    found = []
    for tag in BOROUGHS:
        if ((directory / f"{tag}_venues_merged.csv").exists()
                or (directory / f"{tag}_venues.csv").exists()):
            found.append(tag)
    return found


def existing_results_tags(results_dir: str | Path = "results") -> list[str]:
    """Alias for :func:`completed_tags` (kept for readable call sites)."""
    return completed_tags(results_dir)