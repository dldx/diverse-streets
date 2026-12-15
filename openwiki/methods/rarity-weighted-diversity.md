---
type: Method
title: Rarity-weighted diversity (weighted Hill number)
description: The fourth diversity lens — weights each cuisine by how rare it is city-wide, yielding a Simpson-consistent weighted Hill number (`rarity`) plus a raw `surprise` stat, computed at fine-label and family level.
tags: [diversity, metrics, methodology, rarity, hill-numbers, idf]
status: stable
generated: { by: coding-agent/pi, at: 2026-12-06T16:00:00Z }
stale_after: 2027-06-06T00:00:00Z
sources:
  - id: combine-boroughs
    resource: scripts/combine_boroughs.py
    title: compute_rarity_weights() and rarity_metrics() — the rarity implementation
    author: process:combine_boroughs
  - id: zone3-payload
    resource: results/london_streets.csv
    title: Zone 3 (24-authority) build — webapp/static/data/london.json rarity map and results/london_streets.csv
    author: process:combine_boroughs
  - id: chao2014
    resource: https://doi.org/10.1146/annurev-ecolsys-120213-091540
    title: Chao, Chiu & Jost 2014, Annu. Rev. Ecol. Evol. Syst. — unified weighted Hill numbers
    author: human:Chao/Chiu/Jost
  - id: rao1982
    resource: https://doi.org/10.1016/0040-5809(82)90004-1
    title: Rao 1982, Theor. Popul. Biol. — diversity with dissimilarity weights (quadratic entropy)
    author: human:Rao
  - id: stirling2007
    resource: https://doi.org/10.1098/rsif.2007.0213
    title: Stirling 2007, J. R. Soc. Interface — variety, balance and disparity as orthogonal diversity objectives
    author: human:Stirling
  - id: salton1988
    resource: https://doi.org/10.1016/0306-4573(88)90021-0
    title: Salton & Buckley 1988, Inf. Process. Manage. — term-weighting and inverse document frequency
    author: human:Salton/Buckley
  - id: kaminskas2016
    resource: https://doi.org/10.1145/2926720
    title: Kaminskas & Bridge 2016, ACM TiiS — diversity, serendipity, novelty and coverage in recommenders
    author: human:Kaminskas/Bridge
---

# Method

Simpson and Shannon answer *how mixed is this street?* — but not *how
unusual is what's on it?* The rarity-weighted lens adds that third axis: each
cuisine label is weighted by how rarely it occurs across the whole city, and
the street's mix is rescored with those weights. It ships as the fourth
metric in the webapp and as `rarity_*`/`surprise_*` columns in the combined
street CSV.

## Motivation — what the raw metrics cannot see

Simpson (and Shannon) are functions of the **proportion vector only** — they
are invariant under relabeling. A street with {italian, japanese, turkish,
lebanese, cafe} ties with {uyghur, afghan, laotian, polish, brazilian} at
Simpson 0.8 (both are five kinds split evenly: `1 − 5·(1/5)² = 0.8`). Yet one
of those streets is a standard London high-street mix and the other would be
remarkable anywhere in the city. Distinctiveness — *how unusual each cuisine
is* — is orthogonal to breadth/evenness.

Ecology formalises the idea by weighting Hill numbers: phylogenetic diversity
weights species by branch length, functional diversity by trait distance —
the weighted Hill numbers unify both with plain species diversity as the
equal-weight special case.[^chao2014] Rao's quadratic entropy is the same
move for the pairwise-mix family.[^rao1982] Stirling's analysis frames
diversity measurement as three orthogonal objectives — **variety** (how many
kinds), **balance** (how evenly they are spread) and **disparity** (how
different they are from each other) — and Simpson only measures the first
two.[^stirling2007] The recommender-systems literature calls the
corresponding one-dimensional idea **novelty**, usually estimated as
`−log(popularity)`.[^kaminskas2016]

Here the disparity axis collapses to one number per cuisine: its rarity in
London. That is a deliberate simplification — the project already has the
fine/family taxonomy as its notion of "how different", so the missing axis is
prevalence, not semantic distance.

## Formula

