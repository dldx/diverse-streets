"""Finsbury Park proof-of-concept: cuisine diversity per street.

Pipeline:
  1. Load OSM food POIs (cuisine tags) + named street network
  2. Load FHRS establishments, bbox-filter
  3. Match FHRS <-> OSM venues (fuzzy name + proximity) to enrich cuisine
  4. Assign every venue to a street (address parse, fallback road snap)
  5. Per-street cuisine-family counts -> Simpson D, Shannon H, kinds, N

PoC decisions (documented in openwiki):
  - Cuisine granularity: ~12 broad families
  - Pubs/bars without an explicit cuisine tag are excluded from the index
  - Index computed over venues with a known cuisine; coverage is reported
"""
import argparse
import difflib
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

import pandas as pd
from shapely.geometry import LineString, Point
from shapely.ops import linemerge, polygonize, unary_union

BBOX = (51.5560, -0.1160, 51.5730, -0.0980)  # S, W, N, E (overridden by --bbox)
TAG = "finsbury_park"  # overridden by --tag
DATA = Path("data")
RESULTS = Path("results")

# ---------------------------------------------------------------- cuisine ---

# OSM raw cuisine value -> family
FAMILY_MAP = {
    "italian": "italian", "pizza": "italian", "pasta": "italian",
    "pizzeria": "italian", "sicilian": "italian", "neapolitan": "italian",
    "roman": "italian", "sardinian": "italian", "tuscan": "italian",
    "indian": "indian_south_asian", "curry": "indian_south_asian",
    "bangladeshi": "indian_south_asian", "pakistani": "indian_south_asian",
    "tandoori": "indian_south_asian", "nepalese": "indian_south_asian",
    "sri_lankan": "indian_south_asian", "bengali": "indian_south_asian",
    "chinese": "east_asian", "japanese": "east_asian", "sushi": "east_asian",
    "ramen": "east_asian", "korean": "east_asian", "cantonese": "east_asian",
    "sichuan": "east_asian", "dumplings": "east_asian", "hotpot": "east_asian",
    "taiwanese": "east_asian", "dimsum": "east_asian", "noodles": "east_asian",
    "thai": "southeast_asian", "vietnamese": "southeast_asian",
    "malaysian": "southeast_asian", "indonesian": "southeast_asian",
    "singaporean": "southeast_asian", "filipino": "southeast_asian",
    "pho": "southeast_asian",
    "turkish": "turkish_middle_eastern", "kebab": "turkish_middle_eastern",
    "lebanese": "turkish_middle_eastern", "syrian": "turkish_middle_eastern",
    "persian": "turkish_middle_eastern", "iranian": "turkish_middle_eastern",
    "moroccan": "turkish_middle_eastern", "arab": "turkish_middle_eastern",
    "yemeni": "turkish_middle_eastern", "israeli": "turkish_middle_eastern",
    "falafel": "turkish_middle_eastern", "shawarma": "turkish_middle_eastern",
    "shawarma Lebanese": "turkish_middle_eastern",
    "greek": "mediterranean", "spanish": "mediterranean", "tapas": "mediterranean",
    "mediterranean": "mediterranean",
    "burger": "chicken_burgers", "american": "chicken_burgers",
    "fried_chicken": "chicken_burgers", "chicken": "chicken_burgers",
    "wings": "chicken_burgers", "hot_dog": "chicken_burgers",
    "barbecue": "chicken_burgers", "steak_house": "chicken_burgers",
    "french": "european_other", "french_hotpot": "european_other",
    "german": "european_other", "polish": "european_other",
    "portuguese": "european_other", "russian": "european_other",
    "ukrainian": "european_other", "georgian": "european_other",
    "balkan": "european_other", "romanian": "european_other",
    "hungarian": "european_other", "czech": "european_other",
    "belgian": "european_other", "dutch": "european_other",
    "austrian": "european_other", "basque": "european_other",
    "catalan": "european_other", "european": "european_other",
    "british": "british_irish", "irish": "british_irish",
    "fish_and_chips": "british_irish", "english": "british_irish",
    "seafood": "british_irish", "scottish": "british_irish",
    "mexican": "latin_american", "tex-mex": "latin_american",
    "taco": "latin_american", "latin_american": "latin_american",
    "brazilian": "latin_american", "colombian": "latin_american",
    "peruvian": "latin_american", "venezuelan": "latin_american",
    "argentinian": "latin_american", "arepas": "latin_american",
    "african": "african_caribbean", "ethiopian": "african_caribbean",
    "somali": "african_caribbean", "nigerian": "african_caribbean",
    "ghanaian": "african_caribbean", "caribbean": "african_caribbean",
    "jamaican": "african_caribbean", "eritrean": "african_caribbean",
    "sudanese": "african_caribbean", "west_african": "african_caribbean",
    "coffee_shop": "cafe_dessert", "tea": "cafe_dessert",
    "ice_cream": "cafe_dessert", "cake_shop": "cafe_dessert",
    "donut": "cafe_dessert", "dessert": "cafe_dessert",
    "bakery": "cafe_dessert", "crepe": "cafe_dessert",
    "international": "other", "world": "other", "regional": "other",
    "vegan": "other", "vegetarian": "other", "salad": "other",
    "sandwich": "other", "salmon": "other",
}

