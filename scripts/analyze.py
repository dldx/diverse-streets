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

# OSM raw cuisine value -> specific label (the finest cuisine we can name).
# Every specific rolls up into one of the broad families via FAMILY_MAP below;
# raw tags missing here fall back to their family as the specific label.
SPECIFIC_MAP = {
    "italian": "italian", "pizza": "pizza", "pasta": "pasta",
    "pizzeria": "pizza", "sicilian": "sicilian", "neapolitan": "neapolitan",
    "roman": "roman", "sardinian": "sardinian", "tuscan": "tuscan",
    "indian": "indian", "curry": "indian", "bangladeshi": "bangladeshi",
    "pakistani": "pakistani", "tandoori": "tandoori", "nepalese": "nepalese",
    "sri_lankan": "sri lankan", "bengali": "bengali",
    "chinese": "chinese", "japanese": "japanese", "sushi": "sushi",
    "ramen": "ramen", "korean": "korean", "cantonese": "cantonese",
    "sichuan": "sichuan", "dumplings": "dumplings", "hotpot": "hotpot",
    "taiwanese": "taiwanese", "dimsum": "dim sum", "noodles": "noodles",
    "uyghur": "uyghur", "xinjiang": "uyghur", "dolan": "uyghur",
    "thai": "thai", "vietnamese": "vietnamese",
    "malaysian": "malaysian", "indonesian": "indonesian",
    "singaporean": "singaporean", "filipino": "filipino", "pho": "vietnamese",
    "turkish": "turkish", "kebab": "kebab",
    "lebanese": "lebanese", "syrian": "syrian",
    "persian": "persian", "iranian": "persian",
    "moroccan": "moroccan", "arab": "arab",
    "yemeni": "yemeni", "israeli": "israeli",
    "falafel": "falafel", "shawarma": "shawarma",
    "greek": "greek", "spanish": "spanish", "tapas": "tapas",
    "mediterranean": "mediterranean",
    "burger": "burger", "american": "american",
    "fried_chicken": "fried chicken", "chicken": "fried chicken",
    "wings": "wings", "hot_dog": "hot dog",
    "barbecue": "barbecue", "steak_house": "steakhouse",
    "french": "french", "german": "german", "polish": "polish",
    "portuguese": "portuguese", "russian": "russian",
    "ukrainian": "ukrainian", "georgian": "georgian",
    "balkan": "balkan", "romanian": "romanian",
    "hungarian": "hungarian", "czech": "czech",
    "belgian": "belgian", "dutch": "dutch",
    "austrian": "austrian", "basque": "basque",
    "catalan": "catalan", "european": "european",
    "british": "british", "irish": "irish",
    "fish_and_chips": "fish & chips", "english": "british",
    "seafood": "seafood", "scottish": "scottish",
    "mexican": "mexican", "tex-mex": "tex-mex",
    "taco": "mexican", "latin_american": "latin american",
    "brazilian": "brazilian", "colombian": "colombian",
    "peruvian": "peruvian", "venezuelan": "venezuelan",
    "argentinian": "argentinian", "arepas": "arepas",
    "african": "african", "ethiopian": "ethiopian",
    "somali": "somali", "nigerian": "nigerian",
    "ghanaian": "ghanaian", "caribbean": "caribbean",
    "jamaican": "jamaican", "eritrean": "eritrean",
    "sudanese": "sudanese", "west_african": "west african",
    "coffee_shop": "coffee", "tea": "tea",
    "ice_cream": "ice cream", "cake_shop": "cake",
    "donut": "doughnuts", "dessert": "dessert",
    "bakery": "bakery", "crepe": "crepes",
}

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
    "uyghur": "east_asian", "xinjiang": "east_asian", "dolan": "east_asian",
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

