# diverse-streets Open Wiki

Knowledge and learnings for the project *identifying London's most
cuisine-diverse street*. Written to the [Open Knowledge Format v0.2](https://github.com/GoogleCloudPlatform/open-knowledge-format)
spec — see [the OKF skill](../skills/okf-open-knowledge-format/SKILL.md) for the
rules this bundle follows. Spec version: 0.2.

- [Simpson Diversity Index](./methods/simpson-diversity-index.md) - The "how mixed" metric: 1 − Σ share², plus Shannon and kind-count cross-checks
- [Street Assignment](./methods/street-assignment.md) - Playbook for placing venues on streets despite postcode-centroid geocodes
- [FHRS Open Data](./data/fhrs-open-data.md) - Food Standards Agency hygiene-rating dataset: bulk CSV, API, fields, and gotchas
- [OSM Food POIs](./data/osm-food-pois.md) - OpenStreetMap restaurant/café data, the cuisine tag, and its coverage limits
- [Supplementary Datasets](./data/supplementary-datasets.md) - Reviewed extras: FSQ OS Places, Overture, GLA high-street boundaries, ONSPD, OS OpenData, Companies House
- [Finsbury Park PoC](./results/finsbury-park-poc.md) - First end-to-end run: Stroud Green Road wins (Simpson 0.893), plus API/engineering learnings
- [LayerChart WebGL Plan](./results/layerchart-webgl-plan.md) - Plan for the SvelteKit 3D "diversity skyline" visualisation
- [Webapp Implementation](./results/webapp-layerchart-implementation.md) - What was built + bun/SvelteKit/LayerChart gotchas (incl. winding + GeoPath input fixes; later redesigned to flat SVG; now on all-Islington data)

Change history: [log.md](./log.md)
