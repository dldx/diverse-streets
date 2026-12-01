# /// script
# requires-python = ">=3.10"
# dependencies = ["duckdb"]
# ///
"""Merge FSQ OS Places onto the FHRS+OSM venue inventory.

Pipeline:
  1. dedupe OSM POIs against FHRS via the deterministic `fhrs:id` tag (74 pairs
     in Islington), preferring the FHRS record but taking OSM's precise coords
     and cuisine;
  2. deterministic FSQ bridges: exact normalised name + postcode, exact name
     within 30 m, or same postcode + house number with a decent name ratio;
  3. cheap spatial+name shortlist; accept >=0.85 automatically;
  4. consume the Jev decisions from scripts/confirm_matches_jev.py for the
     review band and duplicate clusters;
  5. one-to-one assignment (one FSQ POI per venue);
  6. provenance-aware cuisine fill (existing OSM/name value always wins).

Run:
  uv run scripts/confirm_matches_jev.py --tag islington --bands review,dup,audit
  uv run scripts/merge_fsq.py --tag islington
"""

from __future__ import annotations

import argparse
import csv
import difflib
import json
import math
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import confirm_matches_jev as cm  # noqa: E402


# FSQ leaf category -> (our family, our specific). Generic labels ("Restaurant",
# "Fast Food Restaurant") are deliberately absent: they are not a cuisine.
FSQ_TO_CUISINE = {
    "café": ("cafe_dessert", "cafe"), "cafe": ("cafe_dessert", "cafe"),
    "coffee shop": ("cafe_dessert", "coffee"),
    "tea room": ("cafe_dessert", "tea"),
    "bubble tea shop": ("cafe_dessert", "bubble tea"),
    "ice cream parlor": ("cafe_dessert", "ice cream"),
    "dessert shop": ("cafe_dessert", "dessert"),
    "bakery": ("cafe_dessert", "bakery"),
    "patisserie": ("cafe_dessert", "bakery"),
    "gelato shop": ("cafe_dessert", "ice cream"),
    "ice cream shop": ("cafe_dessert", "ice cream"),
    "frozen yogurt shop": ("cafe_dessert", "frozen yogurt"),
    "donut shop": ("cafe_dessert", "doughnuts"),
    "cupcake shop": ("cafe_dessert", "cake"),
    "chocolate shop": ("cafe_dessert", "dessert"),
    "juice bar": ("cafe_dessert", "juice"),
    "breakfast spot": ("cafe_dessert", "breakfast"),
    "snack place": ("other", "snack"),
    "sandwich spot": ("other", "sandwich"),
    "deli": ("other", "deli"),
    "diner": ("other", "diner"),
    "food truck": ("other", "street food"),
    "food stand": ("other", "street food"),
    "gastropub": ("british_irish", "gastropub"),
    "pub": ("pub_bar", "pub"), "bar": ("pub_bar", "bar"),
    "cocktail bar": ("pub_bar", "cocktail bar"),
    "wine bar": ("pub_bar", "wine bar"),
    "lounge": ("pub_bar", "lounge"),
    "speakeasy": ("pub_bar", "speakeasy"),
    "hotel bar": ("pub_bar", "bar"),
    "gay bar": ("pub_bar", "bar"),
    "beer garden": ("pub_bar", "beer garden"),
    "sports bar": ("pub_bar", "bar"),
    "beer bar": ("pub_bar", "beer bar"),
    "italian restaurant": ("italian", "italian"),
    "pizzeria": ("italian", "pizza"),
    "indian restaurant": ("indian_south_asian", "indian"),
    "pakistani restaurant": ("indian_south_asian", "pakistani"),
    "bangladeshi restaurant": ("indian_south_asian", "bangladeshi"),
    "nepalese restaurant": ("indian_south_asian", "nepalese"),
    "himalayan restaurant": ("indian_south_asian", "nepalese"),
    "sri lankan restaurant": ("indian_south_asian", "sri lankan"),
    "chinese restaurant": ("east_asian", "chinese"),
    "cantonese restaurant": ("east_asian", "cantonese"),
    "sichuan restaurant": ("east_asian", "sichuan"),
    "taiwanese restaurant": ("east_asian", "taiwanese"),
    "dim sum restaurant": ("east_asian", "dim sum"),
    "dumpling restaurant": ("east_asian", "dumplings"),
    "hot pot restaurant": ("east_asian", "hotpot"),
    "hotpot restaurant": ("east_asian", "hotpot"),
    "ramen restaurant": ("east_asian", "ramen"),
    "japanese restaurant": ("east_asian", "japanese"),
    "sushi restaurant": ("east_asian", "sushi"),
    "korean restaurant": ("east_asian", "korean"),
    "noodle restaurant": ("east_asian", "noodles"),
    "vietnamese restaurant": ("southeast_asian", "vietnamese"),
    "thai restaurant": ("southeast_asian", "thai"),
    "malay restaurant": ("southeast_asian", "malaysian"),
    "malaysian restaurant": ("southeast_asian", "malaysian"),
    "indonesian restaurant": ("southeast_asian", "indonesian"),
    "singaporean restaurant": ("southeast_asian", "singaporean"),
    "filipino restaurant": ("southeast_asian", "filipino"),
    "burmese restaurant": ("southeast_asian", "burmese"),
    "cambodian restaurant": ("southeast_asian", "cambodian"),
    "turkish restaurant": ("turkish_middle_eastern", "turkish"),
    "kebab restaurant": ("turkish_middle_eastern", "kebab"),
    "middle eastern restaurant": ("turkish_middle_eastern", "middle eastern"),
    "falafel restaurant": ("turkish_middle_eastern", "falafel"),
    "lebanese restaurant": ("turkish_middle_eastern", "lebanese"),
    "persian restaurant": ("turkish_middle_eastern", "persian"),
    "afghan restaurant": ("turkish_middle_eastern", "afghan"),
    "syrian restaurant": ("turkish_middle_eastern", "syrian"),
    "israeli restaurant": ("turkish_middle_eastern", "israeli"),
    "yemeni restaurant": ("turkish_middle_eastern", "yemeni"),
    "moroccan restaurant": ("turkish_middle_eastern", "moroccan"),
    "arab restaurant": ("turkish_middle_eastern", "arab"),
    "shawarma restaurant": ("turkish_middle_eastern", "shawarma"),
    "mediterranean restaurant": ("mediterranean", "mediterranean"),
    "greek restaurant": ("mediterranean", "greek"),
    "spanish restaurant": ("mediterranean", "spanish"),
    "tapas restaurant": ("mediterranean", "tapas"),
    "french restaurant": ("european_other", "french"),
    "bistro": ("european_other", "french"),
    "modern european restaurant": ("european_other", "european"),
    "portuguese restaurant": ("european_other", "portuguese"),
    "german restaurant": ("european_other", "german"),
    "polish restaurant": ("european_other", "polish"),
    "russian restaurant": ("european_other", "russian"),
    "ukrainian restaurant": ("european_other", "ukrainian"),
    "georgian restaurant": ("european_other", "georgian"),
    "english restaurant": ("british_irish", "british"),
    "irish restaurant": ("british_irish", "irish"),
    "irish pub": ("british_irish", "irish"),
    "scottish restaurant": ("british_irish", "scottish"),
    "fish and chips shop": ("british_irish", "fish & chips"),
    "seafood restaurant": ("british_irish", "seafood"),
    "steakhouse": ("chicken_burgers", "steakhouse"),
    "american restaurant": ("chicken_burgers", "american"),
    "burger joint": ("chicken_burgers", "burger"),
    "fried chicken joint": ("chicken_burgers", "fried chicken"),
    "bbq joint": ("chicken_burgers", "barbecue"),
    "mexican restaurant": ("latin_american", "mexican"),
    "tex-mex restaurant": ("latin_american", "tex-mex"),
    "taco place": ("latin_american", "mexican"),
    "burrito restaurant": ("latin_american", "mexican"),
    "brazilian restaurant": ("latin_american", "brazilian"),
    "colombian restaurant": ("latin_american", "colombian"),
    "peruvian restaurant": ("latin_american", "peruvian"),
    "argentinian restaurant": ("latin_american", "argentinian"),
    "venezuelan restaurant": ("latin_american", "venezuelan"),
    "cuban restaurant": ("latin_american", "cuban"),
    "latin american restaurant": ("latin_american", "latin american"),
    "caribbean restaurant": ("african_caribbean", "caribbean"),
    "jamaican restaurant": ("african_caribbean", "jamaican"),
    "african restaurant": ("african_caribbean", "african"),
    "ethiopian restaurant": ("african_caribbean", "ethiopian"),
    "eritrean restaurant": ("african_caribbean", "eritrean"),
    "somali restaurant": ("african_caribbean", "somali"),
    "nigerian restaurant": ("african_caribbean", "nigerian"),
    "ghanaian restaurant": ("african_caribbean", "ghanaian"),
    "west african restaurant": ("african_caribbean", "west african"),
    "vegan and vegetarian restaurant": ("other", "vegetarian"),
    "salad restaurant": ("other", "salad"),
    "asian restaurant": ("east_asian", "asian"),
}


