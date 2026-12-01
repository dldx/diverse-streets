# diverse-streets Open Wiki

Knowledge and learnings for the project *identifying London's most
cuisine-diverse street*. Written to the [Open Knowledge Format v0.2](https://github.com/GoogleCloudPlatform/open-knowledge-format)
spec — see [the OKF skill](../.agents/skills/okf-open-knowledge-format/SKILL.md) for the
rules this bundle follows. Spec version: 0.2.

- [Simpson Diversity Index](./methods/simpson-diversity-index.md) - The "how mixed" metric: 1 − Σ share², plus Shannon and kind-count cross-checks
- [Chain Detection](./methods/chain-detection.md) - How venues are flagged as chains and excluded (independents-only lens)
- [Length Normalisation](./methods/length-normalisation.md) - Why raw Simpson is only weakly length-dependent; length-adjusted Simpson, per-100 m richness density, and the rarefied-richness field
- [Jev Match Confirmation](./methods/jev-match-confirmation.md) - Using TypeSafe's Jev to confirm/select ambiguous FHRS+OSM ↔ FSQ venue matches (design, routing, measured results)
- [Street Assignment](./methods/street-assignment.md) - Playbook for placing venues on streets despite postcode-centroid geocodes: spatial street entities (30 m clustering, id-keyed), split-street labels, longest-phrase address matching, and the 1 km assignment cap
- [FHRS Open Data](./data/fhrs-open-data.md) - Food Standards Agency hygiene-rating dataset: bulk CSV, API, fields, and gotchas
- [OSM Food POIs](./data/osm-food-pois.md) - OpenStreetMap restaurant/café data, the cuisine tag, and its coverage limits
- [Supplementary Datasets](./data/supplementary-datasets.md) - Reviewed extras: FSQ OS Places, Overture, GLA high-street boundaries, ONSPD, OS OpenData, Companies House
- [Finsbury Park PoC](./results/finsbury-park-poc.md) - First end-to-end run: Stroud Green Road wins (Simpson 0.893), plus API/engineering learnings
- [LayerChart WebGL Plan](./results/layerchart-webgl-plan.md) - Plan for the SvelteKit 3D "diversity skyline" visualisation
- [Webapp Implementation](./results/webapp-layerchart-implementation.md) - What was built + bun/SvelteKit/LayerChart gotchas (incl. winding + GeoPath input fixes; later redesigned to flat SVG; now on five-borough London data)
- [Webapp 2D SVG Charts](./results/webapp-2d-svg-charts.md) - The flat SVG page's layerchart ScatterChart (size vs diversity): portal theming, per-point clicks, axis props
- [FSQ Venue Merge Plan](./results/fsq-venue-merge-plan.md) - Plan to join FSQ OS Places onto the FHRS+OSM inventory: bridges, scored matching, provenance-aware cuisine enrichment
- [FSQ Merge Implementation](./results/fsq-merge-implementation.md) - What merge_fsq.py did on Islington: fhrs:id dedupe, FSQ matches, cuisine mapping, 55%→76% coverage, remaining gaps
- [London Five Boroughs](./results/london-five-boroughs.md) - Five-borough expansion: borough config, per-borough results, 6,488 spatial street entities, combined leaderboard (206 rankable), and length-normalised views
- [Webapp Split Payload](./results/webapp-split-payload.md) - id-keyed index + per-borough geometry files, why the old static import served an 83.6 MB module, progressive loading, cross-borough detail merge, and the 200 m minimum-length ranking filter
- [Webapp MapLibre + OpenFreeMap](./results/webapp-maplibre-openfreemap.md) - Both maps moved to MapLibre GL JS over OpenFreeMap's public dark vector style: city GeoJSON overlay + per-street inset, lazy worker setup, flat (no 3D lift), bundle numbers, upstream sprite warning, and the future PMTiles/R2 path
- [Street Explorer](./results/street-explorer.md) - Searchable 6,488-entity street finder + per-street map (OSM line + every independent venue), split id-keyed `london.json` index + `borough_<tag>.json` geometry maps, postcode-centroid nudge, unscored-street handling
- [Deploying to GitHub Pages](./results/deployment-github-pages.md) - adapter-static + `BASE_PATH` sub-path build, the Actions build/deploy workflow, published payload vs ignored raw/sensitive data, and the OSM/FHRS/OpenFreeMap/FSQ licence and privacy policy

Change history: [log.md](./log.md)
