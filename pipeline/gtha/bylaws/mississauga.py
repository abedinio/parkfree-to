"""Mississauga Traffic By-law 0555-2000 schedules (www.mississauga.ca/publication/traffic-by-law/)."""
from __future__ import annotations

from .common import apply_schedules

BASE = "https://www.mississauga.ca/wp-content/uploads/"
BL = "Mississauga Traffic By-law 0555-2000"
H4 = {"highway": "HIGHWAY", "side": "SIDE", "between": "BETWEEN", "times": "TIMES"}
SCHEDULES = [
    {"url": BASE + "2026/12/03112230/Schedule-04-No-Stopping.pdf", "code": "NO_STOPPING",
     "label": f"No Stopping ({BL}, Schedule 4)", "header": H4},
    {"url": BASE + "2026/12/03112202/Schedule-03-No-Parking.pdf", "code": "NO_PARKING",
     "label": f"No Parking ({BL}, Schedule 3)", "header": H4},
    {"url": BASE + "2026/02/17140914/Schedule-05-Parking-for-Restricted-Periods.pdf", "code": "FREE_LIMIT",
     "label": f"Parking for restricted periods ({BL}, Schedule 5)", "header": {**H4, "max": "MAXIMUM"}},
    {"url": BASE + "2026/09/18163709/Schedule-01-Five-Hour-Parking-Limit-Exemption.pdf", "code": "FREE_LIMIT",
     "kind": "limit_exemption", "label": f"Five-hour limit exemption ({BL}, Schedule 1)",
     "header": {**H4, "max": "MAXIMUM"}},
    {"url": BASE + "2026/09/18163808/Schedule-08-Permit-Parking.pdf", "code": "PERMIT",
     "label": f"Permit parking ({BL}, Schedule 8)", "header": H4},
    {"url": BASE + "2018/09/23115357/Schedule-07-Parking-Meter-Control.pdf", "code": "PAID", "kind": "machine",
     "label": f"Parking meters ({BL}, Schedule 7)",
     "header": {"highway": "HIGHWAY", "side": "SIDE", "between": "BETWEEN", "max": "PERIOD", "fee": "RATE",
                "times": "TIMES"}},
]


def apply(builder) -> None:
    apply_schedules(builder, "mississauga", "Mississauga", SCHEDULES)
