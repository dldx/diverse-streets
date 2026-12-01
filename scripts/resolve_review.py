# /// script
# requires-python = ">=3.10"
# dependencies = ["duckdb", "typesafe-sdk"]
# ///
"""Resolve the merge review queue with a second, evidence-rich Jev judgment.

The first Jev pass (pair/select) leaves genuinely ambiguous cases, one-to-one
conflicts (duplicate FHRS rows sharing one FSQ POI), and a few picks outside the
shortlist. This pass gives Jev the computed evidence (name ratio, postcode and
house-number agreement, distance, chain flag) and asks one binary question:
is this the same physical business at the same site?

Writes results/{tag}_review_resolutions.csv, consumed by merge_fsq.py.

Run:
  uv run scripts/resolve_review.py --tag islington
  uv run scripts/merge_fsq.py --tag islington
"""

from __future__ import annotations

import argparse
import csv
import difflib
import hashlib
import json
import math
import os
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import confirm_matches_jev as cm  # noqa: E402


def load_env(path: Path = Path(".env")) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def house_number(addr: str) -> str:
    import re
    m = re.match(r"\s*(\d+[a-z]?(?:\s*[-–]\s*\d+[a-z]?)?)", addr or "")
    return m.group(1).replace(" ", "") if m else ""


def distance_m(a: dict, b: dict) -> int:
    return round(math.hypot(
        (a["lat"] - b["lat"]) * 111320,
        (a["lon"] - b["lon"]) * 111320 * math.cos(math.radians(a["lat"]))))


def norm_pc(p: str) -> str:
    return (p or "").replace(" ", "").upper()


def load_jev(path: Path) -> tuple[dict, dict]:
    pair, select = {}, {}
    if not path.exists():
        return pair, select
    for r in csv.DictReader(path.open(encoding="utf-8")):
        key = (r["our_name"], r["our_street"])
        if r["mode"] == "select":
            select[key] = r
        elif r.get("fsq_id"):
            pair.setdefault(key, []).append(r)
    return pair, select


def second_stage_questions():
    from typesafe_sdk import Choice

    return {
        "relationship": Choice(
            instructions=(
                "How do `venue` and `candidate` relate, given the computed "
                "`evidence`?"),
            criteria={
                "same_name": (
                    "Same business at the same site; names differ only by minor "
                    "spelling, punctuation, spacing or a generic suffix "
                    "(Cafe/Restaurant/Takeaway)."),
                "same_renamed": (
                    "The same physical venue, but renamed/rebranded, or one "
                    "record names the kitchen/operator inside the other."),
                "different_branch": (
                    "The same brand/chain but at different addresses (another "
                    "branch)."),
                "different_site": "Different businesses at different sites.",
                "different_same_site": (
                    "Different businesses sharing one address/building (e.g. a "
                    "cafe inside a pub, two operators in one unit)."),
            },
        ),
    }


def binary_questions():
    from typesafe_sdk import Choice

    return {
        "verdict": Choice(
            instructions=(
                "Are `venue` and `candidate` the same business trading at the "
                "same physical site? Renaming/rebranding or a generic/location "
                "suffix still counts as the same; a different branch or a "
                "different operator in the same building does not."),
            criteria={
                "same": "One business trading at this one site (name variations and rebrands allowed).",
                "different": "Different businesses: another branch, a different site, or a different operator sharing the address.",
            },
        ),
    }


def shared_tokens(a: str, b: str) -> int:
    ta = {t for t in cm.norm_name(a).split() if len(t) >= 5}
    tb = {t for t in cm.norm_name(b).split() if len(t) >= 5}
    return len(ta & tb)


def token_containment(a: str, b: str) -> bool:
    ta, tb = cm.norm_name(a).split(), cm.norm_name(b).split()
    if not ta or not tb:
        return False
    short, long = sorted((ta, tb), key=len)

    def matches(x: str, y: str) -> bool:
        return x == y or (len(x) >= 5 and y.startswith(x)) or (len(y) >= 5 and x.startswith(y))

    return (len(long) - len(short) <= 2
            and all(any(matches(x, y) for y in long) for x in short))