**Universe.** The scored independents in the combined union — the same
exclusions as `stats_from_df`: non-chain rows with a known family other than
`pub_bar`.[^combine] In the Zone 3 build that is **N = 17,235** venues.

**Rarity weight per label** (fine label `c`, and independently per family
`f`), Laplace-smoothed self-information in bits:

```
bits[c] = min( log2((N+1)/(n_c+1)), log2(N/10) )
```

`n_c` is the count of label `c` in the universe. The cap `log2(N/10)` =
10.7511 bits ≈ the self-information of a ~10-venue label: it binds for
labels with at most 9 venues city-wide, so rare-but-real labels cannot
dominate a street score just by being rare. **29 of the 120 fine labels sit
at the cap; no family does.** A label with zero
venues would also saturate at the cap (`log2((N+1)/1)` exceeds it), but the
shipped map only enumerates labels present in the universe — and street mixes
are built from that same universe — so an absent label cannot occur on a
real street; a guard in `combine_boroughs.py` warns if one ever does.

**meanBits** is the prevalence-weighted mean of `bits[c]` — the bits carried
by a venue drawn at random from the city:

- fine: **5.1805**
- family: **3.243**

**Normalised weight:** `ŵ_c = bits[c] / meanBits`. Because the mean is taken
over venue prevalence, the average venue weighs exactly 1 — the weights are
mean-one.

**Street score** (Simpson-consistent weighted Hill number of order 2):

```
rarity    = 1 / Σ_c ( q_c² / ŵ_c )        q_c = count_c / n
surprise  = Σ_c q_c · bits[c]             # bits
```

`rarity` is interpretable as the **effective number of equally-rare
cuisines**: when every label weighs 1 it is exactly the plain effective
number `1/Σq²` — the same "how many kinds" answer Simpson's index implies.
`surprise` is the raw prevalence-weighted self-information of the street's
mix, in bits — the companion stat for people who want the unscaled quantity.
Both are computed independently at the fine level (per `mix_fine`, specific
falling back to family) and at the family level (per `mix`).

A monoculture of a rare cuisine still scores low: one kind is one kind,
however rare. The cap bounds any monoculture at
`log2(N/10) / meanBits ≈ 2.08` on the fine scale — versus 9.3 for the
uniform five-rare-cuisine mix below.

## Design decisions

- **London-local rarity.** Weights come from the project's own corpus —
  "exciting to find *here*" — not from a global cuisine corpus. A cuisine
  common worldwide but rare in London (Polish, Laotian) should score high.
- **Venue-level frequency only.** A label's rarity is its share of venues
  city-wide, not its presence across streets. A street-presence IDF variant
  (down-weighting cuisines whose venues all cluster on one street) is listed
  as a follow-up.
- **Mean-one normalisation.** Dividing by the prevalence-weighted `meanBits`
  keeps the scale anchored: a random London venue weighs 1, so scores stay
  comparable in magnitude to the plain effective number.
- **Separate fine/family scales — not comparable across lenses.** The two
  weight maps have different label sets and different `meanBits` (5.1805 vs
  3.243); a fine score of 6 and a family score of 6 are different things.
  Lens switching never silently compares them.
- **Unknown labels are neutral.** The literal `"unknown"` label is missing
  information, not an exotic cuisine: after each level's `bits` map and
  `meanBits` are computed, `bits["unknown"] = mean_bits` — fine and family
  levels independently, `meanBits` **not** renormalised, and a no-op when
  `unknown` is absent from a level. An unresolved venue therefore weighs
  exactly like the average venue (ŵ = bits/meanBits = 1) and contributes
  q·meanBits of "average surprise"; it must neither excite nor bore. Unknown
  venues still count in street `n` and `kinds` (consistent with the coverage
  philosophy) — they just carry no rarity signal. Origin: `specific="unknown"`
  is written by the web-verification resolver when the evidence stays
  inconclusive, and `family="unknown"` by a resolver row that returns a
  specific without a family. Since 2026-12-15 `apply_cuisine_edits` gives the
  latter the specific's canonical family (`normalise_edit_cuisine`), so the
  family level no longer has an `unknown` label; `specific="unknown"` is kept
  on purpose (blanking it would turn ~130 venues into family-named fine labels
  with their own, partly capped, rarity — tried and reverted). Under the previous behaviour those labels were
  scored as ordinary (ultra-rare) labels: 16 web-resolved venues with
  `specific="unknown"` earned 9.9857 bits (ŵ ≈ 1.93, tied with `afghan`,
  rank 40/120) and one `family="unknown"` venue (Circus, Endell Street) sat
  at the cap as the city's "rarest cuisine" — both scoring artefacts.
