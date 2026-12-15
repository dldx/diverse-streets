---
type: Design
title: Visual inspiration and credits
description: Where the webapp's chart ideas come from — the published visualisations each chart borrows a technique from (original + gallery links), how each chart implements it, and the rule that inspiration credits live here and never under a chart.
tags: [design, dataviz, credits, layerchart, webapp, annotation, tooltip]
status: stable
generated: { by: coding-agent/pi, at: 2026-12-14T16:00:00Z }
timestamp: 2026-12-14T16:00:00Z
sources:
  - id: page
    resource: /webapp/src/routes/+page.svelte
    title: The four charts (scatter, mix treemap, sampling chart, leaderboard)
  - id: impl
    resource: /results/webapp-annotated-charts.md
    title: Implementation notes and LayerChart gotchas for the annotated charts
  - id: skill
    resource: /.agents/skills/inspiration/SKILL.md
    title: The inspiration skill (gallery search + credit rules)
---

# 1. Purpose

The page's charts were redesigned on 2026-12-14 from references found with the
`inspiration` skill[^skill], which searches two curated galleries of published
dataviz. This concept records **which reference inspired which chart and what was
borrowed**. Ideas were adapted, not copied: no chart reproduces a reference's
data, layout or styling, and no thumbnail is shipped.

# 2. Design References & Techniques Borrowed

