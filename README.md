# ParkFreeTO

**Where can I park for free in Toronto, right now or any time of the week?**

A mobile-first web map that shows, for every side of every street block in Toronto, whether you can park **for free** at the day and time you pick, and **for how long**. It also shows paid, permit, no-parking and no-stopping curbs, plus today's road closures, events and roadwork.

> Independent project using City of Toronto Open Data, not affiliated with the City.
> **The app shows what the by-laws say. Always obey posted signs.**

![Map of Ossington and Dundas, Saturday 7 p.m.](docs/screenshot.png)

## What you can do

- Pick a place (address or intersection search, or "Near me") and a time (day buttons, any date, 15-minute slider). Curbs turn green, blue, purple, orange or red.
- Tap a curb to see:
  - its state now;
  - **"free until …"** and the maximum stay;
  - a 24-hour timeline for that day;
  - the by-law rules with their source, by-law number and confidence;
  - warnings (driveways, closures, events, utility work nearby);
  - a Directions link.
- Filters: free only, minimum stay (1–4 h), hide paid, **my permit area**, **accessible parking permit**, live overlays.
- List view: free curbs within 300 m, sorted by how long you can stay. It's a text alternative to the map.
- Share links keep the place and time: `#lat=43.6497&lon=-79.4205&z=16.5&t=2026-12-05T1900`.

## Off-street lots and garages

The map also shows about 5,700 off-street facilities:
- Green P car parks with their rate cards (City open data);
- public, paid, supermarket, plaza and other customer lots from OpenStreetMap, with outlines and entrances.

For the time and length of stay you choose, each lot shows whether it's open, what the stay costs, and how long you can stay. Filters cover price, type and "open now". The list view ranks curbs and lots together by price and walking distance. Details, data model and limitations: [docs/offstreet.md](docs/offstreet.md). Most private lots have no published price, so the app says "price not published" rather than guessing.

**Operator rates** (`make operator-rates RATES=file.json`, [pipeline/operator_rates.py](pipeline/operator_rates.py)): for about 170 lots run by named operators (Impark, Indigo, Canada Wide, GO Transit, TTC, colleges and others), the lot card shows the rates posted on the operator's website, collected Dec 3, 2026, with how confidently the OpenStreetMap lot was matched to the operator's lot. They are shown as written (early-bird and evening deals have conditions), with no cost estimate. Lots found to be staff-only or pick-up/drop-off areas are hidden.

**Green P car parks with current rates** (`make greenp`, [pipeline/greenp.py](pipeline/greenp.py)) are a separate layer: about 240 car parks with today's half-hour rates, maximums, flat rates, EV charging and notices, read from the Green P website once a day at most. Each card shows an *estimated* cost for your stay and the rates as posted. If the site can't be read (it has no published API and may block automated requests), the last good copy is kept and the card's "fetched" date says how old it is. When current rates are present they replace the 2019 Green P lots from the City's open data.

## Numbers (build of 2026-12-03)

| | |
|---|---|
| Chapter 950 + 910 rules in force, compiled | **27,053** (14,305 no parking, 4,359 no stopping, 1,069 no standing, 2,700 time limits, 1,636 paid, 966 reserved zones, …) |
| Rules placed on the map (target ≥ 85%) | **87.5%** (25,461 of 29,102) |
| Rule time text understood (target ≥ 95%) | **98.3%**; the rest are shown as "Unknown" |
| Curb pieces | **306,022** across 43,369 street segments |
| Hydrants snapped to a curb (3 m each side) | 37,469 of 42,536 |
| Ticket validation: signed no-stopping/standing/parking tickets that land where the model says FREE (permissive error, curb-day weighted, 2025 Q3–Q4) | **4.8%** (95% CI 4.2–5.5%) over 4.4M geocoded 2023–25 tickets. Model vs a random curb in the same ward: 1.20× agreement; vs shuffled ticket times only 1.04× (CI 1.03–1.04), so this checks *where* restrictions are far better than *when*. See [docs/validation_report.md](docs/validation_report.md) |
| Tests | 136 passing, including the six validation cases from the spec, the off-street price engine and the ticket validation (synthetic, no build needed) plus its regression gate |

## How it works