- **Missing label → ŵ = 1 fallback.** A label absent from the weight map
  weighs 1 and contributes no surprise. Defensive only — mixes and weights
  derive from the same union, so it should never fire (the guard above).
- **4-decimal rounding before weight derivation.** `bits` and `meanBits` are
  rounded to 4 dp before any weight is computed, so the shipped JSON map,
  the CSV columns and the client-side recompute all agree exactly.

## Zone 3 build, December 2026

All numbers from the current 24-authority build ([plan](/results/zone-3-expansion-plan.md);
N = 17,235, 120 fine labels, 14 families).[^zone3-payload]

**The two motivating mixes**, each uniform over five kinds (Simpson 0.8 for
both), recomputed from the shipped weight map:

| mix | rarity | surprise |
|---|---|---|
| {italian, japanese, turkish, lebanese, cafe} | **4.379** | 4.94 bits |
| {uyghur, afghan, laotian, polish, brazilian} | **9.294** | 9.72 bits |

More than 2× apart at identical Simpson. In the second mix `laotian` has
zero venues city-wide, so its Laplace-smoothed self-information
`log2((N+1)/1)` saturates to the cap **10.7511 bits** — the example uses
that value.

**Example bits** (fine level): cafe 2.82, italian 4.25, japanese 5.45,
turkish 5.88, lebanese 6.29, brazilian 8.22, polish 9.27, uyghur 10.37,
afghan 9.99. Everyday cafe culture weighs half an everyday izakaya; that is
the intended ordering.

**Length diagnostics.** Over the 691 rankable streets with a known length:
`corr(rarity_fine, ln length_km)` = **0.121** and
`corr(surprise_fine, ln length)` = **−0.184** — near length-neutral. Raw
Simpson on the same 691 streets correlates 0.19 with `ln length` (the 0.27
figure in [length normalisation](/methods/length-normalisation.md) is the
five-borough fit). Because rarity shows no length effect worth correcting,
**no length-adjusted rarity variant was built**.

**Top streets.**

| lens | street | rarity | n |
|---|---|---|---|
| fine | Chalk Farm Road | 21.381 | 57 |
| fine | Tooting High Street | 19.706 | 51 |
| fine | High Road Leytonstone | 19.577 | 54 |
| fine | Portobello Road | 18.956 | 45 |
| fine | Upper Street | 17.525 | 65 |
| family | Totterdown Street | 10.438 | 8 |
| family | Wilton Road (SW1V) | 10.101 | 19 |
| family | South Lambeth Road | 9.784 | 24 |

These figures predate the 2026-12-13/14 web-search cuisine batches. With all
1,765 verified edits applied, the fine lens is led by Upper Street 22.682
(65), then Portobello Road 21.706 and Chalk Farm Road 21.578. The family lens
is a near-tie: Totterdown Street 10.438 (8) and Stoney Street 10.436 (14) (see
[cuisine edits refresh](/results/cuisine-edits-pipeline.md)). Since the
2026-12-15 `familiesFine` fix, the 28 edits with `family="unknown"` and a known
specific take that specific's family (family `meanBits` 3.2648 → 3.2543; fine
map unchanged), so the family lens flips to Stoney Street 10.463 (14) ahead of
Totterdown Street 10.462 (8); fine figures are unchanged.

## Implementation map

- `scripts/combine_boroughs.py` — `compute_rarity_weights()` builds the
  universe and both bits/meanBits maps, computed **once after chain
  flagging** on the deduped union; `rarity_metrics()` scores each street's
  `mix_fine`/`mix`. Per-street keys `rarity_fine`/`surprise_fine`/
  `rarity_family`/`surprise_family` are **Python-side only**; `rank_rarity`
  ranks the rankable set on the fine metric (like `rank_raw`/
  `rank_length_adjusted`/`rank_density`).