| Source / author | Original visualisation | Found via | Technique borrowed | Target chart / component |
|---|---|---|---|---|
| Le Monde (Les Décodeurs), 2022 | [French presidential election scatter](https://www.lemonde.fr/les-decodeurs/article/2022/02/22/presidentielle-2022-le-tableau-de-bord-des-parrainages-sondages-et-temps-de-parole_6114816_4355770.html)[^lemonde] | [dataviz-inspiration.com/scatter](https://www.dataviz-inspiration.com/scatter) | Dashed **median reference line**, a hatched **"top 10%" band**, and **arrow callouts** to a few named points | Size-vs-diversity scatter (`ScatterChart` + `AnnotationLine`/`AnnotationRange`/`AnnotationPoint`) |
| David Wendler (Datawrapper), 2022 | [Climate vulnerability vs CO₂](https://blog.datawrapper.de/climate-risk-readiness-responsibility/)[^datawrapper] | [dataviz-inspiration.com/scatter](https://www.dataviz-inspiration.com/scatter) | **Label only a handful** of outlined points; reach every other point through a **rich tooltip** | Scatter callouts + tooltip (rank, venues/kinds, length, family-mix strip) |
| Our World in Data, 2025 | [Share of households with air conditioning](https://ourworldindata.org/data-insights/air-conditioning-is-almost-universal-in-the-us-and-japan-but-not-elsewhere)[^owid-ac] | [dataviz-inspiration.com/barplot](https://www.dataviz-inspiration.com/barplot) | **Direct value labels** on the marks plus **one sentence that explains the shape** | "The mix" treemap tile labels (`name`, `count · share`) and the over-representation sentence beneath it |
| Our World in Data, 2026 | [Data-centre share of US electricity](https://ourworldindata.org/how-much-energy-do-data-centers-and-artificial-intelligence-use)[^owid-dc] | [dataviz-inspiration.com/barplot](https://www.dataviz-inspiration.com/barplot) | **Highlight the one mark that matters**, mute the rest | Treemap hover (other tiles dim to 55%) and the dominant-cuisine call-out; leaderboard median tick |
| Datylon, 2025 | [Sickness absence in the Netherlands](https://insights.datylon.com/inspiration/uUeXsuXRCjAB3Zenc2FIEg)[^datylon] | [dataviz-inspiration.com/line](https://www.dataviz-inspiration.com/line) | One **foreground line**, a **labelled reference line**, and an **end-of-line label** | Explainer's sampling chart (`LineChart` + `AnnotationLine` at the true index + `AnnotationPoint` end label) |

Gallery credits: [dataviz-inspiration.com](https://www.dataviz-inspiration.com)
(Yan Holtz, catalog data CC BY 4.0)[^yan] and [Dataviz Index](https://datavizindex.fr)
(WeDoData; searched, no reference kept)[^dvi].

# 3. Detailed Component Implementations

All four charts use **LayerChart 2.11**[^page]; implementation details and gotchas are in
[Annotated charts](/results/webapp-annotated-charts.md)[^impl].

- **Size-vs-diversity scatter** (`ScatterChart`). `belowMarks`: an
  `AnnotationRange` from the top-10% cut to the y max, filled with a diagonal
  `pattern` (accent at 13% opacity) and tagged "TOP 10%"; an `AnnotationLine` at the
  median of the active metric (at **1×** for length-adjusted, where the median is
  ≈1 by construction). `aboveMarks`: `AnnotationPoint` rings with leader `link`s on
  the #1 street, the street with the most venues and the pinned selection
  (yellow). Labels use `labelPlacement="smart"` with an explicit `labelX/labelY`
  from a small collision layout (`layoutNotes`), and short forms below a 420 px
  plot. Tooltip: name, borough, metric, rank of N, venues · kinds, length, a
  stacked family-mix strip and above/below the reference.
- **"The mix" treemap** (`Chart` + `Svg` + `Treemap` from `layerchart/hierarchy`,
  `d3-hierarchy`). It replaced the capped top-8/10 bar list (the "N other kinds" grey
  bar), so **every cuisine is visible**. Tile area is the venue count, the colour is
  the family colour, and in the specific lens tiles nest under their family (3 px gap
  between families, 1.5 px within). Tiles show `name` and `count · share` when they
  fit, with ink chosen by WCAG luminance. A manual-mode tooltip gives count, share,
  share² and that share² as a % of the street's Σp². Below it, one sentence: a
  perfectly even mix would give every tile 1/kinds of the area, and the dominant
  cuisine takes X% of the area but Y% of Σp².
- **Sampling explainer** (`LineChart`). The running share of "different" pairs
  after each draw (+50-pair button, capped at 2,000 pairs). An `Area` funnel shows
  ±1.96·√(D(1−D)/t), because each pair is a Bernoulli(D) draw. A dashed
  `AnnotationLine` marks the true index and an `AnnotationPoint` labels the current
  estimate at the line end.
- **Leaderboard** (HTML list, kept for keyboard-accessible row buttons): a dark
  tick in each mini-bar marks the median street (1× for length-adjusted), with a
  key above the list.
- **Tooltips** share the MapLibre popup theme (opaque `#1a2030`, `#2c3444`
  border), set by an unlayered `.lc-tooltip-container[data-variant='default']`
  rule in `webapp/src/app.css`.

# 4. Chart footers and captions

Chart footers, captions and on-canvas annotations carry **only** explanations of
the data and authoritative data sources (OSM, FHRS, Foursquare OS Places, basemap
attribution — see [Licensing and Privacy](/methods/licensing-and-privacy.md)).
**Inspiration and gallery credits never appear under or on a chart**; they live
in this concept.

# Citations

[^lemonde]: Le Monde, Les Décodeurs — "Présidentielle 2022 : le tableau de bord…" (2022-02-22), https://www.lemonde.fr/les-decodeurs/article/2022/02/22/presidentielle-2022-le-tableau-de-bord-des-parrainages-sondages-et-temps-de-parole_6114816_4355770.html — found via https://www.dataviz-inspiration.com/scatter
[^datawrapper]: David Wendler, Datawrapper blog — climate risk, readiness and responsibility (2022), https://blog.datawrapper.de/climate-risk-readiness-responsibility/ — found via https://www.dataviz-inspiration.com/scatter
[^owid-ac]: Our World in Data — "Air conditioning is almost universal in the US and Japan, but not elsewhere" (2025), https://ourworldindata.org/data-insights/air-conditioning-is-almost-universal-in-the-us-and-japan-but-not-elsewhere — found via https://www.dataviz-inspiration.com/barplot
[^owid-dc]: Our World in Data — "How much energy do data centers and artificial intelligence use?" (2026), https://ourworldindata.org/how-much-energy-do-data-centers-and-artificial-intelligence-use — found via https://www.dataviz-inspiration.com/barplot
[^datylon]: Datylon — "Sickness absence in the Netherlands is highest in health and social care" (2025), https://insights.datylon.com/inspiration/uUeXsuXRCjAB3Zenc2FIEg — found via https://www.dataviz-inspiration.com/line
[^yan]: dataviz-inspiration.com, curated by Yan Holtz — catalog data licensed CC BY 4.0, https://www.dataviz-inspiration.com
[^dvi]: Dataviz Index, by WeDoData (Buena Vista Data Club picks) — selection and descriptions © WeDoData, https://datavizindex.fr
[^page]: `/webapp/src/routes/+page.svelte`
[^impl]: [Annotated charts](/results/webapp-annotated-charts.md)
[^skill]: `/.agents/skills/inspiration/SKILL.md`