```
open.toronto.ca + Municipal Code PDFs
  │  pipeline/download.py          sequential downloads with retries → data/raw/ + MANIFEST.csv
  │  pipeline/bylaw950_stream.py   streams the 814 MB Chapter 950 JSON with ijson → parquet + schedule inventory
  │  pipeline/ch910_extract.py     paid parking: rebuilds the borderless PDF table of By-law 253-2026 from word positions
  │  pipeline/timeparse.py         "7:00 a.m. to 9:00 a.m. and 4:00 p.m. to 6:00 p.m., Mon. to Fri., except public holidays" → when-object
  │  pipeline/streets.py           Toronto Centreline → street graph (EPSG:2952), names, municipalities
  │  pipeline/locate.py            "a point 53 metres east of York Street and a point 36 metres further east" → curb intervals
  │  pipeline/tickets.py           permit hours from 593k "no permit" tickets
  │  pipeline/compile.py           priority engine inputs: rules + hydrants + intersections + rail + CaféTO + permits → curb pieces
  │  pipeline/export_tiles.py      static JSON tiles (z14) + address/intersection search index
  │  pipeline/export_standards.py  CurbLR open-data export
  │  pipeline/validation/          ticket validation: geocode 4.4M tickets, outcome ladder, controls, hotspots (make validate)
  │  pipeline/greenp.py            Green P car parks + current rates -> web/data/greenp.json (make greenp; FILE=saved.json to skip the fetch)
  │  pipeline/offstreet/           Green P rate cards + OpenStreetMap lots -> web/data/offstreet/ (make offstreet-data offstreet)
  ▼
web/  (static: MapLibre GL JS, no backend; engine.js evaluates rules for the chosen date and time in the browser)
```

**Rule priority** (first that applies wins, spec section 2): temporary closure → no stopping → no standing → no parking / reserved zone / hydrant or intersection → *unknown* → paid → permit → signed time limit → default **free for 3 hours**. A time limit combines with paid parking (the shorter maximum wins). Permit holders skip the permit restriction and the time limit on their area, but still obey no parking and no stopping. The accessible-permit option makes machines and mobile-only zones free and never overrides no stopping.

**Curbs with no by-law rule** (`no_rule_default` in `config.yaml`): Local and Collector streets get the 3-hour default. Major and Minor Arterials with no rule show as *Unknown: check signs*, because main roads are usually signed and the by-law data has gaps there. Campus, private and new roads (Centreline class Other, Pending, Access Road) show as *Not in City by-laws: check signs*. See `docs/free_fallback_diagnosis.md`.

**Date-aware, not just weekly.** The spec suggested a 7 × 96 week grid. Toronto's by-laws also have:
- alternate-side parking that switches on the 16th of each month (April–November);
- odd/even-month rules;
- the North York winter overnight ban (Dec 1–Mar 31);
- public-holiday exceptions;
- rules with start and end dates.

So each rule compiles to a small `when` object (day/time windows plus month-day range, day of month, month list, date range and holiday flags). It is evaluated for the actual date in the browser (`web/engine.js`) and in Python (`pipeline/engine.py`, used by the tests and QA).

## Rest of the GTHA (beta, branch `gtha`)

The same curb model for the 25 other municipalities of the Greater Toronto and Hamilton Area:

- **Roads:** Ontario Road Network Composite (Ontario GeoHub, OGL-Ontario), 118,726 segments; divided roads' median sides dropped. `make gtha-roads`
- **General rules** per city (`config.yaml` → `gtha.defaults`, each with official source links): time limit as a FREE_LIMIT rule, overnight / winter bans as NO_PARKING. Cities whose rules couldn't be confirmed from an official page (Richmond Hill, Aurora, East Gwillimbury, Ajax, Uxbridge, Brock) show *Unknown: check signs* with the reported rule. Same no-rule approach as Toronto: main roads and regional roads with no rule → *Unknown*, private / provincial roads → *Not in City by-laws*.
- **By-law schedules** (`pipeline/gtha/bylaws/`): Mississauga Traffic By-law 0555-2000 (Schedules 1, 3, 4, 5, 7, 8), Brampton 93-93 (XIV, XV, XVI, XVIII, XX), Peel Region 15-2013 Schedule A Parts 4 and 6 (regional roads matched by route number) plus Peel's general 3-hour and 2-6 a.m. rules. PDF tables read by column position; the Toronto locator runs on the ORN. Hamilton publishes its by-law body but not its schedules, so Hamilton has general rules only. `make gtha`
- **Ticket check** (`python -m pipeline.gtha.validate` → `docs/gtha_validation.md`): overnight-ban tickets land on No Parking curbs 99.9% of the time (Mississauga 2025); signed-prohibition tickets show a ~55% permissive error (Toronto: 4.1%), partly from address-range geocoding, partly real gaps. See the diagnosis in the report.

## Data sources

