"""Ticket QA: now a thin wrapper around the ticket validation (pipeline/validation, docs/validation_report.md).

Kept so `make qa` and the weekly rebuild keep working. The old method (four sign codes, exact address strings,
any non-FREE state counts) is reproduced inside the validation as the "old-method check".
"""
from __future__ import annotations

import sys

from .validation.run import main as validate


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    sample = int(argv[argv.index("--sample") + 1]) if "--sample" in argv else None
    validate(sample=sample)


if __name__ == "__main__":
    main()
