PY ?= .venv/bin/python

.PHONY: all setup data rules paid compile tiles offstreet offstreet-data greenp operator-rates signs observe observe-review signread sign-review qa validate live test web clean

all: data rules paid compile greenp tiles offstreet-data offstreet qa test

setup:            ## create the virtualenv (needs uv: https://docs.astral.sh/uv/)
	uv venv --python 3.11 .venv && uv pip install --python $(PY) -e ".[dev]"

data:             ## Step 0: download all sources (sequential, retries) + unzip tickets
	$(PY) -m pipeline.download
	curl -sL -A "Mozilla/5.0" -o data/raw/bylaw_253_2026.pdf https://www.toronto.ca/legdocs/bylaws/2026/law0253.pdf
	mkdir -p data/raw/tickets/2023 data/raw/tickets/2024 data/raw/tickets/2025
	unzip -o -q data/raw/parking_tickets_2023.zip -d data/raw/tickets/2023
	unzip -o -q data/raw/parking_tickets_2024.zip -d data/raw/tickets/2024
	unzip -o -q data/raw/parking_tickets_2025.zip -d data/raw/tickets/2025

rules:            ## Step 2: stream Chapter 950 (814 MB) to parquet + inventory
	$(PY) -m pipeline.bylaw950_stream

paid:             ## Step 3: Chapter 910 Schedules I and V from By-law 253-2026
	$(PY) -m pipeline.ch910_extract

compile:          ## Steps 1, 4-6: streets, locate, permits, point rules, compile curbs
	$(PY) -m pipeline.compile

tiles:            ## Step 7: static JSON tiles, search index, meta
	$(PY) -m pipeline.export_tiles
	$(PY) -m pipeline.export_standards

greenp:           ## Green P car parks + current rates -> web/data/greenp.json (FILE=saved.json or CSV=rates.csv to skip the fetch; a failure keeps the last good file)
	-$(PY) -m pipeline.greenp $(if $(FILE),--from-file $(FILE),) $(if $(CSV),--from-csv "$(CSV)",)

operator-rates:   ## Rates for named-operator lots (Impark, Indigo, GO...) collected from operator sites: RATES=file.json -> web/data/operator_rates.json
	$(PY) -m pipeline.operator_rates "$(RATES)"

signs:            ## Mapillary map features in config signs.areas -> data/raw/mapillary/ (needs MAPILLARY_TOKEN in .env; not part of all)
	$(PY) -m pipeline.signs.fetch

observe:          ## Curb observation check from Mapillary photos (config observe:; needs MAPILLARY_TOKEN; not part of all) -> docs/observe_report.md + docs/observe_review.csv
	$(PY) -m pipeline.observe.fetch
	$(PY) -m pipeline.observe.compare
	$(PY) -m pipeline.observe.report --images

observe-review:   ## Local-only review page for the observe flags at http://127.0.0.1:8765/
	$(PY) -m pipeline.observe.review

signread:         ## Parking signs from Mapillary photos near curbs with no by-law rule (config signread:; needs MAPILLARY_TOKEN and macOS for text recognition; not part of all)
	$(PY) -m pipeline.signread.candidates
	$(PY) -m pipeline.signread.read

sign-review:      ## Local-only page to confirm signs at http://127.0.0.1:8766/ -> curated/curb_overrides.csv (then make compile)
	$(PY) -m pipeline.signread.review

offstreet-data:   ## Off-street sources: Green P open data + OpenStreetMap parking (Overpass, with retries)
	$(PY) -m pipeline.offstreet.fetch

offstreet:        ## Off-street lots -> web/data/offstreet/ + export + docs/offstreet_report.md
	$(PY) -m pipeline.offstreet.build

qa:               ## Step 9: ticket validation (same as `make validate`; kept for CI)
	$(PY) -m pipeline.qa

validate:         ## Ticket validation -> docs/validation_report.md, hotspot CSVs, debug layer (SAMPLE=50000 for a quick run)
	$(PY) -m pipeline.validation $(if $(SAMPLE),--sample $(SAMPLE),)

live:             ## Step 8: closures, events, utility cuts -> web/live/
	$(PY) pipeline/live/fetch_live.py

test:
	$(PY) -m pytest -q

web:              ## serve the site at http://localhost:8000
	cd web && ../$(PY) -m http.server 8000

clean:
	rm -rf data/work web/data/tiles web/data/search

standalone:       ## self-contained copy for hosts that block external resources
	sh scripts/build_standalone.sh