| Source | Used for |
|---|---|
| [Traffic and Parking By-law Schedules (Ch. 950)](https://open.toronto.ca/dataset/traffic-and-parking-by-law-schedules/) | No stopping / standing / parking, reserved zones, time limits, North York winter Schedule IV |
| Municipal Code Ch. 910 Schedules I and V, replaced in full by [By-law 253-2026](https://www.toronto.ca/legdocs/bylaws/2026/law0253.pdf) (enacted 2026-03-26) | Paid parking: hours, rates, maximum stay |
| [Ch. 950](https://www.toronto.ca/legdocs/municode/1184_950.pdf) § 950-400 | 3-hour default, hydrant 3 m, intersection 9 m, railway 15 m, North York winter rule |
| [On-Street Permit Parking Area Maps](https://open.toronto.ca/dataset/on-street-permit-parking-area-maps/) + [Parking Tickets 2023–25](https://open.toronto.ca/dataset/parking-tickets/) | Permit areas, plus approximate permit hours from 2024–25 code-29 tickets; all three years validate the model ([docs/validation_report.md](docs/validation_report.md)) |
| [Toronto Centreline](https://open.toronto.ca/dataset/toronto-centreline-tcl/), [Intersection File](https://open.toronto.ca/dataset/intersection-file-city-of-toronto/) | Street geometry, cross streets, level railway crossings |
| [Address Points](https://open.toronto.ca/dataset/address-points-municipal-toronto-one-address-repository/) | Address search, geocoding tickets and live items |
| [Water Hydrants](https://open.toronto.ca/dataset/water-hydrants/), [Former Municipality Boundaries](https://open.toronto.ca/dataset/former-municipality-boundaries/), [CaféTO](https://open.toronto.ca/dataset/cafeto-curb-lane-parklet-cafe-locations/) | Point rules, by-law name suffixes, seasonal curb cafés |
| [Road Restrictions](https://open.toronto.ca/dataset/road-restrictions/), [Festivals & Events](https://open.toronto.ca/dataset/festivals-events/), [Utility Cut Permits](https://open.toronto.ca/dataset/utility-cut-permits/) | Live overlays every 15 minutes |
| [Green P (Toronto Parking Authority)](https://parking.greenp.com/find-parking/) website, fetched at most daily | Green P car parks with current rates (only derived fields are published) |
| [Green P Parking](https://open.toronto.ca/dataset/green-p-parking/) (2019, not refreshed by the City) | Off-street: Green P car parks, rate cards, capacity, height limits |
| [OpenStreetMap](https://www.openstreetmap.org/copyright) parking lots (ODbL) | Off-street: lots, outlines, entrances, access, fees, hours where tagged |
| Basemap: [OpenFreeMap](https://openfreemap.org) (OpenMapTiles, © OpenStreetMap contributors) | Background map |

## Run it

Needs [uv](https://docs.astral.sh/uv/), about 3 GB of disk space and about 5 minutes.

```bash
make setup      # Python 3.11 venv + dependencies
make all        # download → rules → paid → compile → tiles → qa → test
make live       # optional: today's closures/events/roadwork
make web        # http://localhost:8000
```

## Deploy (GitHub Pages)

1. Create a public GitHub repo and push this folder. The `web/data` folder (about 80 MB of tiles and search index) is committed, so Pages can serve it.
2. In the repo, go to **Settings → Pages → Source: GitHub Actions**. Every push to `web/` runs `.github/workflows/deploy.yml`.
3. Set `live_base` in `config.yaml` to `https://raw.githubusercontent.com/<owner>/<repo>/live/`, then run `make tiles` and push. `live.yml` refreshes closures, events and roadwork every 15 minutes on an orphan `live` branch.
4. `rebuild.yml` rebuilds all rules every Monday and redeploys.

## Limitations

- The app shows what the **by-laws** say. Physical signs can be missing, wrong or temporary (events, film shoots, construction). **Always obey posted signs.**
- About 12% of by-law rules couldn't be placed on the map. Most are described relative to laneways ("the lane first north of …") or to streets missing from the centreline. They're listed in [docs/data_notes.md](docs/data_notes.md). Curbs near them may wrongly show the 3-hour default.
- Paid parking reflects By-law 253-2026 (March 2026). Later rate or hours changes and Schedule III meters aren't included.
- Permit hours are estimates: the common 12:01–7:00 a.m. period plus hours with heavy "no permit" ticketing. Chapter 925 Schedule A (street-by-street permit hours) isn't published in a machine-readable form.
- Driveways (60 cm), private and customer-only lots, enforcement discretion and snow-route bans aren't modelled. Ticket-based layers show past enforcement, not rules.
- "Free" doesn't mean "available": there's no open real-time occupancy data for on-street parking.
- Green P current rates: estimates only. Rolling "any N hours" maximums, event and changing rates are shown as posted but not estimated, and a $0.00 half-hour rate is never read as free. A blocked fetch keeps the last good copy.
- Off-street: where current Green P rates are missing, Green P rates are from 2019 and likely lower than today's; most other lots have no published price or hours; customer lots are for customers only. Prices and availability can change: always check on-site signs and payment machines.

## Licences

Code: MIT (see `LICENSE`). Data: contains information licensed under the [Open Government Licence – Toronto](https://open.toronto.ca/open-data-license/). Basemap © OpenFreeMap, © OpenMapTiles, © OpenStreetMap contributors (ODbL). The CurbLR export (`web/data/export/toronto-curblr.json.gz`) is derived from City data under the same open licence. It is not an official City product. The off-street export (`web/data/export/toronto-offstreet.geojson`) contains OpenStreetMap data and is available under the ODbL.
