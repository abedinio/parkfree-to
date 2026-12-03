# Toronto Open Data Awards 2026 · draft submission

**Category:** Open Data Applications
**Project:** ParkFreeTO: where can I park for free in Toronto, right now or any time of the week?
**Live URL:** `https://<owner>.github.io/<repo>/` (fill in after deploying) · **Code:** `https://github.com/<owner>/<repo>` (MIT)

## The civic problem

Toronto's curb rules are spread across about 27,000 active by-law entries ("No Stopping, 7:00 a.m. to 9:00 a.m. and 4:00 p.m. to 6:00 p.m., Mon. to Fri., except public holidays"). Then come the 3-hour default and the 3 m, 9 m and 15 m distance rules. Then permit areas, paid parking set by the Parking Authority, alternate-side parking that switches on the 16th of each month, a winter overnight ban on 2,600 North York street sections, and holidays. Drivers find out by reading signs block by block, often after circling, and sometimes by getting a ticket: the City issued about 4 million parking tickets in 2024–25. Nothing tells a resident "the closest place I can legally park for free for 3 hours at 7 p.m. on Saturday is here".

## What we built

A free, mobile-first map with no login. For every side of every street block, it shows what the by-laws allow at the day and time you choose:
- free (and for how long);
- paid (rate and maximum stay);
- permit;
- no parking or no stopping.

Tap a curb for "free until …", a 24-hour timeline, the exact by-law text and number, and a confidence level. Filters cover permit holders and accessible-permit holders. A list view gives screen-reader users the same answer as text. Today's road closures, events and utility work come from live City feeds every 15 minutes.

## Open data used

- Traffic and Parking By-law Schedules (Ch. 950): 78,617 records streamed; 27,053 parking rules in force compiled
- Toronto Centreline, Intersection File, Address Points: street geometry, cross streets, search, geocoding
- Water Hydrants: 37,469 hydrants snapped to curbs (3 m each side)
- On-Street Permit Parking Area Maps + Parking Tickets 2024–25: permit areas, permit hours estimated from 593,000 "no permit" tickets, and quality assurance
- Former Municipality Boundaries: matching by-law street names such as "Victoria Street (TO)"
- Road Restrictions, Festivals & Events, Utility Cut Permits, CaféTO: live and seasonal overlays
- Municipal Code: Ch. 910 Schedules I and V as replaced by By-law 253-2026 (paid parking); Ch. 950 § 950-400 (general rules)

## Technical approach and quality

- The by-law locations are written as text ("between a point 53 metres east of York Street and a point 36 metres further east"). We parse them and walk the distances along each street's centreline graph. 87.5% of rules are placed; the rest are listed with reasons in `docs/data_notes.md`.
- Time text is parsed into date-aware rules: 98.3% are fully understood, and the rest are shown as "Unknown" rather than guessed.
- **Quality check against reality:** only 7.6% of 46,000 geocoded sign-based tickets (No Parking / Stopping / Standing, 2024–25) land on a block the model calls free. The remaining cases are published as a debug layer, as candidates for sign/by-law mismatches the City may want to look at.
- 84 automated tests, including the spec's validation cases (rush hour, North York winter, hydrant gaps, permit, paid, bus zones).

## Design and accessibility

- Mobile first. Colour-blind-safe palette, with dash patterns as well as colours.
- Keyboard-operable time slider and controls, ARIA labels, a curb panel readable by screen readers, and a list view as an alternative to the map.
- Respects reduced-motion settings and dark mode.
- No accounts, no cookies, no tracking. Location is used on the device only, after a tap.

## Open data out (reusable infrastructure)

The compiled rules are published as an open dataset in the **CurbLR** standard: about 260,000 curb segments, linear-referenced to the Toronto Centreline. The City, researchers or other apps can reuse them without the parsing work. This dataset could be entered in the Infrastructure category next year.

## Proof of use

*(Fill in before submitting: link shares — r/toronto, Civic Tech Toronto Slack/hacknight, ward newsletters — and usage numbers if a cookieless counter is added.)*

## Honesty and limitations

Every answer says "per by-law: always obey posted signs". Driveways, private lots, temporary signs and snow-route bans aren't modelled. Permit hours are estimates. Paid parking is current to By-law 253-2026 (March 2026). The project is independent and not affiliated with the City of Toronto.

## Checklist

- [ ] Deploy (README → Deploy) and fill in the URLs above
- [ ] Register the project on each dataset page ("Submit a project")
- [ ] Share the link with a few communities; add usage numbers
- [ ] Submit the form before the deadline (Friday, December 4, 2026; check the closing time on the form)
