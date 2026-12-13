# /// script
# requires-python = ">=3.10"
# dependencies = ["duckdb>=1.0", "pandas>=2.0", "scikit-learn>=1.3"]
# ///
"""Prioritise ambiguous cuisine POIs for web verification.

This is a local, read-only analysis over three committed/ignored result files:

  results/cuisine_web_resolutions_full.csv  processed non-chain rows
  results/ambiguous_cuisine_pois.csv        the ambiguous-cuisine inventory
  results/london_venues.csv                 per-venue provenance / match fields

It answers three questions:

1. What are the review/outcome statistics of the processed POIs, and which
   inventory features predict a cuisine *change*?
2. Can an interpretable decision tree turn those features into a simple risk
   score (0-100) for "searching this venue is worth a credit"?
3. Which of the unprocessed non-chain, primary-ambiguous POIs should be
   searched first?

Outputs a printed report and ``results/cuisine_priority_queue.csv`` (gitignored:
it carries venue PII).

Run:
  uv run scripts/analyse_cuisine_priority.py
  uv run scripts/analyse_cuisine_priority.py \\
      --resolutions results/cuisine_web_resolutions_full.csv \\
      --inventory results/ambiguous_cuisine_pois.csv \\
      --venues results/london_venues.csv \\
      --out results/cuisine_priority_queue.csv
"""

from __future__ import annotations

import argparse
import math
import warnings
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
from sklearn.inspection import permutation_importance
from sklearn.tree import DecisionTreeClassifier, export_text

warnings.filterwarnings("ignore", message="X does not have valid feature names")

FLAGS = [
    "fsq_multi_cuisine",
    "fsq_late_label",
    "cuisine_conflict",
    "fsq_backfill",
]

# `current_specific` values that describe a venue *format* rather than a
# national/regional cuisine. These are the labels most likely to hide a
# mismatch (e.g. "Café" that is really Italian).
GENERIC_SPECIFICS = {
    "",
    "cafe",
    "coffee",
    "tea",
    "bakery",
    "dessert",
    "cake",
    "doughnuts",
    "ice cream",
    "frozen yogurt",
    "sandwich",
    "breakfast",
    "deli",
    "diner",
    "juice",
    "salad",
    "snack",
    "street food",
    "bubble tea",
}

LABEL_DELIM = " | "


# ---------------------------------------------------------------------------
# Loading and joining
# ---------------------------------------------------------------------------


_CON = duckdb.connect()


def read_csv(path: str) -> pd.DataFrame:
    """Read a CSV as all-varchar through duckdb (parity with the inventory
    script); empty fields come back as NaN and are normalised downstream."""
    return _CON.execute(
        "SELECT * FROM read_csv_auto(?, all_varchar=true, header=true)", [path]
    ).df()


def clean(value, fallback: str = "") -> str:
    if value is None:
        return fallback
    try:
        if pd.isna(value):
            return fallback
    except (TypeError, ValueError):
        pass
    value = str(value).strip()
    return value if value else fallback


def make_key(fsq_place_id: str, name: str, street: str) -> str:
    """Stable join key: FSQ id + name, falling back to name + street."""
    fsq = clean(fsq_place_id)
    nm = clean(name).lower()
    if fsq:
        return f"id::{fsq}::{nm}"
    return f"ns::{nm}::{clean(street).lower()}"


