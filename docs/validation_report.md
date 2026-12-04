# Ticket validation report

Built 2026-12-04T13:41 by `make validate` (`python -m pipeline.validation`). Tickets 2023, 2024, 2025; curb rules as compiled today. Replaces the old QA report (`docs/qa_report.md`). Figures in brackets are 95% cluster-bootstrap confidence intervals (1,000 resamples, clustered by centreline segment).

## Headline

**Primary metric: permissive-error rate for signed prohibition tickets, curb-day weighted, 2025Q3 and 2025Q4: 4.4% (3.8%–5.1%).** That is the share of tickets for a signed no stopping / standing / parking or reserved-zone offence that land where the model says parking is free on both sides of the street, with no near miss in time or position.

Control: real agreement is 1.03× the time-permuted agreement (CI 1.03–1.04), and 1.18× a random curb in the same ward (CI 1.15–1.21).

| family | tickets evaluated | permissive error (tickets) | permissive error (curb-days) | permissive error (curb-days, 2025Q3 + 2025Q4) | disagreement (tickets) | disagreement (curb-days) |
|---|---|---|---|---|---|---|
| Signed prohibition | 1,905,153 | 5.2% (4.6%–5.9%) | 5.2% (4.8%–5.8%) | 4.4% (3.8%–5.1%) | 21.5% (19.6%–23.4%) | 22.7% (21.1%–24.1%) |
| Paid | 954,023 | 1.5% (1.0%–2.0%) | 1.5% (1.1%–2.0%) | 1.1% (0.7%–1.6%) | 16.9% (14.4%–19.5%) | 16.2% (14.2%–18.2%) |
| Permit | 908,651 | 4.1% (3.2%–5.1%) | 4.0% (3.4%–4.9%) | 3.8% (3.2%–4.6%) | 21.9% (19.9%–24.3%) | 21.3% (19.7%–23.1%) |
| Time limit | 508,429 | 0.0% (0.0%–0.0%) | 0.0% (0.0%–0.0%) | 0.0% (0.0%–0.0%) | 7.6% (6.6%–8.6%) | 6.8% (6.0%–7.7%) |
| Hydrant | 87,517 | 1.9% (1.4%–2.7%) | 1.9% (1.4%–2.6%) | 1.9% (1.2%–2.8%) | 33.7% (29.8%–37.7%) | 32.8% (29.5%–36.1%) |
| All in-scope | 4,363,773 | 3.5% (3.1%–3.9%) | 3.6% (3.3%–4.0%) | 3.1% (2.7%–3.5%) | 19.2% (18.2%–20.3%) | 19.8% (18.9%–20.7%) |