# business-name keyword -> (family, specific|None) (used for FHRS venues without OSM match)
NAME_HINTS = [
    (r"pizza|pizzeria", "italian", "pizza"),
    (r"pasta|trattoria|osteria|italian", "italian", "italian"),
    (r"kebab|kebabish", "turkish_middle_eastern", "kebab"),
    (r"uyghur|dolan|xinjiang", "east_asian", "uyghur"),
    (r"chinese|wok|peking|chop suey", "east_asian", "chinese"),
    (r"sichuan|szechuan", "east_asian", "sichuan"),
    (r"canton|dim sum|dimsum", "east_asian", "cantonese"),
    (r"noodle bar", "east_asian", "noodles"),
    (r"sushi|sashimi", "east_asian", "sushi"),
    (r"ramen", "east_asian", "ramen"),
    (r"japanese|katsu|bento|izakaya", "east_asian", "japanese"),
    (r"korean", "east_asian", "korean"),
    (r"indian|curry|tandoori|masala|balti|desi", "indian_south_asian", "indian"),
    (r"bangla", "indian_south_asian", "bangladeshi"),
    (r"pakistan", "indian_south_asian", "pakistani"),
    (r"sri lanka", "indian_south_asian", "sri lankan"),
    (r"nepal", "indian_south_asian", "nepalese"),
    (r"thai", "southeast_asian", "thai"),
    (r"vietna|pho|saigon|banh mi", "southeast_asian", "vietnamese"),
    (r"malaysia", "southeast_asian", "malaysian"),
    (r"indonesia", "southeast_asian", "indonesian"),
    (r"filipino", "southeast_asian", "filipino"),
    (r"turkish|kitchen turkish|oven fresh", "turkish_middle_eastern", "turkish"),
    (r"lebanese|mezze", "turkish_middle_eastern", "lebanese"),
    (r"syrian", "turkish_middle_eastern", "syrian"),
    (r"persian", "turkish_middle_eastern", "persian"),
    (r"moro", "turkish_middle_eastern", "moroccan"),
    (r"yemeni", "turkish_middle_eastern", "yemeni"),
    (r"falafel", "turkish_middle_eastern", "falafel"),
    (r"shawarma", "turkish_middle_eastern", "shawarma"),
    (r"greek|cypriot", "mediterranean", "greek"),
    (r"fish ?&? ?chips|chippy|fish bar", "british_irish", "fish & chips"),
    (r"caribbean|jamaic", "african_caribbean", "caribbean"),
    (r"ethiop", "african_caribbean", "ethiopian"),
    (r"somal", "african_caribbean", "somali"),
    (r"nigerian", "african_caribbean", "nigerian"),
    (r"sudan", "african_caribbean", "sudanese"),
    (r"eritre", "african_caribbean", "eritrean"),
    (r"african|afro", "african_caribbean", "african"),
    (r"mexic|taco|burrito", "latin_american", "mexican"),
    (r"brazil", "latin_american", "brazilian"),
    (r"colomb", "latin_american", "colombian"),
    (r"peru", "latin_american", "peruvian"),
    (r"venezuel|arepa", "latin_american", "venezuelan"),
    (r"argentin", "latin_american", "argentinian"),
    (r"latin", "latin_american", "latin american"),
    (r"burger", "chicken_burgers", "burger"),
    (r"fried chicken|dixy|kfc|broasted|chicken ?&? ?(ribs|pizza|sizzler)", "chicken_burgers", "fried chicken"),
    (r"peri ?peri|periperi", "chicken_burgers", "peri peri"),
    (r"wings", "chicken_burgers", "wings"),
    (r"gelato|ice cream", "cafe_dessert", "ice cream"),
    (r"bubble ?tea", "cafe_dessert", "bubble tea"),
    (r"bakery|patisserie", "cafe_dessert", "bakery"),
    (r"dessert|cake", "cafe_dessert", "dessert"),
    (r"coffee|espresso", "cafe_dessert", "coffee"),
    (r"cafe|café", "cafe_dessert", "cafe"),
    (r"crepe", "cafe_dessert", "crepes"),
    (r"french|bistro", "european_other", "french"),
    (r"polish", "european_other", "polish"),
    (r"georgian", "european_other", "georgian"),
    (r"russian", "european_other", "russian"),
    (r"ukrain", "european_other", "ukrainian"),
    (r"hungarian", "european_other", "hungarian"),
]


def specific_families() -> dict[str, str]:
    """The taxonomy's family for every specific label it can emit.

    Built from the same tables ``cuisine_of`` / ``name_cuisine`` classify with,
    so each specific maps to exactly one family (OSM tag table first, then the
    name hints). Labels that only arrive from FSQ or the web-search edits are
    not covered here; ``export_viz.canonical_families`` falls back to the
    majority family in the data for those.
    """
    out: dict[str, str] = {}
    for token, fam in FAMILY_MAP.items():
        out.setdefault(SPECIFIC_MAP.get(token, token), fam)
    for _pattern, fam, spec in NAME_HINTS:
        out.setdefault(spec, fam)
    return out