def add_key(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["_key"] = [
        make_key(f, n, s)
        for f, n, s in zip(
            df.get("fsq_place_id", ""),
            df.get("name", ""),
            df.get("street", ""),
        )
    ]
    return df


def prefixed(df: pd.DataFrame, prefix: str, columns: list[str]) -> pd.DataFrame:
    keep = ["_key"] + [c for c in columns if c in df.columns]
    out = df[keep].copy()
    out = out.rename(columns={c: f"{prefix}{c}" for c in keep if c != "_key"})
    return out


def load_and_join(args) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, int]]:
    proc = add_key(read_csv(args.resolutions))
    inv = add_key(read_csv(args.inventory))
    venues = add_key(read_csv(args.venues))

    diag: dict[str, int] = {"processed_rows": len(proc), "inventory_rows": len(inv)}

    # Keep the first row per key; counts are reported so duplicate keys are
    # visible rather than silently hiding rows.
    diag["inventory_duplicate_keys"] = int(inv["_key"].duplicated().sum())
    diag["venues_duplicate_keys"] = int(venues["_key"].duplicated().sum())
    inv_u = inv.drop_duplicates("_key", keep="first")
    ven_u = venues.drop_duplicates("_key", keep="first")

    inv_cols = [
        "address",
        "postcode",
        "borough_tag",
        "street",
        "current_family",
        "current_specific",
        "cuisine_source",
        "fsq_category_first",
        "all_labels",
        "recognized_labels",
        "ambiguity_flags",
        "primary_ambiguous",
        "chain",
    ]
    ven_cols = [
        "source",
        "match_method",
        "match_ratio",
        "match_reason",
        "street_source",
        "fhrs_id",
        "rating",
    ]

    inv_cols = inv_cols + ["name"]
    joined = proc.merge(
        prefixed(inv_u, "inv_", inv_cols), on="_key", how="left"
    ).merge(prefixed(ven_u, "ven_", ven_cols), on="_key", how="left")

    diag["processed_unmatched_inventory"] = int(joined["inv_name"].isna().sum())
    diag["processed_unmatched_venues"] = int(joined["ven_source"].isna().sum())

    # Coalesce duplicate concept columns, preferring the processed row (the
    # fields the resolver actually used) and falling back to the inventory.
    for col in [
        "address",
        "postcode",
        "borough_tag",
        "street",
        "current_family",
        "current_specific",
        "cuisine_source",
        "chain",
    ]:
        inv_col = f"inv_{col}"
        if inv_col in joined:
            joined[col] = joined[col].where(
                joined[col].astype(str).str.strip().ne(""), joined[inv_col]
            )

    for col in ["source", "match_method", "match_ratio", "street_source", "fhrs_id", "rating"]:
        joined[col] = joined.get(f"ven_{col}", "")

    joined["fsq_category_first"] = joined.get("inv_fsq_category_first", "")
    joined["all_labels"] = joined.get("inv_all_labels", "")
    joined["recognized_labels"] = joined.get("inv_recognized_labels", "")
    joined["ambiguity_flags"] = joined.get("inv_ambiguity_flags", "")
    joined["primary_ambiguous"] = joined.get("inv_primary_ambiguous", "true")

    # Unprocessed pool: non-chain, primary-ambiguous inventory rows with no
    # processed resolution.
    processed_keys = set(joined["_key"])
    raw_pool = inv[
        inv["chain"].str.lower().isin(["false", "0", "no"])
        & inv["primary_ambiguous"].str.lower().isin(["true", "1", "yes"])
        & ~inv["_key"].isin(processed_keys)
    ].copy()
    diag["pool_rows_before_dedupe"] = len(raw_pool)
    pool = raw_pool.drop_duplicates("_key", keep="first").copy()
    diag["pool_rows"] = len(pool)
    diag["pool_duplicate_venue_rows"] = len(raw_pool) - len(pool)

    pool = pool.merge(prefixed(ven_u, "ven_", ven_cols), on="_key", how="left")
    pool["address"] = pool["address"].where(pool["address"].str.strip().ne(""), "")
    pool["postcode"] = pool["postcode"].where(pool["postcode"].str.strip().ne(""), "")
    for col in ["source", "match_method", "match_ratio", "street_source", "fhrs_id", "rating"]:
        pool[col] = pool.get(f"ven_{col}", "")
    diag["pool_unmatched_venues"] = int(pool["source"].fillna("").eq("").sum())

    return joined, pool, diag


# ---------------------------------------------------------------------------
# Feature engineering
# ---------------------------------------------------------------------------


def split_labels(value: str) -> list[str]:
    return [x.strip() for x in clean(value).split(LABEL_DELIM) if x.strip()]


def bucket_labels(n: int) -> str:
    if n <= 1:
        return "1"
    if n == 2:
        return "2"
    return "3+"