def fsq_cuisine(cats: list[str] | None) -> tuple[str, str] | None:
    if not cats:
        return None
    for cat in cats:
        leaf = cat.split(" > ")[-1].strip().lower()
        if leaf in FSQ_TO_CUISINE:
            return FSQ_TO_CUISINE[leaf]
    return None


def house_number(addr: str) -> str:
    m = re.match(r"\s*(\d+[a-z]?(?:\s*[-–]\s*\d+[a-z]?)?)", addr or "")
    return m.group(1).replace(" ", "") if m else ""


def simpson(counts: dict[str, int]) -> float:
    n = sum(counts.values())
    return 0.0 if n < 2 else 1.0 - sum((c / n) ** 2 for c in counts.values())


def dedupe_with_fhrs_id(venues: list[dict]) -> tuple[list[dict], int]:
    by_fhrs_id = {v["fhrs_id"]: v for v in venues
                  if v["source"] == "fhrs" and v["fhrs_id"]}
    keep, dropped = [], 0
    for v in venues:
        if v["source"] != "osm" or not v["fhrs_id"]:
            keep.append(v)
            continue
        twin = by_fhrs_id.get(v["fhrs_id"])
        if twin is None:
            keep.append(v)
            continue
        dropped += 1
        twin["lat"], twin["lon"] = v["lat"], v["lon"]
        if not twin.get("address") and v.get("address"):
            twin["address"] = v["address"]
        if not twin.get("website") and v.get("website"):
            twin["website"] = v["website"]
        if not twin.get("family") and v.get("family"):
            twin["family"], twin["specific"] = v["family"], v["specific"]
            twin["cuisine_source"] = "osm via fhrs:id"
    return keep, dropped


