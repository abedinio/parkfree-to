"""python -m pipeline.validation [--sample N] [--years 2023 2024 2025] [--no-controls]"""
import argparse

from .run import main

p = argparse.ArgumentParser(description="Validate the curb model against Toronto parking tickets")
p.add_argument("--sample", type=int, default=None, help="evaluate a random sample of N in-scope tickets (development)")
p.add_argument("--years", type=int, nargs="+", default=None, help="ticket years (default: config validation.years)")
p.add_argument("--no-controls", action="store_true", help="skip the permutation controls")
a = p.parse_args()
main(sample=a.sample, years=a.years, skip_controls=a.no_controls)