def route(probs: dict) -> tuple[str, str]:
    same = probs.get("same_name", 0) + probs.get("same_renamed", 0)
    diff = (probs.get("different_branch", 0) + probs.get("different_site", 0)
            + probs.get("different_same_site", 0))
    if diff >= 0.6:
        return "unlinked", "different site/branch"
    if same >= 0.7 and diff <= 0.25:
        return "same", "same site"
    if same <= 0.3 and diff >= 0.4:
        return "unlinked", "evidence rejects"
    return "review", "still ambiguous"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="islington")
    ap.add_argument("--merged", default=None)
    ap.add_argument("--jev", default=None)
    ap.add_argument("--fsq", default="data/fsq_places_gb.parquet")
    ap.add_argument("--bbox", default="51.518,-0.142,51.575,-0.075")
    ap.add_argument("--radius", type=float, default=150)
    ap.add_argument("--model", default=os.environ.get("TYPESAFE_MODEL", "jev-latest"))
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", default=None)
    ap.add_argument("--cache", default="data/jev_review_cache.json")
    args = ap.parse_args()

    load_env()
    merged_path = Path(args.merged or f"results/{args.tag}_venues_merged.csv")
    rows = list(csv.DictReader(merged_path.open(encoding="utf-8")))
    reviews = [r for r in rows if r.get("match_method") == "review"]
    print(f"review queue: {len(reviews)} rows")
    if args.limit:
        reviews = reviews[: args.limit]

    s, w, n, e = (float(x) for x in args.bbox.split(","))
    fsq = cm.load_fsq(Path(args.fsq), (s, w, n, e))
    fsq_by_id = {c["id"]: c for c in fsq}
    winner_by_fsq = {}
    for r in rows:
        fid = r.get("fsq_place_id") or ""
        if fid and fid not in winner_by_fsq:
            winner_by_fsq[fid] = r

    pair_jev, select_jev = load_jev(Path(args.jev or f"results/{args.tag}_jev_matches.csv"))

    def venue(row: dict) -> dict:
        v = dict(row)
        v["lat"] = float(v["lat"])
        v["lon"] = float(v["lon"])
        return v

    def intended_candidate(row: dict) -> tuple[dict | None, str]:
        key = (row["name"], row["street"])
        fid = ""
        sel = select_jev.get(key)
        if sel and sel.get("fsq_id"):
            fid = sel["fsq_id"]
        if not fid:
            cands = [p for p in pair_jev.get(key, []) if p.get("fsq_id")]
            cands.sort(key=lambda p: float(p.get("confidence") or 0), reverse=True)
            if cands:
                fid = cands[0]["fsq_id"]
        if not fid:
            v = venue(row)
            cs = cm.candidates(v, grid, args.radius)
            if cs:
                fid = cs[0]["cand"]["id"]
        return fsq_by_id.get(fid), fid

    grid = cm.build_grid(fsq)
    cache_path = Path(args.cache)
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    questions = second_stage_questions()
    qd = {k: q.model_dump(mode="json", exclude_none=True) for k, q in questions.items()}
    binary_q = binary_questions()
    bqd = {k: q.model_dump(mode="json", exclude_none=True) for k, q in binary_q.items()}
    client = None
    if not os.environ.get("TYPESAFE_API_KEY"):
        raise SystemExit("TYPESAFE_API_KEY missing (.env or environment)")
    from typesafe_sdk import TypeSafeClient
    assert client is not None or True
    client = TypeSafeClient(model=args.model, timeout=90)

    def resolve(row: dict) -> dict:
        v = venue(row)
        cand, fid = intended_candidate(row)
        out = {"our_name": row["name"], "our_street": row["street"],
               "fsq_id": fid, "fsq_name": cand["name"] if cand else "",
               "fsq_postcode": (cand["postcode"] or "") if cand else "",
               "decision": "review", "allow_share": False,
               "method": "second_stage", "note": ""}
        if cand is None:
            out["note"] = "no candidate found"
            return out
        ev = {
            "name_ratio": round(difflib.SequenceMatcher(
                None, cm.norm_name(v["name"]), cm.norm_name(cand["name"])).ratio(), 3),
            "postcode_match": bool(norm_pc(row.get("postcode") or "") and
                                   norm_pc(row.get("postcode") or "") == norm_pc(cand["postcode"] or "")),
            "house_number_match": bool(house_number(row.get("address", "")) and
                                       house_number(row.get("address", ""))
                                       == house_number(cand["address"] or "")),
            "distance_m": distance_m(v, cand),
            "our_chain": str(row.get("chain")) == "True",
            "candidate_closed": bool(cand["date_closed"]),
        }
        state = {
            "venue": {"name": v["name"], "address": row.get("address", ""),
                      "postcode": row.get("postcode", ""), "street": row.get("street", ""),
                      "cuisine": v.get("specific") or v.get("family") or "",
                      "source": row.get("source"), "chain": ev["our_chain"]},
            "candidate": {"name": cand["name"], "address": cand["address"] or "",
                          "postcode": cand["postcode"] or "",
                          "category_path": (cand["cats"] or [""])[0],
                          "date_closed": str(cand["date_closed"]) if cand["date_closed"] else None},
            "evidence": ev,
        }
        ck = hashlib.sha256(json.dumps({"s": state, "q": qd, "m": args.model},
                                       sort_keys=True, default=str).encode()).hexdigest()
        if ck in cache:
            ans = cache[ck]
        else:
            resp = client.system_one(state=state, questions=questions)
            ans = {k: a.model_dump(mode="json") for k, a in resp.answers.items()}
            cache[ck] = ans
        probs = ans["relationship"]["probabilities"]
        contain = ((token_containment(v["name"], cand["name"])
                    or (shared_tokens(v["name"], cand["name"]) >= 2
                        and ev["distance_m"] <= 20))
                   and ev["distance_m"] <= 100
                   and probs.get("different_branch", 0) < 0.6)
        if contain:
            dec, why = "same", "name overlap"
        else:
            dec, why = route(probs)
        if dec == "review":
            if False:
                pass
            else:
                bck = hashlib.sha256(json.dumps(
                    {"s": state, "q": bqd, "m": args.model},
                    sort_keys=True, default=str).encode()).hexdigest()
                if bck in cache:
                    bans = cache[bck]
                else:
                    resp = client.system_one(state=state, questions=binary_q)
                    bans = {k: a.model_dump(mode="json") for k, a in resp.answers.items()}
                    cache[bck] = bans
                vp = bans["verdict"]["probabilities"]
                out["verdict_same"] = round(vp.get("same", 0), 3)
                if vp.get("same", 0) >= 0.7:
                    dec, why = "same", "binary verdict"
                elif vp.get("different", 0) >= 0.6:
                    dec, why = "unlinked", "binary verdict"
        out.update({"decision": dec, "note": why,
                    "same": round(probs.get("same_name", 0)
                                  + probs.get("same_renamed", 0), 3),
                    "branch": round(probs.get("different_branch", 0), 3),
                    "name_ratio": ev["name_ratio"],
                    "postcode_match": ev["postcode_match"],
                    "house_number_match": ev["house_number_match"],
                    "distance_m": ev["distance_m"],
                    "allow_share": dec == "same" and fid in winner_by_fsq})
        return out

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        out_rows = list(pool.map(resolve, reviews))
    cache_path.write_text(json.dumps(cache))

    out = Path(args.out or f"results/{args.tag}_review_resolutions.csv")
    existing = {}
    if out.exists():
        for r in csv.DictReader(out.open(encoding="utf-8")):
            existing[(r["our_name"], r["our_street"])] = r
    for r in out_rows:
        existing[(r["our_name"], r["our_street"])] = r
    out_rows = list(existing.values())
    fields = ["our_name", "our_street", "fsq_id", "fsq_name", "fsq_postcode",
              "decision", "allow_share", "method", "note", "same", "branch",
              "name_ratio", "postcode_match", "house_number_match", "distance_m",
              "verdict_same"]
    with out.open("w", newline="", encoding="utf-8") as f:
        wtr = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        wtr.writeheader()
        wtr.writerows(out_rows)
    summary = defaultdict(int)
    for r in out_rows:
        summary[r["decision"]] += 1
    print(f"wrote {out}: {dict(summary)}")


if __name__ == "__main__":
    main()
