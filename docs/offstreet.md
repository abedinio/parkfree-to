# Off-street parking (lots and garages)

ParkFreeTO shows off-street facilities next to the curb rules: Green P car parks, underground and
multi-storey garages, surface lots, supermarket, retail and plaza lots, and other customer or visitor lots.
For the day, time and length of stay you pick, each one says whether it's open, free or paid, what that
stay would cost, and how long you can stay. Build figures are in [offstreet_report.md](offstreet_report.md),
which is regenerated on every build.

## Sources

| Source | What it gives | As of | Licence |
|---|---|---|---|
| [Green P Parking](https://open.toronto.ca/dataset/green-p-parking/) (City of Toronto open data) | 252 Toronto Parking Authority car parks: location, garage or surface, capacity, height limit, payment methods, and a structured rate card (half-hour rate, day and night maximums, flat rates, free periods, closures) | 2019-06-30. The City marks it "Will not be refreshed" | Open Government Licence – Toronto |
| [OpenStreetMap](https://www.openstreetmap.org/copyright) via the Overpass API | `amenity=parking` lots with outlines and the tags `access`, `fee`, `charge`, `maxstay`, `opening_hours`, `operator`, `capacity`, `maxheight`; `amenity=parking_entrance` points; shops, malls, hospitals and venues used to classify customer lots | Each build (weekly) | ODbL 1.0 |
| `curated/offstreet_overrides.csv` | Hand-checked corrections and additions, each with a source and date (see [curated/README.md](../curated/README.md)) | Per row | Project |

Not used: commercial aggregators (Parkopedia, SpotHero, ParkWhiz, Honk). Their terms don't allow reuse in
an open-data app and none offers a free public API. Retailer websites aren't scraped either: their lots come
from OpenStreetMap, and prices or time limits can be added through the curated file.

## Pipeline

```
make offstreet-data   pipeline/offstreet/fetch.py   Green P via CKAN; OSM via Overpass (one query at a time,
                                                    backoff, 4 mirrors) -> data/raw/offstreet/ + SOURCES.json
make offstreet        pipeline/offstreet/build.py
                        greenp.py   rate cards -> engine format (all 252 cards read)
                        osm.py      geometry, opening_hours / maxstay / charge parsers, type classification
                        build.py    match Green P to OSM outlines (60 m), drop private and on-street lots,
                                    name customer lots after the shop they serve (100 m), attach entrances
                                    (80 m), apply curated overrides, export
```

Outputs:
- `web/data/offstreet/index.json`: all facilities without outlines (about 1.5 MB, 0.18 MB gzipped), so the
  app can filter, price and list them without a server.
- `web/data/offstreet/poly/14/x/y.json`: outlines, loaded by tile from zoom 14.
- `web/data/export/toronto-offstreet.geojson`: open export with outlines and rate cards.

## Data model (one facility)

| Field | Meaning |
|---|---|
| `id` | `gp<id>` (Green P), `osm-w<id>` / `osm-n<id>` / `osm-r<id>` (OpenStreetMap), or a curated id |
| `n`, `op` | Name and operator |
| `ty` | `municipal`, `underground`, `multistorey`, `surface`, `plaza`, `retail`, `private` or `other` |
| `form` | Built form: `underground`, `multistorey` or `surface` |
| `ll`, `ent`, `poly` | Marker point (inside the lot), entrance points (used for directions), whether an outline tile exists |
| `acc` | `public`, `customers` or `unknown` |
| `fee` | `free`, `paid` or `unknown` |
| `hrs`, `h247` | Opening hours in the same date-aware `when` format as curb rules; open around the clock |
| `mx` | Maximum stay in minutes |
| `r` | Rate card: `{u: unit minutes, c: cents per unit, p: [period]}`. A period has a weekday mask `d`, a holiday flag `hol`, an `all` flag (applies every day, e.g. nightly closures) and entries: `max` (cap for a time window, optionally only if you arrive before `en`), `flat` (price if you arrive in the window), `free`, `closed`, `roll` (cap per N hours) |
| `card`, `notes`, `pay`, `cap`, `dis`, `ht` | The rate card as published, notes, payment methods, spaces, accessible spaces, height limit |
| `src`, `upd`, `cf`, `url` | Source, as-of date, confidence, and a link to the source record |

## Price engine

`web/offstreet.js` (browser) and `pipeline/offstreet/engine.py` (Python, used by the tests) answer, for an
arrival time and a stay:
- Is the lot open, and until when? (`hrs`, `closed` entries, `mx`)
- What does the stay cost? It charges each unit (usually 30 minutes) at the period's rate, skips `free`
  windows, and caps each `max` window, or each N-hour block for `roll`. A `flat` entry wins if you arrive in
  its window. Overnight windows belong to the day they start. On public holidays, periods marked for holidays
  replace the weekday ones.

`tests/test_offstreet.py` checks the prices against hand calculations for real Green P card shapes. It also
runs both engines over 288 combinations of car park, time and stay, and requires identical answers.

## How it appears in the app

- **Map:** circles with a "P" (from zoom 11) and dashed outlines (from zoom 14), so lots never look like
  curb lines.
  - Filled green: free. Hollow green: customer lot.
  - Filled blue: paid with a known price. Hollow blue: paid, price not published.
  - Grey: closed at the chosen time.
- **Tap a lot:** status and price for your planned stay, a 24-hour open/free/paid timeline, and prices for
  1, 2, 3, 8 and 24 hours from the chosen time. Then hours, base rate, the published rate card, payment
  methods, warnings (customers only, possibly closed, 2019 prices, height limit), directions to the entrance,
  source and date, confidence, and a "Report a correction" link (opens an OpenStreetMap note at the lot).
- **Filters:** show or hide lots; planned stay; price for that stay (free, up to $5, $10 or $20); open at
  the chosen time; type; include lots whose access is unknown (off by default). "Free parking only",
  "Minimum stay" and "Show paid parking" apply to lots as well as curbs.
- **List view:** curbs (within 300 m) and lots (within 600 m) ranked together for the planned stay. The
  score is the price plus 0.5¢ per metre of walking, so a free curb 200 m away comes before a $5 garage
  next door. A curb that can't cover the stay drops below lots that can. "Near me" opens this list.
- **Disclaimer:** "Prices and availability can change. Always check on-site signs and payment machines."
  appears on every lot panel, in the filters, in the list and in About.

## Known limitations

- **Green P prices are from 2019.** That's the City's last published snapshot. Today's rates are likely
  higher, and every Green P panel says so. 38 of the 252 car parks have no current OpenStreetMap lot within
  60 m: they're kept, but flagged as possibly closed or moved, with low confidence. Green P lots opened since
  2019 come from OpenStreetMap (operator "Toronto Parking Authority") with "rates unknown".
- **Most other lots have no price or hours** in OpenStreetMap. Of the 5,474 OSM lots kept, 17 have a usable
  `charge` tag, 18 have opening hours and 21 have a maximum stay; 715 are tagged free. They show as "price not published" or "no hours in the data" rather than
  guesses. Supermarket and plaza lots are shown as "customers only (usually free)", without a time limit
  unless one is tagged.
- **Access is often untagged.** Lots tagged private are dropped. Untagged lots beside a shop, mall or venue
  are treated as customer lots. Other untagged lots (many are condo or office garages) are hidden unless the
  user turns on "Include lots whose access is unknown".
- **Classification is approximate:** a customer lot is named after the nearest shop or venue within 100 m,
  which can be the wrong store in a large plaza.
- **No occupancy:** "open" doesn't mean "has space". Real-time occupancy, booking and payment are out of
  scope.
- **Event pricing** is shown as text only (for example "Event rate $15 when attended by a cashier").
- **Opening hours parser:** it supports the common `opening_hours` forms (day ranges, several time ranges,
  past midnight, `off`, `PH off`). Month and week selectors are shown as text instead.

## Roadmap

- Phase 2 (partly done here): fuller OSM cleaning, supermarket/plaza seed list with time limits through the
  curated file.
- Phase 3: a "report this lot" form that writes to the curated file through a reviewed pull request;
  occupancy signals if a free source appears; EV charging and accessible-space counts (`capacity:disabled`
  is already shown when tagged); event rates.
