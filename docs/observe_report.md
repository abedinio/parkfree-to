# Curb observation check (pilot)

Generated 2026-12-04 by `make observe`. Nothing here changes the map: every row is a suggestion for a person
to review in `docs/observe_review.csv` or the local review page (`tools/observe_review/`, never deployed). Accepted
rows go to `curated/curb_overrides.csv`.

Street-level photos: [Mapillary](https://www.mapillary.com), CC BY-SA 4.0, by the contributors named in the review
CSV (`creators`). Images are linked, not copied.

## Method

1. **Photos.** Mapillary images captured since 2022 in each area, quality score >= 0.3
   (Mapillary's own blur/darkness score), at most 20 images per curb side per month,
   spread across drives. All captures in the pilot are daytime.
2. **What is in each photo.** Mapillary's own detections (segmentation outlines) only: vehicles, curb, sidewalk,
   parking surface, bike-lane markings, construction. No local detector was run. No plates, faces or vehicle
   identities are read or stored; vehicles are matched between consecutive frames of one drive in memory only.
3. **Where.** Each vehicle's box gives a bearing and a ground distance (camera height 2.5 m, calibrated
   on City fire hydrants; perspective cameras x2.3). The ground point snaps to the nearest
   curb piece within 14 m and to its side of the street.
4. **Parked score (0-1).** Weighted reasons: curb/sidewalk pixels beside the wheels (0.35),
   seen side-on (0.2), still in the same place 4.0+ m of camera
   travel later (0.35), away from an intersection (0.1).
   Parked if >= 0.6. Buses, streetcars and emergency vehicles are ignored; trucks and vans count separately.
5. **App state at capture.** `pipeline/engine.py` at the capture time in America/Toronto local time (DST and
   holidays handled). Never the current time.
6. **Flags** (a curb piece needs >= 3 photos on >= 2 days unless noted):
   - FREE_BUT_NEVER_PARKED: app says free in most photos, no parked car in any, lane used for traffic, bikes or works.
   - PROHIBITED_BUT_OFTEN_PARKED: app says no stopping/standing/parking in most photos, parked car in >= 50% of them on >= 2 days.
   - PAID_NO_METER: app says paid, no Mapillary-mapped meter or parking sign within 50 m.
   - BIKE_OR_BUS_LANE: bike-lane markings in >= 2 photos where the app says free or paid.
   - NO_RULE_FALLBACK: no by-law rule (default 3 h, Unknown, or Not in City by-laws) and >= 3 photos.
7. **Rank.** photos x days x agreement (share of photos supporting the flag), ties broken by ticket hotspots.

## Counts

| area | control | images | curb pieces seen | with >= 3 photos | vehicles snapped | parked (score >= 0.6) | FREE_BUT_NEVER_PARKED | PROHIBITED_BUT_OFTEN_PARKED | PAID_NO_METER | BIKE_OR_BUS_LANE | NO_RULE_FALLBACK |
|---|---|---|---|---|---|---|---|---|---|---|---|
| map1_uoft | False | 1717 | 385 | 355 | 3410 | 1369 | 0 | 2 | 4 | 1 | 27 |
| map2_waterfront | False | 5684 | 2324 | 1928 | 8266 | 2847 | 7 | 6 | 8 | 14 | 77 |
| control_little_italy | True | 841 | 462 | 423 | 2664 | 1053 | 0 | 2 | 3 | 3 | 0 |

## False-alarm check (control area)

Little Italy (College St, Bathurst to Ossington) has dense, well-mapped by-law rules and lots of photos, so a flag
there is more likely a false alarm than a real error. Share of curb pieces with >= 3 photos that
got each flag:

| flag | pilot areas | control (Little Italy) |
|---|---|---|
| FREE_BUT_NEVER_PARKED | 7/2283 (0.3%) | 0/423 (0.0%) |
| PROHIBITED_BUT_OFTEN_PARKED | 8/2283 (0.4%) | 2/423 (0.5%) |
| PAID_NO_METER | 10/2283 (0.4%) | 3/423 (0.7%) |
| BIKE_OR_BUS_LANE | 15/2283 (0.7%) | 3/423 (0.7%) |
| NO_RULE_FALLBACK | 104/2283 (4.6%) | 0/423 (0.0%) |

## Top 50

| rank | flag | area | street | side | cross_from | cross_to | score | image_1 |
|---|---|---|---|---|---|---|---|---|
| 1 | NO_RULE_FALLBACK | map1_uoft | Queen's Park Crescent West | L | Wellesley St W | Queens Pr S Wellesley Ramp | 342.0 | https://www.mapillary.com/app/?pKey=3770140546474929 |
| 2 | NO_RULE_FALLBACK | map1_uoft | Queen's Park Crescent West | R | Wellesley St W | Queens Pr S Wellesley Ramp | 342.0 | https://www.mapillary.com/app/?pKey=1343169130925893 |
| 3 | NO_RULE_FALLBACK | map1_uoft | Queen's Park Crescent West | R | Queens Pr S Wellesley Ramp |  | 336.0 | https://www.mapillary.com/app/?pKey=1636640784539044 |
| 4 | NO_RULE_FALLBACK | map1_uoft | Queen's Park Crescent West | L | Hoskin Ave | Queen's Park | 252.0 | https://www.mapillary.com/app/?pKey=1158800083471641 |
| 5 | NO_RULE_FALLBACK | map1_uoft | Queen's Park Crescent West | R | Hoskin Ave | Queen's Park | 252.0 | https://www.mapillary.com/app/?pKey=1158800083471641 |
| 6 | NO_RULE_FALLBACK | map1_uoft | Queen's Park Crescent West | L | Queens Pr S Wellesley Ramp |  | 234.0 | https://www.mapillary.com/app/?pKey=1132084312946182 |
| 7 | PROHIBITED_BUT_OFTEN_PARKED | map1_uoft | College Street | R | Queen's Park / University Ave | McCaul St | 192.0 | https://www.mapillary.com/app/?pKey=1105683772350773 |
| 8 | NO_RULE_FALLBACK | map1_uoft | Queen's Park Crescent West | L | Queens Pr S Wellesley Ramp |  | 186.0 | https://www.mapillary.com/app/?pKey=891640920628325 |
| 9 | NO_RULE_FALLBACK | map1_uoft | Queen's Park Crescent West | L |  | Hoskin Ave | 186.0 | https://www.mapillary.com/app/?pKey=2120602608746114 |
| 10 | NO_RULE_FALLBACK | map1_uoft | Queen's Park Crescent West | R |  | Hoskin Ave | 186.0 | https://www.mapillary.com/app/?pKey=4904243419716351 |
| 11 | PROHIBITED_BUT_OFTEN_PARKED | map1_uoft | Hoskin Avenue | L | Devonshire Pl | Harbord St / St George St | 128.0 | https://www.mapillary.com/app/?pKey=1387542952780747 |
| 12 | NO_RULE_FALLBACK | map1_uoft | Queen's Park Crescent West | L |  | Wellesley Queens Pr S Ramp | 114.0 | https://www.mapillary.com/app/?pKey=1162066173162645 |
| 13 | NO_RULE_FALLBACK | map1_uoft | Wellesley Street West | R | Bay St | Queen's Park Cres E | 96.0 | https://www.mapillary.com/app/?pKey=1289620546256395 |
| 14 | NO_RULE_FALLBACK | map1_uoft | Queen's Park Crescent West | L | Wellesley Queens Pr S Ramp | Wellesley St W | 87.0 | https://www.mapillary.com/app/?pKey=1114790157810626 |
| 15 | NO_RULE_FALLBACK | map1_uoft | Queen's Park Crescent West | R | Wellesley Queens Pr S Ramp | Wellesley St W | 87.0 | https://www.mapillary.com/app/?pKey=1521625443109904 |
| 16 | NO_RULE_FALLBACK | map1_uoft | Queen's Park Crescent West | L |  |  | 84.0 | https://www.mapillary.com/app/?pKey=1797911868098835 |
| 17 | NO_RULE_FALLBACK | map1_uoft | Queen's Park Crescent West | R |  |  | 84.0 | https://www.mapillary.com/app/?pKey=41055961167336099 |
| 18 | NO_RULE_FALLBACK | map1_uoft | Hoskin Avenue | L |  | Tower Rd | 72.0 | https://www.mapillary.com/app/?pKey=629887046877010 |
| 19 | NO_RULE_FALLBACK | map1_uoft | Queen's Park Crescent West | R |  | Wellesley Queens Pr S Ramp | 69.0 | https://www.mapillary.com/app/?pKey=1151276600205485 |
| 20 | NO_RULE_FALLBACK | map1_uoft | Queen's Park Crescent West | L | Queen's Park |  | 66.0 | https://www.mapillary.com/app/?pKey=1522120289742502 |
| 21 | NO_RULE_FALLBACK | map1_uoft | Queen's Park Crescent West | R | Queen's Park |  | 66.0 | https://www.mapillary.com/app/?pKey=1420470387816466 |
| 22 | NO_RULE_FALLBACK | map1_uoft | Queen's Park | L | Queen's Park Cres W | Queen's Park Cres E | 64.0 | https://www.mapillary.com/app/?pKey=971813758876056 |
| 23 | NO_RULE_FALLBACK | map1_uoft | Queen's Park | R | Queen's Park Cres W | Queen's Park Cres E | 64.0 | https://www.mapillary.com/app/?pKey=1032007368454654 |
| 24 | NO_RULE_FALLBACK | map2_waterfront | King Street West | R | Emily St | Simcoe St | 64.0 | https://www.mapillary.com/app/?pKey=3743565669280325 |
| 25 | NO_RULE_FALLBACK | map1_uoft | Queen's Park Crescent West | R |  | Wellesley Queens Pr S Ramp | 63.0 | https://www.mapillary.com/app/?pKey=2227951651059813 |
| 26 | NO_RULE_FALLBACK | map1_uoft | Hoskin Avenue | L | Tower Rd | Devonshire Pl | 60.0 | https://www.mapillary.com/app/?pKey=2017586482338953 |
| 27 | NO_RULE_FALLBACK | map2_waterfront | Iceboat Terrace | L | Capreol Crt | Dan Leckie Way / Queens Wharf Rd | 50.0 | https://www.mapillary.com/app/?pKey=1103361038780928 |
| 28 | NO_RULE_FALLBACK | map2_waterfront | Iceboat Terrace | R | Capreol Crt | Dan Leckie Way / Queens Wharf Rd | 50.0 | https://www.mapillary.com/app/?pKey=1749489386333904 |
| 29 | PAID_NO_METER | control_little_italy | Harbord Street | R | Joe Pantalone Lane |  | 50.0 | https://www.mapillary.com/app/?pKey=1427878342678318 |
| 30 | FREE_BUT_NEVER_PARKED | map2_waterfront | Tecumseth Street | L | Tecumseth Pl | King St W | 48.0 | https://www.mapillary.com/app/?pKey=812925431425687 |
| 31 | FREE_BUT_NEVER_PARKED | map2_waterfront | Tecumseth Street | R | Tecumseth Pl | King St W | 48.0 | https://www.mapillary.com/app/?pKey=812925431425687 |
| 32 | NO_RULE_FALLBACK | map2_waterfront | Remembrance Drive | L |  |  | 46.0 | https://www.mapillary.com/app/?pKey=1080073417029569 |
| 33 | NO_RULE_FALLBACK | map2_waterfront | Remembrance Drive | R |  |  | 46.0 | https://www.mapillary.com/app/?pKey=1246494666698067 |
| 34 | NO_RULE_FALLBACK | map1_uoft | Tower Road | L | Hoskin Ave |  | 40.0 | https://www.mapillary.com/app/?pKey=807406595449861 |
| 35 | NO_RULE_FALLBACK | map1_uoft | Tower Road | R | Hoskin Ave |  | 40.0 | https://www.mapillary.com/app/?pKey=807406595449861 |
| 36 | PAID_NO_METER | map1_uoft | St George Street | L | Ursula Franklin St |  | 40.0 | https://www.mapillary.com/app/?pKey=821229540639396 |
| 37 | NO_RULE_FALLBACK | map2_waterfront | University Avenue | L | Front St W |  | 39.0 | https://www.mapillary.com/app/?pKey=729008090156964 |
| 38 | NO_RULE_FALLBACK | map2_waterfront | University Avenue | R | Front St W |  | 39.0 | https://www.mapillary.com/app/?pKey=729008090156964 |
| 39 | NO_RULE_FALLBACK | map2_waterfront | University Avenue | L | Front St W / York St |  | 38.0 | https://www.mapillary.com/app/?pKey=1281861117024524 |
| 40 | NO_RULE_FALLBACK | map2_waterfront | University Avenue | R | Front St W / York St |  | 38.0 | https://www.mapillary.com/app/?pKey=811227801282909 |
| 41 | BIKE_OR_BUS_LANE | map2_waterfront | Portland Street | L | Wellington St W | Ln N Wellington E Portland | 36.0 | https://www.mapillary.com/app/?pKey=1912891206235234 |
| 42 | PROHIBITED_BUT_OFTEN_PARKED | map2_waterfront | Blue Jays Way | L | Ln S King W Blue Jays Way | King St W / Peter St | 36.0 | https://www.mapillary.com/app/?pKey=1508971156783293 |
| 43 | BIKE_OR_BUS_LANE | map2_waterfront | Portland Street | L | Niagara St |  | 36.0 | https://www.mapillary.com/app/?pKey=759970750199801 |
| 44 | FREE_BUT_NEVER_PARKED | map2_waterfront | Bathurst Street | L | Portugal Sq | Richmond St W | 33.0 | https://www.mapillary.com/app/?pKey=1469358534310810 |
| 45 | PROHIBITED_BUT_OFTEN_PARKED | map2_waterfront | Tecumseth Street | R | Michener Crt / Whitaker Ave | Adelaide St W | 33.0 | https://www.mapillary.com/app/?pKey=1348596756648707 |
| 46 | NO_RULE_FALLBACK | map2_waterfront | Dockside Drive | R | Knapp Lane |  | 32.0 | https://www.mapillary.com/app/?pKey=725368056861693 |
| 47 | BIKE_OR_BUS_LANE | map2_waterfront | Portland Street | L | Ln S King E Portland / Ln S King W Portland | King St W | 30.0 | https://www.mapillary.com/app/?pKey=1488134955664950 |
| 48 | BIKE_OR_BUS_LANE | control_little_italy | College Street | R | Crawford St | Shaw St | 30.0 | https://www.mapillary.com/app/?pKey=1844154356169359 |
| 49 | BIKE_OR_BUS_LANE | map2_waterfront | Portland Street | L | Stewart St | Ln S King E Portland / Ln S King W Portland | 24.0 | https://www.mapillary.com/app/?pKey=769363259247980 |
| 50 | FREE_BUT_NEVER_PARKED | map2_waterfront | Dan Leckie Way | L | Fort York Blvd | Iceboat Ter / Queens Wharf Rd | 24.0 | https://www.mapillary.com/app/?pKey=1387807043540614 |
