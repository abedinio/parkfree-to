# Curated corrections

## Off-street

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

## Curb rules from street signs

`curb_overrides.csv` holds parking signs read from Mapillary street photos and **confirmed by a person** on the
local sign review page (`make sign-review`, see `pipeline/signread`). The build (`pipeline/compile.py`) uses a row
**only on curbs that have no by-law rule** (today shown as the 3-hour default, "Unknown: check signs" or "Not in
City by-laws"). Where the City's by-laws have a rule, the by-law wins and the row is ignored (counted in
`docs/data_notes.md`). Computer vision only pre-fills the review page; nothing reaches this file unconfirmed.

| Column | Meaning |
|---|---|
| `cid`, `side` | Centreline id and side (`L`/`R`) |
| `a`, `b` | Optional: metres along the centreline the sign covers; empty = the whole curb piece side |
| `code` | `NO_STOPPING`, `NO_STANDING`, `NO_PARKING`, `FREE_LIMIT`, `PAID` or `PERMIT` |
| `times` | As on the sign, e.g. `7:30AM - 6:30PM MON - FRI`; `Anytime` or empty = at all times |
| `max_hours` | Time limit for `FREE_LIMIT` / `PAID`, e.g. `2` |
| `text` | The sign as read |
| `source` | Link to the photo: `https://www.mapillary.com/app/?pKey=<image_id>` |
| `source_date` | Date of the photo |
| `credit` | Mapillary username of the photographer (shown in the app with the CC BY-SA 4.0 credit) |
| `sign_id` | Id from the review page (keeps re-reviews from adding duplicates) |
| `note` | Anything else the reviewer saw |

Link to photos; never copy them into the repo. Mapillary images are CC BY-SA 4.0 by their contributors.
