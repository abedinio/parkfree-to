"""Parking signs read from Mapillary photos, for curbs with no by-law rule.

    python -m pipeline.signread.candidates   no-rule curbs -> nearby photos -> sign outlines -> crops
    python -m pipeline.signread.read         crops -> text (Apple Vision, on-device) + colour -> sign type, times,
                                             curb side; repeated sightings merged -> data/work/signread/signs.json
    python -m pipeline.signread.review       local review page: Accept / Fix / Not a parking sign
                                             -> curated/curb_overrides.csv (the only thing the build reads)

Computer vision only pre-fills the review. No plates or faces are read: only sign crops are kept, locally.
"""
