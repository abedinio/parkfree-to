"""Greater Toronto and Hamilton Area outside the City of Toronto.

Same curb model as Toronto (curb pieces: road segment x side x [a, b] with rule ids, evaluated by the same engine),
built from province-wide and municipal sources:

    roads.py      Ontario Road Network (ORN) Composite segments -> data/work/gtha/roads.parquet
    defaults.py   each municipality's general on-street rules (time limit, overnight / winter bans) and the no-rule
                  approach used in Toronto (main roads and regional roads: "Unknown: check signs"; private roads:
                  "Not in City by-laws")
    bylaws/       parsed by-law schedules, one module per municipality (first wave: Mississauga, Brampton,
                  Hamilton, Peel Region)
"""