# business-name keyword -> family (used for FHRS venues without OSM match)
NAME_HINTS = [
    (r"pizza|pizzeria|pasta|trattoria|osteria|italian", "italian"),
    (r"kebab|kebabish", "turkish_middle_eastern"),
    (r"chinese|wok|peking|szechuan|sichuan|canton|noodle bar|chop suey", "east_asian"),
    (r"sushi|japanese|ramen|korean|katsu|bento|izakaya", "east_asian"),
    (r"indian|curry|tandoori|bangla|pakistan|sri lanka|nepal|masala|balti|desi", "indian_south_asian"),
    (r"thai|vietna|pho|malaysia|indonesia|filipino|saigon|banh mi", "southeast_asian"),
    (r"turkish|lebanese|syrian|persian|moro|yemeni|falafel|shawarma|mezze|oven fresh|kitchen turkish", "turkish_middle_eastern"),
    (r"greek|cypriot", "mediterranean"),
    (r"fish ?&? ?chips|chippy|fish bar", "british_irish"),
    (r"caribbean|jamaic|ethiop|somal|nigerian|sudan|eritre|african|afro", "african_caribbean"),
    (r"mexic|taco|burrito|latin|brazil|colomb|peru|venezuel|arepa|argentin", "latin_american"),
    (r"burger|fried chicken|chicken ?&? ?(ribs|pizza|sizzler)|wings|dixy|kfc|broasted|peri ?peri|periperi", "chicken_burgers"),
    (r"cafe|café|coffee|espresso|gelato|dessert|bakery|patisserie|cake|ice cream|bubble ?tea|crepe", "cafe_dessert"),
    (r"french|bistro|polish|georgian|tapas|russian|ukrain|hungarian", "european_other"),
]


def cuisine_family(raw: str | None) -> str | None:
    if not raw:
        return None
    for part in raw.split(";"):
        part = part.strip().lower().replace("-", "_").replace(" ", "_")
        if part in FAMILY_MAP:
            return FAMILY_MAP[part]
        # substring fallback (e.g. "kebab_chicken")
        for key, fam in FAMILY_MAP.items():
            if key in part:
                return fam
    return None


def name_family(name: str) -> str | None:
    n = name.lower()
    for pattern, fam in NAME_HINTS:
        if re.search(pattern, n):
            return fam
    return None

# ------------------------------------------------------------- loading ----


def load_boundary():
    """Optional admin-boundary polygons from Overpass (`out geom`), merged."""
    path = DATA / f"osm_boundary_{TAG}.json"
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


def inside(lat: float, lon: float, boundary) -> bool:
    if boundary is None:
        s, w, n, e = BBOX
        return s <= lat <= n and w <= lon <= e
    return boundary.contains(Point(lon, lat))


def load_osm_pois():
    data = json.loads((DATA / f"osm_food_pois_{TAG}.json").read_text())
    pois = []
    for el in data["elements"]:
        tags = el.get("tags", {})
        lat = el.get("lat") or el.get("center", {}).get("lat")
        lon = el.get("lon") or el.get("center", {}).get("lon")
        if lat is None:
            continue
        pois.append({
            "source": "osm",
            "osm_id": f"{el['type']}/{el['id']}",
            "name": tags.get("name", ""),
            "lat": lat, "lon": lon,
            "amenity": tags.get("amenity", ""),
            "cuisine_raw": tags.get("cuisine", ""),
            "addr_street": tags.get("addr:street", ""),
            "addr_postcode": tags.get("addr:postcode", ""),
        })
    return pois


