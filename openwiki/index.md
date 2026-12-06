# diverse-streets Open Wiki

Knowledge and learnings for the project *identifying London's most
cuisine-diverse street*. Written to the [Open Knowledge Format v0.2](https://github.com/GoogleCloudPlatform/open-knowledge-format)
spec — see [the OKF skill](../.agents/skills/okf-open-knowledge-format/SKILL.md) for the
rules this bundle follows. Spec version: 0.2.

- [Simpson Diversity Index](./methods/simpson-diversity-index.md) - The "how mixed" metric: 1 − Σ share², plus Shannon and kind-count cross-checks
- [Chain Detection](./methods/chain-detection.md) - How venues are flagged as chains and excluded (independents-only lens)
- [Length Normalisation](./methods/length-normalisation.md) - Why raw Simpson is only weakly length-dependent; length-adjusted Simpson, per-100 m richness density, and the rarefied-richness field
- [Jev Match Confirmation](./methods/jev-match-confirmation.md) - Using TypeSafe's Jev to confirm/select ambiguous FHRS+OSM ↔ FSQ venue matches (design, routing, measured results)
- [Web-search Cuisine Verification](./methods/web-search-cuisine-verification.md) - Firecrawl → SearchApi DuckDuckGo Light confidence cascade + single-flight query dedup + targeted scrape-on-low-confidence → Jev relevance + family/specific cuisine Choice, plus an opt-in permanence `venue_format` judgment (query building, thresholds, caching, routing, measured chunk 1–7 results: 700 rows)
- [End-to-end Pipeline](./methods/full-pipeline.md) - Ordered map from raw OSM/FHRS/FSQ downloads to the published five-borough payload: per-borough acquisition → analysis → Jev match → FSQ merge → review resolution → combined inventory → optional web-search cuisine verification → final `combine_boroughs.py` override pass, with commands, data contracts, caches, cost notes and the committed-vs-gitignored policy
- [Street Assignment](./methods/street-assignment.md) - Playbook for placing venues on streets despite postcode-centroid geocodes: spatial street entities (30 m clustering, id-keyed), split-street labels, longest-phrase address matching, and the 1 km assignment cap
- [Cross-borough Street Geometry](./methods/cross-borough-street-geometry.md) - Why global OSM-way dedupe clipped to one borough left gaps in cross-borough streets, and the per-intersecting-borough emission fix that keeps clustering/length deduped while closing boundary gaps in `streetLines`/overview/PMTiles
- [Licensing and Privacy](./methods/licensing-and-privacy.md) - Per-source licence matrix (OSM ODbL, FHRS OGL v3.0, OpenFreeMap/OpenMapTiles, Foursquare OS Places, MIT code), what is published vs excluded, PII handling, and the open Foursquare licence question
- [FHRS Open Data](./data/fhrs-open-data.md) - Food Standards Agency hygiene-rating dataset: bulk CSV, API, fields, and gotchas
- [OSM Food POIs](./data/osm-food-pois.md) - OpenStreetMap restaurant/café data, the cuisine tag, and its coverage limits
- [Supplementary Datasets](./data/supplementary-datasets.md) - Reviewed extras: FSQ OS Places, Overture, GLA high-street boundaries, ONSPD, OS OpenData, Companies House
- [Finsbury Park PoC](./results/finsbury-park-poc.md) - First end-to-end run: Stroud Green Road wins (Simpson 0.893), plus API/engineering learnings
- [LayerChart WebGL Plan](./results/layerchart-webgl-plan.md) - Plan for the SvelteKit 3D "diversity skyline" visualisation
- [Webapp Implementation](./results/webapp-layerchart-implementation.md) - What was built + bun/SvelteKit/LayerChart gotchas (incl. winding + GeoPath input fixes; later redesigned to flat SVG; now on five-borough London data)
- [Webapp 2D SVG Charts](./results/webapp-2d-svg-charts.md) - The flat SVG page's layerchart ScatterChart (size vs diversity): portal theming, per-point clicks, axis props
- [Scatter Click to Detail](./results/webapp-scatter-click.md) - Why layerchart's hover-highlight overlay swallowed scatter-point clicks, the `.lc-highlight-*` `pointer-events: none` fix, routing clicks through `selectStreet()` so geometry loads and the card scrolls into view, and the desktop hover preview (`hoveredId ?? selected`) that draws a street's yellow highlight on the city map
- [Inset Legend Solo](./results/webapp-inset-legend-solo.md) - Per-street inset legend interaction: single click hides/shows a cuisine family, double-click solos it (show only that family) via a 220 ms click debounce, double-click again restores all, feeding the `streetVenueFC` venue source
- [Log Colour Ramp](./results/webapp-log-colour-scale.md) - Raw-Simpson colour is log-scaled on the concentration (1 − Simpson = Σp²) over a fixed [0.2, 0.9] domain so the most diverse streets get more of the yellow end (city map, scatter, leaderboard bar); length/density stay linear, and why a plain log(Simpson) is wrong
- [FSQ Venue Merge Plan](./results/fsq-venue-merge-plan.md) - Plan to join FSQ OS Places onto the FHRS+OSM inventory: bridges, scored matching, provenance-aware cuisine enrichment
- [FSQ Merge Implementation](./results/fsq-merge-implementation.md) - What merge_fsq.py did on Islington: fhrs:id dedupe, FSQ matches, cuisine mapping, 55%→76% coverage, remaining gaps
- [Ambiguous FSQ Cuisine](./results/ambiguous-cuisine-identification.md) - duckdb inventory of venues whose cuisine categorisation is ambiguous (multi-cuisine, late-label Punk Cake pattern, genuine current-vs-FSQ conflict): refined flags, 1,771 primary-ambiguous rows, 13 families / 108 specifics
- [Verified Cuisine Edits in the Pipeline](./results/cuisine-edits-pipeline.md) - Automatic application of the verified web-search edits inside `combine_boroughs.py` from the committed PII-minimal `results/cuisine_overrides.csv` (198 rows; falls back to the gitignored export): matching keys, safe-apply rules, `web_*` provenance columns, chain protection, audit CSV, and 205 re-classified venues
- [London Five Boroughs](./results/london-five-boroughs.md) - Five-borough expansion: borough config, per-borough results, 6,488 spatial street entities, combined leaderboard (206 rankable), and length-normalised views
- [Zone 3 Expansion Plan](./results/zone-3-expansion-plan.md) - Completed 24-authority (Zones 1–3 envelope) build in 6 resumable stages: registry + driver, lazy geometry, virtualised search, Tailwind migration; 26,254 independents, 692 rankable, 57.7 MiB lazy-loaded payload
- [Webapp Tailwind Migration](./results/webapp-tailwind-migration.md) - Scoped CSS (~700 lines) fully migrated to Tailwind v4 utilities: `@theme` tokens, `cn()`, Preflight/layerchart cascade gotchas, and 0-pixel visual parity verification
- [Webapp Split Payload](./results/webapp-split-payload.md) - id-keyed index + per-borough geometry files, why the old static import served an 83.6 MB module, progressive loading, cross-borough detail merge, and the 200 m minimum-length ranking filter
- [Webapp MapLibre + OpenFreeMap](./results/webapp-maplibre-openfreemap.md) - Both maps moved to MapLibre GL JS over OpenFreeMap's public dark vector style: zoom-scaled centre-line street layers + per-street inset, lazy worker setup, flat (no 3D lift), bundle numbers, upstream sprite warning, and the future PMTiles/R2 path
- [Webapp PMTiles City Map](./results/webapp-pmtiles-city-map.md) - Dropped the unused `features` payload (-68% raw) and moved city-map context geometry to a GDAL-built PMTiles archive served by HTTP Range requests (717 KiB on first load, reversible fallback)
- [Street Explorer](./results/street-explorer.md) - Searchable 6,488-entity street finder + per-street map (OSM line + every independent venue), split id-keyed `london.json` index + `borough_<tag>.json` geometry maps, postcode-centroid nudge, unscored-street handling
- [Deploying to GitHub Pages](./results/deployment-github-pages.md) - adapter-static + `BASE_PATH` sub-path build, the Actions build/deploy workflow, the live dldx.org deployment, published payload vs ignored raw/sensitive data, and the OSM/FHRS/OpenFreeMap/FSQ licence and privacy policy

Change history: [log.md](./log.md)
