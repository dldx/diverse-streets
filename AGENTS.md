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

## Skills available in this repo (.opencode/skills/)

Reference these before doing related work — they encode reusable knowledge:

| Skill | Location | Use when |
|---|---|---|
| `od_expert` (Anomaly detection / PyOD ADEngine) | `.opencode/skills/od_expert/SKILL.md` (+ `references/`) | Profiling data, outlier/quality checks on venue datasets, comparing detection methods |
| `marimo-notebook` | `.opencode/skills/marimo-notebook/SKILL.md` (+ `references/`) | Writing analysis notebooks — marimo uses **Python files, not Jupyter JSON**; include the PEP 723 `# /// script` dependency block |
| Scraper skills: `shopify-scraper`, `non-shopify-scraper`, `squarespace-scraper` (Kissaten) | `.opencode/skills/*/SKILL.md` | Any scraping work (primarily coffee-roaster specific, but patterns apply) |
| `typesafe-ai` | `.opencode/skills/typesafe-ai/SKILL.md` | Typed AI integration work |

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
