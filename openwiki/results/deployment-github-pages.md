---
type: Result
title: Deploying the webapp to GitHub Pages
description: Static adapter, BASE_PATH handling, the GitHub Actions deploy workflow, what the published payload contains versus what stays ignored, and the licence/PII policy for the public site.
tags: [results, deployment, github-pages, sveltekit, adapter-static, base-path, licensing, privacy]
status: stable
generated: { by: coding-agent/pi, at: 2026-12-01T00:00:00Z }
stale_after: 2027-12-01T00:00:00Z
sources:
  - id: vite-config
    resource: /webapp/vite.config.ts
    title: adapter-static with 404.html fallback and BASE_PATH-driven paths.base
  - id: page-ts
    resource: /webapp/src/routes/+page.ts
    title: prerender = true alongside ssr = false (prerendered client shell)
  - id: page
    resource: /webapp/src/routes/+page.svelte
    title: Data fetches prefixed with $app/paths asset(); on-site data/licences/privacy card
  - id: workflow
    resource: /.github/workflows/deploy.yml
    title: GitHub Actions build + deploy workflow for Pages
  - id: gitignore
    resource: /.gitignore
    title: Raw + sensitive data exclusions (data/, results/*_venues*, match/review caches, stale lib/data/)
  - id: data-licenses
    resource: /DATA-LICENSES.md
    title: Per-source data licences and attribution (OSM ODbL, FHRS OGL, OpenFreeMap, FSQ)
  - id: privacy
    resource: /PRIVACY.md
    title: Privacy notes for the static site and dataset
  - id: notice
    resource: /NOTICE
    title: Bundled third-party JavaScript notices
  - id: adr-pages
    resource: https://docs.github.com/en/pages/getting-started-with-github-pages/about-github-pages
    title: GitHub Pages project-site URLs and base paths
    author: org:GitHub
---

# Scope

The webapp builds to a fully static site served from a GitHub Pages **project
URL**, `https://<owner>.github.io/diverse-streets/`. This concept records the
adapter/base-path setup, the CI workflow, exactly what gets published versus
ignored, and the licence/PII policy for the public dataset.[^vite-config]
[^workflow] [^gitignore] [^data-licenses] [^privacy]

The payload itself is described in
[Webapp Split Payload](/results/webapp-split-payload.md); the dataset and
rankings are in
[London Five Boroughs](/results/london-five-boroughs.md).

## Static adapter and base path

- `@sveltejs/adapter-static` replaces `adapter-auto` (the dependency stays
  installed, but is no longer imported) and is configured with
  `fallback: '404.html'`, so unknown routes serve the SPA shell.[^vite-config]
- The route keeps `export const ssr = false` and adds
  `export const prerender = true`, emitting a prerendered client-only shell at
  build time.[^page-ts]
- `paths.base` is `process.env.BASE_PATH ?? ''`. CI passes the value that
  `actions/configure-pages` reports (`/diverse-streets` for the project URL),
  while local `bun run dev` / `bun run build` stay at `/`.
- Every data fetch goes through `import { asset } from '$app/paths'`:
  `fetch(asset('data/london.json'))` and
  ``fetch(asset(`data/${meta.file}`))``. SvelteKit 3 no longer exports `base`;
  `asset()` prefixes the configured base path (or `paths.assets`). Root-absolute
  asset paths must not be hardcoded. The external OpenFreeMap style URL and the
  MapLibre `?worker&url` import are the only intentional exceptions.[^page]
- `webapp/static/.nojekyll` is committed and the Pages artifact upload uses
  `include-hidden-files: true`, so GitHub Pages serves the `_app/` directory
  (Jekyll otherwise drops underscore-prefixed folders).

Verified: `BASE_PATH=/diverse-streets bun run build` emits `build/index.html`,
`build/_app/` and `build/data/*.json`, with the HTML and asset URLs prefixed
by `/diverse-streets/`; a plain `bun run build` still works for local use.

## CI workflow

`.github/workflows/deploy.yml` runs on pushes to `main` and manual dispatch:
checkout → `oven-sh/setup-bun@v2` → `actions/configure-pages@v5` (captures
`base_path`) → `bun install --frozen-lockfile` in `webapp/` → `bun run build`
with `BASE_PATH` → `actions/upload-pages-artifact@v3` (path `webapp/build`) →
`actions/deploy-pages@v4`. Permissions are least-privilege: the build job has
`contents: read` + `pages: read`; only the deploy job gets `pages: write` and
`id-token: write`.[^workflow]

Action majors are current as of writing (checkout v4, setup-bun v2,
configure-pages v5, upload-pages-artifact v3, deploy-pages v4); GitHub may
require a bump as majors age.

## What is published vs ignored

**Committed / published**: project source, the derived payload
`webapp/static/data/*.json` (index + five borough geometry files) and
`webapp/static/.nojekyll`, scripts, docs, and `results/*_streets.csv`
(aggregated street stats).

**Ignored / never published**: raw `data/` downloads (OSM/FHRS JSON, FSQ
parquet, caches), per-venue tables `results/*_venues.csv` and
`results/*_venues_merged.csv`, match/review caches
`results/*_jev_matches.csv` and `results/*_review_resolutions.csv`, and the
stale `webapp/src/lib/data/` payload. These contain raw venue records or
sensitive/derived matching data and are not redistributed.[^gitignore]

## Licence and PII policy

- Project code is MIT (`LICENSE`); bundled JS notices are in `NOTICE`.
- Data keeps its own licences (`DATA-LICENSES.md`): OpenStreetMap geometry and
  JSON as an ODbL derivative database, FHRS under OGL v3.0, OpenFreeMap /
  OpenMapTiles basemap attribution, and only derived cuisine labels from
  Foursquare OS Places (no raw `fsq_*` fields or parquet).[^data-licenses]
  [^notice]
- Privacy (`PRIVACY.md`): static client-side site, no analytics, advertising,
  tracking cookies or accounts; OpenFreeMap receives standard request
  information including IP; the dataset may include limited personal data for
  sole traders/home-based businesses, with inferred cuisine and heuristic
  chain flags; corrections/removals via repository issues.[^privacy]
- The page carries a small "Data, licences & privacy" card with the OSM,
  OGL/FHRS, OpenFreeMap, inferred-data, privacy and no-endorsement statements.
  This is not endorsed by OpenStreetMap, the FSA, Foursquare, OpenFreeMap,
  OpenMapTiles, councils or listed businesses.[^page]

[^vite-config]: `/webapp/vite.config.ts` — adapter-static, fallback and
    `paths.base`.

[^page-ts]: `/webapp/src/routes/+page.ts` — `ssr = false`, `prerender = true`.

[^page]: `/webapp/src/routes/+page.svelte` — `asset()` data fetches and the
    on-site data/licences/privacy card.

[^workflow]: `/.github/workflows/deploy.yml` — build and deploy jobs.

[^gitignore]: `/.gitignore` — raw and sensitive data exclusions.

[^data-licenses]: `/DATA-LICENSES.md` — per-source licences and attribution.

[^privacy]: `/PRIVACY.md` — static-site privacy notes.

[^notice]: `/NOTICE` — bundled third-party JavaScript notices.

[^adr-pages]: GitHub Docs, "About GitHub Pages" — project-site URL layout.
