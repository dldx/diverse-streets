# /// script
# requires-python = ">=3.10"
# dependencies = ["duckdb", "typesafe-sdk"]
# ///
"""Confirm/select FHRS+OSM <-> FSQ venue matches with Jev (TypeSafe).

Code owns candidate generation (spatial grid + name similarity); Jev judges the
ambiguous cases. Two modes:

  pair   - one venue + one FSQ candidate -> Score (different/ambiguous/same)
           plus Nouls for name/site/kind/chain-branch
  select - one venue + up to k FSQ candidates -> Choice (which, or none)
           plus a companion Noul

Run with uv (installs duckdb + typesafe-sdk automatically):

  uv run scripts/confirm_matches_jev.py --tag islington --dry-run --limit 3
  uv run scripts/confirm_matches_jev.py --tag islington --bands review,dup --audit-sample 50

Needs TYPESAFE_API_KEY in .env (or the environment). Responses are cached in
data/jev_match_cache.json so re-runs are free.
"""

from __future__ import annotations

import argparse
import csv
import difflib
import hashlib
import itertools
import json
import math
import os
import re
import threading
import unicodedata
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

LEVELS = [
    "They are different businesses: unrelated, or the same name at a different site.",
    "They may be the same venue but the evidence is ambiguous: a rename or rebrand "
    "at the same address, a shared postcode-centroid geocode, or a chain branch "
    "whose identity is unclear.",
    "They are the same physical venue: same business at the same site (minor "
    "spelling, formatting or address differences do not matter).",
]
PAIR_DECISION = ["unlinked", "review", "same"]

NAME_SUFFIXES = (
    r"\b(ltd|limited|the|and|&|restaurant|cafe|café|takeaway|kitchens?|food|"
    r"bar|grill|house|bistro|brasserie)\b"
)


