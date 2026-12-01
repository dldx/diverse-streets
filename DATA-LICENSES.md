# Data licences and attribution

This project combines several open datasets. The MIT licence in `LICENSE`
covers the project-authored **code** only; the data components below carry
their own licences.

## OpenStreetMap

Street geometry, place and cuisine data derive from
[OpenStreetMap](https://www.openstreetmap.org/), © OpenStreetMap contributors,
available under the
[Open Database License (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
See <https://www.openstreetmap.org/copyright>.

The published street geometry and JSON payload are treated as a **Derivative
Database** and are offered under the ODbL. Attribution:

> © OpenStreetMap contributors, available under the Open Database License (ODbL).

## Food hygiene ratings (FHRS)

Food-business records come from the Food Standards Agency's Food Hygiene
Rating Scheme, licensed under the
[Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/).
See <https://ratings.food.gov.uk/terms-and-conditions>.

> Contains public sector information licensed under the Open Government
> Licence v3.0. Food hygiene rating data © Food Standards Agency and
> participating local authorities.

Ratings reflect the inspection date recorded for each business and may not
reflect current conditions.

## Basemap tiles (OpenFreeMap / OpenMapTiles)

The interactive maps fetch vector tiles from OpenFreeMap's public service.
Attribution:

> OpenFreeMap © OpenMapTiles Data from OpenStreetMap

This is an external, best-effort service with no SLA; the project does not
mirror its tiles in bulk.

## Foursquare OS Places

Cuisine categories were enriched using Foursquare OS Places. Only **derived
cuisine labels** are published (aggregated per street and per sampled venue);
raw `fsq_*` fields and the source parquet files are not redistributed. The
exact licence of the OS Places release should be confirmed against Foursquare's
published terms before any redistribution of raw records.

## Code

Project code is MIT-licensed (see `LICENSE`). Third-party JavaScript notices
are summarised in `NOTICE`. Code and data components are licensed separately.

## Disclaimer

This is an independent project. It is not endorsed by or affiliated with
OpenStreetMap, the Food Standards Agency, Foursquare, OpenFreeMap,
OpenMapTiles, any council, or any business listed.