Exact type, among agreeing signed-prohibition tickets (the model's state is the one the infraction names, e.g. NO_STOPPING for a no-stopping ticket): 79.7% (77.7%–81.4%) of tickets, 80.3% (79.0%–81.5%) of curb-days. Exact or stricter (a no-parking ticket on a no-stopping curb): 90.9% (89.7%–92.0%).

Definitions: *permissive error* = MISSING_RULE / evaluated. *Disagreement* = 1 − (AGREE + AGREE_OTHER_SIDE) / evaluated. *Curb-day weighting* gives one vote to each curb piece × day (× family), so a heavily patrolled block counts once a day however many tickets it gets.

## Outcomes by family

Each ticket gets one outcome; the first that applies wins. Tolerance 15 m.

| family | tickets | AGREE | AGREE_OTHER_SIDE | NEAR_MISS_TIME | NEAR_MISS_POSITION | TYPE_MISMATCH | MODEL_UNKNOWN | MISSING_RULE | NO_CURB |
|---|---|---|---|---|---|---|---|---|---|
| Signed prohibition | 1,906,423 | 63.0% | 15.4% | 1.0% | 2.1% | 12.9% | 0.2% | 5.2% | 0.1% |
| Paid | 955,084 | 78.6% | 4.5% | 1.0% | 2.1% | 12.2% | 0.1% | 1.5% | 0.1% |
| Permit | 908,856 | 74.9% | 3.1% | 0.5% | 0.3% | 16.9% | 0.0% | 4.1% | 0.0% |
| Time limit | 508,568 | 89.0% | 3.4% | 0.8% | 0.6% | 6.2% | 0.0% | 0.0% | 0.0% |
| Hydrant | 87,550 | 63.5% | 2.8% | 0.0% | 16.4% | 15.4% | 0.0% | 1.9% | 0.0% |

Model state behind TYPE_MISMATCH (the most restrictive state on the ticket's side within tolerance):

| family | TYPE_MISMATCH tickets | model state |
|---|---|---|
| Signed prohibition | 246,164 | UNUSABLE/intersection 42%, PAID 21%, FREE 16%, UNUSABLE/hydrant 15%, PERMIT 5%, UNKNOWN 1% |
| Paid | 116,192 | NO_PARKING 33%, NO_STOPPING 23%, FREE 17%, UNUSABLE/intersection 16%, UNUSABLE/hydrant 5%, NO_STANDING 4% |
| Permit | 153,909 | FREE 48%, UNUSABLE/intersection 16%, NO_PARKING 14%, UNUSABLE/hydrant 10%, PAID 4%, UNKNOWN 4% |
| Time limit | 31,447 | NO_PARKING 29%, PERMIT 26%, UNUSABLE/intersection 15%, NO_STOPPING 11%, PERMIT_POSSIBLE 9%, UNUSABLE/hydrant 7% |
| Hydrant | 13,456 | PAID 36%, UNUSABLE/intersection 20%, FREE 14%, NO_STOPPING 12%, NO_PARKING 10%, NO_STANDING 5% |

For signed prohibitions, `UNUSABLE/...` mismatches are *protective*: the app still said not to park there (hydrant or intersection buffer), just for another reason. `PAID`, `PERMIT` and `FREE`-side mismatches would have told the driver they could park. Both counted as TYPE_MISMATCH, as agreed at checkpoint A.

## Controls: does agreement measure the model?

20 permutations each, on the same random sample of 300,000 evaluated tickets.

- **Time:** dates and times shuffled among tickets with the same code in the same ward.
- **Location:** geocoded positions shuffled among tickets with the same code in the same ward.
- **Random curb** (added): each ticket moved to a random point on a random curb in its ward.
- **Curb state changes that day** (added): the same, restricted to tickets whose curb piece changes state during the ticket's day (55% of the sample).

| tickets | control | real agreement | permuted agreement (mean ± sd) | lift (95% CI) | real permissive | permuted permissive | gap (pts) |
|---|---|---|---|---|---|---|---|
| signed_prohibition | time | 78.5% | 76.0% ± 0.05% | 1.032 (1.025–1.040) | 5.2% | 6.1% | +0.9 |
| signed_prohibition | location | 78.5% | 75.9% ± 0.06% | 1.034 (1.012–1.054) | 5.2% | 6.2% | +0.9 |
| signed_prohibition | random_curb | 78.5% | 66.6% ± 0.13% | 1.178 (1.147–1.207) | 5.2% | 12.0% | +6.8 |
| all_in_scope | time | 80.8% | 74.5% ± 0.03% | 1.084 (1.078–1.090) | 3.5% | 4.4% | +0.8 |
| all_in_scope | location | 80.8% | 74.3% ± 0.04% | 1.088 (1.075–1.100) | 3.5% | 4.4% | +0.9 |
| all_in_scope | random_curb | 80.8% | 49.4% ± 0.08% | 1.637 (1.609–1.667) | 3.5% | 9.9% | +6.4 |
| signed_prohibition (curb state changes that day) | time | 73.7% | 68.7% ± 0.07% | 1.073 (1.056–1.093) | 4.5% | 5.9% | +1.4 |
| signed_prohibition (curb state changes that day) | location | 73.7% | 75.3% ± 0.13% | 0.979 (0.948–1.008) | 4.5% | 5.6% | +1.1 |
| signed_prohibition (curb state changes that day) | random_curb | 73.7% | 68.1% ± 0.20% | 1.081 (1.039–1.120) | 4.5% | 11.2% | +6.7 |

**Stop rule from the plan: TRIPPED.** The plan asked to stop if the time control's lift CI overlaps 1 or the permuted permissive-error rate is within 3 points of the real one. 
The lift CI (1.025–1.040) stays above 1, but the permuted permissive error is only 0.9 points above the real one. In plain terms: on the curbs where tickets are written, the model is restricted at most times of day, so a ticket moved to another time on the same curb still usually 'agrees'. The permissive-error rate therefore mostly tests *where* the model has restrictions (the random-curb control shows it does much better than chance there), and says little about whether its time windows are right. Read the headline as a placement check. Timing is better judged from NEAR_MISS_TIME, the time-varying subset and the hotspot review.

## Old-method check

The old QA (codes 5, 9, 403, 8; NR/AT/OPP addresses matched as exact strings; ±10 m; any non-FREE state on either side counts) run through the new evaluator on all 974,332 matching 2024–25 tickets gives **7.1%** block level and 17.0% strict side, against 7.6% and 17.9% in the old report: reproduced within ±1 point. The old figure came from a 200,000-ticket sample.

Why the headline differs from 7.6%:
- The old 7.6% is a block-level 'FREE on both sides' rate, so it compares with the new *permissive-error* rate, not with disagreement. Disagreement is much higher (about 23%) because PAID, PERMIT, UNUSABLE and UNKNOWN no longer count as agreement for signed prohibitions; they are TYPE_MISMATCH or MODEL_UNKNOWN.
- Near misses in time (±60 min, other weekdays) and position (+30 m) are taken out of the error and reported on their own.
- Tolerance is 15 m (config) instead of 10 m; the tolerance curve shows the effect.
- Coverage: side-of-street and offset forms (about 9% of tickets, with a higher error rate), fuzzy street names and nearest-number matching; all in-scope codes, not four; 2023 tickets as well.

## Geocoding

4,366,481 of 4,454,033 in-scope tickets geocoded (**98.0%**; target 60%).

| form as written | tickets | geocoded | rate |
|---|---|---|---|
| address | 4,037,288 | 3,987,064 | 98.8% |
| side_offset | 406,813 | 377,800 | 92.9% |
| rear_of_address | 4,995 | 0 | 0.0% |
| offset_first | 2,125 | 0 | 0.0% |
| side_address | 1,089 | 1,063 | 97.6% |
| intersection | 609 | 236 | 38.8% |
| offset | 585 | 318 | 54.4% |
| other | 479 | 0 | 0.0% |
| side_other | 50 | 0 | 0.0% |

Failure reasons:

| reason | tickets | examples |
|---|---|---|
| number_not_found | 39,151 | `OPP / 350 WELLINGTON ST E /  / `; `NR / 435 BERKELEY ST /  / `; `NR / 925 PRINCE ARTHUR AVE /  / ` |
| no_intersection | 12,408 | `W/S / ST LAWRENCE AVE / N/O / EASTERN AVE`; `E/S / MAXWELL AVE / N/O / SHEPPARD AVE W`; `E/S / PARKSIDE DR / S/O / BLOOR ST E` |
| offset_direction | 9,545 | `N/S / DUNDAS ST E / W/O / YONGE ST`; `S/S / ALEXANDER ST / W/O / YONGE ST`; `S/S / PRUE AVE / E/O / BATHURST ST` |
| no_addresses_on_street | 7,620 | `OPP / 480 GENESSEE AVE /  / `; `NR / 470 GENESSEE AVE /  / `; `NR / 2 HAYTER ST /  / ` |
| street_not_found | 6,666 | `NR / 29 B ST JOSEPH ST /  / `; `OPP / 4 RENFREW PL /  / `; `NR / 67 09 BOSTON AVE /  / ` |
| rear_of_address | 4,995 | `R/O / 555 CARLAW AVE /  / `; `R/O / 41 MYRTLE AVE /  / `; `R/O / 3014 BLOOR ST W /  / ` |
| ambiguous_intersection | 3,204 | `W/S / DAWES RD / S/O / DAWES RD`; `S/S / CHARRINGTON CRES / W/O / MARKAY ST`; `W/S / ROSELAWN AVE / N/O / ROSELAWN AVE` |
| offset_without_street | 2,125 | `W/O / VICTORIA ST / N/O / QUEEN ST E`; `E/O / VICTORIA ST / N/O / QUEEN ST E`; `S/O / SUMACH ST / E/O / SHUTER ST` |
| cross_street_not_found | 1,166 | `N/S / MCMAHON DR / E/O / WOODSY PARK LANE`; `N/S / COLBORNE ST / W/O / LEADER LANE`; `N/S / KING ST E / W/O / ASHBY PL` |
| bare_street | 325 | ` / QUEEN ST W / NEAR / DENSION AV`; ` / KIDRON VALLEY DR /  / `; `NEAR / ELDON AVE / JUST N/OF / DANFORTH` |
| unknown_location1 | 243 |  |
| side_without_reference | 70 |  |
| empty_location | 34 |  |

Self-checks:
- Address-derived side vs the City's `CENTRELINE_SIDE` on 524,471 address points: 99.99% agree.
- Tickets with an explicit side and an address (1,063): the stated side matches the address side 53.6% of the time.

- Recorded sides. Share of tickets agreeing on the stated side (address side, flipped for OPP; explicit for N/S, S/S...) and only on the other side:

| location1 | tickets | agree on stated side | agree only on the other side |
|---|---|---|---|
| NR | 3,224,608 | 72.6% | 8.6% |
| OPP | 757,948 | 71.0% | 9.3% |
| E/S | 97,872 | 70.2% | 10.4% |
| S/S | 96,284 | 64.7% | 9.5% |
| W/S | 91,637 | 70.4% | 9.4% |
| N/S | 90,604 | 70.0% | 9.6% |
| AT | 2,891 | 60.9% | 12.3% |
|  | 1,327 | 68.2% | 9.6% |

OPP tickets agree on the flipped side about as often as NR tickets agree on the address side, and every group has a similar 9-10% that agree only on the other side. Flipping OPP is therefore no worse than trusting the address side. This is not a clean test of side reliability, because many blocks are restricted on both sides; it does not support treating OPP as noise either.

## Tolerance curve

Agreement (either side) and permissive error by position tolerance:

| family | 5 m | 10 m | 15 m | 25 m | 40 m |
|---|---|---|---|---|---|
| Hydrant | 49.0% / 2.5% | 60.6% / 2.2% | 66.3% / 1.9% | 73.4% / 1.2% | 78.5% / 0.8% |
| Paid | 76.4% / 2.1% | 79.7% / 1.8% | 83.1% / 1.5% | 83.9% / 1.1% | 84.5% / 0.7% |
| Permit | 76.1% / 5.4% | 77.1% / 4.8% | 78.1% / 4.1% | 78.2% / 3.0% | 78.3% / 1.5% |
| Signed prohibition | 76.8% / 7.7% | 77.5% / 6.5% | 78.5% / 5.2% | 79.5% / 3.4% | 80.4% / 1.8% |
| Time limit | 89.6% / 0.0% | 91.0% / 0.0% | 92.4% / 0.0% | 92.5% / 0.0% | 92.7% / 0.0% |

If agreement kept rising with tolerance, the remaining disagreement would be position error rather than missing rules.

## Drift by quarter

The rules are today's snapshot. Rules repealed or changed since a ticket was written make older quarters look worse. Permissive error, curb-day weighted:

| family | 2023Q1 | 2023Q2 | 2023Q3 | 2023Q4 | 2024Q1 | 2024Q2 | 2024Q3 | 2024Q4 | 2025Q1 | 2025Q2 | 2025Q3 | 2025Q4 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Signed prohibition | 6.3% | 6.2% | 5.7% | 5.3% | 5.3% | 5.4% | 5.3% | 5.0% | 4.9% | 4.7% | 4.8% | 4.0% |
| Paid | 1.7% | 1.9% | 1.7% | 1.7% | 1.4% | 1.5% | 1.2% | 1.3% | 1.8% | 1.5% | 1.1% | 1.1% |
| Permit | 5.1% | 4.9% | 4.1% | 4.2% | 3.8% | 3.8% | 3.6% | 3.5% | 3.7% | 4.2% | 3.7% | 3.9% |
| Time limit | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| Hydrant | 2.1% | 2.1% | 2.3% | 2.0% | 2.1% | 1.7% | 1.9% | 1.6% | 2.0% | 1.4% | 1.9% | 1.9% |

## Permit holdout

Permit hours for ticket-derived streets rebuilt from 2023, 2024 code-29 tickets only (1,503 streets kept hours, 10 fell back to the default 12:01–7:00 a.m. window), then tested on 2025 code-29 tickets.

| hours from | tickets | agree | near miss: time | type mismatch | permissive error |
|---|---|---|---|---|---|
| shipped in sample | 268,379 | 77.3% | 0.4% | 17.8% | 3.9% |
| holdout | 268,379 | 75.2% | 0.5% | 19.7% | 4.0% |

**The shipped model uses 2024–25 tickets** for permit hours, so the shipped row is in-sample. The holdout measures the method (hours from past tickets predict next year's tickets), not the exact shipped hours.

## Breakdowns (ticket weighted)

### By infraction code

| code | tickets | agree | near miss: time | near miss: position | type mismatch | permissive error |
|---|---|---|---|---|---|---|
| 207 | 950,659 | 83.1% | 1.0% | 2.1% | 12.2% | 1.5% |
| 29 | 908,651 | 78.1% | 0.5% | 0.3% | 16.9% | 4.1% |
| 5 | 895,577 | 77.0% | 1.4% | 1.9% | 12.8% | 6.7% |
| 9 | 397,332 | 81.0% | 0.8% | 3.5% | 11.1% | 3.6% |
| 2 | 369,125 | 93.9% | 0.2% | 0.6% | 5.3% | 0.0% |
| 403 | 214,539 | 70.2% | 0.3% | 1.2% | 23.0% | 5.0% |
| 8 | 193,236 | 78.6% | 1.1% | 2.6% | 13.2% | 4.2% |
| 6 | 139,304 | 88.4% | 2.2% | 0.8% | 8.5% | 0.0% |
| 15 | 87,517 | 66.3% | 0.0% | 16.4% | 15.4% | 1.9% |
| 28 | 82,841 | 90.0% | 0.0% | 0.4% | 3.9% | 5.7% |
| 415 | 68,195 | 91.9% | 0.5% | 1.0% | 4.5% | 2.1% |
| 419 | 21,797 | 76.0% | 2.1% | 5.0% | 16.4% | 0.6% |
| 320 | 10,828 | 97.1% | 0.3% | 1.8% | 0.8% | 0.0% |
| 417 | 6,709 | 73.5% | 0.3% | 0.5% | 25.3% | 0.4% |
| 370 | 5,164 | 91.0% | 0.1% | 0.2% | 4.8% | 1.5% |
| 208 | 3,052 | 80.9% | 0.6% | 5.0% | 12.9% | 0.5% |
| 99 | 2,991 | 94.4% | 1.2% | 2.1% | 1.6% | 0.7% |
| 414 | 2,714 | 78.9% | 2.2% | 1.1% | 16.2% | 1.5% |
| 434 | 1,386 | 82.0% | 1.7% | 3.4% | 11.7% | 1.2% |
| 420 | 545 | 87.7% | 1.3% | 4.8% | 5.1% | 1.1% |
| 416 | 475 | 76.8% | 0.6% | 0.2% | 21.7% | 0.6% |
| 1 | 312 | 43.3% | 1.0% | 3.8% | 49.4% | 2.6% |
| 402 | 283 | 70.0% | 1.4% | 0.4% | 27.9% | 0.4% |
| 322 | 278 | 93.5% | 0.0% | 2.2% | 4.3% | 0.0% |
| 435 | 263 | 74.9% | 1.5% | 6.8% | 14.4% | 2.3% |

### By geocode form

| form | tickets | agree | near miss: time | near miss: position | type mismatch | permissive error |
|---|---|---|---|---|---|---|
| address | 3,986,822 | 81.0% | 0.9% | 1.7% | 13.0% | 3.4% |
| side_offset | 375,334 | 78.5% | 0.8% | 4.1% | 11.3% | 5.1% |
| side_address | 1,063 | 80.2% | 0.6% | 1.7% | 14.0% | 3.6% |
| offset | 318 | 81.1% | 1.9% | 1.3% | 12.3% | 3.1% |
| intersection | 236 | 80.1% | 0.0% | 5.9% | 13.1% | 0.8% |

### By location1 (how the ticket's side was written)

| l1 | tickets | agree | near miss: time | near miss: position | type mismatch | permissive error |
|---|---|---|---|---|---|---|
| NR | 3,224,608 | 81.2% | 0.8% | 1.6% | 13.0% | 3.3% |
| OPP | 757,948 | 80.3% | 0.9% | 1.9% | 13.1% | 3.6% |
| E/S | 97,872 | 80.6% | 0.7% | 2.7% | 10.7% | 5.0% |
| S/S | 96,284 | 74.2% | 0.7% | 6.1% | 12.7% | 6.1% |
| W/S | 91,637 | 79.8% | 0.7% | 3.1% | 11.0% | 5.1% |
| N/S | 90,604 | 79.6% | 0.9% | 4.5% | 10.9% | 4.1% |
| AT | 2,891 | 73.3% | 0.9% | 2.1% | 18.1% | 5.5% |
|  | 1,327 | 77.8% | 1.9% | 2.1% | 15.1% | 3.0% |

### By side source

| side_source | tickets | agree | near miss: time | near miss: position | type mismatch | permissive error |
|---|---|---|---|---|---|---|
| address | 3,228,896 | 81.2% | 0.8% | 1.6% | 13.0% | 3.3% |
| opposite | 757,926 | 80.3% | 0.9% | 1.9% | 13.1% | 3.6% |
| explicit | 376,397 | 78.5% | 0.8% | 4.1% | 11.3% | 5.1% |
| none | 554 | 80.7% | 1.1% | 3.2% | 12.6% | 2.2% |

### By geocode confidence

| geo_conf | tickets | agree | near miss: time | near miss: position | type mismatch | permissive error |
|---|---|---|---|---|---|---|
| high | 3,854,836 | 81.2% | 0.9% | 1.6% | 12.9% | 3.3% |
| low | 375,888 | 78.5% | 0.8% | 4.1% | 11.3% | 5.1% |
| medium | 133,049 | 75.5% | 0.9% | 2.5% | 16.5% | 4.5% |

### By former municipality

| muni | tickets | agree | near miss: time | near miss: position | type mismatch | permissive error |
|---|---|---|---|---|---|---|
| TORONTO | 3,274,739 | 81.8% | 1.0% | 1.8% | 12.2% | 3.1% |
| NORTH YORK | 359,438 | 83.2% | 0.5% | 1.7% | 10.0% | 4.5% |
| ETOBICOKE | 216,891 | 74.4% | 0.3% | 2.0% | 16.4% | 7.0% |
| SCARBOROUGH | 205,012 | 90.1% | 0.4% | 1.2% | 4.9% | 3.2% |
| YORK | 185,650 | 65.8% | 0.6% | 1.2% | 27.4% | 5.0% |
| EAST YORK | 122,003 | 66.6% | 0.6% | 4.6% | 23.4% | 4.5% |
|  | 40 | 97.5% | 0.0% | 0.0% | 2.5% | 0.0% |

### By ward (25 largest)

| ward | tickets | agree | near miss: time | near miss: position | type mismatch | permissive error |
|---|---|---|---|---|---|---|
| University-Rosedale | 703,645 | 87.3% | 0.7% | 1.9% | 8.2% | 1.8% |
| Spadina-Fort York | 628,878 | 80.3% | 0.8% | 1.1% | 14.5% | 3.2% |
| Toronto Centre | 514,659 | 74.2% | 0.9% | 2.2% | 17.5% | 5.1% |
| Toronto-Danforth | 335,788 | 79.7% | 1.8% | 2.5% | 12.5% | 3.1% |
| Davenport | 329,305 | 83.8% | 1.6% | 1.8% | 9.2% | 3.2% |
| Toronto-St. Paul's | 279,608 | 81.4% | 0.9% | 1.7% | 12.7% | 3.2% |
| Parkdale-High Park | 258,226 | 82.7% | 0.6% | 1.9% | 12.5% | 2.3% |
| Beaches-East York | 179,220 | 83.2% | 1.1% | 2.1% | 11.1% | 2.3% |
| Eglinton-Lawrence | 140,804 | 73.5% | 0.5% | 2.1% | 18.8% | 5.1% |
| Etobicoke-Lakeshore | 138,168 | 68.3% | 0.4% | 2.4% | 21.8% | 7.1% |
| Willowdale | 113,047 | 82.4% | 1.0% | 2.0% | 10.9% | 3.6% |
| Don Valley West | 112,559 | 66.4% | 0.6% | 2.5% | 25.3% | 5.0% |
| York South-Weston | 102,338 | 68.5% | 0.5% | 0.8% | 26.0% | 4.2% |
| Humber River-Black Creek | 59,660 | 86.5% | 0.1% | 0.7% | 9.3% | 3.3% |
| Scarborough Southwest | 59,099 | 90.5% | 0.6% | 1.2% | 4.6% | 2.5% |
| York Centre | 48,858 | 80.5% | 0.4% | 1.1% | 13.4% | 4.6% |
| Etobicoke North | 45,024 | 86.5% | 0.2% | 1.4% | 6.7% | 5.2% |
| Scarborough-Rouge Park | 36,835 | 93.1% | 0.1% | 0.4% | 4.7% | 1.6% |
| Scarborough Centre | 34,392 | 84.8% | 0.2% | 1.7% | 7.3% | 6.0% |
| Don Valley North | 31,333 | 84.3% | 0.1% | 1.0% | 9.0% | 5.6% |
| Etobicoke Centre | 28,139 | 85.1% | 0.1% | 1.0% | 5.6% | 8.2% |
| Scarborough-Guildwood | 27,958 | 94.1% | 0.3% | 1.3% | 2.5% | 1.8% |
| Scarborough North | 23,054 | 93.5% | 0.3% | 0.9% | 2.7% | 2.5% |
| Don Valley East | 20,806 | 82.0% | 0.4% | 1.3% | 7.2% | 9.1% |
| Scarborough-Agincourt | 18,857 | 85.3% | 0.3% | 1.2% | 6.3% | 6.9% |

### By hour of day

| hour | tickets | agree | near miss: time | near miss: position | type mismatch | permissive error |
|---|---|---|---|---|---|---|
| 0.0 | 167,703 | 77.2% | 0.3% | 0.8% | 16.9% | 4.9% |
| 1.0 | 153,265 | 75.1% | 0.3% | 0.7% | 19.0% | 4.9% |
| 2.0 | 162,539 | 81.5% | 0.2% | 0.6% | 13.0% | 4.7% |
| 3.0 | 185,586 | 87.2% | 0.1% | 0.6% | 9.8% | 2.3% |
| 4.0 | 160,129 | 86.7% | 0.2% | 0.5% | 10.6% | 1.9% |
| 5.0 | 38,071 | 77.6% | 0.4% | 0.6% | 17.6% | 3.7% |
| 6.0 | 79,850 | 83.6% | 0.4% | 0.7% | 11.1% | 4.1% |
| 7.0 | 125,052 | 81.8% | 0.8% | 1.6% | 10.8% | 4.8% |
| 8.0 | 209,093 | 81.9% | 1.0% | 1.5% | 12.2% | 3.4% |
| 9.0 | 273,003 | 82.1% | 0.9% | 1.7% | 12.1% | 3.2% |
| 10.0 | 220,452 | 82.8% | 0.8% | 2.6% | 10.6% | 3.1% |
| 11.0 | 304,939 | 82.1% | 0.4% | 2.8% | 11.7% | 2.8% |
| 12.0 | 318,723 | 82.1% | 0.8% | 2.7% | 11.3% | 3.0% |
| 13.0 | 284,283 | 82.8% | 0.6% | 2.5% | 11.5% | 2.6% |
| 14.0 | 218,829 | 81.3% | 1.0% | 2.5% | 12.6% | 2.4% |
| 15.0 | 235,431 | 79.5% | 1.6% | 1.8% | 13.8% | 3.2% |
| 16.0 | 260,214 | 79.8% | 1.6% | 1.9% | 12.7% | 3.7% |
| 17.0 | 207,636 | 80.2% | 1.8% | 1.8% | 12.3% | 3.6% |
| 18.0 | 180,493 | 75.5% | 2.1% | 2.1% | 16.7% | 3.4% |
| 19.0 | 188,699 | 77.4% | 0.7% | 2.5% | 15.4% | 3.8% |
| 20.0 | 174,250 | 78.9% | 0.7% | 2.5% | 14.8% | 2.9% |
| 21.0 | 113,456 | 79.2% | 1.0% | 2.3% | 12.2% | 5.1% |
| 22.0 | 66,946 | 72.5% | 0.6% | 1.9% | 15.2% | 9.7% |
| 23.0 | 35,131 | 75.6% | 2.5% | 1.6% | 13.3% | 6.6% |

### By weekday

| weekday | tickets | agree | near miss: time | near miss: position | type mismatch | permissive error |
|---|---|---|---|---|---|---|
| Fri | 704,212 | 80.6% | 0.8% | 1.8% | 13.2% | 3.5% |
| Mon | 623,104 | 81.0% | 1.0% | 1.9% | 12.5% | 3.4% |
| Sat | 533,844 | 79.8% | 0.9% | 1.8% | 13.6% | 3.7% |
| Sun | 426,600 | 80.0% | 1.0% | 1.7% | 12.6% | 4.5% |
| Thu | 664,713 | 80.9% | 0.8% | 1.9% | 12.9% | 3.3% |
| Tue | 712,572 | 81.4% | 0.8% | 1.9% | 12.6% | 3.3% |
| Wed | 698,728 | 81.3% | 0.9% | 1.9% | 12.6% | 3.2% |

## Hotspots

A hotspot is a segment side with at least 10 MISSING_RULE / NEAR_MISS tickets on at least 5 distinct days spanning at least 28 days. 3,374 hotspots (248,759 tickets): UNEXPLAINED 1,560, POSITION 723, EXPLAINED_UNLOCATED 597, TIME_WINDOW 494.

Files: [validation_hotspots.csv](validation_hotspots.csv) (top 200, ranked by distinct days) and [validation_review_sample.csv](validation_review_sample.csv) (50, stratified by label, with Street View links and empty `sign_seen`, `matches_bylaw`, `notes` columns to fill in). The debug layer (`?debug=1`) shows hotspot segments.

### Top 10

| rank | street | side | days | tickets | top code | label | Street View |
|---|---|---|---|---|---|---|---|
| 1 | McGill St | R | 795 | 2214 | 29 | UNEXPLAINED | [view](https://www.google.com/maps/@?api=1&map_action=pano&viewpoint=43.66038,-79.380216) |
| 2 | Mortimer Ave | R | 770 | 2620 | 207 | POSITION | [view](https://www.google.com/maps/@?api=1&map_action=pano&viewpoint=43.690707,-79.326033) |
| 3 | Coxwell Ave | R | 676 | 1899 | 8 | POSITION | [view](https://www.google.com/maps/@?api=1&map_action=pano&viewpoint=43.689687,-79.326204) |
| 4 | St Joseph St | L | 672 | 1677 | 29 | UNEXPLAINED | [view](https://www.google.com/maps/@?api=1&map_action=pano&viewpoint=43.665813,-79.386869) |
| 5 | Elizabeth St | L | 624 | 1623 | 9 | POSITION | [view](https://www.google.com/maps/@?api=1&map_action=pano&viewpoint=43.656548,-79.385655) |
| 6 | Little Norway Cres | L | 610 | 1941 | 29 | UNEXPLAINED | [view](https://www.google.com/maps/@?api=1&map_action=pano&viewpoint=43.63417,-79.398916) |
| 7 | Ordnance St | R | 594 | 1390 | 9 | EXPLAINED_UNLOCATED | [view](https://www.google.com/maps/@?api=1&map_action=pano&viewpoint=43.639461,-79.40976) |
| 8 | McCaul St | R | 592 | 909 | 15 | POSITION | [view](https://www.google.com/maps/@?api=1&map_action=pano&viewpoint=43.658413,-79.393175) |
| 9 | Phipps St | L | 544 | 1116 | 415 | EXPLAINED_UNLOCATED | [view](https://www.google.com/maps/@?api=1&map_action=pano&viewpoint=43.665169,-79.386604) |
| 10 | Danforth Ave | R | 534 | 1512 | 9 | POSITION | [view](https://www.google.com/maps/@?api=1&map_action=pano&viewpoint=43.676441,-79.357643) |

### What fixing each cause would clear (hotspot tickets)

| cause | tickets | curb-days |
|---|---|---|
| UNEXPLAINED | 110,479 | 68,370 |
| POSITION | 62,902 | 39,720 |
| TIME_WINDOW | 24,080 | 13,413 |
| unlocated: second_endpoint | 17,540 | 10,401 |
| unlocated: ref_street_not_found | 13,989 | 7,432 |
| unlocated: lane_reference | 7,151 | 4,201 |
| unlocated: empty_interval | 5,374 | 2,853 |
| unlocated: no_path | 2,422 | 1,540 |
| unlocated: unparsed_location | 2,141 | 1,466 |
| unlocated: no_intersection | 1,961 | 1,455 |
| unlocated: walk_no_edge | 720 | 472 |

Unlocated rules kept in `data/work/unlocated_rules.parquet`: 2,921 (second_endpoint 764, ref_street_not_found 573, street_not_found 477, empty_interval 274, no_intersection 239, lane_reference 180, unparsed_location 169, no_path 128, walk_no_edge 117).

## Suggested model fixes (not made here)

This task doesn't change compilation, time parsing or locating. The evidence points to:

- **UNEXPLAINED**: 110,479 hotspot tickets, 68,370 curb-days. no unlocated rule and no near miss: a missing or changed by-law rule, a sign that differs from the by-law, or (for code 29) a street missing from the permit-hours estimate. Needs the Street View review.
- **POSITION**: 62,902 hotspot tickets, 39,720 curb-days. the right state exists within 30 m: offsets, intersection buffers and segment ends are the first suspects
- **TIME_WINDOW**: 24,080 hotspot tickets, 13,413 curb-days. the right state exists within an hour or on another weekday: time text or day parsing
- **unlocated: second_endpoint**: 17,540 hotspot tickets, 10,401 curb-days. the rule's second endpoint ('a point 30 m further east') isn't resolved
- **unlocated: ref_street_not_found**: 13,989 hotspot tickets, 7,432 curb-days. the locator can't find the street a rule is measured from (often lanes, renamed or private streets)
- **unlocated: lane_reference**: 7,151 hotspot tickets, 4,201 curb-days. the rule is measured from a public lane, which the network doesn't carry by name
- **unlocated: empty_interval**: 5,374 hotspot tickets, 2,853 curb-days. both endpoints resolve to the same point
- **unlocated: no_path**: 2,422 hotspot tickets, 1,540 curb-days. no path along the street between the two endpoints
- **unlocated: unparsed_location**: 2,141 hotspot tickets, 1,466 curb-days. the 'between' text isn't understood
- **unlocated: no_intersection**: 1,961 hotspot tickets, 1,455 curb-days. the named cross street never meets the street
- **unlocated: walk_no_edge**: 720 hotspot tickets, 472 curb-days. an offset walks off the end of the street
- **Unusable buffers vs signed prohibitions:** see the TYPE_MISMATCH table. Where `UNUSABLE/intersection` is the model state, the 14 m intersection buffer (9 m + assumed 5 m half-width) may be hiding the signed rule's own extent, which matters for the exact-type rate.

## What this shows and doesn't

- A ticket shows that an enforcement officer believed a restriction applied at that time and place (and, for signed codes, that a sign was posted). Where the model says FREE there, the model is probably **too permissive**.
- The absence of tickets proves nothing. Enforcement follows patrol routes and is concentrated downtown; a curb with no tickets is not evidence that it's free.
- Ticket locations are approximate: an address is a property frontage, not the car, and recorded sides are noisy. Hence block-level agreement (AGREE_OTHER_SIDE) and the near-miss classes.
- The rules are today's. Older tickets can disagree because a rule was repealed or changed since (see drift).
- The time control shows little lift (above): this metric checks where restrictions are much better than when.
- Tickets are never a rule source in the shipped model, **except** the permit-hours estimate (code-29 tickets, 2024–25), validated here with a 2023–24 → 2025 holdout.
- The City publishes complete records only; tickets paid before data entry may be missing. Note: the published files *do* include out-of-province plates (about 3.9% are not Ontario), contrary to what the plan assumed; they're kept, because the curb rule doesn't depend on the plate. No correction is attempted.
- Scope: 69.0% of 2023–25 ticket volume is in scope; the rest is off-street (private and municipal property, lots), not modelled (lanes, transit stops, bike lanes, accessible spaces...) or about how the car was parked. See `pipeline/validation/codebook.yaml`.

## Codebook

Families, expected states and rationale for every code at ≥ 0.1% of volume plus small curb codes. Decisions at checkpoint A: UNUSABLE and PAID/PERMIT are not agreement for signed prohibitions; code 16 stays out of scope.

| code | description | family | expected | kind | sign | why |
|---|---|---|---|---|---|---|
| 5 | PARK-SIGNED HWY-PROHIBIT DY/TM | signed_prohibition | NO_PARKING |  | yes | Parked on a highway signed no parking at that time/day (Sched. XIII) |
| 9 | STOP-SIGNED HWY-PROHIBIT TM/DY | signed_prohibition | NO_STOPPING |  | yes | Stopped on a highway signed no stopping at that time/day (Sched. XIV) |
| 403 | STOP-SIGNED HIGHWAY-RUSH HOUR | signed_prohibition | NO_STOPPING |  | yes | Rush-hour no stopping is a Sched. XIV time window |
| 8 | STAND VEH.-PROHIBIT TIME/DAY | signed_prohibition | NO_STANDING |  | yes | Stood on a highway signed no standing at that time/day (Sched. XVI) |
| 402 | STAND VEH.-SIGNED HWY-RUSH HR | signed_prohibition | NO_STANDING |  | yes | Rush-hour no standing (Sched. XVI) |
| 28 | PARK-N.YORK 2AM-6AM DEC1-MAR31 | signed_prohibition | NO_PARKING | seasonal | yes | North York winter overnight ban on the highways listed in Sched. IV, which the model compiles as NO_PARKING/seasonal |
| 415 | PARK COMMERC LOAD ZONE NOT LDG | signed_prohibition | RESERVED | commercial_loading | yes | Signed commercial loading zone (Sched. VI) |
| 414 | PARK VEH.-COMMERCIAL LOAD ZONE | signed_prohibition | RESERVED | commercial_loading | yes | Signed commercial loading zone (Sched. VI) |
| 419 | STAND NON-TAXI IN SIGNED STAND | signed_prohibition | RESERVED | taxi | yes | Signed taxicab stand (Sched. V) |
| 420 | STAND TAXI-SIGNED STD-NOT HIRE | signed_prohibition | RESERVED | taxi | yes | Signed taxicab stand (Sched. V) |
| 320 | PARK NON-BUS-BUS PK ZNE DY/TM | signed_prohibition | RESERVED | bus_parking | yes | Signed bus parking zone (Sched. VIII) |
| 417 | STAND VEH.-PSGR LD ZN LD/UNLD | signed_prohibition | RESERVED | passenger_loading | yes | Signed passenger loading zone (Sched. VII) |
| 416 | STAND VEH.-PSGR LD ZN DAY TIME | signed_prohibition | RESERVED | passenger_loading | yes | Signed passenger loading zone (Sched. VII) |
| 322 | STOP NON-BUS - BUS LOAD ZONE | signed_prohibition | RESERVED | bus_loading | yes | Signed bus loading zone (Sched. X) |
| 99 | STOP-NON-SCHL BUS IN SCHL LDZN | signed_prohibition | RESERVED | school_bus | yes | Signed school bus loading zone (Sched. XXXVII) |
| 370 | STAND UNAUTH VEH. CAR SHARE | signed_prohibition | RESERVED | car_share | yes | Signed car-share space (Sched. XLIII) |
| 434 | PARK UNAUTH VEH ELEC CHG STN | signed_prohibition | RESERVED | ev_charging | yes | Signed EV charging space (Sched. XLIV) |
| 435 | PARK ELEC VEH CHG NOT CONNECT | signed_prohibition | RESERVED | ev_charging | yes | EV in a signed charging space but not charging (Sched. XLIV) |
| 207 | PARK MACHINE-REQD FEE NOT PAID | paid | PAID |  | yes | On-street pay-and-display / machine zone, fee not paid (Ch. 910 Sched. I); 91% NR/OPP or side forms |
| 208 | MOBILE ZONE - REQ FEE NOT PAID | paid | PAID | mobile_only | yes | Mobile-only paid zone, fee not paid (Ch. 910 Sched. V); 2024-25 wording of code 208 |
| 208 | PARK MACHINE-FAIL TO ACTIVATE | paid | PAID |  | yes | 2023-24 wording of code 208; on-street (95% NR/OPP), a machine zone where the machine wasn't used |
| 1 | PARK FAIL TO DEPOSIT FEE METER | paid | PAID |  | yes | Meter fee not deposited; on-street forms (85% NR/OPP) |
| 29 | PARK PROHIBITED TIME NO PERMIT | permit | PERMIT |  |  | Parked during permit hours without a permit; permit areas are not individually signed (permit-area by-law) |
| 2 | PARK - LONGER THAN 3 HOURS | time_limit | FREE |  |  | Default 3-hour limit on unsigned curbs (Ch. 950); the model shows these as FREE with max 180 min |
| 6 | PARK-SIGNED HWY-EXC PERMT TIME | time_limit | FREE |  | yes | "Excess of permitted time" on a signed highway: a posted time limit (Sched. XV), not a permit offence. The engine returns FREE with a max for these |
| 15 | PARK-WITHIN 3M OF FIRE HYDRANT | hydrant | UNUSABLE | hydrant |  | Statutory 3 m hydrant clearance (Ch. 950-400D(2)); the model draws it as UNUSABLE/hydrant |
| 3 | PARK ON PRIVATE PROPERTY | out_of_scope |  |  |  | Private property, off-street (99% "AT"/blank address) |
| 4 | PARK ON MUNICIPAL PROPERTY | out_of_scope |  |  |  | Municipal property (lots, parks), off-street (100% "AT"/blank address) |
| 312 | PARKING MACH-NOT USED/NO FEE | out_of_scope |  |  |  | Green P / municipal lot machine; 100% "AT address", so off-street, not a Ch. 910 curb |
| 313 | PARK-FAIL TO ACTIVATE MACHINE | out_of_scope |  |  |  | Lot machine not activated; 100% "AT address", off-street |
| 314 | PARK - NOT WITHIN PERIOD | out_of_scope |  |  |  | Lot ticket outside paid period; 100% "AT address", off-street |
| 315 | PARK-ISSUED CARD NOT DISPLAYED | out_of_scope |  |  |  | Lot permit card; 100% "AT address", off-street |
| 308 | PARK - 2 SPACES - NO FEE | out_of_scope |  |  |  | Lot ticket; 100% "AT address", off-street |
| 257 | PARK CONTRARY POSTED CONDITION | out_of_scope |  |  | yes | Posted conditions on municipal property (93% "AT address"), off-street; the condition isn't named |
| 250 | PARK IN PARK NOT IN DESIG AREA | out_of_scope |  |  |  | Inside a city park, off-street |
| 347 | PARK IN A FIRE ROUTE | out_of_scope |  |  | yes | Fire routes are on private property (91% "AT"/blank address); not curb rules |
| 317 | PARK/LEAVE CONTRARY TO SIGN | out_of_scope |  |  | yes | Off-street (100% "AT address") and the sign isn't named |
| 324 | PARK ELECTRIC VEHICLE | out_of_scope |  |  |  | Ambiguous wording, off-street (100% "AT address") |
| 255 | PARK OVERNIGHT NO PERMIT | out_of_scope |  |  |  | Off-street (98% "AT address") |
| 134 | PARK-SIGNED HWY-PUBLIC LANE | out_of_scope |  |  | yes | Public lanes aren't in the curb model (63% "R/O" rear-of-address locations; locate skips lane references) |
| 192 | STAND SIGNED TRANSIT STOP | out_of_scope |  |  | yes | TTC stop zones are not one of the Ch. 950 schedules the model compiles; no state could agree |
| 16 | PARK-WITHIN 9M INTERSECT ROAD | out_of_scope |  |  |  | Statutory intersection clearance; the model has UNUSABLE/intersection, but no family covers it in this task |
| 17 | PARK-SIGNED HWY-15M INTERSECTN | out_of_scope |  |  | yes | Signed 15 m intersection prohibition; not a schedule the model compiles |
| 18 | PARK-30.5M SIGNALIZED INTERSCT | out_of_scope |  |  |  | Statutory 30.5 m signalized-intersection clearance; not modelled |
| 86 | PARK-SIGNED HWY-"T" INTERSECTN | out_of_scope |  |  | yes | Signed T-intersection prohibition; not a schedule the model compiles |
| 404 | STOP-9 M PEDESTRIAN X BEYOND | out_of_scope |  |  |  | Pedestrian crossover clearance; not modelled |
| 405 | STOP-15M PEDESTRIAN X APPROACH | out_of_scope |  |  |  | Pedestrian crossover clearance; not modelled |
| 384 | STOP VEH OTR THN BCYCL-BYCL LN | out_of_scope |  |  | yes | Bike lanes aren't curb parking rules in the model |
| 383 | STOP NON-BICYCLE IN CYCLE TRCK | out_of_scope |  |  | yes | Cycle tracks aren't curb parking rules in the model |
| 423 | STOP VEH.RESRVD/DESIG LN TM/DY | out_of_scope |  |  | yes | Reserved lanes (bus/HOV) aren't compiled |
| 90 | PARK NON-MTRCYCLE IN MTRCYC SP | out_of_scope |  |  | yes | Motorcycle spaces aren't compiled |
| 367 | STND ONSTRT ACCESSIBLE NO PRMT | out_of_scope |  |  | yes | Accessible spaces aren't compiled as curb states |
| 363 | PARK ONSTRT ACCESSIBLE NO PRMT | out_of_scope |  |  | yes | Accessible spaces aren't compiled as curb states |
| 355 | PARK IN ACCESSIBLE NO PERMIT | out_of_scope |  |  | yes | Accessible spaces (mostly off-street) aren't compiled |
| 94 | PARK VEHICLE - SNOW ROUTE | out_of_scope |  |  | yes | Applies only during a declared snow emergency, which the model doesn't know about |
| 37 | PARK HEAVY (TRUCK/VEH.) TM/DY | out_of_scope |  |  | yes | Applies to heavy vehicles only; the model answers for cars |
| 336 | PARK-FAIL TO DISPLAY PERMIT | out_of_scope |  |  |  | Ambiguous; doesn't say which permit (area, accessible, temporary), and stops after 2024 |
| 335 | PARK MORE THAN 7DAYS NO PERMIT | out_of_scope |  |  |  | Continuous 7-day storage; not a curb state |
| 30 | STOP-(ON/OVER) (SIDEWK/FTPATH) | out_of_scope |  |  |  | On the sidewalk, not at the curb |
| 337 | PARK - ON BOULEVARD | out_of_scope |  |  |  | On the boulevard, not at the curb |
| 338 | PARK - BETWEEN ROAD & SIDEWALK | out_of_scope |  |  |  | Off the roadway, not at the curb |
| 14 | PARK-OBSTRUCT (DRWAY/LANEWAY) | out_of_scope |  |  |  | Blocking a driveway; driveways aren't in the model |
| 48 | FAIL TO PARK/STOP PARALL. CURB | out_of_scope |  |  |  | How the car was parked, not whether the curb allows it |
| 49 | FAIL TO PARK/STOP PARALL. RGHT | out_of_scope |  |  |  | How the car was parked (wrong side), not whether the curb allows it |

