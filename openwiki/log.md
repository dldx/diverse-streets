# Update Log

## 2026-11-21
- **Creation**: Added Supplementary Datasets review — FSQ OS Places and Overture (POI/cuisine backfill), GLA High Street Boundaries (analysis unit), ONSPD/postcodes.io (postcode plumbing), OS OpenData (street naming), Companies House (coverage audit); delivery-platform data noted as ToS-restricted.
- **Decision**: Recommended adoption order — GLA boundaries → ONSPD → FSQ/Overture backfill → OS Open Names if needed.
- **Creation**: Bundle created with four concepts: Simpson diversity index method, street-assignment playbook, FHRS open data, OSM food POIs.
- **Learning**: FSA now offers a single bulk CSV of all ~615k businesses (`FHRS_All_en-GB.csv`), not just per-authority XML.
- **Learning**: FHRS geocodes are postcode centroids — multiple businesses share identical coordinates; unusable for street placement.
- **Learning**: FHRS has no cuisine field; cuisine must come from OSM `cuisine=*` tags and/or business-name heuristics.
- **Learning**: MapBees' London cuisine run maxes at Simpson 0.82; a good calibration bound for our per-street results.
