# GTHA ticket check

Built 2026-12-06 12:24 by `python -m pipeline.gtha.validate`. Tickets are placed by address on ORN house-number ranges (side from odd/even numbers). A ticket for parking where a sign prohibits it means the curb was not free then; **permissive error** = share of those tickets on curbs the map shows as Free or Paid at the ticket's date and time (Toronto: 4.1%). Overnight tickets (2-6 a.m. ban) should fall on curbs the map shows as No Parking.

## Mississauga (2025)

**Signed-prohibition tickets:** 18,743 tickets, 14,579 placed by address (78%).
Permissive error: **56.4%** (8,227 of 14,579 shown as Free or Paid).

| map state | tickets | share |
|---|---:|---:|
| FREE | 8,225 | 56.4% |
| NO_PARKING | 6,005 | 41.2% |
| NO_STOPPING | 201 | 1.4% |
| NOT_CITY | 83 | 0.6% |
| UNKNOWN | 34 | 0.2% |
| (no curb: median, private or outside) | 25 | 0.2% |
| PERMIT | 4 | 0.0% |
| PAID | 2 | 0.0% |

**Overnight-ban tickets:** 46,443 tickets, 41,575 placed by address (90%).
Shown as No Parking / Stopping: **99.9%**.

| map state | tickets | share |
|---|---:|---:|
| NO_PARKING | 41,465 | 99.7% |
| NO_STOPPING | 70 | 0.2% |
| NOT_CITY | 31 | 0.1% |
| FREE | 9 | 0.0% |

## Brampton (Aug 2017 - Jul 2018)

**Signed-prohibition tickets:** 1,555 tickets, 1,356 placed by address (87%).
Permissive error: **52.4%** (711 of 1,356 shown as Free or Paid).

| map state | tickets | share |
|---|---:|---:|
| FREE | 711 | 52.4% |
| NO_PARKING | 558 | 41.2% |
| NO_STOPPING | 66 | 4.9% |
| UNKNOWN | 21 | 1.5% |

**Overnight-ban tickets:** 20,662 tickets, 1,571 placed by address (8%).
Shown as No Parking / Stopping: **99.5%**.

| map state | tickets | share |
|---|---:|---:|
| NO_PARKING | 1,560 | 99.3% |
| NOT_CITY | 5 | 0.3% |
| NO_STOPPING | 3 | 0.2% |
| FREE | 3 | 0.2% |

## Why the permissive error is high (diagnosis 2026-12-06, Mississauga prohibited-area tickets on Free curbs)

| cause | share |
|---|---:|
| street has no rule in Schedules 3/4 (other signs, private or condo roads, offences not from the schedules) | 34% |
| rule on the same street 50-300 m away (placement or address interpolation) | 24% |
| the other side is prohibited at that time (address side vs ticket side) | 15% |
| rule on the same street within 50 m (house-number interpolation is coarse) | 13% |
| street only in schedule rows the locator could not place | 9% |
| rule on the same street more than 300 m away | 4% |

Unlike Toronto (exact address points), GTHA tickets are placed by interpolating ORN house-number ranges, so part of the error is in the check itself, but a large part is real: unplaced or misplaced schedule rows and prohibitions that are signed but not in the schedules. Treat GTHA 'Free' curbs with more caution than Toronto's.

Brampton's open ticket data ends in July 2018, so its check compares 2017-18 tickets with today's by-law schedules; streets re-signed since then count as errors either way.