def norm_name(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = s.encode("ascii", "ignore").decode()
    s = re.sub(NAME_SUFFIXES, " ", s.lower())
    return re.sub(r"[^a-z0-9 ]", "", re.sub(r"\s+", " ", s)).strip()


def load_env(path: Path = Path(".env")) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def read_csv(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def enrich_venues(venues: list[dict], data_dir: Path, tag: str) -> None:
    """Attach address/postcode/rating from the raw FHRS/OSM downloads."""
    fhrs_path = data_dir / f"fhrs_{tag}.json"
    osm_path = data_dir / f"osm_food_pois_{tag}.json"

    def key(name: str, lat: float, lon: float) -> tuple:
        return (norm_name(name), round(lat, 5), round(lon, 5))

    fhrs = {}
    if fhrs_path.exists():
        for r in json.loads(fhrs_path.read_text()):
            geo = r.get("geocode") or {}
            if geo.get("latitude") is None or geo.get("longitude") is None:
                continue
            lat = float(geo["latitude"])
            lon = float(geo["longitude"])
            lines = [r.get(f"AddressLine{i}") or "" for i in range(1, 5)]
            # FHRS sometimes repeats the business name inside the address lines.
            name_n = norm_name(r.get("BusinessName", ""))
            lines = [x for x in lines if norm_name(x) != name_n]
            address = ", ".join(dict.fromkeys(x for x in lines if x))
            fhrs[key(r.get("BusinessName", ""), lat, lon)] = {
                "fhrs_id": str(r.get("FHRSID")),
                "address": address,
                "postcode": r.get("PostCode") or "",
                "rating": r.get("RatingValue") or "",
                "business_type": r.get("BusinessType") or "",
            }

    osm = {}
    if osm_path.exists():
        raw = json.loads(osm_path.read_text())
        elements = raw.get("elements", raw) if isinstance(raw, dict) else raw
        for e in elements:
            tags = e.get("tags") or {}
            center = e.get("center") or {}
            lat = e.get("lat", center.get("lat"))
            lon = e.get("lon", center.get("lon"))
            if lat is None or lon is None:
                continue
            lat, lon = float(lat), float(lon)
            street = tags.get("addr:street", "")
            num = tags.get("addr:housenumber", "")
            address = " ".join(x for x in (num, street) if x)
            osm[key(tags.get("name", ""), lat, lon)] = {
                "fhrs_id": tags.get("fhrs:id", ""),
                "address": address,
                "postcode": tags.get("addr:postcode", ""),
                "website": tags.get("website", ""),
                "phone": tags.get("phone", ""),
                "opening_hours": tags.get("opening_hours", ""),
            }

    for v in venues:
        v["lat"] = float(v["lat"])
        v["lon"] = float(v["lon"])
        ctx = {}
        if v.get("source") == "fhrs":
            ctx = fhrs.get(key(v["name"], v["lat"], v["lon"]), {})
        else:
            ctx = osm.get(key(v["name"], v["lat"], v["lon"]), {})
        v.update({k: ctx.get(k, "") for k in
                  ("fhrs_id", "address", "postcode", "rating", "business_type",
                   "website", "phone", "opening_hours")})
        v.setdefault("address", "")
        v.setdefault("postcode", "")


def load_fsq(parquet: Path, bbox: tuple[float, float, float, float]) -> list[dict]:
    import duckdb

    south, west, north, east = bbox
    sql = f"""
      SELECT fsq_place_id, name, latitude, longitude, address, postcode,
             fsq_category_labels, date_closed, unresolved_flags
      FROM read_parquet('{parquet}')
      WHERE latitude BETWEEN {south} AND {north}
        AND longitude BETWEEN {west} AND {east}
        AND latitude IS NOT NULL
        AND fsq_category_labels[1] LIKE 'Dining and Drinking%'
    """
    cols = ["id", "name", "lat", "lon", "address", "postcode", "cats",
            "date_closed", "flags"]
    return [dict(zip(cols, r)) for r in duckdb.connect().execute(sql).fetchall()]


def build_grid(fsq: list[dict]) -> dict[tuple[int, int], list[dict]]:
    grid = defaultdict(list)
    for c in fsq:
        grid[(round(c["lat"] * 1000), round(c["lon"] * 1000))].append(c)
    return grid


def candidates(v: dict, grid, radius_m: float) -> list[dict]:
    """Spatial shortlist, scored by normalised-name similarity (code, not Jev)."""
    k = (round(v["lat"] * 1000), round(v["lon"] * 1000))
    vn = norm_name(v["name"])
    out = []
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for c in grid.get((k[0] + dx, k[1] + dy), []):
                d = math.hypot(
                    (c["lat"] - v["lat"]) * 111320,
                    (c["lon"] - v["lon"]) * 111320 * math.cos(math.radians(v["lat"])),
                )
                if d <= radius_m:
                    out.append({"ratio": difflib.SequenceMatcher(
                        None, vn, norm_name(c["name"])).ratio(),
                        "cand": c, "dist": round(d)})
    out.sort(key=lambda x: (-x["ratio"], x["dist"]))
    return out


def pair_state(v: dict, c: dict, dist: int) -> dict:
    return {
        "venue": {
            "name": v["name"], "address": v.get("address") or "",
            "postcode": v.get("postcode") or "", "street": v.get("street") or "",
            "our_cuisine": v.get("specific") or v.get("family") or "",
            "source": v.get("source"), "latitude": v["lat"], "longitude": v["lon"],
            "fhrs_rating": v.get("rating") or None,
        },
        "candidate": {
            "name": c["name"], "address": c["address"] or "",
            "postcode": c["postcode"] or "",
            "category_path": (c["cats"] or [""])[0],
            "distance_m": dist,
            "date_closed": str(c["date_closed"]) if c["date_closed"] else None,
        },
    }


def pair_questions():
    from typesafe_sdk import Noul, Score

    return {
        "link_state": Score(
            instructions="How do these two venue records relate?", criteria=LEVELS),
        "same_name": Noul(instructions=(
            "Do the two records give the same business name? Ignore case, "
            "punctuation, generic suffixes like restaurant/cafe/takeaway, and "
            "minor spelling variants or transliterations.")),
        "same_site": Noul(instructions=(
            "Do the two records point to the same physical site? Weigh house "
            "number, street and postcode. The first record's coordinates are "
            "often a postcode centroid, so use the address more than distance.")),
        "both_food_venues": Noul(instructions=(
            "Are both records a food or drink venue (restaurant, cafe, takeaway, "
            "pub, bar) rather than a gym, casino, shop, office or other business? "
            "Do not judge cuisine.")),
        "same_brand_other_branch": Noul(instructions=(
            "Do the two records share the same brand/chain but clearly describe "
            "different branches (same chain name, different address/postcode)?")),
    }


def select_questions(cands: list[dict]):
    from typesafe_sdk import Choice, Noul

    crit = {}
    for i, x in enumerate(cands, 1):
        c = x["cand"]
        crit[f"c{i}"] = (
            f"{c['name']} — {c['address'] or 'no address'}, "
            f"{c['postcode'] or 'no postcode'} — "
            f"{(c['cats'] or ['no category'])[0]} — {x['dist']} m away")
    crit["none"] = "None of these candidate records is the same venue."
    return {
        "best_match": Choice(
            instructions=(
                "Which candidate record, if any, is the same physical venue as "
                "`venue`? Same business at the same site; ignore minor spelling, "
                "formatting and generic suffixes. A different branch of a chain, "
                "or a different business at the same address, is not a match."),
            criteria=crit),
        "any_is_same": Noul(
            instructions="Is any candidate record the same physical venue as `venue`?"),
    }


def route_pair(score: float, conf: float, nouls: dict) -> tuple[str, str]:
    if nouls["both_food_venues"] < 0.3:
        return "unlinked", "not a food venue"
    if nouls["same_name"] < 0.35 and nouls["same_site"] < 0.45:
        return "unlinked", "name and site both disagree"
    if nouls["same_brand_other_branch"] > 0.7:
        return "unlinked", "chain, different branch"
    if conf < 0.5:
        return "review", "low confidence"
    return PAIR_DECISION[min(int(score + 0.5), 2)], "score"


def route_select(choice: str, conf: float, any_is_same: float,
                 cands: list[dict]) -> tuple[str, str]:
    if any_is_same < 0.3:
        return "unlinked", "no candidate is the same venue"
    if choice == "none":
        # The model can decline to pick one while still thinking a candidate
        # matches (e.g. two duplicate records of the same venue). Don't discard
        # that signal.
        if any_is_same >= 0.5:
            return "review", "choice=none but any_is_same is high"
        return "unlinked", "choice=none"
    # Two candidates that are duplicates of one venue legitimately split the
    # probability; treat a same-address runner-up as agreement, not doubt.
    picked = cands[int(choice[1:]) - 1]
    for x in cands:
        if x is picked:
            continue
        same_addr = (norm_name(picked["cand"]["address"] or "") ==
                     norm_name(x["cand"]["address"] or "")
                     and picked["cand"]["address"])
        if same_addr and x["ratio"] >= picked["ratio"] - 0.05:
            return "same", f"duplicate cluster; {choice} chosen"
    if conf < 0.5:
        return "review", "low confidence"
    return "same", "choice"


class Cache:
    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self.data = json.loads(path.read_text()) if path.exists() else {}

    def key(self, state: dict, questions: dict, model: str) -> str:
        blob = json.dumps({"s": state, "q": questions, "m": model},
                          sort_keys=True, default=str)
        return hashlib.sha256(blob.encode()).hexdigest()

    def get(self, k: str):
        return self.data.get(k)

    def put(self, k: str, value):
        with self.lock:
            self.data[k] = value
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.data))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="islington")
    ap.add_argument("--fsq", default="data/fsq_places_gb.parquet")
    ap.add_argument("--bbox", default="51.518,-0.142,51.575,-0.075",
                    help="south,west,north,east")
    ap.add_argument("--radius", type=float, default=150)
    ap.add_argument("--model", default=os.environ.get("TYPESAFE_MODEL", "jev-latest"))
    ap.add_argument("--bands", default="review,dup",
                    help="comma list of review,dup,audit")
    ap.add_argument("--review-min", type=float, default=0.62)
    ap.add_argument("--accept-min", type=float, default=0.85)
    ap.add_argument("--dup-min", type=float, default=0.70)
    ap.add_argument("--audit-sample", type=int, default=50)
    ap.add_argument("--audit-seed", type=int, default=0)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--cache", default="data/jev_match_cache.json")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    load_env()
    venues = read_csv(Path(f"results/{args.tag}_venues.csv"))
    enrich_venues(venues, Path("data"), args.tag)
    s, w, n, e = (float(x) for x in args.bbox.split(","))
    bbox = (s, w, n, e)
    fsq = load_fsq(Path(args.fsq), bbox)
    grid = build_grid(fsq)
    print(f"{len(venues)} venues | {len(fsq)} FSQ dining POIs in bbox")

    bands = set(args.bands.split(","))
    work: list[dict] = []
    audit_pool: list[dict] = []
    seen_pairs = set()
    for v in venues:
        cs = candidates(v, grid, args.radius)
        best = cs[0]["ratio"] if cs else 0.0
        if "review" in bands and args.review_min <= best < args.accept_min:
            x = cs[0]
            k = (v["name"], x["cand"]["id"])
            if k not in seen_pairs:
                seen_pairs.add(k)
                work.append({"kind": "pair", "v": v, "cand": x["cand"],
                             "dist": x["dist"], "ratio": x["ratio"]})
        if "dup" in bands:
            plausible = [x for x in cs if x["ratio"] >= args.dup_min][:4]
            if len(plausible) >= 2:
                work.append({"kind": "select", "v": v, "cands": plausible,
                             "ratio": plausible[0]["ratio"]})
        if "audit" in bands and best >= args.accept_min:
            x = cs[0]
            k = (v["name"], x["cand"]["id"])
            if k not in seen_pairs:
                seen_pairs.add(k)
                audit_pool.append({"kind": "audit", "v": v, "cand": x["cand"],
                                   "dist": x["dist"], "ratio": x["ratio"]})

    if "audit" in bands and args.audit_sample > 0:
        import random
        n = min(args.audit_sample, len(audit_pool))
        work.extend(random.Random(args.audit_seed).sample(audit_pool, n))

    # deterministic order so --limit is stable
    if args.limit:
        work = work[: args.limit]
    counts = defaultdict(int)
    for w in work:
        counts[w["kind"]] += 1
    print(f"work items: {dict(counts)}")

    cache = Cache(Path(args.cache))
    client = None
    if not args.dry_run:
        if not os.environ.get("TYPESAFE_API_KEY"):
            raise SystemExit("TYPESAFE_API_KEY missing (.env or environment)")
        from typesafe_sdk import TypeSafeClient
        client = TypeSafeClient(model=args.model, timeout=90)

    def run(item: dict) -> dict:
        v = item["v"]
        if item["kind"] == "select":
            cands = item["cands"]
            state = {"venue": {
                "name": v["name"], "address": v.get("address") or "",
                "postcode": v.get("postcode") or "",
                "street": v.get("street") or "",
                "our_cuisine": v.get("specific") or v.get("family") or "",
            }, "candidates": [{
                "id": f"c{i}", "name": x["cand"]["name"],
                "address": x["cand"]["address"], "postcode": x["cand"]["postcode"],
                "category": (x["cand"]["cats"] or [None])[0],
                "distance_m": x["dist"],
                "date_closed": str(x["cand"]["date_closed"]) if x["cand"]["date_closed"] else None,
            } for i, x in enumerate(cands, 1)]}
            qs = select_questions(cands)
        else:
            state = pair_state(v, item["cand"], item["dist"])
            qs = pair_questions()

        qd = {k: q.model_dump(mode="json", exclude_none=True) for k, q in qs.items()}
        ck = cache.key(state, qd, args.model)
        cached = cache.get(ck)
        if cached is None:
            if args.dry_run:
                cached = None
            else:
                assert client is not None
                resp = client.system_one(state=state, questions=qs)
                cached = {k: a.model_dump(mode="json", exclude_none=False)
                          for k, a in resp.answers.items()}
                cache.put(ck, cached)

        row = {"mode": item["kind"], "our_name": v["name"],
               "our_street": v.get("street", ""), "our_source": v.get("source"),
               "our_cuisine": v.get("specific") or v.get("family") or "",
               "our_address": v.get("address", ""),
               "our_postcode": v.get("postcode", ""),
               "name_ratio": round(item.get("ratio", 0), 3)}
        if item["kind"] == "select":
            row["fsq_name"] = " | ".join(x["cand"]["name"] for x in item["cands"])
            row["fsq_id"] = ""
            if cached:
                a = cached["best_match"]
                row.update({"fsq_id": item["cands"][int(a["choice"][1:]) - 1]["cand"]["id"]
                            if a["choice"] != "none" else "",
                            "fsq_name": item["cands"][int(a["choice"][1:]) - 1]["cand"]["name"]
                            if a["choice"] != "none" else row["fsq_name"],
                            "confidence": a["confidence"], "answer": a["choice"]})
                nouls = {"any_is_same": cached["any_is_same"]["noul"]}
                dec, why = route_select(a["choice"], a["confidence"],
                                        nouls["any_is_same"], item["cands"])
                row["nouls"] = json.dumps(nouls)
                row["decision"], row["reason"] = dec, why
            else:
                row.update({"decision": "dry-run", "reason": "",
                            "nouls": json.dumps({"state": state,
                                                 "questions": list(qs)})})
        else:
            c = item["cand"]
            row.update({"fsq_id": c["id"], "fsq_name": c["name"],
                        "fsq_address": c["address"], "fsq_postcode": c["postcode"],
                        "fsq_category": (c["cats"] or [""])[0],
                        "distance_m": item["dist"],
                        "fsq_date_closed": str(c["date_closed"]) if c["date_closed"] else ""})
            if cached:
                a = cached
                nouls = {k: round(v2["noul"], 3) for k, v2 in a.items() if k != "link_state"}
                row.update({"score": a["link_state"]["score"],
                            "confidence": a["link_state"]["confidence"],
                            "nouls": json.dumps(nouls)})
                dec, why = route_pair(a["link_state"]["score"],
                                      a["link_state"]["confidence"], nouls)
                row["decision"], row["reason"] = dec, why
            else:
                row.update({"decision": "dry-run", "reason": "",
                            "nouls": json.dumps({"state": state,
                                                 "questions": list(qs)})})
        return row

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        rows = list(pool.map(run, work))

    out = Path(args.out or f"results/{args.tag}_jev_matches.csv")
    out.parent.mkdir(exist_ok=True)
    if rows:
        fields: list[str] = []
        for r in rows:
            for k in r:
                if k not in fields:
                    fields.append(k)
        with out.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(rows)
    print(f"wrote {out} ({len(rows)} rows)")
    summary = defaultdict(int)
    for r in rows:
        summary[(r["mode"], r["decision"])] += 1
    for k, n in sorted(summary.items()):
        print(f"  {k[0]:7s} {k[1]:10s} {n}")
    if args.dry_run:
        for r in rows[:2]:
            print(json.dumps(json.loads(r["nouls"]), indent=2)[:1200])


if __name__ == "__main__":
    main()
