"""Curb observation check from Mapillary street photos (make observe; docs/observe_report.md).

fetch.py    image metadata (bbox search) and Mapillary's own detections per image -> data/raw/mapillary/images/
geom.py     vector-tile decoding, pixel -> bearing / distance -> ground point
parked.py   vehicle detections -> curb piece + parked_score with reasons (static across frames of a sequence)
compare.py  app state at each capture time, per-curb aggregation, flags
report.py   docs/observe_report.md, docs/observe_review.csv, review page data, debug layer

Only per-curb counts and scores are kept. Licence plates and faces are never read; vehicles are matched only
between consecutive frames of one sequence, in memory, to tell parked from moving.
"""