def cuisine_of(raw: str | None) -> tuple[str, str] | None:
    """Map a raw OSM cuisine tag to (family, specific)."""
    if not raw:
        return None
    for part in raw.split(";"):
        part = part.strip().lower().replace("-", "_").replace(" ", "_")
        if part in FAMILY_MAP:
            return FAMILY_MAP[part], SPECIFIC_MAP.get(part, part)
        # substring fallback (e.g. "kebab_chicken")
        for key in FAMILY_MAP:
            if key in part:
                return FAMILY_MAP[key], SPECIFIC_MAP.get(key, key)
    return None


def name_cuisine(name: str) -> tuple[str, str] | None:
    n = name.lower()
    for pattern, fam, spec in NAME_HINTS:
        if re.search(pattern, n):
            return fam, spec
    return None

# --------------------------------------------------------------- chains ---

# UK multi-site brands — flagged even if only one branch sits inside the
# analysis area (in-area duplicate counting alone misses these).
KNOWN_CHAINS = {
    "pret a manger", "costa coffee", "starbucks", "caffe nero", "greggs",
    "mcdonalds", "burger king", "kfc", "nandos", "subway", "dominos",
    "pizza express", "pizza hut", "papa johns", "wagamama", "itsu", "wasabi",
    "leon", "gails bakery", "german doner kebab", "morleys", "honest burgers",
    "yard sale pizza", "franco manca", "rosas thai", "black sheep coffee",
    "chicken cottage", "dixy chicken", "five guys", "taco bell", "tortilla",
    "chipotle", "jollibee", "popeyes", "shake shack", "wingstop", "dunkin",
    "sushi daily", "cinnabon", "krispy kreme", "insomnia cookies",
    "deliveroo", "uber eats", "just eat",
}

def chain_key(name: str) -> str:
    """Aggressive normalization for grouping same-brand venues."""
    s = name.lower().replace("'", "").replace("\u2019", "")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    s = re.sub(
        r"\b(the|and|ltd|limited|restaurant|cafe|takeaway|kitchens?|food|bar|"
        r"brasserie|grill|house|of|at|no)\b", " ", s)
    return " ".join(t for t in s.split() if len(t) > 1)

def flag_chains(df: pd.DataFrame) -> pd.DataFrame:
    """Add a `chain` boolean column — excluded from the diversity index."""
    keys = [chain_key(n) for n in df["name"]]
    counts = Counter(keys)
    def is_chain(k: str) -> bool:
        if not k:
            return False
        if counts[k] >= 3:  # same name >=3 venues in area
            return True
        return any(k == c or k.startswith(c + " ") for c in KNOWN_CHAINS)
    df["chain"] = [is_chain(k) for k in keys]
    return df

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

    # enrich OSM POIs with (family, specific)
    for p in pois:
        fam_spec = cuisine_of(p["cuisine_raw"]) or (
            name_cuisine(p["name"]) if p["amenity"] in ("restaurant", "fast_food") else None
        )
        p["family"], p["specific"] = (fam_spec if fam_spec else (None, None))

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
            fam, spec = (m["family"], m.get("specific")) if m["family"] else (None, None)
            if fam is None:
                fam, spec = name_cuisine(f["name"]) or (None, None)
        else:
            fam, spec = name_cuisine(f["name"]) or (None, None)
        street = street_from_address(f["address_lines"], street_lookup)
        geocode_street = snap_to_street(f["lat"], f["lon"], streets, max_m=100)
        venues.append({
            "source": "fhrs", "name": f["name"],
            "lat": f["lat"], "lon": f["lon"],
            "family": fam or ("pub_bar" if bt == "Pub/bar/nightclub" else None),
            "specific": spec if fam else None,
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
            "specific": p.get("specific"),
            "street": p["street"],
            "street_source": "addr" if p["addr_street"] else "snap",
            "matched": False,
        })

    df = pd.DataFrame(venues)
    df = flag_chains(df)
    n_chains = int(df["chain"].sum())
    known = df[df["family"].notna() & (df["family"] != "pub_bar")
               & ~df["chain"]].copy()
    print(f"Venues included: {len(known)} independent venues with known cuisine "
          f"(of {len(df)} total; {n_chains} chains excluded; "
          f"coverage {len(known)/max(len(df),1):.0%})")
    top_chains = df[df["chain"]].groupby(df["name"].map(chain_key)).size()
    if not top_chains.empty:
        print("Chains removed (top 10):",
              ", ".join(f"{k} x{v}" for k, v in top_chains.sort_values(ascending=False).head(10).items()))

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