def add_features(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    for col in [
        "address",
        "postcode",
        "borough_tag",
        "street",
        "current_family",
        "current_specific",
        "cuisine_source",
        "fsq_category_first",
        "all_labels",
        "recognized_labels",
        "ambiguity_flags",
        "source",
        "match_method",
        "match_ratio",
        "street_source",
        "fhrs_id",
        "rating",
    ]:
        if col not in df:
            df[col] = ""
        df[col] = df[col].fillna("").astype(str).str.strip()

    df["cuisine_source_f"] = df["cuisine_source"].replace("", "blank")
    df["current_family_f"] = df["current_family"].replace("", "blank")
    df["current_specific_f"] = df["current_specific"].replace("", "blank")
    df["fsq_category_f"] = df["fsq_category_first"].replace("", "blank")

    df["has_address"] = np.where(df["address"].ne(""), "yes", "no")
    df["has_postcode"] = np.where(df["postcode"].ne(""), "yes", "no")
    df["has_fhrs_id"] = np.where(df["fhrs_id"].ne(""), "yes", "no")
    df["has_rating"] = np.where(df["rating"].ne(""), "yes", "no")

    flags = df["ambiguity_flags"].apply(
        lambda s: {f for f in str(s).split(";") if f.strip()}
    )
    for flag in FLAGS:
        df[f"flag_{flag}"] = flags.map(lambda fs, f=flag: f in fs).astype(int)
    df["flags_combo"] = flags.map(
        lambda fs: ";".join(sorted(fs)) if fs else "none"
    )

    n_labels = df["all_labels"].map(lambda s: len(split_labels(s)))
    n_recognized = df["recognized_labels"].map(lambda s: len(split_labels(s)))
    df["n_labels"] = n_labels
    df["n_recognized"] = n_recognized
    df["n_labels_bucket"] = n_labels.map(bucket_labels)
    df["n_recognized_bucket"] = n_recognized.map(
        lambda n: "0" if n == 0 else ("1" if n == 1 else "2+")
    )

    df["generic_specific"] = df["current_specific_f"].isin(GENERIC_SPECIFICS)
    df["generic_specific_f"] = np.where(df["generic_specific"], "yes", "no")

    ratios = pd.to_numeric(df["match_ratio"], errors="coerce")
    df["match_ratio_bucket"] = pd.cut(
        ratios,
        bins=[-0.01, 0.5, 0.7, 0.9, 1.01],
        labels=["<0.5", "0.5-0.7", "0.7-0.9", ">=0.9"],
    ).astype(str)
    df.loc[ratios.isna(), "match_ratio_bucket"] = "blank"

    df["source_f"] = df["source"].replace("", "blank")
    df["match_method_f"] = df["match_method"].replace("", "blank")
    df["street_source_f"] = df["street_source"].replace("", "blank")

    if "recommendation" in df.columns:
        df["is_change"] = (df["recommendation"] == "change").astype(int)
        df["is_backfill"] = (df["recommendation"] == "backfill").astype(int)
        df["is_actionable"] = (
            df["recommendation"].isin(["change", "backfill"])
        ).astype(int)
        df["is_confirm"] = (df["recommendation"] == "confirm").astype(int)
        df["is_no_evidence"] = (df["recommendation"] == "no_evidence").astype(int)
    else:
        for col in ["is_change", "is_backfill", "is_actionable", "is_confirm", "is_no_evidence"]:
            df[col] = 0
    return df


def group_rare(series: pd.Series, min_n: int = 15, other: str = "other (rare)") -> pd.Series:
    counts = series.value_counts()
    rare = set(counts[counts < min_n].index)
    return series.map(lambda v: other if v in rare else v)


def pct(x) -> str:
    if pd.isna(x):
        return "   -"
    return f"{100 * x:5.1f}%"


# ---------------------------------------------------------------------------
# Part 1: review statistics
# ---------------------------------------------------------------------------


def outcome_distribution(df: pd.DataFrame) -> None:
    order = ["confirm", "change", "backfill", "no_evidence"]
    counts = df["recommendation"].value_counts().reindex(order).fillna(0).astype(int)
    n = len(df)
    print("\n== 1. Outcome distribution (n = %d) ==" % n)
    print(f"{'outcome':<14}{'n':>6}{'share':>9}")
    for outcome in order:
        print(f"{outcome:<14}{counts[outcome]:>6}{pct(counts[outcome] / n):>9}")
    print(
        f"{'TOTAL':<14}{n:>6}{'100.0%':>9}   "
        f"changed={int(df.is_change.sum())}, actionable="
        f"{int(df.is_actionable.sum())} ({pct(df.is_actionable.mean())})"
    )


def feature_table(
    df: pd.DataFrame,
    col: str,
    title: str,
    min_n: int = 1,
    sort: str = "actionable",
) -> None:
    rows = []
    for value, g in df.groupby(col, sort=False):
        n = len(g)
        rows.append(
            {
                "value": value,
                "n": n,
                "change": g.is_change.mean(),
                "actionable": g.is_actionable.mean(),
                "no_evidence": g.is_no_evidence.mean(),
                "confirm": g.is_confirm.mean(),
            }
        )
    tab = pd.DataFrame(rows)
    tab = tab[tab.n >= min_n]
    tab = tab.sort_values(sort, ascending=False)
    print(f"\n-- {title} --")
    print(
        f"{'value':<34}{'n':>5}{'change':>8}{'actionable':>11}"
        f"{'no_evid':>9}{'confirm':>9}"
    )
    for _, r in tab.iterrows():
        value = str(r["value"])
        if len(value) > 33:
            value = value[:30] + "..."
        print(
            f"{value:<34}{int(r['n']):>5}{pct(r['change']):>8}"
            f"{pct(r['actionable']):>11}{pct(r['no_evidence']):>9}"
            f"{pct(r['confirm']):>9}"
        )


def feature_ranking(df: pd.DataFrame, features: dict[str, pd.Series]) -> pd.DataFrame:
    base_change = df["is_change"].mean()
    base_actionable = df["is_actionable"].mean()
    rows = []
    for name, series in features.items():
        tmp = pd.DataFrame(
            {
                "value": series,
                "change": df["is_change"],
                "actionable": df["is_actionable"],
                "no_evidence": df["is_no_evidence"],
            }
        )
        g = tmp.groupby("value").agg(
            n=("change", "size"),
            change=("change", "mean"),
            actionable=("actionable", "mean"),
            no_evidence=("no_evidence", "mean"),
        )
        g = g[g.n >= 15]
        if g.empty:
            continue
        g["d_change"] = g["change"] - base_change
        g["d_actionable"] = g["actionable"] - base_actionable
        g["score"] = g[["d_change", "d_actionable"]].abs().max(axis=1)
        best = g["score"].idxmax()
        rows.append(
            {
                "feature": name,
                "best_value": best,
                "n": int(float(g.loc[best, "n"])),
                "change": g.loc[best, "change"],
                "actionable": g.loc[best, "actionable"],
                "no_evidence": g.loc[best, "no_evidence"],
                "d_change": g.loc[best, "d_change"],
                "d_actionable": g.loc[best, "d_actionable"],
                "score": g.loc[best, "score"],
            }
        )
    return pd.DataFrame(rows).sort_values("score", ascending=False)


def no_evidence_ranking(features: dict[str, pd.Series], df: pd.DataFrame) -> pd.DataFrame:
    base = df["is_no_evidence"].mean()
    rows = []
    for name, series in features.items():
        tmp = pd.DataFrame({"value": series, "no_evidence": df["is_no_evidence"]})
        g = tmp.groupby("value").agg(n=("no_evidence", "size"), rate=("no_evidence", "mean"))
        g = g[g.n >= 15]
        if g.empty:
            continue
        g["d"] = g["rate"] - base
        best = g["d"].abs().idxmax()
        rows.append(
            {
                "feature": name,
                "best_value": best,
                "n": int(float(g.loc[best, "n"])),
                "evidenced_rate": g.loc[best, "rate"],
                "d_no_evidence": g.loc[best, "d"],
            }
        )
    return pd.DataFrame(rows).sort_values("d_no_evidence", ascending=False)


def part1(df: pd.DataFrame) -> dict[str, pd.Series]:
    outcome_distribution(df)

    df = df.copy()
    df["current_specific_grouped"] = group_rare(df["current_specific_f"])
    df["fsq_category_grouped"] = group_rare(df["fsq_category_f"])
    df["flags_combo_grouped"] = group_rare(df["flags_combo"])
    df["match_method_grouped"] = group_rare(df["match_method_f"])

    stats_features: dict[str, pd.Series] = {
        "cuisine_source": df["cuisine_source_f"],
        "fsq_multi_cuisine": df["flag_fsq_multi_cuisine"].map({1: "yes", 0: "no"}),
        "fsq_late_label": df["flag_fsq_late_label"].map({1: "yes", 0: "no"}),
        "cuisine_conflict": df["flag_cuisine_conflict"].map({1: "yes", 0: "no"}),
        "fsq_backfill": df["flag_fsq_backfill"].map({1: "yes", 0: "no"}),
        "flag_combination": df["flags_combo_grouped"],
        "n_fsq_labels": df["n_labels_bucket"],
        "n_recognized_labels": df["n_recognized_bucket"],
        "current_family": df["current_family_f"],
        "current_specific (grouped)": df["current_specific_grouped"],
        "generic_specific": df["generic_specific_f"],
        "has_address": df["has_address"],
        "has_postcode": df["has_postcode"],
        "borough_tag": df["borough_tag"],
        "fsq_category_first (grouped)": df["fsq_category_grouped"],
        "source": df["source_f"],
        "match_method (grouped)": df["match_method_grouped"],
        "match_ratio": df["match_ratio_bucket"],
        "street_source": df["street_source_f"],
        "has_fhrs_id": df["has_fhrs_id"],
        "has_rating": df["has_rating"],
    }

    for title, series in [
        ("cuisine_source", stats_features["cuisine_source"]),
        ("ambiguity flags", df["flags_combo_grouped"]),
        ("individual ambiguity flags", None),
        ("current_family", stats_features["current_family"]),
        ("current_specific (rare values grouped at n<15)", stats_features["current_specific (grouped)"]),
        ("generic specifics (format vs cuisine)", df["generic_specific_f"]),
        ("number of FSQ labels", stats_features["n_fsq_labels"]),
        ("fsq_category_first (rare grouped at n<15)", stats_features["fsq_category_first (grouped)"]),
        ("has_address", df["has_address"]),
        ("joined provenance (london_venues)", df["source_f"]),
        ("match_method (rare grouped at n<15)", df["match_method_grouped"]),
        ("match_ratio bucket", df["match_ratio_bucket"]),
        ("street_source", df["street_source_f"]),
        ("has_postcode", df["has_postcode"]),
        ("has_fhrs_id", df["has_fhrs_id"]),
        ("has_rating", df["has_rating"]),
        ("borough_tag", df["borough_tag"]),
    ]:
        if series is None:
            for flag in FLAGS:
                feature_table(
                    df,
                    f"flag_{flag}",
                    f"flag: {flag}",
                )
        else:
            feat_table_custom(df, series, title)

    ranking = feature_ranking(df, stats_features)
    print("\n-- Feature ranking: strongest separation of change / actionable --")
    print(
        f"{'feature':<32}{'sharpest value':<26}{'n':>5}{'change':>8}"
        f"{'action':>8}{'no_ev':>7}{'Δchange':>9}{'Δaction':>9}"
    )
    for _, r in ranking.head(14).iterrows():
        v = str(r["best_value"])
        if len(v) > 25:
            v = v[:22] + "..."
        print(
            f"{r['feature']:<32}{v:<26}{int(r['n']):>5}{pct(r['change']):>8}"
            f"{pct(r['actionable']):>8}{pct(r['no_evidence']):>7}"
            f"{100 * r['d_change']:+8.1f}{100 * r['d_actionable']:+8.1f}"
        )

    print("\n-- What predicts a wasted search (no_evidence) --")
    ner = no_evidence_ranking(stats_features, df)
    print(
        f"{'feature':<32}{'sharpest value':<26}{'n':>5}{'no_evid':>9}{'Δpp':>8}"
    )
    for _, r in ner.head(10).iterrows():
        v = str(r["best_value"])
        if len(v) > 25:
            v = v[:22] + "..."
        print(
            f"{r['feature']:<32}{v:<26}{int(r['n']):>5}"
            f"{pct(r['evidenced_rate']):>9}{100 * r['d_no_evidence']:+8.1f}"
        )

    print(
        f"\nBase rates (all {len(df)}): change {pct(df.is_change.mean())}, "
        f"actionable {pct(df.is_actionable.mean())}, "
        f"no_evidence {pct(df.is_no_evidence.mean())}."
    )
    return stats_features


def feat_table_custom(df: pd.DataFrame, series: pd.Series, title: str) -> None:
    """Feature table for a derived Series that is not a column of ``df``."""
    tmp = df.assign(_feature=series)
    feature_table(tmp, "_feature", title)


# ---------------------------------------------------------------------------
# Part 2: interpretable model and risk score
# ---------------------------------------------------------------------------


def model_frame(df: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    cats = [
        "cuisine_source_f",
        "current_family_f",
        "n_labels_bucket",
        "source_f",
    ]
    bools = [f"flag_{f}" for f in FLAGS] + ["generic_specific", "has_address"]
    work = df[cats + bools].copy()
    work["has_address"] = work["has_address"].map({"yes": "yes", "no": "no"})
    work["generic_specific"] = work["generic_specific"].map({True: "yes", False: "no"})
    dummies = pd.get_dummies(work, columns=cats, dtype=float, drop_first=False)
    for col in [c for c in dummies.columns if c.startswith("flag_")]:
        dummies[col] = dummies[col].astype(float)
    dummies["generic_specific_yes"] = (work["generic_specific"] == "yes").astype(float)
    dummies["has_address_yes"] = (work["has_address"] == "yes").astype(float)
    # Drop the redundant raw string columns created by get_dummies.
    dummies = dummies.drop(
        columns=[c for c in dummies.columns if c in ("generic_specific", "has_address")],
        errors="ignore",
    )
    feature_names = [c for c in dummies.columns if c != "generic_specific_no"]
    return dummies[feature_names], feature_names


def display_feature(name: str) -> str:
    if name.startswith("cuisine_source_f_"):
        return f"cuisine_source={name[len('cuisine_source_f_'):]}"
    if name.startswith("current_family_f_"):
        return f"family={name[len('current_family_f_'):]}"
    if name.startswith("n_labels_bucket_"):
        return f"{name[len('n_labels_bucket_'):]} FSQ label(s)"
    if name.startswith("source_f_"):
        return f"source={name[len('source_f_'):]}"
    if name.startswith("flag_"):
        return name[len("flag_"):]
    if name == "generic_specific_yes":
        return "generic specific"
    if name == "has_address_yes":
        return "has address"
    if name == "has_address_no":
        return "no address"
    return name


def tree_path_reasons(
    tree: DecisionTreeClassifier, row: np.ndarray, feature_names: list[str]
) -> tuple[list[str], list[str]]:
    indicator = tree.decision_path([row])
    positives: list[str] = []
    negatives: list[str] = []
    for node in indicator.indices:
        feat = tree.tree_.feature[node]
        if feat < 0:
            continue
        threshold = tree.tree_.threshold[node]
        name = display_feature(feature_names[feat])
        if row[feat] > threshold:
            positives.append(name)
        else:
            negatives.append(f"not {name}")
    return positives, negatives


def fit_tree(
    X: pd.DataFrame,
    y: pd.Series,
    max_depth: int,
    min_samples_leaf: int,
) -> DecisionTreeClassifier:
    tree = DecisionTreeClassifier(
        max_depth=max_depth,
        min_samples_leaf=min_samples_leaf,
        random_state=0,
    )
    tree.fit(X, y)
    return tree


def print_importance(tree, X, y, feature_names, title: str, n_repeats: int = 20) -> None:
    result = permutation_importance(
        tree,
        X,
        y,
        n_repeats=n_repeats,
        random_state=0,
        scoring="roc_auc",
    )
    order = np.argsort(result.importances_mean)[::-1]
    print(f"\n-- Permutation importance ({title}, in-sample, ROC-AUC) --")
    for idx in order[:12]:
        if result.importances_mean[idx] <= 0:
            continue
        print(
            f"{display_feature(feature_names[idx]):<36}"
            f"{result.importances_mean[idx]:8.4f} ± {result.importances_std[idx]:.4f}"
        )


def part2(
    df: pd.DataFrame, max_depth: int, min_samples_leaf: int
) -> tuple[pd.DataFrame, DecisionTreeClassifier, DecisionTreeClassifier, list[str]]:
    evidence = df[df["recommendation"].isin(["change", "confirm", "backfill"])].copy()
    X_all, feature_names = model_frame(df)
    X = X_all.loc[evidence.index]
    y = evidence["is_actionable"]

    print(
        f"\n== 2. Interpretable model =="
        f"\nEvidenced rows (change/confirm/backfill): {len(evidence)}"
        f" (actionable base rate {pct(y.mean())})"
    )
    tree = fit_tree(X, y, max_depth=max_depth, min_samples_leaf=min_samples_leaf)
    print("\n-- Decision tree: actionable (change or backfill) vs confirm --")
    print(export_text(tree, feature_names=feature_names, decimals=2))
    print_importance(tree, X, y, feature_names, "actionable")

    y_noev = df["is_no_evidence"]
    tree_noev = fit_tree(
        X_all, y_noev, max_depth=max_depth, min_samples_leaf=min_samples_leaf
    )
    print("\n-- Decision tree: no_evidence (wasted search) --")
    print(export_text(tree_noev, feature_names=feature_names, decimals=2))
    print_importance(tree_noev, X_all, y_noev, feature_names, "no_evidence")

    p_actionable = tree.predict_proba(X_all)[:, 1]
    p_noev = tree_noev.predict_proba(X_all)[:, 1]
    scored = df.copy()
    scored["actionable_prob"] = p_actionable
    scored["no_evidence_prob"] = p_noev
    scored["risk_score"] = np.round(100 * p_actionable * (1 - p_noev), 1)

    def bucket(score: float) -> str:
        if score >= 45:
            return "high"
        if score >= 30:
            return "medium"
        return "low"

    scored["predicted_bucket"] = scored["risk_score"].map(bucket)
    scored["reason"] = [
        finalize_reason(
            build_reason(tree, tree_noev, X_all.loc[idx].to_numpy(), feature_names, a, n),
            scored.loc[idx],
        )
        for idx, a, n in zip(scored.index, p_actionable, p_noev)
    ]
    return scored, tree, tree_noev, feature_names


def reason_extras(row: pd.Series) -> list[str]:
    extras = [
        f.strip()
        for f in str(row.get("ambiguity_flags", "")).split(";")
        if f.strip()
    ]
    if bool(row.get("generic_specific", False)):
        extras.append("generic specific")
    if not str(row.get("address", "")).strip():
        extras.append("no address")
    return extras


def finalize_reason(base: str, row: pd.Series, max_extra: int = 2) -> str:
    """Append the strongest raw inventory flags not already in the tree path."""
    extras = [e for e in reason_extras(row) if e.lower() not in base.lower()]
    if not extras:
        return base
    return f"{base}; " + "; ".join(extras[:max_extra])


def build_reason(
    tree: DecisionTreeClassifier,
    tree_noev: DecisionTreeClassifier,
    row: np.ndarray,
    feature_names: list[str],
    p_actionable: float,
    p_noev: float,
) -> str:
    positives, negatives = tree_path_reasons(tree, row, feature_names)
    action_bits = positives if positives else negatives
    if p_noev >= 0.35:
        noev_pos, noev_neg = tree_path_reasons(tree_noev, row, feature_names)
        driver = (noev_pos or noev_neg)[-1] if (noev_pos or noev_neg) else "evidence gap"
        action_bits = action_bits + [f"no-evidence risk: {driver}"]
    if not action_bits:
        return f"base rate ({p_actionable:.0%} actionable)"
    return "; ".join(action_bits[:4])


def validate(scored: pd.DataFrame) -> pd.DataFrame:
    print(f"\n== Validation on the {len(scored)} processed rows (in-sample; optimistic) ==")
    n = len(scored)
    total_actionable = int(scored.is_actionable.sum())
    base = scored.is_actionable.mean()
    ordered = scored.sort_values("risk_score", ascending=False)
    print(
        f"n={n}, actionable={total_actionable} ({pct(base)}), "
        f"change={int(scored.is_change.sum())}"
    )

    rows = []
    print(
        f"\n{'top %':<8}{'K':>6}{'actionable':>12}{'precision':>11}"
        f"{'capture':>10}{'lift':>8}"
    )
    for frac in [0.10, 0.20, 0.30, 0.50]:
        k = math.ceil(frac * n)
        top = ordered.head(k)
        caught = int(top.is_actionable.sum())
        precision = top.is_actionable.mean()
        rows.append(
            {
                "cut": frac,
                "K": k,
                "caught": caught,
                "precision": precision,
                "capture": caught / total_actionable,
                "lift": precision / base,
            }
        )
        print(
            f"{frac:<8.0%}{k:>6}{caught:>6}/{total_actionable:<5}"
            f"{pct(precision):>11}{pct(caught / total_actionable):>10}"
            f"{precision / base:>7.2f}x"
        )

    print("\nPrecision at fixed K:")
    print(f"{'K':>6}{'actionable':>12}{'precision':>11}{'lift':>8}")
    for k in [50, 100, 200, 300]:
        if k > n:
            continue
        top = ordered.head(k)
        precision = top.is_actionable.mean()
        print(
            f"{k:>6}{int(top.is_actionable.sum()):>6}/{k:<5}"
            f"{pct(precision):>11}{precision / base:>7.2f}x"
        )
    return pd.DataFrame(rows)


def operating_points(scored: pd.DataFrame, pool_n: int) -> pd.DataFrame:
    print("\n== Operating points for the unprocessed queue ==")
    n = len(scored)
    ordered = scored.sort_values("risk_score", ascending=False).reset_index(drop=True)
    base = scored.is_actionable.mean()
    # Expected total actionable in the pool assumes the processed sample's
    # preference rate carries over (a stated caveat, not a guarantee).
    expected_total = pool_n * base
    print(
        f"Validation base actionable rate {pct(base)}; pool n={pool_n}; "
        f"expected actionable in pool ≈ {expected_total:.0f} (if the rate transfers)."
    )
    print(
        f"\n{'search top K':>13}{'~pct of pool':>14}{'val precision':>15}"
        f"{'caught (exp)':>14}{'~% of pool actionable':>23}{'lift':>8}"
    )
    rows = []
    for k in [50, 100, 200, 300, 400, 600, pool_n]:
        if k > pool_n:
            continue
        frac = k / pool_n
        k_val = min(n, max(1, math.ceil(frac * n)))
        precision = ordered.head(k_val).is_actionable.mean()
        caught = k * precision
        capture = caught / expected_total if expected_total else float("nan")
        rows.append(
            {
                "K": k,
                "pool_fraction": frac,
                "validation_precision": precision,
                "expected_caught": caught,
                "expected_capture": capture,
                "lift": precision / base,
            }
        )
        print(
            f"{k:>13}{frac:>13.0%}{pct(precision):>15}{caught:>14.0f}"
            f"{pct(capture):>23}{precision / base:>7.2f}x"
        )
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Part 3: priority queue
# ---------------------------------------------------------------------------


def part3(
    scored: pd.DataFrame,
    pool: pd.DataFrame,
    tree: DecisionTreeClassifier,
    tree_noev: DecisionTreeClassifier,
    feature_names: list[str],
    out_path: str,
) -> pd.DataFrame:
    print("\n== 3. Priority queue for the unprocessed pool ==")
    # Reindex the pool's dummy columns to the training feature space so any
    # category seen only in the pool is simply ignored by the fitted tree.
    X_pool, _pool_names = model_frame(pool)
    X_pool = X_pool.reindex(columns=feature_names, fill_value=0.0)
    pool_scored = pool.copy()
    pool_scored["actionable_prob"] = tree.predict_proba(X_pool)[:, 1]
    pool_scored["no_evidence_prob"] = tree_noev.predict_proba(X_pool)[:, 1]
    pool_scored["risk_score"] = np.round(
        100
        * pool_scored["actionable_prob"]
        * (1 - pool_scored["no_evidence_prob"]),
        1,
    )

    def bucket(score: float) -> str:
        if score >= 45:
            return "high"
        if score >= 30:
            return "medium"
        return "low"

    pool_scored["predicted_bucket"] = pool_scored["risk_score"].map(bucket)
    pool_scored["reason"] = [
        finalize_reason(
            build_reason(tree, tree_noev, row, feature_names, a, n),
            src,
        )
        for row, src, a, n in zip(
            X_pool.to_numpy(),
            (r for _, r in pool_scored.iterrows()),
            pool_scored["actionable_prob"],
            pool_scored["no_evidence_prob"],
        )
    ]

    pool_scored = pool_scored.sort_values("risk_score", ascending=False)
    counts = pool_scored["predicted_bucket"].value_counts()
    print(
        f"Unprocessed non-chain primary-ambiguous POIs: {len(pool_scored)} | "
        f"high {counts.get('high', 0)}, medium {counts.get('medium', 0)}, "
        f"low {counts.get('low', 0)}"
    )

    columns = [
        "name",
        "address",
        "postcode",
        "borough_tag",
        "street",
        "current_family",
        "current_specific",
        "cuisine_source",
        "ambiguity_flags",
        "risk_score",
        "predicted_bucket",
        "reason",
        "fsq_place_id",
        "fsq_category_first",
        "actionable_prob",
        "no_evidence_prob",
        "n_labels",
        "recognized_labels",
    ]
    out = pool_scored[columns].copy()
    for col in ["actionable_prob", "no_evidence_prob"]:
        out[col] = out[col].round(4)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(out_path, index=False)
    print(f"Wrote {len(out)} rows → {out_path}")

    print("\nTop 15 by risk score:")
    print(
        f"{'name':<30}{'current cuisine':<28}{'source':<15}"
        f"{'flags':<34}{'risk':>6}"
    )
    for _, r in out.head(15).iterrows():
        cuisine = f"{r['current_family']}/{r['current_specific']}".strip("/") or (
            "blank"
        )
        flags = str(r["ambiguity_flags"]).replace(";", ",")
        print(
            f"{str(r['name'])[:29]:<30}{cuisine[:27]:<28}"
            f"{str(r['cuisine_source'] or 'blank'):<15}{flags[:33]:<34}"
            f"{r['risk_score']:>6.1f}"
        )
    return out


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resolutions", default="results/cuisine_web_resolutions_full.csv")
    parser.add_argument("--inventory", default="results/ambiguous_cuisine_pois.csv")
    parser.add_argument("--venues", default="results/london_venues.csv")
    parser.add_argument("--out", default="results/cuisine_priority_queue.csv")
    parser.add_argument("--max-depth", type=int, default=3)
    parser.add_argument("--min-samples-leaf", type=int, default=20)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    joined, pool, diag = load_and_join(args)
    df = add_features(joined)
    pool = add_features(pool)

    print("== Join diagnostics ==")
    for key, value in diag.items():
        print(f"  {key}: {value}")
    print(
        f"  processed rows attached inventory features: "
        f"{len(df) - diag['processed_unmatched_inventory']}/{len(df)}"
    )

    part1(df)
    scored, tree, tree_noev, feature_names = part2(
        df, args.max_depth, args.min_samples_leaf
    )
    validate(scored)
    operating_points(scored, len(pool))
    part3(scored, pool, tree, tree_noev, feature_names, args.out)


if __name__ == "__main__":
    main()
