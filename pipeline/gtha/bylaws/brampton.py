"""Brampton Traffic By-law 93-93 schedules (www.brampton.ca/EN/City-Hall/Bylaws/Traffic ByLaws/9393S<nn>.pdf).
Schedules XVIII (No Standing) and XX (on-street meters) are empty at the time of writing; they are read anyway."""
from __future__ import annotations

from .common import apply_schedules

BASE = "https://www.brampton.ca/EN/City-Hall/Bylaws/Traffic%20ByLaws/"
BL = "Brampton Traffic By-law 93-93"
H4 = {"highway": "HIGHWAY", "side": "SIDE", "between": "BETWEEN", "times": "TIMES"}
SCHEDULES = [
    {"url": BASE + "9393S15.pdf", "code": "NO_STOPPING", "label": f"No Stopping ({BL}, Schedule XV)", "header": H4},
    {"url": BASE + "9393S18.pdf", "code": "NO_STANDING", "label": f"No Standing ({BL}, Schedule XVIII)", "header": H4},
    {"url": BASE + "9393S14.pdf", "code": "NO_PARKING", "label": f"No Parking ({BL}, Schedule XIV)", "header": H4},
    {"url": BASE + "9393S16.pdf", "code": "FREE_LIMIT", "label": f"Time limit parking ({BL}, Schedule XVI)",
     "header": {**H4, "max": "MAXIMUM"}},
    {"url": BASE + "9393S20.pdf", "code": "PAID", "kind": "machine", "label": f"Parking meters ({BL}, Schedule XX)",
     "header": {"highway": "HIGHWAY", "side": "SIDE", "between": "BETWEEN", "fee": "FEES", "max": "MAXIMUM",
                "times": "TIMES"}},
]


def apply(builder) -> None:
    apply_schedules(builder, "brampton", "Brampton", SCHEDULES)
