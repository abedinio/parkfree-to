# QA: model vs. 2024-25 sign-based parking tickets

Built 2026-12-03 10:08. Random sample of 200,000 sign-based tickets (codes 5 PARK-SIGNED HWY-PROHIBIT DY/TM, 9 STOP-SIGNED HWY-PROHIBIT TM/DY, 403 STOP-SIGNED HIGHWAY-RUSH HOUR, 8 STAND VEH.-PROHIBIT TIME/DAY), address-style locations only.

- Tickets placed on a modelled curb: **46,412** (no curb found: 11)
- **Block-level conflict rate (model says FREE on both sides within 10 m of the ticket address): 7.6%**
- Strict same-side conflict rate (side from the address, flipped for OPP): 17.9%

Why block level: ticket addresses don't pin down the curb side. Our address-to-side mapping agrees with the City's own CENTRELINE_SIDE for 99.98% of address points, yet tickets marked OPP (opposite) are as likely to match the address side as the opposite side, so the side recorded on tickets is not reliable.

State the model gives at ticket time:

| state | tickets | share |
|---|---|---|
| NO_PARKING | 16,479 | 35.5% |
| NO_STOPPING | 11,736 | 25.3% |
| PAID | 5,725 | 12.3% |
| UNUSABLE | 4,316 | 9.3% |
| FREE | 3,509 | 7.6% |
| NO_STANDING | 2,686 | 5.8% |
| PERMIT | 1,191 | 2.6% |
| UNKNOWN | 386 | 0.8% |
| RESERVED | 329 | 0.7% |
| PERMIT_POSSIBLE | 55 | 0.1% |

## By infraction code

| code | description | tickets | conflict rate |
|---|---|---|---|
| 403 | STOP-SIGNED HIGHWAY-RUSH HOUR | 6,253 | 8.2% |
| 5 | PARK-SIGNED HWY-PROHIBIT DY/TM | 23,733 | 9.1% |
| 8 | STAND VEH.-PROHIBIT TIME/DAY | 5,160 | 5.3% |
| 9 | STOP-SIGNED HWY-PROHIBIT TM/DY | 11,266 | 5.0% |

## By ward

| ward | tickets | conflict rate |
|---|---|---|
| Spadina-Fort York | 8,749 | 6.5% |
| University-Rosedale | 7,841 | 3.8% |
| Toronto Centre | 6,379 | 8.2% |
| Toronto-St. Paul's | 3,840 | 4.2% |
| Davenport | 3,403 | 12.2% |
| Toronto-Danforth | 2,866 | 8.5% |
| Beaches-East York | 1,686 | 8.8% |
| Willowdale | 1,679 | 3.3% |
| Parkdale-High Park | 1,604 | 7.4% |
| Eglinton-Lawrence | 1,509 | 9.0% |
| Etobicoke-Lakeshore | 1,374 | 11.2% |
| Don Valley West | 1,261 | 5.4% |
| York South-Weston | 1,060 | 9.1% |
| Etobicoke North | 549 | 13.5% |
| York Centre | 390 | 11.3% |
| Scarborough Southwest | 337 | 13.6% |
| Humber River-Black Creek | 334 | 11.7% |
| Don Valley North | 303 | 14.5% |
| Scarborough-Agincourt | 238 | 21.0% |
| Etobicoke Centre | 228 | 43.9% |
| Scarborough Centre | 213 | 9.9% |
| Scarborough North | 161 | 13.0% |
| Scarborough-Guildwood | 147 | 17.7% |
| Don Valley East | 134 | 28.4% |
| Scarborough-Rouge Park | 127 | 12.6% |

## Reading the numbers

Conflicts are tickets for a signed prohibition where the model found no by-law rule in force. Causes: rules the locator could not place (see data_notes.md), rules repealed or changed since the ticket, address points far from the actual curb (corner lots), temporary signs, and signs that differ from the by-law. A sample of conflicts is published as a debug layer (`?debug=1`); they are candidates for sign/by-law mismatches.
