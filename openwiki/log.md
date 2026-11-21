# Update Log

## 2026-11-21
 - **Fix**: Webapp 500 fixed — (1) GeoPath requires Feature/Feature/Geometry, not a bare array of features (bare array was read as one malformed geometry → d3-geo throw); (2) duplicate keys in the leaderboard each block (multiple OSM ways share one street name → dedupe by name); (3) d3-geo wants CLOCKWISE exterior rings — verified a CCW ring reads as the polygon complement (geoPath.area = whole viewport); shapely orient(sign=-1.0) is correct, the OSM wiki RFC-7946 note misleads for d3-geo. Carto dark_all tiles now demand an API key ("API KEY REQUIRED" watermark) → basemap dropped for now.
 - **Tooling**: headless verification via playwright-core + chromium_headless_shell (system chromium crashes on crashpad in sandbox); webapp/debug.mjs captures console/page/http errors + screenshot.
 - **Creation**: SvelteKit webapp built — LayerChart WebGL 3D diversity skyline (GeoPath ribbon extrusion, GeoTile dark basemap, tooltips, cuisine toggles with animated recompute, leaderboard). Bun cache must point to a writable dir (BUN_INSTALL_CACHE_DIR) in this sandbox; SvelteKit now uses #lib alias instead of $lib; WebGL pages need ssr=false.
 - **Planning**: LayerChart WebGL visualisation plan recorded (see results/layerchart-webgl-plan.md) — SvelteKit + @layerchart/webgl v2.11, 3D extruded streets (GeoPath z=simpson), GeoTile dark basemap, animated cuisine filters.
- **Creation**: Finsbury Park PoC run — Stroud Green Road most diverse (N=47, 13 kinds, Simpson 0.893), then Blackstock Road (0.858). Coverage 58%, 82 FHRS↔OSM matches, 0 unassigned streets.
- **Learning**: FHRS API v2 requires `x-api-version: 2` header; totals under `meta.totalCount`; radius search works with longitude/latitude/maxDistanceLimit (miles).
- **Learning**: Overpass bulk geometry export is `out geom;` (`out geometry;` → HTTP 400).
- **Learning**: FHRS address lines can contain the business name; street extraction must search text for known OSM street names instead of positional parsing.
- **Creation**: Added Supplementary Datasets review — FSQ OS Places and Overture (POI/cuisine backfill), GLA High Street Boundaries (analysis unit), ONSPD/postcodes.io (postcode plumbing), OS OpenData (street naming), Companies House (coverage audit); delivery-platform data noted as ToS-restricted.
- **Decision**: Recommended adoption order — GLA boundaries → ONSPD → FSQ/Overture backfill → OS Open Names if needed.
- **Creation**: Bundle created with four concepts: Simpson diversity index method, street-assignment playbook, FHRS open data, OSM food POIs.
- **Learning**: FSA now offers a single bulk CSV of all ~615k businesses (`FHRS_All_en-GB.csv`), not just per-authority XML.
- **Learning**: FHRS geocodes are postcode centroids — multiple businesses share identical coordinates; unusable for street placement.
- **Learning**: FHRS has no cuisine field; cuisine must come from OSM `cuisine=*` tags and/or business-name heuristics.
- **Learning**: MapBees' London cuisine run maxes at Simpson 0.82; a good calibration bound for our per-street results.
