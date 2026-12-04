# Curated off-street corrections

`offstreet_overrides.csv` holds hand-checked corrections and additions for the off-street layer. It is
applied last by `python -m pipeline.offstreet.build`, so it wins over Green P open data and OpenStreetMap.
Every row needs a `source` (where the information came from: a photo of the pay machine, the operator's
rate page, a site visit) and a `source_date`. Rows without both are not accepted in review.

| Column | Meaning |
|---|---|
| `id` | Existing facility id to correct (`gp36`, `osm-w10070540`; shown in the app's source line and the export), or a new id such as `cur-1` to add a lot |
| `name`, `type` | Display name; type is one of `municipal underground multistorey surface plaza retail private other` |
| `lon`, `lat` | Required for new lots |
| `fee`, `access` | `free` / `paid` / `unknown`; `public` / `customers` / `unknown` |
| `unit_minutes`, `unit_price` | Base price, e.g. `30` and `3.50` for $3.50 per half hour |
| `day_max` | Maximum for any 24 hours, in dollars |
| `hours` | OpenStreetMap `opening_hours` syntax, e.g. `Mo-Fr 06:00-23:00; Sa,Su 08:00-20:00` |
| `max_stay` | e.g. `3 hours` |
| `notes` | Shown to users as a warning line |

Curated rows get **high** confidence in the app, so only add what you have checked.
If the correction is about the lot itself (it closed, access changed, wrong outline), please also fix it in
OpenStreetMap so everyone benefits; the app's "Report a correction" link opens an OSM note at the lot.
