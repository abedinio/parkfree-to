"""Peel Region traffic By-law 15-2013, Schedule A (regional roads in Mississauga, Brampton and Caledon).
Part 4 Parking Prohibited and Part 6 Stopping Prohibited; roads are named by regional road number, matched to the
ORN ROUTE_NUMBER. Peel's general rules for regional roads (no parking over 3 hours or 2-6 a.m., s. 8) are in
config gtha.regional_defaults."""
from __future__ import annotations

from .common import apply_schedules

URL = "https://peelregion.ca/sites/default/files/2024-05/bl-15-2013_Schedule_A.pdf"
BL = "Peel Region By-law 15-2013, Schedule A"
H = {"highway": "Regional", "side": "Side", "between": "Limits", "times": "Prohibited"}
SCHEDULES = [
    {"url": URL, "code": "NO_STOPPING", "label": f"No Stopping ({BL}, Part 6)", "header": H, "highway_re": r"^\d+$",
     "highway_prefix": "Regional Road ", "read": {"page_re": r"PART 6 OF BY-?\s?LAW|^Part 6\b"}},
    {"url": URL, "code": "NO_PARKING", "label": f"No Parking ({BL}, Part 4)", "header": H, "highway_re": r"^\d+$",
     "highway_prefix": "Regional Road ", "read": {"page_re": r"PART 4 OF BY-?\s?LAW|^Part 4\b"}},
]


def apply(builder) -> None:
    apply_schedules(builder, "peel", "Peel Region", SCHEDULES, area=["mississauga", "brampton", "caledon"])
