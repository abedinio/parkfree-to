"""Parsed by-law schedules for GTHA municipalities, one module per municipality. Each module's apply(builder) adds
rules with curb intervals to a pipeline.gtha.defaults.Builder."""
from __future__ import annotations

MODULES: list[str] = ["mississauga", "brampton", "peel"]      # filled as schedule parsers are added (first wave: mississauga, brampton, hamilton, peel)


def apply_all(builder) -> None:
    import importlib
    for name in MODULES:
        mod = importlib.import_module(f"{__name__}.{name}")
        print(f"{name} …", flush=True)
        mod.apply(builder)