def load_osm_streets():
    data = json.loads((DATA / f"osm_streets_{TAG}.json").read_text())
    streets = []
    for el in data["elements"]:
        name = el.get("tags", {}).get("name")
        geom = el.get("geometry") or []
        pts = [(p["lon"], p["lat"]) for p in geom if p]
        if name and len(pts) >= 2:
            streets.append({"name": name, "line": LineString(pts)})
    return streets


def load_fhrs(boundary=None):
    raw = json.loads((DATA / f"fhrs_{TAG}.json").read_text())
    rows = []
    for est in raw:
        geo = est.get("geocode") or {}
        try:
            lat = float(geo.get("latitude"))
            lon = float(geo.get("longitude"))
        except (TypeError, ValueError):
            lat = lon = None
        if lat is None or not inside(lat, lon, boundary):
            continue
        rows.append({
            "source": "fhrs",
            "fhrsid": est["FHRSID"],
            "name": est.get("BusinessName", ""),
            "lat": lat, "lon": lon,
            "business_type": est.get("BusinessType", ""),
            "address_lines": [est.get(f"AddressLine{i}", "") for i in range(1, 5)],
            "postcode": est.get("PostCode", ""),
        })
    return rows

# ------------------------------------------------------- street matching --


SUFFIX_ABBR = {
    r"\brd\b": "road", r"\bst\b": "street", r"\bave\b": "avenue",
    r"\bln\b": "lane", r"\bdr\b": "drive", r"\bcl\b": "close",
    r"\bgr\b": "grove", r"\bhwy\b": "highway", r"\bpk\b": "park",
}


def norm(s: str) -> str:
    s = re.sub(r"[^\w\s]", " ", s.lower())
    s = re.sub(r"\s+", " ", s).strip()
    for abbr, full in SUFFIX_ABBR.items():
        s = re.sub(abbr, full, s)
    return s


def street_from_address(lines: list[str], street_lookup: dict[str, str]) -> str | None:
    """Find an OSM street name embedded in FHRS address lines."""
    for line in lines:
        if not line:
            continue
        n = norm(line)
        for street_norm, street_orig in street_lookup.items():
            if street_norm and street_norm in n:
                return street_orig
    return None


def snap_to_street(lat: float, lon: float, streets, max_m: float) -> str | None:
    pt = Point(lon, lat)
    best, best_d = None, max_m
    for st in streets:
        d = st["line"].distance(pt) * 111_320 * math.cos(math.radians(lat))
        if d < best_d:
            best, best_d = st["name"], d
    return best

# ------------------------------------------------------------- matching ---


def norm_name(s: str) -> str:
    s = re.sub(r"\b( ltd| limited| the| and| &| restaurant| cafe| café| takeaway| kitchens?| food)\b", " ", s.lower())
    return re.sub(r"[^a-z0-9 ]", "", re.sub(r"\s+", " ", s)).strip()


def match_fhrs_to_osm(fhrs, osm_pois, max_m: float = 75.0):
    """Assign OSM cuisine_raw to FHRS records via name+distance."""
    for f in fhrs:
        f["osm_match"] = None
        for p in osm_pois:
            if not p["cuisine_raw"]:
                continue
            dist_km = math.hypot((p["lat"] - f["lat"]) * 111.32,
                                 (p["lon"] - f["lon"]) * 111.32 * math.cos(math.radians(f["lat"])))
            if dist_km * 1000 > max_m:
                continue
            r = difflib.SequenceMatcher(None, norm_name(f["name"]), norm_name(p["name"])).ratio()
            if r > 0.55:
                f["osm_match"] = p
                break
    return fhrs

# ---------------------------------------------------------------- index ---


def simpson(counts: dict[str, int]) -> float:
    n = sum(counts.values())
    if n < 2:
        return 0.0
    return 1.0 - sum((c / n) ** 2 for c in counts.values())


def shannon(counts: dict[str, int]) -> float:
    n = sum(counts.values())
    if n < 2:
        return 0.0
    return -sum((c / n) * math.log(c / n) for c in counts.values())


