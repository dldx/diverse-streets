# diverse-streets

Geospatial analysis to find the most cuisine-diverse street in London.

## Project goal

Identify which street in London has the highest diversity of cuisines, using:

- **OpenStreetMap (OSM)** — restaurant/food venue locations and `cuisine=*` tags
  (via Overpass API or an extract from Geofabrik / osmnx).
- **Food Standards Agency (FSA) open data** — <https://ratings.food.gov.uk/open-data>
  FHRS (Food Hygiene Rating Scheme) establishment data. Provides authoritative
  business names, addresses (including street), and business types to complement
  OSM tagging gaps.
- **Diversity metric** — Simpson's Diversity Index (probability two randomly
  chosen venues on a street serve different cuisines). Reference:
  <https://mapbees.com/blog/simpson-diversity-index-how-mixed>
  - Simpson: `D = 1 - Σ (n_i / N)²` where `n_i` = count of venues of cuisine `i`,
    `N` = total venues on the street. Ranges 0 (monoculture) → 1 (max diversity).
  - Consider also Shannon entropy `H = -Σ (n_i/N) ln(n_i/N)` and effective
    number of cuisines (`exp(H)` or `1/(1-D)`) as complementary/sanity checks.

## Skills available in this repo (skills/)

Reference these before doing related work — they encode reusable knowledge:

| Skill | Location | Use when |
|---|---|---|
| `okf-open-knowledge-format` (Open Knowledge Format, v0.2) | `skills/okf-open-knowledge-format/SKILL.md` (+ `references/`, `scripts/validate.sh`) | Structuring this repo's knowledge (AGENTS.md, docs/) as an OKF-conformant bundle — markdown files with YAML frontmatter, provenance (`sources`), trust/lifecycle fields (`status`, `stale_after`), and Attested Computations. Source: [fabricioctelles/skills](https://github.com/fabricioctelles/skills) (Apache-2.0, upstream [GoogleCloudPlatform/open-knowledge-format](https://github.com/GoogleCloudPlatform/open-knowledge-format)) |

## Environment notes

- Sandboxed (bubblewrap): writes are scoped to this project dir and `~/.pi`.
- Git repo on branch `main`. This AGENTS.md is the living knowledge log —
  update it (or a `docs/notes.md`) as data-source quirks are discovered.

## Planned approach (see docs/research.md for detail)

1. Download FSA FHRS data for London boroughs (XML/JSON API, one file per
   local authority) → establishments with `BusinessType` = restaurant/café/
   takeaway/canteen + street-level addresses.
2. Pull OSM nodes/ways with `amenity~restaurant|fast_food|cafe` and their
   `cuisine` tags within Greater London (osmnx or Overpass).
3. Geocode / match FSA establishments to OSM venues where possible (name +
   postcode proximity) to enrich cuisine labels; fall back to cuisine inferred
   from FSA `BusinessType`/name heuristics.
4. Assign venues to streets (match address street name, or snap points to OSM
   road geometry within a small buffer).
5. Compute Simpson index (and Shannon) per street with a minimum venue count
   (e.g. ≥ 5–10) to avoid tiny-sample winners; report top streets.