def load_jev(path: Path) -> tuple[dict, dict]:
    pair, select = {}, {}
    if not path.exists():
        return pair, select
    for r in csv.DictReader(path.open(encoding="utf-8")):
        key = (r["our_name"], r["our_street"])
        if r["mode"] == "select":
            select[key] = r
        else:
            pair[(r["our_name"], r["our_street"], r.get("fsq_id", ""))] = r
    return pair, select


def same_venue(a: dict, b: dict) -> bool:
    """True when two inventory rows describe the same physical venue.

    Allows duplicate records (name variants at one address) to share one FSQ
    POI, while keeping genuinely different businesses separate.
    """
    na, nb = cm.norm_name(a["name"]), cm.norm_name(b["name"])
    if not na or not nb:
        return False
    name_ok = (na == nb
               or difflib.SequenceMatcher(None, na, nb).ratio() >= 0.9)
    if not name_ok:
        return False
    pca = (a.get("postcode") or "").replace(" ", "").upper()
    pcb = (b.get("postcode") or "").replace(" ", "").upper()
    if pca and pcb and pca == pcb:
        return True
    return math.hypot((a["lat"] - b["lat"]) * 111320,
                      (a["lon"] - b["lon"]) * 111320
                      * math.cos(math.radians(a["lat"]))) <= 25


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="islington")
    ap.add_argument("--fsq", default="data/fsq_places_gb.parquet")
    ap.add_argument("--bbox", default="51.518,-0.142,51.575,-0.075")
    ap.add_argument("--radius", type=float, default=150)
    ap.add_argument("--jev", default=None)
    ap.add_argument("--resolutions", default=None)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    venues = cm.read_csv(Path(f"results/{args.tag}_venues.csv"))
    cm.enrich_venues(venues, Path("data"), args.tag)
    for v in venues:
        v.setdefault("cuisine_source", "existing" if v.get("family") else "")
    n_in = len(venues)
    venues, dropped = dedupe_with_fhrs_id(venues)
    print(f"venues: {n_in} -> {len(venues)} (merged {dropped} OSM/FHRS duplicates via fhrs:id)")

    s, w, n, e = (float(x) for x in args.bbox.split(","))
    fsq = cm.load_fsq(Path(args.fsq), (s, w, n, e))
    grid = cm.build_grid(fsq)
    pair_jev, select_jev = load_jev(Path(args.jev or f"results/{args.tag}_jev_matches.csv"))
    print(f"Jev decisions loaded: {len(pair_jev)} pairs, {len(select_jev)} selects")

    accepted: list[dict] = []
    reviews: list[dict] = []
    for v in venues:
        cs = cm.candidates(v, grid, args.radius)
        if not cs:
            continue
        key = (v["name"], v.get("street", ""))
        chosen = None
        method = reason = ""

        sel = select_jev.get(key)
        if sel:
            if sel["decision"] == "same" and sel.get("fsq_id"):
                match = next((x for x in cs if x["cand"]["id"] == sel["fsq_id"]), None)
                if match:
                    chosen, method, reason = match, "jev_select", "duplicate cluster"
                else:
                    reviews.append({"v": v, "cand": cs[0], "reason": "jev picked candidate outside shortlist"})
                    continue
            elif sel["decision"] == "review":
                reviews.append({"v": v, "cand": cs[0], "reason": "jev select review"})
                continue
            else:
                continue

        if chosen is None:
            best = cs[0]
            same_pc = (v.get("postcode") and best["cand"]["postcode"]
                       and v["postcode"].replace(" ", "").upper()
                       == best["cand"]["postcode"].replace(" ", "").upper())
            same_hn = (house_number(v.get("address", ""))
                       and house_number(v.get("address", ""))
                       == house_number(best["cand"]["address"] or ""))
            exact = cm.norm_name(v["name"]) == cm.norm_name(best["cand"]["name"])
            if exact and same_pc:
                chosen, method, reason = best, "deterministic", "exact name + postcode"
            elif exact and best["dist"] <= 30:
                chosen, method, reason = best, "deterministic", "exact name + <=30 m"
            elif same_pc and same_hn and best["ratio"] >= 0.6:
                chosen, method, reason = best, "deterministic", "postcode + house number"
            else:
                j = pair_jev.get((v["name"], v.get("street", ""), best["cand"]["id"]))
                if j and j["decision"] == "same":
                    chosen, method, reason = best, "jev", "pair confirmed"
                elif j and j["decision"] == "unlinked":
                    continue
                elif j and j["decision"] == "review":
                    reviews.append({"v": v, "cand": best, "reason": "jev review"})
                    continue
                elif best["ratio"] >= 0.85:
                    chosen, method, reason = best, "cheap_auto", "name ratio >= 0.85"
                elif best["ratio"] >= 0.62:
                    reviews.append({"v": v, "cand": best, "reason": "unconfirmed review band"})
                    continue
                else:
                    continue

        accepted.append({"v": v, "cand": chosen, "method": method,
                         "reason": reason, "dist": chosen["dist"],
                         "ratio": chosen["ratio"]})

    # one FSQ POI per venue, one venue per FSQ POI
    rank = {"deterministic": 0, "jev_select": 1, "jev": 2, "cheap_auto": 3}
    accepted.sort(key=lambda a: (rank[a["method"]], -a["ratio"], a["dist"]))
    used: dict[str, dict] = {}
    final: list[dict] = []
    for a in accepted:
        fid = a["cand"]["cand"]["id"]
        if fid in used:
            prev = used[fid]
            if same_venue(prev["v"], a["v"]):
                a["method"] = a["method"] + "_dup"
                final.append(a)
                continue
            reviews.append({"v": a["v"], "cand": a["cand"],
                            "reason": f"FSQ POI already matched to {prev['v']['name']}"})
            continue
        used[fid] = a
        final.append(a)
    # Apply the second-stage review resolutions (authoritative for review rows).
    res_path = Path(args.resolutions or f"results/{args.tag}_review_resolutions.csv")
    n_res = 0
    if res_path.exists():
        fsq_by_id = {c["id"]: c for c in fsq}
        resolutions = {(r["our_name"], r["our_street"]): r
                       for r in csv.DictReader(res_path.open(encoding="utf-8"))}
        for v in venues:
            r = resolutions.get((v["name"], v.get("street", "")))
            if not r or any(a["v"] is v for a in final):
                continue
            if r["decision"] == "same":
                c = fsq_by_id.get(r["fsq_id"])
                if not c:
                    continue
                ratio = difflib.SequenceMatcher(
                    None, cm.norm_name(v["name"]), cm.norm_name(c["name"])).ratio()
                dist = round(math.hypot(
                    (v["lat"] - c["lat"]) * 111320,
                    (v["lon"] - c["lon"]) * 111320
                    * math.cos(math.radians(v["lat"]))))
                share = str(r.get("allow_share")) == "True"
                final.append({"v": v,
                              "cand": {"cand": c, "dist": dist, "ratio": ratio},
                              "dist": dist, "ratio": ratio,
                              "method": "resolved_dup" if share else "resolved",
                              "reason": r.get("note", "")})
                reviews = [x for x in reviews if x["v"] is not v]
                n_res += 1
            elif r["decision"] == "unlinked":
                reviews = [x for x in reviews if x["v"] is not v]
        print(f"applied {n_res} review resolutions from {res_path}")

    print(f"accepted {len(final)} | review {len(reviews)} | FSQ POIs used {len(used)}")

    # build merged rows
    rows_out = []
    for v in venues:
        match = next((a for a in final if a["v"] is v), None)
        row = {k: v.get(k, "") for k in
               ("source", "name", "lat", "lon", "family", "specific", "street",
                "street_source", "matched", "chain", "cuisine_source")}
        row.update({"fhrs_id": v.get("fhrs_id", ""), "address": v.get("address", ""),
                    "postcode": v.get("postcode", ""), "rating": v.get("rating", "")})
        if match:
            c = match["cand"]["cand"]
            cat_path = (c["cats"] or [""])[0]
            leaf = cat_path.split(" > ")[-1]
            fam_spec = fsq_cuisine(c["cats"])
            # Pub/bar labels are venue types, not cuisines; leave them out of
            # the index (same rule as analyze.py).
            if not row["family"] and fam_spec and fam_spec[0] != "pub_bar":
                row["family"], row["specific"] = fam_spec
                row["cuisine_source"] = "fsq"
            row.update({
                "fsq_place_id": c["id"], "fsq_name": c["name"],
                "fsq_category": leaf, "fsq_category_path": cat_path,
                "fsq_address": c["address"] or "", "fsq_postcode": c["postcode"] or "",
                "fsq_date_closed": str(c["date_closed"]) if c["date_closed"] else "",
                "fsq_flags": ",".join(c["flags"] or []),
                "match_method": match["method"], "match_reason": match["reason"],
                "match_ratio": round(match["ratio"], 3),
                "match_distance_m": match["dist"],
            })
        else:
            rev = next((r for r in reviews if r["v"] is v), None)
            row["match_method"] = "review" if rev else ""
            row["match_reason"] = rev["reason"] if rev else ""
        rows_out.append(row)

    out = Path(args.out or f"results/{args.tag}_venues_merged.csv")
    out.parent.mkdir(exist_ok=True)
    fields: list[str] = []
    for r in rows_out:
        for k in r:
            if k not in fields:
                fields.append(k)
    with out.open("w", newline="", encoding="utf-8") as f:
        wtr = csv.DictWriter(f, fieldnames=fields)
        wtr.writeheader()
        wtr.writerows(rows_out)
    print(f"wrote {out} ({len(rows_out)} rows)")

    # summary
    before = sum(1 for v in venues if v.get("family"))
    after = sum(1 for r in rows_out if r.get("family"))
    by_method = defaultdict(int)
    for a in final:
        by_method[a["method"]] += 1
    print(f"cuisine coverage: {before}/{len(venues)} ({before/len(venues):.0%})"
          f" -> {after}/{len(venues)} ({after/len(venues):.0%})")
    print("matches by method:", dict(by_method))

    def leaderboard(rs, label):
        by_street = defaultdict(lambda: defaultdict(int))
        for r in rs:
            fam, chain = r.get("family"), r.get("chain")
            if not fam or fam == "pub_bar" or chain == "True":
                continue
            by_street[r.get("street") or "(none)"][fam] += 1
        ranked = []
        for st, mix in by_street.items():
            n = sum(mix.values())
            if n >= 6:
                ranked.append((simpson(mix), st, n, len(mix)))
        ranked.sort(reverse=True)
        print(f"\n{label} (independents, streets with >=6):")
        for sc, st, n, k in ranked[:8]:
            print(f"  {sc:.3f}  {n:3d} venues  {k:2d} families  {st}")

    leaderboard(rows_out, f"Top streets, merged cuisine ({args.tag})")


if __name__ == "__main__":
    main()