- `results/london_streets.csv` — columns `rarity_simpson_fine`,
  `surprise_bits_fine`, `rarity_simpson_family`, `surprise_bits_family`,
  `rank_rarity` (blank for unranked streets, like the other rank columns).
- `webapp/static/data/london.json` — a top-level `rarity` key ships the
  **weight maps only** (`bits` + `meanBits` per level); per-street scores
  are recomputed client-side so they react to the cuisine lenses.
- webapp `+page.svelte` — `rarityOf`/`surpriseOf` helpers, a
  `metric === 'rarity'` branch in `metricValue`, and a fourth metric chip;
  the size-vs-diversity scatter re-plots under the rarity metric too
  (y = rarity-weighted kinds, domain `[0, max]`, streets with a null metric
  value drop out).
- Per-borough CSVs, `analyze.py` and `export_viz.py` are **intentionally
  unchanged** — rarity is a combine-level global metric and cannot be
  computed per borough.

## Caveats

- **Rarity amplifies label noise exactly where labels are weakest.** A
  one-venue mislabel matters more to `uyghur` than to `italian`. Mitigations:
  the [web-search cuisine verification](/methods/web-search-cuisine-verification.md)
  pass cleans rare labels first, and the ≤~10-venue cap stops an artefact
  label from dominating.
- **The metric is unbounded**, unlike Simpson's [0, 1]. The map colour ramp
  uses a percentile clamp client-side; leaderboards show the raw number.
- **Family vs fine scores must not be compared across lenses** — different
  label sets, different `meanBits`.
- **cafe/coffee/dessert deliberately count less** (bits 2.82/3.37 at the
  bottom of the fine scale). That is the point of the lens, not a bug.

## Follow-ups

- **Street-presence IDF variant** — down-weight cuisines whose venues all
  sit on one street (a label that is rare *and* spatially concentrated is a
  stronger destination signal).
- **External global-rarity source** — a worldwide or UK-wide corpus as a
  second weight set to compare against the London-local one.
- **Surprise display in the detail card** — the companion stat is computed
  and shipped but not yet surfaced anywhere a user sees it.
- **Revisit length-adjusted rarity only if ever warranted** — r = 0.12 with
  `ln length` suggests it will not be.

## Related

- [Simpson diversity index](/methods/simpson-diversity-index.md) — the raw, label-agnostic metric this extends
- [Length normalisation](/methods/length-normalisation.md) — the length effect rarity was checked against
- [Chain detection](/methods/chain-detection.md) — the chain exclusion the scoring universe reuses
- [Zone 3 expansion plan](/results/zone-3-expansion-plan.md) — the build the numbers come from

[^combine]: `scripts/combine_boroughs.py`, functions `compute_rarity_weights()` and `rarity_metrics()`.
[^zone3-payload]: `webapp/static/data/london.json` (`rarity` key) and `results/london_streets.csv`, Zone 3 build of December 2026.
[^chao2014]: Chao A, Chiu C-H, Jost L (2014). Weighted Hill numbers unify species, phylogenetic and functional diversity. *Annu. Rev. Ecol. Evol. Syst.* doi:10.1146/annurev-ecolsys-120213-091540
[^rao1982]: Rao CR (1982). Diversity and dissimilarity coefficients: a unified approach. *Theor. Popul. Biol.* doi:10.1016/0040-5809(82)90004-1
[^stirling2007]: Stirling A (2007). A general framework for constructing diversity measures. *J. R. Soc. Interface.* doi:10.1098/rsif.2007.0213
[^salton1988]: Salton G, Buckley C (1988). Term-weighting approaches in automatic text retrieval. *Inf. Process. Manage.* doi:10.1016/0306-4573(88)90021-0
[^kaminskas2016]: Kaminskas M, Bridge D (2016). Diversity, serendipity, novelty, and coverage in recommender systems. *ACM TiiS.* doi:10.1145/2926720