def main() -> None:
    global BBOX, TAG
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="finsbury_park")
    ap.add_argument("--bbox", default=None, help="south,west,north,east (fallback filter)")
    args = ap.parse_args()
    TAG = args.tag
    if args.bbox:
        BBOX = tuple(float(v) for v in args.bbox.split(","))

    RESULTS.mkdir(exist_ok=True)
    boundary = load_boundary()
    pois = [p for p in load_osm_pois() if inside(p["lat"], p["lon"], boundary)]
    streets = load_osm_streets()
    fhrs = load_fhrs(boundary)
    street_lookup = {norm(s["name"]): s["name"] for s in streets}

    print(f"OSM POIs: {len(pois)} | OSM streets: {len(streets)} | FHRS in bbox: {len(fhrs)}")

    # enrich OSM POIs with family
    for p in pois:
        p["family"] = cuisine_family(p["cuisine_raw"]) or (
            name_family(p["name"]) if p["amenity"] in ("restaurant", "fast_food") else None
        )

    # exclude pubs/bars without cuisine tags
    pois = [p for p in pois if not (
        p["amenity"] in ("pub", "bar") and not p["cuisine_raw"])]

    # match FHRS <-> OSM
    fhrs = match_fhrs_to_osm(fhrs, pois)
    n_matched = sum(1 for f in fhrs if f["osm_match"])
    print(f"FHRS matched to an OSM POI with cuisine: {n_matched}")

    # assign street to OSM POIs
    for p in pois:
        if p["addr_street"]:
            p["street"] = p["addr_street"]
        else:
            p["street"] = snap_to_street(p["lat"], p["lon"], streets, max_m=40)

    # assign street to FHRS venues, dedupe OSM-matched ones
    venues = []
    matched_osm_ids = set()
    for f in fhrs:
        bt = f["business_type"]
        include = bt in ("Restaurant/Cafe/Canteen", "Takeaway/sandwich shop",
                         "Cafe, Snack Bar and Tea Room")
        if not include:
            continue
        m = f["osm_match"]
        if m:
            matched_osm_ids.add(m["osm_id"])
            fam = m["family"] or name_family(f["name"])
        else:
            fam = name_family(f["name"])
        street = street_from_address(f["address_lines"], street_lookup)
        geocode_street = snap_to_street(f["lat"], f["lon"], streets, max_m=100)
        venues.append({
            "source": "fhrs", "name": f["name"],
            "lat": f["lat"], "lon": f["lon"],
            "family": fam or ("pub_bar" if bt == "Pub/bar/nightclub" else None),
            "street": street or geocode_street,
            "street_source": "address" if street else ("geocode-snap" if geocode_street else "none"),
            "matched": bool(m),
        })
    for p in pois:
        if p["osm_id"] in matched_osm_ids:
            continue  # already counted via its FHRS twin
        venues.append({
            "source": "osm", "name": p["name"],
            "lat": p["lat"], "lon": p["lon"],
            "family": p["family"],
            "street": p["street"],
            "street_source": "addr" if p["addr_street"] else "snap",
            "matched": False,
        })

    df = pd.DataFrame(venues)
    known = df[df["family"].notna() & (df["family"] != "pub_bar")].copy()
    print(f"Venues included: {len(known)} with known cuisine "
          f"(of {len(df)} total; coverage {len(known)/max(len(df),1):.0%})")

    # per-street index over streets grouped by name
    rows = []
    for street, g in known.groupby("street"):
        counts = Counter(g["family"])
        n = sum(counts.values())
        if n < 6:
            continue
        h = shannon(counts)
        rows.append({
            "street": street,
            "n": n,
            "kinds": len(counts),
            "simpson": round(simpson(counts), 3),
            "shannon": round(h, 3),
            "effective_kinds": round(math.exp(h), 1),
            "top_mix": ", ".join(f"{k}:{v}" for k, v in counts.most_common(6)),
        })

    out = pd.DataFrame(rows).sort_values("simpson", ascending=False)
    out.to_csv(RESULTS / f"{TAG}_streets.csv", index=False)

    print(f"\nStreets with >= 6 venues: {len(out)}")
    print(f"\nTop 15 most cuisine-diverse streets ({TAG}):")
    print(out.head(15).to_string(index=False))
    print("\nMost monotone 5:")
    print(out.tail(5).to_string(index=False))

    df.to_csv(RESULTS / f"{TAG}_venues.csv", index=False)


if __name__ == "__main__":
    main()