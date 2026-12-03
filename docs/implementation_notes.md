# Implementation notes: where the build differs from the spec, and why

| Spec | Built | Why |
|---|---|---|
| 672-bin week grid, run-length encoded | Date-aware `when` objects evaluated in the browser (`web/engine.js`) and in Python (`pipeline/engine.py`) | Alternate-side parking (1st–15th / 16th–end of month, Apr–Nov), odd/even-month rules, date-ranged rules and holidays can't be expressed in a weekly grid. The CurbLR export carries the same information. |
| PMTiles via tippecanoe | Static JSON tiles at z14 (`web/data/tiles/14/x/y.json`) with the rules each tile references | No tippecanoe or Homebrew on the build machine. Static JSON needs no server, gzips well on GitHub Pages, and loads only the visible tiles (zoom ≥ 13). |
| D2 Chapter 910 consolidated PDF | By-law 253-2026, which **replaces Schedules I and V in full** (enacted 2026-03-26) | The consolidated 1184_910.pdf contains no schedules. Rows are rebuilt from word coordinates because the PDF table has no ruling lines. |
| D3 Chapter 925 Schedule A | Fallback: permit-area polygons + hours from code-29 tickets (low confidence) | The consolidated 1184_925.pdf contains no Schedule A. |
| North York winter rule on the whole former city | Only on the 2,628 street sections in Ch. 950 Schedule IV | § 950-400D(9) applies the ban "on the highways set out in Schedule IV". |
| Template 950_44 possibly paid parking | It's Schedule 44, EV charging station parking: modelled as reserved | VERIFY step from the spec. |
| Validation: Richmond St W bus loading zone | Repealed in 2015 (By-law 817-2015); the test uses a bus loading zone currently in force | VERIFY step from the spec. |
| Ticket QA "conflict rate" by curb side | Main metric at block level (both sides within 10 m), strict side as secondary | Our address→side mapping agrees with the City's CENTRELINE_SIDE for 99.98% of address points, but tickets marked OPP match the opposite side only 50% of the time. Ticket sides aren't reliable. |
| Railway crossings: VERIFY source | Intersection File points with elevation feature "Railway" at single-level intersections (138) | |
| Snow routes, Mapillary, OSM free lots, enforcement-risk layer | Not built (stretch) | `snow_emergency_declared` in `config.yaml` shows a banner. |

## Unit and naming checks

- By-law name suffixes found in the data: `(TO)`, `(NY)`, `(SC)`, `(ET)`, `(YK)`, `(EY)`. Other parentheticals (`(north roadway)`, `(east/west branch)`) are stripped.
- Street jogs (a street offset across an intersection, e.g. Lanark Ave at Oakwood Ave) are bridged with virtual links of up to 45 m so "between X and Y" works across them.
- Intersection buffer: 9 m from the cross street's curb, modelled as 9 m + 5 m (assumed half-width) from the centreline node, at nodes where 3 or more road segments meet.
